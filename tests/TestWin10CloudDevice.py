# -*- coding: utf-8 -*-
"""Win10 云鸣潮设备列表回归测试。

Bug：DeviceManager.update_browser_device() 用 windows_graphics_available() 当
显示门槛，但云游戏抓屏走 WebRTC（不依赖 WGC），Win10 上 WGC 不可用 →
设备列表里根本没有云游戏选项。修复后只要配置了 browser 就报告设备。
"""
import importlib.util
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
WORK = os.environ.get('OKWW_WORK', r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
os.chdir(WORK)
sys.path.insert(0, str(WORK))


def load_from_repo(relative, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


dm_mod = load_from_repo('ok/device/DeviceManager.py', '_win10_cloud_dm_test')
bc_mod = load_from_repo('ok/device/capture_methods/browser.py', '_win10_cloud_bc_test')


class Win10CloudDeviceTest(unittest.TestCase):
    def _manager(self, browser_config):
        mgr = object.__new__(dm_mod.DeviceManager)
        mgr.browser_config = browser_config
        mgr.device_dict = {}
        mgr.capture_method = None  # 未连接
        return mgr

    def _base_config(self):
        return {
            'url': 'https://mc.kurogames.com/cloud/#/',
            'resolution': (1600, 900),
            'nick': '云游戏(需安装Chrome或Edge)',
        }

    def test_browser_device_shown_without_wgc(self):
        """显式 WebRTC + WGC 不可用(Win10)：云游戏设备仍要进列表。"""
        config = self._base_config()
        config['capture'] = 'webrtc'
        mgr = self._manager(config)
        with patch.object(dm_mod, 'windows_graphics_available', return_value=False):
            mgr.update_browser_device()
        self.assertIn('browser', mgr.device_dict, 'WebRTC 设备在 WGC 不可用系统应出现')
        dev = mgr.device_dict['browser']
        self.assertEqual('browser', dev['device'])
        self.assertEqual('1600x900', dev['resolution'])
        self.assertFalse(dev['connected'])

    def test_omitted_mode_hidden_when_wgc_unavailable(self):
        """省略 capture 模式(默认 WGC) + WGC 不可用：不列出启动时会被拒绝的设备。"""
        mgr = self._manager(self._base_config())
        with patch.object(dm_mod, 'windows_graphics_available', return_value=False):
            mgr.update_browser_device()
        self.assertNotIn('browser', mgr.device_dict, '默认 WGC 路径在 WGC 不可用系统应隐藏')

    def test_explicit_wgc_hidden_when_wgc_unavailable(self):
        """显式 wgc + WGC 不可用：不列出设备。"""
        config = self._base_config()
        config['capture'] = 'wgc'
        mgr = self._manager(config)
        with patch.object(dm_mod, 'windows_graphics_available', return_value=False):
            mgr.update_browser_device()
        self.assertNotIn('browser', mgr.device_dict, '显式 WGC 路径在 WGC 不可用系统应隐藏')

    def test_only_webrtc_selectable_when_wgc_unavailable(self):
        """WGC 不可用的环境里，只有 WebRTC 配置能被列出（另外两种被门禁挡住）。"""
        webrtc = self._manager(self._base_config() | {'capture': 'webrtc'})
        with patch.object(dm_mod, 'windows_graphics_available', return_value=False):
            webrtc.update_browser_device()
            omitted = self._manager(self._base_config())
            omitted.update_browser_device()
            wgc = self._manager(self._base_config() | {'capture': 'wgc'})
            wgc.update_browser_device()
        self.assertIn('browser', webrtc.device_dict)
        self.assertNotIn('browser', omitted.device_dict)
        self.assertNotIn('browser', wgc.device_dict)

    def test_no_browser_config_means_no_device(self):
        """没配置 browser 时不报告设备（避免空列表项）。"""
        mgr = object.__new__(dm_mod.DeviceManager)
        mgr.browser_config = None
        mgr.device_dict = {}
        with patch.object(dm_mod, 'windows_graphics_available', return_value=True):
            mgr.update_browser_device()
        self.assertNotIn('browser', mgr.device_dict)

    def test_nick_no_longer_claims_win11_only(self):
        """设备名不应再写“需要Win11”。"""
        text = (ROOT / 'config.py').read_text(encoding='utf-8')
        self.assertNotIn('需要Win11并安装Chrome或Edge', text)


class StartBrowserGuardTest(unittest.TestCase):
    """WGC 不可用时，WebRTC 设备应走到启动，纯 WGC 配置仍不可用。"""

    def make_capture(self, mode=None):
        cap = object.__new__(bc_mod.BrowserCaptureMethod)
        cap.config = {}
        if mode is not None:
            cap.capture_mode = mode
        cap.page = None
        cap._profile_dir = 'cache/playwright'
        cap.run_in_loop = Mock(side_effect=lambda coro, timeout=None: coro.close())
        return cap

    def test_webrtc_starts_when_wgc_unavailable(self):
        with patch.object(bc_mod, 'windows_graphics_available', return_value=False), \
                patch.object(bc_mod, 'kill_profile_browsers', return_value=0), \
                patch.object(bc_mod.time, 'sleep'):
            self.make_capture('webrtc').start_browser()

    def test_wgc_only_blocked_when_wgc_unavailable(self):
        with patch.object(bc_mod, 'windows_graphics_available', return_value=False):
            with self.assertRaises(bc_mod.CaptureException):
                self.make_capture('wgc').start_browser()

    def test_omitted_mode_blocked_when_wgc_unavailable(self):
        """省略 capture 模式时默认走 WGC，WGC 不可用同样要被守卫挡住。"""
        with patch.object(bc_mod, 'windows_graphics_available', return_value=False):
            with self.assertRaises(bc_mod.CaptureException):
                self.make_capture().start_browser()

    def test_wgc_starts_when_wgc_available(self):
        with patch.object(bc_mod, 'windows_graphics_available', return_value=True), \
                patch.object(bc_mod, 'kill_profile_browsers', return_value=0), \
                patch.object(bc_mod.time, 'sleep'):
            self.make_capture('wgc').start_browser()


if __name__ == '__main__':
    unittest.main()
