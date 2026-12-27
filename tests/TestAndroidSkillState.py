# -*- coding: utf-8 -*-
"""手机投屏: 技能按钮"就绪 / 冷却 / 不知道"判别。

实测依据(云·鸣潮 189 真机帧):
  - 同一技能图标就绪时模板分 0.99, 进了冷却遮罩掉到 0.507 并偏 8 dev px;
  - 同状态帧间噪声极小(局部变化率 <= 0.02)。
所以用"相对自己就绪时的亮度"判, 不用任何固定模板阈值。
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

from src import android_skill_state as sks  # noqa: E402

SHAPE = (860, 1864, 3)
POINT = (0.735, 0.878)


def frame(value, shape=SHAPE):
    return np.full(shape, int(value), dtype='uint8')


class ButtonRectTest(unittest.TestCase):

    def test_rect_is_square_around_point(self):
        rect = sks.button_rect(SHAPE, POINT)
        self.assertIsNotNone(rect)
        x0, y0, x1, y1 = rect
        self.assertEqual(x1 - x0, y1 - y0)
        self.assertAlmostEqual((x0 + x1) / 2.0, POINT[0] * SHAPE[1], delta=2)
        self.assertAlmostEqual((y0 + y1) / 2.0, POINT[1] * SHAPE[0], delta=2)

    def test_rect_clipped_at_edge(self):
        rect = sks.button_rect(SHAPE, (0.995, 0.995))
        self.assertIsNotNone(rect)
        x0, y0, x1, y1 = rect
        self.assertLessEqual(x1, SHAPE[1])
        self.assertLessEqual(y1, SHAPE[0])

    def test_invalid_point_gives_none(self):
        self.assertIsNone(sks.button_rect(SHAPE, None))
        self.assertIsNone(sks.button_rect(SHAPE, (1.5, 0.5)))
        self.assertIsNone(sks.button_rect(SHAPE, ('x', 0.5)))


class TrackerTest(unittest.TestCase):

    def test_first_bright_frame_builds_baseline_and_is_ready(self):
        tracker = sks.SkillStateTracker()
        state, info = tracker.observe(frame(170), POINT)
        self.assertEqual(state, sks.READY)
        self.assertEqual(tracker.ready_mean, 170)

    def test_darkened_button_is_cooldown(self):
        tracker = sks.SkillStateTracker()
        self.assertEqual(tracker.observe(frame(170), POINT)[0], sks.READY)
        state, info = tracker.observe(frame(100), POINT)
        self.assertEqual(state, sks.COOLDOWN, '亮度掉到 59% 就是被冷却遮罩盖住了')
        self.assertAlmostEqual(info['ratio'], 0.588, places=2)

    def test_back_to_bright_is_ready_again(self):
        tracker = sks.SkillStateTracker()
        tracker.observe(frame(170), POINT)
        self.assertEqual(tracker.observe(frame(100), POINT)[0], sks.COOLDOWN)
        self.assertEqual(tracker.observe(frame(172), POINT)[0], sks.READY)

    def test_blank_frame_never_reads_as_cooldown(self):
        tracker = sks.SkillStateTracker()
        tracker.observe(frame(170), POINT)
        state, info = tracker.observe(frame(3), POINT)
        self.assertEqual(state, sks.UNKNOWN, 'MuMu 偶发纯黑截图, 不能当成冷却')
        self.assertIn('黑', info['reason'])

    def test_dark_first_sight_is_unknown_not_ready(self):
        tracker = sks.SkillStateTracker()
        state, _ = tracker.observe(frame(60), POINT)
        self.assertEqual(state, sks.UNKNOWN, '第一次看到就是暗的, 说明不了任何事')
        self.assertIsNone(tracker.ready_mean)

    def test_uncalibrated_point_is_unknown(self):
        tracker = sks.SkillStateTracker()
        state, info = tracker.observe(frame(170), None)
        self.assertEqual(state, sks.UNKNOWN)
        self.assertIn('坐标', info['reason'])

    def test_slight_exposure_drift_stays_silent(self):
        tracker = sks.SkillStateTracker()
        tracker.observe(frame(170), POINT)
        state, _ = tracker.observe(frame(158), POINT)  # 93% 曝光漂移
        self.assertEqual(state, sks.UNKNOWN, '漂移不该被判成就绪或冷却')

    def test_describe_mentions_state_in_chinese(self):
        text = sks.describe(sks.COOLDOWN, {'mean': 100, 'dark_ratio': 0.4, 'baseline': 170})
        self.assertIn('冷却', text)
        self.assertIn('100', text)


if __name__ == '__main__':
    unittest.main()
