"""云·鸣潮安卓UA 自动启动浏览器 + 内置触摸桥 单元测试。"""

import io
import json
import os
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
os.chdir(WORK)
sys.path.insert(0, WORK)

from ok.device.DeviceManager import DeviceManager  # noqa: E402
from src import cloud_phone_browser as cpb  # noqa: E402


class FakeProc:
    def __init__(self, returncode=None, exit_on_wait=True):
        self.returncode = returncode if returncode is not None else None
        self.pid = 4242
        self._running = returncode is None
        self._exit_on_wait = exit_on_wait
        self.terminated = False

    def poll(self):
        return None if self._running else self.returncode

    def wait(self, timeout=None):
        if self._running and self._exit_on_wait:
            self._running = False
            self.returncode = 0
        return self.returncode or 0

    def terminate(self):
        self.terminated = True
        self._running = False
        self.returncode = -1

    def kill(self):
        self.terminated = True
        self._running = False
        self.returncode = -9


class CloudPhoneBrowserManagerTest(unittest.TestCase):

    def setUp(self):
        self._saved = (cpb._process, cpb._port, cpb._profile, cpb._log_path, cpb._last_spawn)
        cpb._process = None
        cpb._port = None
        cpb._profile = None
        cpb._log_path = None
        cpb._last_spawn = 0.0

    def tearDown(self):
        cpb._process, cpb._port, cpb._profile, cpb._log_path, cpb._last_spawn = self._saved

    def test_reuses_existing_phone_window_without_spawning(self):
        with patch.object(cpb, '_find_cloud_window', return_value=(123, 1200, 636)), \
                patch.object(cpb, '_spawn_worker') as spawn:
            self.assertTrue(cpb.ensure_started(wait_seconds=0))
        spawn.assert_not_called()

    def test_wrong_size_window_is_killed_and_phone_browser_spawned(self):
        proc = FakeProc()
        with patch.object(cpb, '_find_cloud_window', side_effect=[(9, 1600, 987), (0, 0, 0)]), \
                patch.object(cpb, '_kill_profile_browsers') as kill, \
                patch.object(cpb, '_spawn_worker', return_value=(proc, 'log')) as spawn, \
                patch.object(cpb, '_wait_for_window_or_exit', return_value=(True, 55)):
            ok = cpb.ensure_started(port=9688, profile='tmp/profile', url='https://example/cloud', wait_seconds=1)
        self.assertTrue(ok)
        kill.assert_called_once_with('tmp/profile')
        spawn.assert_called_once_with(9688, os.path.abspath('tmp/profile'), 'https://example/cloud')
        self.assertEqual(cpb.bridge_url(), 'http://127.0.0.1:9688/cmd')

    def test_repeated_ensure_started_does_not_spawn_twice(self):
        proc = FakeProc()
        with patch.object(cpb, '_find_cloud_window', return_value=(0, 0, 0)), \
                patch.object(cpb, '_spawn_worker', return_value=(proc, 'log')) as spawn, \
                patch.object(cpb, '_wait_for_window_or_exit', return_value=(True, 55)):
            self.assertTrue(cpb.ensure_started(port=9611, profile='p', wait_seconds=1))
            self.assertTrue(cpb.ensure_started(port=9611, profile='p', wait_seconds=1))
        self.assertEqual(spawn.call_count, 1)

    def test_failed_spawn_returns_false_and_does_not_leave_running_state(self):
        dead = FakeProc(returncode=3, exit_on_wait=False)
        with patch.object(cpb, '_find_cloud_window', return_value=(0, 0, 0)), \
                patch.object(cpb, '_spawn_worker', return_value=(dead, 'log')), \
                patch.object(cpb, '_wait_for_window_or_exit', return_value=(False, 0)):
            self.assertFalse(cpb.ensure_started(port=9611, profile='p', wait_seconds=0))
        self.assertFalse(cpb.is_running())
        self.assertIsNone(cpb.bridge_url())

    def test_stop_sends_shutdown_and_clears_bridge(self):
        proc = FakeProc()
        with patch.object(cpb, '_find_cloud_window', return_value=(0, 0, 0)), \
                patch.object(cpb, '_spawn_worker', return_value=(proc, 'log')), \
                patch.object(cpb, '_wait_for_window_or_exit', return_value=(True, 55)):
            self.assertTrue(cpb.ensure_started(port=9688, profile='p', wait_seconds=1))
        self.assertEqual(cpb.bridge_url(), 'http://127.0.0.1:9688/cmd')
        with patch.object(cpb.urllib.request, 'urlopen', return_value=io.BytesIO(b'{"ok": true}')) as urlopen, \
                patch.object(cpb, '_kill_profile_browsers'):
            self.assertTrue(cpb.stop(wait_seconds=1))
            self.assertFalse(cpb.stop())
        req = urlopen.call_args[0][0]
        self.assertEqual(req.full_url, 'http://127.0.0.1:9688/cmd')
        self.assertEqual(json.loads(req.data.decode('utf-8')), {'op': 'shutdown'})
        self.assertIsNone(cpb.bridge_url())
        self.assertFalse(cpb.ping())

    def test_ping_queries_active_bridge(self):
        proc = FakeProc()
        with patch.object(cpb, '_find_cloud_window', return_value=(0, 0, 0)), \
                patch.object(cpb, '_spawn_worker', return_value=(proc, 'log')), \
                patch.object(cpb, '_wait_for_window_or_exit', return_value=(True, 55)):
            cpb.ensure_started(port=9611, profile='p', wait_seconds=1)
        with patch.object(cpb.urllib.request, 'urlopen', return_value=io.BytesIO(b'{"ok": true}')) as urlopen:
            self.assertTrue(cpb.ping())
        self.assertEqual(urlopen.call_args[0][0], 'http://127.0.0.1:9611/cmd')

    def test_configured_port_from_cloud_game_config(self):
        gc = Mock()
        gc.get_config.return_value = {'触摸桥端口': '9688'}
        self.assertEqual(cpb.configured_port(gc), 9688)
        gc.get_config.return_value = {'触摸桥端口': 'bad'}
        self.assertEqual(cpb.configured_port(gc), 9611)
        self.assertEqual(cpb.configured_port(Mock(get_config=Mock(return_value=None))), 9611)

    def test_cloud_touch_bridge_prefers_builtin_launcher_over_file_config(self):
        from ok.device.interaction_methods import phone_mirror_desktop as pmd
        saved_cache = dict(pmd._CLOUD_TOUCH_BRIDGE)
        pmd._CLOUD_TOUCH_BRIDGE.clear()
        try:
            with patch('src.cloud_phone_browser.bridge_url',
                       return_value='http://127.0.0.1:9611/cmd'), \
                    patch.dict(os.environ, {}, clear=False):
                os.environ.pop('OKWW_CLOUD_BRIDGE_URL', None)
                self.assertEqual(pmd.cloud_touch_bridge(), {'url': 'http://127.0.0.1:9611/cmd'})
            with patch('src.cloud_phone_browser.bridge_url', return_value=None), \
                    patch.dict(os.environ, {'OKWW_CLOUD_BRIDGE_URL': 'http://127.0.0.1:9999/cmd'}):
                self.assertEqual(pmd.cloud_touch_bridge(), {'url': 'http://127.0.0.1:9999/cmd'})
        finally:
            pmd._CLOUD_TOUCH_BRIDGE.clear()
            pmd._CLOUD_TOUCH_BRIDGE.update(saved_cache)


class CloudPhoneDeviceManagerTest(unittest.TestCase):

    def bare_manager(self):
        manager = object.__new__(DeviceManager)
        manager.stream_window_mode = True
        manager.phone_mirror_mode = True
        manager.phone_mirror_cloud = True
        manager.phone_mirror_engine_mode = False
        manager.remote_desktop_mode = False
        manager.capture_method = None
        manager.interaction = None
        manager.hwnd_window = None
        manager.running = True
        manager.exit_event = None
        manager.browser_config = {'url': 'https://mc.kurogames.com/cloud/#/'}
        manager.global_config = Mock()
        manager.windows_capture_config = {
            'title': r'云\s*[·・.]?\s*鸣潮',
            'exe': None,
            'hwnd_class': None,
            'top_hwnd_class': None,
        }
        manager.config = {}
        manager.preferred = {'device': 'windows', 'connected': False, 'imei': 'pc_phone_mirror_cloud',
                             'nick': '云·鸣潮 安卓UA(等待浏览器窗口)', 'real_hwnd': 0}
        manager.get_preferred_device = lambda: manager.preferred
        return manager

    def test_do_start_launches_cloud_phone_browser_before_hwnd(self):
        manager = self.bare_manager()
        capture = SimpleNamespace(connected=Mock(return_value=True), cloud_window=False)
        events = []
        manager.ensure_hwnd = Mock(side_effect=lambda *a, **k: events.append('ensure_hwnd'))
        manager.refresh_desktop_phone_mirror_hwnd = Mock()
        manager.maximize_phone_mirror_window = Mock()
        manager.use_windows_capture = Mock(side_effect=lambda: setattr(manager, 'capture_method', capture))
        manager.is_desktop_phone_mirror = lambda d: False
        manager.check_stream_window_resolution = Mock()
        manager._ensure_cloud_phone_browser_started = Mock(
            side_effect=lambda: events.append('ensure_browser') or True)

        class DummyInteraction:
            def __init__(self, *args, **kwargs):
                self.capture = None

        manager.win_interaction_class = DummyInteraction
        with patch('ok.device.DeviceManager.communicate'):
            DeviceManager.do_start(manager, notify=False)
        manager._ensure_cloud_phone_browser_started.assert_called_once()
        self.assertEqual(events, ['ensure_browser', 'ensure_hwnd'])
        manager.maximize_phone_mirror_window.assert_not_called()
        self.assertTrue(capture.cloud_window)
        self.assertTrue(manager.preferred['connected'])

    def test_disable_stream_window_stops_cloud_phone_browser(self):
        manager = self.bare_manager()
        manager._stream_window_backup = None
        manager._stop_cloud_phone_browser = Mock()
        self.assertTrue(DeviceManager.disable_stream_window(manager))
        manager._stop_cloud_phone_browser.assert_called_once()
        self.assertFalse(manager.phone_mirror_cloud)

    def test_set_stream_window_switching_to_nectarlink_stops_browser(self):
        manager = object.__new__(DeviceManager)
        manager.stream_window_mode = True
        manager.phone_mirror_mode = True
        manager.phone_mirror_cloud = True
        manager.phone_mirror_engine_mode = False
        manager.windows_capture_config = {}
        manager.config = {}
        manager._stream_window_backup = {'capture': {}, 'window_args': ('t', None)}
        manager.hwnd_window = None
        manager.capture_method = None
        manager._stop_cloud_phone_browser = Mock()
        with patch('ok.device.DeviceManager.communicate'):
            manager.set_stream_window('NectarLink', phone=True, cloud=False)
        manager._stop_cloud_phone_browser.assert_called_once()
        self.assertFalse(manager.phone_mirror_cloud)

    def test_start_controller_auto_starts_cloud_phone_without_admin(self):
        from ok.core import start_controller as sc
        manager = self.bare_manager()
        manager.phone_mirror_mode = True
        manager.uses_child_session = lambda: False
        manager.get_exe_path = Mock(side_effect=AssertionError('不应再走游戏 exe 路径'))
        controller = object.__new__(sc.StartController)
        controller.exit_event = Mock(is_set=lambda: False)
        controller.start_timeout = 5
        controller._wait_until_device_ready = Mock(return_value=True)
        controller._ensure_cloud_phone_browser_ready = Mock(return_value=True)
        controller.resize_to_requested_size = Mock()
        fake_og = SimpleNamespace(device_manager=manager, global_config=Mock())
        with patch.object(sc, 'og', fake_og), \
                patch.object(sc, 'is_admin', return_value=False), \
                patch.object(sc, 'communicate') as comm:
            ok = controller.start_device()
        self.assertTrue(ok)
        controller._ensure_cloud_phone_browser_ready.assert_called_once_with(manager.preferred)
        controller._wait_until_device_ready.assert_called_once()
        controller.resize_to_requested_size.assert_called_once()
        comm.starting_emulator.emit.assert_called_with(True, None, 0)


if __name__ == '__main__':
    unittest.main()
