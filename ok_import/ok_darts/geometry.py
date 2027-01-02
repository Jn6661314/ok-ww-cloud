"""Dartboard polar geometry and optimal Straight-Out checkout solver.

Calibrated from 1920x1080 gameplay frames of Wuthering Waves (飞镖台·旧伊甸).
All radii scale uniformly with `frame_height / 1080.0` around the screen center,
so the mapping stays accurate across 1280x720, 1920x1080, 2560x1440, 4K, and 21:9.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, List, Optional, Tuple

# Standard clock-order dartboard starting at 12 o'clock (-90 deg), 18 deg per sector.
SECTORS: Tuple[int, ...] = (
    20, 1, 18, 4, 13, 6, 10, 15, 2, 17,
    3, 19, 7, 16, 8, 11, 14, 9, 12, 5,
)
SECTOR_INDEX: Dict[int, int] = {val: idx for idx, val in enumerate(SECTORS)}

# Reference 1920x1080 calibration measurements from unobstructed board (f_54_0.png).
REF_HEIGHT = 1080.0
REF_CENTER_DX = 958.87 - 960.0   # -1.13 px
REF_CENTER_DY = 541.69 - 540.0   # +1.69 px

# Measured ring boundaries in 1080p pixels:
#   Inner Bull (50):    0 ..  23 px   (target r =   0.0)
#   Outer Bull (25):   26 ..  50 px   (target r =  38.0)
#   Inner Single (1x): 53 .. 229 px   (target r = 140.0)
#   Triple (3x):      231 .. 269 px   (target r = 250.5, width ~38 px)
#   Outer Single (1x):272 .. 384 px   (target r = 328.0, width ~112 px, arc ~103 px)
#   Double (2x):      385 .. 426 px   (target r = 406.5, width ~41 px)
R_INNER_BULL_EDGE = 23.0
R_OUTER_BULL_IN = 26.0
R_OUTER_BULL_OUT = 50.0
R_TRIPLE_IN = 231.0
R_TRIPLE_OUT = 269.0
R_DOUBLE_IN = 385.0
R_DOUBLE_OUT = 426.0

R_TARGET_INNER_BULL = 0.0
R_TARGET_OUTER_BULL = 38.0
R_TARGET_INNER_SINGLE = 140.0
R_TARGET_TRIPLE = 250.5
R_TARGET_OUTER_SINGLE = 328.0
R_TARGET_DOUBLE = 406.5


@dataclass(frozen=True)
class DartTarget:
    """A concrete physical target spot on the dartboard."""

    code: str            # e.g. "T20", "S1", "D16", "DBULL", "SBULL"
    label: str           # Chinese human-readable label, e.g. "三倍20"
    score: int           # Points awarded on hit (1..60)
    ring: str            # "DBULL" | "SBULL" | "OS" | "IS" | "D" | "T"
    sector: int          # 1..20, or 25 for bulls
    radius_1080: float   # Radial distance from bullseye in 1080p pixels
    angle_deg: float     # Angle in degrees (0=right, -90=top/20, +90=bottom/3)
    safety_rank: int     # Higher = larger landing area (safer if slight timing slip)
    tol_1080: float      # Aiming convergence tolerance in 1080p pixels

    def pixel_pos(self, frame_w: int, frame_h: int) -> Tuple[float, float]:
        """Return target (x, y) in pixels for a frame of size (frame_w, frame_h)."""
        s = frame_h / REF_HEIGHT
        cx = frame_w * 0.5 + REF_CENTER_DX * s
        cy = frame_h * 0.5 + REF_CENTER_DY * s
        rad = math.radians(self.angle_deg)
        r = self.radius_1080 * s
        return (cx + r * math.cos(rad), cy + r * math.sin(rad))

    def tolerance_px(self, frame_h: int) -> float:
        return max(2.5, self.tol_1080 * (frame_h / REF_HEIGHT))


def _build_all_targets() -> List[DartTarget]:
    targets: List[DartTarget] = [
        DartTarget(
            code="DBULL",
            label="靶心(50)",
            score=50,
            ring="DBULL",
            sector=25,
            radius_1080=R_TARGET_INNER_BULL,
            angle_deg=-90.0,
            safety_rank=30,
            tol_1080=5.0,
        ),
        DartTarget(
            code="SBULL",
            label="外靶心(25)",
            score=25,
            ring="SBULL",
            sector=25,
            radius_1080=R_TARGET_OUTER_BULL,
            angle_deg=-90.0,
            safety_rank=20,
            tol_1080=4.0,
        ),
    ]
    for idx, sec in enumerate(SECTORS):
        ang = -90.0 + idx * 18.0
        # Outer single: massive 112x103 px area -> safest possible 1x target!
        targets.append(
            DartTarget(
                code=f"S{sec}",
                label=f"单倍{sec}",
                score=sec,
                ring="OS",
                sector=sec,
                radius_1080=R_TARGET_OUTER_SINGLE,
                angle_deg=ang,
                safety_rank=100,
                tol_1080=12.0,
            )
        )
        # Double ring: ~41x127 px -> slightly larger than Triple (~38x78 px)
        targets.append(
            DartTarget(
                code=f"D{sec}",
                label=f"双倍{sec}",
                score=sec * 2,
                ring="D",
                sector=sec,
                radius_1080=R_TARGET_DOUBLE,
                angle_deg=ang,
                safety_rank=55,
                tol_1080=5.0,
            )
        )
        # Triple ring: ~38x78 px
        targets.append(
            DartTarget(
                code=f"T{sec}",
                label=f"三倍{sec}",
                score=sec * 3,
                ring="T",
                sector=sec,
                radius_1080=R_TARGET_TRIPLE,
                angle_deg=ang,
                safety_rank=45,
                tol_1080=4.5,
            )
        )
    return targets


ALL_TARGETS: Tuple[DartTarget, ...] = tuple(_build_all_targets())
TARGET_BY_CODE: Dict[str, DartTarget] = {t.code: t for t in ALL_TARGETS}

# Best (safest) single-dart target for each achievable 1-dart score (1..60).
BEST_ONE_DART: Dict[int, DartTarget] = {}
for _t in ALL_TARGETS:
    _prev = BEST_ONE_DART.get(_t.score)
    if _prev is None or _t.safety_rank > _prev.safety_rank:
        BEST_ONE_DART[_t.score] = _t

# Unique score choices ordered descending by score (preferring T20 first when tied).
_SCORE_OPTIONS: Tuple[DartTarget, ...] = tuple(
    sorted(BEST_ONE_DART.values(), key=lambda t: (t.score, t.safety_rank), reverse=True)
)


@lru_cache(maxsize=1024)
def _min_darts_and_best_first(remaining: int) -> Tuple[int, int, DartTarget]:
    """Return (min_darts, tiebreak_quality, best_target) for Straight-Out X01.

    Under Wuthering Waves rules, ANY exact finish to 0 wins (no Double-Out required),
    and scoring > remaining busts.
    """
    if remaining <= 0:
        return (0, 0, TARGET_BY_CODE["T20"])

    # Direct 1-dart checkout: pick the largest-area segment giving exact remaining score!
    if remaining in BEST_ONE_DART:
        t = BEST_ONE_DART[remaining]
        return (1, t.safety_rank, t)

    # High scores (> 120): always throw T20 (60) to maximize progress & trigger Hat-Trick (180).
    if remaining > 120:
        t20 = TARGET_BY_CODE["T20"]
        sub_d, sub_q, _ = _min_darts_and_best_first(remaining - 60)
        return (1 + sub_d, sub_q, t20)

    # Mid/endgame (23..120 not finishable in 1 dart):
    # Minimize total darts to 0; among equal minimum darts, maximize safety of the
    # finishing sequence (and prefer T20 when still tied for speed/consistency).
    best_key = None
    best_res = None
    for cand in _SCORE_OPTIONS:
        if cand.score >= remaining:
            continue
        rem2 = remaining - cand.score
        sub_d, sub_q, _ = _min_darts_and_best_first(rem2)
        total_d = 1 + sub_d
        # Preference order:
        #   1) fewest darts to checkout
        #   2) safest next/checkout target (prefer leaving wide Outer Single 1..20!)
        #   3) safest current dart
        #   4) higher current score (prefers T20 when equally optimal)
        key = (-total_d, sub_q, cand.safety_rank, cand.score)
        if best_key is None or key > best_key:
            best_key = key
            best_res = (total_d, min(cand.safety_rank, sub_q), cand)

    assert best_res is not None
    return best_res


def choose_target(remaining_score: int) -> DartTarget:
    """Choose the mathematically optimal target for the given remaining score (1..701)."""
    score = max(1, int(remaining_score))
    _, _, target = _min_darts_and_best_first(score)
    return target


def score_at_pixel(x: float, y: float, frame_w: int, frame_h: int) -> Tuple[int, str]:
    """Evaluate which dartboard segment and score a pixel (x, y) falls into."""
    s = frame_h / REF_HEIGHT
    cx = frame_w * 0.5 + REF_CENTER_DX * s
    cy = frame_h * 0.5 + REF_CENTER_DY * s
    dx = x - cx
    dy = y - cy
    r = math.hypot(dx, dy) / s

    if r <= R_INNER_BULL_EDGE:
        return (50, "DBULL")
    if r <= R_OUTER_BULL_OUT:
        return (25, "SBULL")
    if r > R_DOUBLE_OUT:
        return (0, "MISS")

    # Angle clockwise from 12 o'clock (-90 deg)
    ang = (math.degrees(math.atan2(dy, dx)) + 90.0 + 9.0) % 360.0
    sector = SECTORS[int(ang // 18.0) % 20]

    if R_TRIPLE_IN <= r <= R_TRIPLE_OUT:
        return (sector * 3, f"T{sector}")
    if R_DOUBLE_IN <= r <= R_DOUBLE_OUT:
        return (sector * 2, f"D{sector}")
    return (sector, f"S{sector}")
