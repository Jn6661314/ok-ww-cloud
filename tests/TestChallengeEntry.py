"""挑战入口（「单人挑战」→ 队伍页）的判定、兜底与「不再无限重启」。

对应反馈：周本一直卡在「单人挑战」那边，一直重启。

根因（代码层）：
1. 队伍页只认 PC 模板 team_start_challenge，云鸣潮换分辨率 / 手机投屏的
   安卓 UI 上必然失配 —— 画面已进队伍页却判成“没进”，上层抛错；
2. 详情页「单人挑战」的固定 OCR 区域漏按钮，点了等于没点；
3. 上面两种失败都被云游戏恢复链当成“页面卡死”去重启浏览器，重启后回到
   同一个详情页，于是无限重启。
"""

import os
import sys
import unittest
from unittest.mock import Mock, patch

# 和其他投屏测试一致: 先把 sys.path 指到运行副本, 否则先导入的 ok.* 会把
# src 解析成命名空间包, 同进程里后面的测试 import src.* 全崩。
WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
if WORK and os.path.isdir(WORK):
    os.chdir(WORK)
    if WORK not in sys.path:
        sys.path.insert(0, WORK)

from src import challenge_entry  # noqa: E402
from src.challenge_entry import (  # noqa: E402
    ChallengeEntryStuck,
    ensure_team_page,
    find_solo_button,
    stuck_message,
    team_page_visible,
)
from src import cloud_recovery  # noqa: E402


class _Box:
    def __init__(self, name='单人挑战', x=900, y=520):
        self.name = name
        self.x = x
        self.y = y


class _FakeTask:
    """只实现判定需要的最小面：find_one / ocr_contains / in_team_and_world / ocr。"""

    def __init__(self, features=(), texts=(), in_world=False, solo_boxes=None):
        self.features = set(features)
        self.texts = set(texts)
        self.in_world = in_world
        self.solo_boxes = list(solo_boxes or [])
        self.clicks = []
        self.ocr_calls = []
        self.logs = []
        self.sleeps = []
        self.tr = lambda text: text

    def find_one(self, name, threshold=None):
        return _Box(name) if name in self.features else None

    def ocr_contains(self, texts, box=None):
        return bool(self.texts & set(texts))

    def in_team_and_world(self):
        return self.in_world

    def ocr(self, x=0, y=0, to_x=1, to_y=1, match=None, **kwargs):
        self.ocr_calls.append((x, y, to_x, to_y))
        if not self.solo_boxes:
            return []
        # 第一个（窄）区域返回空，第二个（宽）区域返回按钮，模拟固定区域漏按钮。
        if len(self.ocr_calls) % 2 == 1:
            return []
        return list(self.solo_boxes)

    def click(self, box, after_sleep=0, **kwargs):
        self.clicks.append(box)

    def wait_click_skip_dialog_confirm(self, time_out=1):
        return False

    def sleep(self, seconds):
        self.sleeps.append(seconds)

    def log_info(self, message):
        self.logs.append(message)

    def log_warning(self, message):
        self.logs.append(message)


class TeamPageVisibleTest(unittest.TestCase):

    def test_pc_template_is_enough(self):
        task = _FakeTask(features=('team_start_challenge',))
        self.assertTrue(team_page_visible(task))

    def test_template_miss_but_bottom_text_still_counts(self):
        # 手机上模板必然失配，但底部有「开启挑战」——不能再判成“没进队伍”。
        task = _FakeTask(texts=('开启挑战',))
        self.assertTrue(team_page_visible(task))

    def test_already_in_world_counts(self):
        task = _FakeTask(in_world=True)
        self.assertTrue(team_page_visible(task))

    def test_empty_screen_is_not_team(self):
        task = _FakeTask()
        self.assertFalse(team_page_visible(task))


class FindSoloButtonTest(unittest.TestCase):

    def test_wide_box_fallback_finds_button(self):
        task = _FakeTask(solo_boxes=[_Box()])
        box = find_solo_button(task)
        self.assertIsNotNone(box)
        # 窄区域先试、宽区域兜底：说明第一次没认到时确实放宽了范围。
        self.assertGreaterEqual(len(task.ocr_calls), 2)
        self.assertEqual(task.ocr_calls[0][0], challenge_entry.SOLO_SEARCH_BOXES[0][0])
        self.assertEqual(task.ocr_calls[1][0], challenge_entry.SOLO_SEARCH_BOXES[1][0])

    def test_returns_none_when_nothing_on_screen(self):
        task = _FakeTask()
        self.assertIsNone(find_solo_button(task))


class EnsureTeamPageTest(unittest.TestCase):

    def test_returns_true_when_already_team(self):
        task = _FakeTask(texts=('开启挑战',))
        self.assertTrue(ensure_team_page(task))
        self.assertEqual(task.clicks, [])

    def test_reclicks_solo_button_once_then_succeeds(self):
        task = _FakeTask(solo_boxes=[_Box()])
        original_click = task.click

        def click_then_open(box, after_sleep=0, **kwargs):
            original_click(box, after_sleep=after_sleep, **kwargs)
            task.texts.add('开启挑战')  # 补点之后画面进了队伍页

        task.click = click_then_open
        self.assertTrue(ensure_team_page(task, anchor=_Box(), time_out=0, retries=1))
        self.assertEqual(len(task.clicks), 1)

    def test_gives_up_without_clicking_when_no_button(self):
        task = _FakeTask()
        self.assertFalse(ensure_team_page(task, time_out=0, retries=2))
        self.assertEqual(task.clicks, [])


class StuckErrorTest(unittest.TestCase):

    def test_error_is_marked_non_restartable(self):
        self.assertTrue(getattr(ChallengeEntryStuck('x'), 'no_cloud_restart', False))

    def test_stuck_message_mentions_solo_page(self):
        task = _FakeTask(solo_boxes=[_Box()])
        self.assertIn('单人挑战', stuck_message(task))

    def test_stuck_message_falls_back_when_page_unknown(self):
        task = _FakeTask()
        self.assertIn('队伍页', stuck_message(task))


class CloudRestartOptOutTest(unittest.TestCase):

    def test_direct_marker(self):
        self.assertTrue(cloud_recovery.restart_opted_out(ChallengeEntryStuck('stuck')))

    def test_marker_via_wrapped_cause(self):
        try:
            try:
                raise ChallengeEntryStuck('stuck')
            except ChallengeEntryStuck as inner:
                raise RuntimeError('Teleport to boss failed') from inner
        except RuntimeError as wrapped:
            self.assertTrue(cloud_recovery.restart_opted_out(wrapped))

    def test_plain_error_still_restartable(self):
        self.assertFalse(cloud_recovery.restart_opted_out(RuntimeError('timeout')))

    def test_cyclic_chain_does_not_hang(self):
        first = RuntimeError('a')
        second = RuntimeError('b')
        first.__cause__ = second
        second.__cause__ = first
        self.assertFalse(cloud_recovery.restart_opted_out(first))


class RecoveryStopsInsteadOfRestartingTest(unittest.TestCase):

    def _task(self):
        task = Mock()
        task.is_browser.return_value = True
        task.tr = lambda text: text
        task.config = {}
        task.name = '周本'
        task.logged_in = True
        # run_with_cloud_recovery 开头会查停止标志，Mock 默认返回真值会被当成“已停止”
        task.executor.exit_event.is_set.return_value = False
        return task

    def test_stuck_error_does_not_restart_browser(self):
        task = self._task()
        calls = {'refresh': 0}

        def refresh(*args, **kwargs):
            calls['refresh'] += 1
            return True

        with patch.object(cloud_recovery, 'refresh_cloud_game', side_effect=refresh), \
                patch.object(cloud_recovery, 'snapshot_reward_dungeon'):
            with self.assertRaises(ChallengeEntryStuck):
                cloud_recovery.run_with_cloud_recovery(
                    task, lambda: (_ for _ in ()).throw(ChallengeEntryStuck('卡在单人挑战')))

        self.assertEqual(calls['refresh'], 0, '卡在单人挑战时不应该重启浏览器')

    def test_repeatable_error_still_restarts(self):
        task = self._task()
        calls = {'refresh': 0}

        def refresh(*args, **kwargs):
            calls['refresh'] += 1
            raise RuntimeError('stop after first restart')

        with patch.object(cloud_recovery, 'refresh_cloud_game', side_effect=refresh), \
                patch.object(cloud_recovery, 'snapshot_reward_dungeon'):
            with self.assertRaises(RuntimeError):
                cloud_recovery.run_with_cloud_recovery(
                    task, lambda: (_ for _ in ()).throw(RuntimeError('canvas timeout')))

        self.assertEqual(calls['refresh'], 1)


if __name__ == '__main__':
    unittest.main()
