"""PC 端云鸣潮浏览器打开地址解析。

设置页「云游戏 → 云鸣潮打开地址」留空时使用内置官方地址；填写后仅作用于
PC 端云鸣潮浏览器（``config['browser']['url']`` 对应的设备），不影响
「云鸣潮 安卓UA」自动启动的手机端浏览器。

所有读取浏览器地址的位置统一经 :func:`resolve_cloud_url` 取值，避免
页面复用判断、重启恢复、设备列表显示与实际导航用到不同地址。
"""
from __future__ import annotations

from urllib.parse import urlparse

DEFAULT_CLOUD_URL = 'https://mc.kurogames.com/cloud/#/'
CONFIG_NAME = '云游戏'
CLOUD_URL_KEY = '云鸣潮打开地址'


def normalize_cloud_url(value) -> str:
    """校验并返回规范化 URL；非法或空值返回空串。"""
    if not isinstance(value, str):
        return ''
    url = value.strip()
    if not url or any(ch in url for ch in '\r\n\t '):
        return ''
    try:
        parsed = urlparse(url)
    except ValueError:
        return ''
    if parsed.scheme.lower() not in ('http', 'https') or not parsed.netloc:
        return ''
    host = parsed.hostname
    if not host or any(ch in host for ch in '\\/:@?'):
        return ''
    return url


def custom_cloud_url(global_config=None) -> str:
    """从全局「云游戏」配置读取自定义地址；无效时返回空串。"""
    cfg = global_config
    if cfg is None:
        try:
            from ok import og
            executor = getattr(og, 'executor', None)
            if executor is None or executor.global_config is None:
                return ''
            cfg = executor.global_config.get_config(CONFIG_NAME)
        except Exception:
            return ''
    if not isinstance(cfg, dict):
        return ''
    return normalize_cloud_url(cfg.get(CLOUD_URL_KEY))


def resolve_cloud_url(browser_config=None, global_config=None) -> str:
    """返回 PC 端云鸣潮应使用的打开地址。

    优先级：全局自定义地址（合法） > browser_config['url'] > 内置官方地址。
    """
    custom = custom_cloud_url(global_config)
    if custom:
        return custom
    browser_config = browser_config if isinstance(browser_config, dict) else {}
    default = normalize_cloud_url(browser_config.get('url')) or DEFAULT_CLOUD_URL
    return default


def apply_cloud_url_hot(config=None, key=None) -> bool:
    """设置页修改「云鸣潮打开地址」后同步活跃浏览器捕获对象的地址。

    只更新捕获配置，不强制导航，避免打断正在运行的任务；下次连接设备、
    重启浏览器或页面恢复时会使用新地址。返回是否真的更新了活跃捕获对象。
    """
    if key is not None and key != CLOUD_URL_KEY:
        return False
    if config is not None and not (isinstance(config, dict) and CLOUD_URL_KEY in config):
        return False
    try:
        from ok import og
        from ok.device.capture_methods.browser import BrowserCaptureMethod
        manager = getattr(og, 'device_manager', None)
        capture = getattr(manager, 'capture_method', None)
        if not isinstance(capture, BrowserCaptureMethod):
            return False
        config_dict = getattr(capture, 'config', None)
        if not isinstance(config_dict, dict):
            return False
        url = resolve_cloud_url(getattr(manager, 'browser_config', None), config)
        if config_dict.get('url') == url:
            return False
        config_dict['url'] = url
        from ok import Logger
        logger = Logger.get_logger(__name__)
        logger.info(f'云鸣潮打开地址已更新（下次连接浏览器生效）: {url}')
        return True
    except Exception:
        return False
