"""单电脑双机: 通过宿主主屏桥向宿主注入键鼠事件的操作方式。

与 RemoteDesktopCaptureMethod 配套: 帧坐标 == 宿主主屏像素坐标, 直接当绝对
坐标发给宿主桥 ``POST /input``。
"""

import json
import time
import urllib.request

from ok.device.interaction_methods.base import BaseInteraction
from ok.util.logger import Logger

logger = Logger.get_logger(__name__)

_SWIPE_STEPS = 8


class RemoteDesktopInteraction(BaseInteraction):
    """把 ok-ww 的点击/滑动/按键变成宿主上的真实键鼠事件(经 HTTP 桥)。"""

    is_remote_desktop_input = True

    def __init__(self, capture, token='', timeout=5.0):
        super().__init__(capture)
        self.token = token or ''
        self.timeout = float(timeout or 5.0)
        self.base_url = getattr(capture, 'base_url', '') or ''
        self._held_buttons = set()
        self._held_keys = set()
        self._last_pos = None  # 最近一次绝对坐标, 供 move_back 还原

    # ------------------------------------------------------------------
    # HTTP
    # ------------------------------------------------------------------
    def _post(self, payload):
        data = json.dumps(payload).encode('utf-8')
        headers = {'Content-Type': 'application/json'}
        if self.token:
            headers['X-Bridge-Token'] = self.token
        req = urllib.request.Request(self.base_url + '/input', data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode('utf-8') or '{}')
            if body.get('ok') is False:
                logger.warning(f'远程主屏桥拒绝输入 {payload.get("type")}: {body.get("error")}')
                return False
            return True
        except Exception as e:  # noqa: BLE001
            logger.warning(f'远程主屏桥输入失败 {payload.get("type")}: {e}')
            return False

    # ------------------------------------------------------------------
    # 指针
    # ------------------------------------------------------------------
    def move(self, x, y):
        self._last_pos = (x, y)
        return self._post({'type': 'move', 'x': float(x), 'y': float(y)})

    @staticmethod
    def _is_pos(x, y):
        """ok-script 里 x/y 为 -1 (或 None) 表示"用当前鼠标位置"。"""
        try:
            return x is not None and y is not None and float(x) >= 0 and float(y) >= 0
        except (TypeError, ValueError):
            return False

    def click(self, x=-1, y=-1, move_back=False, name=None, down_time=0.01, move=False, key='left'):
        super().click(x, y, name=name)
        has_pos = self._is_pos(x, y)
        before = self._last_pos
        payload = {'type': 'click', 'button': key or 'left', 'down_time': float(down_time or 0.01)}
        if has_pos:
            payload['x'] = float(x)
            payload['y'] = float(y)
            self._last_pos = (x, y)
        ok = self._post(payload)
        if ok and move_back and before is not None and has_pos:
            self.move(before[0], before[1])
        return ok

    def mouse_down(self, x=-1, y=-1, name=None, key='left'):
        button = key or 'left'
        self._held_buttons.add(button)
        payload = {'type': 'mouse_down', 'button': button}
        if self._is_pos(x, y):
            payload['x'] = float(x)
            payload['y'] = float(y)
            self._last_pos = (x, y)
        return self._post(payload)

    def mouse_up(self, name=None, key='left'):
        button = key or 'left'
        self._held_buttons.discard(button)
        return self._post({'type': 'mouse_up', 'button': button})

    def swipe(self, from_x, from_y, to_x, to_y, duration, settle_time=0):
        """左键拖拽; duration 单位是毫秒 (和 pynput / drag 的约定一致)。"""
        import time as _t
        total_s = float(duration) / 1000.0 if duration else 0.3
        total_s = max(0.05, min(total_s, 5.0))
        steps = max(2, min(20, int(total_s / 0.02)))
        self.mouse_down(from_x, from_y)
        try:
            for i in range(1, steps + 1):
                t = i / steps
                self.move(from_x + (to_x - from_x) * t, from_y + (to_y - from_y) * t)
                _t.sleep(max(0.005, total_s / steps))
            if settle_time and settle_time > 0:
                _t.sleep(float(settle_time))
        finally:
            self.mouse_up()
        return True

    def scroll(self, x, y, scroll_amount):
        return self._post({'type': 'scroll', 'x': float(x), 'y': float(y), 'delta': float(scroll_amount)})

    # ------------------------------------------------------------------
    # 键盘
    # ------------------------------------------------------------------
    def send_key(self, key, down_time=0.02):
        super().send_key(key)
        return self._post({'type': 'key', 'key': str(key), 'down_time': float(down_time or 0.02)})

    def send_key_down(self, key):
        self._held_keys.add(str(key))
        return self._post({'type': 'key_down', 'key': str(key)})

    def send_key_up(self, key):
        self._held_keys.discard(str(key))
        return self._post({'type': 'key_up', 'key': str(key)})

    def input_text(self, text):
        return self._post({'type': 'text', 'text': str(text)})

    def back(self):
        return self.send_key('esc')

    # ------------------------------------------------------------------
    # 清理
    # ------------------------------------------------------------------
    def on_destroy(self):
        # 任务异常中断时别把按键/鼠标留在按下状态
        for key in list(self._held_keys):
            self.send_key_up(key)
        for button in list(self._held_buttons):
            self._post({'type': 'mouse_up', 'button': button})