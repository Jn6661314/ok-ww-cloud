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

import math
import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

import cv2
import numpy as np

from .coordinate import CoordinateLine, parse_coordinate_candidates, parse_coordinate_triple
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

#: 判定「已缩到底」的容差：手柄 y 落在这里面就认为到底了。
ZOOM_BOTTOM_TOLERANCE = 8.0


def pixels_per_unit_from_handle(handle_y: Optional[float]) -> Optional[float]:
    """由缩放手柄的 y 反推当前的像素/游戏单位。

    手柄 y 与比例在轨道上是线性的，两个端点都有实测值：
    ``294.5 → 1.5729``、``582.0 → 0.4742``（中点 376.6 → 1.2602 曾复核，误差 <1%）。

    有了这条映射就不用再依赖「一定缩到底」这个前提——游戏会记住上次的缩放等
    等级，实测出现过 pin 没滚到底、仍按最小比例算，结果整张图偏了 60~70px。
    """
    if handle_y is None:
        return None
    span = ZOOM_HANDLE_BOTTOM - ZOOM_HANDLE_TOP
    if span <= 0:
        return None
    t = (float(handle_y) - ZOOM_HANDLE_TOP) / span
    t = min(max(t, 0.0), 1.0)
    return MAX_IN_PIXELS_PER_UNIT + (MAX_OUT_PIXELS_PER_UNIT - MAX_IN_PIXELS_PER_UNIT) * t

#: 可点区域：躲开顶部状态条、左侧图例/筛选项、底部按钮条、右侧滑杆。
SAFE_BOX = (250, 170, 1450, 790)
#: 世界里左上角小地图的范围：这里的亮黄箭头是「小地图玩家点」，不是大地图上的位置。
MINIMAP_BOX = (30, 20, 200, 170)
#: 地图视口中心，也是滚轮缩放时的落点。
MAP_CENTER = (800, 450)

#: 玩家箭头是纯亮黄，地图底图没有这个色相。
_ARROW_HSV_LOW = (22, 150, 200)
_ARROW_HSV_HIGH = (35, 255, 255)

#: 单次拖动的最大像素，太大容易拖飞或被惯性吃掉。
MAX_PAN_STEP = 380.0

#: 单次拖动的最小像素。低于这个量游戏会当成「点一下」而不是拖拽——实测 24px 的
#: 平移会被完全吞掉（目标位置一动不动，来回 4 次都在原地），于是永远拖不到位。
#: 宁可多拖一点（目标会落到框内更靠里的位置），也不能拖不动。
MIN_PAN_STEP = 90.0

#: 点位详情面板的标题区（相对坐标 ``x0, y0, x1, y1``）：面板从右侧 1100px 起，
#: 标题在 ``y≈35~70``。点中图标才会弹这个面板，点空白弹的是「自定义标记」。
PANEL_TITLE_BOX = (0.695, 0.03, 0.985, 0.085)

#: 世界里左下角那行坐标读数 ``12025,-2934,-568`` 的范围（贴下边）。
#: 右侧紧跟 ``2026-12-26 15:47:03+8 HD``，所以框到日期左边就停。
COORD_READOUT_BOX = (20, 866, 240, 900)

#: 读坐标时轮流试的几个框：行首的 ``1`` 偶尔会被吃掉，框松一点/紧一点各读一次，
#: 命中率明显比死磕一个框高（实测同一帧里换框能从读空变成读到）。
COORD_READOUT_BOXES = (
    COORD_READOUT_BOX,
    (10, 862, 300, 902),
    (26, 868, 258, 898),
)

#: 点位详情面板右上角的关闭位（实测点这里能收掉面板）。
PANEL_CLOSE_POINT = (1505, 48)

#: 详情面板底部的「快速旅行」按钮（像素框 + 点击点），信标面板才有。
TRAVEL_BUTTON_BOX = (1110, 810, 1555, 868)
TRAVEL_BUTTON_POINT = (1332, 838)

#: 详情面板的空白底色区（面板打开时这里是整片平涂浅灰/白，实测均值 176~183、
#: 标准差 4~27；世界里同一块是地面/屋顶，实测均值最高 122 但标准差 20~53）。
#: 判据要求「够亮 **且** 够平」，只看亮度会被亮石板地面骗到。
PANEL_BODY_BOX = (1150, 600, 1550, 800)
PANEL_BODY_MIN_MEAN = 150.0
PANEL_BODY_MAX_STD = 30.0

#: 快速旅行落地后，与信标坐标的距离在这个范围内就算到了（信标占地约 30~40 单位，
#: 加上 HUD 取整，实测落点差 8~15 单位）。
TELEPORT_OK_DISTANCE = 120.0

#: 比对点位名时忽略的标点/空白（OCR 常把 · 认成 . 或丢掉）
_NAME_NOISE = re.compile(r'[\s·・.,:;!?\-—_~\'"“”‘’()（）\[\]【】、。，：；！？/\\]+')


def normalize_name(text: str) -> str:
    """把点位名/OCR 文本压成可比较的形式（去标点空白、统一小写）。"""
    return _NAME_NOISE.sub('', text or '').lower()


def name_matches(expected: str, found: Optional[str]) -> bool:
    """``found`` 里是否装着 ``expected``（任一方向包含即可，OCR 多吐字也认）。"""
    want = normalize_name(expected)
    got = normalize_name(found or '')
    if not want or not got:
        return False
    return want in got or got in want


# ---------------------------------------------------------------------------
# 图像识别
# ---------------------------------------------------------------------------


def to_bgr(frame: np.ndarray, prefer_swap: Optional[bool] = None) -> np.ndarray:
    """把一帧统一成 OpenCV 的 BGR（通道顺序不确定时按「亮黄箭头」投票）。

    云游戏的帧有两条来源（WebRTC 流 / 截图），同一台机器上这两条给的通道顺序并不
    一致：实测 ``next_frame()`` 有时是 RGB，此时画面整体偏橙、小地图上的黄箭头变成
    青色，于是「世界里」被当成「大地图」——按 m 白按、拖拽全落空。所以判据不能再用
    「全图黄像素数」（暖色场景里错误顺序反而更多），而只看**已知必须是亮黄的区域**：
    先小地图（世界里必有箭头），再可点区（大地图里才有箭头）。

    ``prefer_swap`` 是上一帧的结论，两种顺序都判不出来时用它（面板盖住箭头的帧）。
    """
    return fix_order(frame, prefer_swap)[0]


def fix_order(frame: np.ndarray,
              prefer_swap: Optional[bool] = None) -> Tuple[np.ndarray, bool]:
    """同 :func:`to_bgr`，但把「这一帧是否换过通道」一起返回给调用方缓存。"""
    array = np.asarray(frame)
    if array.ndim != 3 or array.shape[2] < 3:
        raise ValueError(f'不是三通道图像：{array.shape!r}')
    if array.shape[2] > 3:
        array = array[:, :, :3]
    direct = _arrow_score(array)
    swapped_array = np.ascontiguousarray(array[:, :, ::-1])
    swapped = _arrow_score(swapped_array)
    if swapped > direct:
        return swapped_array, True
    if direct > swapped:
        return np.ascontiguousarray(array), False
    if prefer_swap:
        return swapped_array, True
    return np.ascontiguousarray(array), False


def _has_arrow(bgr: np.ndarray, box: Tuple[float, float, float, float]) -> bool:
    """``box`` 里有没有亮黄箭头（先裁再找，别为一个小角落算全图 HSV）。"""
    if bgr is None:
        return False
    height, width = bgr.shape[:2]
    x0, y0, x1, y1 = [int(round(value)) for value in box]
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(width, x1), min(height, y1)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return False
    crop = bgr[y0:y1, x0:x1]
    return find_player_arrow(crop, (0, 0, crop.shape[1], crop.shape[0])) is not None


def _arrow_score(bgr: np.ndarray) -> int:
    """通道顺序投票：小地图箭头（世界里必有）权重 2，可点区箭头（地图里才有）权重 1。"""
    score = 0
    if _has_arrow(bgr, MINIMAP_BOX):
        score += 2
    if _has_arrow(bgr, SAFE_BOX):
        score += 1
    return score


def _yellow_area(bgr: np.ndarray) -> int:
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, _ARROW_HSV_LOW, _ARROW_HSV_HIGH)
    mask[:, int(bgr.shape[1] * 0.93):] = 0  # 右侧滑杆/面板不参与
    return int((mask > 0).sum())


def find_arrow_candidates(bgr: np.ndarray,
                         region: Tuple[float, float, float, float] = SAFE_BOX,
                         *, trim_right: bool = True) -> List[Tuple[float, float, float]]:
    """``region`` 里所有像玩家箭头的黄色块的 ``(x, y, area)``，按面积从大到小。

    ``trim_right`` 会切掉最右侧 7%（缩放滑杆/侧栏）：那里偶尔有亮色图标。但箭头本身
    被拖到贴右边时也在那一带，跨图平移要放宽，所以留了个开关。
    """
    if bgr is None:
        return []
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, _ARROW_HSV_LOW, _ARROW_HSV_HIGH)
    if trim_right:
        mask[:, int(bgr.shape[1] * 0.93):] = 0
    x0, y0, x1, y1 = region
    keep = np.zeros_like(mask)
    keep[int(y0):int(y1), int(x0):int(x1)] = 255
    mask = cv2.bitwise_and(mask, keep)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    count, _labels, stats, centroids = cv2.connectedComponentsWithStats(mask, 8)
    found = []
    for index in range(1, count):
        area = int(stats[index][4])
        if area < 60:
            continue
        found.append((float(centroids[index][0]), float(centroids[index][1]), float(area)))
    found.sort(key=lambda item: item[2], reverse=True)
    return found


def find_player_arrow(bgr: np.ndarray,
                      region: Tuple[float, float, float, float] = SAFE_BOX) -> Optional[Tuple[float, float, float]]:
    """黄色玩家箭头的质心 ``(x, y, area)``；找不到返回 ``None``。

    只在 ``region`` 里找：世界里左上角小地图也有一个亮黄箭头，不框住会把它当成
    大地图上的玩家位置——实测会算出偏移 560px 的假目标，然后在世界里乱滑。
    箭头是不对称图形，质心与「玩家真实位置」差 1~2px，实测可接受。
    """
    candidates = find_arrow_candidates(bgr, region)
    if not candidates:
        return None
    return candidates[0]


def find_zoom_handle(bgr: np.ndarray, track: Tuple[int, int, int, int] = ZOOM_TRACK) -> Optional[float]:
    """右侧缩放滑杆白色手柄的 y；找不到返回 ``None``。

    手柄在轨道上滑动，越靠上比例越大。实测：294.5(最大) / 376.6(打开时) / 582(最小)。
    """
    if bgr is None:
        return None
    x0, y0, x1, y1 = (int(round(v)) for v in track)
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


def read_text_in(task, box: Tuple[float, float, float, float], **ocr_kwargs) -> Optional[str]:
    """OCR 一个区域并返回拼好的原始文本（不做坐标解析）。"""
    ocr = getattr(task, 'ocr', None)
    if not callable(ocr):
        return None
    x0, y0, x1, y1 = box
    kwargs = {'x': x0, 'y': y0, 'to_x': x1, 'to_y': y1, 'match': None}
    kwargs.update(ocr_kwargs)
    try:
        boxes = ocr(**kwargs)
    except TypeError:
        try:
            boxes = ocr(x0, y0, x1, y1)
        except Exception:  # noqa: BLE001 - 读坐标失败不该把调用方带崩
            return None
    except Exception:  # noqa: BLE001
        return None
    texts = [str(getattr(item, 'name', '') or '') for item in (boxes or [])]
    text = ' '.join(part.strip() for part in texts if part.strip()).strip()
    return text or None


def read_coordinate(task, box: Tuple[float, float, float, float], **ocr_kwargs) -> Optional[CoordinateLine]:
    """用 ``task.ocr`` 读一个区域并解析成坐标；没有 OCR 或读不出来返回 ``None``。

    只调一次 OCR（云游戏里 OCR 是主要耗时），拿回的文本拼起来交给
    :func:`~src.explore.coordinate.parse_coordinate_triple`：它会挡掉同一行右侧的
    时间戳 ``2026-12-26 15:47:03+8``。

    ``ocr_kwargs`` 透传给 ``task.ocr``（``use_grayscale`` / ``target_height`` /
    ``frame_processor`` 等）——那行坐标是浅灰小字，压在亮石板或雪地上几乎读不出，
    放大 + 灰度 + 提对比能明显提高命中率。
    """
    ocr = getattr(task, 'ocr', None)
    if not callable(ocr):
        return None
    x0, y0, x1, y1 = box
    kwargs = {'x': x0, 'y': y0, 'to_x': x1, 'to_y': y1, 'match': None}
    kwargs.update(ocr_kwargs)
    try:
        boxes = ocr(**kwargs)
    except TypeError:
        try:
            boxes = ocr(x0, y0, x1, y1)
        except Exception:  # noqa: BLE001 - 读坐标失败不该把调用方带崩
            return None
    except Exception:  # noqa: BLE001
        return None
    texts = [str(getattr(item, 'name', '') or '') for item in (boxes or [])]
    text = ' '.join(part.strip() for part in texts if part.strip()).strip()
    return parse_coordinate_triple(text)


def _boost_contrast(image):
    """给 OCR 前做局部提对比 + 真放大（坐标行是浅灰小字，亮底上几乎看不见）。

    两个坑：
    1. 必须回 3 通道：``onnxocr`` 的检测器按 ``h, w, c`` 解包，灰度图会直接抛
       ``ValueError: not enough values to unpack``（实测踩过）。
    2. **不要用 ``ocr(target_height=...)`` 放大**：框架里那个缩放是按整帧高度算的
       （``scale = target_height / frame_height``，且只会缩小），34px 高的坐标条会被
       压成 3px，OCR 什么都读不到。要放大只能自己 ``cv2.resize``。
    """
    if cv2 is None:
        return image
    gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    clahe = cv2.createCLAHE(clipLimit=4.0, tileGridSize=(4, 4))
    enhanced = clahe.apply(gray)
    big = cv2.resize(enhanced, None, fx=4.0, fy=4.0, interpolation=cv2.INTER_CUBIC)
    return cv2.cvtColor(big, cv2.COLOR_GRAY2BGR)


#: 读坐标时依次尝试的 OCR 配置：先默认（省时），不行再上提对比 + 4× 放大。
_COORD_OCR_VARIANTS = (
    {},
    {'frame_processor': _boost_contrast},
)
def pan_to_reach(
    px: float,
    py: float,
    safe_box: Tuple[float, float, float, float] = SAFE_BOX,
    max_step: float = MAX_PAN_STEP,
    min_step: float = MIN_PAN_STEP,
) -> Tuple[float, float]:
    """要把 ``(px, py)`` 拖进可点区域，手指该拖多少像素（正=右/下）。

    实测拖动是 1:1：拖动 ``d`` 像素，地图内容（含目标与箭头）就移动 ``d`` 像素。
    所以超出多少就往回拖多少，单轴限幅 :data:`MAX_PAN_STEP`，避免一次拖飞。

    但有个下界：**太小的一次拖动会被游戏当成点击吞掉**（实测 24px 完全没反应），
    所以任何非零位移都抬到 :data:`MIN_PAN_STEP`，宁可靠里一点。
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
    dx = _clamp_step(dx, max_step, min_step)
    dy = _clamp_step(dy, max_step, min_step)
    return dx, dy


def _clamp_step(value: float, max_step: float, min_step: float) -> float:
    """把一步位移夹进 ``[min_step, max_step]``，保持方向；0 仍然返回 0。"""
    if not value:
        return 0.0
    magnitude = min(abs(value), max_step)
    magnitude = max(magnitude, min(min_step, max_step))
    return float(np.copysign(magnitude, value))


def in_safe_box(px: float, py: float, safe_box: Tuple[float, float, float, float] = SAFE_BOX) -> bool:
    x0, y0, x1, y1 = safe_box
    return x0 <= px <= x1 and y0 <= py <= y1


@dataclass(frozen=True)
class MapClickResult:
    """一次取点的结果，方便调用方记录/回放。

    ``panel_title`` / ``verified`` 是点击后的落点自检：``verified=True`` 表示弹出的
    面板标题确实装着目标点位名；``False`` 表示点到了别的东西（最常见：目标还在
    未探索迷雾里，那里根本没有图标，点下去只会弹「自定义标记」）；``None`` 表示
    拿不到 OCR（环境不支持），只能按坐标判定。
    """

    px: float
    py: float
    scale: float
    pans: Tuple[Tuple[float, float], ...] = ()
    panel_title: Optional[str] = None
    verified: Optional[bool] = None

    def as_dict(self) -> dict:
        return {'px': round(self.px, 2), 'py': round(self.py, 2), 'scale': round(self.scale, 4),
                'pans': [[round(dx, 1), round(dy, 1)] for dx, dy in self.pans],
                'panel_title': self.panel_title, 'verified': self.verified}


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
        self._swap: Optional[bool] = None  # 上一帧的通道顺序结论，供判不出的帧沿用

    # -- 基础 ---------------------------------------------------------------

    def grab(self) -> Optional[np.ndarray]:
        frame = self.task.next_frame()
        if frame is None:
            return None
        bgr, swapped = fix_order(frame, self._swap)
        self._swap = swapped
        return bgr

    def zoom_track(self) -> Tuple[int, int, int, int]:
        """按当前视口缩放后的缩放轨道。"""
        x0, y0, x1, y1 = ZOOM_TRACK
        return (x0 * self.factor, y0 * self.factor, x1 * self.factor, y1 * self.factor)

    def minimap_box(self) -> Tuple[float, float, float, float]:
        """按当前视口缩放后的小地图范围。"""
        x0, y0, x1, y1 = MINIMAP_BOX
        return (x0 * self.factor, y0 * self.factor, x1 * self.factor, y1 * self.factor)

    def panel_open(self, frame=None) -> bool:
        """点位详情面板（右侧抽屉）是不是开着。

        判据：面板底色是一整片平涂的浅灰（1600×900 下 ``1150..1550 x 600..800``
        均值 176~183、标准差 4~27）；世界里同一块是地面/屋顶，亮度能到 122 但
        标准差 20~53。所以要求「够亮 **且** 够平」，纯像素统计，不花 OCR。
        """
        if frame is None:
            frame = self.grab()
        if frame is None:
            return False
        bgr = frame
        if bgr.ndim == 3 and bgr.shape[2] == 4:
            bgr = bgr[:, :, :3]
        height, width = bgr.shape[:2]
        x0, y0, x1, y1 = self.scaled_box(PANEL_BODY_BOX)
        x0 = max(0, int(x0)); y0 = max(0, int(y0))
        x1 = min(width, int(x1)); y1 = min(height, int(y1))
        if x1 - x0 < 2 or y1 - y0 < 2:
            return False
        patch = bgr[y0:y1, x0:x1].astype(np.float32)
        return (float(patch.mean()) >= PANEL_BODY_MIN_MEAN
                and float(patch.std()) <= PANEL_BODY_MAX_STD)

    def map_open(self, frame=None) -> bool:
        """当前帧是不是大地图（含详情面板弹着的情况）。

        判据：左上角没有小地图箭头（世界里必有），并且要么是可点区里有玩家箭头，
        要么右侧缩放滑杆在，要么详情面板开着——面板会盖住右侧滑杆、还会把地图
        推偏，只看滑杆/箭头会把「面板弹着的地图」误判成世界，然后按 m 白白把图
        关掉。
        """
        if frame is None:
            frame = self.grab()
        if frame is None:
            return False
        if find_player_arrow(frame, self.minimap_box()) is not None:
            return False
        if self.panel_open(frame):
            return True
        if find_player_arrow(frame, self.safe_box) is not None:
            return True
        return find_zoom_handle(frame, self.zoom_track()) is not None

    def open(self, settle: float = 2.5, retries: int = 2) -> bool:
        """确保大地图是**打开**的（``m`` 是开关，不能盲按），返回是否成功。"""
        if self.map_open():
            return True
        for _ in range(retries):
            self.task.send_key('m')
            self.task.sleep(settle)
            if self.map_open():
                return True
            self.log('按下 m 后仍读不到大地图缩放条，再试一次')
        self.log('大地图打不开，放弃取点')
        return False

    def close(self, settle: float = 1.2, retries: int = 3) -> bool:
        """确保大地图是**关闭**的（回到世界），返回是否成功。

        **点位详情面板开着时 ``m`` 无效**（实测：面板弹着按 m 一点反应都没有）。
        所以先看面板：面板开着就点它右上角的关闭位收面板，地图还开着再按 ``m``。
        顺序反过来会白按一次 m——m 是开关，面板收掉后那一次 m 正好把地图也关掉
        又开回来。
        """
        for _ in range(retries):
            if not self.map_open():
                return True
            if self.panel_open():
                x, y = PANEL_CLOSE_POINT
                self.task.click(int(round(x * self.factor)), int(round(y * self.factor)))
                self.task.sleep(0.8)
            if self.map_open():
                self.task.send_key('m')
                self.task.sleep(settle)
            if not self.map_open():
                return True
        self.log('大地图关不掉（面板没收起？）')
        return False

    def pin_zoom_out(self, attempts: int = 6) -> Optional[float]:
        """滚轮缩到最底，返回此时的手柄 y。

        到底后再滚不会继续缩小，所以「手柄连续两次不再变化且贴底」才算成功；
        没缩到底时按实测手柄反推比例（:func:`pixels_per_unit_from_handle`），
        不会拿最小比例去硬算——那样目标会偏出 60~70px，点空。
        """
        handle = None
        stable = 0
        track = self.zoom_track()
        for _ in range(attempts):
            self.task.scroll(int(self.center[0]), int(self.center[1]), -4)
            self.task.sleep(0.9)
            frame = self.grab()
            current = find_zoom_handle(frame, track) if frame is not None else None
            if current is None:
                continue
            if handle is not None and abs(current - handle) < 2.0:
                stable += 1
            else:
                stable = 0
            handle = current
            if handle >= ZOOM_HANDLE_BOTTOM - ZOOM_BOTTOM_TOLERANCE:
                break
            if stable >= 1:
                break
        self.sync_scale(handle)
        return handle

    def sync_scale(self, handle: Optional[float] = None) -> Optional[float]:
        """按当前手柄位置刷新 ``pixels_per_unit``；返回手柄 y。"""
        if handle is None:
            frame = self.grab()
            handle = find_zoom_handle(frame, self.zoom_track()) if frame is not None else None
        scale = pixels_per_unit_from_handle(handle)
        if scale is None:
            self.log('读不到缩放手柄，沿用当前比例 %.4f px/单位' % (self.pixels_per_unit / self.factor))
            return None
        self.pixels_per_unit = scale * self.factor
        self.log('缩放手柄 y=%.1f → %.4f px/单位' % (handle, scale))
        return handle

    def locate(self) -> Optional[MapView]:
        """识别箭头，建立当前帧的换算视图（比例固定为钉住的那一档）。

        先按可点区找；找不到再放宽到整帧，挑离上次位置（``_ref``）最近的那个黄块。
        为什么要放宽：跨图平移时玩家箭头会被一路拖出可点区、贴着屏幕边，只在
        ``SAFE_BOX`` 里找就会读成「箭头丢了」，于是每步只能靠推算，越推越偏
        （P3-④ 实测：箭头一过 1450px，位移就从 380 掉到 130、72、44…最后原地打转）。
        """
        frame = self.grab()
        if frame is None:
            return None
        arrow = find_player_arrow(frame, self.safe_box)
        if arrow is None and find_zoom_handle(frame, self.zoom_track()) is not None:
            # 只有大地图这一帧才放宽搜索：世界里左上角小地图那个黄箭头不能当玩家位置。
            height, width = frame.shape[:2]
            wide = (0.0, 0.0, float(width), float(height))
            candidates = find_arrow_candidates(frame, wide, trim_right=False)
            if candidates and self._ref is not None:
                rx, ry = self._ref
                arrow = min(candidates,
                            key=lambda item: (item[0] - rx) ** 2 + (item[1] - ry) ** 2)
            elif candidates:
                arrow = candidates[0]      # 还没有参照点：取最大那块（地图里就是箭头）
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

    def readout_box(self) -> Tuple[float, float, float, float]:
        """按当前视口换算左下角坐标读数的范围（贴下边、贴左边）。

        返回的是**像素**；交给 OCR 前要按 :meth:`ocr_box` 转成 0~1 的相对坐标——
        ok-ww 的 ``ocr(x=, y=, to_x=, to_y=)`` 收的是相对值，喂像素会直接读空。
        """
        x0, y0, x1, y1 = COORD_READOUT_BOX
        f = self.factor
        h = self.height
        return (x0 * f, h - (REFERENCE_SIZE[1] - y0) * f,
                x1 * f, h - (REFERENCE_SIZE[1] - y1) * f)

    def ocr_box(self, pixels: Tuple[float, float, float, float]) -> Tuple[float, float, float, float]:
        """像素框 → OCR 需要的 0~1 相对框。"""
        x0, y0, x1, y1 = pixels
        return (x0 / self.width, y0 / self.height, x1 / self.width, y1 / self.height)

    def _read_coordinate_candidates(self, tries: int = 2) -> list:
        """把所有 OCR 变体读到的候选坐标汇总（含符号歧义的几种解）。"""
        boxes = [self.ocr_box(box) for box in COORD_READOUT_BOXES]
        found = []
        for attempt in range(max(1, tries)):
            for variant in _COORD_OCR_VARIANTS:
                for box in boxes:
                    text = read_text_in(self.task, box, **variant)
                    if not text:
                        continue
                    found.extend(parse_coordinate_candidates(text))
                if found:
                    return found
            if attempt + 1 < tries:
                self.task.sleep(0.5)
        return found

    def read_player(self, tries: int = 2, reference: Optional[Tuple[float, float]] = None
                    ) -> Optional[CoordinateLine]:
        """OCR 读左下角那行坐标（``x,y,z``）。必须在**世界里**读——大图上那行会隐藏。

        那行字是浅灰小字压在地面/石板上：单次 OCR 经常整行读空，或者把符号/逗号读
        混（实测读到 ``11335-3040,28``，真值 ``11335,-3040,28``）。所以按「框 ×
        预处理」逐个试，并把符号歧义的几种解一起交给 ``reference`` 挑最近的
        ——传了参照点（上一个坐标、目标信标）就不会被一个丢掉的负号带偏一万单位。
        """
        found = self._read_coordinate_candidates(tries=tries)
        if not found:
            self.log('读不到左下角玩家坐标')
            return None
        if reference is None:
            line = found[0]
        else:
            line = min(found, key=lambda item: math.hypot(item.x - reference[0],
                                                          item.y - reference[1]))
        self.log('玩家坐标 %s（候选 %d 个）' % (line, len(found)))
        return line

    def read_player_stable(self, tries: int = 3, reference: Optional[Tuple[float, float]] = None,
                           tolerance: float = 20.0) -> Optional[CoordinateLine]:
        """连读两次、两次一致才认——单次读数会整段丢数字。

        P3-④ 实测：某次把 ``11334,-3040,28`` 读成 ``3040, 28, 2026``（首段整块丢了），
        参照点又正好在右边，于是按这个假坐标算出一条 1429 单位的「近路」，把地图
        推到内容外边、卡在虚空里。这种错不会抛异常，只会静默算错，所以宁可多读一次：
        两次相差超过 ``tolerance`` 就重试，``tries`` 轮都不稳定就返回 ``None``
        （上层据此不动输入，而不是按假坐标乱拖）。
        """
        reads: List[CoordinateLine] = []
        for attempt in range(max(1, tries)):
            found = self._read_coordinate_candidates(tries=1)
            if found:
                if reference is not None:
                    near = [item for item in found
                            if math.hypot(item.x - reference[0], item.y - reference[1]) <= 20000.0]
                    found = near or found
                pick = (min(found, key=lambda item: math.hypot(item.x - reference[0],
                                                               item.y - reference[1]))
                        if reference is not None else found[0])
                reads.append(pick)
                if len(reads) >= 2:
                    a, b = reads[-2], reads[-1]
                    if math.hypot(a.x - b.x, a.y - b.y) <= tolerance:
                        self.log('玩家坐标 %s（两次读数一致）' % (b,))
                        return b
            if attempt + 1 < tries:
                self.task.sleep(0.5)
        if reads:
            self.log('玩家坐标读数前后不一致（%s），不敢按它算路线'
                     % ' / '.join(str(item) for item in reads))
        else:
            self.log('读不到左下角玩家坐标')
        return None

    def click_point(self, target: Tuple[float, float], expect: Optional[str] = None,
                    max_pans: int = 12) -> Optional[MapClickResult]:
        """全自动取点：先读玩家坐标 → 开大图 → 钉缩放 → 点到 ``target``。

        玩家坐标要在开图**之前**读：大地图上左下角那行坐标是隐藏的。所以先把地图/
        详情面板收干净再读，读不到就干脆不动输入。读坐标时拿 ``target`` 当参照点，
        OCR 丢了负号也不会把地图平移方向算反。
        """
        self.close()
        stable = getattr(self, 'read_player_stable', None)
        player = stable(reference=target) if callable(stable) else self.read_player(reference=target)
        if player is None:
            return None
        if not self.open():
            return None
        self.pin_zoom_out()
        return self.click_world((float(player.x), float(player.y)), target,
                                max_pans=max_pans, expect=expect)

    def scaled_point(self, point: Tuple[float, float]) -> Tuple[float, float]:
        """参考布局下的点 → 当前视口的像素点。"""
        return (point[0] * self.factor, point[1] * self.factor)

    def scaled_box(self, box: Tuple[float, float, float, float]) -> Tuple[float, float, float, float]:
        """参考布局下的像素框 → 当前视口的像素框。"""
        return tuple(value * self.factor for value in box)  # type: ignore[return-value]

    def read_text(self, pixel_box: Tuple[float, float, float, float]) -> Optional[str]:
        """OCR 一个像素框并返回拼好的文本（内部转成 0~1 相对框）。"""
        ocr = getattr(self.task, 'ocr', None)
        if not callable(ocr):
            return None
        x0, y0, x1, y1 = self.ocr_box(pixel_box)
        try:
            boxes = ocr(x=x0, y=y0, to_x=x1, to_y=y1, match=None)
        except TypeError:
            try:
                boxes = ocr(x0, y0, x1, y1)
            except Exception:  # noqa: BLE001
                return None
        except Exception:  # noqa: BLE001
            return None
        texts = [str(getattr(item, 'name', '') or '') for item in (boxes or [])]
        text = ' '.join(part.strip() for part in texts if part.strip()).strip()
        return text or None

    def travel_button(self) -> Optional[str]:
        """详情面板底部「快速旅行」按钮上的文字；没有按钮时返回 ``None``。"""
        return self.read_text(self.scaled_box(TRAVEL_BUTTON_BOX))

    def travel(self, timeout: float = 25.0, step: float = 2.0) -> bool:
        """点「快速旅行」传送到当前面板指向的信标，返回是否真的离开了地图。

        传完游戏会先播一段加载（实测 8~15s），所以不能点完就看一眼——要轮询等
        大地图真的收掉。「地图没了」才算发车成功，位置对不对交给调用方再读一次
        坐标确认。
        """
        if not self.map_open():
            self.log('不在大地图上，不能快速旅行')
            return False
        text = self.travel_button()
        if not text or '旅行' not in text:
            self.log('面板上没有「快速旅行」按钮（读到 %r）' % (text,))
            return False
        x, y = self.scaled_point(TRAVEL_BUTTON_POINT)
        self.task.click(int(round(x)), int(round(y)))
        waited = 0.0
        while waited <= timeout:
            self.task.sleep(step)
            waited += step
            if not self.map_open():
                return True
        self.log('点了快速旅行，%.0f 秒后还停在地图上' % timeout)
        return False

    def wait_world_coordinate(self, timeout: float = 20.0, step: float = 2.0,
                              reference: Optional[Tuple[float, float]] = None
                              ) -> Optional[CoordinateLine]:
        """等加载结束并读出坐标；超时返回 ``None``。"""
        waited = 0.0
        while waited <= timeout:
            if not self.map_open():
                line = self.read_player(reference=reference)
                if line is not None:
                    return line
            self.task.sleep(step)
            waited += step
        return None

    def teleport_beacon(self, beacon, expect: Optional[str] = None) -> Optional[float]:
        """传送到一个信标：点信标 → 核对面板 → 快速旅行 → 读坐标确认。

        返回落地后与信标坐标的距离（游戏单位）；任何一步不成立返回 ``None``。
        比自己走过去省事，也是后面「跑图任务」的传送骨架。
        """
        name = expect or getattr(beacon, 'name', None)
        target = (float(beacon.x), float(beacon.y))
        result = self.click_point(target, expect=name)
        if result is None:
            return None
        if result.verified is False:
            self.log('面板不是「%s」，不传送' % (name,))
            return None
        if not self.travel():
            return None
        line = self.wait_world_coordinate(reference=target)
        if line is None:
            self.log('传送后读不到坐标，无法确认落点')
            return None
        best = math.hypot(line.x - target[0], line.y - target[1])
        # 单次 OCR 会漏字（实测把 11334 读成 1334），落点差得离谱就重读几次取最近的
        for _ in range(3):
            if best <= TELEPORT_OK_DISTANCE:
                break
            again = self.wait_world_coordinate(timeout=6.0, step=1.5)
            if again is None:
                break
            distance = math.hypot(again.x - target[0], again.y - target[1])
            if distance < best:
                best, line = distance, again
        self.log('落地 %s，距信标 %.0f 单位' % (line, best))
        return best

    def read_panel_title(self, box: Tuple[float, float, float, float] = PANEL_TITLE_BOX) -> Optional[str]:
        """识别点位详情面板的标题；环境没有 OCR 或识别失败时返回 ``None``。"""
        ocr = getattr(self.task, 'ocr', None)
        if not callable(ocr):
            return None
        x0, y0, x1, y1 = box
        try:
            boxes = ocr(x=x0, y=y0, to_x=x1, to_y=y1, match=None)
        except TypeError:
            # 老签名（位置参数/必填 match），别把整条链路带崩。
            try:
                boxes = ocr(x0, y0, x1, y1)
            except Exception as exc:
                self.log(f'面板标题识别失败：{exc}')
                return None
        except Exception as exc:
            self.log(f'面板标题识别失败：{exc}')
            return None
        texts = [str(getattr(item, 'name', '') or '') for item in (boxes or [])]
        text = ' '.join(part.strip() for part in texts if part.strip()).strip()
        return text or None

    def verify_panel(self, expected: str) -> Tuple[Optional[str], Optional[bool]]:
        """点完看一眼面板标题：返回 ``(标题, 是否命中)``。

        拿不到标题时返回 ``(None, None)``——宁可说「无法确认」，也不假装点对了。
        """
        title = self.read_panel_title()
        if not title:
            return None, None
        return title, name_matches(expected, title)

    # -- 主流程 -------------------------------------------------------------

    def click_world(self, player: Tuple[float, float], target: Tuple[float, float],
                    max_pans: int = 12, expect: Optional[str] = None) -> Optional[MapClickResult]:
        """在已打开的大地图上，把 ``target``（游戏坐标）点进屏幕并点一下。

        调用方负责先 ``open()`` + ``pin_zoom_out()``；这里滚动重定位直到目标落进
        可点区域，然后点击。返回实际点击的像素与中间拖动量。

        平移上限按「最远缩放下的跨图距离」给：钉到底时比例是 0.474 px/单位，一步最多
        :data:`MAX_PAN_STEP` = 380px，所以 12 步能覆盖 ~9600 单位——P3-④ 实测「传
        3200,1700」这类跨图目标需要 10 步（3800px），旧的 4 步上限只够 3200 单位，
        会在半路上就放弃（真机上表现为「传送到 小型信标 失败」）。

        ``expect`` 给了点位名就做落点自检（见 :meth:`verify_panel`）：未探索迷雾里
        没有图标，点下去只会弹「自定义标记」，这种假成功靠坐标是分辨不出来的。
        """
        pans = []
        if not self.map_open():
            self.log('当前不是大地图，放弃取点（避免在世界里乱滑）')
            return None
        # 地图会记住上次缩放等级，调用方就算忘了 pin 也不会算错比例。
        self.sync_scale()
        view = self.locate()
        if view is None:
            self.log('大地图里找不到玩家箭头，放弃取点')
            return None

        for _ in range(max_pans):
            px, py = view.to_screen(target[0], target[1], player[0], player[1])
            if in_safe_box(px, py, self.safe_box):
                self.task.click(int(round(px)), int(round(py)))
                self.task.sleep(0.9)
                title = verified = None
                if expect:
                    title, verified = self.verify_panel(expect)
                    if verified is False:
                        self.log(f'点到了 {px:.0f},{py:.0f} 但面板是「{title}」，不是「{expect}」')
                    elif verified is None:
                        self.log(f'点了 {px:.0f},{py:.0f}，面板标题读不出来，无法确认是否命中')
                return MapClickResult(px, py, view.pixels_per_unit, tuple(pans),
                                      panel_title=title, verified=verified)
            dx, dy = pan_to_reach(px, py, self.safe_box, MAX_PAN_STEP * self.factor,
                                  MIN_PAN_STEP * self.factor)
            before = (px, py)
            self.log(f'目标在 {px:.0f},{py:.0f}，先平移 {dx:.0f},{dy:.0f}')
            self.pan(dx, dy)
            pans.append((dx, dy))
            fresh = self.locate()
            if fresh is None:
                # 箭头被平移到画面外之后 locate() 会失手；pan() 已按 1:1 同步了 _ref，
                # 拿它当推算视图继续走——这里要是当成「地图没动」，跨图平移就永远走不完。
                if self._ref is None:
                    self.log('箭头丢了，也不知道地图被拖了多远，放弃点击')
                    return None
                view = MapView(self._ref[0], self._ref[1], self.pixels_per_unit)
                continue
            view = fresh
            npx, npy = view.to_screen(target[0], target[1], player[0], player[1])
            if abs(npx - before[0]) < 1.0 and abs(npy - before[1]) < 1.0:
                self.log(f'平移 {dx:.0f},{dy:.0f} 后地图没动（{before[0]:.0f},{before[1]:.0f}'
                         f' → {npx:.0f},{npy:.0f}），多半已经到地图边界，放弃点击')
                return None

        px, py = view.to_screen(target[0], target[1], player[0], player[1])
        self.log(f'平移 {len(pans)} 次后目标仍在 {px:.0f},{py:.0f}，放弃点击')
        return None
