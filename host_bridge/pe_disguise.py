"""Win32 PE 资源伪装：把 Python 解释器副本改造成远控软件exe。

通过标准 Win32 BeginUpdateResourceW / UpdateResourceW / EndUpdateResourceW 改写：
  * RT_VERSION(16) / MAKEINTRESOURCE(1)：文件说明、产品名、公司名、版本等；
  * RT_ICON(3) / RT_GROUP_ICON(14)：从系统图标库提取的常规程序图标。

副本放在 python.exe 同目录以保证 python312.dll / Lib 可被正常解析；
python.exe 本体不会被修改。若目录只读，调用方降级为纯软件层伪装。
"""
from __future__ import annotations

import ctypes
import os
import shutil
import struct
import sys
from ctypes import wintypes
from pathlib import Path

from disguise_profiles import DisguiseProfile

RT_ICON = 3
RT_GROUP_ICON = 14
RT_VERSION = 16
LANG_EN_US = 1033
LOAD_LIBRARY_AS_DATAFILE = 0x00000002
VS_FFI_SIGNATURE = 0xFEEF04BD
VS_FFI_STRUCVERSION = 0x00010000
VS_FFI_FILEFLAGSMASK = 0x0000003F

_kernel32 = ctypes.WinDLL('kernel32', use_last_error=True) if sys.platform == 'win32' else None
_user32 = ctypes.WinDLL('user32', use_last_error=True) if sys.platform == 'win32' else None

if _kernel32 is not None:
    _kernel32.BeginUpdateResourceW.argtypes = (wintypes.LPCWSTR, wintypes.BOOL)
    _kernel32.BeginUpdateResourceW.restype = wintypes.HANDLE
    _kernel32.UpdateResourceW.argtypes = (
        wintypes.HANDLE, wintypes.LPCWSTR, wintypes.LPCWSTR,
        wintypes.WORD, ctypes.c_void_p, wintypes.DWORD)
    _kernel32.UpdateResourceW.restype = wintypes.BOOL
    _kernel32.EndUpdateResourceW.argtypes = (wintypes.HANDLE, wintypes.BOOL)
    _kernel32.EndUpdateResourceW.restype = wintypes.BOOL
    _kernel32.LoadLibraryExW.argtypes = (wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD)
    _kernel32.LoadLibraryExW.restype = wintypes.HMODULE
    _kernel32.FindResourceW.argtypes = (wintypes.HMODULE, wintypes.LPCWSTR, wintypes.LPCWSTR)
    _kernel32.FindResourceW.restype = wintypes.HRSRC
    _kernel32.SizeofResource.argtypes = (wintypes.HMODULE, wintypes.HRSRC)
    _kernel32.SizeofResource.restype = wintypes.DWORD
    _kernel32.LoadResource.argtypes = (wintypes.HMODULE, wintypes.HRSRC)
    _kernel32.LoadResource.restype = ctypes.c_void_p
    _kernel32.LockResource.argtypes = (ctypes.c_void_p,)
    _kernel32.LockResource.restype = ctypes.c_void_p
    _kernel32.FreeLibrary.argtypes = (wintypes.HMODULE,)
    _kernel32.FreeLibrary.restype = wintypes.BOOL

_version = ctypes.WinDLL('version', use_last_error=True) if sys.platform == 'win32' else None

if _version is not None:
    _version.GetFileVersionInfoSizeW.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD))
    _version.GetFileVersionInfoSizeW.restype = wintypes.DWORD
    _version.GetFileVersionInfoW.argtypes = (
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p)
    _version.GetFileVersionInfoW.restype = wintypes.BOOL
    _version.VerQueryValueW.argtypes = (
        ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.UINT))
    _version.VerQueryValueW.restype = wintypes.BOOL


def _int_resource(rid: int) -> wintypes.LPCWSTR:
    """MAKEINTRESOURCEW(rid): 作为 LPCWSTR 传递时低 16 位即资源 ID。"""
    return ctypes.cast(ctypes.c_void_p(rid & 0xFFFF), wintypes.LPCWSTR)


def _pad4(data: bytes) -> bytes:
    rem = len(data) % 4
    return data + (b'\x00' * ((4 - rem) % 4))


def _pack_version_block(key: str, value: bytes, wtype: int, children: list,
                        value_length=None) -> bytes:
    """打包一个标准 VS_VERSION_INFO 层级块（DWORD 对齐）。

    wValueLength 对二进制块(wtype=0)是字节数，对 String 块(wtype=1)是 WCHAR 数；
    由调用方通过 value_length 指定，默认按字节数。
    """
    vlen = len(value) if value_length is None else value_length
    key_bytes = key.encode('utf-16-le') + b'\x00\x00'
    # VS_VERSION_INFO 系列结构头是 3 个 WORD（wLength / wValueLength / wType），共 6 字节
    fixed = struct.pack('<HHH', 0, vlen, wtype) + key_bytes
    pad = b'\x00' * ((4 - len(fixed) % 4) % 4)
    tail = value + b''.join(_pad4(c) for c in children)
    total = len(fixed) + len(pad) + len(tail)
    return struct.pack('<HHH', total, vlen, wtype) + key_bytes + pad + tail


def _pack_string(key: str, value: str) -> bytes:
    val = (value or '').encode('utf-16-le') + b'\x00\x00'
    return _pack_version_block(key, val, 1, [], value_length=len(val) // 2)


def build_version_info(profile: DisguiseProfile) -> bytes:
    """生成完整的 VS_VERSION_INFO 资源字节（RT_VERSION/1）。"""
    major, minor, build, rev = profile.version_tuple
    fixed = struct.pack(
        '<13I',
        VS_FFI_SIGNATURE,
        VS_FFI_STRUCVERSION,
        (major << 16) | minor,
        (build << 16) | rev,
        (major << 16) | minor,
        (build << 16) | rev,
        VS_FFI_FILEFLAGSMASK,
        0,
        VS_FFI_FILEFLAGSMASK,
        0x00000001,  # VFT_APP
        0,
        0x00040004,  # VOS_NT_WINDOWS32
        0,
    )
    strings = [
        _pack_string('CompanyName', profile.company_name),
        _pack_string('FileDescription', profile.file_description),
        _pack_string('FileVersion', profile.file_version),
        _pack_string('InternalName', profile.internal_name),
        _pack_string('LegalCopyright', profile.legal_copyright or profile.company_name),
        _pack_string('OriginalFilename', profile.original_filename),
        _pack_string('ProductName', profile.product_name),
        _pack_string('ProductVersion', profile.product_version),
    ]
    string_table = _pack_version_block('040904B0', b'', 1, strings)
    string_file_info = _pack_version_block('StringFileInfo', b'', 1, [string_table])
    translation = struct.pack('<II', 0x040904B0, 0)
    var = _pack_version_block('Translation', translation, 0, [])
    var_file_info = _pack_version_block('VarFileInfo', b'', 1, [var])
    return _pack_version_block('VS_VERSION_INFO', fixed, 0, [string_file_info, var_file_info])


def _resource_bytes(hmod, rid: int, rtype: int) -> bytes:
    hres = _kernel32.FindResourceW(hmod, _int_resource(rid), _int_resource(rtype))
    if not hres:
        raise OSError(f'FindResourceW failed: type={rtype} id={rid}')
    size = _kernel32.SizeofResource(hmod, hres)
    if not size:
        raise OSError(f'SizeofResource failed: type={rtype} id={rid}')
    hglob = _kernel32.LoadResource(hmod, hres)
    if not hglob:
        raise OSError(f'LoadResource failed: type={rtype} id={rid}')
    ptr = _kernel32.LockResource(hglob)
    if not ptr:
        raise OSError(f'LockResource failed: type={rtype} id={rid}')
    return ctypes.string_at(ptr, size)


def extract_icon_group(icon_dll: str, icon_id: int) -> tuple:
    """从系统 DLL 读取 RT_GROUP_ICON 与图标数据，返回 (group_bytes, [(new_id, data), ...])。"""
    dll = os.path.expandvars(str(icon_dll or ''))
    if sys.platform != 'win32' or not dll or not os.path.isfile(dll):
        return b'', []
    hmod = _kernel32.LoadLibraryExW(dll, None, LOAD_LIBRARY_AS_DATAFILE)
    if not hmod:
        return b'', []
    try:
        group = _resource_bytes(hmod, int(icon_id), RT_GROUP_ICON)
        if len(group) < 6:
            return b'', []
        count = struct.unpack_from('<H', group, 4)[0]
        entries = []
        for i in range(min(count, 16)):
            off = 6 + i * 14
            if off + 14 > len(group):
                break
            src_id = struct.unpack_from('<H', group, off + 12)[0]
            try:
                data = _resource_bytes(hmod, src_id, RT_ICON)
            except OSError:
                continue
            entries.append((100 + i, data, off))
        if not entries:
            return b'', []
        group = bytearray(group)
        out_entries = []
        for new_id, data, off in entries:
            struct.pack_into('<H', group, off + 12, new_id)
            out_entries.append((new_id, data))
        return bytes(group), out_entries
    except OSError:
        return b'', []
    finally:
        _kernel32.FreeLibrary(hmod)


def build_default_icon_group(profile: DisguiseProfile) -> tuple:
    """生成一个内置 32x32 32bpp 远程桌面风格图标（不依赖系统 DLL 资源索引）。

    返回 (group_bytes, [(100, icon_resource_bytes)])，可直接写入 RT_GROUP_ICON/RT_ICON。
    """
    theme = {
        'uu': (0xE8, 0x6A, 0x1A),       # 橙色
        'moonlight': (0x8C, 0x4D, 0xE8),  # 紫色
        'todesk': (0x1A, 0x8C, 0xF0),   # 蓝色
    }.get(profile.key, (0x2A, 0x7A, 0xD8))
    w = h = 32
    pixels = bytearray(w * h * 4)

    def put(x, y, rgba):
        if 0 <= x < w and 0 <= y < h:
            i = (y * w + x) * 4
            pixels[i:i + 4] = bytes(rgba)

    # 显示器外框（圆角近似）
    for y in range(4, 24):
        for x in range(2, 30):
            corner = (x in (2, 3, 28, 29) and y in (4, 5, 22, 23))
            if corner:
                continue
            border = x in (2, 3, 28, 29) or y in (4, 5, 22, 23)
            if border:
                put(x, y, (theme[2], theme[1], theme[0], 255))
            else:
                put(x, y, (248, 248, 248, 255))
    # 屏幕内的连接折线（远端/本地两个节点）
    line = (theme[2], theme[1], theme[0], 255)
    for x in range(8, 24):
        y = 14 - int(3 * (1 - abs(x - 16) / 8.0))
        put(x, y, line)
        put(x, y + 1, line)
    for cx, cy in ((8, 14), (23, 14)):
        for dy in range(-3, 4):
            for dx in range(-3, 4):
                if dx * dx + dy * dy <= 9:
                    put(cx + dx, cy + dy, line)
    # 支架与底座
    for y in range(24, 28):
        for x in range(14, 18):
            put(x, y, line)
    for y in range(28, 30):
        for x in range(9, 23):
            put(x, y, line)

    dib = struct.pack('<IiiHHIIiiII', 40, w, h * 2, 1, 32, 0, w * h * 4, 0, 0, 0, 0)
    dib += bytes(pixels)
    dib += b'\x00' * (w // 8 * h)
    entry = struct.pack('<BBBBHHII', w, h, 0, 0, 1, 32, len(dib), 100)
    group = struct.pack('<HHH', 0, 1, 1) + entry
    return group, [(100, dib)]


def apply_disguise_resources(exe_path, profile: DisguiseProfile, with_icon: bool = True) -> dict:
    """把版本信息与图标写入 exe 副本。返回 {'version': bool, 'icon': bool}。"""
    exe_path = str(exe_path)
    if sys.platform != 'win32' or not os.path.isfile(exe_path):
        return {'version': False, 'icon': False}
    result = {'version': False, 'icon': False}
    # 图标与版本资源分两次事务提交，避免资源目录重排影响版本块
    if with_icon:
        group, icons = extract_icon_group(profile.icon_dll, profile.icon_index)
        if not group or not icons:
            group, icons = build_default_icon_group(profile)
        if group and icons:
            handle = _kernel32.BeginUpdateResourceW(exe_path, False)
            if handle:
                try:
                    ok = True
                    for rid, data in icons:
                        if not _kernel32.UpdateResourceW(
                                handle, _int_resource(RT_ICON), _int_resource(rid),
                                LANG_EN_US, data, len(data)):
                            ok = False
                    if ok and _kernel32.UpdateResourceW(
                            handle, _int_resource(RT_GROUP_ICON), _int_resource(1),
                            LANG_EN_US, group, len(group)):
                        result['icon'] = True
                finally:
                    _kernel32.EndUpdateResourceW(handle, False)

    handle = _kernel32.BeginUpdateResourceW(exe_path, False)
    if not handle:
        raise OSError(f'BeginUpdateResourceW failed: {exe_path} (GetLastError={ctypes.get_last_error()})')
    try:
        version_bytes = build_version_info(profile)
        if _kernel32.UpdateResourceW(
                handle, _int_resource(RT_VERSION), _int_resource(1),
                LANG_EN_US, version_bytes, len(version_bytes)):
            result['version'] = True
    finally:
        if not _kernel32.EndUpdateResourceW(handle, False):
            raise OSError(f'EndUpdateResourceW failed: {exe_path} (GetLastError={ctypes.get_last_error()})')
    return result


def read_version_info(exe_path) -> dict:
    """读取 PE 版本资源字符串（用于验证伪装是否生效）。"""
    exe_path = str(exe_path)
    if sys.platform != 'win32' or not os.path.isfile(exe_path):
        return {}
    size = _version.GetFileVersionInfoSizeW(exe_path, None)
    if not size:
        return {}
    buf = ctypes.create_string_buffer(size)
    if not _version.GetFileVersionInfoW(exe_path, 0, size, buf):
        return {}
    out = {}
    for key in ('CompanyName', 'FileDescription', 'FileVersion', 'InternalName',
                'OriginalFilename', 'ProductName', 'ProductVersion'):
        ptr = ctypes.c_void_p()
        length = wintypes.UINT()
        sub = '\\StringFileInfo\\040904B0\\' + key
        if _version.VerQueryValueW(buf, sub, ctypes.byref(ptr), ctypes.byref(length)) and ptr.value:
            out[key] = ctypes.wstring_at(ptr.value, length.value).rstrip('\x00')
    return out


def _prepare_isolated_dir(dest_dir: Path, src: Path) -> bool:
    """把 Python 运行时 DLL 硬链接进伪装目录，并写 python3XX._pth 指向真实 stdlib。

    这样伪装 exe 的映像路径为 %LOCALAPPDATA%\\<厂商>\\...\\<伪装名>.exe，
    不含 python / ok-ww 字样，同时无需复制 1.4GB 的 Lib 目录。
    """
    tag = 'python%d%d' % (sys.version_info[0], sys.version_info[1])
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        for dll in (tag + '.dll', 'python3.dll', 'vcruntime140.dll', 'vcruntime140_1.dll'):
            s = src.parent / dll
            d = dest_dir / dll
            if not s.is_file() or d.is_file():
                continue
            try:
                os.link(s, d)
            except OSError:
                shutil.copy2(s, d)
        lines = [
            str(src.parent / 'Lib'),
            str(src.parent / 'Lib' / 'site-packages'),
            str(src.parent / 'DLLs'),
        ]
        # ._pth 隔离模式不会自动处理 pywin32.pth，需要显式补上它添加的目录与 bootstrap。
        site_packages = src.parent / 'Lib' / 'site-packages'
        for extra in (site_packages / 'win32', site_packages / 'win32' / 'lib', site_packages / 'Pythonwin'):
            if extra.is_dir():
                lines.append(str(extra))
        lines.append('import site')
        (dest_dir / (tag + '._pth')).write_text('\n'.join(lines) + '\n', encoding='utf-8')
        # ._pth 里不能执行 pywin32_bootstrap，改为把它的 DLL 放到 exe 同目录供加载。
        pywin32_dlls = site_packages / 'pywin32_system32'
        if pywin32_dlls.is_dir():
            for s in pywin32_dlls.glob('*.dll'):
                d = dest_dir / s.name
                if d.exists():
                    continue
                try:
                    os.link(s, d)
                except OSError:
                    shutil.copy2(s, d)
        return True
    except Exception:  # noqa: BLE001
        return False


def create_disguised_exe(profile: DisguiseProfile, python_exe=None, target_dir=None,
                         isolated_dir=None) -> dict:
    """创建伪装 exe 副本，返回 {ok, exe_path, mode, resources, error}。

    isolated_dir 非空时优先把 exe 放到该目录并硬链接运行时 DLL，使进程映像路径
    也伪装成对应远控软件的数据目录；失败则回退到 python.exe 同目录。
    """
    if not profile.enabled:
        return {'ok': False, 'exe_path': '', 'mode': 'none', 'resources': {}, 'error': 'not disguised'}
    src = Path(python_exe or sys.executable).resolve()
    if sys.platform != 'win32' or not src.is_file():
        return {'ok': False, 'exe_path': '', 'mode': 'none', 'resources': {}, 'error': 'windows only'}
    isolated = False
    dest_dir = None
    if isolated_dir:
        candidate = Path(isolated_dir).resolve()
        if _prepare_isolated_dir(candidate, src):
            dest_dir = candidate
            isolated = True
    if dest_dir is None:
        dest_dir = Path(target_dir).resolve() if target_dir else src.parent
    dest = dest_dir / profile.exe_name
    last_error = ''
    for attempt in range(2):
        try:
            if dest.resolve() != src.resolve():
                # 直接覆盖已有副本，避免先 unlink 导致正在运行的旧 exe/宿主批量删除守卫拦截。
                shutil.copy2(src, dest)
            resources = apply_disguise_resources(dest, profile)
            ok = bool(resources.get('version'))
            # 注意：Windows 会按路径缓存版本信息，短时覆盖同一路径时读回可能滞后，
            # 因此以 UpdateResourceW 的返回值为准，不因缓存读回而误判失败。
            if ok or attempt == 1:
                return {
                    'ok': ok,
                    'exe_path': str(dest),
                    'mode': 'exe' if ok else 'software',
                    'isolated': isolated,
                    'resources': resources,
                    'error': '' if ok else 'version resource update failed',
                }
            last_error = 'version resource update failed'
        except Exception as e:  # noqa: BLE001
            last_error = repr(e)
            if attempt == 1:
                return {
                    'ok': False,
                    'exe_path': str(dest) if dest.exists() else '',
                    'mode': 'software',
                    'isolated': isolated,
                    'resources': {},
                    'error': last_error,
                }
    return {
        'ok': False,
        'exe_path': str(dest) if dest.exists() else '',
        'mode': 'software',
        'isolated': isolated,
        'resources': {},
        'error': last_error,
    }


def remove_disguised_exe(exe_path) -> bool:
    try:
        p = Path(exe_path)
        if p.is_file() and p.name.lower() != 'python.exe':
            p.unlink()
            return True
    except OSError:
        pass
    return False
