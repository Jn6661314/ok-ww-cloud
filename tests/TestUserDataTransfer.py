"""用户配置一键导出/导入的回归测试。"""
import hashlib
import tempfile
import unittest
from pathlib import Path

from src import user_data_transfer as udt


def fingerprint(root: Path, rel: str) -> dict:
    """对某个相对目录下所有文件做 sha256 映射。"""
    base = root / rel
    if not base.is_dir():
        return {}
    result = {}
    for path in sorted(base.rglob('*')):
        if path.is_file():
            result[path.relative_to(base).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


class UserDataTransferTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.working = self.root / 'working'
        self.working.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def _seed(self):
        """造一些典型用户数据。"""
        (self.working / 'configs').mkdir()
        (self.working / 'configs' / 'MultiAccountConfig.json').write_text(
            '{"accounts": [{"account_key": "135"}]}', encoding='utf-8')
        (self.working / 'configs' / 'cloud_browser.json').write_text(
            '{"active_account": "135"}', encoding='utf-8')
        (self.working / 'cache' / 'playwright').mkdir(parents=True)
        (self.working / 'cache' / 'playwright' / '.okww_account').write_text(
            '{"account": "135"}', encoding='utf-8')
        (self.working / 'cache' / 'playwright' / 'storage_state.json').write_text(
            '{"cookies": [{"name": "test"}]}', encoding='utf-8')
        (self.working / 'data' / 'cloud_profiles').mkdir(parents=True)
        (self.working / 'data' / 'cloud_profiles' / '135' / 'storage_state.json').parent.mkdir(parents=True, exist_ok=True)
        (self.working / 'data' / 'cloud_profiles' / '135' / 'storage_state.json').write_text(
            '{"cookies": []}', encoding='utf-8')
        # 一个不该被导出的文件
        (self.working / 'logs').mkdir()
        (self.working / 'logs' / 'ok-script.log').write_text('log', encoding='utf-8')

    def test_export_import_round_trip(self):
        self._seed()
        before = {rel: fingerprint(self.working, rel) for rel in udt.COPY_DIRS}
        archive = self.root / 'export.zip'

        result = udt.export_config(self.working, archive)
        self.assertGreater(result['files'], 0)
        self.assertTrue(archive.is_file())
        self.assertIn('configs', result['dirs'])
        self.assertIn('cache/playwright', result['dirs'])

        info = udt.inspect_archive(archive)
        self.assertEqual(info['version'], 1)
        self.assertGreater(info['files'], 0)

        # 清空用户数据，模拟换到新包
        for rel in udt.COPY_DIRS:
            target = self.working / rel
            if target.is_dir():
                import shutil
                shutil.rmtree(target)

        imported = udt.import_config(self.working, archive)
        self.assertGreater(imported['files'], 0)
        after = {rel: fingerprint(self.working, rel) for rel in udt.COPY_DIRS}
        self.assertEqual(before, after, '导出再导入后所有用户数据应完全一致')

    def test_import_backs_up_existing_data(self):
        self._seed()
        archive = self.root / 'export.zip'
        udt.export_config(self.working, archive)

        # 改掉当前配置，导入后应能从备份找回
        (self.working / 'configs' / 'cloud_browser.json').write_text(
            '{"active_account": "CHANGED"}', encoding='utf-8')
        result = udt.import_config(self.working, archive)
        backup = Path(result['backup'])
        self.assertTrue(backup.is_dir(), '导入前应生成备份')
        self.assertIn('configs', [p.relative_to(backup).as_posix() for p in backup.rglob('*') if p.is_file()][0])
        self.assertEqual(
            (self.working / 'configs' / 'cloud_browser.json').read_text(encoding='utf-8'),
            '{"active_account": "135"}',
        )

    def test_logs_not_exported(self):
        self._seed()
        archive = self.root / 'export.zip'
        udt.export_config(self.working, archive)
        import zipfile
        with zipfile.ZipFile(archive) as zf:
            names = zf.namelist()
        self.assertFalse(any('logs' in n for n in names), '日志不该被导出')

    def test_inspect_rejects_non_export_zip(self):
        archive = self.root / 'random.zip'
        import zipfile
        with zipfile.ZipFile(archive, 'w') as zf:
            zf.writestr('foo.txt', 'bar')
        with self.assertRaises(ValueError):
            udt.inspect_archive(archive)

    def test_import_ignores_path_traversal(self):
        """恶意 zip 里的 .. 路径不得写到 working 外面。"""
        archive = self.root / 'evil.zip'
        import zipfile
        with zipfile.ZipFile(archive, 'w') as zf:
            import json
            zf.writestr(udt.MANIFEST_NAME, json.dumps({'version': 1, 'dirs': ['configs']}))
            zf.writestr('../escaped.txt', 'should not escape')
        udt.import_config(self.working, archive)
        self.assertFalse((self.root / 'escaped.txt').exists(), '不得写到 working 外面')

    def test_default_export_path_on_desktop(self):
        path = udt.default_export_path(self.working)
        self.assertEqual(path.parent, Path.home() / 'Desktop')
        self.assertTrue(path.name.startswith('okww-config-'))
        self.assertTrue(path.name.endswith('.zip'))

    def test_ui_resolves_working_dir(self):
        """回归：UI 的 _working_dir 必须指到 working 根，不能是 src/gui。

        曾经返回 src/gui，导致导出 zip 里只有空 manifest（files=0）。
        """
        from src.gui.UserDataTab import resolve_working_dir
        tab_file = self.working / 'src' / 'gui' / 'UserDataTab.py'
        tab_file.parent.mkdir(parents=True)
        tab_file.write_text('', encoding='utf-8')
        self.assertEqual(resolve_working_dir(tab_file), self.working)

    def test_export_from_wrong_dir_is_empty_regression(self):
        """回归佐证：旧代码把 src/gui 当 working，导出必然是空包。"""
        self._seed()
        wrong_root = self.working / 'src' / 'gui'
        wrong_root.mkdir(parents=True, exist_ok=True)
        result = udt.export_config(wrong_root, self.root / 'wrong.zip')
        self.assertEqual(result['files'], 0, '从 src/gui 导出应该拿到 0 个文件')
        self.assertEqual(result['dirs'], [])

    def test_import_survives_locked_browser_files(self):
        """回归：浏览器锁定的 Cookies/Sessions 不能让整个导入中断。

        旧代码备份阶段用 copytree，遇到被占用文件（WinError 32）整体抛错，
        configs 等一个文件都没导进去。新代码逐文件处理、跳过并记录。
        """
        from unittest.mock import patch
        self._seed()
        archive = self.root / 'export.zip'
        udt.export_config(self.working, archive)

        # 改掉配置，导入后应恢复；同时让 playwright 下的文件"被占用"
        (self.working / 'configs' / 'cloud_browser.json').write_text(
            '{"active_account": "CHANGED"}', encoding='utf-8')

        real_copy2 = udt.shutil.copy2

        def flaky_copy2(src, dst, *a, **kw):
            if 'playwright' in str(src).replace('\\', '/'):
                err = OSError('locked')
                err.strerror = '另一个程序正在使用此文件'
                raise err
            return real_copy2(src, dst, *a, **kw)

        with patch.object(udt.shutil, 'copy2', side_effect=flaky_copy2):
            result = udt.import_config(self.working, archive)

        # 关键：导入没有中断，configs 恢复了
        self.assertEqual(
            (self.working / 'configs' / 'cloud_browser.json').read_text(encoding='utf-8'),
            '{"active_account": "135"}',
        )
        self.assertGreater(result['files'], 0)
        self.assertTrue(result['skipped'], '被占用文件应记录到 skipped')
        self.assertTrue(any('playwright' in s for s in result['skipped']))


class ToastSignatureTest(unittest.TestCase):
    """UI 报错提示不能因为 show_toast 参数名错误而二次抛错。"""

    def test_toast_uses_tone_not_error(self):
        import ast
        root = Path(__file__).resolve().parents[1]
        src = (root / 'src/gui/UserDataTab.py').read_text(encoding='utf-8')
        # 静态确认：_toast 里没有 error= 传给 show_toast
        self.assertNotIn('show_toast(self.window(), message, title=title, error=error)', src)
        self.assertIn("tone='danger' if error else 'neutral'", src)


if __name__ == '__main__':
    unittest.main()
