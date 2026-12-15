import os
import sys
import unittest

import numpy as np

# 与 TestPhoneMirrorEngine 一致: ok 包从运行目录加载(仓库里只有部分 vendored 文件)。
WORK = os.environ.get(
    'OKWW_WORK',
    r"F:\WorkBuddy\2026-11-22-11-14-04\_pkg\ok-ww-custom-v1.9.9\data\apps\ok-ww\working")
if not os.path.isdir(WORK):
    WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
os.chdir(WORK)
sys.path.insert(0, WORK)

from ok.device.capture_methods.phone_mirror_socket import (  # noqa: E402
    PhoneMirrorSocketCaptureMethod)


def _black_frame(width=400, height=180):
    return np.zeros((height, width, 3), dtype=np.uint8)


def _content_frame(width=400, height=180):
    frame = np.zeros((height, width, 3), dtype=np.uint8)
    frame[0:height, 40:360] = (120, 90, 60)
    return frame


class TestPictureRectRetry(unittest.TestCase):
    """投屏窗口刚打开时第一帧是全黑, 定位失败不能让 picture_rect 永久停留在 None。"""

    def setUp(self):
        self.capture = PhoneMirrorSocketCaptureMethod(1)
        self.capture._raw_size = (400, 180)

    def test_failed_locate_is_retried_on_the_next_frame(self):
        self.capture.adapt_frame(_black_frame())
        self.assertIsNone(self.capture.picture_rect, '全黑帧不该认出画面区')
        self.assertIsNone(self.capture.rect_key, '失败结果不能被缓存')
        self.capture._rect_retry_at = 0.0
        frame = self.capture.adapt_frame(_content_frame())
        self.assertIsNotNone(self.capture.picture_rect, '有画面后必须重新定位成功')
        self.assertEqual(self.capture.picture_rect, (40, 0, 320, 180))
        self.assertEqual(frame.shape[0], 1080)

    def test_touch_ratio_uses_picture_rect(self):
        self.capture.adapt_frame(_black_frame())
        self.capture._rect_retry_at = 0.0
        self.capture.adapt_frame(_content_frame())
        point = self.capture.normalize_point(960, 540)
        self.assertAlmostEqual(point[0], (40 + 320 / 2) / 400, places=3)
        self.assertAlmostEqual(point[1], 0.5, places=3)


if __name__ == '__main__':
    unittest.main()
