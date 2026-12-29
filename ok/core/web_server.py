"""ok-ww core 模式的 Web 控制台 (单电脑双机方案用)。

无界面常驻: ``ok web --host 0.0.0.0 --port 8800`` 起一个 stdlib HTTP 服务,
浏览器访问后可以看主屏画面截图、看日志、看设备/任务状态、一键开始/停止任务。

接口:
  GET  /                      控制台页面
  GET  /api/state             运行状态 (设备/采集/当前任务/任务列表/双机配置)
  GET  /api/screenshot?q=80   当前画面 JPEG (空闲时现场抓一帧, 运行中取最近快照)
  GET  /api/logs?lines=120    日志尾部
  POST /api/start {"task": "DailyTask"}   开始一个日常任务
  POST /api/stop              停止当前任务
  POST /api/pause             暂停 / 恢复 (body {"paused": true|false})
鉴权: 配置了 token 时必须带 ?token=... 或 X-Web-Token 请求头。
"""

import json
import os
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from ok.dualpc import dualpc_config as dpc
from ok.util.logger import Logger

logger = Logger.get_logger(__name__)

_WEB_DIR = Path(__file__).resolve().parent.parent / 'web'


class LocalWebServer:
    """把 OK 运行时包一层 HTTP 控制台; start() 后由后台线程 serve_forever。"""

    def __init__(self, runtime, config=None):
        self.runtime = runtime
        self.config = config or {}
        self.host = str(self.config.get('host') or '0.0.0.0')
        self.port = int(self.config.get('port') or 8800)
        self.token = str(self.config.get('token') or '')
        self.dualpc_path = self.config.get('dualpc_config_path') or None
        self._initial_dualpc = dpc.load_settings(self.dualpc_path)
        self._httpd = None
        self._thread = None
        self._shot_lock = threading.Lock()
        self._last_shot = None  # (bytes, ts)

    # ------------------------------------------------------------------ lifecycle
    def start(self):
        runtime = self.runtime
        executor = getattr(runtime, 'task_executor', None)
        if executor is not None:
            try:
                executor.enable_frame_snapshots()
            except Exception as e:
                logger.warning(f'Web 控制台: enable_frame_snapshots 失败: {e}')

        server = self

        class Handler(_WebHandler):
            web = server

        ThreadingHTTPServer.allow_reuse_address = True
        last_err = None
        httpd = None
        for port in range(self.port, min(self.port + 20, 65536)):
            try:
                httpd = ThreadingHTTPServer((self.host, port), Handler)
                self.port = port
                break
            except OSError as e:
                last_err = e
                logger.warning(f'Web 控制台: 端口 {port} 绑定失败: {e}')
        if httpd is None:
            raise RuntimeError(f'Web 控制台无法绑定 {self.host}:{self.port}: {last_err}')
        httpd.daemon_threads = True
        self._httpd = httpd
        self._thread = threading.Thread(target=httpd.serve_forever, name='ok-web-server', daemon=True)
        self._thread.start()
        logger.info(f'Web 控制台已启动: http://{self.host}:{self.port}/  (局域网可用本机 IP 访问)')

    def stop(self):
        httpd = self._httpd
        self._httpd = None
        if httpd is not None:
            try:
                httpd.shutdown()
                httpd.server_close()
            except Exception as e:
                logger.warning(f'Web 控制台停止异常: {e}')

    # ------------------------------------------------------------------ helpers
    def _runtime_parts(self):
        rt = self.runtime
        ex = getattr(rt, 'task_executor', None)
        dm = getattr(rt, 'device_manager', None)
        return rt, ex, dm

    def state(self):
        rt, ex, dm = self._runtime_parts()
        out = {
            'time': time.strftime('%Y-%m-%d %H:%M:%S'),
            'version': rt.config.get('version') if getattr(rt, 'config', None) else None,
            'paused': None, 'running': False, 'task': None, 'tasks': [],
            'device': None, 'capture': None, 'interaction': None, 'remote_desktop': None,
            'frame': None,
        }
        rd = {}
        if getattr(rt, 'config', None):
            rd = rt.config.get('remote_desktop') or {}
        out['remote_desktop'] = {
            'enabled': bool(rd.get('enabled')), 'url': rd.get('url', ''),
        }
        out['dualpc'] = self.dualpc_state()
        if ex is not None:
            cur = getattr(ex, 'current_task', None)
            out['paused'] = bool(getattr(ex, 'paused', False))
            out['running'] = cur is not None
            if cur is not None:
                out['task'] = {
                    'name': str(getattr(cur, 'name', '') or cur.__class__.__name__),
                    'class': cur.__class__.__name__,
                    'enabled': bool(getattr(cur, '_enabled', True)),
                }
            tasks = []
            for t in list(getattr(ex, 'onetime_tasks', []) or []):
                try:
                    name = str(getattr(t, 'name', '') or t.__class__.__name__)
                    desc = ''
                    try:
                        d = getattr(t, 'description', '')
                        desc = str(d() if callable(d) else d or '')
                    except Exception:
                        desc = ''
                    tasks.append({
                        'name': name,
                        'class': t.__class__.__name__,
                        'description': desc.strip(),
                        'running': bool(getattr(t, 'running', False)),
                        'enabled': bool(getattr(t, '_enabled', True)),
                    })
                except Exception:
                    continue
            out['tasks'] = tasks
            cap = None
            it = None
            try:
                cap = getattr(ex, 'method', None)
                it = getattr(ex, 'interaction', None)
            except Exception:
                pass
            if cap is not None:
                out['capture'] = str(cap)
            if it is not None:
                out['interaction'] = it.__class__.__name__
            try:
                snap = ex.get_frame_snapshot() if hasattr(ex, 'get_frame_snapshot') else None
                if snap is not None and snap[0] is not None:
                    h, w = snap[0].shape[:2]
                    out['frame'] = {'w': int(w), 'h': int(h), 'at': float(snap[1] or 0)}
            except Exception:
                pass
        dm = dm or getattr(rt, 'device_manager', None)
        if dm is not None:
            try:
                pref = dm.get_preferred_device() or {}
                out['device'] = {
                    'imei': pref.get('imei'), 'nick': pref.get('nick'),
                    'kind': pref.get('device'), 'connected': bool(pref.get('connected')),
                }
                if not out['capture']:
                    out['capture'] = str(getattr(dm, 'capture_method', '') or '')
            except Exception as e:
                out['device'] = {'error': str(e)}
        return out

    def screenshot_jpeg(self, quality=80):
        rt, ex, dm = self._runtime_parts()
        quality = max(30, min(95, int(quality or 80)))
        with self._shot_lock:
            snap = None
            if ex is not None and hasattr(ex, 'get_frame_snapshot'):
                snap = ex.get_frame_snapshot()
            busy = ex is not None and (
                getattr(ex, 'current_task', None) is not None
                or getattr(ex, 'current_job', None) is not None)
            frame = None
            if busy and snap is not None:
                # 任务运行中: 直接读最近一帧快照, 不打扰任务线程
                frame = snap[0]
            else:
                # 空闲/暂停: 直接向当前采集通道要一帧 (get_frame 自带互斥等待)
                cap = None
                try:
                    cap = getattr(ex, 'method', None) if ex is not None else None
                except Exception:
                    cap = None
                if cap is None and dm is not None:
                    cap = getattr(dm, 'capture_method', None)
                if cap is not None:
                    try:
                        frame = cap.get_frame(busy_wait=2.0)
                    except Exception as e:
                        logger.debug(f'web 截图现场抓帧失败: {e}')
                        frame = None
                if frame is None and snap is not None:
                    frame = snap[0]
            if frame is None:
                raise RuntimeError('还没有可用画面 (宿主主屏桥未连接?)')
            import cv2
            ok, buf = cv2.imencode('.jpg', frame, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
            if not ok:
                raise RuntimeError('JPEG 编码失败')
            data = buf.tobytes()
            self._last_shot = (data, time.time())
            return data

    # ------------------------------------------------------------------ dualpc
    def dualpc_state(self):
        settings = dpc.load_settings(self.dualpc_path)
        rt, _, _ = self._runtime_parts()
        active = (getattr(rt, 'config', None) or {}).get('remote_desktop') or {}
        fields = ('enabled', 'url', 'token', 'monitor', 'timeout', 'jpeg_quality')
        restart_required = any(settings.get(k) != self._initial_dualpc.get(k) for k in fields)
        return {
            'config_path': str(dpc.config_path(self.dualpc_path).resolve()),
            'env_url': os.environ.get('OKWW_REMOTE_DESKTOP', ''),
            'settings': settings,
            'restart_required': restart_required,
            'active': {'enabled': bool(active.get('enabled')), 'url': active.get('url', '')},
            'web': {
                'port': self.port,
                'urls': dpc.web_console_urls(self.port, self.token),
            },
            'bridge_urls': dpc.bridge_urls(dpc.DEFAULT_BRIDGE_BIND, dpc.DEFAULT_BRIDGE_PORT),
            'default_bridge_port': dpc.DEFAULT_BRIDGE_PORT,
            'default_web_port': dpc.DEFAULT_WEB_PORT,
            'probe_endpoint': '/api/dualpc/probe',
        }

    def save_dualpc_settings(self, data):
        current = dpc.load_settings(self.dualpc_path)
        merged = dict(current)
        if isinstance(data, dict):
            merged.update(data)
        settings, path = dpc.save_settings(merged, path=self.dualpc_path)
        return {
            'ok': True,
            'settings': settings,
            'config_path': str(path.resolve()),
            'restart_required': bool(
                any(settings.get(k) != self._initial_dualpc.get(k)
                    for k in ('enabled', 'url', 'token', 'monitor', 'timeout', 'jpeg_quality'))),
        }

    def probe_dualpc(self, data):
        data = data if isinstance(data, dict) else {}
        saved = dpc.load_settings(self.dualpc_path)
        url = data.get('url', saved.get('url', ''))
        token = data.get('token', saved.get('token', ''))
        timeout = data.get('timeout', saved.get('timeout', 3.0))
        monitor = data.get('monitor', saved.get('monitor', 0))
        quality = min(int(data.get('jpeg_quality', saved.get('jpeg_quality', 85)) or 70), 75)
        return dpc.probe_bridge(
            url, token=token, timeout=timeout, include_preview=True,
            monitor=monitor, jpeg_quality=quality,
        )

    def tail_log(self, lines=120):
        rt = self.runtime
        path = None
        if getattr(rt, 'config', None):
            path = rt.config.get('log_file')
        candidates = [path, 'logs/ok-ww.log', 'ok-ww.log']
        for c in candidates:
            if c and Path(c).is_file():
                try:
                    with open(c, 'rb') as f:
                        f.seek(0, 2)
                        size = f.tell()
                        f.seek(max(0, size - 256 * 1024))
                        raw = f.read().decode('utf-8', errors='replace')
                    tail = raw.splitlines()[-int(lines or 120):]
                    return '\n'.join(tail)
                except Exception:
                    continue
        return '(找不到日志文件)'

    def start_task(self, name):
        rt = self.runtime
        task = rt.get_onetime_task(name)
        app = rt.headless_app if rt.should_init_task_manager_headless() else rt.app
        started = app.start_controller.do_start(task, exit_after=False)
        return {'started': bool(started), 'task': task.name}

    def stop_task(self):
        rt, ex, _ = self._runtime_parts()
        if ex is not None:
            ex.stop_current_task()
        try:
            app = rt.headless_app if rt.should_init_task_manager_headless() else rt.app
            app.start_controller.cancel_start()
        except Exception:
            pass
        return {'stopped': True}

    def set_paused(self, paused):
        rt, ex, _ = self._runtime_parts()
        if ex is None:
            return {'paused': None}
        if paused:
            ex.pause()
        else:
            ex.start()
        return {'paused': bool(getattr(ex, 'paused', False))}


class _WebHandler(BaseHTTPRequestHandler):
    web: LocalWebServer = None
    protocol_version = 'HTTP/1.1'
    server_version = 'ok-ww-web/1.1'

    def log_message(self, fmt, *args):
        logger.debug('web %s' % (fmt % args))

    # ------------------------------------------------------------------ auth
    def _token_ok(self, query):
        token = self.web.token
        if not token:
            return True
        got = self.headers.get('X-Web-Token') or (query.get('token') or [''])[0]
        return got == token

    # ------------------------------------------------------------------ utils
    def _send(self, code, body, ctype='application/json; charset=utf-8', extra=None):
        if isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def _read_body(self):
        try:
            n = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        raw = self.rfile.read(n)
        try:
            return json.loads(raw.decode('utf-8', errors='replace') or '{}') or {}
        except Exception:
            return {}

    # ------------------------------------------------------------------ routes
    def do_GET(self):
        try:
            u = urlparse(self.path)
            if u.path.rstrip('/') == '/favicon.ico':
                self._send(204, b'', 'image/x-icon')
                return
            q = parse_qs(u.query)
            if not self._token_ok(q):
                self._json({'error': 'unauthorized'}, 401)
                return
            p = u.path.rstrip('/') or '/'
            if p in ('/', '/index.html'):
                html = _WEB_DIR / 'index.html'
                if html.is_file():
                    self._send(200, html.read_bytes(), 'text/html; charset=utf-8')
                else:
                    self._send(500, 'index.html missing', 'text/plain; charset=utf-8')
                return
            if p == '/api/state':
                self._json(self.web.state())
                return
            if p == '/api/dualpc':
                self._json(self.web.dualpc_state())
                return
            if p == '/api/screenshot.jpg':
                try:
                    quality = (q.get('q') or ['80'])[0]
                    data = self.web.screenshot_jpeg(quality)
                    self._send(200, data, 'image/jpeg')
                except Exception as e:
                    self._json({'error': str(e)}, 503)
                return
            if p == '/api/logs':
                try:
                    lines = int((q.get('lines') or ['120'])[0])
                except ValueError:
                    lines = 120
                self._send(200, self.web.tail_log(lines), 'text/plain; charset=utf-8')
                return
            self._json({'error': 'not found', 'path': p}, 404)
        except Exception as e:
            logger.error(f'web GET error: {e}\n{traceback.format_exc()}')
            self._json({'error': str(e)}, 500)

    def do_POST(self):
        try:
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if not self._token_ok(q):
                self._json({'error': 'unauthorized'}, 401)
                return
            p = u.path.rstrip('/')
            body = self._read_body()
            if p == '/api/start':
                name = body.get('task') or body.get('name')
                if not name:
                    self._json({'error': 'missing task'}, 400)
                    return
                res = self.web.start_task(str(name))
                self._json(res)
                return
            if p == '/api/stop':
                self._json(self.web.stop_task())
                return
            if p == '/api/pause':
                res = self.web.set_paused(bool(body.get('paused', True)))
                self._json(res)
                return
            if p == '/api/dualpc/config':
                try:
                    self._json(self.web.save_dualpc_settings(body))
                except ValueError as e:
                    self._json({'ok': False, 'error': str(e)}, 400)
                return
            if p == '/api/dualpc/probe':
                self._json(self.web.probe_dualpc(body))
                return
            self._json({'error': 'not found', 'path': p}, 404)
        except Exception as e:
            logger.error(f'web POST error: {e}\n{traceback.format_exc()}')
            self._json({'error': str(e)}, 500)