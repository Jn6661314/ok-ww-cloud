import os
import sys
import unittest

import numpy as np

# 与 TestPhoneMirrorRectRetry 一致: ok 包从运行目录加载(仓库里只有部分 vendored 文件)。
WORK = os.environ.get(
    'OKWW_WORK',
    r"F:\WorkBuddy\2026-11-22-11-14-04\_pkg\ok-ww-custom-v1.9.9\data\apps\ok-ww\working")
if not os.path.isdir(WORK):
    WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
os.chdir(WORK)
sys.path.insert(0, WORK)

from ok.device.capture_methods.phone_mirror import (  # noqa: E402
    RECT_RETRY_SECONDS, PhoneMirrorCaptureMethod)


class _StubInner:
    """最小抓屏方法替身: 只提供 do_get_frame / get_name / exit_event。"""

    def __init__(self, frames):
        self.frames = list(frames)

    def do_get_frame(self):
        return self.frames.pop(0) if self.frames else None

    def get_name(self):
        return 'stub'

    def connected(self):
        return True

    def clickable(self):
        return True

    def close(self):
        pass


def _black_frame(width=440, height=200):
    return np.zeros((height, width, 3), dtype=np.uint8)


def _content_frame(width=440, height=200):
    """中间一块满高的手机画面区(比例 2.0, 落在 acceptable() 的 1.91~2.41 内)。"""
    frame = np.zeros((height, width, 3), dtype=np.uint8)
    frame[0:height, 20:420] = (120, 90, 60)
    return frame


class TestDesktopPictureRectRetry(unittest.TestCase):
    """桌面端(NectarLink 窗口)抓屏: 首帧全黑认不出画面区时, 失败结果不能缓存。

    历史故障: adapt_frame 把 rect_key 设成首帧尺寸并把 picture_rect 留成 None,
    只要窗口大小不变就再也不会重新定位 -> 之后所有触点按"整幅"换算, 在手机上
    全部飞到边角(socket 链路早已修好, 桌面端这条一直没修)。
    """

    def setUp(self):
        self.capture = PhoneMirrorCaptureMethod(_StubInner([]), prefer_full_screen=False)

    def test_black_first_frame_does_not_cache_failure(self):
        frame = self.capture.adapt_frame(_black_frame())
        self.assertIsNone(self.capture.picture_rect, '全黑帧不该认出画面区')
        self.assertEqual(frame.shape[:2], (200, 440), '认不出时按整幅返回, 不能崩')
        # 失败不能被当成结论: 同尺寸的下一帧仍然允许重试(受 0.5s 限频)
        self.assertIsNone(self.capture.picture_rect)

    def test_relocates_once_picture_appears(self):
        self.capture.adapt_frame(_black_frame())
        # 重试限频是 0.5s; 测试里把上次尝试时间推远, 模拟"0.5 秒后再来一帧"
        self.capture._rect_retry_at = 0.0 - RECT_RETRY_SECONDS
        frame = self.capture.adapt_frame(_content_frame())
        self.assertIsNotNone(self.capture.picture_rect, '有画面后必须重新定位成功')
        self.assertEqual(self.capture.picture_rect, (20, 0, 400, 200))
        self.assertEqual(frame.shape[0], 1080, '画面区要归一化到模板高度')

    def test_retry_is_rate_limited(self):
        self.capture.adapt_frame(_black_frame())
        attempts = []

        def counting_locate(*args, **kwargs):
            attempts.append(1)
            return None

        import ok.device.capture_methods.phone_mirror as module
        original = module.locate_picture_rect_smart
        module.locate_picture_rect_smart = counting_locate
        try:
            for _ in range(5):
                self.capture.adapt_frame(_black_frame())
        finally:
            module.locate_picture_rect_smart = original
        self.assertEqual(len(attempts), 0, f'距上次尝试不到 {RECT_RETRY_SECONDS}s 不该再全屏定位')

    def test_invalid_rect_is_rejected(self):
        """定位结果越界(把工具条/黑边当画面)必须当失败, 不能拿去换算触点。"""
        import ok.device.capture_methods.phone_mirror as module
        original = module.locate_picture_rect_smart
        module.locate_picture_rect_smart = lambda *a, **k: (0, 0, 5000, 5000)
        try:
            frame = self.capture.adapt_frame(_content_frame())
        finally:
            module.locate_picture_rect_smart = original
        self.assertIsNone(self.capture.picture_rect, '越界矩形必须被拒')
        self.assertEqual(frame.shape[:2], (200, 440))


if __name__ == '__main__':
    unittest.main()
