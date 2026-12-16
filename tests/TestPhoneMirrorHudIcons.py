"""手机投屏按钮自动定位: 换角色也能认(圆盘几何) + 固定 UI 图标(形状指纹)。

老实现只认"白色笔画 + 面积最大", 角色图标一变(彩色/复杂图形)就全乱:
实机 2400x1080 上把普攻认成闪避、大招认成声骸。这里锁住两条新路径:

1. 圆盘几何: 图标不是白线稿时, 用 Hough 圆盘 + 相对普攻的偏移分类;
2. 固定图标: 跳跃/闪避/锁敌/F2/F4 与角色无关, 用 32x32 形状指纹 IoU 认,
   与背景、分辨率、HUD 缩放都无关。
"""

import importlib.util
import os
import sys
import unittest

import cv2
import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, os.path.join(REPO, 'src', filename))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


detect = _load('hud_icon_detect', 'phone_mirror_button_detect.py')
UI_DIR = os.path.join(REPO, 'assets', 'phone_ui')


def disc_frame(w=1200, h=540, seed=3, fill_brightness=120):
    """深色背景 + 右下角四个角色按钮圆盘(图标是彩色块, 不是白线稿)。"""
    rng = np.random.default_rng(seed)
    frame = rng.integers(40, 90, (h, w, 3), dtype=np.uint8)
    centers = {
        'attack': (0.8095, 0.7858, 46 / 1080),
        'e': (0.7389, 0.8701, 34 / 1080),
        'q': (0.7411, 0.6904, 34 / 1080),
        'r': (0.6930, 0.7786, 34 / 1080),
        'space': (0.8789, 0.7002, 34 / 1080),
    }
    for xr, yr, rr in centers.values():
        cx, cy, r = int(xr * w), int(yr * h), int(rr * h)
        cv2.circle(frame, (cx, cy), r, (70, 70, 70), -1, cv2.LINE_AA)
        cv2.circle(frame, (cx, cy), r, (200, 200, 200), 2, cv2.LINE_AA)
        # 彩色图标(橙红), 完全不是白色笔画 —— 老实现整个瞎
        cv2.circle(frame, (cx, cy), max(3, r // 2), (30, 90, 220), -1, cv2.LINE_AA)
    return frame, centers


class CharacterAgnosticButtonsTest(unittest.TestCase):

    def test_discs_found_without_white_icons(self):
        frame, centers = disc_frame()
        discs = detect.find_button_discs(frame)
        self.assertGreaterEqual(len(discs), 4)
        h, w = frame.shape[:2]
        for key in ('attack', 'e', 'q', 'space'):
            xr, yr, _ = centers[key]
            self.assertTrue(
                any(abs(cx / w - xr) < 0.02 and abs(cy / h - yr) < 0.02
                    for cx, cy, _ in discs), f'{key} 圆盘没找到: {discs}')

    def test_relative_offsets_map_buttons_for_non_white_icons(self):
        frame, centers = disc_frame()
        result = detect.suggest_keymap(frame)
        self.assertIn('attack', result.mapping)
        for key in ('attack', 'e', 'q', 'space'):
            self.assertIn(key, result.mapping, result.reasons)
            xr, yr, _ = centers[key]
            x, y = result.mapping[key]
            self.assertAlmostEqual(x, xr, delta=0.025, msg=key)
            self.assertAlmostEqual(y, yr, delta=0.03, msg=key)
        self.assertLess(result.mapping['space'][1], result.mapping['attack'][1])

    def test_fake_background_circle_is_not_attack(self):
        # 背景上一个更大的假圆: 以前"面积最大"就会把它当普攻。
        frame, centers = disc_frame()
        h, w = frame.shape[:2]
        cv2.circle(frame, (int(0.70 * w), int(0.95 * h)), int(0.075 * h),
                   (150, 150, 150), 2, cv2.LINE_AA)
        result = detect.suggest_keymap(frame)
        x, y = result.mapping['attack']
        self.assertAlmostEqual(x, centers['attack'][0], delta=0.03)
        self.assertAlmostEqual(y, centers['attack'][1], delta=0.03)


class FixedUiIconTest(unittest.TestCase):

    @staticmethod
    def _icon_mask(label):
        icon = cv2.imread(os.path.join(UI_DIR, f'{label}.png'))
        assert icon is not None, label
        return detect.white_mask(icon)

    @classmethod
    def _paste(cls, frame, label, xr, yr, size):
        """把模板的白线稿裁紧后按 size 贴到 frame 上(模拟手机 HUD 的同一套 art)。"""
        mask = cls._icon_mask(label)
        ys, xs = np.nonzero(mask)
        crop = mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
        crop = cv2.resize(crop, (size, size), interpolation=cv2.INTER_NEAREST)
        h, w = frame.shape[:2]
        x0, y0 = int(xr * w), int(yr * h)
        frame[y0:y0 + size, x0:x0 + size] = np.where(
            crop[..., None] > 0, 255, frame[y0:y0 + size, x0:x0 + size])
        return x0 + size / 2, y0 + size / 2

    def test_templates_come_from_repo_assets(self):
        templates = detect.load_ui_icon_templates(force=True)
        self.assertEqual(detect.ui_icon_dir(), UI_DIR)
        for label in ('space', 'dodge', 'f2', 'battle_pass', 'activity_trace'):
            self.assertIn(label, templates)
        self.assertEqual(templates['f2'].shape, (detect.SHAPE_SIDE,) * 2)

    def test_shape_signature_is_scale_invariant(self):
        mask = self._icon_mask('f2')
        base = detect.shape_signature(mask)
        self.assertGreater(detect.shape_iou(base, base), 0.99)
        for fx, need in ((0.7, 0.68), (1.0, 0.99), (1.3, 0.70)):
            scaled = detect.shape_signature(
                cv2.resize(mask, None, fx=fx, fy=fx,
                           interpolation=cv2.INTER_AREA if fx < 1 else cv2.INTER_CUBIC))
            self.assertGreater(detect.shape_iou(base, scaled), need, f'fx={fx}')
        # 0.5 倍会掉细节, 但仍在阈值 0.48 之上, 不至于漏认
        half = detect.shape_signature(
            cv2.resize(mask, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA))
        self.assertGreater(detect.shape_iou(base, half), detect.SHAPE_IOU_MIN)

    def test_finds_f2_icon_pasted_at_other_scale(self):
        frame = np.full((540, 1200, 3), 60, dtype=np.uint8)
        self._paste(frame, 'f2', 0.75, 0.04, 40)
        self._paste(frame, 'battle_pass', 0.85, 0.04, 40)
        icons = detect.detect_ui_icons(frame)
        self.assertIn('f2', icons)
        self.assertLess(abs(icons['f2']['center'][0] / 1200 - 0.77), 0.03)
        self.assertIn('battle_pass', icons)

    def test_finds_activity_trace_tab_icon_on_left_side(self):
        frame = np.full((540, 1200, 3), 60, dtype=np.uint8)
        cx, cy = self._paste(frame, 'activity_trace', 0.05, 0.15, 40)
        icons = detect.detect_ui_icons(frame)
        self.assertIn('activity_trace', icons)
        self.assertLess(abs(icons['activity_trace']['center'][0] / 1200 - 0.05), 0.03)
        # 分离笔画分组后的中心会稍偏向月牙/外框合并区，给 6% 容差。
        self.assertLess(abs(icons['activity_trace']['center'][1] / 540 - 0.15), 0.06)

    def test_suggest_keymap_maps_ui_entry_icons(self):
        frame = np.full((540, 1200, 3), 60, dtype=np.uint8)
        self._paste(frame, 'f2', 0.60, 0.04, 32)
        self._paste(frame, 'battle_pass', 0.70, 0.04, 32)
        result = detect.suggest_keymap(frame)
        self.assertIn('f2', result.mapping)
        self.assertIn('battle_pass', result.mapping)
        self.assertIn('f2', result.icons)
        self.assertAlmostEqual(result.mapping['f2'][0], 0.61, delta=0.03)


if __name__ == '__main__':
    unittest.main()
