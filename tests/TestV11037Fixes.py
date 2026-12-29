# -*- coding: utf-8 -*-
"""v1.10.37 修复项回归测试：单电脑双机宿主屏幕桥。"""
import importlib.util
import json
import os
import py_compile
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BRIDGE = REPO / 'ok' / 'dualpc' / 'host_screen_bridge.py'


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
        py_compile.compile(str(BRIDGE), doraise=True)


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


if __name__ == '__main__':
    unittest.main()