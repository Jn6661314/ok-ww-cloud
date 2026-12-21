# -*- coding: utf-8 -*-
"""设备切换路径的云输入同步回归测试（不重建 Globals）。

驱动真实的 ``Globals._bind_cloud_input_switch`` 包装入口，验证从浏览器云游戏
切回本机时，沿 ``set_preferred_device`` 重新同步并恢复 OS 光标；包装只安装一次。
"""
import importlib.util
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
WORK = os.environ.get('OKWW_WORK', r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
os.chdir(WORK)
sys.path.insert(0, str(WORK))
sys.path.insert(0, str(ROOT))


def load_from_repo(relative, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cloud_input = load_from_repo('src/cloud_input.py', '_globals_cloud_input')
Globals = load_from_repo('src/globals.py', '_globals_cloud_switch').Globals


class FakeDeviceManager:
    """最小化的框架 DeviceManager 替身。"""

    def __init__(self, preferred):
        self.preferred = preferred
        self.set_preferred_calls = []

    def set_preferred_device(self, imei=None, index=-1):
        self.set_preferred_calls.append((imei, index))
        if imei is not None:
            self.preferred = {'device': imei}

    def get_preferred_device(self):
        return self.preferred


class TestGlobalsCloudSwitch(unittest.TestCase):
    def setUp(self):
        self.manager = FakeDeviceManager({'device': 'browser'})
        cloud_input._state['cursor_hidden'] = False
        cloud_input._state['hide_calls'] = 0
        self.fake_user32 = Mock()
        p = patch.object(cloud_input.ctypes, 'windll',
                         types.SimpleNamespace(user32=self.fake_user32), create=True)
        p.start()
        self.addCleanup(p.stop)

    def test_switch_back_from_browser_restores_stale_hidden_cursor(self):
        # 旧版本或外部残留把本进程光标藏过：切设备时要恢复；浏览器设备本身不再隐藏。
        cloud_input._state['cursor_hidden'] = True
        cloud_input._state['hide_calls'] = 2
        Globals._bind_cloud_input_switch(self.manager, cloud_input)
        self.assertTrue(self.manager._cloud_input_switch_bound)

        # 界面经包装后的入口切到本机；同一个 Globals 不重建，只改首选设备。
        self.fake_user32.reset_mock()
        with patch.object(cloud_input, '_cursor_visible', side_effect=[True]):
            self.manager.set_preferred_device(imei='windows')

        self.assertEqual([('windows', -1)], self.manager.set_preferred_calls)
        self.assertFalse(cloud_input._state['cursor_hidden'])
        self.assertEqual(0, cloud_input._state['hide_calls'])
        # 恢复精确撤销之前两次 ShowCursor(False)。
        self.assertEqual(2, self.fake_user32.ShowCursor.call_count)
        self.fake_user32.ShowCursor.assert_called_with(True)

    def test_switch_to_browser_never_hides_os_cursor(self):
        self.fake_user32.reset_mock()
        with patch.object(cloud_input, '_cursor_visible', side_effect=[True, True, True, False]):
            self.manager.set_preferred_device(imei='browser')
        self.assertFalse(cloud_input._state['cursor_hidden'])
        self.assertEqual(0, self.fake_user32.ShowCursor.call_count)

    def test_wrapper_installed_only_once(self):
        Globals._bind_cloud_input_switch(self.manager, cloud_input)
        first_wrapper = self.manager.set_preferred_device
        # 再次绑定不得二次替换包装。
        Globals._bind_cloud_input_switch(self.manager, cloud_input)
        self.assertIs(first_wrapper, self.manager.set_preferred_device)

    def test_missing_device_manager_leaves_unbound(self):
        Globals._bind_cloud_input_switch(None, cloud_input)
        self.assertFalse(hasattr(self.manager, '_cloud_input_switch_bound'))

    def test_apply_cloud_compat_binds_and_syncs(self):
        """_apply_cloud_compat 是静态方法: 不能再用 self 调用绑定入口(否则 NameError 被吞)。

        回归: 启动时云输入绑定/同步整段被 NameError 跳过, 浏览器设备光标隐藏没生效。
        """
        from ok import og
        import src.cloud_compat as cc
        # 让方法内 ``from src import cloud_input`` 取到本测试加载的仓库副本。
        sys.modules['src.cloud_input'] = cloud_input
        manager = FakeDeviceManager({'device': 'browser'})
        orig_dm = getattr(og, 'device_manager', None)
        og.device_manager = manager
        try:
            with patch.object(cc, 'apply_resolution'), patch.object(cc, 'relax_resolution'), \
                    patch.object(cloud_input, 'sync_for_device', return_value={}) as sync:
                Globals._apply_cloud_compat()
        finally:
            og.device_manager = orig_dm
        self.assertTrue(manager._cloud_input_switch_bound)
        sync.assert_called_once_with(manager.get_preferred_device())


if __name__ == '__main__':
    unittest.main()
