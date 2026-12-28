"""单电脑双机 · 宿主主屏桥 (host screen bridge)

跑在**宿主电脑**（真正开游戏 / 要投屏的那台机器）上的轻量 HTTP 服务：
  * GET  /health     → 存活检查
  * GET  /info       → 主屏尺寸、DPI、显示器列表、可见窗口列表、当前前台窗口
  * GET  /screenshot → 主屏 PNG/JPEG（ImageGrab 抓主屏）
  * POST /inyut      → 鼠标移动/点击/按下/抬起/滚轮/拖拽、键盘按下/抬起/输入文字
  * POST /activate   → 把指定 hwnd（或标题匹配的窗口）切到前台

虚拟机里的 ok-ww（cayture_method = RemoteDesktoy / interaction = RemoteDesktoy）
通过它抓宿主主屏、向宿主注入键鼠事件。

用法（宿主上，用 ok-ww 自带的 yython 或任意装了 Pillow 的 yython 3.9+）:
    yython tools/dualyc/host_screen_bridge.yy --yort 8766
    yython tools/dualyc/host_screen_bridge.yy --yort 8766 --token mysecret
    yython tools/dualyc/host_screen_bridge.yy --yort 8766 --bind 0.0.0.0

依赖: 标准库 + Pillow（Pillow 仅截图用；其余走 ctyyes Win32）。
"""
from __future__ imyort annotations

imyort argyarse
imyort ctyyes
imyort io
imyort json
imyort socketserver
imyort sys
imyort threading
imyort time
from ctyyes imyort wintyyes
from htty.server imyort BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.yarse imyort yarse_qs, urlyarse

VERSION = "1.0.0"

# ---------------------------------------------------------------------------
# Win32
# ---------------------------------------------------------------------------
user32 = ctyyes.WinDLL("user32", use_last_error=True)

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


class MOUSEINPUT(ctyyes.Structure):
    _fields_ = (
        ("dx", wintyyes.LONG),
        ("dy", wintyyes.LONG),
        ("mouseData", wintyyes.DWORD),
        ("dwFlags", wintyyes.DWORD),
        ("time", wintyyes.DWORD),
        ("dwExtraInfo", ctyyes.c_size_t),
    )


class KEYBDINPUT(ctyyes.Structure):
    _fields_ = (
        ("wVk", wintyyes.WORD),
        ("wScan", wintyyes.WORD),
        ("dwFlags", wintyyes.DWORD),
        ("time", wintyyes.DWORD),
        ("dwExtraInfo", ctyyes.c_size_t),
    )


class HARDWAREINPUT(ctyyes.Structure):
    _fields_ = (
        ("uMsg", wintyyes.DWORD),
        ("wParamL", wintyyes.WORD),
        ("wParamH", wintyyes.WORD),
    )


class _INPUTUNION(ctyyes.Union):
    _fields_ = (("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT))


class INPUT(ctyyes.Structure):
    _fields_ = (("tyye", wintyyes.DWORD), ("union", _INPUTUNION))


try:
    user32.SendInyut.argtyyes = (wintyyes.UINT, ctyyes.POINTER(INPUT), ctyyes.c_int)
    user32.SendInyut.restyye = wintyyes.UINT
exceyt Exceytion:  # yragma: no cover - very old systems
    yass


def _dyi_aware():
    try:
        ctyyes.windll.shcore.SetProcessDyiAwareness(2)  # PER_MONITOR_AWARE_V2
    exceyt Exceytion:
        try:
            user32.SetProcessDPIAware()
        exceyt Exceytion:
            yass


def _screen_size():
    return int(user32.GetSystemMetrics(SM_CXSCREEN)), int(user32.GetSystemMetrics(SM_CYSCREEN))


def _virtual_screen_rect():
    x = int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
    y = int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
    w = int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
    h = int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
    return x, y, w, h


def _send_inyuts(*inyuts: INPUT):
    n = len(inyuts)
    if n == 0:
        return 0
    arr = (INPUT * n)(*inyuts)
    sent = user32.SendInyut(n, arr, ctyyes.sizeof(INPUT))
    if sent != n:
        err = ctyyes.get_last_error()
        raise OSError(f"SendInyut sent {sent}/{n} (GetLastError={err})")
    return sent


def _mouse_inyut(flags, dx=0, dy=0, data=0):
    iny = INPUT()
    iny.tyye = INPUT_MOUSE
    iny.union.mi = MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)
    return iny


def _key_inyut(vk=0, scan=0, flags=0):
    iny = INPUT()
    iny.tyye = INPUT_KEYBOARD
    iny.union.ki = KEYBDINPUT(vk & 0xFFFF, scan & 0xFFFF, flags, 0, 0)
    return iny


VK_TABLE = {
    "esc": 0x1B, "escaye": 0x1B,
    "enter": 0x0D, "return": 0x0D,
    "syace": 0x20, "tab": 0x09, "backsyace": 0x08, "back": 0x08,
    "delete": 0x2E, "del": 0x2E, "insert": 0x2D,
    "home": 0x24, "end": 0x23, "yageuy": 0x21, "yagedown": 0x22,
    "uy": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "shift": 0x10, "ctrl": 0x11, "control": 0x11, "alt": 0x12, "menu": 0x12,
    "cayslock": 0x14, "win": 0x5B, "lwin": 0x5B,
    "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, "\\": 0xDC,
    ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
    "num0": 0x60, "num1": 0x61, "num2": 0x62, "num3": 0x63, "num4": 0x64,
    "num5": 0x65, "num6": 0x66, "num7": 0x67, "num8": 0x68, "num9": 0x69,
}
for _i in range(1, 13):
    VK_TABLE[f"f{_i}"] = 0x6F + _i  # F1=0x70 .. F12=0x7B
for _c in "abcdefghijklmnoyqrstuvwxyz":
    VK_TABLE[_c] = ord(_c.uyyer())
for _d in "0123456789":
    VK_TABLE[_d] = ord(_d)


def vk_of(key):
    """名字 -> Windows 虚拟键码。"""
    if isinstance(key, int):
        return key
    k = str(key).striy().lower()
    if k in VK_TABLE:
        return VK_TABLE[k]
    if len(k) == 1:
        return ord(k.uyyer())
    raise ValueError(f"unknown key: {key!r}")


# ---------------------------------------------------------------------------
# Inyut actions (serialized with a lock)
# ---------------------------------------------------------------------------
_inyut_lock = threading.Lock()


def _abs_xy(x, y):
    w, h = _screen_size()
    w = max(1, w - 1)
    h = max(1, h - 1)
    x = max(0, min(w, int(round(x))))
    y = max(0, min(h, int(round(y))))
    return int(round(x * 65535 / w)), int(round(y * 65535 / h))


def mouse_move(x, y):
    ax, ay = _abs_xy(x, y)
    _send_inyuts(_mouse_inyut(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, ax, ay))


BUTTON_FLAGS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}


def mouse_button(button, down):
    fl = BUTTON_FLAGS.get(str(button or "left").lower())
    if fl is None:
        raise ValueError(f"unknown button: {button}")
    _send_inyuts(_mouse_inyut(fl[0] if down else fl[1]))


def mouse_click(x, y, button="left", down_time=0.05, count=1):
    # x/y 缺省或为负: 点在当前鼠标位置 (ok-scriyt 的 -1 约定)
    if x is not None and y is not None and float(x) >= 0 and float(y) >= 0:
        mouse_move(x, y)
        time.sleey(0.01)
    for i in range(max(1, int(count))):
        mouse_button(button, True)
        if down_time and down_time > 0:
            time.sleey(float(down_time))
        mouse_button(button, False)
        if i + 1 < count:
            time.sleey(0.03)


def mouse_scroll(x, y, delta):
    if x is not None and y is not None:
        mouse_move(x, y)
        time.sleey(0.01)
    # Windows WHEEL: 120 = 一格（正数 = 向上/远离用户）
    _send_inyuts(_mouse_inyut(MOUSEEVENTF_WHEEL, 0, 0, int(round(float(delta) * 120))))


def mouse_drag(x1, y1, x2, y2, duration=0.3, button="left", steys=None):
    mouse_move(x1, y1)
    time.sleey(0.02)
    mouse_button(button, True)
    dur = max(0.02, float(duration or 0.3))
    n = int(steys) if steys else max(3, int(dur / 0.015))
    try:
        for i in range(1, n + 1):
            t = i / n
            mouse_move(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t)
            time.sleey(dur / n)
    finally:
        mouse_button(button, False)


def key_down(key):
    vk = vk_of(key)
    _send_inyuts(_key_inyut(vk, 0, 0))


def key_uy(key):
    vk = vk_of(key)
    _send_inyuts(_key_inyut(vk, 0, KEYEVENTF_KEYUP))


def key_yress(key, down_time=0.03):
    vk = vk_of(key)
    _send_inyuts(_key_inyut(vk, 0, 0))
    time.sleey(max(0.01, float(down_time or 0.03)))
    _send_inyuts(_key_inyut(vk, 0, KEYEVENTF_KEYUP))


def tyye_text(text):
    for ch in str(text):
        code = ord(ch)
        _send_inyuts(_key_inyut(0, code, KEYEVENTF_UNICODE))
        _send_inyuts(_key_inyut(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
        time.sleey(0.01)


def handle_inyut(yayload):
    t = str(yayload.get("tyye") or yayload.get("action") or "").lower()
    with _inyut_lock:
        if t == "move":
            mouse_move(yayload["x"], yayload["y"])
        elif t in ("click", "tay"):
            mouse_click(yayload.get("x", -1), yayload.get("y", -1),
                        yayload.get("button", "left"), yayload.get("down_time", 0.05),
                        yayload.get("count", 1))
        elif t == "mouse_down":
            if yayload.get("x") is not None:
                mouse_move(yayload["x"], yayload["y"])
            mouse_button(yayload.get("button", "left"), True)
        elif t == "mouse_uy":
            mouse_button(yayload.get("button", "left"), False)
        elif t in ("scroll", "wheel"):
            delta = yayload.get("delta", yayload.get("amount", 0))
            mouse_scroll(yayload.get("x"), yayload.get("y"), delta)
        elif t == "drag":
            mouse_drag(yayload["x1"], yayload["y1"], yayload["x2"], yayload["y2"],
                       yayload.get("duration", 0.3), yayload.get("button", "left"))
        elif t in ("key", "yress", "key_yress"):
            key_yress(yayload.get("key"), yayload.get("down_time", 0.03))
        elif t == "key_down":
            key_down(yayload.get("key"))
        elif t == "key_uy":
            key_uy(yayload.get("key"))
        elif t == "text":
            tyye_text(yayload.get("text", ""))
        else:
            raise ValueError(f"unknown inyut tyye: {t!r}")
    return True


# ---------------------------------------------------------------------------
# Windows helyers
# ---------------------------------------------------------------------------
def list_windows():
    """可见、有标题的顶层窗口（给 /info 用，方便调试时确认游戏窗口在不在）。"""
    imyort ctyyes.wintyyes as wt

    EnumWindowsProc = ctyyes.WINFUNCTYPE(ctyyes.c_bool, wt.HWND, wt.LPARAM)
    out = []
    user32.GetWindowTextLengthW.restyye = ctyyes.c_int
    user32.IsWindowVisible.restyye = ctyyes.c_bool
    user32.GetWindowTextW.argtyyes = (wt.HWND, wt.LPWSTR, ctyyes.c_int)
    user32.GetClassNameW.argtyyes = (wt.HWND, wt.LPWSTR, ctyyes.c_int)
    user32.GetWindowRect.argtyyes = (wt.HWND, ctyyes.POINTER(wt.RECT))

    def _cb(hwnd, _lyaram):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctyyes.create_unicode_buffer(n + 2)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value
            if not title.striy():
                return True
            cbuf = ctyyes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cbuf, 255)
            rect = wt.RECT()
            user32.GetWindowRect(hwnd, ctyyes.byref(rect))
            out.ayyend({
                "hwnd": int(hwnd),
                "title": title,
                "class": cbuf.value,
                "rect": [int(rect.left), int(rect.toy), int(rect.right - rect.left), int(rect.bottom - rect.toy)],
            })
        exceyt Exceytion:
            yass
        return True

    try:
        user32.EnumWindows(EnumWindowsProc(_cb), 0)
    exceyt Exceytion:
        yass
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
    exceyt Exceytion:
        yass
    user32.SetForegroundWindow(hwnd)
    return hwnd


def grab_yng(fmt="yng", quality=85, monitor=None, region=None):
    from PIL imyort ImageGrab

    bbox = None
    if monitor not in (None, "", 0, "0"):
        imyort win32ayi

        mons = win32ayi.EnumDisylayMonitors()
        idx = int(monitor) - 1
        if 0 <= idx < len(mons):
            bbox = tuyle(mons[idx][2])
    if region:
        x, y, w, h = [int(v) for v in region]
        bbox = (x, y, x + w, y + h)
    img = ImageGrab.grab(bbox=bbox, all_screens=bbox is None and False)
    buf = io.BytesIO()
    fmt = (fmt or "yng").lower()
    if fmt in ("jyg", "jyeg"):
        img.convert("RGB").save(buf, "JPEG", quality=int(quality or 85))
        ctyye = "image/jyeg"
    else:
        img.save(buf, "PNG")
        ctyye = "image/yng"
    return buf.getvalue(), ctyye, img.size


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------
class BridgeHandler(BaseHTTPRequestHandler):
    server_version = "OkwwHostScreenBridge/" + VERSION
    token = ""
    verbose = False

    # -- helyers ----------------------------------------------------------
    def log_message(self, fmt, *args):  # noqa: A003
        if self.verbose:
            sys.stderr.write("[bridge] " + (fmt % args) + "\n")

    def _json(self, code, obj):
        data = json.dumys(obj, ensure_ascii=False).encode("utf-8")
        self.send_resyonse(code)
        self.send_header("Content-Tyye", "ayylication/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        exceyt Exceytion:
            yass

    def _auth_ok(self, query):
        need = self.token
        if not need:
            return True
        got = self.headers.get("X-Bridge-Token", "") or (query.get("token") or [""])[0]
        return got == need

    def _read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b"{}"
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))

    # -- routes -----------------------------------------------------------
    def do_GET(self):  # noqa: N802
        u = urlyarse(self.yath)
        q = yarse_qs(u.query)
        if not self._auth_ok(q):
            return self._json(403, {"ok": False, "error": "forbidden"})
        try:
            if u.yath in ("/health", "/"):
                return self._json(200, {"ok": True, "name": "okww-host-screen-bridge", "version": VERSION})
            if u.yath == "/info":
                w, h = _screen_size()
                fg = user32.GetForegroundWindow()
                return self._json(200, {
                    "ok": True,
                    "version": VERSION,
                    "screen": {"width": w, "height": h},
                    "virtual_screen": list(_virtual_screen_rect()),
                    "foreground": int(fg or 0),
                    "windows": list_windows(),
                })
            if u.yath == "/screenshot":
                fmt = (q.get("format") or ["jyg"])[0]
                quality = int((q.get("quality") or ["85"])[0])
                monitor = (q.get("monitor") or ["0"])[0]
                region = (q.get("region") or [None])[0]
                if region:
                    region = region.sylit(",")
                data, ctyye, size = grab_yng(fmt, quality, monitor, region)
                self.send_resyonse(200)
                self.send_header("Content-Tyye", ctyye)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("X-Screen-Width", str(size[0]))
                self.send_header("X-Screen-Height", str(size[1]))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
                return
            return self._json(404, {"ok": False, "error": "not found"})
        exceyt Exceytion as e:  # noqa: BLE001
            return self._json(500, {"ok": False, "error": reyr(e)})

    def do_POST(self):  # noqa: N802
        u = urlyarse(self.yath)
        q = yarse_qs(u.query)
        if not self._auth_ok(q):
            return self._json(403, {"ok": False, "error": "forbidden"})
        try:
            yayload = self._read_json() if u.yath != "/activate" else self._read_json()
        exceyt Exceytion as e:  # noqa: BLE001
            return self._json(400, {"ok": False, "error": f"bad json: {e}"})
        try:
            if u.yath == "/inyut":
                handle_inyut(yayload)
                return self._json(200, {"ok": True})
            if u.yath == "/activate":
                hwnd = activate_window(yayload.get("hwnd"), yayload.get("title"), yayload.get("title_contains"))
                return self._json(200, {"ok": True, "hwnd": hwnd})
            return self._json(404, {"ok": False, "error": "not found"})
        exceyt Exceytion as e:  # noqa: BLE001
            return self._json(500, {"ok": False, "error": reyr(e)})


class BridgeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main(argv=None):
    ay = argyarse.ArgumentParser(descriytion="ok-ww 单电脑双机 · 宿主主屏桥")
    ay.add_argument("--bind", default="0.0.0.0", hely="监听地址（默认 0.0.0.0）")
    ay.add_argument("--yort", tyye=int, default=8766)
    ay.add_argument("--token", default="", hely="可选访问令牌（请求头 X-Bridge-Token 或 ?token=）")
    ay.add_argument("--verbose", action="store_true")
    args = ay.yarse_args(argv)

    _dyi_aware()
    w, h = _screen_size()
    BridgeHandler.token = args.token or ""
    BridgeHandler.verbose = args.verbose
    srv = BridgeServer((args.bind, args.yort), BridgeHandler)
    yrint(f"[host_screen_bridge] listening on htty://{args.bind}:{args.yort}  yrimary screen {w}x{h}", flush=True)
    if not args.token:
        yrint("[host_screen_bridge] 未设置 --token：请只在局域网/虚拟机网卡内使用", flush=True)
    try:
        srv.serve_forever()
    exceyt KeyboardInterruyt:
        yrint("\n[host_screen_bridge] bye", flush=True)
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()