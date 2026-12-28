# -*- coding: utf-8 -*-
"""v1.10.35: 拾取 OCR 反色兜底 + 移动画面稳定等待。"""
import os
import re
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

WORK = os.environ.get('OKWW_WORK', os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if os.path.isdir(WORK) and os.path.abspath(os.getcwd()) != os.path.abspath(WORK):
    os.chdir(WORK)
if WORK not in sys.path:
    sys.path.insert(0, WORK)

from ok import Box  # noqa: E402
from src.combat.CombatCheck import _invert_for_ocr  # noqa: E402
from src.task.AutoPickTask import AutoPickTask  # noqa: E402
from src.task.BaseWWTask import BaseWWTask, invert_for_ocr  # noqa: E402
from src.task.FarmEchoTask import FarmEchoTask  # noqa: E402


class PickupOcrInvertTest(unittest.TestCase):

    def test_invert_helper_shared_with_boss_ocr(self):
        self.assertIs(_invert_for_ocr, invert_for_ocr)
        img = np.full((2, 2, 3), 10, dtype=np.uint8)
        self.assertEqual(int(invert_for_ocr(img)[0, 0, 0]), 245)
        self.assertIsNone(invert_for_ocr(None))

    def test_first_hit_does_not_run_inverted_ocr(self):
        task = object.__new__(BaseWWTask)
        hit = [Box(0, 0, 20, 10, name='吸收')]
        task.ocr = Mock(return_value=hit)
        task.log_debug = Mock()
        self.assertEqual(task.ocr_match_with_invert(0, 0, 1, 1, match='吸收', name='pickup'), hit)
        task.ocr.assert_called_once()
        self.assertNotIn('frame_processor', task.ocr.call_args.kwargs)

    def test_miss_falls_back_to_inverted_ocr(self):
        task = object.__new__(BaseWWTask)
        hit = [Box(0, 0, 20, 10, name='Absorb')]
        task.ocr = Mock(side_effect=[[], hit])
        task.log_debug = Mock()
        self.assertEqual(task.ocr_match_with_invert(0, 0, 1, 1, match='Absorb', name='pickup'), hit)
        self.assertEqual(task.ocr.call_count, 2)
        self.assertIs(task.ocr.call_args_list[1].kwargs['frame_processor'], invert_for_ocr)
        self.assertIn('反色兜底命中', task.log_debug.call_args.args[0])

    def test_phone_mirror_find_f_with_text_uses_target_and_invert(self):
        task = object.__new__(BaseWWTask)
        task.touch = SimpleNamespace(is_phone_mirror=True)
        task.wait_screen_stable = Mock()
        box = Box(100, 40, 80, 20, name='吸收')
        task.ocr = Mock(side_effect=[[], [box]])
        task.click_box = Mock()
        task.log_info = Mock()
        task.log_debug = Mock()
        target = re.compile(r'(吸收|Absorb)')
        self.assertEqual(task.find_f_with_text(target_text=target), box)
        task.wait_screen_stable.assert_called_once()
        self.assertEqual(task.ocr.call_args_list[0].kwargs['match'], target)
        self.assertIs(task.ocr.call_args_list[1].kwargs['frame_processor'], invert_for_ocr)
        task.click_box.assert_called_once_with(box, after_sleep=0.6)

    def test_pc_f_text_falls_back_to_invert(self):
        class _PcTask(BaseWWTask):
            f_search_box = Box(400, 300, 200, 200)

        task = object.__new__(_PcTask)
        task.touch = SimpleNamespace(is_phone_mirror=False)
        f = Box(500, 400, 30, 30, name='pick_up_f_hcenter_vcenter')
        task.find_one = Mock(return_value=f)
        task.calculate_color_percentage = Mock(return_value=1.0)
        task.ocr = Mock(side_effect=[[], [Box(0, 0, 20, 10, name='吸收')]])
        task.log_debug = Mock()
        self.assertEqual(task.find_f_with_text(target_text=re.compile('吸收')), f)
        self.assertEqual(task.ocr.call_count, 2)
        self.assertIs(task.ocr.call_args_list[1].kwargs['frame_processor'], invert_for_ocr)

    def test_auto_pick_phone_mirror_uses_invert_fallback(self):
        task = object.__new__(AutoPickTask)
        task.touch = SimpleNamespace(is_phone_mirror=True)
        task.config = {'Pick Up White List': ['吸收', 'Absorb']}
        task.scene = Mock()
        combat = SimpleNamespace(check_abyss_start=Mock(return_value=False))
        task.get_task_by_class = Mock(return_value=combat)
        hit = SimpleNamespace(y=10)
        task.ocr = Mock(side_effect=[[], [hit]])
        task.click_box = Mock()
        task.log_debug = Mock()
        self.assertTrue(task.run())
        self.assertEqual(task.ocr.call_count, 2)
        self.assertIs(task.ocr.call_args_list[1].kwargs['frame_processor'], invert_for_ocr)
        task.click_box.assert_called_once_with(hit, after_sleep=0.6)


class PickupMovementStabilityTest(unittest.TestCase):

    def test_wait_screen_stable_grabs_new_frames_until_unchanged(self):
        task = object.__new__(BaseWWTask)
        moving_a = np.zeros((36, 64, 3), dtype=np.uint8)
        moving_a[:, :32] = 255
        moving_b = np.zeros((36, 64, 3), dtype=np.uint8)
        moving_b[:, 32:] = 255
        still = np.zeros((36, 64, 3), dtype=np.uint8)
        task.next_frame = Mock(side_effect=[moving_a, moving_b, still, still])
        task.sleep = Mock()
        task.wait_screen_stable(max_wait=2.0)
        self.assertEqual(task.next_frame.call_count, 4)
        self.assertEqual(task.sleep.call_count, 3)

    def test_phone_walk_pulses_key_and_waits_for_stable_frame(self):
        task = object.__new__(BaseWWTask)
        task.touch = SimpleNamespace(is_phone_mirror=True)
        task.tr = str
        task.find_f_with_text = Mock(side_effect=[False, True])
        task.in_combat = Mock(return_value=False)
        task.send_key = Mock()
        task.send_key_down = Mock()
        task.wait_screen_stable = Mock()
        self.assertTrue(task.send_key_and_wait_f('w', True, 3, target_text='吸收'))
        task.send_key.assert_called_once_with('w', down_time=0.18, after_sleep=0.25)
        task.wait_screen_stable.assert_called_once_with(max_wait=0.25)
        task.send_key_down.assert_not_called()

    def test_pick_echo_phone_mirror_settles_before_ocr_and_after_step(self):
        task = object.__new__(FarmEchoTask)
        task.absorb_echo_text = Mock(return_value=re.compile('吸收'))
        state = {'found': False, 'calls': 0}

        def find_f_with_text(target_text=None):
            state['calls'] += 1
            return state['found']

        def send_key(key, down_time=0.12, after_sleep=0.2):
            state['found'] = True

        task.find_f_with_text = find_f_with_text
        task.send_key = Mock(side_effect=send_key)
        task.wait_screen_stable = Mock()
        task.sleep = Mock()
        task.log_info = Mock()
        task.log_debug = Mock()
        self.assertTrue(task.pick_echo_phone_mirror(time_out=2))
        self.assertGreaterEqual(task.wait_screen_stable.call_count, 2)
        task.send_key.assert_called_once_with('w', down_time=0.12, after_sleep=0.3)


if __name__ == '__main__':
    unittest.main()
