"""传送锚点（信标）数据：从库街区缓存的点位文件里挑出来，并算「离玩家最近的是哪个」。

为什么单独一层：P3 之前的结论是「传送锚点不在 ``position-8.json``」，实测**是有的**——
那一层里 488 个 kind 中含 `小型信标`（208 个）与 `中枢信标`（40 个），另外几个分层
（``position-900`` … ``position-912``）里还有 60 多个，合计 248 个可传送点。命名上
鸣潮叫「信标」，所以按名字挑，不按 id 猜。

数据来源与 :mod:`kuro_map_data` 一致：``%TEMP%\\kuro_probe_p0\\<资源版本>\\position-<层>.json``，
每层是一个 list，元素形如::

    {"name": "小型信标", "location": [{"x": 1212700, "y": -303300, "id": ..., "level": 3, ...}]}

``x`` / ``y`` 是游戏坐标 ×100。这一层不依赖 numpy / cv2，纯数据。
"""

from __future__ import annotations

import glob
import json
import math
import os
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence, Tuple

from .kuro_map_data import default_cache_dir

#: 可传送点位在库街区里的名字（鸣潮里叫「信标」）。
BEACON_NAMES = ('小型信标', '中枢信标')

#: 库街区坐标 → 游戏坐标的倍数（点位里存的是 ×100 的整数）。
KURO_PER_UNIT = 100.0


@dataclass(frozen=True)
class Beacon:
    """一个可传送点。``x`` / ``y`` 已是游戏坐标（已除过 100）。

    ``level`` 在数据里并不总是整数（有 ``'-2/1'`` 这种「地下2层/1层」的写法），
    所以整数取不出来时记 0，原文放进 ``level_text``。
    """

    name: str
    x: float
    y: float
    layer: str = ''
    beacon_id: int = 0
    level: int = 0
    level_text: str = ''
    description: str = ''

    def distance_to(self, point: Tuple[float, float]) -> float:
        return math.hypot(self.x - point[0], self.y - point[1])


def parse_layer(payload: Iterable[dict], layer: str = '',
                names: Sequence[str] = BEACON_NAMES) -> List[Beacon]:
    """从一层 ``position-*.json`` 的内容里挑出信标。"""
    wanted = set(names)
    out: List[Beacon] = []
    for kind in payload or []:
        if (kind.get('name') or '') not in wanted:
            continue
        for loc in kind.get('location') or []:
            try:
                x = float(loc.get('x', 0)) / KURO_PER_UNIT
                y = float(loc.get('y', 0)) / KURO_PER_UNIT
            except (TypeError, ValueError):
                continue
            out.append(Beacon(
                name=str(kind.get('name')),
                x=x,
                y=y,
                layer=layer,
                beacon_id=_as_int(loc.get('id')),
                level=_as_int(loc.get('level')),
                level_text=str(loc.get('level') or ''),
                description=str(loc.get('description') or kind.get('description') or ''),
            ))
    return out


def _as_int(value) -> int:
    """数据里的 ``id`` / ``level`` 可能是数字、数字串，也可能根本不合法。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def probe_cache_dirs() -> List[str]:
    """抓取脚本留下的临时缓存目录（``%TEMP%/kuro_probe_p0/<资源版本>/``）。"""
    root = os.path.join(os.environ.get('TEMP') or os.environ.get('TMP') or '', 'kuro_probe_p0')
    if not os.path.isdir(root):
        return []
    return sorted(path for path in glob.glob(os.path.join(root, '*')) if os.path.isdir(path))


def load_beacons(cache_dir: Optional[str] = None,
                 names: Sequence[str] = BEACON_NAMES) -> List[Beacon]:
    """读缓存目录下所有分层文件，返回全部信标。

    默认目录（``configs/explore/kuro``）里没有时，会顺手看一眼抓取脚本留在临时目录
    的那份——开发机上往往是那份才是最新的。
    """
    roots = [cache_dir] if cache_dir else [default_cache_dir()] + probe_cache_dirs()
    for root in roots:
        found = _load_dir(root, names)
        if found:
            return found
    return []


def _load_dir(root, names: Sequence[str]) -> List[Beacon]:
    beacons: List[Beacon] = []
    for path in sorted(glob.glob(os.path.join(str(root), 'position-*.json'))):
        try:
            with open(path, 'r', encoding='utf-8') as handle:
                payload = json.load(handle)
        except (OSError, ValueError):
            continue
        layer = os.path.basename(path)[len('position-'):-len('.json')]
        beacons.extend(parse_layer(payload, layer=layer, names=names))
    return beacons


def nearest(beacons: Sequence[Beacon], point: Tuple[float, float],
            limit: int = 1) -> List[Beacon]:
    """按距离升序取最近的 ``limit`` 个。"""
    ordered = sorted(beacons, key=lambda beacon: beacon.distance_to(point))
    if limit <= 0:
        return []
    return ordered[:limit]


def nearest_beacon(beacons: Sequence[Beacon], point: Tuple[float, float]) -> Optional[Beacon]:
    """最近的一个；没有数据时返回 ``None``。"""
    found = nearest(beacons, point, limit=1)
    return found[0] if found else None


def dedupe(beacons: Iterable[Beacon], tolerance: float = 5.0) -> List[Beacon]:
    """同一个信标可能在不同分层文件里重复出现，按坐标去重（5 单位内算同一个）。"""
    kept: List[Beacon] = []
    for beacon in beacons:
        if any(abs(beacon.x - other.x) <= tolerance and abs(beacon.y - other.y) <= tolerance
               for other in kept):
            continue
        kept.append(beacon)
    return kept
