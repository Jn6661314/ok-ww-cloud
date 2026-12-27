"""排轴（战斗时间轴）模式的开关与配置文件位置。

设置项在「设置 → 云游戏 → 战斗排轴」，配置文件是 ``<config 目录>/combat_axis.json``，
格式见 ``src/task/CombatAxis.py``；文件不存在时自动落一份「云·4C 默认轴」。
"""

from __future__ import annotations

import json
import os

from ok import Logger

logger = Logger.get_logger(__name__)

CONFIG_GROUP = '云游戏'
ENABLE_KEY = '战斗排轴Enable'
FILE_NAME = 'combat_axis.json'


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


def axis_enabled() -> bool:
    """读「战斗排轴Enable」；读不到配置就当关闭，绝不让配置问题打断战斗。"""
    try:
        from ok import og
        executor = getattr(og, 'executor', None)
        global_config = getattr(executor, 'global_config', None)
        cloud = global_config.get_config(CONFIG_GROUP) if global_config is not None else None
    except Exception as error:
        logger.debug(f'axis settings read failed: {error}')
        return False
    if not isinstance(cloud, dict):
        return False
    return bool(cloud.get(ENABLE_KEY, False))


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
