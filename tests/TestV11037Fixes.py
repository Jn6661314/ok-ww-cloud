# -*- coding: utf-8 -*-
"""v1.10.37/v1.10.39 回归测试：独立被控端（宿主屏幕桥）。"""
import importlib.util
import json
import os
import py_compile
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BRIDGE = REPO / 'host_bridge' / 'okww_host_bridge.py'


def _load_bridge():
    spec = importlib.util.spec_from_file_location('host_screen_bridge_test', BRIDGE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class BridgeSourceTest(unittest.TestCase):
    def test_bridge_compiles_and_is_not_p_to_y_corrupted(self):
        text = BRIDGE.read_text(encoding='utf-8')
        for marker in ('imyort ', 'yython', 'ctyyes', 'argyarse', 'htty.server'):
            self.assertNotIn(marker, text)
        self.assertIn('import argparse', text)
        self.assertIn('from http.server import', text)
        self.assertIn('hmac.compare_digest', text)
        self.assertNotIn('from ok', text)
        self.assertNotIn('import ok', text)
        py_compile.compile(str(BRIDGE), doraise=True)
        self.assertTrue((REPO / 'ok' / 'dualpc' / 'host_screen_bridge.py').is_file())

    def test_runtime_does_not_import_bridge_in_process(self):
        src = (REPO / 'ok' / 'dualpc' / 'bridge_runtime.py').read_text(encoding='utf-8')
        self.assertNotIn('from ok.dualpc.host_screen_bridge', src)
        self.assertNotIn('host_bridge.okww_host_bridge', src)
        self.assertNotIn('threading.Thread', src)
        self.assertIn('DETACHED_PROCESS', src)
        self.assertIn('CREATE_NEW_PROCESS_GROUP', src)


@unittest.skipUnless(sys.platform == 'win32', 'host screen bridge uses Win32 SendInput')
class BridgeServiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = _load_bridge()
        cls.mod.BridgeHandler.token = 'test-token'
        cls.server = cls.mod.BridgeServer(('127.0.0.1', 0), cls.mod.BridgeHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def _get(self, path, token='test-token'):
        headers = {'X-Bridge-Token': token} if token is not None else {}
        req = urllib.request.Request('http://127.0.0.1:%d%s' % (self.port, path), headers=headers)
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode('utf-8'))

    def test_health_requires_token_and_returns_version(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._get('/health', token=None)
        self.assertEqual(ctx.exception.code, 403)
        status, body = self._get('/health')
        self.assertEqual(status, 200)
        self.assertTrue(body.get('ok'))
        self.assertEqual(body.get('name'), 'okww-host-screen-bridge')
        self.assertTrue(body.get('standalone'))
        self.assertEqual(body.get('pid'), os.getpid())

    def test_resolve_token_requires_token_for_non_loopback(self):
        with tempfile.TemporaryDirectory() as d:
            token_path = Path(d) / 'bridge_token.txt'
            old = os.environ.pop('OKWW_BRIDGE_TOKEN', None)
            try:
                tok, path, source, generated = self.mod.resolve_token(
                    '0.0.0.0', '', str(token_path), generate_if_needed=True)
                self.assertTrue(tok)
                self.assertEqual(source, 'generated')
                self.assertTrue(generated)
                self.assertEqual(token_path.read_text(encoding='utf-8').strip(), tok)
                # 第二次启动复用文件里的令牌
                tok2, _p, source2, generated2 = self.mod.resolve_token(
                    '0.0.0.0', '', str(token_path), generate_if_needed=True)
                self.assertEqual(tok2, tok)
                self.assertEqual(source2, 'file')
                self.assertFalse(generated2)
                # 回环地址允许空令牌
                empty, _p2, source3, _g = self.mod.resolve_token(
                    '127.0.0.1', '', str(Path(d) / 'missing.txt'), generate_if_needed=True)
                self.assertEqual(empty, '')
                self.assertEqual(source3, 'empty')
            finally:
                if old is not None:
                    os.environ['OKWW_BRIDGE_TOKEN'] = old

    def test_info_reports_screen_and_windows(self):
        status, body = self._get('/info')
        self.assertEqual(status, 200)
        self.assertGreater(body['screen']['width'], 0)
        self.assertGreater(body['screen']['height'], 0)
        self.assertIsInstance(body.get('windows'), list)

    def test_key_and_abs_coordinate_helpers(self):
        self.assertEqual(self.mod.vk_of('enter'), 0x0D)
        self.assertEqual(self.mod.vk_of('esc'), 0x1B)
        self.assertEqual(self.mod.vk_of('f12'), 0x7B)
        ax, ay = self.mod._abs_xy(0, 0)
        self.assertEqual((ax, ay), (0, 0))
        bx, by = self.mod._abs_xy(99999, 99999)
        self.assertEqual((bx, by), (65535, 65535))
        with self.assertRaises(ValueError):
            self.mod.handle_input({'type': 'not-a-real-input'})


@unittest.skipUnless(sys.platform == 'win32', 'host screen bridge uses Win32 SendInput')
class ShutdownEndpointTest(unittest.TestCase):
    def test_shutdown_requires_token_and_stops_server(self):
        mod = _load_bridge()
        srv = mod.BridgeServer.create('127.0.0.1', 0, 'tok')
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True)
        th.start()
        try:
            def post(tok):
                headers = {'Content-Type': 'application/json'}
                if tok:
                    headers['X-Bridge-Token'] = tok
                req = urllib.request.Request(
                    f'http://127.0.0.1:{port}/shutdown', data=b'{}', headers=headers, method='POST')
                try:
                    with urllib.request.urlopen(req, timeout=3) as resp:
                        return resp.status, resp.read().decode('utf-8')
                except urllib.error.HTTPError as e:
                    return e.code, e.read().decode('utf-8')

            code, _ = post('bad')
            self.assertEqual(code, 403)
            self.assertTrue(th.is_alive())
            code, raw = post('tok')
            self.assertEqual(code, 200)
            self.assertIn('stopping', raw)
            th.join(timeout=3)
            self.assertFalse(th.is_alive())
        finally:
            try:
                srv.server_close()
            except Exception:
                pass


if __name__ == '__main__':
    unittest.main()