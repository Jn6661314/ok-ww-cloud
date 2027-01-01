# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


"""减特征设置页签 & 配置读写的回归测试。"""
import inspect
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from src import stealth_lite
from src.gui.StealthLiteTab import SWITCHES, StealthLiteTab


class TestStealthLiteConfigIO(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'APPDATA': self.temp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_save_then_load_roundtrip(self):
        cfg = {
            'enable': True, 'only_pc_exe': False, 'shadow_runtime': True,
            'process_hook': True, 'artifacts': True, 'scrub_shell_history': True,
        }
        path = stealth_lite.save_config(cfg)
        self.assertTrue(os.path.isfile(path))
        self.assertEqual(Path(path).name, 'stealth_lite.json')
        loaded = stealth_lite.load_config()
        for key, value in cfg.items():
            self.assertEqual(loaded[key], value, key)
        self.assertFalse(loaded['_legacy'])

    def test_save_writes_all_keys_and_clears_legacy(self):
        """旧格式文件（只有 enable）写回后必须写全键，避免再次触发兼容分支。"""
        path = Path(stealth_lite.config_path())
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'enable': True}), encoding='utf-8')
        self.assertTrue(stealth_lite.load_config()['_legacy'])

        stealth_lite.save_config({'enable': True})
        raw = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(set(raw), {
            'enable', 'only_pc_exe', 'shadow_runtime',
            'process_hook', 'artifacts', 'scrub_shell_history',
        })
        loaded = stealth_lite.load_config()
        self.assertFalse(loaded['_legacy'])
        self.assertFalse(loaded['shadow_runtime'])

    def test_defaults_enable_on_layers_off(self):
        """默认: 总开关开(基础防封默认开启), 只有 only_pc_exe 开, 四个分层全关。"""
        loaded = stealth_lite.load_config()
        self.assertTrue(loaded['enable'])
        self.assertTrue(loaded['only_pc_exe'])
        for key in ('shadow_runtime', 'process_hook', 'artifacts', 'scrub_shell_history'):
            self.assertFalse(loaded[key])

    def test_atomic_write_leaves_no_temp_file(self):
        stealth_lite.save_config({'enable': True})
        self.assertFalse(os.path.exists(stealth_lite.config_path() + '.tmp'))


class TestStealthLiteTabUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'APPDATA': self.temp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_tab_exposes_all_switches(self):
        tab = StealthLiteTab()
        self.assertEqual(tab.name, '减特征设置')
        self.assertEqual(set(tab.checkboxes), {key for key, _, _ in SWITCHES})

    def test_tab_defaults_match_config(self):
        tab = StealthLiteTab()
        self.assertTrue(tab.checkboxes['enable'].isChecked())
        self.assertTrue(tab.checkboxes['only_pc_exe'].isChecked())
        self.assertFalse(tab.checkboxes['shadow_runtime'].isChecked())

    def test_tab_load_existing_config_into_checkboxes(self):
        stealth_lite.save_config({'enable': True, 'artifacts': True, 'shadow_runtime': True})
        tab = StealthLiteTab()
        self.assertTrue(tab.checkboxes['enable'].isChecked())
        self.assertTrue(tab.checkboxes['artifacts'].isChecked())
        self.assertTrue(tab.checkboxes['shadow_runtime'].isChecked())
        self.assertFalse(tab.checkboxes['process_hook'].isChecked())

    def test_tab_save_writes_checkbox_state(self):
        tab = StealthLiteTab()
        tab.checkboxes['enable'].setChecked(True)
        tab.checkboxes['artifacts'].setChecked(True)
        tab.checkboxes['scrub_shell_history'].setChecked(True)
        with patch('src.gui.StealthLiteTab.show_toast'):
            tab._save()
        loaded = stealth_lite.load_config()
        self.assertTrue(loaded['enable'])
        self.assertTrue(loaded['artifacts'])
        self.assertTrue(loaded['scrub_shell_history'])
        self.assertFalse(loaded['shadow_runtime'])

    def test_tab_reload_discards_unsaved_changes(self):
        """重载丢弃未保存的改动: 改成 False 后重载, 应回到配置里的默认(True)。"""
        tab = StealthLiteTab()
        tab.checkboxes['enable'].setChecked(False)
        tab._reload()
        self.assertEqual(tab.checkboxes['enable'].isChecked(),
                         stealth_lite.load_config()['enable'])

    def test_status_shows_config_path(self):
        tab = StealthLiteTab()
        self.assertIn('stealth_lite.json', tab.status_label.text())
        self.assertIn('未启用', tab.status_label.text())

    def test_tab_has_no_auto_restart_controls(self):
        """去掉整软件自动重启（会卡死）：只保留保存/热切换，进程级改动手动重启。"""
        from src.gui import StealthLiteTab as stealth_tab_module
        tab = StealthLiteTab()
        self.assertFalse(hasattr(tab, 'restart_button'))
        self.assertFalse(hasattr(tab, '_do_restart'))
        self.assertFalse(hasattr(tab, '_restart_now'))
        source = inspect.getsource(stealth_tab_module)
        self.assertNotIn('restart_helper', source)
        self.assertNotIn('request_restart', source)
        self.assertIn('手动', tab.status_label.text())


if __name__ == '__main__':
    unittest.main()
