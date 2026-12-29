"""工坊离线种子路径解析器回归测试。

随包种子默认在运行目录 ``configs/workshop_cache``；绿色包历史上曾把它从运行目录
剥除、只在同包只读源码副本 ``repo/configs/workshop_cache`` 保留。这里覆盖：
运行目录优先、缺失时回退 repo 只读副本、两者都缺时返回运行目录预期路径。
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class SeedCachePathTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.working = root / "working"
        self.repo = root / "repo"
        (self.working / "configs" / "workshop_cache" / "codes").mkdir(parents=True)
        (self.repo / "configs" / "workshop_cache" / "codes").mkdir(parents=True)

        self._saved_modules = {}
        config_mod = MagicMock()
        config_mod.Config.config_folder = str(self.working / "configs")
        upd = MagicMock()
        upd.app_root = lambda: self.working
        stubs = {
            "ok": MagicMock(),
            "ok.util": MagicMock(),
            "ok.util.config": config_mod,
            "src.update_sources": upd,
        }
        for name, module in stubs.items():
            self._saved_modules[name] = sys.modules.get(name)
            sys.modules[name] = module

        import src.workshop_seed as ws
        self.ws = ws

    def tearDown(self):
        self.tmp.cleanup()
        for name, original in self._saved_modules.items():
            if original is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = original

    def test_roots_list_working_then_repo(self):
        roots = self.ws.seed_cache_roots()
        self.assertEqual(str(roots[0]), str(self.working / "configs" / "workshop_cache"))
        self.assertEqual(str(roots[1]), str(self.repo / "configs" / "workshop_cache"))

    def test_missing_returns_working_expected_path(self):
        path = self.ws.seed_cache_path("codes", "missing.zip")
        self.assertEqual(
            path, self.working / "configs" / "workshop_cache" / "codes" / "missing.zip")

    def test_prefers_working_copy(self):
        target = self.working / "configs" / "workshop_cache" / "codes" / "a.zip"
        target.write_bytes(b"working")
        self.assertEqual(self.ws.seed_cache_path("codes", "a.zip"), target)

    def test_falls_back_to_repo_copy(self):
        target = self.repo / "configs" / "workshop_cache" / "codes" / "b.zip"
        target.write_bytes(b"repo")
        self.assertEqual(self.ws.seed_cache_path("codes", "b.zip"), target)

    def test_bundled_top_level_is_second_candidate(self):
        (self.working / "workshop_cache" / "codes").mkdir(parents=True)
        roots = self.ws.seed_cache_roots()
        self.assertEqual(str(roots[0]), str(self.working / "configs" / "workshop_cache"))
        self.assertEqual(str(roots[1]), str(self.working / "workshop_cache"))
        self.assertEqual(str(roots[2]), str(self.repo / "configs" / "workshop_cache"))

    def test_falls_back_to_bundled_top_level_when_configs_missing(self):
        target = self.working / "workshop_cache" / "codes" / "c.zip"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"bundled")
        self.assertEqual(self.ws.seed_cache_path("codes", "c.zip"), target)


if __name__ == "__main__":
    unittest.main()
