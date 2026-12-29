# 定制环境引导
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)

import hashlib
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

from src import apply_update_helper as h
from src import update_sources as us
from src.task import BaseWWTask as bt
from src.task.FarmEchoTask import FarmEchoTask
from src.combat.CombatCheck import CombatCheck


class _Log:
    def __init__(self):
        self.messages = []

    def __call__(self, msg):
        self.messages.append(msg)


class UpdateCrossDriveTest(unittest.TestCase):
    def test_move_cross_device_falls_back_to_copy_replace(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / 'c_drive' / 'a.bin'
            dst = root / 'd_drive' / 'a.bin'
            src.parent.mkdir()
            dst.parent.mkdir()
            src.write_bytes(b'new-content')
            dst.write_bytes(b'old-content')
            real_replace = os.replace

            def fake_replace(a, b):
                if Path(a) == src:
                    err = OSError('cross device')
                    err.winerror = 17
                    raise err
                return real_replace(a, b)

            with mock.patch.object(h.os, 'replace', side_effect=fake_replace):
                h.move(src, dst)
            self.assertFalse(src.exists())
            self.assertEqual(dst.read_bytes(), b'new-content')
            self.assertEqual(list(dst.parent.glob('.*.upd')), [])

    def test_restart_retries_without_breakaway_on_permission_error(self):
        log = _Log()
        calls = []

        def fake_popen(cmd, **kwargs):
            calls.append(kwargs.get('creationflags'))
            if len(calls) == 1:
                raise PermissionError(13, 'denied')
            return mock.MagicMock()

        spec = {'cmd': ['pythonw', 'main.py'], 'cwd': '.'}
        with mock.patch.object(h.subprocess, 'Popen', side_effect=fake_popen):
            self.assertTrue(h.restart({'restart': spec}, log))
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0] & h.CREATE_BREAKAWAY_FROM_JOB)
        self.assertFalse(calls[1] & h.CREATE_BREAKAWAY_FROM_JOB)

    def test_staging_root_prefers_install_drive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'working'
            root.mkdir()
            with mock.patch.dict(os.environ, {'OKWW_UPDATE_STAGE_DIR': ''}):
                stage = us.staging_root(root)
            self.assertEqual(stage, root.parent / 'update_stage')
            self.assertTrue(stage.is_dir())

    def test_fixed_updater_is_not_overwritten_by_old_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'src').mkdir()
            (root / 'src' / 'apply_update_helper.py').write_bytes(b'fixed-local')
            old_sha = next(iter(us.BUGGY_UPDATER_SHAS['src/apply_update_helper.py']))
            manifest = {'version': 'v1.10.35', 'commit': 'a' * 40,
                        'files': {'src/apply_update_helper.py': {'sha256': old_sha, 'size': 1}}}
            plan = {'download': ['src/apply_update_helper.py'], 'delete': []}
            with mock.patch.object(us, 'load_manifest', return_value=manifest), \
                    mock.patch.object(us.iu, 'plan_update', return_value=plan), \
                    mock.patch.object(us.iu, 'has_changes', side_effect=lambda p: bool(p['download'] or p['delete'])):
                with self.assertRaises(us.UpdateSourceError):
                    us.prepare_update('v1.10.35', root, root / 'stage',
                                      entry={'version': 'v1.10.35'},
                                      index={'releases': []})

    def test_verify_applied_detects_corruption_and_rolls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app, files, backup = root / 'app', root / 'files', root / 'backup'
            (app).mkdir()
            (files).mkdir()
            (app / 'a.py').write_bytes(b'old')
            (files / 'a.py').write_bytes(b'new')
            plan = {
                'app_root': str(app), 'files_dir': str(files),
                'backup_dir': str(backup), 'replace': ['a.py'], 'delete': [],
                'hashes': {'a.py': hashlib.sha256(b'new').hexdigest()},
            }
            real_verify = h.verify_applied

            def corrupt(plan, log):
                (app / 'a.py').write_bytes(b'broken')
                real_verify(plan, log)

            with mock.patch.object(h, 'verify_applied', side_effect=corrupt):
                self.assertFalse(h.apply(plan, _Log()))
            self.assertEqual((app / 'a.py').read_bytes(), b'old')


class PickupPromptLineTest(unittest.TestCase):
    def _frame(self, lines=True):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        if lines:
            # PICKUP_PROMPT_BOX 内画两条细长白线
            for y in (470, 560):
                frame[y:y + 2, 650:1250] = 255
        return frame

    def test_two_white_lines_detected(self):
        fake = types.SimpleNamespace(frame=self._frame(True))
        self.assertTrue(bt.BaseWWTask.pickup_prompt_white_lines_present(fake))

    def test_one_line_or_noise_not_detected(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        frame[470:472, 650:1250] = 255
        fake = types.SimpleNamespace(frame=frame)
        self.assertFalse(bt.BaseWWTask.pickup_prompt_white_lines_present(fake))
        self.assertFalse(bt.BaseWWTask.pickup_prompt_white_lines_present(
            types.SimpleNamespace(frame=np.zeros_like(frame))))

    def test_try_pickup_runs_ocr_twice_then_resumes(self):
        calls = []

        class Fake:
            def sleep(self, *a):
                pass

            def wait_screen_stable(self, *a, **k):
                pass

            def next_frame(self):
                pass

            def precise_pickup_ocr(self):
                calls.append(1)
                return False

        fake = Fake()
        fake._pickup_line_skip_until = 0
        fake.log_debug = lambda *a, **k: None
        self.assertFalse(bt.BaseWWTask.try_pickup_after_white_lines(fake))
        self.assertEqual(len(calls), 2)


class CombatEndNoticeTest(unittest.TestCase):
    def test_center_and_left_notice_patterns(self):
        for text in ('挑战成功', '挑战完成', '战斗结束', 'Challenge Complete', '挑战成功'):
            self.assertIsNotNone(bt.COMBAT_END_NOTICE_RE.search(text), text)
        self.assertIsNone(bt.COMBAT_END_NOTICE_RE.search('挑战完成条件 0/1'))

    def test_ocr_checks_both_regions_and_caches(self):
        class Fake:
            def __init__(self):
                self.hits = []
                self.calls = 0

            def box_of_screen(self, *a, **k):
                return a

            def ocr_match_with_invert(self, box=None, match=None, name=''):
                self.calls += 1
                self.hits.append(name)
                return ['left_hit'] if 'left' in name else []

            def log_info(self, *a, **k):
                pass

            def log_debug(self, *a, **k):
                pass

        fake = Fake()
        self.assertTrue(bt.BaseWWTask.combat_end_notice_present(fake, force=True))
        self.assertEqual(len(fake.hits), 2)
        self.assertEqual(fake.hits[0], 'combat_end_center')
        self.assertEqual(fake.hits[1], 'combat_end_left')
        # 缓存期内不再 OCR
        self.assertTrue(bt.BaseWWTask.combat_end_notice_present(fake))
        self.assertEqual(fake.calls, 2)

    def test_notice_hold_times_out(self):
        fake = types.SimpleNamespace(
            combat_notice_hold_seconds=15.0, _combat_notice_hold_since=0,
            _combat_notice_hold_logged=False,
            log_info=lambda *a, **k: None, log_warning=lambda *a, **k: None)
        self.assertTrue(CombatCheck._hold_for_combat_notice(fake))
        self.assertTrue(CombatCheck._hold_for_combat_notice(fake))
        fake._combat_notice_hold_since = time.monotonic() - 20
        self.assertFalse(CombatCheck._hold_for_combat_notice(fake))


class EscRechallengeTest(unittest.TestCase):
    def _fake(self, mode='Boss Challenge', in_realm=True, treat=False):
        fake = types.SimpleNamespace(
            _in_realm=in_realm, treat_as_not_in_realm=treat,
            _portrait_target=None,
            config={'Teleport to Boss': mode},
            _teleport_mode=lambda: mode,
            in_realm=lambda: in_realm)
        return fake

    def test_esc_required_in_dungeon(self):
        self.assertTrue(FarmEchoTask.should_esc_rechallenge_after_pickup(
            self._fake('Boss Challenge', True)))
        self.assertTrue(FarmEchoTask.should_esc_rechallenge_after_pickup(
            self._fake('Weekly Challenge', True)))

    def test_esc_skipped_for_special_nightmare(self):
        self.assertFalse(FarmEchoTask.should_esc_rechallenge_after_pickup(
            self._fake('Special Nightmare', False)))
        self.assertFalse(FarmEchoTask.should_esc_rechallenge_after_pickup(
            self._fake('Boss Challenge', True, treat=True)))


if __name__ == '__main__':
    unittest.main()