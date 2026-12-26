"""HUD 参考布局：1600x900 基准映射到真实客户区像素。

为什么不是「按宽高分别缩放」：鸣潮把 HUD 放在**一个统一缩放**下，每个控件再贴
自己那一侧的边（左上、左下、居中）。所以在 16:10 的客户区上，小地图宽度只跟
``min(W/1600, H/900)`` 有关，而坐标读数贴着底边、大地图缩放条居中。这三条都是在
实机多分辨率下量出来的，不是推的：

* 2560x1600 上小地图直径 246px＝154 * 2560/1600，而不是 154 * 1600/900 = 274；
  取三条弦测过（y=150/177/200），只有宽度比能同时对上。
* 2560x1440 与 2560x1600 上左上角那簇控件像素位置完全一样 → 贴上边。
* 坐标读数到客户区底边的空隙在两种画幅下都保持 8..33px → 贴下边。
* 大地图缩放条（+/- 与手柄胶囊）是**以客户区中心**为基准偏移的，不贴下边。

这里只保留 P0 用得到的三块（小地图、坐标读数框、坐标 CTC 长条）。数值是参考
布局里的原始像素，换算交给 :meth:`Layout.map_box`。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple, Tuple

REFERENCE_WIDTH = 1600.0
REFERENCE_HEIGHT = 900.0

#: CTC 模型输入尺寸（宽, 高）。
CTC_WIDTH = 320
CTC_HEIGHT = 32


class Box(NamedTuple):
    """参考布局下的一个矩形，附带贴边方式。

    ``anchor_x``：``left`` / ``center`` / ``right``；``anchor_y``：``top`` / ``center`` / ``bottom``。
    """

    x1: float
    y1: float
    x2: float
    y2: float
    anchor_x: str = 'left'
    anchor_y: str = 'top'

    @property
    def width(self) -> float:
        return self.x2 - self.x1

    @property
    def height(self) -> float:
        return self.y2 - self.y1


class Pixels(NamedTuple):
    """真实客户区下的像素矩形（左闭右开，已取整并裁进画面）。"""

    x1: int
    y1: int
    x2: int
    y2: int

    @property
    def width(self) -> int:
        return self.x2 - self.x1

    @property
    def height(self) -> int:
        return self.y2 - self.y1

    def crop(self, frame):
        """裁出该矩形；``frame`` 只需支持 ``frame[y1:y2, x1:x2]``。"""
        return frame[self.y1:self.y2, self.x1:self.x2]


#: 小地图圆形区域（左上角那簇），贴上边 + 左边。
MINIMAP = Box(30, 23, 184, 177, 'left', 'top')

#: 坐标读数外框（含左侧留白，给负号用），贴下边 + 左边。
COORDINATE_READOUT = Box(20, 865, 160, 900, 'left', 'bottom')

#: CTC 用的那一行坐标（比外框更靠下、更宽），贴下边 + 左边。
CTC_COORDINATE_LINE = Box(20, 878, 400, 899, 'left', 'bottom')


def ctc_strip_width(line_height: int) -> int:
    """CTC 长条宽度：行高的 10 倍，至少 16px。

    CTC 输入要求 10:1 的长宽比，行高确定后宽度就固定了；取 ``min`` 是为了在窄画幅上
    不要把右侧用不到的画面带进来。
    """
    return max(16, int(line_height) * 10)


@dataclass(frozen=True)
class Layout:
    """一次客户区尺寸下的布局换算。"""

    width: int
    height: int

    @property
    def scale(self) -> float:
        """统一缩放：两个方向取小。

        3840x2160 这类 16:9 客户区两个比值相等，只有非 16:9 才能区分；实测支持
        ``min`` 这一支。
        """
        return min(self.width / REFERENCE_WIDTH, self.height / REFERENCE_HEIGHT)

    def map_x(self, value: float, anchor: str = 'left') -> float:
        if anchor == 'left':
            return value * self.scale
        if anchor == 'right':
            return self.width - (REFERENCE_WIDTH - value) * self.scale
        if anchor == 'center':
            return self.width / 2 + (value - REFERENCE_WIDTH / 2) * self.scale
        raise ValueError(f'unknown anchor_x: {anchor!r}')

    def map_y(self, value: float, anchor: str = 'top') -> float:
        if anchor == 'top':
            return value * self.scale
        if anchor == 'bottom':
            return self.height - (REFERENCE_HEIGHT - value) * self.scale
        if anchor == 'center':
            return self.height / 2 + (value - REFERENCE_HEIGHT / 2) * self.scale
        raise ValueError(f'unknown anchor_y: {anchor!r}')

    def map_box(self, box: Box) -> Pixels:
        """换算成像素矩形，取整后裁进画面。

        两端分别按自己的锚点换算再排序，这样 ``right`` / ``bottom`` 锚的框在非 16:9
        画幅上不会翻边。
        """
        xs = sorted((self.map_x(box.x1, box.anchor_x), self.map_x(box.x2, box.anchor_x)))
        ys = sorted((self.map_y(box.y1, box.anchor_y), self.map_y(box.y2, box.anchor_y)))
        x1 = max(0, min(self.width, round(xs[0])))
        x2 = max(0, min(self.width, round(xs[1])))
        y1 = max(0, min(self.height, round(ys[0])))
        y2 = max(0, min(self.height, round(ys[1])))
        return Pixels(x1, y1, x2, y2)

    def coordinate_boxes(self) -> Tuple[Pixels, Pixels]:
        """返回 ``(坐标读数框, CTC 长条)``，已按 10:1 收窄长条宽度。"""
        readout = self.map_box(COORDINATE_READOUT)
        strip = self.map_box(CTC_COORDINATE_LINE)
        return readout, self.clamp_ctc_strip(strip)

    @staticmethod
    def clamp_ctc_strip(strip: Pixels) -> Pixels:
        """把长条宽度收到 ``ctc_strip_width(高)`` 以内，保留左边。"""
        limit = ctc_strip_width(strip.height)
        if strip.width <= limit:
            return strip
        return Pixels(strip.x1, strip.y1, strip.x1 + limit, strip.y2)


def layout_for(width: int, height: int) -> Layout:
    """按客户区尺寸取布局；尺寸非法时抛 ``ValueError``。"""
    if width <= 0 or height <= 0:
        raise ValueError(f'invalid client size: {width}x{height}')
    return Layout(int(width), int(height))
