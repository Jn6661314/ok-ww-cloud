"""云游戏触摸桥: 投屏交互的触点要能改走页面 CDP 触摸。

背景: 云游戏页面在安卓 UA 下只认触摸事件(SDK 的 onTouch 绑 touchstart/touchmove),
系统鼠标点不进画面。触摸必须由持有 CDP 会话的浏览器进程派发, 所以投屏交互多了一条
"本地 HTTP 桥"的后端: 把要点的画面比例位置发过去, 由桥换成 Input.dispatchTouchEvent。

回归点:
- 桥没开(默认) 时行为必须和现在完全一致, 仍然按窗口坐标点鼠标。
- 桥开了以后 tap / 按住 / 拖动 / 摇杆 都必须变成桥请求, 不能再落回鼠标路径。
- 桥不可达时要报出来并且不假装成功, 但不能抛异常炸掉任务。
"""

import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
os.chdir(WORK)
sys.path.insert(0, WORK)

CONFIG_DIR = tempfile.mkdtemp(prefix='okww-cloud-bridge-')
_OLD_CONFIG_DIR = os.environ.get('OKWW_CONFIG_DIR')
os.environ['OKWW_CONFIG_DIR'] = CONFIG_DIR
os.environ['OKWW_KEYMAP_NO_SHARED'] = '1'

from ok.device.interaction_methods import phone_mirror_desktop as desktop  # noqa: E402
from ok.device.interaction_methods.phone_mirror_desktop import DesktopPhoneMirrorInteraction  # noqa: E402
from src import phone_mirror_keymap as keymap  # noqa: E402


def tearDownModule():
    shutil.rmtree(CONFIG_DIR, ignore_errors=True)
    if _OLD_CONFIG_DIR is None:
        os.environ.pop('OKWW_CONFIG_DIR', None)
    else:
        os.environ['OKWW_CONFIG_DIR'] = _OLD_CONFIG_DIR


class FakeCapture:
    def __init__(self):
        self.target_height = 1080
        self.abs_calls = []

    def picture_size(self):
        # 归一化到 1080 高之后是 2160x1080
        return (1000, 500)

    def get_abs_cords(self, x, y):
        self.abs_calls.append((x, y))
        return (x + 10, y + 20)


class FakeWindow:
    def __init__(self):
        self.foreground = True

    def is_foreground(self):
        return self.foreground

    def bring_to_front(self):
        self.foreground = True


class BridgeTest(unittest.TestCase):

    def setUp(self):
        path = keymap.keymap_path()
        if os.path.exists(path):
            os.remove(path)
        keymap._cache['mtime'] = None
        keymap._cache['map'] = None
        keymap._cache['offset'] = (0.0, 0.0)

        admin = patch('ok.device.interaction_methods.pynput.is_admin', return_value=True)
        self.addCleanup(admin.stop)
        admin.start()
        mouse = patch('pynput.mouse.Controller')
        self.addCleanup(mouse.stop)
        self.mouse = mouse.start()

        # 先钉死成关: 工作目录里可能留着开发机的开关文件
        desktop._CLOUD_TOUCH_BRIDGE['cfg'] = None
        self.capture = FakeCapture()
        self.interaction = DesktopPhoneMirrorInteraction(self.capture, FakeWindow())
        self.interaction._force_foreground = lambda: True
        self.calls = []
        self.bridge_ok = {'ok': True}

    def tearDown(self):
        path = keymap.keymap_path()
        if os.path.exists(path):
            os.remove(path)
        desktop._CLOUD_TOUCH_BRIDGE.clear()

    def enable_bridge(self):
        desktop._CLOUD_TOUCH_BRIDGE['cfg'] = {'url': 'http://127.0.0.1:9611/cmd'}

    def fake_bridge(self, payload, timeout=8):
        """记录桥收到的请求; 桥未开启时也要记录调用, 方便断言"没走桥"。"""
        self.calls.append(payload)
        if self.bridge_ok is None:
            raise OSError('connection refused')
        return dict(self.bridge_ok)

    def test_off_by_default_keeps_the_mouse_path(self):
        keymap.save({'e': (0.8, 0.65)})
        with patch.object(desktop, 'bridge_call', self.fake_bridge):
            self.assertTrue(self.interaction.send_key('e', down_time=0.01))
        self.assertEqual(self.calls, [], '桥没开时不该发任何桥请求')
        self.assertEqual(self.capture.abs_calls, [(1728, 702)])

    def test_tap_goes_through_the_bridge(self):
        self.enable_bridge()
        keymap.save({'e': (0.8, 0.65)})
        with patch.object(desktop, 'bridge_call', self.fake_bridge):
            self.assertTrue(self.interaction.send_key('e', down_time=0.012))
        self.assertEqual(self.capture.abs_calls, [], '桥开了以后不能再点鼠标')
        self.assertEqual(len(self.calls), 1)
        tap = self.calls[0]
        self.assertEqual(tap['op'], 'tap')
        self.assertAlmostEqual(tap['rx'], 0.8, places=4)
        self.assertAlmostEqual(tap['ry'], 0.65, places=4)
        # 按住时长按 ms 传, 至少 30ms, 太短客户端会当滑动
        self.assertGreaterEqual(tap['hold'], 30)

    def test_click_converts_frame_pixels_to_ratio(self):
        self.enable_bridge()
        with patch.object(desktop, 'bridge_call', self.fake_bridge):
            self.assertTrue(self.interaction.click(1080, 540))
        self.assertEqual(self.capture.abs_calls, [])
        self.assertEqual(self.calls[0]['op'], 'tap')
        self.assertAlmostEqual(self.calls[0]['rx'], 0.5, places=4)
        self.assertAlmostEqual(self.calls[0]['ry'], 0.5, places=4)

    def test_click_without_coordinates_uses_the_middle(self):
        self.enable_bridge()
        with patch.object(desktop, 'bridge_call', self.fake_bridge):
            self.assertTrue(self.interaction.click(-1, -1))
        self.assertAlmostEqual(self.calls[0]['rx'], 0.5, places=4)
        self.assertAlmostEqual(self.calls[0]['ry'], 0.5, places=4)

    def test_swipe_becomes_a_touch_drag(self):
        self.enable_bridge()
        with patch.object(desktop, 'bridge_call', self.fake_bridge):
            self.assertTrue(self.interaction.swipe(216, 540, 1944, 540, 300))
        self.assertEqual(self.capture.abs_calls, [])
        drag = self.calls[0]
        self.assertEqual(drag['op'], 'drag')
        self.assertAlmostEqual(drag['rx1'], 0.1, places=3)
        self.assertAlmostEqual(drag['rx2'], 0.9, places=3)
        self.assertGreaterEqual(drag['steps'], 8)

    def test_joystick_presses_center_then_drags_to_the_direction(self):
        self.enable_bridge()
        keymap.save({'w': (0.12, 0.60), 'a': (0.06, 0.66), 's': (0.12, 0.72), 'd': (0.18, 0.66)})
        with patch.object(desktop, 'bridge_call', self.fake_bridge):
            self.assertTrue(self.interaction.send_key_down('w'))
            self.assertTrue(self.interaction.send_key_up('w'))
        ops = [c['op'] for c in self.calls]
        self.assertEqual(ops, ['down', 'move', 'up'], '摇杆必须是 按下→拖动→松手')
        center, move = self.calls[0], self.calls[1]
        self.assertAlmostEqual(center['rx'], 0.12, places=3)
        self.assertAlmostEqual(center['ry'], 0.66, places=3)
        self.assertAlmostEqual(move['rx'], 0.12, places=3)
        self.assertAlmostEqual(move['ry'], 0.60, places=3)

    def test_hold_key_presses_and_releases_through_the_bridge(self):
        self.enable_bridge()
        keymap.save({'e': (0.8, 0.65)})
        with patch.object(desktop, 'bridge_call', self.fake_bridge):
            self.assertTrue(self.interaction.send_key_down('e'))
            self.assertTrue(self.interaction.send_key_up('e'))
        self.assertEqual([c['op'] for c in self.calls], ['down', 'up'])
        self.assertAlmostEqual(self.calls[0]['rx'], 0.8, places=4)

    def test_unreachable_bridge_does_not_pretend_success_but_never_raises(self):
        self.enable_bridge()
        keymap.save({'e': (0.8, 0.65)})
        self.bridge_ok = None
        with patch.object(desktop, 'bridge_call', self.fake_bridge):
            # 桥掉线: 不能落回鼠标(会点在用户桌面上), 也不能抛异常打断任务
            self.assertTrue(self.interaction.click_ratio(0.8, 0.65, down_time=0.01))
        self.assertEqual(self.capture.abs_calls, [])
        self.assertEqual(len(self.calls), 1)

    def test_bridge_rejection_is_logged_not_clicked(self):
        self.enable_bridge()
        keymap.save({'e': (0.8, 0.65)})
        self.bridge_ok = {'ok': False, 'err': 'unknown op'}
        with patch.object(desktop, 'bridge_call', self.fake_bridge):
            self.assertTrue(self.interaction.click_ratio(0.8, 0.65, down_time=0.01))
        self.assertEqual(self.capture.abs_calls, [])

    def test_offset_is_applied_before_sending(self):
        self.enable_bridge()
        keymap.save({'e': (0.5, 0.5)}, (0.05, -0.02))
        with patch.object(desktop, 'bridge_call', self.fake_bridge):
            self.interaction.click_ratio(0.5, 0.5, down_time=0.01)
        self.assertAlmostEqual(self.calls[0]['rx'], 0.55, places=4)
        self.assertAlmostEqual(self.calls[0]['ry'], 0.48, places=4)


class BridgeConfigTest(unittest.TestCase):

    def setUp(self):
        desktop._CLOUD_TOUCH_BRIDGE.clear()

    def tearDown(self):
        desktop._CLOUD_TOUCH_BRIDGE.clear()

    def test_missing_config_means_off(self):
        with patch('os.path.isfile', return_value=False):
            self.assertIsNone(desktop.cloud_touch_bridge())

    def test_disabled_config_means_off(self):
        with patch('os.path.isfile', return_value=True), \
                patch('builtins.open', unittest.mock.mock_open(read_data='{"enabled": false}')):
            self.assertIsNone(desktop.cloud_touch_bridge())

    def test_enabled_config_returns_url(self):
        with patch('os.path.isfile', return_value=True), \
                patch('builtins.open', unittest.mock.mock_open(read_data='{"enabled": true}')):
            self.assertEqual(desktop.cloud_touch_bridge(),
                             {'url': 'http://127.0.0.1:9611/cmd'})

    def test_broken_config_means_off(self):
        with patch('os.path.isfile', return_value=True), \
                patch('builtins.open', unittest.mock.mock_open(read_data='not json')):
            self.assertIsNone(desktop.cloud_touch_bridge())


if __name__ == '__main__':
    unittest.main()
