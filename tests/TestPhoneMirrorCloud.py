"""云游戏窗口(浏览器)抓屏: 顶部标题栏按几何裁掉, 不做内容识别。

对应实机场景: 云·鸣潮 + 安卓 UA 在 Edge --app 窗口里跑, 帧 = 浏览器自绘标题栏
+ 网页。标题栏是 Chromium 客户端装饰(去不掉), 只能裁。
"""
import unittest

import numpy as np

from ok.device.capture_methods.phone_mirror import PhoneMirrorCaptureMethod


def make_frame(width=400, height=200, bar=30, bar_value=227, content_value=70):
    frame = np.full((height, width, 3), content_value, dtype=np.uint8)
    frame[:bar] = bar_value
    return frame


class TestCloudTitleBar(unittest.TestCase):
    def setUp(self):
        # 只测几何: 绕开 BaseWindowsCaptureMethod 的构造(需要真实窗口)
        self.method = PhoneMirrorCaptureMethod.__new__(PhoneMirrorCaptureMethod)

    def test_crop_title_bar(self):
        rect = self.method._cloud_picture_rect(make_frame())
        self.assertEqual(rect, (0, 30, 400, 170))

    def test_skip_dark_window_frame_rows(self):
        frame = make_frame(bar=34)
        frame[:2] = 40  # 最上面 1~2px 深色窗框
        rect = self.method._cloud_picture_rect(frame)
        self.assertEqual(rect, (0, 34, 400, 166))

    def test_no_bar_means_whole_frame(self):
        # 整幅都是深色游戏画面: 认不出标题栏, 交回常规内容识别
        self.assertIsNone(self.method._cloud_picture_rect(make_frame(bar=0)))

    def test_too_tall_bar_rejected(self):
        # 亮区超过上限(不是标题栏, 可能是过场白屏)时不做裁剪
        frame = make_frame(height=200, bar=120)
        self.assertIsNone(self.method._cloud_picture_rect(frame))

    def test_tiny_frame_rejected(self):
        self.assertIsNone(self.method._cloud_picture_rect(make_frame(width=60, height=60, bar=10)))


if __name__ == '__main__':
    unittest.main()
