# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


"""ok_darts(飞镖自动对局) 插件收录测试。

第三方插件原样收录(Ryshcyn/ok-darts v1.0.3, MIT): 只校验「结构能被主程序加载 +
零额外依赖 + 最优收尾/伺服/输入模块齐全」, 不改它的算法。
"""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from ok.core import plugins as ok_plugins
from ok.core.script_packager import validate_plugin_manifest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / 'ok_import' / 'ok_darts'


def _load_geometry():
    name = 'ok_darts_geometry_test'
    spec = importlib.util.spec_from_file_location(name, PLUGIN / 'geometry.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class OkDartsPluginTest(unittest.TestCase):

    def test_manifest_shape(self):
        manifest = validate_plugin_manifest(
            json.loads((PLUGIN / 'manifest.json').read_text(encoding='utf-8')))
        self.assertEqual(manifest['file_name'], 'ok_darts')
        self.assertEqual(manifest['script_name'], '飞镖自动对局')
        self.assertEqual(manifest['version'], '1.0.3')
        self.assertEqual([entry[1] for entry in manifest['tasks']], ['DartsBattleTask'])

    def test_task_module_and_files_present(self):
        for rel in ('DartsBattleTask.py', 'geometry.py', 'vision.py',
                    'input_driver.py', 'LICENSE'):
            self.assertTrue((PLUGIN / rel).exists(), rel)
        text = (PLUGIN / 'DartsBattleTask.py').read_text(encoding='utf-8')
        self.assertIn('class DartsBattleTask(TriggerTask)', text)

    def test_checkout_solver(self):
        g = _load_geometry()
        self.assertEqual(g.choose_target(60).code, 'T20')
        self.assertEqual(g.choose_target(50).code, 'DBULL')
        # 任何 1..701 残分都能给出不爆镖的合法目标
        for remaining in range(1, 702):
            target = g.choose_target(remaining)
            self.assertIn(target.code, g.TARGET_BY_CODE, remaining)
            self.assertGreater(target.score, 0, remaining)
            self.assertLess(target.score, remaining + 1, remaining)

    def test_no_extra_network_dependencies(self):
        for name in ('DartsBattleTask.py', 'geometry.py', 'vision.py', 'input_driver.py'):
            text = (PLUGIN / name).read_text(encoding='utf-8')
            for banned in ('import requests', 'import aiohttp', 'urllib.request'):
                self.assertNotIn(banned, text)

    def test_plugin_switch_defaults_enabled(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(ok_plugins, '_plugin_switches_path',
                              lambda: Path(temp) / 'plugin_switches.json'):
                self.assertTrue(ok_plugins.plugin_enabled('ok_darts'))
                ok_plugins.set_plugin_enabled('ok_darts', False)
                self.assertFalse(ok_plugins.plugin_enabled('ok_darts'))
                ok_plugins.set_plugin_enabled('ok_darts', True)
                self.assertTrue(ok_plugins.plugin_enabled('ok_darts'))

    def test_restore_syncs_plugin_folder(self):
        restore = (ROOT / 'restore.py').read_text(encoding='utf-8')
        self.assertIn("'ok_import/ok_darts/'", restore)


if __name__ == '__main__':
    unittest.main()
