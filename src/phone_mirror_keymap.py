"""手机投屏(内置引擎)的键位映射: 把 ok-ww 的按键翻译成手机屏幕上的触点。

为什么需要这一层
----------------
MuMu 上脚本发 `send_key('e')` 是能生效的, 靠的不是 ok-ww: 是**模拟器自带的
键位映射** —— 它把真实键盘事件翻译成那个位置的屏幕触摸。

真机没有这一层。NectarLink 手机端收到按键只会当成 Android 按键事件注入
(`Elevated` -> `K <keycode>`), 而手游(鸣潮)不认按键事件, 只认触点。所以投屏下
按 e / 1 / 2 / ` 全是白按 —— 只能人手去点屏幕。

这个模块把 MuMu 里那套映射搬到 ok-ww 自己身上: 一张「键 -> 屏幕比例坐标」的表,
按键时直接发触点过去。坐标用屏幕比例(0..1), 与横竖屏、缩放、黑边都无关
(和投屏触控协议一致)。

表存在 ``configs/phone_mirror_keymap.json``, 由「校准键位」窗口点出来, 也可以
自己改(格式 ``{"e": [0.80, 0.65]}``)。同一份还会写一份到用户目录
(``%APPDATA%/ok-ww-custom/``), 这样换版本目录/换快捷方式后键位不会"又没了"。

表里还有一个保留键 ``_offset``: 校准点在小范围内整体偏左/偏右时, 用校准窗口的
「水平偏移/垂直偏移」微调(比例单位), 对所有键和点击同时生效。

``f``(交互) 和 ``f_break``(斩杀/谐振破坏) 是手游里两个**不同**的按钮: 前者捡东西,
后者是战斗中的谐振破坏提示。PC 上两者都按 F, 投屏下必须分开校准, 否则斩杀会
把人拉去交互。``f2``(索拉指南) 同理, 投屏下可绑到用户自己指定的图标位置。
``battle_pass``(先约电台) 是因为 PC 端"按住 Alt 才显示右上角图标"那套在手游上
不存在, 只能由用户把手机上的入口位置点出来。
"""

import json
import os

from ok import Logger

logger = Logger.get_logger(__name__)

# 键位表的文件名(不是配置菜单名, 所以不能叫 *_CONFIG_NAME —— 那个后缀在
# 测试里代表"必须是已注册的 ConfigOption 名字")。
KEYMAP_FILE_NAME = 'phone_mirror_keymap'

# 保留键: 整体触点偏移(比例单位, 可正可负)。不是按键名, 不会被 lookup 命中。
OFFSET_KEY = '_offset'

# 偏移上限: 超过 25% 基本说明校准点错了, 不该靠偏移硬掰。
OFFSET_LIMIT = 0.25

# 校准窗口里列出来的键, 顺序就是操作里最常用的顺序。
# 第一项是「菜单/返回」: 手游里返回和打开菜单是同一个按钮, 所以 ` 和 esc 都指它。
CALIBRATION_KEYS = [
    ('`', '菜单 / 返回'),
    ('1', '切人 1'),
    ('2', '切人 2'),
    ('3', '切人 3'),
    ('e', '技能 E'),
    ('r', '共鸣解放 R'),
    # Echo Key 默认就是 q; 以前校准表里没有它, 投屏下声骸技能永远发不出去,
    # 表现就是"所有角色都只剩普攻 + 偶尔 E"。
    ('q', '声骸技能 Q'),
    ('f', '交互 F'),
    ('f_break', '斩杀 / 谐振破坏'),
    ('f2', '索拉指南 F2'),
    ('battle_pass', '先约电台'),
    ('space', '跳跃'),
    # 手游**有**索敌按钮: 右下圆形图标(白色准星+爪形底, assets/phone_ui/y.png)。
    # 2026-12-15 曾误以为手游只靠普攻自动索敌而把 y 从校准表删掉，导致进了战斗
    # 只能盲点普攻、锁不到怪。已恢复；自动定位能认这个图标，手动也可校准。
    ('y', '索敌 / 锁敌 Y'),
    ('attack', '普攻按钮'),
    # 移动摇杆的四个方向。手游只认触点, w/a/s/d 的 keydown/keyup 会变成
    # 「按住摇杆中心 -> 拖到对应方向 -> 松开」, 不是点一下方向键。
    ('w', '摇杆 上 W'),
    ('a', '摇杆 左 A'),
    ('s', '摇杆 下 S'),
    ('d', '摇杆 右 D'),
]

# 没校准过的机器至少要有「返回/菜单」: 这个按钮的位置是固定的(左上角),
# 而且不修它整条任务链都会卡住(打不开菜单、退不出界面)。
# 其它键的位置取决于手机分辨率和自定义布局, 不猜 —— 交给校准窗口点。
DEFAULT_KEYMAP = {
    '`': (0.045, 0.065),
    'esc': (0.045, 0.065),
    'escape': (0.045, 0.065),
}

# 同一个按钮的别名: 校准 `` ` `` 之后, esc 也该跟着能用。
KEY_ALIASES = {
    'esc': '`',
    'escape': '`',
    'menu': '`',
    # 斩杀键的几种常见写法都归到同一个点, 但绝不归到 'f'(交互) ——
    # 用户明确要求两者独立。
    'fbreak': 'f_break',
    'break': 'f_break',
    '斩杀': 'f_break',
    '谐振破坏': 'f_break',
    # 先约电台(战令)。PC 上要按住 Alt 才会显示右上角图标, 手游没有 Alt,
    # 只能由用户在手机上把那个入口点出来。
    '先约电台': 'battle_pass',
    'battlepass': 'battle_pass',
    'battle-pass': 'battle_pass',
    'bp': 'battle_pass',
    '战令': 'battle_pass',
}

# 读盘的节流: 按键很频繁, 不能每次都读文件。
_cache = {'mtime': None, 'map': None, 'offset': (0.0, 0.0)}


def _config_dir() -> str:
    """配置文件所在目录(取法和框架的 Config 一致, 是 cwd 相对的)。"""
    base = os.environ.get('OKWW_CONFIG_DIR')
    if base:
        return base
    try:
        from ok.util.config import Config
        from ok.util.file import get_relative_path
        return get_relative_path(Config.config_folder)
    except Exception:
        return os.path.join(os.getcwd(), 'configs')


def keymap_path() -> str:
    return os.path.join(_config_dir(), f'{KEYMAP_FILE_NAME}.json')


def shared_path():
    """跨安装目录共用的那份键位表; 测试/自定义配置目录时返回 None。

    绿色包每次升级都解压到新目录, 而键位表原本只放在各自目录的 configs 下,
    于是"上次明明保存了, 下次打开又没了"。写一份到用户目录, 新目录第一次
    启动时从那里接回来；两边都写, 后续哪边改了都能对上。

    ``OKWW_KEYMAP_SHARED_DIR`` 可以把共享份指到临时目录(测试用), 这样既能
    测"本地/共享哪份新用哪份", 又不会碰用户真实的键位表。
    """
    override = os.environ.get('OKWW_KEYMAP_SHARED_DIR')
    if override:
        return os.path.join(override, f'{KEYMAP_FILE_NAME}.json')
    if os.environ.get('OKWW_CONFIG_DIR') or os.environ.get('OKWW_KEYMAP_NO_SHARED'):
        # 测试把配置目录指到临时目录(或显式禁用了共享份),
        # 绝不能顺手读写真实用户目录里的那份。
        return None
    base = os.environ.get('APPDATA') or os.path.expanduser('~')
    return os.path.join(base, 'ok-ww-custom', f'{KEYMAP_FILE_NAME}.json')


def normalize_key(key) -> str:
    """把按键名规整成表里用的写法。"""
    text = str(key).strip().lower()
    return KEY_ALIASES.get(text, text)


def _coerce(point):
    """把各种写法压成 (横, 纵) 的比例; 不合法返回 None。"""
    try:
        x, y = float(point[0]), float(point[1])
    except (TypeError, ValueError, IndexError):
        return None
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
        return None
    return (x, y)


def _coerce_offset(raw):
    """把 ``_offset`` 压成 (x, y); 非法写成 0, 超范围截断。"""
    try:
        x, y = float(raw.get('x', 0)), float(raw.get('y', 0))
    except (AttributeError, TypeError, ValueError):
        return (0.0, 0.0)
    limit = OFFSET_LIMIT
    return (min(limit, max(-limit, x)), min(limit, max(-limit, y)))


def _parse_file(path):
    """读一份键位表, 返回 (mapping, offset); 文件坏了返回空表。"""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            raw = json.load(f)
    except Exception as e:
        logger.warning(f'手机投屏: 读键位映射失败({e})')
        return {}, (0.0, 0.0)
    mapping, offset = {}, (0.0, 0.0)
    if isinstance(raw, dict):
        for key, point in raw.items():
            if str(key).lower() == OFFSET_KEY:
                offset = _coerce_offset(point)
                continue
            coerced = _coerce(point)
            if coerced is not None:
                mapping[normalize_key(key)] = coerced
    return mapping, offset


def _read_file():
    """读盘(带 mtime 节流)。

    本地 configs 与用户目录共用一份时**按修改时间取新的那份**:
    以前固定"本地优先", 于是绿色包目录里留着一份旧的自动定位结果时,
    用户后来在校准窗口里手点的键(写到了更新的用户目录那份)完全不生效
    —— 表现就是"自定义映射失效"。两份都没有时返回空表, 并且清掉缓存,
    免得用上已经清掉的键位。
    """
    path = keymap_path()
    candidates = [(path, None)]
    shared = shared_path()
    if shared and shared != path:
        candidates.append((shared, None))
    best = None
    for candidate, _ in candidates:
        try:
            mtime = os.path.getmtime(candidate)
        except OSError:
            continue
        if not os.path.isfile(candidate):
            continue
        if best is None or mtime > best[0]:
            best = (mtime, candidate)
    if best is None:
        _cache['mtime'] = None
        _cache['map'] = {}
        _cache['offset'] = (0.0, 0.0)
        return None, {}
    mtime, chosen = best
    if _cache['mtime'] == mtime and _cache['map'] is not None:
        return mtime, _cache['map']
    mapping, offset = _parse_file(chosen)
    _cache['mtime'] = mtime
    _cache['map'] = mapping
    _cache['offset'] = offset
    return mtime, mapping


def load() -> dict:
    """当前的键位表 = 内置默认 + 校准结果(后者覆盖同名的键)。"""
    _, user = _read_file()
    mapping = dict(DEFAULT_KEYMAP)
    mapping.update(user)
    _warn_switch_collisions(mapping)
    return mapping


# 切人键。手游队伍栏同时只画两个待命头像, 出战角色自己的头像被收起, 所以
# 「1/2/3 三个固定点」在真实手机上本来就对不上三个人: 校准窗口里很容易把
# 1 和 3 点在同一处。那样脚本以为切到了 3 号, 实际还站在 1 号, 后面就照着
# 3 号的连招轴打 —— 用户看到的就是「角色代码不匹配, 角色像在乱打」。
SWITCH_KEYS = ('1', '2', '3')
SWITCH_COLLISION_RATIO = 0.05  # 两点距离小于画面 5% 就当同一个点


def switch_collisions(mapping=None):
    """找出被校准到同一位置的切人键, 返回 [(键1, 键2), ...]。"""
    table = load() if mapping is None else mapping
    points = {}
    for key in SWITCH_KEYS:
        point = table.get(key)
        if point is not None:
            points[key] = (float(point[0]), float(point[1]))
    keys = list(points)
    collisions = []
    for index, first in enumerate(keys):
        for second in keys[index + 1:]:
            dx = points[first][0] - points[second][0]
            dy = points[first][1] - points[second][1]
            if (dx * dx + dy * dy) ** 0.5 < SWITCH_COLLISION_RATIO:
                collisions.append((first, second))
    return collisions


def _warn_switch_collisions(mapping) -> None:
    """同一份键位表只提示一次, 免得每次按键都刷日志。"""
    collisions = switch_collisions(mapping)
    signature = tuple(collisions)
    if not collisions or _cache.get('warned') == signature:
        return
    _cache['warned'] = signature
    pairs = ', '.join(f'{a} 与 {b}' for a, b in collisions)
    logger.warning(f'手机投屏: 切人键 {pairs} 校准到了同一个位置, '
                   f'点它们永远切到同一个人 —— 会拿错角色的连招轴打(表现为乱打)。'
                   f'请在「校准键位」里把 1/2/3 三个头像位置分开点。')


def load_user() -> dict:
    """只要用户校准过的那部分(不含内置默认)。

    校准窗口必须用它初始化: 拿 ``load()`` 会把默认的 ``esc``/``escape`` 也
    带进来, 保存时这两个别名又会把用户刚点的 `` ` `` 覆盖回去。
    """
    _, user = _read_file()
    return dict(user)


def lookup(key):
    """按键对应的原始校准点(校准画面里的比例); 没映射过就返回 None。

    注意这里**不含**整体偏移, 也不做"裁剪帧 -> 手机整屏"的换算 —— 那是输入
    层的事(见 phone_mirror.py / phone_mirror_desktop.py)。
    """
    if key is None:
        return None
    return load().get(normalize_key(key))


# 移动摇杆四方向。单独列出来是为了输入层做「按住中心 -> 拖动 -> 松开」,
# 而不是像技能那样在图标上点一下。
DIRECTION_KEYS = ('w', 'a', 's', 'd')

# 方向触点离摇杆中心的距离(占半径比例)。太靠边容易滑出摇杆判定区, 太靠
# 中心位移不够, 游戏会判成没推动。
JOYSTICK_DRAG_RATIO = 0.65


def _valid_joystick_geometry(cx, cy, radius, points):
    """四个点真的围成一个左下角摇杆才允许做「按住中心拖方向」。

    以前只检查点数够不够, w/a 挤在一起、s/d 在另一头也会算出圆心,
    输入层据此在屏幕上拖出一条很长的线 —— 战斗中表现为画面突然滑动,
    甚至把手机划到桌面/触发系统手势退出应用。这里宁可不映射也不乱拖。
    """
    if not (0.02 <= cx <= 0.5 and 0.45 <= cy <= 0.97):
        return False
    if not (0.02 <= radius <= 0.20):
        return False
    distances = [((p[0] - cx) ** 2 + (p[1] - cy) ** 2) ** 0.5
                 for p in points.values()]
    if min(distances) < radius * 0.55 or max(distances) > radius * 1.6:
        return False
    w, a, s, d = (points[key] for key in DIRECTION_KEYS)
    axis = max(0.008, radius * 0.35)
    # 上下左右必须真的分布在圆心两侧, 且另一轴不能偏太多。
    if not (w[1] < cy - axis and s[1] > cy + axis):
        return False
    if not (a[0] < cx - axis and d[0] > cx + axis):
        return False
    if abs(w[0] - cx) > radius * 0.8 or abs(s[0] - cx) > radius * 0.8:
        return False
    if abs(a[1] - cy) > radius * 0.8 or abs(d[1] - cy) > radius * 0.8:
        return False
    return True


def joystick_layout_from(mapping):
    """从给定的校准点反推摇杆; 点数不够或几何不成立都返回 None。"""
    points = {}
    for key in DIRECTION_KEYS:
        point = (mapping or {}).get(key)
        if point is None:
            return None
        points[key] = (float(point[0]), float(point[1]))
    cx = sum(p[0] for p in points.values()) / len(points)
    cy = sum(p[1] for p in points.values()) / len(points)
    radius = sum(((p[0] - cx) ** 2 + (p[1] - cy) ** 2) ** 0.5
                 for p in points.values()) / len(points)
    if not _valid_joystick_geometry(cx, cy, radius, points):
        return None
    return cx, cy, radius, points


def joystick_layout():
    """从已保存的键位表反推摇杆 (中心x, 中心y, 半径, {方向: 点})。

    四个方向点必须都已校准且**几何上围成一个摇杆**; 否则返回 None,
    输入层按普通触点处理, 绝不在画面上拖出长线。
    """
    return joystick_layout_from(load())


def load_offset():
    """整体触点偏移 (x, y), 比例单位; 没设过就是 (0, 0)。"""
    _read_file()
    return tuple(_cache.get('offset') or (0.0, 0.0))


def apply_offset(point):
    """给一个校准点套上整体偏移, 并限制在画面内。"""
    if point is None:
        return None
    ox, oy = load_offset()
    x = min(1.0, max(0.0, float(point[0]) + ox))
    y = min(1.0, max(0.0, float(point[1]) + oy))
    return (x, y)


def save(mapping: dict, offset=None) -> bool:
    """把校准结果写盘(只写用户校准的那部分, 默认值不落盘)。

    ``offset`` 传 None 表示沿用磁盘上已有的偏移; 传 (x, y) 则一起更新。
    本地 configs 与用户目录各写一份, 换版本目录后仍能读回。
    """
    clean = {}
    for key, point in (mapping or {}).items():
        coerced = _coerce(point)
        if coerced is None:
            continue
        value = [round(coerced[0], 4), round(coerced[1], 4)]
        name = normalize_key(key)
        if str(key).strip().lower() in KEY_ALIASES:
            # 别名(esc/escape)统一落成 `, 但**不能盖掉**真正的 ` —— 校准窗口
            # 里两个都在, 后写的别名会把用户点的位置冲掉。
            clean.setdefault(name, value)
        else:
            clean[name] = value
    ox, oy = _coerce_offset({'x': offset[0], 'y': offset[1]}) if offset is not None else load_offset()
    clean[OFFSET_KEY] = {'x': round(ox, 4), 'y': round(oy, 4)}
    paths = [keymap_path()]
    shared = shared_path()
    if shared and shared != paths[0]:
        paths.append(shared)
    written = 0
    for path in paths:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(clean, f, ensure_ascii=False, indent=4)
            written += 1
        except Exception as e:
            logger.error(f'手机投屏: 保存键位映射失败({path}, {e})')
    if not written:
        return False
    _cache['mtime'] = None
    _cache['map'] = None
    _cache['offset'] = (ox, oy)
    logger.info(f'手机投屏: 键位映射已保存 -> {paths[0]} '
                f'({len(clean) - 1} 个键, 偏移 {ox:+.3f}/{oy:+.3f})')
    return True


def describe() -> str:
    """一行给人看的状态, 用日志里。"""
    mapping = load()
    # 从 CALIBRATION_KEYS 取, 别再手写一份 —— 以前漏加新键, 日志里就看不到它。
    keys = [key for key, _ in CALIBRATION_KEYS if key in mapping]
    return f'{len(keys)} 个键已映射: {" ".join(sorted(keys))}'


def is_calibrated() -> bool:
    """用户点过校准没有(只有默认的返回键不算)。"""
    _, user = _read_file()
    return bool(user)
