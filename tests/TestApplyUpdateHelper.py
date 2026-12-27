# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


# -*- coding: utf-8 -*-
"""apply_update_helper 的换文件/回滚逻辑单元测试（纯文件操作，不启动进程）。"""
import tempfile
import unittest
from pathlib import Path

from src import apply_update_helper as h


class LogCapture:
    def __init__(self):
        self.messages = []

    def __call__(self, message):
        self.messages.append(message)


class ApplyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.app = self.root / 'app'
        self.app.mkdir()
        self.files = self.root / 'files'
        self.backup = self.root / 'backup'

    def tearDown(self):
        self.tmp.cleanup()

    def test_replace_and_delete(self):
        (self.app / 'src').mkdir()
        (self.app / 'src' / 'a.py').write_bytes(b'old')
        (self.app / 'gone.py').write_bytes(b'old')
        (self.files / 'src').mkdir(parents=True)
        (self.files / 'src' / 'a.py').write_bytes(b'new')
        plan = {
            'app_root': str(self.app), 'files_dir': str(self.files),
            'backup_dir': str(self.backup),
            'replace': ['src/a.py'], 'delete': ['gone.py'],
        }
        log = LogCapture()
        self.assertTrue(h.apply(plan, log))
        self.assertEqual((self.app / 'src' / 'a.py').read_bytes(), b'new')
        self.assertFalse((self.app / 'gone.py').exists())
        self.assertEqual((self.backup / 'src' / 'a.py').read_bytes(), b'old')
        self.assertEqual((self.backup / 'gone.py').read_bytes(), b'old')

    def test_rollback_on_missing_staged_file(self):
        (self.app / 'a.py').write_bytes(b'old')
        (self.app / 'b.py').write_bytes(b'keep')
        # 暂存区只有 a 的新文件，没有 b → 处理到 b 时失败，应整体回滚
        (self.files).mkdir(parents=True, exist_ok=True)
        (self.files / 'a.py').write_bytes(b'new-a')
        plan = {
            'app_root': str(self.app), 'files_dir': str(self.files),
            'backup_dir': str(self.backup),
            'replace': ['a.py', 'b.py'], 'delete': [],
        }
        log = LogCapture()
        self.assertFalse(h.apply(plan, log))
        # 回滚后 a 恢复旧内容、b 还在
        self.assertEqual((self.app / 'a.py').read_bytes(), b'old')
        self.assertEqual((self.app / 'b.py').read_bytes(), b'keep')
        self.assertTrue(any('rolling back' in m for m in log.messages))

    def test_corrupt_staged_file_aborts_before_touching_install(self):
        """暂存文件下载后被改动（杀毒/同步盘）：整批不动，程序还是原样。"""
        import hashlib
        (self.app / 'a.py').write_bytes(b'old-a')
        (self.app / 'b.py').write_bytes(b'old-b')
        (self.files).mkdir(parents=True, exist_ok=True)
        (self.files / 'a.py').write_bytes(b'new-a')
        (self.files / 'b.py').write_bytes(b'broken')   # 与 plan 里的哈希不符
        plan = {
            'app_root': str(self.app), 'files_dir': str(self.files),
            'backup_dir': str(self.backup),
            'replace': ['a.py', 'b.py'], 'delete': [],
            'hashes': {'a.py': hashlib.sha256(b'new-a').hexdigest(),
                       'b.py': hashlib.sha256(b'new-b').hexdigest()},
        }
        log = LogCapture()
        self.assertFalse(h.apply(plan, log))
        self.assertEqual((self.app / 'a.py').read_bytes(), b'old-a')  # 一个都没换
        self.assertEqual((self.app / 'b.py').read_bytes(), b'old-b')
        self.assertTrue(any('staged file corrupt' in m for m in log.messages))

    def test_plan_without_hashes_still_applies(self):
        """老 plan（没有 hashes 字段）要继续能换，别把兼容性改坏。"""
        (self.app / 'a.py').write_bytes(b'old')
        (self.files).mkdir(parents=True, exist_ok=True)
        (self.files / 'a.py').write_bytes(b'new')
        plan = {
            'app_root': str(self.app), 'files_dir': str(self.files),
            'backup_dir': str(self.backup),
            'replace': ['a.py'], 'delete': [],
        }
        self.assertTrue(h.apply(plan, LogCapture()))
        self.assertEqual((self.app / 'a.py').read_bytes(), b'new')

    def test_remove_empty_dirs(self):
        folder = self.app / 'old' / 'nested'
        folder.mkdir(parents=True)
        (folder / 'x.txt').write_bytes(b'x')
        (folder / 'x.txt').unlink()  # remove_empty_dirs 只清目录，文件已被助手挪走
        h.remove_empty_dirs(self.app, ['old/nested/x.txt'])
        self.assertFalse((self.app / 'old' / 'nested').exists())
        self.assertFalse((self.app / 'old').exists())


if __name__ == '__main__':
    unittest.main()
