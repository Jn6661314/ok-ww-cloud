"""投屏画面区: 黑边定位 + 手机比例硬约束。

实机 2026-12-15 刷4C 复现: 客户区 2560x1494(比例 1.714) 被当成"手机画面",
帧被纵向拉伸 1.3 倍, 点击整体下移 —— 日志里 Box 中心 (0.676,0.681) 实际
点到了 (0.699,0.824), 详情面板根本没打开, 于是 wait_click_travel 超时崩。

覆盖:
  1. locate_picture_rect_by_bars: 直接按上下纯黑边切出画面区;
  2. locate_picture_rect_smart: 黑边层优先, 且拒绝"整块客户区"这种错误比例;
  3. acceptable 的比例约束不能放宽(整块客户区必须被拒)。
"""

import importlib.util
import os
import sys
import unittest

import numpy as np

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(WORK)
sys.path.insert(0, WORK)


def _load_repo_module():
    """按路径加载仓库里的 phone_mirror, 不用已部署 working 里的旧副本。"""
    spec = importlib.util.spec_from_file_location(
        'repo_phone_mirror', os.path.join(REPO, 'src', 'phone_mirror.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


phone_mirror = _load_repo_module()


def letterboxed(client=(2560, 1494), picture=(2560, 1152), bar_gray=0):
    """造一帧"上下纯黑边 + 中间手机画面"的客户区画面。"""
    width, height = client
    pw, ph = picture
    frame = np.full((height, width, 3), 40, dtype=np.uint8)
    frame[:0] = bar_gray
    frame[:, :] = bar_gray
    y = (height - ph) // 2
    frame[y:y + ph, 0:pw] = (30, 90, 180)
    return frame


class PictureBarsTest(unittest.TestCase):

    def test_bars_cut_out_picture(self):
        frame = letterboxed()
        rect = phone_mirror.locate_picture_rect_by_bars(frame)
        self.assertIsNotNone(rect)
        x, y, w, h = rect
        self.assertEqual(w, 2560)
        self.assertEqual(h, 1152)
        self.assertGreater(y, 100)  # 171 上下黑边
        self.assertLess(abs(w / h - 2.222), 0.05)

    def test_no_bars_returns_none(self):
        frame = np.full((1494, 2560, 3), 30, dtype=np.uint8)
        self.assertIsNone(phone_mirror.locate_picture_rect_by_bars(frame))

    def test_wrong_aspect_is_rejected(self):
        # 上下黑边包着一块"不像手机"的画面(1.714), 不能当画面区
        frame = letterboxed(picture=(2560, 1494))
        frame[:20] = 0
        frame[-20:] = 0
        self.assertIsNone(phone_mirror.locate_picture_rect_by_bars(frame))

    def test_smart_prefers_bars_and_rejects_full_client(self):
        frame = letterboxed()
        rect = phone_mirror.locate_picture_rect_smart(frame)
        self.assertIsNotNone(rect)
        self.assertEqual(rect[3], 1152)

    def test_smart_rejects_full_client_aspect(self):
        # 没有任何黑边、内容也不像手机: 宁可返回 None(按整幅处理)
        # 也不能返回 (0,0,2560,1494) 这种把画面纵向拉伸的框。
        frame = np.full((1494, 2560, 3), 30, dtype=np.uint8)
        frame[700:760, 1200:1300] = (200, 200, 200)
        self.assertIsNone(phone_mirror.locate_picture_rect_smart(frame))

    def test_tolerance_is_tight_enough(self):
        # 1.714 是"整块客户区"的典型比例, 必须在容差之外
        ratio = 2560 / 1494.0
        nearest = min(abs(ratio - phone_mirror.PHONE_ASPECT_LANDSCAPE),
                      abs(ratio - phone_mirror.PHONE_ASPECT_PORTRAIT))
        self.assertGreater(nearest, phone_mirror.ASPECT_TOLERANCE)


if __name__ == '__main__':
    unittest.main()
