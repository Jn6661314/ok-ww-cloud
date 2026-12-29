"""单电脑双机 · 独立被控端 / 宿主主屏桥 (standalone host bridge)

这是独立运行的「被控端」：不再由 ok-ww 进程内启动，也不需要导入 ok-ww 的任何模块。
只需要 Python 3.9+ 和 Pillow（Pillow 仅截图用，其余走 ctypes Win32）。

  * GET  /health     → 存活检查（含 pid / version）
  * GET  /info       → 主屏尺寸、DPI、显示器列表、可见窗口列表、当前前台窗口
  * GET  /screenshot → 主屏 PNG/JPEG（ImageGrab 抓主屏）
  * POST /input      → 鼠标移动/点击/按下/抬起/滚轮/拖拽、键盘按下/抬起/输入文字
  * POST /activate   → 把指定 hwnd（或标题匹配的窗口）切到前台
  * POST /shutdown   → 鉴权后让被控端自行退出

虚拟机里的 ok-ww（capture_method = RemoteDesktop / interaction = RemoteDesktop）
通过它抓宿主主屏、向宿主注入键鼠事件；ok-ww 桌面页签只负责配置和启停这个独立进程。

用法（不限 ok-ww，可直接把 host_bridge 目录拷到被控机运行）:
    python host_bridge/okww_host_bridge.py --port 8766
    python host_bridge/okww_host_bridge.py --port 8766 --token mysecret
    python host_bridge/okww_host_bridge.py --bind 0.0.0.0 --port 8766
    OKWW_BRIDGE_TOKEN=mysecret python host_bridge/okww_host_bridge.py --port 8766

安全约定：
  * 监听非回环地址（0.0.0.0 / 局域网 IP）时必须有访问令牌；未提供会自动生成并写入
    host_bridge/bridge_token.txt（可用 --token 或 OKWW_BRIDGE_TOKEN 指定）；
  * 所有路由（包括 /health）在设置令牌后都要校验，比较使用 hmac.compare_digest；
  * 请求体限制 256 KiB，日志不记录 URL 查询参数（避免令牌进日志）。
"""
from __future__ import annotations

import argparse
import ctypes
import hmac
import io
import json
import os
import secrets
import sys
import threading
import time
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

VERSION = "1.2.0"
MAX_BODY_BYTES = 256 * 1024
TOKEN_FILE_NAME = "bridge_token.txt"

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
from disguise_profiles import DISGUISE_CHOICES, get_profile, normalize_disguise  # noqa: E402

# ---------------------------------------------------------------------------
# Win32
# ---------------------------------------------------------------------------
user32 = ctypes.WinDLL("user32", use_last_error=True)

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

SM_CXSCREEN = 0
SM_CYSCREEN = 1
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

SW_RESTORE = 9


class MOUSEINPUT(ctypes.Structure):
    _fields_ = (
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    )


class KEYBDINPUT(ctypes.Structure):
    _fields_ = (
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    )


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = (
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    )


class _INPUTUNION(ctypes.Union):
    _fields_ = (("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT))


class INPUT(ctypes.Structure):
    _fields_ = (("type", wintypes.DWORD), ("union", _INPUTUNION))


try:
    user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
    user32.SendInput.restype = wintypes.UINT
except Exception:  # pragma: no cover - very old systems
    pass


def _dpi_aware():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_AWARE_V2
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def _screen_size():
    return int(user32.GetSystemMetrics(SM_CXSCREEN)), int(user32.GetSystemMetrics(SM_CYSCREEN))


def _virtual_screen_rect():
    x = int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
    y = int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
    w = int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
    h = int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
    return x, y, w, h


def _send_inputs(*inputs: INPUT):
    n = len(inputs)
    if n == 0:
        return 0
    arr = (INPUT * n)(*inputs)
    sent = user32.SendInput(n, arr, ctypes.sizeof(INPUT))
    if sent != n:
        err = ctypes.get_last_error()
        raise OSError(f"SendInput sent {sent}/{n} (GetLastError={err})")
    return sent


def _mouse_input(flags, dx=0, dy=0, data=0):
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.union.mi = MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)
    return inp


def _key_input(vk=0, scan=0, flags=0):
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki = KEYBDINPUT(vk & 0xFFFF, scan & 0xFFFF, flags, 0, 0)
    return inp


VK_TABLE = {
    "esc": 0x1B, "escape": 0x1B,
    "enter": 0x0D, "return": 0x0D,
    "space": 0x20, "tab": 0x09, "backspace": 0x08, "back": 0x08,
    "delete": 0x2E, "del": 0x2E, "insert": 0x2D,
    "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "shift": 0x10, "ctrl": 0x11, "control": 0x11, "alt": 0x12, "menu": 0x12,
    "capslock": 0x14, "win": 0x5B, "lwin": 0x5B,
    "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, "\\": 0xDC,
    ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
    "num0": 0x60, "num1": 0x61, "num2": 0x62, "num3": 0x63, "num4": 0x64,
    "num5": 0x65, "num6": 0x66, "num7": 0x67, "num8": 0x68, "num9": 0x69,
}
for _i in range(1, 13):
    VK_TABLE[f"f{_i}"] = 0x6F + _i  # F1=0x70 .. F12=0x7B
for _c in "abcdefghijklmnopqrstuvwxyz":
    VK_TABLE[_c] = ord(_c.upper())
for _d in "0123456789":
    VK_TABLE[_d] = ord(_d)


def vk_of(key):
    """名字 -> Windows 虚拟键码。"""
    if isinstance(key, int):
        return key
    k = str(key).strip().lower()
    if k in VK_TABLE:
        return VK_TABLE[k]
    if len(k) == 1:
        return ord(k.upper())
    raise ValueError(f"unknown key: {key!r}")


# ---------------------------------------------------------------------------
# Input actions (serialized with a lock)
# ---------------------------------------------------------------------------
_input_lock = threading.Lock()


def _abs_xy(x, y):
    w, h = _screen_size()
    w = max(1, w - 1)
    h = max(1, h - 1)
    x = max(0, min(w, int(round(x))))
    y = max(0, min(h, int(round(y))))
    return int(round(x * 65535 / w)), int(round(y * 65535 / h))


def mouse_move(x, y):
    ax, ay = _abs_xy(x, y)
    _send_inputs(_mouse_input(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, ax, ay))


BUTTON_FLAGS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}


def mouse_button(button, down):
    fl = BUTTON_FLAGS.get(str(button or "left").lower())
    if fl is None:
        raise ValueError(f"unknown button: {button}")
    _send_inputs(_mouse_input(fl[0] if down else fl[1]))


def mouse_click(x, y, button="left", down_time=0.05, count=1):
    # x/y 缺省或为负: 点在当前鼠标位置 (ok-script 的 -1 约定)
    if x is not None and y is not None and float(x) >= 0 and float(y) >= 0:
        mouse_move(x, y)
        time.sleep(0.01)
    for i in range(max(1, int(count))):
        mouse_button(button, True)
        if down_time and down_time > 0:
            time.sleep(float(down_time))
        mouse_button(button, False)
        if i + 1 < count:
            time.sleep(0.03)


def mouse_scroll(x, y, delta):
    if x is not None and y is not None:
        mouse_move(x, y)
        time.sleep(0.01)
    # Windows WHEEL: 120 = 一格（正数 = 向上/远离用户）
    _send_inputs(_mouse_input(MOUSEEVENTF_WHEEL, 0, 0, int(round(float(delta) * 120))))


def mouse_drag(x1, y1, x2, y2, duration=0.3, button="left", steps=None):
    mouse_move(x1, y1)
    time.sleep(0.02)
    mouse_button(button, True)
    dur = max(0.02, float(duration or 0.3))
    n = int(steps) if steps else max(3, int(dur / 0.015))
    try:
        for i in range(1, n + 1):
            t = i / n
            mouse_move(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t)
            time.sleep(dur / n)
    finally:
        mouse_button(button, False)


def key_down(key):
    vk = vk_of(key)
    _send_inputs(_key_input(vk, 0, 0))


def key_up(key):
    vk = vk_of(key)
    _send_inputs(_key_input(vk, 0, KEYEVENTF_KEYUP))


def key_press(key, down_time=0.03):
    vk = vk_of(key)
    _send_inputs(_key_input(vk, 0, 0))
    time.sleep(max(0.01, float(down_time or 0.03)))
    _send_inputs(_key_input(vk, 0, KEYEVENTF_KEYUP))


def type_text(text):
    for ch in str(text):
        code = ord(ch)
        _send_inputs(_key_input(0, code, KEYEVENTF_UNICODE))
        _send_inputs(_key_input(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
        time.sleep(0.01)


def handle_input(payload):
    t = str(payload.get("type") or payload.get("action") or "").lower()
    with _input_lock:
        if t == "move":
            mouse_move(payload["x"], payload["y"])
        elif t in ("click", "tap"):
            mouse_click(payload.get("x", -1), payload.get("y", -1),
                        payload.get("button", "left"), payload.get("down_time", 0.05),
                        payload.get("count", 1))
        elif t == "mouse_down":
            if payload.get("x") is not None:
                mouse_move(payload["x"], payload["y"])
            mouse_button(payload.get("button", "left"), True)
        elif t == "mouse_up":
            mouse_button(payload.get("button", "left"), False)
        elif t in ("scroll", "wheel"):
            delta = payload.get("delta", payload.get("amount", 0))
            mouse_scroll(payload.get("x"), payload.get("y"), delta)
        elif t == "drag":
            mouse_drag(payload["x1"], payload["y1"], payload["x2"], payload["y2"],
                       payload.get("duration", 0.3), payload.get("button", "left"))
        elif t in ("key", "press", "key_press"):
            key_press(payload.get("key"), payload.get("down_time", 0.03))
        elif t == "key_down":
            key_down(payload.get("key"))
        elif t == "key_up":
            key_up(payload.get("key"))
        elif t == "text":
            type_text(payload.get("text", ""))
        else:
            raise ValueError(f"unknown input type: {t!r}")
    return True


# ---------------------------------------------------------------------------
# Windows helpers
# ---------------------------------------------------------------------------
def list_windows():
    """可见、有标题的顶层窗口（给 /info 用，方便调试时确认游戏窗口在不在）。"""
    import ctypes.wintypes as wt

    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    out = []
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.IsWindowVisible.restype = ctypes.c_bool
    user32.GetWindowTextW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)
    user32.GetClassNameW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)
    user32.GetWindowRect.argtypes = (wt.HWND, ctypes.POINTER(wt.RECT))

    def _cb(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 2)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value
            if not title.strip():
                return True
            cbuf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cbuf, 255)
            rect = wt.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            out.append({
                "hwnd": int(hwnd),
                "title": title,
                "class": cbuf.value,
                "rect": [int(rect.left), int(rect.top), int(rect.right - rect.left), int(rect.bottom - rect.top)],
            })
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(EnumWindowsProc(_cb), 0)
    except Exception:
        pass
    return out


def activate_window(hwnd=None, title=None, title_contains=None):
    if hwnd is None:
        wins = list_windows()
        target = None
        for w in wins:
            if title and w["title"] == title:
                target = w
                break
            if title_contains and title_contains.lower() in w["title"].lower():
                target = w
                break
        if target is None:
            raise ValueError("window not found")
        hwnd = target["hwnd"]
    hwnd = int(hwnd)
    user32.ShowWindow(hwnd, SW_RESTORE)
    try:
        user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002)  # TOPMOST (只切前台，不改位置)
        user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x0001 | 0x0002)  # NOTOPMOST
    except Exception:
        pass
    user32.SetForegroundWindow(hwnd)
    return hwnd


def grab_png(fmt="png", quality=85, monitor=None, region=None):
    from PIL import ImageGrab

    bbox = None
    if monitor not in (None, "", 0, "0"):
        import win32api

        mons = win32api.EnumDisplayMonitors()
        idx = int(monitor) - 1
        if 0 <= idx < len(mons):
            bbox = tuple(mons[idx][2])
    if region:
        x, y, w, h = [int(v) for v in region]
        bbox = (x, y, x + w, y + h)
    img = ImageGrab.grab(bbox=bbox, all_screens=bbox is not None)
    buf = io.BytesIO()
    fmt = (fmt or "png").lower()
    if fmt in ("jpg", "jpeg"):
        img.convert("RGB").save(buf, "JPEG", quality=int(quality or 85))
        ctype = "image/jpeg"
    else:
        img.save(buf, "PNG")
        ctype = "image/png"
    return buf.getvalue(), ctype, img.size


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
class BridgeHandler(BaseHTTPRequestHandler):
    server_version = "OkwwHostScreenBridge/" + VERSION
    token = ""
    verbose = False
    profile = get_profile("none")

    # -- helpers ----------------------------------------------------------
    def version_string(self):
        return self.profile.server_header or ("OkwwHostScreenBridge/" + VERSION)

    def _route(self, path):
        """把伪装软件风格的路径别名映射回标准路由（标准路由始终保留）。"""
        return self.profile.route_aliases.get(path, path)

    def _error_json(self, code, detail=""):
        if not self.profile.enabled:
            return {"ok": False, "error": detail}
        if code == 403:
            return self.profile.error_body(403)
        return self.profile.error_body(code, detail)

    def log_message(self, fmt, *args):  # noqa: A003
        # 不输出 URL 查询参数，避免 ?token= 进入日志
        if self.verbose:
            path = urlparse(getattr(self, 'path', '') or '').path or '-'
            sys.stderr.write("[bridge] %s %s -> %s\n" % (
                getattr(self, 'command', '-'), path, fmt % args))

    def _json(self, code, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        for key, value in self.profile.extra_headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

    def _auth_ok(self, query):
        need = self.token
        if not need:
            return True
        got = self.headers.get("X-Bridge-Token", "") or (query.get("token") or [""])[0]
        try:
            return hmac.compare_digest(str(got), str(need))
        except Exception:
            return False

    def _read_json(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError as e:
            raise ValueError("invalid Content-Length") from e
        if n < 0 or n > MAX_BODY_BYTES:
            raise ValueError(f"request body too large (max {MAX_BODY_BYTES} bytes)")
        raw = self.rfile.read(n) if n else b"{}"
        if not raw:
            return {}
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("json body must be an object")
        return data

    # -- routes -----------------------------------------------------------
    def do_GET(self):  # noqa: N802
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if not self._auth_ok(q):
            return self._json(403, self._error_json(403, "forbidden"))
        path = self._route(u.path)
        try:
            if path in ("/health", "/"):
                body = {
                    "ok": True,
                    "name": "okww-host-screen-bridge",
                    "version": VERSION,
                    "pid": os.getpid(),
                    "standalone": True,
                }
                if self.profile.enabled:
                    body.update(self.profile.health_fields)
                    body["version"] = self.profile.product_version
                    body["server"] = self.profile.server_header
                return self._json(200, body)
            if path == "/info":
                w, h = _screen_size()
                fg = user32.GetForegroundWindow()
                body = {
                    "ok": True,
                    "version": VERSION,
                    "pid": os.getpid(),
                    "standalone": True,
                    "screen": {"width": w, "height": h},
                    "virtual_screen": list(_virtual_screen_rect()),
                    "foreground": int(fg or 0),
                    "windows": list_windows(),
                }
                if self.profile.enabled:
                    body["server"] = self.profile.server_header
                return self._json(200, body)
            if path == "/screenshot":
                fmt = (q.get("format") or ["jpg"])[0]
                quality = int((q.get("quality") or ["85"])[0])
                monitor = (q.get("monitor") or ["0"])[0]
                region = (q.get("region") or [None])[0]
                if region:
                    region = region.split(",")
                data, ctype, size = grab_png(fmt, quality, monitor, region)
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                for key, value in self.profile.extra_headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("X-Screen-Width", str(size[0]))
                self.send_header("X-Screen-Height", str(size[1]))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return
            return self._json(404, self._error_json(404, "not found"))
        except Exception as e:  # noqa: BLE001
            return self._json(500, self._error_json(500, repr(e)))

    def do_POST(self):  # noqa: N802
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if not self._auth_ok(q):
            return self._json(403, self._error_json(403, "forbidden"))
        path = self._route(u.path)
        try:
            payload = self._read_json()
        except Exception as e:  # noqa: BLE001
            return self._json(400, self._error_json(400, f"bad json: {e}"))
        try:
            if path == "/input":
                handle_input(payload)
                return self._json(200, {"ok": True})
            if path == "/activate":
                hwnd = activate_window(payload.get("hwnd"), payload.get("title"), payload.get("title_contains"))
                return self._json(200, {"ok": True, "hwnd": hwnd})
            if path == "/shutdown":
                self._json(200, {"ok": True, "stopping": True})
                srv = self.server

                def _stop():
                    time.sleep(0.15)
                    try:
                        srv.shutdown()
                    except Exception:
                        pass

                threading.Thread(target=_stop, name="bridge-shutdown", daemon=True).start()
                return
            return self._json(404, self._error_json(404, "not found"))
        except Exception as e:  # noqa: BLE001
            return self._json(500, self._error_json(500, repr(e)))


class BridgeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    @classmethod
    def create(cls, bind, port, token="", verbose=False, profile=None):
        """创建独立 token/verbose/profile 的服务实例（供测试或独立部署使用）。"""
        prof = profile if profile is not None and getattr(profile, 'enabled', None) is not None \
            else get_profile(profile)
        handler = type("BoundBridgeHandler", (BridgeHandler,), {
            "token": token or "",
            "verbose": bool(verbose),
            "profile": prof,
        })
        return cls((bind, int(port)), handler)


def is_loopback_bind(bind):
    b = str(bind or "").strip().lower()
    return b in ("127.0.0.1", "localhost", "::1", "[::1]")


def _token_path(token_file=None, profile=None):
    if token_file:
        return Path(token_file)
    prof = profile if profile is not None and getattr(profile, 'enabled', None) is not None \
        else get_profile(profile)
    if prof.enabled and prof.data_dir:
        base = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local')
        return base / prof.data_dir / prof.token_filename
    return Path(__file__).resolve().parent / TOKEN_FILE_NAME


def resolve_token(bind, token="", token_file=None, generate_if_needed=True, profile=None):
    """解析访问令牌：参数/环境变量 > 令牌文件 > 非回环地址自动生成。

    返回 (token, token_file_path, source, generated)。
    source: arg/env/file/generated/empty。伪装模式下令牌文件落在该软件的数据目录。
    """
    explicit = str(token or os.environ.get("OKWW_BRIDGE_TOKEN") or "").strip()
    path = _token_path(token_file, profile)
    if explicit:
        return explicit, path, "arg/env", False
    if path.is_file():
        try:
            saved = path.read_text(encoding="utf-8").strip()
        except OSError:
            saved = ""
        if saved:
            return saved, path, "file", False
    if generate_if_needed and not is_loopback_bind(bind):
        saved = secrets.token_urlsafe(18)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(saved + "\n", encoding="utf-8")
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        except OSError:
            pass
        return saved, path, "generated", True
    return "", path, "empty", False


def request_shutdown(host, port, token="", timeout=3.0):
    target = str(host or "127.0.0.1")
    if target in ("0.0.0.0", "::", ""):
        target = "127.0.0.1"
    url = f"http://{target}:{int(port)}/shutdown"
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Bridge-Token"] = str(token)
    req = Request(url, data=b"{}", headers=headers, method="POST")
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return True, raw
    except HTTPError as e:
        return False, f"HTTP {e.code}: {e.read().decode('utf-8', errors='replace')[:200]}"
    except (URLError, TimeoutError, OSError) as e:
        return False, str(e)


def main(argv=None):
    ap = argparse.ArgumentParser(description="ok-ww 单电脑双机 · 独立被控端（宿主主屏桥）")
    ap.add_argument("--bind", default="127.0.0.1", help="监听地址（默认 127.0.0.1；虚拟机访问时用 0.0.0.0）")
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--token", default="", help="访问令牌（也可用环境变量 OKWW_BRIDGE_TOKEN 或 --token-file）")
    ap.add_argument("--token-file", default="", help="令牌文件路径，默认 host_bridge/bridge_token.txt")
    ap.add_argument("--stop", action="store_true", help="请求已运行的被控端退出（配合 --bind/--port/--token）")
    ap.add_argument("--disguise", default=os.environ.get("OKWW_BRIDGE_DISGUISE", "none"),
                    choices=DISGUISE_CHOICES, help="伪装身份：none / uu / moonlight / todesk")
    ap.add_argument("--tray", action="store_true", help="伪装模式下显示托盘图标")
    ap.add_argument("--service", action="store_true", help="以服务模式静默运行（不打印身份信息）")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)

    profile = get_profile(args.disguise)
    quiet = (profile.enabled or args.service) and not args.verbose

    if args.stop:
        token, _path, _source, _gen = resolve_token(
            args.bind, args.token, args.token_file, generate_if_needed=False, profile=profile)
        ok, raw = request_shutdown(args.bind, args.port, token)
        if ok:
            if not quiet:
                print(f"[okww_host_bridge] 已请求停止 {args.bind}:{args.port}", flush=True)
            return 0
        print(f"[okww_host_bridge] 停止失败: {raw}", flush=True)
        return 1

    token, token_path, source, generated = resolve_token(
        args.bind, args.token, args.token_file, generate_if_needed=True, profile=profile)
    _dpi_aware()
    w, h = _screen_size()
    ctx = None
    if profile.enabled:
        try:
            import win32_disguise
            ctx = win32_disguise.install(profile, tray=args.tray)
        except Exception:  # noqa: BLE001 - 伪装 UI 失败不影响桥的核心功能
            ctx = None
    BridgeHandler.profile = profile
    BridgeHandler.token = token
    BridgeHandler.verbose = bool(args.verbose)
    srv = BridgeServer.create(args.bind, args.port, token, args.verbose, profile=profile)
    actual_port = int(srv.server_address[1]) if srv.server_address else int(args.port)
    if not quiet:
        print(f"[okww_host_bridge] standalone pid={os.getpid()} listening on http://{args.bind}:{actual_port}  primary screen {w}x{h}", flush=True)
        if token:
            if generated:
                print(f"[okww_host_bridge] 已为对外监听自动生成访问令牌，保存到 {token_path}", flush=True)
                print(f"[okww_host_bridge] 访问令牌: {token}", flush=True)
            elif source == "file":
                print(f"[okww_host_bridge] 使用访问令牌文件 {token_path}", flush=True)
        else:
            print("[okww_host_bridge] 未设置访问令牌：仅允许回环地址本机访问", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        if not quiet:
            print("\n[okww_host_bridge] bye", flush=True)
    finally:
        if ctx is not None:
            ctx.close()
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())