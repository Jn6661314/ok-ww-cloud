"""GUI input that does not walk through hooked user-mode stubs.

Two things are true about injected input in a protected game:

* ``SendInput`` / ``mouse_event`` / ``keybd_event`` set the injected flag on the
  message the game receives, and a kernel hook sees the calling process.
* ``PostMessage`` from a foreign process is the classic automation primitive; it
  is visible in ``NtUserPostMessage``, and the message itself carries the fact
  that no RIT input produced it.

There is no way to fake hardware input from user mode.  What can be removed is
the *extra* evidence: the user-mode call goes through a private ``syscall``
stub instead of the ``win32u``/``user32`` export another process may have
patched, the input stream gets human-like timing, and ``BlockInput`` - which is
itself a flagged API - is replaced by an equivalent no-op.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import math as _math
import random
import sys
import time

from stealthfw import native, setting

logger = logging.getLogger("stealthfw.input")

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_ABSOLUTE = 0x8000
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_XBUTTONDOWN = 0x020B
WM_XBUTTONUP = 0x020C

_JITTER_MESSAGES = {WM_KEYDOWN, WM_KEYUP, WM_LBUTTONDOWN, WM_LBUTTONUP,
                    WM_RBUTTONDOWN, WM_RBUTTONUP, WM_MBUTTONDOWN, WM_MBUTTONUP,
                    WM_XBUTTONDOWN, WM_XBUTTONUP}

_originals: dict = {}
_patched = False
_block_input_calls = 0
_rng = random.Random()


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_void_p)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_void_p)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


# --------------------------------------------------------------------------
def jitter_bounds() -> tuple[float, float]:
    bounds = setting("input.jitter_ms", [2, 16]) or [0, 0]
    try:
        low, high = float(bounds[0]), float(bounds[1])
    except (TypeError, ValueError, IndexError):
        return 0.0, 0.0
    return min(low, high), max(low, high)


def human_delay() -> float:
    """Sleep a small random amount so input timing is not machine exact.

    分布用对数正态（多数偏小、偶尔偏大的重尾），比均匀分布更接近人类的
    按键间隔统计特征——均匀分布本身可被统计检验识别（2026-12-17 P2 优化）。
    ``input.jitter_ms`` 仍作为 [下限, 软上限]：采样截断到该区间。
    """
    if not setting("input.humanize", True):
        return 0.0
    low, high = jitter_bounds()
    if high <= 0:
        return 0.0
    if low <= 0:
        low = 0.5
    # 中位数取区间的几何中心，sigma 让尾部偶尔贴近上限
    median = (low * high) ** 0.5
    delay = min(max(_rng.lognormvariate(_math.log(median), 0.55), low), high) / 1000.0
    time.sleep(delay)
    return delay


def _jitter_for(message: int) -> None:
    if message in _JITTER_MESSAGES:
        human_delay()


# --------------------------------------------------------------------------
# 点击坐标散布（P1）：同一任务的重复点击不再像素级精确重复。
# 人类落点在目标周围有小幅散布；对鼠标 down 消息生成 ±N px 的三角分布偏移
# （中心密、边缘稀），对应 UP 复用同一偏移（按下与抬起几乎同点，不出现滑步
# 特征）。WM_MOUSEMOVE 不偏移——拖拽轨迹必须精确，落点 ±N px 的偏差对大
# 命中区无害。SendInput 前台路径不在覆盖范围（见 patch_post_message 边界）。
# --------------------------------------------------------------------------
_COORD_DOWN = {WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_MBUTTONDOWN, WM_XBUTTONDOWN}
_COORD_UP = {WM_LBUTTONUP, WM_RBUTTONUP, WM_MBUTTONUP, WM_XBUTTONUP}
# up -> 对应 down 的显式映射（不能用 &~0x1 归一：L 对 0x201/0x202 奇偶相反）
_UP_TO_DOWN = {WM_LBUTTONUP: WM_LBUTTONDOWN, WM_RBUTTONUP: WM_RBUTTONDOWN,
               WM_MBUTTONUP: WM_MBUTTONDOWN, WM_XBUTTONUP: WM_XBUTTONDOWN}
_click_offsets: dict = {}  # (hwnd, down_message) -> (dx, dy)，down 生成 / up 复用


def _pair_key(hwnd: int, message: int) -> tuple:
    """down/up 归一到同一配对键：up 映射回对应 down 的消息码。"""
    return (int(hwnd), _UP_TO_DOWN.get(message, message))


def _triangular(px: float) -> int:
    """三角分布整数偏移：sum of two uniforms 近似三角（中心密边缘稀）。"""
    return int(round((random.random() + random.random() - 1.0) * px))


def _coordinate_jitter_lparam(hwnd: int, message: int, lparam: int) -> int:
    try:
        px = float(setting("input.coordinate_jitter_px", 3) or 0)
    except Exception:
        px = 3.0
    if px <= 0:
        return lparam
    if message in _COORD_DOWN:
        key = _pair_key(hwnd, message)
        offset = (_triangular(px), _triangular(px))
        _click_offsets[key] = offset
    elif message in _COORD_UP:
        key = _pair_key(hwnd, message)
        offset = _click_offsets.pop(key, None)
        if not offset:
            return lparam
    else:
        return lparam
    x = lparam & 0xFFFF
    y = (lparam >> 16) & 0xFFFF
    nx = min(max(x + offset[0], 0), 0xFFFF)
    ny = min(max(y + offset[1], 0), 0xFFFF)
    return (nx & 0xFFFF) | ((ny & 0xFFFF) << 16)


# --------------------------------------------------------------------------
# 按下持续时长（P3）：down 与 up 之间附加 0~N ms 随机延迟。
# 各实现类在 down/up 之间按固定 down_time sleep（默认 10~50ms，方差=0 是特征）。
# 在 up 投递前补一段随机附加延迟（对数正态），按下时长即带重尾方差；附加量
# 上限小（默认 20ms），对长按类操作的比例影响可忽略，无需区分短按/长按。
# --------------------------------------------------------------------------
_up_extra: dict = {}  # (hwnd, button_code) -> extra_seconds，down 生成 / up 消费


def _click_up_extra_wait(hwnd: int, message: int) -> None:
    try:
        bounds = setting("behavior.click_up_extra_ms", [0, 20]) or [0, 0]
        low, high = float(bounds[0]), float(bounds[1])
    except Exception:
        low, high = 0.0, 20.0
    high = max(low, high)
    if high <= 0:
        return
    key = _pair_key(hwnd, message)
    if message in _COORD_DOWN:
        median = max((low + high) / 2.0, 0.5)
        extra = min(max(_rng.lognormvariate(_math.log(median), 0.55), low), high)
        _up_extra[key] = extra / 1000.0
    elif message in _COORD_UP:
        extra = _up_extra.pop(key, None)
        if extra:
            time.sleep(extra)


# --------------------------------------------------------------------------
def post_message(hwnd: int, message: int, wparam: int = 0, lparam: int = 0) -> bool:
    """``PostMessage`` through a private syscall stub when available."""
    lparam = _coordinate_jitter_lparam(hwnd, message, lparam)
    if setting("input.direct_syscall", True):
        try:
            call = native.gui_call("NtUserPostMessage", ctypes.c_int,
                                   [ctypes.c_void_p, ctypes.c_uint,
                                    ctypes.c_size_t, ctypes.c_ssize_t])
            _jitter_for(message)
            _click_up_extra_wait(hwnd, message)
            return bool(call(ctypes.c_void_p(int(hwnd)), int(message),
                             int(wparam), int(lparam)))
        except Exception:
            logger.debug("syscall PostMessage failed, falling back", exc_info=True)
    _jitter_for(message)
    _click_up_extra_wait(hwnd, message)
    # 注意不能用 win32gui.PostMessage——patch_post_message 已把它全局替换成
    # 调 input_guard.post_message 的 wrapper，fallback 再调它会无限递归
    # （export 模式死循环，2026-12-17 verify 暴露）。ctypes 直调绕开 patch。
    import ctypes
    ctypes.windll.user32.PostMessageW(int(hwnd), int(message), int(wparam), int(lparam))
    return True


def post_thread_message(thread_id: int, message: int, wparam: int = 0,
                        lparam: int = 0) -> bool:
    try:
        call = native.gui_call("NtUserPostThreadMessage", ctypes.c_int,
                               [ctypes.c_uint, ctypes.c_uint, ctypes.c_size_t,
                                ctypes.c_ssize_t])
        return bool(call(int(thread_id), int(message), int(wparam), int(lparam)))
    except Exception:
        import win32api
        win32api.PostThreadMessage(thread_id, message, wparam, lparam)
        return True


def send_message(hwnd: int, message: int, wparam: int = 0, lparam: int = 0):
    """Synchronous send.  Kept on the public export: it does not inject input."""
    import win32gui
    return win32gui.SendMessage(hwnd, message, wparam, lparam)


# --------------------------------------------------------------------------
def send_input(inputs) -> int:
    """``SendInput`` equivalent routed through ``win32u!NtUserSendInput``."""
    if not isinstance(inputs, (list, tuple)):
        inputs = [inputs]
    array = (INPUT * len(inputs))(*inputs)
    size = ctypes.sizeof(INPUT)
    if setting("input.sendinput_syscall", True):
        try:
            call = native.gui_call("NtUserSendInput", ctypes.c_int,
                                   [ctypes.c_uint, ctypes.c_void_p, ctypes.c_int])
            return int(call(len(inputs), ctypes.byref(array), size))
        except Exception:
            logger.debug("syscall SendInput failed, falling back", exc_info=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendInput.argtypes = [wt.UINT, ctypes.c_void_p, ctypes.c_int]
    return int(user32.SendInput(len(inputs), ctypes.byref(array), size))


def move_relative(dx: int, dy: int) -> int:
    item = INPUT(type=0)
    item.u.mi = MOUSEINPUT(int(dx), int(dy), 0, MOUSEEVENTF_MOVE, 0, None)
    return send_input([item])


def send_input_parts(count: int, pointer, size: int) -> int:
    """Raw ``SendInput(cInputs, pInputs, cbSize)`` for callers that already built
    the array with their own ``INPUT`` structure (e.g. the legacy backends)."""
    count = int(count)
    size = int(size)
    if setting("input.sendinput_syscall", True):
        try:
            call = native.gui_call("NtUserSendInput", ctypes.c_int,
                                   [ctypes.c_uint, ctypes.c_void_p, ctypes.c_int])
            result = int(call(count, ctypes.cast(pointer, ctypes.c_void_p), size))
            if result:
                return result
        except Exception:
            logger.debug("syscall SendInput(parts) failed, falling back", exc_info=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendInput.argtypes = [wt.UINT, ctypes.c_void_p, ctypes.c_int]
    return int(user32.SendInput(count, ctypes.cast(pointer, ctypes.c_void_p), size))


def set_cursor_pos(x: int, y: int) -> bool:
    """Cursor move through the syscall stub, falling back to user32."""
    if setting("input.direct_syscall", True):
        try:
            call = native.gui_call("NtUserSetCursorPos", ctypes.c_int,
                                   [ctypes.c_int, ctypes.c_int])
            return bool(call(int(x), int(y)))
        except Exception:
            logger.debug("syscall SetCursorPos failed, falling back", exc_info=True)
    import win32api
    win32api.SetCursorPos((int(x), int(y)))
    return True


def foreground_window() -> int:
    try:
        call = native.gui_call("NtUserGetForegroundWindow", ctypes.c_void_p, [])
        return int(call() or 0)
    except Exception:
        import win32gui
        return int(win32gui.GetForegroundWindow() or 0)


# --------------------------------------------------------------------------
def block_input(enabled: bool) -> bool:
    """``BlockInput`` replacement.

    ``user32!BlockInput`` is a documented automation aid and several anti-cheat
    modules flag any process that calls it.  The app only uses it to keep the
    physical mouse from fighting the script, so swallow local input tracking
    instead.  Nothing is blocked at the OS level, which is also why no other
    process can observe the call.
    """
    global _block_input_calls
    _block_input_calls += 1
    if not setting("input.avoid_block_input", True):
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            return bool(user32.BlockInput(bool(enabled)))
        except Exception:
            return False
    return True


def block_input_calls() -> int:
    return _block_input_calls


# --------------------------------------------------------------------------
def install() -> str:
    """纯能力层：只报告 syscall 通道是否可用，不做任何 patch。

    ``win32gui.PostMessage`` 的替换在 :func:`stealthfw.adapters.patch_post_message`
    里，因为那属于"对接别人代码"，归 adapters 管。
    """
    if sys.platform != "win32":
        return "skipped"
    direct = bool(setting("input.direct_syscall", True))
    return "post_message=" + ("syscall" if direct and stub_ready() else "export")


def stub_ready() -> bool:
    """私有 syscall 存根是否可用。"""
    try:
        ident = native.syscall_id("win32u.dll", "NtUserPostMessage")
        return bool(ident) and bool(native.syscall_stub(ident))
    except Exception:
        return False


def uninstall() -> None:
    global _patched
    _patched = False
