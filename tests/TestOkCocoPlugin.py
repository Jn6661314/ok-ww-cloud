# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


"""ok_coco_battle 插件结构、启停开关与 coco_src 命名空间测试。"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from ok.core import plugins as ok_plugins
from ok.core.script_packager import validate_plugin_manifest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / 'ok_import' / 'ok_coco_battle'


class OkCocoPluginTest(unittest.TestCase):

    def test_manifest_shape(self):
        manifest = validate_plugin_manifest(json.loads((PLUGIN / 'manifest.json').read_text(encoding='utf-8')))
        self.assertEqual(manifest['file_name'], 'ok_coco_battle')
        self.assertEqual([entry[1] for entry in manifest['tasks']], ['TowerTask', 'MatrixTask', 'WastesTask'])
        self.assertTrue(all(entry[0].startswith('coco_src.') for entry in manifest['tasks']))
        self.assertEqual(manifest['custom_tabs'], [['EndgameTab', 'EndgameTab']])

    def test_mirror_uses_coco_src_imports(self):
        task = PLUGIN / 'src_mirror' / 'src' / 'task' / 'TowerTask.py'
        text = task.read_text(encoding='utf-8')
        self.assertIn('from coco_src.endgame.', text)
        self.assertNotIn('\nfrom src.', text)

    def test_top_level_symbols_fall_back_to_host_src(self):
        base_char = PLUGIN / 'src_mirror' / 'src' / 'char' / 'BaseChar.py'
        text = base_char.read_text(encoding='utf-8')
        self.assertIn('from src import text_white_color', text)
        self.assertNotIn('from coco_src import text_white_color', text)

    def test_plugin_tab_starts_plugin_task_classes(self):
        tab = PLUGIN / 'src_mirror' / 'src' / 'gui' / 'EndgamePlanTab.py'
        text = tab.read_text(encoding='utf-8')
        for name in ('TowerTask', 'MatrixTask', 'WastesTask'):
            self.assertIn(f"coco_src.task.{name}", text)
        self.assertNotIn("'src.task.TowerTask'", text)

    def test_mirror_tower_allows_cloud_but_matrix_and_wastes_do_not(self):
        import ast
        tab = PLUGIN / 'src_mirror' / 'src' / 'gui' / 'EndgamePlanTab.py'
        tree = ast.parse(tab.read_text(encoding='utf-8'))
        cls = next(node for node in tree.body
                   if isinstance(node, ast.ClassDef) and node.name == 'EndgamePlanTab')
        for method_name, expected_cloud in (
            ('start_tower', True),
            ('start_matrix', False),
            ('start_wastes', False),
        ):
            method = next(node for node in cls.body
                          if isinstance(node, ast.FunctionDef) and node.name == method_name)
            call = next(
                node for node in ast.walk(method)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == '_start_run_task'
            )
            kwargs = {kw.arg: kw.value for kw in call.keywords}
            if expected_cloud:
                self.assertEqual(kwargs['allow_cloud'].value, True)
            else:
                self.assertNotIn('allow_cloud', kwargs)

    def test_plugin_switch_defaults_enabled_and_persists(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(ok_plugins, '_plugin_switches_path', lambda: Path(temp) / 'plugin_switches.json'):
                self.assertTrue(ok_plugins.plugin_enabled('ok_coco_battle'))
                ok_plugins.set_plugin_enabled('ok_coco_battle', False)
                self.assertFalse(ok_plugins.plugin_enabled('ok_coco_battle'))
                self.assertEqual(json.loads((Path(temp) / 'plugin_switches.json').read_text()),
                                 {'ok_coco_battle': False})
                ok_plugins.set_plugin_enabled('ok_coco_battle', True)
                self.assertTrue(ok_plugins.plugin_enabled('ok_coco_battle'))

    def test_task_manager_skips_disabled_plugin(self):
        from ok.core import task_manager as tm
        manager = object.__new__(tm.TaskManager)
        manager.imported_scripts = {}
        manager._load_import_entry = Mock()
        imp = {'file_name': 'ok_coco_battle'}
        with patch('ok.core.script_packager.scan_import_folders', return_value=[imp]), \
                patch('ok.core.plugins.plugin_enabled', return_value=False):
            manager.load_imported_tasks()
        manager._load_import_entry.assert_not_called()

    def test_host_config_no_longer_registers_coco_tasks(self):
        import config
        tasks = [entry[0] for entry in config.config['onetime_tasks']]
        tabs = [entry[0] for entry in config.config['custom_tabs']]
        for name in ('src.task.TowerTask', 'src.task.MatrixTask', 'src.task.WastesTask',
                     'src.gui.EndgamePlanTab'):
            self.assertNotIn(name, tasks + tabs)
        self.assertTrue(config.config['plugin'])


if __name__ == '__main__':
    unittest.main()
