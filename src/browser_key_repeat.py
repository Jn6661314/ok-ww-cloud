"""战斗期间把发给浏览器的按键重复几遍（修「按键掉包」）。

背景
----
云鸣潮是浏览器云游戏，程序通过 CDP 的 ``Input.dispatchKeyEvent`` 发按键。
浏览器（含云游戏页面自己的 WebRTC 数据通道）在抖动/丢帧时偶发**吞掉**某个
keyDown 或 keyUp：脚本日志写"已按 e"，游戏里却没放技能、没切人，或者长按
变成没松开。用户侧表现就是"按键响应容易掉包"。

修法不是加权重重试，而是**战斗期间把每个按键连发 N 次**（间隔几十毫秒）：
一次被吞，后面几次总能命中；风暴里多按一下的代价远小于少按一下。

为什么只在战斗期间
------------------
- 战斗是唯一"按了就掉帧、还等不起下一轮"的场景，掉包的损失最大。
- 大世界里连发会放大位移（走位键发两次 = 多走一格）、菜单里连发会翻页、
  切人键连发可能连切两个人。所以战斗外一律保持单发，行为与旧版一致。

配置读 ``云游戏`` 全局配置（两档都在「设置 -> 云游戏 -> 输入与视角」）：
- ``战斗按键重复次数``：1 = 关闭（默认），2~5 为连发次数
- ``战斗按键重复间隔(毫秒)``：默认 30，限制 5~200

本模块只做策略，不碰 CDP：``plan()`` 给 interaction 层算"这次要发几下"，
``combat_scope()`` 由 ``BaseCombatTask.combat_once`` 这类战斗循环进出时包住。
"""
from __future__ import annotations

import functools
import threading
from contextlib import contextmanager

CONFIG_NAME = '云游戏'
KEY_COUNT = '战斗按键重复次数'
KEY_GAP_MS = '战斗按键重复间隔(毫秒)'

DEFAULT_COUNT = 1
DEFAULT_GAP_MS = 30
MIN_COUNT = 1
MAX_COUNT = 5
MIN_GAP_MS = 5
MAX_GAP_MS = 200

_lock = threading.RLock()
_combat_depth = 0


def _cloud_config():
    """取云游戏配置（从 og.executor），取不到返回空 dict。与 cloud_input 同源。"""
    try:
        from ok import og
        executor = getattr(og, 'executor', None)
        if executor is None or executor.global_config is None:
            return {}
        cfg = executor.global_config.get_config(CONFIG_NAME)
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def _as_int(value, default):
    if isinstance(value, bool):
        return int(value)
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _clamp(value, low, high):
    return max(low, min(high, value))


def settings(config=None):
    """把配置读成 ``(count, gap_ms)`` 并夹到安全范围。纯函数，便于测试。"""
    cfg = _cloud_config() if config is None else config
    if not isinstance(cfg, dict):
        cfg = {}
    count = _clamp(_as_int(cfg.get(KEY_COUNT, DEFAULT_COUNT), DEFAULT_COUNT), MIN_COUNT, MAX_COUNT)
    gap = _clamp(_as_int(cfg.get(KEY_GAP_MS, DEFAULT_GAP_MS), DEFAULT_GAP_MS), MIN_GAP_MS, MAX_GAP_MS)
    return count, gap


def enter_combat():
    """进入战斗作用域。可嵌套，成对调用 exit_combat()。"""
    global _combat_depth
    with _lock:
        _combat_depth += 1


def exit_combat():
    """离开战斗作用域。多余调用只把计数压到 0，不会变负。"""
    global _combat_depth
    with _lock:
        _combat_depth = max(0, _combat_depth - 1)


def combat_active():
    with _lock:
        return _combat_depth > 0


def reset():
    """清空战斗栈（任务异常退出后清场用）。"""
    global _combat_depth
    with _lock:
        _combat_depth = 0


@contextmanager
def combat_scope():
    """围绕一段战斗循环使用；异常退出也会正确出栈。"""
    enter_combat()
    try:
        yield
    finally:
        exit_combat()


def combat_scoped(func):
    """把整个函数当成一个战斗作用域（只用在「函数体就是战斗循环」的地方，
    不要套在含收尾/切奶/切人按键的方法上，否则那些键也会被连发）。"""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        with combat_scope():
            return func(*args, **kwargs)

    return wrapper


def plan(config=None):
    """这次按键要发几下、间隔多少秒。战斗外或次数=1 时返回 ``(1, 0.0)``。"""
    count, gap_ms = settings(config)
    if count <= 1 or not combat_active():
        return 1, 0.0
    return count, gap_ms / 1000.0
