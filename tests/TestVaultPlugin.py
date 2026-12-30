# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)

"""独立空间插件化与虚拟机模式回归测试。"""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from ok.core import plugins as ok_plugins
from ok.core.script_packager import scan_import_folders, validate_plugin_manifest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / 'ok_import' / 'okww_vault'
if str(PLUGIN) not in sys.path:
    sys.path.insert(0, str(PLUGIN))
from vault import vm_provider as vp  # noqa: E402


class VaultPluginManifestTest(unittest.TestCase):
    def test_manifest_registers_tab_only_plugin(self):
        manifest = validate_plugin_manifest(
            json.loads((PLUGIN / 'manifest.json').read_text(encoding='utf-8')))
        self.assertEqual(manifest['file_name'], 'okww_vault')
        self.assertEqual(manifest['script_name'], '独立空间')
        self.assertEqual(manifest['custom_tabs'], [['VaultTab', 'VaultTab']])
        self.assertNotIn('tasks', manifest)
        self.assertTrue((PLUGIN / 'VaultTab.py').is_file())
        self.assertTrue((PLUGIN / 'vault' / 'vault_launcher.py').is_file())
        self.assertTrue((PLUGIN / 'vault' / 'vm_provider.py').is_file())

    def test_scan_import_folders_finds_vault_plugin(self):
        with patch('ok.core.script_packager.get_ok_import_folder',
                   return_value=str(ROOT / 'ok_import')):
            entries = {item['file_name']: item for item in scan_import_folders()}
        self.assertIn('okww_vault', entries)
        self.assertEqual(entries['okww_vault']['custom_tabs'], [['VaultTab', 'VaultTab']])

    def test_plugin_switch_can_disable_and_enable(self):
        with tempfile.TemporaryDirectory() as td:
            switches = Path(td) / 'plugin_switches.json'
            with patch.object(ok_plugins, '_plugin_switches_path', lambda: switches):
                self.assertTrue(ok_plugins.plugin_enabled('okww_vault'))
                ok_plugins.set_plugin_enabled('okww_vault', False)
                self.assertFalse(ok_plugins.plugin_enabled('okww_vault'))
                self.assertEqual(json.loads(switches.read_text(encoding='utf-8')),
                                 {'okww_vault': False})
                ok_plugins.set_plugin_enabled('okww_vault', True)
                self.assertTrue(ok_plugins.plugin_enabled('okww_vault'))
                self.assertEqual(json.loads(switches.read_text(encoding='utf-8')), {})

    def test_main_config_and_restore_no_longer_embed_vault(self):
        config_text = (ROOT / 'config.py').read_text(encoding='utf-8')
        restore_text = (ROOT / 'restore.py').read_text(encoding='utf-8')
        self.assertNotIn('["src.gui.VaultTab", "VaultTab"]', config_text)
        self.assertIn("'ok_import/okww_vault/'", restore_text)
        self.assertNotIn("'vault/__init__.py'", restore_text)
        self.assertNotIn("'src/gui/VaultTab.py'", restore_text)


class VmProviderTest(unittest.TestCase):
    def test_detect_fake_vmware_and_virtualbox(self):
        with tempfile.TemporaryDirectory() as td:
            vmware = Path(td) / 'vmware'
            vbox = Path(td) / 'vbox'
            vmware.mkdir()
            vbox.mkdir()
            (vmware / 'vmrun.exe').write_text('stub', encoding='utf-8')
            (vbox / 'VBoxManage.exe').write_text('stub', encoding='utf-8')
            with patch.object(vp, '_VMWARE_ROOTS', (str(vmware),)), \
                 patch.object(vp, '_VBOX_ROOTS', (str(vbox),)), \
                 patch.object(vp.shutil, 'which', return_value=None):
                detected = vp.detect_providers()
            self.assertTrue(detected['vmware']['available'])
            self.assertTrue(detected['virtualbox']['available'])
            self.assertFalse(detected['hyperv']['available'])
            self.assertEqual(detected['vmware']['executable'], str(vmware / 'vmrun.exe'))

    def test_resolve_provider_auto_picks_first_available(self):
        fake = {
            'hyperv': {'available': False, 'executable': '', 'reason': 'disabled'},
            'vmware': {'available': True, 'executable': 'vmrun.exe', 'reason': ''},
            'virtualbox': {'available': False, 'executable': '', 'reason': 'missing'},
            'qemu': {'available': False, 'executable': '', 'reason': 'missing'},
            'custom': {'available': False, 'executable': '', 'reason': 'missing'},
        }
        with patch.object(vp, 'detect_providers', return_value=fake):
            name, info = vp.resolve_provider({'vm_provider': 'auto'})
            self.assertEqual(name, 'vmware')
            self.assertEqual(info['executable'], 'vmrun.exe')
            with self.assertRaises(RuntimeError):
                vp.resolve_provider({'vm_provider': 'hyperv'})

    def test_template_render_and_redaction(self):
        settings = {'vm_name': 'Win11', 'vm_path': r'C:\vm\Win11.vmx',
                    'bridge_port': 8766, 'bridge_bind_vm': '0.0.0.0'}
        state = {'root': r'C:\private', 'dualpc_config': r'C:\private\configs\dualpc.json'}
        rendered = vp._render_template(
            '"{path}" --name {name} --host {host} --port {port} --token {token}',
            settings, state, bridge_host='192.168.88.1', bridge_port=8766, token='SECRET')
        self.assertIn('192.168.88.1', rendered)
        self.assertIn('SECRET', rendered)
        self.assertNotIn('{token}', rendered)
        self.assertNotIn('SECRET', vp.redact_command(rendered, 'SECRET'))
        self.assertIn('***', vp.redact_command(rendered, 'SECRET'))

    def test_vm_status_when_no_provider(self):
        fake = {name: {'available': False, 'executable': '', 'reason': 'missing'}
                for name in vp.PROVIDERS[1:]}
        with patch.object(vp, 'detect_providers', return_value=fake):
            result = vp.vm_status({'vm_provider': 'auto'})
        self.assertFalse(result['running'])
        self.assertIn('未检测到可用的虚拟机平台', result['detail'])


class VaultTabVmUiTest(unittest.TestCase):
    @staticmethod
    def _load_tab():
        from PySide6.QtWidgets import QApplication
        path = PLUGIN / 'VaultTab.py'
        spec = importlib.util.spec_from_file_location('vault_tab_plugin_under_test', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        app = QApplication.instance() or QApplication([])
        return module, app, module.VaultTab()

    def test_backend_switch_shows_vm_panel(self):
        module, app, tab = self._load_tab()
        self.assertEqual([tab.backend_box.itemText(i) for i in range(tab.backend_box.count())],
                         ['OS 级隔离容器（默认）', '虚拟机模式（VM）'])
        self.assertTrue(tab.vm_panel.isHidden())
        tab.backend_box.setCurrentIndex(1)
        app.processEvents()
        self.assertFalse(tab.vm_panel.isHidden())
        tab.backend_box.setCurrentIndex(0)
        app.processEvents()
        self.assertTrue(tab.vm_panel.isHidden())

    def test_vm_layout_no_horizontal_overflow(self):
        from PySide6.QtGui import QGuiApplication
        module, app, tab = self._load_tab()
        if QGuiApplication.platformName() != 'offscreen':
            self.skipTest('需要 offscreen 平台进行布局回归')
        tab.backend_box.setCurrentIndex(1)
        app.processEvents()
        for width, height in ((560, 640), (800, 700), (1280, 800)):
            tab.resize(width, height)
            tab.show()
            app.processEvents()
            vp = tab.viewport()
            self.assertLessEqual(tab.view.width(), vp.width() + 1,
                                 f'虚拟机面板在 {width}px 宽度下被撑宽')
            stack = [tab.vBoxLayout, tab.vm_panel.layout()]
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


    def test_stale_vault_module_does_not_break_install(self):
        """旧版 working/vault 已加载时，插件仍应加载自带的新版 vault 包。"""
        import types
        module, app, tab = self._load_tab()
        stale = types.ModuleType('vault')
        stale.__file__ = str(Path(_WORK) / 'vault' / '__init__.py')
        stale.__path__ = [str(Path(_WORK) / 'vault')]
        saved = dict(sys.modules)
        sys.modules['vault'] = stale
        try:
            # 旧包里没有 vm_provider，修复前这里会抛 ImportError 使 _vl=None
            vc, vl, vp = module._vault_modules()
            self.assertTrue(str(vl.__file__).startswith(str(PLUGIN / 'vault')))
            self.assertTrue(str(vp.__file__).startswith(str(PLUGIN / 'vault')))
        finally:
            sys.modules.clear()
            sys.modules.update(saved)

    def test_buttons_safe_when_vault_modules_unavailable(self):
        """模块不可用时点安装/自检等按钮应给出提示，不抛 AttributeError。"""
        module, app, tab = self._load_tab()
        tab._vc = tab._vl = tab._vp = None
        tab._vault_error = 'ImportError: simulated'
        for fn in (tab._doctor, tab._install, tab._start, tab._stop, tab._uninstall):
            fn()
        self.assertIn('独立空间模块不可用', tab.status_label.text())
        self.assertIn('simulated', tab.output.toPlainText())


if __name__ == '__main__':
    unittest.main()
