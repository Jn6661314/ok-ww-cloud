# Copyright (c) 2026 Ryshcyn <https://github.com/Ryshcyn/ok-cloud-pointer-lock>
# Licensed under the MIT License; see LICENSE in this directory.
# 定制版适配实现由 ok-ww-cloud 维护，详见 README.md 与 docs/plugins.md。

"""OK-WW 插件: 云鸣潮指针锁一键切档(定制版适配实现)。

原版 ``ok-cloud-pointer-lock`` 的做法是 import 时把
``ok.device.capture_methods.browser.FAKE_POINTER_LOCK_JS`` 换成它自己的可逆桥接,
只支持 real / fake 两档。定制版已经是三档(真实锁定 / 绝对坐标 / 伪锁定)并且自带
可逆桥接(``LIVE_POINTER_LOCK_BRIDGE_JS``), 两套 JS 抢同一份 DOM 状态会互相覆盖:
伪锁定的 prototype 一旦被它刷新, 「绝对坐标」档就再也回不去, 而且只能重启才生效。

所以这里不再注入任何 JS, 只做一层开关: 把插件的启用/停用映射到定制版的
``BrowserCaptureMethod.set_pointer_lock_mode()`` / ``apply_hide_cursor()``, 走同一套
桥接, 支持运行中切档、不重载页面(云游戏重载 = 重连 + 丢进度)。

  开启 = 真实锁定(大世界可 360° 手动转视角, 浏览器会收掉系统光标)
  关闭 = 绝对坐标(拒绝锁定请求, 坐标即绝对位置, 适合后台挂机)
"""

from __future__ import annotations

import threading

from ok import Logger, TriggerTask, og

logger = Logger.get_logger(__name__)

_CLOUD_CONFIG_NAME = '云游戏'
_HIDE_CURSOR_KEY = '隐藏系统鼠标光标'
_POINTER_LOCK_KEY = '锁定鼠标模式'

# 插件开关 -> 定制版三档
_ON_MODE = 'real'
_OFF_MODE = 'off'
_MODE_LABELS = {'real': '真实锁定', 'off': '绝对坐标'}


def _cloud_capture():
    """当前浏览器抓取方法; 不是云游戏(browser)设备时返回 None。"""
    try:
        from ok.device.capture_methods.browser import BrowserCaptureMethod
        manager = getattr(og, 'device_manager', None)
        capture = getattr(manager, 'capture_method', None) if manager else None
        if isinstance(capture, BrowserCaptureMethod):
            return capture
    except Exception as exc:
        logger.debug(f'ok_cloud_pointer_lock: capture lookup failed: {exc}')
    return None


def _cloud_config():
    try:
        gc = getattr(og, 'global_config', None)
        return gc.get_config(_CLOUD_CONFIG_NAME) if gc is not None else None
    except Exception:
        return None


class CloudPointerLockTask(TriggerTask):
    """云鸣潮指针锁开关: 真实锁定 / 绝对坐标, 运行中实时切换。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = '云鸣潮真实鼠标锁'
        self.description = (
            '开启: 真实鼠标锁定(大世界可 360° 转视角, 浏览器会收掉系统光标);\n'
            '关闭: 绝对坐标(不锁鼠标, 适合后台挂机)。\n'
            '走定制版内置的可逆桥接, 运行中即时生效, 不重载页面、不断连接。'
        )
        self.default_config.update({
            '_enabled': True,
            '开关联动隐藏系统鼠标光标': True,
        })
        self.config_description.update({
            '开关联动隐藏系统鼠标光标': (
                '开启: 切到真实锁定时自动打开「云游戏 → 隐藏系统鼠标光标」, '
                '切回绝对坐标时恢复原值。真实锁定会被浏览器强制收掉系统光标, '
                '不同步这个开关会看起来像"光标开关失灵"。'
            ),
        })
        self.trigger_interval = 60.0
        self._saved_hide_cursor = None
        self._watcher_started = False

    def on_create(self):
        super().on_create()
        self._start_watcher()
        self._sync_now()

    def enable(self):
        super().enable()
        self._sync_now(force=True)

    def disable(self):
        super().disable()
        self._sync_now(force=True)

    def run(self):
        # 切档在 enable/disable 里即时做; watcher 只兜页面重建(重进游戏/切设备)。
        return False

    def _desired_mode(self) -> str:
        return _ON_MODE if self.enabled else _OFF_MODE

    def _sync_cursor_option(self, mode: str) -> None:
        if not self.config.get('开关联动隐藏系统鼠标光标', True):
            return
        capture = _cloud_capture()
        if capture is None:
            return
        try:
            if mode == 'real':
                if self._saved_hide_cursor is None:
                    self._saved_hide_cursor = capture._hide_cursor_enabled()
                if not self._saved_hide_cursor:
                    capture.apply_hide_cursor(True)
            elif self._saved_hide_cursor is not None:
                capture.apply_hide_cursor(self._saved_hide_cursor)
                self._saved_hide_cursor = None
        except Exception as exc:
            logger.debug(f'ok_cloud_pointer_lock: cursor sync skipped: {exc}')

    def _persist_mode(self, mode: str) -> None:
        cfg = _cloud_config()
        if cfg is None:
            return
        try:
            cfg[_POINTER_LOCK_KEY] = _MODE_LABELS.get(mode, '真实锁定')
        except Exception as exc:
            logger.debug(f'ok_cloud_pointer_lock: config write skipped: {exc}')

    def _sync_now(self, force: bool = False, timeout: int = 15) -> None:
        mode = self._desired_mode()
        self._sync_cursor_option(mode)
        capture = _cloud_capture()
        if capture is None:
            # 非云游戏设备(或浏览器还没起): 只写配置, 下次启动浏览器按新档位落档。
            if force:
                self._persist_mode(mode)
            return
        applied = capture.set_pointer_lock_mode(mode, timeout=timeout)
        if force or applied is not None:
            logger.info(f'ok_cloud_pointer_lock: pointer lock -> {mode} (applied={applied})')

    def _expected_mode(self, capture) -> str:
        """页面当前应有的档位：自动任务运行时真实锁定会临时按绝对坐标生效。"""
        getter = getattr(capture, 'effective_pointer_lock_mode', None)
        if callable(getter):
            try:
                return getter()
            except Exception:
                pass
        return self._desired_mode()

    def _applied_mode(self, capture):
        page = getattr(capture, 'page', None)
        if page is None or page.is_closed():
            return None
        try:
            return capture.run_in_loop(
                page.evaluate('() => (window.__okPointerLockBridge || {}).mode || null'),
                timeout=3)
        except Exception:
            return None

    def _start_watcher(self) -> None:
        if self._watcher_started:
            return
        self._watcher_started = True
        exit_event = getattr(og, 'exit_event', None)

        def _wait(seconds):
            if exit_event is not None:
                return bool(exit_event.wait(seconds))
            import time
            time.sleep(seconds)
            return False

        def _watch():
            backoff = 0
            try:
                while True:
                    if _wait(5.0):
                        break
                    capture = _cloud_capture()
                    if capture is None:
                        continue
                    applied = self._applied_mode(capture)
                    if applied is None:
                        # 页面没就绪/卡顿时别每 2 秒连续 evaluate+切档，越堆越卡；
                        # 退避后再试，避免拖慢长挂机的云游戏页面。
                        backoff = min(backoff + 1, 6)
                        if backoff >= 2:
                            logger.debug(f'ok_cloud_pointer_lock: page not ready, backoff={backoff}')
                        _wait(min(30.0, 5.0 * backoff))
                        continue
                    backoff = 0
                    # 页面重建后桥接会丢, 这里补回当前档位。
                    if applied != self._expected_mode(capture):
                        self._sync_now(timeout=3)
            except Exception as exc:  # pragma: no cover - 仅防御
                logger.warning(f'ok_cloud_pointer_lock: watcher stopped: {exc}')

        threading.Thread(target=_watch, name='CloudPointerLockWatch', daemon=True).start()
