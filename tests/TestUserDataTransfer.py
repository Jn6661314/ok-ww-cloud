"""用户配置一键导出/导入的回归测试。"""
import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
WORK = os.environ.get('OKWW_WORK', r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
os.chdir(WORK)
sys.path.insert(0, str(WORK))
sys.path.insert(0, str(ROOT))

_spec = importlib.util.spec_from_file_location('_user_data_transfer_test', ROOT / 'src' / 'user_data_transfer.py')
udt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(udt)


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

        # 登录态默认不导入，这里显式确认才能完整往返
        imported = udt.import_config(self.working, archive, include_login=True)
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
        # 新设计：校验阶段发现非法路径直接抛错，且不写任何文件
        with self.assertRaises(ValueError):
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
            result = udt.import_config(self.working, archive, include_login=True)

        # 关键：导入没有中断，configs 恢复了
        self.assertEqual(
            (self.working / 'configs' / 'cloud_browser.json').read_text(encoding='utf-8'),
            '{"active_account": "135"}',
        )
        self.assertGreater(result['files'], 0)
        self.assertTrue(result['skipped'], '被占用文件应记录到 skipped')
        self.assertTrue(any('playwright' in s for s in result['skipped']))


class MultiLocationAndLegacyTest(unittest.TestCase):
    """多位置识别 + 老备份兼容（2026-12-19）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.working = self.root / 'app' / 'working'
        self.working.mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def test_export_includes_app_root_legacy_layout(self):
        """导出要同时扫 app 根：cache_playwright(下划线) + 根目录 JSON。"""
        app = self.working.parent
        # working 内正常数据
        (self.working / 'configs').mkdir()
        (self.working / 'configs' / 'Basic Options.json').write_text('{"a": 1}', encoding='utf-8')
        # app 根老布局
        (app / 'cache_playwright').mkdir()
        (app / 'cache_playwright' / '.okww_account').write_text('{"account": "135"}', encoding='utf-8')
        (app / 'MultiAccountConfig.json').write_text('{"accounts": ["135"]}', encoding='utf-8')

        archive = self.root / 'out.zip'
        result = udt.export_config(self.working, archive)

        with zipfile.ZipFile(archive) as zf:
            names = set(zf.namelist())
        # cache_playwright -> cache/playwright；根目录 JSON -> configs/
        self.assertIn('cache/playwright/.okww_account', names)
        self.assertIn('configs/MultiAccountConfig.json', names)
        self.assertIn('configs/Basic Options.json', names)
        self.assertGreater(result['files'], 0)

    def test_export_skips_locked_files_without_abort(self):
        """导出遇到被浏览器锁定的文件要跳过，不中断（WinError 13/32）。"""
        (self.working / 'configs').mkdir()
        (self.working / 'configs' / 'ok.json').write_text('{}', encoding='utf-8')
        (self.working / 'cache' / 'playwright').mkdir(parents=True)
        (self.working / 'cache' / 'playwright' / 'BrowserMetrics.pma').write_bytes(b'locked')

        real_open = Path.open

        def flaky_open(self_path, *a, **kw):
            if 'BrowserMetrics' in str(self_path):
                err = PermissionError(13, 'Permission denied')
                raise err
            return real_open(self_path, *a, **kw)

        archive = self.root / 'out.zip'
        with patch.object(Path, 'open', flaky_open):
            result = udt.export_config(self.working, archive)

        self.assertTrue(archive.is_file(), '被占用文件不应让整个导出失败')
        self.assertGreater(result['files'], 0)
        self.assertTrue(result['skipped'])
        self.assertTrue(any('BrowserMetrics' in s for s in result['skipped']))

    def test_import_legacy_cache_playwright_and_root_json(self):
        """导入老备份：cache_playwright/ 和根目录 JSON 要映射到规范位置。"""
        archive = self.root / 'legacy.zip'
        with zipfile.ZipFile(archive, 'w') as zf:
            zf.writestr('userdata-manifest.json', json.dumps({
                'version': 1, 'dirs': ['configs', 'cache/playwright'],
                'files': 2, 'bytes': 20,
            }))
            zf.writestr('cache_playwright/.okww_account', '{"account": "135"}')
            zf.writestr('MultiAccountConfig.json', '{"accounts": ["135"]}')

        result = udt.import_config(self.working, archive, include_login=True)
        self.assertTrue((self.working / 'cache/playwright/.okww_account').is_file(),
                        'cache_playwright 应映射到 cache/playwright')
        self.assertTrue((self.working / 'configs/MultiAccountConfig.json').is_file(),
                        '根目录 JSON 应映射到 configs/')
        self.assertGreater(result['files'], 0)

    def test_import_no_manifest_legacy_zip(self):
        """极老备份没有 manifest 时，按成员推断目录，仍能导入。"""
        archive = self.root / 'nomanifest.zip'
        with zipfile.ZipFile(archive, 'w') as zf:
            zf.writestr('configs/MultiAccountConfig.json', '{"accounts": []}')
            zf.writestr('cloud_profiles/135/.okww_account', '{}')

        info = udt.inspect_archive(archive)
        self.assertTrue(info.get('legacy'))
        result = udt.import_config(self.working, archive, include_login=True)
        self.assertTrue((self.working / 'configs/MultiAccountConfig.json').is_file())
        self.assertTrue((self.working / 'cloud_profiles/135/.okww_account').is_file())


class ImportSafetyTest(unittest.TestCase):
    """导入安全性：原子校验 + 备份失败保持原文件 + 登录态调用方确认。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.working = self.root / 'working'
        self.working.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def _make_archive(self, name, entries, manifest=True):
        archive = self.root / name
        with zipfile.ZipFile(archive, 'w') as zf:
            if manifest:
                zf.writestr(udt.MANIFEST_NAME, json.dumps({
                    'version': 1, 'dirs': ['configs'], 'files': len(entries), 'bytes': 0}))
            for path, content in entries:
                zf.writestr(path, content)
        return archive

    def test_invalid_member_aborts_all_writes(self):
        """后面的成员校验失败时，前面的配置也不能被改写（先全量校验）。"""
        # 现有配置
        cfg = self.working / 'configs'
        cfg.mkdir()
        original = cfg / 'MultiAccountConfig.json'
        original.write_text('{"accounts": ["ORIGINAL"]}', encoding='utf-8')
        # 包里第一个合法、第二个非法（.. 穿越）
        archive = self._make_archive('bad.zip', [
            ('configs/MultiAccountConfig.json', '{"accounts": ["NEW"]}'),
            ('configs/../../escaped.txt', 'evil'),
        ])
        with self.assertRaises(ValueError):
            udt.import_config(self.working, archive)
        self.assertEqual(original.read_text(encoding='utf-8'), '{"accounts": ["ORIGINAL"]}',
                         '校验失败时前面的配置不应被改写')
        self.assertFalse((self.root / 'escaped.txt').exists())

    def test_backup_failure_keeps_original_file(self):
        """备份失败但原文件仍可写时，原文件保持不变（不无备份覆盖）。"""
        cfg = self.working / 'configs'
        cfg.mkdir()
        original = cfg / 'MultiAccountConfig.json'
        original.write_text('{"accounts": ["ORIGINAL"]}', encoding='utf-8')
        archive = self._make_archive('ok.zip', [
            ('configs/MultiAccountConfig.json', '{"accounts": ["NEW"]}'),
        ])

        real_copy2 = udt.shutil.copy2

        def flaky_copy2(src, dst, *a, **kw):
            if 'MultiAccountConfig' in str(src) and '_userdata_backup' in str(dst):
                raise OSError(13, 'Permission denied')
            return real_copy2(src, dst, *a, **kw)

        with patch.object(udt.shutil, 'copy2', side_effect=flaky_copy2):
            result = udt.import_config(self.working, archive)

        self.assertEqual(original.read_text(encoding='utf-8'), '{"accounts": ["ORIGINAL"]}',
                         '备份失败时原文件必须保持不变')
        self.assertTrue(result['skipped'])
        self.assertEqual(result['files'], 0)

    def test_mid_write_failure_leaves_original_bytes(self):
        """恢复写到一半 I/O 失败：临时文件清理掉，原文件字节保持不变。"""
        cfg = self.working / 'configs'
        cfg.mkdir()
        original = cfg / 'MultiAccountConfig.json'
        original.write_bytes(b'ORIGINAL-BYTES')
        archive = self._make_archive('half.zip', [
            ('configs/MultiAccountConfig.json', b'NEW-BYTES'),
        ])

        def half_copy(src, dst):
            # 写到一半抛 OSError，模拟磁盘/占用中断。
            dst.write(b'PARTIAL')
            raise OSError(28, 'No space left on device')

        with patch.object(udt.shutil, 'copyfileobj', side_effect=half_copy):
            result = udt.import_config(self.working, archive)

        self.assertEqual(original.read_bytes(), b'ORIGINAL-BYTES',
                         '中途写失败不得截断原文件')
        self.assertFalse(any(p.name.endswith('.okww-tmp') for p in cfg.rglob('*')),
                         '不得残留 .okww-tmp 临时文件')
        self.assertTrue(result['skipped'])
        self.assertEqual(result['files'], 0)

    def test_existing_tmp_residue_survives_successful_import(self):
        """目录里已有的同名 .okww-tmp 残留，成功导入后仍保持原样（不被截断/移走/删除）。"""
        cfg = self.working / 'configs'
        cfg.mkdir()
        original = cfg / 'MultiAccountConfig.json'
        original.write_text('{"accounts": ["ORIGINAL"]}', encoding='utf-8')
        residue = cfg / 'legacy-residue.okww-tmp'
        residue.write_text('RESIDUE-BYTES', encoding='utf-8')
        archive = self._make_archive('ok.zip', [
            ('configs/MultiAccountConfig.json', '{"accounts": ["NEW"]}'),
        ])

        result = udt.import_config(self.working, archive)

        self.assertEqual(result['files'], 1)
        self.assertEqual(original.read_text(encoding='utf-8'), '{"accounts": ["NEW"]}')
        self.assertEqual(residue.read_text(encoding='utf-8'), 'RESIDUE-BYTES',
                         '已有同名临时文件必须保持原样')
        # 本次运行的唯一临时文件应已被 replace 掉, 目录里只剩那份残留
        leftovers = [p.name for p in cfg.rglob('*.okww-tmp')]
        self.assertEqual(leftovers, ['legacy-residue.okww-tmp'])

    def test_existing_tmp_residue_survives_mid_write_failure(self):
        """中途写失败：已有同名临时文件和原文件都保持原样，只清理本次创建的临时文件。"""
        cfg = self.working / 'configs'
        cfg.mkdir()
        original = cfg / 'MultiAccountConfig.json'
        original.write_bytes(b'ORIGINAL-BYTES')
        residue = cfg / 'preexisting.okww-tmp'
        residue.write_bytes(b'RESIDUE-BYTES')
        archive = self._make_archive('half.zip', [
            ('configs/MultiAccountConfig.json', b'NEW-BYTES'),
        ])

        def half_copy(src, dst):
            dst.write(b'PARTIAL')
            raise OSError(28, 'No space left on device')

        with patch.object(udt.shutil, 'copyfileobj', side_effect=half_copy):
            result = udt.import_config(self.working, archive)

        self.assertEqual(original.read_bytes(), b'ORIGINAL-BYTES')
        self.assertEqual(residue.read_bytes(), b'RESIDUE-BYTES',
                         '失败时已有同名临时文件不得被清理')
        leftovers = [p.name for p in cfg.rglob('*.okww-tmp')]
        self.assertEqual(leftovers, ['preexisting.okww-tmp'])
        self.assertEqual(result['files'], 0)
        self.assertTrue(result['skipped'])

    def test_existing_tmp_residue_survives_successful_export(self):
        """导出阶段同目录已有的 .zip.tmp 残留，成功导出后仍保持原样。"""
        (self.working / 'configs').mkdir()
        (self.working / 'configs' / 'ok.json').write_text('{}', encoding='utf-8')
        archive = self.root / 'export.zip'
        residue = self.root / 'export.zip.tmp'
        residue.write_bytes(b'RESIDUE-BYTES')

        result = udt.export_config(self.working, archive)

        self.assertGreater(result['files'], 0)
        self.assertEqual(residue.read_bytes(), b'RESIDUE-BYTES',
                         '已有 .zip.tmp 残留必须保持原样')
        self.assertTrue(archive.is_file())

    def test_login_not_imported_without_caller_confirm(self):
        """登录态默认不导入，即使包里标记 includes_login=True 也不看。"""
        archive = self._make_archive('login.zip', [
            ('configs/MultiAccountConfig.json', '{"accounts": []}'),
            ('cache/playwright/.okww_account', '{"account": "135"}'),
            ('data/cloud_profiles/135/storage_state.json', '{}'),
        ])
        # 包内 manifest 谎称不含登录态；count_login_files 直接数成员不受影响
        self.assertEqual(udt.count_login_files(archive), 2)

        result = udt.import_config(self.working, archive)  # 默认 include_login=False
        self.assertTrue((self.working / 'configs/MultiAccountConfig.json').is_file())
        self.assertFalse((self.working / 'cache/playwright/.okww_account').exists(),
                         '调用方未确认时登录态不应导入')
        self.assertEqual(result['login_files'], 2)

        # 调用方显式确认后才导入
        result2 = udt.import_config(self.working, archive, include_login=True)
        self.assertTrue((self.working / 'cache/playwright/.okww_account').is_file())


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
