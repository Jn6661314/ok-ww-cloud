import asyncio
import math
import time

from ok.device.interaction_methods.base import BaseInteraction
from ok.util.logger import Logger

logger = Logger.get_logger(__name__)


def _key_repeat_plan():
    """战斗期间按配置把一次按键拆成几下。取不到策略模块时退回单发。"""
    try:
        from src import browser_key_repeat
        return browser_key_repeat.plan()
    except Exception as exc:  # 策略层出问题不该让按键失效
        logger.debug(f'browser key repeat unavailable: {exc}')
        return 1, 0.0


class BrowserInteraction(BaseInteraction):
    # 云游戏页面真实锁定指针时, SDK 会把单次 mousemove 的位移钳到 ±127px;
    # 超过的差值不会补上, 于是点击会一路偏移。按住"每步不超过 100px"分步派发,
    # 累计位移才等于真实距离。
    LOCK_STEP_MAX = 100

    def __init__(self, capture):
        super().__init__(capture)
        # Playwright 的虚拟指针初始在 (0, 0), 首次移动也按这个起点算步数。
        self._last_point = (0, 0)
        # capture 当前的页面代数; 变了说明页面重载/浏览器重启, 落点要归零。
        self._last_epoch = 0
        # 还按着的键/鼠标键; 任务被打断时只补真正按下的, 见 release_all。
        self._pressed_keys = set()
        self._pressed_buttons = set()
        # We don't access self.page directly for calls, we go through capture.run_in_loop
        self.key_map = {
            "esc": "Escape",
            "return": "Enter",
            "enter": "Enter",
            "space": "Space",
            "backspace": "Backspace",
            "tab": "Tab",
            "left": "ArrowLeft",
            "right": "ArrowRight",
            "up": "ArrowUp",
            "down": "ArrowDown",
            "win": "Meta",
            "windows": "Meta",
            "command": "Meta",
            "cmd": "Meta",
            "cmd_l": "MetaLeft",
            "cmd_r": "MetaRight",
            "meta": "Meta",
            "alt": "Alt",
            "lalt": "Alt",
            "ralt": "Alt",
            "alt_l": "AltLeft",
            "alt_r": "AltRight",
            "alt_gr": "AltRight",
            "ctrl": "Control",
            "control": "Control",
            "lctrl": "Control",
            "rctrl": "Control",
            "lcontrol": "Control",
            "rcontrol": "Control",
            "ctrl_l": "ControlLeft",
            "ctrl_r": "ControlRight",
            "shift": "Shift",
            "lshift": "ShiftLeft",
            "rshift": "Shift",
            "shift_l": "ShiftLeft",
            "shift_r": "ShiftRight",
            "pageup": "PageUp",
            "pagedown": "PageDown",
            "page_up": "PageUp",
            "page_down": "PageDown",
            "capslock": "CapsLock",
            "caps_lock": "CapsLock",
            "numlock": "NumLock",
            "num_lock": "NumLock",
            "scrolllock": "ScrollLock",
            "scroll_lock": "ScrollLock",
            "printscreen": "PrintScreen",
            "print_screen": "PrintScreen",
            "delete": "Delete",
            "insert": "Insert",
            "home": "Home",
            "end": "End",
        }

    def _map_key(self, key):
        key_str = str(key).lower()
        if len(key_str) == 1:
            return key_str
        return self.key_map.get(key_str, key_str.title())

    def _run_action(self, action_coro):
        """Helper to run action on the capture's loop."""
        if hasattr(self.capture, 'run_in_loop'):
            self.capture.run_in_loop(action_coro)

    def send_key(self, key, down_time=0.02):
        mapped_key = self._map_key(key)
        count, gap = _key_repeat_plan()
        logger.debug(f'BrowserInteraction send_key {key} x{count}')

        async def _act():
            for index in range(count):
                await self.capture.page.keyboard.press(mapped_key, delay=down_time * 1000)
                if index < count - 1 and gap:
                    # 两次之间留缝: CDP 连着发同一条 keyDown/keyUp, 页面侧的事件循环
                    # 可能把它们合并成一次, 合了就等于没重复。
                    await asyncio.sleep(gap)

        self._run_action(_act())

    def send_key_down(self, key):
        mapped_key = self._map_key(key)

        async def _act():
            await self.capture.page.keyboard.down(mapped_key)

        self._run_action(_act())
        self._pressed_keys.add(mapped_key)

    def send_key_up(self, key):
        mapped_key = self._map_key(key)

        async def _act():
            await self.capture.page.keyboard.up(mapped_key)

        self._run_action(_act())
        self._pressed_keys.discard(mapped_key)

    def release_all(self):
        """任务收尾: 松开还按着的键、鼠标键, 并给页面/触摸桥补一次抬手。

        云游戏页面在「按住走位/长按技能」中途被停掉时, down 等不到 up; 页面会
        一直当成按着, 用户看到的就是「自动战斗关了还在乱动」。
        """
        released = 0
        keys = list(self._pressed_keys)
        buttons = list(self._pressed_buttons)
        self._pressed_keys.clear()
        self._pressed_buttons.clear()

        async def _act():
            nonlocal released
            for mapped_key in keys:
                try:
                    await self.capture.page.keyboard.up(mapped_key)
                    released += 1
                except Exception as exc:
                    logger.debug(f'释放按键 {mapped_key} 失败: {exc}')
            # 只抬起真正按下过的鼠标键。无条件对 right 发 mouse.up 会在云游戏
            # 登录页/Edge 页面弹出「返回/刷新/另存为」浏览器右键菜单。
            for button in buttons:
                try:
                    await self.capture.page.mouse.up(button=button)
                    released += 1
                except Exception as exc:
                    logger.debug(f'释放鼠标键 {button} 失败: {exc}')

        try:
            self._run_action(_act())
        except Exception as exc:
            logger.debug(f'release_all 失败: {exc}')
        try:
            from src import cloud_touch_bridge
            cloud_touch_bridge.release()
        except Exception as exc:
            logger.debug(f'触摸桥抬手失败: {exc}')
        if released:
            logger.info(f'release_all: 松开 {released} 个残留按键')
        return released

    def release(self):
        """方块对决等任务用于中断时松开全部输入；与 release_all 等价。"""
        return self.release_all()

    def _pointer_lock_real(self) -> bool:
        """capture 侧当前是否处于「真实锁定(实验)」档。"""
        try:
            resolver = getattr(self.capture, '_pointer_lock_mode', None)
            return bool(resolver and resolver() == 'real')
        except Exception as exc:
            logger.debug(f'pointer lock mode unavailable: {exc}')
            return False

    def _sync_page_epoch(self):
        """页面重载 / 浏览器重启后, 虚拟指针回到 (0, 0), 上一次落点必须一起清掉。

        不清的话重启后的第一次移动会拿旧的落点算步数, 位移被低估, 一次移动
        就走不到位(真实锁定档表现为点偏)。
        """
        epoch = getattr(self.capture, '_page_epoch', 0)
        if epoch != getattr(self, '_last_epoch', 0):
            self._last_epoch = epoch
            self._last_point = (0, 0)

    def _move_steps(self, x, y) -> int:
        """本次移动要拆成几步。非真实锁定档一律单步(原行为)。"""
        self._sync_page_epoch()
        if not self._pointer_lock_real():
            self._last_point = (x, y)
            return 1
        last_x, last_y = self._last_point
        self._last_point = (x, y)
        distance = math.hypot(x - last_x, y - last_y)
        return max(1, math.ceil(distance / self.LOCK_STEP_MAX))

    def mouse_down(self, x=-1, y=-1, name=None, key="left"):
        button = "left"
        if key == "right":
            button = "right"
        elif key == "middle":
            button = "middle"

        steps = self._move_steps(x, y) if (x != -1 and y != -1) else 1

        async def _act():
            if x != -1 and y != -1:
                await self.capture.page.mouse.move(x, y, steps=steps)
            await self.capture.page.mouse.down(button=button)

        self._run_action(_act())
        self._pressed_buttons.add(button)

    def mouse_up(self, key="left"):
        button = "left"
        if key == "right":
            button = "right"
        elif key == "middle":
            button = "middle"

        async def _act():
            await self.capture.page.mouse.up(button=button)

        self._run_action(_act())
        self._pressed_buttons.discard(button)

    def move(self, x, y):
        steps = self._move_steps(x, y)

        async def _act():
            await self.capture.page.mouse.move(x, y, steps=steps)

        self._run_action(_act())

    # 云游戏页面把「一条滚轮事件」当成一下滚轮, 单次派发 500px 也只会滚一格左右,
    # 列表几乎不动。按真实滚轮一格的位移拆成多条事件, 游戏里的列表才会跟着滚。
    WHEEL_NOTCH = 120
    WHEEL_NOTCH_MAX = 25
    WHEEL_NOTCH_DELAY = 0.03

    def _wheel_deltas(self, pixel_amount):
        """把一次滚轮拆成多条一格大小的位移, 合计仍等于 pixel_amount。"""
        if not pixel_amount:
            return []
        direction = -1 if pixel_amount < 0 else 1
        remaining = abs(pixel_amount)
        step = min(self.WHEEL_NOTCH, remaining)
        deltas = []
        while remaining > 0 and len(deltas) < self.WHEEL_NOTCH_MAX:
            size = min(step, remaining)
            deltas.append(direction * size)
            remaining -= size
        if remaining > 0:
            deltas[-1] += direction * remaining
        return deltas

    def scroll(self, x, y, scroll_amount):
        pixel_amount = scroll_amount * 100 * -1
        steps = self._move_steps(x, y) if (x != -1 and y != -1) else 1
        deltas = self._wheel_deltas(pixel_amount)

        async def _act():
            if x != -1 and y != -1:
                await self.capture.page.mouse.move(x, y, steps=steps)
            for index, delta in enumerate(deltas):
                await self.capture.page.mouse.wheel(0, delta)
                if index < len(deltas) - 1:
                    await asyncio.sleep(self.WHEEL_NOTCH_DELAY)

        self._run_action(_act())
        time.sleep(0.02)

    def click(self, x=-1, y=-1, move_back=False, name=None, down_time=0.01, move=True, key="left"):
        # BaseInteraction logic skipped as we need specific async handling
        button = "left"
        if key == "right":
            button = "right"
        elif key == "middle":
            button = "middle"

        steps = self._move_steps(x, y) if (x != -1 and y != -1) else 1

        async def _act():
            mouse = self.capture.page.mouse
            if x != -1 and y != -1:
                # 不用 Playwright 的 click(delay=...): 它不接受 steps, 真实锁定档会因
                # 单次位移被 SDK 钳到 ±127px 而点偏。
                await mouse.move(x, y, steps=steps)
            # 按下和抬起必须成对: 中间那段 sleep 被取消(用户停止任务)时,
            # 少了 finally 就会把左键一直按住, 后面的移动全变成拖拽。
            await mouse.down(button=button)
            try:
                await asyncio.sleep(down_time)
            finally:
                await mouse.up(button=button)

        self._run_action(_act())

    def input_text(self, text):
        async def _act():
            await self.capture.page.keyboard.type(text)

        self._run_action(_act())

    def drag(self, from_x, from_y, to_x, to_y, steps=15, step_delay=0.02):
        """按住鼠标从一点拖到另一点（配装列表、秘藏奖励页滚动用）。

        方块对决任务的配装与领奖界面会直接调用 interaction.drag；Playwright
        的 page.mouse.move 支持分步移动，这里保证按下/抬起成对，异常时也不会卡住左键。
        """
        steps = max(2, int(steps))

        async def _act():
            mouse = self.capture.page.mouse
            await mouse.move(from_x, from_y)
            await asyncio.sleep(0.09)
            await mouse.down()
            try:
                for index in range(1, steps + 1):
                    await mouse.move(
                        round(from_x + (to_x - from_x) * index / steps),
                        round(from_y + (to_y - from_y) * index / steps),
                    )
                    if step_delay > 0:
                        await asyncio.sleep(step_delay)
                await asyncio.sleep(0.15)
            finally:
                await mouse.up()

        self._run_action(_act())

    def restore_game_input(self):
        """云游戏画面可能因失焦暂停接收键盘；对局寻路多次无响应时调用。

        释放仍按着的键和鼠标键并把页面提到前台，不额外点击任何界面元素。
        """
        try:
            self.release_all()

            async def _act():
                await self.capture.page.bring_to_front()

            self._run_action(_act())
            return True
        except Exception as exc:
            logger.debug(f'restore_game_input failed: {exc}')
            return False

    def swipe(self, x1, y1, x2, y2, duration, settle_time=0):
        """Drag with the left button; duration in milliseconds. Same sequence as interaction_methods.drag."""
        from ok.device.interaction_methods import drag

        async def _act():
            mouse = self.capture.page.mouse
            await mouse.move(x1, y1)
            await asyncio.sleep(drag.HOVER)
            await mouse.down()
            try:
                await asyncio.sleep(drag.HOLD)
                for x, y in drag.drag_path(x1, y1, x2, y2, duration / 1000):
                    await mouse.move(x, y)
                    await asyncio.sleep(drag.STEP)
                for x, y in drag.end_hover(x2, y2):
                    await mouse.move(x, y)
                    await asyncio.sleep(0.03)
                if settle_time > 0:
                    await asyncio.sleep(settle_time)
            finally:
                await mouse.up()

        self._run_action(_act())
