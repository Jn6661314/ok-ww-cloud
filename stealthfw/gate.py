"""stealthfw 与宿主「减特征设置」的协商门。

宿主（定制版）有一份用户可见的开关：``%APPDATA%/ok-ww-custom/stealth_lite.json``
（设置页「减特征设置」写入）。stealthfw 是移植进来的独立隐蔽层，两边都改同一批
运行时对象（``ok.util.window`` / 输入后端 / capture / logger / 快捷方式），
如果各装各的会互相覆盖。

本模块让 stealthfw **服从宿主的总开关**，并提供：

* :func:`host_permission` —— 读宿主开关，算出 stealthfw 能不能装；
* :func:`device_allowed` —— 设备模式确定后再判一次（云游戏/投屏/远控等场景禁用）；
* :func:`host_layers` —— 宿主已经接管了哪些层，stealthfw 据此让路。

约定：宿主开关 ``enable`` 默认为 true（基础防封默认开启），用户可在设置页关掉；
关掉后 stealthfw 整体不安装。``only_pc_exe`` 默认 true：云游戏 / 手机投屏 /
远控串流这些场景不做伪装（没有本地 ACE，且伪装会干扰投屏定位与云端分辨率）。
"""

from __future__ import annotations

import json
import logging
import os

logger = logging.getLogger(__name__)

HOST_CONFIG = os.path.join('ok-ww-custom', 'stealth_lite.json')


def host_config_path() -> str:
    base = os.environ.get('APPDATA') or os.path.expanduser('~')
    return os.path.join(base, HOST_CONFIG)


def host_config() -> dict:
    """读宿主的减特征开关配置；读不到按「全关」处理。"""
    path = host_config_path()
    try:
        with open(path, 'r', encoding='utf-8') as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def host_permission() -> tuple[bool, str]:
    """宿主是否允许安装 stealthfw。

    返回 ``(allowed, reason)``：

    * 配置文件不存在 → 允许（宿主默认总开关是开的，见 ``stealth_lite.load_config``
      的默认值 enable=True），此时走默认配置；
    * 配置文件存在且 ``enable`` 为 false → 拒绝（用户显式关掉了）；
    * 其它情况 → 允许。
    """
    path = host_config_path()
    if not os.path.isfile(path):
        # 没有配置文件 = 用户没改过 = 用默认（默认开启基础防封）。
        cfg = {}
    else:
        cfg = host_config()
    if not cfg.get('enable', True):
        return False, 'host switch disabled by user'
    return True, 'host switch enabled'


def host_layers() -> dict:
    """宿主勾选了哪些层。"""
    cfg = host_config()
    return {
        'shadow_runtime': bool(cfg.get('shadow_runtime')),
        'process_hook': bool(cfg.get('process_hook')),
        'artifacts': bool(cfg.get('artifacts')),
        'scrub_shell_history': bool(cfg.get('scrub_shell_history')),
    }


def host_only_pc_exe() -> bool:
    cfg = host_config()
    return bool(cfg.get('only_pc_exe', True))


def device_allowed(device_manager=None) -> tuple[bool, str]:
    """设备模式确定后再判一次。

    宿主默认 ``only_pc_exe=True``：云游戏 / 手机投屏 / 远控串流这些场景不做伪装
    （没有本地 ACE 可规避，且伪装会干扰投屏定位与云端分辨率契约）。
    """
    if not host_only_pc_exe():
        return True, 'host allows all device modes'
    try:
        from src import stealth_lite
        local = stealth_lite.is_local_pc_exe(device_manager)
    except Exception as error:  # noqa: BLE001 - 判不出来时按“不伪装”处理
        logger.debug('device_allowed: %s', error)
        return False, f'device check failed: {error}'
    if local:
        return True, 'local pc exe'
    return False, 'not local pc exe (cloud/mirror/stream)'
