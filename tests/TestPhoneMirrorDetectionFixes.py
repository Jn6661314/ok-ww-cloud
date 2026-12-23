# -*- coding: utf-8 -*-
"""2026-12-15 手机投屏识别/点击修复的回归测试。

覆盖三处实机日志暴露的问题:
  1. 编队头像标定偏低 40~55px, 搜索框擦不到头像 -> 只认出 2 个头像;
  2. 索拉指南类别图标低置信匹配把「每日」点到下面几行 -> 领取坐标全错;
  3. 每日任务用 PC 固定坐标领邮件, 在手机画面上误点 -> ensure_main 超时。
"""
import importlib.util
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
WORK = os.environ.get('OKWW_WORK', r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
os.chdir(WORK)
sys.path.insert(0, str(WORK))


def load_from_repo(relative, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bwt = load_from_repo('src/task/BaseWWTask.py', '_base_ww_task_detection_fixes_test')
dt = load_from_repo('src/task/DailyTask.py', '_daily_task_detection_fixes_test')


def make_book_task():
    task = bwt.BaseWWTask.__new__(bwt.BaseWWTask)
    task._executor = SimpleNamespace(
        nullable_frame=lambda: np.zeros((1080, 2416, 3), dtype=np.uint8))
    task.get_feature_template = Mock(
        return_value=np.ones((30, 30, 3), dtype=np.uint8))
    task.log_debug = Mock()
    return task


class TeamSlotCalibrationTest(unittest.TestCase):

    def test_first_candidate_matches_2026_12_15_measurement(self):
        """实机最大化投屏窗里头像中心落在 y≈259/395/531(1080 帧)。"""
        y = bwt.ANDROID_CHAR_SLOT_CENTER_Y
        self.assertEqual(len(y), 3)
        for measured, current in zip((259 / 1080, 395 / 1080, 531 / 1080), y):
            self.assertLess(abs(measured - current), 0.012)
        # 新标定必须排第一, 否则识别会优先用旧值继续擦边。
        self.assertEqual(bwt.ANDROID_CHAR_SLOT_Y_CANDIDATES[0], tuple(y))

    def test_x_candidate_prefers_measured_value(self):
        """实机抓帧: 0.909 正对头像, 0.880 偏左 73px 超出搜索框。"""
        self.assertEqual(bwt.ANDROID_CHAR_CENTER_X_CANDIDATES[0], 0.909)


class BookTabPositionTest(unittest.TestCase):

    def test_low_confidence_hit_on_wrong_row_is_rejected(self):
        """quest 的 IoU=0.44 曾命中 y=717(实际是下面几行), 必须判为没找到。"""
        task = make_book_task()
        with patch.object(bwt.android_book, 'find_book_tab',
                          return_value=(1200, 717, 28, 33, 0.44)):
            self.assertIsNone(task.find_android_book_tab('gray_book_quest'))

    def test_hit_at_expected_row_is_kept(self):
        task = make_book_task()
        with patch.object(bwt.android_book, 'find_book_tab',
                          return_value=(1200, 259, 28, 33, 0.44)):
            hit = task.find_android_book_tab('gray_book_quest')
        self.assertIsNotNone(hit)
        self.assertEqual(hit.name, 'gray_book_quest')


class ClaimMailClickTest(unittest.TestCase):

    def _task(self, is_adb):
        task = bwt.BaseWWTask.__new__(bwt.BaseWWTask)
        executor = Mock()
        executor.method.width, executor.method.height = 1920, 1080
        executor.device_manager.supported_ratio = 16 / 9
        task._executor = executor
        task.is_adb = Mock(return_value=is_adb)
        # 取色/OCR 都按"信封命中 + 全部领取按钮亮"给值，只留点击路径本身待验证
        task.calculate_color_percentage = Mock(return_value=1.0)
        task.ocr = Mock(return_value=[Mock(name='全部领取')])
        task.in_team_and_world = Mock(return_value=True)
        task.info_set = Mock()
        task.log_info = Mock()
        task.back = Mock()
        task.click = Mock()
        task.ensure_main = Mock()
        return task

    def test_phone_mirror_does_not_blind_click_pc_positions(self):
        task = self._task(True)
        task.claim_mail()
        task.click.assert_not_called()
        task.back.assert_not_called()
        task.ensure_main.assert_not_called()

    def test_pc_keeps_original_flow(self):
        task = self._task(False)
        task.claim_mail()
        task.back.assert_called_once()
        self.assertEqual(task.click.call_count, 2)
        task.ensure_main.assert_called_once()

    def test_daily_task_override_also_skips_on_phone_mirror(self):
        task = self._task(True)
        dt.DailyTask.claim_mail(task)
        task.click.assert_not_called()


class RevealIdentityTest(unittest.TestCase):
    """自动识别不能靠单帧结果锁死编队（实机误认出 hiyuki2/chisa/jinhsi）。"""

    def make_task(self, reads):
        task = bwt.BaseWWTask.__new__(bwt.BaseWWTask)
        task.touch = SimpleNamespace(is_phone_mirror=True)
        task.android_config = {}
        task._android_reveal_done = False
        task._android_team_lock = None
        task._android_detect_last_error = ''
        task._android_visible_team_portraits = Mock(side_effect=reads)
        task.send_key = Mock()
        task.next_frame = Mock()
        task.log_info = Mock()
        task.log_debug = Mock()
        task.log_warning = Mock()
        task._set_android_detect_error = Mock()
        return task

    def test_reveal_returns_candidate_without_locking(self):
        task = self.make_task([('A', 'B', None), ('B', None, 'C'), ('B', None, 'C')])
        with patch('src.phone_mirror_keymap.lookup', return_value='1'):
            identity = task.android_detect_team_identity_reveal()
        self.assertEqual(identity, ('B', 'A', 'C'))
        self.assertIsNone(task._android_team_lock,
                          'reveal 单帧结果不能直接锁定编队')

    def test_inconsistent_confirm_rejects_candidate(self):
        task = self.make_task([('A', 'B', None), ('B', None, 'C'),
                               ('X', 'B', 'C')])
        with patch('src.phone_mirror_keymap.lookup', return_value='1'):
            identity = task.android_detect_team_identity_reveal()
        self.assertIsNone(identity)
        task._set_android_detect_error.assert_called()


class AutoLocateMarginTest(unittest.TestCase):
    """低清投屏下多个角色模板分数接近，不能把相似头像认成别人。"""

    def test_close_top_two_scores_reject_that_slot(self):
        from src.char.CharFactory import char_names

        task = bwt.BaseWWTask.__new__(bwt.BaseWWTask)
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        task._android_detect_frame = Mock(return_value=frame)
        task.android_team_bar_snapshot = Mock(return_value=(frame, []))

        candidates = {
            'char_jiyan': (1750, 260, 0.75),
            'char_rover': (1750, 260, 0.73),   # 与第一名差 0.02 < 门槛
            'char_chisa': (1750, 400, 0.80),
        }

        def fake_find_one(name, **kwargs):
            key = str(getattr(name, 'value', name))
            if key not in candidates:
                return None
            x, y, confidence = candidates[key]
            return SimpleNamespace(x=x - 20, y=y - 20, width=40, height=40,
                                   confidence=confidence, name=name)

        task.find_one = Mock(side_effect=fake_find_one)
        self.assertIsNone(task.android_team_bar_auto_locate())

    def test_clear_winner_keeps_slot(self):
        from src.char.CharFactory import char_names

        task = bwt.BaseWWTask.__new__(bwt.BaseWWTask)
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        task._android_detect_frame = Mock(return_value=frame)
        task.android_team_bar_snapshot = Mock(return_value=(frame, []))

        candidates = {
            'char_lupa': (1750, 260, 0.82),
            'char_jiyan': (1750, 260, 0.70),   # 差 0.12，接受
            'char_chisa': (1750, 400, 0.80),
        }

        def fake_find_one(name, **kwargs):
            key = str(getattr(name, 'value', name))
            if key not in candidates:
                return None
            x, y, confidence = candidates[key]
            return SimpleNamespace(x=x - 20, y=y - 20, width=40, height=40,
                                   confidence=confidence, name=name)

        task.find_one = Mock(side_effect=fake_find_one)
        slots = task.android_team_bar_auto_locate()
        self.assertIsNotNone(slots)
        self.assertEqual([str(getattr(s[2], 'value', s[2])) for s in slots],
                         ['char_lupa', 'char_chisa'])


class TravelButtonOcrFallbackTest(unittest.TestCase):

    def test_wider_search_box_is_tried_after_original(self):
        task = bwt.BaseWWTask.__new__(bwt.BaseWWTask)
        expected = SimpleNamespace(name='快速旅行')
        task.ocr = Mock(side_effect=[[], [expected]])
        task.log_debug = Mock()

        found = task.find_travel_button_by_ocr()

        self.assertIs(found, expected)
        self.assertEqual(task.ocr.call_count, 2)
        self.assertEqual(tuple(task.ocr.call_args_list[0].args),
                         bwt.TRAVEL_BUTTON_SEARCH_BOX)
        self.assertEqual(tuple(task.ocr.call_args_list[1].args),
                         bwt.TRAVEL_BUTTON_SEARCH_BOX_WIDE)


class PhoneMirrorTargetLockTest(unittest.TestCase):

    def _task_with_lock(self):
        from src.combat.CombatCheck import CombatCheck
        task = CombatCheck.__new__(CombatCheck)
        task.touch = SimpleNamespace(is_phone_mirror=True)
        template = cv2.imread(os.path.join(WORK, 'assets', 'phone_ui', 'phone_target_lock.png'))
        self.assertIsNotNone(template)
        frame = np.full((900, 1600, 3), 128, dtype=np.uint8)
        frame[400:400 + template.shape[0], 700:700 + template.shape[1]] = template
        task._executor = SimpleNamespace(
            frame=frame,
            device_manager=SimpleNamespace(get_preferred_device=lambda: None))
        return task

    def test_existing_lock_marker_counts_as_target(self):
        task = self._task_with_lock()
        self.assertTrue(task.has_target())

    def test_existing_lock_marker_does_not_tap_target_again(self):
        task = self._task_with_lock()
        task.tap_target = Mock()
        task.target_enemy_time_out = 3
        self.assertTrue(task.target_enemy(wait=True))
        task.tap_target.assert_not_called()


class PhoneMirrorAutoPickTest(unittest.TestCase):

    def test_uses_ocr_touch_for_absorb_without_scene_gate(self):
        from src.task.AutoPickTask import AutoPickTask
        task = AutoPickTask.__new__(AutoPickTask)
        task.touch = SimpleNamespace(is_phone_mirror=True)
        task.config = {'Pick Up White List': ['吸收', 'Absorb']}
        task.scene = Mock()
        combat = SimpleNamespace(check_abyss_start=Mock(return_value=False))
        task.get_task_by_class = Mock(return_value=combat)
        task.ocr = Mock(return_value=[SimpleNamespace(y=10)])
        task.click_box = Mock()
        task.log_debug = Mock()
        self.assertTrue(task.run())
        task.scene.in_team.assert_not_called()
        task.click_box.assert_called_once()
        combat.check_abyss_start.assert_any_call(True)


if __name__ == '__main__':
    unittest.main()
