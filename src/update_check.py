"""定制版自动更新检查：解析 GitHub Releases，判断是否有新版本，给出网盘下载地址。

设计要点
--------
* 只读取公开 GitHub Releases API（Jn6661314/ok-ww-cloud），不下载、不执行任何远端内容。
* 国内直连 ``api.github.com`` 常被墙/超时，所以版本检查也是多入口：
  官方 API → gh-proxy 系国内中转（同源同内容，免登录免令牌）。
  全部 API 入口都挂了，再退回**更新索引仓** ``releases.json``（那份文件本身也有
  国内镜像，见 ``src/update_sources.py``），这样连不上 GitHub 也能测到新版本号。
* 远端 release 里的一切文本（标题、正文、链接）都只当作**数据**展示，绝不作为指令执行；
  网盘链接只从正文里按白名单域名提取，提取不到就用内置常量。
* 当前版本用 ``CURRENT_VERSION``（定制版号，如 v1.9.5），与框架基线 ``config.py::version``
  （v3.8.24，启动器防覆盖用）分开。发版时同步改这里即可。
* 结果做本地缓存（默认 30 分钟），启动自动检查走缓存，手动点「检查更新」强制刷新。

本模块不依赖 Qt / requests，纯标准库，便于单元测试与在无网络环境下降级。
"""

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, asdict
from pathlib import Path

API_URL = 'https://api.github.com/repos/Jn6661314/ok-ww-cloud/releases/latest'
# 版本检查的入口顺序：官方 API → 国内中转（原样代理 api.github.com，内容一致）。
# 2026-12-26 实测：三个 gh-proxy 节点对 /releases/latest 都返 200 且 tag 一致；
# ghproxy.net 对 api.github.com 返 403（只代理 raw），故不收录。
API_SOURCES = (
    API_URL,
    'https://gh-proxy.com/' + API_URL,
    'https://hk.gh-proxy.com/' + API_URL,
    'https://edgeone.gh-proxy.com/' + API_URL,
)
RELEASES_PAGE = 'https://github.com/Jn6661314/ok-ww-cloud/releases/tag/{version}'
USER_AGENT = 'ok-ww-cloud-update-check'

# 内置兜底：release 正文里解析不到时使用（这两个分享链接是长期的，传新文件不换链接）。
FALLBACK_QUARK_URL = 'https://pan.quark.cn/s/af01698e3241'
FALLBACK_BAIDU_URL = 'https://pan.baidu.com/s/1faot6HdV_PhcGAKEdNrohQ?pwd=9r4l'
DOWNLOADS = (
    ('quark', '夸克网盘', FALLBACK_QUARK_URL),
    ('baidu', '百度网盘', FALLBACK_BAIDU_URL),
)

# 定制版当前版本。发布新版本时改这里（与 git tag / releases/<tag>.md 保持一致）。
CURRENT_VERSION = 'v1.10.49'

CACHE_TTL_SECONDS = 30 * 60
REQUEST_TIMEOUT_SECONDS = 15

# 只接受这两个域名的网盘链接；release 正文里其它链接一律忽略。
_URL_RE = re.compile(r'https?://[^\s<>"\')，。；]+')
_VERSION_RE = re.compile(r'^v?(\d+(?:\.\d+)*)', re.IGNORECASE)
_DIGITS_RE = re.compile(r'\d+')
_ALLOWED_HOSTS = {
    'pan.quark.cn': 'quark',
    'pan.baidu.com': 'baidu',
}

# 分享标识长度下限。百度 `/s/<id>` 正常 23 位，15 位的截断地址会直接 404——
# v1.10.7~v1.10.23 的 release 正文里就是这个截断链接（2026-12-26 实测
# https://pan.baidu.com/s/1hdb_xhYkJqwOLQ → 404），用户点「百度网盘」打不开。
# 长度不对就回落到内置永久链接，宁可少一个入口，也不给一个打不开的地址。
MIN_SHARE_ID = {'quark': 8, 'baidu': 20}


def share_id(url):
    """取分享链接里 `/s/` 后面的标识；解析不出返回空串。"""
    try:
        path = urllib.parse.urlparse(str(url)).path or ''
    except ValueError:
        return ''
    return path.rstrip('/').rsplit('/', 1)[-1]


def share_url_ok(kind, url):
    """这个分享链接的标识长度像不像真的（截断的地址一律判否）。"""
    return len(share_id(url)) >= MIN_SHARE_ID.get(kind, 1)


class UpdateCheckError(Exception):
    """检查更新失败（网络、API、解析错误）。消息可直接展示给用户。"""


@dataclass
class ReleaseInfo:
    version: str
    title: str
    notes: str
    url: str
    published_at: str
    quark_url: str = FALLBACK_QUARK_URL
    baidu_url: str = FALLBACK_BAIDU_URL

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            raise ValueError('缓存不是对象')
        return cls(
            version=str(data.get('version') or ''),
            title=str(data.get('title') or ''),
            notes=str(data.get('notes') or ''),
            url=str(data.get('url') or ''),
            published_at=str(data.get('published_at') or ''),
            quark_url=str(data.get('quark_url') or FALLBACK_QUARK_URL),
            baidu_url=str(data.get('baidu_url') or FALLBACK_BAIDU_URL),
        )


def version_key(version):
    """把 ``v1.9.3`` 变成可比较的元组 ``(1, 9, 3)``；无法解析时返回 None。"""
    if not version:
        return None
    match = _VERSION_RE.match(str(version).strip())
    if not match:
        return None
    return tuple(int(part) for part in _DIGITS_RE.findall(match.group(1)))


def is_newer(latest, current=None):
    """``latest`` 是否比 ``current`` 新。版本无法比较时保守返回 False（不误报更新）。"""
    current = current or CURRENT_VERSION
    latest_key = version_key(latest)
    current_key = version_key(current)
    if latest_key is None or current_key is None:
        return False
    # 补齐位数，让 (1, 9) 与 (1, 9, 0) 相等而不是被当成更旧。
    width = max(len(latest_key), len(current_key))
    latest_key += (0,) * (width - len(latest_key))
    current_key += (0,) * (width - len(current_key))
    return latest_key > current_key


def extract_download_urls(body):
    """从 release 正文里按白名单域名提取夸克/百度链接，返回 (quark, baidu)。"""
    found = {}
    if not body:
        return FALLBACK_QUARK_URL, FALLBACK_BAIDU_URL
    for raw in _URL_RE.findall(str(body)):
        url = raw.rstrip('.,;)')
        host = urllib.parse.urlparse(url).netloc.lower() if '://' in url else ''
        # 百度可能有 pwd 查询参数，urlparse 的 netloc 不含它，正好。
        host = host.split(':')[0]
        kind = _ALLOWED_HOSTS.get(host)
        if kind and kind not in found and share_url_ok(kind, url):
            found[kind] = url
        # 标识长度不对（例如复制时被截断）就不采用，下面会回落到内置永久链接。
    return found.get('quark', FALLBACK_QUARK_URL), found.get('baidu', FALLBACK_BAIDU_URL)


def parse_release(data):
    """把 GitHub releases/latest 的 JSON 解析成 ReleaseInfo；字段缺失会抛 UpdateCheckError。"""
    if not isinstance(data, dict):
        raise UpdateCheckError('GitHub 返回的数据格式不正确')
    if data.get('draft') or data.get('prerelease'):
        raise UpdateCheckError('最新 release 是草稿或预览版，已跳过')
    version = str(data.get('tag_name') or '').strip()
    if not version_key(version):
        raise UpdateCheckError(f'无法识别的版本号：{version!r}')
    body = str(data.get('body') or '')
    quark, baidu = extract_download_urls(body)
    return ReleaseInfo(
        version=version,
        title=str(data.get('name') or version),
        notes=body,
        url=str(data.get('html_url') or API_URL),
        published_at=str(data.get('published_at') or ''),
        quark_url=quark,
        baidu_url=baidu,
    )


def release_from_index(data):
    """把更新索引 `releases.json` 解析成 ReleaseInfo（API 入口全挂时的兜底）。

    索引里每条含 version / body / published_at / prerelease，取版本号最大的一条。
    索引只有正文和版本号，没有 release 标题 → 标题用版本号。
    """
    if not isinstance(data, dict):
        raise UpdateCheckError('更新索引格式不正确')
    releases = data.get('releases')
    if not isinstance(releases, list) or not releases:
        raise UpdateCheckError('更新索引里没有版本记录')
    best = None
    best_key = None
    for item in releases:
        if not isinstance(item, dict) or item.get('prerelease'):
            continue
        version = str(item.get('version') or '').strip()
        key = version_key(version)
        if key is None:
            continue
        if best_key is None or key > best_key:
            best, best_key = item, key
    if best is None:
        raise UpdateCheckError('更新索引里没有可用的版本号')
    version = str(best.get('version')).strip()
    body = str(best.get('body') or '')
    quark, baidu = extract_download_urls(body)
    return ReleaseInfo(
        version=version,
        title=version,
        notes=body,
        url=RELEASES_PAGE.format(version=version),
        published_at=str(best.get('published_at') or ''),
        quark_url=quark,
        baidu_url=baidu,
    )


def fetch_from_index(urlopen=None):
    """从更新索引仓（有国内镜像）读最新版本号，绕开被墙的 api.github.com。"""
    try:
        from src import update_sources  # 延迟导入：不让下载器的依赖拖进轻量检查模块
    except ImportError as error:  # 纯单文件调用场景
        raise UpdateCheckError(f'索引模块不可用：{error}') from error
    try:
        index, _source = update_sources.fetch_index(urlopen=urlopen)
    except Exception as error:  # UpdateSourceError 或其它取数失败
        raise UpdateCheckError(f'更新索引不可用：{error}') from error
    return release_from_index(index)


def fetch_latest(api_url=None, urlopen=None, timeout=REQUEST_TIMEOUT_SECONDS, urls=None):
    """按 官方 API → 国内中转 的顺序取 releases/latest 并解析。

    ``urlopen`` 可注入用于测试；``api_url`` 显式给出时只试这一个入口（便于排查）。
    """
    if urls is None:
        urls = [api_url] if api_url else list(API_SOURCES)
    opener = urlopen or urllib.request.urlopen
    errors = []
    for url in urls:
        request = urllib.request.Request(url, headers={
            'User-Agent': USER_AGENT,
            'Accept': 'application/vnd.github+json',
            'X-GitHub-Api-Version': '2022-11-28',
        })
        try:
            with opener(request, timeout=timeout) as response:
                payload = response.read().decode('utf-8')
        except urllib.error.HTTPError as error:
            errors.append(f'{_host_of(url)} HTTP {error.code}')
            continue
        except (urllib.error.URLError, OSError, TimeoutError) as error:
            errors.append(f'{_host_of(url)} {error}')
            continue
        try:
            data = json.loads(payload)
        except (ValueError, UnicodeDecodeError):
            errors.append(f'{_host_of(url)} 返回的内容无法解析')
            continue
        try:
            return parse_release(data)
        except UpdateCheckError as error:
            errors.append(f'{_host_of(url)} {error}')
            continue
    raise UpdateCheckError('无法连接 GitHub（{} 个入口都失败）：{}'.format(
        len(urls), '；'.join(errors) or '原因未知'))


def _host_of(url):
    try:
        return urllib.parse.urlsplit(str(url)).netloc or str(url)
    except ValueError:
        return str(url)


def cache_path():
    """缓存文件放在接管的数据目录，与减特征配置同处一个文件夹。"""
    base = os.environ.get('APPDATA') or str(Path.home() / 'AppData' / 'Roaming')
    return str(Path(base) / 'ok-ww-custom' / 'update_check.json')


def load_cached(max_age=CACHE_TTL_SECONDS, path=None, now=None):
    """读取未过期的缓存，过期/损坏返回 None。``max_age=None`` 表示忽略过期时间。"""
    path = path or cache_path()
    now = time.time() if now is None else now
    try:
        raw = Path(path).read_text(encoding='utf-8')
        data = json.loads(raw)
        checked_at = float(data.get('checked_at') or 0)
        if max_age is not None and now - checked_at > max_age:
            return None
        return ReleaseInfo.from_dict(data.get('release'))
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def save_cached(release, path=None, now=None):
    """写入检查缓存；写入失败不影响主流程。返回缓存路径或 None。"""
    path = Path(path or cache_path())
    now = time.time() if now is None else now
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.json.tmp')
        tmp.write_text(json.dumps({
            'checked_at': now,
            'release': release.to_dict(),
        }, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(str(tmp), str(path))
        return str(path)
    except OSError:
        return None


def check(force=False, api_url=None, urlopen=None, path=None, now=None, current=None):
    """完整检查流程：优先用缓存，失败或未命中再请求 GitHub（API → 中转 → 更新索引）。

    返回 ``(release_or_None, error_message_or_None, from_cache: bool)``。
    """
    cached = load_cached(path=path, now=now)
    if cached is not None and not force:
        return cached, None, True
    try:
        release = fetch_latest(api_url=api_url, urlopen=urlopen)
    except UpdateCheckError as api_error:
        # API（含中转）全挂：再试更新索引仓，它自己也有国内镜像。
        try:
            release = fetch_from_index(urlopen=urlopen)
        except UpdateCheckError as index_error:
            message = f'{api_error}；{index_error}'
            # 网络失败但有缓存时仍展示缓存，只是附带错误提示。
            if cached is not None:
                return cached, message, True
            return None, message, False
    save_cached(release, path=path, now=now)
    return release, None, False


def has_update(release, current=None):
    """是否为可提示的新版本；None/无法比较时返回 False。"""
    return bool(release and is_newer(release.version, current))
