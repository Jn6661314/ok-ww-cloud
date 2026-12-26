"""探索（大世界跑图）的离线地基。

四块互不依赖 ok-script 运行时的纯逻辑：

* :mod:`hud_layout` —— 游戏 HUD 在任意客户区尺寸下的像素位置（1600x900 参考布局 + 统一缩放）。
* :mod:`coordinate` —— 左下角坐标读数：切图、CTC 解码、文本解析。
* :mod:`calibration` —— 游戏世界坐标 <-> 库街区地图像素的线性校准（含最小二乘求解）。
* :mod:`kuro_map_data` —— 库街区公开地图接口的点位抓取与本地缓存。
* :mod:`game_map` —— 库街区点位 -> 游戏大地图点击像素（P1，实机验证过的换算）。
* :mod:`map_click` —— 开图 / 钉缩放 / 定位箭头 / 平移 / 点击的执行层（P2，实机验收）。
* :mod:`teleport` —— 信标（传送锚点）数据与「最近信标」（P3-③）。
* :mod:`route` —— 「走过去还是先传送到信标再走」的路线规划与执行（P3-④）。

P0 只做「读数」和「数据」，不碰游戏输入、不注册任务，任何一步失败都不影响现有功能。
P1 补上「知道坐标怎么落到大地图哪个像素」，同样不注册任务。
P2 补上「在真实缩放与视口下把这个像素点准」，仍然不注册任务。
P3 补上「传送到信标」与「按总路长挑信标」，同样不注册任务。
"""

from .hud_layout import (
    Box,
    CTC_HEIGHT,
    CTC_WIDTH,
    COORDINATE_READOUT,
    MINIMAP,
    REFERENCE_HEIGHT,
    REFERENCE_WIDTH,
    Layout,
    ctc_strip_width,
    layout_for,
)
from .coordinate import (
    CoordinateLine,
    CoordinateReader,
    CtcResult,
    decode_ctc,
    parse_coordinate_line,
    parse_coordinate_triple,
    prepare_ctc_input,
)
from .calibration import LinearCalibration, Sample, solve as solve_calibration
from .kuro_map_data import (
    Point,
    default_cache_dir,
    fetch as fetch_kuro_map,
    filter_points,
    load_meta,
    load_points,
    load_region_names,
)
from .game_map import (
    KURO_PER_GAME_UNIT,
    REFERENCE_PIXELS_PER_UNIT,
    REFERENCE_SIZE,
    MapView,
    game_to_kuro,
    kuro_to_game,
    scaled_scale,
    solve_scale,
)
from .teleport import (
    BEACON_NAMES,
    Beacon,
    dedupe,
    load_beacons,
    nearest,
    nearest_beacon,
    parse_layer,
    probe_cache_dirs,
)
from .route import (
    LANDING_TOLERANCE,
    TELEPORT_GAIN,
    WALK_THRESHOLD,
    RoutePlan,
    RouteResult,
    go as go_route,
    pick_point,
    plan_route,
    run_route,
    search_points,
)

try:  # 取点执行层要 cv2；缺了只少 P2 能力，不影响 P0/P1
    from .map_click import (
        COORD_READOUT_BOX,
        MAX_IN_PIXELS_PER_UNIT,
        MAX_OUT_PIXELS_PER_UNIT,
        PANEL_TITLE_BOX,
        SAFE_BOX,
        ZOOM_HANDLE_BOTTOM,
        ZOOM_HANDLE_TOP,
        MapClickResult,
        MapClicker,
        find_player_arrow,
        find_zoom_handle,
        in_safe_box,
        name_matches,
        normalize_name,
        pan_to_reach,
        pixels_per_unit_from_handle,
        read_coordinate,
    )
except Exception:  # pragma: no cover - 环境缺 cv2 时静默降级
    COORD_READOUT_BOX = None
    MAX_IN_PIXELS_PER_UNIT = None
    MAX_OUT_PIXELS_PER_UNIT = None
    PANEL_TITLE_BOX = None
    SAFE_BOX = None
    ZOOM_HANDLE_BOTTOM = None
    ZOOM_HANDLE_TOP = None
    MapClickResult = None
    MapClicker = None
    find_player_arrow = None
    find_zoom_handle = None
    in_safe_box = None
    name_matches = None
    normalize_name = None
    pan_to_reach = None
    pixels_per_unit_from_handle = None

__all__ = [
    'Box',
    'CTC_HEIGHT',
    'CTC_WIDTH',
    'COORDINATE_READOUT',
    'MINIMAP',
    'REFERENCE_HEIGHT',
    'REFERENCE_WIDTH',
    'Layout',
    'ctc_strip_width',
    'layout_for',
    'CoordinateLine',
    'CoordinateReader',
    'CtcResult',
    'decode_ctc',
    'parse_coordinate_line',
    'parse_coordinate_triple',
    'prepare_ctc_input',
    'LinearCalibration',
    'Sample',
    'solve_calibration',
    'Point',
    'default_cache_dir',
    'fetch_kuro_map',
    'filter_points',
    'load_meta',
    'load_points',
    'load_region_names',
    'KURO_PER_GAME_UNIT',
    'REFERENCE_PIXELS_PER_UNIT',
    'REFERENCE_SIZE',
    'MapView',
    'game_to_kuro',
    'kuro_to_game',
    'scaled_scale',
    'solve_scale',
    'BEACON_NAMES',
    'Beacon',
    'dedupe',
    'load_beacons',
    'nearest',
    'nearest_beacon',
    'parse_layer',
    'probe_cache_dirs',
    'LANDING_TOLERANCE',
    'TELEPORT_GAIN',
    'WALK_THRESHOLD',
    'RoutePlan',
    'RouteResult',
    'go_route',
    'pick_point',
    'plan_route',
    'run_route',
    'search_points',
    'MAX_OUT_PIXELS_PER_UNIT',
    'MAX_IN_PIXELS_PER_UNIT',
    'COORD_READOUT_BOX',
    'PANEL_TITLE_BOX',
    'SAFE_BOX',
    'ZOOM_HANDLE_BOTTOM',
    'ZOOM_HANDLE_TOP',
    'pixels_per_unit_from_handle',
    'MapClickResult',
    'MapClicker',
    'find_player_arrow',
    'find_zoom_handle',
    'in_safe_box',
    'name_matches',
    'normalize_name',
    'pan_to_reach',
    'read_coordinate',
]
