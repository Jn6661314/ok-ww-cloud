"""云游戏下的「原地重锁」参数（设置 → 云游戏 → 聚落/4C 刷声骸）。

为什么单独抽出来
----------------
锁敌判定全在 ``CombatCheck`` 里，聚落刷声骸和刷 4C（刷声骸副本）用的是同一套。
云游戏画面经串流压缩，血条会闪断几秒，``target_enemy_time_out`` 太短就会把
活着的 boss 判成“没怪”，表现是：

- 聚落：打几只就放弃当前聚落换下一个；
- 刷 4C：中键锁敌丢包 → 以为没怪 → 脱战站桩，被打死或白丢这一场。

这两个值以前只在 ``NightmareNestTask`` 里读，刷 4C 完全不认；现在统一从这里读，
两处共用同一份配置。本地 PC 不受影响（非浏览器端一律沿用任务自己的值）。
"""

from __future__ import annotations

from ok import Logger

logger = Logger.get_logger(__name__)

CONFIG_GROUP = '云游戏'
TIMEOUT_KEY = '聚落重锁超时(秒)'
RETRIES_KEY = '聚落重锁次数'
DEFAULT_TIMEOUT = 8
DEFAULT_RETRIES = 3


def _as_int(value, default, low, high):
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return default


def cloud_lock_config():
    """读「设置 → 云游戏」里的重锁配置，读不到就用默认值。"""
    try:
        from ok import og
        executor = getattr(og, 'executor', None)
        global_config = getattr(executor, 'global_config', None)
        cloud = global_config.get_config(CONFIG_GROUP) if global_config is not None else None
    except Exception as error:  # 读配置失败不能打断战斗
        logger.debug(f'cloud lock settings read failed: {error}')
        return DEFAULT_TIMEOUT, DEFAULT_RETRIES
    if not isinstance(cloud, dict):
        return DEFAULT_TIMEOUT, DEFAULT_RETRIES
    return (_as_int(cloud.get(TIMEOUT_KEY), DEFAULT_TIMEOUT, 1, 60),
            _as_int(cloud.get(RETRIES_KEY), DEFAULT_RETRIES, 0, 8))


def apply_lock_settings(task, base_timeout, base_retries=0, tag=''):
    """把「原地重锁」参数落到 ``CombatCheck`` 上，返回 (timeout, retries)。

    Args:
        task: 任务对象（需要 ``is_browser()`` 与 CombatCheck 的属性）。
        base_timeout / base_retries: 该任务自己的默认值（本地 PC 沿用）。
        tag: 日志里用来区分是聚落还是 4C。

    只有浏览器云游戏才用「设置」里的值；本地 PC、单机安卓一律不被这组配置影响。
    """
    timeout, retries = base_timeout, base_retries
    try:
        is_cloud = bool(task.is_browser())
    except Exception:
        is_cloud = False
    if is_cloud:
        timeout, retries = cloud_lock_config()
        logger.info(f'{tag or "cloud"} lock settings: timeout={timeout}s retries={retries}')
    task.target_enemy_time_out = timeout
    task.target_enemy_retry_timeout = timeout
    task.target_enemy_retry_count = retries
    task.target_lost_give_up = False
    task._target_retried_this_episode = False
    return timeout, retries
