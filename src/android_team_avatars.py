# -*- coding: utf-8 -*-
"""手机投屏队伍栏识别: 用"血条"定位槽位, 用手机头像模板认角色。

为什么另起一套
--------------
旧路径把队伍栏整块裁下来缩小 0.58 倍, 再拿 PC 端的 ``char_*`` 模板(4K 下
75x84 的**脸部特写**)去匹配。两个问题:

1. 手游队伍栏画的是"整个上半身立绘", PC 模板是脸部特写, 构图不同, 分数只能
   在 0.73~0.76 之间挤在一起 —— 同一槽位第一名和第二名差不到 0.04, 认谁都
   靠运气(实机把 Lupa 认成 jiyan/rover/yuanwu/baizhi)。
2. 槽位坐标是标定死值。换手机/改投屏窗大小后整条队伍栏会平移, 搜索框擦不到
   头像, 直接"只认出 2 个头像"。

实测(2026-12-15, V2408A 投屏 2560x1494 -> 归一化 2400x1080):
  * 每个头像下方都有一条浅色血条, 长度约 0.040~0.042 倍帧宽, 高 3~4px。
    血条数量 = 队伍人数, 位置准, 不依赖任何标定常量。
  * 当前出战角色的头像会被放大到约 1.25 倍(同帧对比其它队友肉眼可辨),
    所以"哪个槽位最大"就是"当前角色下标", 不需要靠切人去猜。
  * 用**手机画面自己学出来的头像模板**(同分辨率、同渲染) + Canny 边缘匹配,
    正确角色 0.93~0.98, 其它角色 <= 0.67 —— 区分度足够, 且换背景不影响。

本模块只做纯图像计算, 不碰任务/抓屏对象, 方便单测。
"""

from __future__ import annotations

import json
import os
import re

import cv2
import numpy as np

# ---- 队伍栏与血条 ---------------------------------------------------------
# 队伍栏在画面右侧(比例相对**归一化帧**, 帧高恒定 1080)。
# DEFAULT_* 是未校准时的出厂区域; 运行时 STRIP_* 可能被用户校准值覆盖,
# 测试要用出厂区域画合成帧时取 DEFAULT_*。
DEFAULT_STRIP_X = (0.82, 0.995)
DEFAULT_STRIP_Y = (0.10, 0.80)
STRIP_X = DEFAULT_STRIP_X
STRIP_Y = DEFAULT_STRIP_Y

# 用户可在头像校准窗口里框选队伍栏区域并保存到这里；find_slot_bars 每次会读。
TEAM_BAR_REGION_FILE = os.path.join('configs', 'phone_mirror_team_bar_region.json')
_REGION_LOADED = False


def load_team_bar_region():
    """读取用户校准过的队伍栏扫描区域（归一化比例），失败就用默认值。"""
    global STRIP_X, STRIP_Y, _REGION_LOADED
    if _REGION_LOADED:
        return STRIP_X, STRIP_Y
    _REGION_LOADED = True
    try:
        with open(TEAM_BAR_REGION_FILE, encoding='utf-8') as f:
            data = json.load(f)
        x0, y0, x1, y1 = (float(data['x0']), float(data['y0']),
                          float(data['x1']), float(data['y1']))
        if 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1:
            STRIP_X, STRIP_Y = (x0, x1), (y0, y1)
    except Exception:
        pass
    return STRIP_X, STRIP_Y


def set_team_bar_region(x0, y0, x1, y1):
    """保存用户框选的扫描区域，并立即生效。"""
    global STRIP_X, STRIP_Y, _REGION_LOADED
    x0, y0, x1, y1 = float(x0), float(y0), float(x1), float(y1)
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        return False
    STRIP_X, STRIP_Y = (x0, x1), (y0, y1)
    _REGION_LOADED = True
    try:
        folder = os.path.dirname(TEAM_BAR_REGION_FILE)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(TEAM_BAR_REGION_FILE, 'w', encoding='utf-8') as f:
            json.dump({'x0': x0, 'y0': y0, 'x1': x1, 'y1': y1}, f)
    except Exception:
        return False
    return True
# 血条: 一条连着的高亮横段。按帧宽比例给上下限, 太短是噪点, 太长是天空/地面。
BAR_MIN_LEN_RATIO = 0.033
BAR_MAX_LEN_RATIO = 0.065
BAR_MIN_BRIGHTNESS = 165      # 血条本身偏白, 背景一般更暗
BAR_MAX_SAT = 90              # 血条是近白色; 金色草地/青色晶体饱和度高, 靠这挡掉
BAR_MIN_ROWS = 2              # 血条高 3~4px, 至少要有两行对齐才算横条
BAR_ALIGN_PX = 8              # 相邻行的 x 起点/长度容差(像素)
BAR_MAX_ROWS = 12             # 血条只有几个像素高
BAR_ROW_GAP = 3               # 相邻行差 <=3px 视为同一条血条
BAR_MIN_SPACING_RATIO = 0.08  # 两条血条的垂直间距下限(相对帧高)
BAR_MAX_SPACING_RATIO = 0.20
# 同一队伍里每个队员的血条等宽; 比本帧最长血条短太多的(系能量条/等级条)
# 一律丢掉, 否则它会顶掉真正的槽位(实测 77px 的能量条把 96px 的血条挤掉)。
BAR_MIN_WIDTH_RATIO_TO_MAX = 0.85
# 残血队员的血条会按剩余血量缩短(2026-12-28 实机 1184x540: 满血 48px, 半血 21px)。
# 上面的"满宽血条"过滤会把残血槽位当噪声丢掉, 战斗中队伍栏只剩 1 个槽位 ->
# 认不出当前出战角色 -> 投屏切辅助的门禁永远不放行。找到满血条后, 再按槽位
# 间距在它上下各探一次, 用窄带里的短白段把残血槽位补回来。
BAR_SLOT_PITCH_RATIO = 0.1278     # 相邻槽位间距(占帧高): 540p 实测 69px
BAR_SLOT_PITCH_TOL_RATIO = 0.02
BAR_PARTIAL_MIN_LEN_RATIO = 0.010  # 残血条最短: 1184 宽下约 12px
BAR_PARTIAL_X_TOL = 26             # 短血条中心相对满血条中心的水平容差(px)
BAR_PARTIAL_Y_TOL = 6              # 只在预测位置上下这么窄的带里找(px)

# ---- 头像裁切(相对血条) ---------------------------------------------------
# 实测: 头像中心在血条上方约 62px(1080 帧), 非出战约 100x115, 出战放大 1.25 倍。
TEMPLATE_HALF_W = 42          # 模板半宽
TEMPLATE_UP = 110             # 模板上边界 = 血条 y - TEMPLATE_UP
TEMPLATE_DOWN = 10            # 模板下边界 = 血条 y + TEMPLATE_DOWN
SEARCH_PAD_X = 18             # 搜索窗在模板基础上左右放宽
SEARCH_PAD_Y = 22             # 上下放宽(出战头像更高更靠上)

# ---- 匹配参数 -------------------------------------------------------------
# 边缘图再做一次高斯模糊: Canny 是高频图, 相差 2px 就完全对不上; 模糊后得到
# 近似"边缘密度图", 对 1% 的尺度误差/1~2px 的位移都能容忍。实测同一角色跨
# 背景 0.88~0.98, 不同角色 <=0.31。
EDGE_BLUR = 15
# 手机头像模板: Canny 边缘 + 归一化互相关。
# 尺度网格在 1.0 附近加密(出战头像放大 1.25 倍, 所以上限要到 1.35)。
AVATAR_SCALES = (0.78, 0.84, 0.90, 0.94, 0.97, 1.0, 1.03, 1.06, 1.10,
                 1.16, 1.22, 1.28, 1.34)
AVATAR_THRESHOLD = 0.72
AVATAR_MARGIN = 0.05
# PC 模板(脸部特写, 构图不同): 灰度匹配。实测(2026-12-15 实机)只要把缩放
# 按"模板自身的截取分辨率"换算, 手机队伍栏立绘里的脸能稳定认出来:
#   char_aemeath(4K 模板)  -> 0.935 @0.625, 第二名 0.82
#   char_chisa  (4K 模板)  -> 0.967 @0.625, 第二名 0.82
#   char_denia  (1080p模板)-> 0.922 @1.25 , 第二名 0.76
# 固定用 0.58 或固定网格时全部挤在 0.73~0.85, 第一名第二名差不到 0.04 ——
# 那就是"Lupa 被认成 jiyan/rover/yuanwu"的根因。
PC_THRESHOLD = 0.90
PC_MARGIN = 0.05
# 缩放的基准 = 当前帧宽 / 模板截取时的画面宽; 出战角色头像放大 1.25 倍,
# 所以要在基准上往上放宽, 往下略放宽以防非出战头像比标定略小。
PC_SCALE_FACTORS = (0.90, 0.95, 1.0, 1.05, 1.10, 1.15, 1.20, 1.25, 1.30, 1.35)
# 名字里带数字后缀的是同一角色的另一张截图(见 CharFactory 的 char_dict 元组键)。
_PC_TEMPLATE_RE = re.compile(r'^(char_[a-z0-9_]+?)_(\d{3,4})x(\d{3,4})_\d+_\d+\.png$')
# 这些不是角色头像
_PC_TEMPLATE_SKIP = ('char_1_', 'char_2_', 'char_3_', 'char_4_')

# 模板存放目录(相对 <working>/assets)。刻意不放 assets/templates: 那里是
# 框架扫描的平铺模板目录, 塞子目录进去会被模板索引当成未知类别。
TEMPLATE_SUBDIR = 'android_avatar'
# 同一角色在队伍栏里有两种渲染: 非出战(小)和出战(放大+提亮)。两者不是简单的
# 缩放关系(实测放大版多尺度 Canny 最高只有 0.68, 而小图自匹配 0.99), 所以按
# "一个角色多张变体模板"存, 识别时取所有变体的最高分。
VARIANT_SEP = '#'
LEARN_DEDUP_SIM = 0.90   # 新样本和已有变体像到这个程度就认为重复, 不再存
MAX_VARIANTS = 4         # 每个角色最多留几张变体, 防止无限增长
# 判"当前出战"的放大倍数门槛: 最大槽位比中位数大这么多才算
CURRENT_SCALE_RATIO = 1.08


def _gray(bgr):
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)


def edge_map(image):
    """Canny 边缘图再模糊一次(float32)。

    背景是柔和贴图, 角色立绘边缘锐利, 用边缘最抗背景变化; 但边缘图是高频的,
    缩放差 2% 或位移 2px 就会完全对不上, 所以模糊成"边缘密度图"再匹配。
    """
    gray = _gray(image) if image.ndim == 3 else image
    gray = cv2.GaussianBlur(gray, (3, 3), 0)
    edges = cv2.Canny(gray, 60, 140).astype(np.float32)
    return cv2.GaussianBlur(edges, (EDGE_BLUR, EDGE_BLUR), 0)


def find_slot_bars(frame):
    """找队伍栏里的血条, 返回 [(bar_y, bar_cx, bar_len), ...] 按 y 升序。

    血条是本模块唯一的位置锚点: 有血条 = 有这个队员, 血条数 = 队伍人数。

    血条是**近白、低饱和、只有几像素高**的横段。老写法每行只取"最长亮段",
    一旦右侧是金色草地/青色晶体/白色面板(实机 2026-12-15 就是这样), 最长亮段
    被背景抢走, 两条血条一条都找不到。现在改成: 收集所有长度合格的白段,
    要求相邻行里 x 起点与长度都对得上(≥2 行)才算一条横条, 背景杂乱亮块凑
    不出这种对齐。
    """
    h, w = frame.shape[:2]
    load_team_bar_region()
    x0, x1 = int(STRIP_X[0] * w), int(STRIP_X[1] * w)
    y0, y1 = int(STRIP_Y[0] * h), int(STRIP_Y[1] * h)
    strip = frame[y0:y1, x0:x1]
    hsv = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)
    white = ((hsv[..., 2] >= BAR_MIN_BRIGHTNESS)
             & (hsv[..., 1] <= BAR_MAX_SAT)).astype(np.int8)

    min_len = BAR_MIN_LEN_RATIO * w
    max_len = BAR_MAX_LEN_RATIO * w
    runs = []
    for r in range(white.shape[0]):
        padded = np.concatenate(([0], white[r], [0]))
        diff = np.diff(padded)
        for start, end in zip(np.where(diff == 1)[0], np.where(diff == -1)[0]):
            length = int(end - start)
            if min_len <= length <= max_len:
                runs.append((r + y0, int(start + x0), length))

    # 把"x 起点、长度都对得上且行相邻"的白段并成一条横条。
    groups = []
    for run in sorted(runs):
        for group in groups:
            if (run[0] - group['last_y'] <= BAR_ROW_GAP
                    and abs(run[1] - group['x']) <= BAR_ALIGN_PX
                    and abs(run[2] - group['len']) <= BAR_ALIGN_PX):
                group['rows'].append(run)
                group['last_y'] = run[0]
                group['x'] = run[1]
                group['len'] = max(group['len'], run[2])
                break
        else:
            groups.append({'rows': [run], 'last_y': run[0], 'x': run[1], 'len': run[2]})

    bars = []
    for group in groups:
        rows = group['rows']
        if len(rows) > BAR_MAX_ROWS or len(rows) < BAR_MIN_ROWS:
            continue
        ys = [r[0] for r in rows]
        xs = [r[1] for r in rows]
        lens = [r[2] for r in rows]
        widest = float(max(lens))
        bars.append((sum(ys) / len(ys), sum(xs) / len(xs) + widest / 2.0, widest))

    bars.sort(key=lambda b: b[0])
    if not bars:
        return []
    # 同队血条等宽: 明显更短的是能量条/等级条, 丢掉。
    widest_bar = max(b[2] for b in bars)
    bars = [b for b in bars if b[2] >= widest_bar * BAR_MIN_WIDTH_RATIO_TO_MAX]
    # 间距过滤: 真正的队伍槽位之间距离稳定, 杂散亮线不会恰好落在节奏上。
    min_gap = BAR_MIN_SPACING_RATIO * h
    max_gap = BAR_MAX_SPACING_RATIO * h
    kept = []
    for bar in bars:
        if kept and bar[0] - kept[-1][0] < min_gap:
            continue  # 同一头像上下的两条杂线, 只留先出现的
        if kept and bar[0] - kept[-1][0] > max_gap and len(kept) >= 2:
            break
        kept.append(bar)
    if len(kept) == 1:
        # 只剩一条满血条: 按槽位间距上下各探一次残血短血条(取更像血条的那条)。
        anchor = kept[0]
        pitch = BAR_SLOT_PITCH_RATIO * h
        best = None
        for sign in (-1, 1):
            cand = _partial_bar_near(frame, anchor[0] + sign * pitch, anchor[1], y0, y1)
            if cand is None:
                continue
            if abs(cand[0] - anchor[0]) < min_gap or abs(cand[0] - anchor[0]) > max_gap:
                continue
            if best is None or (cand[3], cand[2]) > (best[3], best[2]):
                best = cand
        if best is not None:
            kept = sorted(kept + [(best[0], best[1], best[2])], key=lambda b: b[0])
    return kept


def _partial_bar_near(frame, target_y, target_cx, strip_y0, strip_y1):
    """在 target_y 附近找一条残血短血条。

    返回 (bar_y, bar_cx, bar_len, rows) 或 None。只在 target_cx 附近一个很窄的
    窗里找, 且至少 BAR_MIN_ROWS 行对齐 —— 战斗画面背景很花, 单行白点不算数。
    """
    h, w = frame.shape[:2]
    y0 = max(strip_y0, int(round(target_y)) - BAR_PARTIAL_Y_TOL)
    y1 = min(strip_y1, int(round(target_y)) + BAR_PARTIAL_Y_TOL + 1)
    x0 = max(0, int(round(target_cx - BAR_PARTIAL_X_TOL - BAR_MAX_LEN_RATIO * w / 2)))
    x1 = min(w, int(round(target_cx + BAR_PARTIAL_X_TOL + BAR_MAX_LEN_RATIO * w / 2)))
    if y1 <= y0 or x1 <= x0:
        return None
    hsv = cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
    white = ((hsv[..., 2] >= BAR_MIN_BRIGHTNESS)
             & (hsv[..., 1] <= BAR_MAX_SAT)).astype(np.int8)
    min_len = BAR_PARTIAL_MIN_LEN_RATIO * w
    max_len = BAR_MAX_LEN_RATIO * w
    runs = []
    for r in range(white.shape[0]):
        padded = np.concatenate(([0], white[r], [0]))
        diff = np.diff(padded)
        for start, end in zip(np.where(diff == 1)[0], np.where(diff == -1)[0]):
            length = int(end - start)
            if min_len <= length <= max_len:
                cx = start + x0 + length / 2.0
                if abs(cx - target_cx) <= BAR_PARTIAL_X_TOL + BAR_ALIGN_PX:
                    runs.append((r + y0, int(start + x0), length))
    if not runs:
        return None
    groups = []
    for run in sorted(runs):
        for group in groups:
            if (run[0] - group['last_y'] <= BAR_ROW_GAP
                    and abs(run[1] - group['x']) <= BAR_ALIGN_PX
                    and abs(run[2] - group['len']) <= BAR_ALIGN_PX):
                group['rows'].append(run)
                group['last_y'] = run[0]
                group['x'] = run[1]
                group['len'] = max(group['len'], run[2])
                break
        else:
            groups.append({'rows': [run], 'last_y': run[0], 'x': run[1], 'len': run[2]})
    best = None
    for group in groups:
        rows = group['rows']
        if len(rows) < BAR_MIN_ROWS or len(rows) > BAR_MAX_ROWS:
            continue
        ys = [r[0] for r in rows]
        xs = [r[1] for r in rows]
        lens = [r[2] for r in rows]
        widest = float(max(lens))
        cand = (sum(ys) / len(ys), sum(xs) / len(xs) + widest / 2.0, widest, len(rows))
        if best is None or (cand[3], cand[2]) > (best[3], best[2]):
            best = cand
    return best


def template_rect(bar, frame_shape):
    """由血条推出头像模板裁切框 (x, y, w, h), 已裁到画面内。"""
    h, w = frame_shape[:2]
    bar_y, bar_cx, _ = bar
    x = int(round(bar_cx - TEMPLATE_HALF_W))
    y = int(round(bar_y - TEMPLATE_UP))
    tw = int(TEMPLATE_HALF_W * 2)
    th = int(TEMPLATE_UP + TEMPLATE_DOWN)
    x = max(0, min(x, w - tw))
    y = max(0, min(y, h - th))
    return x, y, tw, th


def search_rect(bar, frame_shape):
    """模板裁切框向外放宽, 允许头像位置/大小有偏差。"""
    x, y, tw, th = template_rect(bar, frame_shape)
    h, w = frame_shape[:2]
    sx = max(0, x - SEARCH_PAD_X)
    sy = max(0, y - SEARCH_PAD_Y)
    return sx, sy, min(w - sx, tw + SEARCH_PAD_X * 2), min(h - sy, th + SEARCH_PAD_Y * 2)


def crop(frame, rect):
    x, y, w, h = rect
    return frame[y:y + h, x:x + w]


def _match_template(scene, template, scales, use_edges):
    """在一个搜索窗里做多尺度匹配, 返回 (最高分, 对应缩放)。

    模板本身几乎没有纹理(纯色/全黑/糊成一片)时直接判失败: TM_CCOEFF_NORMED
    对常数模板分母是 0, 会返回 1.0 —— 实测把一张几乎全黑的卡面模板拿进来,
    它对**每个**槽位都是 1.000, 直接把正确角色挤掉。宁可返回 -1 也不认。
    """
    if scene is None or template is None:
        return -1.0, 1.0
    if use_edges:
        scene_img = edge_map(scene)
        probe = edge_map(template)
    else:
        scene_img = _gray(scene).astype(np.float32)
        probe = _gray(template).astype(np.float32)
    if float(np.asarray(probe).std()) < 1.0:
        return -1.0, 1.0
    best_score, best_scale = -1.0, 1.0
    for scale in scales:
        interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC
        tpl = cv2.resize(template, None, fx=scale, fy=scale, interpolation=interp)
        if tpl.shape[0] >= scene_img.shape[0] or tpl.shape[1] >= scene_img.shape[1]:
            continue
        if use_edges:
            tpl_img = edge_map(tpl)
        else:
            tpl_img = _gray(tpl).astype(np.float32)
        if float(tpl_img.std()) < 1.0:
            continue
        result = cv2.matchTemplate(scene_img, tpl_img, cv2.TM_CCOEFF_NORMED)
        score = float(np.nan_to_num(result).max())
        if score > best_score:
            best_score, best_scale = score, scale
    return best_score, best_scale


def _variant_key(filename):
    """``char_lupa.png`` / ``lupa.png`` / ``char_lupa#2.png`` 都是 'char_lupa'。

    以前只按文件名去后缀, 于是 ``aemeath.png`` 和 ``char_aemeath.png`` 被当成
    两个角色, 模板库里同一角色裂成两套(学习时越攒越多, 匹配时互相抢分)。
    现在统一用 ``char_<归一key>`` 当存储 key。
    """
    stem = os.path.splitext(filename)[0].split(VARIANT_SEP)[0]
    return 'char_' + norm_char_name(stem)


class AvatarTemplateStore:
    """手机头像模板库: 一个角色可以有多张变体(非出战 / 出战 / 不同皮肤)。

    文件名: ``char_lupa.png``、``char_lupa#2.png`` ...; 学习时如果新样本和
    已有变体的相似度 >= LEARN_DEDUP_SIM 就当作重复丢掉, 不写盘。
    """

    def __init__(self, folder):
        self.folder = folder
        self._cache = None

    def load(self, force=False):
        """返回 {canonical: [image, ...]}。"""
        if self._cache is not None and not force:
            return self._cache
        self._cache = {}
        if not self.folder or not os.path.isdir(self.folder):
            return self._cache
        for name in sorted(os.listdir(self.folder)):
            if not name.lower().endswith('.png'):
                continue
            path = os.path.join(self.folder, name)
            image = cv2.imread(path, cv2.IMREAD_COLOR)
            if image is None or image.size == 0:
                continue
            self._cache.setdefault(_variant_key(name), []).append(image)
        return self._cache

    def names(self):
        return tuple(self.load().keys())

    def __len__(self):
        return len(self.load())

    def variants(self, canonical):
        key = 'char_' + norm_char_name(canonical)
        return self.load().get(key, [])

    def all_variants(self):
        """[(canonical, [image, ...]), ...] 稳定顺序。"""
        return sorted(self.load().items())

    def save(self, canonical, image, force=False):
        """追加一张变体; 重复或写失败返回 None。"""
        if not self.folder or image is None or image.size == 0:
            return None
        canonical = str(canonical)
        # 落盘名也统一成 char_<key>: 同一个角色不管调用方写 'aemeath' 还是
        # 'char_aemeath' 都进同一组, 不会裂成两套模板。
        stem = 'char_' + norm_char_name(canonical)
        if not norm_char_name(canonical):
            return None
        current = self.load()
        have = current.get(stem, [])
        os.makedirs(self.folder, exist_ok=True)
        variant_names = [
            name for name in os.listdir(self.folder)
            if name.lower().endswith('.png') and _variant_key(name) == stem]
        # 字典序会把 'char_lupa#2.png' 排在 'char_lupa.png' 前面（# < .），
        # 必须按「无后缀的是第一张，然后 #2/#3/#4」排序，才会覆盖真正最旧的一张。
        variant_names.sort(key=lambda name: (
            0 if name == f'{stem}.png' else 1,
            int(name.split(VARIANT_SEP)[1].split('.')[0]) if VARIANT_SEP in name else 0))
        if len(have) >= MAX_VARIANTS:
            if not force:
                return None
            # 用户手动校准必须能反复保存；满额时覆盖最旧那张，
            # 不让“每角色最多 4 张”的保护把新校准静默丢掉。
            if not variant_names:
                return None
            path = os.path.join(self.folder, variant_names[0])
        else:
            filename = f'{stem}.png' if not have else f'{stem}{VARIANT_SEP}{len(have) + 1}.png'
            path = os.path.join(self.folder, filename)
        if not force:
            for existing in have:
                if name_distance(image, existing) >= LEARN_DEDUP_SIM:
                    return None
        if not cv2.imwrite(path, image):
            return None
        self._cache = None
        return path


def learn_slot(frame, bar, canonical, store, force=False):
    """用一帧画面 + 一个已知角色名, 学一张头像变体。

    自动学习 force=False 仍会去重；用户手动校准 force=True，可反复覆盖/
    追加同一个角色的头像，不会被“太像已有模板”挡住。
    """
    if frame is None or canonical is None or store is None:
        return None
    patch = crop(frame, template_rect(bar, frame.shape))
    if patch is None or patch.size == 0:
        return None
    return store.save(canonical, patch, force=force)


def canonical_from_template_name(template_name):
    """没有 CharFactory 时的别名兜底: ``char_chisa2`` / ``char_moning_new``
    其实和 ``char_chisa`` / ``char_moning`` 是同一角色的不同截图。"""
    name = re.sub(r'(_new|2|_2)$', '', template_name)
    return name or template_name


class PcFaceBank:
    """电脑端 ``char_*`` 脸部模板库(项目自带素材, 不需要现场学习)。

    关键点: 每个模板都是在某个固定分辨率下截的(4K / 1440p / 1080p), 匹配时的
    缩放必须按 ``当前帧宽 / 模板截取宽度`` 换算, 不能所有模板用同一个缩放 ——
    1080p 截的 ``char_denia`` 在 2400 宽的帧里要对到 1.25 倍, 4K 截的
    ``char_aemeath`` 只需要 0.625 倍。混用同一个缩放就是"分数全挤在一起"的原因。
    """

    def __init__(self, folder, canonical_map=None):
        self.folder = folder
        self.canonical_map = canonical_map or {}
        self._templates = None  # [(canonical, gray_image, capture_width)]

    def load(self, force=False):
        if self._templates is not None and not force:
            return self._templates
        templates = []
        if self.folder and os.path.isdir(self.folder):
            for name in sorted(os.listdir(self.folder)):
                if name.startswith(_PC_TEMPLATE_SKIP) or not name.startswith('char_'):
                    continue
                matched = _PC_TEMPLATE_RE.match(name)
                if not matched:
                    continue
                image = cv2.imread(os.path.join(self.folder, name), cv2.IMREAD_GRAYSCALE)
                if image is None or image.size == 0:
                    continue
                template_name, capture_w = matched.group(1), int(matched.group(2))
                canonical = self.canonical_map.get(template_name)
                if canonical is None:
                    canonical = canonical_from_template_name(template_name)
                templates.append((canonical, image, capture_w))
        self._templates = templates
        return templates

    def __len__(self):
        return len(self.load())

    def scores(self, search_gray, frame_width):
        """返回 [(score, canonical, scale), ...], 每个角色取自己最好的模板/缩放。"""
        if search_gray.ndim == 3:
            search_gray = _gray(search_gray)
        scene = search_gray.astype(np.float32)
        best = {}
        for canonical, template, capture_w in self.load():
            base = frame_width / float(capture_w)
            top_score, top_scale = -1.0, 1.0
            for factor in PC_SCALE_FACTORS:
                scale = round(base * factor, 3)
                interpolation = cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC
                resized = cv2.resize(template, None, fx=scale, fy=scale,
                                     interpolation=interpolation)
                if (resized.shape[1] >= scene.shape[1]
                        or resized.shape[0] >= scene.shape[0]):
                    continue
                result = cv2.matchTemplate(scene, resized.astype(np.float32),
                                           cv2.TM_CCOEFF_NORMED)
                score = float(np.nan_to_num(result).max())
                if score > top_score:
                    top_score, top_scale = score, scale
            if top_score > best.get(canonical, (-1.0,))[0]:
                best[canonical] = (top_score, top_scale)
        return sorted(((score, name, scale) for name, (score, scale) in best.items()),
                      reverse=True)


def identify_slot(search, store=None, pc_bank=None, threshold=None, margin=None,
                  frame_width=None, official=None):
    """认一个槽位: 手机学出来的模板和电脑端脸部模板一起排名, 取最高分。

    ``frame_width`` 必须是**整帧**宽度(不是 search 裁剪块宽度), 电脑端模板的
    缩放要靠它换算; 不传则退化为用 search 宽度(只适合整帧就是 search 的场景)。
    要求过阈值 + 第一名明显胜出, 否则返回 None(宁可留空也不猜)。

    ``official`` 是官方头像库(ORB 定身份)。它和同一份美术资源对齐, 实测同角色
    35~77 内点、不同角色 <=4, 比"像素相关"稳一个量级, 所以**先问它**, 认不出
    才退回模板排名 —— 模板排名只在没有官方头像的老角色上还有用。
    """
    if official is not None and len(official):
        found = official.identify(search)
        if found:
            return found
    candidates = []
    if store is not None and len(store):
        for canonical, variants in store.all_variants():
            best_score, best_scale = -1.0, 1.0
            for template in variants:
                score, scale = _match_template(search, template, AVATAR_SCALES, True)
                if score > best_score:
                    best_score, best_scale = score, scale
            candidates.append((best_score, canonical, best_scale, 'avatar'))
    if pc_bank is not None and len(pc_bank):
        gray = _gray(search) if search.ndim == 3 else search
        width = frame_width or search.shape[1]
        for score, canonical, scale in pc_bank.scores(gray, width):
            candidates.append((score, canonical, scale, 'pc'))
    if not candidates:
        return None
    candidates.sort(reverse=True)
    top = candidates[0]
    second = candidates[1][0] if len(candidates) > 1 else -1.0
    need_threshold = PC_THRESHOLD if threshold is None else threshold
    need_margin = PC_MARGIN if margin is None else margin
    if top[0] < need_threshold:
        return None
    if second > -1.0 and top[0] - second < need_margin:
        return None
    return {'name': top[1], 'score': round(top[0], 4), 'scale': top[2],
            'source': top[3]}


def norm_char_name(name):
    """把各种写法的角色名归一成同一个 key。

    ``char_aemeath_512x512_1_1.png`` / ``char_aemeath`` / ``Aemeath`` 都归一成
    ``aemeath``; 中文名(``漂泊者`` 之类)原样保留, 只做去空格/小写。
    """
    if not name:
        return ''
    text = str(name).strip().lower()
    # 模板名可能是 'Labels.char_aemeath'(记录里的写法) 或 'char_aemeath_512x512_1_1.png'
    text = re.sub(r'\.(png|jpg|jpeg|bmp)$', '', text)
    text = text.rsplit('.', 1)[-1]
    text = text.replace('char_', '')
    text = re.sub(r'\d+x\d+.*$', '', text)
    return re.sub(r'[^0-9a-z\u4e00-\u9fff]', '', text)


def identify_slot_in(search, allowed, store=None, pc_bank=None, threshold=0.52,
                     margin=0.02, frame_width=None, official=None):
    """只在配置编队 ``allowed`` 里认这一个槽位, 绝不返回编队外的角色名。

    为什么要单独一套: 原来的 ``identify_slot`` 把全局几百张模板一起排名, 手游
    头像小、边框花, 经常把爱弥斯认成漂泊者、达妮娅认成 yuanwu; 名字一错,
    "画面里没出现的那个人才是当前角色"这条逻辑就整条废掉。
    这里改成**只要编队内的候选**, 谁分高就是谁, 并且要求第一名明显胜过编队内
    的其他人; 认不出来就返回 None, 让调用方继续用脚本维护的下标。

    Args:
        search: 槽位裁剪图
        allowed: 配置编队(canonical 名或任意写法), 会被 norm_char_name 归一
        threshold: 绝对阈值, 比全局识别放宽(候选范围已经缩小到 3 个人)
        margin: 编队内第一名与第二名的最小差距
    """
    allowed_keys = {norm_char_name(n) for n in (allowed or []) if norm_char_name(n)}
    if not allowed_keys:
        return None
    if official is not None and len(official):
        found = official.identify(search, allowed=allowed_keys)
        if found and found.get('key') in allowed_keys:
            return found
    best = {}
    if store is not None and len(store):
        for canonical, variants in store.all_variants():
            key = norm_char_name(canonical)
            if key not in allowed_keys:
                continue
            for template in variants:
                score, scale = _match_template(search, template, AVATAR_SCALES, True)
                if score > best.get(key, (-1.0, 1.0, None, None))[0]:
                    best[key] = (score, scale, 'avatar', canonical)
    if pc_bank is not None and len(pc_bank):
        gray = _gray(search) if search.ndim == 3 else search
        width = frame_width or search.shape[1]
        for score, canonical, scale in pc_bank.scores(gray, width):
            key = norm_char_name(canonical)
            if key not in allowed_keys:
                continue
            if score > best.get(key, (-1.0, 1.0, None, None))[0]:
                best[key] = (score, scale, 'pc', canonical)
    if not best:
        return None
    ranked = sorted(best.items(), key=lambda kv: kv[1][0], reverse=True)
    top_key, (top_score, top_scale, top_src, top_canonical) = ranked[0]
    second = ranked[1][1][0] if len(ranked) > 1 else -1.0
    if top_score < threshold:
        return None
    if second > -1.0 and top_score - second < margin:
        return None
    # 返回**存盘用的 canonical 名**(char_aemeath), 不是归一 key: 调用方会拿它
    # 去 learn_slot / 建角色, 用 'aemeath' 这种归一 key 会在模板库里裂成
    # char_aemeath 和 aemeath 两套, 越学越乱。
    return {'name': top_canonical or top_key, 'key': top_key,
            'score': round(top_score, 4), 'scale': top_scale, 'source': top_src}


def read_team(frame, store=None, pc_bank=None, allowed=None, official=None):
    """读出整支队伍: 血条定槽位 -> 槽位里认角色。

    注意: 手游队伍栏一次只画两个头像, 所以返回的槽位数是"这一帧能看见几个"
    (3 人队常态就是 2 个), 不是队伍人数。
    返回 [{'index','bar','name','score','scale','source'}, ...], 按槽位顺序;
    画面里没有队伍栏(不在大世界/没进队)时返回 []。
    """
    bars = find_slot_bars(frame) if frame is not None else []
    frame_width = frame.shape[1] if frame is not None else None
    slots = []
    for index, bar in enumerate(bars):
        search = crop(frame, search_rect(bar, frame.shape))
        if allowed:
            found = identify_slot_in(search, allowed, store, pc_bank,
                                      frame_width=frame_width, official=official)
        else:
            found = identify_slot(search, store, pc_bank, frame_width=frame_width,
                                  official=official)
        slots.append({'index': index, 'bar': bar,
                      'name': found['name'] if found else None,
                      'score': found['score'] if found else 0.0,
                      'scale': found.get('scale', 1.0) if found else 1.0,
                      'inliers': found.get('inliers', 0) if found else 0,
                      'source': found['source'] if found else None})
    return slots


def _same_size_similarity(first, second):
    """两张同尺寸图(边缘密度图)的相关系数, -1~1。"""
    a = edge_map(first).ravel()
    b = edge_map(second).ravel()
    a = a - a.mean()
    b = b - b.mean()
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom <= 1e-6:
        return 0.0
    return float(np.dot(a, b) / denom)


def name_distance(first, second):
    """两个头像裁切的相似度(0~1), 用于判断"是不是同一个渲染"。

    同尺寸时直接算相关系数(matchTemplate 在模板与搜索窗同尺寸时是退化的,
    会一律返回 -1); 尺寸不同时先把模板缩到搜索窗大小再算。
    """
    if first is None or second is None:
        return -1.0
    if first.shape != second.shape:
        second = cv2.resize(second, (first.shape[1], first.shape[0]))
    return _same_size_similarity(first, second)


def current_slot_index(scales):
    """哪个槽位是当前出战角色: 手游会把出战头像放大(实测约 1.25 倍)。

    只在使用**同一张模板**认所有槽位时才有区分力; 用多姿态变体库时每个槽位
    都按 ~1.0 命中, 这里会返回 None, 交给调用方沿用脚本维护的下标 —— 不猜。
    """
    values = [s if isinstance(s, (int, float)) and s > 0 else 0.0 for s in scales]
    if len(values) < 2 or not any(values):
        return None
    ordered = sorted(v for v in values if v > 0)
    if len(ordered) < 2:
        return None
    mid = len(ordered) // 2
    if len(ordered) % 2:
        median = ordered[mid]
    else:
        median = (ordered[mid - 1] + ordered[mid]) / 2.0
    if median <= 0:
        return None
    peak = max(range(len(values)), key=lambda i: values[i])
    if values[peak] >= median * CURRENT_SCALE_RATIO:
        return peak
    return None
