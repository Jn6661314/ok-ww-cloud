# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.task import redeem_codes


class TestRedeemCodes(unittest.TestCase):

    def test_codes_active_until_expiry(self):
        expire = redeem_codes.EXPIRE_AT
        self.assertTrue(redeem_codes.codes_active(expire - timedelta(seconds=1)))
        self.assertFalse(redeem_codes.codes_active(expire))
        # 2026-12-14 00:00 UTC+8 is 2026-12-13 16:00 UTC.
        self.assertEqual(expire.astimezone(timezone.utc), datetime(2026, 12, 13, 16, tzinfo=timezone.utc))

    def test_record_per_account(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'record.json'
            self.assertFalse(redeem_codes.is_recorded('100000001', path))
            redeem_codes.save_record('100000001', path)
            self.assertTrue(redeem_codes.is_recorded('100000001', path))
            self.assertFalse(redeem_codes.is_recorded('100000002', path))

    def test_new_code_is_not_recorded(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'record.json'
            path.write_text('{"100000001": ["OLDCODE"]}', encoding='utf-8')
            self.assertFalse(redeem_codes.is_recorded('100000001', path))
            redeem_codes.save_record('100000001', path)
            self.assertTrue(redeem_codes.is_recorded('100000001', path))
            self.assertIn('OLDCODE', redeem_codes.load_records(path)['100000001'])


if __name__ == '__main__':
    unittest.main()
