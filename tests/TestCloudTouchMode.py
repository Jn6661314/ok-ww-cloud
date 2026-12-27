# -*- coding: utf-8 -*-
"""云页面触摸模式(启动期 UA / 触摸模拟)单测。

云·鸣潮的手机端页面只在"安卓 UA + 触摸设备"下绑 touch 事件; 桌面方式打开时
点画面只会被重新加指针锁。这一层必须在 goto 之前落档, 否则页面脚本已经按鼠标
分支初始化, 事后再开触摸也没用。

覆盖:
  1. 云游戏配置项「云页面触摸模式」默认关、有说明、在输入与视角分组
  2. launch_persistent_context 的触摸参数(UA / 移动端视口 / has_touch)
  3. goto 之前发出的三条 CDP 命令与顺序(触摸 -> 关闭鼠标模拟 -> 移动端视口)
  4. 源码里触摸落档确实排在 goto 之前(顺序回归)
"""
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = os.environ.get('OKWW_WORK', r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
os.chdir(WORK)
sys.path.insert(0, str(WORK))
sys.path.append(str(ROOT))

from ok.device.capture_methods import browser as browser_mod  # noqa: E402
import importlib.util  # noqa: E402


def load_from_repo(relative, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TouchConfigTest(unittest.TestCase):
    def test_config_key_default_off(self):
        config_mod = load_from_repo('config.py', '_config_touch_mode_test')
        option = next(o for o in config_mod.config['global_configs']
                      if getattr(o, 'name', '') == '云游戏')
        self.assertIs(option.default_config['云页面触摸模式'], False)
        self.assertIn('云页面触摸模式', option.config_description)
        self.assertEqual(option.config_type['云页面触摸模式']['group'], '输入与视角')
        # 触摸模式与桥分开开关, 但默认都关, 老用户升级后行为不变
        self.assertIs(option.default_config['云页面触摸桥'], False)

    def test_browser_module_key_matches_config(self):
        self.assertEqual(browser_mod._CLOUD_TOUCH_MODE_KEY, '云页面触摸模式')


class TouchLaunchOptionsTest(unittest.TestCase):
    def test_launch_options(self):
        options = browser_mod.touch_launch_options(1184, 540)
        self.assertIn('Android', options['user_agent'])
        self.assertIn('Mobile', options['user_agent'])
        self.assertNotIn('Windows NT', options['user_agent'])
        self.assertEqual(options['viewport'], {'width': 1184, 'height': 540})
        self.assertEqual(options['device_scale_factor'], 1)
        self.assertIs(options['is_mobile'], True)
        self.assertIs(options['has_touch'], True)

    def test_emulation_command_order(self):
        commands = browser_mod.touch_emulation_commands(1184, 540)
        self.assertEqual([method for method, _ in commands],
                         ['Emulation.setTouchEmulationEnabled',
                          'Emulation.setEmitTouchEventsForMouse',
                          'Emulation.setDeviceMetricsOverride'])
        touch = commands[0][1]
        self.assertIs(touch['enabled'], True)
        self.assertGreaterEqual(touch['maxTouchPoints'], 1)
        # 鼠标模拟触摸必须关: 否则真实鼠标拖动也被合成成触摸, 排障会误判
        self.assertIs(commands[1][1]['enabled'], False)
        metrics = commands[2][1]
        self.assertEqual((metrics['width'], metrics['height']), (1184, 540))
        self.assertIs(metrics['mobile'], True)

    def test_emulation_before_navigation_in_source(self):
        """顺序回归: 触摸落档必须早于 goto, 否则页面已按鼠标分支初始化。"""
        source = (ROOT / 'ok/device/capture_methods/browser.py').read_text(encoding='utf-8')
        apply_at = source.index('await self._apply_touch_emulation(')
        goto_at = source.index('await self.page.goto(url')
        self.assertLess(apply_at, goto_at)

    def test_touch_mode_gated_by_cloud_option(self):
        source = (ROOT / 'ok/device/capture_methods/browser.py').read_text(encoding='utf-8')
        self.assertIn("self._cloud_options().get(_CLOUD_TOUCH_MODE_KEY, False)", source)
        # 关闭时沿用原来的 viewport/scale 参数, 不改变鼠标云游戏行为
        self.assertIn("launch_kwargs = {'viewport': {'width': width, 'height': height},", source)


if __name__ == '__main__':
    unittest.main()
