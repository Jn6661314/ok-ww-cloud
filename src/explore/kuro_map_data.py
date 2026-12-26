"""库街区《鸣潮》大地图点位数据：抓取、缓存、归一化。

数据全部来自库街区**公开**接口，不需要登录、不需要任何凭据：

* ``POST https://api.kurobbs.com/map/core/config/getMapResource``（body ``{}``）→ 当前资源版本号
* ``GET  https://api.kurobbs.com/map/core/position/getMapStateSelection`` → 当前开放的地图层级（state）
* ``GET  https://web-static.kurobbs.com/mcmap/country/<resource>/country.json`` → 国家/区域层级
* ``GET  https://web-static.kurobbs.com/mcmap/position/<state>/position.json`` → 该层级的点位
* ``GET  https://web-static.kurobbs.com/mcmap/catalog/<resource>/<state>/catalog.json`` → 该层级的物品分类

体积（2026-12-26 实测）：position 合计约 6.3MB、catalog 约 2.4MB、country 56KB，全部落盘缓存，
只有资源版本号变了才重下。

点位坐标是**原始地图坐标**，要换算成游戏坐标需要 :mod:`src.explore.calibration` 的线性校准；
两者不是同一个数，别混用。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

API_HOST = 'https://api.kurobbs.com'
STATIC_HOST = 'https://web-static.kurobbs.com'
RESOURCE_URL = f'{API_HOST}/map/core/config/getMapResource'
STATES_URL = f'{API_HOST}/map/core/position/getMapStateSelection'
COUNTRY_URL = STATIC_HOST + '/mcmap/country/{resource}/country.json'
POSITION_URL = STATIC_HOST + '/mcmap/position/{state}/position.json'
CATALOG_URL = STATIC_HOST + '/mcmap/catalog/{resource}/{state}/catalog.json'

USER_AGENT = 'ok-ww-custom-explore/0.1 (+https://github.com/Jn6661314/ok-ww-cloud)'
META_FILE = 'meta.json'


class KuroApiError(RuntimeError):
    """接口返回了非预期内容。"""


def _http_json(url: str, timeout: float = 45.0, body: Optional[bytes] = None) -> object:
    """GET/POST 一个 JSON；``body`` 非空时用 POST。"""
    request = urllib.request.Request(url, data=body)
    request.add_header('User-Agent', USER_AGENT)
    request.add_header('Accept', 'application/json')
    if body is not None:
        request.add_header('Content-Type', 'application/json')
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - 固定 https 域名
        payload = response.read()
    return json.loads(payload.decode('utf-8'))


def get_resource(http_get: Callable[..., object] = _http_json, timeout: float = 45.0) -> str:
    """当前地图资源版本号。"""
    data = http_get(RESOURCE_URL, timeout=timeout, body=b'{}')
    if not isinstance(data, dict) or data.get('code') != 200 or not data.get('data'):
        raise KuroApiError(f'getMapResource 返回异常：{str(data)[:200]}')
    return str(data['data'])


def get_state_ids(http_get: Callable[..., object] = _http_json,
                  timeout: float = 45.0) -> List[str]:
    """当前开放的地图层级 id（字符串，按接口返回顺序）。"""
    data = http_get(STATES_URL, timeout=timeout)
    states = ((data or {}).get('data') or {}).get('state') if isinstance(data, dict) else None
    if not states:
        raise KuroApiError(f'getMapStateSelection 返回异常：{str(data)[:200]}')
    ids = [str(item['id']) for item in states if item.get('id') is not None]
    if not ids:
        raise KuroApiError('getMapStateSelection 没有给出任何 state')
    return ids


@dataclass
class Point:
    """一个点位实例（同一物品可以有多处）。"""

    item_id: str
    name: str
    state_id: str
    country_id: Optional[int]
    x: float
    y: float
    location_id: str = ''
    icon: str = ''
    floor_id: str = ''
    level: str = ''
    table_name: str = ''
    extra: dict = field(default_factory=dict)

    def as_row(self) -> dict:
        return {
            'item_id': self.item_id,
            'name': self.name,
            'state_id': self.state_id,
            'country_id': self.country_id,
            'x': self.x,
            'y': self.y,
            'location_id': self.location_id,
            'icon': self.icon,
            'floor_id': self.floor_id,
            'level': self.level,
            'table_name': self.table_name,
        }


def _to_float(value) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def normalize_positions(raw: Iterable[dict], state_id: str) -> List[Point]:
    """把 ``position.json`` 的原始结构摊平成点位列表。

    每个物品带 ``location`` 数组（同一物品的多个位置），这里一条 location 出一个 ``Point``；
    坐标缺失或不是数字的整条丢掉——没有坐标的点位在探索里没有用。
    """
    points: List[Point] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get('id') or '')
        name = str(item.get('name') or '')
        icon = str(item.get('icon') or '')
        for location in item.get('location') or []:
            if not isinstance(location, dict):
                continue
            x = _to_float(location.get('x'))
            y = _to_float(location.get('y'))
            if x is None or y is None:
                continue
            country_id = location.get('countryId')
            points.append(Point(
                item_id=item_id or str(location.get('typeId') or ''),
                name=name,
                state_id=state_id,
                country_id=int(country_id) if isinstance(country_id, (int, float)) else None,
                x=x,
                y=y,
                location_id=str(location.get('id') or ''),
                icon=icon,
                floor_id=str(location.get('floorId') or ''),
                level=str(location.get('level') or ''),
                extra={'gravityType': location.get('gravityType'),
                       'description': location.get('description')},
            ))
    return points


def dedupe(points: Iterable[Point]) -> List[Point]:
    """按 ``(state_id, location_id)`` 去重；没有 location_id 时退到 ``(item_id, x, y)``。"""
    seen = set()
    unique: List[Point] = []
    for point in points:
        key = (point.state_id, point.location_id) if point.location_id \
            else (point.state_id, point.item_id, point.x, point.y)
        if key in seen:
            continue
        seen.add(key)
        unique.append(point)
    return unique


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _http_bytes(url: str, timeout: float = 45.0) -> bytes:
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
        return response.read()


def fetch(cache_dir,
          states: Optional[Sequence[str]] = None,
          force: bool = False,
          timeout: float = 45.0,
          http_get: Callable[..., object] = _http_json,
          http_bytes: Callable[..., bytes] = _http_bytes,
          log: Callable[[str], None] = print) -> dict:
    """把点位数据抓进 ``cache_dir``，返回写好的 meta。

    缓存规则：``meta.json`` 里的 resource 与接口当前值一致、state 集合一致、文件都在，
    就直接复用，不发第二次请求（``force=True`` 强制重下）。

    ``http_get`` / ``http_bytes`` 可注入（前者返回已解析 JSON，后者返回原始字节），
    测试里用来替换网络。
    """
    directory = Path(cache_dir)
    directory.mkdir(parents=True, exist_ok=True)

    resource = get_resource(http_get, timeout=timeout)
    state_ids = [str(state) for state in (states or get_state_ids(http_get, timeout=timeout))]
    meta_path = directory / META_FILE
    previous = _read_json(meta_path) if meta_path.is_file() else None

    if not force and _cache_usable(previous, resource, state_ids, directory):
        log(f'点位缓存已是最新：resource={resource} states={state_ids}')
        return previous

    target = directory / resource
    target.mkdir(parents=True, exist_ok=True)
    files: Dict[str, dict] = {}

    def save(name: str, url: str) -> None:
        payload = http_bytes(url, timeout)
        (target / name).write_bytes(payload)
        files[name] = {'sha256': _sha256(payload), 'bytes': len(payload)}
        log(f'  {name}: {len(payload):,} 字节')

    log(f'抓取资源 {resource}（{len(state_ids)} 个层级）')
    save('country.json', COUNTRY_URL.format(resource=resource))
    for state in state_ids:
        save(f'position-{state}.json', POSITION_URL.format(state=state))
        save(f'catalog-{state}.json', CATALOG_URL.format(resource=resource, state=state))

    meta = {
        'resource': resource,
        'states': state_ids,
        'fetched_at_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'source': {'api': API_HOST, 'static': STATIC_HOST},
        'files': files,
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
    return meta


def _read_json(path) -> Optional[dict]:
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return None


def _cache_usable(meta: Optional[dict],
                  resource: str,
                  states: Sequence[str],
                  directory) -> bool:
    """缓存可用性：资源版本号一致、层级一致、meta 里登记的文件都还在。"""
    if not meta:
        return False
    if meta.get('resource') != resource:
        return False
    if list(meta.get('states') or []) != list(states):
        return False
    files = meta.get('files') or {}
    if not files:
        return False
    target = Path(directory) / resource
    return all((target / name).is_file() for name in files)


def load_meta(cache_dir) -> Optional[dict]:
    return _read_json(Path(cache_dir) / META_FILE)


def load_points(cache_dir, states: Optional[Sequence[str]] = None) -> List[Point]:
    """读缓存里的全部点位；``states`` 给定就只要这些层级。"""
    directory = Path(cache_dir)
    meta = load_meta(directory)
    if not meta:
        raise FileNotFoundError(f'点位缓存不存在，先跑一次抓取：{directory / META_FILE}')
    resource = meta['resource']
    wanted = [str(state) for state in (states or meta.get('states') or [])]
    points: List[Point] = []
    for state in wanted:
        path = directory / resource / f'position-{state}.json'
        if not path.is_file():
            continue
        raw = json.loads(path.read_text(encoding='utf-8'))
        points.extend(normalize_positions(raw, state))
    return dedupe(points)


def load_catalog(cache_dir, state: str) -> list:
    """某个层级的物品分类树（原样返回，结构随库街区版本变化，不做归一化）。"""
    meta = load_meta(cache_dir)
    if not meta:
        raise FileNotFoundError(f'点位缓存不存在：{cache_dir}')
    path = Path(cache_dir) / meta['resource'] / f'catalog-{state}.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else []


def load_region_names(cache_dir) -> Dict[str, List[str]]:
    """``state_id -> 该层级下的区域名列表``，从 country.json 的层级里读，不写死中文名。"""
    meta = load_meta(cache_dir)
    if not meta:
        return {}
    path = Path(cache_dir) / meta['resource'] / 'country.json'
    if not path.is_file():
        return {}
    countries = json.loads(path.read_text(encoding='utf-8')) or []
    names: Dict[str, List[str]] = {}
    for country in countries:
        for group in country.get('countrys') or []:
            for child in group.get('children') or []:
                state = child.get('stateId')
                if state is None:
                    continue
                key = str(state)
                name = child.get('name')
                bucket = names.setdefault(key, [])
                if name and name not in bucket:
                    bucket.append(name)
    return names


def filter_points(points: Iterable[Point],
                  name: Optional[str] = None,
                  item_ids: Optional[Iterable[str]] = None,
                  state: Optional[str] = None) -> List[Point]:
    """按名称子串 / 物品 id / 层级筛点位，给后面的路线生成用。"""
    ids = {str(value) for value in item_ids} if item_ids else None
    result = []
    for point in points:
        if state is not None and point.state_id != str(state):
            continue
        if ids is not None and point.item_id not in ids:
            continue
        if name and name not in point.name:
            continue
        result.append(point)
    return result


def default_cache_dir() -> Path:
    """默认缓存位置：``<cwd>/configs/explore/kuro``（跟着绿色包走，不进仓库）。"""
    return Path('configs') / 'explore' / 'kuro'


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='抓取库街区鸣潮大地图点位到本地缓存')
    parser.add_argument('--out', default=str(default_cache_dir()), help='缓存目录')
    parser.add_argument('--states', help='只抓这些层级，逗号分隔（默认全部）')
    parser.add_argument('--force', action='store_true', help='忽略缓存强制重下')
    parser.add_argument('--stats', action='store_true', help='抓完打印各层级点位统计')
    args = parser.parse_args(argv)

    states = [part.strip() for part in args.states.split(',') if part.strip()] if args.states else None
    meta = fetch(args.out, states=states, force=args.force)
    print(f'resource={meta["resource"]} states={meta["states"]}')
    if args.stats:
        points = load_points(args.out)
        regions = load_region_names(args.out)
        by_state: Dict[str, int] = {}
        for point in points:
            by_state[point.state_id] = by_state.get(point.state_id, 0) + 1
        for state in meta['states']:
            label = '/'.join(regions.get(state, [])[:2]) or '?'
            print(f'  state {state:>4} {label:<12} {by_state.get(state, 0):>6} 个点位')
        print(f'合计 {len(points)} 个点位，{len({p.item_id for p in points})} 种物品')
    return 0


if __name__ == '__main__':  # pragma: no cover - 手工执行入口
    raise SystemExit(main())
