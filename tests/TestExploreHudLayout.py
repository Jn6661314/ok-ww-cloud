# HUD 参考布局换算的离线单测：参考 1600x900 上的实测数值，换到真机画幅要落回同一处。
# 三条锚定依据见 src/explore/hud_layout.py 顶部说明（2560x1600 小地图 246px、贴下边等）。
import os
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from src.explore.hud_layout import (
    COORDINATE_READOUT,
    CTC_HEIGHT,
    CTC_WIDTH,
    MINIMAP,
    Pixels,
    ctc_strip_width,
    layout_for,
)


class TestLayoutScale(unittest.TestCase):

    def test_16_by_9_scale_is_width_ratio(self):
        self.assertAlmostEqual(1920 / 1600, layout_for(1920, 1080).scale)
        self.assertAlmostEqual(2.4, layout_for(3840, 2160).scale)

    def test_16_by_10_uses_min_ratio(self):
        # 2560x1600：宽比 1.6、高比 1.78，实测取小的那个。
        self.assertAlmostEqual(1.6, layout_for(2560, 1600).scale)

    def test_invalid_size_rejected(self):
        for width, height in ((0, 900), (1600, 0), (-1, 100)):
            with self.assertRaises(ValueError):
                layout_for(width, height)


class TestAnchors(unittest.TestCase):

    def test_minimap_width_matches_measured_246px_at_2560x1600(self):
        box = layout_for(2560, 1600).map_box(MINIMAP)
        self.assertEqual((48, 37), (box.x1, box.y1))
        self.assertEqual(246, box.width)

    def test_left_top_box_scales_from_origin(self):
        box = layout_for(3840, 2160).map_box(MINIMAP)
        self.assertEqual((72, 55), (box.x1, box.y1))
        self.assertEqual(round(MINIMAP.width * 2.4), box.width)

    def test_bottom_anchor_keeps_gap_to_client_bottom(self):
        # 1920x1200：scale = 1.2，读数框对底边的空隙保持 (900-865)*1.2 = 42px。
        layout = layout_for(1920, 1200)
        box = layout.map_box(COORDINATE_READOUT)
        self.assertEqual(1158, box.y1)
        self.assertEqual(1200, box.y2)
        self.assertEqual(42, layout.height - box.y1)

    def test_center_anchor_centers_on_client(self):
        layout = layout_for(2560, 1600)
        center = 1600 / 2
        self.assertAlmostEqual(layout.width / 2, layout.map_x(center, 'center'))
        self.assertAlmostEqual(layout.height / 2, layout.map_y(900 / 2, 'center'))

    def test_unknown_anchor_rejected(self):
        layout = layout_for(1600, 900)
        with self.assertRaises(ValueError):
            layout.map_x(100, 'middle')
        with self.assertRaises(ValueError):
            layout.map_y(100, 'middle')

    def test_box_clamped_into_client(self):
        layout = layout_for(320, 200)   # 极小客户区，任何框都不能越界
        for box in (MINIMAP, COORDINATE_READOUT):
            pixels = layout.map_box(box)
            self.assertGreaterEqual(pixels.x1, 0)
            self.assertGreaterEqual(pixels.y1, 0)
            self.assertLessEqual(pixels.x2, layout.width)
            self.assertLessEqual(pixels.y2, layout.height)


class TestCtcStrip(unittest.TestCase):

    def test_strip_width_is_ten_times_line_height(self):
        self.assertEqual(10 * 21, ctc_strip_width(21))
        self.assertEqual(16, ctc_strip_width(1))   # 下限 16，避免宽高比爆掉

    def test_coordinate_boxes_returns_narrowed_strip(self):
        readout, strip = layout_for(2560, 1600).coordinate_boxes()
        self.assertLessEqual(strip.height, 10 * CTC_HEIGHT)
        self.assertIsInstance(readout, Pixels)
        self.assertIsInstance(strip, Pixels)
        self.assertEqual(10 * strip.height, strip.width)

    def test_strip_sits_inside_readout_row(self):
        readout, strip = layout_for(1920, 1080).coordinate_boxes()
        # 长条是读数框下面那一行，x 起点一致（都贴左边），y 在读数框内或紧贴其下。
        self.assertEqual(readout.x1, strip.x1)
        self.assertGreaterEqual(strip.y1, readout.y1)
        self.assertLessEqual(strip.y2, readout.y2)

    def test_clamp_keeps_left_edge(self):
        layout = layout_for(3840, 2160)
        strip = Pixels(10, 20, 1000, 60)
        clamped = layout.clamp_ctc_strip(strip)
        self.assertEqual((10, 20, 10 + 10 * 40, 60),
                         (clamped.x1, clamped.y1, clamped.x2, clamped.y2))

    def test_wider_than_limit_left_untouched(self):
        narrow = Pixels(10, 20, 40, 60)
        self.assertEqual(narrow, layout_for(1600, 900).clamp_ctc_strip(narrow))


if __name__ == '__main__':
    unittest.main()
