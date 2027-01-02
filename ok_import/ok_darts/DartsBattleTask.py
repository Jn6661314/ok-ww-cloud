"""OK-WW TriggerTask: Automatic aiming & Perfect-timing thrower for Darts (飞镖台·旧伊甸)."""

from __future__ import annotations

import json
import math
import time
from datetime import datetime
from pathlib import Path
from typing import Optional, Tuple

from ok import TriggerTask

try:
    from .geometry import DartTarget, choose_target, score_at_pixel
    from .input_driver import DartsInputDriver
    from .vision import (
        DartsVision,
        SETTLEMENT_EXIT_CLICK,
    )
except ImportError:
    from geometry import DartTarget, choose_target, score_at_pixel
    from input_driver import DartsInputDriver
    from vision import (
        DartsVision,
        SETTLEMENT_EXIT_CLICK,
    )


LEAD_OPTIONS = ["0", "25", "45", "65", "90"]


class DartsBattleTask(TriggerTask):
    """Automatically aims and throws Perfect darts during Wuthering Waves darts matches."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "飞镖自动对局"
        self.description = (
            "进入「飞镖台·旧伊甸」对局后自动计算 301/501/701 最优落点，"
            "闭环移动准星并追踪动态指针触发「完美时机!」，不干扰日常大世界与战斗。"
        )
        self.default_config.update({
            "提前量补偿(ms)": "25",
            "结算自动退出": True,
            "云端后台优先": True,
            "超时保存现场": True,
        })
        self.config_type["提前量补偿(ms)"] = {
            "type": "drop_down",
            "options": LEAD_OPTIONS,
        }
        self.config_description.update({
            "提前量补偿(ms)": "补偿截屏与输入延迟（本地PC与低延迟云鸣潮推荐 25，高延迟网络可调至 45~90）。",
            "结算自动退出": "对局出现「比赛结束」时自动点击「退出」。",
            "云端后台优先": "仅云鸣潮浏览器生效：关闭「真实鼠标锁」时走纯后台 CDP+movementX 桥接（绝不抢占实体鼠标）；开启真实鼠标锁或本地 PC 客户端时始终走前台 SendInput（需游戏窗口在前台）。",
            "超时保存现场": "瞄准或等待指针超时时在 logs/ok_darts/ 保存当前截图与诊断日志。",
        })
        self.trigger_interval = 0.35

        self._vision = DartsVision()
        self._driver = DartsInputDriver(prefer_cdp_cloud=True)

        # Match & adaptive servo state
        self._in_match: bool = False
        self._last_match_seen_ts: float = 0.0
        self._last_ui_check_ts: float = 0.0
        self._last_known_score: Optional[int] = None
        self._gain_x: float = 1.0  # frame pixels moved per 1 unit of mouse delta
        self._gain_y: float = 1.0
        self._gain_calibrated: bool = False
        self._throw_count: int = 0
        self._stall_warned_ts: float = 0.0

    def enable(self):
        super().enable()
        self._reset_session_state()

    def _reset_session_state(self) -> None:
        self._in_match = False
        self._last_match_seen_ts = 0.0
        self._last_known_score = None
        self._throw_count = 0
        self._driver.reset_backend_preference()

    def _lead_ms(self) -> float:
        raw = self.config.get("提前量补偿(ms)", "25")
        try:
            return max(0.0, min(150.0, float(raw)))
        except Exception:
            return 25.0

    def _refresh_frame(self):
        fn = getattr(self, "next_frame", None)
        if callable(fn):
            fn()
        return getattr(self, "frame", None)

    def _dump_diagnostic(self, reason: str, extra: Optional[dict] = None) -> None:
        if not self.config.get("超时保存现场", True):
            return
        try:
            log_dir = Path("logs") / "ok_darts"
            log_dir.mkdir(parents=True, exist_ok=True)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            payload = {"timestamp": ts, "reason": reason, "extra": extra or {}}
            (log_dir / f"diag_{ts}.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            frame = getattr(self, "frame", None)
            if frame is not None:
                from PIL import Image

                img_rgb = frame[:, :, ::-1] if frame.ndim == 3 else frame
                Image.fromarray(img_rgb).save(log_dir / f"diag_{ts}.png")
        except Exception:
            pass

    def _read_stable_score(self) -> Optional[int]:
        """Read player's remaining score with short retry for animation stability."""
        readings = []
        for _ in range(3):
            score = self._vision.read_player_score(self)
            if score is not None:
                readings.append(score)
                if len(readings) >= 2 and readings[-1] == readings[-2]:
                    self._last_known_score = score
                    return score
            self.sleep(0.07)
            self._refresh_frame()
        if readings:
            self._last_known_score = readings[-1]
            return readings[-1]
        return self._last_known_score

    def _servo_aim_to_target(self, target: DartTarget) -> Optional[Tuple[float, float]]:
        """Closed-loop adaptive visual servo to park crosshair dead-center on `target`.

        Returns locked (cx, cy) on success, or None if aiming ended / stalled.
        """
        frame = getattr(self, "frame", None)
        if frame is None:
            return None
        h, w = frame.shape[:2]
        tx, ty = target.pixel_pos(w, h)
        tol = target.tolerance_px(h)
        is_cloud = self._driver.is_browser_mode(self)
        settle_delay = 0.11 if is_cloud else 0.065

        zero_move_streak = 0
        max_expected_px = 280.0 * (h / 1080.0)

        for step_idx in range(1, 13):
            obs = self._vision.detect_aim(frame)
            if not obs.detected:
                return None

            ex = tx - obs.cx
            ey = ty - obs.cy
            err = math.hypot(ex, ey)
            if err <= tol:
                return (obs.cx, obs.cy)

            # Conservative damping on first uncalibrated step prevents wild overshoot
            damp = 0.72 if not self._gain_calibrated else (0.95 if err > 18.0 else 0.88)
            dx = (ex / self._gain_x) * damp
            dy = (ey / self._gain_y) * damp

            # Clamp single-step magnitude by expected screen travel (adapts cleanly to low DPI)
            max_step = min(650.0, max_expected_px / max(0.15, min(self._gain_x, self._gain_y)))
            mag = math.hypot(dx, dy)
            if mag > max_step:
                scale = max_step / mag
                dx *= scale
                dy *= scale

            # Ensure tiny non-zero nudges aren't rounded to 0
            if abs(dx) < 1.0 and abs(ex) >= tol * 0.6:
                dx = math.copysign(1.0, ex)
            if abs(dy) < 1.0 and abs(ey) >= tol * 0.6:
                dy = math.copysign(1.0, ey)

            backend = self._driver.move_relative(self, dx, dy)
            if backend == "not_foreground":
                now = time.monotonic()
                if now - self._stall_warned_ts > 10.0:
                    self._stall_warned_ts = now
                    self.log_info(
                        "当前处于前台鼠标模式且游戏窗口不在前台，已暂停瞄准（不会抢占鼠标）；"
                        "本地 PC 与云鸣潮真实鼠标锁都要求游戏窗口在前台，切回游戏窗口即可继续；"
                        "云鸣潮后台挂机请关闭「云鸣潮真实鼠标锁」。"
                    )
                self.sleep(0.35)
                return None

            self.sleep(settle_delay)
            frame = self._refresh_frame()
            if frame is None:
                return None

            obs2 = self._vision.detect_aim(frame)
            if not obs2.detected:
                return None

            obs_dx = obs2.cx - obs.cx
            obs_dy = obs2.cy - obs.cy
            moved = math.hypot(obs_dx, obs_dy)

            if moved < 1.8 and math.hypot(dx, dy) >= 12.0:
                zero_move_streak += 1
                if zero_move_streak >= 3:
                    now = time.monotonic()
                    diag = self._driver.get_last_bridge_diag()
                    if now - self._stall_warned_ts > 8.0:
                        self._stall_warned_ts = now
                        self.log_info(
                            f"准星未响应移动 (backend={backend}, diag={diag})；"
                            "已停止重试（不会抢占实体鼠标）。"
                        )
                    self._dump_diagnostic(
                        "aim_no_response",
                        {
                            "backend": backend,
                            "bridge_diag": diag,
                            "target": target.code,
                            "sent": [dx, dy],
                            "pos": [obs.cx, obs.cy],
                        },
                    )
                    self.sleep(0.8)
                    return None
                continue

            zero_move_streak = 0
            # Online adaptive gain estimation (snap quickly on first measurement, smooth thereafter)
            alpha = 0.85 if not self._gain_calibrated else 0.35
            updated = False
            if abs(dx) >= 10.0 and abs(obs_dx) >= 4.0 and (obs_dx * dx) > 0:
                meas_x = max(0.15, min(6.0, abs(obs_dx / dx)))
                self._gain_x = alpha * meas_x + (1.0 - alpha) * self._gain_x
                updated = True
            if abs(dy) >= 10.0 and abs(obs_dy) >= 4.0 and (obs_dy * dy) > 0:
                meas_y = max(0.15, min(6.0, abs(obs_dy / dy)))
                self._gain_y = alpha * meas_y + (1.0 - alpha) * self._gain_y
                updated = True
            if updated:
                self._gain_calibrated = True

            # Check convergence right after move
            if math.hypot(tx - obs2.cx, ty - obs2.cy) <= tol:
                return (obs2.cx, obs2.cy)

        # Final check: if crosshair already sits inside the desired scoring segment, still allow fire!
        obs_final = self._vision.detect_aim(frame)
        if obs_final.detected:
            pts, seg = score_at_pixel(obs_final.cx, obs_final.cy, w, h)
            if pts == target.score:
                return (obs_final.cx, obs_final.cy)
        self._dump_diagnostic(
            "aim_timeout",
            {"target": target.code, "gain": [self._gain_x, self._gain_y]},
        )
        return None

    def _wait_perfect_and_fire(
        self,
        locked_center: Tuple[float, float],
        target: DartTarget,
        remaining_score: Optional[int],
    ) -> bool:
        """Poll timing needle at high rate (<0.6ms/frame) and fire at Perfect center."""
        lead_sec = self._lead_ms() / 1000.0
        prev_strip = None
        prev_deg: Optional[float] = None
        prev_t: float = 0.0
        valid_streak: int = 0
        deadline = time.monotonic() + 5.0

        frame = getattr(self, "frame", None)
        while time.monotonic() < deadline:
            if frame is None:
                return False
            now = time.monotonic()
            obs = self._vision.detect_aim(
                frame,
                prev_strip=prev_strip,
                locked_center=locked_center,
            )
            if not obs.detected or obs.yellow_range is None:
                return False

            prev_strip = obs.strip
            nd = obs.needle_deg
            y_lo, y_hi = obs.yellow_range

            if nd is not None:
                omega = 0.0
                if prev_deg is not None:
                    dt = now - prev_t
                    d_deg = nd - prev_deg
                    if 0.004 <= dt <= 0.30 and abs(d_deg) <= 32.0:
                        omega = max(-150.0, min(150.0, d_deg / dt))
                        valid_streak += 1
                    else:
                        valid_streak = 0
                prev_deg = nd
                prev_t = now

                if valid_streak >= 2:
                    y_half = 0.5 * (y_hi - y_lo)
                    margin = min(6.5, y_half * 0.32)
                    safe_lo = y_lo + margin
                    safe_hi = y_hi - margin
                    pred_deg = nd + omega * lead_sec

                    # Fire when predicted landing is safely inside yellow AND needle is near/in yellow
                    if (safe_lo <= pred_deg <= safe_hi) and (y_lo - 5.0 <= nd <= y_hi + 5.0):
                        if not self._driver.click_in_place(self, down_time=0.03):
                            return False
                        self._throw_count += 1
                        h, w = frame.shape[:2]
                        tx, ty = target.pixel_pos(w, h)
                        err_px = math.hypot(tx - locked_center[0], ty - locked_center[1])
                        rem_str = str(remaining_score) if remaining_score is not None else "?"
                        self.log_info(
                            f"第{self._throw_count}镖 -> {target.label}({target.code}, 剩余{rem_str}) | "
                            f"误差 {err_px:.1f}px | 指针 {nd:.1f}°→预测 {pred_deg:.1f}° ∈ [{safe_lo:.0f}°,{safe_hi:.0f}°]"
                        )
                        return True

            self.sleep(0.015)
            frame = self._refresh_frame()

        self._dump_diagnostic("needle_wait_timeout", {"target": target.code})
        return False

    def _handle_aim_turn(self) -> bool:
        """Full single-dart execution: read score -> choose target -> servo aim -> Perfect fire."""
        self._driver.prefer_cdp_cloud = bool(self.config.get("云端后台优先", True))
        self._in_match = True
        self._last_match_seen_ts = time.monotonic()

        # Block stray physical mouse hover across Cloud browser while this dart is being aimed/fired
        self._driver.set_cloud_hover_block(self, 8000)
        try:
            score = self._read_stable_score()
            target = choose_target(score if score is not None else 301)

            locked = self._servo_aim_to_target(target)
            if locked is None:
                return False

            self._driver.set_cloud_hover_block(self, 6000)
            fired = self._wait_perfect_and_fire(locked, target, score)
            if fired:
                # Wait through the ~1.45s Perfect freeze + flight so we don't re-trigger on same dart
                self.sleep(1.55)
                self._refresh_frame()
                self._driver.recenter_cdp_cursor(self)
                return True
            return False
        finally:
            self._driver.set_cloud_hover_block(self, 0)

    def run(self):
        frame = getattr(self, "frame", None)
        if frame is None:
            return False

        # 1. Fast path (~4 ms, zero OCR): check if player aiming crosshair + timing arc is active
        obs = self._vision.detect_aim(frame)
        if obs.detected:
            return self._handle_aim_turn()

        now = time.monotonic()
        # Expire in-match flag after 45s without any darts HUD/aiming
        if self._in_match and (now - self._last_match_seen_ts) > 45.0:
            self._in_match = False
            self._last_known_score = None

        # 2. Throttle secondary UI OCR checks (settlement / menu) to keep idle overhead near zero
        check_interval = 0.8 if self._in_match else 1.5
        if (now - self._last_ui_check_ts) < check_interval:
            return False
        self._last_ui_check_ts = now

        # 3. Settlement screen ("比赛结束" -> "退出")
        if self._in_match or self.config.get("结算自动退出", True):
            if self._vision.is_settlement_screen(self):
                if self.config.get("结算自动退出", True):
                    self.log_info("检测到「比赛结束」，自动点击「退出」")
                    self._driver.click_ui(self, SETTLEMENT_EXIT_CLICK, after_sleep=0.8)
                    self._reset_session_state()
                    return True
                self._reset_session_state()
                return False

        # 4. Refresh match liveness while opponent is throwing
        if self._in_match and self._vision.is_in_match_hud(self):
            self._last_match_seen_ts = now
            self._driver.recenter_cdp_cursor(self)
            return False

        return False
