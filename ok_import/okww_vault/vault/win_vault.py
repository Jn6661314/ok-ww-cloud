"""okww-vault 的 Win32 原生隔离原语（纯 ctypes，无第三方依赖、无驱动、无 Hyper-V）。

提供的隔离层：
  1. AppContainer profile + AppContainer SID + Low IL 受限令牌（用户态句柄/资源隔离）
  2. 独立 WindowStation / Desktop（窗口枚举、钩子、GUI 消息隔离）
  3. Job Object（生命周期约束，防止容器子进程残留）
  4. 可选独立 Windows 子会话（复用 ok.child_session 的能力探测）

边界说明（稳定 OS 事实，不夸大）：
  Windows 的进程枚举 API（NtQuerySystemInformation / Toolhelp / WTSEnumerateProcesses）
  返回系统全部进程的 PID 与映像名；上述隔离限制的是「打开句柄 / 窗口消息 / 资源访问」，
  不是「从系统进程表消失」。ACE 的内核驱动同样可以枚举进程。
  本模块解决的是「游戏留在真机、okww 在独立空间、无 VM 硬件特征、
  用户态跨进程探测面最小化」，不承诺内核级不可见，也不承诺防封。
"""
from __future__ import annotations

import ctypes
import os
import struct
import sys
from ctypes import wintypes
from pathlib import Path

IS_WINDOWS = os.name == 'nt'

# --- token / security constants ---
TOKEN_QUERY = 0x0008
TOKEN_DUPLICATE = 0x0002
TOKEN_ADJUST_PRIVILEGES = 0x0020
TOKEN_ASSIGN_PRIMARY = 0x0001
TOKEN_ALL_ACCESS = 0x000F01FF
SECURITY_IMPERSONATION = 2
TOKEN_PRIMARY = 1
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_TERMINATE = 0x0001
STILL_ACTIVE = 259

TokenIntegrityLevel = 25
TokenCapabilities = 30
TokenAppContainerSid = 31
SECURITY_MANDATORY_LOW_RID = 0x00001000
SECURITY_MANDATORY_LABEL_AUTHORITY = (0, 0, 0, 0, 0, 16)

# AppContainer capability SIDs（WinCapabilityInternetClientSid=85 等，S-1-15-3-*）
CAPABILITY_SIDS = {
    'internet_client': 'S-1-15-3-1',
    'internet_client_server': 'S-1-15-3-2',
    'private_network': 'S-1-15-3-3',
}

SE_FILE_OBJECT = 1
DACL_SECURITY_INFORMATION = 0x00000004
GRANT_ACCESS = 1
OBJECT_INHERIT_ACE = 0x01
CONTAINER_INHERIT_ACE = 0x02
TRUSTEE_IS_SID = 0
TRUSTEE_IS_USER = 1
FILE_ALL_ACCESS = 0x001F01FF

# --- process / window station constants ---
CREATE_UNICODE_ENVIRONMENT = 0x00000400
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
WINSTA_ALL_ACCESS = 0x0000037B
DESKTOP_ALL_ACCESS = 0x000003FF
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JobObjectExtendedLimitInformation = 9


class _SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [('Sid', ctypes.c_void_p), ('Attributes', wintypes.DWORD)]


class _TOKEN_MANDATORY_LABEL(ctypes.Structure):
    _fields_ = [('Label', _SID_AND_ATTRIBUTES)]


class _TOKEN_APPCONTAINER_INFORMATION(ctypes.Structure):
    _fields_ = [('TokenAppContainer', ctypes.c_void_p)]


class _TOKEN_USER(ctypes.Structure):
    _fields_ = [('User', _SID_AND_ATTRIBUTES)]


class _STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ('cb', wintypes.DWORD),
        ('lpReserved', wintypes.LPWSTR),
        ('lpDesktop', wintypes.LPWSTR),
        ('lpTitle', wintypes.LPWSTR),
        ('dwX', wintypes.DWORD),
        ('dwY', wintypes.DWORD),
        ('dwXSize', wintypes.DWORD),
        ('dwYSize', wintypes.DWORD),
        ('dwXCountChars', wintypes.DWORD),
        ('dwYCountChars', wintypes.DWORD),
        ('dwFillAttribute', wintypes.DWORD),
        ('dwFlags', wintypes.DWORD),
        ('wShowWindow', wintypes.WORD),
        ('cbReserved2', wintypes.WORD),
        ('lpReserved2', ctypes.c_void_p),
        ('hStdInput', wintypes.HANDLE),
        ('hStdOutput', wintypes.HANDLE),
        ('hStdError', wintypes.HANDLE),
    ]


class _PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ('hProcess', wintypes.HANDLE),
        ('hThread', wintypes.HANDLE),
        ('dwProcessId', wintypes.DWORD),
        ('dwThreadId', wintypes.DWORD),
    ]


class _TRUSTEE_W(ctypes.Structure):
    _fields_ = [
        ('pMultipleTrustee', ctypes.c_void_p),
        ('MultipleTrusteeOperation', ctypes.c_int),
        ('TrusteeForm', ctypes.c_int),
        ('TrusteeType', ctypes.c_int),
        ('ptstrName', ctypes.c_void_p),
    ]


class _EXPLICIT_ACCESS_W(ctypes.Structure):
    _fields_ = [
        ('grfAccessPermissions', wintypes.DWORD),
        ('grfAccessMode', ctypes.c_int),
        ('grfInheritance', wintypes.DWORD),
        ('Trustee', _TRUSTEE_W),
    ]


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [(name, ctypes.c_ulonglong) for name in (
        'ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount',
        'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount')]


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ('PerProcessUserTimeLimit', ctypes.c_longlong),
        ('PerJobUserTimeLimit', ctypes.c_longlong),
        ('LimitFlags', wintypes.DWORD),
        ('MinimumWorkingSetSize', ctypes.c_size_t),
        ('MaximumWorkingSetSize', ctypes.c_size_t),
        ('ActiveProcessLimit', wintypes.DWORD),
        ('Affinity', ctypes.c_size_t),
        ('PriorityClass', wintypes.DWORD),
        ('SchedulingClass', wintypes.DWORD),
    ]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ('BasicLimitInformation', _JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ('IoInfo', _IO_COUNTERS),
        ('ProcessMemoryLimit', ctypes.c_size_t),
        ('JobMemoryLimit', ctypes.c_size_t),
        ('PeakProcessMemoryUsed', ctypes.c_size_t),
        ('PeakJobMemoryUsed', ctypes.c_size_t),
    ]


class _SECURITY_CAPABILITIES(ctypes.Structure):
    _fields_ = [
        ('AppContainerSid', ctypes.c_void_p),
        ('CapabilityCount', wintypes.DWORD),
        ('Capabilities', ctypes.c_void_p),
    ]


class _STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [
        ('StartupInfo', _STARTUPINFOW),
        ('lpAttributeList', ctypes.c_void_p),
    ]


def _advapi():
    lib = ctypes.WinDLL('advapi32', use_last_error=True)
    lib.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    lib.DuplicateTokenEx.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
        ctypes.POINTER(wintypes.HANDLE)]
    lib.SetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    lib.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    lib.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    lib.CreateProcessAsUserW.argtypes = [
        wintypes.HANDLE, wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
        wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
        ctypes.POINTER(_STARTUPINFOW), ctypes.POINTER(_PROCESS_INFORMATION)]
    lib.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p)]
    lib.SetEntriesInAclW.argtypes = [
        wintypes.DWORD, ctypes.POINTER(_EXPLICIT_ACCESS_W), ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p)]
    lib.SetNamedSecurityInfoW.argtypes = [
        wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p]
    return lib


def _userenv():
    lib = ctypes.WinDLL('userenv', use_last_error=True)
    lib.CreateAppContainerProfile.argtypes = [
        wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
        wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    lib.CreateAppContainerProfile.restype = ctypes.c_long
    lib.DeriveAppContainerSidFromAppContainerName.argtypes = [
        wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    lib.DeriveAppContainerSidFromAppContainerName.restype = ctypes.c_long
    lib.DeleteAppContainerProfile.argtypes = [wintypes.LPCWSTR]
    lib.DeleteAppContainerProfile.restype = ctypes.c_long
    return lib


def _kernel32():
    lib = ctypes.WinDLL('kernel32', use_last_error=True)
    lib.CreateProcessW.argtypes = [
        wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
        wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
        ctypes.c_void_p, ctypes.POINTER(_PROCESS_INFORMATION)]
    lib.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    lib.OpenProcess.restype = wintypes.HANDLE
    lib.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    lib.CreateJobObjectW.restype = wintypes.HANDLE
    lib.OpenJobObjectW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    lib.OpenJobObjectW.restype = wintypes.HANDLE
    lib.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    lib.TerminateJobObject.restype = wintypes.BOOL
    lib.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    lib.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    lib.LocalFree.argtypes = [ctypes.c_void_p]
    lib.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                                      ctypes.POINTER(ctypes.c_size_t)]
    lib.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t,
                                              ctypes.c_void_p, ctypes.c_size_t,
                                              ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t)]
    lib.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    return lib


def _user32():
    lib = ctypes.WinDLL('user32', use_last_error=True)
    lib.CreateWindowStationW.argtypes = [wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    lib.CreateWindowStationW.restype = wintypes.HANDLE
    lib.OpenWindowStationW.argtypes = [wintypes.LPCWSTR, wintypes.BOOL, wintypes.DWORD]
    lib.OpenWindowStationW.restype = wintypes.HANDLE
    lib.CreateDesktopW.argtypes = [
        wintypes.LPWSTR, wintypes.LPWSTR, ctypes.c_void_p, wintypes.DWORD,
        wintypes.DWORD, ctypes.c_void_p]
    lib.CreateDesktopW.restype = wintypes.HANDLE
    lib.OpenDesktopW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    lib.OpenDesktopW.restype = wintypes.HANDLE
    lib.SetProcessWindowStation.argtypes = [wintypes.HANDLE]
    lib.SetThreadDesktop.argtypes = [wintypes.HANDLE]
    return lib


def _free_sid(advapi, sid):
    if sid:
        advapi.FreeSid(sid if isinstance(sid, ctypes.c_void_p) else ctypes.c_void_p(sid))


def _sid_to_string(advapi, sid) -> str:
    text = wintypes.LPWSTR()
    ptr = sid if isinstance(sid, ctypes.c_void_p) else ctypes.c_void_p(sid)
    if advapi.ConvertSidToStringSidW(ptr, ctypes.byref(text)):
        try:
            return text.value or ''
        finally:
            _kernel32().LocalFree(text)
    return ''


def string_to_sid(sid_string: str):
    advapi = _advapi()
    sid = ctypes.c_void_p()
    if not advapi.ConvertStringSidToSidW(sid_string, ctypes.byref(sid)):
        raise ctypes.WinError(ctypes.get_last_error())
    return sid


def current_user_sid_string() -> str:
    if not IS_WINDOWS:
        return ''
    advapi = _advapi()
    k32 = _kernel32()
    token = wintypes.HANDLE()
    if not advapi.OpenProcessToken(k32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)):
        return ''
    try:
        size = wintypes.DWORD()
        advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))
        buf = ctypes.create_string_buffer(size.value or 64)
        if not advapi.GetTokenInformation(token, 1, buf, len(buf), ctypes.byref(size)):
            return ''
        user = ctypes.cast(buf, ctypes.POINTER(_TOKEN_USER)).contents
        return _sid_to_string(advapi, user.User.Sid)
    finally:
        k32.CloseHandle(token)


def _low_label_acl() -> ctypes.Array:
    """构造带 SYSTEM_MANDATORY_LABEL_ACE(S-1-16-4096, NO_WRITE_UP) 的绝对 ACL。

    SetNamedSecurityInfoW 的第 7 个参数是 PACL（不是 PSECURITY_DESCRIPTOR），
    因此必须传绝对 ACL 字节；传 self-relative SD 会静默写入空 SACL 而返回成功。
    """
    sid = struct.pack('<BB6sI', 1, 1, bytes([0, 0, 0, 0, 0, 16]), SECURITY_MANDATORY_LOW_RID)
    ace = struct.pack('<BBHI', 0x11, 0, 8 + len(sid), 0x00000001) + sid
    acl = struct.pack('<BBHHH', 4, 0, 8 + len(ace), 1, 0) + ace
    return ctypes.create_string_buffer(acl, len(acl))


def set_low_integrity_label(path: str | Path) -> bool:
    """给私有对象打 Low 完整性标签（S:(ML;;NW;;;LW)），使 Low IL 容器进程可读写/加载。

    需要调用方对目标有 WRITE_DAC（通常要求先给当前用户 SID 授予完全控制）。
    """
    if not IS_WINDOWS:
        return False
    advapi = _advapi()
    return advapi.SetNamedSecurityInfoW(
        str(path), SE_FILE_OBJECT, 0x00000010,  # LABEL_SECURITY_INFORMATION
        None, None, None, _low_label_acl()) == 0


def prepare_private_acl(path: str | Path, app_container_sid: str = '') -> dict:
    """递归给私有根、子目录与现有文件追加当前用户完全控制 + Low IL 标签 + AppContainer SID 权限。

    ACL/标签的继承只作用于之后新建的对象，已存在的目录与可执行映像必须显式补设，
    否则 Low IL 容器进程无法写入 TEMP，也无法加载 Medium IL 的 exe/dll（0xc0000135）。
    """
    root = Path(path)
    if root.is_dir():
        targets = [root] + list(root.rglob('*'))
        dirs = [p for p in targets if p.is_dir()]
        files = [p for p in targets if p.is_file()]
    else:
        targets, dirs, files = [root], [], [root]
    result = {'owner_granted': False, 'low_label': False, 'app_container_granted': False,
              'dirs': len(dirs), 'files': len(files)}
    user_sid = current_user_sid_string()
    result['hardlink_skipped'] = 0
    if not app_container_sid:
        # 默认 Medium IL 受限令牌与当前用户同 SID，不需要补 ACL；只给可写数据目录
        # 打 Low IL 标签，跳过只读 runtime/bridge，避免对硬链接文件做安全描述符传播。
        result['owner_granted'] = bool(user_sid)
        if root.is_dir():
            for sub in root.iterdir():
                if sub.is_dir() and sub.name not in ('runtime', 'bridge'):
                    result['low_label'] |= set_low_integrity_label(sub)
        return result
    for item in targets:
        # 硬链接与宿主共享安全描述符：改 ACL/标签会污染宿主安装目录，必须跳过。
        if item.is_file() and os.name == 'nt' and item.stat().st_nlink > 1:
            result['hardlink_skipped'] += 1
            continue
        # 逐项写显式 ACE（不带继承标志），避免 SetNamedSecurityInfo 对每个目录
        # 触发整棵子树的继承传播，否则几万个 runtime 文件会让启动卡住数分钟。
        if user_sid:
            result['owner_granted'] = True
        if item.is_dir():
            result['low_label'] |= set_low_integrity_label(item)
        result['app_container_granted'] |= grant_app_container_access(
            item, app_container_sid, inherit=False)
    return result


def capabilities() -> dict:
    """只读探测本机可用的隔离能力（doctor 使用）。"""
    result = {
        'windows': IS_WINDOWS,
        'app_container_api': False,
        'create_process_as_user': False,
        'private_desktop_api': False,
        'job_object_api': False,
        'child_sessions_enabled': False,
        'current_session': None,
        'is_admin': False,
        'hypervisor_present': False,
        'reliance': 'OS-level container only; no Hyper-V / VMware dependency',
    }
    if not IS_WINDOWS:
        return result
    try:
        result['app_container_api'] = hasattr(_userenv(), 'CreateAppContainerProfile')
        result['create_process_as_user'] = hasattr(_advapi(), 'CreateProcessAsUserW')
        result['private_desktop_api'] = hasattr(_user32(), 'CreateWindowStationW') and hasattr(_user32(), 'CreateDesktopW')
        result['job_object_api'] = hasattr(_kernel32(), 'CreateJobObjectW')
    except OSError:
        pass
    try:
        wts = ctypes.WinDLL('wtsapi32', use_last_error=True)
        flag = wintypes.BOOL()
        if wts.WTSIsChildSessionsEnabled(ctypes.byref(flag)):
            result['child_sessions_enabled'] = bool(flag.value)
        session = wintypes.DWORD()
        k = _kernel32()
        if k.ProcessIdToSessionId(k.GetCurrentProcessId(), ctypes.byref(session)):
            result['current_session'] = int(session.value)
    except (OSError, AttributeError):
        pass
    try:
        result['is_admin'] = bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        pass
    try:
        # CPUID leaf 1, ECX bit 31 = hypervisor present（只读，不修改任何状态）
        regs = (ctypes.c_uint * 4)()
        ctypes.windll.msvcrt.__cpuidex(regs, 1, 0)
        result['hypervisor_present'] = bool(regs[2] & (1 << 31))
    except Exception:
        pass
    return result


# ---------------------------------------------------------------------------
# AppContainer profile
# ---------------------------------------------------------------------------

def create_app_container(profile_name: str, display_name: str = '') -> dict:
    """创建（或复用）AppContainer profile，返回 SID 字符串。"""
    if not IS_WINDOWS:
        raise RuntimeError('AppContainer 仅 Windows 支持')
    userenv = _userenv()
    sid = ctypes.c_void_p()
    hr = userenv.CreateAppContainerProfile(
        profile_name, display_name or profile_name,
        'okww-vault isolated runtime', None, 0, ctypes.byref(sid)) & 0xFFFFFFFF
    if hr in (0x800700B7, 0x80070050):  # ERROR_ALREADY_EXISTS / ERROR_FILE_EXISTS
        hr = userenv.DeriveAppContainerSidFromAppContainerName(
            profile_name, ctypes.byref(sid)) & 0xFFFFFFFF
    if hr != 0:
        raise OSError(f'CreateAppContainerProfile failed: HRESULT 0x{hr:08X}')
    try:
        return {'name': profile_name, 'sid': _sid_to_string(_advapi(), sid)}
    finally:
        _free_sid(_advapi(), sid)


def app_container_sid_string(profile_name: str) -> str:
    if not IS_WINDOWS:
        return ''
    userenv = _userenv()
    sid = ctypes.c_void_p()
    hr = userenv.DeriveAppContainerSidFromAppContainerName(profile_name, ctypes.byref(sid)) & 0xFFFFFFFF
    if hr != 0:
        return ''
    try:
        return _sid_to_string(_advapi(), sid)
    finally:
        _free_sid(_advapi(), sid)


def delete_app_container(profile_name: str) -> bool:
    if not IS_WINDOWS:
        return False
    hr = _userenv().DeleteAppContainerProfile(profile_name) & 0xFFFFFFFF
    return hr == 0 or hr == 0x80070490  # ERROR_FILE_NOT_FOUND = already deleted


def grant_app_container_access(path: str | Path, sid_string: str,
                               access_mask: int = FILE_ALL_ACCESS, *,
                               inherit: bool = True) -> bool:
    """给对象追加 SID 的 ACE。inherit=False 时只作用于该对象，不触发子树继承传播。"""
    if not IS_WINDOWS or not sid_string:
        return False
    advapi = _advapi()
    k32 = _kernel32()
    sid_holder = string_to_sid(sid_string)
    try:
        p_old_dacl = ctypes.c_void_p()
        p_sd = ctypes.c_void_p()
        err = advapi.GetNamedSecurityInfoW(
            str(path), SE_FILE_OBJECT, DACL_SECURITY_INFORMATION,
            None, None, ctypes.byref(p_old_dacl), None, ctypes.byref(p_sd))
        if err != 0:  # GetNamedSecurityInfoW 返回 Win32 error code，0 = ERROR_SUCCESS
            return False
        try:
            ea = _EXPLICIT_ACCESS_W()
            ea.grfAccessPermissions = access_mask
            ea.grfAccessMode = GRANT_ACCESS
            ea.grfInheritance = (OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE) if inherit else 0
            ea.Trustee.TrusteeForm = TRUSTEE_IS_SID
            ea.Trustee.TrusteeType = TRUSTEE_IS_USER
            ea.Trustee.ptstrName = ctypes.c_void_p(sid_holder.value)
            p_new_dacl = ctypes.c_void_p()
            if advapi.SetEntriesInAclW(1, ctypes.byref(ea), p_old_dacl, ctypes.byref(p_new_dacl)) != 0:
                return False
            try:
                return advapi.SetNamedSecurityInfoW(
                    str(path), SE_FILE_OBJECT, DACL_SECURITY_INFORMATION,
                    None, None, p_new_dacl, None) == 0
            finally:
                if p_new_dacl.value:
                    k32.LocalFree(p_new_dacl)
        finally:
            if p_sd.value:
                k32.LocalFree(p_sd)
    finally:
        if sid_holder.value:
            _free_sid(advapi, sid_holder)


def _low_integrity_sid():
    """返回 (_TOKEN_MANDATORY_LABEL, sid_holder)；调用方用完需释放 sid_holder。"""
    sid_holder = string_to_sid('S-1-16-4096')  # Low Mandatory Level
    info = _SID_AND_ATTRIBUTES()
    info.Attributes = 0x00000020  # SE_GROUP_INTEGRITY
    info.Sid = ctypes.c_void_p(sid_holder.value)
    label = _TOKEN_MANDATORY_LABEL()
    label.Label = info
    return label, sid_holder


_DISABLE_ADMIN_SIDS = ('S-1-5-32-544', 'S-1-5-114', 'S-1-5-32-547')
DISABLE_MAX_PRIVILEGE = 0x00000001


def build_isolated_token(profile_name: str, *, low_il: bool = False,
                         capabilities_list=('internet_client',)) -> tuple:
    """构造受限令牌，返回 (token_handle, layer_name, detail)。

    默认用 CreateRestrictedToken(DISABLE_MAX_PRIVILEGE) 禁用管理员/_POWER_USER SID 与高危特权，
    保持 Medium IL，兼容全部 Python 扩展、GPU/浏览器与游戏桥接；
    low_il=True 时额外降到 Low IL（实验性，部分 Windows 环境会阻止加载 DLL，默认关闭）。
    调用方负责 CloseHandle(token_handle)。
    """
    if not IS_WINDOWS:
        return None, 'none', 'not windows'
    advapi = _advapi()
    k32 = _kernel32()
    advapi.CreateRestrictedToken.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
        wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
        ctypes.POINTER(wintypes.HANDLE)]
    current = wintypes.HANDLE()
    if not advapi.OpenProcessToken(k32.GetCurrentProcess(), TOKEN_ALL_ACCESS, ctypes.byref(current)):
        return None, 'none', f'OpenProcessToken failed: {ctypes.get_last_error()}'
    try:
        sids = []
        try:
            sids = [string_to_sid(s) for s in _DISABLE_ADMIN_SIDS]
            arr = (_SID_AND_ATTRIBUTES * len(sids))()
            for idx, sid in enumerate(sids):
                arr[idx].Sid = ctypes.c_void_p(sid.value)
                arr[idx].Attributes = 0
            restricted = wintypes.HANDLE()
            if advapi.CreateRestrictedToken(
                    current, DISABLE_MAX_PRIVILEGE, len(arr), arr, 0, None, 0, None,
                    ctypes.byref(restricted)):
                if low_il:
                    label, label_sid = _low_integrity_sid()
                    try:
                        il_ok = advapi.SetTokenInformation(
                            restricted, TokenIntegrityLevel, ctypes.byref(label), ctypes.sizeof(label))
                    finally:
                        _free_sid(advapi, label_sid)
                    if not il_ok:
                        err = ctypes.get_last_error()
                        k32.CloseHandle(restricted)
                        return None, 'none', f'SetTokenInformation(LowIL) failed: {err}'
                    return restricted, 'low_il', 'Low IL restricted token (experimental)'
                return restricted, 'restricted_medium', (
                    'Medium IL restricted token (DISABLE_MAX_PRIVILEGE, admin SIDs disabled)')
            reason = f'CreateRestrictedToken failed: {ctypes.get_last_error()}'
        finally:
            for sid in sids:
                _free_sid(advapi, sid)
        # 兜底：普通复制令牌
        dup = wintypes.HANDLE()
        if not advapi.DuplicateTokenEx(
                current, TOKEN_ALL_ACCESS, None, SECURITY_IMPERSONATION, TOKEN_PRIMARY,
                ctypes.byref(dup)):
            return None, 'none', reason
        return dup, 'plain', reason
    finally:
        k32.CloseHandle(current)


# ---------------------------------------------------------------------------
# 独立 WindowStation / Desktop
# ---------------------------------------------------------------------------

def create_private_desktop(station_name: str, desktop_name: str = 'vault') -> tuple:
    """在当前会话创建独立 WindowStation + Desktop。

    返回 (winsta_handle, desktop_full_name, detail)。失败返回 (None, '', reason)。
    """
    if not IS_WINDOWS:
        return None, '', 'not windows'
    user32 = _user32()
    k32 = _kernel32()
    winsta = user32.CreateWindowStationW(station_name, 0, WINSTA_ALL_ACCESS, None)
    if winsta:
        desktop = user32.CreateDesktopW(desktop_name, None, None, 0, DESKTOP_ALL_ACCESS, None)
        if desktop:
            k32.CloseHandle(desktop)
            return winsta, f'{station_name}\\{desktop_name}', 'independent window station + desktop'
        err = ctypes.get_last_error()
        k32.CloseHandle(winsta)
        return None, '', f'CreateDesktopW failed: {err}'
    # 降级：在当前 WinSta0 下创建独立桌面（仍能隔离窗口枚举、跨桌面钩子与 GUI 消息）
    winsta = user32.OpenWindowStationW('WinSta0', False, WINSTA_ALL_ACCESS)
    if not winsta:
        return None, '', f'CreateWindowStationW failed: {ctypes.get_last_error()}'
    try:
        desktop = user32.CreateDesktopW(desktop_name, None, None, 0, DESKTOP_ALL_ACCESS, None)
        if not desktop:
            # 上一次容器异常退出可能留下同名桌面，直接复用，避免重复启动时报 Access Denied。
            desktop = user32.OpenDesktopW(desktop_name, 0, False, DESKTOP_ALL_ACCESS)
        if not desktop:
            return None, '', f'CreateDesktopW(WinSta0) failed: {ctypes.get_last_error()}'
        k32.CloseHandle(desktop)
        return None, f'WinSta0\\{desktop_name}', 'independent desktop in WinSta0'
    finally:
        k32.CloseHandle(winsta)


def close_private_desktop(winsta_handle) -> None:
    if winsta_handle and IS_WINDOWS:
        _kernel32().CloseHandle(winsta_handle)


# ---------------------------------------------------------------------------
# Job Object
# ---------------------------------------------------------------------------

def is_child_session() -> bool:
    """当前进程是否运行在 Windows 子会话中。"""
    if not IS_WINDOWS:
        return False
    try:
        wts = ctypes.WinDLL('wtsapi32', use_last_error=True)
        session = wintypes.ULONG()
        if wts.WTSGetChildSessionId(ctypes.byref(session)) and session.value != 0xFFFFFFFF:
            return True
    except (OSError, AttributeError):
        pass
    return False


def create_job(name: str | None = None, *, kill_on_close: bool = False):
    if not IS_WINDOWS:
        return None
    k32 = _kernel32()
    job = k32.CreateJobObjectW(None, name)
    if not job:
        return None
    if kill_on_close:
        info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(
                job, JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info)):
            k32.CloseHandle(job)
            return None
    return job


def set_job_kill_on_close(job) -> bool:
    if not job or not IS_WINDOWS:
        return False
    info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    return bool(_kernel32().SetInformationJobObject(
        job, JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info)))


def open_job(name: str, access: int = 0x001F001F):
    if not name or not IS_WINDOWS:
        return None
    handle = _kernel32().OpenJobObjectW(access, False, str(name))
    return handle or None


def terminate_job(job) -> bool:
    if not job or not IS_WINDOWS:
        return False
    return bool(_kernel32().TerminateJobObject(job, 0))


def set_handle_inheritable(handle, inheritable: bool = True) -> bool:
    if not IS_WINDOWS or not handle:
        return False
    flags = 1 if inheritable else 0
    return bool(_kernel32().SetHandleInformation(handle, 1, flags))


def assign_job(job, pid: int) -> bool:
    if not job or not IS_WINDOWS:
        return False
    k32 = _kernel32()
    # AssignProcessToJobObject 需要 SET_QUOTA 权限，缺少时 OpenProcess 会直接失败。
    proc = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_TERMINATE | 0x0100, False, int(pid))
    if not proc:
        return False
    try:
        return bool(k32.AssignProcessToJobObject(job, proc))
    finally:
        k32.CloseHandle(proc)


def close_job(job) -> None:
    if job and IS_WINDOWS:
        _kernel32().CloseHandle(job)


# ---------------------------------------------------------------------------
# 进程启动 / 停止
# ---------------------------------------------------------------------------

def start_isolated_process(cmd: list[str], env: dict, cwd: str, *,
                           token=None, desktop: str = '', hide_window: bool = True,
                           app_container_sid: str = '',
                           capabilities_list=('internet_client',)) -> dict:
    """以隔离令牌/AppContainer/私有桌面启动进程，返回 {'pid': int, 'api': str}。

    AppContainer 通过 PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES 生效
    （这是 Windows 官方唯一支持的 AppContainer 进程启动方式）。
    """
    if not IS_WINDOWS:
        raise RuntimeError('独立容器模式仅 Windows 支持')
    advapi = _advapi()
    k32 = _kernel32()
    si = _STARTUPINFOW()
    si.cb = ctypes.sizeof(si)
    if desktop:
        si.lpDesktop = desktop
    if hide_window:
        si.dwFlags |= 0x00000001  # STARTF_USESHOWWINDOW
        si.wShowWindow = 0        # SW_HIDE
    pi = _PROCESS_INFORMATION()
    command_line = ' '.join(f'"{arg}"' if (' ' in str(arg) and not str(arg).startswith('"')) else str(arg)
                            for arg in cmd)
    env_block = '\0'.join(f'{k}={v}' for k, v in env.items()) + '\0\0'
    flags = CREATE_UNICODE_ENVIRONMENT | CREATE_NEW_PROCESS_GROUP
    if hide_window:
        flags |= CREATE_NO_WINDOW

    attr_buf = None
    cap_sids = []
    sec_cap = _SECURITY_CAPABILITIES()
    start_info = si
    if app_container_sid and not token:
        sid_ptr = string_to_sid(app_container_sid)
        cap_sids.append(sid_ptr)
        valid_caps = [CAPABILITY_SIDS[k] for k in capabilities_list if k in CAPABILITY_SIDS]
        arr = None
        if valid_caps:
            arr = (_SID_AND_ATTRIBUTES * len(valid_caps))()
            for index, sid_text in enumerate(valid_caps):
                cap = string_to_sid(sid_text)
                cap_sids.append(cap)
                arr[index].Sid = ctypes.c_void_p(cap.value)
                arr[index].Attributes = 0x00000004  # SE_GROUP_ENABLED
        sec_cap.AppContainerSid = ctypes.c_void_p(sid_ptr.value)
        sec_cap.CapabilityCount = len(valid_caps)
        sec_cap.Capabilities = ctypes.cast(arr, ctypes.c_void_p) if arr is not None else None
        size = ctypes.c_size_t()
        k32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        attr_buf = ctypes.create_string_buffer(size.value or 1024)
        if not k32.InitializeProcThreadAttributeList(attr_buf, 1, 0, ctypes.byref(size)):
            raise OSError(f'InitializeProcThreadAttributeList failed: {ctypes.get_last_error()}')
        if not k32.UpdateProcThreadAttribute(
                attr_buf, 0, PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
                ctypes.byref(sec_cap), ctypes.sizeof(sec_cap), None, None):
            raise OSError(f'UpdateProcThreadAttribute(SecurityCapabilities) failed: {ctypes.get_last_error()}')
        ex = _STARTUPINFOEXW()
        ex.StartupInfo = si
        ex.StartupInfo.cb = ctypes.sizeof(ex)  # STARTUPINFOEXW 要求 cb 含扩展字段
        ex.lpAttributeList = ctypes.cast(attr_buf, ctypes.c_void_p)
        start_info = ex
        flags |= EXTENDED_STARTUPINFO_PRESENT
        fn = 'CreateProcessW(AppContainer)'
    elif token:
        fn = 'CreateProcessAsUserW'
    else:
        fn = 'CreateProcessW'

    try:
        if token:
            ok = advapi.CreateProcessAsUserW(
                token, None, command_line, None, None, False, flags,
                env_block, cwd, ctypes.byref(start_info), ctypes.byref(pi))
        else:
            ok = k32.CreateProcessW(
                None, command_line, None, None, False, flags,
                env_block, cwd, ctypes.byref(start_info), ctypes.byref(pi))
        if not ok:
            raise OSError(f'{fn} failed: {ctypes.get_last_error()}')
        pid = int(pi.dwProcessId)
        k32.CloseHandle(pi.hThread)
        k32.CloseHandle(pi.hProcess)
        return {'pid': pid, 'api': fn}
    finally:
        if attr_buf:
            k32.DeleteProcThreadAttributeList(attr_buf)
        for sid in cap_sids:
            _free_sid(advapi, sid)


def exit_code(pid: int) -> int | None:
    """返回进程退出码；仍在运行返回 None，无法打开返回 -1。"""
    if not pid or not IS_WINDOWS:
        return None
    k32 = _kernel32()
    handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return -1
    try:
        code = wintypes.DWORD()
        if k32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return None if code.value == STILL_ACTIVE else int(code.value)
        return -1
    finally:
        k32.CloseHandle(handle)


def is_alive(pid: int) -> bool:
    if not pid or not IS_WINDOWS:
        return False
    k32 = _kernel32()
    handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        return bool(k32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == STILL_ACTIVE
    finally:
        k32.CloseHandle(handle)


def terminate(pid: int) -> bool:
    if not pid or not IS_WINDOWS:
        return False
    k32 = _kernel32()
    handle = k32.OpenProcess(PROCESS_TERMINATE, False, int(pid))
    if not handle:
        return False
    try:
        return bool(k32.TerminateProcess(handle, 0))
    finally:
        k32.CloseHandle(handle)
