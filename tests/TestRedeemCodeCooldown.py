# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


"""Tests for the redemption-code server cooldown fix.

Covers the pure helpers and the redeem_all() pacing without needing a game window.
"""
import unittest
from unittest.mock import MagicMock

from src.task import redeem_codes
from src.task.RedeemCodeTask import RedeemCodeTask


class TestRedeemCooldownHelper(unittest.TestCase):

    def test_default_cooldown_is_positive(self):
        self.assertGreater(redeem_codes.REDEEM_COOLDOWN_SECONDS, 0)

    def test_wait_before_code_logic(self):
        self.assertFalse(redeem_codes.wait_before_code(0))  # first code: no wait
        self.assertTrue(redeem_codes.wait_before_code(1))
        self.assertTrue(redeem_codes.wait_before_code(2))

    def test_codes_active_boundary(self):
        from datetime import timedelta
        expire = redeem_codes.EXPIRE_AT
        self.assertTrue(redeem_codes.codes_active(expire - timedelta(seconds=1)))
        self.assertFalse(redeem_codes.codes_active(expire))


class TestRedeemAllPacing(unittest.TestCase):

    def _task(self):
        task = RedeemCodeTask.__new__(RedeemCodeTask)
        task.redeem_cooldown = 3.0
        task.sleep = MagicMock()
        task.redeem = MagicMock(side_effect=lambda code: f'ok:{code}')
        task.open_redeem_row = MagicMock()
        task.log_info = MagicMock()
        task.info_set = MagicMock()
        task.ensure_main = MagicMock()
        task.claim_mail = MagicMock()
        task.tr = lambda s: s
        return task

    def test_sleeps_between_codes_not_before_first(self):
        task = self._task()
        # codes_active() is time-based; patch it in the module the task imported from
        import src.task.RedeemCodeTask as mod
        orig = mod.codes_active
        mod.codes_active = lambda *a, **k: True
        try:
            results = task.redeem_all(claim_mail=False)
        finally:
            mod.codes_active = orig
        self.assertEqual(len(task.sleep.call_args_list), len(redeem_codes.CODES) - 1)
        for call in task.sleep.call_args_list:
            self.assertAlmostEqual(call.args[0], 3.0)
        self.assertEqual(task.redeem.call_count, len(redeem_codes.CODES))
        self.assertEqual(results['NEWFEDERATION'], 'ok:NEWFEDERATION')

    def test_cooldown_uses_overridable_attribute(self):
        task = self._task()
        task.redeem_cooldown = 7.5
        import src.task.RedeemCodeTask as mod
        orig = mod.codes_active
        mod.codes_active = lambda *a, **k: True
        try:
            task.redeem_all(claim_mail=False)
        finally:
            mod.codes_active = orig
        self.assertTrue(all(abs(c.args[0] - 7.5) < 1e-9 for c in task.sleep.call_args_list))

    def test_expired_codes_do_nothing(self):
        task = self._task()
        import src.task.RedeemCodeTask as mod
        orig = mod.codes_active
        mod.codes_active = lambda *a, **k: False
        try:
            results = task.redeem_all(claim_mail=False)
        finally:
            mod.codes_active = orig
        self.assertEqual(results, {})
        task.open_redeem_row.assert_not_called()
        task.redeem.assert_not_called()


if __name__ == '__main__':
    unittest.main()
