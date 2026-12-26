# 大地图取点（P2）离线单测：图像识别 + 平移规划 + 整个取点回路。
# 图片都是现场画的，不依赖实机截图；1:1 平移用假 task 模拟。
import os
import sys
import unittest

import cv2
import numpy as np

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from src.explore.game_map import MapView
from src.explore.map_click import (
    MAX_OUT_PIXELS_PER_UNIT,
    MAX_PAN_STEP,
    SAFE_BOX,
    MapClicker,
    MapClickResult,
    find_player_arrow,
    find_zoom_handle,
    in_safe_box,
    pan_to_reach,
    to_bgr,
)

W, H = 1600, 900


def _blank(bgr=True):
    img = np.zeros((H, W, 3), np.uint8)
    img[:] = (60, 50, 40)
    return img


def _draw_arrow(img, cx, cy):
    """画一个亮黄色三角，模拟玩家箭头。"""
    pts = np.array([[cx, cy - 14], [cx - 11, cy + 12], [cx + 11, cy + 12]], np.int32)
    cv2.fillPoly(img, [pts], (0, 255, 255))
    return img


def _draw_handle(img, y, track=(1496, 285, 1524, 595)):
    x_mid = (track[0] + track[2]) // 2
    pts = np.array([[x_mid, y - 7], [x_mid + 11, y], [x_mid, y + 7], [x_mid - 11, y]], np.int32)
    cv2.fillPoly(img, [pts], (250, 250, 250))
    return img


class TestImageHelpers(unittest.TestCase):

    def test_arrow_centroid(self):
        img = _draw_arrow(_blank(), 500, 400)
        arrow = find_player_arrow(img)
        self.assertIsNotNone(arrow)
        self.assertAlmostEqual(arrow[0], 500, delta=2.0)
        self.assertAlmostEqual(arrow[1], 402, delta=3.0)
        self.assertGreater(arrow[2], 60)

    def test_arrow_absent_on_empty_map(self):
        self.assertIsNone(find_player_arrow(_blank()))

    def test_tiny_yellow_speck_ignored(self):
        img = _blank()
        cv2.circle(img, (500, 400), 2, (0, 255, 255), -1)
        self.assertIsNone(find_player_arrow(img))

    def test_arrow_on_right_panel_ignored(self):
        img = _draw_arrow(_blank(), int(W * 0.96), 450)
        self.assertIsNone(find_player_arrow(img))

    def test_handle_position(self):
        for y in (300.0, 377.0, 580.0):
            img = _draw_handle(_blank(), y)
            found = find_zoom_handle(img)
            self.assertIsNotNone(found, y)
            self.assertAlmostEqual(found, y, delta=2.0)

    def test_handle_absent(self):
        self.assertIsNone(find_zoom_handle(_blank()))

    def test_to_bgr_fixes_rgb_frames(self):
        rgb_frame = _draw_arrow(_blank(), 700, 450)[:, :, ::-1].copy()  # 反过来当 RGB
        fixed = to_bgr(rgb_frame)
        arrow = find_player_arrow(fixed)
        self.assertIsNotNone(arrow)
        self.assertAlmostEqual(arrow[0], 700, delta=2.0)

    def test_to_bgr_keeps_bgr_frames(self):
        bgr_frame = _draw_arrow(_blank(), 700, 450)
        fixed = to_bgr(bgr_frame)
        self.assertTrue(np.array_equal(fixed, bgr_frame))

    def test_rejects_non_image(self):
        with self.assertRaises(ValueError):
            to_bgr(np.zeros((10, 10)))


class TestPanPlanning(unittest.TestCase):

    def test_inside_box_needs_no_pan(self):
        self.assertEqual(pan_to_reach(800, 450), (0.0, 0.0))

    def test_right_overflow_pulls_left(self):
        dx, dy = pan_to_reach(SAFE_BOX[2] + 100, 450)
        self.assertAlmostEqual(dx, -100.0)
        self.assertEqual(dy, 0.0)

    def test_left_overflow_pushes_right(self):
        dx, _dy = pan_to_reach(SAFE_BOX[0] - 50, 450)
        self.assertAlmostEqual(dx, 50.0)

    def test_vertical_overflow(self):
        _dx, dy = pan_to_reach(800, SAFE_BOX[3] + 200)
        self.assertAlmostEqual(dy, -200.0)
        _dx, dy = pan_to_reach(800, SAFE_BOX[1] - 300)
        self.assertAlmostEqual(dy, 300.0)

    def test_single_step_is_clamped(self):
        dx, dy = pan_to_reach(5000, -5000)
        self.assertLessEqual(abs(dx), MAX_PAN_STEP)
        self.assertLessEqual(abs(dy), MAX_PAN_STEP)

    def test_safe_box_edges(self):
        self.assertTrue(in_safe_box(SAFE_BOX[0], SAFE_BOX[1]))
        self.assertFalse(in_safe_box(SAFE_BOX[0] - 1, 450))
        self.assertFalse(in_safe_box(800, SAFE_BOX[3] + 1))


class FakeTask:
    """假 task：按 1:1 平移模拟地图内容移动，记录所有输入。"""

    def __init__(self, arrow=(800.0, 450.0), width=W, height=H):
        self.arrow = list(arrow)
        self.width = width
        self.height = height
        self.clicks = []
        self.scrolls = []
        self.swipes = []
        self.keys = []

    def next_frame(self):
        img = np.zeros((self.height, self.width, 3), np.uint8)
        img[:] = (60, 50, 40)
        _draw_arrow(img, self.arrow[0], self.arrow[1])
        return img

    def click(self, x, y, **_kwargs):
        self.clicks.append((x, y))

    def scroll(self, x, y, count):
        self.scrolls.append((x, y, count))

    def swipe(self, from_x, from_y, to_x, to_y, **_kwargs):
        self.swipes.append((from_x, from_y, to_x, to_y))
        self.arrow[0] += to_x - from_x   # 1:1：内容跟手走
        self.arrow[1] += to_y - from_y

    def send_key(self, key, **_kwargs):
        self.keys.append(key)

    def sleep(self, _seconds):
        return None


class TestMapClickerLoop(unittest.TestCase):

    def test_click_when_target_already_visible(self):
        task = FakeTask()
        clicker = MapClicker(task)
        result = clicker.click_world((0.0, 0.0), (0.0, 0.0))
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result.px, 800.0, delta=2.0)
        # 三角图形质心比几何中心低 ~3px（真机箭头同样不对称，实测偏 1~2px）。
        self.assertAlmostEqual(result.py, 450.0, delta=4.0)
        self.assertEqual(len(task.clicks), 1)
        self.assertEqual(result.pans, ())

    def test_pans_then_clicks_near_measured_scale(self):
        # 右侧超出 100px 的目标：先拖回来再点，落点应回到安全框边缘。
        task = FakeTask()
        clicker = MapClicker(task)
        offset = (SAFE_BOX[2] + 100 - 800) / MAX_OUT_PIXELS_PER_UNIT
        result = clicker.click_world((0.0, 0.0), (offset, 0.0))
        self.assertIsNotNone(result)
        self.assertEqual(len(task.clicks), 1)
        self.assertAlmostEqual(result.px, SAFE_BOX[2], delta=3.0)
        self.assertEqual(len(result.pans), 1)
        self.assertLess(result.pans[0][0], 0)

    def test_pan_limit_gives_up_instead_of_clicking_wildly(self):
        task = FakeTask()
        clicker = MapClicker(task)
        far = (8000.0, 0.0)
        result = clicker.click_world((0.0, 0.0), far, max_pans=1)
        self.assertIsNone(result)
        self.assertEqual(task.clicks, [])

    def test_no_arrow_means_no_click(self):
        task = FakeTask(arrow=(-100.0, -100.0))  # 画面里没有箭头
        clicker = MapClicker(task)
        self.assertIsNone(clicker.click_world((0.0, 0.0), (10.0, 10.0)))
        self.assertEqual(task.clicks, [])

    def test_scale_follows_viewport(self):
        task = FakeTask(width=1280, height=720)
        clicker = MapClicker(task, width=1280, height=720)
        self.assertAlmostEqual(clicker.pixels_per_unit, MAX_OUT_PIXELS_PER_UNIT * 0.8)
        self.assertAlmostEqual(clicker.safe_box[2], SAFE_BOX[2] * 0.8)

    def test_result_serializes(self):
        payload = MapClickResult(800.123, 450.456, 0.47422, ((0.0, -120.0),)).as_dict()
        self.assertEqual(payload['px'], 800.12)
        self.assertEqual(payload['pans'], [[0.0, -120.0]])


class TestScaleConsistency(unittest.TestCase):
    """把 P2 的常数和 P1 的换算对齐：同一点位在两种比例下只差倍数。"""

    def test_max_out_view_covers_more_ground(self):
        out = MapView(800.0, 450.0, MAX_OUT_PIXELS_PER_UNIT)
        inside = MapView(800.0, 450.0, 1.0)
        far = (1000.0, 0.0)
        self.assertLess(abs(out.to_screen(*far, 0.0, 0.0)[0] - 800.0),
                        abs(inside.to_screen(*far, 0.0, 0.0)[0] - 800.0))
        # 横向可见范围：1600px / 0.4742 ≈ 3374 游戏单位
        self.assertAlmostEqual(W / MAX_OUT_PIXELS_PER_UNIT, 3374.0, delta=5.0)


if __name__ == '__main__':
    unittest.main()
