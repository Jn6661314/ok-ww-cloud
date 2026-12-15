"""手机投屏(NectarLink)支持: 下载入口 + 投屏窗口识别 + 画面自适应。

用户想把手机画面投到 PC 上驱动鸣潮, 取代模拟器。NectarLink 的桌面端会把
手机画面开成一个独立窗口(标题 "<设备名> · NectarLink"), 并把鼠标点击按
**屏幕比例**转发到手机 —— 因此只要把这个窗口当普通 Windows 窗口抓屏 + 点击,
就能操作手机, 且坐标自动适配缩放/黑边/横竖屏。

本模块提供:
  * ANDROID_MIRROR_APK_URL: 手机端(Android APK)下载地址(网盘分享)。
  * open_android_mirror_apk(): 打开下载地址, 给配置界面的下载按钮用。
  * is_nectarlink_window(title): 判断某个窗口标题是不是 NectarLink 投屏窗口。
  * detect_picture_rect(frame): 在一帧投屏画面里认出「手机画面区」(去掉工具条
    和黑边), 返回它在帧里的矩形。
  * normalize_picture_size(size): 把画面区归一化到模板原生的高度。

画面为什么需要单独处理
----------------------
NectarLink 投屏窗口的客户区里并不只有手机画面:

  1. 顶部或底部有一条工具条(源码 MirrorWindow.qml 的 ``strip`` 属性, 高度
     52 或 96, 底色 ``#121212``);
  2. 手机画面按 ``KeepAspectRatio`` 居中摆放(VideoView.pictureRect), 窗口
     比例和手机比例不一致时四周会出现纯黑边;
  3. 用户拖动窗口时, NectarLink 会在 250ms 后把窗口改回手机比例, 但改回
     之前画面是拉伸变形的。

直接抓整个客户区, 拿到的帧比例既不是 16:9 也不是手机比例, 识图和坐标换算
都会偏。这里把手机画面区从窗口里认出来, 单独裁出来用。
"""

import re
import webbrowser

import cv2
import numpy as np

# 手机端 APK 的下载地址(网盘分享, 含提取码)。
ANDROID_MIRROR_APK_URL = 'https://pan.baidu.com/s/13Y-rkKtfp7EQHd4SJwdzDA?pwd=Jn66'

# NectarLink 桌面端投屏窗口标题: "<设备名> · NectarLink"
# (见 nectarlink desktop/app/qml/MirrorWindow.qml 的 title 属性)
NECTARLINK_WINDOW_PATTERN = re.compile(r'\S.*\s+·\s+NectarLink$')

# ---------------------------------------------------------------------------
# 画面区识别与归一化的参数
# ---------------------------------------------------------------------------

# NectarLink 窗口底色是纯黑(灰度 0), 工具条底色是 #121212(灰度 18)。
# 用 12 把"纯黑"(黑边) 和"工具条底色"分开。
DARK_GRAY = 12

# 工具条底色所在的灰度区间(工具条上有图标, 所以看的是整行的中位数)。
STRIP_GRAY_MIN = 10
STRIP_GRAY_MAX = 32

# 工具条高度候选(px)。见 MirrorWindow.qml:
#   readonly property real strip: Preferences.mirrorToolbarOutside && !Preferences.hideMirrorToolbar
#       ? (!info.app && !navPill.besideToolbar ? 96 : 52) : 0
STRIP_SIZES = (52, 96)

# 实际高度允许的偏差(窗口缩放 / DPI 会带来几个像素的出入)。
STRIP_TOLERANCE = 8

# 一行被判为"内容行"所需的最低非黑像素占比。
CONTENT_ROW_RATIO = 0.02

# 画面归一化后的目标高度: 模板资源是 1920x1080 标注的, 帧高正好 1080 时
# 模板按 1:1 使用(最清晰); 而且帧尺寸恒定, 窗口尺寸变化时框架不用反复
# 重载全部模板。
NORMALIZED_HEIGHT = 1080


def open_android_mirror_apk():
    """打开手机端 APK 的下载页面; 返回是否成功打开。

    供配置界面的「下载手机端」按钮调用。放在 src 下是为了让 config.py
    只做声明, 不写业务逻辑。
    """
    try:
        webbrowser.open(ANDROID_MIRROR_APK_URL)
        return True
    except Exception:
        return False


def is_nectarlink_window(title) -> bool:
    """窗口标题是否是 NectarLink 手机投屏窗口。"""
    if not title:
        return False
    return bool(NECTARLINK_WINDOW_PATTERN.search(str(title).strip()))


# ---------------------------------------------------------------------------
# 画面区识别
# ---------------------------------------------------------------------------


def to_gray(frame):
    """把一帧画面转成灰度图(BGR / BGRA / 灰度 都接受)。"""
    if frame is None:
        return None
    array = np.asarray(frame)
    if array.ndim == 2:
        return array
    if array.shape[2] == 4:
        array = array[:, :, :3]
    return cv2.cvtColor(array, cv2.COLOR_BGR2GRAY)


def longest_run(flags, max_gap=0):
    """在一串布尔值里找最长的一段 True。

    ``max_gap`` 允许两段 True 之间隔着少量 False 也算作同一段(画面里偶尔
    有一两行纯黑不该把画面切成两半)。

    Returns:
        (start, end) 半开区间; 全是 False 时返回 None。
    """
    indexes = np.flatnonzero(flags)
    if indexes.size == 0:
        return None
    best = (int(indexes[0]), int(indexes[0]) + 1)
    start = prev = int(indexes[0])
    for value in indexes[1:]:
        value = int(value)
        if value - prev > max_gap + 1:
            if prev + 1 - start > best[1] - best[0]:
                best = (start, prev + 1)
            start = value
        prev = value
    if prev + 1 - start > best[1] - best[0]:
        best = (start, prev + 1)
    return best


def detect_strip_rows(gray, strip_sizes=STRIP_SIZES, tolerance=STRIP_TOLERANCE):
    """认出 NectarLink 工具条占据的行区间。

    工具条是整条纯 ``#121212`` 的矩形(上面可能浮着几个图标), 所以每一行的
    **灰度中位数**都稳定在 18 附近; 而画面里的暗行中位数会波动。

    Returns:
        (top, bottom) 半开行区间; 没找到工具条时返回 None。
    """
    if gray is None or gray.shape[0] < 16:
        return None
    medians = np.median(gray, axis=1)
    is_strip = (medians >= STRIP_GRAY_MIN) & (medians <= STRIP_GRAY_MAX)

    def _match(length):
        for size in strip_sizes:
            if abs(length - size) <= tolerance:
                return size
        return None

    # 顶部: 从第一行开始的连续工具条行
    top_length = 0
    while top_length < is_strip.shape[0] and is_strip[top_length]:
        top_length += 1
    # 底部: 从最后一行往上的连续工具条行
    bottom_length = 0
    while (bottom_length < is_strip.shape[0]
           and is_strip[is_strip.shape[0] - 1 - bottom_length]):
        bottom_length += 1

    candidates = []
    if _match(top_length) is not None:
        candidates.append((0, top_length))
    if _match(bottom_length) is not None:
        candidates.append((is_strip.shape[0] - bottom_length, is_strip.shape[0]))
    if not candidates:
        return None
    # 工具条一定在边缘, 两边都匹配时取更长的那个(更可能是工具条而不是暗画面)。
    candidates.sort(key=lambda item: item[1] - item[0], reverse=True)
    top, bottom = candidates[0]
    # 稳定性检查: 整块的中位数应该几乎不变(纯色底)。
    block = medians[top:bottom]
    if block.size and float(np.std(block)) > 1.5:
        return None
    return top, bottom


def detect_content_bbox(gray, dark=DARK_GRAY, min_ratio=CONTENT_ROW_RATIO, max_gap=3):
    """在灰度图里找"有内容"的区域(去掉纯黑的黑边)。

    Returns:
        (x, y, w, h); 整张图都是黑的时候返回 None。
    """
    if gray is None or gray.size == 0:
        return None
    return bbox_from_mask(gray > dark, min_ratio=min_ratio, max_gap=max_gap)


def bbox_from_mask(content, min_ratio=CONTENT_ROW_RATIO, max_gap=3):
    """在内容掩码里找包围盒。

    Args:
        content: 布尔数组, True 表示"这一像素有内容"。
        min_ratio: 一行/一列被判为"有内容"所需的最低占比。
        max_gap: 允许两段有内容的行之间隔着少量空白仍算作同一段。

    Returns:
        (x, y, w, h); 没有内容时返回 None。
    """
    if content is None or content.size == 0:
        return None
    height, width = content.shape[:2]
    rows = longest_run(content.mean(axis=1) > min_ratio, max_gap=max_gap)
    if rows is None:
        return None
    top, bottom = rows
    band = content[top:bottom]
    cols = longest_run(band.mean(axis=0) > min_ratio, max_gap=max_gap)
    if cols is None:
        left, right = 0, width
    else:
        left, right = cols
    return int(left), int(top), int(right - left), int(bottom - top)


def detect_picture_rect(frame, strip_sizes=STRIP_SIZES, prefer_content=True):
    """在一帧投屏窗口画面里找出「手机画面区」。

    投屏 UI 会改版(工具条颜色/高度、黑边宽度、新增按钮), 硬编码 #121212 /
    52 / 96 的旧规则一变就失效。这里优先用内容特征定位(不认具体 UI), 认不
    出来再回退到旧的工具条+黑边规则。

    Args:
        prefer_content: 先试内容定位; False 时直接用旧规则(便于对照/排障)。

    Returns:
        (x, y, w, h) —— 相对 frame 左上角; 认不出来时返回 None。
    """
    if prefer_content:
        rect = locate_picture_rect(frame)
        if rect is not None:
            height, width = frame.shape[:2]
            x, y, w, h = rect
            # 太小的一块(例如某个按钮)不算画面区。
            if w >= width * 0.25 and h >= height * 0.25:
                return rect
    return detect_picture_rect_legacy(frame, strip_sizes=strip_sizes)


def detect_picture_rect_legacy(frame, strip_sizes=STRIP_SIZES):
    """旧规则: 靠 NectarLink 工具条(#121212, 52/96px)+纯黑边定位。

    保留作兜底与对照。UI 改版后可能失效, 新逻辑见 detect_picture_rect。
    """
    gray = to_gray(frame)
    if gray is None or gray.size == 0:
        return None
    height, width = gray.shape[:2]

    strip = detect_strip_rows(gray, strip_sizes=strip_sizes)
    content = gray > DARK_GRAY
    if strip is not None:
        # 工具条本身也是"非黑", 先把它从内容掩码里剔掉, 否则包围盒会把它
        # 当成画面的一部分。
        content[strip[0]:strip[1]] = False

    bbox = bbox_from_mask(content)
    if bbox is None:
        # 整块都是黑的(刚打开投屏还没出画面): 只能退回到去掉工具条后的区域。
        if strip is None:
            return None
        return 0, int(strip[0]), int(width), int(strip[1] - strip[0])
    return bbox


# ---------------------------------------------------------------------------
# 分辨率归一化
# ---------------------------------------------------------------------------


def normalize_picture_size(size, target_height=NORMALIZED_HEIGHT):
    """把画面区的尺寸归一化到 ``target_height`` 高(等比, 不变形)。

    归一化的两个好处:
      * 模板资源是 1920x1080 标注的, 帧高正好 1080 时模板按 1:1 使用,
        匹配最准(不然框架会把模板缩放/放大, 清晰度打折);
      * 帧尺寸恒定, 窗口被拖动时框架不会反复重载全部模板资源。

    Returns:
        (width, height); 输入非法时原样返回。
    """
    width, height = int(size[0]), int(size[1])
    if width <= 0 or height <= 0 or target_height <= 0:
        return width, height
    scale = target_height / height
    return max(1, round(width * scale)), int(target_height)


def normalized_frame_size(frame_size, target_height=NORMALIZED_HEIGHT):
    """``normalize_picture_size`` 的别名, 语义更贴近调用点。"""
    return normalize_picture_size(frame_size, target_height=target_height)


# ---------------------------------------------------------------------------
# 全屏优先的内容定位
# ---------------------------------------------------------------------------
#
# 背景: NectarLink 投屏窗口的 UI 会改版 —— 工具条从 52px 变 96px、底色换色、
# 增加侧边栏、黑边宽度变化... 旧规则(detect_picture_rect_legacy)依赖具体的
# 工具条颜色和高度, 一变就认不出画面区, 识图和点击随之整体偏移。
#
# 新思路(与投屏 UI 解耦):
#   1. 拿到一张"完整画面"(优先整屏截图 grab_full_screen, 或调用方传进来的
#      完整窗口帧);
#   2. 手机画面是里面**最大的、宽高比接近手机(约 2.16 横屏 / 0.46 竖屏)的
#      一块连续内容**, 用连通域找它, 完全不看工具条颜色/高度;
#   3. 再把这块"整屏坐标"换算回窗口客户区坐标, 供抓屏适配器裁剪。
#
# 这样即使 NectarLink 把工具条挪位置、换配色、加按钮, 只要手机上还在显示
# 画面, 就仍能用内容定位到它。

# 手机常见宽高比: 横屏 20:9≈2.22 / 19.5:9≈2.17 / 16:9≈1.78; 竖屏取倒数。
# 用一个较宽的区间覆盖, 再由"最大连通域"这一条把工具条/小图标排除掉。
PHONE_ASPECT_LANDSCAPE = 2.16
PHONE_ASPECT_PORTRAIT = 1.0 / PHONE_ASPECT_LANDSCAPE
# 容差不能再放大: 0.5 时整个客户区(2560x1494, 比例 1.714)也会被当成"手机
# 画面", 帧被纵向拉伸 1.3 倍, 识图退化、点击整体下移(实机 2026-12-15
# 刷4C 就是这样点到 (0.699,0.824) 而不是 (0.676,0.681))。
ASPECT_TOLERANCE = 0.25

# 画面区至少占整幅的多少, 才当成"手机画面"(排除窗口里的小控件)。
MIN_PICTURE_AREA_RATIO = 0.25

# 边缘工具条: 亮度低且几乎无变化的一段连续行/列。不认具体颜色值。
EDGE_DARK_MAX = 48
EDGE_FLAT_STD = 8
EDGE_MIN_BAND = 24
# 投屏窗口最大化后上下黑边各约 171px(客户区 1494 高), 原来只裁 150px
# 根本裁不到画面, 于是整条黑边留在帧里把比例带偏。
EDGE_MAX_BAND = 300

# 黑边(letterbox)识别: 整行/整列里 >=BAR_DARK_COVER 的像素都接近纯黑,
# 就认为是黑边。NectarLink 的手机画面永远是"上下黑边包着画面", 比靠内容
# 连通域猜要稳得多。
BAR_DARK_MAX = 10
BAR_DARK_COVER = 0.9


def grab_full_screen(grab=None):
    """截整个虚拟屏幕, 返回 ``(bgr, origin_x, origin_y)``。

    ``origin`` 是虚拟屏幕左上角在 Windows 屏幕坐标系里的位置: 单显示器通常
    (0, 0), 多显示器且主屏不在左上角时可能为负。抓屏热路径不用它(每帧截全屏
    太慢), 只在首次定位 / 定位失败兜底 / 标定时调用一次。

    Args:
        grab: 可注入的截图函数(返回 RGB 的 PIL.Image 或 ndarray), 便于离线测试。
    """
    if grab is None:
        from PIL import ImageGrab
        image = ImageGrab.grab(all_screens=True)
        rgb = np.asarray(image)
    else:
        rgb = grab()
        rgb = rgb if isinstance(rgb, np.ndarray) else np.asarray(rgb)
    if rgb.ndim == 3 and rgb.shape[2] == 4:
        rgb = rgb[:, :, :3]
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR) if rgb.ndim == 3 else rgb
    try:
        import win32api
        import win32con
        origin_x = int(win32api.GetSystemMetrics(
            getattr(win32con, 'SM_XVIRTUALSCREEN', 76)))
        origin_y = int(win32api.GetSystemMetrics(
            getattr(win32con, 'SM_YVIRTUALSCREEN', 77)))
    except Exception:
        origin_x, origin_y = 0, 0
    return bgr, origin_x, origin_y


def _trim_uniform_edges(gray, rect, dark_max=EDGE_DARK_MAX, flat_std=EDGE_FLAT_STD,
                        min_band=EDGE_MIN_BAND, max_band=EDGE_MAX_BAND):
    """裁掉画面区上下边缘"近纯色的暗带"(工具条), 不认具体颜色值。

    只裁两段: 连续 >= min_band 行、灰度均值 <= dark_max 且标准差 <= flat_std
    的暗带。裁完若宽高比离手机比例更远则放弃(避免把暗色游戏场景切掉)。
    """
    x, y, w, h = rect
    if w <= 0 or h <= 0:
        return rect

    def is_flat_dark(row):
        strip = gray[row, x:x + w]
        return float(strip.mean()) <= dark_max and float(strip.std()) <= flat_std

    top = y
    limit = min(y + h, y + max_band)
    while top < limit and is_flat_dark(top):
        top += 1
    if 0 < top - y < min_band:
        top = y

    bottom = y + h
    limit = max(y, y + h - max_band)
    while bottom > limit and is_flat_dark(bottom - 1):
        bottom -= 1
    if 0 < (y + h) - bottom < min_band:
        bottom = y + h

    if bottom <= top:
        return rect
    target = PHONE_ASPECT_LANDSCAPE if w >= h else PHONE_ASPECT_PORTRAIT
    old_ratio = w / float(max(1, h))
    new_ratio = w / float(max(1, bottom - top))
    if abs(new_ratio - target) < abs(old_ratio - target):
        return (x, top, w, bottom - top)
    return rect


def locate_picture_rect_by_bars(frame, dark_max=BAR_DARK_MAX, cover=BAR_DARK_COVER,
                                min_ratio=MIN_PICTURE_AREA_RATIO):
    """按"上下/左右纯黑边"直接切出手机画面区。

    NectarLink 桌面端的手机画面永远嵌在纯黑背景里(实机 2026-12-15:
    客户区 2560x1494, 画面区 (0,171,2560,1152), 上下各 171px 纯黑)。
    比"按内容找最大连通域"稳: 游戏里大片的暗色场景不会让结果跑偏,
    窗口没最大化/换了分辨率也能自适应。

    Returns:
        (x, y, w, h) 相对传入帧; 没有明显黑边或结果不像手机比例时返回 None。
    """
    gray = to_gray(frame)
    if gray is None or gray.size == 0:
        return None
    height, width = gray.shape[:2]
    if height < 32 or width < 32:
        return None
    dark = gray <= dark_max
    rows = dark.mean(axis=1)
    cols = dark.mean(axis=0)
    top = 0
    while top < height and rows[top] >= cover:
        top += 1
    bottom = height
    while bottom > top and rows[bottom - 1] >= cover:
        bottom -= 1
    left = 0
    while left < width and cols[left] >= cover:
        left += 1
    right = width
    while right > left and cols[right - 1] >= cover:
        right -= 1
    w, h = right - left, bottom - top
    if w < width * min_ratio or h < height * min_ratio:
        return None
    if (top == 0 and bottom == height and left == 0 and right == width):
        return None  # 整幅都不是黑边包着的, 交给内容定位
    ratio = w / float(max(1, h))
    nearest = min(abs(ratio - a) for a in (PHONE_ASPECT_LANDSCAPE, PHONE_ASPECT_PORTRAIT))
    if nearest > ASPECT_TOLERANCE:
        return None
    return (int(left), int(top), int(w), int(h))


def locate_picture_rect(frame, aspects=None, aspect_tolerance=ASPECT_TOLERANCE,
                        min_area_ratio=MIN_PICTURE_AREA_RATIO, trim_edges=True):
    """按"内容"在一幅完整画面里定位手机画面区, 与投屏 UI 样式解耦。

    流程: 非黑掩码 -> 形态学闭运算(把画面内部暗区连起来) -> 连通域 -> 选
    面积够大且宽高比接近手机的那一块 -> 裁掉边缘工具条暗带。

    Args:
        frame: 完整画面(BGR/BGRA/灰度均可), 可以是整屏截图或完整窗口帧。
        aspects: 目标宽高比序列, 默认横屏+竖屏。
        aspect_tolerance: 宽高比容差。
        min_area_ratio: 连通域占整幅的最小面积比。
        trim_edges: 是否裁掉边缘暗色工具条带。

    Returns:
        (x, y, w, h); 找不到返回 None。坐标相对传入的 frame。
    """
    gray = to_gray(frame)
    if gray is None or gray.size == 0:
        return None
    height, width = gray.shape[:2]
    if height < 32 or width < 32:
        return None
    if aspects is None:
        aspects = (PHONE_ASPECT_LANDSCAPE, PHONE_ASPECT_PORTRAIT)

    mask = (gray > DARK_GRAY).astype(np.uint8)
    if not mask.any():
        return None
    # 闭运算核随画面尺寸缩放: 把游戏画面里成片的暗区(阴影/夜景)连成一块,
    # 又不至于把相邻的小控件粘上来。
    kernel_size = max(9, min(height, width) // 40)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (kernel_size, kernel_size))
    closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

    count, _labels, stats, _centers = cv2.connectedComponentsWithStats(closed, 8)
    min_area = max(1.0, min_area_ratio * width * height)
    best = None
    best_area = 0.0
    for i in range(1, count):
        x, y, w, h, area = stats[i]
        if area < min_area or w <= 0 or h <= 0:
            continue
        ratio = w / float(h)
        if min(abs(ratio - a) for a in aspects) > aspect_tolerance:
            continue
        # 宽高比优先、面积次之: 越接近手机比例、越大的连通域胜出。
        score = area * (1.0 / (1.0 + min(abs(ratio - a) for a in aspects)))
        if score > best_area:
            best_area = score
            best = (int(x), int(y), int(w), int(h))
    if best is None:
        return None
    return _trim_uniform_edges(gray, best) if trim_edges else best


def locate_picture_rect_on_screen(window_rect=None, grab=None, **kwargs):
    """先截全屏, 再在全屏图里定位手机画面区(屏幕绝对坐标)。

    Args:
        window_rect: 可选 (x, y, w, h) 屏幕坐标; 给了就把搜索限制在投屏窗口
            内, 避免选中桌面上别的大块内容(如配置窗口)。
        grab: 可注入的截图函数, 便于离线测试。
        **kwargs: 透传给 locate_picture_rect。

    Returns:
        ``(rect, origin)``: rect 是屏幕绝对坐标的 (x, y, w, h) 或 None;
        origin 是截屏图在屏幕坐标系的左上角偏移。
    """
    full, origin_x, origin_y = grab_full_screen(grab=grab)
    search = full
    off_x = off_y = 0
    if window_rect is not None:
        wx, wy, ww, wh = (int(v) for v in window_rect)
        sx, sy = wx - origin_x, wy - origin_y
        sx, sy = max(0, sx), max(0, sy)
        ex = min(full.shape[1], sx + ww)
        ey = min(full.shape[0], sy + wh)
        if ex <= sx or ey <= sy:
            return None, (origin_x, origin_y)
        search = full[sy:ey, sx:ex]
        off_x, off_y = sx, sy
    rect = locate_picture_rect(search, **kwargs)
    if rect is None:
        return None, (origin_x, origin_y)
    return (rect[0] + off_x, rect[1] + off_y, rect[2], rect[3]), (origin_x, origin_y)


def screen_rect_to_client_rect(screen_rect, client_x, client_y, scale=1.0):
    """把屏幕绝对坐标的画面区换算成窗口客户区帧坐标。

    Args:
        screen_rect: (x, y, w, h) 屏幕绝对坐标。
        client_x, client_y: 客户区左上角在屏幕坐标系的位置(HwndWindow.x/y)。
        scale: 客户区物理像素到抓屏帧像素的比例(通常 1.0, 高 DPI 时按实际)。

    Returns:
        (x, y, w, h) 相对客户区左上角, 可直接作为 picture_rect 用。
    """
    x, y, w, h = screen_rect
    return (int(round((x - client_x) * scale)),
            int(round((y - client_y) * scale)),
            int(round(w * scale)),
            int(round(h * scale)))


def locate_picture_rect_smart(frame, window=None, prefer_full_screen=False,
                              grab=None, logger=None):
    """画面区定位总入口: 先(可选)截全屏定位, 再按客户区帧内容定位, 最后旧规则。

    三层兜底, 任一层拿到合理结果就返回:

      1. ``prefer_full_screen=True`` 时先截整屏, 在投屏窗口范围内按内容定位,
         再换算回客户区坐标。适合首次连接 / UI 改版后重新标定, 但较慢(一次
         全屏截图), 故默认关闭, 由调用方只在重定位时开启。
      2. 对调用方传进来的完整客户区帧按内容定位(不认工具条颜色/高度)。
      3. 旧的工具条+黑边规则。

    Args:
        frame: 完整客户区帧(BGR), 用于第 2/3 层。
        window: 可选 HwndWindow, 提供 x/y(客户区屏幕坐标)与 width/height。
        prefer_full_screen: 是否先试第 1 层全屏截图定位。
        grab: 可注入的截图函数(测试用)。
        logger: 可选 logger, 用于记录走了哪一层。

    Returns:
        (x, y, w, h) 相对客户区帧左上角; 都失败返回 None。
    """
    def _log(msg):
        if logger is not None:
            try:
                logger.info(msg)
            except Exception:
                pass

    height, width = frame.shape[:2]

    def acceptable(rect):
        if rect is None:
            return False
        x, y, w, h = rect
        if not (w >= width * 0.25 and h >= height * 0.25
                and x >= -2 and y >= -2
                and x + w <= width + 2 and y + h <= height + 2):
            return False
        # 比例必须真的像手机: 整块客户区(1.714)绝不能当画面区, 否则帧被拉伸、
        # 点击整体偏移(见 ASPECT_TOLERANCE 注释)。
        ratio = w / float(max(1, h))
        nearest = min(abs(ratio - a)
                      for a in (PHONE_ASPECT_LANDSCAPE, PHONE_ASPECT_PORTRAIT))
        return nearest <= ASPECT_TOLERANCE

    # 第 1 层: 截全屏 -> 在窗口范围内定位 -> 换算回客户区。
    if prefer_full_screen:
        try:
            window_rect = None
            client_x = client_y = 0
            if window is not None:
                client_x = int(getattr(window, 'x', 0) or 0)
                client_y = int(getattr(window, 'y', 0) or 0)
                window_rect = (client_x, client_y,
                               int(getattr(window, 'width', 0) or width),
                               int(getattr(window, 'height', 0) or height))
            screen_rect, _origin = locate_picture_rect_on_screen(
                window_rect=window_rect, grab=grab)
            if screen_rect is not None:
                rect = screen_rect_to_client_rect(screen_rect, client_x, client_y)
                if acceptable(rect):
                    _log(f'投屏画面区(全屏定位): {rect} 客户区 {width}x{height}')
                    return rect
        except Exception as e:
            _log(f'投屏画面区: 全屏定位失败, 回退内容定位({e})')

    # 第 1 层半: 直接按上下黑边切。投屏窗口无论最大化与否都适用, 也最快。
    rect = locate_picture_rect_by_bars(frame)
    if acceptable(rect):
        _log(f'投屏画面区(黑边定位): {rect} 客户区 {width}x{height}')
        return rect

    # 第 2 层: 客户区帧内容定位。
    rect = locate_picture_rect(frame)
    if acceptable(rect):
        _log(f'投屏画面区(内容定位): {rect} 客户区 {width}x{height}')
        return rect

    # 第 3 层: 旧工具条规则。
    rect = detect_picture_rect_legacy(frame)
    if acceptable(rect):
        _log(f'投屏画面区(旧规则兜底): {rect} 客户区 {width}x{height}')
        return rect
    return None
