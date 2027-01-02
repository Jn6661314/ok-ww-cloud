"""Battle screen phase recognition, diamond pip detection, and HUD OCR."""
import re
import cv2
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np

from ..engine.models import (
    ARCHETYPE_BY_CORE_BADGE_ID,
    ARCHETYPE_BY_NAME,
    BattlePhase,
    BattleState,
    CoreBadgeArchetype,
    RolledDie,
    WeatherModifiers,
)
from ..engine.weather_parser import parse_weather
from .digit_recognizer import DigitRecognizer
from .icon_matcher import IconMatcher
from .regions import BattleRegions, Rect

DIGIT_RE = re.compile(r"\d+")

DEFAULT_TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "assets" / "templates"


def _crop_norm(frame: np.ndarray, rect: Rect) -> np.ndarray:
    h, w = frame.shape[:2]
    x1 = max(0, min(w - 1, int(rect[0] * w)))
    y1 = max(0, min(h - 1, int(rect[1] * h)))
    x2 = max(x1 + 1, min(w, int(rect[2] * w)))
    y2 = max(y1 + 1, min(h, int(rect[3] * h)))
    return frame[y1:y2, x1:x2]


def _badge_red_ratio(red: np.ndarray) -> float:
    """Ignore warm wood grain outside the diamond while keeping the full patch as denominator."""
    h, w = red.shape
    y, x = np.ogrid[:h, :w]
    diamond = np.abs(y - h // 2) + np.abs(x - w // 2) <= min(h, w) // 2
    return float(np.mean(red & diamond))


def _to_gray(img: np.ndarray) -> np.ndarray:
    if img.ndim == 2:
        return img.astype(np.float32)
    # Works for both BGR (OpenCV/OK-WW) and RGB (PIL) with negligible difference for white-on-dark digits
    return (0.299 * img[:, :, 2] + 0.587 * img[:, :, 1] + 0.114 * img[:, :, 0]).astype(np.float32)


def _ncc_match(search_gray: np.ndarray, tmpl_gray: np.ndarray) -> np.ndarray:
    return cv2.matchTemplate(search_gray.astype(np.float32), tmpl_gray.astype(np.float32), cv2.TM_CCOEFF_NORMED)


def _ocr_text(task, rect: Rect) -> str:
    """Do not catch task cancellation or turn failed OCR calls into false matches."""
    return "".join(box.name for box in task._battle_boxes(rect)).replace(" ", "").strip()


def _parse_int(text: str) -> Optional[int]:
    cleaned = (text or "").replace(",", "").replace(" ", "")
    m = DIGIT_RE.search(cleaned)
    return int(m.group(0)) if m else None


def _load_png(path: Path) -> np.ndarray:
    image = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    if image is None:
        raise ValueError(f"无法读取方块对决模板 {path.name}")
    return image


class BattleRecognizer:
    """Reads FateDice battle phase, HUD Core Badge & Collectibles, active dice pips & 3D IDs, scores, and HP."""

    def __init__(self, templates_dir: Optional[Path] = None, pip_threshold: float = 0.72):
        self.templates_dir = Path(templates_dir) if templates_dir else DEFAULT_TEMPLATES_DIR
        self.pip_threshold = pip_threshold
        self._pip_templates: Dict[int, List[np.ndarray]] = {}
        self._elixir_templates: Dict[int, np.ndarray] = {}
        self._icon_matcher = IconMatcher()
        self._digit_recognizer = DigitRecognizer()
        self._load_pip_templates()
        self._load_elixir_templates()

    def _load_elixir_templates(self) -> None:
        elixir_dir = self.templates_dir / "elixir"
        if not elixir_dir.exists():
            return
        for pip_val in (2, 3, 4, 6):
            p = elixir_dir / f"elixir_{pip_val}.png"
            if not p.exists():
                continue
            image = _load_png(p)
            self._elixir_templates[pip_val] = image[:, :, 3].astype(np.float32)

    def detect_hud_elixir_pip(self, frame: Optional[np.ndarray], threshold: float = 0.58) -> Optional[int]:
        """Detect active 灵药点数 (2/3/4/6) emblem on bottom-left Core Badge hexagon via alpha-shape NCC."""
        if frame is None or not self._elixir_templates:
            return None
        roi = _crop_norm(frame, (0.080, 0.785, 0.122, 0.855))
        if roi.size == 0:
            return None
        roi_g = _to_gray(roi)
        scale = frame.shape[1] / 1920.0
        scores: Dict[int, float] = {}
        for pip_val, tmpl in self._elixir_templates.items():
            best_for_pip = -1.0
            # On the cloud HUD the group of stars occupies ~30 px at 1080p.
            # A 20 px pair also matches the first two of three stars, which
            # made the game reject otherwise attractive selections.
            for mult in (.37,.39,.40,.42,.44,.46):
                tw = max(10, int(round(tmpl.shape[1] * scale * mult)))
                th = max(10, int(round(tmpl.shape[0] * scale * mult)))
                if th >= roi_g.shape[0] or tw >= roi_g.shape[1]:
                    continue
                import cv2
                t_sub = cv2.resize(tmpl,(tw,th),interpolation=cv2.INTER_AREA)
                res = cv2.matchTemplate(roi_g.astype(np.float32), t_sub.astype(np.float32),cv2.TM_CCOEFF_NORMED)
                x = round(.1016 * frame.shape[1]) - round(.080 * frame.shape[1]) - tw//2
                y = round(.823 * frame.shape[0]) - round(.785 * frame.shape[0]) - th//2
                r = max(3,round(4*scale))
                sc = float(res[max(0,y-r):y+r+1,max(0,x-r):x+r+1].max())
                if sc > best_for_pip:
                    best_for_pip = sc
            scores[pip_val] = best_for_pip
        ranked = sorted(((sc, p) for p, sc in scores.items()), reverse=True)
        if not ranked:
            return None
        top1_sc, top1_pip = ranked[0]
        top2_sc = ranked[1][0] if len(ranked) > 1 else -1.0
        if top1_sc >= threshold and (top1_sc - top2_sc >= 0.05 or top1_sc >= 0.68):
            return top1_pip
        return None

    @staticmethod
    def has_red_invalid_selection(frame: Optional[np.ndarray], dice: List[RolledDie]) -> bool:
        """Return True if any die diamond badge currently glows coral-red (invalid combo selection)."""
        if frame is None or frame.ndim != 3 or not dice:
            return False
        h, w = frame.shape[:2]
        band_rect = BattleRegions.PIP_BAND
        band = _crop_norm(frame, band_rect)
        if band.size == 0:
            return False
        x_off = int(band_rect[0] * w)
        scale = w / 1920.0
        rad = int(round(28 * scale))
        cy_local = band.shape[0] // 2
        for d in dice:
            cx_local = int(round(d.center[0] * w)) - x_off
            patch = band[
                max(0, cy_local - rad) : min(band.shape[0], cy_local + rad),
                max(0, cx_local - rad) : min(band.shape[1], cx_local + rad),
            ]
            if patch.size == 0:
                continue
            p = patch.astype(np.int16)
            b, g, r = p[:, :, 0], p[:, :, 1], p[:, :, 2]
            cyan_green = float(np.mean((g > 150) & (g - r > 35)))
            coral_red = _badge_red_ratio((r > 160) & (r - g > 55) & (r - b > 45))
            if coral_red > 0.08 and cyan_green < 0.04:
                return True
        return False

    def read_turn_score(self, task) -> Optional[int]:
        """Read bottom Turn Score using dedicated 0-9 DigitRecognizer first, falling back to OCR."""
        frame = getattr(task, "frame", None)
        if frame is not None and self._digit_recognizer.loaded:
            val, conf = self._digit_recognizer.read_int(
                frame, BattleRegions.TURN_SCORE_VALUE, min_conf=0.52, ignore_left_icon=False
            )
            if val is not None and conf >= 0.55:
                return val
        return _parse_int(_ocr_text(task, BattleRegions.TURN_SCORE_VALUE))

    def read_player_hp(self, task) -> Optional[int]:
        """Read Player HP using dedicated 0-9 DigitRecognizer first, falling back to OCR."""
        frame = getattr(task, "frame", None)
        if frame is not None and self._digit_recognizer.loaded:
            val, conf = self._digit_recognizer.read_int(
                frame, BattleRegions.PLAYER_HP, min_conf=0.50, ignore_left_icon=True
            )
            if val is not None and conf >= 0.52:
                return val
        return _parse_int(_ocr_text(task, BattleRegions.PLAYER_HP))

    def read_enemy_hp(self, task) -> Optional[int]:
        """Verify small reads where a light character portrait can hide a final digit."""
        frame = getattr(task, "frame", None)
        val, conf = None, 0.
        if frame is not None and self._digit_recognizer.loaded:
            val, conf = self._digit_recognizer.read_int(
                frame, BattleRegions.ENEMY_HP, min_conf=0.50, ignore_left_icon=True
            )
            if val is not None and val>=1000 and conf>=.62:
                return val
        # A remaining-life numeral can be embedded in the heart. Use a crop
        # excluding both that heart and the bar to confirm the full number.
        tight = _ocr_text(task,(.715,.251,.767,.293)).replace(',','')
        if re.fullmatch(r'[0-9]{1,5}',tight):
            if val is None or str(val)==tight:
                return int(tight)
            if len(tight)==len(str(val))+1 and tight.startswith(str(val)):
                broad = _ocr_text(task,BattleRegions.ENEMY_HP).replace(',','')
                if broad.endswith(tight) or _ocr_text(task,(.715,.255,.768,.291))==tight:
                    return int(tight)
        if val is not None and conf>=.52:
            return val
        return _parse_int(_ocr_text(task, BattleRegions.ENEMY_HP))

    def detect_hud_core_badge(self, frame: Optional[np.ndarray]) -> Optional[CoreBadgeArchetype]:
        """Directly identify the player's equipped Core Badge from the bottom-left HUD hexagon."""
        if frame is None or not self._icon_matcher.loaded:
            return None
        cid, sc = self._icon_matcher.match_core_badge(frame, BattleRegions.PLAYER_CORE_BADGE_ROI, threshold=0.24)
        if cid is not None and cid in ARCHETYPE_BY_CORE_BADGE_ID:
            return ARCHETYPE_BY_CORE_BADGE_ID[cid]
        return None

    @staticmethod
    def _has_hud_badge_hex(frame: np.ndarray, roi: Rect) -> bool:
        """Verify a HUD Collectible ROI actually contains a dark-interior bright-silver hex frame (not raw background)."""
        p = _crop_norm(frame, roi)
        if p.size == 0 or p.ndim != 3:
            return False
        g = _to_gray(p)
        h, w = g.shape
        if h < 10 or w < 10:
            return False
        bright_ratio = float(np.mean(g > 140.0))
        if bright_ratio < 0.11 or float(g.std()) < 42.0:
            return False
        gx = np.abs(np.diff(g, axis=1))
        mid_y = slice(int(h * 0.25), int(h * 0.75))
        strip_w = max(2, w // 5)
        edge_l = float(gx[mid_y, :strip_w].max())
        edge_r = float(gx[mid_y, -strip_w:].max())
        return min(edge_l, edge_r) >= 32.0

    def detect_hud_collectibles(self, frame: Optional[np.ndarray]) -> Tuple[int, ...]:
        """Directly identify 1, 2, or 3 equipped Collectible(s) from bottom-left HUD hex slots with empty-slot filtering."""
        if frame is None or not self._icon_matcher.loaded:
            return ()

        # 1. Probe 1-slot / 3-slot positions: (Center, Left, Right)
        found_3: List[Tuple[int, float]] = []
        for roi in BattleRegions.PLAYER_BADGE_ROIS:
            if not self._has_hud_badge_hex(frame, roi):
                continue
            bid, sc = self._icon_matcher.match_collectible(frame, roi, threshold=0.52)
            if bid is not None and all(b != bid for b, _ in found_3):
                found_3.append((bid, sc))

        if len(found_3) == 3:
            return tuple(b for b, _ in found_3)

        # 2. Also probe 2-slot centered layout: (Mid-Left, Mid-Right)
        found_2: List[Tuple[int, float]] = []
        for roi in BattleRegions.PLAYER_BADGE_ROIS_2:
            if not self._has_hud_badge_hex(frame, roi):
                continue
            bid, sc = self._icon_matcher.match_collectible(frame, roi, threshold=0.52)
            if bid is not None and all(b != bid for b, _ in found_2):
                found_2.append((bid, sc))

        if len(found_2) == 2:
            avg_2 = sum(s for _, s in found_2) / 2.0
            avg_3 = (sum(s for _, s in found_3) / len(found_3)) if found_3 else 0.0
            if len(found_3) < 2 or avg_2 > avg_3:
                return tuple(b for b, _ in found_2)

        return tuple(b for b, _ in found_3)

    def get_occupied_collectible_rois(self, frame: Optional[np.ndarray]) -> List[Rect]:
        """Return exact ROIs of bottom-left collectible hex slots (1, 2, or 3 slots)."""
        if frame is None or frame.ndim != 3:
            return []
        has_3 = [self._has_hud_badge_hex(frame, r) for r in BattleRegions.PLAYER_BADGE_ROIS]
        has_2 = [self._has_hud_badge_hex(frame, r) for r in BattleRegions.PLAYER_BADGE_ROIS_2]
        # Disambiguate 2-slot centered layout vs 3-slot layout via icon_matcher confidence when both trigger
        if all(has_2) and not all(has_3) and self._icon_matcher.loaded:
            sc2 = [self._icon_matcher.match_collectible(frame, r, threshold=0.0)[1] for r in BattleRegions.PLAYER_BADGE_ROIS_2]
            sc3 = [self._icon_matcher.match_collectible(frame, r, threshold=0.0)[1] for r in BattleRegions.PLAYER_BADGE_ROIS]
            if (sum(sc2) / 2.0) > (sum(sc3) / 3.0) + 0.04:
                return list(BattleRegions.PLAYER_BADGE_ROIS_2)
        if has_3[0] and (has_3[1] or has_3[2]):
            return [BattleRegions.PLAYER_BADGE_ROIS[1], BattleRegions.PLAYER_BADGE_ROIS[0], BattleRegions.PLAYER_BADGE_ROIS[2]]
        if all(has_2):
            return list(BattleRegions.PLAYER_BADGE_ROIS_2)
        if has_3[0]:
            return [BattleRegions.PLAYER_BADGE_ROIS[0]]
        return []

    def get_occupied_collectible_centers(self, frame: Optional[np.ndarray]) -> List[Tuple[float, float]]:
        """Return exact click centers of bottom-left collectible hex slots (1, 2, or 3 slots)."""
        return [
            (round((r[0] + r[2]) * 0.5, 4), round((r[1] + r[3]) * 0.5, 4))
            for r in self.get_occupied_collectible_rois(frame)
        ]

    def inspect_hud_by_clicking(self, task, actuator) -> Tuple[Optional[CoreBadgeArchetype], int, Tuple[int, ...]]:
        """Click fixed bottom-left Core Badge & Collectible hex centers to OCR exact names & level.

        Always dismisses an open tooltip on blank space before clicking the next icon so every
        occupied slot opens cleanly in a single click (never double-clicking the same icon).
        """
        import re
        frame = getattr(task, "frame", None)
        if frame is None:
            return None, 1, ()

        detected_cb: Optional[CoreBadgeArchetype] = None
        cb_level = 1
        found_badges: List[int] = []
        badge_name_to_id = {b.name: bid for bid, b in self._icon_matcher.rules.badges.items()}

        def _dismiss_tooltip(title):
            # Reconfirm the same recognised tooltip before a second close.
            for _ in range(2):
                if _ocr_text(task, BattleRegions.HUD_TOOLTIP_TITLE_ROI).replace(" ", "") != title:
                    break
                actuator.click_norm(task, BattleRegions.HUD_TOOLTIP_CLOSE_CLICK, after_sleep=0.26)

        def _probe_collectible_slot(roi: Rect) -> None:
            if task._battle_phase() not in (BattlePhase.PLAYER_ROLL, BattlePhase.PLAYER_SELECT):
                return
            center = (round((roi[0] + roi[2]) * 0.5, 4), round((roi[1] + roi[3]) * 0.5, 4))
            actuator.click_norm(task, center, after_sleep=0.30)
            title = _ocr_text(task, BattleRegions.HUD_TOOLTIP_TITLE_ROI).replace(" ", "")
            if len(title) < 2:
                return
            matches = [bid for name, bid in badge_name_to_id.items()
                       if name == title or name in title or title in name]
            if len(matches) != 1 and self._icon_matcher.loaded:
                # For a damaged OCR word, require a second source of evidence.
                fallback, _ = self._icon_matcher.match_collectible(frame, roi, threshold=0.52)
                if fallback is not None:
                    name = self._icon_matcher.rules.badges[fallback].name
                    if len(set(name) & set(title)) >= max(2, len(name) - 1):
                        matches = [fallback]
            if len(matches) != 1:
                return
            if matches[0] not in found_badges:
                found_badges.append(matches[0])
            _dismiss_tooltip(title)

        # 1. Click fixed Core Badge center and OCR title + level
        actuator.click_norm(task, BattleRegions.HUD_CORE_BADGE_CLICK, after_sleep=0.26)
        title_txt = _ocr_text(task, BattleRegions.HUD_TOOLTIP_TITLE_ROI).replace(" ", "")
        for cname, arch in ARCHETYPE_BY_NAME.items():
            if cname in title_txt or cname.replace("徽记", "") in title_txt:
                detected_cb = arch
                break
        if detected_cb is not None:
            body_txt = _ocr_text(task, BattleRegions.HUD_TOOLTIP_BODY_ROI)
            m_lv = re.search(r"等级\s*(\d)", body_txt)
            if m_lv:
                cb_level = max(1, min(3, int(m_lv.group(1))))
            _dismiss_tooltip(title_txt)

        # Read the visible layout first. Empty slots are not buttons.
        for roi in self.get_occupied_collectible_rois(frame):
            _probe_collectible_slot(roi)

        return detected_cb, cb_level, tuple(found_badges)

    def _load_pip_templates(self) -> None:
        if not self.templates_dir.exists():
            return
        for p in sorted(self.templates_dir.glob("pip_*.png")):
            # Filename format: pip_<1..6>[_sel]_1920x1080_<x>_<y>.png
            parts = p.stem.split("_")
            if len(parts) >= 2 and parts[1].isdigit():
                pip_val = int(parts[1])
                if 1 <= pip_val <= 6:
                    arr = _load_png(p)
                    self._pip_templates.setdefault(pip_val, []).append(_to_gray(arr))

    def _check_three_five(self, gray, hit, scale):
        """Subpixel recheck of the two most similar glyphs in the diamond."""
        _, pip, cx, cy, _, _ = hit
        if pip not in (3, 5):
            return pip
        # At 720p a resampled glyph is only ~15 px wide. Compare against
        # native templates at two larger sizes to reduce one-pixel alignment bias.
        radius = int(round(25 * scale))
        tile = gray[max(0,round(cy)-radius):round(cy)+radius,
                    max(0,round(cx)-radius):round(cx)+radius]
        if not tile.size:
            return pip
        votes = []
        for factor in (1.0, 1.35):
            z = factor / scale
            resized = cv2.resize(tile, None, fx=z, fy=z, interpolation=cv2.INTER_CUBIC)
            scores = []
            for digit in (3,5):
                variants = self._pip_templates.get(digit, ())
                if not variants:
                    return pip
                scores.append(max(float(_ncc_match(resized, cv2.resize(
                    t,None,fx=factor,fy=factor,interpolation=cv2.INTER_LINEAR)).max()) for t in variants))
            votes.append(scores[1]-scores[0])
        if min(votes) > .014:
            return 5
        if max(votes) < -.014:
            return 3
        return pip

    def detect_pips_from_frame(
        self,
        frame: np.ndarray,
        equipped_dice_pool: Tuple[int, ...] = (),
        include_dice_id: bool = True,
    ) -> List[RolledDie]:
        """Detect horizontal diamond pip badges (1..6) in BattleRegions.PIP_BAND."""
        if frame is None or not self._pip_templates:
            return []

        h, w = frame.shape[:2]
        band_rect = BattleRegions.PIP_BAND
        band = _crop_norm(frame, band_rect)
        band_gray = _to_gray(band)
        scale = w / 1920.0

        # Collect candidate detections: (score, pip_val, cx_px, cy_px, tw, th)
        candidates: List[Tuple[float, int, float, float, int, int]] = []
        for pip_val, tmpls in self._pip_templates.items():
            for tmpl in tmpls:
                t_img = tmpl
                if abs(scale - 1.0) > 0.02:
                    new_w = max(8, int(round(tmpl.shape[1] * scale)))
                    new_h = max(8, int(round(tmpl.shape[0] * scale)))
                    t_img = cv2.resize(tmpl, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
                res = _ncc_match(band_gray, t_img)
                ys, xs = np.where(res >= self.pip_threshold)
                th, tw = t_img.shape
                for y, x in zip(ys, xs):
                    candidates.append((float(res[y, x]), pip_val, float(x + tw / 2.0), float(y + th / 2.0), tw, th))

        if not candidates:
            return []

        # Non-maximum suppression by horizontal distance (~45px at 1080p)
        # Allow up to 10 dice (special effects like 丰饶·V add extra dice beyond 6!)
        min_dx = 45.0 * scale
        candidates.sort(key=lambda c: c[0], reverse=True)
        kept: List[Tuple[float, int, float, float, int, int]] = []
        for cand in candidates:
            if all(abs(cand[2] - k[2]) >= min_dx for k in kept):
                kept.append(cand)
            if len(kept) >= 10:
                break

        # Sort left-to-right
        kept.sort(key=lambda c: c[2])

        x_off = int(band_rect[0] * w)
        y_off = int(band_rect[1] * h)
        # The full row is centred with a fixed pitch. A cursor covering one
        # diamond can hide it from NCC. Never plan or click a partial row.
        xs = [(x_off + hit[2]) / w for hit in kept]
        if (not xs or abs((xs[0] + xs[-1]) / 2 - .5) > .010
                or any(not .040 < r - l < .068 for l, r in zip(xs, xs[1:]))):
            return []
        centers: List[Tuple[float, float]] = []
        selected_flags: List[bool] = []
        pips: List[int] = []
        for hit in kept:
            _, pip_val, cx_local, cy_local, tw, th = hit
            pip_val = self._check_three_five(band_gray, hit, scale)
            cx_norm = (x_off + cx_local) / float(w)
            rad = int(round(28 * scale))
            patch = band[
                max(0, int(cy_local - rad)) : min(band.shape[0], int(cy_local + rad)),
                max(0, int(cx_local - rad)) : min(band.shape[1], int(cx_local + rad)),
            ]
            pips.append(pip_val)
            is_hl = self._is_badge_highlighted(patch) or self._is_die_ring_highlighted(frame, cx_norm)
            selected_flags.append(is_hl)
            centers.append((round(cx_norm, 4), BattleRegions.DICE_ROW_Y))

        matched_ids: List[Optional[int]] = [None] * len(centers)
        if include_dice_id and self._icon_matcher.loaded:
            if equipped_dice_pool:
                matched_ids = self._icon_matcher.match_battle_3d_dice_pool(frame, centers, tuple(equipped_dice_pool))
            else:
                matched_ids = self._icon_matcher.identify_board_dice_open_set(frame, centers)
            # Highlighted obsidian can look like dark gold. Never reintroduce
            # a spent die or duplicate a unique die after the global assignment.
            def prefer(index, identity):
                if matched_ids[index] == identity:
                    return
                if not equipped_dice_pool or matched_ids.count(identity) < equipped_dice_pool.count(identity):
                    matched_ids[index] = identity
                elif matched_ids.count(identity) == 1:
                    old = matched_ids.index(identity)
                    matched_ids[old], matched_ids[index] = matched_ids[index], identity

            dg_idx = (self._detect_dark_gold_die_index(frame, centers)
                      if not equipped_dice_pool or 80893009 in equipped_dice_pool else None)
            if dg_idx is not None:
                prefer(dg_idx, 80893009)
            # Direct visual detector for 变彩方块 (80893020): unique simultaneous vivid red + cyan-blue swirl marbling
            # (prevents red-dominant top face of 变彩方块 from being misclassified as 橙红方块!)
            if not equipped_dice_pool or any(did in (80893020, 80893023) for did in equipped_dice_pool):
                preferred_iri = 80893023 if (80893023 in equipped_dice_pool and 80893020 not in equipped_dice_pool) else 80893020
                for idx in range(len(centers)):
                    if (
                        not selected_flags[idx]
                        and matched_ids[idx] not in (80893009, 80893014, 80893020, 80893023)
                        and self._is_iridescent_die(frame, centers[idx])
                    ):
                        prefer(idx, preferred_iri)

        dice: List[RolledDie] = [
            RolledDie(
                index=idx,
                pip=pips[idx],
                center=centers[idx],
                selected=selected_flags[idx],
                dice_id=matched_ids[idx],
                debuffed=self._is_die_debuffed(frame, centers[idx]) if include_dice_id else False,
            )
            for idx in range(len(centers))
        ]
        return dice

    @staticmethod
    def _is_die_debuffed(frame: np.ndarray, center: Tuple[float, float]) -> bool:
        """Detect vivid purple/magenta enemy debuff aura in the OUTER ring around a 3D die.

        Excludes the inner die body so naturally purple dice (紫晶/星痕/深紫) are never falsely flagged!
        """
        cx, cy = center
        halo = _crop_norm(
            frame,
            (max(0.0, cx - 0.033), max(0.0, cy - 0.056), min(1.0, cx + 0.033), min(1.0, cy + 0.056)),
        )
        if halo.size == 0 or halo.ndim != 3:
            return False
        hh, hw = halo.shape[:2]
        if hh < 10 or hw < 10:
            return False
        ring = np.ones((hh, hw), dtype=bool)
        ring[int(hh * 0.16) : int(hh * 0.84), int(hw * 0.16) : int(hw * 0.84)] = False
        p = halo[ring].astype(np.int16)
        b, g, r = p[:, 0], p[:, 1], p[:, 2]
        glow_ratio = float(np.mean((b > 175) & (r > 135) & (b - g > 30) & (r - g > 15)))
        return glow_ratio >= 0.025

    def _detect_dark_gold_die_index(
        self, frame: np.ndarray, centers: List[Tuple[float, float]]
    ) -> Optional[int]:
        """Directly locate the unique 暗金方块 (80893009, black body + glowing gold cracks) on the board."""
        best_idx: Optional[int] = None
        best_score = 0.0
        dg_icon_idx = self._icon_matcher._dice_id_to_icon_idx.get(80893009) if self._icon_matcher.loaded else None
        for idx, (cx, cy) in enumerate(centers):
            body = _crop_norm(
                frame,
                (max(0.0, cx - 0.017), max(0.0, cy - 0.026), min(1.0, cx + 0.017), min(1.0, cy + 0.026)),
            )
            if body.size == 0 or body.ndim != 3:
                continue
            p = body.astype(np.int16)
            bb, bg, br = p[:, :, 0], p[:, :, 1], p[:, :, 2]
            dark = float(np.mean((br < 80) & (bg < 80) & (bb < 85)))
            gold = float(np.mean((br > 130) & (bg > 95) & (br - bb > 45)))
            if dark < 0.20 or gold < 0.10:
                continue
            sc = gold * 2.0 + dark * 0.3
            if dg_icon_idx is not None:
                sc += self._icon_matcher._score_3d_die_vs_icon(body, dg_icon_idx)
            if sc > best_score:
                best_score = sc
                best_idx = idx
        return best_idx

    @staticmethod
    def _is_iridescent_die(frame: np.ndarray, center: Tuple[float, float]) -> bool:
        """Detect 变彩方块 (80893020/80893023) via its unique simultaneous vivid red + cyan-blue marbling."""
        cx, cy = center
        body = _crop_norm(
            frame,
            (max(0.0, cx - 0.021), max(0.0, cy - 0.034), min(1.0, cx + 0.021), min(1.0, cy + 0.034)),
        )
        if body.size == 0 or body.ndim != 3:
            return False
        p = body.astype(np.int16)
        b, g, r = p[:, :, 0], p[:, :, 1], p[:, :, 2]
        sat_red = float(np.mean((r > 130) & (r - g > 40) & (r - b > 35)))
        sat_cyan = float(np.mean((b > 110) & (g > 105) & (b - r > 20)))
        if sat_red < 0.08 or sat_cyan < 0.015:
            return False
        rb = r - b
        return float(np.percentile(rb, 5)) <= -12.0 and float(np.percentile(rb, 95)) >= 80.0

    @staticmethod
    def _is_badge_highlighted(patch: np.ndarray) -> bool:
        """Selected diamond badges have vivid cyan-green or coral-red glowing borders (BGR input)."""
        if patch.size == 0 or patch.ndim != 3:
            return False
        p = patch.astype(np.int16)
        b, g, r = p[:, :, 0], p[:, :, 1], p[:, :, 2]
        cyan_green = float(np.mean((g > 140) & (g - r > 30)))
        # HDR / washed-out WGC fallback: bright cyan border where g still leads r noticeably
        cyan_hdr = float(np.mean((g > 155) & (g - r > 18) & (b > 120)))
        coral_red = _badge_red_ratio((r > 155) & (r - g > 50) & (r - b > 40))
        return cyan_green > 0.055 or cyan_hdr > 0.11 or coral_red > 0.075

    @staticmethod
    def _is_die_ring_highlighted(frame: np.ndarray, cx_norm: float) -> bool:
        """Detect the vivid green glowing ring directly underneath a selected 3D die (resilient to HDR/WGC color shift)."""
        if frame is None or frame.ndim != 3:
            return False
        # Sample strictly the glowing arc between the die bottom (~0.502) and its pip badge so unselected green dice never trigger.
        ring = _crop_norm(
            frame,
            (max(0.0, cx_norm - 0.024), 0.504, min(1.0, cx_norm + 0.024), 0.516),
        )
        if ring.size == 0 or ring.ndim != 3:
            return False
        p = ring.astype(np.int16)
        b, g, r = p[:, :, 0], p[:, :, 1], p[:, :, 2]
        ring_g = float(np.mean((g > 110) & (g - r >= 22) & (g >= b)))
        ring_hdr = float(np.mean((g > 130) & (g - r >= 14)))
        return ring_g >= 0.09 or ring_hdr >= 0.12

    def read_settle_modifier_pct(self, task) -> Optional[float]:
        """Read the live settle-time percentage pill on the top-right of the 结算 button (e.g. '-30%', '-20%', '+10%')."""
        txt = _ocr_text(task, BattleRegions.SETTLE_MOD_BADGE)
        if not txt:
            return None
        cleaned = txt.replace(" ", "").replace("－", "-").replace("—", "-").replace("＋", "+")
        m = re.search(r"([+-])\s*(\d{1,3})\s*%", cleaned)
        if not m:
            return None
        sign = -1.0 if m.group(1) == "-" else 1.0
        val = int(m.group(2))
        if val <= 0 or val > 200:
            return None
        return sign * (val / 100.0)

    def has_top_left_weather_icon(self, task) -> bool:
        """Return True if the top-left '特殊效果' icon/label is visible during battle."""
        txt = _ocr_text(task, BattleRegions.WEATHER_ICON_LABEL)
        return "特殊效果" in txt or "效果" in txt

    def read_weather_from_screen(self, task, wide_panel: bool = False) -> WeatherModifiers:
        """OCR the special effect name & rule description from the battle-start popup or top-left detail panel."""
        name_txt = _ocr_text(task, BattleRegions.WEATHER_POPUP_NAME)
        desc_txt = _ocr_text(task, BattleRegions.WEATHER_POPUP_DESC)
        if wide_panel and not desc_txt:
            desc_txt = _ocr_text(task, BattleRegions.WEATHER_PANEL_WIDE)
        elif wide_panel:
            # Also capture side-panel tooltip text if clicking top-left icon opens a left/center card
            extra = _ocr_text(task, BattleRegions.WEATHER_PANEL_WIDE)
            if extra and extra not in desc_txt:
                desc_txt = f"{desc_txt} {extra}"
        return parse_weather(name_txt, desc_txt)

    @staticmethod
    def detect_hud_blazing_state(frame: Optional[np.ndarray]) -> bool:
        """Detect fiery orange-red glow around bottom-left Core Badge when 热焰徽记 enters 炽炎状态."""
        if frame is None or frame.ndim != 3:
            return False
        patch = _crop_norm(frame, BattleRegions.PLAYER_CORE_BADGE_ROI)
        if patch.size == 0:
            return False
        p = patch.astype(np.int16)
        b, g, r = p[:, :, 0], p[:, :, 1], p[:, :, 2]
        fire_ratio = float(np.mean((r > 180) & (r - b > 85) & (g > 60)))
        return fire_ratio >= 0.14

    def read_battle_state(
        self,
        task,
        core_badge: CoreBadgeArchetype = CoreBadgeArchetype.FATE,
        weather: Optional[WeatherModifiers] = None,
        equipped_badge_ids: Tuple[int, ...] = (),
        equipped_dice_pool: Tuple[int, ...] = (),
        blazing_state: bool = False,
        benefit_marks: int = 0,
        hot_dice_triggered: bool = False,
        turn_number: int = 1,
        elixir_pip: Optional[int] = None,
        core_badge_level: int = 3,
        remaining_dice_pool: Tuple[int, ...] = (),
        turn_trackers=None,
        phase: Optional[BattlePhase] = None,
        read_settle_mod: bool = True,
    ) -> BattleState:
        if phase is None:
            phase = task._battle_phase()
        state = BattleState(
            phase=phase,
            core_badge=core_badge,
            weather=weather or WeatherModifiers(),
            equipped_badge_ids=equipped_badge_ids,
            equipped_dice_pool=equipped_dice_pool,
            blazing_state=blazing_state,
            benefit_marks=benefit_marks,
            hot_dice_triggered=hot_dice_triggered,
            turn_number=turn_number,
            elixir_pip=elixir_pip,
            core_badge_level=core_badge_level,
            remaining_dice_pool=remaining_dice_pool,
        )
        if turn_trackers is not None:
            state.turn_trackers = turn_trackers

        if phase not in (BattlePhase.PLAYER_ROLL, BattlePhase.PLAYER_SELECT):
            return state

        # Read 2.0X speed status
        speed_text = _ocr_text(task, BattleRegions.SPEED_BTN)
        if re.search(r"2[.,]0", speed_text):
            state.is_speed_2x = True
        elif re.search(r"1[.,][05]", speed_text):
            state.is_speed_2x = False

        # Read Player HP & Enemy HP via dedicated 0-9 DigitRecognizer (OCR fallback)
        state.player_hp = self.read_player_hp(task)
        state.enemy_hp = self.read_enemy_hp(task)

        if phase == BattlePhase.PLAYER_SELECT:
            score_val = self.read_turn_score(task)
            state.turn_score = score_val if score_val is not None else 0
            if read_settle_mod:
                state.settle_mod_pct = self.read_settle_modifier_pct(task)
            no_combo = _ocr_text(task, BattleRegions.NO_COMBO_HINT)
            state.has_no_combo_hint = "未选中" in no_combo

            match_pool = remaining_dice_pool if remaining_dice_pool else equipped_dice_pool
            frame = getattr(task, "frame", None)
            dice = self.detect_pips_from_frame(frame, equipped_dice_pool=match_pool) if frame is not None else []
            state.active_dice = dice
            state.kept_dice_count = max(0, 6 - len(dice))

        return state
