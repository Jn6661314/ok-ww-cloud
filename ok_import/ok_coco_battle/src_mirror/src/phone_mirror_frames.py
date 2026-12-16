"""手机投屏取帧入口: 内置引擎和 NectarLink 桌面端都能拿到画面。

为什么需要这一层
----------------
键位校准窗口以前只会连内置投屏内核的 socket 画面端口(``engine.port``)。
切到「桌面端」模式后压根没有这个内核/端口 —— 画面是 NectarLink 桌面端自己
画出来的一个 Windows 窗口, 于是校准窗口一直显示「拿不到投屏画面」, 键位没法
校准(桌面端的按键映射又偏偏依赖同一张键位表, 见 phone_mirror_desktop.py)。

现在统一从这里取帧, 顺序是:

  1. 任务已经在用投屏抓屏(内置引擎 socket / 桌面端窗口适配层) → 直接复用,
     不再开第二条连接, 也不碰任务的抓屏对象;
  2. 桌面端 → 拿 DeviceManager 的 HwndWindow(已按标题指向 NectarLink 投屏
     窗口)新建抓屏, 外面裹 PhoneMirrorCaptureMethod 裁掉工具条和黑边;
  3. 内置引擎 → 沿用原来的 socket 链路。

返回的 ``owned`` 表示这条通道是本窗口开的: 只有 owned=True 时调用方才能
close 它; 复用任务的通道时关掉会让任务一起没画面。
"""

import threading

from ok import Logger

logger = Logger.get_logger(__name__)

# 与 config.py 的 ConfigOption 名字一致。
PHONE_MIRROR_CONFIG = 'MuMu 安卓 Config'  # 三合一后并入此配置(显示名「手机投屏/远程串流」)
MODE_DESKTOP = '桌面端'


def _og():
    try:
        from ok import og
        return og
    except Exception:
        return None


def device_manager():
    og = _og()
    return None if og is None else getattr(og, 'device_manager', None)


def _phone_mirror_option():
    og = _og()
    if og is None:
        return None
    config = getattr(og, 'global_config', None)
    if config is None:
        manager = getattr(og, 'device_manager', None)
        config = getattr(manager, 'global_config', None)
    if config is None:
        return None
    try:
        return config.get_config(PHONE_MIRROR_CONFIG)
    except Exception:
        return None


def is_desktop_mode():
    """当前是不是 NectarLink 桌面端模式。

    先读「手机投屏」菜单里的「模式」; 读不到时退回设备管理器状态, 兼容老版本
    从「远控串流窗口」菜单单独开手机投屏的用法。
    """
    option = _phone_mirror_option()
    if isinstance(option, dict):
        try:
            mode = str(option.get('模式', '') or '').strip()
            if mode:
                return mode == MODE_DESKTOP
        except Exception:
            pass
    manager = device_manager()
    if manager is None:
        return False
    return bool(getattr(manager, 'phone_mirror_mode', False)
                and getattr(manager, 'stream_window_mode', False)
                and not getattr(manager, 'phone_mirror_engine_mode', False))


def _is_socket_capture(capture):
    try:
        from ok.device.capture_methods.phone_mirror_socket import PhoneMirrorSocketCaptureMethod
        return isinstance(capture, PhoneMirrorSocketCaptureMethod)
    except Exception:
        return False


def _is_desktop_capture(capture):
    try:
        from ok.device.capture_methods.phone_mirror import PhoneMirrorCaptureMethod
        return isinstance(capture, PhoneMirrorCaptureMethod)
    except Exception:
        return False


def _attach_desktop(manager):
    """桌面端: 抓 NectarLink 投屏窗口, 裁掉工具条/黑边并归一化。"""
    window = None if manager is None else getattr(manager, 'hwnd_window', None)
    if window is not None and getattr(window, 'hwnd', 0) <= 0:
        # 窗口刚打开时 HwndWindow 的轮询线程可能还没更新 hwnd, 主动刷一次。
        refresh = getattr(window, 'do_update_window_size', None)
        if callable(refresh):
            try:
                refresh()
            except Exception as e:
                logger.debug(f'投屏画面: 刷新投屏窗口失败({e})')
    if window is None or getattr(window, 'hwnd', 0) <= 0:
        logger.debug('投屏画面: 桌面端还没有 NectarLink 投屏窗口')
        return None, False
    try:
        from ok.device.capture_methods.phone_mirror import PhoneMirrorCaptureMethod
        from ok.device.capture_methods.update import update_capture_method
        config = getattr(manager, 'windows_capture_config', None) or {}
        inner = update_capture_method(
            config, None, window,
            exit_event=getattr(manager, 'exit_event', None) or threading.Event(),
        )
        if inner is None:
            logger.warning('投屏画面: 桌面端投屏窗口抓屏创建失败')
            return None, False
        return PhoneMirrorCaptureMethod(inner), True
    except Exception as e:
        logger.error(f'投屏画面: 桌面端抓屏失败({e})')
        return None, False


def _attach_engine(engine):
    """内置引擎: 从投屏内核的 socket 端口拿帧(原来的链路)。"""
    if engine is None:
        return None, False
    if getattr(engine, 'port', None) is None:
        try:
            if not engine.start():
                return None, False
            if not engine.wait_ready(timeout=3):
                return None, False
        except Exception as e:
            logger.error(f'投屏画面: 投屏内核启动失败({e})')
            return None, False
    try:
        from ok.device.capture_methods.phone_mirror_socket import PhoneMirrorSocketCaptureMethod
        capture = PhoneMirrorSocketCaptureMethod(engine.port)
        if not capture.start():
            capture.close()
            return None, False
        return capture, True
    except Exception as e:
        logger.error(f'投屏画面: 校准窗口连不上画面端口({e})')
        return None, False


def acquire(engine=None):
    """取一条投屏画面通道, 返回 ``(capture, owned)``。

    优先复用任务正在用的通道; 拿不到时按当前模式新建。调用方用完必须只对
    owned=True 的通道调 :func:`release`。
    """
    manager = device_manager()
    capture = getattr(manager, 'capture_method', None)
    if capture is not None and (_is_socket_capture(capture) or _is_desktop_capture(capture)):
        return capture, False
    if is_desktop_mode():
        return _attach_desktop(manager)
    return _attach_engine(engine)


def release(capture, owned):
    """关掉本窗口自己开的通道; 复用任务的通道时什么都不做。"""
    if capture is None or not owned:
        return
    try:
        capture.close()
    except Exception as e:
        logger.debug(f'投屏画面: 关闭画面通道失败({e})')


def can_show(engine=None):
    """当前是否**已经**能显示手机画面(只查状态, 不启动内核/不新建抓屏)。

    「校准键位」按钮用这个判断: 没画面时打开窗口只会得到一块黑屏, 用户对着
    黑屏点不出坐标。这里刻意不调用 :func:`acquire` —— 它会在内核没起来时
    自作主张启动内核, 与「没画面就先提示用户」的按钮语义不符。

    三种有画面的状态:
      1. 任务正在用投屏抓屏(socket / NectarLink 窗口适配层);
      2. 桌面端: NectarLink 投屏窗口存在(必要时主动刷一次 hwnd);
      3. 内置引擎: 内核已经在跑并写回了端口。
    """
    manager = device_manager()
    capture = None if manager is None else getattr(manager, 'capture_method', None)
    if capture is not None and (_is_socket_capture(capture) or _is_desktop_capture(capture)):
        return True
    if is_desktop_mode():
        window = None if manager is None else getattr(manager, 'hwnd_window', None)
        if window is not None and getattr(window, 'hwnd', 0) <= 0:
            refresh = getattr(window, 'do_update_window_size', None)
            if callable(refresh):
                try:
                    refresh()
                except Exception as e:
                    logger.debug(f'投屏画面: 刷新投屏窗口失败({e})')
        return window is not None and getattr(window, 'hwnd', 0) > 0
    return engine is not None and getattr(engine, 'port', None) is not None


def status_hint():
    """取不到画面时给用户看的提示(两种模式操作不同)。"""
    if is_desktop_mode():
        return ('拿不到投屏画面: 请先打开 NectarLink 桌面端的投屏窗口 '
                '(标题形如「设备名 · NectarLink」), 并确认里面是游戏画面。')
    return ('拿不到投屏画面: 先在「手机投屏」里启动投屏内核, '
            '并在手机上点「允许」。')
