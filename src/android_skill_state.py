"""手机投屏: 技能/大招按钮的"就绪 / 冷却 / 不知道"判别。

## 为什么需要这个

投屏画面里没有 PC 端那套「技能圈 + CD 数字」可读: 技能按钮是手游的大圆钮,
图标随角色和元素变(实测旧模板对新角色只有 0.44~0.55), 而且**进冷却时整个
按钮会被压暗**, 模板分数从 0.99 直接掉到 0.507 并横向偏 8 dev px。于是任何
「图标匹配分 > 阈值 = 可用」的写法都会把冷却态读成不可用/可用两种错答案之一:
  - 阈值按就绪态定 -> 冷却时判"没了", 该放的技能不放;
  - 阈值按冷却态定 -> 就绪时判"没有", 整局空转。
实测同状态噪声极小(局部变化率 <= 0.02), 所以**亮暗对比**比模板分数可靠得多:
冷却遮罩是一层半透明黑, 它会让整块 ROI 的均值下降、暗像素占比上升。

## 判据(自校准, 不依赖任何固定阈值拍脑袋)

1. 先看几帧建立「就绪基线」: 均值够亮、暗像素占比低的那一帧才算数。
2. 之后每帧和基线比:
   - 均值 <= 基线的 78% 且 暗像素占比 >= 0.35 -> ``COOLDOWN``
   - 均值 >= 基线的 95% 且 暗像素占比 <= 0.22 -> ``READY``(同时微调基线)
   - 其余 -> ``UNKNOWN``
3. 画面全黑/ROI 落在黑边里(均值 < 12)一律 ``UNKNOWN``, 绝不能当成冷却 ——
   投屏 NDK 截图偶发纯黑图, 那种帧什么都不能判。

调用方永远要有兜底: ``UNKNOWN`` 时按原来的做法走(该盲点就盲点), 只有拿到
``COOLDOWN`` 才值得省掉这一次点击。
"""

import numpy as np

READY = 'ready'
COOLDOWN = 'cooldown'
UNKNOWN = 'unknown'

# 按钮半径(占画面短边)。手游技能圈直径约 0.11~0.15 屏高, 取半径 0.075 短边,
# 圈住按钮主体又不吃到旁边的血条/闪避键。
BUTTON_RADIUS_RATIO = 0.075

DARK_LEVEL = 70      # 灰度低于它算"暗像素"
BRIGHT_LEVEL = 150   # 灰度高于它算"亮点"
BLANK_MEAN = 12      # 整块都这么黑就是黑边/截图失败, 不是冷却
READY_MARGIN = 0.78  # 均值掉到基线的这个比例以下 + 暗占比高 => 冷却
STRONG_DROP = 0.62   # 掉到基线的这个比例以下, 单凭"明显变暗"就判冷却
READY_DARK_MAX = 0.22
COOLDOWN_DARK_MIN = 0.35
BASELINE_TRUST = 0.95

# ---- 暗场曝光补偿 ---------------------------------------------------------
# 副本里光线整体变暗(暗场/夜晚/无光深渊)时, 按钮 ROI 的**绝对**亮度会跟着掉,
# 掉到就绪基线的 78% 以下就会被判成"冷却中", 于是整场不放 R/解放。实测就是这样
# 在 80 级梦魇副本里空转。冷却遮罩只盖按钮本身, 按钮**外面**那圈 HUD 底板/场景
# 会跟着环境一起变暗, 所以用"按钮外圈的亮度"当参考, 就能把"环境变暗"和
# "按钮被遮罩压暗"分开。
SCENE_RING_RATIO = 1.5   # 外圈采样到按钮半径的 1.5 倍
SCENE_MIN_PIXELS = 64    # 外圈像素太少(贴边)就不当参考
SCENE_MIN_MEAN = 20      # 外圈本身太黑, 说明挨着黑边, 不可信
DARK_SCENE_DROP = 0.80   # 外圈掉到自基线这个比例以下 => 画面整体变暗(暗场)
SCENE_TRACK = 0.25       # 暗场里跟住曝光的速率(基线按这个比例向当前值靠)


def button_rect(shape, point, radius_ratio=BUTTON_RADIUS_RATIO):
    """按键比例坐标 -> 画面里的按钮矩形; 越界或点不合法返回 None。"""
    if point is None or shape is None or len(shape) < 2:
        return None
    try:
        px, py = float(point[0]), float(point[1])
    except (TypeError, ValueError, IndexError):
        return None
    if not (0.0 <= px <= 1.0 and 0.0 <= py <= 1.0):
        return None
    height, width = int(shape[0]), int(shape[1])
    if width <= 0 or height <= 0:
        return None
    radius = max(8.0, float(radius_ratio) * min(height, width))
    cx, cy = px * width, py * height
    x0, x1 = int(max(0, round(cx - radius))), int(min(width, round(cx + radius)))
    y0, y1 = int(max(0, round(cy - radius))), int(min(height, round(cy + radius)))
    if x1 - x0 < 8 or y1 - y0 < 8:
        return None
    return x0, y0, x1, y1


def features(frame, rect):
    """ROI 的亮暗统计; 拿不到有效像素返回 None。"""
    if frame is None or rect is None:
        return None
    x0, y0, x1, y1 = rect
    patch = frame[y0:y1, x0:x1]
    if patch is None or patch.size == 0:
        return None
    if patch.ndim == 3:
        gray = patch[..., :3].astype(np.float32).mean(axis=2)
    else:
        gray = patch.astype(np.float32)
    return {
        'mean': round(float(gray.mean()), 2),
        'dark_ratio': round(float((gray < DARK_LEVEL).mean()), 3),
        'bright_ratio': round(float((gray > BRIGHT_LEVEL).mean()), 3),
    }


def scene_features(frame, rect, ring_ratio=SCENE_RING_RATIO):
    """按钮**外面**那一圈的亮度: 用来抵掉暗场/夜晚的整体曝光变化。

    只取按钮之外的一圈(不含按钮本身), 这块区域是同一张画面上的 HUD 底板与场景,
    环境变暗它跟着暗、冷却遮罩盖不到它, 正好当参考。
    """
    if frame is None or rect is None:
        return None
    x0, y0, x1, y1 = rect
    height, width = int(frame.shape[0]), int(frame.shape[1])
    half = max(4.0, (x1 - x0) / 2.0 * float(ring_ratio))
    cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
    ox0, ox1 = int(max(0, round(cx - half))), int(min(width, round(cx + half)))
    oy0, oy1 = int(max(0, round(cy - half))), int(min(height, round(cy + half)))
    if ox1 - ox0 < 8 or oy1 - oy0 < 8:
        return None
    patch = frame[oy0:oy1, ox0:ox1]
    if patch.ndim == 3:
        gray = patch[..., :3].astype(np.float32).mean(axis=2)
    else:
        gray = patch.astype(np.float32)
    mask = np.ones(gray.shape, dtype=bool)
    # 挖掉按钮本体
    ix0, iy0 = max(0, x0 - ox0), max(0, y0 - oy0)
    ix1, iy1 = min(gray.shape[1], x1 - ox0), min(gray.shape[0], y1 - oy0)
    if ix1 > ix0 and iy1 > iy0:
        mask[iy0:iy1, ix0:ix1] = False
    values = gray[mask]
    if values.size < SCENE_MIN_PIXELS:
        return None
    return {'mean': round(float(values.mean()), 2), 'std': round(float(values.std()), 2),
            'pixels': int(values.size)}


class SkillStateTracker(object):
    """一个按钮一个实例: 建立就绪基线, 之后每帧判就绪/冷却。"""

    def __init__(self, name='button', radius_ratio=BUTTON_RADIUS_RATIO):
        self.name = name
        self.radius_ratio = radius_ratio
        self.reset()

    def reset(self):
        self.ready_mean = None
        self.scene_mean = None
        self.last = None
        self.last_state = UNKNOWN
        self.ready_hits = 0
        self.cooldown_hits = 0
        self.dark_scene_hits = 0

    def observe(self, frame, point):
        """喂一帧 + 按钮比例坐标, 返回 ``(state, info)``。"""
        rect = button_rect(getattr(frame, 'shape', None), point, self.radius_ratio)
        if rect is None:
            return UNKNOWN, {'reason': '按钮坐标无效(未校准?)'}
        feat = features(frame, rect)
        if feat is None:
            return UNKNOWN, {'reason': 'ROI 读不到像素'}
        feat['rect'] = rect
        scene = scene_features(frame, rect)
        if scene is not None:
            feat['scene'] = scene['mean']
        self.last = feat
        if feat['mean'] < BLANK_MEAN:
            # 黑边/截图失败。这里绝不能判冷却, 否则整局都不放技能。
            return UNKNOWN, dict(feat, reason='画面全黑/ROI 在黑边上')
        if self.ready_mean is None:
            if feat['dark_ratio'] <= READY_DARK_MAX:
                self.ready_mean = feat['mean']
                self.scene_mean = feat.get('scene')
                self.ready_hits += 1
                return READY, dict(feat, baseline=self.ready_mean, reason='建立就绪基线')
            return UNKNOWN, dict(feat, reason='还没见到过亮的按钮, 先不判')
        # 暗场判定: 按钮外圈也跟着暗了 => 是环境变暗, 不是冷却遮罩。
        # 这一帧什么都不判, 并让基线跟住新的曝光, 后面几帧恢复正常判别。
        scene_now = feat.get('scene')
        if scene_now is not None and scene_now >= SCENE_MIN_MEAN:
            if self.scene_mean is None:
                self.scene_mean = scene_now
            scene_ratio = scene_now / max(SCENE_MIN_MEAN, self.scene_mean)
            if scene_ratio <= DARK_SCENE_DROP:
                self.dark_scene_hits += 1
                self.scene_mean = round((1 - SCENE_TRACK) * self.scene_mean
                                        + SCENE_TRACK * scene_now, 2)
                self.ready_mean = round(self.ready_mean
                                        * (1 - SCENE_TRACK * (1 - scene_ratio)), 2)
                return UNKNOWN, dict(feat, baseline=self.ready_mean,
                                     scene_ratio=round(scene_ratio, 3),
                                     reason='画面整体变暗(暗场), 这帧不判冷却')
            self.scene_mean = round((1 - SCENE_TRACK) * self.scene_mean
                                    + SCENE_TRACK * scene_now, 2)
        ratio = feat['mean'] / max(1.0, self.ready_mean)
        if ratio <= READY_MARGIN and feat['dark_ratio'] >= COOLDOWN_DARK_MIN:
            self.cooldown_hits += 1
            return COOLDOWN, dict(feat, baseline=self.ready_mean,
                                  ratio=round(ratio, 3), reason='整体压暗+暗像素多')
        if ratio <= STRONG_DROP:
            # 亮度掉得太狠, 就算整块还没掉到绝对意义上的"暗", 也基本就是被蒙了一层
            # 冷却遮罩(手游的遮罩会把图标高光一起吃掉)。
            self.cooldown_hits += 1
            return COOLDOWN, dict(feat, baseline=self.ready_mean,
                                  ratio=round(ratio, 3), reason='亮度明显低于就绪基线')
        if ratio >= BASELINE_TRUST and feat['dark_ratio'] <= READY_DARK_MAX:
            self.ready_hits += 1
            # 慢慢跟住曝光变化(MuMu 的截图亮度会漂), 但不让一次误判把基线拉低。
            self.ready_mean = round(0.9 * self.ready_mean + 0.1 * feat['mean'], 2)
            return READY, dict(feat, baseline=self.ready_mean, ratio=round(ratio, 3))
        return UNKNOWN, dict(feat, baseline=self.ready_mean, ratio=round(ratio, 3),
                             reason='介于两者之间')


def describe(state, info=None):
    """一行中文, 给日志用。"""
    info = info or {}
    label = {READY: '就绪', COOLDOWN: '冷却中', UNKNOWN: '看不出来'}.get(state, state)
    detail = ''
    if info.get('mean') is not None:
        detail = (f" (亮度 {info['mean']}, 暗占比 {info.get('dark_ratio')}"
                  f", 基线 {info.get('baseline')})")
    reason = info.get('reason')
    scene = ''
    if info.get('scene') is not None:
        scene = f", 外圈 {info['scene']}"
    return f'{label}{detail}{scene}' + (f' - {reason}' if reason else '')
