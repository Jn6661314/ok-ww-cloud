"""增量更新的多源下载：从 GitHub 官方 / CDN / 国内中转镜像取清单与文件。

纯标准库。职责边界：

* incremental_update.py —— 算清单、比差异、校验路径；
* 本模块 —— 联网取 releases 索引 / manifest / 文件，逐文件 SHA256 校验，写 plan.json；
* apply_update_helper.py —— 独立进程，等主程序退出后换文件、失败回滚、重启。

多源顺序（都是同一个 GitHub 仓库的不同入口）：
  raw.githubusercontent → jsDelivr 四节点 + jsdmirror（国内 jsDelivr 镜像）
  → gh-proxy 三节点 → ghproxy.net
前几项是官方源 / 正规 CDN；后几项是国内 GitHub 中转镜像（免登录、免令牌，
代理的是同一个 GitHub 仓库，所以维护者只需推 GitHub，镜像自动同步）。
国内直连 raw 常被墙或限速，中转镜像就是为这些用户兜底：任一入口可取到内容即可。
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

# v1.10.24–v1.10.35 的更新器存在跨盘 os.replace(WinError 17) / 重启无降级问题。
# 目标清单还指向这些旧文件时，不能让增量更新把本机已修好的更新器覆盖回去。
BUGGY_UPDATER_SHAS = {
    'src/apply_update_helper.py': {
        '1f24fe634b3cf5f6f08c7f43d2f3c9899efc49724b33e8d290b5637223003480',
        'f8da8dcc28b3797e786a3d7428d20db9b63c50ba7d64a2661e699a17b92fb6fa',
        '4afd0bef4bc754bd2f32d1568de2dc25096a8de45b37466f30fd6aca686f2fb7',
    },
    'src/update_sources.py': {
        '1049a28e6a42db8e18ab6ca044f9007e04d420bea2a301eb03e8cec689aa9be6',
        'd9894d9bc404cf1e4f1692fc38a33317f85ff0bbb904a4484ae613e07e3584e6',
        '7af1d53c3cc8f28c124dab87a8969744eae2e6d446857796836970f24bf39171',
    },
}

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
# 全部指向主仓：官方 raw → jsDelivr 四节点 + 国内 jsDelivr 镜像 → 国内 GitHub 中转。
# 2026-12-26 实测（同一 commit 同一文件）：下列入口都返 200 且与官方 raw 字节一致；
# statically / githack / gitmirror / kkgithub / ghfast.top / ghproxy.cc / ghp.ci /
# moeyy / gh.llkk.cc 当时 DNS 失败或超时，故未收录（不可用的源只会拖慢每个文件的首次尝试）。
_RAW_TPL = 'https://raw.githubusercontent.com/{repo}/{commit}/{path}'
_RAW_TPL_REF = 'https://raw.githubusercontent.com/{repo}/{ref}/{path}'
FILE_SOURCES = (
    _RAW_TPL,
    'https://cdn.jsdelivr.net/gh/{repo}@{commit}/{path}',
    'https://fastly.jsdelivr.net/gh/{repo}@{commit}/{path}',
    'https://gcore.jsdelivr.net/gh/{repo}@{commit}/{path}',
    'https://testingcf.jsdelivr.net/gh/{repo}@{commit}/{path}',
    'https://cdn.jsdmirror.com/gh/{repo}@{commit}/{path}',
    'https://gh-proxy.com/' + _RAW_TPL,
    'https://hk.gh-proxy.com/' + _RAW_TPL,
    'https://edgeone.gh-proxy.com/' + _RAW_TPL,
    'https://ghproxy.net/' + _RAW_TPL,
)
INDEX_SOURCES = (
    _RAW_TPL_REF,
    'https://cdn.jsdelivr.net/gh/{repo}@{ref}/{path}',
    'https://fastly.jsdelivr.net/gh/{repo}@{ref}/{path}',
    'https://gcore.jsdelivr.net/gh/{repo}@{ref}/{path}',
    'https://testingcf.jsdelivr.net/gh/{repo}@{ref}/{path}',
    'https://cdn.jsdmirror.com/gh/{repo}@{ref}/{path}',
    'https://gh-proxy.com/' + _RAW_TPL_REF,
    'https://hk.gh-proxy.com/' + _RAW_TPL_REF,
    'https://edgeone.gh-proxy.com/' + _RAW_TPL_REF,
    'https://ghproxy.net/' + _RAW_TPL_REF,
)
USER_AGENT = 'ok-ww-cloud-incremental-updater'
TIMEOUT = 20
META_TIMEOUT = 8
SOURCE_PENALTY = 600  # 连不上的源 10 分钟内排到最后
DOWNLOAD_WORKERS = 6

NETWORK_ERRORS = (OSError, urllib.error.URLError, TimeoutError)

# 这几个是带缓存的 CDN：按分支取（releases.json）时会缓存最长 12 小时，
# 实测新版本推送后 releases.json 能少一条。所以取索引时让"不缓存"的入口排前面，
# 但它们对按 commit 取的文件（内容不可变）依然是又快又稳的首选。
CACHED_HOSTS = frozenset({
    'cdn.jsdelivr.net', 'fastly.jsdelivr.net', 'gcore.jsdelivr.net',
    'testingcf.jsdelivr.net', 'cdn.jsdmirror.com',
})

# jsDelivr 系（含代理它的 jsdmirror）对单文件有 20MB 上限，超了直接 403。
# 包里最大的 bin/nectarlink-sidecar.exe 就超了，2026-12-28 实测四个节点 + jsdmirror
# 全返 403，一个文件白等 5 次请求；所以按清单体积预先跳过它们，让大文件直接走
# raw / gh-proxy / ghproxy.net。体积未知时仍保留（多一个入口不亏）。
JSDELIVR_MAX_BYTES = 20 * 1024 * 1024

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


def _ordered(urls, fresh_first=False):
    """按"连不上 -> 实测延迟 -> 原顺序"排序。

    默认顺序仍是官方 raw → CDN → 国内中转；一旦某个源实测更慢（或连不上），
    后续请求自动换到快的入口。这样国内访问慢时不必让用户手动改配置。

    ``fresh_first=True`` 用于取**可变**文件（releases.json 按分支取）：把带缓存的
    CDN 排到不缓存的中转后面，避免新版本被 CDN 缓存挡住最长 12 小时。
    """
    now = time.monotonic()
    with _failed_lock:
        down = {h for h, at in _failed_hosts.items() if now - at < SOURCE_PENALTY}
    with _latency_lock:
        latency = dict(_source_latency)

    def sort_key(pair):
        index, url = pair
        host = _host(url)
        stale_cache = 1 if (fresh_first and host in CACHED_HOSTS) else 0
        return (int(host in down), stale_cache, latency.get(host, 1.0 + index * 0.01), index)

    return [url for _index, url in sorted(enumerate(urls), key=sort_key)]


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


def fetch_first(urls, parse, urlopen=None, timeout=META_TIMEOUT, fresh_first=False):
    """挨个试入口，返回第一个取到且 parse 通过的 (结果, url)。都不行抛 UpdateSourceError。"""
    errors = []
    for url in _ordered(urls, fresh_first=fresh_first):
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
    """取更新仓 main 分支的 releases.json（版本索引）。

    这是唯一"按分支取"的可变文件，所以走 fresh_first：优先不缓存的入口，
    免得新版本被 jsDelivr 的 12 小时缓存挡住（发版脚本同时会调 purge 刷 CDN）。
    """
    urls = [t.format(repo=repo, ref=INDEX_BRANCH, path=INDEX_FILE) for t in INDEX_SOURCES]
    return fetch_first(urls, _parse_index, urlopen=urlopen, fresh_first=True)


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


def _file_urls(commit, rel, repo=PAYLOAD_REPO, expected_size=None):
    """一个文件的候选入口；超大文件跳过 jsDelivr（那边的 20MB 硬限只会返 403）。"""
    path = urllib.parse.quote(rel, safe='/')
    size = expected_size or 0
    urls = []
    for template in FILE_SOURCES:
        if size >= JSDELIVR_MAX_BYTES and _host(template.format(
                repo='x', commit='x', path='x')) in CACHED_HOSTS:
            continue
        urls.append(template.format(repo=repo, commit=commit, path=path))
    return urls


def download_file(commit, rel, sha256, dest, urlopen=None, repo=PAYLOAD_REPO,
                  expected_size=None, progress=None):
    """从多源流式取单个文件，按 SHA256 校验后原子落到 dest。

    已存在且校验通过则跳过；失败源的半成品直接丢弃，不污染 dest。
    ``progress(done, total, note)`` 在每片数据落盘后回调，用于 UI 百分比。
    """
    if Path(dest).is_file() and iu.sha256_file(dest) == sha256:
        _report_progress(progress, expected_size or 0, expected_size or 0, '已存在')
        return  # 上次下到一半留下的，已校验正确直接用
    urls = _file_urls(commit, rel, repo=repo, expected_size=expected_size)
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

    返回 (plan, plan_path)，只负责下载与写 plan；拷助手脚本和启动由调用方做
    （见 ``start_incremental_update``）。``urlopen`` 可注入用于离线测试；
    ``entry``/``index`` 可注入避免联网。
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
    # 旧版本的清单会把有问题的更新器覆盖回来（跨盘 os.replace / 重启没有降级）。
    # 本机已经是修复后的更新器时，目标清单仍指向这些旧哈希就保留本机版本。
    for rel in list(plan.get('download') or []):
        if rel in BUGGY_UPDATER_SHAS:
            target_sha = manifest['files'][rel]['sha256']
            local_path = Path(app_root) / rel
            try:
                local_sha = iu.sha256_file(local_path) if local_path.is_file() else ''
            except OSError:
                local_sha = ''
            if target_sha in BUGGY_UPDATER_SHAS[rel] and local_sha and local_sha not in BUGGY_UPDATER_SHAS[rel]:
                plan['download'].remove(rel)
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
        # 下载时已校验，但暂存文件在替换前还要在本机躺一会儿（杀毒/同步盘可能动它），
        # 助手换文件前拿这份再核一次，不一致就整批不动。
        'hashes': {rel: manifest['files'][rel]['sha256'] for rel in download},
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


def _legacy_staging_root():
    base = os.environ.get('APPDATA') or str(Path.home() / 'AppData' / 'Roaming')
    return Path(base) / 'ok-ww-custom' / 'update_stage'


def staging_root(root=None):
    """增量暂存目录优先放安装盘（working 的同级 update_stage）。

    旧版固定放 %APPDATA%：程序装在 D 盘时暂存区在 C 盘，换文件 os.replace
    跨盘直接 WinError 17，整批回滚。放同盘既能原子替换，也不会再跨盘失败。
    安装目录不可写时才退回旧位置。
    """
    override = os.environ.get('OKWW_UPDATE_STAGE_DIR')
    if override:
        return Path(override)
    root = Path(root) if root else app_root()
    candidate = root.parent / 'update_stage'
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        probe = candidate / '.write_test'
        probe.write_text('ok', encoding='utf-8')
        probe.unlink()
        return candidate
    except OSError:
        return _legacy_staging_root()


def helper_script_path():
    """助手脚本在源码树中的位置（会被拷到 staging 再运行）。"""
    return Path(__file__).with_name('apply_update_helper.py')


HELPER_STATE = 'helper.state'
HELPER_START_TIMEOUT = 10.0


def helper_state_path(stage_dir):
    return Path(stage_dir) / HELPER_STATE


def read_helper_state(stage_dir):
    """助手写在 stage 里的状态；没有/坏了都返回 None。"""
    try:
        return json.loads(helper_state_path(stage_dir).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def wait_helper_started(stage_dir, timeout=HELPER_START_TIMEOUT):
    """等助手写出第一份状态。

    等不到 = 助手进程根本没起来（被杀软/权限策略拦、pythonw 缺失等），
    这时绝不能说「更新成功」。
    """
    deadline = time.monotonic() + float(timeout)
    while time.monotonic() < deadline:
        state = read_helper_state(stage_dir)
        if state:
            return state
        time.sleep(0.1)
    return None


def last_update_result(staging_root_dir=None, consume=True):
    """上一次增量更新的结局：applied / rolled_back / abandoned。

    启动时读一次并把标记清掉，这样「上次到底换没换文件」不用去翻日志也看得见。
    同时看新位置（安装盘 update_stage）和旧位置（%APPDATA%），取时间最新的一条。
    """
    roots = ([Path(staging_root_dir)] if staging_root_dir
             else [staging_root(), _legacy_staging_root()])
    latest = None
    for base in roots:
        if not base.is_dir():
            continue
        for plan_file in base.glob('*/plan.json'):
            state = read_helper_state(plan_file.parent)
            if not state or state.get('state') not in ('applied', 'rolled_back', 'abandoned'):
                continue
            stamp = str(state.get('at') or '')
            if latest is None or stamp > latest[0]:
                latest = (stamp, state, plan_file.parent)
    if latest is None:
        return None
    _, state, folder = latest
    if consume:
        try:
            helper_state_path(folder).unlink()
        except OSError:
            pass
    return state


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
        try:
            spawn_helper(plan_path, helper)
        except OSError as error:
            raise UpdateSourceError(f'换文件助手启动失败：{error}') from error
        if wait_helper_started(plan_path.parent) is None:
            raise UpdateSourceError(
                '换文件助手没有起来（多半被杀毒软件或权限策略拦下），这次更新没有落地。'
                '可以改用网盘下载整包，或重启后再试一次。')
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
