# -*- coding: utf-8 -*-
"""手机投屏: 技能按钮"就绪 / 冷却 / 不知道"判别。

实测依据(云·鸣潮 189 真机帧):
  - 同一技能图标就绪时模板分 0.99, 进了冷却遮罩掉到 0.507 并偏 8 dev px;
  - 同状态帧间噪声极小(局部变化率 <= 0.02)。
所以用"相对自己就绪时的亮度"判, 不用任何固定模板阈值。

帧是"场景底 + 按钮块"合成的: 副本暗场里场景整体变暗, 按钮也跟着暗,
但那是曝光不是冷却 —— 用按钮外圈的亮度当参考把两者分开(见 DARK_SCENE_*）。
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
SCENE = 46          # 普通场景/HUD 底板
BUTTON_READY = 170  # 就绪的按钮
BUTTON_COOL = 100   # 盖了冷却遮罩的按钮


def frame(scene=SCENE, button=None, shape=SHAPE, point=POINT):
    """整帧铺场景亮度, 再把按钮那一块填成 button(不填=整帧同亮度)。"""
    img = np.full(shape, int(scene), dtype='uint8')
    if button is not None:
        x0, y0, x1, y1 = sks.button_rect(shape, point)
        img[y0:y1, x0:x1] = int(button)
    return img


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


class SceneRingTest(unittest.TestCase):

    def test_ring_excludes_button_itself(self):
        rect = sks.button_rect(SHAPE, POINT)
        scene = sks.scene_features(frame(SCENE, BUTTON_READY), rect)
        self.assertIsNotNone(scene)
        # 外圈只看按钮之外的那一圈: 亮按钮不该把参考值抬高
        self.assertAlmostEqual(SCENE, scene['mean'], delta=1)

    def test_ring_tracks_global_darkening(self):
        rect = sks.button_rect(SHAPE, POINT)
        bright = sks.scene_features(frame(46, 170), rect)['mean']
        dark = sks.scene_features(frame(26, 100), rect)['mean']
        self.assertLess(dark, bright * 0.7)


class TrackerTest(unittest.TestCase):

    def test_first_bright_frame_builds_baseline_and_is_ready(self):
        tracker = sks.SkillStateTracker()
        state, info = tracker.observe(frame(button=BUTTON_READY), POINT)
        self.assertEqual(state, sks.READY)
        self.assertEqual(tracker.ready_mean, BUTTON_READY)

    def test_darkened_button_is_cooldown(self):
        tracker = sks.SkillStateTracker()
        self.assertEqual(tracker.observe(frame(button=BUTTON_READY), POINT)[0], sks.READY)
        state, info = tracker.observe(frame(button=BUTTON_COOL), POINT)
        self.assertEqual(state, sks.COOLDOWN, '亮度掉到 59% 就是被冷却遮罩盖住了')
        self.assertAlmostEqual(info['ratio'], 0.588, places=2)

    def test_back_to_bright_is_ready_again(self):
        tracker = sks.SkillStateTracker()
        tracker.observe(frame(button=BUTTON_READY), POINT)
        self.assertEqual(tracker.observe(frame(button=BUTTON_COOL), POINT)[0], sks.COOLDOWN)
        self.assertEqual(tracker.observe(frame(button=172), POINT)[0], sks.READY)

    def test_blank_frame_never_reads_as_cooldown(self):
        tracker = sks.SkillStateTracker()
        tracker.observe(frame(button=BUTTON_READY), POINT)
        state, info = tracker.observe(frame(3), POINT)
        self.assertEqual(state, sks.UNKNOWN, 'MuMu 偶发纯黑截图, 不能当成冷却')
        self.assertIn('黑', info['reason'])

    def test_dark_first_sight_is_unknown_not_ready(self):
        tracker = sks.SkillStateTracker()
        state, _ = tracker.observe(frame(button=60), POINT)
        self.assertEqual(state, sks.UNKNOWN, '第一次看到就是暗的, 说明不了任何事')
        self.assertIsNone(tracker.ready_mean)

    def test_uncalibrated_point_is_unknown(self):
        tracker = sks.SkillStateTracker()
        state, info = tracker.observe(frame(button=BUTTON_READY), None)
        self.assertEqual(state, sks.UNKNOWN)
        self.assertIn('坐标', info['reason'])

    def test_slight_exposure_drift_stays_silent(self):
        tracker = sks.SkillStateTracker()
        tracker.observe(frame(button=BUTTON_READY), POINT)
        state, _ = tracker.observe(frame(button=158), POINT)  # 93% 曝光漂移
        self.assertEqual(state, sks.UNKNOWN, '漂移不该被判成就绪或冷却')

    def test_describe_mentions_state_in_chinese(self):
        text = sks.describe(sks.COOLDOWN, {'mean': 100, 'dark_ratio': 0.4, 'baseline': 170})
        self.assertIn('冷却', text)
        self.assertIn('100', text)


class DarkSceneTest(unittest.TestCase):
    """暗场(副本里光线整体变暗)不能被当成冷却 —— 这是 4C 打不赢的主因之一。"""

    def test_global_darkening_is_not_cooldown(self):
        tracker = sks.SkillStateTracker()
        tracker.observe(frame(46, BUTTON_READY), POINT)          # 亮处建基线
        # 进了暗场: 场景 46 -> 26, 按钮 170 -> 96(等比), 绝对亮度掉了 44%
        state, info = tracker.observe(frame(26, 96), POINT)
        self.assertEqual(state, sks.UNKNOWN, '整块画面一起变暗, 不能判冷却')
        self.assertIn('暗场', info['reason'])
        self.assertLess(info['scene_ratio'], 0.7)

    def test_rebaselined_in_dark_scene_still_detects_real_cooldown(self):
        tracker = sks.SkillStateTracker()
        tracker.observe(frame(46, BUTTON_READY), POINT)
        for _ in range(8):                                        # 暗场里跟住曝光
            tracker.observe(frame(26, 96), POINT)
        state, info = tracker.observe(frame(26, 52), POINT)        # 真的盖了遮罩
        self.assertEqual(state, sks.COOLDOWN, '暗场里重新建好基线后, 真冷却要能判出来')
        self.assertLess(info['ratio'], 0.6)

    def test_dark_scene_does_not_poison_baseline_when_returning_to_light(self):
        tracker = sks.SkillStateTracker()
        tracker.observe(frame(46, BUTTON_READY), POINT)
        for _ in range(8):
            tracker.observe(frame(26, 96), POINT)
        state, _ = tracker.observe(frame(46, BUTTON_READY), POINT)  # 回到亮处
        self.assertIn(state, (sks.READY, sks.UNKNOWN), '回到亮处不该被误判成冷却')


if __name__ == '__main__':
    unittest.main()
