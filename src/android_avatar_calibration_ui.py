"""手机投屏头像校准窗口：看着实时队伍栏，用户点名哪个头像是谁。

手游队伍栏只显示两个待命角色，自动识别经常认错/认不出。这个窗口把当前
画面截出来并框出头像槽位，让用户直接给每个框选角色；同时显示脚本实时
推断的当前上场角色，供用户核对。保存时只把用户标过的槽位学成模板。
"""

import cv2

from ok import Logger

from src import phone_mirror_frames as frames
from src.phone_mirror_pairing import _to_pixmap

logger = Logger.get_logger(__name__)

DISPLAY_WIDTH = 900
MAX_DISPLAY_HEIGHT = 660
REFRESH_MS = 600


def _build_dialog_class():
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLabel,
                                   QMessageBox, QPushButton, QVBoxLayout)

    class CalibrationDialog(QDialog):
        def __init__(self, parent=None, engine=None):
            super().__init__(parent)
            self.setWindowTitle('手机投屏 · 校准角色头像')
            self.engine = engine
            self.capture = None
            self._owns_capture = False
            self._misses = 0
            self._frame = None
            self._bars = []
            self._combos = []
            self._last_signature = None

            from config import _MUMU_TEAM_CHARACTERS
            self.characters = [name for name in _MUMU_TEAM_CHARACTERS if name]

            self.image_label = QLabel('正在读取手机画面…')
            self.image_label.setAlignment(Qt.AlignCenter)
            self.image_label.setStyleSheet('background:#111;')
            self.current_label = QLabel('当前脚本认为上场角色：未知')
            self.hint = QLabel('画面里框出的两个头像是待命队员。给每个框选对应角色，保存后只学这些框。')
            self.hint.setWordWrap(True)

            self.slots_layout = QVBoxLayout()
            save = QPushButton('保存校准')
            save.clicked.connect(self._save)
            cancel = QPushButton('取消')
            cancel.clicked.connect(self.reject)
            buttons = QHBoxLayout()
            buttons.addStretch(1)
            buttons.addWidget(cancel)
            buttons.addWidget(save)

            layout = QVBoxLayout(self)
            layout.addWidget(self.image_label)
            layout.addWidget(self.current_label)
            layout.addWidget(self.hint)
            layout.addLayout(self.slots_layout)
            layout.addLayout(buttons)

            self.capture, self._owns_capture = frames.acquire(engine)
            self.timer = QTimer(self)
            self.timer.timeout.connect(self._refresh)
            self.timer.start(REFRESH_MS)
            self._refresh()

        def _rebuild_combos(self, count):
            while self._combos:
                item = self._combos.pop()
                item.setParent(None)
                item.deleteLater()
            for index in range(count):
                row = QHBoxLayout()
                row.addWidget(QLabel(f'框 {index + 1} 是：'))
                combo = QComboBox()
                combo.addItem('（不选）')
                combo.addItems(self.characters)
                row.addWidget(combo, 1)
                self.slots_layout.addLayout(row)
                self._combos.append(combo)

        def _current_on_field(self):
            from ok import og
            from src.android_team_detect import pick_task
            from src.char.CharFactory import canonical_display_name
            task = pick_task(getattr(og, 'executor', None)) if getattr(og, 'executor', None) else None
            if task is None:
                return '未知（请先启动一次自动战斗）'
            try:
                index = task.android_current_char_from_team_bar()
                team = task.android_configured_team() or []
                if index is not None and index < len(team):
                    return str(canonical_display_name(team[index]))
            except Exception:
                pass
            return '未知（可先点「识别当前编队」或切换角色）'

        def _refresh(self):
            if self.capture is None:
                self.image_label.setText(frames.status_hint())
                return
            frame = self.capture.do_get_frame()
            if frame is None:
                self._misses += 1
                self.image_label.setText(f'等待画面… ({frames.status_hint()})')
                return
            self._misses = 0
            from src import android_team_avatars as ava
            bars = ava.find_slot_bars(frame)
            self._frame = frame.copy()
            self._bars = bars
            for index, bar in enumerate(bars):
                # find_slot_bars 返回 (bar_y, bar_cx, bar_len)，不是矩形；
                # 用 template_rect 换成头像裁剪框再画给用户看。
                x, y, w, h = ava.template_rect(bar, self._frame.shape)
                cv2.rectangle(self._frame, (x, y), (x + w, y + h), (0, 255, 0), 3)
                cv2.putText(self._frame, str(index + 1), (x, max(20, y - 8)),
                            cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 0), 3)

            signature = (len(bars), tuple(tuple(int(v) for v in b) for b in bars))
            if signature != self._last_signature:
                self._last_signature = signature
                self._rebuild_combos(len(bars))
            self.current_label.setText('当前脚本认为上场角色：' + self._current_on_field())

            height, width = self._frame.shape[:2]
            scale = min(DISPLAY_WIDTH / width, MAX_DISPLAY_HEIGHT / height)
            target = (max(1, int(width * scale)), max(1, int(height * scale)))
            pixmap = _to_pixmap(cv2.resize(self._frame, target))
            self.image_label.setPixmap(pixmap)

        def _save(self):
            from src.android_team_detect import calibrate_avatar_slots
            assignments = []
            for index, combo in enumerate(self._combos):
                name = combo.currentText()
                if name and name != '（不选）':
                    assignments.append((index, name))
            if not assignments:
                QMessageBox.warning(self, '没有选择角色', '请至少给一个框选上角色名。')
                return
            ok, message = calibrate_avatar_slots(assignments, self._frame)
            if ok:
                QMessageBox.information(self, '校准完成', message)
                self.accept()
            else:
                QMessageBox.warning(self, '校准失败', message)

        def closeEvent(self, event):
            self.timer.stop()
            if self.capture is not None:
                frames.release(self.capture, self._owns_capture)
                self.capture = None
            super().closeEvent(event)

    return CalibrationDialog


def open_calibration_dialog(engine=None):
    dialog_class = _build_dialog_class()
    dialog = dialog_class(engine=engine)
    dialog.exec()
    dialog.deleteLater()
    return True
