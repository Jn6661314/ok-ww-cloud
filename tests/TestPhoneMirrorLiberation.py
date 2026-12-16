"""手机投屏低清画面下大招可用判定的回归测试。"""

import os
import sys
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
os.chdir(WORK)
sys.path.insert(0, WORK)

from src import text_white_color  # noqa: E402
from src.task.BaseCombatTask import (  # noqa: E402
    PHONE_MIRROR_LIB_READY_THRESHOLD, PHONE_MIRROR_WHITE_TOLERANCE, BaseCombatTask,
)


class HighlightTest(unittest.TestCase):

    def _task(self, phone_mirror):
        task = object.__new__(BaseCombatTask)
        task.touch = SimpleNamespace(is_phone_mirror=phone_mirror)
        task.get_box_by_name = Mock(return_value='box_liberation')
        task.calculate_color_percentage = Mock(return_value=0.1)
        return task

    def test_phone_mirror_widens_white_range(self):
        task = self._task(True)
        self.assertEqual(task.box_highlighted('liberation'), 1)
        color = task.calculate_color_percentage.call_args[0][0]
        self.assertEqual(color['r'][0],
                         max(0, text_white_color['r'][0] - PHONE_MIRROR_WHITE_TOLERANCE))
        self.assertEqual(color['b'][1], min(255, text_white_color['b'][1] + PHONE_MIRROR_WHITE_TOLERANCE))

    def test_pc_keeps_strict_white_range(self):
        task = self._task(False)
        task.box_highlighted('liberation')
        color = task.calculate_color_percentage.call_args[0][0]
        self.assertEqual(color, text_white_color)


class LibPortraitTest(unittest.TestCase):

    def test_phone_mirror_uses_lower_template_threshold(self):
        task = object.__new__(BaseCombatTask)
        task.touch = SimpleNamespace(is_phone_mirror=True)
        char = SimpleNamespace(is_current_char=False, ring_index=0,
                               _liberation_available=False, __str__=lambda self: 'char')
        task.chars = [char]
        task.get_box_by_name = Mock(return_value='lib_mark_char_1')
        task.find_one = Mock(return_value=None)
        task.update_lib_portrait_icon()
        self.assertEqual(task.find_one.call_args.kwargs['threshold'],
                         PHONE_MIRROR_LIB_READY_THRESHOLD)


class AutoCombatLiberationTest(unittest.TestCase):

    def test_auto_combat_calls_phone_mirror_liberation_fallback(self):
        from src.task.AutoCombatTask import AutoCombatTask
        task = object.__new__(AutoCombatTask)
        task.scene = SimpleNamespace(in_team=Mock(return_value=True))
        task.in_team_and_world = Mock(return_value=True)
        task.config = {'Use Liberation': True}
        task.touch = SimpleNamespace(is_phone_mirror=True)
        task.warm_up_char_features = Mock()
        task.in_world = Mock(return_value=True)
        task.in_combat = Mock(side_effect=[True, False])
        task.phone_mirror_wait_liberation_end = Mock(return_value=False)
        task.phone_mirror_check_liberation_animation = Mock(return_value=False)
        task.phone_mirror_try_liberation = Mock(return_value=True)
        task.switch_healer = Mock()
        task._current_char_for_perform = Mock(return_value=SimpleNamespace(perform=Mock()))
        task.combat_end = Mock()
        task.reset_auto_combat = Mock()
        task.log_error = Mock()
        task.tr = lambda s: s
        self.assertTrue(task.run_auto_combat())
        task.phone_mirror_wait_liberation_end.assert_called_once_with()
        task.phone_mirror_check_liberation_animation.assert_called()
        task.phone_mirror_try_liberation.assert_called_once_with()


class PhoneMirrorAnimationWaitTest(unittest.TestCase):

    def _task(self):
        task = object.__new__(BaseCombatTask)
        task.logs = []
        task.log_info = task.logs.append
        task.log_warning = task.logs.append
        task.next_frame = Mock()
        task.sleep = Mock()
        task.reset_no_enemy_timers = Mock()
        return task

    def test_press_never_blocks(self):
        task = self._task()
        task.send_key = Mock(return_value=True)
        task.phone_mirror_hud_visible = Mock()
        task.get_liberation_key = Mock(return_value='r')
        self.assertTrue(task.phone_mirror_press_liberation())
        task.send_key.assert_called_once_with('r')
        task.phone_mirror_hud_visible.assert_not_called()
        self.assertGreater(task._pm_lib_monitor_until, time.time())

    def test_check_waits_only_when_animation_starts(self):
        task = self._task()
        task.phone_mirror_hud_visible = Mock(side_effect=[False, False, True, True])
        task._pm_lib_monitor_until = time.time() + 2
        task._pm_lib_false_frames = 0
        self.assertFalse(task.phone_mirror_check_liberation_animation())
        self.assertTrue(task.phone_mirror_check_liberation_animation())
        self.assertFalse(task.in_liberation)
        self.assertTrue(any('大招动画开始' in line for line in task.logs))
        self.assertTrue(any('大招动画结束' in line for line in task.logs))


class InTeamRouteTest(unittest.TestCase):

    def test_phone_mirror_uses_android_hud_instead_of_pc_badges(self):
        from src.task.BaseWWTask import BaseWWTask
        task = object.__new__(BaseWWTask)
        task.touch = SimpleNamespace(is_phone_mirror=True)
        task.is_adb = Mock(return_value=False)
        task.in_team_android = Mock(return_value=(True, 0, 3))
        self.assertEqual(task.in_team(), (True, 0, 3))
        task.in_team_android.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
