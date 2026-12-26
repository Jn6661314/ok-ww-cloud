# 通道顺序自校准的回归测试：同一场景的 BGR 帧与 RGB 帧必须得到同样结论。
# 背景：云游戏帧有时是 RGB（画面偏橙、黄箭头变青），旧的「全图黄像素数」判据
# 会把暖色世界判成 BGR，于是世界被当成大地图，按 m 白按、拖拽落空。
import os
import sys
import unittest

import cv2
import numpy as np

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from src.explore.map_click import (
    MINIMAP_BOX,
    SAFE_BOX,
    MapClicker,
    find_player_arrow,
    fix_order,
    to_bgr,
)

W, H = 1600, 900


def _arrow(img, cx, cy):
    pts = np.array([[cx, cy - 14], [cx - 11, cy + 12], [cx + 11, cy + 12]], np.int32)
    cv2.fillPoly(img, [pts], (0, 255, 255))  # BGR 纯黄
    return img


def _world_frame():
    """暖色世界（大量橙棕），小地图里有黄箭头——正是当年翻车的场景。"""
    img = np.zeros((H, W, 3), np.uint8)
    img[:] = (60, 95, 150)          # BGR：偏棕的暖色地面
    cv2.rectangle(img, (0, 0), (W, 220), (40, 70, 120), -1)
    _arrow(img, 105, 100)           # 左上小地图里的玩家箭头
    return img


def _map_frame():
    """大地图：无小地图箭头，可点区里有箭头，右侧缩放手柄。"""
    img = np.zeros((H, W, 3), np.uint8)
    img[:] = (28, 24, 20)
    _arrow(img, 800, 450)
    cv2.rectangle(img, (1496, 285), (1524, 595), (90, 90, 90), -1)
    cv2.rectangle(img, (1496, 500), (1524, 530), (250, 250, 250), -1)
    return img


def _rgb(frame):
    return np.ascontiguousarray(frame[:, :, ::-1])


def _to_rgb(frame):
    return np.ascontiguousarray(frame[:, :, ::-1])


class _Task:
    def __init__(self, frame):
        self.frame = frame
        self.clicks = []

    def next_frame(self):
        return self.frame


class TestChannelOrder(unittest.TestCase):

    def test_bgr_world_is_left_alone(self):
        img, swapped = fix_order(_world_frame())
        self.assertFalse(swapped)
        self.assertIsNotNone(find_player_arrow(img, MINIMAP_BOX))

    def test_rgb_world_is_swapped(self):
        img, swapped = fix_order(_to_rgb(_world_frame()))
        self.assertTrue(swapped)
        self.assertIsNotNone(find_player_arrow(img, MINIMAP_BOX))

    def test_warm_scene_no_longer_fools_the_old_heuristic(self):
        """整幅偏棕时「全图黄像素」的投票是反的，但区域投票仍然正确。"""
        frame = _to_rgb(_world_frame())
        img = to_bgr(frame)
        self.assertIsNotNone(find_player_arrow(img, MINIMAP_BOX))

    def test_bgr_map_frame(self):
        img, swapped = fix_order(_map_frame())
        self.assertFalse(swapped)
        self.assertIsNotNone(find_player_arrow(img, SAFE_BOX))

    def test_rgb_map_frame(self):
        img, swapped = fix_order(_to_rgb(_map_frame()))
        self.assertTrue(swapped)
        self.assertIsNotNone(find_player_arrow(img, SAFE_BOX))

    def test_blank_frame_uses_hint(self):
        blank = np.zeros((H, W, 3), np.uint8)
        _img, swapped = fix_order(blank)
        self.assertFalse(swapped)
        _img, swapped = fix_order(blank, prefer_swap=True)
        self.assertTrue(swapped)

    def test_bad_shape_still_raises(self):
        with self.assertRaises(ValueError):
            to_bgr(np.zeros((10, 10)))


class TestMapClickerOrderCache(unittest.TestCase):

    def test_world_frame_in_rgb_is_not_read_as_map(self):
        clicker = MapClicker(_Task(_to_rgb(_world_frame())))
        self.assertFalse(clicker.map_open())

    def test_map_frame_in_rgb_is_read_as_map(self):
        clicker = MapClicker(_Task(_to_rgb(_map_frame())))
        self.assertTrue(clicker.map_open())

    def test_order_survives_frames_without_arrows(self):
        """面板盖住箭头时判不出来，沿用上一帧的结论（否则会来回翻）。"""
        clicker = MapClicker(_Task(_to_rgb(_map_frame())))
        self.assertTrue(clicker.map_open())
        self.assertTrue(clicker._swap)
        blank = np.zeros((H, W, 3), np.uint8)
        clicker.task = _Task(blank)
        clicker.grab()
        self.assertTrue(clicker._swap)


if __name__ == '__main__':
    unittest.main(verbosity=2)
