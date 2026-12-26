# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


# -*- coding: utf-8 -*-
"""src.incremental_update 单元测试：清单生成、差异计划、用户数据保护、路径安全。"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from src import incremental_update as iu


def write(root, rel, data):
    path = Path(root) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode('utf-8'))
    return path


class DirManifestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_build_manifest_from_dir(self):
        write(self.root, 'config.py', 'a=1')
        write(self.root, 'src/main.py', 'print(1)')
        manifest = iu.build_manifest_from_dir(self.root, 'v1.9.6', commit='a' * 40)
        self.assertEqual(manifest['format'], 1)
        self.assertEqual(manifest['version'], 'v1.9.6')
        self.assertEqual(manifest['commit'], 'a' * 40)
        self.assertIn('config.py', manifest['files'])
        self.assertIn('src/main.py', manifest['files'])
        self.assertEqual(manifest['files']['config.py']['size'], 3)
        self.assertEqual(len(manifest['files']['config.py']['sha256']), 64)

    def test_excludes_user_data_and_cache(self):
        for rel in ('configs/accounts.json', 'data/db.json', 'cache/x', 'logs/run.log',
                    'screenshots/a.png', '__pycache__/x.pyc', 'src/__pycache__/y.pyc',
                    'python/python.exe', 'repo/x', 'src/a.pyc', 'src/a.pre-cloud'):
            write(self.root, rel, 'x')
        write(self.root, 'src/keep.py', 'ok')
        manifest = iu.build_manifest_from_dir(self.root, 'v1')
        self.assertEqual(set(manifest['files']), {'src/keep.py'})

    def test_check_manifest_ok_and_bad(self):
        m = iu.build_manifest_from_dir(self.root, 'v1')
        iu.check_manifest(m, expected_version='v1')
        with self.assertRaises(iu.ManifestError):
            iu.check_manifest(m, expected_version='v2')
        m['format'] = 99
        with self.assertRaises(iu.ManifestError):
            iu.check_manifest(m)
        m['format'] = 1
        m['files']['bad/../x'] = {'sha256': '0' * 64, 'size': 1}
        with self.assertRaises(iu.ManifestError):
            iu.check_manifest(m)


class PathSafetyTest(unittest.TestCase):
    def test_reject_unsafe_paths(self):
        for rel in ('../x', '/abs', 'C:/x', 'a\\b', 'python/x', 'repo/x',
                    '.git/x', 'src/__pycache__/y.pyc', 'a.pyc', 'x.pre-cloud', 'a.old-1'):
            with self.subTest(rel=rel):
                with self.assertRaises(iu.ManifestError):
                    iu.check_path(rel)

    def test_accept_safe_paths(self):
        # 用户数据路径允许出现在清单里（校验层面），由 plan_update 负责不碰本地数据。
        for rel in ('config.py', 'src/main.py', 'ok/util/config.py', 'bin/tool.exe',
                    'configs/accounts.json', 'data/x'):
            with self.subTest(rel=rel):
                self.assertEqual(iu.check_path(rel), rel)

    def test_is_user_data(self):
        for rel in ('configs/a.json', 'data/x', 'cache/x', 'logs/x', 'screenshots/x', 'config.py'):
            self.assertTrue(iu._is_user_data(rel), rel)
        for rel in ('src/a.py', 'ok/b.py', 'bin/c.exe'):
            self.assertFalse(iu._is_user_data(rel), rel)


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _manifest(self, files, version='v2', commit='b' * 40):
        return {'format': 1, 'version': version, 'commit': commit, 'files': files}

    def test_download_when_missing_or_changed(self):
        write(self.root, 'src/same.py', 'same')
        write(self.root, 'src/changed.py', 'old')
        target = self._manifest({
            'src/same.py': {'sha256': iu.sha256_bytes(b'same'), 'size': 4},
            'src/changed.py': {'sha256': iu.sha256_bytes(b'new'), 'size': 3},
            'src/new.py': {'sha256': iu.sha256_bytes(b'newfile'), 'size': 7},
        })
        plan = iu.plan_update(target, self.root)
        self.assertEqual(plan['download'], ['src/changed.py', 'src/new.py'])
        self.assertEqual(plan['delete'], [])

    def test_crlf_install_is_not_treated_as_changed(self):
        """Windows 包解出来是 CRLF，清单按 LF 算：内容没改就不该重下。"""
        path = self.root / 'src' / 'crlf.py'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'line1\r\nline2\r\n')
        target = self._manifest({
            'src/crlf.py': {'sha256': iu.sha256_bytes(b'line1\nline2\n'), 'size': 12},
            'src/real.py': {'sha256': iu.sha256_bytes(b'real\n'), 'size': 5},
        })
        plan = iu.plan_update(target, self.root)
        self.assertEqual(plan['download'], ['src/real.py'])

    def test_crlf_normalisation_streams_across_chunks(self):
        """跨 1MiB 边界的 \\r\\n 也要正确归一化，二进制其它字节保持不变。"""
        path = self.root / 'big.txt'
        body = b'a' * ((1 << 20) - 1) + b'\r\n' + b'b\r\nc'
        path.write_bytes(body)
        self.assertEqual(iu.sha256_file_lf(path),
                         iu.sha256_bytes(body.replace(b'\r\n', b'\n')))

    def test_delete_only_untouched_old_files(self):
        write(self.root, 'src/gone.py', 'old')       # 与旧清单一致 → 删
        write(self.root, 'src/user_edited.py', 'my edit')  # 用户改过 → 留
        old = self._manifest({
            'src/gone.py': {'sha256': iu.sha256_bytes(b'old'), 'size': 3},
            'src/user_edited.py': {'sha256': iu.sha256_bytes(b'orig'), 'size': 4},
        }, version='v1')
        target = self._manifest({})
        plan = iu.plan_update(target, self.root, old=old)
        self.assertEqual(plan['delete'], ['src/gone.py'])
        self.assertNotIn('src/user_edited.py', plan['delete'])

    def test_user_data_never_downloaded_or_deleted(self):
        # 目标清单含用户数据路径（理论上不该有）也应跳过下载
        target = self._manifest({
            'configs/accounts.json': {'sha256': iu.sha256_bytes(b'x'), 'size': 1},
            'config.py': {'sha256': iu.sha256_bytes(b'x'), 'size': 1},
            'src/ok.py': {'sha256': iu.sha256_bytes(b'ok'), 'size': 2},
        })
        plan = iu.plan_update(target, self.root)
        self.assertNotIn('configs/accounts.json', plan['download'])
        self.assertNotIn('config.py', plan['download'])
        self.assertIn('src/ok.py', plan['download'])

        # 旧清单里的用户数据不会被删
        write(self.root, 'configs/accounts.json', 'accounts')
        old = self._manifest({
            'configs/accounts.json': {'sha256': iu.sha256_bytes(b'accounts'), 'size': 8},
        })
        plan = iu.plan_update(self._manifest({}), self.root, old=old)
        self.assertNotIn('configs/accounts.json', plan['delete'])

    def test_runtime_change_forces_full_package(self):
        write(self.root, 'requirements.txt', 'old\n')
        target = self._manifest({
            'requirements.txt': {'sha256': iu.sha256_bytes(b'new\n'), 'size': 4},
        })
        with self.assertRaises(iu.ManifestError) as ctx:
            iu.plan_update(target, self.root)
        self.assertIn('requirements.txt', str(ctx.exception))
        self.assertIn('完整', str(ctx.exception))

    def test_no_changes(self):
        write(self.root, 'src/a.py', 'a')
        target = self._manifest({'src/a.py': {'sha256': iu.sha256_bytes(b'a'), 'size': 1}})
        plan = iu.plan_update(target, self.root)
        self.assertFalse(iu.has_changes(plan))


class HelpersTest(unittest.TestCase):
    def test_merge_base_manifest(self):
        base = iu.build_manifest_from_dir  # placeholder reference check
        m1 = iu.merge_base_manifest(
            {'files': {'a': {'sha256': '0' * 64, 'size': 1}, 'b': {'sha256': '0' * 64, 'size': 1}}},
            {'files': {'b': {'sha256': '1' * 64, 'size': 2}}},
            version='v3', commit='c' * 40)
        self.assertEqual(m1['version'], 'v3')
        self.assertEqual(m1['files']['b']['sha256'], '1' * 64)
        self.assertIn('a', m1['files'])

    def test_sha256_file_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(iu.sha256_file(Path(tmp) / 'nope'))


if __name__ == '__main__':
    unittest.main()
