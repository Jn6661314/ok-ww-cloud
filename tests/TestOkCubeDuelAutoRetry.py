# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)

"""ok_cube_duel(命运博弈) 失败自动重开（定制版增量）测试。

上游 1.2.1 的失败结算只点「确定」，输完就停在结算/详情页。定制版加了
「失败自动重开」：输了先点结算页的「再次挑战」，再在挑战详情页点「开始挑战」；
赢了不点。这里只测这条增量逻辑，不动插件原有算法。
"""
import json
import time
import unittest
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / 'ok_import' / 'ok_cube_duel'
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))

import CubeDuelBattleTask as plugin  # noqa: E402
from vision.regions import BattleRegions  # noqa: E402

BattlePhase = plugin.BattlePhase
WeatherModifiers = plugin.WeatherModifiers


class FakeBox:
    """最小 Box 替身：只提供 name 与打印。"""

    def __init__(self, name):
        self.name = name

    def __str__(self):
        return f'FakeBox({self.name})'


class FakeActuator:

    def __init__(self):
        self.debug_dump = None
        self.confirm_clicks = 0
        self.watchdog_resets = 0

    def click_result_confirm(self, task):
        self.confirm_clicks += 1

    def reset_watchdog(self):
        self.watchdog_resets += 1


class FakeRecognizer:

    def __init__(self, phase):
        self.phase = phase

    def detect_phase(self, task):
        return self.phase


def make_task(phase, config=None, ocr_boxes=None):
    task = object.__new__(plugin.CubeDuelBattleTask)
    task.config = dict(config or {})
    task._actuator = FakeActuator()
    task._recognizer = FakeRecognizer(phase)
    task.clicks = []
    task.logs = []
    task.log_info = lambda *a, **k: task.logs.append(a[0] if a else '')
    task.sleep = lambda *a, **k: None
    task.ocr = lambda *a, **k: list(ocr_boxes or [])
    task.click_box = lambda box, **k: task.clicks.append(box)
    task.info_set = lambda *a, **k: None

    # run() 在结算分支之后还会碰到的战斗态字段
    task._in_battle = True
    task._no_combo_since = 1.0
    task._weather = WeatherModifiers()
    task._weather_inspected = True
    task._pending_auto_retry = False
    task._pending_auto_retry_since = 0.0
    return task


class OkCubeDuelAutoRetryTest(unittest.TestCase):

    def test_default_config_ships_switch_on(self):
        # 与作者新版截图中「失败自动重开」默认开启一致
        text = (PLUGIN / 'CubeDuelBattleTask.py').read_text(encoding='utf-8')
        self.assertIn('"失败自动重开": True', text)
        self.assertTrue(make_task(BattlePhase.DEFEAT)._auto_retry_after_defeat_enabled())
        self.assertFalse(make_task(
            BattlePhase.DEFEAT, {'失败自动重开': False})._auto_retry_after_defeat_enabled())

    def test_defeat_clicks_retry_before_confirm(self):
        retry_box = FakeBox('再次挑战')
        task = make_task(BattlePhase.DEFEAT, {'失败自动重开': True}, [retry_box])
        plugin.CubeDuelBattleTask.run(task)
        self.assertEqual(task.clicks, [retry_box])
        self.assertEqual(task._actuator.confirm_clicks, 0)
        self.assertTrue(task._pending_auto_retry)
        self.assertFalse(task._in_battle)

    def test_defeat_falls_back_to_confirm_when_retry_missing(self):
        task = make_task(BattlePhase.DEFEAT, {'失败自动重开': True}, [])
        plugin.CubeDuelBattleTask.run(task)
        self.assertEqual(task.clicks, [])
        self.assertEqual(task._actuator.confirm_clicks, 1)
        self.assertTrue(task._pending_auto_retry)

    def test_switch_off_keeps_old_behaviour(self):
        retry_box = FakeBox('再次挑战')
        task = make_task(BattlePhase.DEFEAT, {'失败自动重开': False}, [retry_box])
        plugin.CubeDuelBattleTask.run(task)
        self.assertEqual(task.clicks, [])
        self.assertEqual(task._actuator.confirm_clicks, 1)
        self.assertFalse(task._pending_auto_retry)

    def test_victory_never_retries(self):
        retry_box = FakeBox('再次挑战')
        task = make_task(BattlePhase.VICTORY, {'失败自动重开': True}, [retry_box])
        plugin.CubeDuelBattleTask.run(task)
        self.assertEqual(task.clicks, [])
        self.assertEqual(task._actuator.confirm_clicks, 1)
        self.assertFalse(task._pending_auto_retry)

    def test_out_of_battle_clicks_start_challenge(self):
        start_box = FakeBox('开始挑战')
        task = make_task(BattlePhase.OUT_OF_BATTLE, {'失败自动重开': True}, [start_box])
        task._in_battle = False
        task._pending_auto_retry = True
        task._pending_auto_retry_since = time.monotonic()
        task._try_passive_challenge_scan = lambda: None
        plugin.CubeDuelBattleTask.run(task)
        self.assertEqual([box.name for box in task.clicks], ['开始挑战'])
        self.assertFalse(task._pending_auto_retry)

    def test_start_challenge_timeout_gives_up(self):
        start_box = FakeBox('开始挑战')
        task = make_task(BattlePhase.OUT_OF_BATTLE, {'失败自动重开': True}, [start_box])
        task._in_battle = False
        task._pending_auto_retry = True
        task._pending_auto_retry_since = time.monotonic() - plugin.AUTO_RETRY_TIMEOUT_SEC - 1
        task._try_passive_challenge_scan = lambda: None
        plugin.CubeDuelBattleTask.run(task)
        self.assertEqual(task.clicks, [])
        self.assertFalse(task._pending_auto_retry)

    def test_retry_search_region_covers_settlement_buttons(self):
        rect = BattleRegions.RESULT_RETRY_SEARCH
        self.assertEqual(len(rect), 4)
        x1, y1, x2, y2 = rect
        self.assertTrue(0.0 <= x1 < x2 <= 1.0)
        self.assertTrue(0.0 <= y1 < y2 <= 1.0)
        # 「确定」按钮在 y 0.83~0.94，搜索带必须把它连同左侧按钮一起覆盖住
        self.assertLessEqual(y1, 0.83)
        self.assertGreaterEqual(y2, 0.94)

    def test_manifest_version_matches_release(self):
        manifest = json.loads((PLUGIN / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['version'], '1.2.1')


if __name__ == '__main__':
    unittest.main()
