# -*- coding: utf-8 -*-
"""手机投屏自动战斗: 切人熔断 + 队伍栏不可读不盲切 + 辅助冷却。

背景(2026-12-28 run5 实测, 185 秒战斗):
  - 31 次切人合计 85 秒(46%), 期间一次普攻都没有;
  - 队伍栏 28 次认不出当前角色, 每次仍要重试到 3.5 秒预算;
  - 读不出队伍栏就盲按固定键位(键 1/2 是固定屏幕点, 谁站在那儿切到谁),
    切完也复核不了, 脚本随后拿错角色的连招轴打怪 = 用户说的"乱打、站着不动";
  - 主 DPS <-> 无 buff 辅助 1.5~2 秒一次横跳, 主 DPS 留不住场。
"""
import os
import sys
import time
import unittest
from types import SimpleNamespace

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
if os.path.isdir(WORK):
    os.chdir(WORK)
sys.path.insert(0, WORK)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.char.BaseChar import SwitchPriority  # noqa: E402
from src.task.BaseCombatTask import (  # noqa: E402
    BaseCombatTask, PHONE_MIRROR_FUSE_ATTACK_SECONDS, PHONE_MIRROR_SWITCH_FUSE_FAILS,
    PHONE_MIRROR_UNBUFFED_SUPPORT_COOLDOWN)


class FakeChar:
    def __init__(self, index, role='dps', buff_time=0, buffed=False, last_in=0.0):
        self.index = index
        self.char_type = SimpleNamespace(value=role)
        self.buff_time = buff_time
        self.buffed = buffed
        self.last_switch_in_time = last_in
        self.last_switch_time = -1000.0
        self.last_buff_time = -1000.0
        self.is_main_dps = role == 'dps'
        self.is_sub_dps = role == 'sub'
        self.is_healer = role == 'healer'
        self.has_intro = False
        self.has_sub_dps_intro = False
        self.is_current_char = False
        self.attacks = []
        self.switch_calls = 0

    def __str__(self):
        return f'FakeChar{self.index}({self.char_type.value})'

    __repr__ = __str__

    def continues_normal_attack(self, duration=0.2, **kw):
        self.attacks.append(duration)

    def get_current_con(self):
        return 0.0

    def is_con_full(self):
        return False

    def wait_switch(self):
        return False

    def switch_out(self, con_full=False):
        pass

    def f_break(self, check_f_on_switch=False):
        pass

    def get_switch_priority(self, current_char=None, has_intro=False, target_low_con=False):
        return SwitchPriority.NORMAL

    def healer_full_con_switch_locked(self):
        return False

    def has_buff(self):
        return self.buffed

    def time_elapsed_accounting_for_freeze(self, t, intro_motion_freeze=False):
        return 999.0

    def switch_next_char(self, *a, **kw):
        self.switch_calls += 1


def combat_task(fused=False):
    task = object.__new__(BaseCombatTask)
    task.touch = SimpleNamespace(is_phone_mirror=True)
    task.in_liberation = False
    task.support_chain_without_intro = 0
    task.chars = []
    task.phone_mirror_check_liberation_animation = lambda: None
    task.phone_mirror_wait_liberation_end = lambda: None
    task.update_lib_portrait_icon = lambda: None
    task.sleep = lambda *a, **kw: None
    task.next_frame = lambda *a, **kw: None
    if fused:
        task._pm_switch_fuse_until = time.time() + 5
    else:
        task._pm_switch_fuse_until = 0.0
    task._pm_switch_fail_streak = 0
    return task


class FuseCounterTest(unittest.TestCase):

    def test_two_failures_fuse_and_reset(self):
        task = combat_task()
        self.assertFalse(task._pm_switch_fused())
        task._pm_switch_fuse_hit('第一次')
        self.assertFalse(task._pm_switch_fused(), '只失败一次不该熔断, 还要再给一次机会')
        task._pm_switch_fuse_hit('第二次')
        self.assertTrue(task._pm_switch_fused(),
                        f'连续 {PHONE_MIRROR_SWITCH_FUSE_FAILS} 次切人失败必须熔断')
        task._pm_switch_fuse_reset()
        self.assertFalse(task._pm_switch_fused(), '切人成功后必须立刻解除熔断')

    def test_fuse_expires(self):
        task = combat_task(fused=True)
        self.assertTrue(task._pm_switch_fused())
        task._pm_switch_fuse_until = time.time() - 0.1
        self.assertFalse(task._pm_switch_fused())


class FusedSwitchTest(unittest.TestCase):

    def test_fused_switch_returns_attack_without_touching_team_bar(self):
        task = combat_task(fused=True)
        touched = []

        def boom(*a, **kw):
            touched.append('choose')
            return None

        task._choose_switch_target = boom
        task.android_team_state = lambda **kw: touched.append('team_bar') or {'current_index': 0}
        char = FakeChar(0)
        task.switch_next_char(char)
        self.assertEqual(char.attacks, [PHONE_MIRROR_FUSE_ATTACK_SECONDS],
                         '熔断期间要留在场上输出, 而不是空等')
        self.assertEqual(touched, [], '熔断期间不该再走选人/识别, 那才是耗掉 46% 战斗时间的地方')


class UnreadableTeamBarTest(unittest.TestCase):

    def _run(self, state):
        task = combat_task()
        task.update_lib_portrait_icon = lambda: None
        task.android_team_state = lambda **kw: state
        task.android_switch_by_avatar = lambda *a, **kw: (_ for _ in ()).throw(
            AssertionError('队伍栏读不出当前角色时不许盲切'))
        target = FakeChar(1, role='healer', buff_time=20)
        task._choose_switch_target = lambda *a, **kw: target
        char = FakeChar(0)
        task.switch_next_char(char)
        return task, char, target

    def test_no_blind_switch_when_team_bar_unreadable(self):
        task, char, target = self._run({'current_index': None, 'reason': '队伍栏不可见(遮挡/动画中)'})
        self.assertEqual(char.attacks, [PHONE_MIRROR_FUSE_ATTACK_SECONDS])
        self.assertEqual(task._pm_switch_fail_streak, 1, '读不出队伍栏也算一次失败, 要计入熔断')

    def test_dps_target_allowed_even_when_team_bar_unreadable(self):
        """切回主 DPS 不能被这道门禁拦住: 卡在治疗身上整场没有输出(实测就是这样)。"""
        task = combat_task()
        task.update_lib_portrait_icon = lambda: None
        task.android_team_state = lambda **kw: {'current_index': None, 'reason': '可见 1 人'}
        calls = []
        task._choose_switch_target = lambda *a, **kw: FakeChar(0, role='dps')
        task.android_switch_by_avatar = lambda idx, **kw: calls.append(idx) or True
        task.android_confirm_switch = lambda idx, **kw: True
        task.in_team = lambda: (True, 1, 3)
        task.is_adb = lambda: True
        task.check_combat = lambda: None
        task.click = lambda *a, **kw: None
        task._apply_intro_flags = lambda *a, **kw: None
        task._record_switch_chain = lambda *a, **kw: None
        task.send_key = lambda *a, **kw: True
        task._android_current_index = 1
        task.switch_next_char(FakeChar(1, role='healer'))
        self.assertEqual(calls, [0], '队伍栏读不出来也必须允许切回主 DPS')

    def test_switch_proceeds_when_team_bar_readable(self):
        task = combat_task()
        task.update_lib_portrait_icon = lambda: None
        task.android_team_state = lambda **kw: {'current_index': 0}
        calls = []
        task._choose_switch_target = lambda *a, **kw: FakeChar(1, role='healer', buff_time=20)
        task.android_switch_by_avatar = lambda idx, **kw: calls.append(idx) or True
        task.android_confirm_switch = lambda idx, **kw: True
        task.in_team = lambda: (True, 0, 3)
        task.is_adb = lambda: True
        task.check_combat = lambda: None
        task.click = lambda *a, **kw: None
        task._apply_intro_flags = lambda *a, **kw: None
        task._record_switch_chain = lambda *a, **kw: None
        task.send_key = lambda *a, **kw: True
        char = FakeChar(0)
        task.switch_next_char(char)
        self.assertEqual(calls, [1], '队伍栏读得出来就照常点头像切人')


class SupportCooldownTest(unittest.TestCase):

    def _choose(self, healer_last_in):
        task = combat_task()
        task._log_switch_candidate = lambda *a, **kw: None
        dps = FakeChar(0, role='dps')
        healer = FakeChar(1, role='healer', buff_time=20, last_in=healer_last_in)
        task.chars = [dps, healer, FakeChar(2, role='sub')]
        return task._choose_switch_target(dps, has_intro=False), dps, healer

    def test_recent_support_is_not_switched_in_again(self):
        target, dps, _healer = self._choose(time.time() - 1.0)
        self.assertEqual(target, dps,
                         f'辅助刚上场不到 {PHONE_MIRROR_UNBUFFED_SUPPORT_COOLDOWN}s 不该再切进去 —— '
                         '否则主 DPS 和辅助 1.5 秒一次横跳, 谁都没时间输出')

    def test_cooled_support_can_be_switched_in(self):
        target, _dps, healer = self._choose(time.time() - PHONE_MIRROR_UNBUFFED_SUPPORT_COOLDOWN - 1)
        self.assertEqual(target, healer, '过了冷却就该正常切辅助上 buff')


class CartethyiaPhoneMirrorETest(unittest.TestCase):
    """投屏读不到 E 的冷却, 必须本地限一次 E, 否则永远进不了 N4 普攻段。"""

    def _char(self):
        from src.char.Cartethyia import Cartethyia
        presses = []
        char = object.__new__(Cartethyia)
        char.task = SimpleNamespace(in_liberation=False)
        char.logger = SimpleNamespace(info=lambda *a, **k: None,
                                      debug=lambda *a, **k: None)
        char.has_cd = lambda name: False
        char.send_resonance_key = lambda *a, **k: presses.append(1)
        char.record_resonance_use = lambda: None
        char._phone_mirror = lambda: True
        char._pm_e_at = 0.0
        char.res_time = -1
        return char, presses

    def test_presses_e_once_then_hands_over_to_normal_attack(self):
        char, presses = self._char()
        self.assertTrue(char.click_resonance_with_lib_big(), '第一次该按 E')
        self.assertEqual(len(presses), 1)
        self.assertFalse(char.click_resonance_with_lib_big(),
                         'E 冷却期内必须返回 False, 让 do_perform 去打 N4 普攻')
        self.assertEqual(len(presses), 1, '冷却期内不该再按 E')

    def test_presses_e_again_after_cooldown(self):
        from src.char.Cartethyia import PHONE_MIRROR_RESONANCE_COOLDOWN
        char, presses = self._char()
        char.click_resonance_with_lib_big()
        char._pm_e_at = time.time() - PHONE_MIRROR_RESONANCE_COOLDOWN - 0.5
        self.assertTrue(char.click_resonance_with_lib_big())
        self.assertEqual(len(presses), 2)


if __name__ == '__main__':
    unittest.main()
