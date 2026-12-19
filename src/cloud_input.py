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
- ``hide_system_cursor()`` / ``restore_system_cursor()``：用 ShowCursor 引用计数
  隐藏/恢复真实光标，配对调用，退出时一定恢复。
- ``middle_click_in_place()``：给云游戏用的中键点击，不移动鼠标位置。
- ``apply_cloud_input(config)``：在云游戏设备启动时按设置应用。

所有开关读 ``云游戏`` 全局配置，默认：隐藏光标开、中键不移动开。
失败只记日志，不影响任务。
"""
from __future__ import annotations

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


def hide_system_cursor() -> bool:
    """隐藏真实光标（ShowCursor 引用计数，幂等）。返回是否真的隐藏了。"""
    if not _setting_enabled(KEY_HIDE_CURSOR, True):
        return False
    if _state['cursor_hidden']:
        return True
    if getattr(ctypes, 'windll', None) is None:
        return False
    try:
        user32 = ctypes.windll.user32
        # ShowCursor 是引用计数：连续递减直到隐藏。最多 20 次足够抵消系统计数。
        for _ in range(20):
            if user32.ShowCursor(False) < 0:
                break
        _state['cursor_hidden'] = True
        logger.info('cloud input: system cursor hidden')
        return True
    except Exception as exc:
        logger.warning(f'cloud input: hide cursor failed: {exc}')
        return False


def restore_system_cursor() -> bool:
    """恢复真实光标（配对 ShowCursor(True)）。幂等。"""
    if not _state['cursor_hidden']:
        return False
    if getattr(ctypes, 'windll', None) is None:
        return False
    try:
        user32 = ctypes.windll.user32
        for _ in range(20):
            if user32.ShowCursor(True) >= 0:
                break
        _state['cursor_hidden'] = False
        logger.info('cloud input: system cursor restored')
        return True
    except Exception as exc:
        logger.warning(f'cloud input: restore cursor failed: {exc}')
        return False


def middle_click_in_place(task=None, down_time: float = 0.02) -> bool:
    """云游戏中键点击：不把 CDP 鼠标移到画面中心，避免被当成转向。

    返回 True 表示确实走了“原地中键”路径；返回 False 表示设置关闭或
    当前不是云游戏，调用方应回退到原来的 ``click(0.5, 0.5, key='middle')``。
    """
    if not _setting_enabled(KEY_MIDDLE_NO_MOVE, True):
        return False
    if task is None:
        return False
    try:
        # browser.py 的 mouse_up/down  accepts key='middle' 且不带坐标时不下发 move。
        task.mouse_down(key='middle', name='center_camera_in_place')
        task.sleep(down_time)
        task.mouse_up(key='middle')
        return True
    except Exception as exc:
        logger.debug(f'cloud input: in-place middle click failed: {exc}')
        return False


def apply_cloud_input() -> dict:
    """云游戏设备启动时调用：按设置应用输入辅助。返回状态字典。"""
    hidden = hide_system_cursor()
    return {
        'cursor_hidden': hidden,
        'middle_no_move': _setting_enabled(KEY_MIDDLE_NO_MOVE, True),
    }


def status() -> dict:
    return dict(_state)
