"""手机投屏下每日任务的识别修复。

实测手游「活跃行迹」页与 PC 完全不同：
  * 当前活跃度是单独一个数字（如 120），不是 PC 的 "120/100"；
  * 里程碑格子里才有 20/40/60/80/100，不能用 ^\\d+$ 随便取第一个；
  * 左侧页签是纯图标，没有文字可 OCR，PC 的 (0.17,0.12) 会把页面切走；
  * 指南书里用户的「返回」键位可能落在指南书图标上，必须点右上角 X。
"""

import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
os.chdir(WORK)
sys.path.insert(0, WORK)

from src.task.DailyTask import (  # noqa: E402
    ANDROID_ACTIVITY_PAGE_RE, ANDROID_DAILY_POINTS_FREE_RE,
    ANDROID_DAILY_POINTS_RE, BATTLE_PASS_TEXT_RE, CLAIM_TEXT_RE, DailyTask,
)
from src.task.FarmEchoTask import FarmEchoTask  # noqa: E402
from src.task.GardenTask import GardenTask  # noqa: E402
from src.task.NightmareNestTask import NightmareNestTask  # noqa: E402
from src.task.touch_mode import TOUCH_PANEL_CLOSE_CLICK, TouchMode  # noqa: E402


def box(name, x, y):
    return SimpleNamespace(name=name, x=x, y=y, width=60, height=30)


class DailyPointsTest(unittest.TestCase):

    def test_free_number_pattern_excludes_fractions_and_stamina(self):
        self.assertEqual(ANDROID_DAILY_POINTS_FREE_RE.match('120').group(1), '120')
        self.assertIsNone(ANDROID_DAILY_POINTS_FREE_RE.match('0/1'))
        self.assertIsNone(ANDROID_DAILY_POINTS_FREE_RE.match('80/240'))
        # 480 这类超出活跃度上限的数字靠代码里的 <= 200 过滤。

    def test_task_row_progress_is_never_read_as_activity(self):
        """页面上有 4 个任务行显示 "0/1"; 分母限定 100/200 才不会读成活跃度 0。"""
        self.assertIsNone(ANDROID_DAILY_POINTS_RE.search('0/1'))
        self.assertIsNone(ANDROID_DAILY_POINTS_RE.search('0/5'))
        self.assertEqual(ANDROID_DAILY_POINTS_RE.search('60/100').group(1), '60')
        self.assertEqual(ANDROID_DAILY_POINTS_RE.search('120／200').group(1), '120')

    def _fake_task(self, anchors, fractions, free):
        seen = []

        def ocr(x, y, to_x, to_y, match=None, name=None, **kwargs):
            seen.append(name)

            def inside(boxes):
                # 假 OCR 也要遵守请求区域, 否则"窄条优先"的用例会被全页数字污染。
                return [b for b in boxes
                        if x * 2400 <= b.x <= to_x * 2400 and y * 1080 <= b.y <= to_y * 1080]

            if match is ANDROID_ACTIVITY_PAGE_RE:
                return inside(anchors)
            if match is ANDROID_DAILY_POINTS_RE:
                return inside(fractions)
            if match is ANDROID_DAILY_POINTS_FREE_RE:
                return inside(free)
            return []

        return SimpleNamespace(
            ocr=ocr, height=1080, info_set=lambda *a: None,
            sleep=lambda _: None, tr=lambda s: s, seen=seen,
            log_warning=lambda *a: None, log_info=lambda *a: None,
        )

    def test_standalone_points_beat_milestones_near_bottom_label(self):
        task = self._fake_task(
            anchors=[box('活跃度', 356, 118), box('活跃度', 441, 955)],
            fractions=[],
            free=[box('120', 436, 890), box('20', 809, 959), box('40', 1131, 959)],
        )
        self.assertEqual(DailyTask._android_total_daily_points(task), 120)
        self.assertIn('android_daily_points_free', task.seen)

    def test_fraction_layout_still_works(self):
        # 当前值写成 60/100 时按分子取 60; 右侧的 20 是里程碑, 不该被选成当前值。
        task = self._fake_task(
            anchors=[box('活跃度', 441, 955)],
            fractions=[box('60/100', 430, 890)],
            free=[box('20', 1600, 890)],
        )
        self.assertEqual(DailyTask._android_total_daily_points(task), 60)

    def test_unknown_points_are_not_reported_as_zero(self):
        task = self._fake_task(anchors=[], fractions=[], free=[])
        self.assertIsNone(DailyTask._android_total_daily_points(task))
        self.assertTrue(task._daily_points_unknown)


class ActivityTraceTest(unittest.TestCase):

    def test_never_clicks_fixed_coordinate_when_text_is_missing(self):
        clicked = []

        def ocr(*args, **kwargs):
            return []

        task = SimpleNamespace(
            ocr=ocr,
            _android_activity_tab_by_icon=lambda: None,
            click_relative=lambda x, y, **kwargs: clicked.append((x, y)),
            find_android_book_tab=lambda name: None,
            sleep=lambda _: None,
            log_info=lambda *a: None,
            log_debug=lambda *a: None,
            log_warning=lambda *a: None,
            tr=lambda s: s,
        )
        DailyTask._android_open_activity_trace(task, time_out=0)
        self.assertEqual(clicked, [], '找不到 OCR/模板时绝不猜固定坐标 (0.062,0.17)')


    def test_prefers_icon_template_over_text(self):
        clicked = []

        def ocr(*args, **kwargs):
            if kwargs.get('name') == 'android_activity_page':
                return []
            self.fail('图标识别命中时不应再走 OCR')

        task = SimpleNamespace(
            ocr=ocr,
            _android_activity_tab_by_icon=lambda: (150.0, 190.0),
            click=lambda x, y, **kwargs: clicked.append((x, y)),
            log_info=lambda *a: None,
            log_debug=lambda *a: None,
            log_warning=lambda *a: None,
            tr=lambda s: s,
            sleep=lambda _: None,
        )
        DailyTask._android_open_activity_trace(task, time_out=0)
        self.assertEqual(clicked, [(150.0, 190.0)],
                         '识别到的图标要按帧像素点击, 不能再叠校准偏移')


class OcrClickTest(unittest.TestCase):

    def test_phone_ocr_click_uses_recognized_box(self):
        clicked = []
        task = SimpleNamespace(
            ocr=lambda *args, **kwargs: [box('领取', 900, 800)],
            click=lambda item, **kwargs: clicked.append(item),
            log_info=lambda *a: None,
            tr=lambda s: s,
        )
        found = DailyTask._phone_ocr_click(task, CLAIM_TEXT_RE, name='claim')
        self.assertIsNotNone(found)
        self.assertEqual(clicked[0].name, '领取')

    def test_phone_ocr_click_skips_already_claimed_text(self):
        task = SimpleNamespace(
            ocr=lambda *args, **kwargs: [box('已领取', 900, 800)],
            click=lambda *a, **kw: self.fail('不应点击已领取'),
            log_info=lambda *a: None,
            tr=lambda s: s,
        )
        from src.task.DailyTask import CLAIMED_TEXT_RE
        self.assertIsNone(DailyTask._phone_ocr_click(
            task, CLAIM_TEXT_RE, exclude=CLAIMED_TEXT_RE))

    def test_claim_daily_phone_mirror_never_uses_pc_coordinates(self):
        clicked = []
        task = SimpleNamespace(
            info_set=lambda *a: None,
            openF2Book=lambda name: None,
            touch=SimpleNamespace(is_phone_mirror=True, close_panel=lambda **kw: None),
            log_info=lambda *a: None,
            tr=lambda s: s,
            ensure_main=lambda **kw: None,
            click=lambda *a, **kw: clicked.append(a),
            _android_open_activity_trace=lambda *a, **kw: True,
        )
        task._phone_ocr_click = Mock(side_effect=[box('领取', 900, 800), None])
        DailyTask.claim_daily(task)
        self.assertEqual(clicked, [], '手机端每日奖励必须走 OCR，不能点 0.930/0.882')

    def test_open_battle_pass_phone_mirror_uses_ocr_when_uncalibrated(self):
        clicked = []
        task = SimpleNamespace(
            touch=SimpleNamespace(is_phone_mirror=True, mapped_key=lambda key: None),
            log_info=lambda *a: None,
            log_debug=lambda *a: None,
            tr=lambda s: s,
            is_browser=lambda: False,
            back=lambda **kw: None,
            phone_ui_icon_click=lambda *a, **kw: False,
            click_relative=lambda *a, **kw: clicked.append(a),
        )
        ocr = Mock(return_value=box('先约电台', 800, 100))
        task._phone_ocr_click = ocr
        task._battle_pass_opened = Mock(return_value=True)
        self.assertTrue(DailyTask._open_battle_pass(task))
        ocr.assert_called_once()
        self.assertEqual(clicked, [])


class WrongClickFixTest(unittest.TestCase):

    def test_garden_phone_uses_activity_trace_icon_and_ocr(self):
        clicked = []
        task = object.__new__(GardenTask)
        task.touch = SimpleNamespace(is_phone_mirror=True)
        task.ensure_main = Mock()
        task.open_touch_book = Mock(return_value=True)
        task.phone_ui_icon_click = Mock(return_value=True)
        task.ocr = Mock(return_value=[box('周度游历', 500, 160)])
        task.click = lambda item, **kwargs: clicked.append(item)
        task.log_warning = Mock()
        task.log_info = Mock()
        task.tr = lambda s: s
        self.assertTrue(GardenTask.open_garden_weekly_page(task))
        task.phone_ui_icon_click.assert_called_once_with('activity_trace', after_sleep=1.5)
        self.assertEqual([item.name for item in clicked], ['周度游历'])
        task.ocr = Mock(return_value=[box('幻梦游园', 400, 500)])
        self.assertTrue(GardenTask._phone_click_garden_card(task))
        self.assertEqual(clicked[-1].name, '幻梦游园')

    def test_garden_completed_checks_bottom_progress_region(self):
        task = object.__new__(GardenTask)
        task.touch = SimpleNamespace(is_phone_mirror=True)
        task.ocr = Mock(side_effect=[[], [box('6000', 300, 900)]])
        task.log_info = Mock()
        task.tr = lambda s: s
        self.assertTrue(GardenTask.is_weekly_garden_completed(task))
        self.assertEqual(task.ocr.call_count, 2)
        self.assertGreaterEqual(task.ocr.call_args_list[0].args[1], 0.65)

    def test_garden_phone_clicks_next_day_by_ocr(self):
        clicked = []
        task = object.__new__(GardenTask)
        task.touch = SimpleNamespace(is_phone_mirror=True)
        task.ocr = Mock(return_value=[box('进入下一天', 800, 600)])
        task.click = lambda item, **kwargs: clicked.append(item)
        task.tr = lambda s: s
        self.assertTrue(GardenTask._phone_click_next_day(task))
        self.assertEqual([item.name for item in clicked], ['进入下一天'])

    def test_garden_phone_clicks_pick_confirm_by_ocr(self):
        clicked = []
        task = object.__new__(GardenTask)
        task.touch = SimpleNamespace(is_phone_mirror=True)
        task.ocr = Mock(return_value=[box('确认', 900, 800)])
        task.click = lambda item, **kwargs: clicked.append(item)
        task.sleep = Mock()
        task.tr = lambda s: s
        self.assertTrue(GardenTask._phone_click_pick_confirm(task))
        self.assertEqual([item.name for item in clicked], ['确认'])

    def test_garden_phone_selects_blessing_before_start(self):
        clicked = []
        task = object.__new__(GardenTask)
        task.ocr = Mock(side_effect=[
            [box('选择祝福', 900, 700)],
            [box('祝福·幻梦机遇', 500, 300)],
            [box('确认', 1000, 800)],
            [box('确认', 700, 500)],
            [box('开始游戏', 1200, 900)],
        ])
        task.click = lambda item, **kwargs: clicked.append(item)
        task.tr = lambda s: s
        self.assertTrue(GardenTask._phone_prepare_garden_start(task))
        self.assertEqual([item.name for item in clicked],
                         ['选择祝福', '祝福·幻梦机遇', '确认', '确认', '开始游戏'])

    def test_garden_points_exact_ignores_card_range(self):
        self.assertIsNone(GardenTask.GARDEN_POINTS_EXACT_RE.match('3000-6000'))
        self.assertIsNotNone(GardenTask.GARDEN_POINTS_EXACT_RE.match('6000'))
        self.assertIsNotNone(GardenTask.GARDEN_POINTS_EXACT_RE.match('已达到上限'))

    def test_garden_phone_does_not_click_pc_fixed_positions(self):
        task = object.__new__(GardenTask)
        task.touch = SimpleNamespace(is_phone_mirror=True)
        task.ensure_main = Mock()
        task.open_touch_book = Mock(return_value=True)
        task.phone_ui_icon_click = Mock(return_value=True)
        task.ocr = Mock(return_value=[])
        task.click = Mock()
        task.log_warning = Mock()
        task.tr = lambda s: s
        self.assertFalse(GardenTask.open_garden_weekly_page(task))
        task.click.assert_not_called()

    def test_farm_echo_phone_never_falls_back_to_pc_challenge_coordinate(self):
        task = object.__new__(FarmEchoTask)
        task.touch = SimpleNamespace(is_phone_mirror=True)
        task.find_one = Mock(return_value=None)
        task._phone_ocr_click = Mock(return_value=False)
        task.ocr = Mock(return_value=[])
        task.sleep = Mock()
        task.click = Mock()
        task.log_warning = Mock()
        task.tr = lambda s: s
        FarmEchoTask.click_solo_challenge(task)
        task.click.assert_not_called()

    def test_nightmare_phone_scroll_uses_swipe_not_scrollbar(self):
        task = object.__new__(NightmareNestTask)
        task.touch = SimpleNamespace(is_phone_mirror=True)
        task.open_boss_book = Mock()
        task.find_book_proceed_texts = Mock(return_value=[box('前往', 100, 100)])
        task.swipe_relative = Mock(return_value=True)
        task.click = Mock()
        task.log_info = Mock()
        task.tr = lambda s: s
        NightmareNestTask.go_nightmare_scroll(task)
        task.swipe_relative.assert_called_once()
        task.click.assert_not_called()


class ClosePanelTest(unittest.TestCase):

    def test_phone_mirror_closes_book_by_fixed_x(self):
        clicked = []

        class MirrorTouch(TouchMode):
            @property
            def is_phone_mirror(self):
                return True

        task = SimpleNamespace(
            click_relative=lambda x, y, **kwargs: clicked.append((x, y)),
        )
        self.assertTrue(MirrorTouch(task).close_panel())
        self.assertIn(TOUCH_PANEL_CLOSE_CLICK, clicked)

    def test_other_devices_do_not_click_fixed_x(self):
        clicked = []

        class OtherTouch(TouchMode):
            @property
            def is_phone_mirror(self):
                return False

        task = SimpleNamespace(
            click_relative=lambda x, y, **kwargs: clicked.append((x, y)),
        )
        self.assertFalse(OtherTouch(task).close_panel())
        self.assertEqual(clicked, [])


if __name__ == '__main__':
    unittest.main()
