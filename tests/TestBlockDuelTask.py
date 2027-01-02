"""方块对决·命运博弈全自动任务（WuwaSquareUp-Assistant 整合）的接线测试。"""
import asyncio
import importlib
import pkgutil
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from ok.task.task import BaseTask
from src.task import BlockDuelTask as task_module
from src.task.BaseWWTask import BaseWWTask
from src.task.BlockDuelTask import BlockDuelTask
from src.task.wwduel import cavern, flight, plan, rivals, routes, sense, travel
from src.task.wwduel.advisor import Advisor


ROOT = Path(__file__).resolve().parents[1]


class TestBlockDuelRegistration(unittest.TestCase):
    def test_task_is_registered_as_onetime_and_replaces_square_up(self):
        import config

        onetime = [entry[0] for entry in config.config['onetime_tasks']]
        triggers = [entry[0] for entry in config.config['trigger_tasks']]
        self.assertIn('src.task.BlockDuelTask', onetime)
        self.assertNotIn('src.task.SquareUpTask', onetime)
        self.assertNotIn('src.task.SquareUpTask', triggers)
        self.assertNotIn('src.task.block_duel', onetime)

    def test_restore_manifest_tracks_new_files_and_drops_old_plugin(self):
        import restore

        entries = restore.RELATIVE_FILES
        self.assertIn('src/task/BlockDuelTask.py', entries)
        self.assertIn('src/task/wwduel/', entries)
        self.assertNotIn('src/task/SquareUpTask.py', entries)
        self.assertNotIn('src/task/square_up/', entries)
        for rel in ('src/task/BlockDuelTask.py', 'src/task/wwduel/NOTICE.md',
                    'src/task/wwduel/cube/LICENSE', 'src/task/wwduel/cube/data/icon_bank.npz',
                    'src/task/wwduel/numeric/run.ps1', 'src/task/wwduel/routes.json',
                    'src/task/wwduel/strategy.json'):
            self.assertTrue((ROOT / rel).is_file(), rel)

    def test_task_uses_base_task_click_semantics(self):
        fake = object.__new__(BlockDuelTask)
        with mock.patch.object(BaseTask, 'click', return_value=True) as click:
            self.assertTrue(task_module.BlockDuelTask.click(
                fake, .5, .5, down_time=.07, after_sleep=.18, key='left'))
        click.assert_called_once()
        args, kwargs = click.call_args
        self.assertIs(args[0], fake)
        self.assertEqual(kwargs['down_time'], .07)
        self.assertEqual(kwargs['after_sleep'], .18)
        self.assertTrue(kwargs['move'])
        self.assertEqual(kwargs['key'], 'left')

    def test_task_keeps_our_base_wwtask_login_and_mro(self):
        self.assertTrue(issubclass(BlockDuelTask, BaseWWTask))
        self.assertTrue(hasattr(BlockDuelTask, '_prepare_cloud_session'))
        self.assertTrue(callable(BlockDuelTask._CLOUD_ENTRY_RE.search))


class TestBlockDuelResourcesAndAutopath(unittest.TestCase):
    def test_all_wwduel_modules_import(self):
        package = importlib.import_module('src.task.wwduel')
        for module in pkgutil.walk_packages(package.__path__, package.__name__ + '.'):
            if '.numeric' in module.name:
                continue
            importlib.import_module(module.name)

    def test_routes_and_data_resources_load(self):
        self.assertEqual(len(rivals.ROSTER), 43)
        self.assertEqual(routes.GOALS[routes.FAST], 'fast')
        library = routes.library()
        self.assertEqual(len(library.loots if hasattr(library, 'loots') else library.loot), 64)
        self.assertEqual(len(library.ranks), 8)
        self.assertTrue(plan.LABELS)

    def test_autopath_modules_and_entrypoints_exist(self):
        self.assertTrue(callable(travel.approach))
        self.assertTrue(callable(travel.converse))
        self.assertTrue(callable(flight.fly))
        self.assertTrue(callable(cavern.beacon))
        self.assertTrue(callable(travel.shot))

    def test_license_and_notice_are_shipped(self):
        notice = (ROOT / 'src/task/wwduel/NOTICE.md').read_text(encoding='utf-8')
        cube_license = (ROOT / 'src/task/wwduel/cube/LICENSE').read_text(encoding='utf-8')
        self.assertIn('WuwaSquareUp-Assistant', notice)
        self.assertIn('AGPL-3.0', notice)
        self.assertIn('KZHIWEI', notice)
        self.assertIn('Ryshcyn', notice)
        self.assertIn('ok-cube-duel', notice)
        self.assertIn('MIT License', cube_license)

    def test_numeric_exe_hook_is_optional(self):
        # 无预编译 DuelPolicy.exe 时走 pwsh 脚本；Advisor 有降级路径，不是硬依赖。
        self.assertIn('run.ps1', (ROOT / 'src/task/wwduel/numeric/run.ps1').name)
        self.assertTrue(hasattr(Advisor, 'advise'))

    def test_bundled_policy_exe_and_sources_are_shipped(self):
        policy = ROOT / 'src/task/wwduel/numeric/policy'
        self.assertGreater((policy / 'DuelPolicy.exe').stat().st_size, 1_000_000)
        for rel in ('src/task/wwduel/numeric/policy/LICENSE.TXT',
                    'src/task/wwduel/numeric/policy/THIRD-PARTY-NOTICES.TXT',
                    'src/task/wwduel/numeric/policy_src/Program.cs',
                    'src/task/wwduel/numeric/policy_src/DuelPolicy.csproj',
                    'src/task/wwduel/numeric/policy_src/README.md'):
            self.assertTrue((ROOT / rel).is_file(), rel)


class TestPrepareCloudSession(unittest.TestCase):
    @staticmethod
    def _task(ocr_results):
        task = object.__new__(BlockDuelTask)
        task.ocr = mock.Mock(side_effect=[
            [SimpleNamespace(name=text)] for text in ocr_results
        ])
        task._executor = SimpleNamespace(
            frame=None,
            check_enabled=mock.Mock(),
        )
        task.info_set = mock.Mock()
        task.log_info = mock.Mock()
        task.sleep = mock.Mock()
        task._reset_cloud_queue_watch = mock.Mock()
        return task

    def test_already_in_activity_page_is_not_touched(self):
        task = self._task(['方块对决 命运博弈'])
        with mock.patch.object(BaseWWTask, 'wait_login') as wait_login:
            BlockDuelTask._prepare_cloud_session(task)
        wait_login.assert_not_called()
        task._reset_cloud_queue_watch.assert_called_once()
        task.sleep.assert_not_called()

    def test_login_and_queue_pages_use_basewwtask_wait_login(self):
        task = self._task([
            '开始游戏',
            '正在排队中 预计等待时间 5 分钟',
            '方块对决 命运博弈',
        ])
        with mock.patch.object(BaseWWTask, 'wait_login', return_value=False) as wait_login:
            BlockDuelTask._prepare_cloud_session(task)
        self.assertEqual(wait_login.call_count, 2)
        task.sleep.assert_called()
        task.info_set.assert_any_call('阶段', '等待进入游戏（登录 / 加载）')

    def test_cloud_device_keeps_cloud_waiting_text(self):
        task = self._task(['开始游戏', '方块对决 命运博弈'])
        task.is_browser = mock.Mock(return_value=True)
        with mock.patch.object(BaseWWTask, 'wait_login', return_value=False) as wait_login:
            BlockDuelTask._prepare_cloud_session(task)
        wait_login.assert_called_once()
        task.info_set.assert_any_call('阶段', '等待云鸣潮进入游戏')

    def test_non_login_text_is_ignored(self):
        task = self._task(['方舟 边缘 世界'])
        with mock.patch.object(BaseWWTask, 'wait_login') as wait_login:
            BlockDuelTask._prepare_cloud_session(task)
        wait_login.assert_not_called()

    def test_cloud_disconnect_dialog_is_confirmed_and_reentered(self):
        task = self._task(['云服务错误：4012 检测到您已长时间未进行操作，已和服务器断开连接'])
        task.is_browser = mock.Mock(return_value=True)
        task.handle_cloud_disconnect = mock.Mock(return_value=True)
        with mock.patch.object(BaseWWTask, 'wait_login') as wait_login:
            BlockDuelTask._prepare_cloud_session(task)
        task.handle_cloud_disconnect.assert_called_once()
        wait_login.assert_not_called()
        task.info_set.assert_any_call('阶段', '云鸣潮已断开连接 · 重新进入游戏')

    def test_stale_logged_in_flag_is_reset_before_wait_login(self):
        # 实机复现: 云鸣潮会话结束回到首页后全局 logged_in 仍为 True (in_team 置的),
        # wait_login 的整个登录/点「开始游戏」分支被跳过 -> 首页原地空转 4 小时。
        task = self._task(['开始游戏', '正在排队中 预计等待时间 5 分钟', '方块对决 命运博弈'])
        task.is_browser = mock.Mock(return_value=True)
        app = SimpleNamespace(logged_in=True)
        seen = []

        def fake_wait_login(t):
            seen.append(t.logged_in)
            return False

        with mock.patch.object(BaseWWTask, 'logged_in',
                               property(lambda _: app.logged_in,
                                        lambda _, value: setattr(app, 'logged_in', value))):
            with mock.patch.object(BaseWWTask, 'wait_login', side_effect=fake_wait_login):
                BlockDuelTask._prepare_cloud_session(task)
        self.assertEqual(seen, [False, False])
        self.assertFalse(app.logged_in)


class _FakeBox:
    def __init__(self, name):
        self.name = name

    def center(self):
        return (804.0, 823.0)


class _OcrTask:
    def __init__(self, results):
        self.results = [list(item) for item in results]
        self.calls = []

    def ocr(self, *area, frame=None, threshold=.52, target_height=0, **kwargs):
        self.calls.append((area, target_height))
        if not self.results:
            return []
        return [_FakeBox(text) for text in self.results.pop(0)]


class TestNoticeDialog(unittest.TestCase):
    """「梦路的异常物件」这类全屏说明弹窗: 底部居中的白色「确认」。"""

    @staticmethod
    def _frame(white=True):
        frame = np.zeros((900, 1600, 3), dtype=np.uint8)
        if white:
            frame[int(.88 * 900):int(.95 * 900), int(.44 * 1600):int(.56 * 1600)] = 255
        return frame

    def test_notice_returns_confirm_button_center(self):
        task = _OcrTask([['确认'],
                         ['梦路的异常物件凝聚着特殊情感的物件从心之集域穿越梦路逃逸到了现实世界']])
        point = sense.notice(task, self._frame(white=True))
        self.assertIsNotNone(point)
        self.assertAlmostEqual(point[0], 804.0)
        self.assertAlmostEqual(point[1], 823.0)

    def test_notice_skips_frames_without_white_button(self):
        task = _OcrTask([])
        self.assertIsNone(sense.notice(task, self._frame(white=False)))
        self.assertEqual(task.calls, [])

    def test_notice_ignores_paid_confirmation(self):
        task = _OcrTask([['确认'], ['消耗 40 结晶波片 是否确认']])
        self.assertIsNone(sense.notice(task, self._frame(white=True)))

    def test_notice_dialog_becomes_confirm_guide_action(self):
        task = _OcrTask([['确认'],
                         ['梦路的异常物件凝聚着特殊情感的物件从心之集域穿越梦路逃逸到了现实世界']])
        action, stage = travel._guide_action(task, self._frame(white=True))
        self.assertEqual(stage, '说明弹窗')
        self.assertEqual(action[0], '确认')
        self.assertAlmostEqual(action[1], 804.0 / 1600)
        self.assertAlmostEqual(action[2], 823.0 / 900)


class _FakeMouse:
    def __init__(self):
        self.calls = []

    async def move(self, x, y, **kwargs):
        self.calls.append(('move', round(x), round(y)))

    async def down(self, **kwargs):
        self.calls.append(('down',))

    async def up(self, **kwargs):
        self.calls.append(('up',))


class _FakePage:
    def __init__(self):
        self.mouse = _FakeMouse()
        self.front = 0

    async def bring_to_front(self):
        self.front += 1


class _FakeCapture:
    def __init__(self):
        self.page = _FakePage()

    def run_in_loop(self, coro):
        return asyncio.run(coro)


class TestBrowserInteractionCompat(unittest.TestCase):
    def test_drag_moves_presses_moves_releases(self):
        from ok.device.interaction_methods.browser import BrowserInteraction

        capture = _FakeCapture()
        interaction = BrowserInteraction(capture)
        interaction.drag(10, 20, 110, 220)
        calls = capture.page.mouse.calls
        self.assertEqual(calls[0], ('move', 10, 20))
        self.assertEqual(calls[1][0], 'down')
        self.assertEqual(calls[-1][0], 'up')
        self.assertEqual(calls[-2], ('move', 110, 220))
        self.assertGreaterEqual(sum(1 for c in calls if c[0] == 'move'), 3)

    def test_release_and_restore_game_input_exist(self):
        from ok.device.interaction_methods.browser import BrowserInteraction

        capture = _FakeCapture()
        interaction = BrowserInteraction(capture)
        self.assertTrue(hasattr(interaction, 'release'))
        self.assertTrue(hasattr(interaction, 'restore_game_input'))
        with mock.patch.object(interaction, 'release_all', return_value=0) as release:
            self.assertTrue(interaction.restore_game_input())
        release.assert_called_once()
        self.assertEqual(capture.page.front, 1)


class TestGearWaitCompat(unittest.TestCase):
    """ok-script 新版 wait_until 不再接受 refresh_frame，Gear._wait 必须用现行签名。"""

    class _Task:
        duel_profile = 'Rover'
        duel_match = {}

        def __init__(self, labels):
            self.labels = labels
            self.seen = []

        def wait_until(self, condition, time_out=0, pre_action=None, post_action=None,
                       settle_time=-1, raise_if_not_found=False):
            self.seen.append(time_out)
            return condition()

        def next_frame(self):
            return np.zeros((90, 160, 3), dtype=np.uint8)

        def ocr(self, *region, frame=None, threshold=0.5):
            return [SimpleNamespace(name=label) for label in self.labels]

    def test_wait_accepts_current_executor_operation_signature(self):
        import inspect
        from ok.task.task import ExecutorOperation
        from src.task.wwduel.wardrobe import Gear

        self.assertNotIn('refresh_frame', inspect.signature(ExecutorOperation.wait_until).parameters)
        task = self._Task(['编辑'])
        box = Gear(task)._wait((0, 0, 1, 1), '编辑', exact=True)
        self.assertEqual(box.name, '编辑')
        self.assertEqual(task.seen, [5])

    def test_wait_reports_missing_label(self):
        from src.task.wwduel.wardrobe import Gear, SetupError

        with self.assertRaises(SetupError):
            Gear(self._Task([]))._wait((0, 0, 1, 1), '编辑', exact=True)


if __name__ == '__main__':
    unittest.main()
