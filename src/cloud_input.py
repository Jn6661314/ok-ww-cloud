"""云游戏输入辅助：隐藏 Windows 真实鼠标光标 + 中键居中不移动鼠标。

背景
----
云鸣潮是浏览器云游戏，程序通过 CDP（Chrome DevTools Protocol）把点击/移动
直接送进网页。CDP 的 ``page.mouse.move`` 不会移动真实的 Windows 光标，所以
游戏画面里会一直叠着一个系统箭头，观感很差。

同时游戏页面用“指针锁定”来隐藏光标并把鼠标移动当成转向。程序用的是假锁定
（fake_pointer_lock），真实光标没被隐藏。更糟的是 ``center_camera()`` 的中键
点击会先把 CDP 鼠标移到画面中心，游戏在锁定状态下把这次移动当成转向输入，
表现就是“转向灵敏度不对 / 视角乱转”。

本模块提供：
- ``hide_system_cursor()`` / ``restore_system_cursor()``：用 ShowCursor 精确配对
  隐藏/恢复真实光标，记录实际调用次数，退出时一定恢复。
- ``middle_click_in_place()``：给云游戏用的中键点击，不移动鼠标位置；中途被
  停止会先释放中键再把停止信号上抛，调用方不会回退成第二次原点击。
- ``sync_for_device(preferred)``：按当前设备对齐输入状态——浏览器设备隐藏
  光标，其他设备恢复之前由本模块隐藏的光标。
- ``apply_cloud_input()``：在云游戏设备启动时按设置应用。

所有开关读 ``云游戏`` 全局配置，默认：隐藏光标开、中键不移动开。
失败只记日志，不影响任务。

注意：``ShowCursor`` 维护的是**线程级**可见性计数，从自动化进程线程调用只能
隐藏本线程窗口的光标，压不到 Chrome/Edge 浏览器窗口所属线程——所以浏览器画面
上的系统箭头主要靠 ``ok/device/capture_methods/browser.py`` 里页面层注入的
``cursor:none`` 去掉；本模块的 Win32 隐藏只作为本进程面板的尽力隐藏与退出/切回
恢复契约。
"""
from __future__ import annotations

import atexit
import ctypes

from ok import Logger

logger = Logger.get_logger(__name__)

CONFIG_NAME = '云游戏'
KEY_HIDE_CURSOR = '隐藏系统鼠标光标'
KEY_MIDDLE_NO_MOVE = '中键居中不移动鼠标'

_state = {
    'cursor_hidden': False,
    'hide_calls': 0,
}


def _cloud_config():
    """取云游戏配置（从 og.executor），取不到返回空 dict。"""
    try:
        from ok import og
        executor = getattr(og, 'executor', None)
        if executor is None or executor.global_config is None:
            return {}
        cfg = executor.global_config.get_config(CONFIG_NAME)
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def _setting_enabled(key: str, default: bool) -> bool:
    cfg = _cloud_config()
    if key not in cfg:
        return default
    return bool(cfg.get(key))


def _cursor_visible():
    """当前 OS 光标是否可见（GetCursorInfo，不靠引用计数猜测）。"""
    class CURSORINFO(ctypes.Structure):
        _fields_ = [('cbSize', ctypes.c_ulong), ('flags', ctypes.c_ulong),
                    ('hCursor', ctypes.c_void_p), ('ptScreenPos', ctypes.c_long * 2)]

    info = CURSORINFO()
    info.cbSize = ctypes.sizeof(CURSORINFO)
    if not ctypes.windll.user32.GetCursorInfo(ctypes.byref(info)):
        return None
    return bool(info.flags & 0x0001)  # CURSOR_SHOWING


def hide_system_cursor() -> bool:
    """隐藏真实光标（ShowCursor 精确计数，幂等）。返回是否真的隐藏了。"""
    if not _setting_enabled(KEY_HIDE_CURSOR, True):
        return False
    if _state['cursor_hidden'] or getattr(ctypes, 'windll', None) is None:
        return _state['cursor_hidden']
    visible = _cursor_visible()
    if visible is False:
        # 已被别人隐藏：不碰引用计数，直接认领状态。
        _state['cursor_hidden'] = True
        return True
    try:
        user32 = ctypes.windll.user32
        calls = 0
        # ShowCursor 是引用计数：连续递减直到 OS 报告隐藏。最多 20 次足够。
        while calls < 20 and _cursor_visible() is not False:
            user32.ShowCursor(False)
            calls += 1
        _state['hide_calls'] = calls
        _state['cursor_hidden'] = True
        atexit.register(restore_system_cursor)
        logger.info(f'cloud input: system cursor hidden ({calls} ShowCursor calls)')
        return True
    except Exception as exc:
        logger.warning(f'cloud input: hide cursor failed: {exc}')
        return False


def restore_system_cursor() -> bool:
    """恢复真实光标（精确撤销 hide 时记录的 ShowCursor 次数）。幂等。"""
    if not _state['cursor_hidden'] or getattr(ctypes, 'windll', None) is None:
        return False
    calls = _state.get('hide_calls', 0)
    _state['hide_calls'] = 0
    _state['cursor_hidden'] = False
    if not calls:
        return False
    try:
        for _ in range(calls):
            ctypes.windll.user32.ShowCursor(True)
        logger.info(f'cloud input: system cursor restored ({calls} calls)')
        return True
    except Exception as exc:
        logger.warning(f'cloud input: restore cursor failed: {exc}')
        return False


def _release_middle(task):
    """尽力释放中键；绝不掩盖原始的停止信号。"""
    try:
        task.mouse_up(key='middle')
    except Exception as exc:
        logger.debug(f'cloud input: middle release failed: {exc}')


def middle_click_in_place(task=None, down_time: float = 0.02) -> bool:
    """云游戏中键点击：不把 CDP 鼠标移到画面中心，避免被当成转向。

    返回 True 表示确实走了“原地中键”路径；返回 False 表示设置关闭或
    当前不是云游戏，调用方应回退到原来的 ``click(0.5, 0.5, key='middle')``。

    按住中途被停止时：先释放中键，再把停止信号（含 SystemExit）继续上抛，
    调用方不会回退成第二次原点击。
    """
    if not _setting_enabled(KEY_MIDDLE_NO_MOVE, True) or task is None:
        return False
    task.mouse_down(key='middle', name='center_camera_in_place')
    try:
        task.sleep(down_time)
    except BaseException:
        _release_middle(task)
        raise
    _release_middle(task)
    return True


def sync_for_device(preferred=None) -> dict:
    """按所选设备对齐云输入状态。

    浏览器云设备隐藏真实光标；其他设备恢复之前由 :func:`hide_system_cursor`
    隐藏的光标——从云游戏切回本机后，系统光标应当可见。
    """
    if isinstance(preferred, dict) and preferred.get('device') == 'browser':
        return {'cursor_hidden': hide_system_cursor(),
                'middle_no_move': _setting_enabled(KEY_MIDDLE_NO_MOVE, True)}
    restore_system_cursor()
    return {'cursor_hidden': False,
            'middle_no_move': _setting_enabled(KEY_MIDDLE_NO_MOVE, True)}


def apply_cloud_input() -> dict:
    """云游戏设备启动时调用：按设置应用输入辅助。返回状态字典。"""
    hidden = hide_system_cursor()
    return {
        'cursor_hidden': hidden,
        'middle_no_move': _setting_enabled(KEY_MIDDLE_NO_MOVE, True),
    }


def status() -> dict:
    return dict(_state)
