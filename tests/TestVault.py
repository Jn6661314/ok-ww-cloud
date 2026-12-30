# 定制环境引导
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
_REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)
_PLUGIN = os.path.join(_REPO, 'ok_import', 'okww_vault')
if _PLUGIN not in sys.path:
    sys.path.insert(0, _PLUGIN)

"""okww-vault 插件（可选安装的 OS 级独立空间 / 虚拟机模式）回归测试。"""
import json
import tempfile
import unittest
from pathlib import Path

from vault import vault_config as vc
from vault import win_vault as wv


class VaultConfigTest(unittest.TestCase):
    def test_default_disabled(self):
        cfg = vc.DEFAULT_SETTINGS
        self.assertFalse(cfg['enabled'])
        self.assertFalse(cfg['app_container'])
        self.assertFalse(cfg['low_il_token'])
        self.assertTrue(cfg['private_desktop'])
        self.assertTrue(cfg['job_object'])
        self.assertTrue(cfg['private_profile'])

    def test_trim_env_removes_host_markers(self):
        env = {
            'PATH': r'C:\Windows\System32',
            'SYSTEMROOT': r'C:\Windows',
            'PYTHONPATH': r'C:\host\site',
            'CODEBUDDY_SESSION_ID': 'x',
            'VSCODE_IPC_HOOK': 'y',
            'HTTP_PROXY': 'http://127.0.0.1:7890',
            'HTTPS_PROXY': 'http://127.0.0.1:7890',
            'OKWW_VAULT': '1',
            'BIG': 'A' * 40000,
        }
        trimmed = vc._trim_env(env)
        self.assertIn('OKWW_VAULT', trimmed)
        self.assertIn('SYSTEMROOT', trimmed)
        self.assertNotIn('PYTHONPATH', trimmed)
        self.assertNotIn('CODEBUDDY_SESSION_ID', trimmed)
        self.assertNotIn('VSCODE_IPC_HOOK', trimmed)
        self.assertNotIn('HTTP_PROXY', trimmed)
        self.assertNotIn('HTTPS_PROXY', trimmed)
        self.assertLess(sum(len(k) + len(v) + 2 for k, v in trimmed.items()), 31000)

    def test_private_env_redirects(self):
        with tempfile.TemporaryDirectory() as td:
            old = os.environ.get('OKWW_VAULT_ROOT')
            os.environ['OKWW_VAULT_ROOT'] = td
            try:
                env = vc.build_private_env('unittest')
                self.assertEqual(env['OKWW_VAULT'], '1')
                self.assertEqual(env['OKWW_VAULT_PROFILE'], 'unittest')
                root = Path(td) / 'unittest'
                self.assertEqual(env['TEMP'], str(root / 'temp'))
                self.assertEqual(env['APPDATA'], str(root / 'profile' / 'Roaming'))
                self.assertEqual(env['OKWW_DUALPC_CONFIG'],
                                 str(root / 'configs' / 'dualpc.json'))
            finally:
                if old is None:
                    os.environ.pop('OKWW_VAULT_ROOT', None)
                else:
                    os.environ['OKWW_VAULT_ROOT'] = old

    def test_vm_backend_defaults_and_bridge_url(self):
        defaults = vc.DEFAULT_SETTINGS
        self.assertEqual(defaults['backend'], 'container')
        self.assertEqual(defaults['vm_provider'], 'auto')
        self.assertEqual(defaults['bridge_bind_vm'], '0.0.0.0')
        self.assertEqual(defaults['vm_start_cmd'], '')
        with tempfile.TemporaryDirectory() as td:
            old = os.environ.get('OKWW_VAULT_ROOT')
            os.environ['OKWW_VAULT_ROOT'] = td
            try:
                settings = vc.load_settings('vmtest')
                settings.update({'backend': 'vm', 'bridge_host': '192.168.88.1',
                                 'bridge_port': 8767})
                vc.save_settings(settings, 'vmtest')
                loaded = vc.load_settings('vmtest')
                self.assertEqual(loaded['backend'], 'vm')
                self.assertEqual(vc.vm_bridge_url(loaded), 'http://192.168.88.1:8767')
            finally:
                if old is None:
                    os.environ.pop('OKWW_VAULT_ROOT', None)
                else:
                    os.environ['OKWW_VAULT_ROOT'] = old

    def test_bridge_dualpc_config(self):
        with tempfile.TemporaryDirectory() as td:
            old = os.environ.get('OKWW_VAULT_ROOT')
            os.environ['OKWW_VAULT_ROOT'] = td
            try:
                path = vc.write_bridge_dualpc_config('unittest', url='http://127.0.0.1:8766',
                                                     token='TOKEN')
                data = json.loads(path.read_text(encoding='utf-8'))
                self.assertEqual(data['enabled'], True)
                self.assertEqual(data['url'], 'http://127.0.0.1:8766')
                self.assertEqual(data['token'], 'TOKEN')
            finally:
                if old is None:
                    os.environ.pop('OKWW_VAULT_ROOT', None)
                else:
                    os.environ['OKWW_VAULT_ROOT'] = old


class VaultWin32Test(unittest.TestCase):
    @unittest.skipUnless(wv.IS_WINDOWS, 'Windows only')
    def test_low_label_acl_matches_expected_layout(self):
        acl = wv._low_label_acl()
        raw = bytes(acl)
        self.assertEqual(len(raw), 28)
        self.assertEqual(raw[0], 4)          # ACL_REVISION_DS
        self.assertEqual(raw[8], 0x11)       # SYSTEM_MANDATORY_LABEL_ACE_TYPE
        self.assertIn(b'\x00\x00\x00\x00\x00\x10', raw)  # SECURITY_MANDATORY_LABEL_AUTHORITY
        self.assertIn((4096).to_bytes(4, 'little'), raw)  # Low Mandatory Level RID

    @unittest.skipUnless(wv.IS_WINDOWS, 'Windows only')
    def test_restricted_medium_token(self):
        token, layer, detail = wv.build_isolated_token('okww.vault.unittest', low_il=False)
        self.assertIsNotNone(token)
        self.assertEqual(layer, 'restricted_medium')
        self.assertIn('DISABLE_MAX_PRIVILEGE', detail)
        wv._kernel32().CloseHandle(token)


class VaultTabTest(unittest.TestCase):
    @staticmethod
    def _load_tab():
        import importlib.util
        from PySide6.QtWidgets import QApplication
        path = Path(_PLUGIN) / 'VaultTab.py'
        spec = importlib.util.spec_from_file_location('vault_tab_under_test', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        app = QApplication.instance() or QApplication([])
        return module, app, module.VaultTab()

    def test_tab_offscreen(self):
        module, app, tab = self._load_tab()
        self.assertEqual(tab.name, '独立空间')
        self.assertIsNotNone(tab.status_label.text())

    def test_layout_fits_window_width_and_wraps(self):
        from PySide6.QtGui import QGuiApplication
        module, app, tab = self._load_tab()
        if QGuiApplication.platformName() != 'offscreen':
            self.skipTest('需要 offscreen 平台进行布局回归')
        for width, height in ((560, 460), (800, 700), (1280, 800)):
            tab.resize(width, height)
            tab.show()
            app.processEvents()
            vp = tab.viewport()
            self.assertLessEqual(tab.view.width(), vp.width() + 1,
                                 f'滚动内容在 {width}px 宽度下被撑宽')
            stack = [tab.vBoxLayout]
            while stack:
                lay = stack.pop()
                for i in range(lay.count()):
                    item = lay.itemAt(i)
                    if item.layout() is not None:
                        stack.append(item.layout())
                    elif item.widget() is not None and not item.widget().isHidden():
                        geom = item.widget().geometry()
                        self.assertLessEqual(geom.right(), vp.width() + 1,
                                             f'{type(item.widget()).__name__} 在 {width}px 下溢出')
                        self.assertGreaterEqual(geom.left(), -1)
        # 说明文字按宽度自动换行，而不是撑成单行
        tab.resize(560, 460)
        app.processEvents()
        narrow = tab.vBoxLayout.itemAt(1).widget().height()
        tab.resize(1280, 800)
        app.processEvents()
        wide = tab.vBoxLayout.itemAt(1).widget().height()
        self.assertGreater(narrow, wide)


if __name__ == '__main__':
    unittest.main()
