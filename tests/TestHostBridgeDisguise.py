# -*- coding: utf-8 -*-
"""被控端伪装功能回归测试（UU远程 / Moonlight / ToDesk）。"""
import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BRIDGE_DIR = REPO / 'host_bridge'
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from disguise_profiles import DISGUISE_CHOICES, get_profile, normalize_disguise  # noqa: E402
import pe_disguise  # noqa: E402
import disguise_launcher  # noqa: E402


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return int(s.getsockname()[1])


def _http(url, token=None, method='GET', data=None):
    headers = {}
    if token:
        headers['X-Bridge-Token'] = token
    if data is not None:
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


class ProfileTest(unittest.TestCase):
    def test_choices_and_profile_fields(self):
        self.assertEqual(DISGUISE_CHOICES, ('none', 'uu', 'moonlight', 'todesk'))
        for key in ('uu', 'moonlight', 'todesk'):
            p = get_profile(key)
            self.assertTrue(p.enabled)
            self.assertTrue(p.exe_name.endswith('.exe'))
            self.assertNotIn('python', p.exe_name.lower())
            self.assertNotIn('okww', p.exe_name.lower())
            self.assertTrue(p.window_class)
            self.assertTrue(p.window_title)
            self.assertTrue(p.data_dir)
            self.assertTrue(p.server_header)
            self.assertTrue(p.health_fields.get('product'))
            self.assertTrue(p.route_aliases)
            # 标准路由不能被别名覆盖
            for std in ('/health', '/info', '/screenshot', '/input', '/activate', '/shutdown'):
                self.assertNotIn(std, p.route_aliases)
        self.assertFalse(get_profile('none').enabled)
        self.assertEqual(get_profile('unknown'), get_profile('none'))
        self.assertEqual(normalize_disguise('ToDesk'), 'todesk')
        self.assertEqual(normalize_disguise('nope'), 'none')

    def test_error_body_shapes(self):
        self.assertEqual(get_profile('none').error_body(403, 'forbidden'),
                         {'ok': False, 'error': 'forbidden'})
        self.assertIn('success', get_profile('todesk').error_body(403))
        self.assertIn('msg', get_profile('todesk').error_body(403))
        self.assertEqual(get_profile('moonlight').error_body(404)['status'], 'error')
        self.assertIn('message', get_profile('uu').error_body(403))


@unittest.skipUnless(sys.platform == 'win32', 'Win32 PE / window disguise')
class PeDisguiseTest(unittest.TestCase):
    def test_version_info_header_and_strings(self):
        for key in ('uu', 'moonlight', 'todesk'):
            p = get_profile(key)
            raw = pe_disguise.build_version_info(p)
            wlen, vlen, wtype = struct.unpack_from('<HHH', raw, 0)
            self.assertEqual(wlen, len(raw))
            self.assertEqual(vlen, 52)
            self.assertEqual(wtype, 0)
            self.assertIn(p.product_name.encode('utf-16-le'), raw)
            self.assertIn(p.company_name.encode('utf-16-le'), raw)

    def test_default_icon_group(self):
        group, icons = pe_disguise.build_default_icon_group(get_profile('todesk'))
        self.assertEqual(struct.unpack_from('<HHH', group, 0), (0, 1, 1))
        self.assertEqual(len(icons), 1)
        self.assertEqual(struct.unpack_from('<I', icons[0][1], 0)[0], 40)  # BITMAPINFOHEADER

    def test_create_disguised_exe_and_run(self):
        python_exe = Path(sys.executable).resolve()
        p = get_profile('todesk')
        result = pe_disguise.create_disguised_exe(p, python_exe=str(python_exe))
        try:
            self.assertTrue(result['ok'], result.get('error'))
            self.assertEqual(Path(result['exe_path']).name, p.exe_name)
            info = pe_disguise.read_version_info(result['exe_path'])
            self.assertEqual(info.get('ProductName'), p.product_name)
            self.assertEqual(info.get('CompanyName'), p.company_name)
            self.assertEqual(info.get('FileDescription'), p.file_description)
            out = subprocess.run([result['exe_path'], '-c', 'print("OK")'],
                                 capture_output=True, text=True, timeout=15)
            self.assertEqual(out.returncode, 0)
            self.assertEqual(out.stdout.strip(), 'OK')
        finally:
            pe_disguise.remove_disguised_exe(result.get('exe_path', ''))


@unittest.skipUnless(sys.platform == 'win32', 'Win32 HTTP service')
class BridgeDisguiseHttpTest(unittest.TestCase):
    def _run_for(self, key):
        profile = get_profile(key)
        srv = disguise_launcher.BridgeServer.create(
            '127.0.0.1', 0, 'tok', profile=profile) if hasattr(disguise_launcher, 'BridgeServer') else None
        if srv is None:
            import okww_host_bridge
            srv = okww_host_bridge.BridgeServer.create(
                '127.0.0.1', 0, 'tok', profile=profile)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        th.start()
        try:
            base = f'http://127.0.0.1:{port}'
            code, headers, raw = _http(base + '/health', token='tok')
            body = json.loads(raw.decode('utf-8'))
            self.assertEqual(code, 200)
            self.assertTrue(body['ok'])
            self.assertEqual(body['pid'], os.getpid())
            self.assertIn('version', body)
            self.assertEqual(body.get('product'), profile.health_fields['product'])
            self.assertEqual(headers.get('Server'), profile.server_header)
            for k, v in profile.extra_headers.items():
                self.assertEqual(headers.get(k), v)
            # 别名路径等价
            alias = next(iter(profile.route_aliases))
            code2, _h2, raw2 = _http(base + alias, token='tok')
            self.assertEqual(code2, 200)
            self.assertEqual(json.loads(raw2.decode('utf-8'))['pid'], os.getpid())
            # 鉴权与错误格式
            code3, h3, raw3 = _http(base + '/health')
            self.assertEqual(code3, 403)
            self.assertEqual(h3.get('Server'), profile.server_header)
            self.assertEqual(json.loads(raw3.decode('utf-8')), profile.error_body(403))
            code4, _h4, raw4 = _http(base + '/does-not-exist', token='tok')
            self.assertEqual(code4, 404)
            self.assertIn('code', json.loads(raw4.decode('utf-8')))
            # /info 仍兼容控制端
            code5, _h5, raw5 = _http(base + '/info', token='tok')
            self.assertEqual(code5, 200)
            self.assertIn('screen', json.loads(raw5.decode('utf-8')))
        finally:
            srv.shutdown()
            srv.server_close()
            th.join(timeout=3)

    def test_todesk_http_fingerprint(self):
        self._run_for('todesk')

    def test_uu_http_fingerprint(self):
        self._run_for('uu')

    def test_moonlight_http_fingerprint(self):
        self._run_for('moonlight')


@unittest.skipUnless(sys.platform == 'win32', 'Win32 detached process')
class LauncherE2ETest(unittest.TestCase):
    def test_launch_disguised_bridge_and_shutdown(self):
        port = _free_port()
        res = disguise_launcher.launch('todesk', bind='127.0.0.1', port=port,
                                       token='e2e-tok', verbose=False)
        info, proc = res['info'], res['proc']
        try:
            self.assertEqual(info['mode'], 'exe')
            self.assertTrue(Path(info['exe_path']).name.startswith('ToDesk'))
            self.assertNotIn('python', ' '.join(res['cmd']).lower())
            self.assertNotIn('okww', ' '.join(res['cmd']).lower())
            self.assertNotIn('e2e-tok', ' '.join(res['cmd']))
            base = f'http://127.0.0.1:{port}'
            body = None
            for _ in range(40):
                try:
                    code, headers, raw = _http(base + '/api/device/health', token='e2e-tok')
                    if code == 200:
                        body = json.loads(raw.decode('utf-8'))
                        self.assertEqual(headers.get('Server'), get_profile('todesk').server_header)
                        break
                except Exception:
                    pass
                time.sleep(0.15)
            self.assertIsNotNone(body, '伪装被控端健康检查未响应')
            self.assertEqual(body['pid'], proc.pid)
            self.assertEqual(body['product'], 'ToDesk')
            ok, _raw = disguise_launcher.request_shutdown('127.0.0.1', port, 'e2e-tok')
            self.assertTrue(ok)
            proc.wait(timeout=5)
            self.assertEqual(proc.returncode, 0)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
            pe_disguise.remove_disguised_exe(info.get('exe_path', ''))
            core = Path(info['script_path'])
            if core.name == disguise_launcher.CORE_COPY_NAME:
                try:
                    core.unlink()
                except OSError:
                    pass


@unittest.skipUnless(sys.platform == 'win32', 'Win32 detached process')
class RuntimeDisguiseTest(unittest.TestCase):
    def test_bridge_runtime_starts_and_stops_disguised(self):
        import tempfile
        from ok.dualpc.bridge_runtime import BridgeRuntime
        port = _free_port()
        with tempfile.TemporaryDirectory() as tmp:
            rt = BridgeRuntime(state_path=Path(tmp) / 'runtime.json')
            rt.log_path = lambda: Path(tmp) / 'host_bridge.log'
            try:
                st = rt.start('127.0.0.1', port, 'rt-tok', disguise='uu')
                self.assertTrue(st['running'])
                self.assertTrue(st['healthy'])
                self.assertEqual(st['disguise'], 'uu')
                self.assertGreater(int(st['pid']), 0)
                code, headers, raw = _http(
                    f'http://127.0.0.1:{port}/api/health', token='rt-tok')
                self.assertEqual(code, 200)
                self.assertEqual(headers.get('Server'), get_profile('uu').server_header)
                self.assertEqual(json.loads(raw.decode('utf-8'))['pid'], st['pid'])
                self.assertTrue(rt.stop())
                self.assertFalse(rt.status()['running'])
            finally:
                try:
                    if rt.status()['running']:
                        rt.stop()
                except Exception:
                    pass
                exe = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local') \
                    / get_profile('uu').data_dir / get_profile('uu').exe_name
                pe_disguise.remove_disguised_exe(exe)


if __name__ == '__main__':
    unittest.main()
