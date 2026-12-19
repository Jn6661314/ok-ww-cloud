"""一键导出 / 导入用户配置（账号登录态、多账号配置、键位校准等）。

为什么需要
----------
发布的绿色包**故意不含**任何登录态（Cookie、账号配置、键位校准）——这是隐私要求。
所以换新版本目录后，新包看到的是"全新安装"，必须把旧目录的用户数据迁过去。
以往只能手动跑 ``tools/migrate_user_data.py`` 或手工复制，本模块把这件事做成
程序内的一键按钮。

导出范围（全是用户数据，不含代码/日志/发布物）::

    configs/**                  多账号配置、任务配置、键位校准、工坊缓存
    cache/playwright/**         Chrome/Edge 浏览器 profile —— Cookie 真正所在
    data/cloud_profiles/**      浏览器 profile 的另一种存放位置
    cloud_profiles/**           旧版本留下的位置

**明确不碰**：``working/src`` / ``working/ok`` / ``assets`` / ``logs`` / ``cache``
里除 playwright 之外的内容（如 Playwright 运行时缓存、截图）。

导出产物是一个 zip，内部用相对 working 的路径存放；导入时覆盖式还原，
**覆盖前先把目标现有数据备份**到 ``_userdata_backup_<时间戳>``，可回退。

本模块只读/写用户数据文件，**不读文件内容、不联网、不上传**，隐私安全。
"""

from __future__ import annotations

import datetime
import json
import shutil
import zipfile
from pathlib import Path

# 导出/导入的相对路径（相对 working 目录）
COPY_DIRS = (
    'configs',
    'cache/playwright',
    'data/cloud_profiles',
    'cloud_profiles',
)

MANIFEST_NAME = 'userdata-manifest.json'


def export_config(working: Path, archive_path: Path, *, progress=None) -> dict:
    """把 working 下的用户数据导出成 zip。

    返回统计字典 {'files': n, 'bytes': n, 'dirs': [...], 'archive': str}。
    ``progress(message)`` 可选，用于 UI 显示进度。
    """
    working = Path(working)
    archive_path = Path(archive_path)
    if not working.is_dir():
        raise ValueError(f'working 目录不存在: {working}')
    archive_path.parent.mkdir(parents=True, exist_ok=True)

    dirs = [rel for rel in COPY_DIRS if (working / rel).is_dir()]
    files = 0
    total = 0
    tmp_path = archive_path.with_suffix('.zip.tmp')
    with zipfile.ZipFile(tmp_path, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for rel in dirs:
            base = working / rel
            for path in sorted(base.rglob('*')):
                if not path.is_file():
                    continue
                arcname = path.relative_to(working).as_posix()
                zf.write(path, arcname)
                stat = path.stat()
                files += 1
                total += stat.st_size
        manifest = {
            'version': 1,
            'created_at': datetime.datetime.now().isoformat(timespec='seconds'),
            'dirs': dirs,
            'files': files,
            'bytes': total,
        }
        zf.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2))
    tmp_path.replace(archive_path)

    if progress:
        progress(f'已导出 {files} 个文件')
    return {
        'files': files,
        'bytes': total,
        'dirs': dirs,
        'archive': str(archive_path),
    }


def inspect_archive(archive_path: Path) -> dict:
    """读取 zip 里的 manifest，用于导入前预览。不解压、不修改任何东西。"""
    archive_path = Path(archive_path)
    if not archive_path.is_file():
        raise ValueError(f'导出文件不存在: {archive_path}')
    with zipfile.ZipFile(archive_path, 'r') as zf:
        try:
            data = json.loads(zf.read(MANIFEST_NAME).decode('utf-8'))
        except (KeyError, ValueError):
            raise ValueError('这不是有效的 ok-ww 配置导出包（缺少清单）')
    if not isinstance(data, dict) or not data.get('dirs'):
        raise ValueError('导出包清单损坏')
    return data


def import_config(working: Path, archive_path: Path, *, progress=None) -> dict:
    """从 zip 覆盖式还原用户数据，覆盖前先备份目标现有数据。

    返回 {'files': n, 'backup': str, 'dirs': [...]}。
    """
    working = Path(working)
    archive_path = Path(archive_path)
    if not working.is_dir():
        raise ValueError(f'working 目录不存在: {working}')
    info = inspect_archive(archive_path)

    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    backup_root = working.parent / f'_userdata_backup_{stamp}'

    # 先备份目标里将被覆盖的目录。
    # 关键：浏览器 profile 里的 Cookies/Sessions/BrowserMetrics 等文件被正在运行的
    # 浏览器锁定，copytree 一旦遇到就整体抛错，导致导入一个文件都没做。改为逐文件
    # 备份，被占用的跳过并记录，保证 configs 等能导进去。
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
    # 同样逐文件处理：被占用的目标文件（如正在使用的 Cookies）跳过并记录，不中断。
    files = 0
    with zipfile.ZipFile(archive_path, 'r') as zf:
        for member in zf.infolist():
            if member.is_dir() or member.filename == MANIFEST_NAME:
                continue
            # 安全: 拒绝绝对路径与 .. 穿越
            rel = Path(member.filename)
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
