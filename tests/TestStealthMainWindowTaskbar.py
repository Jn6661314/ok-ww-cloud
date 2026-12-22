# -*- coding: utf-8 -*-
"""防封层主窗口保留任务栏回归测试。

Bug：``win_guard`` 巡检把本进程所有顶层窗口都套上 ``WS_EX_TOOLWINDOW``
（并移除 ``WS_EX_APPWINDOW``）。这个样式的效果是不进任务栏、不进 Alt+Tab，
主 GUI 窗口也被一起加固——切到云游戏浏览器等别的窗口后，ok 主窗口落到
后面又没有任务栏按钮，只能从右下角托盘图标双击找回。

修复后：
- 主窗口经 ``register_main_window`` 登记，不再加 TOOLWINDOW/NOACTIVATE，
  并补回 APPWINDOW；同时**不做截屏排除**——主窗口是用户可见、可交互的正常
  窗口，套 WDA_EXCLUDEFROMCAPTURE 会在部分 DWM/Qt 组合下让整窗内容不参与
  合成（屏幕上变白/透出后方窗口）；
- 未登记的 overlay/辅助窗口仍走工具窗样式并排除捕获；
- 取句柄失败不抛异常。
"""
import importlib.util
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
WORK = os.environ.get('OKWW_WORK', r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
os.chdir(WORK)
sys.path.insert(0, str(WORK))


def load_win_guard():
    spec = importlib.util.spec_from_file_location('_stealth_win_guard_taskbar_test', ROOT / 'stealthfw' / 'win_guard.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


wg = load_win_guard()

WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_APPWINDOW = 0x00040000


class FakeWidget:
    def __init__(self, hwnd):
        self._hwnd = hwnd

    def winId(self):
        return self._hwnd


class MainWindowTaskbarTest(unittest.TestCase):

    def setUp(self):
        wg._hardened.clear()
        wg._keep_taskbar.clear()
        self.patches = [
            patch.object(wg, 'add_exstyle', return_value=True),
            patch.object(wg, 'set_display_affinity', return_value=True),
            patch.object(wg, 'retitle', return_value=None),
            patch.object(wg, 'title_of', return_value=''),
            patch.object(wg, 'setting', return_value=True),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        wg._hardened.clear()
        wg._keep_taskbar.clear()

    def test_register_records_hwnd_and_keeps_taskbar(self):
        widget = FakeWidget(12345)
        result = wg.register_main_window(widget)

        self.assertIn(12345, wg._keep_taskbar)
        self.assertIn(12345, wg._hardened)
        # 保留任务栏：补回 APPWINDOW，摘掉 TOOLWINDOW/NOACTIVATE。
        calls = wg.add_exstyle.call_args_list
        self.assertTrue(any(
            call.args[1] == WS_EX_APPWINDOW
            and call.args[2] == (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
            for call in calls
        ))
        self.assertTrue(result.get('toolwindow'))

    def test_register_bad_object_no_record(self):
        result = wg.register_main_window(object())
        self.assertEqual(result, {})
        self.assertEqual(len(wg._keep_taskbar), 0)

    def test_unregistered_window_gets_toolwindow(self):
        wg.harden_window(999)
        add, remove = wg.add_exstyle.call_args.args[1], wg.add_exstyle.call_args.args[2]
        self.assertTrue(add & WS_EX_TOOLWINDOW)
        self.assertFalse(add & WS_EX_NOACTIVATE)
        self.assertEqual(remove, WS_EX_APPWINDOW)

    def test_registered_window_never_adds_toolwindow(self):
        wg.register_main_window(FakeWidget(777))
        wg.add_exstyle.reset_mock()
        # 模拟巡检再次走到这个已登记窗口。
        wg.harden_window(777)
        for call in wg.add_exstyle.call_args_list:
            add = call.args[1]
            self.assertFalse(add & WS_EX_TOOLWINDOW)
            self.assertFalse(add & WS_EX_NOACTIVATE)

    def test_registered_window_never_excluded_from_capture(self):
        wg.register_main_window(FakeWidget(555))
        self.assertFalse(wg.set_display_affinity.called)
        # 巡检再次走到已登记主窗，仍不排除捕获。
        wg.set_display_affinity.reset_mock()
        wg.harden_window(555)
        self.assertFalse(wg.set_display_affinity.called)

    def test_unregistered_window_still_excluded_from_capture(self):
        wg.harden_window(999)
        self.assertTrue(wg.set_display_affinity.called)


if __name__ == '__main__':
    unittest.main()
