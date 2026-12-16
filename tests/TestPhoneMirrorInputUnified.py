"""手机投屏输入统一: 长按/技能轴/前后台点击/桌面端常驻设备/第三人图像确认。

覆盖本次五个回归:
  1. 内置引擎 mouse_down/mouse_up 是真正的触点按下/抬起(重击);
  2. 两种投屏通道的 send_key_down/up 会按住已校准键(工坊技能轴);
  3. 桌面端窗口不在前台时, 识图点击也会先提窗(前后台坐标一致);
  4. 桌面端模式不启动内置内核, 桌面端 exe 设备在列表里常驻;
  5. 手机端只显示两个头像时, 点一次键露出第三人并推断当前角色。
"""

import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import PropertyMock, patch

import numpy as np

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
os.chdir(WORK)
sys.path.insert(0, WORK)

CONFIG_DIR = tempfile.mkdtemp(prefix='okww-mirror-input-')
_OLD_CONFIG_DIR = os.environ.get('OKWW_CONFIG_DIR')
os.environ['OKWW_CONFIG_DIR'] = CONFIG_DIR
os.environ['OKWW_KEYMAP_NO_SHARED'] = '1'

from ok.device.interaction_methods.phone_mirror import PhoneMirrorInteraction  # noqa: E402
from ok.device.interaction_methods.phone_mirror_desktop import DesktopPhoneMirrorInteraction  # noqa: E402
from src import phone_mirror_keymap as keymap  # noqa: E402
from src.task.BaseWWTask import BaseWWTask  # noqa: E402


def tearDownModule():
    shutil.rmtree(CONFIG_DIR, ignore_errors=True)
    if _OLD_CONFIG_DIR is None:
        os.environ.pop('OKWW_CONFIG_DIR', None)
    else:
        os.environ['OKWW_CONFIG_DIR'] = _OLD_CONFIG_DIR


def reset_keymap():
    path = keymap.keymap_path()
    if os.path.exists(path):
        os.remove(path)
    keymap._cache['mtime'] = None
    keymap._cache['map'] = None
    keymap._cache['offset'] = (0.0, 0.0)


class FakeSocketCapture:
    """内置引擎抓屏: 只记录触点, 不真的连 socket。"""

    def __init__(self):
        self.touches = []
        self.keys = []

    def get_frame(self):
        return np.zeros((1080, 1920, 3), dtype=np.uint8)

    def normalize_point(self, x, y):
        return (x / 1920.0, y / 1080.0)

    def send_touch(self, action, x, y):
        self.touches.append((action, round(x, 5), round(y, 5)))
        return True

    def send_key(self, key):
        self.keys.append(key)
        return True


class EngineInputTest(unittest.TestCase):
    def setUp(self):
        reset_keymap()
        self.capture = FakeSocketCapture()
        self.interaction = PhoneMirrorInteraction(self.capture)

    def tearDown(self):
        reset_keymap()

    def test_mouse_down_up_is_a_real_touch_hold(self):
        self.assertTrue(self.interaction.mouse_down(960, 540))
        self.assertEqual(self.capture.touches[-1][0], 0)  # TOUCH_DOWN
        self.assertEqual(self.capture.touches[-1][1:], (0.5, 0.5))
        self.assertEqual(len(self.capture.touches), 1, '按下时不能顺手抬起')

        self.assertTrue(self.interaction.mouse_up())
        self.assertEqual(self.capture.touches[-1][0], 2)  # TOUCH_UP
        self.assertEqual(len(self.capture.touches), 2)

    def test_mapped_key_down_up_holds_the_same_point(self):
        keymap.save({'e': (0.8, 0.65)})
        self.interaction.send_key_down('e')
        self.interaction.send_key_up('e')
        down, up = self.capture.touches
        self.assertEqual(down[0], 0)
        self.assertEqual(up[0], 2)
        self.assertEqual(down[1:], up[1:], '技能轴按下/抬起必须落在同一个触点')


class FakeDesktopCapture:
    target_height = 1080

    def __init__(self):
        self.abs_calls = []

    def picture_size(self):
        return (1000, 500)

    def get_abs_cords(self, x, y):
        self.abs_calls.append((x, y))
        return (x + 10, y + 20)


class FakeWindow:
    def __init__(self, foreground=False):
        self.foreground = foreground
        self.brought_to_front = 0

    def is_foreground(self):
        return self.foreground

    def bring_to_front(self):
        self.brought_to_front += 1
        self.foreground = True


class DesktopInputTest(unittest.TestCase):
    def setUp(self):
        reset_keymap()
        admin = patch('ok.device.interaction_methods.pynput.is_admin', return_value=True)
        self.addCleanup(admin.stop)
        admin.start()
        mouse = patch('pynput.mouse.Controller')
        keyboard = patch('pynput.keyboard.Controller')
        self.addCleanup(mouse.stop)
        self.addCleanup(keyboard.stop)
        self.mouse = mouse.start()
        keyboard.start()
        self.capture = FakeDesktopCapture()
        self.window = FakeWindow()
        self.interaction = DesktopPhoneMirrorInteraction(self.capture, self.window)
        # 提窗在单测里由 FakeWindow.bring_to_front 记录，不依赖真实 Win32 前台进程。
        self.interaction._force_foreground = lambda: True
        self.time_patch = patch('ok.device.interaction_methods.phone_mirror_desktop.time.sleep')
        self.time_patch.start()
        self.addCleanup(self.time_patch.stop)

    def tearDown(self):
        reset_keymap()

    def test_foreground_and_background_click_use_the_same_coords(self):
        self.interaction.click(100, 200, down_time=0.01)
        first = list(self.capture.abs_calls)
        self.assertEqual(self.window.brought_to_front, 1)

        self.window.foreground = False
        self.interaction.click(100, 200, down_time=0.01)
        self.assertEqual(self.window.brought_to_front, 2)
        self.assertEqual(self.capture.abs_calls[1:], first, '后台点击必须提窗并用同一套坐标')

    def test_mouse_down_up_press_and_release(self):
        self.assertTrue(self.interaction.mouse_down(100, 200))
        self.mouse.return_value.press.assert_called_once()
        self.assertTrue(self.interaction.mouse_up())
        self.mouse.return_value.release.assert_called_once()

    def test_mapped_key_down_up_holds_one_mouse_button(self):
        keymap.save({'e': (0.8, 0.65)})
        self.interaction.send_key_down('e')
        self.interaction.send_key_up('e')
        self.assertEqual(self.mouse.return_value.press.call_count, 1)
        self.assertEqual(self.mouse.return_value.release.call_count, 1)


class TaskRoutingTest(unittest.TestCase):
    def test_mouse_down_uses_phone_mirror_interaction(self):
        task = object.__new__(BaseWWTask)
        task.touch = type('Touch', (), {'is_phone_mirror': True})()
        interaction = type('Interaction', (), {
            'mouse_down': lambda *a, **kw: True,
            'mouse_up': lambda *a, **kw: True,
        })()
        executor = type('Executor', (), {'interaction': interaction})()
        calls = []
        interaction.mouse_down = lambda x, y, name=None, key='left': calls.append((x, y))
        with patch.object(BaseWWTask, 'is_adb', return_value=True), \
                patch.object(BaseWWTask, 'executor', new_callable=PropertyMock,
                             return_value=executor):
            task.mouse_down(123, 456)
        self.assertEqual(calls, [(123, 456)])

    def test_reveal_uses_disappeared_portrait_to_identify_team(self):
        fake = type('Fake', (), {})()
        fake.touch = type('Touch', (), {'is_phone_mirror': True})()
        fake._android_reveal_done = False
        fake._android_team_lock = None
        fake._android_current_index = 0
        fake.android_configured_team = lambda: None
        fake.log_warning = lambda *a: None
        fake.log_debug = lambda *a: None
        fake.log_info = lambda *a: None
        fake._log_android_team_lock = lambda *a: None
        fake.next_frame = lambda: None
        fake.sent = []
        fake.send_key = lambda key, after_sleep=0: fake.sent.append(key)
        before = ('Verina', 'Cartethyia', None)
        after = ('Cartethyia', 'Chisa', None)
        # 第三次读取是同帧复核（不切人），必须和切人后当前角色一致。
        snapshots = iter((before, after, after))
        fake._android_visible_team_portraits = lambda: next(snapshots)
        keymap.save({'1': (0.89, 0.27), '2': (0.90, 0.37)})

        identity = BaseWWTask.android_detect_team_identity_reveal(fake)
        self.assertEqual(identity, ('Cartethyia', 'Chisa', 'Verina'))
        self.assertEqual(fake.sent, ['1'])
        self.assertEqual(fake._android_current_index, 0, '留下来的头像就是切换后的当前角色')
        reset_keymap()


class ModeGuardTest(unittest.TestCase):
    """桌面端模式绝不能启动内置内核。"""

    @classmethod
    def setUpClass(cls):
        import importlib.util
        repo_config = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'config.py')
        spec = importlib.util.spec_from_file_location('_mirror_mode_cfg', repo_config)
        cls.cfg = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.cfg)

    def test_desktop_mode_refuses_engine_buttons(self):
        with patch.object(self.cfg, '_phone_mirror_mode', return_value='桌面端'), \
                patch('src.phone_mirror_engine.get_engine') as engine, \
                patch('src.phone_mirror_preview.show_preview') as preview:
            self.assertFalse(self.cfg._start_phone_mirror_engine())
            self.assertFalse(self.cfg._open_phone_mirror_preview())
            self.assertFalse(self.cfg._open_phone_mirror_pairing())
        engine.assert_not_called()
        preview.assert_not_called()

    def test_engine_mode_still_starts_the_engine(self):
        with patch.object(self.cfg, '_phone_mirror_mode', return_value='内置引擎'), \
                patch('src.phone_mirror_engine.get_engine') as engine:
            engine.return_value.start.return_value = True
            self.assertTrue(self.cfg._start_phone_mirror_engine())
        engine.return_value.start.assert_called_once()


class DesktopDeviceTest(unittest.TestCase):
    """NectarLink 桌面端 exe 设备要像云鸣潮浏览器那样常驻。"""

    def bare_manager(self):
        from ok.device.DeviceManager import DeviceManager
        manager = object.__new__(DeviceManager)
        manager.stream_window_mode = True
        manager.phone_mirror_mode = True
        manager.phone_mirror_engine_mode = False
        manager.phone_mirror_engine = None
        manager.device_dict = {}
        manager.config = {'pc_full_path': 'C:/Program Files/Nectarlink/nectarlink-desktop.exe'}
        manager.windows_capture_config = {
            'exe': None,
            'title': __import__('re').compile(r'\S.*\s+·\s+NectarLink$'),
            'hwnd_class': None,
            'top_hwnd_class': None,
        }
        return manager

    def test_window_not_open_still_keeps_one_stable_device(self):
        manager = self.bare_manager()
        with patch('ok.device.DeviceManager.find_hwnd', return_value=(None, 0, '', 0, 0, 0, 0, [])):
            manager.update_pc_device()
        self.assertEqual(list(manager.device_dict), ['pc_phone_mirror_desktop'])
        self.assertFalse(manager.device_dict['pc_phone_mirror_desktop']['connected'])

        # 窗口出现后 imei 不变, preferred 不会丢。
        with patch('ok.device.DeviceManager.find_hwnd',
                   return_value=('V2408A · NectarLink', 12345,
                                 'C:/Program Files/Nectarlink/nectarlink-desktop.exe',
                                 0, 0, 2177, 980, [])):
            manager.update_pc_device()
        self.assertEqual(list(manager.device_dict), ['pc_phone_mirror_desktop'])
        self.assertTrue(manager.device_dict['pc_phone_mirror_desktop']['connected'])
        # 上次选的还是别处(比如内置引擎)时, 自动把 preferred 指回常驻的桌面端设备。
        with patch.object(manager, 'get_preferred_device',
                          return_value={'device': 'windows', 'imei': 'pc_old'}):
            manager._ensure_preferred_phone_mirror()
        self.assertEqual(manager.config['preferred'], 'pc_phone_mirror_desktop')


if __name__ == '__main__':
    unittest.main()
