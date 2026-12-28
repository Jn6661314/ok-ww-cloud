# -*- coding: utf-8 -*-
"""v1.10.32 修复项回归测试。

覆盖本轮四条改动：
  1. Boss 名字 OCR 反色兜底（纯白字被花背景吃掉时先反色再 OCR）；
  2. #1992 快速进战（wait_for_boss_appearance）与「重新挑战」点击失误判断；
  3. 领取奖励弹窗的 ESC 复查（按一次没关掉就补按）；
  4. 投屏队伍栏只剩一条满血条时按槽位间距补回残血短血条；
  5. 单电脑双机配置加载（configs/dualpc.json / OKWW_REMOTE_DESKTOP）。
"""
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
if os.path.isdir(WORK):
    os.chdir(WORK)
sys.path.insert(0, WORK)

from ok import Box  # noqa: E402
from src.combat.CombatCheck import (  # noqa: E402
    BOSS_NAME_OCR_MIN_CHARS, CombatCheck, _invert_for_ocr, ocr_text_chars)
from src.task.BaseWWTask import BaseWWTask  # noqa: E402
from src.task.FarmEchoTask import (  # noqa: E402
    RECHALLENGE_MAX_FAILED_GROUPS, RECHALLENGE_RETRIES_PER_GROUP,
    RECHALLENGE_VANISH_CONFIRMS, FarmEchoTask)


class OcrBossNameTest(unittest.TestCase):
    """#121: 正常 OCR 读不到字 → 同一块裁图反色再读；正常读得到不发起第二次。"""

    def _task(self, responses):
        calls = []
        task = object.__new__(CombatCheck)
        task.box_of_screen = lambda *a, **k: 'BOX'
        seq = list(responses)

        def ocr(box=None, target_height=None, name=None, frame_processor=None, **kw):
            calls.append(frame_processor)
            return seq.pop(0)

        task.ocr = ocr
        return task, calls

    def test_normal_read_needs_no_invert(self):
        task, calls = self._task([['Lv.90 梦魇·无冠者']])
        self.assertEqual(task.ocr_boss_name(), ['Lv.90 梦魇·无冠者'])
        self.assertEqual(len(calls), 1, '正常读得到字就不该再发一次 OCR')
        self.assertIsNone(calls[0])

    def test_blank_result_falls_back_to_inverted_frame(self):
        task, calls = self._task([[], ['Lv.90 无冠者']])
        self.assertEqual(task.ocr_boss_name(), ['Lv.90 无冠者'])
        self.assertEqual(len(calls), 2)
        self.assertIs(calls[1], _invert_for_ocr, '兜底那次必须带反色预处理')

    def test_invert_kept_only_when_it_reads_more(self):
        task, _calls = self._task([['无'], []])
        self.assertEqual(task.ocr_boss_name(), ['无'], '反色读得更少就保留原结果')

    def test_invert_result_wins_when_more_chars(self):
        task, _calls = self._task([['无'], ['无冠者']])
        self.assertEqual(task.ocr_boss_name(), ['无冠者'])

    def test_ocr_text_chars_counts_boxes_and_strings(self):
        box = Box(0, 0, 10, 10, name=' 无冠者 ')
        self.assertEqual(ocr_text_chars(['Lv.90 ', box]), 8)
        self.assertEqual(ocr_text_chars(None), 0)
        self.assertTrue(ocr_text_chars(['无冠者']) >= BOSS_NAME_OCR_MIN_CHARS)

    def test_invert_helper(self):
        img = np.zeros((2, 2, 3), dtype=np.uint8)
        self.assertEqual(int(_invert_for_ocr(img)[0, 0, 0]), 255)
        self.assertIsNone(_invert_for_ocr(None))


class _LangTask(FarmEchoTask):
    """game_lang 在真实对象里由窗口标题推出来；测试里直接给固定值。"""

    lang = 'zh_CN'

    @property
    def game_lang(self):
        return self.lang


class BossAppearTest(unittest.TestCase):
    """#1992 快速流程: 名字条/战斗判据一成立就进战，读不到时限到回退。"""

    def _task(self, combat_seq, name_seq, lang='zh_CN'):
        task = object.__new__(_LangTask)
        task.lang = lang
        task.tr = lambda s: s
        task.log_info = lambda *a, **k: None
        task.sleep = lambda *a, **k: None
        task.boss_dict = {}
        task.aim_boss = None
        task._in_combat = False
        task.scene = None
        cs, ns = list(combat_seq), list(name_seq)
        task.in_combat = lambda: cs.pop(0) if len(cs) > 1 else cs[0]
        task.check_boss_name = lambda: ns.pop(0) if len(ns) > 1 else ns[0]
        return task

    def test_in_combat_enters_immediately(self):
        task = self._task([True], [False])
        self.assertTrue(task.wait_for_boss_appearance(time_out=10))

    def test_boss_name_sets_combat_state(self):
        task = self._task([False], [False, True])
        self.assertTrue(task.wait_for_boss_appearance(time_out=10))
        self.assertTrue(task._in_combat, '读到名字条要置 in_combat')

    def test_timeout_falls_back_without_raising(self):
        task = self._task([False], [False])
        self.assertFalse(task.wait_for_boss_appearance(time_out=0))
        self.assertFalse(task._in_combat)

    def test_non_zh_lang_skips(self):
        task = self._task([True], [True], lang='en_US')
        self.assertFalse(task.wait_for_boss_appearance(time_out=0))

    def test_check_boss_name_returns_bool_and_sets_aim_boss(self):
        task = object.__new__(_LangTask)
        task.lang = 'zh_CN'
        task.box_of_screen = lambda *a, **k: 'BOX'
        task.aim_boss = None
        task.boss_dict = {'Lorelei': {'name': '罗蕾莱'}}
        task.ocr_boss_name = lambda box=None: [Box(0, 0, 100, 20, name='Lv.90 罗蕾莱')]
        self.assertTrue(task.check_boss_name())
        self.assertEqual(task.aim_boss, 'Lorelei')


class RechallengeClickTest(unittest.TestCase):
    """#1992 失误判断: 点完复查按钮是否消失，补点有上限，绝不空等两分钟。"""

    def _task(self, states):
        task = object.__new__(FarmEchoTask)
        task.tr = lambda s: s
        task.log_info = lambda *a, **k: None
        task.log_warning = lambda *a, **k: None
        task.sleep = lambda *a, **k: None
        task.click = Mock()
        seq = list(states)
        task.realm_restart_state = lambda allow_realm=False: (
            seq.pop(0) if len(seq) > 1 else seq[0])
        return task

    def setUp(self):
        self.box = Box(580, 650, 130, 45, name='重新挑战')

    def test_button_gone_confirms_success(self):
        task = self._task([None])
        self.assertTrue(task.click_rechallenge_and_wait(self.box))
        task.click.assert_called_once_with(self.box, after_sleep=0)

    def test_click_dropped_gets_retried(self):
        task = self._task([self.box, None, None])
        self.assertTrue(task.click_rechallenge_and_wait(self.box))
        self.assertEqual(task.click.call_count, 2, '按钮还在说明这一下丢了，要补点')

    def test_single_frame_vanish_is_not_enough(self):
        task = self._task([None, self.box, None, None])
        self.assertTrue(task.click_rechallenge_and_wait(self.box))
        self.assertEqual(task.click.call_count, 2)
        self.assertTrue(RECHALLENGE_VANISH_CONFIRMS >= 2)

    def test_gives_up_after_bounded_retries(self):
        task = self._task([self.box])
        self.assertFalse(task.click_rechallenge_and_wait(self.box),
                         '按钮一直不消失要给调用方返回 False，不能死等')
        expected = 1 + RECHALLENGE_RETRIES_PER_GROUP * RECHALLENGE_MAX_FAILED_GROUPS + 2
        self.assertEqual(task.click.call_count, expected)


class ClaimButtonTest(unittest.TestCase):
    """#1992 ESC 失误判断: ESC 按完复查，弹窗还在就补按一次。"""

    def _task(self, claim_seq):
        task = object.__new__(BaseWWTask)
        task.sleep = Mock()
        task.send_key = Mock()
        seq = list(claim_seq)
        task.has_claim = lambda: seq.pop(0) if len(seq) > 1 else seq[0]
        task.wait_until = lambda cond, **kw: cond()
        return task

    def test_no_claim_returns_false_without_esc(self):
        task = self._task([False])
        self.assertFalse(task.handle_claim_button())
        task.send_key.assert_not_called()

    def test_esc_once_closes_claim(self):
        task = self._task([True, False])
        self.assertTrue(task.handle_claim_button())
        self.assertEqual(task.send_key.call_count, 1)

    def test_esc_retried_when_popup_stays(self):
        task = self._task([True])
        self.assertTrue(task.handle_claim_button())
        self.assertEqual(task.send_key.call_count, 2, 'ESC 丢键时弹窗还在，必须补按一次')


class PartialTeamBarTest(unittest.TestCase):
    """队伍栏只剩一条满血条时，按槽位间距把残血短血条补回来。"""

    W, H = 1184, 540

    def _frame(self):
        frame = np.zeros((self.H, self.W, 3), dtype=np.uint8)
        x0, x1 = self.avatars.DEFAULT_STRIP_X
        cx_full = int((x0 + x1) / 2 * self.W)
        y_full = 200
        # 满血条 48px 宽（白、3 行高）
        frame[y_full:y_full + 3, cx_full - 24:cx_full + 24] = 255
        # 残血条 21px 宽，落在满血条下方一个槽位间距处，中心对齐
        y_partial = y_full + int(round(self.avatars.BAR_SLOT_PITCH_RATIO * self.H))
        frame[y_partial:y_partial + 3, cx_full - 10:cx_full + 11] = 255
        return frame, y_full + 1, y_partial + 1

    def setUp(self):
        from src import android_team_avatars as avatars
        self.avatars = avatars
        self._old_region = (avatars.STRIP_X, avatars.STRIP_Y, avatars._REGION_LOADED)
        avatars.STRIP_X, avatars.STRIP_Y = avatars.DEFAULT_STRIP_X, avatars.DEFAULT_STRIP_Y
        avatars._REGION_LOADED = True

    def tearDown(self):
        self.avatars.STRIP_X, self.avatars.STRIP_Y, self.avatars._REGION_LOADED = self._old_region

    def test_partial_bar_recovered_next_to_full_bar(self):
        frame, y_full, y_partial = self._frame()
        bars = self.avatars.find_slot_bars(frame)
        self.assertEqual(len(bars), 2, f'残血短血条应被补回, 实际 {bars}')
        ys = sorted(round(b[0]) for b in bars)
        self.assertAlmostEqual(ys[0], y_full, delta=2)
        self.assertAlmostEqual(ys[1], y_partial, delta=2)

    def test_no_partial_bar_keeps_single_slot(self):
        frame, y_full, y_partial = self._frame()
        frame[y_partial - 5:y_partial + 5, :] = 0  # 擦掉残血条
        bars = self.avatars.find_slot_bars(frame)
        self.assertEqual(len(bars), 1)
        self.assertAlmostEqual(bars[0][0], y_full, delta=2)


class DualpcConfigTest(unittest.TestCase):
    """单电脑双机: 无配置时对原有行为零影响；配置启用才切远程主屏。"""

    def _load(self, data=None, env_url=None):
        import config as config_mod
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'dualpc.json')
            if data is not None:
                with open(path, 'w', encoding='utf-8') as f:
                    json.dump(data, f)
            old_cfg = os.environ.get('OKWW_DUALPC_CONFIG')
            old_env = os.environ.get('OKWW_REMOTE_DESKTOP')
            os.environ['OKWW_DUALPC_CONFIG'] = path
            if env_url is None:
                os.environ.pop('OKWW_REMOTE_DESKTOP', None)
            else:
                os.environ['OKWW_REMOTE_DESKTOP'] = env_url
            windows_cfg = config_mod.config.get('windows') or {}
            old_start_exe = windows_cfg.get('start_exe', '__missing__')
            try:
                cfg = config_mod._load_dualpc_config()
                start_exe_after = windows_cfg.get('start_exe', '__missing__')
            finally:
                if old_cfg is None:
                    os.environ.pop('OKWW_DUALPC_CONFIG', None)
                else:
                    os.environ['OKWW_DUALPC_CONFIG'] = old_cfg
                if old_env is None:
                    os.environ.pop('OKWW_REMOTE_DESKTOP', None)
                else:
                    os.environ['OKWW_REMOTE_DESKTOP'] = old_env
                if old_start_exe == '__missing__':
                    windows_cfg.pop('start_exe', None)
                else:
                    windows_cfg['start_exe'] = old_start_exe
        return cfg, start_exe_after

    def test_missing_or_disabled_config_stays_off(self):
        cfg, _start_exe = self._load(None)
        self.assertFalse(cfg['enabled'])
        cfg, _start_exe = self._load({'enabled': False, 'url': 'http://192.168.1.2:8766'})
        self.assertFalse(cfg['enabled'])

    def test_enabled_config_turns_off_client_autostart(self):
        cfg, start_exe = self._load({'enabled': True, 'url': 'http://192.168.61.1:8766'})
        self.assertTrue(cfg['enabled'])
        self.assertEqual(cfg['url'], 'http://192.168.61.1:8766')
        self.assertIs(start_exe, False,
                      '双机模式游戏在宿主跑, 虚拟机里不该再启动客户端')

    def test_env_url_enables_remote_desktop(self):
        cfg, _start_exe = self._load(None, env_url='http://127.0.0.1:8766')
        self.assertTrue(cfg['enabled'])
        self.assertEqual(cfg['url'], 'http://127.0.0.1:8766')


if __name__ == '__main__':
    unittest.main()