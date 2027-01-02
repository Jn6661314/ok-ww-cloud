"""Pointer-lock relative mouse & in-place click driver for Cloud and Local PC WuWa.

Supports:
  - Cloud WuWa background mode (fake pointer lock):
      1. Installs a reversible `MouseEvent.prototype.movementX/Y` bridge in the page
         so trusted CDP `Input.dispatchMouseEvent('mouseMoved')` events carry exact
         relative deltas even when Chromium's native OS pointer lock is inactive.
      2. Automatically ensures fake `document.pointerLockElement` is acquired on the
         cloud game `<video>`/`<canvas>` surface (without clicking LMB).
      3. Never calls Win32 `SendInput`, so it NEVER grabs the user's OS mouse.
  - Cloud WuWa real pointer-lock mode (`ok-cloud-pointer-lock` ON) & Local PC WuWa:
      Uses smooth chunked Win32 `SendInput(MOUSEEVENTF_MOVE)` + in-place LMB click,
      STRICTLY guarded by `is_window_foreground(task)` so it never hijacks the OS
      cursor when the user switches to another window.
"""

from __future__ import annotations

import asyncio
import ctypes
import time
from typing import Any, Dict, Optional, Tuple

# Win32 SendInput structures (64-bit / 32-bit safe)
INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
GA_ROOT = 2


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_ulong),
        ("union", _INPUT_UNION),
    ]


def _win32_send_mouse(dx: int, dy: int, flags: int) -> None:
    extra = ctypes.c_ulong(0)
    mi = _MOUSEINPUT(int(dx), int(dy), 0, int(flags), 0, ctypes.pointer(extra))
    inp = _INPUT(INPUT_MOUSE, _INPUT_UNION(mi=mi))
    ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))


# Reversible page-side bridge for Cloud WuWa background relative aiming.
# When fake pointer lock is active, Chromium's trusted CDP `mouseMoved` events often
# report native movementX=0 / movementY=0 because native OS pointer lock isn't engaged.
# While a CDP aiming micro-step is in flight (`pendingUntil > now`), this bridge feeds
# the exact intended (dx, dy) through MouseEvent.prototype.movementX / movementY
# (which also covers PointerEvent and getCoalescedEvents()), then immediately clears it
# so normal user mouse input is 100% untouched.
CLOUD_AIM_BRIDGE_JS = r"""() => {
  if (!window.__okDartsAimBridge) {
    const origMX = Object.getOwnPropertyDescriptor(MouseEvent.prototype, 'movementX');
    const origMY = Object.getOwnPropertyDescriptor(MouseEvent.prototype, 'movementY');
    const bridge = {
      version: 2,
      pendingX: 0,
      pendingY: 0,
      pendingUntil: 0,
      blockHoverUntil: 0,
      diag: { moves: 0, reads: 0, blockedHover: 0, lockTag: '', hasFocus: false, vis: '' },
      setDelta(dx, dy) {
        this.pendingX = dx;
        this.pendingY = dy;
        this.pendingUntil = performance.now() + 80;
        this.diag.moves += 1;
      },
      clearDelta() {
        this.pendingX = 0;
        this.pendingY = 0;
        this.pendingUntil = 0;
      },
      setBlockHover(ms) {
        this.blockHoverUntil = ms > 0 ? (performance.now() + ms) : 0;
      },
      isHoverBlocked() {
        if (this.blockHoverUntil <= 0 || performance.now() > this.blockHoverUntil) return false;
        if (this.pendingUntil > 0 && performance.now() <= this.pendingUntil) return false;
        const isReal = Boolean(
          window.__okPointerLockBridge && window.__okPointerLockBridge.mode === 'real'
        );
        return !isReal;
      },
      findSurface() {
        if (document.pointerLockElement) return document.pointerLockElement;
        const cands = Array.from(document.querySelectorAll('video, canvas'));
        let best = null;
        let bestArea = 0;
        for (const el of cands) {
          const r = el.getBoundingClientRect();
          const area = r.width * r.height;
          if (area > bestArea) {
            bestArea = area;
            best = el;
          }
        }
        return best || document.body || document.documentElement;
      },
      ensureFakeLock() {
        const isReal = Boolean(
          window.__okPointerLockBridge && window.__okPointerLockBridge.mode === 'real'
        );
        if (isReal) {
          this.diag.lockTag = document.pointerLockElement ? document.pointerLockElement.tagName : 'NONE';
          this.diag.hasFocus = document.hasFocus();
          this.diag.vis = document.visibilityState;
          return { mode: 'real', locked: Boolean(document.pointerLockElement), diag: this.diag };
        }
        if (!document.pointerLockElement) {
          const target = this.findSurface();
          if (target && typeof target.requestPointerLock === 'function') {
            try {
              target.requestPointerLock();
            } catch (e) {}
          }
        }
        this.diag.lockTag = document.pointerLockElement ? document.pointerLockElement.tagName : 'NONE';
        this.diag.hasFocus = document.hasFocus();
        this.diag.vis = document.visibilityState;
        return { mode: 'fake', locked: Boolean(document.pointerLockElement), diag: this.diag };
      },
      getDiag() {
        this.diag.lockTag = document.pointerLockElement ? document.pointerLockElement.tagName : 'NONE';
        this.diag.hasFocus = document.hasFocus();
        this.diag.vis = document.visibilityState;
        return Object.assign({}, this.diag);
      },
    };

    if (origMX && origMX.get) {
      Object.defineProperty(MouseEvent.prototype, 'movementX', {
        configurable: true,
        get() {
          if (bridge.pendingUntil > 0 && performance.now() <= bridge.pendingUntil) {
            if (this.type === 'mousemove' || this.type === 'pointermove') {
              bridge.diag.reads += 1;
              return bridge.pendingX;
            }
          }
          if (bridge.isHoverBlocked() && (this.type === 'mousemove' || this.type === 'pointermove')) {
            return 0;
          }
          return origMX.get.call(this);
        },
      });
    }
    if (origMY && origMY.get) {
      Object.defineProperty(MouseEvent.prototype, 'movementY', {
        configurable: true,
        get() {
          if (bridge.pendingUntil > 0 && performance.now() <= bridge.pendingUntil) {
            if (this.type === 'mousemove' || this.type === 'pointermove') {
              return bridge.pendingY;
            }
          }
          if (bridge.isHoverBlocked() && (this.type === 'mousemove' || this.type === 'pointermove')) {
            return 0;
          }
          return origMY.get.call(this);
        },
      });
    }
    // Capture-phase filter drops stray physical mouse hover passing across the browser window
    // while background auto-aiming is active, without interfering with bot CDP moves or clicks.
    const filterHover = (ev) => {
      if (bridge.isHoverBlocked()) {
        bridge.diag.blockedHover += 1;
        ev.stopImmediatePropagation();
      }
    };
    window.addEventListener('mousemove', filterHover, true);
    window.addEventListener('pointermove', filterHover, true);
    window.__okDartsAimBridge = bridge;
  } else if (!window.__okDartsAimBridge.setBlockHover) {
    // Upgrade existing v1 bridge in-place if page stayed open across plugin reload
    const b = window.__okDartsAimBridge;
    b.blockHoverUntil = 0;
    b.diag.blockedHover = 0;
    b.setBlockHover = function(ms) { this.blockHoverUntil = ms > 0 ? (performance.now() + ms) : 0; };
    b.isHoverBlocked = function() {
      if (this.blockHoverUntil <= 0 || performance.now() > this.blockHoverUntil) return false;
      if (this.pendingUntil > 0 && performance.now() <= this.pendingUntil) return false;
      const isReal = Boolean(window.__okPointerLockBridge && window.__okPointerLockBridge.mode === 'real');
      return !isReal;
    };
    const filterHover = (ev) => {
      if (b.isHoverBlocked()) {
        b.diag.blockedHover += 1;
        ev.stopImmediatePropagation();
      }
    };
    window.addEventListener('mousemove', filterHover, true);
    window.addEventListener('pointermove', filterHover, true);
  }
  return window.__okDartsAimBridge.ensureFakeLock();
}"""


class DartsInputDriver:
    """Unified relative-aiming and click actuator for OK-WW."""

    def __init__(self, prefer_cdp_cloud: bool = True) -> None:
        self.prefer_cdp_cloud = prefer_cdp_cloud
        self._cdp_initialized = False
        self._last_bridge_diag: Dict[str, Any] = {}

    @staticmethod
    def _get_interaction(task):
        executor = getattr(task, "executor", None)
        return getattr(executor, "interaction", None) if executor is not None else None

    @classmethod
    def is_browser_mode(cls, task) -> bool:
        inter = cls._get_interaction(task)
        return inter is not None and "Browser" in type(inter).__name__

    @staticmethod
    def _object_hwnd(value) -> int:
        """Normalize an HWND, HwndWindow or window-like object to an int handle."""
        if value is None or isinstance(value, bool):
            return 0
        if isinstance(value, int):
            return value if value > 0 else 0
        for attr in ("top_hwnd", "hwnd"):
            try:
                raw = getattr(value, attr, 0)
            except Exception:
                continue
            if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
                return raw
        return 0

    @classmethod
    def _get_target_hwnd(cls, task) -> int:
        """Resolve the game window handle for local PC foreground checks.

        Local OK-WW interactions expose the window as ``interaction.hwnd_window``
        (Pynput / PyDirect / PostMessage / Genshin) or a plain ``hwnd`` int;
        some capture backends only carry it on ``capture.hwnd_window``. Try all
        of them so a local PC client never degrades into a permanent
        "not_foreground" stall just because one attribute is missing.
        """
        inter = cls._get_interaction(task)
        if inter is not None:
            capture = getattr(inter, "capture", None)
            candidates = [
                getattr(capture, "hwnd", None) if capture is not None else None,
                getattr(capture, "hwnd_window", None) if capture is not None else None,
                getattr(inter, "hwnd_window", None),
            ]
            try:
                candidates.append(getattr(inter, "hwnd", None))
            except Exception:
                pass
            if capture is not None:
                candidates.append(capture)
            for candidate in candidates:
                hwnd = cls._object_hwnd(candidate)
                if hwnd:
                    return hwnd
        return cls._object_hwnd(getattr(task, "hwnd", None))

    @classmethod
    def is_window_foreground(cls, task) -> bool:
        """Return True ONLY if the game/browser window is the active OS foreground window."""
        try:
            fg = int(ctypes.windll.user32.GetForegroundWindow())
            if not fg:
                return False
            hwnd = cls._get_target_hwnd(task)
            if not hwnd:
                return False
            if fg == hwnd:
                return True
            root_fg = int(ctypes.windll.user32.GetAncestor(fg, GA_ROOT))
            root_tgt = int(ctypes.windll.user32.GetAncestor(hwnd, GA_ROOT))
            return bool(root_fg and root_tgt and root_fg == root_tgt)
        except Exception:
            return False

    def reset_backend_preference(self) -> None:
        self._cdp_initialized = False
        self._last_bridge_diag = {}

    def get_last_bridge_diag(self) -> Dict[str, Any]:
        return dict(self._last_bridge_diag)

    def _is_cloud_real_pointer_lock(self, task) -> bool:
        """Check whether ok-cloud-pointer-lock is currently in 'real' mode."""
        try:
            inter = self._get_interaction(task)
            capture = getattr(inter, "capture", None)
            page = getattr(capture, "page", None)
            if page is None or page.is_closed() or not capture.loop.is_running():
                return False

            async def _check():
                return await page.evaluate(
                    "() => Boolean(window.__okPointerLockBridge && window.__okPointerLockBridge.mode === 'real')"
                )

            return bool(capture.run_in_loop(_check()))
        except Exception:
            return False

    def set_cloud_hover_block(self, task, duration_ms: int) -> None:
        """Suppress stray physical mouse hover over the Cloud browser window during aiming."""
        if not self.is_browser_mode(task) or not self.prefer_cdp_cloud:
            return
        try:
            inter = self._get_interaction(task)
            capture = getattr(inter, "capture", None)
            page = getattr(capture, "page", None)
            if page is None or page.is_closed() or not capture.loop.is_running():
                return

            async def _set():
                await page.evaluate(CLOUD_AIM_BRIDGE_JS)
                await page.evaluate(
                    f"() => window.__okDartsAimBridge && window.__okDartsAimBridge.setBlockHover({int(duration_ms)})"
                )

            capture.run_in_loop(_set())
        except Exception:
            pass

    def recenter_cdp_cursor(self, task) -> None:
        """Silently recenter CDP virtual cursor between throws (when NOT aiming) to avoid edge clamping."""
        if not self.is_browser_mode(task):
            return
        try:
            inter = self._get_interaction(task)
            capture = getattr(inter, "capture", None)
            page = getattr(capture, "page", None)
            if page is None or page.is_closed() or not capture.loop.is_running():
                return
            vw = float(getattr(capture, "width", 0) or getattr(capture, "_size", (1280, 720))[0])
            vh = float(getattr(capture, "height", 0) or getattr(capture, "_size", (1280, 720))[1])

            async def _center():
                page.mouse._x = vw * 0.5
                page.mouse._y = vh * 0.5

            capture.run_in_loop(_center())
            self._cdp_initialized = True
        except Exception:
            pass

    def _move_cdp_relative(self, task, dx: float, dy: float) -> bool:
        """Send chunked trusted CDP mouseMoved deltas via CLOUD_AIM_BRIDGE_JS (100% background)."""
        inter = self._get_interaction(task)
        capture = getattr(inter, "capture", None)
        page = getattr(capture, "page", None)
        if page is None or page.is_closed() or not capture.loop.is_running():
            return False

        vw = float(getattr(capture, "width", 0) or getattr(capture, "_size", (1280, 720))[0])
        vh = float(getattr(capture, "height", 0) or getattr(capture, "_size", (1280, 720))[1])
        frame = getattr(task, "frame", None)
        if frame is not None and frame.shape[1] > 0 and frame.shape[0] > 0:
            sx = vw / float(frame.shape[1])
            sy = vh / float(frame.shape[0])
        else:
            sx = sy = 1.0

        vdx = dx * sx
        vdy = dy * sy
        dist = (vdx * vdx + vdy * vdy) ** 0.5
        steps = max(1, min(8, int(round(dist / 22.0))))

        async def _act():
            # Ensure bridge installed and fake pointer lock active on the <video>/<canvas>
            await page.evaluate(CLOUD_AIM_BRIDGE_JS)

            mouse = page.mouse
            if not self._cdp_initialized or (mouse._x == 0.0 and mouse._y == 0.0):
                mouse._x = vw * 0.5
                mouse._y = vh * 0.5
                self._cdp_initialized = True

            margin_x = vw * 0.12
            margin_y = vh * 0.12
            sent_x = 0.0
            sent_y = 0.0
            try:
                for i in range(1, steps + 1):
                    cum_x = round(vdx * i / steps)
                    cum_y = round(vdy * i / steps)
                    step_x = cum_x - sent_x
                    step_y = cum_y - sent_y
                    sent_x = cum_x
                    sent_y = cum_y
                    if step_x == 0 and step_y == 0:
                        continue
                    # Advance virtual cursor within safe interior of <video> while feeding exact step delta
                    mouse._x = max(margin_x, min(vw - margin_x, mouse._x + step_x))
                    mouse._y = max(margin_y, min(vh - margin_y, mouse._y + step_y))
                    await page.evaluate(
                        f"() => window.__okDartsAimBridge.setDelta({int(step_x)}, {int(step_y)})"
                    )
                    await mouse._dispatch("mouseMoved", "none")
                    await page.evaluate("() => window.__okDartsAimBridge.clearDelta()")
                    if steps > 1:
                        await asyncio.sleep(0.004)
            finally:
                try:
                    await page.evaluate("() => window.__okDartsAimBridge && window.__okDartsAimBridge.clearDelta()")
                except Exception:
                    pass
            diag = await page.evaluate("() => window.__okDartsAimBridge.getDiag()")
            return diag

        diag = capture.run_in_loop(_act())
        if isinstance(diag, dict):
            self._last_bridge_diag = diag
            return True
        return False

    def _move_sendinput_relative(self, dx: float, dy: float) -> bool:
        """Send chunked Win32 SendInput relative mouse deltas (foreground ONLY)."""
        dist = (dx * dx + dy * dy) ** 0.5
        steps = max(1, min(18, int(round(dist / 10.0))))
        sent_x = 0
        sent_y = 0
        for i in range(1, steps + 1):
            cum_x = int(round(dx * i / steps))
            cum_y = int(round(dy * i / steps))
            step_x = cum_x - sent_x
            step_y = cum_y - sent_y
            sent_x = cum_x
            sent_y = cum_y
            if step_x != 0 or step_y != 0:
                _win32_send_mouse(step_x, step_y, MOUSEEVENTF_MOVE)
            if steps > 1:
                time.sleep(0.003)
        return True

    def move_relative(self, task, dx: float, dy: float) -> str:
        """Inject a relative mouse delta.

        Returns backend status:
          - 'cdp'               : Cloud WuWa pure background CDP + movementX/Y bridge
          - 'sendinput'         : Foreground Win32 SendInput
          - 'genshin_sendinput' : Foreground GenshinInteraction SendInput
          - 'not_foreground'    : Skipped SendInput because game window is not foreground
        """
        if self.is_browser_mode(task):
            is_real_lock = self._is_cloud_real_pointer_lock(task)
            if self.prefer_cdp_cloud and not is_real_lock:
                # Pure background mode: NEVER fall back to OS SendInput (never grab user's mouse!)
                if self._move_cdp_relative(task, dx, dy):
                    return "cdp"
                return "cdp_error"

            # Real pointer lock mode or user opted out of CDP background -> foreground SendInput ONLY
            if not self.is_window_foreground(task):
                return "not_foreground"
            self._move_sendinput_relative(dx, dy)
            return "sendinput"

        # Local PC WuWa: strictly require foreground window so we never hijack OS cursor
        if not self.is_window_foreground(task):
            return "not_foreground"

        inter = self._get_interaction(task)
        if inter is not None and hasattr(inter, "move_mouse_relative"):
            dist = (dx * dx + dy * dy) ** 0.5
            steps = max(1, min(18, int(round(dist / 10.0))))
            sent_x = 0
            sent_y = 0
            for i in range(1, steps + 1):
                cum_x = int(round(dx * i / steps))
                cum_y = int(round(dy * i / steps))
                sx = cum_x - sent_x
                sy = cum_y - sent_y
                sent_x = cum_x
                sent_y = cum_y
                if sx != 0 or sy != 0:
                    inter.move_mouse_relative(sx, sy)
                if steps > 1:
                    time.sleep(0.003)
            return "genshin_sendinput"

        self._move_sendinput_relative(dx, dy)
        return "sendinput"

    def click_in_place(self, task, down_time: float = 0.03) -> bool:
        """Fire a left-click WITHOUT moving the mouse cursor (prevents crosshair jerk)."""
        if self.is_browser_mode(task):
            is_real_lock = self._is_cloud_real_pointer_lock(task)
            if self.prefer_cdp_cloud and not is_real_lock:
                inter = self._get_interaction(task)
                if inter is not None:
                    inter.click(-1, -1, down_time=down_time, key="left")
                    return True
                return False
            if not self.is_window_foreground(task):
                return False
            _win32_send_mouse(0, 0, MOUSEEVENTF_LEFTDOWN)
            time.sleep(down_time)
            _win32_send_mouse(0, 0, MOUSEEVENTF_LEFTUP)
            return True

        if not self.is_window_foreground(task):
            return False
        _win32_send_mouse(0, 0, MOUSEEVENTF_LEFTDOWN)
        time.sleep(down_time)
        _win32_send_mouse(0, 0, MOUSEEVENTF_LEFTUP)
        return True

    @staticmethod
    def click_ui(task, norm_point: Tuple[float, float], after_sleep: float = 0.35) -> None:
        """Click a standard unlocked UI button (Menu / Settlement)."""
        try:
            task.click_relative(norm_point[0], norm_point[1], after_sleep=after_sleep, down_time=0.04)
        except TypeError:
            task.click_relative(norm_point[0], norm_point[1], after_sleep=after_sleep)
