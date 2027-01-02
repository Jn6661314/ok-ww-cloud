"""方块对决·命运博弈「指定寻路对象」：只自动寻路、不发起挑战只走到对象身边。"""
import inspect
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from src.task import BlockDuelTask as task_module
from src.task.BlockDuelTask import BlockDuelTask
from src.task.wwduel import menu, rivals, travel


def _built_task():
    """只调用 BlockDuelTask.__init__ 的配置部分（跳过真实基类初始化）。"""
    def fake_init(self, *args, **kwargs):
        self.default_config = {}
        self.config_type = {}
        self.config_description = {}

    with mock.patch.object(task_module.WWOneTimeTask, '__init__', fake_init), \
         mock.patch.object(task_module, 'task_icon', return_value=''):
        return BlockDuelTask()


class TestNavigateOnlyConfig(unittest.TestCase):
    def test_task_exposes_navigate_target_dropdown(self):
        task = _built_task()
        self.assertEqual(task.default_config[travel.NAV_OPTION], travel.NAV_OFF)
        self.assertEqual(task.config_type[travel.NAV_OPTION],
                         {'type': 'drop_down', 'options': [travel.NAV_OFF, *rivals.ROSTER]})
        self.assertIn(travel.NAV_OPTION, task.config_description)
        self.assertIn('不发起挑战', task.config_description[travel.NAV_OPTION])
        self.assertIsNone(task.validate_config(travel.NAV_OPTION, travel.NAV_OFF))
        self.assertIsNone(task.validate_config(travel.NAV_OPTION, '米米'))
        self.assertIsNotNone(task.validate_config(travel.NAV_OPTION, '乱填'))

    def test_nav_target_reads_config_safely(self):
        self.assertEqual(travel.nav_target(SimpleNamespace(config={})), '')
        self.assertEqual(travel.nav_target(SimpleNamespace(config={travel.NAV_OPTION: travel.NAV_OFF})), '')
        self.assertEqual(travel.nav_target(SimpleNamespace(config={travel.NAV_OPTION: '米米'})), '米米')
        self.assertEqual(travel.nav_target(SimpleNamespace()), '')


class TestNavigateOnlyDispatch(unittest.TestCase):
    def _route(self, config):
        task = object.__new__(BlockDuelTask)
        task.config = config
        task.info_set = mock.Mock()
        return task

    def test_run_route_only_calls_navigate_only(self):
        task = self._route({travel.NAV_OPTION: '米米', '运行模式': '自动推进'})
        with mock.patch.object(task_module.menu, 'navigate_only') as nav:
            self.assertIsNone(BlockDuelTask._run_route(task))
        nav.assert_called_once_with(task, '米米')
        task.info_set.assert_any_call('阶段', '仅寻路 · 前往米米')

    def test_invalid_navigate_target_is_rejected(self):
        task = self._route({travel.NAV_OPTION: '不存在的人'})
        with mock.patch.object(task_module.menu, 'navigate_only') as nav:
            with self.assertRaises(travel.Paused):
                BlockDuelTask._run_route(task)
        nav.assert_not_called()

    def test_nav_off_keeps_normal_route(self):
        task = self._route({travel.NAV_OPTION: travel.NAV_OFF, '运行模式': '只核对进度'})
        with mock.patch.object(task_module.menu, 'navigate_only') as nav, \
             mock.patch.object(task_module, 'ScreenPort', side_effect=RuntimeError('stopped here')):
            with self.assertRaises(RuntimeError):
                BlockDuelTask._run_route(task)
        nav.assert_not_called()


class TestNavigateOnlyMenu(unittest.TestCase):
    def test_navigate_only_travels_without_interacting(self):
        task = SimpleNamespace(info_set=mock.Mock())
        with mock.patch.object(menu, '_target', return_value='FRAME') as target, \
             mock.patch.object(menu, 'travel') as go:
            menu.navigate_only(task, '米米')
        target.assert_called_once_with(task, '米米', '简单', True)
        go.assert_called_once_with(task, '米米', 'FRAME', stop_at_target=True)
        task.info_set.assert_called_with('阶段', '已到达米米 · 仅寻路，未发起挑战')

    def test_locked_or_unknown_target_pauses(self):
        task = SimpleNamespace(info_set=mock.Mock())
        with mock.patch.object(menu, '_target', return_value=None), \
             mock.patch.object(menu, 'travel') as go:
            with self.assertRaises(travel.Paused) as caught:
                menu.navigate_only(task, '米米')
        self.assertIn('尚未解锁，无法前往', str(caught.exception))
        go.assert_not_called()
        with self.assertRaises(travel.Paused) as caught:
            menu.navigate_only(task, '不存在的人')
        self.assertIn('未找到对应的寻路对象', str(caught.exception))

    def test_starting_on_challenge_detail_leaves_first(self):
        calls = []
        task = SimpleNamespace(info_set=mock.Mock(), challenge_name=mock.Mock(return_value='米米'))
        def fake_leave(t):
            calls.append('leave')
        def fake_target(t, name, kind, repeat):
            calls.append('target')
            return 'FRAME'
        def fake_travel(t, name, frame, *, stop_at_target=False):
            calls.append(('travel', stop_at_target))
        with mock.patch.object(menu, 'leave_detail', side_effect=fake_leave), \
             mock.patch.object(menu, '_target', side_effect=fake_target), \
             mock.patch.object(menu, 'travel', side_effect=fake_travel):
            menu.navigate_only(task, '米米')
        self.assertEqual(calls, ['leave', 'target', ('travel', True)])

    def test_starting_elsewhere_does_not_leave_detail(self):
        task = SimpleNamespace(info_set=mock.Mock(), challenge_name=mock.Mock(return_value=''))
        with mock.patch.object(menu, 'leave_detail') as leave, \
             mock.patch.object(menu, '_target', return_value='FRAME'), \
             mock.patch.object(menu, 'travel'):
            menu.navigate_only(task, '米米')
        leave.assert_not_called()

    def test_travel_forwards_stop_at_target_to_both_approach_paths(self):
        for fn in (menu.travel, menu._resume_nearby, travel.approach):
            self.assertIn('stop_at_target', inspect.signature(fn).parameters, fn.__name__)
        source = inspect.getsource(menu.travel)
        self.assertGreaterEqual(source.count('stop_at_target=stop_at_target'), 2)


class _FakeExecutor:
    feature_set = None

    def check_enabled(self):
        return True


class _FakeTask:
    """最小可跑 approach 首屏的假任务：720p 全黑帧 + 只记录调用。"""

    def __init__(self, config=None):
        self.config = dict(config or {})
        self.width, self.height = 1280, 720
        self.executor = _FakeExecutor()
        self.info_set = mock.Mock()
        self.sleep = mock.Mock()
        self.send_key = mock.Mock()
        self.log_debug = mock.Mock()

    def next_frame(self):
        return np.zeros((720, 1280, 3), dtype=np.uint8)


class TestApproachStopAtTarget(unittest.TestCase):
    def _run(self, stop, config=None):
        task = _FakeTask(config)
        marker = SimpleNamespace(edge=False, x=640, y=360)
        with mock.patch.object(travel.see, 'confirm', return_value=''), \
             mock.patch.object(travel.see, 'hud', return_value=True), \
             mock.patch.object(travel, 'locate_marker', return_value=marker), \
             mock.patch.object(travel.see, 'near_target', return_value=True), \
             mock.patch.object(travel, 'converse', return_value='detail') as converse:
            result = travel.approach(task, '米米', stop_at_target=stop)
        return task, result, converse

    def test_stop_at_target_returns_arrived_without_pressing_f(self):
        task, result, converse = self._run(True)
        self.assertEqual(result, 'arrived')
        task.send_key.assert_not_called()
        converse.assert_not_called()
        task.info_set.assert_any_call('阶段', '已到达米米 · 仅寻路，未发起挑战')

    def test_normal_approach_still_interacts_and_converses(self):
        task, result, converse = self._run(False)
        self.assertEqual(result, 'detail')
        task.send_key.assert_called_once_with('f', down_time=.12, after_sleep=.58)
        converse.assert_called_once()


class TestNavigateOnlyGuideDialogs(unittest.TestCase):
    """只寻路也要能自动关掉说明弹窗 / 教学页（shot 的引导门禁）。"""

    def test_shot_handles_guides_when_navigate_target_set(self):
        task = SimpleNamespace(
            _track_profile=True,
            config={'运行模式': '只核对进度', travel.NAV_OPTION: '米米'},
            click=mock.Mock(), executor=_FakeExecutor(), sleep=mock.Mock(),
            info_set=mock.Mock(),
        )
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        with mock.patch.object(travel, '_frame', return_value=frame), \
             mock.patch.object(travel, '_guide_action', return_value=(None, '')) as guide:
            travel.shot(task)
        guide.assert_called_once()

    def test_shot_skips_guides_for_other_modes_without_navigate_target(self):
        task = SimpleNamespace(
            _track_profile=True,
            config={'运行模式': '只核对进度', travel.NAV_OPTION: travel.NAV_OFF},
            click=mock.Mock(), executor=_FakeExecutor(), sleep=mock.Mock(),
            info_set=mock.Mock(),
        )
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        with mock.patch.object(travel, '_frame', return_value=frame), \
             mock.patch.object(travel, '_guide_action', return_value=(None, '')) as guide:
            travel.shot(task)
        guide.assert_not_called()


if __name__ == '__main__':
    unittest.main()
