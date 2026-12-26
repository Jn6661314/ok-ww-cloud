# -*- coding: utf-8 -*-
"""战斗期间浏览器按键连发（修「按键掉包」）的离线测试。

覆盖:
1. 配置读取: 默认关闭(1 次)、夹紧范围、脏值回落
2. 作用域: 进入/退出/嵌套/异常退出、plan() 在战斗内外分别给几下
3. 交互层: BrowserInteraction.send_key 在战斗内按次数发、战斗外只发一次、
   连发之间有间隔、策略层异常时退回单发
4. 配置项真的挂到「云游戏」里且默认值正确
"""
import asyncio
import os
import sys
import unittest

WORK = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, WORK)
os.chdir(WORK)

from src import browser_key_repeat as kr  # noqa: E402


class SettingsTest(unittest.TestCase):
    def tearDown(self):
        kr.reset()

    def test_defaults(self):
        self.assertEqual(kr.settings({}), (kr.DEFAULT_COUNT, kr.DEFAULT_GAP_MS))
        self.assertEqual(kr.settings({'战斗按键重复次数': 3, '战斗按键重复间隔(毫秒)': 45}), (3, 45))

    def test_clamped(self):
        self.assertEqual(kr.settings({'战斗按键重复次数': 99})[0], kr.MAX_COUNT)
        self.assertEqual(kr.settings({'战斗按键重复次数': 0})[0], kr.MIN_COUNT)
        self.assertEqual(kr.settings({'战斗按键重复次数': -3})[0], kr.MIN_COUNT)
        self.assertEqual(kr.settings({'战斗按键重复间隔(毫秒)': 1})[1], kr.MIN_GAP_MS)
        self.assertEqual(kr.settings({'战斗按键重复间隔(毫秒)': 9999})[1], kr.MAX_GAP_MS)

    def test_dirty_values_fall_back(self):
        self.assertEqual(kr.settings({'战斗按键重复次数': 'abc', '战斗按键重复间隔(毫秒)': None}),
                         (kr.DEFAULT_COUNT, kr.DEFAULT_GAP_MS))
        # 配置被写成字符串数字(配置文件手改)也要能用
        self.assertEqual(kr.settings({'战斗按键重复次数': '3'})[0], 3)
        self.assertEqual(kr.settings(None if False else [])[0], kr.DEFAULT_COUNT)

    def test_missing_global_config_is_safe(self):
        # og.executor 不可用时 settings() 回落到默认值, 不能抛
        self.assertEqual(kr.settings()[0], kr.DEFAULT_COUNT)


class ScopeTest(unittest.TestCase):
    def tearDown(self):
        kr.reset()

    def test_outside_combat_single_press(self):
        kr.reset()
        self.assertFalse(kr.combat_active())
        self.assertEqual(kr.plan({'战斗按键重复次数': 3}), (1, 0.0))

    def test_inside_combat_repeats(self):
        with kr.combat_scope():
            self.assertTrue(kr.combat_active())
            self.assertEqual(kr.plan({'战斗按键重复次数': 3, '战斗按键重复间隔(毫秒)': 40}), (3, 0.04))
        self.assertFalse(kr.combat_active())

    def test_count_one_means_off(self):
        with kr.combat_scope():
            self.assertEqual(kr.plan({'战斗按键重复次数': 1}), (1, 0.0))

    def test_nested_and_exception(self):
        try:
            with kr.combat_scope():
                with kr.combat_scope():
                    raise RuntimeError('boom')
        except RuntimeError:
            pass
        self.assertFalse(kr.combat_active())

    def test_exit_never_negative(self):
        kr.exit_combat()
        kr.exit_combat()
        self.assertFalse(kr.combat_active())
        with kr.combat_scope():
            self.assertTrue(kr.combat_active())

    def test_scoped_decorator(self):
        @kr.combat_scoped
        def fight(config):
            return kr.plan(config)

        self.assertEqual(fight({'战斗按键重复次数': 2}), (2, kr.DEFAULT_GAP_MS / 1000))
        self.assertFalse(kr.combat_active())


class FakeKeyboard:
    def __init__(self):
        self.presses = []

    async def press(self, key, delay=0):
        self.presses.append((key, delay))


class FakePage:
    def __init__(self):
        self.keyboard = FakeKeyboard()


class FakeCapture:
    def __init__(self):
        self.page = FakePage()

    def run_in_loop(self, coro):
        asyncio.run(coro)


class InteractionRepeatTest(unittest.TestCase):
    def setUp(self):
        kr.reset()
        from ok.device.interaction_methods.browser import BrowserInteraction
        self.capture = FakeCapture()
        self.interaction = BrowserInteraction(self.capture)
        self._orig_plan = kr.plan

    def tearDown(self):
        kr.plan = self._orig_plan
        kr.reset()

    def test_single_press_outside_combat(self):
        kr.plan = lambda config=None: (1, 0.0)
        self.interaction.send_key('e', down_time=0.02)
        self.assertEqual(self.capture.page.keyboard.presses, [('e', 20.0)])

    def test_repeats_inside_combat(self):
        kr.plan = lambda config=None: (3, 0.03)
        self.interaction.send_key('e', down_time=0.02)
        self.assertEqual(self.capture.page.keyboard.presses, [('e', 20.0)] * 3)

    def test_key_names_mapped(self):
        kr.plan = lambda config=None: (2, 0.0)
        self.interaction.send_key('esc')
        self.assertEqual([p[0] for p in self.capture.page.keyboard.presses], ['Escape', 'Escape'])

    def test_repeat_gap_slept_between_presses(self):
        slept = []

        async def fake_sleep(seconds):
            slept.append(seconds)

        kr.plan = lambda config=None: (3, 0.05)
        real_sleep = asyncio.sleep
        asyncio.sleep = fake_sleep
        try:
            self.interaction.send_key('q')
        finally:
            asyncio.sleep = real_sleep
        self.assertEqual(slept, [0.05, 0.05])

    def test_plan_failure_falls_back_to_single(self):
        def boom(config=None):
            raise RuntimeError('settings broken')

        kr.plan = boom
        self.interaction.send_key('r')
        self.assertEqual(len(self.capture.page.keyboard.presses), 1)


class ConfigOptionTest(unittest.TestCase):
    """配置与接线只做源码断言：仓库根的 src 是命名空间包，直接 import
    config / task 会拉进运行副本才有的生成模块(text_white_color 等)而失败。"""

    def _read(self, rel):
        with open(os.path.join(WORK, rel), encoding='utf-8') as fh:
            return fh.read()

    def test_option_registered(self):
        src = self._read('config.py')
        self.assertIn("'战斗按键重复次数': 1,", src)
        self.assertIn("'战斗按键重复间隔(毫秒)': 30,", src)
        self.assertIn("'战斗按键重复次数': {'group': '输入与视角'}", src)
        self.assertIn("'战斗按键重复间隔(毫秒)': {'group': '输入与视角'}", src)
        self.assertIn('修「浏览器按键掉包」', src)

    def test_combat_loops_scoped(self):
        """三条独立的战斗循环都要在作用域内（战斗外按键不能被连发）。"""
        self.assertIn('browser_key_repeat.combat_scope()', self._read('src/task/BaseCombatTask.py'))
        self.assertIn('@browser_key_repeat.combat_scoped', self._read('src/task/AutoCombatTask.py'))
        self.assertIn('@browser_key_repeat.combat_scoped', self._read('src/task/WastesTask.py'))


if __name__ == '__main__':
    unittest.main()
