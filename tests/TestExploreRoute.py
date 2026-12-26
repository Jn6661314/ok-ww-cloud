# 路线规划（P3-④）离线单测：走 or 传、挑哪个信标、点位检索、执行回路。
# 只用一个假 clicker，不碰画面/输入。
import os
import sys
import unittest
from types import SimpleNamespace

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from src.explore.route import (
    LANDING_TOLERANCE,
    TELEPORT_GAIN,
    WALK_THRESHOLD,
    plan_route,
    pick_point,
    run_route,
    search_points,
)
from src.explore.teleport import Beacon

PLAYER = (0.0, 0.0)


def _beacon(name, x, y, layer='8', level_text=''):
    return Beacon(name=name, x=x, y=y, layer=layer, level_text=level_text)


class TestPlanRouteWalk(unittest.TestCase):

    def test_close_target_walks(self):
        plan = plan_route((300.0, 400.0), PLAYER, [_beacon('小型信标', 0, 0)])
        # 500 单位 < WALK_THRESHOLD，哪怕信标就在脚下也不传
        self.assertEqual(plan.mode, 'walk')
        self.assertAlmostEqual(plan.direct, 500.0)
        self.assertIsNone(plan.beacon)

    def test_threshold_is_inclusive(self):
        plan = plan_route((WALK_THRESHOLD, 0.0), PLAYER, [])
        self.assertEqual(plan.mode, 'walk')

    def test_no_beacons_still_walks(self):
        plan = plan_route((5000.0, 0.0), PLAYER, [])
        self.assertEqual(plan.mode, 'walk')
        self.assertAlmostEqual(plan.direct, 5000.0)
        self.assertIn('没有可用信标', plan.reason)

    def test_bad_beacon_entries_ignored(self):
        plan = plan_route((5000.0, 0.0), PLAYER, [None, None])
        self.assertEqual(plan.mode, 'walk')


class TestPlanRouteTeleport(unittest.TestCase):

    def test_far_target_picks_beacon_closest_to_target(self):
        # 共线信标的「总路程」永远等于直接距离，所以必须用离线信标才测得出取舍
        beacons = [
            _beacon('小型信标', 100.0, 0.0),        # 离玩家最近，落地还剩 4900
            _beacon('中枢信标', 4800.0, 300.0),     # 落地只剩 hypot(200,300)=360
        ]
        plan = plan_route((5000.0, 0.0), PLAYER, beacons)
        self.assertEqual(plan.mode, 'teleport')
        self.assertEqual(plan.beacon.name, '中枢信标')
        self.assertAlmostEqual(plan.remaining, 360.555, delta=0.01)
        self.assertLessEqual(plan.remaining, TELEPORT_GAIN * plan.direct)
        self.assertAlmostEqual(plan.saved, plan.direct - plan.remaining)

    def test_prefers_shorter_remaining_not_nearest_beacon(self):
        beacons = [
            _beacon('小型信标', 50.0, 0.0),         # 贴着玩家，落地还剩 4950
            _beacon('中枢信标', 4900.0, 0.0),       # 落地只剩 100
        ]
        plan = plan_route((5000.0, 0.0), PLAYER, beacons)
        self.assertEqual(plan.mode, 'teleport')
        self.assertEqual(plan.beacon.name, '中枢信标')
        self.assertAlmostEqual(plan.remaining, 100.0)

    def test_tie_breaks_on_beacon_nearer_player(self):
        beacons = [
            _beacon('小型信标', 6000.0, 0.0),       # 离目标 1000，但绕到玩家身后
            _beacon('小型信标', 4000.0, 0.0),       # 离目标也是 1000，离玩家更近
        ]
        plan = plan_route((5000.0, 0.0), PLAYER, beacons)
        self.assertAlmostEqual(plan.beacon.x, 4000.0)

    def test_beacon_far_from_target_is_not_worth_it(self):
        # 落地后还要走 4100 单位（直接 5000，超过 0.75 倍）→ 不传
        plan = plan_route((5000.0, 0.0), PLAYER, [_beacon('小型信标', 900.0, 0.0)])
        self.assertEqual(plan.mode, 'walk')
        self.assertIn('不值得传', plan.reason)

    def test_gain_is_configurable(self):
        beacons = [_beacon('小型信标', 900.0, 0.0)]
        self.assertEqual(plan_route((5000.0, 0.0), PLAYER, beacons, gain=0.75).mode, 'walk')
        self.assertEqual(plan_route((5000.0, 0.0), PLAYER, beacons, gain=0.95).mode, 'teleport')

    def test_walk_threshold_is_configurable(self):
        beacons = [_beacon('小型信标', 650.0, 0.0)]
        self.assertEqual(plan_route((700.0, 0.0), PLAYER, beacons).mode, 'teleport')
        self.assertEqual(
            plan_route((700.0, 0.0), PLAYER, beacons, walk_threshold=1000.0).mode, 'walk')

    def test_plan_dict_is_serialisable(self):
        plan = plan_route((5000.0, 0.0), PLAYER, [_beacon('中枢信标', 4900.0, 100.0,
                                                          level_text='-2/1')])
        data = plan.as_dict()
        self.assertEqual(data['mode'], 'teleport')
        self.assertEqual(data['beacon'], '中枢信标')
        self.assertEqual(data['beacon_at'], [4900.0, 100.0])
        self.assertEqual(data['target'], [5000.0, 0.0])
        self.assertIn('reason', data)


class TestSearchPoints(unittest.TestCase):

    POINTS = [
        SimpleNamespace(item_id='1', name='遗恨的葬列·波莱莫斯', x=12421.0, y=-2962.0),
        SimpleNamespace(item_id='2', name='小型信标', x=12127.0, y=-3033.0),
        SimpleNamespace(item_id='3', name='小型信标', x=11780.0, y=-3040.0),
        SimpleNamespace(item_id='4', name='结晶波片', x=12000.0, y=-2900.0),
    ]

    def test_exact_match_first(self):
        found = search_points(self.POINTS, '结晶波片')
        self.assertEqual(found[0].name, '结晶波片')

    def test_punctuation_insensitive(self):
        found = search_points(self.POINTS, '遗恨的葬列波莱莫斯')
        self.assertEqual(found[0].item_id, '1')

    def test_partial_name_matches(self):
        found = search_points(self.POINTS, '波莱莫斯')
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].item_id, '1')

    def test_empty_keyword_returns_nothing(self):
        self.assertEqual(search_points(self.POINTS, '  '), [])

    def test_limit_is_respected(self):
        self.assertEqual(len(search_points(self.POINTS, '小型信标', limit=1)), 1)
        self.assertEqual(search_points(self.POINTS, '小型信标', limit=0), [])

    def test_unknown_keyword_returns_nothing(self):
        self.assertEqual(search_points(self.POINTS, '绝无此物'), [])

    def test_pick_point_uses_nearest_instance(self):
        point = pick_point(self.POINTS, '小型信标', player=(11700.0, -3000.0))
        self.assertEqual(point.item_id, '3')
        point = pick_point(self.POINTS, '小型信标', player=(12200.0, -3000.0))
        self.assertEqual(point.item_id, '2')

    def test_pick_point_without_search_hit(self):
        self.assertIsNone(pick_point(self.POINTS, '绝无此物', player=PLAYER))


class FakeClicker:
    """MapClicker 的最小替身：记录调用、按预设回值。"""

    def __init__(self, *, clicked=None, landed=None, position=None, player=(0.0, 0.0)):
        self.clicked = clicked
        self.landed = landed
        self.position = position
        self.player = player
        self.calls = []
        self.logs = []

    def log(self, message):
        self.logs.append(message)

    def close(self):
        self.calls.append('close')
        return True

    def click_point(self, target, expect=None, **_kwargs):
        self.calls.append(('click_point', target, expect))
        return self.clicked

    def teleport_beacon(self, beacon, expect=None):
        self.calls.append(('teleport_beacon', getattr(beacon, 'name', None)))
        return self.landed

    def read_player(self, tries=2, reference=None):
        self.calls.append(('read_player', reference))
        return SimpleNamespace(x=self.player[0], y=self.player[1])


def _click_result(verified=True, title='目标'):
    return SimpleNamespace(as_dict=lambda: {'verified': verified, 'panel_title': title},
                           verified=verified)


class TestRunRoute(unittest.TestCase):

    def test_walk_mode_clicks_point(self):
        clicker = FakeClicker(clicked=_click_result())
        plan = plan_route((300.0, 0.0), PLAYER, [])
        result = run_route(clicker, plan, expect='目标')
        self.assertTrue(result.ok)
        self.assertEqual(clicker.calls[-1][0], 'click_point')
        self.assertEqual(result.remaining, plan.direct)

    def test_walk_mode_failure(self):
        clicker = FakeClicker(clicked=None)
        result = run_route(clicker, plan_route((300.0, 0.0), PLAYER, []))
        self.assertFalse(result.ok)
        self.assertIn('点不出', result.error)

    def test_walk_mode_wrong_panel(self):
        clicker = FakeClicker(clicked=_click_result(verified=False))
        result = run_route(clicker, plan_route((300.0, 0.0), PLAYER, []), expect='目标')
        self.assertFalse(result.ok)
        self.assertIn('别的点位', result.error)

    def test_teleport_mode_reports_remaining(self):
        clicker = FakeClicker(landed=5.0, player=(4000.0, 0.0))
        plan = plan_route((5000.0, 0.0), PLAYER, [_beacon('中枢信标', 3900.0, 0.0)])
        self.assertEqual(plan.mode, 'teleport')
        result = run_route(clicker, plan)
        self.assertTrue(result.ok)
        self.assertAlmostEqual(result.landed, 5.0)
        self.assertAlmostEqual(result.remaining, 1000.0)
        self.assertIn(('teleport_beacon', '中枢信标'), clicker.calls)

    def test_teleport_failure(self):
        clicker = FakeClicker(landed=None)
        plan = plan_route((5000.0, 0.0), PLAYER, [_beacon('中枢信标', 3900.0, 0.0)])
        result = run_route(clicker, plan)
        self.assertFalse(result.ok)
        self.assertIn('传送', result.error)

    def test_landing_tolerance_is_shared_with_teleport(self):
        from src.explore.map_click import TELEPORT_OK_DISTANCE
        self.assertEqual(LANDING_TOLERANCE, TELEPORT_OK_DISTANCE)


if __name__ == '__main__':
    unittest.main(verbosity=2)
