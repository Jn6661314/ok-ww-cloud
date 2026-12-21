"""COCO 战斗总开关。

借鉴 okwwgb 的插件式开关: 一个全局开关控制 coco 战斗/打本能力, 出问题时关掉
即可回到 ok-ww 原版战斗逻辑, 不需要删插件目录或回退版本。

默认关闭（COCO 战斗插件仍有 bug，默认回到 ok-ww 原版战斗逻辑；需要用时在
设置 → COCO 战斗 手动开启）。读不到配置或读取异常时保守返回 False。
"""
from ok import Logger, og

logger = Logger.get_logger(__name__)

CONFIG_NAME = 'COCO 战斗'
ENABLE_KEY = 'Enable'


def coco_battle_enabled(task=None):
    """COCO 战斗是否启用；未知/读配置失败时按关闭处理（默认关闭）。"""
    try:
        config = None
        if task is not None:
            getter = getattr(task, 'get_global_config', None)
            if callable(getter):
                config = getter(CONFIG_NAME)
        if config is None:
            global_config = getattr(og, 'global_config', None)
            if global_config is not None:
                config = global_config.get_config(CONFIG_NAME)
        if config is None:
            return False
        return bool(config.get(ENABLE_KEY, False))
    except Exception:
        return False


def note_coco_battle_disabled(task=None, feature='COCO 战斗'):
    """提示一次 COCO 战斗已关闭；返回是否真的打印了提示。"""
    holder = task if task is not None else og
    flag = '_coco_battle_disabled_noted'
    if getattr(holder, flag, False):
        return False
    setattr(holder, flag, True)
    message = f'{feature}已关闭（设置 → COCO 战斗），已回退原版战斗逻辑'
    log_warning = getattr(holder, 'log_warning', None) if task is not None else None
    if callable(log_warning):
        log_warning(message)
    else:
        logger.info(message)
    return True
