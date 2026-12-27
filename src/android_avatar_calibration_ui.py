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


def _task_and_configured_team():
    """取当前可用 task 和用户手填的三人编队（官方显示名）。"""
    try:
        from ok import og
        from src.android_team_detect import pick_task
        executor = getattr(og, 'executor', None)
        task = pick_task(executor) if executor is not None else None
    except Exception:
        task = None
    if task is None:
        return None, []
    cfg = getattr(task, 'android_config', None)
    if not isinstance(cfg, dict):
        getter = getattr(task, 'get_global_config', None)
        cfg = getter('MuMu 安卓 Config') if callable(getter) else None
    if not isinstance(cfg, dict):
        return task, []
    names = [str(cfg.get(f'MuMu 编队角色{i}', '') or '').strip() for i in (1, 2, 3)]
    names = [name for name in names if name]
    if not names:
        names = [name.strip() for name in str(cfg.get('MuMu 编队', '')).split(',') if name.strip()]
    return task, names


def _build_dialog_class():
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import (QComboBox, QCompleter, QDialog, QHBoxLayout,
                                   QLabel, QMessageBox, QPushButton, QVBoxLayout)

    class RegionLabel(QLabel):
        """在画面上拖一个框，用来校准队伍栏扫描区域。"""

        def __init__(self, on_region):
            super().__init__()
            self._on_region = on_region
            self._start = None
            self.setAlignment(Qt.AlignCenter)
            self.setStyleSheet('background:#111;')

        def mousePressEvent(self, event):
            self._start = (event.position().x(), event.position().y())

        def mouseMoveEvent(self, event):
            if self._start is None or not self.width() or not self.height():
                return
            x, y = event.position().x(), event.position().y()
            sx, sy = self._start
            self._on_region(min(sx, x) / self.width(), min(sy, y) / self.height(),
                            max(sx, x) / self.width(), max(sy, y) / self.height(),
                            commit=False)

        def mouseReleaseEvent(self, event):
            if self._start is None or not self.width() or not self.height():
                return
            x, y = event.position().x(), event.position().y()
            sx, sy = self._start
            self._on_region(min(sx, x) / self.width(), min(sy, y) / self.height(),
                            max(sx, x) / self.width(), max(sy, y) / self.height(),
                            commit=True)
            self._start = None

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
            self.task, self.team_names = _task_and_configured_team()
            # 选项直接复用手填编队的三个名字；没填时才退回全角色列表。
            self.characters = self.team_names or [name for name in _MUMU_TEAM_CHARACTERS if name]
            # 显示成「中文 (英文)」，中文/英文/别名都能打；映射回手填编队的官方名。
            self.labels = []
            self.label_to_value = {}
            try:
                from src.endgame.characters import ZH_NAMES, EXTRA_ALIASES
                from src.android_team_detect import _display_to_canonical
                for name in self.characters:
                    zh = ZH_NAMES.get(name, '')
                    shown = f'{zh} ({name})' if zh and zh != name else name
                    if shown not in self.labels:
                        self.labels.append(shown)
                    self.label_to_value[shown] = name
                    for alias in (zh, _display_to_canonical(name, self.task),
                                  *EXTRA_ALIASES.get(name, ())):
                        alias = str(alias or '').strip()
                        if alias and alias != shown and alias not in self.labels:
                            self.labels.append(alias)
                        if alias:
                            self.label_to_value.setdefault(alias, name)
            except Exception:
                self.labels = [name for name in self.characters if name]
                self.label_to_value = {name: name for name in self.labels}

            self.pending_region = None
            self.image_label = RegionLabel(self._on_region_selected)
            self.image_label.setText('正在读取手机画面…')
            self.current_label = QLabel('当前脚本认为上场角色：未知')
            # 采集进度: 一行就说清"下一步让谁出战、要采谁、采到哪了"。
            self.harvest_label = QLabel('头像采集：未知')
            self.harvest_label.setWordWrap(True)
            harvest_row = QHBoxLayout()
            harvest_row.addWidget(self.harvest_label, 1)
            self.harvest_button = QPushButton('采集当前画面')
            self.harvest_button.clicked.connect(self._harvest_now)
            harvest_row.addWidget(self.harvest_button)
            self.hint = QLabel('绿框=脚本找到的待命头像；蓝框=队伍栏扫描区域。'
                               '识别不到头像时，在画面上拖一个蓝框覆盖整条队伍栏，再点「保存识别区域」。')
            self.hint.setWordWrap(True)

            self.region_label = QLabel('识别区域：默认')
            save_region = QPushButton('保存识别区域')
            save_region.clicked.connect(self._save_region)
            region_row = QHBoxLayout()
            region_row.addWidget(self.region_label, 1)
            region_row.addWidget(save_region)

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
            layout.addLayout(harvest_row)
            layout.addWidget(self.hint)
            layout.addLayout(region_row)
            layout.addLayout(self.slots_layout)
            layout.addLayout(buttons)

            self.capture, self._owns_capture = frames.acquire(engine)
            self.timer = QTimer(self)
            self.timer.timeout.connect(self._refresh)
            self.timer.start(REFRESH_MS)
            self._refresh()

        def _on_region_selected(self, x0, y0, x1, y1, commit=False):
            if x1 - x0 < 0.01 or y1 - y0 < 0.01:
                return
            self.pending_region = (x0, y0, x1, y1)
            self.region_label.setText(
                f'识别区域：待保存 ({x0:.3f}, {y0:.3f}) - ({x1:.3f}, {y1:.3f})')

        def _save_region(self):
            from src import android_team_avatars as ava
            if not self.pending_region:
                QMessageBox.information(self, '还没框选区域',
                                        '请先在画面上按住鼠标拖一个框，覆盖整条队伍栏。')
                return
            if ava.set_team_bar_region(*self.pending_region):
                self.region_label.setText('识别区域：已保存并立即生效')
            else:
                QMessageBox.warning(self, '保存失败', '识别区域写盘失败，请检查 configs 目录权限。')

        def _rebuild_combos(self, count):
            while self._combos:
                item = self._combos.pop()
                item.setParent(None)
                item.deleteLater()
            for index in range(count):
                row = QHBoxLayout()
                row.addWidget(QLabel(f'框 {index + 1} 是：'))
                combo = QComboBox()
                combo.setEditable(True)  # 直接打中文/英文搜索，不用翻长列表
                combo.setPlaceholderText('输入中文/英文筛选，如 爱弥斯 或 Aemeath')
                combo.addItem('（不选）')
                combo.addItems(self.labels)
                completer = QCompleter(self.labels, combo)
                completer.setCaseSensitivity(Qt.CaseInsensitive)
                completer.setFilterMode(Qt.MatchContains)
                completer.setCompletionMode(QCompleter.PopupCompletion)
                combo.setCompleter(completer)
                # QComboBox 自带补全有时不弹，输入时显式弹一次。
                combo.lineEdit().textEdited.connect(lambda text, c=completer: c.complete())
                combo.currentTextChanged.connect(self._update_current_label)
                row.addWidget(combo, 1)
                self.slots_layout.addLayout(row)
                self._combos.append(combo)

        def _resolve_choice(self, text):
            """把用户输入的中文/英文/别名归一成手填编队里的官方名。"""
            text = str(text or '').strip()
            if not text or text == '（不选）':
                return ''
            if text in self.team_names:
                return text
            try:
                from ok.ui.qt.tasks.config_editors import resolve_searchable_choice
                resolved = resolve_searchable_choice(text, self.label_to_value)
                if resolved in self.team_names:
                    return resolved
            except Exception:
                pass
            try:
                from src.android_team_detect import _display_to_canonical
                canonical = _display_to_canonical(text, self.task)
                for name in self.team_names:
                    if _display_to_canonical(name, self.task) == canonical:
                        return name
            except Exception:
                pass
            return text

        def _update_current_label(self, frame=None, *args, state=None):
            # 下拉的 currentTextChanged 也会调到这里, 那个信号传进来的是一段文字,
            # 不能当成画面用。
            if not hasattr(frame, 'shape'):
                frame = getattr(self, '_frame', None)
            if state is None:
                state = self._team_state()
            text = self._current_on_field(frame, state=state)
            self.current_label.setText(f'当前上场角色（脚本识别）：{text}')
            self.setWindowTitle(f'手机投屏 · 校准角色头像 · 当前：{text}')

        def _team_state(self):
            """拿一次脚本自己的队伍栏识别结果（当前出战 + 待命名单 + 失败原因）。"""
            if self.task is None:
                return None
            try:
                return self.task.android_team_state(frame=self._frame, allow_learn=False)
            except Exception:
                return None

        def _display(self, name):
            try:
                from src.char.CharFactory import canonical_display_name
                label = canonical_display_name(name)
                if label:
                    return str(label)
            except Exception:
                pass
            text = str(name or '')
            for prefix in ('Labels.char_', 'char_'):
                if text.startswith(prefix):
                    return text[len(prefix):]
            return text

        def _annotate_slots(self, frame, state):
            """在预览图上直接写清「这一格是谁、多少分、没认出来」。

            校准最容易踩的坑是"框对了但名字是错的", 只靠下面一行文字看不出来。
            把识别结果画在头像旁边, 用户一眼就能确认识别对不对, 认错当场改下拉。
            """
            from src import android_team_avatars as ava
            for item in (state or {}).get('visible') or []:
                slot = item.get('slot') or {}
                bar = slot.get('bar')
                if not bar:
                    continue
                try:
                    x, y, w, h = ava.template_rect(bar, frame.shape)
                except Exception:
                    continue
                score = float(item.get('score') or 0)
                if item.get('label'):
                    text = f'{item["label"]} {score:.2f}'
                    color = (0, 255, 0) if score >= 0.72 else (0, 200, 255)
                else:
                    text = '未识别'
                    color = (0, 0, 255)
                cv2.rectangle(frame, (x, y), (x + w, y + h), color, 2)
                cv2.putText(frame, text, (max(2, x - 150), y + h // 2),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.8, color, 2)
            current = (state or {}).get('current_label')
            if current:
                cv2.putText(frame, f'当前出战 {current}', (20, 46),
                            cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 255), 3)

        def _live_on_field_from_frame(self, frame):
            """不等用户标注，直接用当前帧识别待命头像，反推手填编队里缺的人。"""
            if frame is None or self.task is None or not self.team_names:
                return None
            try:
                from src import android_team_avatars as ava
                from src.android_team_detect import _display_to_canonical
                allowed = [_display_to_canonical(name, self.task) for name in self.team_names]
                allowed = [str(getattr(c, 'value', c)) for c in allowed if c]
                slots = ava.read_team(
                    frame, self.task.android_avatar_store(),
                    self.task.android_pc_face_bank(), allowed=allowed,
                    official=self.task.android_official_avatar_bank())
                visible = set()
                for slot in slots or []:
                    name = slot.get('name')
                    if not name or float(slot.get('score') or 0) < 0.52:
                        continue
                    canonical = _display_to_canonical(str(name), self.task)
                    if canonical:
                        visible.add(str(getattr(canonical, 'value', canonical)))
                missing = [name for name, canonical in zip(self.team_names, allowed)
                           if canonical not in visible]
                if len(missing) == 1:
                    return missing[0]
            except Exception:
                pass
            return None

        def _current_on_field(self, frame=None, state=None):
            """当前上场角色：优先脚本自己的队伍栏结论，认不出时说明原因。

            顺序刻意是「脚本识别 -> 当前帧反推 -> 下拉反推」：校准界面要展示的
            正是脚本此刻的判断，而不是用用户刚填的下拉去自证（那样永远"看起来对"）。
            """
            from src.char.CharFactory import canonical_display_name
            if state is None:
                state = self._team_state()
            if state and state.get('current_label'):
                standby = [item['label'] for item in state.get('visible') or []
                           if item.get('label')]
                extra = f'（待命 {", ".join(standby)}）' if standby else ''
                return f'{state["current_label"]}{extra}'
            live = self._live_on_field_from_frame(frame)
            if live:
                return live
            selected = [self._resolve_choice(combo.currentText()) for combo in self._combos]
            selected = [name for name in selected if name and name in self.team_names]
            if self.team_names:
                missing = [name for name in self.team_names if name not in selected]
                if len(missing) == 1:
                    return missing[0]
                if not missing:
                    return '无（手填编队的角色都在画面上）'
            if self.task is None:
                return '未知（请先启动一次自动战斗）'
            reason = (state or {}).get('reason')
            if reason:
                return f'未识别（{reason}）'
            return '未知（可先给上面的框选角色，脚本自动反推）'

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

            region = self.pending_region or (*ava.STRIP_X[:1], *ava.STRIP_Y[:1],
                                             ava.STRIP_X[1], ava.STRIP_Y[1])
            rx0, ry0, rx1, ry1 = region
            rw, rh = self._frame.shape[1], self._frame.shape[0]
            cv2.rectangle(self._frame,
                          (int(rx0 * rw), int(ry0 * rh)),
                          (int(rx1 * rw), int(ry1 * rh)), (255, 128, 0), 2)

            # 只按槽位数量重建下拉：血条坐标每帧微抖，带上坐标会无限叠加行。
            signature = len(bars)
            if signature != self._last_signature:
                self._last_signature = signature
                self._rebuild_combos(len(bars))
            # 每个头像旁边写上"脚本认成谁、多少分"，顶上写"当前出战是谁"；
            # 用户不用翻日志就能确认识别对不对。
            state = self._team_state()
            self._annotate_slots(self._frame, state)
            self._update_current_label(self._frame, state=state)
            self._update_harvest_label()

        def _harvest_session(self):
            if self.task is None:
                return None
            try:
                return self.task.android_harvest_session()
            except Exception:
                return None

        def _update_harvest_label(self):
            session = self._harvest_session()
            if session is None:
                self.harvest_label.setText('头像采集：请先启动一次自动战斗，脚本才能拿到角色表和模板库')
                return
            self.harvest_label.setText(f'头像采集 · {session.coverage_text()} · '
                                       f'{session.describe_step()}')

        def _harvest_now(self):
            """把当前这一帧按计划入库(标签来自计划, 不是识别结果)。"""
            if self.task is None:
                self.harvest_label.setText('头像采集：请先启动一次自动战斗')
                return
            frame = self._frame
            try:
                saved, reason = self.task.android_harvest_capture(frame=frame)
            except Exception as e:
                self.harvest_label.setText(f'头像采集失败：{e}')
                return
            self._update_harvest_label()
            self.harvest_label.setText(self.harvest_label.text() + f' · 刚才 {reason}')

            height, width = self._frame.shape[:2]
            scale = min(DISPLAY_WIDTH / width, MAX_DISPLAY_HEIGHT / height)
            target = (max(1, int(width * scale)), max(1, int(height * scale)))
            pixmap = _to_pixmap(cv2.resize(self._frame, target))
            self.image_label.setPixmap(pixmap)

        def _save(self):
            from src.android_team_detect import calibrate_avatar_slots
            assignments = []
            for index, combo in enumerate(self._combos):
                name = self._resolve_choice(combo.currentText())
                if name:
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
