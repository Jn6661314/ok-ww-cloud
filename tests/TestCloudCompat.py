# -*- coding: utf-8 -*-
"""云游戏兼容模式回归测试。

覆盖用户反馈的「OCR 正常但识别框偏移 -> 一直重复按 ESC 卡死」修复:
  1. cloud_compat 开关默认关闭、分辨率映射、写回 browser.resolution、放宽契约;
  2. BackBrake 滑动窗口刹车(超限停手 + 只告警一次);
  3. TouchMode 云端 back 仅在兼容模式开启时刹车;
  4. BaseWWTask.ensure_main / is_main 在兼容模式下云端不再自动按 ESC。

默认关闭时行为必须与原来完全一致(不刹车、不改写分辨率、照常按 ESC)。
"""
import importlib.util
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
WORK = os.environ.get('OKWW_WORK', r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
os.chdir(WORK)
sys.path.insert(0, str(WORK))
sys.path.append(str(ROOT))


def load_from_repo(relative, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cc = load_from_repo('src/cloud_compat.py', '_cloud_compat_test')
# touch_mode 里 `from src import cloud_compat`; 测试 chdir 到 working, src 包
# 指向 working 那份(还没 restore 部署新文件), 先注册进去让测试自包含。
import src as _src_pkg
_src_pkg.cloud_compat = cc
sys.modules['src.cloud_compat'] = cc
tm = load_from_repo('src/task/touch_mode.py', '_touch_mode_compat_test')
bwt = load_from_repo('src/task/BaseWWTask.py', '_base_ww_task_compat_test')


class FakeOption:
    def __init__(self, values):
        self._values = values

    def get(self, key, default=None):
        return self._values.get(key, default)


class FakeGlobal:
    def __init__(self, values):
        self._option = FakeOption(values)

    def get_config(self, name):
        return self._option


class CloudCompatSettingsTest(unittest.TestCase):

    def test_default_off_when_no_config(self):
        with patch.object(cc.og, 'global_config', None, create=True):
            self.assertFalse(cc.compat_enabled())
            self.assertIsNone(cc.selected_resolution())

    def test_compat_enabled_flag(self):
        with patch.object(cc.og, 'global_config', FakeGlobal({cc.COMPAT_ENABLE_KEY: True}), create=True):
            self.assertTrue(cc.compat_enabled())
        with patch.object(cc.og, 'global_config', FakeGlobal({cc.COMPAT_ENABLE_KEY: False}), create=True):
            self.assertFalse(cc.compat_enabled())

    def test_resolution_mapping(self):
        self.assertEqual(cc.RESOLUTIONS['1600x900'], (1600, 900))
        self.assertEqual(cc.RESOLUTIONS['1920x1080'], (1920, 1080))
        self.assertEqual(cc.RESOLUTIONS['1280x720'], (1280, 720))
        with patch.object(cc.og, 'global_config',
                          FakeGlobal({cc.RESOLUTION_KEY: '1920x1080'}), create=True):
            self.assertEqual(cc.selected_resolution(), (1920, 1080))
        with patch.object(cc.og, 'global_config',
                          FakeGlobal({cc.RESOLUTION_KEY: 'garbage'}), create=True):
            self.assertIsNone(cc.selected_resolution())

    def test_apply_resolution_writes_browser_config(self):
        browser = {'resolution': (1280, 720)}
        config = {'browser': browser}
        with patch.object(cc.og, 'global_config',
                          FakeGlobal({cc.RESOLUTION_KEY: '1920x1080'}), create=True), \
             patch.object(cc.og, 'config', config, create=True):
            result = cc.apply_resolution()
        self.assertEqual(result, (1920, 1080))
        self.assertEqual(browser['resolution'], (1920, 1080))

    def test_apply_resolution_noop_when_unset(self):
        browser = {'resolution': (1280, 720)}
        config = {'browser': browser}
        with patch.object(cc.og, 'global_config', FakeGlobal({}), create=True), \
             patch.object(cc.og, 'config', config, create=True):
            result = cc.apply_resolution()
        self.assertIsNone(result)
        self.assertEqual(browser['resolution'], (1280, 720))

    def test_relax_resolution_only_when_enabled(self):
        config = {'supported_resolution': {'ratio': '16:9', 'min_size': (1280, 720)}}
        with patch.object(cc.og, 'global_config', FakeGlobal({}), create=True), \
             patch.object(cc.og, 'config', config, create=True):
            self.assertFalse(cc.relax_resolution())
        self.assertEqual(config['supported_resolution']['ratio'], '16:9')

        with patch.object(cc.og, 'global_config',
                          FakeGlobal({cc.COMPAT_ENABLE_KEY: True}), create=True), \
             patch.object(cc.og, 'config', config, create=True):
            self.assertTrue(cc.relax_resolution())
        self.assertIsNone(config['supported_resolution']['ratio'])
        self.assertIsNone(config['supported_resolution']['min_size'])


class BackBrakeTest(unittest.TestCase):

    def test_allows_up_to_limit_then_blocks(self):
        brake = cc.BackBrake()
        warned = []

        def warn():
            warned.append(1)

        for _ in range(cc.BACK_STORM_LIMIT):
            self.assertTrue(brake.allow(warn=warn))
        self.assertFalse(brake.allow(warn=warn))
        self.assertFalse(brake.allow(warn=warn))
        # 只告警一次, 避免把日志刷爆。
        self.assertEqual(len(warned), 1)

    def test_reset_clears_state(self):
        brake = cc.BackBrake()
        for _ in range(cc.BACK_STORM_LIMIT):
            brake.allow()
        self.assertFalse(brake.allow())
        brake.reset()
        self.assertTrue(brake.allow())


class TouchModeCloudBackTest(unittest.TestCase):

    def make_touch(self, cloud=True, compat=False):
        task = SimpleNamespace(
            is_adb=lambda: False,
            is_browser=lambda: cloud,
            send_key=Mock(),
            back=Mock(),
            log_warning=Mock(),
            tr=lambda text: text,
            executor=SimpleNamespace(interaction=None),
        )
        with patch.object(cc.og, 'global_config',
                          FakeGlobal({cc.COMPAT_ENABLE_KEY: compat}), create=True):
            touch = tm.TouchMode(task)
            result = touch.back()
        return task, result

    def test_default_off_cloud_back_always_calls_task_back(self):
        task, result = self.make_touch(cloud=True, compat=False)
        self.assertIsNone(result)
        task.back.assert_called_once()
        task.send_key.assert_not_called()

    def test_compat_on_cloud_back_brakes(self):
        # 兼容模式开启: 10 秒内 5 次后停手。用同一 task 连续调用。
        task = SimpleNamespace(
            is_adb=lambda: False,
            is_browser=lambda: True,
            send_key=Mock(),
            back=Mock(),
            log_warning=Mock(),
            tr=lambda text: text,
            executor=SimpleNamespace(interaction=None),
        )
        with patch.object(cc.og, 'global_config',
                          FakeGlobal({cc.COMPAT_ENABLE_KEY: True}), create=True):
            touch = tm.TouchMode(task)
            for _ in range(cc.BACK_STORM_LIMIT):
                touch.back()
            self.assertEqual(task.back.call_count, cc.BACK_STORM_LIMIT)
            touch.back()  # 超限: 不应再调用
            self.assertEqual(task.back.call_count, cc.BACK_STORM_LIMIT)
            task.log_warning.assert_called_once()


class EnsureMainEscTest(unittest.TestCase):

    def setUp(self):
        app_patch = patch.object(bwt.og, 'my_app',
                                 SimpleNamespace(logged_in=False), create=True)
        app_patch.start()
        self.addCleanup(app_patch.stop)

    def make_task(self):
        task = bwt.BaseWWTask.__new__(bwt.BaseWWTask)
        task.is_browser = lambda: True
        task.info_set = Mock()
        task.logged_in = True
        task.wait_until = Mock(return_value=True)
        task.sleep = Mock()
        task.is_main = Mock(return_value=True)
        return task

    def test_ensure_main_disables_esc_in_compat_mode(self):
        task = self.make_task()
        # 让 wait_until 真正执行它的 lambda, 以便捕获 is_main(esc=...)。
        task.wait_until = lambda predicate, **kwargs: predicate()
        with patch.object(cc.og, 'global_config',
                          FakeGlobal({cc.COMPAT_ENABLE_KEY: True}), create=True):
            task.ensure_main(esc=True, time_out=1)
        self.assertFalse(task.is_main.call_args[1]['esc'])

    def test_ensure_main_keeps_esc_when_off(self):
        task = self.make_task()
        task.wait_until = lambda predicate, **kwargs: predicate()
        with patch.object(cc.og, 'global_config', FakeGlobal({}), create=True):
            task.ensure_main(esc=True, time_out=1)
        self.assertTrue(task.is_main.call_args[1]['esc'])

    def test_is_main_no_esc_in_compat_mode(self):
        # 不能用 make_task()——它的 is_main 已被 mock 成返回 True。这里要测真的 is_main。
        task = bwt.BaseWWTask.__new__(bwt.BaseWWTask)
        task.is_browser = lambda: True
        task.handle_android_disconnect = Mock(return_value=False)
        task.in_team_and_world = Mock(return_value=False)
        task.wait_login = Mock(return_value=False)
        task.login_screen_visible = False
        task.handle_monthly_card = Mock(return_value=False)
        task.handle_cloud_disconnect = Mock(return_value=False)
        task.touch = SimpleNamespace(back=Mock())
        task.log_debug = Mock()
        with patch.object(cc.og, 'global_config',
                          FakeGlobal({cc.COMPAT_ENABLE_KEY: True}), create=True):
            self.assertFalse(task.is_main(esc=True))
        task.touch.back.assert_not_called()


if __name__ == '__main__':
    unittest.main()
