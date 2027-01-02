# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)

"""ok_cube_duel(命运博弈) 失败自动重开（定制版增量）测试。

随包插件已变基到上游 v1.2.5（上游所有版本都没有失败自动重开）。定制版在 1.2.5 上
重新打了「失败自动重开」：输了先点结算页的「再次挑战」，再在挑战详情页点「开始挑战」；
赢了不点；并禁止插件页「更新插件」用上游整包覆盖掉这条增量。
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
        self.tutorial_closes = 0

    def click_result_confirm(self, task):
        self.confirm_clicks += 1

    def reset_watchdog(self):
        self.watchdog_resets += 1

    def click_tutorial_close(self, task):
        self.tutorial_closes += 1


class FakeRecognizer:

    def __init__(self, phase):
        self.phase = phase

    def detect_phase(self, task):
        return self.phase


def make_task(phase, config=None, ocr_boxes=None, raw_boxes=None):
    """ocr_boxes: 带 match= 的精确匹配返回；raw_boxes: 不带 match 的整块 OCR 返回。"""
    task = object.__new__(plugin.CubeDuelBattleTask)
    task.config = dict(config or {})
    task._actuator = FakeActuator()
    task._recognizer = FakeRecognizer(phase)
    task.clicks = []
    task.logs = []
    task.log_info = lambda *a, **k: task.logs.append(a[0] if a else '')
    task.sleep = lambda *a, **k: None

    def fake_ocr(*a, **k):
        if 'match' in k:
            wanted = tuple(k.get('match') or ())
            return [b for b in (ocr_boxes or [])
                    if not wanted or any(tok and tok in getattr(b, 'name', '') for tok in wanted)]
        if raw_boxes is not None:
            return list(raw_boxes)
        return []

    task.ocr = fake_ocr
    task.click_box = lambda box, **k: task.clicks.append(box)
    task.info_set = lambda *a, **k: None

    # run() 在结算分支之后还会碰到的战斗态字段
    task._in_battle = True
    task._no_combo_since = 1.0
    task._weather = WeatherModifiers()
    task._weather_inspected = True
    task._pending_auto_retry = False
    task._pending_auto_retry_since = 0.0
    task._auto_retry_last_click = 0.0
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

    def test_defeat_retry_found_by_raw_ocr_when_match_misses(self):
        # 精确 match 没命中时，整块 OCR 里含「再次」等字样也要能点中（覆盖按钮在右侧/OCR 拆字）
        confirm = FakeBox('确定')
        retry = FakeBox('再次挑战')
        task = make_task(BattlePhase.DEFEAT, {'失败自动重开': True},
                         ocr_boxes=[], raw_boxes=[confirm, retry])
        plugin.CubeDuelBattleTask.run(task)
        self.assertEqual(task.clicks, [retry])
        self.assertEqual(task._actuator.confirm_clicks, 0)
        self.assertTrue(task._pending_auto_retry)

    def test_defeat_raw_ocr_ignores_confirm_only(self):
        confirm = FakeBox('确定')
        task = make_task(BattlePhase.DEFEAT, {'失败自动重开': True},
                         ocr_boxes=[], raw_boxes=[confirm])
        plugin.CubeDuelBattleTask.run(task)
        self.assertEqual(task.clicks, [])
        self.assertEqual(task._actuator.confirm_clicks, 1)
        self.assertTrue(task._pending_auto_retry)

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

    def test_victory_prefers_next_opponent_over_confirm(self):
        nxt = FakeBox('下一个对手')
        confirm = FakeBox('确定')
        task = make_task(BattlePhase.VICTORY, {'结算自动继续': True},
                         ocr_boxes=[nxt, confirm], raw_boxes=[confirm, nxt])
        plugin.CubeDuelBattleTask.run(task)
        self.assertEqual(task.clicks, [nxt])
        self.assertEqual(task._actuator.confirm_clicks, 0)
        self.assertFalse(task._in_battle)

    def test_victory_finds_next_opponent_in_raw_ocr(self):
        # 精确 match 没命中时，整块 OCR 里带「下个」也要点中右侧按钮，不退回确认
        confirm = FakeBox('确认')
        nxt = FakeBox('选择下个对手')
        task = make_task(BattlePhase.VICTORY, {'结算自动继续': True},
                         ocr_boxes=[], raw_boxes=[confirm, nxt])
        plugin.CubeDuelBattleTask.run(task)
        self.assertEqual(task.clicks, [nxt])
        self.assertEqual(task._actuator.confirm_clicks, 0)

    def test_victory_falls_back_to_confirm_without_next_opponent(self):
        confirm = FakeBox('确认')
        task = make_task(BattlePhase.VICTORY, {'结算自动继续': True},
                         ocr_boxes=[confirm], raw_boxes=[confirm])
        plugin.CubeDuelBattleTask.run(task)
        self.assertEqual(task.clicks, [])
        self.assertEqual(task._actuator.confirm_clicks, 1)

    def test_victory_does_not_click_when_auto_continue_off(self):
        nxt = FakeBox('下一个对手')
        task = make_task(BattlePhase.VICTORY, {'结算自动继续': False}, [nxt])
        plugin.CubeDuelBattleTask.run(task)
        self.assertEqual(task.clicks, [])
        self.assertEqual(task._actuator.confirm_clicks, 0)

    def test_out_of_battle_clicks_start_challenge_and_waits_for_battle(self):
        start_box = FakeBox('开始挑战')
        task = make_task(BattlePhase.OUT_OF_BATTLE, {'失败自动重开': True}, [start_box])
        task._in_battle = False
        task._pending_auto_retry = True
        task._pending_auto_retry_since = time.monotonic()
        task._try_passive_challenge_scan = lambda: None
        plugin.CubeDuelBattleTask.run(task)
        self.assertEqual([box.name for box in task.clicks], ['开始挑战'])
        # 点完还停在详情页（淡出/加载中），待办保留到真正进战再清
        self.assertTrue(task._pending_auto_retry)
        self.assertGreater(task._auto_retry_last_click, 0.0)

    def test_start_challenge_click_has_cooldown(self):
        start_box = FakeBox('开始挑战')
        task = make_task(BattlePhase.OUT_OF_BATTLE, {'失败自动重开': True}, [start_box])
        task._in_battle = False
        task._pending_auto_retry = True
        task._pending_auto_retry_since = time.monotonic()
        task._try_passive_challenge_scan = lambda: None
        plugin.CubeDuelBattleTask.run(task)
        plugin.CubeDuelBattleTask.run(task)
        self.assertEqual([box.name for box in task.clicks], ['开始挑战'])

    def test_entering_battle_clears_pending_retry(self):
        task = make_task(BattlePhase.POPUP_TUTORIAL, {'失败自动重开': True})
        task._in_battle = False
        task._pending_auto_retry = True
        task._pending_auto_retry_since = time.monotonic()
        task._reset_battle_session_state = lambda: None
        task._load_last_loadout = lambda: None
        task._get_core_badge = lambda: plugin.CoreBadgeArchetype.FATE
        plugin.CubeDuelBattleTask.run(task)
        self.assertFalse(task._pending_auto_retry)
        self.assertEqual(task._auto_retry_last_click, 0.0)
        self.assertTrue(task._in_battle)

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
        # 「确定」在 0.64~0.79、「下一步」在 0.79~0.94，搜索带要整条底栏都盖住
        self.assertLessEqual(y1, 0.83)
        self.assertGreaterEqual(y2, 0.94)
        self.assertLessEqual(x1, 0.64)
        self.assertGreaterEqual(x2, 0.94)

    def test_detect_phase_recognizes_defeat_from_retry_button(self):
        from vision.battle_recognizer import BattleRecognizer
        recognizer = object.__new__(BattleRecognizer)
        retry_rect = tuple(BattleRegions.RESULT_RETRY_SEARCH)

        class PhaseTask:
            _in_battle = True

            def ocr(self, x, y, to_x, to_y, **k):
                if (x, y, to_x, to_y) == retry_rect:
                    return [FakeBox('再次挑战')]
                return []

        self.assertEqual(recognizer.detect_phase(PhaseTask()), BattlePhase.DEFEAT)

    def test_detect_phase_ignores_retry_button_outside_battle(self):
        # 终焉矩阵等界面底栏也有「重新挑战/开始挑战」，没进方块对局时不能认成失败结算
        from vision.battle_recognizer import BattleRecognizer
        recognizer = object.__new__(BattleRecognizer)
        retry_rect = tuple(BattleRegions.RESULT_RETRY_SEARCH)
        start_rect = tuple(BattleRegions.CHALLENGE_START_BTN)

        class PhaseTask:
            _in_battle = False

            def ocr(self, x, y, to_x, to_y, **k):
                if (x, y, to_x, to_y) == retry_rect:
                    return [FakeBox('重新挑战')]
                if (x, y, to_x, to_y) == start_rect:
                    return [FakeBox('开始挑战')]
                return []

        self.assertEqual(recognizer.detect_phase(PhaseTask()), BattlePhase.OUT_OF_BATTLE)

    def test_non_battle_defeat_screen_never_clicks(self):
        # 没确认进过对局时，即使识别层误报结算也不允许盲点「再次挑战/确定」
        retry_box = FakeBox('重新挑战')
        task = make_task(BattlePhase.DEFEAT, {'失败自动重开': True}, [retry_box])
        task._in_battle = False
        plugin.CubeDuelBattleTask.run(task)
        self.assertEqual(task.clicks, [])
        self.assertEqual(task._actuator.confirm_clicks, 0)
        self.assertFalse(task._pending_auto_retry)

    def test_updater_refuses_to_overwrite_custom_build(self):
        import plugin_updater
        ok, message = plugin_updater.check_and_stage_update()
        self.assertFalse(ok)
        self.assertIn('定制版', message)

    def test_manifest_version_matches_release(self):
        manifest = json.loads((PLUGIN / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['version'], '1.2.5')


if __name__ == '__main__':
    unittest.main()