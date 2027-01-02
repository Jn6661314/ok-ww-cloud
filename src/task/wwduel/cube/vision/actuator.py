"""Cancellable OK-WW clicks. Only called after identifying a battle screen."""
import time
from typing import Iterable, Optional

from .regions import BattleRegions, Point


class BattleTimeout(RuntimeError):
    """The game can no longer be controlled reliably."""


class UiActuator:
    def __init__(self):
        self.reset_watchdog()

    @staticmethod
    def refresh_frame(task):
        if task.next_frame() is None:
            raise BattleTimeout('方块对决未收到云端画面，已停止操作')

    @staticmethod
    def is_post_message(task):
        return 'PostMessage' in type(task.executor.interaction).__name__

    def click_norm(self, task, point: Point, after_sleep: float = 0.25,
                   down_time: Optional[float] = None, refresh: bool = True) -> None:
        task.executor.check_enabled()
        if not all(0 < axis < 1 for axis in point):
            raise ValueError('方块对决的点击坐标超出画面')
        task.click_relative(*point, after_sleep=after_sleep, down_time=down_time or 0.055)
        if refresh:
            self.refresh_frame(task)

    def ensure_speed_2x(self, task, is_speed_2x: Optional[bool]) -> bool:
        if is_speed_2x is False:
            task.log_info("当前低于 2.0X，切换一档后复核")
            self.click_norm(task, BattleRegions.SPEED_CLICK, after_sleep=0.2)
            return True
        return False

    def click_roll(self, task) -> None:
        self.click_norm(task, BattleRegions.ROLL_CLICK, after_sleep=0.45)

    def click_reroll(self, task) -> None:
        self.click_norm(task, BattleRegions.REROLL_CLICK, after_sleep=0.45)

    def click_settle(self, task) -> None:
        self.click_norm(task, BattleRegions.SETTLE_CLICK, after_sleep=0.55)

    def click_popup_continue(self, task) -> None:
        self.click_norm(task, BattleRegions.POPUP_CONTINUE_CLICK, after_sleep=0.45)

    def click_weather_icon(self, task) -> None:
        self.click_norm(task, BattleRegions.WEATHER_ICON_CLICK, after_sleep=0.45)

    def select_dice(
        self,
        task,
        centers: Iterable[Point],
        click_delay: Optional[float] = None,
        down_time: Optional[float] = None,
    ) -> None:
        is_pm = self.is_post_message(task)
        delay = (0.18 if is_pm else 0.085) if click_delay is None else click_delay
        dt = down_time or 0.055
        # A cloud session may disappear mid-batch. Re-check the same row
        # before every subsequent click to avoid acting on a changed scene.
        def hand():
            dice = task._recognizer.detect_pips_from_frame(task.frame, include_dice_id=False)
            return tuple(d.pip for d in dice)
        expected = hand()
        if not expected:
            raise BattleTimeout("未检测到可选择的方块，已停止操作")
        for index, pt in enumerate(centers):
            if index:
                self.refresh_frame(task)
                if hand() != expected:
                    task.sleep(.18)
                    self.refresh_frame(task)
                    if hand() != expected:
                        raise BattleTimeout("选骰过程中画面发生变化，已停止操作")
            self.click_norm(task, pt, after_sleep=delay, down_time=dt, refresh=False)

    def reset_watchdog(self) -> None:
        self._last_state_key = ""
        self._state_since = time.monotonic()

    def check_watchdog(self, state_key: str, timeout_sec: float = 20.0) -> bool:
        """Returns True if stuck in the exact same state longer than `timeout_sec`."""
        now = time.monotonic()
        if state_key != self._last_state_key:
            self._last_state_key = state_key
            self._state_since = now
            return False
        return (now - self._state_since) >= timeout_sec
