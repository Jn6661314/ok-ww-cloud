# 大地图取点（P2）离线单测：图像识别 + 平移规划 + 整个取点回路。
# 图片都是现场画的，不依赖实机截图；1:1 平移用假 task 模拟。
import os
import sys
import unittest

import cv2
import numpy as np

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from src.explore.coordinate import parse_coordinate_candidates, parse_coordinate_triple
from src.explore.game_map import MapView
from src.explore.map_click import (
    MAX_IN_PIXELS_PER_UNIT,
    MAX_OUT_PIXELS_PER_UNIT,
    MAX_PAN_STEP,
    MIN_PAN_STEP,
    SAFE_BOX,
    ZOOM_HANDLE_BOTTOM,
    ZOOM_HANDLE_TOP,
    MapClicker,
    MapClickResult,
    find_player_arrow,
    find_zoom_handle,
    in_safe_box,
    name_matches,
    normalize_name,
    pan_to_reach,
    pixels_per_unit_from_handle,
    to_bgr,
)

W, H = 1600, 900


class _Box:
    """OCR 结果的最小替身：ok 的 Box 只需要 name 就能参与比对。"""

    def __init__(self, name):
        self.name = name


def _blank(bgr=True):
    img = np.zeros((H, W, 3), np.uint8)
    img[:] = (60, 50, 40)
    return img


def _draw_arrow(img, cx, cy):
    """画一个亮黄色三角，模拟玩家箭头。"""
    pts = np.array([[cx, cy - 14], [cx - 11, cy + 12], [cx + 11, cy + 12]], np.int32)
    cv2.fillPoly(img, [pts], (0, 255, 255))
    return img


def _draw_handle(img, y, track=(1496, 285, 1524, 595)):
    x_mid = (track[0] + track[2]) // 2
    pts = np.array([[x_mid, y - 7], [x_mid + 11, y], [x_mid, y + 7], [x_mid - 11, y]], np.int32)
    cv2.fillPoly(img, [pts], (250, 250, 250))
    return img


class TestImageHelpers(unittest.TestCase):

    def test_arrow_centroid(self):
        img = _draw_arrow(_blank(), 500, 400)
        arrow = find_player_arrow(img)
        self.assertIsNotNone(arrow)
        self.assertAlmostEqual(arrow[0], 500, delta=2.0)
        self.assertAlmostEqual(arrow[1], 402, delta=3.0)
        self.assertGreater(arrow[2], 60)

    def test_arrow_absent_on_empty_map(self):
        self.assertIsNone(find_player_arrow(_blank()))

    def test_tiny_yellow_speck_ignored(self):
        img = _blank()
        cv2.circle(img, (500, 400), 2, (0, 255, 255), -1)
        self.assertIsNone(find_player_arrow(img))

    def test_arrow_on_right_panel_ignored(self):
        img = _draw_arrow(_blank(), int(W * 0.96), 450)
        self.assertIsNone(find_player_arrow(img))

    def test_handle_position(self):
        for y in (300.0, 377.0, 580.0):
            img = _draw_handle(_blank(), y)
            found = find_zoom_handle(img)
            self.assertIsNotNone(found, y)
            self.assertAlmostEqual(found, y, delta=2.0)

    def test_handle_absent(self):
        self.assertIsNone(find_zoom_handle(_blank()))

    def test_to_bgr_fixes_rgb_frames(self):
        rgb_frame = _draw_arrow(_blank(), 700, 450)[:, :, ::-1].copy()  # 反过来当 RGB
        fixed = to_bgr(rgb_frame)
        arrow = find_player_arrow(fixed)
        self.assertIsNotNone(arrow)
        self.assertAlmostEqual(arrow[0], 700, delta=2.0)

    def test_to_bgr_keeps_bgr_frames(self):
        bgr_frame = _draw_arrow(_blank(), 700, 450)
        fixed = to_bgr(bgr_frame)
        self.assertTrue(np.array_equal(fixed, bgr_frame))

    def test_rejects_non_image(self):
        with self.assertRaises(ValueError):
            to_bgr(np.zeros((10, 10)))


class TestPanPlanning(unittest.TestCase):

    def test_inside_box_needs_no_pan(self):
        self.assertEqual(pan_to_reach(800, 450), (0.0, 0.0))

    def test_right_overflow_pulls_left(self):
        dx, dy = pan_to_reach(SAFE_BOX[2] + 100, 450)
        self.assertAlmostEqual(dx, -100.0)
        self.assertEqual(dy, 0.0)

    def test_left_overflow_pushes_right(self):
        # 超过最小步长的位移按 1:1 给
        dx, _dy = pan_to_reach(SAFE_BOX[0] - 150, 450)
        self.assertAlmostEqual(dx, 150.0)
        # 小位移会被抬到最小步长，避免被游戏当成点击吞掉
        dx, _dy = pan_to_reach(SAFE_BOX[0] - 10, 450)
        self.assertAlmostEqual(dx, MIN_PAN_STEP)

    def test_vertical_overflow(self):
        _dx, dy = pan_to_reach(800, SAFE_BOX[3] + 200)
        self.assertAlmostEqual(dy, -200.0)
        _dx, dy = pan_to_reach(800, SAFE_BOX[1] - 300)
        self.assertAlmostEqual(dy, 300.0)

    def test_single_step_is_clamped(self):
        dx, dy = pan_to_reach(5000, -5000)
        self.assertLessEqual(abs(dx), MAX_PAN_STEP)
        self.assertLessEqual(abs(dy), MAX_PAN_STEP)

    def test_tiny_overflow_is_lifted_to_min_step(self):
        """24px 的拖动会被游戏当成点击吞掉，必须抬到最小步长，且方向不变。"""
        dx, dy = pan_to_reach(800, SAFE_BOX[1] - 24)
        self.assertEqual(dx, 0.0)
        self.assertAlmostEqual(dy, MIN_PAN_STEP)
        dx, _dy = pan_to_reach(SAFE_BOX[2] + 24, 450)
        self.assertAlmostEqual(dx, -MIN_PAN_STEP)

    def test_min_step_never_exceeds_max_step(self):
        # min_step 配得比 max_step 还大时以上限为准，不能一次拖飞
        _dx, dy = pan_to_reach(800, SAFE_BOX[1] - 5, max_step=MAX_PAN_STEP, min_step=1000.0)
        self.assertAlmostEqual(dy, MAX_PAN_STEP)

    def test_min_step_scales_with_viewport(self):
        # 1280x720 时最小步长按 0.8 缩放
        task = FakeTask(width=1280, height=720)
        clicker = MapClicker(task, width=1280, height=720)
        threshold = 90.0
        # 构造一个只超框 10px 的目标：平移量应为 MIN_PAN_STEP*0.8 而不是 10
        px = clicker.safe_box[2] + 10
        dx, _dy = pan_to_reach(px, 450, clicker.safe_box, MAX_PAN_STEP * 0.8, MIN_PAN_STEP * 0.8)
        self.assertAlmostEqual(abs(dx), MIN_PAN_STEP * 0.8)
        self.assertGreater(abs(dx), threshold * 0.8 - 1e-6)

    def test_safe_box_edges(self):
        self.assertTrue(in_safe_box(SAFE_BOX[0], SAFE_BOX[1]))
        self.assertFalse(in_safe_box(SAFE_BOX[0] - 1, 450))
        self.assertFalse(in_safe_box(800, SAFE_BOX[3] + 1))


class FakeTask:
    """假 task：按 1:1 平移模拟地图内容移动，记录所有输入。

    默认帧里画了缩放滑杆——`click_world` 会先确认「这是大地图」再动手，没有滑杆
    的帧会被当成世界画面直接放弃取点（世界里小地图的亮黄箭头不能当真）。
    """

    def __init__(self, arrow=(800.0, 450.0), width=W, height=H, map_visible=True, travel_loads=0):
        self.arrow = list(arrow)
        self.width = width
        self.height = height
        self.map_visible = map_visible
        self.panel_open = False
        self.travel_loads = travel_loads     # 传送后要加载几次 sleep 才回到世界
        self._load_polls = 0
        self.clicks = []
        self.scrolls = []
        self.swipes = []
        self.keys = []
        self.ocr_boxes = None
        self.s = min(width / W, height / H)

    def ocr(self, **_kwargs):
        """只在显式给了 ``ocr_boxes`` 时才有 OCR；默认模拟「环境没有 OCR」。"""
        if self.ocr_boxes is None:
            return []
        return list(self.ocr_boxes)

    def _frame(self):
        img = np.zeros((self.height, self.width, 3), np.uint8)
        img[:] = (60, 50, 40)
        if self.map_visible:
            _draw_arrow(img, self.arrow[0], self.arrow[1])
        else:
            # 世界里：左上角小地图有个亮黄箭头，它不是大地图上的玩家位置
            _draw_arrow(img, 100 * self.s, 100 * self.s)
        if self.panel_open:
            # 详情面板：右侧整块平涂浅灰（真机 1600×900 下均值 ~183）
            s = self.s
            x0, y0, x1, y1 = [int(v * s) for v in (1085, 0, self.width / s, self.height / s)]
            img[y0:min(y1, self.height), x0:min(x1, self.width)] = (185, 184, 183)
        return img

    def next_frame(self):
        img = self._frame()
        if self.map_visible:
            s = self.s
            _draw_handle(img, ZOOM_HANDLE_BOTTOM * s, track=(1496 * s, 285 * s, 1524 * s, 595 * s))
        return img

    def click(self, x, y, **_kwargs):
        self.clicks.append((x, y))
        # 详情面板右上角的关闭位：点它就收面板（面板开着时 m 是无效的）
        if self.panel_open and abs(x - 1505 * self.s) < 12 and abs(y - 48 * self.s) < 12:
            self.panel_open = False
        # 面板底部的「快速旅行」：点了就传走，加载完大地图自动关掉
        if self.map_visible and abs(x - 1332 * self.s) < 20 and abs(y - 838 * self.s) < 20:
            if self.travel_loads:
                self._load_polls = self.travel_loads     # 先播加载，稍后才回世界
            else:
                self.map_visible = False
                self.panel_open = False

    def scroll(self, x, y, count):
        self.scrolls.append((x, y, count))

    def swipe(self, from_x, from_y, to_x, to_y, **_kwargs):
        self.swipes.append((from_x, from_y, to_x, to_y))
        self.arrow[0] += to_x - from_x   # 1:1：内容跟手走
        self.arrow[1] += to_y - from_y

    def send_key(self, key, **_kwargs):
        self.keys.append(key)
        if key == 'm' and not self.panel_open:   # 面板开着时 m 不生效
            self.map_visible = not self.map_visible

    def sleep(self, _seconds):
        if self._load_polls > 0:                     # 加载中：睡够才回到世界
            self._load_polls -= 1
            if self._load_polls == 0:
                self.map_visible = False
                self.panel_open = False
        return None


class TestMapClickerLoop(unittest.TestCase):

    def test_click_when_target_already_visible(self):
        task = FakeTask()
        clicker = MapClicker(task)
        result = clicker.click_world((0.0, 0.0), (0.0, 0.0))
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result.px, 800.0, delta=2.0)
        # 三角图形质心比几何中心低 ~3px（真机箭头同样不对称，实测偏 1~2px）。
        self.assertAlmostEqual(result.py, 450.0, delta=4.0)
        self.assertEqual(len(task.clicks), 1)
        self.assertEqual(result.pans, ())

    def test_pans_then_clicks_near_measured_scale(self):
        # 右侧超出 100px 的目标：先拖回来再点，落点应回到安全框边缘。
        task = FakeTask()
        clicker = MapClicker(task)
        offset = (SAFE_BOX[2] + 100 - 800) / MAX_OUT_PIXELS_PER_UNIT
        result = clicker.click_world((0.0, 0.0), (offset, 0.0))
        self.assertIsNotNone(result)
        self.assertEqual(len(task.clicks), 1)
        self.assertAlmostEqual(result.px, SAFE_BOX[2], delta=3.0)
        self.assertEqual(len(result.pans), 1)
        self.assertLess(result.pans[0][0], 0)

    def test_pan_limit_gives_up_instead_of_clicking_wildly(self):
        task = FakeTask()
        clicker = MapClicker(task)
        far = (8000.0, 0.0)
        result = clicker.click_world((0.0, 0.0), far, max_pans=1)
        self.assertIsNone(result)
        self.assertEqual(task.clicks, [])

    def test_cross_map_target_needs_many_pans_and_still_lands(self):
        """跨图目标（P3-④ 实测 9414 单位）要 10 步平移，旧的 4 步上限到不了。"""
        task = FakeTask()
        clicker = MapClicker(task)
        units = 3400.0 / MAX_OUT_PIXELS_PER_UNIT     # 目标是 3400px 外 → 380px/步 需 9 步
        result = clicker.click_world((0.0, 0.0), (units, 0.0))
        self.assertIsNotNone(result)
        self.assertGreaterEqual(len(result.pans), 8)
        self.assertAlmostEqual(result.px, SAFE_BOX[2], delta=3.0)
        self.assertEqual(len(task.clicks), 1)

    def test_arrow_dragged_out_of_safe_box_still_located(self):
        """箭头被拖到可点区外（贴屏幕边）时 still 要能找到，否则跨图平移会提前丢定位。"""
        task = FakeTask(arrow=(1540.0, 450.0))
        clicker = MapClicker(task)
        view = clicker.locate()
        self.assertIsNotNone(view)
        self.assertAlmostEqual(view.ref_x, 1540.0, delta=8.0)

    def test_stuck_pan_gives_up_instead_of_looping(self):
        """地图已经拖不动（到边界）时立刻收手，不要白拖 12 次。"""
        class StuckTask(FakeTask):
            def swipe(self, from_x, from_y, to_x, to_y, **_kwargs):
                self.swipes.append((from_x, from_y, to_x, to_y))
                # 内容不动：模拟已经拖到地图边缘

        task = StuckTask()
        clicker = MapClicker(task)
        result = clicker.click_world((0.0, 0.0), (4000.0, 0.0))
        self.assertIsNone(result)
        self.assertEqual(task.clicks, [])
        self.assertLessEqual(len(task.swipes), 2)

    def test_no_arrow_means_no_click(self):
        task = FakeTask(arrow=(-100.0, -100.0))  # 画面里没有箭头
        clicker = MapClicker(task)
        self.assertIsNone(clicker.click_world((0.0, 0.0), (10.0, 10.0)))
        self.assertEqual(task.clicks, [])

    def test_scale_follows_viewport(self):
        task = FakeTask(width=1280, height=720)
        clicker = MapClicker(task, width=1280, height=720)
        self.assertAlmostEqual(clicker.pixels_per_unit, MAX_OUT_PIXELS_PER_UNIT * 0.8)
        self.assertAlmostEqual(clicker.safe_box[2], SAFE_BOX[2] * 0.8)

    def test_result_serializes(self):
        payload = MapClickResult(800.123, 450.456, 0.47422, ((0.0, -120.0),)).as_dict()
        self.assertEqual(payload['px'], 800.12)
        self.assertEqual(payload['pans'], [[0.0, -120.0]])


class TestPanelTitleCheck(unittest.TestCase):
    """点完要看面板标题：迷雾里点空白只会弹「自定义标记」，坐标判不出来。"""

    def test_normalize_and_match(self):
        self.assertEqual(normalize_name('遗恨的葬列·波莱莫斯'), '遗恨的葬列波莱莫斯')
        self.assertTrue(name_matches('遗恨的葬列·波莱莫斯', '遗恨的葬列 波莱莫斯'))
        self.assertTrue(name_matches('小型信标', '小型信标 新联邦-旧伊甸-卡文迪什公馆'))
        self.assertFalse(name_matches('小型信标', '自定义标记'))
        self.assertFalse(name_matches('小型信标', None))
        self.assertFalse(name_matches('', '小型信标'))

    def test_verified_true_when_panel_matches(self):
        from tests.TestExploreMapClick import _Box
        task = FakeTask()
        task.ocr_boxes = [_Box('遗恨的葬列·波莱莫斯'), _Box('新联邦-大盐珊瑚泉-原爆点')]
        result = MapClicker(task).click_world((0.0, 0.0), (0.0, 0.0), expect='遗恨的葬列·波莱莫斯')
        self.assertTrue(result.verified)
        self.assertIn('波莱莫斯', result.panel_title)
        self.assertEqual(result.as_dict()['verified'], True)

    def test_verified_false_on_custom_marker(self):
        from tests.TestExploreMapClick import _Box
        task = FakeTask()
        task.ocr_boxes = [_Box('自定义标记')]
        result = MapClicker(task).click_world((0.0, 0.0), (0.0, 0.0), expect='小型信标')
        self.assertIs(result.verified, False)

    def test_verified_none_without_ocr(self):
        task = FakeTask()  # 没有 ocr 方法
        result = MapClicker(task).click_world((0.0, 0.0), (0.0, 0.0), expect='小型信标')
        self.assertIsNone(result.verified)
        self.assertIsNone(result.panel_title)

    def test_ocr_exception_degrades_to_unknown(self):
        task = FakeTask()

        def boom(**_kwargs):
            raise RuntimeError('ocr engine down')

        task.ocr = boom
        result = MapClicker(task).click_world((0.0, 0.0), (0.0, 0.0), expect='小型信标')
        self.assertIsNotNone(result)
        self.assertIsNone(result.verified)


class TestZoomScaleMapping(unittest.TestCase):
    """比例要能由缩放手柄反推：地图会记住上次的缩放，pin 没缩到底时不能仍按最小比例算。"""

    def test_endpoints_match_calibration(self):
        self.assertAlmostEqual(pixels_per_unit_from_handle(ZOOM_HANDLE_TOP),
                               MAX_IN_PIXELS_PER_UNIT, delta=1e-6)
        self.assertAlmostEqual(pixels_per_unit_from_handle(ZOOM_HANDLE_BOTTOM),
                               MAX_OUT_PIXELS_PER_UNIT, delta=1e-6)

    def test_open_sample_within_one_percent(self):
        got = pixels_per_unit_from_handle(376.6)
        self.assertAlmostEqual(got / 1.2602, 1.0, delta=0.01)

    def test_monotonic_and_clamped(self):
        self.assertGreater(pixels_per_unit_from_handle(400.0), pixels_per_unit_from_handle(500.0))
        self.assertAlmostEqual(pixels_per_unit_from_handle(100.0), MAX_IN_PIXELS_PER_UNIT)
        self.assertAlmostEqual(pixels_per_unit_from_handle(900.0), MAX_OUT_PIXELS_PER_UNIT)
        self.assertIsNone(pixels_per_unit_from_handle(None))

    def test_mid_zoom_not_treated_as_bottom(self):
        """回归：pin 卡在 532.8 时旧代码仍按 0.4742 算，390 单位偏了 ~71px，点空。"""
        task = FakeZoomTask(handle=532.8, stuck=True)
        clicker = MapClicker(task)
        handle = clicker.pin_zoom_out()
        self.assertAlmostEqual(clicker.pixels_per_unit,
                               pixels_per_unit_from_handle(handle), delta=1e-6)
        self.assertAlmostEqual(pixels_per_unit_from_handle(handle),
                               pixels_per_unit_from_handle(532.8), delta=0.01)
        result = clicker.click_world((0.0, 0.0), (390.0, 0.0))
        self.assertIsNotNone(result)
        expected = 800.0 + 390.0 * pixels_per_unit_from_handle(handle)
        self.assertAlmostEqual(result.px, expected, delta=3.0)
        # 旧算法会落在这里，差 70 多像素
        self.assertGreater(abs(result.px - (800.0 + 390.0 * MAX_OUT_PIXELS_PER_UNIT)), 60.0)

    def test_pin_reaches_bottom(self):
        task = FakeZoomTask(handle=376.6)
        clicker = MapClicker(task)
        handle = clicker.pin_zoom_out()
        self.assertIsNotNone(handle)
        self.assertGreaterEqual(handle, ZOOM_HANDLE_BOTTOM - 8.0)
        self.assertAlmostEqual(clicker.pixels_per_unit, MAX_OUT_PIXELS_PER_UNIT, delta=1e-6)

    def test_click_world_syncs_scale_without_pin(self):
        task = FakeZoomTask(handle=376.6, stuck=True)
        clicker = MapClicker(task)
        result = clicker.click_world((0.0, 0.0), (100.0, 0.0))
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result.px, 800.0 + 100.0 * 1.2602, delta=6.0)


class FakeZoomTask(FakeTask):
    """带缩放滑杆的假 task：scroll(负) 让手柄往下走，``stuck`` 模拟滚不动。"""

    def __init__(self, handle=376.6, stuck=False, **kwargs):
        super().__init__(**kwargs)
        self.handle = float(handle)
        self.stuck = stuck

    def scroll(self, x, y, count):
        self.scrolls.append((x, y, count))
        if self.stuck:
            return
        self.handle = min(ZOOM_HANDLE_BOTTOM, self.handle + (-count) * 32.0)

    def next_frame(self):
        img = FakeTask._frame(self)
        if self.map_visible:
            s = self.s
            _draw_handle(img, self.handle * s, track=(1496 * s, 285 * s, 1524 * s, 595 * s))
        return img


class TestMapOpenGuard(unittest.TestCase):
    """``m`` 是开关：不能盲按，也不要在世界画面里滑屏。"""

    def test_world_frame_is_not_map(self):
        task = FakeTask(map_visible=False)
        clicker = MapClicker(task)
        self.assertFalse(clicker.map_open())

    def test_click_world_refuses_in_world(self):
        task = FakeTask(map_visible=False)
        clicker = MapClicker(task)
        self.assertIsNone(clicker.click_world((0.0, 0.0), (10.0, 0.0)))
        self.assertEqual(task.clicks, [])
        self.assertEqual(task.swipes, [])

    def test_minimap_arrow_ignored_in_world(self):
        """世界里左上角小地图的亮黄箭头不能被当成玩家位置。"""
        task = FakeTask(map_visible=False)
        self.assertIsNone(MapClicker(task).locate())

    def test_open_does_not_toggle_when_already_open(self):
        task = FakeTask(map_visible=True)
        clicker = MapClicker(task)
        self.assertTrue(clicker.open())
        self.assertEqual(task.keys, [])

    def test_open_presses_m_when_closed(self):
        task = FakeTask(map_visible=False)
        clicker = MapClicker(task)
        self.assertTrue(clicker.open())
        self.assertEqual(task.keys, ['m'])
        self.assertTrue(task.map_visible)

    def test_close_noop_when_world_visible(self):
        task = FakeTask(map_visible=False)
        MapClicker(task).close()
        self.assertEqual(task.keys, [])

    def test_close_dismisses_panel_that_blocks_m(self):
        """实测：点位详情面板弹着时按 m 没反应，要先点面板右上角关闭位再按 m。"""
        task = FakeTask(map_visible=True)
        task.panel_open = True
        clicker = MapClicker(task)
        self.assertTrue(clicker.close())
        self.assertFalse(task.map_visible)
        self.assertEqual(task.keys, ['m'])               # 只按一次，且在收面板之后
        self.assertIn((1505, 48), task.clicks)

    def test_close_respects_viewport_scale(self):
        task = FakeTask(width=1280, height=720)
        task.panel_open = True
        MapClicker(task, width=1280, height=720).close()
        self.assertIn((1204, 38), task.clicks)           # 1505*0.8, 48*0.8 取整


class TestAutoReadPlayer(unittest.TestCase):
    """玩家坐标从 HUD 那行 ``12025,-2934,-568`` OCR 出来，不用人工填。"""

    def test_triple_parsed(self):
        line = parse_coordinate_triple('12025,-2934,-568 2026-12-26 15:47:03+8 HD')
        self.assertEqual((line.x, line.y, line.z), (12025, -2934, -568))

    def test_timestamp_not_mistaken_for_coordinate(self):
        line = parse_coordinate_triple('2026, 09, -12')
        self.assertIsNone(line)  # 日期形，没有逗号三元组成立时退回二元也会被日期挡掉

    def test_falls_back_to_pair(self):
        line = parse_coordinate_triple('12025,-2934')
        self.assertEqual((line.x, line.y), (12025, -2934))
        self.assertIsNone(line.z)

    def test_read_player_from_fake_ocr(self):
        task = FakeTask()
        task.ocr_boxes = [_Box('12025,-2934,-568'), _Box('2026-12-26 15:47:03+8 HD')]
        clicker = MapClicker(task)
        line = clicker.read_player()
        self.assertIsNotNone(line)
        self.assertEqual((line.x, line.y), (12025, -2934))

    def test_ocr_gets_relative_box(self):
        """ok-ww 的 ocr 收 0~1 相对框；喂像素会读空（实机踩过）。"""
        task = FakeTask()
        task.ocr_boxes = [_Box('12025,-2934,-568')]
        clicker = MapClicker(task)
        seen = {}

        def spy(**kwargs):
            seen.update(kwargs)
            return list(task.ocr_boxes)

        task.ocr = spy
        clicker.read_player()
        self.assertGreaterEqual(seen['x'], 0.0)
        self.assertLessEqual(seen['to_x'], 1.0)
        self.assertGreaterEqual(seen['y'], 0.0)
        self.assertLessEqual(seen['to_y'], 1.0)
        self.assertAlmostEqual(seen['y'], 866 / 900, delta=0.01)

    def test_read_player_without_ocr_is_none(self):
        task = FakeTask()
        task.ocr = None
        self.assertIsNone(MapClicker(task).read_player())

    def test_stable_reader_accepts_two_agreeing_reads(self):
        task = FakeTask()
        task.ocr_boxes = [_Box('11334,-3040,28')]
        line = MapClicker(task).read_player_stable()
        self.assertIsNotNone(line)
        self.assertEqual((line.x, line.y), (11334, -3040))

    def test_stable_reader_prefers_candidate_near_reference(self):
        """同一帧里既有一整行、也有一行丢字的读数时，按参照点挑对的那个。"""
        task = FakeTask()
        task.ocr_boxes = [_Box('11334,-3040,28'), _Box('3040,28,2026')]
        line = MapClicker(task).read_player_stable(reference=(11334.0, -3040.0))
        self.assertIsNotNone(line)
        self.assertEqual((line.x, line.y), (11334, -3040))

    def test_stable_reader_none_without_ocr(self):
        task = FakeTask()
        task.ocr = None
        self.assertIsNone(MapClicker(task).read_player_stable())

    def test_click_point_reads_then_opens_then_clicks(self):
        """全自动：读坐标 → 开图（本来关着）→ 钉缩放 → 点中，坐标由 OCR 提供。"""
        task = FakeTask(map_visible=False)
        task.ocr_boxes = [_Box('0,-0,0')]  # 玩家在 (0,0)
        clicker = MapClicker(task)
        result = clicker.click_point((0.0, 0.0), expect='遗恨的葬列·波莱莫斯')
        self.assertIsNotNone(result)
        self.assertEqual(task.keys, ['m'])          # 只按了一次开图
        self.assertEqual(len(task.clicks), 1)
        self.assertAlmostEqual(result.px, 800.0, delta=3.0)

    def test_click_point_gives_up_without_coordinate(self):
        task = FakeTask(map_visible=False)
        task.ocr_boxes = [_Box('乱七八糟')]
        clicker = MapClicker(task)
        self.assertIsNone(clicker.click_point((100.0, 0.0)))
        self.assertEqual(task.keys, [])             # 读不到坐标就不动输入


class TestTeleportOnMap(unittest.TestCase):
    """信标面板 → 快速旅行 → 落地读坐标核对。"""

    def _clicker(self, task, panel_text='快速旅行'):
        clicker = MapClicker(task, width=task.width, height=task.height)
        boxes = {'travel': [_Box(panel_text)] if panel_text else []}

        def ocr(**kwargs):
            # 坐标区（y≈0.96）给坐标，按钮区（y≈0.93 且 x>0.6）给按钮文案
            y = kwargs.get('y', 0)
            x = kwargs.get('x', 0)
            if y > 0.95:
                return [_Box('12035,-2937,-568')]
            if x > 0.6:
                return list(boxes['travel'])
            return [_Box('遗恨的葬列·波莱莫斯')]

        task.ocr = ocr
        return clicker

    def test_travel_clicks_button_and_leaves_map(self):
        task = FakeTask(map_visible=True)
        clicker = self._clicker(task)
        self.assertTrue(clicker.travel(timeout=0))
        self.assertIn((1332, 838), task.clicks)
        self.assertFalse(task.map_visible)     # 传送后游戏自己关图

    def test_travel_waits_for_loading(self):
        """实测传送后有 8~15s 加载：点完立刻看还得在地图上，要轮询等。"""
        task = FakeTask(map_visible=True, travel_loads=3)
        clicker = self._clicker(task)
        self.assertTrue(clicker.travel(timeout=20, step=2))
        self.assertFalse(task.map_visible)

    def test_travel_times_out_when_load_never_ends(self):
        task = FakeTask(map_visible=True, travel_loads=99)
        clicker = self._clicker(task)
        self.assertFalse(clicker.travel(timeout=4, step=2))

    def test_travel_refuses_without_button(self):
        task = FakeTask(map_visible=True)
        clicker = self._clicker(task, panel_text=None)
        self.assertFalse(clicker.travel(timeout=0))
        self.assertEqual(task.clicks, [])

    def test_travel_refuses_outside_map(self):
        task = FakeTask(map_visible=False)
        clicker = self._clicker(task)
        self.assertFalse(clicker.travel(timeout=0))

    def test_travel_button_scales_with_viewport(self):
        task = FakeTask(width=1280, height=720)
        clicker = self._clicker(task)
        clicker.travel(timeout=0)
        self.assertIn((1066, 670), task.clicks)   # round(1332*0.8), round(838*0.8)


class TestPanelAwareState(unittest.TestCase):
    """面板弹着时的地图判定：面板=地图开着，收面板要先点关闭位再按 m。"""

    def test_panel_detected_by_pixels(self):
        task = FakeTask()
        clicker = MapClicker(task)
        self.assertFalse(clicker.panel_open())
        task.panel_open = True
        self.assertTrue(clicker.panel_open())

    def test_panel_means_map_open(self):
        task = FakeTask()
        task.panel_open = True
        task.arrow = [-9999.0, -9999.0]          # 箭头被面板推走/没渲染
        self.assertTrue(MapClicker(task).map_open())

    def test_close_clicks_panel_first_then_m(self):
        task = FakeTask()
        task.panel_open = True
        clicker = MapClicker(task)
        self.assertTrue(clicker.close(settle=0))
        self.assertFalse(task.panel_open)
        self.assertFalse(task.map_visible)
        # m 必须在点掉面板之后才发（否则会把已经关掉的地图又开回来）
        self.assertEqual(task.keys, ['m'])
        self.assertIn((1505, 48), task.clicks)

    def test_close_world_only_is_noop(self):
        task = FakeTask(map_visible=False)
        clicker = MapClicker(task)
        self.assertTrue(clicker.close(settle=0))
        self.assertEqual(task.keys, [])
        self.assertEqual(task.clicks, [])


class TestCoordinateCandidates(unittest.TestCase):
    """OCR 把逗号/负号读混时，列出所有可能解，交给参照点挑最近的。"""

    def test_dash_used_as_separator_keeps_negative_y(self):
        cands = parse_coordinate_candidates('11335-3040,28 2026-12')
        self.assertTrue(cands)
        self.assertEqual(cands[0].x, 11335)
        self.assertEqual(cands[0].y, -3040)

    def test_lost_minus_still_produces_negative_candidate(self):
        cands = parse_coordinate_candidates('11335,3040,28')
        self.assertIn((11335, -3040), [(c.x, c.y) for c in cands])

    def test_reference_picks_closest(self):
        cands = parse_coordinate_candidates('11335,3040,28')
        best = min(cands, key=lambda c: abs(c.x - 11332) + abs(c.y + 3037))
        self.assertEqual((best.x, best.y), (11335, -3040))

    def test_clean_triple_still_parsed(self):
        cands = parse_coordinate_candidates('12035,-2937,-568')
        self.assertTrue(cands)
        self.assertEqual((cands[0].x, cands[0].y), (12035, -2937))

    def test_garbage_is_empty(self):
        self.assertEqual(parse_coordinate_candidates(''), [])
        self.assertEqual(parse_coordinate_candidates('HD 2026'), [])


class TestScaleConsistency(unittest.TestCase):
    """把 P2 的常数和 P1 的换算对齐：同一点位在两种比例下只差倍数。"""

    def test_max_out_view_covers_more_ground(self):
        out = MapView(800.0, 450.0, MAX_OUT_PIXELS_PER_UNIT)
        inside = MapView(800.0, 450.0, 1.0)
        far = (1000.0, 0.0)
        self.assertLess(abs(out.to_screen(*far, 0.0, 0.0)[0] - 800.0),
                        abs(inside.to_screen(*far, 0.0, 0.0)[0] - 800.0))
        # 横向可见范围：1600px / 0.4742 ≈ 3374 游戏单位
        self.assertAlmostEqual(W / MAX_OUT_PIXELS_PER_UNIT, 3374.0, delta=5.0)


if __name__ == '__main__':
    unittest.main()

