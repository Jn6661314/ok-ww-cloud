# 传送锚点（信标）数据层单测：分层解析、去重、取最近。
# 用现场构造的 payload，不依赖抓下来的缓存文件。
import os
import sys
import tempfile
import unittest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from src.explore.teleport import (
    BEACON_NAMES,
    Beacon,
    dedupe,
    load_beacons,
    nearest,
    nearest_beacon,
    parse_layer,
)


def _payload():
    return [
        {'name': '小型信标', 'location': [
            {'x': 1212700, 'y': -303300, 'id': 11, 'level': 3},
            {'x': 1178000, 'y': -304000, 'id': 12, 'level': '-2/1'},
        ]},
        {'name': '中枢信标', 'location': [{'x': 1133200, 'y': -303700, 'id': 13}]},
        {'name': '无法者', 'location': [{'x': 1209100, 'y': -282800, 'id': 14}]},
        {'name': '爆爆飞弹犬', 'location': []},
    ]


class TestParseLayer(unittest.TestCase):

    def test_only_beacons_kept(self):
        got = parse_layer(_payload(), layer='8')
        self.assertEqual(len(got), 3)
        self.assertTrue(all(b.name in BEACON_NAMES for b in got))

    def test_coordinates_divided(self):
        got = parse_layer(_payload(), layer='8')
        self.assertAlmostEqual(got[0].x, 12127.0)
        self.assertAlmostEqual(got[0].y, -3033.0)
        self.assertEqual(got[0].layer, '8')
        self.assertEqual(got[0].beacon_id, 11)

    def test_non_numeric_level_kept_as_text(self):
        got = parse_layer(_payload(), layer='8')
        weird = [b for b in got if b.beacon_id == 12][0]
        self.assertEqual(weird.level, 0)          # 取不出整数记 0
        self.assertEqual(weird.level_text, '-2/1')
        self.assertAlmostEqual(weird.x, 11780.0)

    def test_bad_coordinates_skipped(self):
        payload = [{'name': '小型信标', 'location': [{'x': 'oops', 'y': 1}, {'x': 100, 'y': 200}]}]
        got = parse_layer(payload)
        self.assertEqual(len(got), 1)
        self.assertAlmostEqual(got[0].x, 1.0)

    def test_empty_payload(self):
        self.assertEqual(parse_layer([]), [])
        self.assertEqual(parse_layer(None), [])


class TestNearest(unittest.TestCase):

    def setUp(self):
        self.beacons = parse_layer(_payload(), layer='8')

    def test_nearest_sorted_by_distance(self):
        got = nearest(self.beacons, (12035.0, -2937.0), limit=3)
        distances = [b.distance_to((12035.0, -2937.0)) for b in got]
        self.assertEqual(distances, sorted(distances))

    def test_nearest_beacon_single(self):
        got = nearest_beacon(self.beacons, (12035.0, -2937.0))
        self.assertIsNotNone(got)
        self.assertEqual(got.beacon_id, 11)       # (12127,-3033) 最近

    def test_limit_zero(self):
        self.assertEqual(nearest(self.beacons, (0.0, 0.0), limit=0), [])
        self.assertIsNone(nearest_beacon([], (0.0, 0.0)))


class TestDedupe(unittest.TestCase):

    def test_same_beacon_across_layers_collapsed(self):
        a = Beacon('小型信标', 100.0, 200.0, layer='8', beacon_id=1)
        b = Beacon('小型信标', 101.0, 201.0, layer='900', beacon_id=1)
        c = Beacon('小型信标', 400.0, 200.0, layer='8', beacon_id=2)
        self.assertEqual(len(dedupe([a, b, c])), 2)

    def test_empty(self):
        self.assertEqual(dedupe([]), [])


class TestLoadBeacons(unittest.TestCase):

    def test_reads_all_layers_from_dir(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            for layer in ('8', '900'):
                with open(os.path.join(tmp, f'position-{layer}.json'), 'w', encoding='utf-8') as handle:
                    json.dump(_payload(), handle)
            got = load_beacons(tmp)
        self.assertEqual(len(got), 6)             # 两层各 3 个
        self.assertEqual({b.layer for b in got}, {'8', '900'})

    def test_missing_dir_is_empty(self):
        self.assertEqual(load_beacons(os.path.join(tempfile.gettempdir(), 'no-such-kuro-dir')), [])

    def test_broken_json_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, 'position-8.json'), 'w', encoding='utf-8') as handle:
                handle.write('{not json')
            self.assertEqual(load_beacons(tmp), [])


if __name__ == '__main__':
    unittest.main()
