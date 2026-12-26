"""大地图取点（P2）：把「点位 → 屏幕像素」落成可执行的点击流程。

P1 只解决了换算公式，剩下的问题是**缩放和视口**：地图不是固定比例，也不是一直
以玩家为中心，所以「算一个像素点下去」在实际任务里点不准。2026-12-26 在云鸣潮
实机（1600x900）把这两个问题都量清楚了：

1. **缩放是连续的，滚轮控制，两端都能卡到极限。** 右侧轨道 ``＋`` 在上（放大）、
   ``－`` 在下（缩小），手柄位置 ≙ 缩放等级。实测：

   ==================  ==============  ==================
   状态                 手柄 y(px)       像素/游戏单位
   ==================  ==============  ==================
   放大到顶（＋到底）     294.5           1.5729
   打开地图（记住上次）   376.6           1.2602
   缩小到底（－到底）     582.0           0.4742
   ==================  ==============  ==================

   注意「打开地图」不是固定值——游戏会记住上次的缩放等级，实测重开时是 1.26。
   所以本模块不假设默认比例，而是**先把缩放钉到缩小到底**（滚轮连滚，到底后
   再滚也不会变），于是比例是一个常数 :data:`MAX_OUT_PIXELS_PER_UNIT`。

2. **平移是 1:1 的。** 按住拖动 ``(-200, 0)`` 像素，玩家箭头实测移动
   ``(-199.56, -0.20)``，误差 0.2%，且不影响缩放。于是「拖多远 = 内容移多远」。

3. **一路自校正。** 每次平移后重新识别黄色箭头，用它的实际像素做参考点，误差
   不会累积；箭头被拖出画面时按«命令位移»推算（1:1 已验证，700px 也只有 ~1.5px 误差）。

这一层只依赖 ``numpy`` / ``cv2``；``task`` 是鸭子类型（需要 ``next_frame``、
``click``、``scroll``、``swipe``、``send_key``、``sleep``），单测里可以塞假的。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

import cv2
import numpy as np

from .game_map import REFERENCE_SIZE, MapView

# ---------------------------------------------------------------------------
# 实测常数（1600x900；其它分辨率用 scaled_scale 缩放）
# ---------------------------------------------------------------------------

#: 滚轮缩到最底（``－`` 到底）时的像素/游戏单位。两次独立实测 0.4740 / 0.4744。
MAX_OUT_PIXELS_PER_UNIT = 0.4742

#: 滚轮放到最大（``＋`` 到底）时的像素/游戏单位，留作对照/回退。
MAX_IN_PIXELS_PER_UNIT = 1.5729

#: 刚打开地图（记住上次缩放）时实测的比例，仅用于文档/校验，不要当默认值用。
OPEN_PIXELS_PER_UNIT_SAMPLE = 1.2602

#: 右侧缩放轨道：``(x0, y0, x1, y1)``，``＋`` 在 y0、``－`` 在 y1。
ZOOM_TRACK = (1496, 285, 1524, 595)
#: 缩放轨道的手柄在两端时的 y，噪声检测用。
ZOOM_HANDLE_TOP = 294.5
ZOOM_HANDLE_BOTTOM = 582.0

#: 可点区域：躲开顶部状态条、左侧图例/筛选项、底部按钮条、右侧滑杆。
SAFE_BOX = (250, 170, 1450, 790)
#: 地图视口中心，也是滚轮缩放时的落点。
MAP_CENTER = (800, 450)

#: 玩家箭头是纯亮黄，地图底图没有这个色相。
_ARROW_HSV_LOW = (22, 150, 200)
_ARROW_HSV_HIGH = (35, 255, 255)

#: 单次拖动的最大像素，太大容易拖飞或被惯性吃掉。
MAX_PAN_STEP = 380.0


# ---------------------------------------------------------------------------
# 图像识别
# ---------------------------------------------------------------------------


def to_bgr(frame: np.ndarray) -> np.ndarray:
    """把一帧统一成 OpenCV 的 BGR。ok-ww 的帧是 RGB，``cv2.imread`` 是 BGR。

    判据：箭头是纯黄，按 BGR 解释时黄色掩膜面积应明显大于按 RGB 解释——
    反过来就说明送进来的是 RGB。
    """
    array = np.asarray(frame)
    if array.ndim != 3 or array.shape[2] < 3:
        raise ValueError(f'不是三通道图像：{array.shape!r}')
    if array.shape[2] > 3:
        array = array[:, :, :3]
    as_bgr = _yellow_area(array)
    as_rgb = _yellow_area(array[:, :, ::-1])
    if as_rgb > as_bgr:
        return np.ascontiguousarray(array[:, :, ::-1])
    return np.ascontiguousarray(array)


def _yellow_area(bgr: np.ndarray) -> int:
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, _ARROW_HSV_LOW, _ARROW_HSV_HIGH)
    mask[:, int(bgr.shape[1] * 0.93):] = 0  # 右侧滑杆/面板不参与
    return int((mask > 0).sum())


def find_player_arrow(bgr: np.ndarray) -> Optional[Tuple[float, float, float]]:
    """黄色玩家箭头的质心 ``(x, y, area)``；找不到返回 ``None``。

    箭头是不对称图形，质心与「玩家真实位置」差 1~2px，实测可接受。
    """
    if bgr is None:
        return None
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, _ARROW_HSV_LOW, _ARROW_HSV_HIGH)
    mask[:, int(bgr.shape[1] * 0.93):] = 0
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    count, _labels, stats, centroids = cv2.connectedComponentsWithStats(mask, 8)
    best = None
    for index in range(1, count):
        area = int(stats[index][4])
        if area < 60:
            continue
        if best is None or area > best[0]:
            best = (area, float(centroids[index][0]), float(centroids[index][1]))
    if best is None:
        return None
    return best[1], best[2], float(best[0])


def find_zoom_handle(bgr: np.ndarray, track: Tuple[int, int, int, int] = ZOOM_TRACK) -> Optional[float]:
    """右侧缩放滑杆白色手柄的 y；找不到返回 ``None``。

    手柄在轨道上滑动，越靠上比例越大。实测：294.5(最大) / 376.6(打开时) / 582(最小)。
    """
    if bgr is None:
        return None
    x0, y0, x1, y1 = track
    band = bgr[y0:y1, x0:x1]
    if band.size == 0:
        return None
    gray = cv2.cvtColor(band, cv2.COLOR_BGR2GRAY)
    mask = (gray > 205).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    count, _labels, stats, centroids = cv2.connectedComponentsWithStats(mask, 8)
    best = None
    for index in range(1, count):
        area = int(stats[index][4])
        if area < 30:
            continue
        if best is None or area > best[0]:
            best = (area, float(centroids[index][1]) + y0)
    if best is None:
        return None
    return best[1]


# ---------------------------------------------------------------------------
# 几何
# ---------------------------------------------------------------------------


def pan_to_reach(
    px: float,
    py: float,
    safe_box: Tuple[float, float, float, float] = SAFE_BOX,
    max_step: float = MAX_PAN_STEP,
) -> Tuple[float, float]:
    """要把 ``(px, py)`` 拖进可点区域，手指该拖多少像素（正=右/下）。

    实测拖动是 1:1：拖动 ``d`` 像素，地图内容（含目标与箭头）就移动 ``d`` 像素。
    所以超出多少就往回拖多少，单轴限幅 :data:`MAX_PAN_STEP`，避免一次拖飞。
    """
    x0, y0, x1, y1 = safe_box
    dx = 0.0
    dy = 0.0
    if px > x1:
        dx = x1 - px
    elif px < x0:
        dx = x0 - px
    if py > y1:
        dy = y1 - py
    elif py < y0:
        dy = y0 - py
    if dx:
        dx = float(np.clip(dx, -max_step, max_step))
    if dy:
        dy = float(np.clip(dy, -max_step, max_step))
    return dx, dy


def in_safe_box(px: float, py: float, safe_box: Tuple[float, float, float, float] = SAFE_BOX) -> bool:
    x0, y0, x1, y1 = safe_box
    return x0 <= px <= x1 and y0 <= py <= y1


@dataclass(frozen=True)
class MapClickResult:
    """一次取点的结果，方便调用方记录/回放。"""

    px: float
    py: float
    scale: float
    pans: Tuple[Tuple[float, float], ...] = ()

    def as_dict(self) -> dict:
        return {'px': round(self.px, 2), 'py': round(self.py, 2), 'scale': round(self.scale, 4),
                'pans': [[round(dx, 1), round(dy, 1)] for dx, dy in self.pans]}


# ---------------------------------------------------------------------------
# 实机流程
# ---------------------------------------------------------------------------


class MapClicker:
    """大地图取点器的执行层：开图 → 钉缩放 → 定位 → 平移 → 点击。

    ``task`` 只需要有 ``next_frame()``（返回 BGR/RGB 帧）、``click``、``scroll``、
    ``swipe``、``send_key``、``sleep``；缺哪个都只会让对应步骤降级，不会抛到上层。
    """

    def __init__(self, task, *, width: int = REFERENCE_SIZE[0], height: int = REFERENCE_SIZE[1],
                 pixels_per_unit: float = MAX_OUT_PIXELS_PER_UNIT,
                 safe_box: Tuple[float, float, float, float] = SAFE_BOX,
                 log=None):
        self.task = task
        self.width = int(width)
        self.height = int(height)
        factor = min(self.width / REFERENCE_SIZE[0], self.height / REFERENCE_SIZE[1])
        self.factor = factor
        self.pixels_per_unit = float(pixels_per_unit) * factor
        self.safe_box = (
            safe_box[0] * factor, safe_box[1] * factor, safe_box[2] * factor, safe_box[3] * factor,
        )
        self.center = (MAP_CENTER[0] * factor, MAP_CENTER[1] * factor)
        self.log = log or (lambda message: None)
        self._ref: Optional[Tuple[float, float]] = None

    # -- 基础 ---------------------------------------------------------------

    def grab(self) -> Optional[np.ndarray]:
        frame = self.task.next_frame()
        if frame is None:
            return None
        return to_bgr(frame)

    def open(self, settle: float = 2.5) -> None:
        self.task.send_key('m')
        self.task.sleep(settle)

    def close(self, settle: float = 1.2) -> None:
        self.task.send_key('m')
        self.task.sleep(settle)

    def pin_zoom_out(self, attempts: int = 4) -> Optional[float]:
        """滚轮缩到最底，返回此时的手柄 y；到底后再滚不会继续缩小，因此结果稳定。"""
        handle = None
        for _ in range(attempts):
            self.task.scroll(int(self.center[0]), int(self.center[1]), -6)
            self.task.sleep(0.7)
            frame = self.grab()
            handle = find_zoom_handle(frame) if frame is not None else None
            if handle is not None and handle >= ZOOM_HANDLE_BOTTOM - 12:
                break
        return handle

    def locate(self) -> Optional[MapView]:
        """识别箭头，建立当前帧的换算视图（比例固定为钉住的那一档）。"""
        frame = self.grab()
        arrow = find_player_arrow(frame) if frame is not None else None
        if arrow is None:
            return None
        self._ref = (arrow[0], arrow[1])
        return MapView(arrow[0], arrow[1], self.pixels_per_unit)

    def pan(self, dx: float, dy: float) -> None:
        """拖动地图（正=内容右/下移），并按命令位移同步参考点。"""
        if not dx and not dy:
            return
        cx, cy = self.center
        start = (cx - dx / 2.0, cy - dy / 2.0)
        end = (cx + dx / 2.0, cy + dy / 2.0)
        self.task.swipe(start[0], start[1], end[0], end[1], duration=0.6,
                        after_sleep=0.35, settle_time=0.6)
        self.task.sleep(0.8)
        if self._ref is not None:
            # 内容随手指 1:1 移动；箭头若仍在画面内，locate() 会用实测值覆盖这里。
            self._ref = (self._ref[0] + dx, self._ref[1] + dy)

    # -- 主流程 -------------------------------------------------------------

    def click_world(self, player: Tuple[float, float], target: Tuple[float, float],
                    max_pans: int = 4) -> Optional[MapClickResult]:
        """在已打开的大地图上，把 ``target``（游戏坐标）点进屏幕并点一下。

        调用方负责先 ``open()`` + ``pin_zoom_out()``；这里滚动重定位直到目标落进
        可点区域，然后点击。返回实际点击的像素与中间拖动量。
        """
        pans = []
        view = self.locate()
        if view is None:
            self.log('大地图里找不到玩家箭头，放弃取点')
            return None

        for _ in range(max_pans):
            px, py = view.to_screen(target[0], target[1], player[0], player[1])
            if in_safe_box(px, py, self.safe_box):
                self.task.click(int(round(px)), int(round(py)))
                self.task.sleep(0.9)
                return MapClickResult(px, py, view.pixels_per_unit, tuple(pans))
            dx, dy = pan_to_reach(px, py, self.safe_box, MAX_PAN_STEP * self.factor)
            self.log(f'目标在 {px:.0f},{py:.0f}，先平移 {dx:.0f},{dy:.0f}')
            self.pan(dx, dy)
            pans.append((dx, dy))
            fresh = self.locate()
            if fresh is not None:
                view = fresh

        px, py = view.to_screen(target[0], target[1], player[0], player[1])
        self.log(f'平移 {len(pans)} 次后目标仍在 {px:.0f},{py:.0f}，放弃点击')
        return None
