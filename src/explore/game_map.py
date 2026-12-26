"""库街区点位 -> 游戏大地图点击像素（P1，实机验证过的换算）。

2026-12-26 在云鸣潮实机（1600x900，沉落海 / 旧伊甸 / 卡文迪什公馆）逐条验过：

1. **坐标同一口径，只差 100 倍**：库街区 ``position.json`` 的 ``x/y`` 与游戏左下角读数
   是同一个坐标系，``库街区 = 游戏 * 100``。证据：玩家读数 ``12032,-2926`` 时，
   最近点位是「臻选藏品」服务柜台 ``(1202500,-292100)``，相距 781 库街区单位
   = 7.8 游戏单位（就在身边的柜台）；换成「遗恨的葬列·波莱莫斯」(世界 Boss)
   则正好 391.2 单位，与地图上图标到玩家的像素距离吻合到 0.5%。
2. **大地图打开时以玩家为中心**：黄色玩家箭头质心实测 ``(798.0, 450.3)``，
   画面中心 ``(800, 450)``；2px 偏差来自箭头图形本身不对称，不是地图偏移。
3. **换算只差一个比例**：``像素 = 箭头像素 + (点位 - 玩家) * scale``，两轴同号
   （游戏 +y 对应屏幕向下）。默认缩放下 ``scale ≈ 1.0`` 像素/游戏单位。

   .. note:: 2026-12-26 勘误——P1 文档里写的「Boss 距玩家 387.58 单位 / 比例
      1.0051 / 1.0096 / 0.992」是分母算错带出来的偏差。真正距离是
      **391.22 单位**（Boss ``(12421.56, -2962.01)``，玩家 ``(12032, -2926)``，
      Δ=(389.56, −36.01)），用它重算两帧实测比例是 **1.0001 / 0.9958**，
      即默认缩放就是干净的 1.0 px/单位。同理「小型信标距玩家 13.5 单位」
      实为 **143.1 单位**。结论方向不变，只是误差比当初估的更小。

所以「给一个库街区点位，在游戏大地图上点过去」= 读玩家坐标 + ``/100`` + 乘比例 + 加箭头像素。
比例随地图缩放等级变化，所以 :class:`MapView` 把它作为参数带在身上，并给出
:func:`solve_scale` 用一两个已知点位现解（Boss、地标、小型信标这类唯一命名的点最稳）。

这一层只做数学，不碰 ok-script 运行时，任何一步失败都不影响现有功能。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence, Tuple

import numpy as np

#: 库街区点位坐标 / 游戏坐标（游戏读数是「米」，库街区是「厘米」）。
KURO_PER_GAME_UNIT = 100.0

#: 默认缩放下实测的像素/游戏单位（两帧独立样本 1.0001 / 0.9958，取整为 1.0）。
REFERENCE_PIXELS_PER_UNIT = 1.0

#: 上面那个比例对应的参考客户区（HUD 统一缩放的基准）。
REFERENCE_SIZE = (1600, 900)


def kuro_to_game(x: float, y: float) -> Tuple[float, float]:
    """库街区点位坐标 -> 游戏坐标（米）。"""
    return x / KURO_PER_GAME_UNIT, y / KURO_PER_GAME_UNIT


def game_to_kuro(x: float, y: float) -> Tuple[float, float]:
    """游戏坐标（米）-> 库街区点位坐标。"""
    return x * KURO_PER_GAME_UNIT, y * KURO_PER_GAME_UNIT


def scaled_scale(pixels_per_unit: float, width: int, height: int) -> float:
    """按客户区尺寸换算比例：HUD 走统一缩放 ``min(W/1600, H/900)``。"""
    factor = min(width / REFERENCE_SIZE[0], height / REFERENCE_SIZE[1])
    return pixels_per_unit * factor


@dataclass(frozen=True)
class MapView:
    """大地图上「游戏坐标 -> 屏幕像素」的仿射：以玩家箭头为原点、等比缩放、无旋转。

    ``ref_px`` 是玩家箭头在截图里的像素位置；``pixels_per_unit`` 是当前缩放等级下
    1 个游戏单位折合多少像素。
    """

    ref_x: float
    ref_y: float
    pixels_per_unit: float

    def __post_init__(self) -> None:
        if not np.isfinite(self.pixels_per_unit) or self.pixels_per_unit <= 0:
            raise ValueError(f'像素/单位比例非法：{self.pixels_per_unit!r}')

    @classmethod
    def player_centered(
        cls,
        player_x: float,
        player_y: float,
        width: int = REFERENCE_SIZE[0],
        height: int = REFERENCE_SIZE[1],
        pixels_per_unit: float = REFERENCE_PIXELS_PER_UNIT,
    ) -> 'MapView':
        """刚按 ``m`` 打开的大地图：玩家在画面正中。"""
        return cls(width / 2.0, height / 2.0, scaled_scale(pixels_per_unit, width, height))

    def to_screen(self, game_x: float, game_y: float, player_x: float, player_y: float) -> Tuple[float, float]:
        """点位游戏坐标 -> 屏幕像素（玩家坐标用于算相对位移）。"""
        return (
            self.ref_x + (game_x - player_x) * self.pixels_per_unit,
            self.ref_y + (game_y - player_y) * self.pixels_per_unit,
        )

    def to_game(self, px: float, py: float, player_x: float, player_y: float) -> Tuple[float, float]:
        """屏幕像素 -> 游戏坐标（反解，做校验用）。"""
        return (
            player_x + (px - self.ref_x) / self.pixels_per_unit,
            player_y + (py - self.ref_y) / self.pixels_per_unit,
        )

    def kuro_to_screen(self, kx: float, ky: float, player_x: float, player_y: float) -> Tuple[float, float]:
        """库街区点位坐标直接算屏幕像素。"""
        game_x, game_y = kuro_to_game(kx, ky)
        return self.to_screen(game_x, game_y, player_x, player_y)

    def is_visible(
        self,
        px: float,
        py: float,
        width: int = REFERENCE_SIZE[0],
        height: int = REFERENCE_SIZE[1],
        margin: float = 40.0,
    ) -> bool:
        """点位是否落在可点区域里（留边距，避开顶栏/左列/底部按钮）。"""
        return margin <= px <= width - margin and margin <= py <= height - margin


def solve_scale(samples: Iterable[Tuple[float, float, float, float]]) -> Tuple[float, float]:
    """用 ``(game_dx, game_dy, px_dx, px_dy)`` 样本最小二乘解 ``pixels_per_unit``。

    只解一个未知量（等比、无旋转、两轴同号），返回 ``(scale, rms_px)``。
    样本退化（相对位移全为零）会抛 ``ValueError``。
    """
    rows: list = []
    values: list = []
    for game_dx, game_dy, px_dx, px_dy in samples:
        rows.append([game_dx, game_dy])
        values.append([px_dx, px_dy])
    if len(rows) < 1:
        raise ValueError('至少需要 1 个比例样本')
    design = np.asarray(rows, dtype=np.float64)
    target = np.asarray(values, dtype=np.float64)
    if not np.any(np.abs(design) > 1e-9):
        raise ValueError('比例样本退化（相对位移为零），解不出缩放')
    # 单未知量最小二乘 scale = <d, p> / <d, d>
    scale = float(np.sum(design * target) / np.sum(design * design))
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError(f'解出的比例非法：{scale!r}')
    predicted = design * scale
    errors = np.hypot(predicted[:, 0] - target[:, 0], predicted[:, 1] - target[:, 1])
    return scale, float(np.sqrt(np.mean(np.square(errors))))
