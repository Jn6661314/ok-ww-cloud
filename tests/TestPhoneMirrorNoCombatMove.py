"""手机投屏: 战斗期间不移动 + 锁敌不划屏。

战斗中画面莫名滑动导致应用退出的真正原因不是 WASD 摇杆几何, 而是:
  1) 战斗里本来不该有走位, 但方向键/摇杆输入仍会发到投屏;
  2) 锁敌 tap_target 落到 middle_click, 桌面端物理鼠标从普攻位置大幅移到
     画面中心, NectarLink 读成触摸滑动(上滑=回主页)。

这里锁死这两个行为, 避免再回到"给摇杆几何打补丁"的老路。
"""

import os
import sys
import unittest
from unittest.mock import Mock, patch

WORK = os.environ.get('OKWW_WORK', r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
CUSTOM = os.environ.get('OKWW_CUSTOM', os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(WORK)
for path in (WORK, CUSTOM):
    if path not in sys.path:
        sys.path.insert(0, path)

from ok.device.interaction_methods.phone_mirror_desktop import (  # noqa: E402
    DesktopPhoneMirrorInteraction)
from src.combat.CombatCheck import CombatCheck  # noqa: E402
from src.task.BaseWWTask import BaseWWTask  # noqa: E402


def make_task(in_combat=True, phone_mirror=True):
    """只造 BaseWWTask.send_key/send_key_down 需要的极少属性。"""
    task = BaseWWTask.__new__(BaseWWTask)
    task.touch = Mock()
    task.touch.is_phone_mirror = phone_mirror
    task._in_combat = in_combat
    task._executor = Mock()
    task._executor.interaction = Mock()
    task._adb_keymap_available = Mock(return_value=False)
    return task


class CombatNoMoveTest(unittest.TestCase):
    def test_send_key_blocks_direction_in_combat(self):
        task = make_task(in_combat=True)
        with patch.object(BaseWWTask, 'send_key', wraps=task.send_key):
            self.assertFalse(task.send_key('w'))
            self.assertFalse(task.send_key('a', down_time=0.05))
            self.assertFalse(task.send_key('s'))
            self.assertFalse(task.send_key('d'))
        task.executor.interaction.send_key.assert_not_called()

    def test_send_key_down_blocks_direction_in_combat(self):
        task = make_task(in_combat=True)
        self.assertFalse(task.send_key_down('w'))
        self.assertFalse(task.send_key_down('d'))
        task.executor.interaction.send_key_down.assert_not_called()

    def test_send_key_up_still_releases_in_combat(self):
        """松键必须放行, 否则战斗前按住的方向会卡在手机上。"""
        task = make_task(in_combat=True)
        with patch('src.phone_mirror_keymap.lookup', return_value=(0.2, 0.7)):
            self.assertTrue(task.send_key_up('w'))
        task.executor.interaction.send_key_up.assert_called_once_with('w')

    def test_non_direction_key_unaffected_in_combat(self):
        """技能/普攻键不能被误拦, 否则战斗只剩站桩。"""
        task = make_task(in_combat=True)
        with patch('src.phone_mirror_keymap.lookup', return_value=(0.7, 0.8)):
            task.send_key('e')
        task.executor.interaction.send_key.assert_called_once()

    def test_direction_allowed_out_of_combat(self):
        """大世界寻路仍要走位。"""
        task = make_task(in_combat=False)
        with patch('src.phone_mirror_keymap.lookup', return_value=(0.2, 0.7)):
            task.send_key('w')
        task.executor.interaction.send_key.assert_called_once()

    def test_direction_allowed_on_pc(self):
        """PC 路径不受影响。"""
        task = make_task(in_combat=True, phone_mirror=False)
        with patch.object(BaseWWTask, 'super') if False else patch(
                'ok.BaseTask.send_key', return_value=True) as parent:
            with patch('src.phone_mirror_keymap.lookup', return_value=None):
                task.send_key('w')
        parent.assert_called_once()

    def test_walk_keydown_allowed_out_of_combat(self):
        task = make_task(in_combat=False)
        with patch('src.phone_mirror_keymap.lookup', return_value=(0.2, 0.7)):
            task.send_key_down('a')
        task.executor.interaction.send_key_down.assert_called_once()


class TapTargetTest(unittest.TestCase):
    def _check(self, phone_mirror=True, is_adb=False):
        check = CombatCheck.__new__(CombatCheck)
        check.touch = Mock()
        check.touch.is_phone_mirror = phone_mirror
        check.is_adb = Mock(return_value=is_adb)
        check.send_key = Mock(return_value=True)
        check.middle_click = Mock(return_value=True)
        check.click = Mock(return_value=True)
        check.tap_target()
        return check

    def test_phone_mirror_uses_lock_on_key_when_calibrated(self):
        # 手游右下有明确的索敌按钮(y / assets/phone_ui/y.png)，校准后必须点它。
        with patch('src.phone_mirror_keymap.lookup', return_value=(0.80, 0.82)):
            check = self._check(phone_mirror=True, is_adb=False)
        check.send_key.assert_called_once_with('y')
        check.click.assert_not_called()
        check.middle_click.assert_not_called()

    def test_phone_mirror_uses_normal_attack_not_middle_click(self):
        # y 尚未校准时退回到普攻兜底，但永远不能滑到中键。
        with patch('src.phone_mirror_keymap.lookup', return_value=None):
            check = self._check(phone_mirror=True, is_adb=False)
        check.click.assert_called_once()
        check.send_key.assert_not_called()
        check.middle_click.assert_not_called()

    def test_phone_mirror_uses_attack_even_if_is_adb_flaky(self):
        """设备刷新间隙 is_adb() 为 False 也不能滑到中键。"""
        with patch('src.phone_mirror_keymap.lookup', return_value=None):
            check = self._check(phone_mirror=True, is_adb=False)
        check.middle_click.assert_not_called()
        check.click.assert_called_once()

    def test_pc_still_uses_middle_click(self):
        check = self._check(phone_mirror=False, is_adb=False)
        check.middle_click.assert_called_once()
        check.send_key.assert_not_called()

    def test_mumu_still_uses_y_key(self):
        check = self._check(phone_mirror=False, is_adb=True)
        check.send_key.assert_called_once_with('y')
        check.middle_click.assert_not_called()
        check.click.assert_not_called()


class DesktopMiddleClickTest(unittest.TestCase):
    def test_middle_click_skipped_without_touching_mouse(self):
        inter = DesktopPhoneMirrorInteraction.__new__(DesktopPhoneMirrorInteraction)
        inter._held_key = None
        inter._ensure_foreground = Mock(return_value=True)
        with patch('pynput.mouse.Controller') as controller:
            self.assertFalse(inter.click(0.5, 0.5, key='middle'))
        controller.assert_not_called()
        inter._ensure_foreground.assert_not_called()

    def test_left_click_still_works(self):
        inter = DesktopPhoneMirrorInteraction.__new__(DesktopPhoneMirrorInteraction)
        inter._held_key = None
        inter._ensure_foreground = Mock(return_value=True)
        inter._abs_point = Mock(return_value=(0.5, 0.5, (1, 2), (3, 4)))
        with patch('pynput.mouse.Controller') as controller:
            self.assertTrue(inter.click_ratio(0.5, 0.5))
        controller.return_value.press.assert_called_once()


if __name__ == '__main__':
    unittest.main()
