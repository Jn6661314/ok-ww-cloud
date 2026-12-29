"""排轴（战斗时间轴）模式的开关与配置文件位置。

设置项在「设置 → 云游戏 → 战斗排轴」，配置文件是 ``<config 目录>/combat_axis.json``，
格式见 ``src/task/CombatAxis.py``；文件不存在时自动落一份「云·4C 默认轴」。
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping

from ok import Logger

logger = Logger.get_logger(__name__)

CONFIG_GROUP = '云游戏'
ENABLE_KEY = '战斗排轴Enable'
FILE_NAME = 'combat_axis.json'
PHONE_MIRROR_HINT_TITLE = '建议开启战斗排轴'
PHONE_MIRROR_HINT_MESSAGE = '由于目前队伍识别准确率问题，建议开启：设置 → 云游戏 → 战斗排轴'
_PHONE_MIRROR_HINT_TOAST = None


def _config_dir() -> str:
    """与框架一致地取 config 目录（cwd 相对，可用 OKWW_CONFIG_DIR 覆盖）。"""
    base = os.environ.get('OKWW_CONFIG_DIR')
    if base:
        return base
    try:
        from ok.util.config import Config
        from ok.util.file import get_relative_path
        return get_relative_path(Config.config_folder)
    except Exception:
        return os.path.join(os.getcwd(), 'configs')


def axis_store_path() -> str:
    return os.path.join(_config_dir(), FILE_NAME)


def _axis_enabled_in(global_config) -> bool:
    if global_config is None:
        return False
    try:
        cloud = global_config.get_config(CONFIG_GROUP)
    except Exception as error:
        logger.debug(f'axis settings read failed: {error}')
        return False
    if not isinstance(cloud, Mapping):
        return False
    return bool(cloud.get(ENABLE_KEY, False))


def axis_enabled() -> bool:
    """读「战斗排轴Enable」；读不到配置就当关闭，绝不让配置问题打断战斗。"""
    try:
        from ok import og
    except Exception as error:
        logger.debug(f'axis settings import failed: {error}')
        return False
    sources = (
        getattr(getattr(og, 'executor', None), 'global_config', None),
        getattr(og, 'global_config', None),
        getattr(getattr(og, 'device_manager', None), 'global_config', None),
    )
    for source in sources:
        if source is not None and _axis_enabled_in(source):
            return True
    return False


def is_phone_mirror_device(device) -> bool:
    """设备字典是否是手机投屏/云鸣潮安卓UA窗口。"""
    if not isinstance(device, dict):
        return False
    if device.get('phone_mirror'):
        return True
    return str(device.get('imei') or '') in ('pc_phone_mirror', 'pc_phone_mirror_desktop',
                                             'pc_phone_mirror_cloud')


def phone_mirror_axis_hint_needed(device=None, device_manager=None, global_config=None) -> bool:
    if global_config is not None:
        if _axis_enabled_in(global_config):
            return False
    elif axis_enabled():
        return False
    if device is None and device_manager is not None:
        try:
            device = device_manager.get_preferred_device()
        except Exception as error:
            logger.debug(f'phone mirror device read failed: {error}')
            device = None
    return is_phone_mirror_device(device)


def _find_main_window(parent=None):
    try:
        from PySide6.QtWidgets import QApplication, QWidget
    except Exception as error:
        logger.debug(f'axis hint qt import failed: {error}')
        return None
    app = QApplication.instance()
    if app is None:
        return None
    if isinstance(parent, QWidget):
        window = parent.window()
        if window is not None:
            return window
    window = app.activeWindow()
    if window is not None:
        return window
    candidates = [widget for widget in app.topLevelWidgets()
                  if hasattr(widget, 'goto_global_config')]
    for candidate in candidates:
        if candidate.isVisible():
            return candidate
    return candidates[0] if candidates else None


def open_axis_setting(parent=None) -> bool:
    """打开「设置 → 云游戏」并滚动到战斗排轴分组。"""
    window = _find_main_window(parent)
    if window is None:
        return False
    goto = getattr(window, 'goto_global_config', None)
    if not callable(goto):
        return False
    try:
        setting_tab = getattr(window, 'setting_tab', None)
        page = setting_tab.page() if setting_tab is not None else None
        search_box = getattr(page, 'search_box', None)
        if search_box is not None:
            search_box.clear()
    except Exception as error:
        logger.debug(f'axis hint clear search failed: {error}')
    try:
        goto(ENABLE_KEY)
    except Exception as error:
        logger.warning(f'axis hint goto config failed: {error}')
        return False
    return True


def show_phone_mirror_axis_hint(parent=None, device=None, device_manager=None, global_config=None):
    """切换到手机投屏且未开战斗排轴时，在主窗口弹一次提示。"""
    global _PHONE_MIRROR_HINT_TOAST
    if not phone_mirror_axis_hint_needed(device=device, device_manager=device_manager,
                                          global_config=global_config):
        return None
    window = _find_main_window(parent)
    if window is None:
        return None
    try:
        from ok.ui.qt.kit.feedback import show_toast
    except Exception as error:
        logger.debug(f'axis hint toast import failed: {error}')
        return None
    old = _PHONE_MIRROR_HINT_TOAST
    if old is not None:
        try:
            import shiboken6
            if shiboken6.isValid(old):
                old.close()
        except Exception:
            pass
    toast = show_toast(
        window,
        PHONE_MIRROR_HINT_MESSAGE,
        title=PHONE_MIRROR_HINT_TITLE,
        tone='warning',
        duration=12000,
        actions=[
            ('去开启', lambda: open_axis_setting(window), 'primary'),
            ('知道了', None),
        ],
    )
    _PHONE_MIRROR_HINT_TOAST = toast
    return toast


def schedule_phone_mirror_axis_hint(delay_ms=500, parent=None, device_manager=None,
                                    global_config=None) -> bool:
    """配置热切换到手机投屏后等设备列表刷新完再检查一次。"""
    try:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
    except Exception:
        return False
    if QApplication.instance() is None:
        return False
    QTimer.singleShot(int(delay_ms), lambda: show_phone_mirror_axis_hint(
        parent=parent, device_manager=device_manager, global_config=global_config))
    return True


def load_axis_store():
    """读排轴配置；文件缺失/损坏时返回默认轴（并顺手写回一份，便于用户改）。"""
    from src.task import CombatAxis as axis
    path = axis_store_path()
    if not os.path.exists(path):
        store = axis.default_store()
        try:
            axis.save_store(path, store)
            logger.info(f'排轴: 已生成默认轴 {path}')
        except Exception as error:
            logger.warning(f'排轴: 默认轴写入失败 {error}')
        return store
    try:
        with open(path, 'r', encoding='utf-8') as f:
            raw = json.load(f)
        return axis.validate_store(raw)
    except Exception as error:
        logger.warning(f'排轴: 配置无效，改用默认轴 ({error})')
        return axis.default_store()


def mode_for_task(task) -> str:
    """把任务映射到排轴模式；目前只有 4C 与日常两条轴，其它走 4C 轴。"""
    name = type(task).__name__
    if 'Daily' in name:
        return 'daily'
    return 'combat_4c'
