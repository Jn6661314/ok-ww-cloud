"""Detect the tracked Square Up NPC in Chinese 16:9 world frames.

A dice icon alone also occurs on the map and next to the interaction key.
Require a distance suffix below it or an outward chevron at the HUD limit.
"""
from dataclasses import dataclass
from math import atan2, cos, degrees, sin

import cv2
import numpy as np


@dataclass(frozen=True, slots=True)
class Marker:
    x: int
    y: int
    score: float
    edge: bool


def _kernel(*rows):
    return np.array([[int(n) for n in row] for row in rows], dtype=np.uint8)


# Quantized contrast profiles averaged over different backgrounds at 720p.
# Only the stable inner region of the marker is used for the initial search.
_DIE = _kernel(
    "11110147664111100", "11013652026631111", "00266325752366200",
    "15641499899523651", "56138994149984157", "63058996359985027",
    "63463699999635527", "63697436863479737", "63667962016975737",
    "63687996067778737", "63696698386469637", "63598799489756626",
    "63289858375898227", "46226963025972266", "14642431313324741",
    "10155114541145212", "22102135553111122",
)
_METRE = _kernel(
    "3332224643333", "3356326843464", "2259526942794", "2226825934862",
    "2223626944632", "2687768977778", "2466579996555", "2232489997222",
    "2323788868733", "3247846944873", "3488426942487", "3674226942246",
    "3344324742322",
)
_CHEVRON = _kernel(
    "000121000", "000485100", "000388300", "000048840", "000016960",
    "000048840", "000388300", "000485100", "000121000",
)


def _chevron(gray, x, y):
    # The icon is clamped to an ellipse. The arrow sits another 23 px
    # radially outward, so rotating this small crop makes its shape invariant.
    dx, dy = x - 640, y - 360
    # Fit from cloud captures: the HUD's clamp is centred above the
    # reticle. The small arrow itself points away from the reticle.
    # At the tower the on-foot HUD pushes the die farther out horizontally.
    # Keep a narrow extra ellipse and still require its outward arrow.
    wide=abs((dx/445)**2 + ((y-328)/236)**2 - 1)<.044
    if not wide and min(abs((dx/370)**2 + (dy/204)**2 - 1),
                        abs((dx/389)**2 + ((y-328)/236)**2 - 1)) > .108:
        return 0.
    theta = atan2(dy, dx)
    cx, cy = x + 23 * cos(theta), y + 23 * sin(theta)
    affine = cv2.getRotationMatrix2D((cx, cy), degrees(theta), 1.)
    affine[:, 2] += (6 - cx, 6 - cy)
    tile = cv2.warpAffine(gray, affine, (13, 13))
    if tile.max() < 170 or tile.std() < 10:
        return 0.
    return float(cv2.matchTemplate(tile, _CHEVRON, cv2.TM_CCOEFF_NORMED).max())


def locate_marker(frame: np.ndarray) -> Marker | None:
    """Return the tracked die's centre in source pixels, or None when unsure."""
    if (not isinstance(frame, np.ndarray) or frame.dtype != np.uint8
            or frame.ndim != 3 or frame.shape[2] not in (3, 4)):
        return None
    h, w = frame.shape[:2]
    if h < 720 or abs(w / h - 16 / 9) > .015:
        return None

    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    if (w, h) != (1280, 720):
        gray = cv2.resize(gray, (1280, 720), interpolation=cv2.INTER_AREA)
    # Exclude the minimap, action bar and party HUD.
    heat = cv2.matchTemplate(gray[56:632, 160:1120], _DIE, cv2.TM_CCOEFF_NORMED)
    _, glyph, _, (u, v) = cv2.minMaxLoc(heat)
    if glyph < .60:
        return None
    x, y = u + 168, v + 64
    face = gray[y - 8:y + 9, x - 8:x + 9]
    if face.std() < 28 or not 116 <= face.mean() <= 205:
        return None  # Dimmed by a tutorial, dialog or loading transition.
    suffix = gray[y + 12:y + 33, x - 6:x + 28]
    metre = float(cv2.matchTemplate(suffix, _METRE, cv2.TM_CCOEFF_NORMED).max())
    arrow = _chevron(gray, x, y)
    edge = arrow >= .56 and arrow > metre
    if not edge and metre < .52:
        return None
    return Marker(round(x * w / 1280), round(y * h / 720),
                  min(1., .72 * glyph + .28 * max(metre, arrow)), edge)
