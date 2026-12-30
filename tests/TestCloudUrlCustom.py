# -*- coding: utf-8 -*-
"""PC 端云鸣潮打开地址自定义回归测试。"""
import importlib.util
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
WORK = os.environ.get('OKWW_WORK', r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
os.chdir(WORK)
sys.path.insert(0, str(WORK))


def load_from_repo(relative, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cu = load_from_repo('src/cloud_url.py', '_cloud_url_custom_cu_test')
ce = load_from_repo('ok/ui/qt/tasks/config_editors.py', '_cloud_url_custom_ce_test')
import src
src.cloud_url = cu
sys.modules['src.cloud_url'] = cu
sys.modules['ok.ui.qt.tasks.config_editors'] = ce


class NormalizeCloudUrlTest(unittest.TestCase):
    def test_valid_urls(self):
        for url in (
            'https://mc.kurogames.com/cloud/#/',
            'https://mc.kurogames.com/cloud/#/play?server=cn',
            'http://127.0.0.1:8080/cloud/#/',
            'https://cloud.example.com:8443/game',
        ):
            self.assertEqual(cu.normalize_cloud_url('  ' + url + '  '), url)

    def test_invalid_urls(self):
        for value in (None, '', '   ', 'javascript:alert(1)', 'mc.kurogames.com',
                      'ftp://mc.kurogames.com/cloud/', 'https://', 'https://bad host/x',
                      'https://a.com/x\nwindow.open', 123):
            self.assertEqual(cu.normalize_cloud_url(value), '')


class ResolveCloudUrlTest(unittest.TestCase):
    def test_default_when_empty(self):
        self.assertEqual(cu.resolve_cloud_url({}, {}), cu.DEFAULT_CLOUD_URL)
        self.assertEqual(
            cu.resolve_cloud_url({'url': 'https://mc.kurogames.com/cloud/#/'}, {}),
            'https://mc.kurogames.com/cloud/#/')

    def test_custom_overrides_browser_config(self):
        custom = 'https://custom.example.com/cloud/#/'
        cfg = {'云鸣潮打开地址': custom}
        self.assertEqual(
            cu.resolve_cloud_url({'url': 'https://mc.kurogames.com/cloud/#/'}, cfg), custom)

    def test_invalid_custom_falls_back(self):
        cfg = {'云鸣潮打开地址': 'not-a-url'}
        self.assertEqual(
            cu.resolve_cloud_url({'url': 'https://mc.kurogames.com/cloud/#/'}, cfg),
            'https://mc.kurogames.com/cloud/#/')

    def test_custom_cloud_url_from_runtime(self):
        executor = MagicMock()
        executor.global_config.get_config.return_value = {'云鸣潮打开地址': 'https://a.test/#/'}
        with patch('ok.og', create=True) as og:
            og.executor = executor
            self.assertEqual(cu.custom_cloud_url(), 'https://a.test/#/')


class ApplyCloudUrlHotTest(unittest.TestCase):
    def test_updates_active_browser_capture_without_navigation(self):
        from ok.device.capture_methods.browser import BrowserCaptureMethod
        capture = MagicMock(spec=BrowserCaptureMethod)
        capture.config = {'url': cu.DEFAULT_CLOUD_URL}
        capture.page = MagicMock()
        manager = MagicMock()
        manager.capture_method = capture
        manager.browser_config = {'url': cu.DEFAULT_CLOUD_URL}
        with patch('ok.og', create=True) as og:
            og.device_manager = manager
            changed = cu.apply_cloud_url_hot({'云鸣潮打开地址': 'https://b.test/#/'}, '云鸣潮打开地址')
        self.assertTrue(changed)
        self.assertEqual(capture.config['url'], 'https://b.test/#/')
        capture.page.goto.assert_not_called()

    def test_ignores_other_keys_and_task_config(self):
        self.assertFalse(cu.apply_cloud_url_hot({'云鸣潮打开地址': 'https://b.test/#/'}, '隐藏系统鼠标光标'))
        self.assertFalse(cu.apply_cloud_url_hot({'Enable': True}, '云鸣潮打开地址'))
        self.assertFalse(cu.apply_cloud_url_hot(None, '云鸣潮打开地址'))

    def test_notify_global_config_changed_dispatches(self):
        cfg = {'云鸣潮打开地址': 'https://c.test/#/'}
        with patch.object(cu, 'apply_cloud_url_hot', return_value=True) as hot:
            self.assertTrue(ce.notify_global_config_changed(cfg, '云鸣潮打开地址'))
            hot.assert_called_once_with(cfg, '云鸣潮打开地址')


class CloudUrlConfigTest(unittest.TestCase):
    def test_config_option_declares_custom_url(self):
        config = load_from_repo('config.py', '_cloud_url_custom_config_test')
        option = config.cloud_config_option
        self.assertEqual(option.default_config.get('云鸣潮打开地址'), '')
        self.assertEqual(option.config_type.get('云鸣潮打开地址', {}).get('type'), 'line_edit')
        self.assertIn('云鸣潮打开地址', option.config_description)

    def test_settings_editor_renders_custom_url(self):
        from PySide6.QtWidgets import QApplication
        from ok.util.config import Config
        config = load_from_repo('config.py', '_cloud_url_custom_config_ui_test')
        option = config.cloud_config_option
        app = QApplication.instance() or QApplication([])
        cfg = Config('云游戏', dict(option.default_config))
        editor = ce.config_editor(
            option.config_type, option.config_description,
            cfg, '云鸣潮打开地址', None, None)
        self.assertEqual(type(editor).__name__, 'LineEditEditor')
        self.assertEqual(editor.line_edit.text(), '')

    def test_device_manager_pc_config_only(self):
        dm_mod = load_from_repo('ok/device/DeviceManager.py', '_cloud_url_custom_dm_test')
        dm = dm_mod.DeviceManager.__new__(dm_mod.DeviceManager)
        dm.browser_config = {'url': cu.DEFAULT_CLOUD_URL}
        dm.global_config = None
        with patch.object(cu, 'resolve_cloud_url', return_value='https://pc.test/#/') as resolve:
            pc_cfg = dm._pc_browser_config()
        self.assertEqual(pc_cfg['url'], 'https://pc.test/#/')
        # 安卓 UA 端读取的 browser_config 原值不应被改写
        self.assertEqual(dm.browser_config['url'], cu.DEFAULT_CLOUD_URL)
        self.assertEqual(resolve.call_count, 1)


if __name__ == '__main__':
    unittest.main()
