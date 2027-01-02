# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


"""方块对决·命运博弈「隧铠寻路」配置与触发条件测试。"""
import unittest
from types import SimpleNamespace
from unittest import mock

from src.task import BlockDuelTask as task_module
from src.task.wwduel import hall, travel


class TestBlockDuelFlightPreference(unittest.TestCase):
    def test_task_exposes_tunnel_pathfinding_dropdown_and_defaults_to_priority(self):
        def fake_init(self, *args, **kwargs):
            self.default_config = {}
            self.config_type = {}
            self.config_description = {}

        with mock.patch.object(task_module.WWOneTimeTask, '__init__', fake_init), \
             mock.patch.object(task_module, 'task_icon', return_value=''):
            task = task_module.BlockDuelTask()
        self.assertEqual(task.default_config[travel.FLIGHT_OPTION], travel.FLIGHT_PRIORITY)
        self.assertEqual(task.config_type[travel.FLIGHT_OPTION],
                         {'type': 'drop_down', 'options': list(travel.FLIGHT_OPTIONS)})
        self.assertIn(travel.FLIGHT_OPTION, task.config_description)
        self.assertIsNone(task.validate_config(travel.FLIGHT_OPTION, travel.FLIGHT_PRIORITY))
        self.assertIsNotNone(task.validate_config(travel.FLIGHT_OPTION, '乱填'))

    def test_priority_flight_requires_visible_marker_and_distance(self):
        task = SimpleNamespace(config={travel.FLIGHT_OPTION: travel.FLIGHT_PRIORITY})
        marker = SimpleNamespace(edge=False)
        args = dict(name='米米', marker=marker, native=object(), distance=40,
                    flown=False, ground=False, hall_room=hall.ROOM)
        self.assertTrue(travel.priority_flight_enabled(task, **args))
        self.assertFalse(travel.priority_flight_enabled(task, **{**args, 'distance': 39}))
        self.assertFalse(travel.priority_flight_enabled(task, **{**args, 'marker': None}))
        self.assertFalse(travel.priority_flight_enabled(
            task, **{**args, 'marker': SimpleNamespace(edge=True)}))
        self.assertFalse(travel.priority_flight_enabled(task, **{**args, 'native': None}))
        self.assertFalse(travel.priority_flight_enabled(task, **{**args, 'ground': True}))
        self.assertFalse(travel.priority_flight_enabled(task, **{**args, 'flown': True}))

    def test_priority_flight_keeps_indoor_and_tuned_routes_on_foot(self):
        task = SimpleNamespace(config={travel.FLIGHT_OPTION: travel.FLIGHT_PRIORITY})
        marker = SimpleNamespace(edge=False)
        args = dict(marker=marker, native=object(), distance=80,
                    flown=False, ground=False, hall_room=hall.ROOM)
        for name in ('乔瓦娜', '艾莉盖特', '怀亚特', '芙蕾雅', '布兰登', '沉默的男人'):
            self.assertFalse(travel.priority_flight_enabled(task, name=name, **args), name)
        self.assertTrue(travel.priority_flight_enabled(task, name='乔伊斯', **args))

    def test_smart_mode_keeps_original_long_distance_behaviour(self):
        task = SimpleNamespace(config={travel.FLIGHT_OPTION: travel.FLIGHT_SMART})
        self.assertFalse(travel.priority_flight_enabled(
            task, name='米米', marker=SimpleNamespace(edge=False), native=object(),
            distance=500, flown=False, ground=False, hall_room=hall.ROOM))
        self.assertEqual(travel.flight_preference(SimpleNamespace(config={})),
                         travel.FLIGHT_PRIORITY)
        self.assertEqual(travel.flight_preference(SimpleNamespace(config={travel.FLIGHT_OPTION: '坏值'})),
                         travel.FLIGHT_PRIORITY)

    def test_approach_uses_the_priority_gate(self):
        import inspect
        source = inspect.getsource(travel.approach)
        self.assertIn('priority=priority_flight_enabled(', source)
        self.assertIn('if short or priority or ', source)


class TestBlockDuelCloudIconMatch(unittest.TestCase):
    """云鸣潮 1600x900 串流帧的 16x16 图标键值，来自 2027-01-02 实机抓帧。

    这些帧与 1080p 模板的精确汉明距离是 17-19（阈值 11），旧逻辑永远认不出
    「已装备隧铠」，全程按步行处理；_shape_match 用 1 像素容错形态匹配后必须能认出。
    """

    CLOUD_READY = (
        0x00c002c002c005c004c000e001e00112002200220220023e0024002004320410,
        0x00c002c003c005c004c000e001e00112002200220220023e0024002004320c10,
        0x00c002c003c005c004c000f001e00112002200220220023e0024002004320410,
        0x00c002c003c005c004c000e001e00112002200220220023e0024002004320410,
    )
    CLOUD_COMBAT_795 = 0x0080008000c000e000e000d800d003c000820080030000800000010001000000
    CLOUD_COMBAT_845 = 0x00000300038003780700098000800010002000a001e001400100010001000100
    CLOUD_FOOT_845 = 0x00000000000000000490018001a001e001a00160006006300e3802e000000000

    def test_cloud_ready_icons_are_recognised_without_matching_other_states(self):
        from src.task.wwduel import flight
        for key in self.CLOUD_READY:
            self.assertGreater((key ^ flight._READY).bit_count(), 11)  # 旧阈值确实认不出
            self.assertTrue(flight._shape_match(key, flight._READY, 11))
            for template, limit in ((flight._EXIT, 6), (flight._PILOT, 12),
                                    (flight._SCAN, 8), (flight._GLIDE, 10),
                                    (flight._KICK, 10), (flight._BATTLE_EXIT, 8)):
                self.assertFalse(flight._shape_match(key, template, limit))

    def test_cloud_combat_and_on_foot_icons(self):
        from src.task.wwduel import flight
        self.assertTrue(flight._shape_match(self.CLOUD_COMBAT_795, flight._BATTLE_EXIT, 8))
        self.assertTrue(flight._shape_match(self.CLOUD_COMBAT_845, flight._KICK, 9))
        self.assertFalse(flight._shape_match(self.CLOUD_FOOT_845, flight._KICK, 9))
        for template in (flight._READY, flight._EXIT, flight._PILOT, flight._SCAN,
                         flight._GLIDE, flight._BATTLE_EXIT):
            self.assertFalse(flight._shape_match(self.CLOUD_FOOT_845, template, 0))


if __name__ == '__main__':
    unittest.main()
