"""投屏下的 OCR 预算守卫：强制给 region、分级超时、耗时留痕。

A 线实测（RapidOCR PP-OCRv4，手机帧 596x146 起）：
  * det 的 ``min/480`` 会把小裁切强行上采样到短边 480，白花约 3 倍算力；
    改 ``max/960`` 后，面板带 ROI 0.93s → 0.21s，HUD 带 ROI 0.55s → 0.075s。
  * 端到端 tapText 2038ms → 591ms，几乎全在 OCR 上。
  * 全帧裸搜仍然 ≥1.4s，所以**文字锚点必须给 region**，这不是风格问题是预算问题。

本模块只做三件事，不接管 OCR 实现：
  1. :func:`require_region` —— 没给 region / 区域接近全帧就抛错；
  2. :class:`Watch` —— 给每类调用计时并给出 p50/max，便于回归；
  3. :func:`check_budget` —— 按类别比对预算（HUD 0.10s / 面板 0.25s / 点击 0.60s）。
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from dataclasses import dataclass, field

# 单次调用预算（秒）。超过就说明 region 给宽了或者 det 尺寸没限。
BUDGET = {
    'hud': 0.10,      # HUD 条带：血条、按钮区、小地图边缘
    'panel': 0.25,    # 面板带：任务/背包/设置
    'tap': 0.60,      # 一次文字点击的端到端（识别 + 换算 + 注入）
    'coord': 0.20,    # 坐标读数（只读左下角小框）
    'full': 1.40,     # 全帧扫描：只用于调试，不算达标
}
# 区域面积超过这个比例就不叫 region 了，等价于全帧。
MAX_REGION_AREA = 0.85
# det 输入短边的上限。原实现 min/480 会把小裁切放大，改成 max/960 只缩不放。
DET_SIDE_LIMIT = 960


class OcrBudgetError(Exception):
    """OCR 调用违反预算约束（没给 region / 区域过大 / 超时）。"""


def region_area(region):
    """比例区域的面积；``region`` 为 ``(x1, y1, x2, y2)``。"""
    if not region or len(region) != 4:
        raise OcrBudgetError(f'region 必须是 4 个比例值，收到 {region!r}')
    x1, y1, x2, y2 = (float(v) for v in region)
    return max(0.0, x2 - x1) * max(0.0, y2 - y1)


def require_region(region, name='ocr'):
    """校验并原样返回 region；不合格直接抛错，交给调用方在开发期就发现。"""
    if region is None:
        raise OcrBudgetError(
            f'{name}: 文字/图标锚点必须给 region（全帧搜索一次 ≥1.4s，'
            f'投屏下还会把 HUD 文字当成面板文字）')
    area = region_area(region)
    if area <= 0:
        raise OcrBudgetError(f'{name}: region 面积为 0 {region!r}')
    if area > MAX_REGION_AREA:
        raise OcrBudgetError(
            f'{name}: region {region!r} 覆盖 {area:.0%} 画面，等价于全帧搜索；'
            f'请按控件所在带收窄（如 (0.0, 0.0, 0.35, 0.18)）')
    return tuple(float(v) for v in region)


def budget_for(kind):
    if kind not in BUDGET:
        raise KeyError(f'未知预算类别 {kind!r}，可选 {sorted(BUDGET)}')
    return BUDGET[kind]


def effective_det_side(width, height, limit=DET_SIDE_LIMIT):
    """按 ``max/960`` 语义给 det 输入的目标短边：只缩不放。

    小裁切（比如 596x146 的坐标条）保持原尺寸，大图（手机满幅 2400 宽）
    缩到短边 960 再识别。
    """
    short = min(int(width), int(height))
    if short <= 0:
        return int(limit)
    return min(int(limit), int(short))


@dataclass
class _Sample:
    count: int = 0
    total: float = 0.0
    max: float = 0.0
    last: float = 0.0


@dataclass
class Watch:
    """按名字累计耗时，给出 p50/max 与超预算项。"""

    samples: dict = field(default_factory=dict)
    # 名字 -> 预算类别
    kinds: dict = field(default_factory=dict)
    overruns: list = field(default_factory=list)

    def record(self, name, seconds, kind=None):
        sample = self.samples.setdefault(name, _Sample())
        sample.count += 1
        sample.total += float(seconds)
        sample.max = max(sample.max, float(seconds))
        sample.last = float(seconds)
        if kind:
            self.kinds[name] = kind
            budget = BUDGET.get(kind)
            if budget is not None and seconds > budget:
                self.overruns.append((name, kind, round(float(seconds), 3), budget))
                # 只留最近 50 条，日志用
                del self.overruns[:-50]
        return sample.last

    def mean(self, name):
        sample = self.samples.get(name)
        return 0.0 if not sample or not sample.count else sample.total / sample.count

    def max_of(self, name):
        sample = self.samples.get(name)
        return 0.0 if not sample else sample.max

    def snapshot(self):
        return {
            name: {'count': s.count, 'mean': round(self.mean(name), 3),
                   'max': round(s.max, 3), 'kind': self.kinds.get(name, '')}
            for name, s in sorted(self.samples.items())
        }

    def slowest(self, limit=5):
        rows = sorted(self.samples.items(), key=lambda kv: kv[1].max, reverse=True)
        return [(name, round(s.max, 3)) for name, s in rows[:limit]]

    def reset(self):
        self.samples.clear()
        self.kinds.clear()
        self.overruns.clear()

    def check_budget(self):
        """返回超预算明细（空列表 = 全部达标）。"""
        return list(self.overruns)


@contextmanager
def timeit(watch, name, kind=None):
    """给一次 OCR/点击计时；异常也记（timeout 类的崩溃同样要归到预算）。"""
    start = time.perf_counter()
    try:
        yield
    finally:
        if watch is not None:
            watch.record(name, time.perf_counter() - start, kind=kind)


def check_budget(rows, kind=None):
    """按类别检查一批耗时（``rows`` 是 ``[(name, seconds), ...]``）。

    返回 ``[(name, seconds, budget), ...]``，空列表表示达标。
    """
    out = []
    for name, seconds in rows:
        budget = budget_for(kind) if kind else None
        if budget is not None and seconds > budget:
            out.append((name, round(float(seconds), 3), budget))
    return out
