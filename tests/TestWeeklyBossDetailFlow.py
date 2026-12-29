import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ok import Box
from src.task.BaseWWTask import BaseWWTask
from src.task.FarmEchoTask import FarmEchoTask


class TestWeeklyBossDetailFlow(unittest.TestCase):
    def test_touch_portrait_weekly_uses_detail_page_flow(self):
        task = FarmEchoTask.__new__(FarmEchoTask)
        task.config = {
            'Teleport to Boss': 'Weekly Challenge',
            'Which Weekly Boss to Teleport': 4,
            'Boss Level': '80',
        }
        task._portrait_target = ('Weekly Challenge', 4, '虚妄诞生之种', None)
        task.touch = SimpleNamespace(is_touch=True, is_phone_mirror=True)
        task.total_weekly_number = 12
        task.total_boss_number = 25
        task.nightmare_structure = [5, 10]
        task._skip_book_level_select = False
        for name in ('ensure_main', 'info_set', 'openF2Book', 'open_boss_book', 'click',
                     'click_configured_boss_level', 'click_solo_challenge', 'click_team_challenge',
                     'wait_in_team_and_world', 'wait_click_travel', 'sleep', 'draw_boxes',
                     '_phone_wait_and_click_start_challenge', 'log_info'):
            setattr(task, name, Mock())
        task._is_phone_mirror = lambda: True
        task._finish_touch_book_target = Mock(side_effect=lambda: (
            setattr(task, '_book_challenge_level_selected', True), True)[1])
        row = Box(1700, 500, 160, 60)
        with patch('src.task.FarmEchoTask.boss_picker.BossRows.select', return_value=row):
            self.assertTrue(task.teleport_to_configured_boss())
        task._finish_touch_book_target.assert_called_once()
        task.click_configured_boss_level.assert_not_called()
        task.click_solo_challenge.assert_not_called()
        task.click_team_challenge.assert_called_once()

    def test_finish_touch_book_target_runs_level_select_and_returns_on_team(self):
        task = FarmEchoTask.__new__(FarmEchoTask)
        task._skip_book_level_select = False
        task.select_book_challenge_level = Mock(return_value=True)
        task.wait_until = Mock(return_value=True)
        task.ocr_contains = Mock(return_value=False)
        task.log_info = Mock()
        task.tr = str
        with patch('src.task.FarmEchoTask.team_page_visible', return_value=True):
            self.assertTrue(task._finish_touch_book_target())
        task.select_book_challenge_level.assert_called_once()
        task.wait_until.assert_called_once()

    def test_select_level_and_solo_clicks_both_and_marks_handled(self):
        task = FarmEchoTask.__new__(FarmEchoTask)
        task.touch = SimpleNamespace(is_phone_mirror=False)
        task.config = {'Boss Level': '80'}
        level80 = Box(50, 200, 40, 20, name='推荐等级 80')
        level90 = Box(50, 260, 40, 20, name='推荐等级 90')
        solo = Box(1600, 900, 160, 50, name='单人挑战')
        task.book_level_boxes = Mock(return_value=[(80, level80), (90, level90)])
        task.find_book_text = Mock(return_value=solo)
        task.ocr_contains = Mock(return_value=False)
        task.click = Mock()
        task.wait_click_skip_dialog_confirm = Mock()
        task.log_info = Mock()
        task.tr = str
        self.assertTrue(task.select_book_challenge_level(time_out=0.1))
        self.assertTrue(task._book_challenge_level_selected)
        self.assertEqual(task.click.call_args_list[0].args[0], level90)
        self.assertEqual(task.click.call_args_list[1].args[0], solo)
        task.wait_click_skip_dialog_confirm.assert_called_once()

    def test_select_level_picks_configured_level_on_phone_mirror(self):
        task = FarmEchoTask.__new__(FarmEchoTask)
        task.touch = SimpleNamespace(is_phone_mirror=True)
        task.config = {'Boss Level': '80'}
        level80 = Box(50, 200, 40, 20, name='推荐等级 80')
        level90 = Box(50, 260, 40, 20, name='推荐等级 90')
        solo = Box(1600, 900, 160, 50, name='单人挑战')
        task.book_level_boxes = Mock(return_value=[(80, level80), (90, level90)])
        task.find_book_text = Mock(return_value=solo)
        task.ocr_contains = Mock(return_value=False)
        task.click = Mock()
        task.wait_click_skip_dialog_confirm = Mock()
        task.log_info = Mock()
        task.tr = str
        self.assertTrue(task.select_book_challenge_level(time_out=0.1))
        self.assertEqual(task.click.call_args_list[0].args[0], level80)

    def test_book_level_boxes_accepts_plain_numbers_and_lv_prefix(self):
        task = SimpleNamespace(
            touch=SimpleNamespace(is_touch=False, is_phone_mirror=True),
            debug=False,
            log_debug=Mock(),
            ocr=Mock(return_value=[
                Box(10, 10, 80, 20, name='推荐等级 80'),
                Box(10, 40, 30, 20, name='90'),
                Box(10, 70, 50, 20, name='Lv.100'),
                Box(10, 100, 80, 20, name='生命值 3000'),
            ]),
        )
        levels = BaseWWTask.book_level_boxes(task)
        self.assertEqual([level for level, _ in levels], [80, 90, 100])

    def test_configured_boss_level_accepts_prefixed_level_text(self):
        task = FarmEchoTask.__new__(FarmEchoTask)
        task.config = {'Boss Level': '80'}
        task._is_phone_mirror = lambda: False
        task.tr = str
        task.wait_ocr = Mock(return_value=Box(20, 300, 80, 20, name='推荐等级 80'))
        task.click_box = Mock()
        task.click_configured_boss_level()
        regex = task.wait_ocr.call_args.kwargs['match']
        self.assertTrue(regex.match('推荐等级 80'))
        self.assertTrue(regex.match('80级'))
        self.assertTrue(regex.match('Lv.80'))
        self.assertFalse(regex.match('Lv.90'))
        self.assertFalse(regex.match('生命值 3000'))
        task.click_box.assert_called_once()

    def test_wait_book_destination_handles_detail_page_on_pc(self):
        task = FarmEchoTask.__new__(FarmEchoTask)
        task._early_travel_confirm = Mock(return_value=None)
        task.find_one = Mock(return_value=None)
        task._on_book_detail_page = Mock(return_value=True)
        task.select_book_challenge_level = Mock(return_value=True)
        task.wait_click_skip_dialog_confirm = Mock()
        task.wait_until = Mock(return_value=True)
        task.ocr_contains = Mock(return_value=True)
        task.log_info = Mock()
        task.tr = str
        task.sleep = Mock()
        with patch('src.task.FarmEchoTask.team_page_visible', return_value=True):
            self.assertTrue(task._wait_book_destination_with_detail(4, None))
        task.select_book_challenge_level.assert_called_once()
        task.wait_click_skip_dialog_confirm.assert_called_once()


if __name__ == '__main__':
    unittest.main()
