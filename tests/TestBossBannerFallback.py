# -*- coding: utf-8 -*-
"""顶部 boss 名字条兜底（战斗判定辅助证据）回归测试。

现场：云鸣潮刷 4cost 时鼠标中键（锁敌）丢包一次 -> has_target 读不到锁定金圈，
红血条又被技能特效/串流压缩盖住 -> 连续 6 秒无敌人 -> 脱战站桩被打死。
兜底只做一件事：顶部名字条还在，就不许因为"这帧没读到血条"提前脱战。
"""
import importlib.util
import os
import sys
import time
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
WORK = os.environ.get('OKWW_WORK', r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
os.chdir(WORK)
sys.path.insert(0, str(WORK))


def load_from_repo(relative, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cc = load_from_repo('src/combat/CombatCheck.py', '_combat_check_boss_banner_test')

W, H = 1920, 1080


class FrameCheck(cc.CombatCheck):
    """把只读 property frame 换成普通类属性，测试里可直接塞合成帧。"""

    frame = None


class WholeFrame:
    """把整帧当作检测框，省掉真实屏幕坐标换算。"""

    def crop_frame(self, frame):
        return frame


def scene(dark=(30, 35, 40)):
    return np.full((H, W, 3), dark, dtype=np.uint8)


def with_boss_name(frame):
    """在顶部中央画一条浅色名字条（模拟 boss 条上的名字）。"""
    frame[20:70, 600:1300] = 245
    frame[30:60, 640:700] = 40      # 字缝，避免整块纯白
    frame[30:60, 760:820] = 40
    frame[30:60, 900:960] = 40
    return frame


def make_check(browser=True, adb=False, frame=None, enabled=True):
    # frame 在 BaseWWTask 上是只读 property（走 executor），测试里用类属性把它盖掉
    check = FrameCheck.__new__(FrameCheck)
    check.frame = frame
    check.is_browser = lambda: browser
    check.is_adb = lambda: adb
    check.box_of_screen = lambda *a, **k: WholeFrame()
    # 开关默认关闭；这里显式给 enabled，避免测试依赖真实「云游戏」配置
    check.boss_banner_enabled = lambda: enabled
    check.logger = cc.logger
    check._boss_banner_checked_at = 0.0
    check._boss_banner_hit = False
    check._boss_banner_since = 0.0
    return check


class TestBossBannerRatio(unittest.TestCase):
    def test_plain_scene_has_no_text(self):
        check = make_check(frame=scene())
        ratio = check.boss_banner_text_ratio()
        self.assertIsNotNone(ratio)
        self.assertLess(ratio, cc.BOSS_BANNER_TEXT_RATIO)

    def test_boss_name_counts_as_text(self):
        check = make_check(frame=with_boss_name(scene()))
        ratio = check.boss_banner_text_ratio()
        self.assertGreaterEqual(ratio, cc.BOSS_BANNER_TEXT_RATIO)

    def test_saturated_health_bar_is_not_text(self):
        # 满屏高饱和红：亮度够但饱和度高，不能算名字文字
        red = np.full((H, W, 3), (40, 40, 200), dtype=np.uint8)
        check = make_check(frame=red)
        ratio = check.boss_banner_text_ratio()
        self.assertLess(ratio, cc.BOSS_BANNER_TEXT_RATIO)

    def test_missing_frame_returns_none(self):
        check = make_check(frame=None)
        self.assertIsNone(check.boss_banner_text_ratio())


class TestBossBannerPresent(unittest.TestCase):
    def test_banner_found_on_cloud(self):
        check = make_check(browser=True, frame=with_boss_name(scene()))
        self.assertTrue(check.boss_banner_present())

    def test_no_banner_on_plain_scene(self):
        check = make_check(browser=True, frame=scene())
        self.assertFalse(check.boss_banner_present())

    def test_pc_is_untouched(self):
        # PC 端有真实锁定图标, 不需要这条兜底, 保持原判据
        check = make_check(browser=False, adb=False, frame=with_boss_name(scene()))
        self.assertFalse(check.boss_banner_present())

    def test_throttle_reuses_last_result(self):
        check = make_check(browser=True, frame=with_boss_name(scene()))
        self.assertTrue(check.boss_banner_present())
        # 2 秒内换成黑屏，仍应返回上一次的结果，不重新算
        check.frame = scene()
        self.assertTrue(check.boss_banner_present())

    def test_hold_capped(self):
        check = make_check(browser=True, frame=with_boss_name(scene()))
        check._boss_banner_since = time.time() - cc.BOSS_BANNER_MAX_HOLD - 1
        self.assertFalse(check.boss_banner_present())

    def test_reset_clears_banner_state(self):
        check = make_check(browser=True, frame=with_boss_name(scene()))
        check.boss_banner_present()
        check.scene = type('S', (), {'set_not_in_combat': lambda self: None})()
        check.cds = {}
        check.out_of_combat_reason = ''
        check.last_break_check_time = 0
        check.in_liberation = False
        check.has_count_down = False
        check.last_out_of_combat_time = 0
        check.has_lavitator = False
        check.can_break = False
        check._f_break_box = None
        check._in_combat = True
        check.skip_combat_check = False
        check.do_reset_to_false()
        self.assertFalse(check._boss_banner_hit)
        self.assertEqual(check._boss_banner_since, 0)


class FakeGlobalConfig:
    def __init__(self, cloud):
        self.cloud = cloud

    def get_config(self, name):
        return self.cloud if name == '云游戏' else {}


class FakeExecutor:
    def __init__(self, cloud):
        self.global_config = FakeGlobalConfig(cloud)


class TestBossBannerSwitch(unittest.TestCase):
    """默认关闭：不打开开关时，名字条在也不参与判定。"""

    def setUp(self):
        from ok import og
        self.og = og
        self._saved = getattr(og, 'executor', None)

    def tearDown(self):
        self.og.executor = self._saved

    def _enabled_with(self, cloud, executor_set=True):
        check = make_check(frame=with_boss_name(scene()))
        # 用真实实现替换掉 make_check 里的桩
        check.boss_banner_enabled = lambda: cc.CombatCheck.boss_banner_enabled(check)
        self.og.executor = FakeExecutor(cloud) if executor_set else None
        return check.boss_banner_enabled()

    def test_switch_off_by_default(self):
        self.assertFalse(self._enabled_with({}))

    def test_switch_on(self):
        self.assertTrue(self._enabled_with({'顶部Boss文字兜底': True}))

    def test_switch_off_explicit(self):
        self.assertFalse(self._enabled_with({'顶部Boss文字兜底': False}))

    def test_no_executor_means_off(self):
        self.assertFalse(self._enabled_with(None, executor_set=False))

    def test_banner_ignored_when_disabled(self):
        check = make_check(browser=True, frame=with_boss_name(scene()), enabled=False)
        self.assertFalse(check.boss_banner_present())


if __name__ == '__main__':
    unittest.main()
