"""设置界面里的「独立空间（可选安装）」页。

把 ok-ww 本体放进 OS 级独立空间运行，游戏本体仍留在真机主会话，
两边只通过本地回环的宿主屏幕桥（host_bridge）传递画面与输入。

默认不安装、不启用；不安装时原版启动方式完全不变。
这里只调用 vault/vault_launcher.py 的公开命令，不在 UI 进程里安装任何 hook。

边界：无 Hyper-V / VMware / Windows Sandbox 依赖，不引入虚拟机硬件特征；
Windows 进程枚举与 ACE 内核驱动仍可看到进程名/PID，不承诺内核级不可见或防封。
"""
import json
import os

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QThread, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QLayout,
                               QPlainTextEdit, QSizePolicy, QVBoxLayout)

from ok import Icon, Logger
from ok.ui.qt.kit.buttons import Button
from ok.ui.qt.kit.feedback import show_toast
from ok.ui.qt.widget.CustomTab import CustomTab

logger = Logger.get_logger(__name__)


class _FlowLayout(QLayout):
    """按可用宽度自动折行的流式布局，保证窄窗口下控件不被裁切。

    与 QHBoxLayout 不同，控件超出一行时自动换到下一行；
    minimumSize 只取单个最大子项，不会把所有子项宽度相加撑破滚动区。
    """

    def __init__(self, parent=None, margin=0, spacing=10):
        super().__init__(parent)
        self._items = []
        self.setContentsMargins(margin, margin, margin, margin)
        self.setSpacing(spacing)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations(Qt.Orientation(0))

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._layout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        left, top, right, bottom = self.getContentsMargins()
        max_w = max_h = 0
        for item in self._items:
            hint = item.minimumSize()
            max_w = max(max_w, hint.width())
            max_h = max(max_h, hint.height())
        return QSize(max_w + left + right, max_h + top + bottom)

    def _layout(self, rect, test_only):
        x, y = rect.x(), rect.y()
        line_height = 0
        spacing = self.spacing()
        for item in self._items:
            hint = item.sizeHint()
            if x + hint.width() > rect.right() and line_height > 0:
                x = rect.x()
                y += line_height + spacing
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), QSize(hint.width(), hint.height())))
            line_height = max(line_height, hint.height())
            x += hint.width() + spacing
        return y + line_height - rect.y()


def _vault_modules():
    """延迟导入，避免非 Windows 或精简包启动时报错。"""
    from vault import vault_config as vc
    from vault import vault_launcher as vl
    return vc, vl


class _VaultWorker(QThread):
    finished_ok = Signal(dict)
    failed = Signal(str)

    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs

    def run(self):
        try:
            self.finished_ok.emit(self._fn(*self._args, **self._kwargs))
        except Exception as exc:
            logger.warning(f'vault operation failed: {exc}')
            self.failed.emit(str(exc))


class VaultTab(CustomTab):
    def __init__(self):
        super().__init__()
        self._worker = None
        self._busy = False
        self._suppress_dialog = os.environ.get('QT_QPA_PLATFORM', '').lower() == 'offscreen'
        try:
            self._vc, self._vl = _vault_modules()
        except Exception as exc:
            self._vc = self._vl = None
            logger.warning(f'vault unavailable: {exc}')

        # 滚动区内容宽度始终跟随视口，禁止任何子项把 view 撑宽。
        self.view.setMinimumWidth(0)
        self.vBoxLayout.setSpacing(14)

        header = _FlowLayout(spacing=10)
        title = QLabel('独立空间（可选安装）')
        title.setProperty('role', 'subtitle')
        header.addWidget(title)
        self.doctor_button = Button('能力自检', icon='refresh')
        self.install_button = Button('安装隔离空间', icon='play', variant='primary')
        self.start_button = Button('启动隔离空间', icon='play')
        self.stop_button = Button('停止')
        self.uninstall_button = Button('卸载')
        for btn in (self.doctor_button, self.install_button, self.start_button,
                    self.stop_button, self.uninstall_button):
            header.addWidget(btn)
        self.addLayout(header)

        # 说明拆成短段落并留空行，长文本自动换行，窄窗口也能完整显示。
        for text in (
            '让 ok-ww 本体运行在自带独立容器里，游戏仍留在真机主会话，'
            '只通过本机回环 127.0.0.1:8766 传递画面与输入。'
            '默认不安装、不启用，不装时原启动方式完全不变。',

            '无 Hyper-V / VMware / Windows Sandbox 依赖，不引入虚拟机硬件特征；'
            '但 Windows 进程枚举与 ACE 内核驱动仍可看到进程名/PID，'
            '不承诺内核级不可见或防封。',

            '首次安装 / 启动会镜像私有运行时（约 1 分钟）。',
        ):
            self.add_widget(self._wrapped_label(text))

        self.add_widget(self._section_title('隔离与伪装选项'))
        mode_row = _FlowLayout(spacing=10)
        mode_row.addWidget(QLabel('隔离档位：'))
        self.mode_box = QComboBox()
        self.mode_box.addItems(['标准（受限 Medium 令牌）',
                                '实验：Low IL（可能不兼容）',
                                '实验：AppContainer（需 SID 校验）'])
        self.mode_box.setToolTip('推荐「标准」档；两个实验档在部分环境不兼容，会自动降级')
        self.mode_box.setMinimumWidth(240)
        mode_row.addWidget(self.mode_box)
        self.addLayout(mode_row)

        row = _FlowLayout(spacing=10)
        row.addWidget(QLabel('容器伪装：'))
        self.disguise_box = QComboBox()
        self.disguise_box.addItems(['none', 'uu', 'moonlight', 'todesk'])
        self.disguise_box.setMinimumWidth(140)
        row.addWidget(self.disguise_box)
        row.addWidget(QLabel('屏幕桥伪装：'))
        self.bridge_disguise_box = QComboBox()
        self.bridge_disguise_box.addItems(['none', 'uu', 'moonlight', 'todesk'])
        self.bridge_disguise_box.setMinimumWidth(140)
        row.addWidget(self.bridge_disguise_box)
        self.addLayout(row)

        opt = _FlowLayout(spacing=12)
        self.desktop_check = QCheckBox('独立桌面')
        self.job_check = QCheckBox('Job Object 约束')
        self.child_check = QCheckBox('叠加独立子会话')
        self.shortcut_check = QCheckBox('安装时创建桌面快捷方式')
        for box in (self.desktop_check, self.job_check,
                    self.child_check, self.shortcut_check):
            opt.addWidget(box)
        self.addLayout(opt)

        self.add_widget(self._section_title('当前状态'))
        self.status_label = self._wrapped_label('')
        self.status_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.add_widget(self.status_label)

        self.add_widget(self._section_title('运行输出 / 自检详情'))
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setLineWrapMode(QPlainTextEdit.WidgetWidth)
        self.output.setMinimumHeight(140)
        self.output.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.add_widget(self.output, stretch=1)

        self.doctor_button.clicked.connect(self._doctor)
        self.install_button.clicked.connect(self._install)
        self.start_button.clicked.connect(self._start)
        self.stop_button.clicked.connect(self._stop)
        self.uninstall_button.clicked.connect(self._uninstall)
        self._reload()

    @staticmethod
    def _wrapped_label(text=''):
        label = QLabel(text)
        label.setWordWrap(True)
        label.setMinimumWidth(0)
        label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        return label

    @staticmethod
    def _section_title(text):
        label = QLabel(text)
        label.setProperty('role', 'subtitle')
        label.setMinimumWidth(0)
        label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        return label

    @property
    def name(self):
        return '独立空间'

    @property
    def icon(self):
        return Icon.APPLICATION

    # ---------- 配置与状态 ----------

    def _settings(self):
        if not self._vc:
            return {}
        return self._vc.load_settings('default')

    def _reload(self):
        if not self._vc or not self._vl:
            self.status_label.setText('独立空间模块不可用（仅 Windows 绿色包支持）。')
            return
        cfg = self._settings()
        self.mode_box.setCurrentIndex(2 if cfg.get('app_container') else
                                      1 if cfg.get('low_il_token') else 0)
        self.disguise_box.setCurrentText(cfg.get('disguise', 'none'))
        self.bridge_disguise_box.setCurrentText(cfg.get('bridge_disguise', 'none'))
        self.desktop_check.setChecked(bool(cfg.get('private_desktop', True)))
        self.job_check.setChecked(bool(cfg.get('job_object', True)))
        self.child_check.setChecked(bool(cfg.get('child_session', False)))
        try:
            state = self._vl.status('default')
            lines = [
                f"安装状态：{'已安装' if state['installed'] else '未安装（原版启动不受影响）'}",
                f"容器进程：{'运行中' if state['okww_alive'] else '未运行'}"
                + (f" (PID {state['okww_pid']})" if state['okww_pid'] else ''),
                f"屏幕桥：{'健康' if state['bridge_healthy'] else '未启动'} {state['bridge_url']}",
                f"私有根：{state['root']}",
                f"隔离层：{json.dumps(state.get('layers') or {}, ensure_ascii=False)}",
            ]
            self.status_label.setText('\n'.join(lines))
        except Exception as exc:
            self.status_label.setText(f'状态读取失败：{exc}')

    def _apply_settings(self, *, installed=False):
        if not self._vc:
            return
        mode = self.mode_box.currentIndex()
        cfg = self._settings()
        cfg.update({
            'enabled': True if installed else cfg.get('enabled', False),
            'app_container': mode == 2,
            'low_il_token': mode == 1,
            'private_desktop': self.desktop_check.isChecked(),
            'job_object': self.job_check.isChecked(),
            'child_session': self.child_check.isChecked(),
            'disguise': self.disguise_box.currentText(),
            'bridge_disguise': self.bridge_disguise_box.currentText(),
        })
        self._vc.save_settings(cfg, 'default')

    # ---------- 后台执行 ----------

    def _run(self, fn, *args, **kwargs):
        if self._busy or not self._vl:
            return
        self._busy = True
        for btn in (self.doctor_button, self.install_button, self.start_button,
                    self.stop_button, self.uninstall_button):
            btn.setEnabled(False)
        self.output.appendPlainText('执行中，请稍候（首次镜像约 1 分钟）...')
        worker = _VaultWorker(fn, *args, **kwargs)
        self._worker = worker
        worker.finished_ok.connect(self._on_done)
        worker.failed.connect(self._on_fail)
        worker.start()

    def _on_done(self, result):
        self._busy = False
        for btn in (self.doctor_button, self.install_button, self.start_button,
                    self.stop_button, self.uninstall_button):
            btn.setEnabled(True)
        self.output.appendPlainText(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        self._reload()
        if not self._suppress_dialog:
            show_toast(self.window(), '独立空间操作完成', title='独立空间')

    def _on_fail(self, message):
        self._busy = False
        for btn in (self.doctor_button, self.install_button, self.start_button,
                    self.stop_button, self.uninstall_button):
            btn.setEnabled(True)
        self.output.appendPlainText('失败：' + message)
        show_toast(self.window(), f'独立空间操作失败：{message}', title='错误', tone='danger')

    def _doctor(self):
        self._run(self._vl.doctor)

    def _install(self):
        self._apply_settings(installed=True)
        self._run(self._vl.install, 'default',
                  disguise=self.disguise_box.currentText(),
                  bridge_disguise=self.bridge_disguise_box.currentText(),
                  shortcut=self.shortcut_check.isChecked())

    def _start(self):
        self._apply_settings(installed=False)
        self._run(self._vl.start, 'default',
                  bridge_disguise=self.bridge_disguise_box.currentText(),
                  force=True)

    def _stop(self):
        self._run(self._vl.stop, 'default', stop_bridge=True)

    def _uninstall(self):
        self._run(self._vl.uninstall, 'default', purge_data=False)
