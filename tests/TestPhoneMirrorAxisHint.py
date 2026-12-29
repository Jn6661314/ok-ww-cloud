"""切换到手机投屏时的战斗排轴提示测试。"""

import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
os.chdir(WORK)
sys.path.insert(0, WORK)

from src.combat import axis_settings  # noqa: E402
from ok.ui.qt.shell.connection import ConnectionPopover  # noqa: E402
from src import globals as app_globals  # noqa: E402


class FakeConfig:
    def __init__(self, enabled):
        self.cloud = {axis_settings.ENABLE_KEY: enabled}

    def get_config(self, name):
        if name == axis_settings.CONFIG_GROUP:
            return self.cloud
        return {}


class HintDecisionTest(unittest.TestCase):

    def test_hint_for_phone_mirror_when_axis_off(self):
        self.assertTrue(axis_settings.phone_mirror_axis_hint_needed(
            device={'imei': 'pc_phone_mirror_cloud', 'phone_mirror': True},
            global_config=FakeConfig(False)))

    def test_no_hint_when_axis_already_on(self):
        self.assertFalse(axis_settings.phone_mirror_axis_hint_needed(
            device={'imei': 'pc_phone_mirror_cloud', 'phone_mirror': True},
            global_config=FakeConfig(True)))

    def test_no_hint_for_non_phone_mirror(self):
        for device in ({'imei': 'browser', 'device': 'browser'},
                       {'imei': 'pc_1', 'device': 'windows'},
                       None):
            self.assertFalse(axis_settings.phone_mirror_axis_hint_needed(
                device=device, global_config=FakeConfig(False)))


class HintToastTest(unittest.TestCase):

    def tearDown(self):
        axis_settings._PHONE_MIRROR_HINT_TOAST = None

    def test_toast_actions_and_settings_navigation(self):
        search_box = Mock()
        page = SimpleNamespace(search_box=search_box)
        window = SimpleNamespace(
            goto_global_config=Mock(),
            setting_tab=SimpleNamespace(page=Mock(return_value=page)),
        )
        toast = Mock()
        with patch.object(axis_settings, '_find_main_window', return_value=window), \
                patch('ok.ui.qt.kit.feedback.show_toast', return_value=toast) as show:
            result = axis_settings.show_phone_mirror_axis_hint(
                parent=window,
                device={'imei': 'pc_phone_mirror_cloud', 'phone_mirror': True},
                global_config=FakeConfig(False))
            show.assert_called_once()
            args, kwargs = show.call_args
            actions = kwargs['actions']
            actions[0][1]()
        self.assertIs(result, toast)
        self.assertIn('队伍识别准确率', args[1])
        self.assertIn('设置 → 云游戏 → 战斗排轴', args[1])
        self.assertEqual(kwargs['tone'], 'warning')
        search_box.clear.assert_called_once()
        window.goto_global_config.assert_called_once_with(axis_settings.ENABLE_KEY)

    def test_no_toast_when_axis_on(self):
        with patch.object(axis_settings, '_find_main_window') as find, \
                patch('ok.ui.qt.kit.feedback.show_toast') as show:
            result = axis_settings.show_phone_mirror_axis_hint(
                device={'imei': 'pc_phone_mirror_cloud', 'phone_mirror': True},
                global_config=FakeConfig(True))
        self.assertIsNone(result)
        find.assert_not_called()
        show.assert_not_called()


class SwitchHookTest(unittest.TestCase):

    def test_device_dropdown_switch_triggers_hint(self):
        manager = Mock()
        popover = SimpleNamespace(
            _devices=[{'imei': 'pc_phone_mirror_cloud'}],
            window_combo=Mock(),
            _refresh_device_state=Mock(),
            changed=Mock(),
        )
        popover.window_combo.itemData.return_value = 'pc_phone_mirror_cloud'
        with patch('ok.og', SimpleNamespace(device_manager=manager)), \
                patch('src.combat.axis_settings.show_phone_mirror_axis_hint') as hint:
            ConnectionPopover._on_window_picked(popover, 0)
        manager.set_preferred_device.assert_called_once_with('pc_phone_mirror_cloud')
        hint.assert_called_once_with(parent=popover, device_manager=manager)

    def test_reapply_config_schedules_hint_after_switch(self):
        task = app_globals.Globals.__new__(app_globals.Globals)
        manager = Mock()
        manager.get_preferred_device.return_value = {'imei': 'pc', 'device': 'windows'}
        fake_og = SimpleNamespace(device_manager=manager, global_config=Mock())
        with patch.object(app_globals, 'og', fake_og), \
                patch('src.stream_window.sync_stream_window', return_value=True), \
                patch.object(task, '_apply_phone_mirror', return_value=False), \
                patch.object(task, '_relax_resolution_for_phone_mirror'), \
                patch.object(task, '_refresh_device_list'), \
                patch('src.combat.axis_settings.schedule_phone_mirror_axis_hint') as schedule:
            self.assertTrue(task.reapply_device_config())
        schedule.assert_called_once_with(device_manager=manager)

    def test_reapply_config_skips_hint_if_already_mirror(self):
        task = app_globals.Globals.__new__(app_globals.Globals)
        manager = Mock()
        manager.get_preferred_device.return_value = {'imei': 'pc_phone_mirror_desktop',
                                                     'device': 'windows',
                                                     'phone_mirror': True}
        fake_og = SimpleNamespace(device_manager=manager, global_config=Mock())
        with patch.object(app_globals, 'og', fake_og), \
                patch('src.stream_window.sync_stream_window', return_value=True), \
                patch.object(task, '_apply_phone_mirror', return_value=False), \
                patch.object(task, '_relax_resolution_for_phone_mirror'), \
                patch.object(task, '_refresh_device_list'), \
                patch('src.combat.axis_settings.schedule_phone_mirror_axis_hint') as schedule:
            self.assertTrue(task.reapply_device_config())
        schedule.assert_not_called()


if __name__ == '__main__':
    unittest.main()