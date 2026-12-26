"""手机投屏(NectarLink)抓屏适配层。

NectarLink 投屏窗口的客户区里混着它自己的工具条和黑边, 直接抓整个客户区
拿到的帧比例既不是 16:9 也不是手机比例, 识图和坐标换算都会整体偏移。

这里用一个包装器把真正的抓屏方法包起来:
  * 认出「手机画面区」(去掉工具条和黑边), 只留手机画面;
  * 把画面等比归一化到模板原生高度(1080), 帧尺寸恒定 -> 窗口被拖动时框架
    不用反复重载全部模板资源;
  * 点击坐标跟着换算: 帧坐标 -> 画面区像素 -> 客户区坐标 -> 屏幕绝对坐标。
"""

import threading
import time

import cv2

from ok.device.capture_methods.base import BaseWindowsCaptureMethod
from ok.util.logger import Logger

from src.phone_mirror import (NORMALIZED_HEIGHT, detect_picture_rect,
                              locate_picture_rect_smart, normalize_picture_size)

logger = Logger.get_logger(__name__)

# 归一化尺寸的滞后阈值(px)。投屏窗口在 WGC 重建/客户区微调时, 画面区宽度
# 会在 2412~2417 之间一帧一变; 归一化宽度跟着变会让框架的 FeatureSet 认为
# "分辨率变了", 每帧清空全部模板特征 —— 头像/指南图标随之识别不到, 点击也
# 会跟着漂。这个差值远小于真实横竖屏切换, 用滞后锁住首个稳定尺寸即可。
NORMALIZED_WIDTH_HYSTERESIS = 24

# 画面区认不出来时, 隔多久再试一次(秒)。投屏窗口刚打开/手机还没推画面时首帧
# 是全黑的, 定位必然失败; 此时绝不能把"失败"当成结论缓存住。
RECT_RETRY_SECONDS = 0.5

# 云游戏窗口(浏览器)顶部那条标题栏: Chromium 自己画的, 整条是浅灰底(实测
# 227), 上面只有标题文字和三个窗口按钮, 所以"整行平均亮度"远高于游戏画面,
# 认得出来; 行内 std 会被文字拉高, 不能用 std 判定。顶部最上面还有 1~2px 的
# 深色窗框, 先跳过。
CLOUD_TITLE_BAR_MAX = 80
CLOUD_TITLE_BAR_MIN = 8
CLOUD_TITLE_BAR_BRIGHT = 150
CLOUD_TITLE_BAR_FRAME = 60
CLOUD_TITLE_BAR_FRAME_MAX = 4


class PhoneMirrorCaptureMethod(BaseWindowsCaptureMethod):
    """投屏窗口抓屏: 裁到手机画面区 + 归一化分辨率 + 坐标换算。

    Args:
        inner: 真正的抓屏方法(WGC / BitBlt)。
        target_height: 归一化后的目标高度, 默认模板原生高度 1080。
    """

    def __init__(self, inner, target_height=NORMALIZED_HEIGHT, prefer_full_screen=True):
        self.inner = inner
        self.target_height = target_height
        # 单元测试用合成帧时必须关掉，否则会截到真实桌面而不是合成帧。
        self.prefer_full_screen = prefer_full_screen
        self._size = (0, 0)
        # 兜底的退出事件: 底层抓屏方法没带 exit_event 时用它, 否则框架的
        # get_frame() 会在 self.exit_event.is_set() 上炸掉。
        self._own_exit_event = threading.Event()
        # 手机画面区在客户区里的矩形 (x, y, w, h)
        self.picture_rect = None
        # 画面区只跟窗口尺寸有关, 尺寸没变就不用重新认
        self.rect_key = None
        # 归一化缩放系数(目标高 / 原高)
        self.scale = 1.0
        # 滞后锁定后的归一化尺寸; 一旦定下就不会被几像素的抖动推翻。
        self._stable_size = None
        # 投屏 UI 会改版(工具条颜色/高度/黑边都不固定)。首次定位(以及之后
        # 每次 UI 尺寸变化)时先试一次"截全屏再按内容定位", 认不出再退回对
        # 客户区帧的内容定位、最后是旧工具条规则。全屏截图较慢, 只在重定位
        # 时做一次, 稳态帧不走（构造函数参数 prefer_full_screen 控制）。
        # 全屏定位失败计数: 连续失败几次后暂时关掉, 避免每帧尺寸抖动都去截
        # 一次全屏(极慢)。窗口尺寸真正变化时会通过 rect_key 重新触发。
        self._fullscreen_fail_streak = 0
        self._fullscreen_disabled = False
        # 上一次尝试定位画面区的时间; 失败后按 RECT_RETRY_SECONDS 限频重试
        self._rect_retry_at = 0.0
        # 同一段"认不出"只打一条 warning, 避免每 0.5 秒刷屏
        self._rect_fail_logged = False
        # 云游戏(浏览器窗口): 画面区不用内容识别, 直接按几何算 ——
        # 帧 = 浏览器自己画的标题栏 + 网页, 网页宽 = 客户区宽,
        # 高度 = 宽 / 1.875(云·鸣潮手机端画面比例)。见 _cloud_picture_rect。
        self.cloud_window = False

    # ------------------------------------------------------------------
    # 代理: 框架会用到抓屏方法的这些接口
    # ------------------------------------------------------------------

    def __getattr__(self, item):
        # 只在常规查找失败时兜底代理到 inner(框架会访问各种实现细节,
        # 比如 WGC 的 get_capture_hwnd / start_or_stop)。
        inner = self.__dict__.get('inner')
        if inner is None:
            raise AttributeError(item)
        try:
            return getattr(inner, item)
        except AttributeError:
            raise AttributeError(item)

    @property
    def hwnd_window(self):
        return self.inner.hwnd_window

    @hwnd_window.setter
    def hwnd_window(self, hwnd_window):
        self.inner.hwnd_window = hwnd_window

    # v3.8.19 的 BaseWindowsCaptureMethod.get_frame() 会读 self._hwnd_window
    # 上报帧尺寸; 适配器没有这个属性时 __getattr__ 会去 inner 上找, 老抓屏类
    # 没有 _hwnd_window 就抛 AttributeError, 连带 width/height 都读不出来。
    @property
    def _hwnd_window(self):
        return getattr(self.inner, '_hwnd_window', None)

    @_hwnd_window.setter
    def _hwnd_window(self, value):
        try:
            self.inner._hwnd_window = value
        except Exception:
            pass

    @property
    def exit_event(self):
        event = getattr(self.inner, 'exit_event', None)
        return event if event is not None else self._own_exit_event

    @exit_event.setter
    def exit_event(self, value):
        try:
            self.inner.exit_event = value
        except Exception:
            pass

    def connected(self):
        return self.inner.connected()

    def clickable(self):
        return self.inner.clickable()

    def close(self):
        self.inner.close()

    def get_name(self):
        return f'{self.inner.get_name()}+投屏适配'

    # ------------------------------------------------------------------
    # 抓帧与画面适配
    # ------------------------------------------------------------------

    def do_get_frame(self):
        frame = self.inner.do_get_frame()
        if frame is None:
            return None
        return self.adapt_frame(frame)

    def do_get_frame_wait(self, timeout):
        getter = getattr(self.inner, 'do_get_frame_wait', None)
        frame = getter(timeout) if getter is not None else self.inner.do_get_frame()
        if frame is None:
            return None
        return self.adapt_frame(frame)

    def _cloud_picture_rect(self, frame):
        """云游戏窗口(浏览器)的画面区: 裁掉顶部那条浏览器自己画的标题栏。

        Chromium 的 --app 窗口标题栏是客户端装饰(hwnd style 里没有 WS_CAPTION),
        SetWindowLong 去不掉, 抓屏又必然带上它。它的特征很稳定: 整条浅灰底, 只有
        标题文字和窗口按钮, 整行平均亮度远高于下面的游戏画面。所以从顶部往下数
        "连续够亮的行"就是它(先跳过最上面 1~2px 深色窗框)。
        深色主题/认不出时返回 None, 交给常规内容识别。
        """
        height, width = frame.shape[:2]
        if height < 96 or width < 96:
            return None
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        limit = min(height, CLOUD_TITLE_BAR_MAX)
        i = 0
        while i < min(limit, CLOUD_TITLE_BAR_FRAME_MAX) and gray[i].mean() < CLOUD_TITLE_BAR_FRAME:
            i += 1
        start = i
        while i < limit and gray[i].mean() >= CLOUD_TITLE_BAR_BRIGHT:
            i += 1
        bar = i - start
        # 高度到上限还没结束 -> 那是一片亮画面(过场/白屏), 不是标题栏。
        if bar < CLOUD_TITLE_BAR_MIN or bar >= CLOUD_TITLE_BAR_MAX:
            return None
        if height - bar < height * 0.5:
            return None
        return (0, i, width, height - i)

    def _crop_and_normalize(self, frame, rect):
        """按画面区裁剪并归一化到目标高度(带尺寸滞后, 避免模板缓存被清)。"""
        x, y, w, h = rect
        picture = frame[y:y + h, x:x + w]
        target_width, target_height = normalize_picture_size((w, h), self.target_height)
        stable = self._stable_size
        if (stable is not None and stable[1] == target_height
                and abs(target_width - stable[0]) <= NORMALIZED_WIDTH_HYSTERESIS):
            target_width, target_height = stable
        else:
            self._stable_size = (target_width, target_height)
        if (target_width, target_height) != (w, h):
            interpolation = cv2.INTER_AREA if target_height < h else cv2.INTER_LINEAR
            picture = cv2.resize(picture, (target_width, target_height), interpolation=interpolation)
        self.scale = target_height / max(1, h)
        return picture

    @staticmethod
    def _rect_is_valid(rect, width, height):
        """画面区矩形必须落在整幅之内, 否则归一化/触点换算会整体错位。"""
        if rect is None:
            return False
        x, y, w, h = rect
        return (w > 0 and h > 0 and x >= 0 and y >= 0
                and x + w <= width and y + h <= height)

    def adapt_frame(self, frame):
        """裁到手机画面区并归一化分辨率。"""
        height, width = frame.shape[:2]
        key = (width, height)
        if self.cloud_window:
            # 云游戏(浏览器窗口): 帧 = 浏览器自己画的标题栏 + 网页。标题栏是
            # Chromium 的客户端装饰, 去不掉也认不出比例, 直接按"亮且没细节的
            # 顶部条"裁掉, 剩下的整块网页就是画面。
            rect = self._cloud_picture_rect(frame)
            if rect is not None:
                if rect != self.picture_rect:
                    logger.info(f'投屏画面区(云游戏窗口): 去掉顶部标题栏 {rect[1]}px, '
                                f'画面 {rect[2]}x{rect[3]} (客户区 {width}x{height})')
                self.picture_rect = rect
                self.rect_key = key
                return self._crop_and_normalize(frame, rect)
        # 认不出画面区时**不缓存失败**: NectarLink 窗口刚弹出来/手机还没开始推流
        # 时第一帧是全黑的, 定位当然失败; 如果此时把 rect_key 设成这帧尺寸,
        # 只要窗口大小不变就再也不会重新定位, picture_rect 永久是 None, 之后
        # 每个触点都按"整幅"换算 -> 在手机上全部偏到边角(外部比例恒 1.0)。
        # 定位结果越界(把工具条/黑边当成画面)同样不能用, 一律当失败重试。
        if key != self.rect_key or self.picture_rect is None:
            now = time.monotonic()
            if key != self.rect_key or now - self._rect_retry_at >= RECT_RETRY_SECONDS:
                self._rect_retry_at = now
                try_full = self.prefer_full_screen and not self._fullscreen_disabled
                found = locate_picture_rect_smart(
                    frame, window=getattr(self, 'hwnd_window', None),
                    prefer_full_screen=try_full, logger=logger)
                if not self._rect_is_valid(found, width, height):
                    found = None
                if found is None:
                    if not self._rect_fail_logged:
                        self._rect_fail_logged = True
                        logger.warning(f'投屏画面: 认不出手机画面区(客户区 {width}x{height}), '
                                       f'先按整幅处理, {RECT_RETRY_SECONDS}s 后重试')
                    if try_full:
                        self._fullscreen_fail_streak += 1
                        if self._fullscreen_fail_streak >= 3:
                            self._fullscreen_disabled = True
                    self.picture_rect = None
                    # 记下"这个尺寸已经试过", 让重试只由 _rect_retry_at 限频;
                    # 若把 rect_key 也清成 None, key != rect_key 恒成立, 等于每帧
                    # 都做一次全屏/内容定位(投屏帧 2400x1080 时非常吃 CPU)。
                    self.rect_key = key
                else:
                    self.picture_rect = found
                    self.rect_key = key
                    self._rect_fail_logged = False
                    self._fullscreen_fail_streak = 0
                    x, y, w, h = found
                    logger.info(f'投屏画面区: x={x} y={y} {w}x{h} (客户区 {width}x{height}, '
                                f'比例 {w / max(1, h):.3f})')

        rect = self.picture_rect
        if rect is None:
            self.scale = 1.0
            return frame

        x, y, w, h = rect
        if w <= 0 or h <= 0 or x + w > width or y + h > height:
            self.scale = 1.0
            return frame
        return self._crop_and_normalize(frame, rect)

    # ------------------------------------------------------------------
    # 坐标换算
    # ------------------------------------------------------------------

    def get_abs_cords(self, x, y):
        """帧坐标 -> 屏幕绝对坐标(把裁剪与归一化都还原回去)。

        x/y 必须各自用「原画面区尺寸 / 归一化帧尺寸」换算: 滞后锁定后帧宽与
        实际画面宽可能差几像素, 仍共用 y 方向的 scale 会让横坐标整体偏移。
        """
        rect = self.picture_rect
        if rect is None:
            return self.inner.get_abs_cords(x, y)
        source_w, source_h = rect[2], rect[3]
        target_w, target_h = self._stable_size or (source_w, source_h)
        scale_x = source_w / max(1, target_w)
        scale_y = source_h / max(1, target_h)
        return self.inner.get_abs_cords(x * scale_x + rect[0], y * scale_y + rect[1])

    def picture_size(self):
        """当前画面区在客户区里的尺寸, 没认出来时返回 None。"""
        return None if self.picture_rect is None else self.picture_rect[2:]
