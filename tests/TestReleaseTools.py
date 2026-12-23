# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


# -*- coding: utf-8 -*-
"""发版工具链单元测试：release_manifest 的清单生成/过滤、sync_update_index 的索引构建。"""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from src import incremental_update as iu


class ReleaseManifestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / 'repo'
        self.repo.mkdir()
        subprocess.run(['git', 'init', '-q', '-b', 'main', str(self.repo)], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'config', 'user.email', 't@t.invalid'], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'config', 'user.name', 't'], check=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _commit(self, files):
        for rel, data in files.items():
            p = self.repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(data, encoding='utf-8')
        subprocess.run(['git', '-C', str(self.repo), 'add', '-A'], check=True)
        subprocess.run(['git', '-C', str(self.repo), 'commit', '-qm', 'v1.9.6'], check=True)
        return subprocess.run(['git', '-C', str(self.repo), 'rev-parse', 'HEAD'],
                              capture_output=True, text=True, check=True).stdout.strip()

    def test_version_key(self):
        self.assertEqual(iu.version_key('v1.9.5'), (1, 9, 5))
        self.assertEqual(iu.version_key('v1.9.10'), (1, 9, 10))
        self.assertGreater(iu.version_key('v1.9.10'), iu.version_key('v1.9.3'))
        self.assertEqual(iu.version_key('garbage'), ())

    def test_build_manifest_filters_dev_files(self):
        commit = self._commit({
            'src/main.py': 'print(1)',
            'config.py': 'version="v3.8.24"',
            'tests/TestX.py': 'test',
            'tools/tool.py': 'tool',
            'docs/readme.md': 'doc',
            'configs/account.json': 'secret',
            'logs/run.log': 'log',
            'requirements.txt': 'x',
        })
        # 直接调 release_manifest 的过滤函数（避免依赖 ROOT）
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            'rm', Path(__file__).resolve().parent.parent / 'tools' / 'release_manifest.py')
        rm = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rm)
        self.assertTrue(rm._keep('src/main.py'))
        self.assertTrue(rm._keep('config.py'))
        self.assertTrue(rm._keep('requirements.txt'))
        self.assertFalse(rm._keep('tests/TestX.py'))
        self.assertFalse(rm._keep('tools/tool.py'))
        self.assertFalse(rm._keep('docs/readme.md'))
        self.assertFalse(rm._keep('configs/account.json'))
        self.assertFalse(rm._keep('logs/run.log'))
        self.assertFalse(rm._keep('restore.py'))
        self.assertFalse(rm._keep('README.md'))
        self.assertFalse(rm._keep('.gitignore'))


class BuildIndexTest(unittest.TestCase):
    def test_build_index(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            'sync', Path(__file__).resolve().parent.parent / 'tools' / 'sync_update_index.py')
        sync = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sync)

        releases = [
            {'tag_name': 'v1.9.5', 'draft': False, 'prerelease': False,
             'published_at': '2026-12-01', 'body': 'notes',
             'assets': [{'name': 'update-manifest.json', 'browser_download_url': 'https://x/v195'}]},
            {'tag_name': 'v1.9.4', 'draft': False, 'prerelease': False,
             'published_at': '2026-11-01', 'body': '', 'assets': []},
            {'tag_name': 'v1.9.6', 'draft': True, 'assets': []},  # 草稿应跳过
        ]
        index = sync.build_index(releases, {'v1.9.5'}, 'a' * 40)
        self.assertEqual(index['format'], 1)
        self.assertEqual(len(index['releases']), 1)  # 只有 v1.9.5 有清单且非草稿
        item = index['releases'][0]
        self.assertEqual(item['version'], 'v1.9.5')
        self.assertEqual(item['manifest'], 'manifests/v1.9.5.json')
        self.assertEqual(item['manifest_ref'], 'a' * 40)
        self.assertEqual(item['manifest_url'], 'https://x/v195')

    def test_build_index_bad_ref(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            'sync', Path(__file__).resolve().parent.parent / 'tools' / 'sync_update_index.py')
        sync = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sync)
        with self.assertRaises(ValueError):
            sync.build_index([], set(), 'not-a-commit')


if __name__ == '__main__':
    unittest.main()
