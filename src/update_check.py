"""定制版自动更新检查：解析 GitHub Releases，判断是否有新版本，给出网盘下载地址。

设计要点
--------
* 只读取公开 GitHub Releases API（Jn6661314/ok-ww-cloud），不下载、不执行任何远端内容。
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
USER_AGENT = 'ok-ww-cloud-update-check'

# 内置兜底：release 正文里解析不到时使用（这两个分享链接是长期的，传新文件不换链接）。
FALLBACK_QUARK_URL = 'https://pan.quark.cn/s/af01698e3241'
FALLBACK_BAIDU_URL = 'https://pan.baidu.com/s/1faot6HdV_PhcGAKEdNrohQ?pwd=9r4l'
DOWNLOADS = (
    ('quark', '夸克网盘', FALLBACK_QUARK_URL),
    ('baidu', '百度网盘', FALLBACK_BAIDU_URL),
)

# 定制版当前版本。发布新版本时改这里（与 git tag / releases/<tag>.md 保持一致）。
CURRENT_VERSION = 'v1.10.20'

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
        if kind and kind not in found:
            found[kind] = url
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


def fetch_latest(api_url=API_URL, urlopen=None, timeout=REQUEST_TIMEOUT_SECONDS):
    """请求 GitHub releases/latest 并解析。``urlopen`` 可注入用于测试。"""
    opener = urlopen or urllib.request.urlopen
    request = urllib.request.Request(api_url, headers={
        'User-Agent': USER_AGENT,
        'Accept': 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28',
    })
    try:
        with opener(request, timeout=timeout) as response:
            payload = response.read().decode('utf-8')
    except urllib.error.HTTPError as error:
        raise UpdateCheckError(f'GitHub 返回 HTTP {error.code}') from error
    except (urllib.error.URLError, OSError, TimeoutError) as error:
        raise UpdateCheckError(f'无法连接 GitHub：{error}') from error
    try:
        data = json.loads(payload)
    except (ValueError, UnicodeDecodeError) as error:
        raise UpdateCheckError('GitHub 返回的内容无法解析') from error
    return parse_release(data)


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


def check(force=False, api_url=API_URL, urlopen=None, path=None, now=None, current=None):
    """完整检查流程：优先用缓存，失败或未命中再请求 GitHub。

    返回 ``(release_or_None, error_message_or_None, from_cache: bool)``。
    """
    cached = load_cached(path=path, now=now)
    if cached is not None and not force:
        return cached, None, True
    try:
        release = fetch_latest(api_url=api_url, urlopen=urlopen)
    except UpdateCheckError as error:
        # 网络失败但有缓存时仍展示缓存，只是附带错误提示。
        if cached is not None:
            return cached, str(error), True
        return None, str(error), False
    save_cached(release, path=path, now=now)
    return release, None, False


def has_update(release, current=None):
    """是否为可提示的新版本；None/无法比较时返回 False。"""
    return bool(release and is_newer(release.version, current))
