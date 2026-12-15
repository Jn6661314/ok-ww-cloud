# -*- coding: utf-8 -*-
"""刷 4C（FarmEchoTask）手机投屏兼容回归测试。

手游收不到键盘事件、UI 布局与 PC 不同。覆盖三处把 PC 硬编码假设改成
投屏兼容的关键点：
  1. open_map(): PC/云发 M 键；投屏点左上角小地图（不认 M 键）；
  2. click_solo_challenge(): 投屏优先 gray_button_challenge 模板，认不出才回退坐标；
  3. click_realm_confirm(): 投屏优先 gray_start_battle 模板，认不出才回退坐标。
另验证 M 键在 FarmEchoTask 的传送路径里已全部改走 open_map()。
"""
import cv2
import importlib.util
import numpy as np
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock, patch

ROOT = Path(__file__).resolve().parents[1]
WORK = os.environ.get('OKWW_WORK', r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
os.chdir(WORK)
sys.path.insert(0, str(WORK))


def load_from_repo(relative, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fet = load_from_repo('src/task/FarmEchoTask.py', '_farm_echo_phone_mirror_test')
bwt = load_from_repo('src/task/BaseWWTask.py', '_farm_echo_base_ww_task_test')
bct = load_from_repo('src/task/BaseCombatTask.py', '_farm_echo_base_combat_task_test')


def make_task(phone_mirror):
    """构造一个只带兼容所需属性的实例，所有点击/日志都记录到 mock。"""
    task = fet.FarmEchoTask.__new__(fet.FarmEchoTask)
    task.touch = SimpleNamespace(is_phone_mirror=phone_mirror)
    task.log_info = Mock()
    task.log_warning = Mock()
    task.tr = lambda s: s
    task.send_key = Mock()
    task.click_relative = Mock()
    task.click = Mock()
    task.click_box = Mock()
    task.find_one = Mock(return_value=None)
    task.wait_click_skip_dialog_confirm = Mock()
    return task


class OpenMapTest(unittest.TestCase):

    def test_pc_uses_m_key(self):
        task = make_task(phone_mirror=False)
        result = task.open_map()
        self.assertFalse(result)
        task.send_key.assert_called_once_with('m', after_sleep=2)
        task.click_relative.assert_not_called()

    def test_phone_mirror_clicks_minimap(self):
        task = make_task(phone_mirror=True)
        result = task.open_map()
        self.assertTrue(result)
        task.click_relative.assert_called_once_with(
            *fet.PHONE_MIRROR_MINIMAP_CLICK, after_sleep=2)
        task.send_key.assert_not_called()

    def test_minimap_ratio_is_left_top(self):
        x, y = fet.PHONE_MIRROR_MINIMAP_CLICK
        self.assertLess(x, 0.25)   # 左侧
        self.assertLess(y, 0.35)   # 上方


class SoloChallengeTest(unittest.TestCase):

    def test_phone_mirror_prefers_template(self):
        task = make_task(phone_mirror=True)
        task.find_one.return_value = SimpleNamespace(x=1, y=2, width=3, height=4)
        task.click_solo_challenge()
        task.find_one.assert_called_once_with('gray_button_challenge', threshold=0.7)
        task.click_box.assert_called_once()
        task.click.assert_not_called()  # 没回退 PC 坐标

    def test_phone_mirror_falls_back_when_template_missing(self):
        task = make_task(phone_mirror=True)
        task.find_one.return_value = None
        task.click_solo_challenge()
        task.click.assert_called_once_with(0.880, 0.911, after_sleep=2)

    def test_pc_keeps_original_coordinate(self):
        task = make_task(phone_mirror=False)
        task.click_solo_challenge()
        task.click.assert_called_once_with(0.880, 0.911, after_sleep=2)
        task.find_one.assert_not_called()


class RealmConfirmTest(unittest.TestCase):

    def test_phone_mirror_prefers_template(self):
        task = make_task(phone_mirror=True)
        task.find_one.return_value = SimpleNamespace(x=1, y=2, width=3, height=4)
        task.click_realm_confirm()
        task.find_one.assert_called_once_with('gray_start_battle', threshold=0.7)
        task.click_box.assert_called_once()
        task.click.assert_not_called()

    def test_phone_mirror_falls_back(self):
        task = make_task(phone_mirror=True)
        task.find_one.return_value = None
        task.click_realm_confirm()
        task.click.assert_called_once_with(0.908, 0.919, after_sleep=5)

    def test_pc_keeps_original(self):
        task = make_task(phone_mirror=False)
        task.click_realm_confirm()
        task.click.assert_called_once_with(0.908, 0.919, after_sleep=5)
        task.find_one.assert_not_called()


class PhoneBossIconTest(unittest.TestCase):

    def test_detects_white_diamond_on_phone_map(self):
        task = make_task(phone_mirror=True)
        frame = np.zeros((1080, 2378, 3), dtype=np.uint8)
        cx, cy, size = int(0.60 * 2378), int(0.30 * 1080), 24
        pts = np.array([[cx, cy - size], [cx + size, cy], [cx, cy + size],
                        [cx - size, cy]], dtype=np.int32)
        cv2.fillPoly(frame, [pts], (255, 255, 255))
        task.box_of_screen = Mock(side_effect=lambda x1, y1, x2, y2: (x1, y1, x2, y2))
        task.find_best_match_in_box = Mock(return_value=None)

        with patch.object(fet.FarmEchoTask, 'frame', new_callable=PropertyMock,
                          return_value=frame):
            box = task.find_boss_check_mark()

        self.assertIsNotNone(box)
        x1, y1, x2, y2 = box
        self.assertLess(abs((x1 + x2) / 2 - 0.60), 0.03)
        self.assertLess(abs((y1 + y2) / 2 - 0.30), 0.03)
        task.find_best_match_in_box.assert_not_called()

    def test_zooms_out_and_never_falls_back_to_pc_template(self):
        """放大地图里没有首领时逐级缩小；绝不回退 PC 模板误点自定义标记。"""
        task = make_task(phone_mirror=True)
        task.click_relative = Mock()
        task.find_best_match_in_box = Mock(return_value='wrong-icon')
        with patch.object(fet.FarmEchoTask, '_find_phone_boss_icon',
                          return_value=None):
            box = task.find_boss_check_mark()
        self.assertIsNone(box)
        self.assertEqual(task.click_relative.call_count,
                         fet.PHONE_MIRROR_MAP_ZOOM_RETRIES - 1)
        for call in task.click_relative.call_args_list:
            self.assertEqual(call.args, fet.PHONE_MIRROR_MAP_ZOOM_OUT_CLICK)
        task.find_best_match_in_box.assert_not_called()

    def test_retries_until_boss_icon_appears(self):
        task = make_task(phone_mirror=True)
        task.click_relative = Mock()
        with patch.object(fet.FarmEchoTask, '_find_phone_boss_icon',
                          side_effect=[None, 'boss-box']):
            self.assertEqual(task.find_boss_check_mark(), 'boss-box')
        task.click_relative.assert_called_once_with(
            *fet.PHONE_MIRROR_MAP_ZOOM_OUT_CLICK, after_sleep=0.7)

    def test_pc_still_uses_original_template(self):
        task = make_task(phone_mirror=False)
        task.box_of_screen = Mock(return_value='pc-box')
        task.find_best_match_in_box = Mock(return_value='pc-box')
        self.assertEqual(task.find_boss_check_mark(), 'pc-box')
        args, kwargs = task.find_best_match_in_box.call_args
        self.assertEqual(args[1], ['boss_check_mark'])
        self.assertEqual(kwargs['threshold'], 0.8)


class TravelButtonTest(unittest.TestCase):
    """传送确认按钮：投屏下 PC 模板认不出，必须走 OCR 兜底。"""

    def make_task(self, phone_mirror):
        task = bwt.BaseWWTask.__new__(bwt.BaseWWTask)
        task.touch = SimpleNamespace(is_phone_mirror=phone_mirror)
        task.find_one = Mock(return_value=None)
        task.sleep = Mock()
        task.click = Mock()
        task.find_travel_button_by_ocr = Mock(return_value=None)
        task.find_confirm_button = Mock(return_value=None)
        task.wait_click_skip_dialog_confirm = Mock()
        task.wait_feature = Mock(return_value=None)
        task.click_confirm = Mock()
        task.log_info = Mock()
        task.tr = lambda s: s
        return task

    def test_phone_mirror_clicks_ocr_travel_button(self):
        task = self.make_task(phone_mirror=True)
        travel = SimpleNamespace(name='快速旅行', x=1, y=2, width=3, height=4)
        task.find_travel_button_by_ocr.return_value = travel
        self.assertTrue(task.click_traval_button())
        task.find_travel_button_by_ocr.assert_called_once_with()
        task.click.assert_called_once_with(travel, after_sleep=1)

    def test_phone_mirror_returns_false_when_ocr_finds_nothing(self):
        task = self.make_task(phone_mirror=True)
        self.assertFalse(task.click_traval_button())
        task.click.assert_not_called()

    def test_pc_never_calls_ocr(self):
        task = self.make_task(phone_mirror=False)
        travel = SimpleNamespace(name='快速旅行', x=1, y=2, width=3, height=4)
        task.find_travel_button_by_ocr.return_value = travel
        self.assertFalse(task.click_traval_button())
        task.find_travel_button_by_ocr.assert_not_called()
        task.click.assert_not_called()

    def test_template_path_still_preferred_on_phone_mirror(self):
        task = self.make_task(phone_mirror=True)
        feature = SimpleNamespace(name='gray_teleport', x=1, y=2, width=3, height=4)
        task.find_one.side_effect = [None, feature, feature]
        self.assertTrue(task.click_traval_button())
        task.click.assert_called_once_with(feature, after_sleep=1)
        task.find_travel_button_by_ocr.assert_not_called()


class ReviveRecoveryTest(unittest.TestCase):
    """手机端复活恢复：弹窗要能关掉，回血传送不能依赖 M 键/PC 传送点模板。"""

    def test_phone_mirror_clicks_ocr_confirm(self):
        task = bct.BaseCombatTask.__new__(bct.BaseCombatTask)
        task.touch = SimpleNamespace(is_phone_mirror=True)
        task.find_confirm_button = Mock(return_value='confirm-box')
        task.click = Mock()
        task.wait_click_feature = Mock(return_value=False)
        task.find_one = Mock(return_value=None)
        task.send_key = Mock()
        self.assertTrue(task.close_revive_popup())
        task.find_confirm_button.assert_called_once_with(threshold=0.6)
        task.click.assert_called_once_with('confirm-box', after_sleep=1)
        task.send_key.assert_not_called()

    def test_pc_keeps_original_popup_close(self):
        task = bct.BaseCombatTask.__new__(bct.BaseCombatTask)
        task.touch = SimpleNamespace(is_phone_mirror=False)
        task.find_confirm_button = Mock(return_value='confirm-box')
        task.wait_click_feature = Mock(return_value=True)
        self.assertTrue(task.close_revive_popup())
        task.find_confirm_button.assert_not_called()

    def test_phone_mirror_revive_uses_map_teleport(self):
        task = make_task(phone_mirror=True)
        task._in_realm = False
        task.close_revive_popup = Mock()
        task.find_boss_check_mark = Mock(return_value='boss-box')
        task.wait_click_travel = Mock()
        task.wait_in_team_and_world = Mock()
        task.teleport_to_heal = Mock()
        self.assertTrue(task.revive_action())
        task.close_revive_popup.assert_called_once()
        task.click_relative.assert_called_once_with(
            *fet.PHONE_MIRROR_MINIMAP_CLICK, after_sleep=2)
        task.click_box.assert_called_once_with('boss-box')
        task.wait_click_travel.assert_called_once()
        task.teleport_to_heal.assert_not_called()

    def test_pc_revive_still_uses_original_path(self):
        task = make_task(phone_mirror=False)
        task._in_realm = False
        task.close_revive_popup = Mock()
        task.teleport_to_heal = Mock()
        task.run_until = Mock()
        task.teleport_to_nearest_boss = Mock()
        task.execute_treasure_hunt = Mock()
        task.sleep = Mock()
        self.assertTrue(task.revive_action())
        task.teleport_to_heal.assert_called_once()


class TeleportPathTest(unittest.TestCase):

    def test_no_bare_m_key_left_in_source(self):
        """传送/进本路径里的 M 键必须全部走 open_map()，不能残留裸 send_key('m')。"""
        source = (ROOT / 'src/task/FarmEchoTask.py').read_text(encoding='utf-8')
        bare = [line for line in source.splitlines()
                if "send_key('m'" in line and not line.strip().startswith('#')]
        # 只剩 open_map() 内部那一处（PC 分支）允许保留。
        self.assertEqual(len(bare), 1, f'残留裸 M 键: {bare}')


if __name__ == '__main__':
    unittest.main()
