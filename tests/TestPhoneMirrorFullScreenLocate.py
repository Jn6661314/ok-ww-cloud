"""手机投屏「先截全屏再定位」鲁棒性回归测试。

背景:
  NectarLink 投屏窗口的 UI 会改版 —— 工具条颜色/高度、黑边宽度、新增侧边栏
  都不固定。旧的 detect_picture_rect_legacy 依赖 #121212 / 52px / 96px 这些
  具体值, UI 一变就认不出画面区, 识图和点击随之整体偏移。

本测试覆盖新逻辑:
  1. locate_picture_rect 按内容(连通域+手机宽高比)定位, 与工具条样式解耦;
  2. grab_full_screen 能截整屏并返回虚拟屏幕原点;
  3. locate_picture_rect_on_screen 先截全屏再定位(支持限定窗口范围);
  4. screen_rect_to_client_rect 把屏幕坐标换算回客户区帧坐标;
  5. locate_picture_rect_smart 三层兜底与坐标自洽;
  6. 抓屏适配器在首次定位时走全屏优先、稳态不重复截全屏。
"""

import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
os.chdir(WORK)
sys.path.insert(0, WORK)

from src import phone_mirror as pm  # noqa: E402
from ok.device.capture_methods.phone_mirror import PhoneMirrorCaptureMethod  # noqa: E402

# 画面主色(有内容), 工具条/黑边是近黑。
PICTURE_COLOR = (40, 120, 200)


def make_scene(canvas=(1920, 1080), rect=(100, 200, 1500, 690),
               strip_rows=0, strip_color=(18, 18, 18), strip_at='top',
               sidebar=0, noise=False):
    """造一张完整投屏画面: 近黑底 + 一块手机画面 + 可选工具条/侧边栏。"""
    cw, ch = canvas
    frame = np.zeros((ch, cw, 3), dtype=np.uint8)
    x, y, w, h = rect
    frame[y:y + h, x:x + w] = PICTURE_COLOR
    if noise:
        # 给画面加点纹理, 模拟游戏内容(仍属于同一连通域)。
        rng = np.random.RandomState(0)
        patch = rng.randint(-25, 25, (h, w, 3)).astype(np.int16)
        frame[y:y + h, x:x + w] = np.clip(
            frame[y:y + h, x:x + w].astype(np.int16) + patch, 0, 255).astype(np.uint8)
    if strip_rows:
        if strip_at == 'top':
            frame[0:strip_rows] = strip_color
        else:
            frame[ch - strip_rows:ch] = strip_color
    if sidebar:
        frame[:, 0:sidebar] = strip_color
    return frame


class ContentLocateTest(unittest.TestCase):
    """内容定位与投屏 UI 样式解耦。"""

    def assertRectClose(self, got, expected, delta=6, msg=''):
        self.assertIsNotNone(got, f'应定位到画面区, expected={expected} {msg}')
        for g, e in zip(got, expected):
            self.assertAlmostEqual(g, e, delta=delta,
                                   msg=f'{msg} got={got} expected={expected}')

    def test_basic_picture(self):
        frame = make_scene(rect=(100, 200, 1500, 690))
        self.assertRectClose(pm.locate_picture_rect(frame), (100, 200, 1500, 690))

    def test_strip_color_and_height_change(self):
        """工具条换色、从 52px 变 96px, 仍能定位。"""
        for color, rows in (((18, 18, 18), 52), ((35, 35, 40), 96),
                            ((25, 25, 25), 80)):
            frame = make_scene(rect=(100, 200, 1500, 690),
                               strip_rows=rows, strip_color=color, strip_at='top')
            self.assertRectClose(pm.locate_picture_rect(frame), (100, 200, 1500, 690),
                                 msg=f'strip={color}/{rows}')

    def test_bottom_strip_and_sidebar(self):
        """工具条挪到底部、新增侧边栏, 仍能定位。"""
        frame = make_scene(rect=(220, 120, 1500, 690),
                           strip_rows=96, strip_at='bottom', sidebar=60)
        self.assertRectClose(pm.locate_picture_rect(frame), (220, 120, 1500, 690))

    def test_textured_game_scene(self):
        """游戏画面有纹理/暗区时, 闭运算仍能连成一整块。"""
        frame = make_scene(rect=(100, 200, 1500, 690), noise=True)
        self.assertRectClose(pm.locate_picture_rect(frame), (100, 200, 1500, 690), delta=10)

    def test_portrait_picture(self):
        """竖屏手机画面(比例 ~0.46)也能定位。"""
        frame = make_scene(canvas=(900, 1600), rect=(135, 96, 630, 1370), noise=True)
        self.assertRectClose(pm.locate_picture_rect(frame), (135, 96, 630, 1370), delta=10)

    def test_black_frame_returns_none(self):
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        self.assertIsNone(pm.locate_picture_rect(frame))

    def test_no_strip_still_works(self):
        """没有工具条(整窗就是画面)也能定位。"""
        # 用真实手机横屏比例(≈2.16)，16:9 不在内容定位器的手机比例筛选范围内。
        frame = make_scene(canvas=(1920, 889), rect=(0, 0, 1920, 889))
        self.assertRectClose(pm.locate_picture_rect(frame), (0, 0, 1920, 889), delta=4)


class FullScreenLocateTest(unittest.TestCase):
    """截全屏 + 屏幕定位 + 坐标换算。"""

    def test_grab_full_screen_uses_all_screens_and_origin(self):
        fake_img = SimpleNamespace()
        with patch('PIL.ImageGrab.grab', return_value=fake_img) as grab, \
             patch('win32api.GetSystemMetrics', side_effect=[-1920, -100]):
            with patch.object(pm.np, 'asarray', return_value=np.zeros((10, 20, 3), dtype=np.uint8)):
                frame, ox, oy = pm.grab_full_screen()
        grab.assert_called_once_with(all_screens=True)
        self.assertEqual((ox, oy), (-1920, -100))

    def test_locate_on_screen_returns_absolute_rect(self):
        # 整屏 2000x1200, 投屏窗口在 (300,150) 处 1500x900, 画面在窗口内 (50,80)。
        screen = np.zeros((1200, 2000, 3), dtype=np.uint8)
        screen[150 + 80:150 + 80 + 700, 300 + 50:300 + 50 + 1400] = PICTURE_COLOR
        grab = lambda: screen
        rect, origin = pm.locate_picture_rect_on_screen(
            window_rect=(300, 150, 1500, 900), grab=grab)
        self.assertIsNotNone(rect)
        self.assertAlmostEqual(rect[0], 350, delta=8)
        self.assertAlmostEqual(rect[1], 230, delta=8)
        self.assertAlmostEqual(rect[2], 1400, delta=8)
        self.assertAlmostEqual(rect[3], 700, delta=8)
        self.assertEqual(origin, (0, 0))

    def test_screen_rect_to_client_rect(self):
        # 客户区左上角在屏幕 (300,150), 画面在屏幕 (350,230), 应得客户区 (50,80)。
        rect = pm.screen_rect_to_client_rect((350, 230, 1400, 700), 300, 150)
        self.assertEqual(rect, (50, 80, 1400, 700))

    def test_screen_rect_to_client_scaled(self):
        rect = pm.screen_rect_to_client_rect((400, 250, 1000, 500), 300, 150, scale=0.5)
        self.assertEqual(rect, (50, 50, 500, 250))


class SmartLocateTest(unittest.TestCase):
    """三层兜底与适配器接入。"""

    def test_content_fallback_without_fullscreen(self):
        frame = make_scene(rect=(100, 200, 1500, 690), strip_rows=96, strip_color=(35, 35, 40))
        rect = pm.locate_picture_rect_smart(frame, prefer_full_screen=False)
        self.assertIsNotNone(rect)
        self.assertAlmostEqual(rect[0], 100, delta=6)
        self.assertAlmostEqual(rect[1], 200, delta=6)

    def test_fullscreen_first_then_convert(self):
        """全屏定位成功时, 结果应换算回客户区坐标。"""
        client = make_scene(rect=(100, 200, 1500, 690), strip_rows=96, strip_color=(35, 35, 40))
        # 屏幕图: 客户区左上角在 (300,150), 画面在屏幕 (400,350)。
        screen = np.zeros((1200, 2000, 3), dtype=np.uint8)
        screen[350:350 + 690, 400:400 + 1500] = PICTURE_COLOR
        window = SimpleNamespace(x=300, y=150, width=1920, height=1080)
        rect = pm.locate_picture_rect_smart(client, window=window,
                                            prefer_full_screen=True,
                                            grab=lambda: screen)
        self.assertIsNotNone(rect)
        # (400,350) - (300,150) = (100,200)
        self.assertAlmostEqual(rect[0], 100, delta=8)
        self.assertAlmostEqual(rect[1], 200, delta=8)

    def test_fullscreen_failure_falls_back_to_content(self):
        """全屏截图抛异常时, 退回内容定位仍可用。"""
        frame = make_scene(rect=(100, 200, 1500, 690), noise=True)
        def bad_grab():
            raise RuntimeError('screen grab failed')
        rect = pm.locate_picture_rect_smart(frame, window=SimpleNamespace(x=0, y=0, width=1920, height=1080),
                                            prefer_full_screen=True, grab=bad_grab)
        self.assertIsNotNone(rect)
        self.assertAlmostEqual(rect[0], 100, delta=8)

    def test_adapter_first_locate_uses_fullscreen(self):
        """抓屏适配器首次定位走全屏优先。"""
        frame = make_scene(rect=(100, 200, 1500, 690), strip_rows=96, strip_color=(35, 35, 40))
        inner = SimpleNamespace(do_get_frame=lambda: frame,
                                get_abs_cords=lambda x, y: (x, y),
                                connected=lambda: True, clickable=lambda: True,
                                close=lambda: None, get_name=lambda: 'Fake')
        cap = PhoneMirrorCaptureMethod(inner)
        # 适配器是 from src.phone_mirror import ... 直接绑定, 要 patch 适配器模块里的名字。
        import ok.device.capture_methods.phone_mirror as adapter_mod
        with patch.object(adapter_mod, 'locate_picture_rect_smart',
                          wraps=pm.locate_picture_rect_smart) as smart:
            cap.adapt_frame(frame)
            self.assertTrue(smart.called)
            self.assertTrue(smart.call_args.kwargs.get('prefer_full_screen'))

    def test_adapter_steady_frame_does_not_relocate(self):
        """稳态帧(尺寸未变)不重复定位, 更不会每帧截全屏。"""
        frame = make_scene(rect=(100, 200, 1500, 690))
        inner = SimpleNamespace(do_get_frame=lambda: frame,
                                get_abs_cords=lambda x, y: (x, y),
                                connected=lambda: True, clickable=lambda: True,
                                close=lambda: None, get_name=lambda: 'Fake')
        cap = PhoneMirrorCaptureMethod(inner)
        cap.adapt_frame(frame)
        import ok.device.capture_methods.phone_mirror as adapter_mod
        with patch.object(adapter_mod, 'locate_picture_rect_smart') as smart:
            cap.adapt_frame(frame)
            smart.assert_not_called()

    def test_detailed_legacy_still_available(self):
        """旧规则仍可单独调用(排障/对照)。"""
        frame = make_scene(rect=(100, 200, 1500, 690), strip_rows=96,
                           strip_color=(18, 18, 18), strip_at='top')
        rect = pm.detect_picture_rect_legacy(frame)
        self.assertIsNotNone(rect)
        self.assertAlmostEqual(rect[0], 100, delta=6)
        self.assertAlmostEqual(rect[1], 200, delta=6)


if __name__ == '__main__':
    unittest.main()
