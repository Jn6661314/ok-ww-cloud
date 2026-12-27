# -*- coding: utf-8 -*-
"""云鸣潮输入与设置项回归测试。

覆盖用户反馈的三个问题：
  1. 云游戏画面里一直有系统鼠标  -> 隐藏系统光标开关(默认关)
  2. 转向灵敏度不对/视角乱转      -> 中键居中不移动鼠标(默认开)
  3. 残象聚落打几只就切下一个      -> 云游戏下用更耐心的重锁参数
  4. 配置备份页要能被设置页索引搜索
"""
import importlib.util
import os
import sys
import types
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


ci = load_from_repo('src/cloud_input.py', '_cloud_input_settings_test')
nest_mod = load_from_repo('src/task/NightmareNestTask.py', '_nest_cloud_settings_test')


class CloudConfigTest(unittest.TestCase):
    def test_new_keys_exist_with_defaults(self):
        import config
        cloud = config.config['global_configs']
        opt = next((o for o in cloud if getattr(o, 'name', '') == '云游戏'), None)
        self.assertIsNotNone(opt, '云游戏配置必须在 global_configs 里(设置页可搜索)')
        # 光标总开关默认为开: 默认真实锁定会隐藏光标, 两者必须自洽
        self.assertTrue(opt.default_config['隐藏系统鼠标光标'])
        self.assertTrue(opt.default_config['中键居中不移动鼠标'])
        self.assertGreaterEqual(opt.default_config['聚落重锁超时(秒)'], 5)
        self.assertGreaterEqual(opt.default_config['聚落重锁次数'], 2)

    def test_keys_are_grouped_for_settings_page(self):
        import config
        opt = next(o for o in config.config['global_configs'] if getattr(o, 'name', '') == '云游戏')
        self.assertEqual(opt.config_type['隐藏系统鼠标光标']['group'], '输入与视角')
        self.assertEqual(opt.config_type['聚落重锁超时(秒)']['group'], '聚落/4C 刷声骸')


class CloudInputTest(unittest.TestCase):
    def tearDown(self):
        ci._state['cursor_hidden'] = False

    def test_hide_cursor_respects_switch_off(self):
        with patch.object(ci, '_setting_enabled', return_value=False):
            self.assertFalse(ci.hide_system_cursor())

    def test_hide_cursor_is_idempotent(self):
        with patch.object(ci, '_setting_enabled', return_value=True), \
                patch.object(ci, '_cloud_config', return_value={}):
            with patch.object(ci, 'logger'):
                # 直接置位模拟已隐藏，第二次调用不应重复 ShowCursor
                ci._state['cursor_hidden'] = True
                self.assertTrue(ci.hide_system_cursor())

    def test_middle_click_off_falls_back(self):
        with patch.object(ci, '_setting_enabled', return_value=False):
            self.assertFalse(ci.middle_click_in_place(Mock()))

    def test_middle_click_emits_no_move(self):
        task = Mock()
        with patch.object(ci, '_setting_enabled', return_value=True):
            self.assertTrue(ci.middle_click_in_place(task, down_time=0.01))
        task.mouse_down.assert_called_once()
        task.mouse_up.assert_called_once()
        self.assertEqual(task.mouse_down.call_args.kwargs.get('key'), 'middle')
        self.assertNotIn('x', task.mouse_down.call_args.kwargs)


class CloudSwitchSyncTest(unittest.TestCase):
    """按设备对齐光标状态 + 中键停止释放/信号传播。"""

    def setUp(self):
        ci._state['cursor_hidden'] = False
        ci._state['hide_calls'] = 0
        self.fake_user32 = Mock()
        p = patch.object(ci.ctypes, 'windll',
                         types.SimpleNamespace(user32=self.fake_user32), create=True)
        p.start()
        self.addCleanup(p.stop)

    def test_sync_never_hides_os_cursor_for_browser(self):
        # ShowCursor 只管本进程窗口，藏不到 Chrome，反而会把 ok 主窗口箭头藏没。
        with patch.object(ci, '_cursor_visible', side_effect=[True, True, True, False]):
            state = ci.sync_for_device({'device': 'browser'})
        self.assertFalse(state['cursor_hidden'])
        self.assertFalse(ci._state['cursor_hidden'])
        self.assertEqual(0, self.fake_user32.ShowCursor.call_count)

    def test_sync_restores_stale_hidden_cursor(self):
        ci._state['cursor_hidden'] = True
        ci._state['hide_calls'] = 2
        state = ci.sync_for_device({'device': 'windows'})
        self.assertFalse(state['cursor_hidden'])
        self.assertFalse(ci._state['cursor_hidden'])
        self.assertEqual(0, ci._state['hide_calls'])
        self.assertEqual(2, self.fake_user32.ShowCursor.call_count)
        self.fake_user32.ShowCursor.assert_called_with(True)

    def test_middle_releases_and_propagates_systemexit(self):
        task = Mock()
        task.sleep.side_effect = SystemExit(0)
        with self.assertRaises(SystemExit):
            ci.middle_click_in_place(task, down_time=0.2)
        task.mouse_down.assert_called_once()
        task.mouse_up.assert_called_once()
        task.click.assert_not_called()

    def test_middle_releases_and_propagates_exception(self):
        task = Mock()
        task.sleep.side_effect = RuntimeError('task stopped')
        with self.assertRaises(RuntimeError):
            ci.middle_click_in_place(task, down_time=0.2)
        task.mouse_down.assert_called_once()
        task.mouse_up.assert_called_once()
        task.click.assert_not_called()


class NestCloudSettingsTest(unittest.TestCase):
    def make_task(self, browser=True, cloud=None):
        task = nest_mod.NightmareNestTask.__new__(nest_mod.NightmareNestTask)
        task.config = {'Lock Retry Timeout (s)': 5, 'Lock Retries': 2}
        task.is_browser = lambda: browser
        task.target_lost_give_up = False
        task._target_retried_this_episode = False
        return task

    def test_cloud_overrides_lock_settings(self):
        task = self.make_task(browser=True)
        cloud = {'聚落重锁超时(秒)': 12, '聚落重锁次数': 5}
        executor = SimpleNamespace(global_config=SimpleNamespace(
            get_config=lambda name: cloud if name == '云游戏' else None))
        import ok
        with patch.object(ok, 'og', SimpleNamespace(executor=executor)):
            task._apply_lock_settings()
        self.assertEqual(task.target_enemy_time_out, 12)
        self.assertEqual(task.target_enemy_retry_count, 5)

    def test_local_pc_keeps_task_settings(self):
        task = self.make_task(browser=False)
        task._apply_lock_settings()
        self.assertEqual(task.target_enemy_time_out, 5)
        self.assertEqual(task.target_enemy_retry_count, 2)


class SettingsSearchTest(unittest.TestCase):
    def test_settings_page_has_userdata_section(self):
        src = (ROOT / 'ok' / 'ui' / 'qt' / 'settings' / 'settings_page.py').read_text(encoding='utf-8')
        self.assertIn('_add_userdata_section', src)
        self.assertIn('UserDataActions', src)
        self.assertIn('self.sections.append(section)', src)

    def test_section_search_text_covers_keywords(self):
        sp = load_from_repo('ok/ui/qt/settings/settings_page.py', '_settings_page_search_test')
        section = SimpleNamespace(
            title_label=SimpleNamespace(text=lambda: '配置备份 / 迁移'),
            description_label=SimpleNamespace(text=lambda: '导出/导入账号登录态与多账号配置'),
            group=None, config=None, option=None)
        for kw in ('备份', '导出', '导入', '迁移', '账号'):
            self.assertTrue(sp.section_matches(section, kw), f'搜索 {kw} 应命中配置备份分区')


if __name__ == '__main__':
    unittest.main()
