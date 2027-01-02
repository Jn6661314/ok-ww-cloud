# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


"""ok_darts(飞镖自动对局) 插件收录测试。

第三方插件收录自 Ryshcyn/ok-darts v1.0.3 (MIT): 校验「结构能被主程序加载 +
零额外依赖 + 最优收尾/伺服/输入模块齐全」, 不改它的算法。
本地 PC 适配只做了两处不动算法的补强: 窗口句柄解析兜底(capture.hwnd_window 等)
与前台提示文案, 由 OkDartsLocalPcTest 覆盖。
"""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from ok.core import plugins as ok_plugins
from ok.core.script_packager import validate_plugin_manifest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / 'ok_import' / 'ok_darts'


def _load_plugin_module(filename, name):
    spec = importlib.util.spec_from_file_location(name, PLUGIN / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _load_geometry():
    return _load_plugin_module('geometry.py', 'ok_darts_geometry_test')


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


class OkDartsLocalPcTest(unittest.TestCase):
    """本地 PC 客户端分支：交互类名不含 Browser，也不应被任何设备门禁挡住。"""

    @staticmethod
    def _local_task(hwnd=0x1234):
        handle = int(hwnd)

        class HwndWindow:
            top_hwnd = handle
            hwnd = handle

        class PynputInteraction:  # 本地 PC 默认交互类名不含 Browser → 走本地分支
            def __init__(self, capture, hwnd_window):
                self.capture = capture
                self.hwnd_window = hwnd_window

        class Capture:
            hwnd_window = HwndWindow()

        inter = PynputInteraction(Capture(), HwndWindow())
        return SimpleNamespace(executor=SimpleNamespace(interaction=inter), frame=None)

    @staticmethod
    def _user32(foreground):
        class FakeUser32:
            def GetForegroundWindow(self):
                return foreground

            def GetAncestor(self, hwnd, flag):
                return hwnd

        return SimpleNamespace(user32=FakeUser32())

    def test_local_interaction_is_not_browser_mode_and_resolves_hwnd(self):
        drv = _load_plugin_module('input_driver.py', 'ok_darts_driver_local')
        driver = drv.DartsInputDriver(prefer_cdp_cloud=True)
        task = self._local_task()
        self.assertFalse(driver.is_browser_mode(task))
        self.assertEqual(0x1234, driver._get_target_hwnd(task))

    def test_local_pc_foreground_uses_sendinput_paths(self):
        drv = _load_plugin_module('input_driver.py', 'ok_darts_driver_local_fg')
        driver = drv.DartsInputDriver(prefer_cdp_cloud=True)
        task = self._local_task()
        with patch.object(drv.ctypes, 'windll', self._user32(0x1234)), \
                patch.object(drv, '_win32_send_mouse') as send:
            self.assertTrue(driver.is_window_foreground(task))
            self.assertEqual('sendinput', driver.move_relative(task, 12.0, -6.0))
            self.assertTrue(send.called)
            send.reset_mock()
            self.assertTrue(driver.click_in_place(task, down_time=0.03))
            self.assertEqual(2, send.call_count)  # 按下 + 抬起，不移动光标

    def test_local_pc_not_foreground_never_touches_mouse(self):
        drv = _load_plugin_module('input_driver.py', 'ok_darts_driver_local_bg')
        driver = drv.DartsInputDriver(prefer_cdp_cloud=True)
        task = self._local_task()
        with patch.object(drv.ctypes, 'windll', self._user32(0x9999)), \
                patch.object(drv, '_win32_send_mouse') as send:
            self.assertFalse(driver.is_window_foreground(task))
            self.assertEqual('not_foreground', driver.move_relative(task, 12.0, -6.0))
            self.assertFalse(driver.click_in_place(task, down_time=0.03))
        send.assert_not_called()

    def test_hwnd_falls_back_to_capture_window(self):
        drv = _load_plugin_module('input_driver.py', 'ok_darts_driver_capture_hwnd')
        driver = drv.DartsInputDriver()
        inter = SimpleNamespace(
            capture=SimpleNamespace(hwnd_window=SimpleNamespace(top_hwnd=0, hwnd=0x2222)))
        task = SimpleNamespace(executor=SimpleNamespace(interaction=inter), frame=None)
        self.assertEqual(0x2222, driver._get_target_hwnd(task))


if __name__ == '__main__':
    unittest.main()
