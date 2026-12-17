"""版本资源（RT_VERSION / VS_VERSIONINFO）读取与重建。

任务管理器显示的进程名取自 exe 的版本资源 ``FileDescription``——
pythonw.exe 的是 "Python"，等于在排查面上亮出解释器身份。影子宿主
要显示成系统自带的控制台宿主（conhost.exe 的身份：``Console Window Host``
/ ``Microsoft Windows Operating System``）。

实现方式：``version.dll`` 的 ``GetFileVersionInfoW`` 返回的就是完整
VS_VERSIONINFO blob，按文档层级解析成树（root → StringFileInfo →
StringTable → String / VarFileInfo），替换 VS_FIXEDFILEINFO 与字符串表为
conhost 的值，重新序列化后用 ``BeginUpdateResource`` 写回（资源 ID=1、
语言取 VarFileInfo\\Translation）。写回后再用 OS 解析器读一遍校验，
Explorer/任务管理器用的是同一套解析规则，读得回来就显示得出来。

代价（用户 2026-12-14 拍板接受）：宿主不再是 pythonw 的硬链接，文件
哈希与官方不再一致——用 Defender 排除项（run.ps1 每次启动确保存在）
对冲杀软误删风险。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import os
import shutil
import struct

logger = logging.getLogger("stealthfw.verres")

RT_VERSION = 16

# 目标身份：直接借系统 conhost.exe 的完整版本资源。
_CONHOST = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                        "System32", "conhost.exe")

_version_dll = ctypes.WinDLL("version")


class _VersionTree:
    __slots__ = ("fixed", "var", "table_key", "strings", "lang_id")

    def __init__(self) -> None:
        self.fixed = b""             # VS_FIXEDFILEINFO 52 字节
        self.var = b""               # VarFileInfo 节点原样字节
        self.table_key = "040904b0"  # StringTable 键（语言+代码页）
        self.strings: dict[str, str] = {}
        self.lang_id = 0x0409


def _align4(n: int) -> int:
    return (n + 3) & ~3


def _read_key(blob: bytes, pos: int) -> tuple[str, int]:
    end = blob.index(b"\x00\x00", pos)
    if (end - pos) % 2:
        end += 1
    return blob[pos:end].decode("utf-16-le"), end + 2


def _children_range(blob: bytes, node_pos: int) -> tuple[str, bytes | None, int, int]:
    """节点的 (key, value, 子块起点, 节点终点)。子块起点已跳过 value 与对齐填充。"""
    _node_len, node_value, node_type = struct.unpack_from("<HHH", blob, node_pos)
    key, kpos = _read_key(blob, node_pos + 6)
    value = None
    start = _align4(kpos)
    if node_value:
        nbytes = node_value * 2 if node_type else node_value
        value = blob[start:start + nbytes]
        start += nbytes
    return key, value, start, node_pos + _node_len


def _walk_children(blob: bytes, pos: int, end: int):
    """顺序遍历 [pos, end) 内的兄弟节点，yield (key, value, node_len, node_pos)。

    注意：实测 rc.exe 写出的结构里，node_len 不含节点后的对齐填充
    （如 pythonw 的 CompanyName 节点 len=86 结束于 238，下一个节点在 240），
    所以推进时必须按 4 字节对齐。
    """
    while pos + 6 <= end:
        node_len, node_value, node_type = struct.unpack_from("<HHH", blob, pos)
        if node_len <= 0 or pos + node_len > end:
            break
        key, kpos = _read_key(blob, pos + 6)
        value = None
        if node_value:
            vpos = _align4(kpos)
            nbytes = node_value * 2 if node_type else node_value
            value = blob[vpos:vpos + nbytes]
        yield key, value, node_len, pos
        pos = _align4(pos + node_len)


def parse_version_blob(blob: bytes) -> _VersionTree:
    """按 MSDN VS_VERSIONINFO 层级解析（对齐基准 = blob 起点）。"""
    tree = _VersionTree()
    root_key, root_value, cpos, cend = _children_range(blob, 0)
    if root_key != "VS_VERSION_INFO":
        raise ValueError(f"not a version blob: {root_key!r}")
    tree.fixed = root_value or b""
    for s_key, _v, _s_len, s_pos in _walk_children(blob, cpos, cend):
        if s_key == "VarFileInfo":
            tree.var = blob[s_pos:s_pos + _s_len]
            continue
        if s_key != "StringFileInfo":
            continue
        _tk, _tv, t_start, t_end = _children_range(blob, s_pos)
        for t_key, _tv2, _t_len, t_pos in _walk_children(blob, t_start, t_end):
            # 每个节点 = 一张 StringTable（键 = 语言+代码页）
            tree.table_key = t_key
            _tk2, _tv3, s_start, s_end = _children_range(blob, t_pos)
            for str_key, str_value, _l, _p in _walk_children(blob, s_start, s_end):
                if str_value is not None:
                    tree.strings[str_key] = str_value.decode("utf-16-le").rstrip("\x00")
    return tree


def load_version_tree(path: str) -> _VersionTree:
    """读 exe 的版本资源树（version.dll，不依赖资源枚举 API）。"""
    size = _version_dll.GetFileVersionInfoSizeW(path, None)
    if not size:
        raise OSError(f"no version info: {path} (err={ctypes.GetLastError()})")
    buf = ctypes.create_string_buffer(size)
    if not _version_dll.GetFileVersionInfoW(path, 0, size, buf):
        raise OSError(f"GetFileVersionInfoW failed (err={ctypes.GetLastError()})")
    tree = parse_version_blob(buf.raw[:size])
    # Translation 块核对语言/代码页（解析结果优先，读不到就保持解析值）
    lp = ctypes.c_void_p()
    cb = ctypes.wintypes.UINT()
    if _version_dll.VerQueryValueW(buf, "\\VarFileInfo\\Translation",
                                  ctypes.byref(lp), ctypes.byref(cb)) and cb.value >= 4:
        lang, cp = struct.unpack_from("<HH", ctypes.string_at(lp.value, 4))
        tree.lang_id = lang
        tree.table_key = f"{lang:04x}{cp:04x}"
    return tree


def _node(w_type: int, key: str, value: bytes = b"", children: bytes = b"") -> bytes:
    """序列化一个结构节点。

    wLength = **含 6 字节头**的整块长度（MSDN VS_VERSIONINFO 规范）——
    少算 6 字节 OS 解析器就拒收（err=13），而自写解析器用同一套约定
    会自洽通过，测不出来；必须用 OS 读回校验（2026-12-14 实测）。
    wValueLength：字符串按 WORD 计，二进制按字节。
    """
    key_bytes = key.encode("utf-16-le") + b"\x00\x00"
    head = 6 + len(key_bytes)
    if value:
        body = key_bytes + b"\x00" * (_align4(head) - head) + value
        w_value = len(value) // 2 if w_type else len(value)
    else:
        body = key_bytes + b"\x00" * (_align4(head) - head)
        w_value = 0
    body += children
    return struct.pack("<HHH", 6 + len(body), w_value, w_type) + body


def _string_node(key: str, value: str) -> bytes:
    return _node(1, key, (value + "\x00").encode("utf-16-le"))


def build_version_blob(tree: _VersionTree) -> bytes:
    def _padded(node: bytes) -> bytes:
        # 兄弟节点之间按 4 字节对齐（与 rc.exe 写出的布局一致，wLength 不含填充）
        return node + b"\x00" * (_align4(len(node)) - len(node))

    strings = b"".join(_padded(_string_node(k, v)) for k, v in tree.strings.items())
    table = _node(1, tree.table_key, children=strings)
    sfi = _node(1, "StringFileInfo", children=_padded(table))
    return _node(0, "VS_VERSION_INFO", value=tree.fixed,
                 children=_padded(sfi) + _padded(tree.var))


def file_description(path: str) -> str:
    return load_version_tree(path).strings.get("FileDescription", "")


def neutralize_host(target: str, base_binary: str, identity_source: str = _CONHOST) -> str:
    """把 target（影子宿主）的版本资源换成 identity_source（conhost）的身份。

    底版二进制是 base_binary（pythonw）的独立拷贝——只换版本资源，程序本体
    不动。绝不能把 identity_source 整个拷成宿主（那是另一个完全不同的 exe）。
    返回状态串：already / neutralized / locked / failed(...)。
    """
    if not os.path.isfile(base_binary):
        return f"failed(base missing: {base_binary})"
    if not os.path.isfile(identity_source):
        return f"failed(identity source missing: {identity_source})"
    try:
        current = file_description(target)
    except Exception as error:
        return f"failed(read target: {type(error).__name__}: {error})"
    if not current:
        return "failed(no version resource on target)"

    try:
        identity = load_version_tree(identity_source)
    except Exception as error:
        return f"failed(read identity: {type(error).__name__}: {error})"

    if current == identity.strings.get("FileDescription"):
        # 版本已匹配 ≠ 收敛完成：.22 升级路径上宿主只做过版本中性化，图标还是
        # pythonw 的双蛇徽标。这里必须补跑图标事务，图标也匹配才真正 "already"。
        icons = neutralize_icons(target, identity_source)
        if icons == "already":
            return "already"
        if icons.startswith("locked"):
            return "locked(icons pending)"       # 宿主在运行，下次干净启动自愈
        if icons.startswith("failed"):
            return f"failed(icons: {icons})"
        return f"already(icons={icons})"

    tree = _VersionTree()
    tree.fixed = identity.fixed
    tree.var = identity.var
    tree.table_key = identity.table_key
    tree.strings = dict(identity.strings)
    tree.lang_id = identity.lang_id
    blob = build_version_blob(tree)
    if len(blob) > 0x10000:
        return "failed(blob too large)"

    # 硬链接就地改写会污染原版 pythonw —— 先换成独立拷贝（底版 = pythonw）
    if os.path.isfile(target):
        try:
            os.unlink(target)
        except OSError as error:
            return f"locked({error})"
    shutil.copy2(base_binary, target)

    k32 = ctypes.windll.kernel32
    # HANDLE 是 64 位，显式声明，默认 c_int restype 会截断句柄
    k32.BeginUpdateResourceW.restype = ctypes.c_void_p
    k32.BeginUpdateResourceW.argtypes = [wt.LPCWSTR, wt.BOOL]
    k32.UpdateResourceW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                    wt.WORD, ctypes.c_void_p, wt.DWORD]
    k32.UpdateResourceW.restype = wt.BOOL
    k32.EndUpdateResourceW.argtypes = [ctypes.c_void_p, wt.BOOL]
    k32.EndUpdateResourceW.restype = wt.BOOL

    handle = k32.BeginUpdateResourceW(target, False)
    if not handle:
        err = ctypes.GetLastError()
        if err in (5, 32):                    # 拒绝访问 / 共享冲突 = 宿主正在运行
            return f"locked(BeginUpdateResource: {err})"
        return f"failed(BeginUpdateResource: {err})"
    # 覆盖目标里已存在的**所有**语言变体（pythonw 是 0409、conhost 身份是 0804；
    # 只写新语言会留下旧 "Python" 变体，任务管理器可能仍显示它）
    langs = {tree.lang_id}
    try:
        langs.add(load_version_tree(target).lang_id)
    except Exception:
        pass
    failed_lang = None
    for lang in sorted(langs):
        if not k32.UpdateResourceW(handle, ctypes.c_void_p(RT_VERSION),
                                   ctypes.c_void_p(1), lang, blob, len(blob)):
            failed_lang = (lang, ctypes.GetLastError())
            break
    if failed_lang:
        k32.EndUpdateResourceW(handle, True)
        return f"failed(UpdateResource lang={failed_lang[0]:#x}: {failed_lang[1]})"
    if not k32.EndUpdateResourceW(handle, False):
        return f"failed(EndUpdateResource: {ctypes.GetLastError()})"

    try:
        if file_description(target) != tree.strings.get("FileDescription"):
            return "failed(verify)"
    except Exception as error:
        return f"failed(verify: {type(error).__name__}: {error})"
    icons = neutralize_icons(target, identity_source)
    return f"neutralized(icons={icons})"


# --------------------------------------------------------------------------
# 图标资源（RT_GROUP_ICON / RT_ICON）：exe 文件在 Explorer / 任务管理器里的
# 图标来自图标资源。pythonw 的是两条蛇的 Python 徽标——版本资源换成 conhost
# 后图标不换，翻目录一眼就穿帮。做法与版本资源同套：删掉宿主的图标组，
# 把 conhost 的图标组原样搬进来。
# --------------------------------------------------------------------------

RT_GROUP_ICON = 14
RT_ICON = 3
_LOAD_AS_DATA = 0x00000002


def _res_repr(ptr: int):
    """LPWSTR 名字参数要么是字符串指针、要么是 MAKEINTRESOURCE 序号。"""
    return ptr if ptr < 0x10000 else ctypes.wstring_at(ptr)


_ENUMRESNAMEPROC = ctypes.WINFUNCTYPE(
    wt.BOOL, wt.HMODULE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ssize_t)
_ENUMRESLANGPROC = ctypes.WINFUNCTYPE(
    wt.BOOL, wt.HMODULE, ctypes.c_void_p, ctypes.c_void_p, wt.WORD,
    ctypes.c_ssize_t)


def _enum_res_entries(path: str, rtype: int) -> list[tuple]:
    """列出文件内某类型资源的 (name, lang) 全组合（name 为 int 序号或 str）。"""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    # 句柄必须显式 64 位：默认 c_int restype 会把 HMODULE 截断成负数，
    # 回传时符号扩展成错误地址，枚举静默失败（err=0、回调零触发）——
    # 与 BeginUpdateResource 的 restype 坑同源。
    k32.LoadLibraryExW.restype = ctypes.c_void_p
    k32.LoadLibraryExW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, wt.DWORD]
    k32.EnumResourceNamesW.restype = wt.BOOL
    k32.EnumResourceNamesW.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                       _ENUMRESNAMEPROC, ctypes.c_ssize_t]
    k32.EnumResourceLanguagesW.restype = wt.BOOL
    k32.EnumResourceLanguagesW.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                           ctypes.c_void_p, _ENUMRESLANGPROC,
                                           ctypes.c_ssize_t]
    k32.FreeLibrary.argtypes = [ctypes.c_void_p]
    module = k32.LoadLibraryExW(path, None, _LOAD_AS_DATA)
    if not module:
        raise OSError(f"LoadLibraryExW: {ctypes.GetLastError()}")

    def name_p(name):
        return ctypes.c_void_p(name) if isinstance(name, int) \
            else ctypes.c_wchar_p(name)

    found: list[tuple] = []
    try:
        rtype_p = ctypes.c_void_p(rtype)

        def on_name(_module, _rtype, name_ptr, _param):
            name = _res_repr(name_ptr)
            @ctypes.WINFUNCTYPE(wt.BOOL, wt.HMODULE, ctypes.c_void_p,
                                ctypes.c_void_p, wt.WORD, ctypes.c_ssize_t)
            def on_lang(_module2, _rtype2, _name2, lang, _param2):
                found.append((name, lang))
                return True
            k32.EnumResourceLanguagesW(module, rtype_p, name_p(name),
                                       on_lang, 0)
            return True

        k32.EnumResourceNamesW(module, rtype_p, _ENUMRESNAMEPROC(on_name), 0)
    finally:
        k32.FreeLibrary(module)
    return found


def _read_resource(path: str, rtype: int, name, lang: int) -> bytes:
    """读出一个资源的原始字节（LOAD_LIBRARY_AS_DATAFILE 模块上可用）。"""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.LoadLibraryExW.restype = ctypes.c_void_p
    k32.LoadLibraryExW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, wt.DWORD]
    k32.FindResourceW.restype = ctypes.c_void_p
    k32.FindResourceW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    k32.LoadResource.restype = ctypes.c_void_p
    k32.LoadResource.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k32.SizeofResource.restype = wt.DWORD
    k32.SizeofResource.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k32.LockResource.restype = ctypes.c_void_p
    k32.LockResource.argtypes = [ctypes.c_void_p]
    k32.FreeLibrary.argtypes = [ctypes.c_void_p]
    module = k32.LoadLibraryExW(path, None, _LOAD_AS_DATA)
    if not module:
        raise OSError(f"LoadLibraryExW: {ctypes.GetLastError()}")
    try:
        name_p = ctypes.c_void_p(name) if isinstance(name, int) \
            else ctypes.c_wchar_p(name)
        found = k32.FindResourceW(module, name_p, ctypes.c_void_p(rtype))
        if not found:
            raise OSError(f"FindResourceW: {ctypes.GetLastError()}")
        loaded = k32.LoadResource(module, found)
        if not loaded:
            raise OSError(f"LoadResource: {ctypes.GetLastError()}")
        size = k32.SizeofResource(module, found)
        ptr = k32.LockResource(loaded)
        if not ptr or not size:
            raise OSError("LockResource failed")
        return ctypes.string_at(ptr, size)
    finally:
        k32.FreeLibrary(module)


def _write_resource(handle, rtype: int, name, lang: int, data: bytes) -> bool:
    k32 = ctypes.windll.kernel32
    name_p = ctypes.c_void_p(name) if isinstance(name, int) else ctypes.c_wchar_p(name)
    return bool(k32.UpdateResourceW(handle, ctypes.c_void_p(rtype), name_p,
                                    lang, data, len(data)))


def _delete_resource(handle, rtype: int, name, lang: int) -> bool:
    k32 = ctypes.windll.kernel32
    name_p = ctypes.c_void_p(name) if isinstance(name, int) else ctypes.c_wchar_p(name)
    return bool(k32.UpdateResourceW(handle, ctypes.c_void_p(rtype), name_p,
                                    lang, None, 0))


def icon_entries(path: str) -> list[tuple]:
    """宿主 exe 的图标资源 [(rtype, name, lang)] 列表（自检/替换用）。

    类型必须随条目携带：组与位图的 (name, lang) 可能完全相同
    （pythonw 组 = 序号 1，位图 = 序号 1..12），只按 (name, lang)
    区分会把位图误判成组，第二次删除/写入必炸 87。
    """
    return ([(RT_GROUP_ICON, n, l) for n, l in _enum_res_entries(path, RT_GROUP_ICON)]
            + [(RT_ICON, n, l) for n, l in _enum_res_entries(path, RT_ICON)])


def icon_signature(path: str) -> str:
    """图标内容的短指纹：(rtype, name, lang, 字节哈希) 排序拼接。自检比对用。"""
    import hashlib
    parts = []
    for rtype, name, lang in icon_entries(path):
        try:
            data = _read_resource(path, rtype, name, lang)
        except OSError:
            continue
        parts.append(f"{rtype}:{name}:{lang}:{hashlib.sha1(data).hexdigest()[:8]}")
    return ";".join(sorted(parts))


def neutralize_icons(target: str, identity_source: str) -> str:
    """把 target 的图标资源整体换成 identity_source（conhost）的。

    先删 target 已有图标（全部 rtype × name × lang），再把源图标逐个搬入——
    组与位图都要搬，只搬组不搬 RT_ICON 会得到指向不存在位图的死组。
    返回 neutralized / already / failed(...)。
    """
    k32 = ctypes.windll.kernel32
    try:
        target_icons = icon_entries(target)
        source_icons = icon_entries(identity_source)
    except OSError as error:
        return f"failed(enum: {error})"
    if not source_icons:
        return "failed(source has no icons)"
    if not target_icons:
        return "already"
    if sorted(target_icons) == sorted(source_icons):
        return "already"

    k32.BeginUpdateResourceW.restype = ctypes.c_void_p
    k32.BeginUpdateResourceW.argtypes = [wt.LPCWSTR, wt.BOOL]
    k32.UpdateResourceW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                    wt.WORD, ctypes.c_void_p, wt.DWORD]
    k32.UpdateResourceW.restype = wt.BOOL
    k32.EndUpdateResourceW.argtypes = [ctypes.c_void_p, wt.BOOL]
    k32.EndUpdateResourceW.restype = wt.BOOL

    handle = k32.BeginUpdateResourceW(target, False)
    if not handle:
        err = ctypes.GetLastError()
        if err in (5, 32):                    # 拒绝访问 / 共享冲突 = 宿主正在运行
            return f"locked(BeginUpdateResource: {err})"
        return f"failed(BeginUpdateResource: {err})"
    error = None
    try:
        for rtype, name, lang in target_icons:
            if not _delete_resource(handle, rtype, name, lang):
                error = f"delete {rtype}/{name!r} lang={lang:#x}: {ctypes.GetLastError()}"
                break
        if error is None:
            for rtype, name, lang in source_icons:
                data = _read_resource(identity_source, rtype, name, lang)
                if not _write_resource(handle, rtype, name, lang, data):
                    error = f"write {rtype}/{name!r} lang={lang:#x}: {ctypes.GetLastError()}"
                    break
    except OSError as exc:
        error = str(exc)
    if error is not None:
        k32.EndUpdateResourceW(handle, True)
        return f"failed({error})"
    if not k32.EndUpdateResourceW(handle, False):
        return f"failed(EndUpdateResource: {ctypes.GetLastError()})"

    try:
        if icon_signature(target) != icon_signature(identity_source):
            return "failed(verify)"
    except OSError as error:
        return f"failed(verify: {error})"
    return "neutralized"
