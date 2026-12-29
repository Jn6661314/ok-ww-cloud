# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from ok.core.web_server import LocalWebServer
from ok.dualpc import dualpc_config as dpc
from ok.dualpc.bridge_runtime import BridgeRuntime
from src.gui.DualPcTab import DualPcTab


def _free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return port


class DualPcConfigTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'configs' / 'dualpc.json'

    def tearDown(self):
        self.temp.cleanup()

    def test_save_normalizes_and_roundtrips(self):
        settings, path = dpc.save_settings({
            'enabled': True,
            'url': ' 192.168.61.1:8766/ ',
            'token': ' secret ',
            'monitor': '1',
            'timeout': 7,
            'jpeg_quality': 99,
            'web_port': 8899,
            'web_token': 'webtok',
        }, path=self.path)
        self.assertEqual(str(path), str(self.path))
        self.assertEqual(settings['url'], 'http://192.168.61.1:8766')
        self.assertEqual(settings['token'], 'secret')
        self.assertEqual(settings['monitor'], 1)
        self.assertEqual(settings['timeout'], 7.0)
        self.assertEqual(settings['jpeg_quality'], 95)
        self.assertEqual(settings['web_port'], 8899)
        self.assertEqual(settings['web_token'], 'webtok')
        raw = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(raw, settings)
        self.assertEqual(dpc.load_settings(self.path), settings)
        leftovers = [p for p in self.path.parent.iterdir() if p.name != 'dualpc.json']
        self.assertEqual(leftovers, [])

    def test_enabled_requires_url(self):
        with self.assertRaises(ValueError):
            dpc.save_settings({'enabled': True, 'url': ''}, path=self.path)
        self.assertFalse(self.path.exists())

    def test_missing_file_defaults_off(self):
        loaded = dpc.load_settings(self.path)
        self.assertFalse(loaded['enabled'])
        self.assertEqual(loaded['web_port'], 8800)

    def test_disabled_without_url_persists_disabled(self):
        settings, _ = dpc.save_settings(
            {'enabled': False, 'url': '', 'web_port': 8801}, path=self.path)
        self.assertFalse(settings['enabled'])
        self.assertEqual(dpc.load_settings(self.path)['web_port'], 8801)

    def test_generate_token_is_url_and_batch_safe(self):
        token = dpc.generate_token()
        self.assertGreaterEqual(len(token), 12)
        self.assertRegex(token, r'^[A-Za-z0-9_-]+$')

    def test_write_web_launcher(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / 'ok_cli_entry.py').write_text('', encoding='utf-8')
            res = dpc.write_web_launcher(root, port=8899)
            bat = Path(res['bat_path'])
            self.assertTrue(bat.is_file())
            self.assertEqual(bat.name, dpc.WEB_LAUNCHER_NAME)
            text = bat.read_text(encoding='ascii')
            self.assertIn('ok_cli_entry.py', text)
            self.assertIn('web --host 0.0.0.0 --port 8899', text)

    def test_web_console_urls_include_token(self):
        urls = dpc.web_console_urls(8800, 'abc', '0.0.0.0')
        self.assertEqual(urls[0], 'http://127.0.0.1:8800/?token=abc')

    def test_probe_invalid_url(self):
        res = dpc.probe_bridge('not a url')
        self.assertFalse(res['ok'])
        self.assertIn('地址格式', res['error'])

    def test_cli_web_reads_web_port_and_token_from_dualpc_json(self):
        dpc.save_settings({
            'enabled': True, 'url': 'http://127.0.0.1:8766', 'token': 'btok',
            'web_port': 8899, 'web_token': 'wtok',
        }, path=self.path)
        captured = {}

        class FakeOK:
            def __init__(self, config):
                captured['config'] = config

            def start_web_server(self):
                pass

            def start(self):
                pass

            def quit(self):
                pass

        old = os.environ.get('OKWW_DUALPC_CONFIG')
        os.environ['OKWW_DUALPC_CONFIG'] = str(self.path)
        try:
            from types import SimpleNamespace
            from ok import cli as ok_cli
            args = SimpleNamespace(config=None, host=None, port=None, token=None)
            with patch.object(ok_cli, 'load_config', return_value={'web': {}}), \
                    patch('ok.OK', FakeOK):
                ok_cli.run_web_command(args)
        finally:
            if old is None:
                os.environ.pop('OKWW_DUALPC_CONFIG', None)
            else:
                os.environ['OKWW_DUALPC_CONFIG'] = old
        web = captured['config']['web']
        self.assertEqual(web['port'], 8899)
        self.assertEqual(web['token'], 'wtok')
        self.assertTrue(web['enabled'])


@unittest.skipUnless(sys.platform == 'win32', 'host screen bridge uses Win32 SendInput')
class BridgeRuntimeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.cfg = Path(self.temp.name) / 'configs' / 'dualpc.json'
        self.state_path = self.cfg.parent / 'host_bridge_runtime.json'
        self.env = patch.dict(os.environ, {'OKWW_DUALPC_CONFIG': str(self.cfg)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_start_probe_wrong_token_and_stop(self):
        rt = BridgeRuntime()
        status = rt.start('127.0.0.1', 0, 'tok')
        try:
            self.assertTrue(status['running'])
            self.assertTrue(status['healthy'])
            self.assertTrue(status['standalone'])
            self.assertNotEqual(status['pid'], os.getpid())
            self.assertTrue(self.state_path.is_file())
            url = status['urls'][0]
            health = dpc.check_bridge_health(url, token='tok')
            self.assertTrue(health['ok'], health)
            self.assertEqual(health['pid'], status['pid'])
            self.assertTrue(health.get('standalone'))
            # 另一个管理器实例（模拟 ok-ww 重启后）也能看到并接管已在运行的外置进程
            rt2 = BridgeRuntime()
            st2 = rt2.status()
            self.assertTrue(st2['running'])
            self.assertEqual(st2['pid'], status['pid'])
            ok = dpc.probe_bridge(url, token='tok', timeout=3)
            self.assertTrue(ok['ok'], ok)
            self.assertGreater(ok['screen']['width'], 0)
            self.assertIn('连接成功', ok['summary'])
            bad = dpc.probe_bridge(url, token='wrong', timeout=3)
            self.assertFalse(bad['ok'])
            self.assertIn('403', bad['error'])
            preview = dpc.probe_bridge(url, token='tok', timeout=3, include_preview=True)
            self.assertTrue(preview['ok'])
            if preview.get('preview'):
                self.assertTrue(preview['preview'].startswith('data:image/jpeg;base64,'))
            else:
                self.assertIn('preview_error', preview)
        finally:
            rt.stop()
        self.assertFalse(rt.running)
        self.assertFalse(self.state_path.exists())

    def test_non_loopback_requires_token(self):
        with self.assertRaises(ValueError):
            BridgeRuntime().start('0.0.0.0', _free_port(), '')
        self.assertFalse(self.state_path.exists())

    def test_child_process_survives_launcher_exit_and_can_be_stopped_later(self):
        port = _free_port()
        pid_file = Path(self.temp.name) / 'started_pid.txt'
        code = (
            'import sys\n'
            f'sys.path.insert(0, {str(Path(_WORK))!r})\n'
            'from ok.dualpc.bridge_runtime import BridgeRuntime\n'
            f"s = BridgeRuntime().start('127.0.0.1', {port}, 'survtok')\n"
            f"open({str(pid_file)!r}, 'w', encoding='utf-8').write(str(s['pid']))\n"
        )
        res = subprocess.run(
            [sys.executable, '-c', code], cwd=_WORK, env=os.environ.copy(),
            capture_output=True, text=True, timeout=30)
        self.assertEqual(res.returncode, 0, res.stdout + '\n' + res.stderr)
        child_pid = int(pid_file.read_text(encoding='utf-8').strip())
        self.assertNotEqual(child_pid, os.getpid())
        rt = BridgeRuntime()
        try:
            st = rt.status()
            self.assertTrue(st['running'], st)
            self.assertEqual(st['pid'], child_pid)
            health = dpc.check_bridge_health(f'http://127.0.0.1:{port}', token='survtok')
            self.assertTrue(health['ok'], health)
            self.assertEqual(health['pid'], child_pid)
            # 启动它的父进程（模拟 ok-ww）已经退出，但被控端仍在运行
            self.assertTrue(rt.stop())
            self.assertFalse(rt.running)
            self.assertFalse(self.state_path.exists())
            self.assertFalse(dpc.check_bridge_health(
                f'http://127.0.0.1:{port}', token='survtok', timeout=0.4)['ok'])
        finally:
            if rt.status().get('running'):
                try:
                    rt.stop()
                except Exception:
                    subprocess.run(['taskkill', '/PID', str(child_pid), '/F'],
                                   capture_output=True, timeout=5)


class WebServerDualPcTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.cfg = Path(self.temp.name) / 'dualpc.json'
        self.port = _free_port()
        runtime = type('FakeRuntime', (), {})()
        runtime.config = {'version': 'test', 'remote_desktop': {'enabled': False, 'url': ''}}
        runtime.task_executor = None
        runtime.device_manager = None
        self.server = LocalWebServer(runtime, {
            'host': '127.0.0.1', 'port': self.port, 'token': 'webtok',
            'dualpc_config_path': str(self.cfg),
        })
        self.server.start()

    def tearDown(self):
        self.server.stop()
        self.temp.cleanup()

    def _url(self, path):
        sep = '&' if '?' in path else '?'
        return f'http://127.0.0.1:{self.port}{path}{sep}token=webtok'

    def _get(self, path):
        with urllib.request.urlopen(self._url(path), timeout=5) as r:
            return r.status, r.read().decode('utf-8')

    def _post(self, path, body):
        data = json.dumps(body).encode('utf-8')
        req = urllib.request.Request(self._url(path), data=data,
                                     headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read().decode('utf-8'))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode('utf-8'))

    def test_index_contains_setup_and_tutorial(self):
        status, html = self._get('/')
        self.assertEqual(status, 200)
        for marker in ('单电脑双机设置', '完整操作流程', '测试连接并预览', '常见问题排查',
                       '独立被控端', 'host_bridge'):
            self.assertIn(marker, html)

    def test_state_exposes_dualpc_and_requires_token(self):
        status, body = self._get('/api/state')
        self.assertEqual(status, 200)
        state = json.loads(body)
        self.assertIn('dualpc', state)
        self.assertFalse(state['dualpc']['settings']['enabled'])
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(f'http://127.0.0.1:{self.port}/api/dualpc', timeout=5)
        self.assertEqual(ctx.exception.code, 401)

    def test_save_config_writes_file_and_reports_restart(self):
        status, body = self._post('/api/dualpc/config', {
            'enabled': True, 'url': '192.168.1.5:8766', 'token': 't',
            'monitor': 0, 'timeout': 5, 'jpeg_quality': 85,
            'web_port': 8800, 'web_token': 'w',
        })
        self.assertEqual(status, 200, body)
        self.assertTrue(body['ok'])
        self.assertTrue(body['restart_required'])
        saved = dpc.load_settings(self.cfg)
        self.assertTrue(saved['enabled'])
        self.assertEqual(saved['url'], 'http://192.168.1.5:8766')
        self.assertEqual(saved['token'], 't')
        status, state_raw = self._get('/api/state')
        state = json.loads(state_raw)
        self.assertTrue(state['dualpc']['restart_required'])
        self.assertTrue(state['dualpc']['settings']['enabled'])

    def test_save_config_validation_error(self):
        status, body = self._post('/api/dualpc/config', {'enabled': True, 'url': ''})
        self.assertEqual(status, 400)
        self.assertFalse(body['ok'])
        self.assertIn('宿主桥地址', body['error'])


class DualPcTabTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.cfg = Path(self.temp.name) / 'dualpc.json'
        self.env = patch.dict(os.environ, {'OKWW_DUALPC_CONFIG': str(self.cfg)})
        self.env.start()
        os.environ.pop('OKWW_REMOTE_DESKTOP', None)

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_tab_name_and_defaults(self):
        tab = DualPcTab()
        try:
            self.assertEqual(tab.name, '双机模式')
            self.assertEqual(tab.status_pill.text(), '未启用')
            self.assertFalse(tab.enabled_switch.isChecked())
            self.assertEqual(tab.bridge_port_spin.value(), 8766)
            self.assertEqual(tab.web_port_spin.value(), 8800)
            self.assertEqual(tab.bridge_pill.text(), '未启动')
            self.assertIn('host_bridge\\okww_host_bridge.py', tab._bridge_command_line())
            self.assertIn('独立进程', tab.bridge_detail.text())
            tab.bind_edit.setText('0.0.0.0')
            tab.bridge_token_edit.setText('abc')
            cmd = tab._bridge_command_line()
            self.assertIn('OKWW_BRIDGE_TOKEN=abc', cmd)
            self.assertNotIn('host_screen_bridge', cmd)
        finally:
            tab.deleteLater()

    def test_start_bridge_auto_generates_token_for_non_loopback(self):
        tab = DualPcTab()
        try:
            tab.bind_edit.setText('0.0.0.0')
            tab.bridge_token_edit.setText('')
            fake_start = {
                'running': True, 'healthy': True, 'bind': '0.0.0.0',
                'port': 8766, 'token': 'generated-token', 'pid': 43210,
                'urls': ['http://192.168.1.2:8766'], 'standalone': True,
            }
            with patch.object(tab, '_toast'), \
                    patch.object(tab._runtime, 'start', return_value=fake_start) as start, \
                    patch.object(tab._runtime, 'status', return_value={
                        'running': False, 'bind': '', 'port': 0, 'token': '', 'urls': []}):
                tab.start_bridge()
            start.assert_called_once()
            args = start.call_args.args
            self.assertEqual(args[0], '0.0.0.0')
            self.assertTrue(args[2])
            self.assertEqual(tab.bridge_token_edit.text(), args[2])
        finally:
            tab.deleteLater()

    def test_save_config_updates_file_and_status(self):
        tab = DualPcTab()
        try:
            tab.enabled_switch.setChecked(True)
            tab.url_edit.setText('192.168.61.1:8766')
            tab.token_edit.setText('tok')
            tab.monitor_spin.setValue(1)
            tab.timeout_spin.setValue(8)
            tab.quality_spin.setValue(80)
            tab.web_port_spin.setValue(8899)
            tab.web_token_edit.setText('wtok')
            with patch('src.gui.DualPcTab.show_toast'):
                tab._save_clicked()
            saved = dpc.load_settings(self.cfg)
            self.assertTrue(saved['enabled'])
            self.assertEqual(saved['url'], 'http://192.168.61.1:8766')
            self.assertEqual(saved['token'], 'tok')
            self.assertEqual(saved['monitor'], 1)
            self.assertEqual(saved['timeout'], 8.0)
            self.assertEqual(saved['jpeg_quality'], 80)
            self.assertEqual(saved['web_port'], 8899)
            self.assertEqual(saved['web_token'], 'wtok')
            self.assertEqual(tab.status_pill.text(), '已启用')
            self.assertIn('http://192.168.61.1:8766', tab.config_desc.text())
            self.assertIn('8899', tab.web_detail.text())
            self.assertIn('wtok', tab._last_web_url)
        finally:
            tab.deleteLater()

    def test_invalid_save_keeps_file_absent_and_toasts(self):
        tab = DualPcTab()
        try:
            tab.enabled_switch.setChecked(True)
            tab.url_edit.setText('')
            with patch('src.gui.DualPcTab.show_toast') as toast:
                tab._save_clicked()
            self.assertFalse(self.cfg.exists())
            self.assertTrue(toast.called)
        finally:
            tab.deleteLater()

    def test_probe_success_renders_preview(self):
        tab = DualPcTab()
        try:
            img = QImage(40, 20, QImage.Format.Format_RGB32)
            img.fill(Qt.GlobalColor.red)
            ba = QByteArray()
            buf = QBuffer(ba)
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            self.assertTrue(img.save(buf, 'JPG'))
            b64 = base64.b64encode(bytes(ba)).decode('ascii')
            tab._on_probe_done({
                'ok': True,
                'summary': '连接成功 · 主屏 40×20 · 前台窗口：鸣潮',
                'preview': 'data:image/jpeg;base64,' + b64,
            })
            self.assertIn('连接成功', tab.probe_label.text())
            self.assertFalse(tab.preview_card.isHidden())
            self.assertIsNotNone(tab.preview_label.pixmap())
            self.assertFalse(tab.preview_label.pixmap().isNull())
            tab._on_probe_done({'ok': False, 'error': '令牌不匹配（403）'})
            self.assertIn('403', tab.probe_label.text())
            self.assertTrue(tab.preview_card.isHidden())
            self.assertTrue(tab.probe_btn.isEnabled())
        finally:
            tab.deleteLater()

    @unittest.skipUnless(sys.platform == 'win32', 'host screen bridge uses Win32 SendInput')
    def test_start_and_stop_bridge_from_tab(self):
        tab = DualPcTab()
        try:
            tab.bind_edit.setText('127.0.0.1')
            tab.bridge_port_spin.setValue(_free_port())
            tab.bridge_token_edit.setText('btok')
            with patch.object(tab, '_toast'):
                tab.start_bridge()
            self.assertTrue(tab._runtime.running)
            self.assertEqual(tab.bridge_pill.text(), '运行中')
            self.assertFalse(tab.bridge_start_btn.isEnabled())
            self.assertTrue(tab.bridge_stop_btn.isEnabled())
            st = tab._runtime.status()
            self.assertNotEqual(st['pid'], os.getpid())
            self.assertIn('独立进程 PID', tab.bridge_state_desc.text())
            self.assertIn('不随 ok-ww 退出', tab.bridge_state_desc.text())
            url = st['urls'][0]
            self.assertTrue(dpc.probe_bridge(url, token='btok')['ok'])
            # 换一个管理器实例（模拟 ok-ww 重启/退出桌面页）仍能看到同一个独立进程
            self.assertTrue(BridgeRuntime().running)
            with patch.object(tab, '_toast'):
                tab.stop_bridge()
            self.assertFalse(tab._runtime.running)
            self.assertEqual(tab.bridge_pill.text(), '未启动')
        finally:
            try:
                if tab._runtime.running:
                    tab._runtime.stop()
            except Exception:
                pass
            tab.deleteLater()

    def test_launch_web_console_saves_and_opens_script(self):
        tab = DualPcTab()
        try:
            tab.enabled_switch.setChecked(True)
            tab.url_edit.setText('http://192.168.61.1:8766')
            tab.web_port_spin.setValue(8899)
            tab.web_token_edit.setText('wtok')
            fake = {'bat_path': str(Path(self.temp.name) / 'launch.cmd'),
                    'working_dir': self.temp.name, 'port': 8899, 'command': 'python ...'}
            with patch('src.gui.DualPcTab.show_toast'), \
                    patch.object(dpc, 'write_web_launcher', return_value=fake) as writer, \
                    patch('os.startfile') as startfile:
                tab.launch_web_console()
            writer.assert_called_once()
            self.assertEqual(writer.call_args.kwargs['port'], 8899)
            startfile.assert_called_once_with(fake['bat_path'])
            self.assertEqual(tab._last_web_url, 'http://127.0.0.1:8899/?token=wtok')
            self.assertIn('已在新命令行窗口启动', tab.web_detail.text())
            self.assertTrue(tab.open_web_btn.isEnabled())
        finally:
            tab.deleteLater()


if __name__ == '__main__':
    unittest.main()