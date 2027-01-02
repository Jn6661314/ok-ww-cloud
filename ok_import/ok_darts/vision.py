"""Resolution-adaptive computer vision for Wuthering Waves darts minigame.

Detects:
  1. Aiming crosshair center (cx, cy) via 4x-downsampled arc-Hough correlation +
     outer white ring (r=118.5 @ 1080p) sub-pixel refinement (background-agnostic,
     works even over bright yellow checkout highlights).
  2. Dynamic yellow Perfect zone [y_min, y_max] along the left timing arc (r=222 @ 1080p).
  3. Real-time white timing needle angle via combined band-notch + inner/outer
     protrusion + stationary temporal diff (100% tracking on real slow/fast gameplay).
  4. Screen phase (AIMING / SETTLEMENT / MENU / IN_MATCH_WAIT / OUT_OF_MATCH) and
     player remaining score OCR.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Optional, Tuple

import cv2
import numpy as np

try:
    from .geometry import REF_HEIGHT
except ImportError:
    from geometry import REF_HEIGHT

# Normalized HUD / button regions measured from 1920x1080 frames.
PLAYER_SCORE_RECT = (0.140, 0.155, 0.225, 0.220)
OPPONENT_SCORE_RECT = (0.140, 0.220, 0.225, 0.280)
ROUND_INFO_RECT = (0.030, 0.095, 0.230, 0.165)
RIGHT_DARTS_HEADER_RECT = (0.755, 0.320, 0.875, 0.380)
SKILL_BTN_RECT = (0.765, 0.032, 0.845, 0.085)

SETTLEMENT_TITLE_RECT = (0.440, 0.180, 0.605, 0.275)
SETTLEMENT_EXIT_RECT = (0.450, 0.855, 0.550, 0.918)
SETTLEMENT_EXIT_CLICK = (0.500, 0.886)

MENU_TITLE_RECT = (0.045, 0.035, 0.200, 0.095)
MENU_START_RECT = (0.755, 0.880, 0.880, 0.945)
MENU_START_CLICK = (0.815, 0.914)

# Crosshair & timing arc geometry at 1080p reference resolution.
ARC_RADIUS_1080 = 222.0
OUTER_RING_R_1080 = 118.5
ARC_DEG_START = 114.0
ARC_DEG_END = 246.0
ARC_NUM_SAMPLES = 133  # 1.0 degree resolution

DIGIT_RE = re.compile(r"\d+")


@dataclass
class AimObservation:
    """Detection result for a single frame during aiming."""

    detected: bool
    arc_score: float
    cx: float
    cy: float
    yellow_range: Optional[Tuple[float, float]]
    needle_deg: Optional[float]
    needle_peak: float
    strip: Optional[np.ndarray] = None  # (27, 133, 3) BGR strip for temporal diff


def _crop_norm(frame: np.ndarray, rect: Tuple[float, float, float, float]) -> np.ndarray:
    h, w = frame.shape[:2]
    x1 = max(0, min(w - 1, int(rect[0] * w)))
    y1 = max(0, min(h - 1, int(rect[1] * h)))
    x2 = max(x1 + 1, min(w, int(rect[2] * w)))
    y2 = max(y1 + 1, min(h, int(rect[3] * h)))
    return frame[y1:y2, x1:x2]


def _largest_contiguous_run(mask: np.ndarray, max_gap: int = 5) -> Optional[Tuple[int, int]]:
    """Find the largest contiguous True run in a 1D boolean array, bridging gaps <= max_gap.

    Bridging small gaps (<= 5 deg) handles the moving needle briefly cutting across the
    yellow band without splitting the detected yellow zone in half.
    """
    idx = np.where(mask)[0]
    if len(idx) < 6:
        return None
    best_start = int(idx[0])
    best_end = int(idx[0])
    cur_start = int(idx[0])
    cur_end = int(idx[0])
    for v in idx[1:]:
        vi = int(v)
        if vi - cur_end <= max_gap:
            cur_end = vi
        else:
            if (cur_end - cur_start) > (best_end - best_start):
                best_start, best_end = cur_start, cur_end
            cur_start = cur_end = vi
    if (cur_end - cur_start) > (best_end - best_start):
        best_start, best_end = cur_start, cur_end
    if (best_end - best_start) < 8:
        return None
    return (best_start, best_end)


class DartsVision:
    """Fast CV recognizer for crosshair localization, timing arc, and HUD state."""

    def __init__(self) -> None:
        self._degs = np.linspace(ARC_DEG_START, ARC_DEG_END, ARC_NUM_SAMPLES, dtype=np.float32)
        rads = np.deg2rad(self._degs)
        self._ca = np.cos(rads)
        self._sa = np.sin(rads)

        ring_rads = np.deg2rad(np.linspace(0.0, 355.0, 72, dtype=np.float32))
        self._cc = np.cos(ring_rads)
        self._sc = np.sin(ring_rads)

        # Cached downsampled arc-Hough kernel keyed by frame_h
        self._kernel_h: int = 0
        self._kernel: Optional[np.ndarray] = None
        self._kernel_k: int = 0
        self._down_scale: int = 4

    def _ensure_kernel(self, frame_h: int) -> Tuple[np.ndarray, int, int]:
        if self._kernel is not None and self._kernel_h == frame_h:
            return self._kernel, self._kernel_k, self._down_scale

        # Keep downsampled height ~270 px for <4 ms runtime at any resolution
        scale = max(2, int(round(frame_h / 270.0)))
        s = frame_h / REF_HEIGHT
        r_s = (ARC_RADIUS_1080 * s) / scale
        k = int(math.ceil(r_s)) + 5
        size = 2 * k + 1
        kernel = np.zeros((size, size), dtype=np.float32)
        for deg in np.linspace(132.0, 228.0, 97):
            rad = np.deg2rad(deg)
            for dr in (-1.0, 0.0, 1.0):
                kx = int(round(k + (r_s + dr) * np.cos(rad)))
                ky = int(round(k + (r_s + dr) * np.sin(rad)))
                if 0 <= kx < size and 0 <= ky < size:
                    kernel[ky, kx] = 1.0
        total = float(kernel.sum())
        if total > 0:
            kernel /= total

        self._kernel_h = frame_h
        self._kernel = kernel
        self._kernel_k = k
        self._down_scale = scale
        return kernel, k, scale

    def _refine_center(self, gray: np.ndarray, cx: float, cy: float, s: float) -> Tuple[float, float]:
        """Refine crosshair center to +-0.5 px using the crisp outer white ring (r=118.5*s)."""
        h, w = gray.shape
        r_mid = OUTER_RING_R_1080 * s
        r_in = (OUTER_RING_R_1080 - 3.5) * s
        r_out = (OUTER_RING_R_1080 + 3.5) * s
        rad_search = max(3, int(round(5.0 * s)))

        best_score = -1e9
        best_x, best_y = cx, cy
        ox_mid = r_mid * self._cc
        oy_mid = r_mid * self._sc
        ox_in = r_in * self._cc
        oy_in = r_in * self._sc
        ox_out = r_out * self._cc
        oy_out = r_out * self._sc

        for dy in range(-rad_search, rad_search + 1):
            ty = cy + dy
            ym = np.clip(np.round(ty + oy_mid).astype(np.int32), 0, h - 1)
            yi = np.clip(np.round(ty + oy_in).astype(np.int32), 0, h - 1)
            yo = np.clip(np.round(ty + oy_out).astype(np.int32), 0, h - 1)
            for dx in range(-rad_search, rad_search + 1):
                tx = cx + dx
                xm = np.clip(np.round(tx + ox_mid).astype(np.int32), 0, w - 1)
                xi = np.clip(np.round(tx + ox_in).astype(np.int32), 0, w - 1)
                xo = np.clip(np.round(tx + ox_out).astype(np.int32), 0, w - 1)
                score = float((gray[ym, xm] - 0.5 * (gray[yi, xi] + gray[yo, xo])).mean())
                if score > best_score:
                    best_score = score
                    best_x, best_y = tx, ty
        return best_x, best_y

    def _sample_arc_strip(
        self, frame: np.ndarray, cx: float, cy: float, s: float
    ) -> Tuple[np.ndarray, np.ndarray]:
        """Sample BGR pixels along radii 196..248 (scaled by s) x 133 angles -> (27, 133, 3) + valid_angles mask."""
        h, w = frame.shape[:2]
        rs = (np.arange(196.0, 250.0, 2.0, dtype=np.float32) * s)[:, None]
        raw_x = cx + rs * self._ca[None, :]
        raw_y = cy + rs * self._sa[None, :]
        # Angle is valid if the full radial span fits inside the frame (avoids row-0/row-h clip artifacts)
        valid_angles = (
            (raw_x >= 2.0) & (raw_x <= w - 3.0) & (raw_y >= 2.0) & (raw_y <= h - 3.0)
        ).all(axis=0)
        xs = np.clip(np.round(raw_x).astype(np.int32), 0, w - 1)
        ys = np.clip(np.round(raw_y).astype(np.int32), 0, h - 1)
        return frame[ys, xs], valid_angles

    def _analyze_arc_strip(
        self,
        strip: np.ndarray,
        prev_strip: Optional[np.ndarray] = None,
        valid_angles: Optional[np.ndarray] = None,
    ) -> Tuple[Optional[Tuple[float, float]], int, Optional[float], float]:
        """Extract yellow Perfect zone, active band count, and needle angle from (27, 133, 3) strip."""
        hsv_strip = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)
        # Middle of colored band: r = 216..228 -> indices 10..16
        band_h = np.median(hsv_strip[10:17, :, 0], axis=0)
        band_s = np.median(hsv_strip[10:17, :, 1], axis=0)
        band_v = np.median(hsv_strip[10:17, :, 2], axis=0)

        yel_mask = (band_h >= 25) & (band_h <= 35) & (band_s >= 100) & (band_v >= 205)
        org_mask = (band_h >= 15) & (band_h <= 24) & (band_s >= 135) & (band_v >= 180)
        if valid_angles is not None:
            yel_mask = yel_mask & valid_angles
            org_mask = org_mask & valid_angles
        active_count = int(yel_mask.sum() + org_mask.sum())

        run = _largest_contiguous_run(yel_mask, max_gap=5)
        yellow_range = (float(self._degs[run[0]]), float(self._degs[run[1]])) if run else None

        # Combined static + temporal needle signal
        s_gray = strip.mean(axis=2, dtype=np.float32)
        band_v_mean = s_gray[9:18].mean(axis=0)
        pad_b = np.pad(band_v_mean, 6, mode="edge")
        # Vectorized sliding median (window=13)
        win_b = np.lib.stride_tricks.sliding_window_view(pad_b, 13)
        med_b = np.median(win_b, axis=1)
        band_diff = np.abs(band_v_mean - med_b)

        prot = np.zeros(len(self._degs), dtype=np.float32)
        for ri in (2, 3, 23, 24):
            v = s_gray[ri]
            pad = np.pad(v, 5, mode="edge")
            win = np.lib.stride_tricks.sliding_window_view(pad, 11)
            med = np.median(win, axis=1)
            prot += np.maximum(0.0, v - med)

        total = 2.0 * band_diff + 0.5 * prot
        if prev_strip is not None and prev_strip.shape == strip.shape:
            td = np.abs(strip.astype(np.float32) - prev_strip.astype(np.float32)).mean(axis=(0, 2))
            total = total + td * 3.0

        total_s = np.convolve(total, np.array([0.25, 0.5, 0.25], dtype=np.float32), mode="same")
        if valid_angles is not None:
            total_s = np.where(valid_angles, total_s, 0.0)
        ni = int(np.argmax(total_s))
        peak = float(total_s[ni])

        # Parabolic sub-degree interpolation around peak
        if 0 < ni < len(total_s) - 1:
            y0, y1, y2 = float(total_s[ni - 1]), float(total_s[ni]), float(total_s[ni + 1])
            denom = (y0 - 2.0 * y1 + y2)
            offset = 0.5 * (y0 - y2) / denom if abs(denom) > 1e-6 else 0.0
            offset = max(-0.5, min(0.5, offset))
            needle_deg = float(self._degs[ni]) + offset
        else:
            needle_deg = float(self._degs[ni])

        return yellow_range, active_count, (needle_deg if peak >= 45.0 else None), peak

    def detect_aim(
        self,
        frame: np.ndarray,
        prev_strip: Optional[np.ndarray] = None,
        prev_center: Optional[Tuple[float, float]] = None,
        locked_center: Optional[Tuple[float, float]] = None,
        min_arc_score: float = 0.45,
    ) -> AimObservation:
        """Detect aiming crosshair, yellow Perfect zone, and needle angle.

        When `locked_center` is passed (during stationary needle-wait polling),
        skips full-frame Hough search and directly samples the arc strip in <0.6 ms!
        """
        h, w = frame.shape[:2]
        s = h / REF_HEIGHT

        if locked_center is not None:
            cx, cy = locked_center
            strip, valid_ang = self._sample_arc_strip(frame, cx, cy, s)
            yr, active_cnt, nd, peak = self._analyze_arc_strip(
                strip, prev_strip=prev_strip, valid_angles=valid_ang
            )
            if yr is not None and active_cnt >= 45:
                return AimObservation(
                    detected=True,
                    arc_score=min(1.0, active_cnt / 85.0),
                    cx=cx,
                    cy=cy,
                    yellow_range=yr,
                    needle_deg=nd,
                    needle_peak=peak,
                    strip=strip,
                )
            # Arc disappeared or crosshair moved unexpectedly -> fall through to full detection

        kernel, k, scale = self._ensure_kernel(h)
        small = cv2.resize(frame, (w // scale, h // scale), interpolation=cv2.INTER_AREA)
        hsv_s = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        hs, ss, vs = hsv_s[:, :, 0], hsv_s[:, :, 1], hsv_s[:, :, 2]
        mask = (
            ((hs >= 15) & (hs <= 24) & (ss >= 135) & (vs >= 175))
            | ((hs >= 25) & (hs <= 35) & (ss >= 95) & (vs >= 195))
        ).astype(np.float32)

        # Pad by kernel half-size k so targets near top/bottom borders (e.g. S1, S20, D20, D3
        # where cy < 248px or cy > h-248px) are detected with full accuracy!
        padded = np.pad(mask, ((k, k), (k, k)), mode="constant", constant_values=0.0)
        resp = cv2.matchTemplate(padded, kernel, cv2.TM_CCORR)
        _, maxv, _, maxloc = cv2.minMaxLoc(resp)
        if float(maxv) < min_arc_score:
            return AimObservation(False, float(maxv), 0.0, 0.0, None, None, 0.0, None)

        # Because `padded` shifted origin by (k, k), resp[y, x] directly corresponds to small[y, x]
        coarse_x = float(maxloc[0] * scale)
        coarse_y = float(maxloc[1] * scale)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
        cx, cy = self._refine_center(gray, coarse_x, coarse_y, s)

        strip, valid_ang = self._sample_arc_strip(frame, cx, cy, s)
        use_prev = (
            prev_strip
            if (
                prev_strip is not None
                and prev_center is not None
                and abs(cx - prev_center[0]) <= 2.5 * s
                and abs(cy - prev_center[1]) <= 2.5 * s
            )
            else None
        )
        yr, active_cnt, nd, peak = self._analyze_arc_strip(
            strip, prev_strip=use_prev, valid_angles=valid_ang
        )
        if yr is None or active_cnt < 38:
            return AimObservation(False, float(maxv), cx, cy, yr, nd, peak, None)

        return AimObservation(
            detected=True,
            arc_score=float(maxv),
            cx=cx,
            cy=cy,
            yellow_range=yr,
            needle_deg=nd,
            needle_peak=peak,
            strip=strip,
        )

    @staticmethod
    def ocr_rect_text(task, rect: Tuple[float, float, float, float]) -> str:
        """Run OK-WW OCR on a normalized rectangle and return concatenated text."""
        try:
            boxes = task.ocr(box=task.box_of_screen(rect[0], rect[1], rect[2], rect[3]))
        except Exception:
            try:
                frame = getattr(task, "frame", None)
                if frame is None:
                    return ""
                h, w = frame.shape[:2]
                boxes = task.ocr(
                    int(rect[0] * w),
                    int(rect[1] * h),
                    int(rect[2] * w),
                    int(rect[3] * h),
                )
            except Exception:
                return ""
        if not boxes:
            return ""
        return " ".join(str(getattr(b, "name", "")) for b in boxes).strip()

    @classmethod
    def read_player_score(cls, task) -> Optional[int]:
        """OCR player's remaining score from top-left score pill (1..701)."""
        txt = cls.ocr_rect_text(task, PLAYER_SCORE_RECT)
        m = DIGIT_RE.search(txt)
        if not m:
            return None
        val = int(m.group(0))
        if 1 <= val <= 701:
            return val
        return None

    @classmethod
    def is_settlement_screen(cls, task) -> bool:
        title = cls.ocr_rect_text(task, SETTLEMENT_TITLE_RECT)
        if "比赛结束" in title or "结束" in title:
            btn = cls.ocr_rect_text(task, SETTLEMENT_EXIT_RECT)
            if "退出" in btn:
                return True
        return False

    @classmethod
    def is_menu_screen(cls, task) -> bool:
        title = cls.ocr_rect_text(task, MENU_TITLE_RECT)
        if "飞镖" in title:
            btn = cls.ocr_rect_text(task, MENU_START_RECT)
            if "开始" in btn or "挑战" in btn:
                return True
        return False

    @classmethod
    def is_in_match_hud(cls, task) -> bool:
        hdr = cls.ocr_rect_text(task, RIGHT_DARTS_HEADER_RECT)
        if "投镖" in hdr or "剩余" in hdr:
            return True
        skill = cls.ocr_rect_text(task, SKILL_BTN_RECT)
        if "技能" in skill:
            return True
        return False

