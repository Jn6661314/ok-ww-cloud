"""手机投屏：从游戏画面自动定位右下角技能/普攻按钮, 以及固定的 UI 入口图标。

为什么能做
----------
鸣潮手游的操作按钮是**半透明深色圆盘**, 位置关系固定; 只有**图标内容**会因
角色/声骸而变。老实现只认"白色笔画 + 面积最大", 换个角色图标一变就全乱
(实机: 别的角色会把普攻认成闪避、大招认成声骸)。

现在分两层, 都不依赖具体角色的图标画法:

1. **圆盘几何**: 用 HoughCircles 找右下角的按钮圆盘(与图标内容无关), 以
   「普攻」为锚点, 按**相对偏移**(单位=帧高)套出 共鸣技能 / 声骸技能 /
   共鸣解放 / 跳跃。偏移由实机标定, 见 ``BUTTON_OFFSETS``。
2. **固定图标形状**: 跳跃、冲刺/闪避、锁敌(Y)、索拉指南(F2)、先约电台(F4)
   这几个是**与角色无关的 UI 图标**。把白色笔画二值化成 32x32 的"形状指纹",
   与 ``assets/phone_ui/*.png`` 里的电脑端图标算 IoU —— 电脑端和手机端是同一
   套 art, 只有大小和背景不同, 形状指纹换算后一致(实机 IoU 0.60/0.60, 其余
   ≤0.42)。这样做的好处是: 换角色、换分辨率、换 HUD 缩放都不用重新标定。

这里只做**建议**: 返回值先填进校准表里的空位, 用户手工点过的键一律保留;
识别不到就不猜, 校准窗口照旧可以手动点。
"""

import os
from dataclasses import dataclass, field

import cv2
import numpy as np

# 右下角控制区。放宽到 55% 是因为用户可能自定义按键布局, 但仍排除左上角的
# 任务图标/队友头像(那些误匹配曾把普攻定位到队伍栏)。
CONTROL_X_MIN = 0.55
CONTROL_Y_MIN = 0.55

# 白色图标: 图标本身纯白/浅灰, 背景再花也进不来。
WHITE_VALUE_MIN = 165
WHITE_SATURATION_MAX = 100

# 最低/最高图标面积(按整帧面积缩放)。太小的是噪点, 太大的是整片高光。
ICON_AREA_MIN_RATIO = 0.00006
ICON_AREA_MAX_RATIO = 0.0035

# 图标边长占帧高的比例。小窗口 1321x629 下约 11~113px, 能覆盖本作图标。
ICON_SIZE_MIN_RATIO = 0.018
ICON_SIZE_MAX_RATIO = 0.18

# 彩色圆环(共鸣解放)的 HSV 区间。红色/橙色都算, 避开棕色地面。
RING_HUE_MAX = 30
RING_SATURATION_MIN = 80
RING_VALUE_MIN = 110
RING_SCORE_MIN = 0.08

# 圆盘检测(HoughCircles)。半径按帧高缩放: 实机 1080 高时普攻半径约 46px,
# 其它按钮 28~40px。
DISC_RADIUS_MIN_RATIO = 0.020
DISC_RADIUS_MAX_RATIO = 0.058
DISC_MIN_DIST_RATIO = 0.055
DISC_PARAM1 = 140
DISC_PARAM2 = 30
# 圆盘里至少要有这么多笔画像素(白色或边缘), 否则是背景上的假圆。
DISC_MIN_INK = 0.015

# 相对「普攻」按钮的偏移, 单位=帧高。实机 2400x1080 标定:
#   普攻 (0.8095,0.7858) 共鸣技能 (0.7389,0.8701) 声骸 (0.7411,0.6904)
#   共鸣解放 (0.6930,0.7786) 跳跃 (0.8789,0.7002)
BUTTON_OFFSETS = {
    'e': (-0.157, 0.084),
    'q': (-0.152, -0.095),
    'space': (0.154, -0.086),
    'r': (-0.259, -0.007),
}
# 允许的偏差(帧高为单位)。实机测得各键残差 0.02~0.03, 留一倍余量。
# 共鸣解放离普攻最远, 对 HUD 缩放最敏感, 单独放宽一点。
OFFSET_TOLERANCE = 0.055
OFFSET_TOLERANCE_BY_KEY = {'r': 0.075}

# 与角色无关的 UI 图标形状库(电脑端截图, 白色线稿)。
# 目录相对 <working>: assets/phone_ui/<label>.png
UI_ICON_DIR = ('assets', 'phone_ui')
# label -> (帧内允许出现的区域比例 (x1,y1,x2,y2), 可直接映射成的按键)
UI_ICON_SPECS = {
    'space': ((0.55, 0.35, 1.0, 1.0), 'space'),
    'dodge': ((0.55, 0.35, 1.0, 1.0), None),
    'y': ((0.55, 0.0, 1.0, 1.0), None),
    'f2': ((0.40, 0.0, 1.0, 0.22), 'f2'),
    'battle_pass': ((0.40, 0.0, 1.0, 0.22), 'battle_pass'),
    # 手游顶栏的「先约电台」是方形唱片图标(唱片+左侧竖条)，和 PC 端的罗盘不同，
    # 而且比 f2 星形更容易在缩小后混淆。手机分支优先用它，PC 端仍用 battle_pass。
    'battle_pass_phone': ((0.40, 0.0, 1.0, 0.22), 'battle_pass'),
    # 指南书左侧「活跃行迹」页签(纯图标，没有文字可 OCR)。
    'activity_trace': ((0.0, 0.0, 0.25, 0.60), None),
}
SHAPE_SIDE = 32
SHAPE_IOU_MIN = 0.48
SHAPE_IOU_MARGIN = 0.10
# 个别图标(锁敌)在手机上出现的位置/形态不稳定, 认得出来只报告, 不自动填键;
# 真要填, 要求高得多的相似度。
UI_ICON_MIN_OVERRIDE = {'y': 0.62, 'activity_trace': 0.50,
                        'battle_pass_phone': 0.55}
# 活跃行迹是"外菱形 + 内月牙"分离笔画，默认闭运算仍会拆成多个 blob。
# 对它单独做"邻近 blob 合并"：只并原图笔画，不做大核膨胀，避免线条变粗
# 后与模板 IoU 掉到接近 0。单位是帧高比例。
UI_ICON_GROUP_GAP = {'activity_trace': 0.055}
# 局部亮度阈值覆盖。页签图标画在深色底板上、半透明, 实测笔画亮度只有
# 100~150: 用默认 165 只剩 97 个像素、IoU 直接掉到 0.00; 降到 100 后
# 笔画连起来, 与模板 IoU 0.93。
UI_ICON_INK_MIN = {'activity_trace': 100}

# 横向偏差: 超过这个距离就不认为属于同一组按钮。
GROUP_X_RATIO = 0.20
GROUP_Y_RATIO = 0.18

# 左下角移动摇杆。静止时它是半透明圆盘, 很多机型/画面下几乎看不见;
# 校准窗口会先按一下左下角把它「唤出来」, 再用按下前后的差分定位。
JOYSTICK_X_MAX = 0.45
JOYSTICK_Y_MIN = 0.55
JOYSTICK_RADIUS_MIN_RATIO = 0.04
JOYSTICK_RADIUS_MAX_RATIO = 0.16
JOYSTICK_DRAG_RATIO = 0.65
JOYSTICK_DIFF_THRESHOLD = 16


@dataclass
class ButtonCandidate:
    """一个候选按钮。坐标是原帧像素, 比例由调用方换算。"""

    x: float
    y: float
    radius: float
    area: int
    box: tuple
    ring_score: float = 0.0
    kind: str = ''
    # 'disc' = 圆盘(Hough), 'icon' = 白色笔画连通块
    source: str = 'icon'
    shape: object = None
    ink: float = 0.0

    @property
    def ratio(self):
        return self.x, self.y


@dataclass
class DetectionResult:
    """自动定位结果; ``mapping`` 可直接交给 ``phone_mirror_keymap.save``。"""

    mapping: dict = field(default_factory=dict)
    candidates: list = field(default_factory=list)
    reasons: list = field(default_factory=list)
    # 摇杆定位成功时为 (中心x, 中心y, 半径) 像素坐标; 失败为 None。
    joystick: tuple = None
    # 认出来的固定 UI 图标: label -> (ratio_x, ratio_y, score)
    icons: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# 白色笔画 / 形状指纹
# ---------------------------------------------------------------------------


def white_mask(frame, value_min=WHITE_VALUE_MIN):
    """白色笔画掩码(0/1 uint8)。图标是纯白线稿, 背景再花也不进这个掩码。

    value_min 可调: 战斗 HUD 是纯白, 用默认值; 界面里半透明的页签图标
    亮度只有 100~150, 要用更低的阈值才连成完整笔画。
    """
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    return ((hsv[..., 1] <= WHITE_SATURATION_MAX)
            & (hsv[..., 2] >= value_min)).astype(np.uint8)


def shape_signature(mask, side=SHAPE_SIDE):
    """把一块笔画裁紧、居中、缩放到 side×side, 当作与尺度无关的形状指纹。"""
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return None
    crop = mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    h, w = crop.shape
    longer = max(h, w)
    canvas = np.zeros((longer, longer), np.uint8)
    canvas[(longer - h) // 2:(longer - h) // 2 + h,
           (longer - w) // 2:(longer - w) // 2 + w] = crop
    scaled = cv2.resize(canvas, (side, side), interpolation=cv2.INTER_AREA)
    return (scaled > 0.4).astype(np.float32)


def shape_iou(a, b):
    if a is None or b is None:
        return 0.0
    union = np.logical_or(a > 0.5, b > 0.5).sum()
    if not union:
        return 0.0
    return float(np.logical_and(a > 0.5, b > 0.5).sum()) / float(union)


_icon_template_cache = {}


def ui_icon_dir(working_root=None):
    """``assets/phone_ui`` 的绝对路径; 不传时按本文件位置推。"""
    if working_root is None:
        working_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(working_root, *UI_ICON_DIR)


def load_ui_icon_templates(folder=None, force=False):
    """读 ``assets/phone_ui/*.png`` 并转成形状指纹; 缺文件就跳过(不报错)。"""
    folder = folder or ui_icon_dir()
    if not force and _icon_template_cache.get('folder') == folder:
        return _icon_template_cache['templates']
    templates = {}
    for label in UI_ICON_SPECS:
        path = os.path.join(folder, f'{label}.png')
        image = cv2.imread(path) if os.path.isfile(path) else None
        if image is None:
            continue
        mask = white_mask(image)
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
        shape = shape_signature(mask)
        if shape is None or shape.sum() < 8:
            continue
        templates[label] = shape
    _icon_template_cache['folder'] = folder
    _icon_template_cache['templates'] = templates
    return templates


def _white_blobs(frame, region=None, merge_ratio=0.008, value_min=WHITE_VALUE_MIN):
    """按连通块取白色笔画, 返回 ([(掩码块, (x,y,w,h), 面积)], 整幅掩码)。"""
    if merge_ratio is None:
        merge_ratio = 0.008
    mask = white_mask(frame, value_min)
    if region is not None:
        h, w = frame.shape[:2]
        x1, y1, x2, y2 = [int(v) for v in (region[0] * w, region[1] * h,
                                          region[2] * w, region[3] * h)]
        band = np.zeros_like(mask)
        band[y1:y2, x1:x2] = mask[y1:y2, x1:x2]
        mask = band
    h, w = mask.shape[:2]
    ksize = max(3, int(h * merge_ratio) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ksize, ksize))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    out = []
    for i in range(1, count):
        x, y, bw, bh, area = stats[i]
        piece = np.zeros_like(mask)
        piece[y:y + bh, x:x + bw] = mask[y:y + bh, x:x + bw]
        out.append((piece, (int(x), int(y), int(bw), int(bh)), int(area)))
    return out, mask


def _group_nearby_blobs(blobs, gap):
    """把断开的笔画按中心距离合并成一枚图标；只并原始掩码，不膨胀线条。"""
    if not blobs:
        return []
    centers = [(bx + bw / 2.0, by + bh / 2.0)
               for _piece, (bx, by, bw, bh), _area in blobs]
    parent = list(range(len(blobs)))

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for i, (ix, iy) in enumerate(centers):
        for j in range(i + 1, len(blobs)):
            jx, jy = centers[j]
            if (ix - jx) ** 2 + (iy - jy) ** 2 <= gap ** 2:
                parent[find(j)] = find(i)
    groups = {}
    for index, (piece, bounds, area) in enumerate(blobs):
        groups.setdefault(find(index), []).append((piece, bounds, area))
    merged = []
    for members in groups.values():
        x1 = min(b[0] for _p, b, _a in members)
        y1 = min(b[1] for _p, b, _a in members)
        x2 = max(b[0] + b[2] for _p, b, _a in members)
        y2 = max(b[1] + b[3] for _p, b, _a in members)
        canvas = np.zeros((y2 - y1, x2 - x1), np.uint8)
        for piece, (bx, by, bw, bh), _area in members:
            source = piece[by:by + bh, bx:bx + bw]
            target = canvas[by - y1:by - y1 + bh, bx - x1:bx - x1 + bw]
            np.maximum(target, source, out=target)
        merged.append((canvas, (x1, y1, x2 - x1, y2 - y1),
                       int((canvas > 0).sum())))
    return merged


def detect_ui_icons(frame, templates=None):
    """认跳跃/闪避/锁敌/F2/F4 这些与角色无关的图标。

    返回 ``{label: {'center': (x, y), 'score': float, 'box': (x,y,w,h)}}``。
    每个 label 只取最像的一个, 且要求明显胜过次优(避免把图鉴/活动图标
    认成这些入口)。
    """
    if frame is None:
        return {}
    templates = templates if templates is not None else load_ui_icon_templates()
    if not templates:
        return {}
    h, w = frame.shape[:2]
    found = {}
    for label, shape in templates.items():
        region = UI_ICON_SPECS.get(label, ((0.0, 0.0, 1.0, 1.0), None))[0]
        blobs, _ = _white_blobs(
            frame, region=region,
            value_min=UI_ICON_INK_MIN.get(label, WHITE_VALUE_MIN))
        if label in UI_ICON_GROUP_GAP:
            blobs = _group_nearby_blobs(blobs, UI_ICON_GROUP_GAP[label] * h)
        scored = []
        for piece, (bx, by, bw, bh), area in blobs:
            if max(bw, bh) < ICON_SIZE_MIN_RATIO * h * 0.6:
                continue
            if max(bw, bh) > ICON_SIZE_MAX_RATIO * h * 2.5:
                continue
            score = shape_iou(shape_signature(piece), shape)
            if score <= 0:
                continue
            scored.append((score, bx, by, bw, bh))
        if not scored:
            continue
        scored.sort(reverse=True)
        best = scored[0]
        second = scored[1][0] if len(scored) > 1 else 0.0
        need = UI_ICON_MIN_OVERRIDE.get(label, SHAPE_IOU_MIN)
        if best[0] < need or best[0] - second < SHAPE_IOU_MARGIN:
            continue
        found[label] = {'score': round(best[0], 3),
                        'center': (best[1] + best[3] / 2.0, best[2] + best[4] / 2.0),
                        'box': (best[1], best[2], best[3], best[4])}
    return found


# ---------------------------------------------------------------------------
# 圆盘(与图标内容无关)
# ---------------------------------------------------------------------------


def find_button_discs(frame):
    """HoughCircles 找右下角的按钮圆盘, 返回 [(cx, cy, r)]。"""
    if frame is None:
        return []
    frame = np.asarray(frame)
    if frame.ndim != 3 or frame.shape[0] < 64 or frame.shape[1] < 64:
        return []
    h, w = frame.shape[:2]
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 1.2)
    r_min = max(8, int(DISC_RADIUS_MIN_RATIO * h))
    r_max = max(r_min + 4, int(DISC_RADIUS_MAX_RATIO * h))
    circles = cv2.HoughCircles(
        gray, cv2.HOUGH_GRADIENT, dp=1.5, minDist=int(DISC_MIN_DIST_RATIO * h),
        param1=DISC_PARAM1, param2=DISC_PARAM2, minRadius=r_min, maxRadius=r_max)
    if circles is None:
        return []
    out = []
    for cx, cy, r in np.round(circles[0]).astype(int):
        if cx < w * CONTROL_X_MIN or cy < h * CONTROL_Y_MIN:
            continue
        out.append((int(cx), int(cy), int(r)))
    return out


def disc_ink(frame, cx, cy, r):
    """圆盘里的笔画占比(白色 + 边缘), 用来区分真按钮和背景上的假圆。"""
    h, w = frame.shape[:2]
    y1, y2 = max(0, cy - r), min(h, cy + r + 1)
    x1, x2 = max(0, cx - r), min(w, cx + r + 1)
    patch = frame[y1:y2, x1:x2]
    if patch.size == 0:
        return 0.0
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    yy, xx = np.ogrid[y1:y2, x1:x2]
    inside = ((xx - cx) ** 2 + (yy - cy) ** 2) <= (r * 0.85) ** 2
    if not inside.any():
        return 0.0
    bright = ((gray >= 150) & inside).sum() / float(inside.sum())
    edges = cv2.Canny(gray, 60, 160)
    density = ((edges > 0) & inside).sum() / float(inside.sum())
    return float(max(bright, density))


def _ring_score(frame, cand):
    """候选图标外圈是否有彩色能量环(共鸣解放)。"""
    h, w = frame.shape[:2]
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    r = max(8.0, float(cand.radius))
    inner, outer = int(r * 1.15), int(r * 2.0)
    y1, y2 = max(0, int(cand.y - outer)), min(h, int(cand.y + outer + 1))
    x1, x2 = max(0, int(cand.x - outer)), min(w, int(cand.x + outer + 1))
    if x2 <= x1 or y2 <= y1:
        return 0.0
    yy, xx = np.ogrid[y1:y2, x1:x2]
    dist = np.sqrt((xx - cand.x) ** 2 + (yy - cand.y) ** 2)
    annulus = (dist >= inner) & (dist <= outer)
    if not annulus.any():
        return 0.0
    patch = hsv[y1:y2, x1:x2]
    orange = ((patch[..., 0] <= RING_HUE_MAX)
              & (patch[..., 1] >= RING_SATURATION_MIN)
              & (patch[..., 2] >= RING_VALUE_MIN))
    return float((orange & annulus).sum()) / float(annulus.sum())


def detect_button_candidates(frame):
    """右下角的按钮候选: 白色笔画块 + Hough 圆盘(合并去重)。

    白色笔画路径给出的中心更贴近图标本身, 圆盘路径负责"图标不是白线稿"
    (彩色/复杂图形)时仍然找得到按钮 —— 这就是换角色也能用的关键。
    """
    if frame is None:
        return []
    frame = np.asarray(frame)
    if frame.ndim != 3 or frame.shape[0] < 64 or frame.shape[1] < 64:
        return []
    h, w = frame.shape[:2]
    region = (CONTROL_X_MIN, CONTROL_Y_MIN, 1.0, 1.0)
    blobs, _ = _white_blobs(frame, region=region)
    area_min = ICON_AREA_MIN_RATIO * h * w
    area_max = ICON_AREA_MAX_RATIO * h * w
    size_min = ICON_SIZE_MIN_RATIO * h
    size_max = ICON_SIZE_MAX_RATIO * h
    candidates = []
    for piece, (x, y, bw, bh), area in blobs:
        if area < area_min or area > area_max:
            continue
        if bw < size_min or bh < size_min or bw > size_max or bh > size_max:
            continue
        ys, xs = np.nonzero(piece)
        cand = ButtonCandidate(
            x=float(xs.mean()), y=float(ys.mean()),
            radius=max(bw, bh) / 2.0, area=int(area),
            box=(int(x), int(y), int(bw), int(bh)), source='icon',
            shape=shape_signature(piece))
        cand.ring_score = _ring_score(frame, cand)
        candidates.append(cand)

    taken = [(c.x, c.y, c.radius) for c in candidates]
    for cx, cy, r in find_button_discs(frame):
        ink = disc_ink(frame, cx, cy, r)
        if ink < DISC_MIN_INK:
            continue
        # 与已有白色笔画候选几乎重合就不重复加。
        if any(abs(cx - x) <= 0.6 * r and abs(cy - y) <= 0.6 * r
               for x, y, _ in taken):
            continue
        cand = ButtonCandidate(x=float(cx), y=float(cy), radius=float(r),
                               area=int(np.pi * r * r),
                               box=(cx - r, cy - r, 2 * r, 2 * r),
                               source='disc', ink=ink)
        cand.ring_score = _ring_score(frame, cand)
        candidates.append(cand)
    candidates.sort(key=lambda c: c.area, reverse=True)
    return candidates


# ---------------------------------------------------------------------------
# 分类
# ---------------------------------------------------------------------------


def _nearest(candidates, x, y):
    best, best_d = None, None
    for cand in candidates:
        d = ((cand.x - x) ** 2 + (cand.y - y) ** 2) ** 0.5
        if best_d is None or d < best_d:
            best, best_d = cand, d
    return best, best_d


def _fit_offsets(anchor, pool, frame_h, tolerance):
    """以 anchor 为普攻, 看能按相对偏移套出几个键。返回 (命中的键集合, 命中候选)。"""
    used = {id(anchor)}
    matched, cands = set(), {}
    for key, (dx, dy) in BUTTON_OFFSETS.items():
        target = (anchor.x + dx * frame_h, anchor.y + dy * frame_h)
        best, dist = _nearest([c for c in pool if id(c) not in used], *target)
        limit = max(tolerance, OFFSET_TOLERANCE_BY_KEY.get(key, 0.0) * frame_h)
        if best is None or dist is None or dist > limit:
            continue
        matched.add(key)
        cands[key] = best
        used.add(id(best))
    return matched, cands


def assign_button_kinds(candidates, frame_w, frame_h, icons=None):
    """给候选按钮分配按键。返回被赋值的候选(普攻在最前)。

    锚点不是"面积最大的圆盘"(背景里的假圆、道具框常常更大), 而是**整组偏移
    拟合得最好**的那个: 以它为普攻时, 共鸣技能/声骸/跳跃/共鸣解放都能在预期
    位置上找到候选。实机验证: 真普攻 4 个键全中, 假圆 0~1 个。
    命中数相同时才比面积。偏差超过 ``OFFSET_TOLERANCE`` 的键一律留空 ——
    宁可不填也不点错。
    """
    if not candidates:
        return []
    icons = icons or {}
    usable = [c for c in candidates
              if c.x >= frame_w * CONTROL_X_MIN and c.y >= frame_h * CONTROL_Y_MIN]
    if not usable:
        return []

    icon_points = {label: data['center'] for label, data in icons.items()}

    def is_icon(cand):
        return any(abs(cand.x - px) <= 0.5 * cand.radius
                   and abs(cand.y - py) <= 0.5 * cand.radius
                   for px, py in icon_points.values())

    pool = [c for c in usable if not is_icon(c)]
    if not pool:
        return []

    jump = icon_points.get('space')
    tolerance = OFFSET_TOLERANCE * frame_h
    best_anchor = None
    best_key = None
    for cand in pool:
        matched, cands = _fit_offsets(cand, pool, frame_h, tolerance)
        hits = len(matched)
        # 已认出跳跃图标时, 它必须落在普攻的右上(两者相对位置固定)。
        if jump is not None:
            if abs((jump[0] - cand.x) / frame_h - BUTTON_OFFSETS['space'][0]) <= 0.06 \
                    and abs((jump[1] - cand.y) / frame_h - BUTTON_OFFSETS['space'][1]) <= 0.06:
                hits += 1
        key = (hits, cand.area)
        if best_key is None or key > best_key:
            best_anchor, best_key = cand, key
    anchor = best_anchor
    anchor.kind = 'attack'

    assigned = [anchor]
    matched, cands = _fit_offsets(anchor, pool, frame_h, tolerance)
    for key in ('e', 'q', 'space', 'r'):
        cand = cands.get(key)
        if cand is None:
            continue
        cand.kind = key
        assigned.append(cand)

    # 共鸣解放兜底: 它在"声骸/共鸣技能那一列"的左边, 纵向夹在两者之间。
    # 只在该键预期位置附近找, 绝不跨到画面左边的背景上去。
    if not any(c.kind == 'r' for c in assigned):
        q = next((c for c in assigned if c.kind == 'q'), None)
        e = next((c for c in assigned if c.kind == 'e'), None)
        if q is not None and e is not None:
            dx, dy = BUTTON_OFFSETS['r']
            target = (anchor.x + dx * frame_h, anchor.y + dy * frame_h)
            limit = OFFSET_TOLERANCE_BY_KEY.get('r', OFFSET_TOLERANCE) * frame_h
            left = [c for c in pool if c not in assigned
                    and c.x < q.x - 0.01 * frame_w
                    and q.y - 0.03 * frame_h <= c.y <= e.y + 0.03 * frame_h
                    and ((c.x - target[0]) ** 2 + (c.y - target[1]) ** 2) ** 0.5 <= limit]
            if left:
                target_cand = min(left, key=lambda c: c.x)
                target_cand.kind = 'r'
                assigned.append(target_cand)

    # 跳跃: 已认出图标时直接用图标中心(比按偏移找圆盘准)。
    if jump is not None:
        cand, dist = _nearest(usable, *jump)
        if cand is not None and dist is not None and dist <= 0.06 * frame_h \
                and cand.kind != 'attack':
            for other in list(assigned):
                if other is not cand and other.kind == 'space':
                    other.kind = ''
                    assigned.remove(other)
            cand.kind = 'space'
            if cand not in assigned:
                assigned.append(cand)
    return assigned


def _legacy_assign(candidates, frame_w, frame_h):
    """老规则兜底(白色图标 + 相对位置), 圆盘路径完全失败时用。"""
    if not candidates:
        return []
    usable = [c for c in candidates
              if c.x >= frame_w * CONTROL_X_MIN and c.y >= frame_h * CONTROL_Y_MIN]
    if not usable:
        return []
    right = [c for c in usable
             if c.x >= frame_w * (CONTROL_X_MIN + (1 - CONTROL_X_MIN) * 0.45)]
    pool = right or usable
    attack = max(pool, key=lambda c: c.area)
    attack.kind = 'attack'
    remaining = [c for c in usable if c is not attack
                 and abs(c.x - attack.x) <= GROUP_X_RATIO * frame_w
                 and abs(c.y - attack.y) <= GROUP_Y_RATIO * frame_h]
    ringed = [c for c in remaining
              if c.ring_score >= RING_SCORE_MIN and c.x < attack.x - 0.01 * frame_w]
    if ringed:
        liberation = max(ringed, key=lambda c: c.ring_score)
        liberation.kind = 'r'
        remaining.remove(liberation)

    def pick(predicate):
        hits = [c for c in remaining if predicate(c)]
        if not hits:
            return None
        best = max(hits, key=lambda c: c.area)
        remaining.remove(best)
        return best

    echo = pick(lambda c: c.x < attack.x - 0.02 * frame_w
                and c.y < attack.y - 0.015 * frame_h)
    if echo is not None:
        echo.kind = 'q'
    skill = pick(lambda c: c.x < attack.x - 0.02 * frame_w
                 and c.y > attack.y + 0.005 * frame_h)
    if skill is not None:
        skill.kind = 'e'
    right_jump = [c for c in remaining if c.x > attack.x + 0.01 * frame_w]
    if right_jump:
        jump = min(right_jump, key=lambda c: abs(c.y - attack.y))
        jump.kind = 'space'
    return [attack] + [c for c in candidates if c.kind in ('r', 'q', 'e', 'space')]


def detect_joystick(frame, baseline=None):
    """定位左下角移动摇杆 (中心x, 中心y, 半径)。

    静止时摇杆在很多机型上几乎不可见, 所以 ``baseline`` 必须传「按下去之前」
    的一帧, 与正在按住摇杆的 ``frame`` 做差分。没有 baseline 时明确返回 None,
    不做静态圆环猜测(实机上会把草地/地形误判成摇杆)。
    """
    if frame is None:
        return None
    frame = np.asarray(frame)
    if frame.ndim != 3:
        return None
    h, w = frame.shape[:2]
    x_max, y_min = int(w * JOYSTICK_X_MAX), int(h * JOYSTICK_Y_MIN)
    r_min = max(12, int(h * JOYSTICK_RADIUS_MIN_RATIO))
    r_max = int(h * JOYSTICK_RADIUS_MAX_RATIO)

    if baseline is not None:
        base = np.asarray(baseline)
        if base.ndim == 3 and base.shape[:2] == (h, w):
            gray_a = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            gray_b = cv2.cvtColor(base, cv2.COLOR_BGR2GRAY)
            diff = cv2.absdiff(gray_a, gray_b)
            mask = np.zeros_like(diff)
            mask[y_min:, :x_max] = 255
            _, binary = cv2.threshold(diff, JOYSTICK_DIFF_THRESHOLD, 255,
                                      cv2.THRESH_BINARY)
            binary = cv2.bitwise_and(binary, mask)
            kernel = cv2.getStructuringElement(
                cv2.MORPH_ELLIPSE, (max(5, int(h * 0.008)) | 1,) * 2)
            binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel)
            contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL,
                                           cv2.CHAIN_APPROX_SIMPLE)
            hits = []
            for contour in contours:
                area = cv2.contourArea(contour)
                if area < r_min * r_min * 0.5:
                    continue
                (cx, cy), radius = cv2.minEnclosingCircle(contour)
                if not (r_min <= radius <= r_max):
                    continue
                if not (0.02 * w <= cx <= x_max and y_min <= cy <= 0.98 * h):
                    continue
                circularity = 4 * np.pi * area / max(1.0, cv2.arcLength(contour, True) ** 2)
                hits.append((circularity * area, cx, cy, radius))
            if hits:
                _, cx, cy, radius = max(hits, key=lambda item: item[0])
                return (float(cx), float(cy), float(radius))

    # 不做静态 Hough 猜测: 实机验证过, 草地/地形里的小圆会被当成摇杆,
    # 然后 WASD 被写到完全错误的位置。必须靠按下前后的差分确认。
    return None


def suggest_joystick_keymap(frame, existing=None, overwrite=False, baseline=None):
    """从摇杆中心/半径推出 W/A/S/D 四个方向触点(比例坐标)。"""
    joystick = detect_joystick(frame, baseline)
    if joystick is None:
        return {}, None
    cx, cy, radius = joystick
    h, w = np.asarray(frame).shape[:2]
    offset = radius * JOYSTICK_DRAG_RATIO
    points = {
        'w': (cx, cy - offset),
        's': (cx, cy + offset),
        'a': (cx - offset, cy),
        'd': (cx + offset, cy),
    }
    mapping = {}
    for key, (x, y) in points.items():
        if not overwrite and existing and key in existing:
            continue
        mapping[key] = (round(x / w, 4), round(y / h, 4))
    return mapping, joystick


def suggest_keymap(frame, existing=None, overwrite=False, baseline=None):
    """从一帧画面给出可直接落盘的键位建议。

    ``existing`` 里已有的键默认保留(用户手工点过的永远优先), ``overwrite=True``
    才允许覆盖。返回 ``DetectionResult``; 识别不到时 ``mapping`` 为空而不抛错。
    ``baseline`` 是按下摇杆之前的帧, 用于把半透明摇杆从差分里找出来。
    """
    result = DetectionResult()
    if frame is None:
        result.reasons.append('画面未就绪')
        return result
    frame = np.asarray(frame)
    if frame.ndim != 3:
        result.reasons.append('画面格式不支持')
        return result
    h, w = frame.shape[:2]

    # 1) 与角色无关的固定图标(跳跃/闪避/锁敌/F2/F4)
    icons = detect_ui_icons(frame)
    result.icons = {label: (round(data['center'][0] / w, 4),
                            round(data['center'][1] / h, 4), data['score'])
                    for label, data in icons.items()}
    icon_labels = {'space': '跳跃', 'dodge': '冲刺/闪避', 'y': '锁敌',
                   'f2': '索拉指南', 'battle_pass': '先约电台',
                   'battle_pass_phone': '先约电台(手游图标)'}
    icon_mapping = {}
    for label, data in icons.items():
        key = UI_ICON_SPECS.get(label, (None, None))[1]
        if key:
            icon_mapping[key] = (round(data['center'][0] / w, 4),
                                 round(data['center'][1] / h, 4))

    # 2) 战斗按钮: 优先圆盘几何, 完全没有锚点再退回老规则
    candidates = detect_button_candidates(frame)
    result.candidates = candidates
    kinds = assign_button_kinds(candidates, w, h, icons=icons)
    if not any(cand.kind == 'attack' for cand in kinds):
        kinds = _legacy_assign(candidates, w, h)

    labels = {'attack': '普攻', 'r': '共鸣解放', 'q': '声骸技能',
              'e': '共鸣技能', 'space': '跳跃'}
    mapping = {}
    for cand in kinds:
        key = cand.kind
        if not key or key in mapping:
            continue
        mapping[key] = (round(cand.x / w, 4), round(cand.y / h, 4))
    # 图标路径的中心就是图标中心, 比按偏移估的圆盘中心准。
    for key, point in icon_mapping.items():
        mapping[key] = point

    for key, point in mapping.items():
        if not overwrite and existing and key in existing:
            continue
        result.mapping[key] = point
        source = '图标' if key in icon_mapping else '圆盘'
        label = labels.get(key) or icon_labels.get(key) or key
        result.reasons.append(f'{label}({source}) -> {point[0]:.3f}, {point[1]:.3f}')
    for label, data in icons.items():
        if UI_ICON_SPECS.get(label, (None, None))[1] is None:
            result.reasons.append(
                f'认出{icon_labels.get(label, label)}({data["score"]}), 该键仍走手动校准')

    if not candidates:
        result.reasons.append('右下角没找到按钮圆盘/白色图标')
    missing = [labels[key] for key in ('attack', 'e', 'q', 'r', 'space')
               if key not in mapping]
    if missing:
        result.reasons.append('没认出来: ' + '、'.join(missing) + '（可手动点）')

    joy_mapping, joystick = suggest_joystick_keymap(
        frame, existing=existing, overwrite=overwrite, baseline=baseline)
    result.joystick = joystick
    if joystick is not None:
        if joy_mapping:
            result.mapping.update(joy_mapping)
            result.reasons.append(
                f'移动摇杆 -> W/A/S/D ({joystick[0] / w:.3f}, {joystick[1] / h:.3f})')
        else:
            result.reasons.append('移动摇杆已校准过, 没有新增')
    else:
        result.reasons.append('移动摇杆没找到(按住左下角时再试一次)')

    if not result.mapping:
        result.reasons.append('没有新增键位, 手工点过的坐标都保留')
    return result


def annotate(frame, result):
    """在副本上圈出识别到的按钮, 给校准窗口做可视化确认。"""
    if frame is None:
        return None
    image = np.asarray(frame).copy()
    colors = {'attack': (0, 0, 255), 'r': (0, 165, 255), 'q': (255, 255, 0),
              'e': (0, 255, 0), 'space': (255, 0, 255), 'y': (255, 255, 255),
              'f2': (0, 255, 255), 'battle_pass': (128, 0, 255),
              'dodge': (200, 200, 200)}
    h = image.shape[0]
    for label, point in (getattr(result, 'icons', None) or {}).items():
        x, y = int(point[0] * image.shape[1]), int(point[1] * h)
        radius = int(0.02 * h)
        cv2.circle(image, (x, y), radius, colors.get(label, (255, 255, 255)), 2)
        cv2.putText(image, label, (x - radius, y - radius - 4),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                    colors.get(label, (255, 255, 255)), 2, cv2.LINE_AA)
    for cand in getattr(result, 'candidates', []):
        if not cand.kind:
            continue
        color = colors.get(cand.kind, (255, 255, 255))
        radius = max(8, int(cand.radius * 1.6))
        cv2.circle(image, (int(cand.x), int(cand.y)), radius, color, 2)
        cv2.putText(image, cand.kind,
                    (int(cand.x - cand.radius), int(cand.y - radius - 4)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2, cv2.LINE_AA)
    joystick = getattr(result, 'joystick', None)
    if joystick is not None:
        cx, cy, radius = joystick
        cv2.circle(image, (int(cx), int(cy)), int(radius), (255, 200, 0), 2)
        cv2.drawMarker(image, (int(cx), int(cy)), (255, 200, 0),
                       cv2.MARKER_CROSS, max(10, int(radius)), 2)
        cv2.putText(image, 'WASD', (int(cx - radius), int(cy - radius - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 200, 0), 2, cv2.LINE_AA)
    return image
