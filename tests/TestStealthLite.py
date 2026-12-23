# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


import json
import logging
import os
import tempfile
import unittest
from unittest.mock import patch

from src import stealth_lite as sl


def write_cfg(directory, obj):
    folder = os.path.join(directory, 'ok-ww-custom')
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, 'stealth_lite.json')
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(obj if isinstance(obj, str) else json.dumps(obj))
    return path


class SanitizeTextTest(unittest.TestCase):

    def test_product_names_replaced(self):
        text = 'ok-ww v3.8.21 launched ok-wuthering-waves for 鸣潮'
        out = sl.sanitize_text(text)
        self.assertNotIn('ok-ww', out)
        self.assertNotIn('ok-wuthering-waves', out)
        self.assertNotIn('鸣潮', out)
        self.assertIn('<app>', out)
        self.assertIn('<game>', out)

    def test_home_path_replaced(self):
        home = sl._user_home()
        if not home:
            self.skipTest('no home dir')
        out = sl.sanitize_text(f'config at {home}\\configs\\a.json')
        self.assertNotIn(home, out)
        self.assertIn('<home>', out)

    def test_non_string_passthrough(self):
        self.assertEqual(sl.sanitize_text(123), 123)
        self.assertIsNone(sl.sanitize_text(None))


class AnalyticsTest(unittest.TestCase):

    def test_disable_analytics(self):
        config = {'analytics': {'report_url': 'https://example.com'}, 'other': 1}
        self.assertTrue(sl.disable_analytics(config))
        self.assertIsNone(config['analytics'])
        self.assertEqual(config['other'], 1)

    def test_disable_analytics_noop_when_empty(self):
        self.assertFalse(sl.disable_analytics({}))
        self.assertFalse(sl.disable_analytics(None))
        self.assertFalse(sl.disable_analytics({'analytics': None}))


class LogHookTest(unittest.TestCase):
    """日志脱敏 patch 的幂等/回滚（隔离 artifacts 的其他子步骤）。"""

    def setUp(self):
        sl.uninstall()

    def tearDown(self):
        sl.uninstall()

    def test_disabled_install_does_nothing(self):
        original = logging.LogRecord.getMessage
        result = sl.install(enabled=False)
        self.assertFalse(result)
        self.assertFalse(sl.is_enabled())
        self.assertIs(logging.LogRecord.getMessage, original)

    def test_enabled_install_sanitizes_log_records(self):
        original = logging.LogRecord.getMessage
        with patch.object(sl, '_artifacts_disable_analytics', return_value='ok'), \
             patch.object(sl, '_artifacts_disable_openvino', return_value='ok'), \
             patch.object(sl, '_artifacts_disable_update', return_value='ok'), \
             patch.object(sl, '_artifacts_disable_shortcuts', return_value='ok'):
            self.assertTrue(sl.install(enabled=True, layers={'artifacts': True}))
        self.assertIsNot(logging.LogRecord.getMessage, original)
        record = logging.LogRecord('t', logging.INFO, 'f', 1, 'running ok-ww v3.8', (), None)
        self.assertNotIn('ok-ww', record.getMessage())
        self.assertIn('<app>', record.getMessage())

    def test_install_idempotent(self):
        with patch.object(sl, '_artifacts_disable_analytics', return_value='ok'), \
             patch.object(sl, '_artifacts_disable_openvino', return_value='ok'), \
             patch.object(sl, '_artifacts_disable_update', return_value='ok'), \
             patch.object(sl, '_artifacts_disable_shortcuts', return_value='ok'):
            sl.install(enabled=True, layers={'artifacts': True})
            first = logging.LogRecord.getMessage
            sl.install(enabled=True, layers={'artifacts': True})
        self.assertIs(logging.LogRecord.getMessage, first)

    def test_analytics_nulled_by_artifacts_layer(self):
        config = {'analytics': {'report_url': 'x'}}
        with patch.object(sl, '_artifacts_disable_openvino', return_value='ok'), \
             patch.object(sl, '_artifacts_disable_update', return_value='ok'), \
             patch.object(sl, '_artifacts_disable_shortcuts', return_value='ok'):
            # _artifacts_disable_analytics 不 mock: 验证它真的把 analytics 置空
            sl.install(config=config, enabled=True, layers={'artifacts': True})
        self.assertIsNone(config['analytics'])

    def test_uninstall_restores(self):
        original = logging.LogRecord.getMessage
        with patch.object(sl, '_artifacts_disable_analytics', return_value='ok'), \
             patch.object(sl, '_artifacts_disable_openvino', return_value='ok'), \
             patch.object(sl, '_artifacts_disable_update', return_value='ok'), \
             patch.object(sl, '_artifacts_disable_shortcuts', return_value='ok'):
            sl.install(enabled=True, layers={'artifacts': True})
        sl.uninstall()
        self.assertIs(logging.LogRecord.getMessage, original)
        self.assertFalse(sl.is_enabled())


class LoadConfigTest(unittest.TestCase):
    """默认全关 + 四层开关 + 旧格式兼容。"""

    def _load(self, directory):
        with patch.dict(os.environ, {'APPDATA': directory}):
            return sl.load_config()

    def test_missing_file_is_default(self):
        """没有配置文件时: 总开关默认开(基础防封默认开启), 四个实验性分层默认全关。"""
        with tempfile.TemporaryDirectory() as d:
            cfg = self._load(d)
            self.assertTrue(cfg['enable'])
            self.assertTrue(cfg['only_pc_exe'])
            self.assertFalse(cfg['shadow_runtime'])
            self.assertFalse(cfg['process_hook'])
            self.assertFalse(cfg['artifacts'])
            self.assertFalse(cfg['scrub_shell_history'])

    def test_all_layers_explicit(self):
        with tempfile.TemporaryDirectory() as d:
            write_cfg(d, {'enable': True, 'shadow_runtime': True,
                          'process_hook': True, 'artifacts': True})
            cfg = self._load(d)
            self.assertTrue(cfg['shadow_runtime'])
            self.assertTrue(cfg['process_hook'])
            self.assertTrue(cfg['artifacts'])
            self.assertFalse(cfg['_legacy'])

    def test_legacy_config_enables_old_behavior_only(self):
        with tempfile.TemporaryDirectory() as d:
            write_cfg(d, {'enable': True})
            cfg = self._load(d)
            self.assertTrue(cfg['artifacts'])
            self.assertTrue(cfg['process_hook'])
            self.assertFalse(cfg['shadow_runtime'], '旧格式绝不自动开影子运行时')
            self.assertTrue(cfg['_legacy'])

    def test_new_format_can_disable_everything(self):
        with tempfile.TemporaryDirectory() as d:
            write_cfg(d, {'enable': True, 'shadow_runtime': False,
                          'process_hook': False, 'artifacts': False})
            cfg = self._load(d)
            self.assertFalse(cfg['shadow_runtime'])
            self.assertFalse(cfg['process_hook'])
            self.assertFalse(cfg['artifacts'])
            self.assertFalse(cfg['_legacy'])

    def test_only_pc_exe_false(self):
        with tempfile.TemporaryDirectory() as d:
            write_cfg(d, {'enable': True, 'only_pc_exe': False, 'artifacts': True})
            cfg = self._load(d)
            self.assertTrue(cfg['enable'])
            self.assertFalse(cfg['only_pc_exe'])

    def test_scrub_shell_history_flag(self):
        with tempfile.TemporaryDirectory() as d:
            write_cfg(d, {'enable': True, 'artifacts': True,
                          'scrub_shell_history': True})
            self.assertTrue(self._load(d)['scrub_shell_history'])

    def test_bad_json_is_default(self):
        """配置损坏时按默认处理: 总开关开, 分层全关。"""
        with tempfile.TemporaryDirectory() as d:
            write_cfg(d, 'not json {')
            self.assertTrue(self._load(d)['enable'])

    def test_enable_false(self):
        with tempfile.TemporaryDirectory() as d:
            write_cfg(d, {'enable': False})
            self.assertFalse(self._load(d)['enable'])


class LayerDispatchTest(unittest.TestCase):
    """四层按开关分发，关闭的层绝不调用其安装函数。"""

    def setUp(self):
        sl.uninstall()

    def tearDown(self):
        sl.uninstall()

    def _install(self, **layers):
        with patch.object(sl, '_install_artifacts', return_value=['a']) as art, \
             patch.object(sl, '_install_process_hook', return_value=['p']) as hook, \
             patch.object(sl, '_install_shadow_runtime', return_value=['s']) as shadow, \
             patch.object(sl, '_install_jitter_classes', return_value=['j']):
            result = sl.install(enabled=True, layers=layers)
        return result, art, hook, shadow

    def test_no_layer_returns_false(self):
        result, art, hook, shadow = self._install(shadow_runtime=False,
                                                  process_hook=False, artifacts=False)
        self.assertFalse(result)
        art.assert_not_called()
        hook.assert_not_called()
        shadow.assert_not_called()

    def test_only_shadow_runtime(self):
        result, art, hook, shadow = self._install(shadow_runtime=True,
                                                  process_hook=False, artifacts=False)
        self.assertTrue(result)
        shadow.assert_called_once()
        art.assert_not_called()
        hook.assert_not_called()

    def test_only_process_hook(self):
        result, art, hook, shadow = self._install(shadow_runtime=False,
                                                  process_hook=True, artifacts=False)
        self.assertTrue(result)
        hook.assert_called_once()
        art.assert_not_called()
        shadow.assert_not_called()

    def test_only_artifacts(self):
        result, art, hook, shadow = self._install(shadow_runtime=False,
                                                  process_hook=False, artifacts=True)
        self.assertTrue(result)
        art.assert_called_once()
        hook.assert_not_called()
        shadow.assert_not_called()

    def test_scrub_shell_flag_forwarded(self):
        with patch.object(sl, '_install_artifacts', return_value=['a']) as art, \
             patch.object(sl, '_install_process_hook'), \
             patch.object(sl, '_install_shadow_runtime'), \
             patch.object(sl, '_install_jitter_classes'):
            with tempfile.TemporaryDirectory() as d:
                write_cfg(d, {'enable': True, 'artifacts': True,
                              'scrub_shell_history': True})
                with patch.dict(os.environ, {'APPDATA': d}):
                    sl.install(enabled=True)
        art.assert_called_once()
        self.assertTrue(art.call_args.kwargs.get('scrub_shell'))

    def test_status_reports_layers(self):
        self._install(shadow_runtime=True, process_hook=True, artifacts=True)
        report = sl.status()
        self.assertIn('shadow_runtime', report['layers'])
        self.assertIn('process_hook', report['layers'])
        self.assertIn('artifacts', report['layers'])
        self.assertTrue(report['enabled'])


class LocalPcExeTest(unittest.TestCase):

    @staticmethod
    def make_dm(preferred='pc', **flags):
        from types import SimpleNamespace
        dm = SimpleNamespace(
            get_preferred_device=lambda: preferred,
            stream_window_mode=False,
            phone_mirror_mode=False,
            phone_mirror_engine_mode=False,
            in_child_session=False,
        )
        for key, value in flags.items():
            setattr(dm, key, value)
        return dm

    def test_no_manager_is_false(self):
        self.assertFalse(sl.is_local_pc_exe(None))

    def test_local_pc_windows_is_true(self):
        dm = self.make_dm({'device': 'windows', 'imei': ''})
        self.assertTrue(sl.is_local_pc_exe(dm))

    def test_cloud_browser_is_false(self):
        dm = self.make_dm({'device': 'browser', 'imei': 'browser'})
        self.assertFalse(sl.is_local_pc_exe(dm))

    def test_phone_mirror_device_is_false(self):
        dm = self.make_dm({'device': 'windows', 'phone_mirror': True})
        self.assertFalse(sl.is_local_pc_exe(dm))

    def test_stream_window_mode_is_false(self):
        dm = self.make_dm({'device': 'windows'}, stream_window_mode=True)
        self.assertFalse(sl.is_local_pc_exe(dm))

    def test_phone_mirror_engine_mode_is_false(self):
        dm = self.make_dm({'device': 'windows'}, phone_mirror_engine_mode=True)
        self.assertFalse(sl.is_local_pc_exe(dm))

    def test_child_session_is_false(self):
        dm = self.make_dm({'device': 'windows'}, in_child_session=True)
        self.assertFalse(sl.is_local_pc_exe(dm))

    def test_no_device_ready_is_false(self):
        self.assertFalse(sl.is_local_pc_exe(self.make_dm(None)))

    def test_should_enable_respects_only_pc_exe(self):
        with tempfile.TemporaryDirectory() as d:
            write_cfg(d, {'enable': True})
            with patch.dict(os.environ, {'APPDATA': d}):
                cloud = self.make_dm({'device': 'browser'})
                self.assertFalse(sl.should_enable(cloud))
                pc = self.make_dm({'device': 'windows'})
                self.assertTrue(sl.should_enable(pc))

    def test_should_enable_forced_all_devices(self):
        with tempfile.TemporaryDirectory() as d:
            write_cfg(d, {'enable': True, 'only_pc_exe': False, 'artifacts': True})
            with patch.dict(os.environ, {'APPDATA': d}):
                cloud = self.make_dm({'device': 'browser'})
                self.assertTrue(sl.should_enable(cloud))


class QueryProcessNameTest(unittest.TestCase):

    def test_no_pid_returns_empty(self):
        self.assertEqual(sl.query_process_name(0), '')


class NativeTest(unittest.TestCase):
    """底层原语只读探测：非 Windows 也不应抛异常。"""

    def test_capabilities_shape(self):
        from src import stealth_lite_native as native
        caps = native.capabilities()
        self.assertIn('windows', caps)
        self.assertIn('x64', caps)
        self.assertIsInstance(caps['windows'], bool)

    def test_string_reads_are_safe(self):
        from src import stealth_lite_native as native
        self.assertIsInstance(native.command_line(), str)
        self.assertIsInstance(native.current_directory(), str)


if __name__ == '__main__':
    unittest.main()
