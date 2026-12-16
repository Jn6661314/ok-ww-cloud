# -*- coding: utf-8 -*-
"""手机投屏切人改成"点目标角色自己的头像"。

实测手游队伍栏只画**待命**的两个头像, 位置随出战角色变化; 键位表把 1/2/3
校准在固定屏幕点上, 换人之后同一个键会指到别的角色身上(实测键 1 与 3 落在
同一个头像)。照键硬切必然切错人, 脚本随后用错角色的连招轴打, 表现就是
"完全不按预设编队打、纯粹乱打"。

修复: 血条定位队伍栏 -> 头像模板认出目标角色 -> 点它自己的头像。
"""
import os
import sys
import unittest

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
os.chdir(WORK)
sys.path.insert(0, WORK)

from src.task.BaseWWTask import BaseWWTask  # noqa: E402

TEAM = ('Labels.char_aemeath', 'Labels.char_verina', 'Labels.char_denia')


def fake_frame(height=1080, width=2400):
    import numpy as np
    return np.zeros((height, width, 3), dtype='uint8')


def bare_task(phone_mirror=True, slots=None, configured=TEAM):
    task = object.__new__(BaseWWTask)
    task.touch = type('T', (), {'is_phone_mirror': phone_mirror})()
    task.android_config = {}
    task.logs = []
    task.clicks = []
    task.tr = lambda s: s
    task.log_info = lambda msg: task.logs.append(msg)
    task.log_debug = lambda msg: task.logs.append(msg)
    task.log_warning = lambda msg: task.logs.append(msg)
    task.android_configured_team = lambda: configured
    task.android_team_avatar_slots = lambda frame=None, allowed=None: (fake_frame(), slots or [])
    task.click = lambda x=-1, y=-1, **kwargs: task.clicks.append((x, y, kwargs.get('name')))
    return task


def slot(name, bar_y, bar_cx, score=0.9, index=0):
    return {'index': index, 'name': name, 'score': score, 'bar': (bar_y, bar_cx, 90.0)}


class AvatarSwitchTest(unittest.TestCase):

    def test_clicks_target_avatar_detected_in_team_bar(self):
        task = bare_task(slots=[slot('Labels.char_aemeath', 200.0, 2200.0),
                                slot('Labels.char_denia', 320.0, 2200.0, index=1)])
        self.assertTrue(task.android_switch_by_avatar(2), '待命的德妮娅认出来了就该点她')
        self.assertEqual(len(task.clicks), 1)
        x, y, name = task.clicks[0]
        self.assertEqual(name, 'switch avatar')
        # 点在第二个血条对应的头像框内(右侧队伍栏), 不是屏幕固定比例点
        self.assertGreater(x, 2000)
        self.assertTrue(150 < y < 400, y)

    def test_returns_false_when_target_is_current_char(self):
        # 当前出战角色的头像被收起, 队伍栏只剩另外两人 -> 不该乱点
        task = bare_task(slots=[slot('Labels.char_verina', 200.0, 2200.0),
                                slot('Labels.char_denia', 320.0, 2200.0, index=1)])
        self.assertFalse(task.android_switch_by_avatar(0))
        self.assertEqual(task.clicks, [])

    def test_returns_false_on_low_confidence_avatar(self):
        task = bare_task(slots=[slot('Labels.char_denia', 320.0, 2200.0, score=0.3)])
        self.assertFalse(task.android_switch_by_avatar(2),
                         '头像认不准就不能点, 否则切到别的角色')
        self.assertEqual(task.clicks, [])

    def test_pc_and_mumu_keep_key_path(self):
        task = bare_task(phone_mirror=False, slots=[slot('Labels.char_denia', 320.0, 2200.0)])
        self.assertFalse(task.android_switch_by_avatar(2))

    def test_empty_team_bar_falls_back_to_keys(self):
        task = bare_task(slots=[])
        self.assertFalse(task.android_switch_by_avatar(1))

    def test_unknown_configured_slot_is_ignored(self):
        task = bare_task(slots=[slot('Labels.char_denia', 320.0, 2200.0)], configured=())
        self.assertFalse(task.android_switch_by_avatar(0))


if __name__ == '__main__':
    unittest.main()
