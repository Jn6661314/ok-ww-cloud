"""Auto-launch the Cloud WuWa Android-UA browser for the stream-window device.

The 「云鸣潮 安卓UA」 preset is a phone-shaped cloud browser window captured by
``PhoneMirrorCaptureMethod``.  Historically that window had to be opened by
hand with a separate harness.  PC cloud play, in contrast, starts its browser
automatically from ``DeviceManager.do_start()``.  This module gives the
Android-UA preset the same auto-start behaviour:

* launch a managed Edge/Chrome app window with Android UA + touch emulation,
  1184x540 viewport inside a fixed 1200x636 outer window;
* serve the local touch bridge on 127.0.0.1:<触摸桥端口>;
* reuse an already-open cloud window (never kill a user's manual window);
* stop the managed browser when switching away from the preset or exiting.
"""
from __future__ import annotations

import atexit
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request

from ok.util.logger import Logger

logger = Logger.get_logger(__name__)

DEFAULT_URL = 'https://mc.kurogames.com/cloud/#/'
DEFAULT_PORT = 9611
CLOUD_WINDOW_PATTERN = re.compile(r'云\s*[·・.]?\s*鸣潮|Cloud\s*[·・.]?\s*Wuthering', re.IGNORECASE)
EXPECTED_WIDTH = 1200
EXPECTED_HEIGHT = 636
# A desktop-UA PC cloud browser is at least 1280x720 viewport (~1280x850 outer);
# the Android-UA window is 1200x636.  This keeps an old PC window from being
# mistaken for the phone window when the user switches modes.
MAX_PHONE_WINDOW_WIDTH = 1400
MAX_PHONE_WINDOW_HEIGHT = 760

_lock = threading.RLock()
_process = None
_port = None
_profile = None
_log_path = None
_last_spawn = 0.0
SPAWN_RETRY_SECONDS = 3.0


def _cloud_config(global_config=None):
    """Read the 云游戏 option dict from an explicit config or the running app."""
    try:
        gc = global_config
        if gc is None:
            from ok import og
            executor = getattr(og, 'executor', None)
            gc = getattr(executor, 'global_config', None)
        if gc is None:
            return {}
        cfg = gc.get_config('云游戏')
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


def configured_port(global_config=None):
    """Touch bridge port from 设置 → 云游戏 → 触摸桥端口 (default 9611)."""
    try:
        raw = (_cloud_config(global_config).get('触摸桥端口') or DEFAULT_PORT)
        port = int(raw)
        return port if 0 < port < 65536 else DEFAULT_PORT
    except (TypeError, ValueError):
        return DEFAULT_PORT


def default_profile():
    """Same persistent profile as the PC cloud browser so logins carry over."""
    return os.path.abspath(os.path.join('cache', 'playwright'))


def worker_script():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cloud_phone_browser_worker.py')


def _is_windows():
    return os.name == 'nt'


def _find_cloud_window():
    """Return (hwnd, outer_width, outer_height) for a visible 云·鸣潮 window."""
    if not _is_windows():
        return 0, 0, 0
    try:
        from ok.util.window import find_hwnd
        result = find_hwnd(CLOUD_WINDOW_PATTERN, None, 0, 0, selected_hwnd=0)
        hwnd = result[1] if result and len(result) > 1 else 0
        width = result[5] if result and len(result) > 5 else 0
        height = result[6] if result and len(result) > 6 else 0
        if hwnd:
            # find_hwnd may report client/cropped dimensions while the browser
            # is still loading; the outer rectangle is what we pin and capture.
            try:
                import ctypes
                import ctypes.wintypes as wt
                rect = wt.RECT()
                if ctypes.windll.user32.GetWindowRect(int(hwnd), ctypes.byref(rect)):
                    width = rect.right - rect.left
                    height = rect.bottom - rect.top
            except Exception:
                pass
        return int(hwnd or 0), int(width or 0), int(height or 0)
    except Exception as exc:
        logger.debug(f'cloud phone: find window failed: {exc}')
        return 0, 0, 0


def _looks_like_phone_window(width, height):
    if width <= 0 or height <= 0:
        return True
    return width <= MAX_PHONE_WINDOW_WIDTH and height <= MAX_PHONE_WINDOW_HEIGHT


def _is_running_unlocked():
    proc = _process
    return proc is not None and proc.poll() is None


def is_running():
    with _lock:
        return _is_running_unlocked()


def bridge_url():
    """URL of the built-in touch bridge while the managed browser is alive."""
    with _lock:
        if not _is_running_unlocked() or not _port:
            return None
        return f'http://127.0.0.1:{_port}/cmd'


def ping(timeout=0.6):
    url = bridge_url()
    if not url:
        return False
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            data = json.loads(resp.read() or b'{}')
            return bool(data.get('ok'))
    except Exception:
        return False


def _kill_profile_browsers(profile, wait=3.0):
    """Kill only browsers holding our app profile (user's own browser untouched)."""
    try:
        from ok.device.capture_methods.browser import kill_profile_browsers
        return kill_profile_browsers(profile, wait=wait)
    except Exception as exc:
        logger.debug(f'cloud phone: kill profile browsers failed: {exc}')
        return 0


def _spawn_worker(port, profile, url):
    log_dir = os.path.join('logs')
    try:
        os.makedirs(log_dir, exist_ok=True)
    except Exception:
        pass
    log_path = os.path.abspath(os.path.join(log_dir, 'cloud_phone_browser.log'))
    cmd = [
        sys.executable, '-u', worker_script(),
        '--port', str(int(port)),
        '--profile', os.path.abspath(profile),
        '--url', url,
        '--parent-pid', str(os.getpid()),
    ]
    kwargs = {
        'cwd': os.getcwd(),
        'stdin': subprocess.DEVNULL,
        'stdout': None,
        'stderr': subprocess.STDOUT,
    }
    if os.name == 'nt':
        kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    fh = open(log_path, 'ab')
    try:
        kwargs['stdout'] = fh
        proc = subprocess.Popen(cmd, **kwargs)
    finally:
        try:
            fh.close()
        except Exception:
            pass
    return proc, log_path


def _wait_for_window_or_exit(proc, timeout):
    """Wait until the cloud window appears (and is pinned) or the worker dies."""
    deadline = time.monotonic() + max(0.0, float(timeout or 0))
    seen_hwnd = 0
    while True:
        hwnd, width, height = _find_cloud_window()
        if hwnd and _looks_like_phone_window(width, height):
            seen_hwnd = hwnd
            # Give the worker's pin loop a moment to size the outer window to
            # 1200x636 before capture binds to it.
            if width >= 1100 and height >= 560:
                return True, hwnd
        if proc is not None and proc.poll() is not None:
            return False, 0
        if time.monotonic() >= deadline:
            return bool(seen_hwnd), seen_hwnd
        time.sleep(0.25)


def ensure_started(global_config=None, url=None, port=None, profile=None, wait_seconds=12.0):
    """Start the managed Android-UA browser if no suitable cloud window exists.

    Called from DeviceManager.do_start() (the same place PC cloud starts its
    browser) and from StartController before reporting "game path missing".
    Returns True if a usable browser is (or was already) available.
    """
    global _process, _port, _profile, _log_path, _last_spawn
    if not _is_windows():
        return False
    with _lock:
        if _is_running_unlocked():
            ok, _hwnd = _wait_for_window_or_exit(_process, wait_seconds)
            return ok
        hwnd, width, height = _find_cloud_window()
        if hwnd and _looks_like_phone_window(width, height):
            logger.info(f'云·鸣潮安卓UA: 复用已打开的云游戏浏览器窗口 hwnd={hwnd} {width}x{height}')
            return True
        if hwnd:
            logger.warning('云·鸣潮安卓UA: 发现不匹配尺寸的云游戏窗口 '
                           f'{width}x{height}, 关闭后按安卓 UA 1200x636 重新打开')
            try:
                _kill_profile_browsers(profile or default_profile())
            except Exception:
                pass
            time.sleep(1.0)
        # Avoid hammering spawn when the worker fails immediately between
        # rapid refresh calls; let a later refresh retry after a short pause.
        if time.monotonic() - _last_spawn < SPAWN_RETRY_SECONDS and _process is not None:
            return False
        port = int(port or configured_port(global_config) or DEFAULT_PORT)
        profile = os.path.abspath(profile or default_profile())
        url = url or DEFAULT_URL
        try:
            proc, log_path = _spawn_worker(port, profile, url)
        except Exception as exc:
            logger.error(f'云·鸣潮安卓UA: 浏览器自动启动失败: {exc}')
            return False
        _process = proc
        _port = port
        _profile = profile
        _log_path = log_path
        _last_spawn = time.monotonic()
        logger.info(f'云·鸣潮安卓UA: 正在自动启动安卓UA浏览器 pid={proc.pid} port={port} profile={profile}')
        ok, hwnd = _wait_for_window_or_exit(proc, wait_seconds)
        if ok:
            logger.info(f'云·鸣潮安卓UA: 浏览器窗口已就绪 hwnd={hwnd}, 触摸桥 http://127.0.0.1:{port}/cmd')
            return True
        if proc.poll() is not None:
            logger.error(f'云·鸣潮安卓UA: 浏览器进程已退出 (code={proc.returncode}), '
                         f'详见日志 {log_path}')
            return False
        logger.warning(f'云·鸣潮安卓UA: 浏览器进程在运行 (pid={proc.pid}), 窗口尚未出现, '
                       f'稍后刷新继续等待; 日志 {log_path}')
        return True


def stop(wait_seconds=4.0):
    """Shut down the managed browser worker.  Safe to call repeatedly."""
    global _process, _port, _profile, _log_path, _last_spawn
    with _lock:
        proc = _process
        port = _port
        profile = _profile
        if proc is None:
            return False
        _process = None
        _port = None
        _profile = None
        _log_path = None
        _last_spawn = 0.0
    if proc.poll() is None and port:
        try:
            req = urllib.request.Request(
                f'http://127.0.0.1:{port}/cmd',
                data=json.dumps({'op': 'shutdown'}).encode('utf-8'),
                headers={'Content-Type': 'application/json'},
            )
            urllib.request.urlopen(req, timeout=1.5).read()
        except Exception:
            pass
    deadline = time.monotonic() + max(0.0, float(wait_seconds or 0))
    forced = False
    try:
        proc.wait(timeout=max(0.1, deadline - time.monotonic()))
    except Exception:
        forced = True
    if proc.poll() is None:
        forced = True
        try:
            proc.terminate()
            proc.wait(timeout=1.5)
        except Exception:
            pass
    if proc.poll() is None:
        forced = True
        try:
            if os.name == 'nt':
                subprocess.run(['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                               timeout=4)
            else:
                proc.kill()
        except Exception:
            pass
    # Only a forced stop can leave browser children behind; a clean worker exit
    # already called ctx.close() and released the profile.
    if forced and profile:
        try:
            _kill_profile_browsers(profile, wait=1.0)
        except Exception:
            pass
    logger.info('云·鸣潮安卓UA: 已停止自动启动的浏览器')
    return True


atexit.register(stop)