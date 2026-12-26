"""增量更新的本地核心：生成文件清单、比对本地文件得出增量计划。

纯标准库，不依赖 Qt / requests，便于单元测试与无网络环境下降级。
本模块只做「算清单、比差异、校验路径」，不下载、不执行任何远端内容；
下载与换文件分别在 update_sources.py / apply_update_helper.py。

设计要点
--------
* manifest 格式与 Moore-king (OKWW-GB/coco-ww-GB) 对齐：
  ``{"format": 1, "version": "vX.Y.Z", "commit": "<40hex>", "files": {rel: {sha256, size}}}``
  这样未来若要复用其 update-index 索引格式也兼容。
* 落点是绿色包的 ``working/`` 目录（APP_ROOT）。清单里的路径是相对 working/ 的 posix 路径。
* 用户数据目录永不纳入清单、永不删除：configs/ data/ cache/ logs/ screenshots/ 等。
* 运行环境文件（requirements.txt / python 目录等）变了，在线更新补不了，提示整包。
* 路径安全：拒绝绝对路径、``..``、盘符、反斜杠、用户数据前缀。
"""

import hashlib
import os
import re
from pathlib import Path, PurePosixPath

MANIFEST_FORMAT = 1
_COMMIT_RE = re.compile(r'^[0-9a-f]{40}$')
_SHA256_RE = re.compile(r'^[0-9a-f]{64}$')
_SAFE_TAG_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]*$')
_VERSION_PREFIX_RE = re.compile(r'^v?(\d+(?:\.\d+)*)', re.IGNORECASE)
_DIGITS_RE = re.compile(r'\d+')


def version_key(version):
    """把 v1.9.5 变成可排序元组 (1,9,5)；无法解析返回 ()。与 update_check 一致。"""
    match = _VERSION_PREFIX_RE.match(str(version or '').strip())
    if not match:
        return ()
    return tuple(int(p) for p in _DIGITS_RE.findall(match.group(1)))

# 顶层排除：这些目录放用户数据 / 运行时缓存 / 构建产物，不进更新清单。
# 与打包脚本 _pack_v195.py 的 SKIP_TOP 保持一致。
EXCLUDE_TOP = frozenset({
    'configs', 'logs', 'cache', 'screenshots', 'data',
    '__pycache__', '.git', 'python', 'repo',
})
EXCLUDE_PARTS = frozenset({'__pycache__'})
EXCLUDE_SUFFIX = ('.pyc', '.pre-cloud')

# 用户数据：即使旧清单里有、新清单里没了，也不能删（用户改过/存了账号）。
USER_DATA_TOP = frozenset({'configs', 'data', 'cache', 'logs', 'screenshots'})
USER_DATA_FILES = frozenset({
    'config.py',  # 用户可能写了账号/设备配置，覆盖会丢设置
})

# 运行环境：这些文件的哈希与本地不一致时，禁止增量，提示下载整包。
# 我们绿色包把 Python 环境放在 python/（已整目录排除），这里主要防 requirements 变化。
RUNTIME_FILES = frozenset({'requirements.txt'})


class ManifestError(Exception):
    """清单格式 / 路径不安全 / 运行环境不匹配。消息可直接展示给用户。"""


def _is_excluded(rel):
    """rel 是 posix 相对路径，判断是否应排除在更新清单之外。"""
    parts = rel.split('/')
    if not parts or parts[0] in EXCLUDE_TOP:
        return True
    if any(part in EXCLUDE_PARTS for part in parts):
        return True
    if rel.endswith(EXCLUDE_SUFFIX):
        return True
    if '.old-' in rel:
        return True
    return False


def check_path(rel):
    """校验清单里的相对路径安全；不安全则抛 ManifestError。

    用户数据前缀（configs/ data/ 等）本身不是安全问题——清单里可以合法列出它们，
    但 plan_update 绝不下载/删除本地对应文件。这里只拒绝真正的越界与运行时目录。
    """
    if not isinstance(rel, str) or not rel:
        raise ManifestError(f'更新清单里有空路径')
    pure = PurePosixPath(rel)
    if (rel != str(pure) or pure.is_absolute() or '..' in pure.parts
            or ':' in rel or '\\' in rel or rel.startswith('/')):
        raise ManifestError(f'更新清单里有不安全的路径: {rel!r}')
    # 运行时 / 构建目录永不接受（python 环境、repo、__pycache__、构建残留）。
    parts = rel.split('/')
    if parts[0] in ('python', 'repo', '.git') or '__pycache__' in parts:
        raise ManifestError(f'更新清单里有受保护的运行时路径: {rel!r}')
    if rel.endswith(EXCLUDE_SUFFIX) or '.old-' in rel:
        raise ManifestError(f'更新清单里有受保护的运行时路径: {rel!r}')
    return rel


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    """流式计算文件 SHA256；文件不存在返回 None。"""
    path = Path(path)
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with open(path, 'rb') as file:
        for chunk in iter(lambda: file.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_file_lf(path):
    """把 CRLF 归一化成 LF 后算 SHA256（流式，跨块边界安全）。"""
    path = Path(path)
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    carry = b''
    with open(path, 'rb') as file:
        while True:
            chunk = file.read(1 << 20)
            if not chunk:
                break
            data = carry + chunk
            if data.endswith(b'\r'):
                carry = b'\r'
                data = data[:-1]
            else:
                carry = b''
            digest.update(data.replace(b'\r\n', b'\n'))
    if carry:
        digest.update(carry)
    return digest.hexdigest()


def local_matches(root, rel, sha256):
    """本地文件内容是否等于清单哈希（容忍 Windows 包的 CRLF 换行）。

    清单按仓库 blob（LF）算；绿色包在 Windows 上解出来的文本是 CRLF，
    只比原始哈希会把用户没改过的文件全当成"变了"，一次更新得重下整个清单。
    所以原哈希不中时再用 LF 归一化哈希比一次。
    """
    path = Path(root) / rel
    if not path.is_file():
        return False
    if sha256_file(path) == sha256:
        return True
    return sha256_file_lf(path) == sha256


def build_manifest_from_dir(root, version, commit=''):
    """扫描目录生成清单（测试 / 本地校验用）。

    ``commit`` 允许为空（本地清单不引用远端提交）；发版清单由 git archive 生成时填 40 位提交号。
    返回与 Moore-king 对齐的 manifest dict。
    """
    root = Path(root)
    files = {}
    for path in sorted(root.rglob('*')):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if _is_excluded(rel):
            continue
        data = path.read_bytes()
        files[rel] = {'sha256': sha256_bytes(data), 'size': len(data)}
    return {'format': MANIFEST_FORMAT, 'version': str(version),
            'commit': str(commit), 'files': files}


def build_manifest_from_archive(tar_path, version, commit):
    """从 git archive 的 tar 生成清单（发版用，保证与提交内容一致）。"""
    import tarfile
    files = {}
    with tarfile.open(tar_path, 'r:*') as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            rel = member.name
            if rel.startswith('./'):
                rel = rel[2:]
            if _is_excluded(rel):
                continue
            extracted = tf.extractfile(member)
            if extracted is None:
                continue
            data = extracted.read()
            files[rel] = {'sha256': sha256_bytes(data), 'size': len(data)}
    return {'format': MANIFEST_FORMAT, 'version': str(version),
            'commit': str(commit), 'files': files}


def check_manifest(manifest, expected_version=None, require_commit=False):
    """校验清单结构 / 路径 / 哈希格式；失败抛 ManifestError，成功返回 manifest。"""
    if not isinstance(manifest, dict):
        raise ManifestError('更新清单格式不对')
    files = manifest.get('files')
    version = manifest.get('version')
    if (manifest.get('format') != MANIFEST_FORMAT or not isinstance(files, dict)
            or not isinstance(version, str) or not version):
        raise ManifestError('更新清单格式不对')
    if expected_version is not None and version != expected_version:
        raise ManifestError(f'更新清单版本不符: {version!r} != {expected_version!r}')
    commit = str(manifest.get('commit') or '')
    if require_commit and not _COMMIT_RE.fullmatch(commit):
        raise ManifestError('更新清单的提交号不对')
    elif commit and not _COMMIT_RE.fullmatch(commit):
        raise ManifestError('更新清单的提交号不对')
    for rel, info in files.items():
        check_path(rel)
        if (not isinstance(info, dict) or not _SHA256_RE.fullmatch(str(info.get('sha256', '')))
                or not isinstance(info.get('size'), int) or info['size'] < 0):
            raise ManifestError(f'更新清单里 {rel} 的校验信息不对')
    return manifest


def _local_sha(root, rel):
    """本地文件哈希；不存在返回 None。"""
    return sha256_file(root / rel)


def plan_update(target, root, old=None):
    """比对目标清单与本地文件，得出增量计划。

    ``target`` 是目标版本清单（已 check_manifest）；``old`` 是当前版本清单（可能为 None）。
    返回 ``{'download': [...], 'delete': [...]}``，两项都是相对路径的有序列表。

    规则：
    * 目标清单里每个文件，本地哈希不同（或不存在）→ 下载；只差 CRLF/LF 换行视为相同，
      免得 Windows 绿色包的用户把自己没改过的文件全重下一遍；
    * 用户数据（configs/ 等 + USER_DATA_FILES）跳过下载与删除；
    * 运行环境文件（RUNTIME_FILES）本地不一致 → 抛错，提示整包；
    * 旧清单里有、目标清单里没有的文件，且本地哈希仍等于旧清单（用户没改过）→ 删除；
      用户改过的残留文件一律保留。
    """
    check_manifest(target)
    root = Path(root)
    target_files = target['files']
    old_files = (old or {}).get('files') or {}

    # 运行环境一致性：不一致就不能增量。
    for rel in RUNTIME_FILES:
        want = (target_files.get(rel) or {}).get('sha256')
        if want and not local_matches(root, rel, want):
            raise ManifestError(
                f'运行环境文件 {rel} 变了，在线增量更新补不了，请下载完整安装包')

    download = []
    for rel, info in sorted(target_files.items()):
        if _is_user_data(rel):
            continue
        if local_matches(root, rel, info['sha256']):
            continue
        download.append(rel)

    delete = []
    for rel, info in sorted(old_files.items()):
        if rel in target_files or _is_user_data(rel):
            continue
        # 只删用户没改过（本地哈希仍等于旧清单）的文件
        if local_matches(root, rel, info.get('sha256')):
            delete.append(rel)

    return {'download': download, 'delete': delete}


def _is_user_data(rel):
    parts = rel.split('/')
    if parts and parts[0] in USER_DATA_TOP:
        return True
    return rel in USER_DATA_FILES


def has_changes(plan):
    return bool(plan.get('download') or plan.get('delete'))


def merge_base_manifest(base_manifest, overlay_manifest, version=None, commit=None):
    """把定制层清单叠加到官方基线清单上（发版工具用，可选）。

    基线是 working/ 全量文件，overlay 只覆盖我们改过的路径；相同路径以 overlay 为准。
    """
    files = dict((base_manifest or {}).get('files') or {})
    files.update((overlay_manifest or {}).get('files') or {})
    return {
        'format': MANIFEST_FORMAT,
        'version': version or (overlay_manifest or {}).get('version', ''),
        'commit': commit or (overlay_manifest or {}).get('commit', ''),
        'files': files,
    }
