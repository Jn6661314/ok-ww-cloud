# -*- coding: utf-8 -*-
"""方块对决（BlockDuelTask）接入云鸣潮出错自动重启（src.cloud_recovery）。

云游戏画面卡住 / 断线 / 识别超时这类暂停交给 cloud_recovery：重启浏览器 →
重新进入游戏 → 从断点继续；配置、前置条件、正常收尾类暂停不重启。

覆盖：
  1. 云鸣潮浏览器 + 默认配置 → run 走 run_with_cloud_recovery，runner 是 _run_duel_once；
  2. 「云鸣潮出错自动重启次数」= 0 → 不走恢复链（保持原来的出错即暂停）；
  3. 安卓模拟器/手机投屏 → 暂停并提示可选设备；本地 PC 客户端 → 直接运行、不走云恢复链；
  4. 暂停分类：云鸣潮相关 → 值得重启；配置/前置/收尾 → 直接停；
  5. runner 对可重启错误继续抛出（交给恢复链），对不可重启错误返回 False 并写明原因；
  6. 会话结束弹窗区分「时长用完」（不重启）与断线/别处登录（可重启）；
  7. 「最多对局」预算在重启重跑之间累计，不会每次重启重置。
"""
import os
import sys
from contextlib import contextmanager
from unittest.mock import Mock, patch

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)

import unittest

import numpy as np

from ok.task.task import BaseTask
from src.task import BlockDuelTask as task_module
from src.task.BlockDuelTask import BlockDuelTask
from src.task.WWOneTimeTask import WWOneTimeTask
from src.task.wwduel import routes, sense
from src.task.wwduel.battle import BattleTimeout
from src.task.wwduel.journey import Unfinished
from src.task.wwduel.travel import Paused

OPTION = BlockDuelTask.CLOUD_RESTART_OPTION


def make_task(config=None):
    task = object.__new__(BlockDuelTask)
    task.config = dict(config if config is not None else {OPTION: '5'})
    task.info = {}
    task.name = '方块对决·命运博弈'
    task.tr = str
    task.log_info = Mock()
    task.info_set = Mock()
    return task


class CloudRestartSwitchTest(unittest.TestCase):

    def test_browser_run_goes_through_cloud_recovery(self):
        task = make_task()
        task.is_browser = lambda: True
        task._run_duel_once = Mock(return_value='done')
        seen = {}

        def fake_recovery(task_arg, runner, **kwargs):
            seen['task'] = task_arg
            seen['runner'] = runner
            seen['kwargs'] = kwargs
            return runner()

        with patch('src.cloud_recovery.run_with_cloud_recovery', fake_recovery):
            self.assertEqual('done', task.run())
        self.assertIs(task, seen['task'])
        self.assertEqual(task.name, seen['kwargs']['name'])
        self.assertEqual(5, seen['kwargs']['max_restarts'])
        self.assertFalse(seen['kwargs']['resume_dungeon'])
        task._run_duel_once.assert_called_once_with()
        self.assertEqual(0, task.wins)
        self.assertEqual(0, task._duel_played)

    def test_zero_option_disables_recovery(self):
        task = make_task({OPTION: '0'})
        task.is_browser = lambda: True
        task._run_duel_once = Mock(return_value='done')
        with patch('src.cloud_recovery.run_with_cloud_recovery') as recovery:
            self.assertEqual('done', task.run())
        recovery.assert_not_called()
        task._run_duel_once.assert_called_once_with()

    def test_option_limits_restart_count(self):
        for raw, expected in (('1', 1), ('3', 3), ('5', 5), (3, 3), ('bad', 5), (None, 5)):
            task = make_task({OPTION: raw})
            self.assertEqual(expected, task._cloud_restart_limit(), raw)

    def test_unsupported_device_stays_paused(self):
        """安卓模拟器 / 手机投屏等非 PC 设备仍然拒绝运行。"""
        task = make_task()
        task.is_browser = lambda: False
        task.is_adb = lambda: True
        task._run_duel_once = Mock(side_effect=AssertionError('must not run'))
        with patch('src.cloud_recovery.run_with_cloud_recovery') as recovery:
            self.assertFalse(task.run())
        recovery.assert_not_called()
        task._run_duel_once.assert_not_called()
        task.info_set.assert_any_call('阶段', f'已暂停 · {BlockDuelTask.UNSUPPORTED_DEVICE}')

    def test_local_pc_runs_directly_without_cloud_recovery(self):
        """本地 PC 客户端也能跑：即使配置了重启次数，也不走云鸣潮恢复链。"""
        task = make_task()
        task.is_browser = lambda: False
        task.is_adb = lambda: False
        task._run_duel_once = Mock(return_value='pc-done')
        with patch('src.cloud_recovery.run_with_cloud_recovery') as recovery:
            self.assertEqual('pc-done', task.run())
        recovery.assert_not_called()
        task._run_duel_once.assert_called_once_with()

    def test_local_pc_restart_worthy_error_is_paused_not_raised(self):
        """本地 PC 没有浏览器可重启：_run_duel_once 抛出的暂停要落成「已暂停」并写明原因。"""
        error = Paused('请使用 16:9 游戏画面（云鸣潮或本地 PC 客户端全屏/无边框窗口），最低 1280×720')
        task = make_task()
        task.is_browser = lambda: False
        task.is_adb = lambda: False
        task._run_duel_once = Mock(side_effect=error)
        with patch('src.cloud_recovery.run_with_cloud_recovery') as recovery:
            self.assertFalse(task.run())
        recovery.assert_not_called()
        self.assertEqual(str(error), task.stopped_reason)
        task.info_set.assert_any_call('阶段', f'已暂停 · {error}')

    def test_device_classification(self):
        task = make_task()
        task.is_browser = lambda: True
        self.assertEqual('cloud', task._duel_device())
        task.is_browser = lambda: False
        task.is_adb = lambda: False
        self.assertEqual('pc', task._duel_device())
        task.is_adb = lambda: True
        self.assertEqual('', task._duel_device())


class PauseClassificationTest(unittest.TestCase):

    def assert_restart(self, error):
        task = make_task()
        self.assertTrue(task._restart_worthwhile(error), str(error))

    def assert_stop(self, error):
        task = make_task()
        self.assertFalse(task._restart_worthwhile(error), str(error))

    def test_cloud_failures_are_restart_worthy(self):
        self.assert_restart(Paused('请使用 16:9 游戏画面（云鸣潮或本地 PC 客户端全屏/无边框窗口），最低 1280×720'))
        self.assert_restart(Paused('云鸣潮会话已结束或已在别处登录，未确认弹窗'))
        self.assert_restart(Paused('等待云鸣潮进入游戏超时，请手动进入游戏后重试'))
        self.assert_restart(Paused('未核实大厅对手贝拉克，未开局'))
        self.assert_restart(BattleTimeout('未收到新的游戏画面，已暂停对局操作'))
        self.assert_restart(BattleTimeout('方块对决未收到画面'))
        self.assert_restart(Unfinished('连续三次未确认对局结果，已保留进度'))

    def test_config_and_normal_end_are_not_restarted(self):
        self.assert_stop(Paused('请检查指定对手、难度和最多对局设置'))
        self.assert_stop(Paused('无法识别运行模式'))
        self.assert_stop(Paused('目标路线无法识别'))
        self.assert_stop(Paused('请在挑战详情或对局内启动'))
        self.assert_stop(Paused('没有可核实的待挑战目标'))
        self.assert_stop(Paused('该对手没有指定的挑战难度'))
        self.assert_stop(Paused('方块对决任务已在运行'))
        self.assert_stop(Paused('角色标识已变更，已停止，未复用其他角色数据'))
        self.assert_stop(Paused('云鸣潮游玩时长已用完（时长已用完），自动重启无法恢复'))
        self.assert_stop(Unfinished('达到本次对局预算，仍有目标未确认'))
        self.assert_stop(Unfinished('同一目标多次失败，已保留进度'))
        self.assert_stop(Unfinished('仍有目标无法抵达或核对装备，已保留进度'))
        self.assert_stop(Unfinished('未经规划的重复挑战'))
        self.assert_stop(Unfinished('任务进度未增加，停止无效重打'))


class RunnerBehaviourTest(unittest.TestCase):

    @staticmethod
    def _task(error):
        task = make_task()
        task._advisor = Mock()
        task._track_profile = True
        task._reset_duel_state = Mock()
        task._prepare_cloud_session = Mock()
        task._run_route = Mock(side_effect=error)
        return task

    @staticmethod
    def _session():
        @contextmanager
        def fake_session(*args, **kwargs):
            yield

        return fake_session

    def test_cloud_error_is_reraised_for_recovery(self):
        task = self._task(Paused('请使用 16:9 游戏画面（云鸣潮或本地 PC 客户端全屏/无边框窗口），最低 1280×720'))
        with patch.object(WWOneTimeTask, 'run', lambda self: None), \
                patch.object(task_module, 'exclusive_session', self._session()):
            with self.assertRaises(Paused) as ctx:
                task._run_duel_once()
        self.assertIn('16:9', str(ctx.exception))
        task._reset_duel_state.assert_called_once_with()
        task._advisor.close.assert_called_once()
        self.assertFalse(task._track_profile)
        task.info_set.assert_any_call('状态', '运行中')

    def test_battle_timeout_is_reraised_for_recovery(self):
        task = self._task(BattleTimeout('方块对决未收到画面'))
        with patch.object(WWOneTimeTask, 'run', lambda self: None), \
                patch.object(task_module, 'exclusive_session', self._session()):
            with self.assertRaises(BattleTimeout):
                task._run_duel_once()
        task._advisor.close.assert_called_once()

    def test_stop_pause_returns_false_with_reason(self):
        error = Unfinished('达到本次对局预算，仍有目标未确认')
        task = self._task(error)
        with patch.object(WWOneTimeTask, 'run', lambda self: None), \
                patch.object(task_module, 'exclusive_session', self._session()):
            self.assertFalse(task._run_duel_once())
        task.info_set.assert_any_call('阶段', f'已暂停 · {error}')
        self.assertEqual(str(error), task.stopped_reason)
        task._advisor.close.assert_called_once()
        self.assertFalse(task._track_profile)

    def test_recovery_gives_up_returns_false_not_raise(self):
        error = Paused('云鸣潮会话已结束或已在别处登录，未确认弹窗')
        task = make_task()
        task.is_browser = lambda: True
        task._run_duel_once = Mock(side_effect=error)
        with patch('src.cloud_recovery.run_with_cloud_recovery', side_effect=error):
            self.assertFalse(task.run())
        task.info_set.assert_any_call('阶段', f'已暂停 · {error}')
        self.assertEqual(str(error), task.stopped_reason)

    def test_successful_run_returns_true(self):
        task = self._task(None)
        with patch.object(WWOneTimeTask, 'run', lambda self: None), \
                patch.object(task_module, 'exclusive_session', self._session()):
            self.assertTrue(task._run_duel_once())
        task._advisor.close.assert_called_once()


class SessionEndedReasonTest(unittest.TestCase):

    @staticmethod
    def _next_frame(reason):
        task = object.__new__(BlockDuelTask)
        task._track_profile = False
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        with patch.object(BaseTask, 'next_frame', lambda self: frame), \
                patch.object(sense, 'session_end_reason', lambda t, f: reason):
            task.next_frame()

    def test_time_quota_is_not_restartable(self):
        with self.assertRaises(Paused) as ctx:
            self._next_frame('时长已用完')
        self.assertIn('游玩时长已用完', str(ctx.exception))
        task = make_task()
        self.assertFalse(task._restart_worthwhile(ctx.exception))

    def test_disconnect_or_elsewhere_login_is_restartable(self):
        for reason in ('连接已断开', '别处登录'):
            with self.assertRaises(Paused) as ctx:
                self._next_frame(reason)
            self.assertIn('云鸣潮会话已结束', str(ctx.exception))
            task = make_task()
            self.assertTrue(task._restart_worthwhile(ctx.exception), reason)

    def test_session_ended_helper_keeps_contract(self):
        with patch.object(sense, 'session_end_reason', lambda t, f: '其它设备登录'):
            self.assertTrue(sense.session_ended(None, None))
        with patch.object(sense, 'session_end_reason', lambda t, f: ''):
            self.assertFalse(sense.session_ended(None, None))


class _RecoveryTask(BlockDuelTask):
    """测试用：BaseWWTask.logged_in 是写 og.my_app 的属性，这里换成普通布尔。"""
    logged_in = True


class CloudRecoveryLoopTest(unittest.TestCase):
    """用真实的 run_with_cloud_recovery 跑一遍：重启一次后恢复 / 重复失败后放弃。"""

    @staticmethod
    def _task():
        task = object.__new__(_RecoveryTask)
        task.config = {OPTION: '5'}
        task.info = {}
        task.name = '方块对决·命运博弈'
        task.tr = lambda text: text
        task.log_info = Mock()
        task.log_warning = Mock()
        task.log_error = Mock()
        task.info_set = Mock()
        task.sleep = Mock()
        task.logged_in = True
        task.is_browser = lambda: True
        task.next_frame = Mock(return_value=None)
        task.ensure_main = Mock()
        return task

    @staticmethod
    def _patched_browser():
        return patch('src.cloud_browser.restart_browser', return_value=True)

    def test_error_restarts_once_then_continues(self):
        task = self._task()
        task._run_duel_once = Mock(side_effect=[Paused('请使用 16:9 游戏画面（云鸣潮或本地 PC 客户端全屏/无边框窗口），最低 1280×720'), True])
        with self._patched_browser():
            self.assertTrue(task.run())
        self.assertEqual(2, task._run_duel_once.call_count)
        task.ensure_main.assert_called_once_with(esc=False, time_out=300)
        task.info_set.assert_any_call('状态', '出错，正在自动重启 1/5')

    def test_same_error_three_times_gives_up_as_paused(self):
        task = self._task()
        error = Paused('云鸣潮会话已结束或已在别处登录，未确认弹窗')
        task._run_duel_once = Mock(side_effect=error)
        with self._patched_browser():
            self.assertFalse(task.run())
        self.assertEqual(3, task._run_duel_once.call_count)
        self.assertEqual(2, task.ensure_main.call_count)
        task.info_set.assert_any_call('状态', '执行失败')
        task.info_set.assert_any_call('阶段', f'已暂停 · {error}')
        self.assertEqual(str(error), task.stopped_reason)

    def test_dungeon_resume_is_not_used(self):
        """方块对决没有奖励副本，不能去探测/续打副本。"""
        task = self._task()
        task._run_duel_once = Mock(side_effect=[Paused('方块对决未收到画面'), True])
        with self._patched_browser(), \
                patch('src.reward_dungeon_recovery.in_reward_dungeon') as probe, \
                patch('src.reward_dungeon_recovery.resume_reward_dungeon') as resume:
            self.assertTrue(task.run())
        probe.assert_not_called()
        resume.assert_not_called()


class MatchBudgetTest(unittest.TestCase):
    """出错重启后 Journey 沿用同一份「最多对局」预算。"""

    def test_played_is_carried_across_reruns(self):
        task = object.__new__(BlockDuelTask)
        task.config = {'运行模式': '自动推进', '指定对手': '自动', '指定难度': '自动',
                       '目标路线': routes.FAST, '最多对局': 10}
        task.info_set = Mock()
        task.duel_trace = None
        seen = []

        class FakeJourney:
            def __init__(self, goal, limit, played=0):
                self.goal, self.limit, self.played = goal, limit, played

            def run(self, io):
                seen.append(self.played)
                self.played += 2
                raise Unfinished('达到本次对局预算，仍有目标未确认')

        with patch.object(task_module, 'Journey', FakeJourney), \
                patch.object(task_module, 'ScreenPort', lambda t: None), \
                patch.object(task_module.records, 'trace', lambda *a, **k: None):
            for _ in range(3):
                with self.assertRaises(Unfinished):
                    task._run_route()
        self.assertEqual([0, 2, 4], seen)
        self.assertEqual(6, task._duel_played)


if __name__ == '__main__':
    unittest.main()
