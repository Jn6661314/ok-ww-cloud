"""云·鸣潮安卓UA（浏览器云游戏）不能落回 NectarLink 手机投屏窗口。"""

import os
import re
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
os.chdir(WORK)
sys.path.insert(0, WORK)

from ok.device.DeviceManager import DeviceManager  # noqa: E402
from src import globals as app_globals  # noqa: E402


def bare_manager(cloud=True):
    manager = object.__new__(DeviceManager)
    manager.stream_window_mode = True
    manager.phone_mirror_mode = True
    manager.phone_mirror_cloud = cloud
    manager.phone_mirror_engine_mode = False
    manager.device_dict = {}
    manager.hwnd_window = None
    manager.config = {'pc_full_path': r'C:\Users\Jn\AppData\Local\Google\Chrome\Application\chrome.exe'}
    manager.windows_capture_config = {
        'exe': None,
        'title': re.compile(r'云\s*[·・.]?\s*鸣潮|Cloud\s*[·・.]?\s*Wuthering', re.I),
        'hwnd_class': None,
        'top_hwnd_class': None,
    }
    return manager


class CloudDeviceIdentityTest(unittest.TestCase):

    def test_missing_cloud_window_uses_cloud_placeholder_not_nectarlink(self):
        manager = bare_manager(cloud=True)
        with patch('ok.device.DeviceManager.find_hwnd',
                   return_value=(None, 0, None, 0, 0, 0, 0, [])):
            manager.update_pc_device()
        self.assertIn('pc_phone_mirror_cloud', manager.device_dict)
        device = manager.device_dict['pc_phone_mirror_cloud']
        self.assertIn('云·鸣潮', device['nick'])
        self.assertNotIn('NectarLink', device['nick'])
        self.assertFalse(device.get('desktop_exe'))
        self.assertTrue(device.get('phone_mirror'))
        self.assertFalse(device['connected'])

    def test_nectarlink_fallback_still_kept_for_desktop_mode(self):
        manager = bare_manager(cloud=False)
        with patch('ok.device.DeviceManager.find_hwnd',
                   return_value=(None, 0, None, 0, 0, 0, 0, [])):
            manager.update_pc_device()
        self.assertIn('pc_phone_mirror_desktop', manager.device_dict)
        self.assertIn('NectarLink', manager.device_dict['pc_phone_mirror_desktop']['nick'])

    def test_found_cloud_browser_is_not_desktop_phone_mirror(self):
        manager = bare_manager(cloud=True)
        found = ('云·鸣潮 - Wuthering Waves - Google Chrome', 1384786,
                 r'C:\Users\Jn\AppData\Local\Google\Chrome\Application\chrome.exe',
                 0, 0, 1600, 987, [])
        with patch('ok.device.DeviceManager.find_hwnd', return_value=found):
            manager.update_pc_device()
        device = manager.device_dict['pc_phone_mirror_cloud']
        self.assertEqual(device['imei'], 'pc_phone_mirror_cloud')
        self.assertEqual(device['nick'], '云·鸣潮 - Wuthering Waves - Google Chrome')
        self.assertFalse(device.get('desktop_exe'))
        self.assertTrue(device.get('phone_mirror'))
        self.assertFalse(manager.is_desktop_phone_mirror(device))


class CloudPreferredDeviceTest(unittest.TestCase):

    def test_cloud_mode_switches_stale_nectarlink_preferred_to_cloud(self):
        manager = bare_manager(cloud=True)
        manager.phone_mirror_mode = True
        manager._cloud_device_selected = False
        manager.config['preferred'] = 'pc_phone_mirror_desktop'
        manager.device_dict = {
            'pc_phone_mirror_desktop': {'imei': 'pc_phone_mirror_desktop', 'device': 'windows',
                                        'phone_mirror': True, 'desktop_exe': True},
            'pc_phone_mirror_cloud': {'imei': 'pc_phone_mirror_cloud', 'device': 'windows',
                                      'phone_mirror': True},
        }
        manager.get_preferred_device = lambda: manager.device_dict.get(manager.config.get('preferred'))
        manager._ensure_preferred_phone_mirror()
        self.assertEqual(manager.config['preferred'], 'pc_phone_mirror_cloud')

    def test_cloud_mode_prefers_cloud_device_when_missing_preferred(self):
        manager = bare_manager(cloud=True)
        manager.phone_mirror_mode = True
        manager._cloud_device_selected = False
        manager.config['preferred'] = 'missing'
        manager.device_dict = {
            'pc_phone_mirror_desktop': {'imei': 'pc_phone_mirror_desktop', 'device': 'windows',
                                        'phone_mirror': True, 'desktop_exe': True},
            'pc_phone_mirror_cloud': {'imei': 'pc_phone_mirror_cloud', 'device': 'windows',
                                      'phone_mirror': True},
        }
        manager.get_preferred_device = lambda: manager.device_dict.get(manager.config.get('preferred'))
        manager._ensure_preferred_phone_mirror()
        self.assertEqual(manager.config['preferred'], 'pc_phone_mirror_cloud')

    def test_remote_cloud_preset_overrides_builtin_engine(self):
        task = app_globals.Globals.__new__(app_globals.Globals)
        option = {
            'Enable': True, '模式': '内置引擎',
            '远控串流Enable': True, 'Preset': '云鸣潮 安卓UA',
            'Window Title': '', 'Force Pynput': False,
        }
        global_config = Mock()
        global_config.get_config.return_value = option
        manager = SimpleNamespace(set_phone_mirror_engine=Mock())
        with patch.object(app_globals, 'og', SimpleNamespace(device_manager=manager,
                                                             global_config=global_config)), \
                patch.object(task, '_apply_phone_mirror_engine',
                             side_effect=AssertionError('云鸣潮安卓UA不应启动内置投屏引擎')):
            self.assertFalse(task._apply_phone_mirror())
        manager.set_phone_mirror_engine.assert_called_once_with(None)


if __name__ == '__main__':
    unittest.main()