# -*- coding: utf-8 -*-
"""云页面触摸桥(应用层服务端)单测。

云·鸣潮按安卓 UA 打开时只认触摸事件, 系统鼠标点上去画面不动。桥负责把
"点画面哪里(比例)"翻译成浏览器 CDP 的 ``Input.dispatchTouchEvent``。

覆盖:
  1. plan(): tap / down / move / up / drag 的步骤与像素换算; 非法 op 报错
  2. 配置默认关(关着时不启动, 行为与旧版一致); 端口读配置
  3. HTTP 端点只在本机、只认 POST 命令, handle 结果原样回传
  4. handle() 真的把比例坐标变成触摸事件(用假 capture 跑真实协程)
"""
import asyncio
import importlib.util
import json
import os
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
WORK = os.environ.get('OKWW_WORK', r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
os.chdir(WORK)
sys.path.insert(0, str(WORK))
sys.path.append(str(ROOT))


def load_from_repo(relative, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bridge_mod = load_from_repo('src/cloud_touch_bridge.py', '_cloud_touch_bridge_test')


class FakeSession:
    def __init__(self):
        self.sent = []

    async def send(self, method, params=None):
        self.sent.append((method, params or {}))


class FakeContext:
    def __init__(self, session):
        self.session = session

    async def new_cdp_session(self, page):
        return self.session


class FakePage:
    def __init__(self, size=(1184, 540)):
        self.size = size

    async def evaluate(self, js):
        if 'innerWidth' in js:
            return json.dumps(list(self.size))
        return 'ok'


class FakeCapture:
    """假 capture: run_in_loop 直接在新 loop 里跑协程, 记录派发的触摸事件。"""

    def __init__(self, size=(1184, 540)):
        self.session = FakeSession()
        self.page = FakePage(size)
        self.page.context = FakeContext(self.session)
        self.calls = 0

    def run_in_loop(self, coro, timeout=15):
        self.calls += 1
        return asyncio.run(coro)


class PlanTest(unittest.TestCase):
    def test_tap_plan_and_pixel_mapping(self):
        steps = bridge_mod.plan({'op': 'tap', 'rx': 0.5, 'ry': 0.5, 'hold': 0.2}, 1184, 540)
        self.assertEqual([s['type'] for s in steps], ['touchStart', 'touchEnd'])
        self.assertEqual(steps[0]['points'][0], (592, 270))
        self.assertAlmostEqual(steps[0]['wait'], 0.2, places=3)
        self.assertGreater(steps[-1]['wait'], 0)

    def test_tap_hold_clamped_and_default(self):
        default_steps = bridge_mod.plan({'op': 'tap', 'rx': .5, 'ry': .5}, 1000, 500)
        self.assertAlmostEqual(default_steps[0]['wait'], bridge_mod.TAP_HOLD, places=3)
        long_steps = bridge_mod.plan({'op': 'tap', 'rx': .5, 'ry': .5, 'hold': 999}, 1000, 500)
        self.assertAlmostEqual(long_steps[0]['wait'], bridge_mod.MAX_HOLD, places=3)

    def test_ratio_clamped(self):
        steps = bridge_mod.plan({'op': 'tap', 'rx': 2, 'ry': -1}, 1184, 540)
        self.assertEqual(steps[0]['points'][0], (1183, 0))

    def test_down_move_up(self):
        self.assertEqual(bridge_mod.plan({'op': 'down', 'rx': .2, 'ry': .2}, 100, 100)[0]['type'],
                         'touchStart')
        move = bridge_mod.plan({'op': 'move', 'rx': .8, 'ry': .8}, 100, 100)
        self.assertEqual(move[0]['type'], 'touchMove')
        self.assertEqual(move[0]['points'][0], (79, 79))
        self.assertEqual(bridge_mod.plan({'op': 'up'}, 100, 100)[0]['type'], 'touchEnd')

    def test_drag_step_count_and_endpoints(self):
        steps = bridge_mod.plan({'op': 'drag', 'rx': 0, 'ry': 0, 'rx1': 1, 'ry1': 0, 'steps': 4},
                                101, 101)
        self.assertEqual([s['type'] for s in steps],
                         ['touchStart'] + ['touchMove'] * 4 + ['touchEnd'])
        self.assertEqual(steps[0]['points'][0], (0, 0))
        self.assertEqual(steps[-2]['points'][0], (100, 0))

    def test_drag_steps_bounded(self):
        many = bridge_mod.plan({'op': 'drag', 'rx': 0, 'ry': 0, 'rx1': 1, 'ry1': 1,
                                'steps': 10 ** 6}, 10, 10)
        self.assertEqual(sum(1 for s in many if s['type'] == 'touchMove'),
                         bridge_mod.MAX_STEPS)

    def test_unknown_and_empty_op(self):
        with self.assertRaises(ValueError):
            bridge_mod.plan({'op': 'synthesizeTapGesture'}, 100, 100)
        with self.assertRaises(ValueError):
            bridge_mod.plan({}, 100, 100)

    def test_bad_number_raises(self):
        with self.assertRaises(ValueError):
            bridge_mod.plan({'op': 'tap', 'rx': 'left', 'ry': 0.5}, 100, 100)


class ConfigTest(unittest.TestCase):
    def test_config_keys_default_off(self):
        config_mod = load_from_repo('config.py', '_config_touch_bridge_test')
        option = next(o for o in config_mod.config['global_configs']
                      if getattr(o, 'name', '') == '云游戏')
        self.assertIs(option.default_config['云页面触摸桥'], False)
        self.assertEqual(option.default_config['触摸桥端口'], bridge_mod.DEFAULT_PORT)
        self.assertIn('云页面触摸桥', option.config_description)
        self.assertIn('触摸桥端口', option.config_description)

    def test_enabled_parsing(self):
        self.assertFalse(bridge_mod._enabled({}))
        self.assertFalse(bridge_mod._enabled({'云页面触摸桥': False}))
        self.assertTrue(bridge_mod._enabled({'云页面触摸桥': True}))
        self.assertTrue(bridge_mod._enabled({'云页面触摸桥': 'true'}))

    def test_port_fallback(self):
        self.assertEqual(bridge_mod._port({}), bridge_mod.DEFAULT_PORT)
        self.assertEqual(bridge_mod._port({'触摸桥端口': 9700}), 9700)
        self.assertEqual(bridge_mod._port({'触摸桥端口': 'abc'}), bridge_mod.DEFAULT_PORT)
        self.assertEqual(bridge_mod._port({'触摸桥端口': 70000}), bridge_mod.DEFAULT_PORT)

    def test_ensure_started_off_without_config(self):
        with patch.object(bridge_mod, '_cloud_config', return_value={}):
            self.assertEqual(bridge_mod.ensure_started(FakeCapture())['started'], False)
            self.assertEqual(bridge_mod.ensure_started(None)['enabled'], False)

    def test_ensure_started_respects_port(self):
        capture = FakeCapture()
        with patch.object(bridge_mod, '_cloud_config',
                          return_value={'云页面触摸桥': True, '触摸桥端口': 9701}):
            info = bridge_mod.ensure_started(capture)
        try:
            self.assertTrue(info['started'])
            self.assertTrue(info['url'].startswith('http://127.0.0.1:'))
        finally:
            bridge_mod.stop()
        self.assertFalse(bridge_mod.status()['running'])


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.capture = FakeCapture()
        self.bridge = bridge_mod.CloudTouchBridge(self.capture, port=0)
        self.bridge.start()
        self.addCleanup(self.bridge.stop)

    def _post(self, payload):
        request = urllib.request.Request(self.bridge.endpoint,
                                         data=json.dumps(payload).encode('utf-8'),
                                         headers={'Content-Type': 'application/json'},
                                         method='POST')
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read().decode('utf-8'))

    def test_ping(self):
        reply = self._post({'op': 'ping'})
        self.assertTrue(reply['ok'])
        self.assertEqual(reply['url'], self.bridge.endpoint)

    def test_tap_reaches_cdp(self):
        reply = self._post({'op': 'tap', 'rx': 0.5, 'ry': 0.5, 'hold': 0.05})
        self.assertTrue(reply['ok'])
        self.assertEqual(reply['steps'], 2)
        sent = self.capture.session.sent
        self.assertEqual([m for m, _ in sent], ['Input.dispatchTouchEvent'] * 2)
        self.assertEqual(sent[0][1]['type'], 'touchStart')
        self.assertEqual(sent[0][1]['touchPoints'], [{'x': 592, 'y': 270}])
        self.assertEqual(sent[1][1]['type'], 'touchEnd')

    def test_bad_op_is_400(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._post({'op': 'synthesizeTapGesture'})
        self.assertEqual(ctx.exception.code, 400)
        body = json.loads(ctx.exception.read().decode('utf-8'))
        self.assertFalse(body['ok'])

    def test_unknown_path_is_404(self):
        request = urllib.request.Request(f'http://127.0.0.1:{self.bridge.port}/other',
                                         data=b'{}', method='POST')
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(ctx.exception.code, 404)

    def test_handle_requires_page_size(self):
        self.capture.page.size = (0, 0)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._post({'op': 'tap', 'rx': 0.5, 'ry': 0.5})
        self.assertEqual(ctx.exception.code, 500)
        body = json.loads(ctx.exception.read().decode('utf-8'))
        self.assertFalse(body['ok'])
        self.assertIn('size', body['error'])

    def test_js_op(self):
        reply = self._post({'op': 'js', 'js': 'location.href'})
        self.assertEqual(reply['value'], 'ok')


if __name__ == '__main__':
    unittest.main()
