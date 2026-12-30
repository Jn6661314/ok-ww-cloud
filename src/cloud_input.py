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
- ``middle_click_in_place()``：给云游戏用的中键点击，不移动鼠标位置；中途被
  停止会先释放中键再把停止信号上抛，调用方不会回退成第二次原点击。
- ``sync_for_device(preferred)`` / ``apply_cloud_input()``：按当前设备对齐输入
  状态，只恢复旧版本残留的本进程光标隐藏，不再用 ShowCursor 去藏光标。
- ``hide_system_cursor()`` / ``restore_system_cursor()``：保留的 ShowCursor
  精确配对工具及退出恢复契约。

所有开关读 ``云游戏`` 全局配置，默认：隐藏光标关、中键不移动开。
失败只记日志，不影响任务。

注意：``ShowCursor`` 维护的是**线程级**可见性计数，从自动化进程线程调用只能
隐藏本线程窗口的光标（也就是 ok 自己的 Qt 主窗口），压不到 Chrome/Edge 浏览器
窗口所属线程——所以浏览器云游戏的系统箭头只能靠
``ok/device/capture_methods/browser.py`` 里页面层注入的 ``cursor:none`` 去掉；
本模块不再在浏览器设备上调用 ``hide_system_cursor()``，以免把 ok 主窗口光标藏没。
"""
from __future__ import annotations

import atexit
import ctypes

from ok import Logger

logger = Logger.get_logger(__name__)

CONFIG_NAME = '云游戏'
KEY_HIDE_CURSOR = '隐藏系统鼠标光标'
KEY_POINTER_LOCK = '锁定鼠标模式'
KEY_MIDDLE_NO_MOVE = '中键居中不移动鼠标'
# 设置页改完这些键需要立即作用到当前云游戏页面，不能等重启。
HOT_CURSOR_KEYS = frozenset({KEY_HIDE_CURSOR, KEY_POINTER_LOCK})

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
    if not _setting_enabled(KEY_HIDE_CURSOR, False):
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


def _browser_capture():
    """返回当前活跃的浏览器捕获方法, 切到其他设备时为 None。"""
    try:
        from ok import og
        from ok.device.capture_methods.browser import BrowserCaptureMethod
        manager = getattr(og, 'device_manager', None)
        capture = getattr(manager, 'capture_method', None)
        return capture if isinstance(capture, BrowserCaptureMethod) else None
    except Exception:
        return None


def _revert_page_cursor():
    """尽力移除浏览器页面里的 ``cursor:none``(断开观察器/监听器并还原样式)。"""
    capture = _browser_capture()
    if capture is not None:
        try:
            capture.revert_page_cursor()
        except Exception as exc:
            logger.debug(f'cloud input: page cursor revert failed: {exc}')


def sync_for_device(preferred=None) -> dict:
    """按所选设备对齐云输入状态。

    不再对任何设备调用 Win32 ``ShowCursor`` 隐藏光标：它只作用于本进程线程,
    唯一效果是把 ok 自己的主窗口光标藏掉, 压不到 Chrome/Edge 窗口；浏览器画面
    的系统箭头由 ``ok/device/capture_methods/browser.py`` 的页面层 ``cursor:none``
    负责。这里只负责: 若之前隐藏过本进程光标(旧版本/外部残留), 立即恢复；切回
    本机/其他设备时, 尽力移除浏览器页面里注入的光标样式。
    """
    restore_system_cursor()
    is_browser = isinstance(preferred, dict) and preferred.get('device') == 'browser'
    if not is_browser:
        _revert_page_cursor()
        _sync_touch_bridge(None)
    return {'cursor_hidden': False,
            'middle_no_move': _setting_enabled(KEY_MIDDLE_NO_MOVE, True)}


def _sync_touch_bridge(capture):
    """按配置起停触摸桥: 安卓 UA 触摸模式下云页面只认触摸事件。"""
    try:
        from src.cloud_touch_bridge import ensure_started
        info = ensure_started(capture)
        if info.get('started'):
            logger.info(f'cloud input: touch bridge {info.get("url")}')
        elif info.get('error'):
            logger.warning(f'cloud input: touch bridge unavailable: {info["error"]}')
        return info
    except Exception as exc:
        logger.warning(f'cloud input: touch bridge failed: {exc}')
        return {}


def apply_cloud_input() -> dict:
    """云游戏设备启动时调用：页面层负责隐藏浏览器内光标，这里不碰本进程光标。"""
    restore_system_cursor()
    _sync_touch_bridge(_browser_capture())
    return {
        'cursor_hidden': False,
        'middle_no_move': _setting_enabled(KEY_MIDDLE_NO_MOVE, True),
    }


def _is_cloud_cursor_config(config) -> bool:
    """确认改动的配置对象确实是「云游戏」全局配置，避免任务配置误触发。"""
    if not isinstance(config, dict):
        return False
    if KEY_HIDE_CURSOR in config or KEY_POINTER_LOCK in config:
        return True
    try:
        from ok import og
        executor = getattr(og, 'executor', None)
        gc = getattr(executor, 'global_config', None)
        return gc is not None and gc.get_config(CONFIG_NAME) is config
    except Exception:
        return False


def apply_cursor_setting_hot(config=None, key=None) -> bool:
    """设置页切换「隐藏系统鼠标光标」/「锁定鼠标模式」后热生效，不重载页面。

    返回 True 表示已应用到当前活着的浏览器页面；False 表示改动与本功能无关，
    或当前没有浏览器页面（配置已落盘，下次进入云游戏设备时生效）。
    """
    if key is not None and key not in HOT_CURSOR_KEYS:
        return False
    if config is not None and not _is_cloud_cursor_config(config):
        return False
    capture = _browser_capture()
    if capture is None:
        return False
    apply = getattr(capture, 'apply_hide_cursor', None)
    if not callable(apply):
        return False
    cfg = config if isinstance(config, dict) and KEY_HIDE_CURSOR in config else _cloud_config()
    enabled = bool(cfg.get(KEY_HIDE_CURSOR, False))
    try:
        applied = apply(enabled, persist=False)
        logger.info(f'cloud input: hot cursor setting applied enabled={enabled}, result={applied}')
        return True
    except Exception as exc:
        logger.warning(f'cloud input: hot cursor setting failed: {exc}')
        return False


def set_automation_active(active: bool) -> None:
    """一次性自动任务开始/结束: 浏览器云游戏真实锁定期间临时改绝对坐标。

    真实锁定下 CDP 移动鼠标点技能/菜单会被游戏当成转视角输入，矩阵等 3D 场景
    会镜头乱转、回正不了；任务结束恢复用户配置的档位。非浏览器设备无操作。
    """
    capture = _browser_capture()
    if capture is None:
        return
    setter = getattr(capture, 'set_automation_active', None)
    if not callable(setter):
        return
    try:
        setter(bool(active))
    except Exception as exc:
        logger.debug(f'cloud input: automation pointer lock toggle failed: {exc}')


def status() -> dict:
    return dict(_state)
