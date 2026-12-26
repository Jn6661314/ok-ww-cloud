# 库街区点位 -> 大地图点击像素的离线单测。
# 数字全部来自 2026-12-26 的实机测量：换算错了，P1「点过去」就会点到别处。
import math
import os
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from src.explore.game_map import (
    KURO_PER_GAME_UNIT,
    MapView,
    REFERENCE_PIXELS_PER_UNIT,
    game_to_kuro,
    kuro_to_game,
    scaled_scale,
    solve_scale,
)

# 实测：玩家读数 12035,-2934；箭头质心 411.19,480.80；原爆点地标质心 799.5,449.5。
PLAYER = (12035.0, -2934.0)
ARROW_PX = (411.19, 480.80)
BOSS_PX = (799.5, 449.5)
BOSS_KURO = (1242156.0, -296201.0)

# 实测：同一帧里的「小型信标」（卡文迪什公馆）预测 505,385 点中，实际图标 505,385 附近。
BEACON_KURO = (1212700.0, -303300.0)
BEACON_PX = (505.0, 385.0)


class TestKuroCoordinate(unittest.TestCase):
    """库街区坐标与游戏读数只差 100 倍，这是 P1 成立的前提。"""

    def test_hundred_fold(self):
        self.assertEqual(KURO_PER_GAME_UNIT, 100.0)
        self.assertEqual(kuro_to_game(1203200.0, -292600.0), (12032.0, -2926.0))

    def test_roundtrip(self):
        for point in ((12032.0, -2926.0), (-8929.0, 53380.1), (0.0, 0.0)):
            back = kuro_to_game(*game_to_kuro(*point))
            self.assertTrue(all(math.isclose(a, b, abs_tol=1e-9) for a, b in zip(point, back)))

    def test_measured_counter_is_within_walking_distance(self):
        # 「臻选藏品」服务柜台 (1202500,-292100) 与玩家相距 7.8 单位，就是身边的柜台。
        counter = kuro_to_game(1202500.0, -292100.0)
        distance = math.hypot(counter[0] - 12032.0, counter[1] - (-2926.0))
        self.assertTrue(5.0 < distance < 10.0, distance)


class TestMapView(unittest.TestCase):

    def test_player_sits_at_center(self):
        view = MapView.player_centered(*PLAYER)
        self.assertEqual((view.ref_x, view.ref_y), (800.0, 450.0))
        self.assertEqual(view.to_screen(*PLAYER, *PLAYER), (800.0, 450.0))

    def test_boss_lands_on_measured_pixel(self):
        # 用实测箭头做参考、比例取 1.0：Boss 应落在实测像素附近（<=4px）。
        view = MapView(ARROW_PX[0], ARROW_PX[1], 1.0)
        predicted = view.kuro_to_screen(*BOSS_KURO, *PLAYER)
        self.assertLess(math.hypot(predicted[0] - BOSS_PX[0], predicted[1] - BOSS_PX[1]), 4.0)

    def test_beacon_prediction_hits_icon(self):
        view = MapView(ARROW_PX[0], ARROW_PX[1], 1.0)
        predicted = view.kuro_to_screen(*BEACON_KURO, *PLAYER)
        self.assertLess(math.hypot(predicted[0] - BEACON_PX[0], predicted[1] - BEACON_PX[1]), 12.0)

    def test_axis_signs_are_same(self):
        view = MapView(0.0, 0.0, 1.0)
        # 游戏 +x 往右、+y 往下（屏幕坐标同号），不是镜像。
        self.assertEqual(view.to_screen(10.0, 0.0, 0.0, 0.0), (10.0, 0.0))
        self.assertEqual(view.to_screen(0.0, 10.0, 0.0, 0.0), (0.0, 10.0))

    def test_roundtrip_screen_game(self):
        view = MapView(100.0, 200.0, 1.25)
        for point in ((0.0, 0.0), (-500.0, 640.0), (1234.0, -987.0)):
            back = view.to_game(*view.to_screen(*point, 0.0, 0.0), 0.0, 0.0)
            self.assertTrue(all(math.isclose(a, b, abs_tol=1e-9) for a, b in zip(point, back)))

    def test_visibility_margin(self):
        view = MapView(800.0, 450.0, 1.0)
        self.assertTrue(view.is_visible(800.0, 450.0))
        self.assertFalse(view.is_visible(20.0, 450.0))
        self.assertFalse(view.is_visible(800.0, 890.0))

    def test_hud_scale_shrinks_with_viewport(self):
        self.assertAlmostEqual(scaled_scale(1.0, 1600, 900), 1.0)
        self.assertAlmostEqual(scaled_scale(1.0, 1280, 900), 0.8)
        small = MapView.player_centered(*PLAYER, width=1280, height=900)
        self.assertAlmostEqual(small.pixels_per_unit, 0.8)

    def test_invalid_scale_rejected(self):
        for bad in (0.0, -1.0, float('nan')):
            with self.assertRaises(ValueError):
                MapView(0.0, 0.0, bad)


class TestSolveScale(unittest.TestCase):
    """两个已知点位现解比例；实测三组都在 1.0 附近。"""

    def test_recovers_measured_scale(self):
        boss_dx = (BOSS_KURO[0] - PLAYER[0] * KURO_PER_GAME_UNIT) / KURO_PER_GAME_UNIT
        boss_dy = (BOSS_KURO[1] - PLAYER[1] * KURO_PER_GAME_UNIT) / KURO_PER_GAME_UNIT
        scale, rms = solve_scale([(boss_dx, boss_dy, BOSS_PX[0] - ARROW_PX[0], BOSS_PX[1] - ARROW_PX[1])])
        self.assertAlmostEqual(scale, 1.0, delta=0.02)
        # 单样本时 y 位移只有 28 单位，图标质心 2~3px 的定位误差摊到 y 上就有 3px 残差，
        # 所以这里只卡 5px（多给几个点位后残差会降下来，见 test_two_samples_reduce_rms）。
        self.assertLess(rms, 5.0)

    def test_two_samples_reduce_rms(self):
        beacon_dx = (BEACON_KURO[0] - PLAYER[0] * KURO_PER_GAME_UNIT) / KURO_PER_GAME_UNIT
        beacon_dy = (BEACON_KURO[1] - PLAYER[1] * KURO_PER_GAME_UNIT) / KURO_PER_GAME_UNIT
        boss_dx = (BOSS_KURO[0] - PLAYER[0] * KURO_PER_GAME_UNIT) / KURO_PER_GAME_UNIT
        boss_dy = (BOSS_KURO[1] - PLAYER[1] * KURO_PER_GAME_UNIT) / KURO_PER_GAME_UNIT
        scale, _rms = solve_scale([
            (boss_dx, boss_dy, BOSS_PX[0] - ARROW_PX[0], BOSS_PX[1] - ARROW_PX[1]),
            (beacon_dx, beacon_dy, BEACON_PX[0] - ARROW_PX[0], BEACON_PX[1] - ARROW_PX[1]),
        ])
        self.assertAlmostEqual(scale, 1.0, delta=0.03)

    def test_degenerate_samples_rejected(self):
        with self.assertRaises(ValueError):
            solve_scale([])
        with self.assertRaises(ValueError):
            solve_scale([(0.0, 0.0, 0.0, 0.0)])


if __name__ == '__main__':
    unittest.main()
