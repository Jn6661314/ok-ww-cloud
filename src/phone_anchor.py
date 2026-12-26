"""投屏（手机/安卓）下的锚点求解 + 操作后二次识别。

为什么需要这一层
----------------
投屏画面是「手机画面区 → 裁剪 → 等比归一化」得到的，同一个控件在满幅和带黑边时
比例可以差 32 CSS px（实测小地图 0.10 → 0.134），所以**不能靠固定比例坐标点**。
A 线（189 独立浏览器 + 安卓 UA）的业务路径验收给出了可用的做法：

1. 每次操作前**先识别**目标（文字或与角色无关的图标），拿到帧内像素中心；
2. 点击后**再识别一次**确认状态变了，才算成功——动态世界里前后帧 diff 不可靠
   （画面静止 2 秒 changed_ratio 就有 80.3%，真正点中只有 5.2%）；
3. 识别不到就报错，**绝不回落到上一次的比例坐标**（回落等于把"没认出来"变成
   "点错位置"，代价比失败大得多）。

失败要按四类归因（与验收表同口径），否则没法判断是识别问题还是 spec 问题：
  识别没中 / 命中但点偏 / 点了没反应 / 页面状态变了

本模块不依赖 ok-ww 的 Task/Qt，只依赖一个 ``Recognizer`` 接口；真实实现见
:class:`OkwwRecognizer`，单测里用假识别器。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from pathlib import Path

# 锚点类型
KIND_TEXT = 'text'
KIND_ICON = 'icon'

# 锚点作用域：与角色无关的可以一直用；跟角色/槽位绑定的必须在切人后重取
SCOPE_UNIVERSAL = 'universal'
SCOPE_CHARACTER = 'character_bound'
SCOPE_SLOT = 'slot'

# ---- 失败归因（顺序即排查顺序）----
MISS = '识别没中'
OFF_TARGET = '命中但点偏'
NO_EFFECT = '点了没反应'
STATE_CHANGED = '页面状态变了'

# 文字锚点的"可信分"。A 线实测正常文字锚点 0.95~1.00；0.60~0.65 的低分候选
# 会撞到地图缩略图之类的东西，所以低于这个分不放行点击。
TEXT_ON_TARGET_MIN = 0.90
# 图标锚点最低相似度。A 线负对照：阈值降到 0.75 以下时 8 个模板里有 5 个误报。
ICON_MIN_SCORE = 0.75
# 区域面积上限：占全帧太多说明没给 region，求解会退化成全帧搜索（>1.4s/次）。
MAX_REGION_AREA = 0.85


class AnchorError(Exception):
    """锚点相关错误基类。"""


class AnchorNotFound(AnchorError):
    """锚点没认出来。``kind`` 是失败归因，``reasons`` 给日志/截图用。"""

    def __init__(self, key, kind=MISS, reasons=()):
        self.key = key
        self.kind = kind
        self.reasons = list(reasons)
        super().__init__(f'{key}: {kind}' + (f'（{"; ".join(self.reasons)}）' if self.reasons else ''))


@dataclass(frozen=True)
class Point:
    """帧内像素坐标 + 识别得分。"""

    x: float
    y: float
    score: float = 1.0

    def as_tuple(self):
        return self.x, self.y


@dataclass(frozen=True)
class Anchor:
    """一个可求解的界面锚点。

    Args:
        key: 业务名，如 ``minimap`` / ``task_entry`` / ``attack``。
        kind: ``text`` 或 ``icon``。
        value: 文字锚点的文本（或用 ``|`` 分隔的候选），图标锚点的模板 label。
        region: 帧内比例区域 ``(x1, y1, x2, y2)``。**必填**，且不允许接近全帧。
        expect_see: 操作后应该出现的文本（任一命中即可）。
        expect_gone: 操作后应该消失的文本（任一消失即可）。
        scope: 作用域，``character_bound`` 会在切角色后整体作废。
        min_score: 图标最低相似度；文字锚点用 :data:`TEXT_ON_TARGET_MIN`。
        note: 给人看的一句话（为什么是这个区域/这个模板）。
    """

    key: str
    kind: str
    value: str
    region: tuple
    expect_see: tuple = ()
    expect_gone: tuple = ()
    scope: str = SCOPE_UNIVERSAL
    min_score: float = ICON_MIN_SCORE
    note: str = ''

    def __post_init__(self):
        _check_region(self.region, self.key)
        if self.kind not in (KIND_TEXT, KIND_ICON):
            raise AnchorError(f'{self.key}: 未知锚点类型 {self.kind!r}')
        if self.scope not in (SCOPE_UNIVERSAL, SCOPE_CHARACTER, SCOPE_SLOT):
            raise AnchorError(f'{self.key}: 未知作用域 {self.scope!r}')

    @property
    def texts(self):
        """文字锚点的候选文本列表（``a|b`` 写法）。"""
        return [part for part in str(self.value).split('|') if part]

    @property
    def click_threshold(self):
        if self.kind == KIND_TEXT:
            return max(self.min_score, TEXT_ON_TARGET_MIN)
        return self.min_score

    def to_dict(self):
        return {
            'key': self.key, 'kind': self.kind, 'value': self.value,
            'region': list(self.region), 'expect_see': list(self.expect_see),
            'expect_gone': list(self.expect_gone), 'scope': self.scope,
            'min_score': self.min_score, 'note': self.note,
        }

    @classmethod
    def from_dict(cls, data):
        return cls(
            key=str(data['key']), kind=str(data.get('kind') or KIND_TEXT),
            value=str(data.get('value') or ''),
            region=tuple(float(v) for v in data['region']),
            expect_see=tuple(data.get('expect_see') or ()),
            expect_gone=tuple(data.get('expect_gone') or ()),
            scope=str(data.get('scope') or SCOPE_UNIVERSAL),
            min_score=float(data.get('min_score') or ICON_MIN_SCORE),
            note=str(data.get('note') or ''),
        )


def _check_region(region, key='?'):
    if not region or len(region) != 4:
        raise AnchorError(f'{key}: region 必须是 4 个比例值')
    x1, y1, x2, y2 = (float(v) for v in region)
    if not (0.0 <= x1 < x2 <= 1.0 and 0.0 <= y1 < y2 <= 1.0):
        raise AnchorError(f'{key}: region 越界或为空 {region!r}')
    if (x2 - x1) * (y2 - y1) > MAX_REGION_AREA:
        raise AnchorError(
            f'{key}: region 覆盖 {x1:.2f},{y1:.2f}~{x2:.2f},{y2:.2f} 太大，'
            f'锚点必须给收窄的 region（全帧搜索一次要 1.4s 以上）')


@dataclass
class Resolution:
    """一次求解的结果。"""

    key: str
    point: Point
    anchor: Anchor
    evidence: list = field(default_factory=list)

    @property
    def confident(self):
        return self.point.score >= self.anchor.click_threshold


@dataclass
class Verification:
    """操作后的二次识别结果。"""

    ok: bool
    kind: str = ''
    detail: str = ''


@dataclass
class ActionResult:
    """求解 + 点击 + 复核的完整结果，日志/截图直接用它。"""

    key: str
    point: Point | None = None
    verified: bool = False
    failure: str = ''
    detail: str = ''
    evidence: list = field(default_factory=list)

    @property
    def ok(self):
        return self.point is not None and self.verified and not self.failure


class Recognizer:
    """锚点求解需要的最小识别接口（真实实现见 OkwwRecognizer，单测用假的）。

    所有方法都只收**帧内比例 region**，返回帧内像素坐标——换算成设备坐标是
    投屏适配层（``PhoneMirrorCaptureMethod.get_abs_cords``）的事，这一层不碰。
    """

    def find_text(self, frame, text, region):  # -> Point | None
        raise NotImplementedError

    def find_icon(self, frame, label, region, min_score):  # -> Point | None
        raise NotImplementedError

    def text_present(self, frame, text, region):  # -> bool
        raise NotImplementedError

    def region_change(self, before, after, region):  # -> float
        raise NotImplementedError


class AnchorTable:
    """锚点表：查询、求解、作废与落盘。

    ``generation`` 在 ``invalidate`` 后自增；``character_bound`` 锚点被作废后
    必须先 ``refresh`` 重新标定才能用——切角色后旧图标模板会掉到 0.44~0.55，
    继续用只会点错。
    """

    def __init__(self, anchors=None, path=None):
        self._anchors = {}
        self.path = Path(path) if path else None
        self.generation = 0
        self._stale = set()
        for anchor in anchors or ():
            self._anchors[anchor.key] = anchor

    # ------------------------------------------------------------------
    # 增删查
    # ------------------------------------------------------------------

    def add(self, anchor):
        self._anchors[anchor.key] = anchor
        self._stale.discard(anchor.key)
        return anchor

    def get(self, key):
        anchor = self._anchors.get(key)
        if anchor is None:
            raise AnchorNotFound(key, MISS, [f'锚点表里没有 {key}'])
        if key in self._stale:
            raise AnchorNotFound(key, STATE_CHANGED,
                                 [f'{key} 属于 {anchor.scope}，切角色/换槽后必须重标定'])
        return anchor

    def keys(self, scope=None):
        return [key for key, anchor in self._anchors.items()
                if scope is None or anchor.scope == scope]

    def stale_keys(self):
        return sorted(self._stale)

    def invalidate(self, scope=SCOPE_CHARACTER):
        """作废某个作用域的锚点（切角色、换队伍槽位后调用）。返回被作废的 key。"""
        hit = [key for key, anchor in self._anchors.items() if anchor.scope == scope]
        self._stale.update(hit)
        self.generation += 1
        return hit

    def refresh(self, anchor):
        """重新标定一个被作废的锚点。"""
        return self.add(anchor)

    # ------------------------------------------------------------------
    # 求解 / 复核
    # ------------------------------------------------------------------

    def resolve(self, key, frame, recognizer, allow_weak=False):
        """识别目标，返回 :class:`Resolution`；认不出来抛 :class:`AnchorNotFound`。

        ``allow_weak``：文字锚点得分低于 :data:`TEXT_ON_TARGET_MIN` 时是否也放行
        （默认不放行——0.60~0.65 的低分候选会撞到地图缩略图）。
        """
        anchor = self.get(key)
        if frame is None:
            raise AnchorNotFound(key, MISS, ['画面未就绪'])
        evidence = [f'{anchor.kind}:{anchor.value} @ {anchor.region}']

        if anchor.kind == KIND_TEXT:
            best = None
            for text in anchor.texts:
                point = recognizer.find_text(frame, text, anchor.region)
                if point is None:
                    continue
                evidence.append(f'命中「{text}」score={point.score:.3f}')
                if best is None or point.score > best.score:
                    best = point
            if best is None:
                raise AnchorNotFound(key, MISS, evidence + ['文字锚点没命中'])
            if best.score < anchor.click_threshold and not allow_weak:
                raise AnchorNotFound(
                    key, OFF_TARGET,
                    evidence + [f'score {best.score:.3f} < {anchor.click_threshold:.2f}，'
                                f'低分候选容易点到相邻控件'])
            return Resolution(key, best, anchor, evidence)

        point = recognizer.find_icon(frame, anchor.value, anchor.region, anchor.min_score)
        if point is None:
            raise AnchorNotFound(key, MISS, evidence + ['图标锚点没命中'])
        if point.score < anchor.min_score:
            raise AnchorNotFound(key, OFF_TARGET,
                                 evidence + [f'相似度 {point.score:.3f} < {anchor.min_score:.2f}'])
        return Resolution(key, point, anchor, evidence + [f'图标命中 score={point.score:.3f}'])

    def verify(self, key, before, after, recognizer, state_probe=None):
        """操作后复核。没有可验证的观测量时返回"未通过"，不猜成功。

        判据优先级：``expect_see`` 出现 / ``expect_gone`` 消失 / ``state_probe``
        报告状态变了。三者都不满足就是 :data:`NO_EFFECT`。
        """
        anchor = self.get(key)
        if after is None:
            return Verification(False, NO_EFFECT, '操作后没拿到画面')
        if anchor.expect_see:
            for text in anchor.expect_see:
                if recognizer.text_present(after, text, anchor.region):
                    return Verification(True, '', f'出现「{text}」')
        if anchor.expect_gone:
            for text in anchor.expect_gone:
                if not recognizer.text_present(after, text, anchor.region):
                    return Verification(True, '', f'「{text}」已消失')
        if state_probe is not None:
            state = state_probe(before, after)
            if state:
                return Verification(True, '', f'状态标记：{state}')
        if not (anchor.expect_see or anchor.expect_gone or state_probe):
            return Verification(False, NO_EFFECT,
                                f'{key} 没有声明可验证的观测量（expect_see/expect_gone），'
                                f'不能算通过')
        return Verification(False, NO_EFFECT, '预期变化都没出现（点了没反应）')

    def run_action(self, key, frame_before, click, frame_after, recognizer,
                   state_probe=None, allow_weak=False):
        """求解 → 点击 → 复核，一步到位。``click`` 收 (x, y) 帧内像素坐标。

        任何一步失败都返回带归因的 :class:`ActionResult`，**不会**偷偷用比例坐标。
        """
        evidence = []
        try:
            resolution = self.resolve(key, frame_before, recognizer, allow_weak=allow_weak)
        except AnchorNotFound as error:
            return ActionResult(key, None, False, error.kind, str(error), error.reasons)
        evidence.extend(resolution.evidence)
        evidence.append(f'click ({resolution.point.x:.0f}, {resolution.point.y:.0f})')
        click(resolution.point.x, resolution.point.y)
        if callable(frame_after):
            after = frame_after()
        else:
            after = frame_after
        verification = self.verify(key, frame_before, after, recognizer, state_probe=state_probe)
        evidence.append(f'verify: {verification.detail}')
        return ActionResult(key, resolution.point, verification.ok,
                            verification.kind, verification.detail, evidence)

    # ------------------------------------------------------------------
    # 落盘
    # ------------------------------------------------------------------

    def to_dict(self):
        return {'format': 1, 'anchors': [a.to_dict() for a in self._anchors.values()]}

    def save(self, path=None):
        target = Path(path or self.path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=1),
                       encoding='utf-8')
        tmp.replace(target)
        self.path = target
        return target

    @classmethod
    def load(cls, path=None, defaults=()):
        """读锚点表；文件不存在时用 ``defaults``。坏条目跳过而不是整表报废。"""
        table = cls(defaults)
        if path:
            table.path = Path(path)
            try:
                data = json.loads(Path(path).read_text(encoding='utf-8'))
            except (OSError, ValueError):
                return table
            for item in data.get('anchors') or ():
                try:
                    table.add(Anchor.from_dict(item))
                except (AnchorError, KeyError, TypeError, ValueError):
                    continue
        return table


# ---------------------------------------------------------------------------
# 默认锚点表：区域复用仓库里已有的实测常量，不另造坐标
# ---------------------------------------------------------------------------


def default_anchors():
    """内置锚点（区域取自 ``phone_mirror_button_detect`` 的实测常量）。

    注意：``character_bound`` 的普攻/技能锚点**没有稳定模板**（图标随角色变），
    这里只登记区域与作用域，``value`` 留空由实机标定补；没补之前求解会抛
    :class:`AnchorNotFound`，不会拿旧模板硬点。
    """
    from src import phone_mirror_button_detect as detect

    anchors = []
    region_of = {label: spec[0] for label, spec in detect.UI_ICON_SPECS.items()}
    # 小地图：手机端在左上角那一簇里，A 线裁切区间 0.00~0.27 / 0.00~0.35
    # （帧缩放 0.75x/1.25x 下中心漂移 ≤1.7 CSS px，够用）。
    anchors.append(Anchor(
        key='minimap', kind=KIND_ICON, value='minimap',
        region=(0.00, 0.00, 0.27, 0.35), scope=SCOPE_UNIVERSAL,
        note='小地图/坐标回退都用它；亮雪地里坐标读数读不到时按它做相位相关'
             '（模板 assets/phone_ui/minimap.png 待抓）'))
    # 与角色无关的 UI 图标：跳跃、闪避、锁敌、指南书、先约电台、活跃行迹
    for label in ('space', 'dodge', 'y', 'f2', 'battle_pass_phone'):
        if label not in region_of:
            continue
        anchors.append(Anchor(
            key=label, kind=KIND_ICON, value=label, region=region_of[label],
            scope=SCOPE_UNIVERSAL,
            min_score=max(detect.UI_ICON_MIN_OVERRIDE.get(label, 0), ICON_MIN_SCORE),
            note='与角色无关的形状锚点（换角色/换分辨率都不用重标）'))

    control = (detect.CONTROL_X_MIN, detect.CONTROL_Y_MIN, 1.0, 1.0)
    for key, note in (
            ('attack', '普攻图标随角色变，切人后必须重取模板'),
            ('e', '共鸣技能图标随角色变'),
            ('q', '声骸技能图标随角色变'),
            ('r', '共鸣解放外圈是彩色环，图标随角色变')):
        anchors.append(Anchor(key=key, kind=KIND_ICON, value='', region=control,
                              scope=SCOPE_CHARACTER, min_score=ICON_MIN_SCORE,
                              note=note + '（value 待实机标定）'))
    return anchors


# 坐标读数框：只在暗背景可读。亮场景（雪地/沙地）下 OCR 读不出数字，
# 读不到就返回 None 交给小地图相位相关，绝不照抄上一次的坐标。
COORD_REGION = (0.00, 0.92, 0.22, 0.995)
# 读数框内平均亮度高于这个值就认为背景太亮（A 线：暗背景下 upscale 3~6 才稳定）。
COORD_DARK_MAX = 90.0


class OkwwRecognizer(Recognizer):
    """把 ok-ww 的 ``Task.ocr`` / ``phone_mirror_button_detect`` 接到锚点接口上。

    这一层只做坐标与裁切，不做判定；判定全在 :class:`AnchorTable`，这样单测
    可以用假识别器覆盖四类失败归因。
    """

    def __init__(self, task=None, det_side_limit=None):
        self.task = task
        self.det_side_limit = det_side_limit
        # 同一帧只跑一次图标检测（A 线：图标匹配已在常驻进程里，但仍忌每锚点
        # 重算一遍；一次全帧模板匹配 ≈700ms）。
        self._icon_frame = None
        self._icon_result = {}

    # ------------------------------------------------------------------

    @staticmethod
    def region_pixels(frame, region):
        height, width = frame.shape[:2]
        x1, y1, x2, y2 = (float(v) for v in region)
        return (max(0, int(x1 * width)), max(0, int(y1 * height)),
                max(0, int(x2 * width)), max(0, int(y2 * height)))

    def _icons(self, frame):
        if frame is self._icon_frame:
            return self._icon_result
        from src.phone_mirror_button_detect import detect_ui_icons

        self._icon_result = detect_ui_icons(frame) or {}
        self._icon_frame = frame
        return self._icon_result

    # ------------------------------------------------------------------
    # Recognizer 接口
    # ------------------------------------------------------------------

    def find_text(self, frame, text, region):
        from src.phone_ocr_guard import require_region

        if self.task is None:
            raise RuntimeError('OkwwRecognizer 没有绑定 task，无法做文字识别')
        x1, y1, x2, y2 = require_region(region, f'find_text[{text}]')
        height, width = frame.shape[:2]
        boxes = self.task.ocr(x1, y1, x2, y2, match=text, frame=frame)
        if not boxes:
            return None
        best = max(boxes, key=lambda box: box.confidence)
        cx, cy = best.center()
        return Point(float(cx), float(cy), float(best.confidence))

    def find_icon(self, frame, label, region, min_score):
        from src.phone_ocr_guard import require_region

        require_region(region, f'find_icon[{label}]')
        data = self._icons(frame).get(label)
        if not data:
            return None
        score = float(data.get('score') or 0.0)
        if score < min_score:
            return None
        height, width = frame.shape[:2]
        cx, cy = data['center']
        x1, y1, x2, y2 = self.region_pixels(frame, region)
        if not (x1 <= cx <= x2 and y1 <= cy <= y2):
            return None
        return Point(float(cx), float(cy), score)

    def text_present(self, frame, text, region):
        try:
            return self.find_text(frame, text, region) is not None
        except Exception:
            return False

    def region_change(self, before, after, region):
        """区域内变化像素占比（0~1）。只做「有没有动」的粗判，不能当成功判据。"""
        import cv2
        import numpy as np

        if before is None or after is None:
            return 0.0
        height, width = after.shape[:2]
        x1, y1, x2, y2 = self.region_pixels(after, region)
        a = np.asarray(before)[y1:y2, x1:x2]
        b = np.asarray(after)[y1:y2, x1:x2]
        if a.shape != b.shape or a.size == 0:
            return 0.0
        gray_a = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY) if a.ndim == 3 else a
        gray_b = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY) if b.ndim == 3 else b
        diff = cv2.absdiff(gray_a, gray_b)
        return float((diff > 12).mean())

    # ------------------------------------------------------------------
    # 坐标读数（仅在暗背景下成立）
    # ------------------------------------------------------------------

    def read_coords(self, frame, region=COORD_REGION, dark_max=COORD_DARK_MAX):
        """读屏幕左下角坐标；背景太亮或读不出两个数字时返回 None。"""
        import numpy as np

        from src.phone_ocr_guard import require_region

        if frame is None or self.task is None:
            return None
        region = require_region(region, 'read_coords')
        x1, y1, x2, y2 = region
        height, width = frame.shape[:2]
        patch = np.asarray(frame)[int(y1 * height):int(y2 * height),
                                  int(x1 * width):int(x2 * width)]
        if patch.size == 0:
            return None
        if float(patch.mean()) > dark_max:
            # 亮背景下读数框里全是地形，OCR 会读出地形上的字
            return None
        boxes = self.task.ocr(x1, y1, x2, y2, match=r'-?\d+', frame=frame)
        numbers = []
        for box in boxes or ():
            try:
                numbers.append(float(str(box.name).replace(' ', '')))
            except (TypeError, ValueError):
                continue
        if len(numbers) < 2:
            return None
        return numbers[0], numbers[1]
