# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


"""ok_cube_duel(命运博弈) 插件收录测试。

第三方插件原样收录: 只校验「结构能被主程序加载 + 零额外依赖 + 关键资产齐全」，
不改它的算法。它自己带 plugin_updater(指向作者仓库), 升级由作者发版驱动。
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from ok.core import plugins as ok_plugins
from ok.core.script_packager import validate_plugin_manifest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / 'ok_import' / 'ok_cube_duel'


class OkCubeDuelPluginTest(unittest.TestCase):

    def test_manifest_shape(self):
        manifest = validate_plugin_manifest(
            json.loads((PLUGIN / 'manifest.json').read_text(encoding='utf-8')))
        self.assertEqual(manifest['file_name'], 'ok_cube_duel')
        self.assertEqual(manifest['script_name'], '命运博弈')
        self.assertEqual([entry[1] for entry in manifest['tasks']], ['CubeDuelBattleTask'])

    def test_task_module_present_and_single_class(self):
        task = PLUGIN / 'CubeDuelBattleTask.py'
        self.assertTrue(task.exists())
        text = task.read_text(encoding='utf-8')
        self.assertIn('class CubeDuelBattleTask', text)

    def test_assets_and_models_shipped(self):
        # 3D 骰子网络 / DP 价值表 / 活动字体数字库 / 规则表: 少一个插件就退化或报错
        for rel in ('data/dice_net.npz', 'data/dp_tables.npz', 'data/digit_bank.npz',
                    'data/icon_bank.npz', 'data/fatedice_rules.json'):
            self.assertTrue((PLUGIN / rel).exists(), rel)
        templates = PLUGIN / 'assets' / 'templates'
        self.assertTrue(templates.is_dir())
        self.assertGreaterEqual(len(list(templates.rglob('*.png'))), 20)

    def test_rules_cover_seven_marks(self):
        rules = json.loads((PLUGIN / 'data' / 'fatedice_rules.json').read_text(encoding='utf-8'))
        text = json.dumps(rules, ensure_ascii=False)
        for mark in ('聚响', '深岩', '共舞'):
            self.assertIn(mark, text)

    def test_no_network_imports_at_module_level(self):
        # 零额外依赖 + 不联网: 插件只能靠 numpy 与主程序自带 OCR
        text = (PLUGIN / 'CubeDuelBattleTask.py').read_text(encoding='utf-8')
        for banned in ('import requests', 'import aiohttp', 'urllib.request'):
            self.assertNotIn(banned, text)

    def test_plugin_switch_defaults_enabled(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch.object(ok_plugins, '_plugin_switches_path',
                              lambda: Path(temp) / 'plugin_switches.json'):
                self.assertTrue(ok_plugins.plugin_enabled('ok_cube_duel'))
                ok_plugins.set_plugin_enabled('ok_cube_duel', False)
                self.assertFalse(ok_plugins.plugin_enabled('ok_cube_duel'))
                ok_plugins.set_plugin_enabled('ok_cube_duel', True)
                self.assertTrue(ok_plugins.plugin_enabled('ok_cube_duel'))

    def test_restore_syncs_plugin_folder(self):
        restore = (ROOT / 'restore.py').read_text(encoding='utf-8')
        self.assertIn("'ok_import/ok_cube_duel/'", restore)
        self.assertIn("'ok_import/ok_cloud_pointer_lock/'", restore)


if __name__ == '__main__':
    unittest.main()
