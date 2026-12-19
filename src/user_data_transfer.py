"""一键导出 / 导入用户配置（账号登录态、多账号配置、键位校准等）。

为什么需要
----------
发布的绿色包**故意不含**任何登录态（Cookie、账号配置、键位校准）——这是隐私要求。
所以换新版本目录后，新包看到的是"全新安装"，必须把旧目录的用户数据迁过去。
本模块把这件事做成程序内的一键按钮。

识别范围（多位置 + 老布局兼容）
--------------------------------
用户数据在不同版本/安装方式下存放位置不同，导出时**同时扫描**两处并合并：

  working/                         (当前程序 cwd，新版布局)
    configs/**                     任务配置、多账号配置、键位校准、工坊缓存
    cache/playwright/**            Chrome/Edge profile —— Cookie 真正所在
    data/cloud_profiles/**         各账号独立 profile
    cloud_profiles/**              旧位置

  <app 根>/  (= working.parent，老安装布局)
    configs/** / cache/playwright/**
    cache_playwright/**            老名字（下划线，非 cache/playwright）
    cloud_profiles/**
    MultiAccountConfig.json / MultiAccountDailyTask.json / cloud_browser.json
                                   老布局直接放根目录的 JSON

zip 内部统一用 **相对 working 的规范路径** 存放（configs/、cache/playwright/、
data/cloud_profiles/）。导入时按规范路径还原，并兼容早期版本的 zip：
  - manifest v1/v2 都能读；
  - 老包里的 cache_playwright/、cloud_profiles/、根目录 JSON 会映射到规范位置。

被浏览器锁定的文件（Cookies/Sessions/BrowserMetrics 等，WinError 32/13）
逐文件跳过并记录到 skipped，不中断整个导出/导入。

本模块只读/写用户数据文件，**不读文件内容、不联网、不上传**，隐私安全。
"""

from __future__ import annotations

import datetime
import json
import shutil
import zipfile
from pathlib import Path

# 规范路径（zip 内部 / 导入目标，均相对 working）
COPY_DIRS = (
    'configs',
    'cache/playwright',
    'data/cloud_profiles',
    'cloud_profiles',
)

# 老布局别名 -> 规范路径。扫描 working 和 app 根时按这些别名识别。
# 元组顺序：(实际目录相对根的路径, zip 内的规范前缀)
SCAN_SPECS = (
    ('configs', 'configs'),
    ('cache/playwright', 'cache/playwright'),
    ('cache_playwright', 'cache/playwright'),   # 老名字
    ('data/cloud_profiles', 'data/cloud_profiles'),
    ('cloud_profiles', 'cloud_profiles'),
)
# app 根目录下直接放的老 JSON -> 归到 configs/ 下
ROOT_JSON_TO_CONFIGS = (
    'MultiAccountConfig.json',
    'MultiAccountDailyTask.json',
    'cloud_browser.json',
)

MANIFEST_NAME = 'userdata-manifest.json'


def _scan_sources(working: Path) -> list[tuple[Path, str]]:
    """扫描 working 和其上级 app 根，返回 [(实际文件, zip 内规范相对路径), ...]。

    同一规范路径若两处都有，以 working 为准（较新），app 根的同名文件跳过。
    """
    working = Path(working).resolve()
    roots = [working]
    if working.parent != working:
        roots.append(working.parent)  # app 根（老布局）

    seen: set[str] = set()
    out: list[tuple[Path, str]] = []
    for root in roots:
        for actual, canon_prefix in SCAN_SPECS:
            base = root / actual
            if not base.is_dir():
                continue
            for path in sorted(base.rglob('*')):
                if not path.is_file():
                    continue
                arcname = f'{canon_prefix}/{path.relative_to(base).as_posix()}'
                if arcname in seen:
                    continue  # working 优先
                seen.add(arcname)
                out.append((path, arcname))
        # app 根直接放的 JSON -> configs/
        if root != working:
            for name in ROOT_JSON_TO_CONFIGS:
                src = root / name
                if src.is_file():
                    arcname = f'configs/{name}'
                    if arcname not in seen:
                        seen.add(arcname)
                        out.append((src, arcname))
    return out


def export_config(working: Path, archive_path: Path, *, progress=None) -> dict:
    """把 working + app 根的用户数据导出成 zip（多位置识别 + 老布局兼容）。

    返回 {'files', 'bytes', 'dirs', 'archive', 'skipped', 'sources'}。
    ``progress(message)`` 可选，用于 UI 显示进度。
    """
    working = Path(working)
    archive_path = Path(archive_path)
    if not working.is_dir():
        raise ValueError(f'working 目录不存在: {working}')
    archive_path.parent.mkdir(parents=True, exist_ok=True)

    sources = _scan_sources(working)
    # dirs 用规范路径（与老版一致），从 arcname 归入最长匹配的规范目录
    canon_dirs = ('cache/playwright', 'data/cloud_profiles', 'configs', 'cloud_profiles')
    dirs = []
    for _path, arcname in sources:
        matched = next((d for d in canon_dirs if arcname == d or arcname.startswith(d + '/')), None)
        if matched and matched not in dirs:
            dirs.append(matched)

    files = 0
    total = 0
    skipped = []
    tmp_path = archive_path.with_suffix('.zip.tmp')
    with zipfile.ZipFile(tmp_path, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path, arcname in sources:
            try:
                with path.open('rb') as src, zf.open(arcname, 'w') as dst:
                    shutil.copyfileobj(src, dst)
                files += 1
                total += path.stat().st_size
            except OSError as exc:
                # 浏览器锁定的文件（WinError 13/32）跳过，不中断整个导出
                skipped.append(f'{arcname} ({exc.strerror or exc})')
        manifest = {
            # 保持 version=1：新增的 skipped/sources 字段是向下兼容的，老版导入忽略即可
            'version': 1,
            'created_at': datetime.datetime.now().isoformat(timespec='seconds'),
            'dirs': dirs,
            'files': files,
            'bytes': total,
            'skipped': skipped,
            'sources': ['working', 'app_root'],
        }
        zf.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2))
    tmp_path.replace(archive_path)

    if progress:
        progress(f'已导出 {files} 个文件' + (f'，跳过 {len(skipped)} 个被占用文件' if skipped else ''))
    return {
        'files': files,
        'bytes': total,
        'dirs': dirs,
        'archive': str(archive_path),
        'skipped': skipped,
        'sources': ['working', 'app_root'],
    }


def inspect_archive(archive_path: Path) -> dict:
    """读取 zip 里的 manifest，用于导入前预览。不解压、不修改任何东西。

    兼容老备份：无 manifest 时按 zip 内文件推断 dirs（老包可能 manifest 缺失或极简）。
    """
    archive_path = Path(archive_path)
    if not archive_path.is_file():
        raise ValueError(f'导出文件不存在: {archive_path}')
    with zipfile.ZipFile(archive_path, 'r') as zf:
        names = zf.namelist()
        try:
            data = json.loads(zf.read(MANIFEST_NAME).decode('utf-8'))
        except (KeyError, ValueError):
            # 老备份兜底：从 zip 成员推断规范目录
            data = None
        if not isinstance(data, dict) or not data.get('dirs'):
            dirs = []
            for n in names:
                if n == MANIFEST_NAME or '/' not in n:
                    continue
                prefix = n.split('/', 1)[0]
                canon = _canon_prefix(prefix)
                if canon and canon not in dirs:
                    dirs.append(canon)
            if not dirs:
                raise ValueError('这不是有效的 ok-ww 配置导出包（缺少清单）')
            data = {'version': 0, 'dirs': dirs, 'files': len(names) - 1, 'bytes': 0,
                    'legacy': True}
    return data


def _canon_prefix(prefix: str) -> str | None:
    """把老布局的顶层目录名映射到规范前缀。"""
    mapping = {
        'configs': 'configs',
        'cache': 'cache/playwright',
        'cache_playwright': 'cache/playwright',
        'data': 'data/cloud_profiles',
        'cloud_profiles': 'cloud_profiles',
    }
    return mapping.get(prefix)


def _canon_member(name: str) -> str:
    """把 zip 成员名（可能老布局）映射到规范相对 working 路径。"""
    parts = Path(name).parts
    if not parts:
        return ''
    prefix = parts[0]
    if prefix == 'configs':
        return name
    if prefix == 'cache_playwright':
        return 'cache/playwright/' + '/'.join(parts[1:])
    if prefix == 'cache' and len(parts) >= 2 and parts[1] == 'playwright':
        return name
    if prefix == 'cloud_profiles':
        return name
    if prefix == 'data':
        return name
    # 根目录的老 JSON -> configs/
    if len(parts) == 1 and parts[0] in ROOT_JSON_TO_CONFIGS:
        return f'configs/{parts[0]}'
    return name  # 其余原样（安全校验在 import 里做）


def import_config(working: Path, archive_path: Path, *, progress=None) -> dict:
    """从 zip 覆盖式还原用户数据，覆盖前先备份目标现有数据。

    兼容老备份（manifest v0/v1/v2、cache_playwright、根目录 JSON）。
    返回 {'files', 'backup', 'dirs', 'skipped'}。
    """
    working = Path(working)
    archive_path = Path(archive_path)
    if not working.is_dir():
        raise ValueError(f'working 目录不存在: {working}')
    info = inspect_archive(archive_path)

    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    backup_root = working.parent / f'_userdata_backup_{stamp}'

    # 先备份目标里将被覆盖的目录（逐文件，被占用的跳过不中断）
    skipped = []
    for rel in info['dirs']:
        target = working / rel
        if not target.exists():
            continue
        keeper = backup_root / rel
        keeper.parent.mkdir(parents=True, exist_ok=True)
        if target.is_dir():
            for path in target.rglob('*'):
                if not path.is_file():
                    continue
                dst = keeper / path.relative_to(target)
                dst.parent.mkdir(parents=True, exist_ok=True)
                try:
                    shutil.copy2(path, dst)
                except OSError as exc:
                    skipped.append(f'{path.relative_to(working).as_posix()} (备份: {exc.strerror or exc})')
        else:
            try:
                shutil.copy2(target, keeper)
            except OSError as exc:
                skipped.append(f'{rel} (备份: {exc.strerror or exc})')
        if progress:
            progress(f'已备份 {rel}')

    # 覆盖式解压（不删除目标里多余的旧文件，避免误删用户数据）。
    files = 0
    with zipfile.ZipFile(archive_path, 'r') as zf:
        for member in zf.infolist():
            if member.is_dir() or member.filename == MANIFEST_NAME:
                continue
            # 先做路径穿越校验（用原始名），再映射到规范路径
            raw = Path(member.filename)
            if raw.is_absolute() or '..' in raw.parts:
                continue
            rel = Path(_canon_member(member.filename))
            if rel.is_absolute() or '..' in rel.parts:
                continue
            target = working / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                with zf.open(member) as src, open(target, 'wb') as dst:
                    shutil.copyfileobj(src, dst)
                files += 1
            except OSError as exc:
                skipped.append(f'{member.filename} (覆盖: {exc.strerror or exc})')
    if progress:
        progress(f'已导入 {files} 个文件')
    return {
        'files': files,
        'backup': str(backup_root),
        'dirs': info['dirs'],
        'skipped': skipped,
    }


def default_export_path(working: Path) -> Path:
    """给 UI 用的默认导出文件名（放桌面，带时间戳）。"""
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    desktop = Path.home() / 'Desktop'
    if not desktop.is_dir():
        desktop = Path.home()
    return desktop / f'okww-config-{stamp}.zip'
