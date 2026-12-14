# -*- coding: utf-8 -*-
"""工坊持宏轴「没敌人还一直攻击」的框架层回归测试。

现场：心锁守_奉眠_1.0.0.zip 的 Hsin.py 自己实现了 mark_busy() 和 MacroBroken，
check_enemy_gone() 连续 5 秒读不到怪就抛 MacroBroken；perform_loop() 捕获后只记
`loop broke ... 收手`，macro_exit() 把 task 忙标记清回 False 就返回。外层
`while self.in_combat()` 仍被 scene 缓存判成战斗中，下一帧 drive() 立刻重新进 loop，
日志里出现 L1~L34 连续空挥。

修复点不放在用户数据 zip（会被缓存同步覆盖，且多个奉眠轴都有同一模式）：
忙标记写入 task 时由框架属性拦住，全部释放就请求一次真实战斗复检。
"""
import importlib.util
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
WORK = os.environ.get('OKWW_WORK', r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
os.chdir(WORK)
sys.path.insert(0, str(WORK))


def load_from_repo(relative, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cc = load_from_repo('src/combat/CombatCheck.py', '_combat_check_macro_recheck_test')


class FakeScene:
    """模拟 WWScene 的 in_combat 缓存；clear_in_combat 走新增的公开入口。"""

    def __init__(self, in_combat=True):
        self._in_combat = in_combat

    def in_combat(self):
        return self._in_combat

    def set_in_combat(self):
        self._in_combat = True
        return True

    def set_not_in_combat(self):
        self._in_combat = False
        return False

    def clear_in_combat(self):
        self._in_combat = None


def make_check(browser=False):
    check = cc.CombatCheck.__new__(cc.CombatCheck)
    check.scene = FakeScene(True)
    check.is_browser = lambda: browser
    check.is_adb = lambda: False
    check.in_liberation = False
    check._in_combat = True
    check.target_enemy_retry_count = 0
    check.target_enemy_retry_timeout = 5
    check.target_enemy_time_out = 3
    check.combat_end_condition = None
    check.last_in_realm_not_combat = 0
    check._no_enemy_since = 0
    check._cloud_health_lost_at = 0
    check._cloud_check_false_since = 0
    check._android_frame_dead_since = 0
    check._combat_recheck_pending = False
    check._combat_recheck_reason = ''
    check._macro_released_confirm = False
    check.__dict__['_ww_macro_busy_flag'] = False
    check.__dict__['_three_fire_macro_busy_flag'] = False
    check.check_f_break = Mock()
    check.get_current_char = lambda: None
    check.on_combat_check = Mock(return_value=True)
    check.has_target = Mock(return_value=False)
    check.check_health_bar = Mock(return_value=False)
    check.should_check_monthly_card = Mock(return_value=False)
    check.target_enemy = Mock(return_value=False)
    check.reset_to_false = Mock(return_value=False)
    check.log_warning = Mock()
    check.log_info = Mock()
    check.tr = lambda text: text
    return check


class MacroBusyFlagTest(unittest.TestCase):

    def test_scene_latch_without_recheck_still_short_circuits(self):
        """没有复检请求时保持原有 scene 缓存行为，不影响其它战斗路径。"""
        check = make_check()
        self.assertTrue(check.do_check_in_combat(False))
        check.reset_to_false.assert_not_called()

    def test_both_busy_flags_released_requests_recheck_and_clears_latch(self):
        """Hsin 先清 _ww 再清 _three_fire；只有最后一个释放才交回框架。"""
        check = make_check()
        check._ww_macro_busy = True
        check._three_fire_macro_busy = True
        check._ww_macro_busy = False
        self.assertFalse(check._combat_recheck_pending)
        self.assertTrue(check.scene.in_combat())

        check._three_fire_macro_busy = False
        self.assertTrue(check._combat_recheck_pending)
        self.assertIsNone(check.scene.in_combat(), 'scene 缓存必须让下一次 in_combat 真判一次')

    def test_single_busy_flag_release_also_requests_recheck(self):
        """只写一面忙标记的旧队伍也不能把 scene 缓存带进下一轮。"""
        check = make_check()
        check._ww_macro_busy = True
        check._ww_macro_busy = False
        self.assertTrue(check._combat_recheck_pending)
        self.assertIsNone(check.scene.in_combat())

    def test_new_macro_cancels_stale_recheck(self):
        check = make_check()
        check.request_combat_recheck('stale')
        check._ww_macro_busy = True
        self.assertFalse(check._combat_recheck_pending)


class CombatRecheckTest(unittest.TestCase):

    def test_no_enemy_after_macro_exits_combat_instead_of_reentering_loop(self):
        """核心回归：宏收手后当帧无目标/血条 -> 立即脱战，不再重进 loop。

        现场是云游戏：宏每 5s 收手一次，若复检走云宽限重计时(3+6=9s)就永远
        到不了期，表现是没敌人还 L1~L34 一直空挥。宏交回是强信号，当帧严格
        确认后应直接退出战斗。
        """
        check = make_check(browser=True)
        check.scene._in_combat = True  # 宏开始前留下的旧缓存
        check.request_combat_recheck('macro released')

        self.assertFalse(check.do_check_in_combat(False))
        check.reset_to_false.assert_called_once()
        self.assertEqual(check.reset_to_false.call_args.kwargs.get('reason'),
                         'macro released no enemy')
        self.assertFalse(check._combat_recheck_pending, '复检请求只能消费一次')
        check.target_enemy.assert_not_called()  # 不再走 6s 窗口的重锁等待

    def test_macro_released_on_pc_also_exits_immediately(self):
        """同样逻辑覆盖 PC 端，不限云游戏。"""
        check = make_check(browser=False)
        check.request_combat_recheck('macro released')
        self.assertFalse(check.do_check_in_combat(False))
        check.reset_to_false.assert_called_once()
        self.assertEqual(check.reset_to_false.call_args.kwargs.get('reason'),
                         'macro released no enemy')

    def test_target_still_visible_keeps_combat(self):
        """正常宏跑完还有怪：复检后继续战斗，不能误伤。"""
        check = make_check()
        check.has_target.return_value = True
        check.request_combat_recheck('macro released')

        self.assertTrue(check.do_check_in_combat(False))
        check.reset_to_false.assert_not_called()
        self.assertTrue(check.scene.in_combat())

    def test_cloud_grace_still_applies_to_non_macro_recheck(self):
        """非宏收手的复检(手动重判)仍保留云宽限，行为不被本次修复改动。"""
        check = make_check(browser=True)
        check.request_combat_recheck('manual recheck')

        self.assertTrue(check.do_check_in_combat(False))
        check.reset_to_false.assert_not_called()
        check.target_enemy.assert_not_called()

    def test_macro_released_with_health_visible_keeps_fighting(self):
        """宏收手但框架仍读到血条(误判/相邻目标)：不能脱战，继续打。"""
        check = make_check(browser=True)
        check.check_health_bar.return_value = True
        check.request_combat_recheck('macro released')

        self.assertTrue(check.do_check_in_combat(False))
        check.reset_to_false.assert_not_called()
        self.assertTrue(check.scene.in_combat())

    def test_macro_released_with_target_visible_keeps_fighting(self):
        """宏收手但锁定目标还在：继续战斗。"""
        check = make_check(browser=True)
        check.has_target.return_value = True
        check.request_combat_recheck('macro released')

        self.assertTrue(check.do_check_in_combat(False))
        check.reset_to_false.assert_not_called()

    def test_recheck_resets_stale_no_enemy_timers(self):
        """非宏复检仍重置过期计时器（宏收手走当帧确认，不再走这条）。"""
        check = make_check()
        check._no_enemy_since = 123
        check._cloud_health_lost_at = 456
        check._cloud_check_false_since = 789
        check.request_combat_recheck('manual recheck')
        check.do_check_in_combat(False)
        self.assertNotEqual(check._no_enemy_since, 123)
        self.assertNotEqual(check._cloud_health_lost_at, 456)


if __name__ == '__main__':
    unittest.main()
