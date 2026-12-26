"""探索（大世界跑图）的离线地基。

四块互不依赖 ok-script 运行时的纯逻辑：

* :mod:`hud_layout` —— 游戏 HUD 在任意客户区尺寸下的像素位置（1600x900 参考布局 + 统一缩放）。
* :mod:`coordinate` —— 左下角坐标读数：切图、CTC 解码、文本解析。
* :mod:`calibration` —— 游戏世界坐标 <-> 库街区地图像素的线性校准（含最小二乘求解）。
* :mod:`kuro_map_data` —— 库街区公开地图接口的点位抓取与本地缓存。
* :mod:`game_map` —— 库街区点位 -> 游戏大地图点击像素（P1，实机验证过的换算）。

P0 只做「读数」和「数据」，不碰游戏输入、不注册任务，任何一步失败都不影响现有功能。
P1 补上「知道坐标怎么落到大地图哪个像素」，同样不注册任务。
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
]
