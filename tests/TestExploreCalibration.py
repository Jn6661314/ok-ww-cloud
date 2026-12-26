# 世界坐标 <-> 地图像素线性校准的离线单测。
# 用已知 (origin, scale) 生成样本再解回来：解不出来或者残差门槛失效，后面 P1 点地图就会偏。
import math
import os
import sys
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from src.explore.calibration import LinearCalibration, Sample, solve

# 取自 IMAO scene-calibrations 的 Tethys 一例，量级和真实值一致。
TRUE_ORIGIN = (8593.0048, 1408.6209)
TRUE_SCALE = 1.2055


def make_samples(origin=TRUE_ORIGIN, scale=TRUE_SCALE, points=None, noise=None):
    points = points or [(-120.0, 340.0), (890.0, -1550.0), (2100.0, 800.0), (-3200.0, 1200.0)]
    samples = []
    for index, (game_x, game_y) in enumerate(points):
        map_x = origin[0] + scale * game_x
        map_y = origin[1] + scale * game_y
        if noise:
            map_x += noise[index % len(noise)]
            map_y -= noise[index % len(noise)]
        samples.append(Sample(game_x, game_y, map_x, map_y))
    return samples


class TestSolve(unittest.TestCase):

    def test_recovers_known_transform(self):
        samples = make_samples()
        calibration = solve(samples)
        self.assertAlmostEqual(TRUE_ORIGIN[0], calibration.origin_x, places=4)
        self.assertAlmostEqual(TRUE_ORIGIN[1], calibration.origin_y, places=4)
        self.assertAlmostEqual(TRUE_SCALE, calibration.scale, places=6)
        self.assertLess(calibration.rms(samples), 1e-6)

    def test_two_samples_are_enough(self):
        samples = make_samples(points=[(10.0, 20.0), (-500.0, 750.0)])
        calibration = solve(samples)
        self.assertAlmostEqual(TRUE_SCALE, calibration.scale, places=6)

    def test_noisy_samples_fail_usable_gate(self):
        samples = make_samples(noise=[3.0, -4.0, 5.0, -2.0])
        calibration = solve(samples)
        self.assertFalse(calibration.is_usable(samples))
        self.assertGreater(calibration.max_error(samples), 2.0)

    def test_single_sample_rejected(self):
        with self.assertRaises(ValueError):
            solve(make_samples(points=[(1.0, 2.0)]))

    def test_degenerate_samples_rejected(self):
        # 四个点重合：设计矩阵秩不够，解不出唯一位移+缩放。
        same = make_samples(points=[(5.0, 5.0)] * 4)
        with self.assertRaises(ValueError):
            solve(same)


class TestMapping(unittest.TestCase):

    def setUp(self):
        self.calibration = LinearCalibration(*TRUE_ORIGIN, TRUE_SCALE)

    def test_world_to_map_matches_formula(self):
        map_x, map_y = self.calibration.world_to_map(100.0, -200.0)
        self.assertAlmostEqual(TRUE_ORIGIN[0] + TRUE_SCALE * 100, map_x)
        self.assertAlmostEqual(TRUE_ORIGIN[1] - TRUE_SCALE * 200, map_y)

    def test_roundtrip(self):
        for point in ((0.0, 0.0), (-1234.5, 9876.5), (1000.0, -1000.0)):
            back = self.calibration.map_to_world(*self.calibration.world_to_map(*point))
            self.assertTrue(all(math.isclose(a, b, abs_tol=1e-6) for a, b in zip(point, back)))

    def test_zero_scale_cannot_invert(self):
        with self.assertRaises(ZeroDivisionError):
            LinearCalibration(0.0, 0.0, 0.0).map_to_world(1.0, 1.0)

    def test_dict_roundtrip(self):
        restored = LinearCalibration.from_dict(self.calibration.to_dict())
        self.assertEqual(self.calibration, restored)

    def test_empty_samples_give_nan_not_crash(self):
        self.assertNotEqual(self.calibration.rms([]), self.calibration.rms([]))
        self.assertNotEqual(self.calibration.max_error([]), self.calibration.max_error([]))
        self.assertFalse(self.calibration.is_usable([]))


if __name__ == '__main__':
    unittest.main()
