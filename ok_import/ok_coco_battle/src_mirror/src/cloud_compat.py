"""云鸣潮（浏览器云游戏）兼容模式与分辨率设置。

背景
----
有用户反馈云端任务「一直重复按 ESC」：OCR 读字正常，但识别框偏移，
``ensure_main`` 判不到大世界，于是每 2 秒 ``touch.back()`` 一次（云端就是
Playwright 的 Escape），未登录态超时还被拉到 600 秒，能连按 10 分钟。

根因有两层：
  1. 云端 ``back()`` 没有任何刹车 —— 投屏那套 ``BACK_STORM_LIMIT`` 只覆盖
     ``is_phone_mirror``，云游戏完全没用到；
  2. WebRTC 把视频画到固定 16:9 黑底画布上，带黑边/偏移，模板按整帧贴边
     缩放，导致「文字读得到、框偏了」。

本模块提供一个**默认关闭**的总开关「云游戏兼容模式」，开启后一键包含：
  * ``ensure_main`` 不再自动按 ESC（改用上层 cloud_recovery 的重启自恢复）；
  * 云端 back 加次数刹车（10 秒内最多 5 次），超了停手并告警；
  * 放宽 16:9 分辨率契约（仿手机投屏，避免比例不符时反复弹错/乱 resize）。

另外提供云游戏分辨率选择（1600x900 / 1920x1080 / 1280x720），启动时写回
``og.config['browser']['resolution']``。分辨率在 BrowserCaptureMethod 构造时
读取一次，故改完需重启 ok-ww（配置页里已注明）。

设计原则：所有读取都容错。读不到配置/对象时一律返回「关闭、不改现状」，
绝不让本模块把正常启动流程搞崩。
"""

import time

from ok import Logger, og

logger = Logger.get_logger(__name__)

# 配置页名（必须与 config.py 里的 ConfigOption 名字一致）。
# 刻意不用 *_CONFIG_NAME 结尾：测试 TestGlobalConfigRefs 会收集所有
# XXX_CONFIG_NAME 常量并要求它们都注册在 global_configs 里，这里只是普通常量。
CLOUD_CONFIG = '云游戏'

# 兼容模式总开关（默认关闭，保持原有行为）。
COMPAT_ENABLE_KEY = '兼容模式Enable'
# 分辨率下拉选项。
RESOLUTION_KEY = '画面分辨率'
RES_DEFAULT = '1600x900'
RESOLUTIONS = {
    '1600x900': (1600, 900),
    '1920x1080': (1920, 1080),
    '1280x720': (1280, 720),
}

# 云端 back 刹车（与 touch_mode 的投屏刹车同一数量级）。
BACK_STORM_WINDOW = 10.0
BACK_STORM_LIMIT = 5


def _option():
    """取云游戏配置项（Config 对象）；取不到返回 None。"""
    try:
        global_config = getattr(og, 'global_config', None)
        if global_config is None:
            return None
        return global_config.get_config(CLOUD_CONFIG)
    except Exception as e:
        logger.debug(f'cloud compat config not available: {e}')
        return None


def compat_enabled():
    """兼容模式是否开启；默认 False。"""
    option = _option()
    if option is None:
        return False
    try:
        return bool(option.get(COMPAT_ENABLE_KEY, False))
    except Exception:
        return False


def selected_resolution():
    """返回 (width, height)；未配置/非法值返回 None（不改框架默认）。"""
    option = _option()
    if option is None:
        return None
    try:
        value = str(option.get(RESOLUTION_KEY, '') or '').strip()
    except Exception:
        return None
    return RESOLUTIONS.get(value)


def apply_resolution():
    """把配置页选的分辨率写回 ``og.config['browser']['resolution']``。

    只在用户显式选了分辨率时覆盖；兼容模式开不开都生效。需在浏览器设备
    创建前调用（Globals 初始化阶段）。返回实际写入的 tuple 或 None。
    """
    res = selected_resolution()
    if res is None:
        return None
    try:
        config = getattr(og, 'config', None)
        if not isinstance(config, dict):
            return None
        browser = config.get('browser')
        if not isinstance(browser, dict):
            return None
        browser['resolution'] = res
        logger.info(f'云游戏分辨率: {res[0]}x{res[1]}（重启后生效）')
        return res
    except Exception as e:
        logger.warning(f'应用云游戏分辨率失败: {e}')
        return None


def relax_resolution(device_manager=None):
    """兼容模式下放宽 16:9 分辨率契约（仿手机投屏 _relax_resolution）。

    把 ratio/min_size/resize_to 置空后，框架的 check_frame_and_resolution
    遇到空值直接通过，不再因比例不符弹红色错误或尝试 resize 浏览器窗口。
    只作用于当前进程的配置字典；不动 DeviceManager.supported_ratio，点击
    坐标仍按 16:9 锚点换算，与框架比例自适应保持一致。
    """
    if not compat_enabled():
        return False
    try:
        from ok import og as ok_og
        config = getattr(ok_og, 'config', None)
        if not isinstance(config, dict):
            return False
        config['supported_resolution'] = {'ratio': None, 'min_size': None, 'resize_to': None}
        logger.info('云游戏兼容模式: 已放宽 16:9 分辨率契约')
        return True
    except Exception as e:
        logger.warning(f'放宽云游戏分辨率契约失败: {e}')
        return False


class BackBrake:
    """云端 back 的滑动窗口刹车。每个 task/touch 实例各持一个。"""

    def __init__(self):
        self._times = []
        self._warned = False

    def allow(self, warn=None):
        """本次 back 是否放行；超限时返回 False（并告警一次）。"""
        now = time.time()
        self._times = [t for t in self._times if now - t < BACK_STORM_WINDOW]
        if len(self._times) >= BACK_STORM_LIMIT:
            if not self._warned:
                self._warned = True
                if callable(warn):
                    try:
                        warn()
                    except Exception:
                        pass
            return False
        self._times.append(now)
        return True

    def reset(self):
        self._times = []
        self._warned = False
