"""手机投屏/远程串流配置合并迁移。

背景
----
以前左侧「游戏」分组有三个独立菜单:

  * ``MuMu 安卓 Config`` —— 安卓端编队(手填/识别);
  * ``手机投屏`` —— 真机投屏驱动鸣潮(内置引擎 / NectarLink 桌面端);
  * ``远控串流窗口(试验性)`` —— 把远控/串流软件的窗口当 PC 设备驱动。

三者本质上都是"用另一台设备/另一路画面驱动鸣潮", 分三页很碎, 现在合成一个
菜单, 显示名「手机投屏/远程串流」, 页内用 group 分成"编队/手机投屏/远程串流"
三块卡片。

为什么要迁移
------------
框架里 ConfigOption 的**名字就是配置文件名** (``configs/<名字>.json``)。合并后
统一用 ``MuMu 安卓 Config`` 作为内部名(这样 ``BaseWWTask`` 等运行时按名读取的
地方都不用改), 另两个菜单的键要并进它的 JSON, 否则用户原来的设置(投屏 Enable、
分辨率、串流预设等)会"消失"。

键冲突
------
``手机投屏`` 和 ``远控串流窗口(试验性)`` 都有 ``Enable`` 键, 语义不同。合并后:
  * 手机投屏的开关保留 ``Enable`` (``globals.py`` 读取点不变);
  * 远控串流的开关改名 ``远控串流Enable`` (``stream_window.py`` 读取点同步改)。

迁移规则
--------
  * 目标配置已有对应键 —— 以目标为准(用户已在新版改过), 不覆盖;
  * 目标缺失 —— 用两个旧文件补进来;
  * 远控串流旧文件的 ``Enable`` 映射到 ``远控串流Enable``;
  * 迁移成功后删除两个旧文件(留着只会让人以为还有效)。
"""

import json
import os
import sys

# 合并后的内部配置名(与 config.py 的 ConfigOption 名一致)。
# 刻意不叫 *_CONFIG_NAME —— 框架有个一致性检查要求所有 *_CONFIG_NAME 常量
# 都已注册成 ConfigOption, 而这些旧名字已经不再是独立配置项。
MERGED_MENU_NAME = 'MuMu 安卓 Config'

# 迁移前的两个菜单名。
OLD_PHONE_MIRROR = '手机投屏'
OLD_STREAM_WINDOW = '远控串流窗口(试验性)'

# 合并后为避免与手机投屏 Enable 冲突, 远控串流开关用的新键名。
STREAM_ENABLE_KEY = '远控串流Enable'


def _config_dir() -> str:
    """配置文件目录, 取法与框架一致(cwd 相对的 get_relative_path)。"""
    base = os.environ.get('OKWW_CONFIG_DIR')
    if base:
        return base
    try:
        from ok.util.config import Config
        from ok.util.file import get_relative_path
        return get_relative_path(Config.config_folder)
    except Exception:
        return os.path.join(os.getcwd(), 'configs')


def _path(name: str) -> str:
    return os.path.join(_config_dir(), f'{name}.json')


def _read(name: str):
    try:
        with open(_path(name), 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _write(name: str, data: dict) -> bool:
    path = _path(name)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
        return True
    except Exception:
        return False


def is_real_startup() -> bool:
    """只在真正启动 ok-ww 时迁移, 别让单测去碰用户真实配置。"""
    if os.environ.get('OKWW_FORCE_MIGRATION') == '1':
        return True
    argv0 = os.path.basename(sys.argv[0] if sys.argv else '').lower()
    return argv0 in ('main.py', 'main_debug.py', 'ok-ww.exe', 'ok-ww', 'ok_ww.exe')


def _merge_into(target: dict, source: dict, *, rename_enable: bool = False) -> bool:
    """把 source 的键并进 target; 已存在的键不覆盖。返回是否有改动。"""
    changed = False
    for key, value in source.items():
        out_key = STREAM_ENABLE_KEY if (rename_enable and key == 'Enable') else key
        if out_key not in target:
            target[out_key] = value
            changed = True
    return changed


def migrate_mirror_stream_config(verbose: bool = True) -> bool:
    """把「手机投屏」「远控串流窗口(试验性)」并进合并后的菜单。"""
    if not is_real_startup():
        return False
    phone = _read(OLD_PHONE_MIRROR)
    stream = _read(OLD_STREAM_WINDOW)
    if phone is None and stream is None:
        return False

    target = _read(MERGED_MENU_NAME)
    if target is None:
        target = {}
    changed = _merge_into(target, phone or {})
    changed = _merge_into(target, stream or {}, rename_enable=True) or changed
    if changed and not _write(MERGED_MENU_NAME, target):
        return False
    if verbose and changed:
        print(f'[手机投屏/远程串流] 已把旧配置合并到「{MERGED_MENU_NAME}」')

    for name in (OLD_PHONE_MIRROR, OLD_STREAM_WINDOW):
        path = _path(name)
        try:
            if os.path.exists(path):
                os.remove(path)
                if verbose:
                    print(f'[手机投屏/远程串流] 已删除旧配置文件 {os.path.basename(path)}')
        except Exception:
            pass
    return True
