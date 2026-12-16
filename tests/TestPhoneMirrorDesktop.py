"""NectarLink 桌面投屏窗口必须按手机而不是 PC 操作。

回归点: 设备字典里已经有 phone_mirror=True, 但桌面端走的仍是 PynputInteraction。
TouchMode.is_touch 以前只认 ADB / 内置投屏触点通道, 于是把投屏窗口当 PC:
send_key('esc') 没被改写成键位表的 `, 返回/打开菜单全是 PC 语义。

更关键的是就算改判为触屏, Pynput 发键盘事件在手游里也无效 —— NectarLink
桌面端把按键当 Android 按键注入, 鸣潮只认触点。所以桌面端也要用同一张
phone_mirror_keymap: 命中键位的按键变成投屏窗口里的鼠标点击。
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

CONFIG_DIR = tempfile.mkdtemp(prefix='okww-keymap-desktop-')
_OLD_CONFIG_DIR = os.environ.get('OKWW_CONFIG_DIR')
os.environ['OKWW_CONFIG_DIR'] = CONFIG_DIR
os.environ['OKWW_KEYMAP_NO_SHARED'] = '1'

from ok.device.DeviceManager import DeviceManager  # noqa: E402
from ok.device.interaction import PynputInteraction  # noqa: E402
from ok.device.interaction_methods.phone_mirror_desktop import DesktopPhoneMirrorInteraction  # noqa: E402
from src import phone_mirror_keymap as keymap  # noqa: E402
from src.task.touch_mode import TouchMode  # noqa: E402


def tearDownModule():
    shutil.rmtree(CONFIG_DIR, ignore_errors=True)
    if _OLD_CONFIG_DIR is None:
        os.environ.pop('OKWW_CONFIG_DIR', None)
    else:
        os.environ['OKWW_CONFIG_DIR'] = _OLD_CONFIG_DIR


class FakeCapture:
    """伪装成抓屏适配层: 记录坐标换算, 不真的抓屏。"""

    def __init__(self):
        self.target_height = 1080
        self.abs_calls = []

    def picture_size(self):
        # NectarLink 画面区原始尺寸; 归一化到 1080 高后是 2160x1080。
        return (1000, 500)

    def get_abs_cords(self, x, y):
        self.abs_calls.append((x, y))
        return (x + 10, y + 20)


class FakeWindow:
    def __init__(self, foreground=True):
        self.foreground = foreground
        self.brought_to_front = 0

    def is_foreground(self):
        return self.foreground

    def bring_to_front(self):
        self.brought_to_front += 1
        self.foreground = True


class FakeTask:
    def __init__(self, interaction):
        self.executor = type('Executor', (), {'interaction': interaction})()
        self._interaction = interaction
        self.sent_keys = []

    def is_adb(self):
        return True

    def send_key(self, key, after_sleep=0):
        self.sent_keys.append(key)
        return self._interaction.send_key(key)


class DesktopInteractionTest(unittest.TestCase):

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
        keyboard = patch('pynput.keyboard.Controller')
        self.addCleanup(mouse.stop)
        self.addCleanup(keyboard.stop)
        self.mouse = mouse.start()
        self.keyboard = keyboard.start()

        self.capture = FakeCapture()
        self.window = FakeWindow()
        self.interaction = DesktopPhoneMirrorInteraction(self.capture, self.window)
        # 提窗在单测里由 FakeWindow.bring_to_front 记录，不依赖真实 Win32 前台进程。
        self.interaction._force_foreground = lambda: True

    def tearDown(self):
        path = keymap.keymap_path()
        if os.path.exists(path):
            os.remove(path)

    def test_a_mapped_key_clicks_the_phone_button(self):
        keymap.save({'e': (0.8, 0.65)})
        self.mouse.return_value.position = (100, 100)
        self.assertTrue(self.interaction.send_key('e', down_time=0.01))

        # 比例坐标 -> 归一化帧坐标 -> 抓屏层的屏幕绝对坐标
        self.assertEqual(self.capture.abs_calls, [(1728, 702)])
        # 点击后光标回到用户原来的位置，不抢鼠标。
        self.assertEqual(self.mouse.return_value.position, (100, 100))
        self.mouse.return_value.press.assert_called_once()
        self.mouse.return_value.release.assert_called_once()
        self.keyboard.return_value.press.assert_not_called(), '映射命中后不该再发键盘事件'

    def test_an_unmapped_key_still_uses_the_old_keyboard_path(self):
        # z 没有校准过, 保留原来的远控键盘行为, 不算回归。
        self.interaction.send_key('z', down_time=0.01)
        self.keyboard.return_value.press.assert_called_once_with('z')
        self.assertEqual(self.capture.abs_calls, [])

    def test_back_goes_through_the_keymap_instead_of_esc(self):
        touch = TouchMode(FakeTask(self.interaction))
        self.assertTrue(touch.is_touch)
        self.assertTrue(touch.is_phone_mirror, '桌面端也该用同一张手机键位表')

        touch.back()
        self.assertEqual(touch.task.sent_keys, ['`'], '不能再发 esc 给 PC 语义')
        # ` 默认映射到左上角菜单/返回; 没有校准也能点。
        self.assertEqual(self.capture.abs_calls, [(97, 70)])

    def test_offset_moves_the_mapped_click(self):
        # 校准点整体偏左时调水平偏移, 桌面端点击也必须跟着挪。
        keymap.save({'e': (0.5, 0.5)}, (0.05, 0.0))
        self.assertTrue(self.interaction.send_key('e', down_time=0.01))
        # 归一化帧 2160x1080: x=(0.5+0.05)*2160=1188, y=0.5*1080=540
        self.assertEqual(self.capture.abs_calls, [(1188, 540)])

    def test_it_brings_the_window_forward_before_clicking(self):
        self.window.foreground = False
        keymap.save({'e': (0.8, 0.65)})
        self.assertTrue(self.interaction.send_key('e'))
        self.assertEqual(self.window.brought_to_front, 1)


class DeviceManagerTest(unittest.TestCase):

    def bare_manager(self):
        manager = object.__new__(DeviceManager)
        manager.stream_window_mode = False
        manager.phone_mirror_mode = False
        manager.win_interaction_class = None
        manager.hwnd_window = None
        manager.config = {}
        manager.windows_capture_config = {
            'exe': ['Client-Win64-Shipping.exe'],
            'title': None,
            'hwnd_class': 'UnrealWindow',
            'top_hwnd_class': ['CAgreementDlg'],
        }
        return manager

    def test_phone_window_uses_phone_input(self):
        manager = self.bare_manager()
        self.assertTrue(manager.set_stream_window(r'·\s+NectarLink$', phone=True))
        self.assertIs(manager.win_interaction_class, DesktopPhoneMirrorInteraction)

    def test_other_stream_windows_keep_pynput(self):
        manager = self.bare_manager()
        manager.set_stream_window(r'UU远程', phone=False)
        self.assertIs(manager.win_interaction_class, PynputInteraction)


if __name__ == '__main__':
    unittest.main()
