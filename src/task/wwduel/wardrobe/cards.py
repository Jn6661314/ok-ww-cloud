"""Local visual checks for saved rows. Keep icon features only, never player screenshots."""
import re
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from .loadout import EMBLEM_IDS


@lru_cache(maxsize=1)
def _templates():
    """Ignore the hexagonal border and text shared by all seven badges."""
    path = Path(__file__).resolve().parents[1] / 'cube/data/icon_bank.npz'
    with np.load(path, allow_pickle=False) as bank:
        ids, images = bank['core_badge_ids'], bank['core_badge_grays']
        if set(ids) != set(EMBLEM_IDS) or images.shape != (len(EMBLEM_IDS), 48, 48):
            raise ValueError('徽记图标库与规则不匹配')
        return [(EMBLEM_IDS[i], icon[8:35, 6:42].copy()) for i, icon in zip(ids, images)]


def read_emblem(frame, row=None):
    """Match only the player's badge on the 16:9 details page or a numbered card."""
    h, w = frame.shape[:2]
    if abs(w / h - 16 / 9) > .015:
        return ''
    if row is None:
        x, y, side = .095, .505, .085
    else:
        x, y, side = .105, row - .073, .062
    cx, cy, radius = round(w*x), round(h*y), round(w*side*.57)
    patch = frame[cy-radius:cy+radius, cx-radius:cx+radius, :3]
    if not radius or patch.shape[:2] != (2*radius, 2*radius):
        return ''
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    if gray.std() < 14:
        return ''
    scores = {name: -1. for name, _ in _templates()}
    for size in (50, 53, 55, 57, 60):
        img = cv2.resize(gray, (size, size),interpolation=cv2.INTER_AREA)
        # Exclude maxima on the rim. The template centre is 18,16.
        mid = size // 2
        for name, template in _templates():
            corr = cv2.matchTemplate(img, template, cv2.TM_CCOEFF_NORMED)
            peak = corr[mid-21:mid-9, mid-22:mid-13].max()
            scores[name] = max(scores[name], float(peak))
    best, second = sorted(scores, key=scores.get, reverse=True)[:2]
    # The elixir flask has a translucent dark centre on saved cards.
    orb = best == '灵药徽记'
    if scores[best] >= (.445 if orb else .50) and scores[best] - scores[second] >= (.12 if orb else .10):
        return best
    # On the detail screen a green sheen passes over the dancer. Require
    # the distinctive gold ribbon at her left as well as the silhouette.
    if (row is None and best=='共舞徽记' and scores[best]>=.395
            and scores[best]-scores[second]>=.135):
        gold=frame[round(.520*h):round(.540*h),round(.064*w):round(.085*w),:3]
        b,g,r=cv2.split(gold.astype('int16'))
        if ((g>112)&(g-b>42)&(r>=g+4)).mean()>.17:
            return best
    # The higher-tier blue flask is partly transparent.
    # Accept a weak match only when the colour and a larger margin agree.
    if orb and scores[best] >= .39 and scores[best] - scores[second] >= .19:
        b, g, r = cv2.split(patch.astype('int16'))
        if ((b > 100) & (b - g > 32) & (b - r > 52)).mean() > .035:
            return best
    return ''


def has_curios(frame, count, unlocked, row=None):
    """Check the occupied interiors, excluding hexagon rims, labels and locked slots.

    The card always has three positions. Challenge details centre just the
    unlocked positions under the player's emblem. Never sample the opponent.
    """
    if not 1 <= count <= unlocked <= 3:
        return False
    h, w = frame.shape[:2]
    if abs(w / h - 16 / 9) > .015:
        return False
    if row is None:
        x, y = .0953 - .0159 * (unlocked - 1), .586
    else:
        # Both scales of the active card keep this patch inside the rim.
        x, y = .0745, row + .002
    radius = round(.007 * w)
    for i in range(count):
        cx, cy = round((x + .032 * i) * w), round(y * h)
        patch = frame[cy-radius:cy+radius, cx-radius:cx+radius, :3]
        if not radius or patch.shape[:2] != (2 * radius, 2 * radius):
            return False
        gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
        if gray.std() < 13 or (gray > 91).mean() < .025:
            return False
    return True


def model_in_single_slot(frame, matcher):
    """The starting Fate card has a single centred Mech Model."""
    if not matcher.loaded or 80895001 not in matcher.badge_ids:
        return False
    i = matcher.badge_ids.index(80895001)
    template = matcher.badge_grays[i, 6:30, 6:30].astype('uint8')
    h, w = frame.shape[:2]
    cx, cy, radius = round(.0953*w), round(.586*h), round(.015625*w)
    gray = cv2.cvtColor(frame[cy-radius:cy+radius, cx-radius:cx+radius, :3], cv2.COLOR_BGR2GRAY)
    for side in (46, 49, 52):
        image = cv2.resize(gray, (side, side), interpolation=cv2.INTER_AREA)
        corr = cv2.matchTemplate(image, template, cv2.TM_CCOEFF_NORMED)
        mid = side // 2 - 12
        if corr[mid-4:mid+5, mid-4:mid+5].max() >= .68:
            return True
    return False


def slot_rows(task, frame):
    """Map unambiguous two-digit labels to the vertical centre of their slot number."""
    rows = {}
    singles = []
    h,w = frame.shape[:2]
    for box in task.ocr(.427, .19, .486, .934, frame=frame, threshold=.58):
        number = ''.join(box.name.split())
        if re.fullmatch('[0-9]',number):
            x,y = box.center()
            singles.append((x/w,y/h,number))
        if re.fullmatch(r'0[1-9]|1[0-9]', number):
            y = box.center()[1] / h
            if number in rows:
                return {}
            rows[number] = y
    # A selected card grows slightly, and OCR may split 05 into 0 and 5.
    # Require both digits in the correct columns and on the same baseline.
    for x,y,digit in singles:
        if digit not in '01' or not .435 <= x <= .45:
            continue
        right=[(b,c) for a,b,c in singles if .453<=a<=.472 and
               .013<=a-x<=.026 and abs(b-y)<.008]
        if len(right)!=1 or any(abs(v-y)<.05 for v in rows.values()):
            continue
        b,c=right[0]
        number=digit+c
        if number=='00':
            continue
        if number in rows:
            return {}
        rows[number]=(b+y)/2
    return rows


def selected(frame, y):
    """Check both rims, or the top rim and both rails at the faded list edge."""
    h, w = frame.shape[:2]
    for line in (y - .143, y + .038):
        patch = frame[round((line - .014) * h):round((line + .014) * h),
                      round(.176 * w):round(.404 * w), :3]
        if not patch.size:
            return False
        b, g, r = cv2.split(patch)
        if ((b > 84) & (g > 152) & (r > 176)).mean(axis=1).max() < .60:
            if line < y or not .828 <= y <= .854:
                return False
            # Slot 08 can sit under the footer gradient. Its top and both
            # vertical rails are still intact above the name and slot number.
            for start,end in ((.034,.051),(.458,.474)):
                rail=frame[round((y-.119)*h):round((y-.043)*h),
                           round(start*w):round(end*w),:3]
                if not rail.size:
                    return False
                b,g,r=cv2.split(rail)
                light=((b>84)&(g>152)&(r>176)).mean(axis=0)
                if (light>.82).sum()<2:
                    return False
    return True


def card_features(frame, y, scale=1., *, legacy=False):
    """Capture a tiny descriptor of the emblem, six dice and three curio slots."""
    if legacy:  # Only for pre-upgrade save journals. These miss the icon centres.
        points = [(.092, y - .073, .022)]
        points.extend((.189 + i * .045, y - .082, .0148) for i in range(6))
        points.extend((.059 + i * .033, y, .0114) for i in range(3))
    else:
        points = [(.1094, y - .073, .022)]
        points.extend((.2035 + i * .0435, y - .082, .0148) for i in range(6))
        points.extend((.0776 + i * .032, y + .002, .009) for i in range(3))
    return _features(frame, [(.254+(x-.254)*scale, y+(cy-y)*scale, s*scale)
                             for x,cy,s in points])


def challenge_features(frame, unlocked=3):
    """In-memory only. Consecutive encounters often share exactly the same gear."""
    points = [(.097, .493, .023)]
    points.extend((.171 + i * .036, .568, .013) for i in range(6))
    points.extend((.0953 - .0159 * (unlocked - 1) + i * .032, .586, .009)
                  for i in range(unlocked))
    return _features(frame, points)


def same_challenge(frame, saved, unlocked):
    """Compare individual icons despite minor video noise between encounters."""
    current = challenge_features(frame, unlocked)
    if not current or not saved or len(current) != len(saved):
        return False
    a = np.frombuffer(bytes.fromhex(current), np.uint8).reshape(-1, 19).astype('int16')
    b = np.frombuffer(bytes.fromhex(saved), np.uint8).reshape(-1, 19)
    # The animated emblem is matched separately by read_emblem.
    delta = np.abs(a[1:] - b[1:])
    return (delta[:, :3].max() <= 20 and delta[:, 3:].mean(axis=1).max() <= 13
            and delta.mean() <= 7)


def _features(frame, points):
    h, w = frame.shape[:2]
    data = bytearray()
    for x, cy, size in points:
        radius = round(size * w)
        px, py = round(x * w), round(cy * h)
        patch = frame[py - radius:py + radius, px - radius:px + radius, :3]
        if patch.shape[:2] != (2 * radius, 2 * radius):
            return ''
        sample = cv2.resize(patch, (4, 4), interpolation=cv2.INTER_AREA)
        data.extend(sample.mean(axis=(0, 1)).astype('uint8').tobytes())
        data.extend(cv2.cvtColor(sample, cv2.COLOR_BGR2GRAY).tobytes())
    return data.hex()


def same_icons(frame, y, saved, *, legacy=False):
    """Require every icon to match, allowing small vertical OCR shifts and video compression."""
    if not isinstance(saved, str) or not re.fullmatch('[0-9a-f]{380}', saved):
        return False
    ref = np.frombuffer(bytes.fromhex(saved), np.uint8).reshape(10, 19).astype('int16')
    if ref[:7, 3:].std(axis=1).min() < 5:
        return False
    # Selecting a card scales it about its centre by 3%. Compare the
    # same ten icons on both sides of the animation.
    for scale,dy in ((s,d) for s in (1.,.970,1.031) for d in (0,-.002,.002,-.004,.004)):
        raw = card_features(frame, y + dy, scale, legacy=legacy)
        if not raw:
            continue
        cur = np.frombuffer(bytes.fromhex(raw), np.uint8).reshape(10, 19)
        delta = np.abs(cur - ref)
        if (delta[:, :3].max() <= 27 and delta[:, 3:].mean(axis=1).max() <= 20
                and delta.mean() <= 12):
            return True
    return False
