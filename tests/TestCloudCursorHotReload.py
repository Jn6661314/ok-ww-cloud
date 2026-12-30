# -*- coding: utf-8 -*-
"""「隐藏系统鼠标光标」设置热生效回归测试。

Bug：设置页切换「隐藏系统鼠标光标」只写回配置字典，没有通知当前云游戏页面，
必须重启才生效。修复后走
  ConfigEditor.update_config / ConfigSection.reset_clicked
  -> config_editors.notify_global_config_changed
  -> cloud_input.apply_cursor_setting_hot
  -> BrowserCaptureMethod.apply_hide_cursor + set_pointer_lock_mode
不重载页面立即生效，并在热开启时补注册 context init script。
"""
import importlib.util
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
WORK = os.environ.get('OKWW_WORK', r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
os.chdir(WORK)
sys.path.insert(0, str(WORK))


def load_from_repo(relative, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ci = load_from_repo('src/cloud_input.py', '_cloud_cursor_hot_ci_test')
ce = load_from_repo('ok/ui/qt/tasks/config_editors.py', '_cloud_cursor_hot_ce_test')
bc = load_from_repo('ok/device/capture_methods/browser.py', '_cloud_cursor_hot_bc_test')

# 让 from src import cloud_input / from ok.ui.qt.tasks.config_editors import ...
# 都解析到仓库里的待测版本，而不是运行副本里的旧文件。
import src
src.cloud_input = ci
sys.modules['src.cloud_input'] = ci
sys.modules['ok.ui.qt.tasks.config_editors'] = ce


class CloudInputHotApplyTest(unittest.TestCase):

    def _capture(self, enabled=True):
        cap = Mock()
        cap.apply_hide_cursor.return_value = enabled
        cap.set_pointer_lock_mode.return_value = None
        return cap

    def test_ignores_unrelated_key(self):
        with patch.object(ci, '_browser_capture') as getter:
            self.assertFalse(ci.apply_cursor_setting_hot({'隐藏系统鼠标光标': True}, '其它键'))
            getter.assert_not_called()

    def test_ignores_non_cloud_config(self):
        with patch.object(ci, '_browser_capture') as getter:
            self.assertFalse(ci.apply_cursor_setting_hot({'无关键': 1}, '隐藏系统鼠标光标'))
            getter.assert_not_called()

    def test_no_browser_capture_returns_false(self):
        with patch.object(ci, '_browser_capture', return_value=None):
            self.assertFalse(ci.apply_cursor_setting_hot(
                {'隐藏系统鼠标光标': True}, '隐藏系统鼠标光标'))

    def test_applies_enabled_value_without_writing_config(self):
        cap = self._capture(True)
        with patch.object(ci, '_browser_capture', return_value=cap):
            self.assertTrue(ci.apply_cursor_setting_hot(
                {'隐藏系统鼠标光标': True}, '隐藏系统鼠标光标'))
        cap.apply_hide_cursor.assert_called_once_with(True, persist=False)

    def test_applies_disabled_value_from_global_config(self):
        cap = self._capture(False)
        cfg = {'隐藏系统鼠标光标': False}
        with patch.object(ci, '_browser_capture', return_value=cap), \
                patch.object(ci, '_cloud_config', return_value=cfg):
            self.assertTrue(ci.apply_cursor_setting_hot(cfg, '锁定鼠标模式'))
        cap.apply_hide_cursor.assert_called_once_with(False, persist=False)

    def test_apply_exception_is_swallowed(self):
        cap = self._capture(True)
        cap.apply_hide_cursor.side_effect = RuntimeError('cdp down')
        with patch.object(ci, '_browser_capture', return_value=cap):
            self.assertFalse(ci.apply_cursor_setting_hot(
                {'隐藏系统鼠标光标': True}, '隐藏系统鼠标光标'))


class ConfigEditorHotNotifyTest(unittest.TestCase):

    def test_editor_update_config_notifies_only_cloud_cursor_keys(self):
        editor = ce.ConfigEditor.__new__(ce.ConfigEditor)
        editor.config = {'隐藏系统鼠标光标': True}
        editor.key = '隐藏系统鼠标光标'
        editor.value_changed = Mock()
        with patch.object(ce, 'notify_global_config_changed', return_value=True) as notify, \
                patch.object(ce, 'notify_device_config_changed', return_value=False):
            editor.update_config(False)
        self.assertFalse(editor.config['隐藏系统鼠标光标'])
        notify.assert_called_once_with(editor.config, '隐藏系统鼠标光标')

    def test_notify_delegates_to_cloud_input(self):
        cfg = {'隐藏系统鼠标光标': False}
        with patch.object(ci, 'apply_cursor_setting_hot', return_value=True) as hot:
            self.assertTrue(ce.notify_global_config_changed(cfg, '隐藏系统鼠标光标'))
        hot.assert_called_once_with(cfg, '隐藏系统鼠标光标')

    def test_notify_rejects_task_config_key(self):
        with patch.object(ci, 'apply_cursor_setting_hot') as hot:
            self.assertFalse(ce.notify_global_config_changed({'启用': True}, '启用'))
        hot.assert_not_called()

    def test_notify_handles_import_failure(self):
        with patch.dict(sys.modules, {'src.cloud_input': None}):
            self.assertFalse(ce.notify_global_config_changed(
                {'隐藏系统鼠标光标': True}, '隐藏系统鼠标光标'))


class ConfigSectionResetNotifyTest(unittest.TestCase):

    def test_reset_notifies_cloud_cursor_key(self):
        section_mod = load_from_repo('ok/ui/qt/settings/config_section.py',
                                     '_cloud_cursor_hot_section_test')
        section = section_mod.ConfigSection.__new__(section_mod.ConfigSection)
        section.config = {'隐藏系统鼠标光标': True}
        section.keys = ['隐藏系统鼠标光标']
        section.option = Mock(default_config={'隐藏系统鼠标光标': True})
        section.forms = [Mock()]
        with patch.object(ce, 'notify_global_config_changed', return_value=True) as notify:
            section.reset_clicked()
        notify.assert_called_once_with(section.config, '隐藏系统鼠标光标')


class CaptureApplyHotTest(unittest.TestCase):

    def _capture(self, enabled=True):
        cap = bc.BrowserCaptureMethod.__new__(bc.BrowserCaptureMethod)
        cap.config = {}
        cfg = {'隐藏系统鼠标光标': enabled, '锁定鼠标模式': '真实锁定'}
        cap.global_config = Mock()
        cap.global_config.get_config.return_value = cfg
        cap.browser = Mock()
        cap.page = Mock()
        cap.page.is_closed.return_value = False
        cap.loop = Mock()
        cap.loop.is_running.return_value = True
        cap._hot_result = enabled

        def _run(coro, timeout=15):
            if coro.cr_code.co_name == '_apply':
                coro.close()
                return cap._hot_result
            coro.close()
            return None

        cap.run_in_loop = _run
        cap.set_pointer_lock_mode = Mock()
        return cap

    def test_enable_registers_init_script_and_syncs_pointer_lock(self):
        cap = self._capture(True)
        self.assertTrue(cap.apply_hide_cursor(True, persist=False))
        init_src = cap.browser.add_init_script.call_args.kwargs['script']
        self.assertIn('cursor: none', init_src)
        # 同步指针锁档位，persist=False 不动用户配置
        cap.set_pointer_lock_mode.assert_called_once_with('real', persist=False, timeout=3)

    def test_disable_reverts_style_and_downgrades_real_lock(self):
        cap = self._capture(False)
        self.assertFalse(cap.apply_hide_cursor(False, persist=False))
        cap.browser.add_init_script.assert_not_called()
        # 隐藏开关关掉时 _pointer_lock_mode 必须降级为 off
        cap.set_pointer_lock_mode.assert_called_once_with('off', persist=False, timeout=3)

    def test_no_page_still_syncs_pointer_lock(self):
        cap = self._capture(True)
        cap.page = None
        self.assertIsNone(cap.apply_hide_cursor(True, persist=False))
        cap.set_pointer_lock_mode.assert_called_once_with('real', persist=False, timeout=3)


if __name__ == '__main__':
    unittest.main()
