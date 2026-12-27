"""云游戏页面触摸桥: 把"点画面哪里"换成本地 CDP 触摸事件。

背景
----
云·鸣潮的页面在安卓 UA + 触摸模拟下只绑 ``touchstart/touchmove/touchend``,
系统鼠标(``Pynput``)点上去只会被当成(重新)加一次指针锁, 画面完全不动; CDP 的
``Input.dispatchTouchEvent`` 有效, 但只有**持有该浏览器 CDP 会话的进程**才能发,
外部进程 ``connect_over_cdp`` 连不上(浏览器是 ``--remote-debugging-pipe`` 起的),
页内合成 ``TouchEvent`` 又是不受信任事件、会被忽略。

所以这里在应用层起一个只监听 ``127.0.0.1`` 的 HTTP 端点: 谁想点哪里, 就用画面
比例坐标 ``POST /cmd`` 过来, 由这里在浏览器自己的 loop 里翻译成 CDP 触摸。

协议(全部比例坐标 0..1, 与分辨率/缩放无关)::

    {"op": "ping"}                                     -> {"ok": true, ...}
    {"op": "tap",  "rx": .5, "ry": .5, "hold": 0.09}   点按
    {"op": "down", "rx": .5, "ry": .5}                 按住(摇杆/转视角起手)
    {"op": "move", "rx": .6, "ry": .5, "steps": 8, "step_ms": 8}
    {"op": "up"}                                       抬手
    {"op": "drag", "rx": .3, "ry": .7, "rx1": .7, "ry1": .7, "steps": 12}
    {"op": "js",   "js": "location.href"}              页内取值(排障用)

开关读 ``云游戏`` 全局配置, 默认关(关着时行为与线上版本完全一致):
``云页面触摸桥`` = true 才启动, ``触摸桥端口`` 默认 9611。
失败只记日志, 不影响任务。
"""
from __future__ import annotations

import asyncio
import atexit
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ok import Logger

logger = Logger.get_logger(__name__)

CONFIG_NAME = '云游戏'
KEY_ENABLE = '云页面触摸桥'
KEY_PORT = '触摸桥端口'
DEFAULT_PORT = 9611
HOST = '127.0.0.1'
PATH = '/cmd'

TAP_HOLD = 0.09      # 一次点按按住多久(秒)
TAP_SETTLE = 0.12    # 抬手后的静默, 让游戏收下这次点击
MOVE_SETTLE = 0.02
MAX_HOLD = 3.0
DEFAULT_STEPS = 8
MAX_STEPS = 60
DISPATCH_TIMEOUT = 10


def _cloud_config():
    """取云游戏配置(从 og.executor), 取不到返回空 dict。"""
    try:
        from ok import og
        executor = getattr(og, 'executor', None)
        if executor is None or executor.global_config is None:
            return {}
        cfg = executor.global_config.get_config(CONFIG_NAME)
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def _enabled(cfg) -> bool:
    value = (cfg or {}).get(KEY_ENABLE)
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes', 'on')
    return bool(value)


def _port(cfg) -> int:
    try:
        port = int((cfg or {}).get(KEY_PORT) or DEFAULT_PORT)
    except (TypeError, ValueError):
        return DEFAULT_PORT
    return port if 0 < port < 65536 else DEFAULT_PORT


def _ratio(value, name) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f'{name} must be a number')
    return min(1.0, max(0.0, number))


def _point(rx, ry, width, height):
    """比例坐标 -> 页面 CSS 像素(与串流画面 1:1)。"""
    return (int(round(_ratio(rx, 'rx') * max(0, width - 1))),
            int(round(_ratio(ry, 'ry') * max(0, height - 1))))


def _steps(job) -> int:
    try:
        steps = int(job.get('steps') or DEFAULT_STEPS)
    except (TypeError, ValueError):
        return DEFAULT_STEPS
    return min(MAX_STEPS, max(1, steps))


def _step_seconds(job) -> float:
    try:
        ms = float(job.get('step_ms') or 8)
    except (TypeError, ValueError):
        ms = 8.0
    return min(0.2, max(0.0, ms / 1000.0))


def plan(job, width, height):
    """把桥请求翻成触摸步骤; 纯函数, 不碰浏览器, 便于单测。"""
    op = str(job.get('op') or '').strip().lower()
    steps = _steps(job)
    step_wait = _step_seconds(job)

    if op == 'tap':
        try:
            hold = float(job.get('hold') if job.get('hold') is not None else TAP_HOLD)
        except (TypeError, ValueError):
            hold = TAP_HOLD
        hold = min(MAX_HOLD, max(0.01, hold))
        point = _point(job.get('rx'), job.get('ry'), width, height)
        return [{'type': 'touchStart', 'points': [point], 'wait': hold},
                {'type': 'touchEnd', 'points': [], 'wait': TAP_SETTLE}]

    if op == 'down':
        point = _point(job.get('rx'), job.get('ry'), width, height)
        return [{'type': 'touchStart', 'points': [point], 'wait': MOVE_SETTLE}]

    if op == 'move':
        point = _point(job.get('rx'), job.get('ry'), width, height)
        return [{'type': 'touchMove', 'points': [point], 'wait': step_wait}]

    if op == 'up':
        return [{'type': 'touchEnd', 'points': [], 'wait': TAP_SETTLE}]

    if op == 'drag':
        start = _point(job.get('rx'), job.get('ry'), width, height)
        end = _point(job.get('rx1'), job.get('ry1'), width, height)
        out = [{'type': 'touchStart', 'points': [start], 'wait': MOVE_SETTLE}]
        for index in range(1, steps + 1):
            x = start[0] + (end[0] - start[0]) * index / steps
            y = start[1] + (end[1] - start[1]) * index / steps
            out.append({'type': 'touchMove', 'points': [(int(round(x)), int(round(y)))],
                        'wait': step_wait})
        out.append({'type': 'touchEnd', 'points': [], 'wait': TAP_SETTLE})
        return out

    raise ValueError(f'unsupported op: {op or "<empty>"}')


class CloudTouchBridge:
    """一次只服务一个浏览器 capture 的触摸端点。"""

    def __init__(self, capture, port=DEFAULT_PORT, host=HOST):
        self.capture = capture
        self.port = port
        self.host = host
        self._server = None
        self._thread = None
        self._session = None
        self._lock = threading.Lock()

    @property
    def endpoint(self) -> str:
        port = self.port
        if self._server is not None:
            port = self._server.server_address[1]
        return f'http://{self.host}:{port}{PATH}'

    def start(self) -> dict:
        with self._lock:
            if self._server is not None:
                return {'started': True, 'url': self.endpoint}
            handler = _make_handler(self)
            server = ThreadingHTTPServer((self.host, self.port), handler)
            server.daemon_threads = True
            self.port = server.server_address[1]
            self._server = server
            self._thread = threading.Thread(target=server.serve_forever, daemon=True,
                                            name='CloudTouchBridge')
            self._thread.start()
            logger.info(f'cloud touch bridge listening on {self.endpoint}')
            return {'started': True, 'url': self.endpoint}

    def stop(self) -> bool:
        with self._lock:
            server, thread = self._server, self._thread
            self._server = None
            self._thread = None
        if server is None:
            return False
        try:
            server.shutdown()
            server.server_close()
        except Exception as exc:
            logger.debug(f'cloud touch bridge stop failed: {exc}')
        if thread is not None:
            thread.join(timeout=2)
        logger.info('cloud touch bridge stopped')
        return True

    # --- 浏览器 loop 里的实际派发 ---

    def _call(self, coro):
        capture = self.capture
        if capture is None:
            raise RuntimeError('no browser capture')
        return capture.run_in_loop(coro, timeout=DISPATCH_TIMEOUT)

    def _eval(self, js):
        return self._call(self._eval_async(js))

    async def _eval_async(self, js):
        page = getattr(self.capture, 'page', None)
        if page is None:
            raise RuntimeError('browser page is not ready')
        return await page.evaluate(js)

    async def _session_async(self):
        if self._session is not None:
            return self._session
        page = getattr(self.capture, 'page', None)
        if page is None:
            raise RuntimeError('browser page is not ready')
        self._session = await page.context.new_cdp_session(page)
        return self._session

    async def _run_async(self, steps):
        session = await self._session_async()
        for step in steps:
            await session.send('Input.dispatchTouchEvent', {
                'type': step['type'],
                'touchPoints': [{'x': x, 'y': y} for x, y in step.get('points') or []],
            })
            wait = step.get('wait') or 0
            if wait > 0:
                await asyncio.sleep(wait)

    def release(self) -> bool:
        """补一次抬手。

        任务在「按住摇杆/长按技能」中途被停止时, 桥发过 touchStart 却没等到
        touchEnd, 云页面会一直认为手指按在那儿 —— 主观感受就是「自动战斗关了,
        画面还在自己走/自己打」。收尾时无条件补一次 touchEnd。
        """
        try:
            self._call(self._run_async([{'type': 'touchEnd', 'points': [], 'wait': 0}]))
            logger.info('cloud touch bridge: released held touch')
            return True
        except Exception as exc:
            logger.debug(f'cloud touch bridge release failed: {exc}')
            return False

    def handle(self, job) -> dict:
        """HTTP 线程里调用: 解析一条命令并派发, 返回结果字典。"""
        if not isinstance(job, dict):
            raise ValueError('job must be an object')
        op = str(job.get('op') or '').strip().lower()
        if op == 'ping':
            return {'ok': True, 'bridge': True, 'url': self.endpoint}
        if op == 'js':
            value = self._eval(job.get('js') or '')
            return {'ok': True, 'value': value}
        size = self._eval('JSON.stringify([innerWidth, innerHeight])')
        try:
            width, height = json.loads(size or '[0, 0]')
        except (TypeError, ValueError):
            width = height = 0
        if not width or not height:
            raise RuntimeError('page has no size yet')
        steps = plan(job, width, height)
        self._call(self._run_async(steps))
        return {'ok': True, 'width': width, 'height': height, 'steps': len(steps)}


def _make_handler(bridge):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *args):  # 不往 stdout 刷访问日志
            pass

        def _reply(self, payload, code=200):
            body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path not in (PATH, PATH + '/'):
                self._reply({'ok': False, 'error': 'not found'}, 404)
                return
            self._reply({'ok': True, 'bridge': True, 'url': bridge.endpoint})

        def do_POST(self):
            if self.path not in (PATH, PATH + '/'):
                self._reply({'ok': False, 'error': 'not found'}, 404)
                return
            try:
                length = int(self.headers.get('Content-Length') or 0)
            except (TypeError, ValueError):
                length = 0
            raw = self.rfile.read(length) if length > 0 else b'{}'
            try:
                job = json.loads(raw.decode('utf-8') or '{}')
                self._reply(bridge.handle(job))
            except ValueError as exc:
                self._reply({'ok': False, 'error': str(exc)}, 400)
            except Exception as exc:
                logger.warning(f'cloud touch bridge job failed: {exc}')
                self._reply({'ok': False, 'error': str(exc)}, 500)

    return Handler


_bridge = None
_bridge_lock = threading.Lock()


def ensure_started(capture=None) -> dict:
    """按配置启动/停止桥; 传 None 表示当前没有浏览器设备。"""
    global _bridge
    cfg = _cloud_config()
    if capture is None or not _enabled(cfg):
        stop()
        return {'enabled': _enabled(cfg), 'started': False}
    port = _port(cfg)
    with _bridge_lock:
        current = _bridge
        if current is not None and current.capture is capture and current.port == port:
            return {'enabled': True, 'started': True, 'url': current.endpoint}
        if current is not None:
            current.stop()
        bridge = CloudTouchBridge(capture, port=port)
        try:
            info = bridge.start()
        except Exception as exc:
            logger.warning(f'cloud touch bridge cannot listen on {HOST}:{port}: {exc}')
            return {'enabled': True, 'started': False, 'error': str(exc)}
        _bridge = bridge
        return {'enabled': True, 'started': bool(info.get('started')), 'url': bridge.endpoint}


def stop() -> bool:
    global _bridge
    with _bridge_lock:
        bridge, _bridge = _bridge, None
    return bool(bridge and bridge.stop())


def release() -> bool:
    """给当前桥补一次抬手(任务收尾用); 没桥时静默返回 False。"""
    bridge = _bridge
    return bool(bridge and bridge.release())


def status() -> dict:
    bridge = _bridge
    return {'running': bridge is not None,
            'url': bridge.endpoint if bridge is not None else None,
            'enabled': _enabled(_cloud_config())}


atexit.register(stop)
