# -*- coding: utf-8 -*-
"""云游戏页面层隐藏光标回归测试。

Bug：云游戏（浏览器云鸣潮）画面里一直叠着系统鼠标箭头，Win32 ShowCursor
压不到浏览器窗口所属线程，跨进程无效。修复后在浏览器页面层注入 ``cursor:none``，
由「隐藏系统鼠标光标」开关控制。

覆盖：
  1. 隐藏光标 JS 内容含 ``cursor: none`` 且带幂等守卫；
  2. 开关读取：读不到默认关、显式关则关、读配置异常兜底关；
  3. 启动路径确实把 JS 同时挂到 init script 与复用页面 evaluate，且受开关门控；
  4. 还原脚本断开观察器/监听器并持久化禁用标记。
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


class HideCursorJsTest(unittest.TestCase):

    def test_js_hides_cursor_and_is_idempotent(self):
        js = bc_mod.HIDE_CURSOR_JS
        self.assertIn('cursor: none', js)
        # 幂等守卫：重复注入不重复挂监听器
        self.assertIn('__okHideCursor', js)
        # 覆盖视频/画布（云游戏帧常画在 video/canvas 上）
        self.assertIn('video', js)
        self.assertIn('canvas', js)

    def test_js_waits_for_document_root(self):
        js = bc_mod.HIDE_CURSOR_JS
        # document-start 时 documentElement 可能为 null：必须等 DOM 就绪后重试安装。
        self.assertIn('DOMContentLoaded', js)
        self.assertIn('readystatechange', js)
        # 回归：旧实现先置 __okHideCursor=true 再 install()，install 抛错后
        # 页面 evaluate 看到标记直接跳过，cursor:none 从未生效。
        self.assertNotIn('if (window.__okHideCursor === undefined)', js)
        # 新实现: 没有任何根节点就直接返回 false, DOM 就绪后再 apply 一次
        self.assertIn('const root = document.documentElement;', js)
        self.assertIn('return apply();', js)

    def test_js_keeps_cursor_on_login_pages(self):
        js = bc_mod.HIDE_CURSOR_JS
        # 登录/选服页要点手机号、输验证码、拖滑块: 必须把光标亮回来,
        # 而且要能压掉站点自己写的 cursor:none。
        self.assertIn('cursor: auto !important', js)
        self.assertIn('loginVisible', js)
        self.assertIn("querySelectorAll('input')", js)
        self.assertIn("'tel'", js)
        # 判定要跟着页面变化走, 不能只在加载时判一次
        self.assertIn('MutationObserver', js)

    def test_launch_path_wires_js_on_both_entrypoints(self):
        src = inspect.getsource(bc_mod.BrowserCaptureMethod._launch_browser_async)
        # 新页面走 init script（源码引用常量名 HIDE_CURSOR_JS）
        self.assertIn('add_init_script(script=f\'({HIDE_CURSOR_JS})()\')', src)
        # 复用页面走 evaluate：先清禁用标记再注入隐藏脚本
        self.assertIn('await self.page.evaluate(CLEAR_DISABLED_JS)', src)
        self.assertIn('await self.page.evaluate(HIDE_CURSOR_JS)', src)
        # 两处都受开关门控：开关只读一次并复用，避免同一路径读到两个不同值
        self.assertEqual(src.count('hide_cursor = self._hide_cursor_enabled()'), 1)
        self.assertEqual(src.count('if hide_cursor:'), 2)

    def test_revert_js_disconnects_observer_and_persists_disabled_flag(self):
        js = bc_mod.REMOVE_CURSOR_JS
        # 先断开观察器，避免移除样式节点触发回调把样式加回来
        self.assertIn('disconnect()', js)
        self.assertIn('removeEventListener', js)
        # 持久化禁用标记，跨刷新/后续导航保留
        self.assertIn('__okHideCursorDisabled', js)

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
