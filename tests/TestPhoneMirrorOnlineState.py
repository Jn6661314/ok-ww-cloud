"""桌面投屏在线状态回归测试。

用户反馈: NectarLink 窗口明明在线, 设备状态却显示"已断开", 必须在下拉里
切换一次设备才显示在线。根因是 do_start() 用 capture_method.connected() 的
瞬时值覆盖设备表, 而这时 HwndWindow 还没同步定位到新窗口 / WGC 还没建好
frame_pool。这里覆盖:

1. 桌面投屏设备能被识别, 内置引擎/普通远控不受影响;
2. 按当前窗口同步在线状态和窗口尺寸;
3. do_start 在绑定抓屏前先同步窗口, 且窗口在线时不会被瞬时抓屏状态打回断开;
4. UI 刷新会调用同步入口。
"""

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
os.chdir(WORK)
sys.path.insert(0, WORK)

from ok.device.DeviceManager import DeviceManager  # noqa: E402


REPO = Path(__file__).resolve().parents[1]


def bare_manager():
    manager = object.__new__(DeviceManager)
    manager.stream_window_mode = True
    manager.phone_mirror_mode = True
    manager.phone_mirror_engine_mode = False
    manager.hwnd_window = None
    manager.config = {'preferred': 'pc_phone_mirror_desktop'}
    manager.windows_capture_config = {
        'exe': None,
        'title': r'\S.*\s+·\s+NectarLink$',
        'hwnd_class': None,
        'top_hwnd_class': None,
    }
    device = {
        'imei': 'pc_phone_mirror_desktop',
        'device': 'windows',
        'nick': 'V2408A · NectarLink',
        'phone_mirror': True,
        'desktop_exe': True,
        'connected': False,
        'real_hwnd': 0,
    }
    manager.device_dict = {device['imei']: device}
    manager.get_preferred_device = lambda: device
    return manager


class DesktopPhoneMirrorStateTest(unittest.TestCase):

    def test_desktop_mirror_detection(self):
        manager = bare_manager()
        self.assertTrue(manager.is_desktop_phone_mirror())
        manager.phone_mirror_engine_mode = True
        self.assertFalse(manager.is_desktop_phone_mirror())
        manager.phone_mirror_engine_mode = False
        manager.phone_mirror_mode = False
        self.assertFalse(manager.is_desktop_phone_mirror())

    def test_window_sync_ignores_stale_browser_capture(self):
        manager = bare_manager()
        manager.get_preferred_device().update({
            'real_hwnd': 22352256,
            'exe': None,
        })
        manager.config['selected_exe'] = 'Client-Win64-Shipping.exe'
        manager.config['selected_hwnd'] = 3280908
        old_capture = Mock()
        manager.capture_method = old_capture
        seen = []

        def update():
            # HwndWindow 看到 BrowserCaptureMethod 会跳过定位; 同步时必须先摘掉
            seen.append(manager.capture_method)

        manager.hwnd_window = SimpleNamespace(exists=True, do_update_window_size=update)
        self.assertTrue(manager.refresh_desktop_phone_mirror_hwnd())
        self.assertEqual(seen, [None])
        self.assertIs(manager.capture_method, old_capture,
                      '同步完要还回旧抓屏对象, 由 use_windows_capture() 统一替换')
        self.assertIsNone(manager.config['selected_exe'],
                          '不能用残留的鸣潮 exe 去过滤 NectarLink 窗口')
        self.assertEqual(manager.config['selected_hwnd'], 22352256)

    def test_sync_online_from_live_window(self):
        manager = bare_manager()
        device = manager.get_preferred_device()
        found = ('V2408A · NectarLink', 22352256,
                 r'C:\Program Files\Nectarlink\nectarlink-desktop.exe',
                 0, 0, 1706, 996, [])
        with patch('ok.util.window.find_hwnd', return_value=found) as finder:
            online = manager.sync_desktop_phone_mirror_state(device)
        self.assertTrue(online)
        self.assertTrue(device['connected'])
        self.assertEqual(device['real_hwnd'], 22352256)
        self.assertEqual(device['resolution'], '1706x996')
        self.assertEqual(device['full_path'], found[2])
        # 投屏窗口不能被 devices.json 里保存的旧句柄锁死
        self.assertEqual(finder.call_args.kwargs['selected_hwnd'], 0)

    def test_sync_offline_when_window_closed(self):
        manager = bare_manager()
        device = manager.get_preferred_device()
        device['connected'] = True
        with patch('ok.util.window.find_hwnd', return_value=(None, 0, None, 0, 0, 0, 0, [])):
            self.assertFalse(manager.sync_desktop_phone_mirror_state(device))
        self.assertFalse(device['connected'])
        self.assertEqual(device['real_hwnd'], 0)

    def test_do_start_syncs_window_before_capture_and_keeps_online(self):
        manager = bare_manager()
        device = manager.get_preferred_device()
        manager.hwnd_window = SimpleNamespace(exists=True)
        manager.capture_method = Mock()
        manager.capture_method.connected.return_value = False
        manager.interaction = None
        manager.win_interaction_class = object
        calls = []

        def ensure(*args, **kwargs):
            calls.append('ensure')

        def sync_window():
            calls.append('sync')
            return True

        def maximize():
            calls.append('maximize')

        def use_capture():
            calls.append('capture')

        manager.ensure_hwnd = ensure
        manager.refresh_desktop_phone_mirror_hwnd = sync_window
        manager.maximize_phone_mirror_window = maximize
        manager.use_windows_capture = use_capture
        manager.check_stream_window_resolution = Mock()

        manager.do_start(notify=False)

        self.assertLess(calls.index('sync'), calls.index('capture'),
                        '必须先定位到投屏窗口, 再绑定抓屏通道')
        self.assertTrue(device['connected'],
                        '窗口在线时不能被 WGC frame_pool 的瞬时状态写成断开')

    def test_ui_refresh_syncs_state_before_reading_connected(self):
        source = (REPO / 'ok' / 'ui' / 'qt' / 'shell' / 'connection.py').read_text(encoding='utf-8')
        call = source.index('device_manager.sync_desktop_phone_mirror_state(device)')
        read = source.index("connected = bool(device.get('connected'))")
        self.assertLess(call, read, '面板显示状态前应按当前窗口纠正 connected')


if __name__ == '__main__':
    unittest.main()
