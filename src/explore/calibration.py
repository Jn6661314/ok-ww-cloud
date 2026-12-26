"""游戏世界坐标 <-> 库街区地图像素的线性校准。

库街区的点位用「原始地图坐标」记录，游戏内左下角读出的是「游戏坐标」，两者在同一个
state/场景里是固定线性关系::

    map = origin + scale * game

一个场景一组 ``(origin_x, origin_y, scale)``，两个方向共用一个 ``scale``（地图没被拉伸）。
这组参数用实机样本最小二乘解出来：在一张大地图截图上点几个已知坐标的位置，就得到若干
``(game, map)`` 对，:func:`solve` 把它们拟合成上面的三个数，:meth:`LinearCalibration.rms`
给出残差，用来判断这组样本能不能用（P0 门槛：RMS < 2px）。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, List, Sequence, Tuple

import numpy as np


@dataclass(frozen=True)
class Sample:
    """一个校准样本：同一地点在游戏里的坐标和在库街区地图上的像素位置。"""

    game_x: float
    game_y: float
    map_x: float
    map_y: float


@dataclass(frozen=True)
class LinearCalibration:
    """``map = origin + scale * game``。"""

    origin_x: float
    origin_y: float
    scale: float

    def world_to_map(self, x: float, y: float) -> Tuple[float, float]:
        return self.origin_x + self.scale * x, self.origin_y + self.scale * y

    def map_to_world(self, map_x: float, map_y: float) -> Tuple[float, float]:
        if self.scale == 0:
            raise ZeroDivisionError('scale 为 0，无法反解世界坐标')
        return (map_x - self.origin_x) / self.scale, (map_y - self.origin_y) / self.scale

    def residuals(self, samples: Iterable[Sample]) -> List[float]:
        """每个样本的点距残差（像素）。"""
        errors = []
        for sample in samples:
            predicted_x, predicted_y = self.world_to_map(sample.game_x, sample.game_y)
            errors.append(float(np.hypot(predicted_x - sample.map_x, predicted_y - sample.map_y)))
        return errors

    def rms(self, samples: Sequence[Sample]) -> float:
        errors = self.residuals(samples)
        if not errors:
            return float('nan')
        return float(np.sqrt(np.mean(np.square(errors))))

    def max_error(self, samples: Sequence[Sample]) -> float:
        errors = self.residuals(samples)
        return max(errors) if errors else float('nan')

    def is_usable(self, samples: Sequence[Sample], max_rms: float = 2.0) -> bool:
        """残差门槛：默认 2px。超过就说明样本点错了或画面缩放/裁切变了，不该拿去点地图。"""
        rms = self.rms(samples)
        return bool(rms == rms and rms <= max_rms)  # rms == rms 排除 nan

    def to_dict(self) -> dict:
        return {'originX': self.origin_x, 'originY': self.origin_y, 'scale': self.scale}

    @classmethod
    def from_dict(cls, data: dict) -> 'LinearCalibration':
        return cls(float(data['originX']), float(data['originY']), float(data['scale']))


def solve(samples: Sequence[Sample]) -> LinearCalibration:
    """最小二乘解 ``(origin_x, origin_y, scale)``；至少 2 个样本。

    未知量 3 个、每个样本给 2 个方程，两个样本即可定解，三个以上才有冗余残差可查。
    设计矩阵按行堆 ``[1, 0, gx]`` 与 ``[0, 1, gy]``，一次解出 x/y 原点与共用缩放。
    """
    rows: List[List[float]] = []
    targets: List[float] = []
    for sample in samples:
        rows.append([1.0, 0.0, sample.game_x])
        targets.append(sample.map_x)
        rows.append([0.0, 1.0, sample.game_y])
        targets.append(sample.map_y)
    if len(samples) < 2:
        raise ValueError('至少需要 2 个校准样本')

    design = np.asarray(rows, dtype=np.float64)
    values = np.asarray(targets, dtype=np.float64)
    solution, _residuals, rank, _singular = np.linalg.lstsq(design, values, rcond=None)
    if rank < 3:
        raise ValueError('校准样本退化（点位共线或重复），解不出唯一缩放')
    origin_x, origin_y, scale = (float(value) for value in solution)
    if not np.isfinite(scale) or scale == 0:
        raise ValueError(f'校准缩放非法：{scale!r}')
    return LinearCalibration(origin_x, origin_y, scale)
