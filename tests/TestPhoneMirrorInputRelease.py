"""投屏/云游戏输入的收尾释放与切人键重合保护。

对应三个实测问题:
1. 关掉自动战斗后网页还在自己走、自己打 —— 按住摇杆/长按技能的 down 等不到 up;
2. 角色像在乱打 —— 1 和 3 被校准到同一处, 切人切错, 后面用错角色的连招轴;
3. 登录页光标看不见 —— 见 TestCloudHideCursor。
"""

import os
import sys
import unittest
from unittest.mock import Mock, patch

# 和其他投屏测试一致: 先把 sys.path 指到运行副本, 否则先导入的 ok.* 会把
# src 解析成命名空间包, 同进程里后面的测试 import src.* 全崩。
WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
if WORK and os.path.isdir(WORK):
    os.chdir(WORK)
    if WORK not in sys.path:
        sys.path.insert(0, WORK)

from ok.device.interaction_methods import pynput as pynput_mod  # noqa: E402
from ok.device.interaction_methods.phone_mirror_desktop import (  # noqa: E402
    DesktopPhoneMirrorInteraction,
)
from src import phone_mirror_keymap as keymap  # noqa: E402


class _FakeController:
    def __init__(self):
        self.released = []
        self.pressed = []

    def release(self, key):
        self.released.append(key)

    def press(self, key):
        self.pressed.append(key)


class PynputReleaseAllTest(unittest.TestCase):

    def _interaction(self):
        it = pynput_mod.PynputInteraction.__new__(pynput_mod.PynputInteraction)
        it._pressed_keys = set()
        it._pressed_buttons = set()
        return it

    def test_release_all_drains_recorded_inputs(self):
        it = self._interaction()
        mouse_ctrl = _FakeController()
        key_ctrl = _FakeController()
        it._pressed_buttons.add('left')
        it._pressed_buttons.add('right')
        it._pressed_keys.add((key_ctrl, 'w'))
        it._pressed_keys.add((key_ctrl, 'space'))

        with patch('pynput.mouse.Controller', return_value=mouse_ctrl):
            released = it.release_all(force=True)

        self.assertEqual(sorted(mouse_ctrl.released), ['left', 'right'])
        self.assertEqual(sorted(key_ctrl.released), ['space', 'w'])
        self.assertEqual(released, 4)
        # 收尾之后不能还留着"按着"的记录, 否则下一次会重复 release
        self.assertEqual(it._pressed_buttons, set())
        self.assertEqual(it._pressed_keys, set())

    def test_release_all_is_noop_without_recorded_inputs(self):
        it = self._interaction()
        self.assertEqual(it.release_all(force=True), 0)

    def test_send_key_down_then_up_leaves_nothing(self):
        it = self._interaction()
        ctrl = _FakeController()
        it.clickable = Mock(return_value=True)
        it._key_controller = Mock(return_value=(ctrl, 'w'))
        it.send_key_down('w')
        self.assertIn((ctrl, 'w'), it._pressed_keys)
        it.send_key_up('w')
        self.assertEqual(it._pressed_keys, set())
        self.assertEqual(ctrl.released, ['w'])


class SwitchKeyCollisionTest(unittest.TestCase):

    def _interaction(self, collisions):
        it = DesktopPhoneMirrorInteraction.__new__(DesktopPhoneMirrorInteraction)
        it._switch_collisions = list(collisions)
        it.click_ratio = Mock(return_value=True)
        return it

    def test_blocked_switch_key_is_not_delivered(self):
        it = self._interaction([('1', '3')])
        with patch.object(keymap, 'lookup', return_value=(0.89, 0.25)):
            # 3 号和 1 号校准在同一处: 点了只会切回同一个人, 必须拒发让上层改点头像
            self.assertFalse(it.send_key('3'))
        it.click_ratio.assert_not_called()

    def test_earlier_switch_key_still_works(self):
        it = self._interaction([('1', '3')])
        with patch.object(keymap, 'lookup', return_value=(0.89, 0.25)):
            self.assertTrue(it.send_key('1'))
        it.click_ratio.assert_called_once()

    def test_other_keys_unaffected(self):
        it = self._interaction([('1', '3')])
        with patch.object(keymap, 'lookup', return_value=(0.65, 0.49)):
            self.assertTrue(it.send_key('e'))
        it.click_ratio.assert_called_once()

    def test_no_collision_keeps_all_switch_keys(self):
        it = self._interaction([])
        with patch.object(keymap, 'lookup', return_value=(0.89, 0.25)):
            self.assertTrue(it.send_key('3'))
        it.click_ratio.assert_called_once()


class SwitchCollisionDetectionTest(unittest.TestCase):

    def test_detects_shared_point(self):
        mapping = {'1': [0.8922, 0.2508], '2': [0.887, 0.3832], '3': [0.8937, 0.2492],
                   'e': [0.7411, 0.6904]}
        self.assertEqual(keymap.switch_collisions(mapping), [('1', '3')])

    def test_separated_points_have_no_collision(self):
        mapping = {'1': [0.10, 0.20], '2': [0.10, 0.40], '3': [0.10, 0.60]}
        self.assertEqual(keymap.switch_collisions(mapping), [])

    def test_missing_switch_keys_are_ignored(self):
        self.assertEqual(keymap.switch_collisions({'e': [0.1, 0.2]}), [])


if __name__ == '__main__':
    unittest.main()
