"""路线规划（P3-④）：去某个点位，是「直接在地图上点出来走过去」还是「先传送到信标再走」。

为什么单独一层：P3-③ 已经能一键传送到最近信标，但「离玩家最近的信标」通常不是「去目标
最省事的信标」。传送不消耗路程，只消耗 8~15 秒加载，所以真正要看的只有一件事：
**落地之后离目标还有多远**。也就是说，该挑的是「离目标最近的信标」，而不是「离玩家最近
的信标」；玩家离信标多远只影响报告里的一句描述。

判据（都在游戏坐标单位下算，1 单位 ≈ 角色一步）：

* 目标在 ``WALK_THRESHOLD`` 内 → 不折腾，直接在地图上点出来走。
* 否则在所有信标里挑**离目标最近**的那个；只有它的落地剩余路长不超过直接距离的
  ``TELEPORT_GAIN`` 倍时才传（0.75 倍意味着省掉四分之一以上，才值得吃一次加载）。
  不满足就仍然按走路处理——宁可不传，也不要做一次反而更绕的传送。

这一层是纯计算，不碰画面、不碰输入：真执行交给 :func:`run_route`（它只要求一个
``MapClicker`` 那样的对象）。
"""

import math
import re
from dataclasses import dataclass
from typing import Any, Iterable, List, Optional, Sequence, Tuple

from .teleport import Beacon, load_beacons

#: 这个距离内不值得传送（还要算上加载时间）。
WALK_THRESHOLD = 600.0

#: 传送落地后剩余路长必须 < 直接距离 × 该系数，传送才算「划算」。
TELEPORT_GAIN = 0.75

#: 落地偏差容忍度，与 :data:`src.explore.map_click.TELEPORT_OK_DISTANCE` 同口径。
LANDING_TOLERANCE = 120.0

_NOISE = re.compile(r"[\s·・.,:;!?\-—_~'\"“”‘’()（）\[\]【】、。，：；！？/\\]+")


def _squash(text: Any) -> str:
    """去标点/空白后的小写文本，用来做名字比对（不依赖 map_click，避免循环导入）。"""
    return _NOISE.sub('', str(text or '')).lower()


@dataclass(frozen=True)
class RoutePlan:
    """一次「怎么去」的决定。``remaining`` 是预计落地后还要走多远。"""

    mode: str                       # 'walk' | 'teleport'
    target: Tuple[float, float]
    direct: float
    beacon: Optional[Beacon] = None
    to_beacon: float = 0.0
    remaining: float = 0.0
    reason: str = ''

    @property
    def total(self) -> float:
        """这条路线的预计路长：走路 = 直接距离；传送 = 落地后还要走的距离。

        传送本身不消耗路程（只消耗 8~15 秒加载），所以「到信标有多远」不计入。
        """
        return self.direct if self.mode != 'teleport' else self.remaining

    @property
    def saved(self) -> float:
        """比直接走过去省下多少单位（负数表示白折腾）。"""
        return self.direct - self.total

    def as_dict(self) -> dict:
        return {
            'mode': self.mode,
            'target': [round(self.target[0], 1), round(self.target[1], 1)],
            'direct': round(self.direct, 1),
            'beacon': (self.beacon.name if self.beacon else None),
            'beacon_at': ([round(self.beacon.x, 1), round(self.beacon.y, 1)]
                          if self.beacon else None),
            'to_beacon': round(self.to_beacon, 1),
            'remaining': round(self.remaining, 1),
            'total': round(self.total, 1),
            'saved': round(self.saved, 1),
            'reason': self.reason,
        }


def plan_route(target: Tuple[float, float], player: Tuple[float, float],
               beacons: Sequence[Beacon] = (), *,
               walk_threshold: float = WALK_THRESHOLD,
               gain: float = TELEPORT_GAIN) -> RoutePlan:
    """决定「走」还是「传送到哪个信标」，返回 :class:`RoutePlan`。

    只做比较，不做取舍以外的猜测：没有可用信标、或者传送并不更省，就老实返回
    ``mode='walk'``——调用方据此决定不要动传送流程。
    """
    tx, ty = float(target[0]), float(target[1])
    px, py = float(player[0]), float(player[1])
    direct = math.hypot(tx - px, ty - py)
    if direct <= walk_threshold:
        return RoutePlan('walk', (tx, ty), direct,
                         reason='目标只有 %.0f 单位，直接过去' % direct)

    best: Optional[Beacon] = None
    best_remaining = float('inf')
    best_to = 0.0
    for beacon in beacons or ():
        if beacon is None:
            continue
        remaining = math.hypot(beacon.x - tx, beacon.y - ty)
        to_beacon = math.hypot(beacon.x - px, beacon.y - py)
        # 传送不花路程，所以只看「落地后还要走多远」；同分时挑离玩家近的（少一次跨图）。
        if (remaining, to_beacon) < (best_remaining, best_to):
            best, best_remaining, best_to = beacon, remaining, to_beacon

    if best is None:
        return RoutePlan('walk', (tx, ty), direct,
                         reason='目标 %.0f 单位，但没有可用信标' % direct)
    if best_remaining > gain * direct:
        return RoutePlan('walk', (tx, ty), direct,
                         reason='离目标最近的 %s 落地后还要 %.0f 单位（直接 %.0f），不值得传'
                                % (best.name, best_remaining, direct))
    return RoutePlan('teleport', (tx, ty), direct, beacon=best,
                     to_beacon=best_to, remaining=best_remaining,
                     reason='直接 %.0f 单位；传 %s（%s）落地后剩 %.0f 单位'
                            % (direct, best.name, best.level_text or best.layer,
                               best_remaining))


# ---------------------------------------------------------------------------
# 点位检索
# ---------------------------------------------------------------------------


def search_points(points: Iterable[Any], keyword: str, limit: int = 10) -> List[Any]:
    """按名字/描述搜点位（``kuro_map_data.Point``），名字精确命中的排前面。

    库街区 22k 个实例、488 种 kind，名字常常带「·」和空格，所以比对前两侧都去标点。
    返回空列表表示没搜到——不返回「差不多」的猜测，跑错点位比找不到更坑。
    """
    needle = _squash(keyword)
    if not needle or limit <= 0:
        return []
    exact: List[Any] = []
    fuzzy: List[Any] = []
    for point in points or ():
        name = _squash(getattr(point, 'name', ''))
        if not name:
            continue
        if name == needle:
            exact.append(point)
        elif needle in name or name in needle:
            fuzzy.append(point)
    exact.sort(key=lambda item: (str(getattr(item, 'name', '')), getattr(item, 'item_id', '')))
    fuzzy.sort(key=lambda item: (len(str(getattr(item, 'name', ''))), str(getattr(item, 'name', ''))))
    return (exact + fuzzy)[:limit]


def pick_point(points: Iterable[Any], keyword: str,
               player: Optional[Tuple[float, float]] = None) -> Optional[Any]:
    """从搜索结果里挑一个点位。同名多处时取离玩家最近的那个。"""
    found = search_points(points, keyword, limit=200)
    if not found:
        return None
    if player is None:
        return found[0]
    px, py = float(player[0]), float(player[1])

    def distance(point) -> float:
        return math.hypot(float(getattr(point, 'x', 0.0)) - px,
                          float(getattr(point, 'y', 0.0)) - py)

    return min(found, key=distance)


# ---------------------------------------------------------------------------
# 执行
# ---------------------------------------------------------------------------


@dataclass
class RouteResult:
    """执行结果：``ok`` 只表示「这一步做到了」，不表示「人已经站在目标点上」。"""

    plan: RoutePlan
    ok: bool
    clicked: Any = None
    landed: Optional[float] = None
    position: Any = None
    remaining: Optional[float] = None
    error: Optional[str] = None

    def as_dict(self) -> dict:
        payload = {'plan': self.plan.as_dict(), 'ok': self.ok, 'error': self.error}
        if self.clicked is not None:
            payload['clicked'] = (self.clicked.as_dict() if hasattr(self.clicked, 'as_dict')
                                  else self.clicked)
        if self.landed is not None:
            payload['landed'] = round(self.landed, 1)
        if self.position is not None:
            payload['position'] = list(self.position)
        if self.remaining is not None:
            payload['remaining'] = round(self.remaining, 1)
        return payload


def run_route(clicker, plan: RoutePlan, expect: Optional[str] = None) -> RouteResult:
    """按 ``plan`` 执行：走 → 地图点出来；传 → 传送并读落地后剩余距离。

    ``clicker`` 只需要 :class:`~src.explore.map_click.MapClicker` 的四个方法：
    ``click_point`` / ``teleport_beacon`` / ``read_player`` / ``log``。
    """
    log = getattr(clicker, 'log', None) or (lambda message: None)
    if plan.mode == 'teleport' and plan.beacon is not None:
        landed = clicker.teleport_beacon(plan.beacon, expect=plan.beacon.name)
        if landed is None:
            return RouteResult(plan, False, error='传送到 %s 失败' % (plan.beacon.name,))
        position = clicker.read_player(reference=plan.target)
        remaining = None
        if position is not None:
            remaining = math.hypot(float(position.x) - plan.target[0],
                                   float(position.y) - plan.target[1])
            log('落地后离目标 %.0f 单位' % remaining)
        return RouteResult(plan, True, landed=landed, position=position, remaining=remaining)

    clicked = clicker.click_point(plan.target, expect=expect)
    if clicked is None:
        return RouteResult(plan, False, error='在大地图上点不出目标')
    if getattr(clicked, 'verified', None) is False:
        return RouteResult(plan, False, clicked=clicked, error='点到了别的点位')
    return RouteResult(plan, True, clicked=clicked, remaining=plan.direct)


def go(clicker, target: Tuple[float, float], expect: Optional[str] = None,
       beacons: Optional[Sequence[Beacon]] = None, *,
       walk_threshold: float = WALK_THRESHOLD, gain: float = TELEPORT_GAIN,
       cache_dir: Optional[str] = None) -> Optional[RouteResult]:
    """一步到位：收干净地图 → 读玩家坐标 → 规划 → 执行。

    返回 ``None`` 表示连规划的前提都没拿到（读不到玩家坐标）。
    """
    log = getattr(clicker, 'log', None) or (lambda message: None)
    clicker.close()
    stable = getattr(clicker, 'read_player_stable', None)
    player = (stable(reference=target) if callable(stable)
              else clicker.read_player(reference=target))
    if player is None:
        log('读不到（或读数不稳定）玩家坐标，无法规划路线')
        return None
    if beacons is None:
        try:
            beacons = load_beacons(cache_dir)
        except Exception as exc:  # noqa: BLE001  数据缺失不该打断主流程
            log('信标数据读不出来（%s），本次只按走路处理' % (exc,))
            beacons = []
    plan = plan_route(target, (float(player.x), float(player.y)), beacons,
                      walk_threshold=walk_threshold, gain=gain)
    log('路线：%s' % plan.reason)
    return run_route(clicker, plan, expect=expect)
