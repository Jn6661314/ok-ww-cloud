"""Windows owned by this process.

The GUI window, the overlay and the tray window are the most visible part of
the tool: a window scanner matches on class name and title, and a periodic
screen capture (the cheap way to detect overlays) sees anything drawn on top of
the game.  This module gives every own window a neutral identity, keeps it out
of the taskbar and Alt+Tab, and asks DWM to leave it out of capture.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import re
import sys

from stealthfw import naming, setting

logger = logging.getLogger("stealthfw.window")

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_APPWINDOW = 0x00040000
WDA_NONE = 0
WDA_MONITOR = 1
WDA_EXCLUDEFROMCAPTURE = 0x11

_user32 = ctypes.WinDLL("user32", use_last_error=True) if sys.platform == "win32" else None

# 标题里出现这些串就认为是"带产品名"，需要改名。
_PRODUCT_MARKERS = ("ok-ww", "ok_ww", "ok-script", "ok wuthering", "pyappify")
# 标题里出现"版本号"也算暴露（例：主窗口标题 = 中性名 + v3.8.30.21 China —— 版本
# 与 release 一字不差，可搜索关联）。中性名标题不含产品关键词，单靠 marker 主窗口
# 永远匹配不上（v2 设计盲区，2026-12-14 审计发现）。
_VERSION_IN_TITLE = re.compile(r"\b[vV]?\d+\.\d+(\.\d+){1,3}(\s|$|\.)")


def _title_needs_disguise(title: str) -> bool:
    """标题带产品关键词或版本号 = 需要改成中性名。空标题不碰。"""
    text = title or ""
    if not text:
        return False
    lowered = text.lower()
    if any(marker in lowered for marker in _PRODUCT_MARKERS):
        return True
    return bool(_VERSION_IN_TITLE.search(text))

_hardened: set[int] = set()
# 登记为“保留任务栏”的主 GUI 窗口：不加 TOOLWINDOW/NOACTIVATE，
# 避免主窗口从任务栏和 Alt+Tab 消失，切到别的窗口后只能靠托盘找回。
_keep_taskbar: set[int] = set()


def install() -> str:
    """Nothing to hook yet - windows are hardened as they are created."""
    if not sys.platform == "win32":
        return "skipped"
    return "ready"


# --------------------------------------------------------------------------
def _get_exstyle(hwnd: int) -> int:
    try:
        return _user32.GetWindowLongPtrW(ctypes.c_void_p(hwnd), GWL_EXSTYLE) or 0
    except Exception:
        return 0


def _set_exstyle(hwnd: int, value: int) -> None:
    _user32.SetWindowLongPtrW(ctypes.c_void_p(hwnd), GWL_EXSTYLE, ctypes.c_void_p(value))


def add_exstyle(hwnd: int, add: int, remove: int = 0) -> bool:
    if not hwnd:
        return False
    try:
        style = _get_exstyle(hwnd)
        new_style = (style | add) & ~remove
        if new_style == style:
            return True
        _set_exstyle(hwnd, new_style)
        # SWP_NOSIZE|SWP_NOMOVE|SWP_NOZORDER|SWP_NOACTIVATE|SWP_FRAMECHANGED
        _user32.SetWindowPos(ctypes.c_void_p(hwnd), None, 0, 0, 0, 0,
                             0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)
        return True
    except Exception:
        logger.debug("add_exstyle failed for %s", hwnd, exc_info=True)
        return False


def set_display_affinity(hwnd: int, mode: int = WDA_EXCLUDEFROMCAPTURE) -> bool:
    """Keep the window out of Desktop Duplication / WGC / PrintWindow output."""
    if not hwnd:
        return False
    try:
        if _user32.SetWindowDisplayAffinity(ctypes.c_void_p(hwnd), mode):
            return True
    except Exception:
        logger.debug("SetWindowDisplayAffinity failed", exc_info=True)
    if mode == WDA_EXCLUDEFROMCAPTURE:
        try:
            return bool(_user32.SetWindowDisplayAffinity(ctypes.c_void_p(hwnd), WDA_MONITOR))
        except Exception:
            return False
    return False


def retitle(hwnd: int, title: str | None = None) -> None:
    title = title or naming.get("gui_title") or ""
    if not hwnd or not title:
        return
    try:
        _user32.SetWindowTextW(ctypes.c_void_p(hwnd), wt.LPCWSTR(title))
    except Exception:
        logger.debug("SetWindowTextW failed", exc_info=True)


def class_name(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    try:
        _user32.GetClassNameW(ctypes.c_void_p(hwnd), buffer, 256)
    except Exception:
        return ""
    return buffer.value


def title_of(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(512)
    try:
        _user32.GetWindowTextW(ctypes.c_void_p(hwnd), buffer, 512)
    except Exception:
        return ""
    return buffer.value


# --------------------------------------------------------------------------
def harden_window(hwnd: int, *, title: str | None = None, toolwindow: bool | None = None,
                  hide_from_capture: bool | None = None, no_activate: bool = False) -> dict:
    """Apply the disguise to one HWND.  Returns the applied flags."""
    applied = {}
    if not hwnd:
        return applied
    if toolwindow is None:
        toolwindow = setting("window.toolwindow", True)
    if hide_from_capture is None:
        hide_from_capture = setting("window.hide_from_capture", True)
    if hwnd in _keep_taskbar:
        # 主 GUI 窗口：保留任务栏按钮与 Alt+Tab，不套工具窗/不激活样式。
        # 同时不做截屏排除：主窗口是用户可见、可交互的正常窗口，对它套
        # WDA_EXCLUDEFROMCAPTURE 会在部分 DWM/Qt 组合下让整窗内容不参与
        # 合成（屏幕上变白/透出后方窗口），必须保持可合成、可采集。
        toolwindow = False
        no_activate = False
        hide_from_capture = False
    if toolwindow:
        remove = WS_EX_APPWINDOW
        add = WS_EX_TOOLWINDOW | (WS_EX_NOACTIVATE if no_activate else 0)
        applied["toolwindow"] = add_exstyle(hwnd, add, remove)
    elif hwnd in _keep_taskbar:
        # 撤销早期巡检误加的工具窗样式，把任务栏按钮补回来。
        applied["toolwindow"] = add_exstyle(hwnd, WS_EX_APPWINDOW,
                                            WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
    if hide_from_capture:
        applied["capture_excluded"] = set_display_affinity(hwnd)
    if title:
        retitle(hwnd, title)
        applied["title"] = title_of(hwnd)
    elif setting("window.disguise_title", True):
        # 只有标题里带产品名/版本号才改；普通对话框保持原样。
        current = title_of(hwnd)
        if _title_needs_disguise(current):
            retitle(hwnd, setting("window.title") or naming.get("gui_title"))
            applied["title"] = title_of(hwnd)
    _hardened.add(hwnd)
    return applied


def harden_qt_window(window, *, title: str | None = None, no_activate: bool = False) -> dict:
    """Same as :func:`harden_window` for a ``QWidget``."""
    try:
        hwnd = int(window.winId())
    except Exception:
        return {}
    return harden_window(hwnd, title=title, no_activate=no_activate)


def _qt_hwnd(window) -> int:
    """Resolve a ``QWidget``/``QWindow`` or native HWND to an int HWND."""
    win_id = getattr(window, "winId", None)
    if callable(win_id):
        return int(win_id())
    return int(window)


def register_main_window(window) -> dict:
    """把主 GUI 窗口登记为“保留任务栏”。

    主窗口保留任务栏按钮与 Alt+Tab，且保持可合成/可采集（不套
    ``TOOLWINDOW``/``NOACTIVATE``，也不做截屏排除）。否则它会从任务栏和
    Alt+Tab 消失，或被排除捕获后整窗在屏幕上不合成。
    传入 QWidget/QWindow 或原生 HWND 均可；取句柄失败时静默返回空字典。
    """
    try:
        hwnd = _qt_hwnd(window)
    except Exception:
        return {}
    if not hwnd:
        return {}
    _keep_taskbar.add(hwnd)
    return harden_window(hwnd, toolwindow=False, no_activate=False,
                         hide_from_capture=False)


def harden_overlay(window) -> dict:
    return harden_qt_window(window, no_activate=True)


def own_windows() -> list[int]:
    """Top level windows of this process."""
    if sys.platform != "win32":
        return []
    try:
        import win32gui
        import win32process
    except Exception as error:  # 巡检如果坏在这里，静默 == 主窗口永远裸奔
        logger.info("own_windows unavailable: %s: %s", type(error).__name__, error)
        raise

    pid = _current_pid()
    found: list[int] = []

    def callback(hwnd, _):
        try:
            _thread, window_pid = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            return True
        if window_pid == pid:
            found.append(hwnd)
        return True

    try:
        win32gui.EnumWindows(callback, None)
    except Exception:
        logger.debug("EnumWindows failed", exc_info=True)
    return found


def _current_pid() -> int:
    import os
    return os.getpid()


def harden_own_windows() -> int:
    """Sweep every own window once (Qt creates some after the first call).

    样式/截屏排除每个窗口只应用一次（_hardened）；标题每次巡检都复核——
    应用随时可能重设标题（换页签、弹窗），只处理一次拦不住后续的泄漏。
    """
    count = 0
    neutral = setting("window.title") or naming.get("gui_title") or ""
    for hwnd in own_windows():
        try:
            if hwnd in _hardened:
                # 已加固过：只复核标题是否被应用重设回带版本号/产品名的串。
                if neutral:
                    current_title = title_of(hwnd)
                    if current_title != neutral and _title_needs_disguise(current_title):
                        logger.info("sweep retitle hwnd=%s %r -> %r", hwnd,
                                    current_title, neutral)
                        retitle(hwnd, neutral)
                        count += 1
                continue
            current_title = title_of(hwnd)
            # 只给"带产品名/版本号"的窗口改名。对话框（报错、确认框）保留自己的
            # 标题，全部改成同一个名字本身就是新的特征。
            needs_title = bool(current_title and neutral) and _title_needs_disguise(current_title)
            harden_window(hwnd, title=neutral if needs_title else "")
            count += 1
        except Exception:
            logger.debug("harden %s failed", hwnd, exc_info=True)
    return count
