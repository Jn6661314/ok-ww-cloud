# -*- coding: utf-8 -*-
"""投屏副本里阵亡后的恢复: 退本回信标, 再由 do_run 重新传送进本。

用户口径(2026-12-28): 「假如有角色死了, 你就退出副本, 传送去信标那里复活以
后再开始测试; 只要不领奖励就不消耗体力」。
PC 那套「搜无冠者 -> 地图找最近传送点」在手游 UI 上完全不成立, 这里锁住行为。
"""
import os
import sys
import unittest
from unittest.mock import Mock, patch

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
if os.path.isdir(WORK):
    os.chdir(WORK)
if WORK not in sys.path:
    sys.path.insert(0, WORK)

from src.task import FarmEchoTask as fet  # noqa: E402


def make_task(in_realm=True, phone=True, teleport='Yes'):
    task = fet.FarmEchoTask.__new__(fet.FarmEchoTask)
    task._in_realm = in_realm
    task._is_phone_mirror = lambda: phone
    task.teleport_to_boss_enabled = lambda: teleport == 'Yes'
    task.config = {'Teleport to Boss': teleport}
    task.realm_entry_at_heal_point = False
    task.close_revive_popup = Mock()
    task.ensure_main = Mock()
    task.log_info = Mock()
    task.log_warning = Mock()
    task.is_revived = False
    return task


class PhoneMirrorReviveInRealmTest(unittest.TestCase):

    def test_exits_realm_and_asks_dorun_to_reteleport(self):
        task = make_task()
        result = task.revive_action()
        self.assertFalse(result, '返回 False 让 do_run 走"重新传送"分支, 不当作原地复活')
        task.close_revive_popup.assert_called_once()
        task.ensure_main.assert_called_once()
        self.assertTrue(task.realm_entry_at_heal_point, '退本后在信标上, 标记要置真')

    def test_does_not_call_pc_tower_heal_path(self):
        task = make_task()
        task.revive_at_tower_and_heal = Mock(side_effect=AssertionError('PC 路径不该走'))
        with patch.object(fet.BaseCombatTask, 'revive_action',
                          side_effect=AssertionError('PC 路径不该走')):
            self.assertFalse(task.revive_action())
        task.revive_at_tower_and_heal.assert_not_called()

    def test_dead_in_world_still_uses_phone_teleport(self):
        task = make_task(in_realm=False)
        task.open_map = Mock(return_value=True)
        task._phone_teleport_to_boss = Mock(return_value=True)
        result = task.revive_action()
        self.assertTrue(result)
        self.assertTrue(task.is_revived)
        task._phone_teleport_to_boss.assert_called_once()

    def test_pc_in_realm_keeps_super_when_teleport_enabled(self):
        task = make_task(phone=False)
        with patch.object(fet.BaseCombatTask, 'revive_action', return_value=True) as base:
            self.assertTrue(task.revive_action())
        base.assert_called_once()

    def test_pc_in_realm_without_teleport_gives_up(self):
        task = make_task(phone=False, teleport='No')
        self.assertFalse(task.revive_action())
        task.close_revive_popup.assert_not_called()


if __name__ == '__main__':
    unittest.main()
