"""编队识别抓帧回退 + 多画面比例槽位候选的回归测试。

复现 2026-12-05 的 bug: executor.nullable_frame() 在 executor 线程刚启动时
返回 None, 而 task.frame 有画面 → 手动识别 0 秒报"头像不足两个"。
以及投屏画面区在 2.2:1 / 1.71:1 间抖动, 单一 y 标定框不到头像。
"""

import os
import sys
import types
import unittest
from types import SimpleNamespace

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
os.chdir(WORK)
sys.path.insert(0, WORK)

import numpy as np  # noqa: E402

from src.task import BaseWWTask as bwt  # noqa: E402


class _ProbeTask:
    """轻量对象承载 BaseWWTask 的识别方法, 绕开 BaseTask.frame 只读 property。"""

    def __init__(self, nullable, task_frame, executor_frame, sw, sh):
        self._nullable = nullable
        self._task_frame = task_frame
        self.screen_width = sw
        self.screen_height = sh
        self.executor = SimpleNamespace(
            nullable_frame=lambda: nullable, frame=executor_frame)

    @property
    def frame(self):
        return self._task_frame


def make_task(nullable=None, task_frame=None, executor_frame=None, sw=2378, sh=1080):
    task = _ProbeTask(nullable, task_frame, executor_frame, sw, sh)
    for name in ('_android_detect_frame', 'android_team_bar_snapshot'):
        setattr(task, name, types.MethodType(getattr(bwt.BaseWWTask, name), task))
    return task


class DetectFrameFallbackTest(unittest.TestCase):

    def test_prefers_nullable_frame(self):
        a = np.zeros((1080, 2378, 3), dtype=np.uint8)
        b = np.zeros((1080, 2378, 3), dtype=np.uint8) + 1
        task = make_task(nullable=a, task_frame=b)
        self.assertIs(task._android_detect_frame(), a)

    def test_falls_back_to_task_frame_when_nullable_none(self):
        # 这就是线上 bug: nullable None, task.frame 有画面
        b = np.zeros((1080, 2378, 3), dtype=np.uint8) + 1
        task = make_task(nullable=None, task_frame=b)
        self.assertIs(task._android_detect_frame(), b)

    def test_falls_back_to_executor_frame(self):
        c = np.zeros((1080, 1851, 3), dtype=np.uint8) + 2
        task = make_task(nullable=None, task_frame=None, executor_frame=c)
        self.assertIs(task._android_detect_frame(), c)

    def test_returns_none_when_no_frame(self):
        task = make_task(nullable=None, task_frame=None, executor_frame=None)
        self.assertIsNone(task._android_detect_frame())


class SnapshotUsesActualFrameSizeTest(unittest.TestCase):

    def test_boxes_follow_actual_frame_width_not_screen_width(self):
        # 画面区抖到 1851 宽, screen_width 仍是 2378 —— 框必须按 1851 算,
        # 否则整体右移几百像素, 头像框落空。
        frame = np.zeros((1080, 1851, 3), dtype=np.uint8)
        task = make_task(nullable=frame)
        canvas, boxes = task.android_team_bar_snapshot(scale=0.58)
        self.assertEqual(list(canvas.shape), [1080, 1851, 3])
        self.assertEqual(len(boxes), 3)
        # 头像是 x≈0.909*1851≈1683, 缩放后框中心应围绕那一带(1590~1683)
        centers = [b.x + b.width / 2 for b in boxes]
        self.assertTrue(all(1500 < c < 1750 for c in centers), centers)

    def test_custom_slot_y_positions_change_boxes(self):
        frame = np.zeros((1080, 2378, 3), dtype=np.uint8)
        task = make_task(nullable=frame)
        _, default_boxes = task.android_team_bar_snapshot(scale=0.58)
        _, custom_boxes = task.android_team_bar_snapshot(
            scale=0.58, slot_y=(0.10, 0.20, 0.30))
        self.assertLess(custom_boxes[0].y, default_boxes[0].y)


class SlotYCandidatesTest(unittest.TestCase):

    def test_has_multiple_ratio_candidates(self):
        self.assertGreaterEqual(len(bwt.ANDROID_CHAR_SLOT_Y_CANDIDATES), 2)
        # 第一组必须是 2026-12-15 实机抓帧标定(旧 0.277/0.417 帧上偏低)
        self.assertAlmostEqual(bwt.ANDROID_CHAR_SLOT_Y_CANDIDATES[0][0], 0.240, places=2)
        self.assertAlmostEqual(bwt.ANDROID_CHAR_SLOT_Y_CANDIDATES[0][1], 0.366, places=2)

    def test_x_candidates_exist(self):
        # 实机 x=0.880(2.1:1 帧), 旧标定 0.909(2.2:1 帧) 都要保留
        self.assertIn(0.880, bwt.ANDROID_CHAR_CENTER_X_CANDIDATES)
        self.assertIn(0.909, bwt.ANDROID_CHAR_CENTER_X_CANDIDATES)


if __name__ == '__main__':
    unittest.main()
