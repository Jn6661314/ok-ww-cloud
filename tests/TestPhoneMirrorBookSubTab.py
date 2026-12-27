# -*- coding: utf-8 -*-
"""手机投屏每日任务「无音区」子分类点击位置修复。

真实日志 2026-12-02 11:48:44(NectarLink 投屏, 2378x1080 归一化帧):
  TacetTask:left_click wuyin (461, 788) -> can't find boss_proceed
  -> Daily Task exception stopped
根因: PC 端 open_boss_book('wuyin') 写死 (0.17, 0.62), 移动端书页布局不同,
点偏后进不了无音区列表。项目里本来就有 book_wuyin 模板却从没用上。
修复: 触屏端优先用模板(NCC + 笔画 IoU)定位子分类图标并点它; 认不出来才回退
固定坐标; PC/云游戏行为完全不变。
"""
import importlib.util
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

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


bwt = load_from_repo('src/task/BaseWWTask.py', '_base_ww_task_book_subtab_test')
HIT = SimpleNamespace(x=210, y=500, width=63, height=70, confidence=0.9, name='book_wuyin')


def make_task(is_touch=True):
    task = bwt.BaseWWTask.__new__(bwt.BaseWWTask)
    task.touch = SimpleNamespace(is_touch=is_touch)
    task.sleep = Mock()
    task.log_info = Mock()
    task.log_debug = Mock()
    task.log_warning = Mock()
    task.click = Mock()
    task.tr = lambda text: text
    task.box_of_screen = Mock(side_effect=lambda *a, **k: object())
    task.click_box = Mock()
    task.click_relative = Mock()
    # 默认让 OCR 等待立刻失败, 各用例按需覆盖成命中框
    task.wait_until = Mock(return_value=None)
    # 不要在这里替掉 find_book_sub_tab: 下面两项测试要直接验证真实定位逻辑。
    return task


class BookSubTabTest(unittest.TestCase):

    def test_touch_uses_template_position(self):
        """触屏下认出无音区图标 -> 点图标, 不再用 PC 写死坐标。"""
        task = make_task(is_touch=True)
        task.find_book_sub_tab = Mock(return_value=HIT)
        task.open_boss_book('wuyin')
        task.click_box.assert_called_once()
        self.assertIs(task.click_box.call_args.args[0], HIT)
        task.click_relative.assert_not_called()

    def test_touch_uses_ocr_label(self):
        """触屏下 OCR 认出「无音清剿」-> 直接点文字框, 不用模板也不用固定坐标。"""
        task = make_task(is_touch=True)
        task.find_book_sub_tab = Mock(return_value=None)
        task.wait_until = Mock(return_value=HIT)
        task.open_boss_book('wuyin')
        task.click_box.assert_called_once()
        self.assertIs(task.click_box.call_args.args[0], HIT)
        task.click_relative.assert_not_called()

    def test_touch_ocr_miss_then_template(self):
        """OCR 认不出文字 -> 退回模板定位, 仍不点固定坐标。"""
        task = make_task(is_touch=True)
        task.wait_until = Mock(return_value=None)
        task.find_book_sub_tab = Mock(return_value=HIT)
        task.open_boss_book('wuyin')
        task.click_box.assert_called_once()
        task.click_relative.assert_not_called()

    def test_pc_never_uses_template(self):
        """PC/云游戏不走触屏分支, 行为与老版本一致。"""
        task = make_task(is_touch=False)
        task.find_book_sub_tab = Mock(return_value=None)
        task.open_boss_book('wuyin')
        task.find_book_sub_tab.assert_not_called()
        task.click_relative.assert_called_once()
        self.assertEqual(task.click_relative.call_args.args[:2], (0.24, 0.73))

    def test_find_book_sub_tab_ncc_hit(self):
        """NCC 命中就直接返回那个框。"""
        task = make_task(is_touch=True)
        task.find_one = Mock(return_value=HIT)
        found = task.find_book_sub_tab('wuyin')
        self.assertIs(found, HIT)
        task.find_one.assert_called_once()

    def test_find_book_sub_tab_stroke_iou_fallback(self):
        """NCC 认不出(PC 模板在移动端常命中空白) -> 笔画 IoU 兜底。"""
        task = make_task(is_touch=True)
        task.find_one = Mock(return_value=None)
        # BaseTask.executor 是只读 property, 底层字段是 _executor。
        task._executor = SimpleNamespace(nullable_frame=Mock(
            return_value=np.full((1080, 2378, 3), 30, dtype=np.uint8)))
        tpl = np.full((70, 63, 3), 200, dtype=np.uint8)
        task.get_feature_template = Mock(return_value=tpl)
        # 让笔画掩码在搜索区里出现真实笔画, 否则 _best_match 全 0
        with patch.object(bwt.android_book, 'stroke_mask',
                          side_effect=lambda img: np.ones(img.shape[:2], dtype=np.uint8)), \
                patch.object(bwt.android_book, '_template_variants',
                             side_effect=lambda t: [np.ones((10, 9), dtype=np.uint8)]), \
                patch.object(bwt.android_book, '_best_match',
                             side_effect=lambda screen, tpl_: (0.8, (5, 5), 10, 9)):
            found = task.find_book_sub_tab('wuyin')
        self.assertIsNotNone(found)
        self.assertEqual(found.name, 'book_wuyin')
        self.assertGreaterEqual(found.confidence, bwt.android_book.FALLBACK_IOU)

    def test_find_book_sub_tab_no_template_returns_none(self):
        """没有对应模板的分类(如 ningsu)不做定位, 返回 None。"""
        task = make_task(is_touch=True)
        task.find_one = Mock()
        self.assertIsNone(task.find_book_sub_tab('ningsu'))
        task.find_one.assert_not_called()

    def test_mengyan_scrolls_left_column_until_ocr_hits(self):
        """梦魇在左列最下方, 一屏露不出来: 先滑动左列露出「梦魇拔除」再点。

        2026-12-27 云鸣潮实测: 不滑动时 OCR 认不到「梦魇」, 旧代码掉到 PC 的
        (0.356, 0.882) 兜底坐标, 实际点中「残象聚落」, 之后 15 秒超时。
        """
        task = make_task(is_touch=True)
        task.find_book_sub_tab = Mock(return_value=None)
        task.swipe_relative = Mock(return_value=True)
        # 第一次 wait_until(不滑动)认不到, 滑动后的重新识别才命中
        task.wait_until = Mock(side_effect=[None, HIT] + [HIT] * 6)
        task.open_boss_book('mengyan')
        task.swipe_relative.assert_called_once()
        args = task.swipe_relative.call_args.args
        self.assertGreater(args[1], args[3])  # 从下往上滑(y1 > y2)
        # 命中后点这一格的正中(点击走「列表是否换成梦魇」的逐级上移闭环)
        task.click.assert_called_once()
        click_args = task.click.call_args.args
        self.assertAlmostEqual(click_args[0], HIT.x + HIT.width / 2)
        self.assertAlmostEqual(click_args[1], HIT.y + HIT.height / 2)
        task.click_box.assert_not_called()
        task.click_relative.assert_not_called()

    def test_mengyan_scroll_gives_up_after_rounds(self):
        """滑两轮仍认不出、左列也读不到任何文字 -> 回退老兜底坐标(不无限滑)。"""
        task = make_task(is_touch=True)
        task.find_book_sub_tab = Mock(return_value=None)
        task.swipe_relative = Mock(return_value=True)
        task.wait_until = Mock(return_value=None)
        task.ocr = Mock(return_value=[])
        task.open_boss_book('mengyan')
        self.assertEqual(task.swipe_relative.call_count, 2)
        task.click_relative.assert_called()
        self.assertEqual(task.click_relative.call_args_list[0].args[:2], (0.356, 0.882))

    def test_mengyan_falls_back_to_last_left_column_box(self):
        """「梦魇拔除」这行小字 OCR 认不出时, 用左列最下面那一格当目标。"""
        task = make_task(is_touch=True)
        task.find_book_sub_tab = Mock(return_value=None)
        task.swipe_relative = Mock(return_value=True)
        task.wait_until = Mock(return_value=None)
        bottom = SimpleNamespace(x=180, y=520, width=90, height=28,
                                 confidence=0.9, name='产出梦魇声骸')
        task.ocr = Mock(return_value=[HIT, bottom])
        task.open_boss_book('mengyan')
        task.click.assert_called()
        first = task.click.call_args_list[0].args
        self.assertAlmostEqual(first[0], bottom.x + bottom.width / 2)
        self.assertAlmostEqual(first[1], bottom.y + bottom.height / 2)
        task.click_relative.assert_not_called()

    def test_other_categories_never_scroll(self):
        """除梦魇外的分类不做左列滑动(它们本来就在首屏)。"""
        task = make_task(is_touch=True)
        task.find_book_sub_tab = Mock(return_value=None)
        task.swipe_relative = Mock(return_value=True)
        task.wait_until = Mock(return_value=None)
        task.open_boss_book('canxiang')
        task.swipe_relative.assert_not_called()

    def test_swipe_relative_falls_back_to_mouse_drag(self):
        """TouchMode 没有 swipe 时不能静默跳过: 走 self.swipe 的拖动路径。

        2026-12-27 云鸣潮实测: 老实现只取 touch.swipe, 桌面投屏拿到 None 就
        return False, 列表滚动全部失效(梦魇分类因此永远滑不出来)。
        """
        task = make_task(is_touch=True)
        task.width_of_screen = Mock(side_effect=lambda v: v * 1184)
        task.height_of_screen = Mock(side_effect=lambda v: v * 540)
        task.swipe = Mock()
        self.assertTrue(task.swipe_relative(0.18, 0.88, 0.18, 0.46, 0.4, settle_time=0.8))
        task.swipe.assert_called_once()
        args = task.swipe.call_args.args
        self.assertEqual(args[0], int(0.18 * 1184))
        self.assertEqual(args[1], int(0.88 * 540))
        self.assertEqual(args[2], int(0.18 * 1184))
        self.assertEqual(args[3], int(0.46 * 540))

    def test_swipe_relative_prefers_touch_swipe(self):
        """有 touch.swipe(ADB/MuMu)时仍走触摸注入, 不换成鼠标拖动。"""
        task = make_task(is_touch=True)
        task.touch.swipe = Mock()
        task.width_of_screen = Mock(side_effect=lambda v: v * 1184)
        task.height_of_screen = Mock(side_effect=lambda v: v * 540)
        task.swipe = Mock()
        self.assertTrue(task.swipe_relative(0.5, 0.8, 0.5, 0.4))
        task.touch.swipe.assert_called_once()
        task.swipe.assert_not_called()


if __name__ == '__main__':
    unittest.main()
