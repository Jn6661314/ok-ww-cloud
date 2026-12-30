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


def _scan_dir(path) -> dict:
    """用 os.scandir 一次读目录项并缓存 stat，避免 pathlib 逐个 stat 在 Windows 上极慢。"""
    entries = {}
    try:
        with os.scandir(path) as it:
            for entry in it:
                if entry.name in _EXCLUDE_NAMES:
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        kind = 'dir'
                    elif entry.is_file(follow_symlinks=False):
                        kind = 'file'
                    else:
                        continue
                    stat = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                entries[entry.name] = (entry.path, kind, int(stat.st_size), int(stat.st_nlink))
    except OSError:
        return {}
    return entries


def _tmp_path(dst: str) -> str:
    return f'{dst}.{os.getpid()}.vaulttmp'


def _link_or_copy(src, dst, *, force_copy: bool = False, src_size=None, dst_entry=None) -> str:
    src = str(src)
    dst = str(dst)
    if src_size is None:
        src_size = os.path.getsize(src)
    replace = False
    if dst_entry is not None:
        _path, kind, dst_size, dst_nlink = dst_entry
        if kind == 'file' and dst_size == src_size and (not force_copy or dst_nlink <= 1):
            return 'exists'
        replace = True
    tmp = _tmp_path(dst)
    if force_copy:
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
        return 'copy'
    try:
        os.link(src, tmp)
        os.replace(tmp, dst)
        return 'hardlink'
    except OSError as error:
        # 跨卷（EXDEV / WinError 17）或文件系统不支持硬链接
        if os.path.getsize(src) > _MAX_COPY_BYTES:
            raise RuntimeError(
                f'无法硬链接 {os.path.basename(src)}（跨卷或文件系统不支持），且文件超过 {_MAX_COPY_BYTES // 1048576} MB；'
                '请将 OKWW_VAULT_ROOT 设到与 ok-ww 同一磁盘（默认 %LOCALAPPDATA%\\okww-vault 即同卷）') from error
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
        return 'copy'


def _mirror_tree(src, dst, *, stats: dict) -> None:
    src = str(src)
    dst = str(dst)
    if os.path.isfile(src):
        name = os.path.basename(dst)
        force_copy = os.path.splitext(name)[1].lower() in _IMAGE_SUFFIXES
        dst_entry = None
        try:
            st = os.stat(dst, follow_symlinks=False)
            if os.path.isfile(dst):
                dst_entry = (dst, 'file', int(st.st_size), int(st.st_nlink))
        except OSError:
            pass
        try:
            src_size = os.path.getsize(src)
        except OSError:
            return
        key = _link_or_copy(src, dst, force_copy=force_copy, src_size=src_size, dst_entry=dst_entry)
        stats[key] = stats.get(key, 0) + 1
        return
    if not os.path.isdir(src):
        return
    os.makedirs(dst, exist_ok=True)
    src_entries = _scan_dir(src)
    dst_entries = _scan_dir(dst)
    for name, (src_path, kind, src_size, _nlink) in src_entries.items():
        target = os.path.join(dst, name)
        if kind == 'dir':
            dst_entry = dst_entries.get(name)
            if dst_entry is None or dst_entry[1] != 'dir':
                if dst_entry is not None:
                    try:
                        os.unlink(target)
                    except OSError:
                        continue
                os.makedirs(target, exist_ok=True)
            _mirror_tree(src_path, target, stats=stats)
            continue
        force_copy = os.path.splitext(name)[1].lower() in _IMAGE_SUFFIXES
        key = _link_or_copy(src_path, target, force_copy=force_copy,
                            src_size=src_size, dst_entry=dst_entries.get(name))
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
