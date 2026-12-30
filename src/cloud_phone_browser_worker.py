"""Cloud WuWa Android-UA browser worker.

Runs in its own process, owned by ``src.cloud_phone_browser``.  It opens
Cloud WuWa in an Edge/Chrome app window with Android UA + touch emulation,
serves the local touch bridge used by ``DesktopPhoneMirrorInteraction``, and
clicks the cloud entry button until the video stream is up.

Keeping this in a child process isolates Playwright's sync event loop from
the Qt app, and the same code path is the one previously run by hand via the
``hold_cloud_phone_bar`` harness.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import queue
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULT_URL = 'https://mc.kurogames.com/cloud/#/'
USER_AGENT = ('Mozilla/5.0 (Linux; Android 14; 23127PN0CC Build/UKQ1.230804.001) '
              'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36')
VIEWPORT_WIDTH = 1184
VIEWPORT_HEIGHT = 540
WINDOW_WIDTH = 1200
WINDOW_HEIGHT = 636
DEFAULT_PORT = 9611
HOST = '127.0.0.1'
PATH = '/cmd'
TITLE_KEY = '鸣潮'

# Reproduced from the verified harness.  --webrtc-ip-handling-policy=default is
# required for the cloud WebRTC instance to gather candidates (otherwise the
# page stays black with FPS 0 / 0.0 MB/s).
LAUNCH_ARGS = [
    '--app=about:blank',
    f'--window-size={WINDOW_WIDTH},{WINDOW_HEIGHT}',
    '--window-position=0,0',
    '--force-device-scale-factor=1',
    '--webrtc-ip-handling-policy=default',
    '--force-color-profile=srgb',
    '--disable-direct-composition',
    '--touch-events=enabled',
    '--disable-features=CalculateNativeWinOcclusion',
    '--disable-background-timer-throttling',
    '--disable-renderer-backgrounding',
    '--disable-backgrounding-occluded-windows',
]

CSS = """
html, body { background: #000 !important; margin: 0 !important; overflow: hidden !important; }
video { position: fixed !important; left: 0 !important; top: 0 !important;
  width: 100vw !important; height: 100vh !important; object-fit: fill !important;
  background: #000 !important; }
"""

JS_TRACE = r"""(() => {
  if (window.__ev) return 'already';
  window.__log = [];
  const types = ['touchstart','touchmove','touchend','pointerdown','pointerup','mousedown','mouseup','click'];
  for (const t of types) {
    document.addEventListener(t, e => {
      const rec = {t: t, x: e.clientX|0, y: e.clientY|0, tr: e.isTrusted};
      if (e.pointerType !== undefined) rec.pt = e.pointerType;
      window.__log.push(rec);
      if (window.__log.length > 400) window.__log.shift();
    }, true);
  }
  window.__ev = () => window.__log.slice(-30);
  return 'ok';
})()"""

JS_STATE = r"""() => {
  const v = document.querySelector('video');
  const txt = (document.body.innerText || '').replace(/\s+/g, ' ');
  return {video: v ? [v.videoWidth, v.videoHeight, v.clientWidth, v.clientHeight] : null,
          w: innerWidth, h: innerHeight, tp: navigator.maxTouchPoints,
          txt: txt.slice(0, 160)};
}"""

JS_START = r"""() => {
  for (const el of document.querySelectorAll('button, span, div, a')) {
    const t = (el.innerText || '').replace(/\s+/g, '');
    if (['开始游戏', '进入游戏', '立即进入', '继续游戏', '好的'].includes(t)) { el.click(); return t; }
  }
  return '';
}"""

TP = {'id': 1, 'radiusX': 6, 'radiusY': 6, 'force': 1}
JOB_Q: 'queue.Queue' = queue.Queue()
STOP_EVENT = threading.Event()
READY = {'page': False, 'port': 0, 'window': 0}
SERVER = {'srv': None}


def touch_emulation_commands():
    """CDP commands applied before navigation (same order as the harness)."""
    return [
        ('Emulation.setTouchEmulationEnabled', {'enabled': True, 'maxTouchPoints': 5}),
        ('Emulation.setEmitTouchEventsForMouse', {'enabled': False, 'configuration': 'mobile'}),
        ('Emulation.setDeviceMetricsOverride', {
            'width': VIEWPORT_WIDTH,
            'height': VIEWPORT_HEIGHT,
            'deviceScaleFactor': 1,
            'mobile': True,
        }),
    ]


def log(msg):
    print(f'{time.strftime("%H:%M:%S")} [cloud-phone] {msg}', flush=True)


# ---------------------------------------------------------------------------
# Touch bridge HTTP server
# ---------------------------------------------------------------------------

def _reply(handler, payload, code=200):
    body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    handler.send_response(code)
    handler.send_header('Content-Type', 'application/json; charset=utf-8')
    handler.send_header('Content-Length', str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


class BridgeHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path not in (PATH, PATH + '/'):
            _reply(self, {'ok': False, 'error': 'not found'}, 404)
            return
        _reply(self, {'ok': True, 'bridge': True, 'cloud_phone_browser': True,
                      'ready': bool(READY.get('page')), 'pid': os.getpid(),
                      'port': READY.get('port')})

    def do_POST(self):
        if self.path not in (PATH, PATH + '/'):
            _reply(self, {'ok': False, 'error': 'not found'}, 404)
            return
        try:
            length = int(self.headers.get('Content-Length') or 0)
        except (TypeError, ValueError):
            length = 0
        try:
            data = json.loads((self.rfile.read(length) if length > 0 else b'{}').decode('utf-8') or '{}')
        except Exception:
            data = {}
        if not isinstance(data, dict):
            _reply(self, {'ok': False, 'error': 'invalid job'}, 400)
            return
        op = str(data.get('op') or '').strip().lower()
        if op == 'shutdown':
            STOP_EVENT.set()
            _reply(self, {'ok': True, 'shutting_down': True})
            return
        if op == 'ping':
            _reply(self, {'ok': True, 'bridge': True, 'ready': bool(READY.get('page')),
                          'pid': os.getpid(), 'port': READY.get('port')})
            return
        ev = threading.Event()
        box = {}
        JOB_Q.put((data, ev, box))
        ok = ev.wait(8.0)
        if not ok:
            _reply(self, {'ok': False, 'error': 'bridge busy or page not ready'}, 504)
            return
        _reply(self, box)


def start_bridge_server(port):
    server = ThreadingHTTPServer((HOST, int(port)), BridgeHandler)
    server.daemon_threads = True
    SERVER['srv'] = server
    READY['port'] = int(server.server_address[1])
    threading.Thread(target=server.serve_forever, daemon=True, name='CloudPhoneBridge').start()
    return server


# ---------------------------------------------------------------------------
# Window pin (Chromium client-decoration title bar cannot be removed)
# ---------------------------------------------------------------------------

def _is_cloud_title(title):
    return (TITLE_KEY in title and ('云' in title or 'Cloud' in title)) or ('云·鸣潮' in title)


def find_cloud_window():
    user32 = ctypes.windll.user32
    found = []

    def cb(hwnd, _):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            buf = ctypes.create_unicode_buffer(512)
            user32.GetWindowTextW(hwnd, buf, 512)
            if _is_cloud_title(buf.value):
                found.append(hwnd)
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_int, ctypes.c_void_p)(cb), 0)
    except Exception:
        return 0
    return found[0] if found else 0


def _window_size(hwnd):
    try:
        import ctypes.wintypes as wt
        rect = wt.RECT()
        if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return rect.right - rect.left, rect.bottom - rect.top
    except Exception:
        pass
    return 0, 0


def pin_window():
    hwnd = find_cloud_window()
    if not hwnd:
        return False
    READY['window'] = hwnd
    try:
        # HWND_TOP | SWP_NOACTIVATE | SWP_SHOWWINDOW: fixed outer size 1200x636
        # keeps the viewport at the tested 1184x540; do not steal focus from the
        # ok-ww main window while tasks are running.
        if _window_size(hwnd) != (WINDOW_WIDTH, WINDOW_HEIGHT):
            ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, WINDOW_WIDTH, WINDOW_HEIGHT, 0x0050)
    except Exception:
        pass
    return True


def _pin_loop():
    # The cloud title appears while the page is still loading; pin as soon as
    # the window is matchable instead of waiting for page.goto() to finish.
    while not STOP_EVENT.is_set():
        try:
            pin_window()
        except Exception:
            pass
        if STOP_EVENT.wait(0.35):
            break


# ---------------------------------------------------------------------------
# Bridge job execution
# ---------------------------------------------------------------------------

def do_tap(cdp, x, y, hold=120):
    pt = dict(TP, x=x, y=y)
    cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [pt]})
    time.sleep(max(1, int(hold)) / 1000.0)
    cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})


def do_drag(cdp, x, y, x2, y2, steps=12, step_ms=12, hold=0):
    pt = dict(TP, x=x, y=y)
    cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [pt]})
    if hold:
        time.sleep(float(hold) / 1000.0)
    steps = max(1, int(steps))
    for i in range(1, steps + 1):
        nx = x + (x2 - x) * i / steps
        ny = y + (y2 - y) * i / steps
        cdp.send('Input.dispatchTouchEvent',
                 {'type': 'touchMove', 'touchPoints': [dict(TP, x=nx, y=ny)]})
        time.sleep(max(0.0, float(step_ms)) / 1000.0)
    cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})


def run_bridge_job(page, cdp, job):
    op = str(job.get('op') or '').strip().lower()
    w = page.evaluate('innerWidth')
    h = page.evaluate('innerHeight')

    def px(rx, ry):
        return float(rx) * w, float(ry) * h

    if op == 'tap':
        x, y = px(job.get('rx', 0.5), job.get('ry', 0.5))
        do_tap(cdp, x, y, job.get('hold', 90))
        return 'tap'
    if op == 'down':
        x, y = px(job.get('rx', 0.5), job.get('ry', 0.5))
        cdp.send('Input.dispatchTouchEvent',
                 {'type': 'touchStart', 'touchPoints': [dict(TP, x=x, y=y)]})
        return 'down'
    if op == 'move':
        time.sleep(float(job.get('after_ms', 30)) / 1000.0)
        x, y = px(job.get('rx', 0.5), job.get('ry', 0.5))
        cdp.send('Input.dispatchTouchEvent',
                 {'type': 'touchMove', 'touchPoints': [dict(TP, x=x, y=y)]})
        return 'move'
    if op == 'up':
        cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
        return 'up'
    if op == 'drag':
        # phone_mirror_desktop.py sends rx1/ry1/rx2/ry2 (older harness commands
        # used rx/ry/rx2/ry2); accept both spellings.
        x, y = px(job.get('rx', job.get('rx1', 0.5)), job.get('ry', job.get('ry1', 0.5)))
        x2, y2 = px(job.get('rx2', job.get('rx1', 0.5)), job.get('ry2', job.get('ry1', 0.5)))
        do_drag(cdp, x, y, x2, y2, job.get('steps', 10), job.get('step_ms', 12), job.get('hold', 0))
        return 'drag'
    if op == 'js':
        return page.evaluate(job.get('js') or '')
    if op == 'state':
        return page.evaluate(JS_STATE)
    if op == 'ping':
        return [w, h]
    return 'unknown'


def pump(page, cdp, wait=0.05):
    try:
        job = JOB_Q.get(timeout=wait)
    except queue.Empty:
        job = None
    if job is not None:
        data, ev, box = job
        try:
            box['ok'] = True
            box['result'] = run_bridge_job(page, cdp, data)
        except Exception as exc:
            box['ok'] = False
            box['error'] = str(exc)
        ev.set()


def touch_env(cdp, page):
    try:
        for method, params in touch_emulation_commands():
            cdp.send(method, params)
        log(f'touch emulation on, maxTouchPoints={page.evaluate("navigator.maxTouchPoints")}')
    except Exception as exc:
        log(f'touch emulation failed: {exc}')


def inject(page):
    try:
        page.add_style_tag(content=CSS)
        page.evaluate(JS_TRACE)
    except Exception as exc:
        log(f'inject failed: {exc}')


def parent_alive(parent_pid, psutil_mod=None):
    if not parent_pid:
        return True
    try:
        mod = psutil_mod
        if mod is None:
            import psutil as mod
        return mod.pid_exists(int(parent_pid))
    except Exception:
        return True


# ---------------------------------------------------------------------------
# Main worker loop
# ---------------------------------------------------------------------------

def _launch_context(p, profile, channels):
    last_error = None
    for attempt in range(2):
        for channel in channels:
            try:
                log(f'launching browser channel={channel} profile={profile}')
                ctx = p.chromium.launch_persistent_context(
                    user_data_dir=profile,
                    channel=channel,
                    headless=False,
                    no_viewport=True,
                    user_agent=USER_AGENT,
                    chromium_sandbox=True,
                    args=list(LAUNCH_ARGS),
                )
                log(f'browser launched channel={channel}')
                return ctx
            except Exception as exc:
                last_error = exc
                log(f'launch {channel} failed: {exc}')
        if attempt == 0:
            time.sleep(1.5)
    raise RuntimeError(f'no usable browser channel: {last_error}')


def _run_browser_session(ctx, args):
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.set_default_timeout(5000)
    cdp = ctx.new_cdp_session(page)
    for method, params in touch_emulation_commands():
        cdp.send(method, params)
    log(f'pre-nav maxTouchPoints={page.evaluate("navigator.maxTouchPoints")}')
    if args.url.rstrip('/') not in page.url.rstrip('/'):
        page.goto(args.url, wait_until='domcontentloaded', timeout=90000)
    touch_env(cdp, page)
    inject(page)
    READY['page'] = True
    time.sleep(1.0)
    pin_window()
    log(f'page ready: url={page.url} title={page.title()}')

    started = time.time()
    reloaded = False
    last_state_check = 0.0
    while not STOP_EVENT.is_set() and parent_alive(args.parent_pid):
        pin_window()
        pump(page, cdp, wait=0.05)
        now = time.time()
        if now - last_state_check < 1.2:
            time.sleep(0.05)
            continue
        last_state_check = now
        try:
            st = page.evaluate(JS_STATE)
        except Exception as exc:
            log(f'state error: {exc}')
            time.sleep(2.0)
            continue
        txt = st.get('txt') or ''
        vid = st.get('video')
        log(f'startup loop {int(now - started)}s: video={vid} tp={st.get("tp")} txt={txt[:70]}')
        if vid and vid[0] > 0 and '延迟' in txt and '游戏启动中' not in txt:
            log(f'stream up: {st}')
            break
        if '开始游戏失败' in txt:
            try:
                hit = page.evaluate(JS_START)
                log(f'dismiss/retry dialog -> {hit}')
            except Exception:
                pass
        elif '游戏启动中' in txt and now - started > 300 and not reloaded:
            log('stuck in startup >300s, reload once')
            try:
                page.reload(wait_until='domcontentloaded')
                reloaded = True
                touch_env(cdp, page)
                inject(page)
            except Exception as exc:
                log(f'reload failed: {exc}')
        elif not vid or vid[0] == 0:
            try:
                hit = page.evaluate(JS_START)
                if hit:
                    log(f'click start -> {hit}')
            except Exception:
                pass

    if not STOP_EVENT.is_set():
        touch_env(cdp, page)
        inject(page)
        time.sleep(2.0)
        # keep serving the touch bridge and door-bell the window
        it = 0
        while not STOP_EVENT.is_set() and parent_alive(args.parent_pid):
            it += 1
            pump(page, cdp, wait=0.15)
            if it % 100 == 0:
                pin_window()
                try:
                    if page.is_closed():
                        break
                    if not page.evaluate('!!window.__ev'):
                        inject(page)
                    st = page.evaluate(JS_STATE)
                    log(f'keep [{it}] video={st.get("video")} tp={st.get("tp")} txt={(st.get("txt") or "")[:60]}')
                except Exception as exc:
                    log(f'keep [{it}] error: {exc}')
                    if 'closed' in str(exc).lower():
                        break
    READY['page'] = False
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description='Cloud WuWa Android-UA browser worker')
    parser.add_argument('--url', default=DEFAULT_URL)
    parser.add_argument('--port', type=int, default=DEFAULT_PORT)
    parser.add_argument('--profile', default=os.path.abspath(os.path.join('cache', 'playwright')))
    parser.add_argument('--parent-pid', type=int, default=0)
    parser.add_argument('--channels', default='msedge,chrome')
    args = parser.parse_args(argv)

    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

    log(f'worker starting pid={os.getpid()} parent={args.parent_pid} port={args.port} url={args.url}')
    try:
        start_bridge_server(args.port)
        log(f'bridge listening on {HOST}:{READY["port"]}{PATH}')
    except Exception as exc:
        log(f'bridge port {args.port} unavailable: {exc}')
        return 2

    from playwright.sync_api import sync_playwright

    channels = [c.strip() for c in args.channels.split(',') if c.strip()] or ['msedge']
    try:
        with sync_playwright() as p:
            ctx = _launch_context(p, args.profile, channels)
            threading.Thread(target=_pin_loop, daemon=True, name='CloudPhonePin').start()
            try:
                return _run_browser_session(ctx, args)
            finally:
                STOP_EVENT.set()
                READY['page'] = False
                # Don't call ctx.close() here: on the cloud page with an active
                # WebRTC stream it can block for many seconds.  sync_playwright's
                # __exit__ stops the driver, which tears down the browser.
    except Exception as exc:
        log(f'worker fatal: {exc}')
        return 1
    finally:
        try:
            srv = SERVER.get('srv')
            if srv is not None:
                srv.shutdown()
                srv.server_close()
        except Exception:
            pass
        log('worker exit')


if __name__ == '__main__':
    raise SystemExit(main())