# -*- coding: utf-8 -*-
"""云鸣潮异常自动重启「卡死」的边界保护。

线上现象: 游戏页面冻结后自动重启会停在「出错，正在自动重启 x/5」不动, 关窗口
也退不出去。根因是重启链路上每一步都能无限等:

  1. ``run_in_loop`` 超时只 cancel 了 concurrent Future, 对已经开始执行的协程无效,
     协程继续 await, ``loop.stop()`` 永不生效;
  2. ``start_browser`` 复用默认 15 秒超时, 云游戏冷启动(导航 60s)必被判超时;
  3. 页面冻结时 ``browser.close()`` 等不到进程退出, 旧 Chrome 一直占着
     ``cache/playwright``, 新实例起不来、profile 也换不了。
  4. ``close()`` 可能被两个线程同时调, 同一 loop 被两次 run_until_complete 互锁。

覆盖:
  1. run_in_loop 超时真取消协程(不留下永远挂着的协程);
  2. close 在关闭超时后强杀浏览器进程并正常返回;
  3. start_browser 首次没页面时强杀残留再重试一次, 且不抛异常;
  4. restart_browser 拿不到重启锁时立刻放弃(不排队互锁);
  5. restart_browser 会等进程退出, 等不到就强杀;
  6. restart_browser_bounded 超时后强杀并返回 False(不让任务停死);
  7. wait_cloud_ready 的等待上限被收敛到 CLOUD_READY_TIMEOUT。
"""
import asyncio
import os
import sys
import threading
import time
from unittest.mock import Mock, patch

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)

import unittest

from ok.device.capture_methods import browser as browser_mod
from ok.device.capture_methods.browser import BrowserCaptureMethod
from src import cloud_browser, cloud_recovery


def start_loop():
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, name='test-loop', daemon=True)
    thread.start()
    return loop, thread


def make_capture(loop=None, thread=None):
    """只装配 close/start 用到的状态, 不真起浏览器。"""
    capture = object.__new__(BrowserCaptureMethod)
    capture.loop, capture.loop_thread = loop, thread
    capture._webrtc = None
    capture.wgc_capture = None
    capture.browser = None
    capture.page = None
    capture.latest_frame = None
    capture.hwnd = 0
    capture.last_hwnd = 0
    capture._closing_lock = threading.Lock()
    capture._profile_dir = 'cache/playwright'
    capture.capture_mode = 'webrtc'
    return capture


def drop(coro, timeout=None):
    """替身 run_in_loop: 关掉协程避免 "never awaited" 警告, 返回 None 表示超时。"""
    if hasattr(coro, 'close'):
        coro.close()
    return None


class RunInLoopCancelTest(unittest.TestCase):

    def setUp(self):
        self.loop, self.thread = start_loop()

    def tearDown(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=2)

    def test_timeout_really_cancels_coroutine(self):
        capture = make_capture(self.loop, self.thread)
        cancelled = threading.Event()

        async def stuck():
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                cancelled.set()
                raise

        started = time.monotonic()
        result = capture.run_in_loop(stuck(), timeout=0.3)
        elapsed = time.monotonic() - started

        self.assertIsNone(result)
        # 卡在 60 秒 sleep 的协程必须被真正取消, 而不是留个孤儿在 loop 里。
        self.assertTrue(cancelled.wait(2), 'stuck coroutine was not cancelled')
        self.assertLess(elapsed, 5, 'run_in_loop did not respect its timeout')
        # loop 还能继续服务后续调用(没有被卡死的协程占住)。
        async def quick():
            return 'ok'

        self.assertEqual(capture.run_in_loop(quick(), timeout=5), 'ok')


class CloseHardTimeoutTest(unittest.TestCase):

    def setUp(self):
        self.loop, self.thread = start_loop()

    def tearDown(self):
        if not self.loop.is_closed():
            self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=2)

    def test_close_kills_processes_when_close_times_out(self):
        capture = make_capture(self.loop, self.thread)
        capture.run_in_loop = drop  # 模拟 browser.close() 永远等不到进程退出
        with patch.object(browser_mod, 'kill_profile_browsers', return_value=2) as kill:
            started = time.monotonic()
            capture.close()
            elapsed = time.monotonic() - started
        self.assertGreaterEqual(kill.call_count, 1)
        self.assertLess(elapsed, 20, 'close() blocked on a frozen browser')
        self.assertIsNone(capture.page)
        self.assertIsNone(capture.browser)

    def test_concurrent_close_is_skipped(self):
        capture = make_capture(self.loop, self.thread)
        capture.run_in_loop = drop
        started = threading.Event()

        capture._closing_lock.acquire()
        try:
            worker = threading.Thread(target=lambda: (started.set(), capture.close()))
            worker.start()
            started.wait(2)
            worker.join(timeout=30)
            self.assertFalse(worker.is_alive(), 'concurrent close() deadlocked')
        finally:
            capture._closing_lock.release()


class StartBrowserRetryTest(unittest.TestCase):

    def test_retries_once_and_kills_stale_processes(self):
        capture = make_capture()
        capture.run_in_loop = drop  # 启动始终不产出页面
        with patch.object(browser_mod, 'kill_profile_browsers', return_value=1) as kill, \
                patch.object(browser_mod.time, 'sleep'):
            capture.start_browser()
        self.assertGreaterEqual(kill.call_count, 1)
        # 不抛异常: 设备启动/重启链靠 connected() 判定失败, 抛出去会打断正常启动流程。
        self.assertIsNone(capture.page)

    def test_start_browser_uses_generous_startup_timeout(self):
        self.assertGreaterEqual(browser_mod.STARTUP_TIMEOUT, 60)


class RestartBrowserGuardTest(unittest.TestCase):

    def test_lock_timeout_gives_up_instead_of_queueing(self):
        cloud_browser._RESTART_LOCK.acquire()
        try:
            with patch.object(cloud_browser, 'RESTART_LOCK_TIMEOUT', 0.01):
                started = time.monotonic()
                self.assertFalse(cloud_browser.restart_browser(None))
                self.assertLess(time.monotonic() - started, 5)
        finally:
            cloud_browser._RESTART_LOCK.release()

    def test_expired_deadline_does_not_launch_a_new_browser(self):
        """恢复链已经超时放弃后, 后台线程不能再起一个新实例去抢设备。"""
        task = Mock()
        manager = Mock()
        task.executor.device_manager = manager
        capture = Mock()
        with patch.object(cloud_browser, 'resolve_account', return_value='acc'), \
                patch.object(cloud_browser, '_close_capture'), \
                patch.object(cloud_browser, 'wait_browser_exit', return_value=True), \
                patch.object(cloud_browser, 'prepare_live_profile'), \
                patch('ok.device.capture.BrowserCaptureMethod', return_value=capture):
            ok = cloud_browser.restart_browser(
                task, account_key='acc', save_previous=False, deadline=time.monotonic() - 1)
        self.assertFalse(ok)
        capture.start_browser.assert_not_called()

    def test_kills_browser_when_it_does_not_exit(self):
        task = Mock()
        manager = Mock()
        task.executor.device_manager = manager
        capture = Mock()
        capture.connected.return_value = True
        with patch.object(cloud_browser, 'resolve_account', return_value='acc'), \
                patch.object(cloud_browser, '_close_capture') as closed, \
                patch.object(cloud_browser, 'wait_browser_exit', return_value=False), \
                patch.object(cloud_browser, 'kill_stale_browsers', return_value=3) as kill, \
                patch.object(cloud_browser, 'prepare_live_profile') as prepare, \
                patch('ok.device.capture.BrowserCaptureMethod', return_value=capture), \
                patch('ok.device.interaction.BrowserInteraction'):
            ok = cloud_browser.restart_browser(task, account_key='acc', save_previous=False)
        self.assertTrue(ok)
        self.assertEqual(closed.call_count, 1)
        self.assertGreaterEqual(kill.call_count, 1)
        prepare.assert_called_once_with('acc')
        capture.start_browser.assert_called_once()


class BoundedRestartTest(unittest.TestCase):

    def test_watchdog_returns_and_kills_on_timeout(self):
        task = Mock()
        task.tr = str
        with patch.object(cloud_browser, 'restart_browser',
                          side_effect=lambda *a, **k: time.sleep(30)), \
                patch.object(cloud_browser, 'kill_stale_browsers', return_value=1) as kill:
            started = time.monotonic()
            ok = cloud_recovery.restart_browser_bounded(task, account='acc', time_out=0.2)
            elapsed = time.monotonic() - started
        self.assertFalse(ok)
        self.assertLess(elapsed, 10, 'restart watchdog did not bound the restart')
        self.assertGreaterEqual(kill.call_count, 1)
        task.log_warning.assert_called()

    def test_returns_false_when_restart_reports_failure(self):
        task = Mock()
        with patch.object(cloud_browser, 'restart_browser', return_value=False):
            self.assertFalse(cloud_recovery.restart_browser_bounded(task, time_out=5))


class LoopRevivalTest(unittest.TestCase):

    def test_reused_capture_rebuilds_loop_after_close(self):
        """close() 只 stop 不销毁实例; 复用同一实例重启时必须把 loop 线程重建起来。"""
        loop, thread = start_loop()
        capture = make_capture(loop, thread)
        capture.run_in_loop = drop
        with patch.object(browser_mod, 'kill_profile_browsers', return_value=0):
            capture.close()
        self.assertFalse(capture.loop.is_running())

        capture.run_in_loop = lambda coro, timeout=None: (coro.close(), 'done')[1]
        capture._ensure_loop()
        try:
            self.assertTrue(capture.loop.is_running())
            self.assertTrue(capture.loop_thread.is_alive())
        finally:
            capture.loop.call_soon_threadsafe(capture.loop.stop)
            capture.loop_thread.join(timeout=2)


class WaitCloudReadyClampTest(unittest.TestCase):

    def test_timeout_is_clamped(self):
        task = Mock()
        task.tr = str
        seen = {}

        def ensure_main(**kwargs):
            seen.update(kwargs)

        task.ensure_main = ensure_main
        cloud_recovery.wait_cloud_ready(task, time_out=6000)
        self.assertLessEqual(seen['time_out'], cloud_recovery.CLOUD_READY_TIMEOUT)
        self.assertFalse(seen['esc'])
        self.assertFalse(task.logged_in)


if __name__ == '__main__':
    unittest.main()
