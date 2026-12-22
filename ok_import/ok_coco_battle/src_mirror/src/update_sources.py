"""增量更新的多源下载：从 GitHub 官方 / CDN / 国内中转镜像取清单与文件。

纯标准库。职责边界：

* incremental_update.py —— 算清单、比差异、校验路径；
* 本模块 —— 联网取 releases 索引 / manifest / 文件，逐文件 SHA256 校验，写 plan.json；
* apply_update_helper.py —— 独立进程，等主程序退出后换文件、失败回滚、重启。

多源顺序（都是同一个 GitHub 仓库的不同入口）：
  raw.githubusercontent → cdn.jsdelivr → fastly.jsdelivr → gh-proxy → ghproxy.net
前两个是官方源 / 正规 CDN；后两个是国内 GitHub 中转镜像（免登录、免令牌，
代理的是同一个 GitHub 仓库，所以维护者只需推 GitHub，镜像自动同步）。
默认按上面顺序试，但会记住实测延迟：国内访问 raw 慢时会自动改用更快的
CDN / 中转镜像，失败源还会临时降权。每个文件都按 manifest 里的 SHA256 校验，
中转镜像只管能不能下到正确内容。下载过程支持字节级进度回调。
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from src import incremental_update as iu

# 索引（releases.json）与每版 manifest 放在独立更新仓；
# 增量文件仍按清单里的 commit 从主仓源码树拉取。
INDEX_REPO = 'Jn6661314/ok-ww-custom-updates'
PAYLOAD_REPO = 'Jn6661314/ok-ww-cloud'
REPO = PAYLOAD_REPO  # 兼容旧引用：增量文件所在的主仓
INDEX_BRANCH = 'main'
INDEX_FILE = 'releases.json'
MANIFEST_FORMAT = 1
INDEX_FORMAT = 1

# 按 commit 取文件；同一份内容多个入口，按顺序试。
# 全部指向主仓：官方 raw → 两个 jsDelivr CDN → 两个国内中转镜像。
FILE_SOURCES = (
    'https://raw.githubusercontent.com/{repo}/{commit}/{path}',
    'https://cdn.jsdelivr.net/gh/{repo}@{commit}/{path}',
    'https://fastly.jsdelivr.net/gh/{repo}@{commit}/{path}',
    'https://gh-proxy.com/https://raw.githubusercontent.com/{repo}/{commit}/{path}',
    'https://ghproxy.net/https://raw.githubusercontent.com/{repo}/{commit}/{path}',
)
INDEX_SOURCES = (
    'https://raw.githubusercontent.com/{repo}/{ref}/{path}',
    'https://cdn.jsdelivr.net/gh/{repo}@{ref}/{path}',
    'https://fastly.jsdelivr.net/gh/{repo}@{ref}/{path}',
    'https://gh-proxy.com/https://raw.githubusercontent.com/{repo}/{ref}/{path}',
    'https://ghproxy.net/https://raw.githubusercontent.com/{repo}/{ref}/{path}',
)
USER_AGENT = 'ok-ww-cloud-incremental-updater'
TIMEOUT = 20
META_TIMEOUT = 8
SOURCE_PENALTY = 600  # 连不上的源 10 分钟内排到最后
DOWNLOAD_WORKERS = 6

NETWORK_ERRORS = (OSError, urllib.error.URLError, TimeoutError)

_failed_hosts = {}
_failed_lock = threading.Lock()
# 实测延迟：取索引/下文件时记下每个源的往返时间，后续优先用快的入口。
# 国内用户常被 raw.githubusercontent 拖慢，这个比写死"国内源优先"更稳。
_source_latency = {}
_latency_lock = threading.Lock()


class UpdateSourceError(Exception):
    """取源失败（无可用源 / 校验失败 / 清单格式错）。消息可展示给用户。"""


def _host(url):
    return urllib.parse.urlsplit(url).netloc


def _reason(error):
    if isinstance(error, urllib.error.HTTPError):
        return f'HTTP {error.code}'
    if isinstance(error, urllib.error.URLError):
        return str(getattr(error, 'reason', error))
    return str(error) or type(error).__name__


def _ordered(urls):
    """按"连不上 -> 实测延迟 -> 原顺序"排序。

    默认顺序仍是官方 raw → CDN → 国内中转；一旦某个源实测更慢（或连不上），
    后续请求自动换到快的入口。这样国内访问慢时不必让用户手动改配置。
    """
    now = time.monotonic()
    with _failed_lock:
        down = {h for h, at in _failed_hosts.items() if now - at < SOURCE_PENALTY}
    with _latency_lock:
        latency = dict(_source_latency)
    return [url for _index, url in sorted(
        enumerate(urls),
        key=lambda pair: (int(_host(pair[1]) in down),
                          latency.get(_host(pair[1]), 1.0 + pair[0] * 0.01),
                          pair[0]))]


def _note_latency(url, seconds):
    with _latency_lock:
        host = _host(url)
        previous = _source_latency.get(host)
        _source_latency[host] = seconds if previous is None else previous * 0.6 + seconds * 0.4


def _note_result(url, error=None):
    # HTTP 错误说明服务器通（只是没这文件），不算源连不上；网络错误才算。
    with _failed_lock:
        if error is None or isinstance(error, urllib.error.HTTPError):
            _failed_hosts.pop(_host(url), None)
        else:
            _failed_hosts[_host(url)] = time.monotonic()


def _open(url, urlopen, timeout, accept=None):
    headers = {'User-Agent': USER_AGENT}
    if accept:
        headers['Accept'] = accept
    request = urllib.request.Request(url, headers=headers)
    opener = urlopen or urllib.request.urlopen
    return opener(request, timeout=timeout)


def fetch_first(urls, parse, urlopen=None, timeout=META_TIMEOUT):
    """挨个试入口，返回第一个取到且 parse 通过的 (结果, url)。都不行抛 UpdateSourceError。"""
    errors = []
    for url in _ordered(urls):
        started = time.monotonic()
        try:
            with _open(url, urlopen, timeout) as response:
                raw = response.read()
        except NETWORK_ERRORS as error:
            _note_result(url, error)
            if isinstance(error, urllib.error.HTTPError):
                error.close()
            errors.append(f'{_host(url)} {_reason(error)}')
            continue
        _note_latency(url, time.monotonic() - started)
        _note_result(url)
        try:
            return parse(json.loads(raw.decode('utf-8'))), url
        except (ValueError, RuntimeError) as error:
            errors.append(f'{_host(url)} 内容不对: {error}')
    raise UpdateSourceError('；'.join(errors) or '没有可用的更新源')


def fetch_index(repo=INDEX_REPO, urlopen=None):
    """取更新仓 main 分支的 releases.json（版本索引）。"""
    urls = [t.format(repo=repo, ref=INDEX_BRANCH, path=INDEX_FILE) for t in INDEX_SOURCES]
    return fetch_first(urls, _parse_index, urlopen=urlopen)


def _parse_index(data):
    if not isinstance(data, dict) or data.get('format') != INDEX_FORMAT:
        raise ValueError('版本索引格式不对')
    releases = data.get('releases')
    if not isinstance(releases, list):
        raise ValueError('版本索引没有 releases 列表')
    for item in releases:
        if not isinstance(item, dict) or not iu._SAFE_TAG_RE.fullmatch(str(item.get('version', ''))):
            raise ValueError('版本索引里有非法版本')
    return data


def manifest_urls(entry, repo=INDEX_REPO):
    """一个 release 条目的 manifest 入口：优先更新仓按 commit 取，最后 Release 附件。"""
    manifest = str(entry.get('manifest') or '')
    commit = str(entry.get('manifest_ref') or '')
    urls = []
    if manifest and iu._COMMIT_RE.fullmatch(commit):
        urls += [t.format(repo=repo, ref=commit, path=manifest) for t in INDEX_SOURCES]
    asset = entry.get('manifest_url')
    if isinstance(asset, str) and asset.startswith('https://'):
        urls.append(asset)
    return urls


def load_manifest(entry, version, urlopen=None):
    """取指定版本的 manifest 并校验格式/路径。"""
    urls = manifest_urls(entry)
    if not urls:
        raise UpdateSourceError(f'{version} 没有可用的更新清单入口')

    def parse(data):
        iu.check_manifest(data, expected_version=version)
        return data

    manifest, _ = fetch_first(urls, parse, urlopen=urlopen)
    return manifest


def _report_progress(progress, done, total, note):
    if progress is None:
        return
    try:
        progress(done, total, note)
    except Exception:  # 进度回调失败绝不能中断下载
        pass


def _response_size(response, fallback=None):
    """优先信 Content-Length，没有就用清单里的 size。"""
    headers = getattr(response, 'headers', None)
    if headers is not None:
        try:
            value = headers.get('Content-Length')
            if value is not None:
                return max(0, int(value))
        except (TypeError, ValueError):
            pass
    return fallback or 0


def download_file(commit, rel, sha256, dest, urlopen=None, repo=PAYLOAD_REPO,
                  expected_size=None, progress=None):
    """从多源流式取单个文件，按 SHA256 校验后原子落到 dest。

    已存在且校验通过则跳过；失败源的半成品直接丢弃，不污染 dest。
    ``progress(done, total, note)`` 在每片数据落盘后回调，用于 UI 百分比。
    """
    if Path(dest).is_file() and iu.sha256_file(dest) == sha256:
        _report_progress(progress, expected_size or 0, expected_size or 0, '已存在')
        return  # 上次下到一半留下的，已校验正确直接用
    urls = [t.format(repo=repo, commit=commit, path=urllib.parse.quote(rel, safe='/'))
            for t in FILE_SOURCES]
    last_error = None
    total = expected_size or 0
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = dest.with_name(dest.name + '.part')
    for _round in range(2):  # 每个源先各试一次，都不行再来一轮（应对临时抖动）
        for url in _ordered(urls):
            started = time.monotonic()
            done = 0
            digest = hashlib.sha256()
            try:
                with _open(url, urlopen, TIMEOUT) as response:
                    size = _response_size(response, expected_size)
                    total = size or total
                    _report_progress(progress, 0, total, _host(url))
                    temp.unlink(missing_ok=True)
                    with open(temp, 'wb') as stream:
                        while True:
                            chunk = response.read(1 << 16)
                            if not chunk:
                                break
                            stream.write(chunk)
                            digest.update(chunk)
                            done += len(chunk)
                            _report_progress(progress, done, total, _host(url))
            except NETWORK_ERRORS as error:
                temp.unlink(missing_ok=True)
                _note_result(url, error)
                if isinstance(error, urllib.error.HTTPError):
                    error.close()
                last_error = error
                continue
            _note_latency(url, time.monotonic() - started)
            _note_result(url)
            if digest.hexdigest() != sha256:
                temp.unlink(missing_ok=True)
                last_error = UpdateSourceError(f'{_host(url)} 内容校验不过')
                _report_progress(progress, 0, total, '校验失败，换源重试')
                continue
            os.replace(str(temp), str(dest))
            _report_progress(progress, done or total, total, '已校验')
            return
    temp.unlink(missing_ok=True)
    raise UpdateSourceError(f'下载 {rel} 失败: {_reason(last_error) if last_error else "未知原因"}')


def prepare_update(target_version, app_root, staging_root, current_version=None,
                   urlopen=None, entry=None, index=None, restart=True, commit=None,
                   progress=None):
    """下载并校验目标版本增量，写 plan.json。

    返回 (plan, plan_path, helper_path)。调用方负责拷助手脚本并启动。
    ``urlopen`` 可注入用于离线测试；``entry``/``index`` 可注入避免联网。
    """
    if index is None:
        index, _ = fetch_index(urlopen=urlopen)
    if entry is None:
        entry = next((r for r in index['releases'] if r['version'] == target_version), None)
    if entry is None:
        raise UpdateSourceError(f'版本索引里没有 {target_version}')

    manifest = load_manifest(entry, target_version, urlopen=urlopen)
    target_commit = commit or manifest.get('commit') or str(entry.get('manifest_ref') or '')
    if not iu._COMMIT_RE.fullmatch(target_commit):
        raise UpdateSourceError('目标版本清单缺少合法提交号，无法按文件下载')

    # 当前版本的清单（拿得到才算得出该删哪些文件；拿不到就只增不删）。
    old = None
    if current_version and current_version != target_version:
        old_entry = next((r for r in index['releases'] if r['version'] == current_version), None)
        if old_entry is not None:
            try:
                old = load_manifest(old_entry, current_version, urlopen=urlopen)
            except UpdateSourceError:
                old = None

    plan = iu.plan_update(manifest, app_root, old=old)
    if not iu.has_changes(plan):
        raise UpdateSourceError(f'本地文件已经和 {target_version} 一样，不用更新')

    stage = Path(staging_root) / target_version
    if stage.exists():
        shutil.rmtree(stage, ignore_errors=True)
    files_dir = stage / 'files'
    download = plan['download']
    if download:
        total_bytes = sum(int(manifest['files'][rel].get('size') or 0) for rel in download)
        done_bytes = {}
        notes = {}
        progress_lock = threading.Lock()

        def file_progress(rel):
            def callback(done, size, note):
                with progress_lock:
                    done_bytes[rel] = done
                    notes[rel] = note
                    actual = sum(done_bytes.values())
                _report_progress(progress, actual, total_bytes,
                                 f'{notes.get(rel) or "下载中"} · {rel}')
            return callback

        _report_progress(progress, 0, total_bytes, '准备下载')
        with ThreadPoolExecutor(DOWNLOAD_WORKERS) as pool:
            futures = {
                pool.submit(download_file, target_commit, rel,
                            manifest['files'][rel]['sha256'], files_dir / rel,
                            urlopen=urlopen,
                            expected_size=int(manifest['files'][rel].get('size') or 0) or None,
                            progress=file_progress(rel))
                : rel for rel in download
            }
            for future in futures:
                try:
                    future.result()
                except Exception as error:
                    raise UpdateSourceError(f'下载 {futures[future]} 失败: {error}') from error
        _report_progress(progress, total_bytes, total_bytes, '下载完成')

    plan_data = {
        'app_root': str(app_root),
        'pid': os.getpid(),
        'from': current_version or '',
        'to': target_version,
        'files_dir': str(files_dir),
        'backup_dir': str(stage / 'backup'),
        'replace': download,
        'delete': plan['delete'],
        'restart': _restart_command() if restart else None,
    }
    plan_path = stage / 'plan.json'
    plan_path.parent.mkdir(parents=True, exist_ok=True)
    plan_path.write_text(json.dumps(plan_data, ensure_ascii=False, indent=1), encoding='utf-8')
    return plan_data, plan_path


def app_root():
    """绿色包运行时代码根目录（working/）。

    绿色包用 `pythonw working/main.py`、cwd=working/，所以源码树就在 cwd。
    开发目录下 cwd 可能是仓库根，也能正确定位。可用参数覆盖以便测试。
    """
    try:
        from ok import get_path_relative_to_exe
        return Path(get_path_relative_to_exe('.'))
    except Exception:
        return Path(os.getcwd())


def staging_root(root=None):
    """增量暂存目录放在 %APPDATA%/ok-ww-custom/update_stage，跨版本复用。"""
    root = Path(root) if root else app_root()
    base = os.environ.get('APPDATA') or str(Path.home() / 'AppData' / 'Roaming')
    return Path(base) / 'ok-ww-custom' / 'update_stage'


def helper_script_path():
    """助手脚本在源码树中的位置（会被拷到 staging 再运行）。"""
    return Path(__file__).with_name('apply_update_helper.py')


def probe_incremental(version, current_version=None, urlopen=None):
    """探测目标版本是否有可用的增量更新（UI 用，短超时、不改文件）。

    返回 ``(available: bool, entry_or_None, index_or_None, reason: str)``。
    只取版本索引，不下载文件；索引里没有该版本就返回 False。
    """
    try:
        index, _ = fetch_index(urlopen=urlopen)
    except UpdateSourceError as error:
        return False, None, None, str(error)
    entry = next((r for r in index.get('releases', []) if r.get('version') == version), None)
    if entry is None:
        return False, None, index, f'版本索引里没有 {version} 的增量清单'
    if not manifest_urls(entry):
        return False, entry, index, f'{version} 没有清单入口'
    return True, entry, index, ''


def start_incremental_update(version, current_version=None, urlopen=None,
                             entry=None, index=None, root=None, spawn=True,
                             progress=None):
    """下载校验增量并启动助手。返回 ``(plan, plan_path, helper_path)``。

    ``spawn=False`` 时只准备不启动（供测试/分步调用）。
    """
    root = Path(root) if root else app_root()
    stage = staging_root(root)
    plan, plan_path = prepare_update(
        version, root, stage, current_version=current_version,
        urlopen=urlopen, entry=entry, index=index, restart=True,
        progress=progress)
    # 拷助手脚本到 staging（用当前版本的助手，plan 格式对得上；换掉 src/ 也不影响它）
    helper = plan_path.parent / 'apply_update_helper.py'
    shutil.copyfile(helper_script_path(), helper)
    if spawn:
        spawn_helper(plan_path, helper)
    return plan, plan_path, helper


def _restart_command():
    executable = Path(sys.executable)
    args = list(getattr(sys, 'orig_argv', [sys.executable] + sys.argv))[1:]
    return {'cmd': [str(executable)] + args, 'cwd': os.getcwd()}


def spawn_helper(plan_path, helper_path):
    """用 pythonw 起助手，脱离主进程。返回 Popen 或 None。"""
    pythonw = Path(sys.executable).with_name('pythonw.exe')
    interpreter = str(pythonw) if pythonw.is_file() else sys.executable
    cmd = [interpreter, '-X', 'utf8', '-I', str(helper_path), str(plan_path)]
    flags = 0x00000008 | 0x00000200 | 0x01000000  # DETACHED|NEW_GROUP|BREAKAWAY_FROM_JOB
    try:
        return subprocess.Popen(cmd, cwd=str(Path(plan_path).parent), close_fds=True,
                                creationflags=flags)
    except OSError:
        flags &= ~0x01000000  # 某些环境不支持 BREAKAWAY_FROM_JOB
        return subprocess.Popen(cmd, cwd=str(Path(plan_path).parent), close_fds=True,
                                creationflags=flags)
