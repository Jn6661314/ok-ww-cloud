"""单电脑双机: 抓「宿主主屏」(HTTP 屏幕桥) 的采集方式。

虚拟机里的 ok-ww 不抓自己屏幕上的任何窗口, 而是向宿主电脑上的
``tools/dualpc/host_screen_bridge.py`` 要整张主屏的 JPEG 帧:

    GET <base_url>/screenshot?format=jpg&quality=85

帧坐标 == 宿主主屏像素坐标, 和 /input 的绝对坐标一一对应,
所以 ``get_abs_cords`` 是恒等映射。
"""

import json
import time
import urllib.request

import cv2
import numpy as np

from ok.device.capture_methods.base import BaseCaptureMethod
from ok.task.exceptions import CaptureException
from ok.util.logger import Logger

logger = Logger.get_logger(__name__)

# 桥不可达时 connected() 的缓存秒数(避免每帧都去等超时)
CONNECTED_CACHE_SECONDS = 1.0
INFO_CACHE_SECONDS = 2.0


class RemoteDesktopCaptureMethod(BaseCaptureMethod):
    name = 'RemoteDesktop'
    description = '单电脑双机: 抓宿主主屏 (HTTP 屏幕桥)'

    def __init__(self, base_url, exit_event=None, token='', timeout=5.0,
                 monitor=0, jpeg_quality=85):
        super().__init__()
        self.base_url = (base_url or '').rstrip('/')
        self.exit_event = exit_event
        self.token = token or ''
        self.timeout = float(timeout or 5.0)
        self.monitor = int(monitor or 0)
        self.jpeg_quality = int(jpeg_quality or 85)
        self._info = None
        self._info_at = 0.0
        self._connected_ok = False
        self._connected_at = 0.0

    def __str__(self):
        return f'RemoteDesktop_{self._size[0]}x{self._size[1]}'

    def get_name(self):
        return self.name

    # ------------------------------------------------------------------
    # HTTP
    # ------------------------------------------------------------------
    def _headers(self):
        return {'X-Bridge-Token': self.token} if self.token else {}

    def _get(self, path, timeout=None):
        req = urllib.request.Request(self.base_url + path, headers=self._headers())
        return urllib.request.urlopen(req, timeout=timeout or self.timeout)

    def info(self, force=False):
        now = time.monotonic()
        if not force and self._info is not None and now - self._info_at < INFO_CACHE_SECONDS:
            return self._info
        with self._get('/info', timeout=min(3.0, self.timeout)) as resp:
            self._info = json.loads(resp.read().decode('utf-8'))
        self._info_at = now
        return self._info

    def connected(self):
        now = time.monotonic()
        if now - self._connected_at < CONNECTED_CACHE_SECONDS:
            return self._connected_ok
        try:
            self.info(force=True)
            ok = True
        except Exception as e:  # noqa: BLE001
            logger.debug(f'远程主屏桥不可达 {self.base_url}: {e}')
            ok = False
        self._connected_ok = ok
        self._connected_at = now
        return ok

    # ------------------------------------------------------------------
    # frame
    # ------------------------------------------------------------------
    def do_get_frame(self):
        path = f'/screenshot?format=jpg&quality={self.jpeg_quality}'
        if self.monitor:
            path += f'&monitor={self.monitor}'
        try:
            with self._get(path) as resp:
                data = resp.read()
        except Exception as e:  # noqa: BLE001
            raise CaptureException(f'远程主屏截图失败 {self.base_url}{path}: {e}') from e
        frame = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
        if frame is None or frame.size == 0:
            raise CaptureException('远程主屏截图解码失败(桥返回的不是图片?)')
        return frame

    def get_abs_cords(self, x, y):
        # 帧坐标就是宿主主屏的绝对像素坐标
        return x, y

    def close(self):
        self._info = None
        self._connected_ok = False
        self._connected_at = 0.0