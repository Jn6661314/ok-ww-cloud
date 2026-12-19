# -*- coding: utf-8 -*-
"""官方 v3.8.32/33 加固融合回归测试（保留云鸣潮/投屏定制的前提下）。

覆盖三处低风险加固：
  1. openF2Book(select_tab=False)：只开书不点 boss 页签（复活回血用）。
  2. revive_at_tower_and_heal：副本内复活先确认大世界，未确认不从大世界重开。
  3. _travel_to_nearest_waypoint：传送点单帧扫不到时最多 3 轮重试。

测试从仓库源码直接加载（load_from_repo），不依赖 restore 到 working。
"""
import importlib.util
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
WORK = os.environ.get('OKWW_WORK', r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
os.chdir(WORK)
sys.path.insert(0, str(WORK))


def load_from_repo(relative, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bct_mod = load_from_repo('src/task/BaseCombatTask.py', '_official_harden_bct_test')
bwt_mod = load_from_repo('src/task/BaseWWTask.py', '_official_harden_bwt_test')


def make_combat_task():
    task = object.__new__(bct_mod.BaseCombatTask)
    task.tr = str
    task.log_info = Mock()
    task.log_warning = Mock()
    task.log_error = Mock()
    return task


class TestOpenF2BookSelectTab(unittest.TestCase):
    """openF2Book 的 select_tab 参数：默认点页签，False 时跳过。"""

    def test_signature_has_select_tab(self):
        import inspect
        sig = inspect.signature(bwt_mod.BaseWWTask.openF2Book)
        self.assertIn('select_tab', sig.parameters)
        self.assertEqual(True, sig.parameters['select_tab'].default)


class TestTravelWaypointRetry(unittest.TestCase):
    """传送点扫描：前两轮空、第三轮有结果时应在第三轮拿到。"""

    def test_three_round_scan_finds_late_waypoint(self):
        task = make_combat_task()
        task.sleep = Mock()
        from ok import Box
        box = Box(100, 100, 40, 40, name='map_way_point')
        rounds = {'n': 0}

        def find_feature(name, box=None, threshold=None):
            rounds['n'] += 1
            return [box] if rounds['n'] >= 3 else []

        task.find_feature = Mock(side_effect=find_feature)
        task.box_of_screen = Mock(return_value=Box(0, 0, 1920, 1080))
        task.wait_feature = Mock(return_value=Box(100, 100, 40, 40, name='gray_teleport'))
        task.wait_in_team_and_world = Mock(return_value=True)
        task.click = Mock()
        # width/height 是只读 property，用类级 patch 提供固定值
        with patch.object(bct_mod.BaseCombatTask, 'width', 1920), \
             patch.object(bct_mod.BaseCombatTask, 'height', 1080):
            task._travel_to_nearest_waypoint()
        # 单帧扫不到 -> 多轮重试后拿到（>2 次调用即证明重试生效，非单帧即放弃）
        self.assertGreater(task.find_feature.call_count, 2)
        task.click.assert_called()


class TestReviveWorldConfirm(unittest.TestCase):
    """复活回血：两轮都没确认到大世界时应抛 RuntimeError，不开图鉴传送。"""

    def test_no_world_gives_up_without_teleport(self):
        task = make_combat_task()
        task.ensure_main = Mock()
        task.wait_until = Mock(return_value=None)  # 永远确认不到大世界
        task.find_one = Mock(return_value=None)
        task.openF2Book = Mock()
        task.in_team_and_world = Mock(return_value=False)
        with self.assertRaises(RuntimeError):
            task.revive_at_tower_and_heal()
        task.openF2Book.assert_not_called()


if __name__ == '__main__':
    unittest.main()
