# 库街区点位数据抓取/缓存的离线单测：网络全部用假函数顶替，不产生任何真实请求。
# 覆盖：目录结构、meta 记录、二次运行命中缓存、force 重下、点位归一化与筛选、区域名解析。
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from src.explore import kuro_map_data as kuro

RESOURCE = 'TESTRESOURCE'
STATES = ['903', '900']

COUNTRY = [
    {'name': '上层', 'countrys': [
        {'name': '九域', 'children': [
            {'stateId': 903, 'name': '港区'},
            {'stateId': 900, 'name': '城区'},
        ]},
    ]},
]

POSITION_903 = [
    {'id': 501, 'name': '蝴蝶', 'icon': 'butterfly.png', 'location': [
        {'id': 1, 'x': 1200.5, 'y': -300.0, 'countryId': 9, 'level': '1'},
        {'id': 2, 'x': 1300.0, 'y': -280.0},
        {'id': 3, 'x': None, 'y': 10.0},          # 缺坐标 -> 丢
    ]},
    {'id': 777, 'name': '宝箱', 'location': []},   # 没位置 -> 不出点
]

POSITION_900 = [
    {'id': 501, 'name': '蝴蝶', 'icon': 'butterfly.png', 'location': [
        {'id': 1, 'x': 5.0, 'y': 6.0},             # 与 903 的 location 1 同 id，靠 state 区分
    ]},
]


def fake_static(url, timeout=45.0):
    """按真实静态路径分派：``.../country/<res>/country.json``、``.../position/<state>/position.json``。"""
    if url.endswith('/country.json'):
        return json.dumps(COUNTRY).encode()
    if '/position/903/' in url:
        return json.dumps(POSITION_903).encode()
    if '/position/900/' in url:
        return json.dumps(POSITION_900).encode()
    if '/catalog/' in url and '/903/' in url:
        return json.dumps([{'type': 'material', 'name': '花草'}]).encode()
    if '/catalog/' in url:
        return json.dumps([]).encode()
    raise AssertionError(f'unexpected url: {url}')


def make_api(calls=None):
    calls = calls if calls is not None else []

    def http_get(url, timeout=45.0, body=None):
        calls.append(url)
        if url == kuro.RESOURCE_URL:
            return {'code': 200, 'data': RESOURCE}
        if url == kuro.STATES_URL:
            return {'data': {'state': [{'id': 903}, {'id': 900}]}}
        raise AssertionError(f'unexpected api url: {url}')

    return http_get, calls


class TestFetch(unittest.TestCase):

    def test_writes_meta_and_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            http_get, calls = make_api()
            meta = kuro.fetch(tmp, http_get=http_get, http_bytes=fake_static, log=lambda _: None)

            self.assertEqual(RESOURCE, meta['resource'])
            self.assertEqual(STATES, meta['states'])
            self.assertEqual({'country.json', 'position-903.json', 'position-900.json',
                              'catalog-903.json', 'catalog-900.json'},
                             set(meta['files']))
            for name, info in meta['files'].items():
                self.assertTrue((Path(tmp) / RESOURCE / name).is_file())
                self.assertEqual(64, len(info['sha256']))
                self.assertGreater(info['bytes'], 0)
            self.assertEqual(2, len(calls))   # 只打两个 API，静态资源走 http_bytes

    def test_second_run_hits_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            http_get, _ = make_api()
            kuro.fetch(tmp, http_get=http_get, http_bytes=fake_static, log=lambda _: None)

            def boom(url, timeout=45.0):
                raise AssertionError('不该再下载静态资源')

            again = kuro.fetch(tmp, http_get=http_get, http_bytes=boom, log=lambda _: None)
            self.assertEqual(RESOURCE, again['resource'])

    def test_force_refetches(self):
        with tempfile.TemporaryDirectory() as tmp:
            http_get, _ = make_api()
            kuro.fetch(tmp, http_get=http_get, http_bytes=fake_static, log=lambda _: None)

            def boom(url, timeout=45.0):
                raise AssertionError('force 时必须重新下载')

            with self.assertRaises(AssertionError):
                kuro.fetch(tmp, force=True, http_get=http_get, http_bytes=boom,
                           log=lambda _: None)

    def test_resource_change_invalidates_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            http_get, _ = make_api()
            kuro.fetch(tmp, http_get=http_get, http_bytes=fake_static, log=lambda _: None)

            def newer(url, timeout=45.0, body=None):
                if url == kuro.RESOURCE_URL:
                    return {'code': 200, 'data': 'NEWER'}
                return {'data': {'state': [{'id': 903}, {'id': 900}]}}

            downloads = []

            def counting(url, timeout=45.0):
                downloads.append(url)
                return fake_static(url)

            kuro.fetch(tmp, http_get=newer, http_bytes=counting, log=lambda _: None)
            self.assertTrue(downloads)
            self.assertTrue((Path(tmp) / 'NEWER' / 'country.json').is_file())

    def test_api_error_raises(self):
        def broken(url, timeout=45.0, body=None):
            return {'code': 500, 'msg': 'boom'}

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(kuro.KuroApiError):
                kuro.fetch(tmp, http_get=broken, http_bytes=fake_static, log=lambda _: None)


class TestPoints(unittest.TestCase):

    def test_load_points_skips_missing_coordinates(self):
        with tempfile.TemporaryDirectory() as tmp:
            http_get, _ = make_api()
            kuro.fetch(tmp, http_get=http_get, http_bytes=fake_static, log=lambda _: None)
            points = kuro.load_points(tmp)
            self.assertEqual(3, len(points))
            self.assertEqual(['1', '2', '1'], [p.location_id for p in points])
            self.assertEqual(['903', '903', '900'], [p.state_id for p in points])
            self.assertEqual(1200.5, points[0].x)
            self.assertEqual(9, points[0].country_id)

    def test_state_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            http_get, _ = make_api()
            kuro.fetch(tmp, http_get=http_get, http_bytes=fake_static, log=lambda _: None)
            self.assertEqual(1, len(kuro.load_points(tmp, states=['900'])))

    def test_filter_by_name_and_item(self):
        with tempfile.TemporaryDirectory() as tmp:
            http_get, _ = make_api()
            kuro.fetch(tmp, http_get=http_get, http_bytes=fake_static, log=lambda _: None)
            points = kuro.load_points(tmp)
            self.assertEqual(3, len(kuro.filter_points(points, name='蝴蝶')))
            self.assertEqual(3, len(kuro.filter_points(points, item_ids=['501'])))
            self.assertEqual(0, len(kuro.filter_points(points, item_ids=[777])))

    def test_normalize_drops_bad_entries(self):
        raw = [None, {'id': 1}, {'id': 2, 'name': 'x', 'location': [None, {'x': 'abc', 'y': 1}]}]
        self.assertEqual([], kuro.normalize_positions(raw, '903'))

    def test_dedupe_keeps_first(self):
        a = kuro.Point('1', 'a', '903', None, 0.0, 0.0, location_id='7')
        b = kuro.Point('1', 'a', '903', None, 9.0, 9.0, location_id='7')
        c = kuro.Point('1', 'a', '900', None, 0.0, 0.0, location_id='7')
        self.assertEqual([a, c], kuro.dedupe([a, b, c]))

    def test_missing_cache_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                kuro.load_points(tmp)
            self.assertIsNone(kuro.load_meta(tmp))
            self.assertEqual({}, kuro.load_region_names(tmp))


class TestRegions(unittest.TestCase):

    def test_region_names_from_country(self):
        with tempfile.TemporaryDirectory() as tmp:
            http_get, _ = make_api()
            kuro.fetch(tmp, http_get=http_get, http_bytes=fake_static, log=lambda _: None)
            names = kuro.load_region_names(tmp)
            self.assertEqual(['港区'], names['903'])
            self.assertEqual(['城区'], names['900'])

    def test_catalog_loaded_as_is(self):
        with tempfile.TemporaryDirectory() as tmp:
            http_get, _ = make_api()
            kuro.fetch(tmp, http_get=http_get, http_bytes=fake_static, log=lambda _: None)
            self.assertEqual([{'type': 'material', 'name': '花草'}], kuro.load_catalog(tmp, '903'))


if __name__ == '__main__':
    unittest.main()
