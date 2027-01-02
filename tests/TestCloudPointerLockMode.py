# -*- coding: utf-8 -*-
"""云游戏指针锁三档回归测试。

背景：云鸣潮网页端 SDK（WeLink）在 ``pointerlockchange`` 之后把鼠标坐标算成
「绝对坐标 + 位移累计」。旧版只伪造 DOM 状态（``FAKE_POINTER_LOCK_JS``），
页面以为已锁定但事件坐标仍在变，同一段位移被算两遍，光标越滑越偏、冲出画面。

修复：新增「锁定鼠标模式」三档
  * 真实锁定(默认) —— 放行原生锁定，事件坐标被冻结，平台据此切锁定鼠标、收掉游戏内光标；
  * 绝对坐标       —— 拒绝锁定请求，页面按未锁定处理，坐标就是绝对位置（不锁鼠标时用）；
  * 伪锁定(旧)     —— 保留旧行为用于复现。

覆盖：
  1. 拒绝锁定脚本的内容与幂等性；
  2. 三档映射、缺省、异常兜底、旧 browser 配置降级；
  3. 启动路径按档位选择注入，且不再无条件伪造；
  4. 真实锁定档的鼠标移动按 ≤100px 分步（SDK 单次位移钳 ±127px）。
"""
import importlib.util
import inspect
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
WORK = os.environ.get('OKWW_WORK', r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
os.chdir(WORK)
sys.path.insert(0, str(WORK))


def load_from_repo(relative, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bc_mod = load_from_repo('ok/device/capture_methods/browser.py', '_cloud_pointer_lock_bc_test')
bi_mod = load_from_repo('ok/device/interaction_methods/browser.py', '_cloud_pointer_lock_bi_test')


def make_capture(config=None, global_config=None):
    cap = object.__new__(bc_mod.BrowserCaptureMethod)
    cap.config = {} if config is None else config
    cap.global_config = global_config
    return cap


def make_interaction(lock_mode='off'):
    interaction = object.__new__(bi_mod.BrowserInteraction)
    capture = Mock()
    capture._pointer_lock_mode = Mock(return_value=lock_mode)
    interaction.capture = capture
    interaction._last_point = (0, 0)
    return interaction


class PointerLockOffJsTest(unittest.TestCase):

    def test_rejects_lock_and_reports_unlocked(self):
        js = bc_mod.POINTER_LOCK_OFF_JS
        # 拒绝锁定请求：Promise.reject，页面 SDK 的 catch 只 warn，不会丢点击
        self.assertIn('Promise.reject', js)
        self.assertIn('requestPointerLock', js)
        # 始终报告"未锁定"，SDK 才会走纯绝对坐标分支
        self.assertIn('pointerLockElement', js)
        # 页面可能把原生函数缓存到元素自身
        self.assertIn('video', js)
        self.assertIn('canvas', js)

    def test_is_idempotent(self):
        js = bc_mod.POINTER_LOCK_OFF_JS
        self.assertIn('__okPointerLockOff', js)
        self.assertIn('if (window.__okPointerLockOff)', js)


class ModeMappingTest(unittest.TestCase):

    def test_default_off_without_config(self):
        # 读不到配置时按关闭处理: 不锁鼠标也不注入隐藏样式, 光标可见。
        self.assertEqual(make_capture()._pointer_lock_mode(), 'off')

    def test_hide_cursor_on_uses_real_lock(self):
        # 「隐藏系统鼠标光标」采用云鸣潮真实鼠标锁插件逻辑: 用原生真实指针锁隐藏。
        cap = make_capture(global_config=Mock())
        cap.global_config.get_config.return_value = {'隐藏系统鼠标光标': True}
        self.assertEqual(cap._pointer_lock_mode(), 'real')

    def test_explicit_modes(self):
        cases = [('绝对坐标', 'off'), ('真实锁定', 'real'), ('真实锁定(实验)', 'real'),
                 ('伪锁定(旧)', 'fake')]
        for label, expected in cases:
            cap = make_capture(global_config=Mock())
            cap.global_config.get_config.return_value = {'锁定鼠标模式': label,
                                                         '隐藏系统鼠标光标': True}
            self.assertEqual(cap._pointer_lock_mode(), expected, label)

    def test_real_lock_degrades_when_hide_cursor_off(self):
        # 关掉「隐藏系统鼠标光标」= 用户要看见光标; 统一按绝对坐标执行
        for label in ('真实锁定', '真实锁定(实验)'):
            cap = make_capture(global_config=Mock())
            cap.global_config.get_config.return_value = {'锁定鼠标模式': label,
                                                         '隐藏系统鼠标光标': False}
            self.assertEqual(cap._pointer_lock_mode(), 'off', label)

    def test_hide_cursor_off_forces_off(self):
        for label in ('绝对坐标', '伪锁定(旧)'):
            cap = make_capture(global_config=Mock())
            cap.global_config.get_config.return_value = {'锁定鼠标模式': label,
                                                         '隐藏系统鼠标光标': False}
            self.assertEqual(cap._pointer_lock_mode(), 'off', label)

    def test_unknown_value_falls_back_to_default(self):
        cap = make_capture(global_config=Mock())
        cap.global_config.get_config.return_value = {'锁定鼠标模式': '随便写的',
                                                    '隐藏系统鼠标光标': True}
        self.assertEqual(cap._pointer_lock_mode(), bc_mod._POINTER_LOCK_DEFAULT)

    def test_read_error_falls_back_to_safe_side(self):
        # 读配置炸了 = 隐藏开关读不到, 必须落在不锁鼠标的一侧
        cap = make_capture(global_config=Mock())
        cap.global_config.get_config.side_effect = RuntimeError('boom')
        self.assertEqual(cap._pointer_lock_mode(), 'off')
        self.assertEqual(bc_mod._POINTER_LOCK_DEFAULT, 'real')

    def test_default_is_real(self):
        # 隐藏开关开启且没写档位时走真实锁定(插件同款逻辑)
        self.assertEqual(bc_mod._POINTER_LOCK_DEFAULT, 'real')

    def test_legacy_browser_flag_downgrades_fake(self):
        cap = make_capture(config={'fake_pointer_lock': False}, global_config=Mock())
        cap.global_config.get_config.return_value = {'锁定鼠标模式': '伪锁定(旧)',
                                                     '隐藏系统鼠标光标': True}
        self.assertEqual(cap._pointer_lock_mode(), 'off')

    def test_real_mode_ignores_legacy_flag(self):
        for label in ('真实锁定', '真实锁定(实验)'):
            cap = make_capture(config={'fake_pointer_lock': False}, global_config=Mock())
            cap.global_config.get_config.return_value = {'锁定鼠标模式': label,
                                                         '隐藏系统鼠标光标': True}
            self.assertEqual(cap._pointer_lock_mode(), 'real', label)


class LaunchPathTest(unittest.TestCase):

    def test_init_script_is_mode_gated(self):
        # 三档统一走可逆桥接(见 TestCloudPointerLockPlugin): 启动时按配置落档,
        # 旧的单向注入不再进启动路径, 否则切过 fake/off 就回不到 real。
        src = inspect.getsource(bc_mod.BrowserCaptureMethod._launch_browser_async)
        self.assertIn('pointer_lock_mode = self._pointer_lock_mode()', src)
        self.assertIn('_bridge_init_script(pointer_lock_mode)', src)
        # 旧实现是无条件 fake: 修复后不允许再出现
        self.assertNotIn("fake_pointer_lock = self.config.get('fake_pointer_lock', True)", src)

    def test_reused_page_also_follows_mode(self):
        src = inspect.getsource(bc_mod.BrowserCaptureMethod._launch_browser_async)
        self.assertIn('await self.page.evaluate(LIVE_POINTER_LOCK_BRIDGE_JS, pointer_lock_mode)', src)

    def test_launch_clears_legacy_cursor_style_without_css_hide(self):
        # 新逻辑不注入 cursor:none, 但复用页面里旧版本残留的样式要清掉。
        src = inspect.getsource(bc_mod.BrowserCaptureMethod._launch_browser_async)
        self.assertNotIn('add_init_script(script=f\'({HIDE_CURSOR_JS})()\')', src)
        self.assertIn('await self.page.evaluate(REMOVE_CURSOR_JS)', src)


class InteractionStepTest(unittest.TestCase):

    def test_single_step_when_not_real_lock(self):
        for mode in ('off', 'fake'):
            interaction = make_interaction(mode)
            self.assertEqual(interaction._move_steps(1200, 700), 1)

    def test_steps_are_split_in_real_lock(self):
        interaction = make_interaction('real')
        # 首次从 (0,0) 起算: 距离 500 → 5 步
        self.assertEqual(interaction._move_steps(500, 0), 5)
        # 之后按增量算: 再走 250 → 3 步(向上取整)
        self.assertEqual(interaction._move_steps(750, 0), 3)
        # 原地不动不必拆分
        self.assertEqual(interaction._move_steps(750, 0), 1)

    def test_step_size_never_exceeds_sdk_clamp(self):
        interaction = make_interaction('real')
        self.assertLessEqual(bi_mod.BrowserInteraction.LOCK_STEP_MAX, 127)

    def test_click_no_longer_uses_mouse_click(self):
        src = inspect.getsource(bi_mod.BrowserInteraction.click)
        # mouse.click 不接受 steps, 真实锁定档会因位移被钳而点偏
        self.assertNotIn('mouse.click(', src)
        self.assertIn('steps=steps', src)

    def test_move_and_scroll_pass_steps(self):
        for name in ('move', 'scroll', 'mouse_down'):
            src = inspect.getsource(getattr(bi_mod.BrowserInteraction, name))
            self.assertIn('steps=steps', src, name)


if __name__ == '__main__':
    unittest.main()
