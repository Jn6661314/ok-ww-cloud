# -*- coding: utf-8 -*-
"""手机投屏切人: 点完头像必须再识别一次确认, 并且要能说出"当前识别到谁"。

背景(实测):
  - 投屏画面里"点出去了" != "游戏收到了": 触点没命中、技能特效顶掉、按钮被盖住
    都是静默失败;
  - 切人动画期间队伍栏还没刷新, 点完立刻反查会读到旧角色 —— 历史版本就是因为
    这个误判把校验整个删掉, 结果从"误判失败"变成"永远报成功", 脚本随后用错角色
    的连招轴打怪(用户看到的"乱打");
  - 动态世界里前后帧 diff 完全不可用(静止 2s 全帧变化率 0.80), 判断状态只能
    "再识别一次", 而且要给它一个时间窗。
"""
import os
import sys
import unittest

import numpy as np

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
if os.path.isdir(WORK):
    os.chdir(WORK)
sys.path.insert(0, WORK)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.task.BaseWWTask import BaseWWTask  # noqa: E402

TEAM = ('Labels.char_aemeath', 'Labels.char_verina', 'Labels.char_denia')


def fake_frame(height=860, width=1864):
    return np.zeros((height, width, 3), dtype='uint8')


def slot(name, bar_y, bar_cx, score=0.9, index=0):
    return {'index': index, 'name': name, 'score': score, 'bar': (bar_y, bar_cx, 90.0)}


def bare_task(slots=None, configured=TEAM):
    task = object.__new__(BaseWWTask)
    task.touch = type('T', (), {'is_phone_mirror': True})()
    task.android_config = {}
    task.logs = []
    task.tr = lambda s: s
    task.log_info = lambda msg: task.logs.append(msg)
    task.log_debug = lambda msg: task.logs.append(msg)
    task.log_warning = lambda msg: task.logs.append(msg)
    task.android_configured_team = lambda: configured
    task.android_team_avatar_slots = lambda frame=None, allowed=None: (fake_frame(), slots or [])
    task.android_maybe_learn_team_bar = lambda slots, frame, **kw: 0
    task.sleep = lambda *a, **kw: None
    task.next_frame = lambda *a, **kw: None
    return task


class TeamStateTest(unittest.TestCase):

    def test_missing_avatar_is_current_char(self):
        task = bare_task(slots=[slot('Labels.char_verina', 200.0, 1700.0),
                                slot('Labels.char_denia', 320.0, 1700.0, index=1)])
        state = task.android_team_state()
        self.assertEqual(state['current_index'], 0)
        self.assertIn('aemeath', state['current_name'])
        self.assertEqual(len(state['visible']), 2)

    def test_invisible_bar_gives_reason(self):
        state = bare_task(slots=[]).android_team_state()
        self.assertIsNone(state['current_index'])
        self.assertIn('不可见', state['reason'])

    def test_duplicate_names_are_rejected(self):
        # 两个槽位认成同一个人 = 识别串位, 这时候绝不能反推"谁在场"
        state = bare_task(slots=[slot('Labels.char_verina', 200.0, 1700.0),
                                 slot('Labels.char_verina', 320.0, 1700.0, index=1)]).android_team_state()
        self.assertIsNone(state['current_index'])
        self.assertIn('串位', state['reason'])

    def test_wrong_visible_count_gives_reason(self):
        state = bare_task(slots=[slot('Labels.char_verina', 200.0, 1700.0)]).android_team_state()
        self.assertIsNone(state['current_index'])
        self.assertIn('凑不出', state['reason'])

    def test_unrecognised_avatar_is_listed_for_calibration(self):
        state = bare_task(slots=[slot(None, 200.0, 1700.0, score=0.0),
                                 slot('Labels.char_denia', 320.0, 1700.0, index=1)]).android_team_state()
        self.assertEqual(len(state['visible']), 2)
        self.assertIsNone(state['visible'][0]['label'], '认不出的槽位要留在列表里, 校准界面才能画出来')


class TeamStateLogTest(unittest.TestCase):

    def test_log_shows_detected_current_char(self):
        task = bare_task(slots=[slot('Labels.char_verina', 200.0, 1700.0),
                                slot('Labels.char_denia', 320.0, 1700.0, index=1)])
        task.android_log_team_state(force=True)
        text = '\n'.join(task.logs)
        self.assertIn('当前出战', text)
        self.assertIn('aemeath', text, '输出里必须能看到识别到的角色名')
        self.assertIn('待命', text)

    def test_log_is_deduplicated(self):
        task = bare_task(slots=[slot('Labels.char_verina', 200.0, 1700.0),
                                slot('Labels.char_denia', 320.0, 1700.0, index=1)])
        task.android_log_team_state()
        first = len(task.logs)
        task.android_log_team_state()
        self.assertEqual(len(task.logs), first, '状态没变就不该重复刷屏')

    def test_log_says_unknown_with_reason(self):
        task = bare_task(slots=[])
        task.android_log_team_state(force=True)
        text = '\n'.join(task.logs)
        self.assertIn('未识别', text)
        self.assertIn('不可见', text)


class ConfirmSwitchTest(unittest.TestCase):

    def test_confirms_when_bar_shows_target(self):
        task = bare_task()
        task.android_team_state = lambda *a, **kw: {'current_index': 1, 'current_label': '维里奈',
                                                    'visible': [], 'reason': 'ok'}
        self.assertTrue(task.android_confirm_switch(1, timeout=0.5))

    def test_fails_after_two_disagreements(self):
        task = bare_task()
        reads = []
        task.android_team_state = lambda *a, **kw: reads.append(1) or {
            'current_index': 0, 'current_label': '爱弥斯', 'visible': [], 'reason': 'ok'}
        self.assertFalse(task.android_confirm_switch(1, timeout=5))
        self.assertEqual(len(reads), 2, '连续两次认成别人就该判失败, 不要等到超时')

    def test_no_conclusion_when_bar_unreadable(self):
        task = bare_task()
        task.android_team_state = lambda *a, **kw: {
            'current_index': None, 'current_label': None, 'visible': [], 'reason': '队伍栏不可见'}
        self.assertIsNone(task.android_confirm_switch(1, timeout=0.05),
                          '认不出来时不能硬报成功, 也不能硬报失败')

    def test_non_int_target_is_not_confirmed(self):
        self.assertIsNone(bare_task().android_confirm_switch(None))


if __name__ == '__main__':
    unittest.main()
