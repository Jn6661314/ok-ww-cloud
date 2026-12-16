"""NectarLink 桌面投屏窗口的输入: 把按键映射成窗口里的鼠标点击。

桌面端模式和内置引擎模式的区别
------------------------------
内置引擎把点击直接发成手机触点; 桌面端是把手机画面显示在一个 Windows 窗口里,
由 NectarLink 桌面端把窗口里的**鼠标点击**转成手机触点。键盘事件不会生效:
NectarLink 收到按键只会注入 Android 按键事件, 鸣潮手游不认按键, 只认触点。

所以桌面端也要走 ``src/phone_mirror_keymap`` 那张表: ``send_key('e')`` 命中
映射后, 在投屏画面的对应比例位置点一下鼠标, 由 NectarLink 转成手机触点。
没校准的键才退回原来的 Pynput 键盘事件, 不破坏其它远控窗口的行为。

坐标换算
--------
抓屏层 ``PhoneMirrorCaptureMethod`` 已经把 NectarLink 工具条/黑边裁掉, 并把画面
归一化到 1080 高。这里把键位表的屏幕比例 (0..1) 换成归一化帧里的像素坐标,
再交给 ``capture.get_abs_cords()`` 还原成屏幕绝对坐标。这样窗口拖动、缩放、
黑边都不会让点击偏掉。
"""

import time

from ok.device.interaction_methods.pynput import PynputInteraction
from ok.util.logger import Logger

from src import phone_mirror_keymap as keymap
from src.phone_mirror import NORMALIZED_HEIGHT, normalize_picture_size

logger = Logger.get_logger(__name__)


class DesktopPhoneMirrorInteraction(PynputInteraction):
    """桌面端投屏窗口: 按键查键位表后变成鼠标点击。

    继承 PynputInteraction 是为了保留点击/滑动/滚轮等原有行为; 只改写按键。
    ``is_phone_mirror_input`` 给 TouchMode 用, 让 back()/open_menu() 等进入
    手机触屏语义, 而不是 PC 的 esc 语义。
    """

    is_phone_mirror_input = True

    def _frame_size(self):
        """归一化后的帧尺寸 (宽, 高); 拿不到时返回 None。"""
        getter = getattr(self.capture, 'picture_size', None)
        picture = getter() if callable(getter) else None
        target = getattr(self.capture, 'target_height', NORMALIZED_HEIGHT) or NORMALIZED_HEIGHT
        if picture and picture[0] > 0 and picture[1] > 0:
            return normalize_picture_size((picture[0], picture[1]), target)
        # 画面区还没认出来时, 退回当前帧尺寸; get_frame 返回的是缓存帧,
        # 不会真的再抓一次屏。
        getter = getattr(self.capture, 'get_frame', None)
        frame = getter() if callable(getter) else None
        if frame is not None:
            height, width = frame.shape[:2]
            if width > 0 and height > 0:
                return (width, height)
        return None

    def __init__(self, capture, hwnd_window):
        super().__init__(capture, hwnd_window)
        self._held_key = None
        self._held = None

    @staticmethod
    def _normalize_key(key):
        return str(key).strip().lower()

    def _suspend_held_joystick(self):
        """点技能前先松开摇杆的左键, 免得把拖动和点击混成一次划屏。"""
        held = self._held_key if isinstance(self._held_key, tuple) else None
        if held is None:
            return None
        from pynput import mouse
        try:
            mouse.Controller().release(mouse.Button.left)
        finally:
            self._held_key = None
        return held

    def _resume_held_joystick(self, held):
        if held is None:
            return
        from pynput import mouse
        controller = mouse.Controller()
        controller.position = held[1]
        time.sleep(0.01)
        controller.press(mouse.Button.left)
        self._held_key = held

    def _ratio_offset(self):
        ox, oy = keymap.load_offset()
        return (float(ox), float(oy))

    def _force_foreground(self):
        """把 NectarLink 窗口真正提到前台（不能只信 bring_to_front 的返回值）。

        上游 _activate_hwnd 最后无条件 return True，Windows 拒绝 SetForegroundWindow
        时也会误报成功；随后 Pynput 的 clickable() 看到不是前台就把点击丢掉，
        表现就是「后台跑任务时完全点不到窗口」。这里用 AttachThreadInput /
        SwitchToThisWindow 做二级提窗，并用 GetForegroundWindow 真实验证。
        """
        window = getattr(self, 'hwnd_window', None)
        hwnd = getattr(window, 'hwnd', None) if window is not None else None
        if not hwnd:
            return False
        try:
            import win32api
            import win32con
            import win32gui
            import win32process

            def foreground():
                try:
                    return win32gui.GetForegroundWindow()
                except Exception:
                    return None

            if foreground() == hwnd:
                return True
            if win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.BringWindowToTop(hwnd)
            try:
                win32gui.SetForegroundWindow(hwnd)
            except Exception:
                pass
            if foreground() == hwnd:
                return True
            # Windows 只允许前台线程或最近收到输入的进程置前；临时附着线程输入队列。
            try:
                target_tid = win32process.GetWindowThreadProcessId(hwnd)[0]
                current_tid = win32api.GetCurrentThreadId()
                if target_tid and target_tid != current_tid:
                    win32process.AttachThreadInput(current_tid, target_tid, True)
                    try:
                        win32gui.BringWindowToTop(hwnd)
                        win32gui.SetForegroundWindow(hwnd)
                    finally:
                        win32process.AttachThreadInput(current_tid, target_tid, False)
            except Exception:
                pass
            if foreground() == hwnd:
                return True
            try:
                win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0,
                                      win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW)
                win32gui.SetWindowPos(hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0,
                                      win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW)
                win32gui.SwitchToThisWindow(hwnd, True)
            except Exception:
                pass
            return foreground() == hwnd
        except Exception as error:
            logger.debug(f'桌面投屏强制提窗失败: {error}')
            return False

    def _foreground_hwnd(self):
        try:
            import win32gui
            return win32gui.GetForegroundWindow()
        except Exception:
            return None

    def _restore_foreground(self, hwnd):
        if not hwnd:
            return
        try:
            import win32gui
            if win32gui.GetForegroundWindow() != hwnd:
                win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass

    def _ensure_foreground(self):
        """Pynput 只能操作前台窗口; 前后台点击必须走同一套坐标换算。

        所有输入入口统一先提窗，并且用 GetForegroundWindow 真实验证；上游
        bring_to_front 可能误报成功，必须再补一次强制提窗。
        """
        window = getattr(self, 'hwnd_window', None)
        bring = getattr(window, 'bring_to_front', None) if window is not None else None
        if callable(bring):
            bring()
        if not self._force_foreground():
            logger.info('桌面投屏: 无法把窗口提到前台，这次输入已跳过')
            return False
        if not self.clickable():
            logger.info('桌面投屏: 窗口不在前台, 这次输入已跳过')
            return False
        return True

    def _abs_point(self, x_ratio, y_ratio):
        """校准画面比例 -> 屏幕绝对坐标(含整体偏移/裁剪/归一化还原)。"""
        ox, oy = self._ratio_offset()
        x_ratio = min(1.0, max(0.0, float(x_ratio) + ox))
        y_ratio = min(1.0, max(0.0, float(y_ratio) + oy))
        size = self._frame_size()
        if size is None:
            logger.warning('桌面投屏: 还没有画面尺寸, 忽略这次按键点击')
            return None, None, None, None
        frame_x = max(0, min(size[0] - 1, int(round(x_ratio * size[0]))))
        frame_y = max(0, min(size[1] - 1, int(round(y_ratio * size[1]))))
        abs_x, abs_y = self.capture.get_abs_cords(frame_x, frame_y)
        return x_ratio, y_ratio, (frame_x, frame_y), (abs_x, abs_y)

    def _inside_game_area(self, point):
        """拖动点必须落在当前窗口的手机画面里, 否则宁可不动。

        窗口最小化/被挡住时画面区识别会短暂跑偏, 照着旧坐标按下鼠标会
        落在标题栏或桌面上, 拖动窗口甚至点到关闭按钮 —— 表现为战斗中
        画面乱滑、应用退出。
        """
        window = getattr(self, 'hwnd_window', None)
        x0 = getattr(window, 'x', None)
        y0 = getattr(window, 'y', None)
        rect = getattr(self.capture, 'picture_rect', None)
        if isinstance(rect, (tuple, list)) and len(rect) == 4:
            if x0 is not None and y0 is not None:
                x0, y0 = x0 + rect[0], y0 + rect[1]
            else:
                x0, y0 = rect[0], rect[1]
            x1, y1 = x0 + rect[2], y0 + rect[3]
        elif x0 is not None and y0 is not None:
            x1 = x0 + (getattr(window, 'width', 0) or 0)
            y1 = y0 + (getattr(window, 'height', 0) or 0)
        else:
            return True  # 没有窗口信息时沿用旧行为, 不误伤其它抓屏层
        margin = 4
        return (x0 + margin <= point[0] <= x1 - margin
                and y0 + margin <= point[1] <= y1 - margin)

    def _joystick_abs_pair(self, key):
        """WASD -> 摇杆中心和方向触点在屏幕上的绝对坐标。"""
        layout = keymap.joystick_layout()
        name = self._normalize_key(key)
        if layout is None or name not in layout[3]:
            return None
        cx, cy, _radius, points = layout
        _x, _y, _frame, center = self._abs_point(cx, cy)
        _x, _y, _frame, direction = self._abs_point(*points[name])
        if center[0] is None or direction[0] is None:
            return None
        if not self._inside_game_area(center) or not self._inside_game_area(direction):
            logger.warning('桌面投屏: 摇杆触点超出手机画面, 这次拖动已跳过')
            return None
        return center, direction

    def click_ratio(self, x_ratio, y_ratio, down_time=0.05):
        """按校准画面的比例在投屏窗口里点一下(含整体偏移)。"""
        held_joystick = self._suspend_held_joystick()
        from pynput import mouse
        controller = mouse.Controller()
        saved_pos = None
        try:
            saved_pos = controller.position
            if not self._ensure_foreground():
                return False
            x_ratio, y_ratio, frame, point = self._abs_point(x_ratio, y_ratio)
            if point is None:
                return False
            controller.position = point
            time.sleep(0.02)
            controller.press(mouse.Button.left)
            time.sleep(down_time)
            controller.release(mouse.Button.left)
            logger.debug(f'桌面投屏: 键位点击 比例=({x_ratio:.3f},{y_ratio:.3f}) '
                         f'帧={frame} 屏幕={point}')
            return True
        finally:
            if saved_pos is not None:
                controller.position = saved_pos
            self._resume_held_joystick(held_joystick)

    def click(self, x=-1, y=-1, move_back=True, name=None, down_time=0.01,
              move=False, key="left"):
        """普通点击也要吃整体偏移, 并且和键位点击一样先提窗。

        投屏窗口下中键一律跳过: 手游不认鼠标中键, 而 Pynput 会先把物理
        鼠标从当前位置(普攻按钮)大幅移到画面中心再按中键, NectarLink 把
        这段轨迹读成触摸滑动, 系统当成上滑手势退出应用。锁敌已改用已校准
        的 y 键点一下屏幕, 不需要中键。
        """
        if key == 'middle':
            logger.debug('桌面投屏: 跳过中键点击(投屏下无效且会造成划屏)')
            return False
        held_joystick = self._suspend_held_joystick() if key == 'left' else None
        try:
            if not self._ensure_foreground():
                return False
            if x != -1 and y != -1:
                ox, oy = self._ratio_offset()
                size = self._frame_size()
                if size is not None:
                    x += ox * size[0]
                    y += oy * size[1]
            # move_back 默认开启：Pynput 点完会把光标放回原处，尽量不影响用户鼠标。
            return super().click(x, y, move_back=move_back, name=name,
                                 down_time=down_time, move=move, key=key)
        finally:
            self._resume_held_joystick(held_joystick)

    def mouse_down(self, x=-1, y=-1, name=None, key="left"):
        """按住手机画面上的触点(重击/长按技能), 直到 mouse_up 才松开。"""
        if not self._ensure_foreground():
            return False
        from pynput import mouse
        controller = mouse.Controller()
        if x == -1 or y == -1:
            size = self._frame_size()
            if size is None:
                return False
            x, y = size[0] / 2.0, size[1] / 2.0
        ox, oy = self._ratio_offset()
        size = self._frame_size()
        if size is not None:
            x += ox * size[0]
            y += oy * size[1]
        abs_x, abs_y = self.capture.get_abs_cords(x, y)
        controller.position = (abs_x, abs_y)
        time.sleep(0.02)
        button = self.get_mouse_button(key)
        controller.press(button)
        self._held = (button, (abs_x, abs_y))
        return True

    def mouse_up(self, name=None, key="left"):
        held = self._held
        self._held = None
        if held is None:
            return False
        from pynput import mouse
        mouse.Controller().release(held[0])
        return True

    def send_key(self, key, down_time=0.02):
        """命键位表就点屏幕, 没命中才发真实键盘事件。"""
        # 方向键是摇杆拖动, 不是点一下方向图标。
        if (self._normalize_key(key) in keymap.DIRECTION_KEYS
                and self._joystick_abs_pair(key)):
            self.send_key_down(key)
            time.sleep(max(down_time, 0.05))
            self.send_key_up(key)
            return True
        point = keymap.lookup(key)
        if point is not None:
            if self._normalize_key(key) in keymap.DIRECTION_KEYS:
                _x, _y, _frame, abs_point = self._abs_point(*point)
                if abs_point is None or not self._inside_game_area(abs_point):
                    logger.warning('桌面投屏: 方向键触点超出手机画面, 这次输入已跳过')
                    return False
            return self.click_ratio(point[0], point[1], down_time=max(down_time, 0.02))
        if not self._ensure_foreground():
            return False
        return super().send_key(key, down_time=down_time)

    def send_key_down(self, key):
        """工坊角色代码里的长按技能/方向轴: 按住已校准的触点。"""
        if not self._ensure_foreground():
            return False
        name = self._normalize_key(key)
        pair = self._joystick_abs_pair(key)
        if pair is not None:
            from pynput import mouse
            # 另一个方向还按着就先松开, 单点触控上叠加两路拖动的后果是乱滑。
            if isinstance(self._held_key, tuple):
                self.send_key_up(self._held_key[0])
            if self._held is not None and self._held[0] == mouse.Button.left:
                logger.warning('桌面投屏: 左键已被占用, 这次摇杆拖动已跳过')
                return False
            center, direction = pair
            controller = mouse.Controller()
            controller.position = center
            time.sleep(0.02)
            controller.press(mouse.Button.left)
            # 按下后停一下再拖, 避免 NectarLink 把瞬移读成甩动划屏。
            time.sleep(0.03)
            controller.position = direction
            self._held_key = (name, direction)
            return True
        point = keymap.lookup(key)
        if point is None:
            return super().send_key_down(key)
        ox, oy = self._ratio_offset()
        x_ratio = min(1.0, max(0.0, float(point[0]) + ox))
        y_ratio = min(1.0, max(0.0, float(point[1]) + oy))
        size = self._frame_size()
        if size is None:
            return False
        abs_x, abs_y = self.capture.get_abs_cords(
            int(round(x_ratio * size[0])), int(round(y_ratio * size[1])))
        if name in keymap.DIRECTION_KEYS and not self._inside_game_area((abs_x, abs_y)):
            logger.warning('桌面投屏: 方向键触点超出手机画面, 这次输入已跳过')
            return False
        from pynput import mouse
        controller = mouse.Controller()
        controller.position = (abs_x, abs_y)
        time.sleep(0.02)
        controller.press(mouse.Button.left)
        self._held_key = name
        return True

    def send_key_up(self, key):
        name = self._normalize_key(key)
        held = self._held_key
        if isinstance(held, tuple):
            if held[0] != name:
                if not self._ensure_foreground():
                    return False
                return super().send_key_up(key)
            self._held_key = None
            from pynput import mouse
            mouse.Controller().release(mouse.Button.left)
            return True
        if held != name:
            if not self._ensure_foreground():
                return False
            return super().send_key_up(key)
        self._held_key = None
        from pynput import mouse
        mouse.Controller().release(mouse.Button.left)
        return True

    def on_destroy(self):
        if self._held is not None:
            self.mouse_up()
        if self._held_key is not None:
            held, self._held_key = self._held_key, None
            self.send_key_up(held[0] if isinstance(held, tuple) else held)
