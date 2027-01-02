# -*- coding: utf-8 -*-
"""云游戏「隐藏系统鼠标光标」回归测试。

新逻辑与「云鸣潮真实鼠标锁」插件一致：开启时放行浏览器原生真实指针锁，
由浏览器在锁定期间收掉系统光标；按 Alt/Esc 呼出菜单/解锁自动恢复光标。
不再往页面注入 ``cursor:none``；关闭开关时统一按绝对坐标(off)执行。

覆盖：
  1. 开关读取：读不到默认关、显式关则关、读配置异常兜底关；
  2. 启动路径只注册指针锁桥接，不再注入 HIDE_CURSOR_JS，只清理旧版残留样式；
  3. real/off 档位在开关开/关时正确落档，且复用页面清掉旧 cursor:none。
"""
import importlib.util
import inspect
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
WORK = os.environ.get('OKWW_WORK', r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
os.chdir(WORK)
sys.path.insert(0, str(WORK))


def load_from_repo(relative, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bc_mod = load_from_repo('ok/device/capture_methods/browser.py', '_cloud_hide_cursor_bc_test')


def make_capture(global_config=None):
    cap = object.__new__(bc_mod.BrowserCaptureMethod)
    cap.config = {}
    cap.global_config = global_config
    return cap


class HideCursorMechanismTest(unittest.TestCase):

    def test_uses_real_pointer_lock_instead_of_css_injection(self):
        cap = make_capture(global_config=Mock())
        cap.global_config.get_config.return_value = {
            '隐藏系统鼠标光标': True, '锁定鼠标模式': '真实锁定'}
        self.assertEqual(cap._pointer_lock_mode(), 'real')

    def test_switch_off_uses_absolute_coordinates(self):
        cap = make_capture(global_config=Mock())
        cap.global_config.get_config.return_value = {
            '隐藏系统鼠标光标': False, '锁定鼠标模式': '真实锁定'}
        self.assertEqual(cap._pointer_lock_mode(), 'off')

    def test_launch_path_no_longer_injects_hide_cursor_css(self):
        src = inspect.getsource(bc_mod.BrowserCaptureMethod._launch_browser_async)
        # 不注册 cursor:none 隐藏脚本
        self.assertNotIn("add_init_script(script=f'({HIDE_CURSOR_JS})()')", src)
        self.assertNotIn('await self.page.evaluate(HIDE_CURSOR_JS)', src)
        # 只走可逆指针锁桥接，并清理旧版本残留样式
        self.assertIn('_bridge_init_script(pointer_lock_mode)', src)
        self.assertIn('await self.page.evaluate(REMOVE_CURSOR_JS)', src)
        self.assertNotIn('hide_cursor = self._hide_cursor_enabled()', src)

    def test_revert_js_disconnects_observer_and_removes_style(self):
        js = bc_mod.REMOVE_CURSOR_JS
        self.assertIn('disconnect()', js)
        self.assertIn('removeEventListener', js)
        self.assertIn('__okHideCursorStyle', js)

    def test_revert_method_exists(self):
        self.assertTrue(hasattr(bc_mod.BrowserCaptureMethod, 'revert_page_cursor'))


class SwitchReadTest(unittest.TestCase):

    def test_default_off_when_no_global_config(self):
        cap = make_capture(global_config=None)
        self.assertFalse(cap._hide_cursor_enabled())

    def test_default_off_when_config_missing_key(self):
        cap = make_capture(global_config=Mock())
        cap.global_config.get_config.return_value = {}
        self.assertFalse(cap._hide_cursor_enabled())

    def test_explicit_off(self):
        cap = make_capture(global_config=Mock())
        cap.global_config.get_config.return_value = {'隐藏系统鼠标光标': False}
        self.assertFalse(cap._hide_cursor_enabled())

    def test_explicit_on(self):
        cap = make_capture(global_config=Mock())
        cap.global_config.get_config.return_value = {'隐藏系统鼠标光标': True}
        self.assertTrue(cap._hide_cursor_enabled())

    def test_fallback_off_on_read_error(self):
        cap = make_capture(global_config=Mock())
        cap.global_config.get_config.side_effect = RuntimeError('boom')
        self.assertFalse(cap._hide_cursor_enabled())


if __name__ == '__main__':
    unittest.main()
