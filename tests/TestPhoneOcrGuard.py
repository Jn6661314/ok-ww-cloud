"""OCR 预算守卫（src/phone_ocr_guard.py）的单元测试。"""

import os
import sys
import unittest

WORK = os.environ.get(
    'OKWW_WORK',
    r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
if not os.path.isdir(WORK):
    WORK = os.environ.get('OKWW_WORK', os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(WORK)
sys.path.insert(0, WORK)

from src.phone_ocr_guard import (  # noqa: E402
    BUDGET, DET_SIDE_LIMIT, MAX_REGION_AREA, OcrBudgetError, Watch, budget_for,
    check_budget, effective_det_side, region_area, require_region, timeit)


class RequireRegionTest(unittest.TestCase):
    def test_none_rejected(self):
        with self.assertRaises(OcrBudgetError):
            require_region(None)

    def test_bad_shape_rejected(self):
        with self.assertRaises(OcrBudgetError):
            require_region((0.0, 0.1, 0.2))

    def test_zero_area_rejected(self):
        with self.assertRaises(OcrBudgetError):
            require_region((0.3, 0.3, 0.3, 0.5))

    def test_full_frame_rejected(self):
        with self.assertRaises(OcrBudgetError):
            require_region((0.0, 0.0, 1.0, 1.0))

    def test_wide_region_rejected(self):
        with self.assertRaises(OcrBudgetError):
            require_region((0.0, 0.0, 1.0, 0.95))

    def test_normal_band_ok(self):
        region = (0.0, 0.0, 0.35, 0.18)
        self.assertEqual(require_region(region), region)
        self.assertAlmostEqual(region_area(region), 0.063, places=4)

    def test_max_area_matches_anchor_module(self):
        from src import phone_anchor

        self.assertAlmostEqual(phone_anchor.MAX_REGION_AREA, MAX_REGION_AREA)


class BudgetTest(unittest.TestCase):
    def test_budget_table(self):
        self.assertAlmostEqual(budget_for('hud'), 0.10)
        self.assertAlmostEqual(budget_for('panel'), 0.25)
        self.assertAlmostEqual(budget_for('tap'), 0.60)
        with self.assertRaises(KeyError):
            budget_for('whatever')

    def test_det_side_never_upscales(self):
        # 小裁切保持原尺寸（老实现 min/480 会把 596x146 放大，白花三倍算力）
        self.assertEqual(effective_det_side(596, 146), 146)
        # 大图缩到短边 960
        self.assertEqual(effective_det_side(2400, 1080), DET_SIDE_LIMIT)

    def test_check_budget(self):
        rows = [('panel', 0.21), ('hud', 0.12)]
        self.assertEqual(check_budget(rows, 'panel'), [])
        # 同一 kind 内比较：hud 的 0.12 超了 0.10
        self.assertEqual(check_budget([('hud', 0.12)], 'hud'), [('hud', 0.12, 0.10)])
        # 不传 kind 只做记录，不判预算
        self.assertEqual(check_budget(rows), [])


class WatchTest(unittest.TestCase):
    def test_record_and_stats(self):
        watch = Watch()
        for value in (0.05, 0.075, 0.15):
            watch.record('hud_bar', value, kind='hud')
        self.assertEqual(watch.samples['hud_bar'].count, 3)
        self.assertAlmostEqual(watch.mean('hud_bar'), 0.2750 / 3, places=4)
        self.assertAlmostEqual(watch.max_of('hud_bar'), 0.15)
        # 0.15 超过 hud 预算 0.10，记一条超预算
        overruns = watch.check_budget()
        self.assertEqual(len(overruns), 1)
        self.assertEqual(overruns[0][0], 'hud_bar')

    def test_snapshot_and_slowest(self):
        watch = Watch()
        watch.record('a', 0.3, kind='panel')
        watch.record('b', 1.4, kind='full')
        snapshot = watch.snapshot()
        self.assertEqual(snapshot['a']['kind'], 'panel')
        self.assertEqual(watch.slowest(1)[0][0], 'b')

    def test_timeit_records_even_on_error(self):
        watch = Watch()
        with self.assertRaises(RuntimeError):
            with timeit(watch, 'boom', kind='panel'):
                raise RuntimeError('x')
        self.assertEqual(watch.samples['boom'].count, 1)

    def test_reset(self):
        watch = Watch()
        watch.record('a', 0.5, kind='hud')
        watch.reset()
        self.assertEqual(watch.snapshot(), {})
        self.assertEqual(watch.check_budget(), [])

    def test_budget_constants_are_reachable(self):
        self.assertIn('coord', BUDGET)


if __name__ == '__main__':
    unittest.main(verbosity=2)
