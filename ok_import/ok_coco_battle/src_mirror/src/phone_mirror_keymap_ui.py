"""校准手机投屏的键位映射: 在电脑屏幕的校准窗口里点一下投屏画面，把这个位置绑到某个键。

为什么要有这个窗口
------------------
投屏下 ok-ww 的按键要变成手机触点才能生效(手游不认按键事件)。键在屏幕上的
位置取决于手机分辨率、刘海、游戏里的自定义布局 —— 猜不出来, 所以让用户点一次。
一个键点一下, 十秒能点完, 之后就和 MuMu 上的键位映射一样了。

用法: 全局配置 -> 手机投屏 -> 「校准键位」。
"""

import time

import cv2

from ok import Logger

from src import phone_mirror_button_detect as button_detect
from src import phone_mirror_frames as frames
from src import phone_mirror_keymap as keymap
from coco_src.phone_mirror_pairing import _to_pixmap

logger = Logger.get_logger(__name__)

# 校准窗口里画面的显示宽度(像素)。太大占屏幕, 太小点不准。
DISPLAY_WIDTH = 900

# 画面显示的最大高度: 手机竖屏时按宽度缩放会撑到两千像素, 屏幕放不下。
MAX_DISPLAY_HEIGHT = 660

# 连续这么多次取不到帧就重开自己的画面通道(500ms 一次 ≈ 5 秒)。桌面端窗口
# 可能关掉再开, 内核也可能重连, 不能一次没帧就一直黑着。
RECONNECT_AFTER_MISSES = 10


def _attach_capture(engine):
    """返回 ``(capture, owned)``; owned=True 表示这条通道是本窗口开的。

    内置引擎走内核 socket, 桌面端走 NectarLink 投屏窗口抓屏 —— 统一交给
    phone_mirror_frames, 校准窗口不再假设"画面一定来自内核端口"。
    """
    return frames.acquire(engine)


def _build_dialog_class():
    """把窗口代码放在函数里, 没装 Qt 的环境也能 import 这个模块。"""
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import (QDialog, QDoubleSpinBox, QHBoxLayout, QLabel,
                                   QListWidget, QListWidgetItem, QPushButton,
                                   QVBoxLayout)

    class ClickLabel(QLabel):
        """点一下就能读到相对坐标的画面标签。"""

        def __init__(self, on_click):
            super().__init__()
            self._on_click = on_click
            self.setAlignment(Qt.AlignCenter)
            self.setStyleSheet('background: #111;')

        def mousePressEvent(self, event):
            width, height = self.width(), self.height()
            if width > 0 and height > 0:
                pos = event.position()
                self._on_click(pos.x() / width, pos.y() / height)
            super().mousePressEvent(event)

    class CalibrationDialog(QDialog):
        """左边选键, 右边在画面上点位置。"""

        def __init__(self, parent=None, engine=None):
            super().__init__(parent)
            self.engine = engine
            self.capture = None
            self._owns_capture = False
            self._misses = 0
            # 只装用户校准过的键: 拿 keymap.load() 会把默认的 esc/escape 带进来,
            # 存盘时它们会把用户刚点的 ` 覆盖掉(见 keymap.save 里的注释)。
            self.mapping = keymap.load_user()
            self.offset_x, self.offset_y = keymap.load_offset()
            self._auto_result = None
            self.setWindowTitle('手机投屏 · 校准键位')
            self.setMinimumWidth(DISPLAY_WIDTH + 300)

            self.list = QListWidget()
            self.list.setMinimumWidth(240)

            self.image = ClickLabel(self._on_pick)
            self.image.setFixedSize(DISPLAY_WIDTH, int(DISPLAY_WIDTH * 9 / 16))

            self.hint = QLabel('先选左边的键, 再在右边画面上点它对应的按钮。')
            self.hint.setWordWrap(True)

            # 整体偏移: 校准点整体偏左/偏右时在这里微调, 对所有键和点击生效。
            # 改一下就自动落盘, 关窗/重开都不会丢。
            self.offset_x_spin = QDoubleSpinBox()
            self.offset_x_spin.setRange(-keymap.OFFSET_LIMIT, keymap.OFFSET_LIMIT)
            self.offset_x_spin.setDecimals(3)
            self.offset_x_spin.setSingleStep(0.005)
            self.offset_x_spin.setValue(self.offset_x)
            self.offset_y_spin = QDoubleSpinBox()
            self.offset_y_spin.setRange(-keymap.OFFSET_LIMIT, keymap.OFFSET_LIMIT)
            self.offset_y_spin.setDecimals(3)
            self.offset_y_spin.setSingleStep(0.005)
            self.offset_y_spin.setValue(self.offset_y)
            self.offset_x_spin.valueChanged.connect(self._on_offset_changed)
            self.offset_y_spin.valueChanged.connect(self._on_offset_changed)
            offset_row = QHBoxLayout()
            offset_row.addWidget(QLabel('水平偏移'))
            offset_row.addWidget(self.offset_x_spin)
            offset_row.addWidget(QLabel('垂直偏移'))
            offset_row.addWidget(self.offset_y_spin)

            # 必须在 hint 建好之后再连: 填充列表会触发 currentRowChanged,
            # 那一下就去读 self.hint 了。
            self.list.currentRowChanged.connect(lambda _: self._update_hint())
            self._fill_list()

            self.auto_button = QPushButton('自动定位按钮')
            self.auto_button.clicked.connect(self._auto_locate)
            self.save_button = QPushButton('保存')
            self.save_button.clicked.connect(self._save)
            close_button = QPushButton('关闭')
            close_button.clicked.connect(self.close)
            buttons = QHBoxLayout()
            buttons.addWidget(self.auto_button)
            buttons.addWidget(self.save_button)
            buttons.addWidget(close_button)

            right = QVBoxLayout()
            right.addWidget(self.image)
            right.addWidget(self.hint)
            right.addLayout(offset_row)
            right.addLayout(buttons)
            layout = QHBoxLayout(self)
            layout.addWidget(self.list)
            layout.addLayout(right)

            self.timer = QTimer(self)
            self.timer.timeout.connect(self._refresh_frame)
            self.timer.start(500)
            self._refresh_frame()

        # ------------------------------------------------------------------

        def _fill_list(self, keep_row=0):
            self.list.blockSignals(True)
            self.list.clear()
            for key, label in keymap.CALIBRATION_KEYS:
                name = keymap.normalize_key(key)
                text = f'{label}  ({key})'
                point = self.mapping.get(name)
                if point is not None:
                    text += f'  ✓ {point[0]:.3f}, {point[1]:.3f}'
                else:
                    default = keymap.DEFAULT_KEYMAP.get(name)
                    if default is not None:
                        text += f'  (默认 {default[0]:.3f}, {default[1]:.3f})'
                item = QListWidgetItem(text)
                item.setData(Qt.UserRole, key)
                self.list.addItem(item)
            self.list.setCurrentRow(max(0, min(keep_row, self.list.count() - 1)))
            self.list.blockSignals(False)

        def _current_key(self):
            item = self.list.currentItem()
            return None if item is None else item.data(Qt.UserRole)

        def _update_hint(self):
            key = self._current_key()
            if key is None:
                self.hint.setText('先选一个键。')
                return
            label = dict(keymap.CALIBRATION_KEYS).get(key, key)
            self.hint.setText(f'请在电脑屏幕的这个校准窗口里，点画面上的「{label}」按钮。'
                              f'点完会自动跳到下一个键（不是去点手机屏幕）。')

        def _autosave(self, message=None):
            """点一个键/调一次偏移就落盘, 不再依赖用户记得点「保存」。"""
            ok = keymap.save(self.mapping, (self.offset_x, self.offset_y))
            if ok:
                self.save_button.setText('已自动保存')
                if message:
                    self.hint.setText(message)
            return ok

        def _on_offset_changed(self, value=None):
            self.offset_x = self.offset_x_spin.value()
            self.offset_y = self.offset_y_spin.value()
            self._autosave(f'整体偏移: 水平 {self.offset_x:+.3f}, 垂直 {self.offset_y:+.3f} '
                           '(触点实际落点会在画面十字标记处)')

        def _on_pick(self, x_ratio, y_ratio):
            key = self._current_key()
            if key is None:
                self.hint.setText('先在左边选一个键, 再在电脑屏幕的校准窗口里点画面上对应位置。')
                return
            self.mapping[keymap.normalize_key(key)] = (x_ratio, y_ratio)
            logger.info(f'手机投屏: 键位 {key} -> {x_ratio:.3f}, {y_ratio:.3f}')
            self._autosave()
            row = self.list.currentRow()
            self._fill_list(keep_row=row)
            # 自动跳到下一个还没设置的键, 都设置完了就停着。
            for offset in range(1, self.list.count() + 1):
                index = (row + offset) % self.list.count()
                key_at = self.list.item(index).data(Qt.UserRole)
                if self.mapping.get(keymap.normalize_key(key_at)) is None:
                    self.list.setCurrentRow(index)
                    break
            else:
                self.list.setCurrentRow(row)

        def _probe_joystick_frame(self, baseline):
            """按住左下角把半透明摇杆唤出来, 抓一帧再松开。

            内置引擎直接发触点; 桌面端(NectarLink)窗口靠 Pynput 鼠标按住。
            无论哪条路都保证 finally 里抬起, 不把手指/鼠标留在手机上。
            """
            if self.capture is None or baseline is None:
                return None
            h, w = baseline.shape[:2]
            # 默认摇杆大致在左下 18%/78%; 探测点只用来「唤出」摇杆,
            # 真正写进键位表的是差分定位出来的中心和半径。
            fx, fy = int(w * 0.18), int(h * 0.78)
            frame = None
            if hasattr(self.capture, 'send_touch'):
                from ok.device.capture_methods.phone_mirror_socket import (
                    TOUCH_DOWN, TOUCH_UP)
                to_ratio = getattr(self.capture, 'normalize_ratio', None)
                if callable(to_ratio):
                    rx, ry = to_ratio(fx / w, fy / h)
                else:
                    rx, ry = fx / w, fy / h
                self.capture.send_touch(TOUCH_DOWN, rx, ry)
                try:
                    time.sleep(0.3)
                    frame = self.capture.do_get_frame()
                finally:
                    self.capture.send_touch(TOUCH_UP, rx, ry)
                return frame

            getter = getattr(self.capture, 'get_abs_cords', None)
            if not callable(getter):
                return None
            try:
                abs_x, abs_y = getter(fx, fy)
            except Exception:
                return None
            from pynput import mouse
            controller = mouse.Controller()
            controller.position = (abs_x, abs_y)
            time.sleep(0.05)
            controller.press(mouse.Button.left)
            try:
                time.sleep(0.3)
                frame = self.capture.do_get_frame()
            finally:
                controller.release(mouse.Button.left)
            return frame

        def _auto_locate(self):
            """识别右下角技能按钮 + 左下角移动摇杆, 只补还没校准过的键。

            摇杆静止时几乎透明, 会先按住左下角唤出它再抓帧; 识别结果画圈,
            手工点过的键一律不覆盖, 失败也只提示不猜坐标。
            """
            baseline = None
            if self.capture is not None:
                try:
                    baseline = self.capture.do_get_frame()
                except Exception as e:
                    logger.debug(f'手机投屏: 自动定位取帧失败({e})')
            if baseline is None:
                self.hint.setText('还没拿到投屏画面, 等电脑屏幕上的校准窗口出现画面后再点自动定位。')
                return
            try:
                # 四个方向点都填了但几何不成立(挤成一团/左右相反)时,
                # 不能继续拿它当摇杆拖屏幕 —— 按"未校准"重新定位。
                joystick_invalid = keymap.joystick_layout_from(self.mapping) is None
                existing = dict(self.mapping)
                if joystick_invalid:
                    for key in keymap.DIRECTION_KEYS:
                        existing.pop(key, None)
                result = button_detect.suggest_keymap(baseline, existing)
                need_joystick = joystick_invalid or not all(
                    k in self.mapping for k in keymap.DIRECTION_KEYS)
                if result.joystick is None and need_joystick:
                    self.hint.setText('正在按住左下角唤出移动摇杆…')
                    probe = self._probe_joystick_frame(baseline)
                    if probe is not None:
                        result = button_detect.suggest_keymap(
                            probe, existing, baseline=baseline)
            except Exception as e:
                logger.error(f'手机投屏: 自动定位按钮失败({e})')
                self.hint.setText(f'自动定位失败: {e}')
                return
            self._auto_result = result
            if not result.mapping:
                detail = '；'.join(result.reasons) or '没识别到按钮'
                self.hint.setText(f'自动定位没找到新按钮: {detail}。可以在电脑屏幕的校准窗口里手动点。')
                return
            for key, point in result.mapping.items():
                self.mapping[key] = point
            row = self.list.currentRow()
            self._fill_list(keep_row=row)
            self._autosave()
            self.hint.setText('已自动定位并保存: ' + '；'.join(result.reasons)
                              + '。圈错了可以手动点对应键覆盖。')

        def _refresh_frame(self):
            if self.capture is None:
                self.capture, self._owns_capture = _attach_capture(self.engine)
                self._misses = 0
                if self.capture is None:
                    self.hint.setText(frames.status_hint())
                    return
            frame = self.capture.do_get_frame()
            if frame is None:
                self._misses += 1
                if self._owns_capture and self._misses >= RECONNECT_AFTER_MISSES:
                    frames.release(self.capture, True)
                    self.capture = None
                    self._misses = 0
                    self.hint.setText('投屏画面断了, 正在重新连接…')
                return
            self._misses = 0
            height, width = frame.shape[:2]
            if width <= 0 or height <= 0:
                return
            # 画面上的十字是"画面正中 + 整体偏移"的参考点: 调偏移时能看到
            # 触点落点往哪边挪。必须画在副本上 —— do_get_frame 可能返回任务
            # 正在用的缓存帧, 直接画会污染对方识图。
            frame = frame.copy()
            if self._auto_result is not None:
                frame = button_detect.annotate(frame, self._auto_result)
            cx = int(round((0.5 + self.offset_x) * (width - 1)))
            cy = int(round((0.5 + self.offset_y) * (height - 1)))
            cv2.drawMarker(frame, (cx, cy), (0, 0, 255), cv2.MARKER_CROSS, 24, 2)
            # 竖屏时只按宽度缩放会把窗口撑到两千像素高(屏幕放不下), 所以宽高
            # 都要卡: 取更小的那个缩放比。
            scale = min(DISPLAY_WIDTH / width, MAX_DISPLAY_HEIGHT / height)
            target = (max(1, int(width * scale)), max(1, int(height * scale)))
            pixmap = _to_pixmap(cv2.resize(frame, target))
            if pixmap is None:
                return
            self.image.setPixmap(pixmap)
            self.image.setFixedSize(target[0], target[1])
            self.setMinimumWidth(target[0] + 300)

        def _save(self):
            if keymap.save(self.mapping, (self.offset_x, self.offset_y)):
                self.save_button.setText('已保存')
                self.save_button.setEnabled(False)
                self.hint.setText(f'已保存到 {keymap.keymap_path()} (偏移也会同步)')
            else:
                self.hint.setText('保存失败(见日志)')

        def closeEvent(self, event):
            self.timer.stop()
            # 关窗也兜一次底: 哪怕没点「保存」, 刚才点的键和偏移都还在。
            keymap.save(self.mapping, (self.offset_x, self.offset_y))
            frames.release(self.capture, self._owns_capture)
            self.capture = None
            super().closeEvent(event)

    return CalibrationDialog


def open_calibration_dialog(parent=None, engine=None):
    """打开校准窗口(阻塞式); 返回是否保存过。"""
    dialog_class = _build_dialog_class()
    dialog = dialog_class(parent, engine)
    dialog.exec()
    return bool(keymap.is_calibrated())
