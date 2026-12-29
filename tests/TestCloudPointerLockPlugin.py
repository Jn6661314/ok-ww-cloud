# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


"""云鸣潮视角锁插件(适配版) + 三档指针锁运行中切档测试。

原版插件替换 ``FAKE_POINTER_LOCK_JS`` 只做 real/fake 两档; 定制版是三档并自带可逆
桥接。两套 JS 同时存在会互相覆盖, 所以适配版插件不注入 JS, 只调
``BrowserCaptureMethod.set_pointer_lock_mode()`` / ``apply_hide_cursor()``。
"""
import importlib.util
import inspect
import json
import os
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / 'ok_import' / 'ok_cloud_pointer_lock'


def load_from_repo(relative, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bc_mod = load_from_repo('ok/device/capture_methods/browser.py', '_cloud_pl_plugin_bc_test')
PLUGIN_SRC = (PLUGIN / 'CloudPointerLockTask.py').read_text(encoding='utf-8')


class AdapterNoInjectionTest(unittest.TestCase):
    """适配版绝不能再自己刷 prototype / 替换 FAKE_POINTER_LOCK_JS。"""

    def test_does_not_touch_fake_pointer_lock_js(self):
        # 模块文档里会提到原版的做法(说明为什么不用它), 所以只校验可执行代码部分
        import ast
        tree = ast.parse(PLUGIN_SRC)
        code = PLUGIN_SRC
        doc = ast.get_docstring(tree, clean=False)
        if doc:
            code = PLUGIN_SRC.replace(doc, '', 1)
        self.assertNotIn('FAKE_POINTER_LOCK_JS', code)
        self.assertNotIn('REVERSIBLE_POINTER_LOCK_JS', code)
        self.assertNotIn('browser_mod.', code)
        self.assertNotIn('requestPointerLock', code)

    def test_does_not_install_own_updater(self):
        # 自带更新器会把上游两档版本拉回来覆盖适配层
        self.assertFalse((PLUGIN / 'plugin_updater.py').exists())
        self.assertNotIn('install_updater_ui', PLUGIN_SRC)

    def test_calls_custom_capture_api(self):
        self.assertIn('set_pointer_lock_mode', PLUGIN_SRC)
        self.assertIn('apply_hide_cursor', PLUGIN_SRC)
        self.assertIn("_ON_MODE = 'real'", PLUGIN_SRC)
        self.assertIn("_OFF_MODE = 'off'", PLUGIN_SRC)

    def test_manifest_marked_custom(self):
        manifest = json.loads((PLUGIN / 'manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['file_name'], 'ok_cloud_pointer_lock')
        self.assertIn('-custom', manifest['version'])
        self.assertEqual([entry[1] for entry in manifest['tasks']], ['CloudPointerLockTask'])


class BridgeScriptTest(unittest.TestCase):

    def test_bridge_keeps_native_refs(self):
        js = bc_mod.LIVE_POINTER_LOCK_BRIDGE_JS
        # 必须先把原生实现存下来, 否则切到 fake/off 之后就再也回不到 real
        self.assertIn('nativeReq', js)
        self.assertIn('nativeExit', js)
        for mode in ("'real'", "'fake'", "'off'"):
            self.assertIn(mode, js)
        self.assertIn('setMode', js)

    def test_bridge_is_idempotent(self):
        self.assertIn('if (!window.__okPointerLockBridge)', bc_mod.LIVE_POINTER_LOCK_BRIDGE_JS)

    def test_bridge_element_level_cache_corrected(self):
        # 页面可能把 requestPointerLock 缓到 video/canvas 自身
        js = bc_mod.LIVE_POINTER_LOCK_BRIDGE_JS
        self.assertIn('video, canvas', js)
        self.assertIn('elementFn', js)

    def test_init_script_wraps_bridge_with_mode(self):
        script = bc_mod._bridge_init_script('off')
        self.assertIn('apply("off")', script)
        self.assertIn(bc_mod.LIVE_POINTER_LOCK_BRIDGE_JS[:40], script)
        # 非法档位回落到默认, 不能把 None 拼进脚本
        self.assertIn(f'apply("{bc_mod._POINTER_LOCK_DEFAULT}")', bc_mod._bridge_init_script(None))


class LiveSwitchApiTest(unittest.TestCase):

    def _capture(self, mode_text='真实锁定'):
        cap = object.__new__(bc_mod.BrowserCaptureMethod)
        cap.config = {}
        cap.global_config = Mock()
        cap.global_config.get_config.return_value = {'锁定鼠标模式': mode_text,
                                                     '隐藏系统鼠标光标': True}
        cap.page = None
        cap._automation_active = False
        return cap

    def test_methods_exist(self):
        for name in ('set_pointer_lock_mode', 'apply_hide_cursor', '_cloud_config_write'):
            self.assertTrue(callable(getattr(bc_mod.BrowserCaptureMethod, name, None)), name)

    def test_unknown_mode_is_rejected(self):
        self.assertIsNone(self._capture().set_pointer_lock_mode('乱写档位', persist=False))

    def test_chinese_label_accepted(self):
        cap = self._capture()
        writes = []
        cap._cloud_config_write = lambda k, v: writes.append((k, v)) or True
        # 没有活页面: 只写配置并返回 None, 但配置必须落到规范选项名
        self.assertIsNone(cap.set_pointer_lock_mode('绝对坐标'))
        self.assertEqual(writes, [(bc_mod._CLOUD_POINTER_LOCK_KEY, '绝对坐标')])

    def test_no_page_returns_none_without_touching_dom(self):
        cap = self._capture()
        cap._cloud_config_write = lambda k, v: True
        self.assertIsNone(cap.set_pointer_lock_mode('real'))
        self.assertIsNone(cap.apply_hide_cursor(False))

    def test_real_without_hide_cursor_only_warns(self):
        # 显式动作不该被静默吞掉: 只告警, 仍然写配置
        cap = self._capture()
        cap.global_config.get_config.return_value = {'锁定鼠标模式': '绝对坐标',
                                                     '隐藏系统鼠标光标': False}
        writes = []
        cap._cloud_config_write = lambda k, v: writes.append((k, v)) or True
        cap.set_pointer_lock_mode('real')
        self.assertEqual(writes, [(bc_mod._CLOUD_POINTER_LOCK_KEY, '真实锁定')])

    def test_label_map_round_trips(self):
        for internal, label in bc_mod._POINTER_LOCK_LABELS.items():
            self.assertEqual(bc_mod._POINTER_LOCK_MODES[label], internal, label)

    def test_automation_temporarily_uses_absolute_mode(self):
        # 自动任务期间真实锁定会把点击时的 CDP 鼠标移动当成转视角，临时按绝对坐标跑
        cap = self._capture('真实锁定')
        self.assertEqual(cap.effective_pointer_lock_mode(), 'real')
        cap._automation_active = True
        self.assertEqual(cap.effective_pointer_lock_mode(), 'off')
        # 配置档位本身不能被改掉：任务结束后还要恢复真实锁定
        self.assertEqual(cap.global_config.get_config.return_value['锁定鼠标模式'], '真实锁定')
        cap._automation_active = False
        self.assertEqual(cap.effective_pointer_lock_mode(), 'real')

    def test_plugin_expected_mode_follows_automation_override(self):
        spec = importlib.util.spec_from_file_location(
            '_cloud_pl_plugin_mod', PLUGIN / 'CloudPointerLockTask.py')
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        task = object.__new__(mod.CloudPointerLockTask)
        cap = self._capture('真实锁定')
        self.assertEqual(task._expected_mode(cap), 'real')
        cap._automation_active = True
        self.assertEqual(task._expected_mode(cap), 'off')
        # 老 capture 没提供 effective_pointer_lock_mode 时退回插件期望档位
        class OldCapture:
            pass
        task._enabled = True
        self.assertEqual(task._expected_mode(OldCapture()), 'real')


class LaunchUsesBridgeTest(unittest.TestCase):

    def test_launch_registers_bridge_init_script(self):
        src = inspect.getsource(bc_mod.BrowserCaptureMethod._launch_browser_async)
        self.assertIn('_bridge_init_script(pointer_lock_mode)', src)
        # 旧的单向脚本不再进启动路径(它们回不到 real 档)
        self.assertNotIn("add_init_script(script=f'({FAKE_POINTER_LOCK_JS})()')", src)
        self.assertNotIn("add_init_script(script=f'({POINTER_LOCK_OFF_JS})()')", src)

    def test_reused_page_reapplies_bridge(self):
        src = inspect.getsource(bc_mod.BrowserCaptureMethod._launch_browser_async)
        self.assertIn('await self.page.evaluate(LIVE_POINTER_LOCK_BRIDGE_JS, pointer_lock_mode)', src)


if __name__ == '__main__':
    unittest.main()
