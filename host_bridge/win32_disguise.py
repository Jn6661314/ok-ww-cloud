"""Win32 窗口 / 托盘 / 控制台身份伪装（纯 ctypes，无第三方依赖）。

伪装层只创建隐藏窗口与托盘项，不抢前台、不遮挡游戏窗口，也不会进入
list_windows()（IsWindowVisible 为 False），因此不影响 /info 与坐标换算。
"""
from __future__ import annotations

import ctypes
import os
import sys
import threading
from ctypes import wintypes
from pathlib import Path

from disguise_profiles import DisguiseProfile

if sys.platform == 'win32':
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    shell32 = ctypes.WinDLL('shell32', use_last_error=True)
else:
    user32 = kernel32 = shell32 = None

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                             wintypes.WPARAM, wintypes.LPARAM)
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_TIMER = 0x0113
WM_USER = 0x0400
NIM_ADD = 0x0000
NIM_DELETE = 0x0002
NIF_ICON = 0x0002
NIF_MESSAGE = 0x0001
NIF_TIP = 0x0004
WS_EX_TOOLWINDOW = 0x00000080
WS_OVERLAPPED = 0x00000000
IDI_APPLICATION = 32512
LR_LOADFROMFILE = 0x0010

if sys.platform == 'win32':
    user32.RegisterClassW.argtypes = (ctypes.c_void_p,)
    user32.RegisterClassW.restype = wintypes.ATOM
    user32.CreateWindowExW.argtypes = (
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p)
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.SetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPCWSTR)
    user32.SetWindowTextW.restype = wintypes.BOOL
    user32.DestroyWindow.argtypes = (wintypes.HWND,)
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    user32.ShowWindow.restype = wintypes.BOOL
    user32.DefWindowProcW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    kernel32.SetConsoleTitleW.argtypes = (wintypes.LPCWSTR,)
    kernel32.SetConsoleTitleW.restype = wintypes.BOOL
    shell32.ExtractIconExW.argtypes = (
        wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.HICON),
        ctypes.POINTER(wintypes.HICON), wintypes.UINT)
    shell32.ExtractIconExW.restype = wintypes.UINT
    user32.LoadIconW.argtypes = (wintypes.HINSTANCE, wintypes.LPCWSTR)
    user32.LoadIconW.restype = wintypes.HICON
    user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user32.PostMessageW.restype = wintypes.BOOL
    user32.GetMessageW.argtypes = (
        ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT)
    user32.GetMessageW.restype = ctypes.c_int
    user32.TranslateMessage.argtypes = (ctypes.POINTER(wintypes.MSG),)
    user32.DispatchMessageW.argtypes = (ctypes.POINTER(wintypes.MSG),)
    user32.SetTimer.argtypes = (wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p)
    user32.SetTimer.restype = ctypes.c_size_t
    user32.KillTimer.argtypes = (wintypes.HWND, ctypes.c_size_t)
    shell32.Shell_NotifyIconW.argtypes = (wintypes.DWORD, ctypes.c_void_p)
    shell32.Shell_NotifyIconW.restype = wintypes.BOOL
    try:
        kernel32.SetThreadDescription.argtypes = (wintypes.HANDLE, wintypes.LPCWSTR)
        kernel32.SetThreadDescription.restype = ctypes.c_long
    except AttributeError:
        pass


class WNDCLASSW(ctypes.Structure):
    _fields_ = (
        ('style', wintypes.UINT),
        ('lpfnWndProc', WNDPROC),
        ('cbClsExtra', ctypes.c_int),
        ('cbWndExtra', ctypes.c_int),
        ('hInstance', wintypes.HINSTANCE),
        ('hIcon', wintypes.HICON),
        ('hCursor', wintypes.HANDLE),
        ('hbrBackground', wintypes.HBRUSH),
        ('lpszMenuName', wintypes.LPCWSTR),
        ('lpszClassName', wintypes.LPCWSTR),
    )


class GUID(ctypes.Structure):
    _fields_ = (
        ('Data1', wintypes.DWORD), ('Data2', wintypes.WORD),
        ('Data3', wintypes.WORD), ('Data4', ctypes.c_ubyte * 8),
    )


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = (
        ('cbSize', wintypes.DWORD),
        ('hWnd', wintypes.HWND),
        ('uID', wintypes.UINT),
        ('uFlags', wintypes.UINT),
        ('uCallbackMessage', wintypes.UINT),
        ('hIcon', wintypes.HICON),
        ('szTip', wintypes.WCHAR * 128),
        ('dwState', wintypes.DWORD),
        ('dwStateMask', wintypes.DWORD),
        ('szInfo', wintypes.WCHAR * 256),
        ('uVersion', wintypes.UINT),
        ('szInfoTitle', wintypes.WCHAR * 64),
        ('dwInfoFlags', wintypes.DWORD),
        ('guidItem', GUID),
        ('hBalloonIcon', wintypes.HICON),
    )


def _load_profile_icon(profile: DisguiseProfile):
    dll = os.path.expandvars(profile.icon_dll or '')
    hicon = wintypes.HICON()
    if dll and os.path.isfile(dll):
        try:
            n = shell32.ExtractIconExW(dll, int(profile.icon_index), None, ctypes.byref(hicon), 1)
            if n and hicon:
                return hicon
        except Exception:
            pass
    return user32.LoadIconW(None, ctypes.cast(ctypes.c_void_p(IDI_APPLICATION), wintypes.LPCWSTR))


def _set_thread_description(text: str):
    try:
        fn = getattr(kernel32, 'SetThreadDescription', None)
        if fn is not None:
            fn(ctypes.c_void_p(-1), text)
    except Exception:
        pass


class DisguiseContext:
    """持有伪装窗口/托盘句柄，close() 释放。"""

    def __init__(self, profile: DisguiseProfile, tray: bool = False):
        self.profile = profile
        self.tray = bool(tray and profile.enabled)
        self._thread = None
        self._ready = threading.Event()
        self._hwnd = 0
        self._hicon = None
        self._closed = threading.Event()
        if profile.enabled and sys.platform == 'win32':
            self._thread = threading.Thread(
                target=self._run, name='remote-service-ui', daemon=True)
            self._thread.start()
            self._ready.wait(timeout=3.0)
        self._set_console_and_thread()

    def _set_console_and_thread(self):
        if not self.profile.enabled or sys.platform != 'win32':
            return
        try:
            kernel32.SetConsoleTitleW(self.profile.window_title)
        except Exception:
            pass
        _set_thread_description(self.profile.service_name)

    def _run(self):
        profile = self.profile
        try:
            self._hicon = _load_profile_icon(profile)
            wndproc = WNDPROC(self._wndproc)
            cls = WNDCLASSW()
            cls.style = 0
            cls.lpfnWndProc = wndproc
            cls.hInstance = kernel32.GetModuleHandleW(None)
            cls.hIcon = self._hicon or None
            cls.hCursor = None
            cls.hbrBackground = None
            cls.lpszClassName = profile.window_class
            user32.RegisterClassW(ctypes.byref(cls))
            hwnd = user32.CreateWindowExW(
                WS_EX_TOOLWINDOW, profile.window_class, profile.window_title,
                WS_OVERLAPPED, 0, 0, 0, 0, None, None, cls.hInstance, None)
            self._hwnd = int(hwnd or 0)
            if self._hwnd:
                # 隐藏窗口：不进入可见窗口列表，也不抢前台
                user32.ShowWindow(hwnd, 0)
                user32.SetTimer(hwnd, 1, 12000, None)
                if self.tray:
                    self._tray_add(hwnd)
        except Exception:
            pass
        finally:
            self._ready.set()
        try:
            msg = wintypes.MSG()
            while not self._closed.is_set():
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            pass
        if self._hwnd:
            if self.tray:
                self._tray_remove(self._hwnd)
            user32.DestroyWindow(self._hwnd)
            self._hwnd = 0

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_TIMER:
            title = self.profile.idle_title or self.profile.window_title
            try:
                user32.SetWindowTextW(hwnd, title)
            except Exception:
                pass
            return 0
        if msg == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            self._closed.set()
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _tray_add(self, hwnd):
        data = NOTIFYICONDATAW()
        data.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        data.hWnd = hwnd
        data.uID = 1
        data.uFlags = NIF_ICON | NIF_MESSAGE | NIF_TIP
        data.uCallbackMessage = WM_USER + 1
        data.hIcon = self._hicon or None
        data.szTip = (self.profile.tray_tip or self.profile.display_name)[:127]
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(data))

    def _tray_remove(self, hwnd):
        data = NOTIFYICONDATAW()
        data.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        data.hWnd = hwnd
        data.uID = 1
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(data))

    def close(self):
        self._closed.set()
        if self._hwnd and sys.platform == 'win32':
            try:
                user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)


def install(profile: DisguiseProfile, tray: bool = False) -> DisguiseContext:
    return DisguiseContext(profile, tray=tray)
