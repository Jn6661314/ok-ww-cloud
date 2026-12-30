"""okww-vault 私有运行时镜像（NTFS 硬链接，零复制）。

把 ok-ww 的 Python 解释器与程序文件硬链接到私有容器根目录，使 Low IL / AppContainer
容器进程只访问带 Low 完整性标签的私有空间，不接触宿主程序目录，也不留下指向
宿主安装路径的运行痕迹。同卷硬链接不占用额外磁盘空间；跨卷时回退为只复制小文件，
大文件会明确报错并提示把 OKWW_VAULT_ROOT 设到与 ok-ww 同一磁盘。
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

# 程序目录中需要进入容器的顶层条目（排除账号/日志/缓存/临时文件）
_INCLUDE_TOP = (
    'main.py', 'ok_cli_entry.py', 'config.py', 'restore.py', 'ok', 'src', 'ok_tasks',
    'ok_templates', 'ok_import', 'host_bridge', 'stealthfw', 'stealth', 'assets',
    'i18n', 'bin',
)
_EXCLUDE_NAMES = {'.git', '.pytest_cache', '__pycache__', 'in', 'dist', 'releases', 'data'}
# Low IL 容器进程只能加载 Low IL 映像；硬链接与宿主共享安全描述符，给副本打标签会污染宿主，
# 因此 exe/dll/pyd 必须独立复制，其余数据/脚本文件继续同卷硬链接（零复制）。
_IMAGE_SUFFIXES = {'.exe', '.dll', '.pyd', '.so', '.ocx'}
_MAX_COPY_BYTES = 20 * 1024 * 1024


def _link_or_copy(src: Path, dst: Path, *, force_copy: bool = False) -> str:
    tmp = dst.parent / (dst.name + '.vaulttmp')
    replace = False
    if dst.exists() or dst.is_symlink():
        same_size = dst.stat().st_size == src.stat().st_size
        linked = (not dst.is_symlink()) and os.name == 'nt' and dst.stat().st_nlink > 1
        if same_size and (not force_copy or not linked):
            return 'exists'
        replace = True
    dst.parent.mkdir(parents=True, exist_ok=True)
    if force_copy:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
        return 'copy'
    try:
        if replace:
            os.link(src, tmp)
            os.replace(tmp, dst)
        else:
            os.link(src, dst)
        return 'hardlink'
    except OSError as error:
        # 跨卷（EXDEV / WinError 17）或文件系统不支持硬链接
        if src.stat().st_size > _MAX_COPY_BYTES:
            raise RuntimeError(
                f'无法硬链接 {src.name}（跨卷或文件系统不支持），且文件超过 {_MAX_COPY_BYTES // 1048576} MB；'
                '请将 OKWW_VAULT_ROOT 设到与 ok-ww 同一磁盘（默认 %LOCALAPPDATA%\\okww-vault 即同卷）'
            ) from error
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
        return 'copy'


def _mirror_tree(src: Path, dst: Path, *, stats: dict) -> None:
    if not src.exists():
        return
    if src.is_file():
        key = _link_or_copy(src, dst, force_copy=src.suffix.lower() in _IMAGE_SUFFIXES)
        stats[key] = stats.get(key, 0) + 1
        return
    dst.mkdir(parents=True, exist_ok=True)
    for entry in src.iterdir():
        if entry.name in _EXCLUDE_NAMES:
            continue
        target = dst / entry.name
        if entry.is_dir():
            _mirror_tree(entry, target, stats=stats)
        elif entry.is_file():
            key = _link_or_copy(entry, target, force_copy=entry.suffix.lower() in _IMAGE_SUFFIXES)
            stats[key] = stats.get(key, 0) + 1


def find_python_dir(app_root: Path) -> Path | None:
    for rel in ('python', '../python'):
        candidate = (app_root / rel).resolve()
        if (candidate / 'python.exe').is_file():
            return candidate
    return None


def mirror_runtime(app_root: Path, vault_root: Path, *, python_dir: Path | None = None) -> dict:
    """把解释器与程序镜像到 vault_root/runtime，返回统计与入口路径。"""
    runtime = vault_root / 'runtime'
    runtime.mkdir(parents=True, exist_ok=True)
    stats: dict = {'hardlink': 0, 'copy': 0, 'exists': 0}

    python_dir = python_dir or find_python_dir(app_root)
    if python_dir:
        _mirror_tree(python_dir, runtime / 'python', stats=stats)
    for name in _INCLUDE_TOP:
        src = app_root / name
        if src.exists():
            _mirror_tree(src, runtime / name, stats=stats)

    python_exe = runtime / 'python' / 'python.exe'
    if not python_exe.is_file():
        python_exe = runtime / 'python.exe'
    main_py = runtime / 'main.py'
    return {
        'runtime': str(runtime),
        'python_exe': str(python_exe) if python_exe.is_file() else '',
        'main_py': str(main_py) if main_py.is_file() else '',
        'stats': stats,
    }
