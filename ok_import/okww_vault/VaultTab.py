"""设置界面里的「独立空间（可选安装）」页。

把 ok-ww 本体放进 OS 级独立空间运行，游戏本体仍留在真机主会话，
两边只通过本地回环的宿主屏幕桥（host_bridge）传递画面与输入。

默认不安装、不启用；不安装时原版启动方式完全不变。
这里只调用 vault/vault_launcher.py 的公开命令，不在 UI 进程里安装任何 hook。

边界：无 Hyper-V / VMware / Windows Sandbox 依赖，不引入虚拟机硬件特征；
Windows 进程枚举与 ACE 内核驱动仍可看到进程名/PID，不承诺内核级不可见或防封。
"""
import importlib
import json
import os
import sys

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QThread, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QLayout,
                               QLineEdit, QPlainTextEdit, QSizePolicy, QVBoxLayout, QWidget)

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
            if item.isEmpty():
                continue
            hint = item.minimumSize()
            max_w = max(max_w, hint.width())
            max_h = max(max_h, hint.height())
        return QSize(max_w + left + right, max_h + top + bottom)

    def _layout(self, rect, test_only):
        x, y = rect.x(), rect.y()
        line_height = 0
        spacing = self.spacing()
        for item in self._items:
            if item.isEmpty():
                continue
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
    """延迟导入插件自带的 vault 包，避免非 Windows 或精简包启动时报错。

    旧版（v1.10.45/46）把 ``vault/`` 放在工作目录根，进程里可能已经加载过
    旧 ``vault`` 包；此时 ``sys.modules['vault']`` 会挡住插件自带的新版包，
    导致 ``from vault import vm_provider`` 抛 ImportError。这里先清理所有
    不指向插件目录的 ``vault*`` 模块再导入，保证始终使用插件内版本。
    """
    plugin_root = os.path.abspath(os.path.dirname(__file__))
    plugin_vault = os.path.abspath(os.path.join(plugin_root, 'vault'))
    for name in list(sys.modules):
        if name != 'vault' and not name.startswith('vault.'):
            continue
        module = sys.modules.get(name)
        path = getattr(module, '__file__', '') or ''
        if path and os.path.abspath(path).startswith(plugin_vault):
            continue
        sys.modules.pop(name, None)
    if plugin_root not in sys.path:
        sys.path.insert(0, plugin_root)
    importlib.invalidate_caches()
    from vault import vault_config as vc
    from vault import vault_launcher as vl
    from vault import vm_provider as vp
    return vc, vl, vp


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
        self._vault_error = ''
        try:
            self._vc, self._vl, self._vp = _vault_modules()
        except Exception as exc:
            self._vc = self._vl = self._vp = None
            self._vault_error = f'{type(exc).__name__}: {exc}'
            logger.warning(f'vault unavailable: {self._vault_error}')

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
            '让 ok-ww 本体运行在独立空间里，游戏仍留在真机主会话，'
            '只通过宿主屏幕桥传递画面与输入。'
            '默认不安装、不启用，不装时原启动方式完全不变。'

            '本页由「独立空间」插件提供，可在插件管理页随时启用或停用。',

            '支持两种启动模式：OS 级隔离容器（默认，无虚拟机硬件特征）'
            '与虚拟机模式（需本机已装 VMware / VirtualBox / Hyper-V 等，'
            '并准备一台 Windows 虚拟机，在 VM 内运行 okww 连接宿主桥）。',

            '两种模式都不承诺绕过 ACE 检测或防封；'
            '容器模式下 Windows 进程枚举与 ACE 内核驱动仍可看到进程名/PID。'
            '容器首次安装 / 启动会镜像私有运行时（约 1 分钟）。',
        ):
            self.add_widget(self._wrapped_label(text))

        self.add_widget(self._section_title('启动模式'))
        backend_row = _FlowLayout(spacing=10)
        backend_row.addWidget(QLabel('运行后端：'))
        self.backend_box = QComboBox()
        self.backend_box.addItems(['OS 级隔离容器（默认）', '虚拟机模式（VM）'])
        self.backend_box.setMinimumWidth(240)
        backend_row.addWidget(self.backend_box)
        self.addLayout(backend_row)

        self.vm_panel = QWidget()
        self.vm_panel.setMinimumWidth(0)
        vm_layout = QVBoxLayout(self.vm_panel)
        vm_layout.setContentsMargins(0, 4, 0, 4)
        vm_layout.setSpacing(8)
        self.vm_hint = self._wrapped_label('')
        vm_layout.addWidget(self.vm_hint)
        provider_row = _FlowLayout(spacing=10)
        provider_row.addWidget(QLabel('虚拟机平台：'))
        self.vm_provider_box = QComboBox()
        self.vm_provider_box.addItems(['auto（自动探测）', 'hyperv', 'vmware',
                                       'virtualbox', 'qemu', 'custom（自定义命令）'])
        self.vm_provider_box.setMinimumWidth(200)
        provider_row.addWidget(self.vm_provider_box)
        vm_layout.addLayout(provider_row)
        self.vm_name_edit = self._add_vm_field(vm_layout, '虚拟机名称：',
                                               'Hyper-V / VirtualBox 的虚拟机名称')
        self.vm_path_edit = self._add_vm_field(vm_layout, '虚拟机路径：',
                                               'VMware .vmx 或 QEMU 磁盘镜像路径')
        self.vm_host_edit = self._add_vm_field(vm_layout, '宿主桥地址：',
                                               'VM 内访问宿主机的 IP；留空自动探测')
        self.vm_start_edit = self._add_vm_field(vm_layout, '启动命令：',
                                                '可选；custom 模式必填，支持 {name}/{path}/{host}/{port}/{token}')
        self.vm_stop_edit = self._add_vm_field(vm_layout, '停止命令：',
                                               '可选；custom 模式不填则按进程 PID 结束')
        self.add_widget(self.vm_panel)
        self.backend_box.currentIndexChanged.connect(self._on_backend_changed)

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
        self._probe_vm_providers()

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

    @staticmethod
    def _add_vm_field(parent_layout, title, placeholder):
        row = _FlowLayout(spacing=10)
        row.addWidget(QLabel(title))
        edit = QLineEdit()
        edit.setPlaceholderText(placeholder)
        edit.setMinimumWidth(220)
        edit.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        row.addWidget(edit)
        parent_layout.addLayout(row)
        return edit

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

    def _on_backend_changed(self, *_args):
        self.vm_panel.setVisible(self.backend_box.currentIndex() == 1)
        self._refresh_vm_hint()

    def _refresh_vm_hint(self):
        data = getattr(self, '_vm_probe_result', None)
        if not data:
            self.vm_hint.setText('正在探测本机虚拟机平台...')
            return
        detected = data.get('detected', {})
        available = [name for name, info in detected.items() if info.get('available')]
        if available:
            summary = '已检测到可用平台：' + '、'.join(available)
        else:
            summary = ('未检测到可用虚拟机平台：'
                       + '；'.join(f'{k}: {v.get("reason", "")}' for k, v in detected.items()))
        self.vm_hint.setText(summary + f'\nVM 内访问宿主桥的地址：{data.get("host", "")}（可手动覆盖）')

    def _probe_vm_providers(self):
        if not self._vp:
            self.vm_hint.setText('虚拟机提供器不可用。')
            return
        vp = self._vp
        worker = _VaultWorker(lambda: {
            'detected': vp.detect_providers(),
            'host': vp.detect_bridge_host(),
        })
        self._vm_probe_worker = worker
        worker.finished_ok.connect(self._on_vm_probe)
        worker.failed.connect(lambda msg: self.vm_hint.setText(f'虚拟机探测失败：{msg}'))
        worker.start()

    def _on_vm_probe(self, result):
        self._vm_probe_result = result
        self._refresh_vm_hint()

    def _reload(self):
        if not self._vc or not self._vl:
            detail = f'（{self._vault_error}）' if self._vault_error else '（仅 Windows 绿色包支持）'
            self.status_label.setText(f'独立空间模块不可用{detail}；请重启 ok-ww 或更新插件后重试。')
            return
        cfg = self._settings()
        vm_mode = cfg.get('backend', 'container') == 'vm'
        self.backend_box.blockSignals(True)
        self.backend_box.setCurrentIndex(1 if vm_mode else 0)
        self.backend_box.blockSignals(False)
        self.vm_panel.setVisible(vm_mode)
        self.vm_provider_box.setCurrentText(
            cfg.get('vm_provider', 'auto') if cfg.get('vm_provider', 'auto') in
            ('auto', 'hyperv', 'vmware', 'virtualbox', 'qemu', 'custom') else 'auto')
        self.vm_name_edit.setText(cfg.get('vm_name', ''))
        self.vm_path_edit.setText(cfg.get('vm_path', ''))
        self.vm_host_edit.setText(cfg.get('bridge_host', ''))
        self.vm_start_edit.setText(cfg.get('vm_start_cmd', ''))
        self.vm_stop_edit.setText(cfg.get('vm_stop_cmd', ''))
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
                f"启动模式：{'虚拟机模式（VM）' if vm_mode else 'OS 级隔离容器'}",
                f"安装状态：{'已安装' if state['installed'] else '未安装（原版启动不受影响）'}",
            ]
            if vm_mode:
                lines.extend([
                    f"虚拟机状态：{'运行中' if state['okww_alive'] else '未运行'}"
                    + (f"（{state.get('vm_provider_used') or state.get('vm_provider')}"
                       + (f"：{state['vm_detail']}" if state.get('vm_detail') else '') + '）'),
                    f"VM 桥地址：{state.get('vm_bridge_url') or ''}",
                ])
            else:
                lines.append(f"容器进程：{'运行中' if state['okww_alive'] else '未运行'}"
                             + (f" (PID {state['okww_pid']})" if state['okww_pid'] else ''))
            lines.extend([
                f"屏幕桥：{'健康' if state['bridge_healthy'] else '未启动'} {state['bridge_url']}",
                f"私有根：{state['root']}",
            ])
            if state.get('layers'):
                lines.append(f"隔离层：{json.dumps(state.get('layers') or {}, ensure_ascii=False)}")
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
            'backend': 'vm' if self.backend_box.currentIndex() == 1 else 'container',
            'vm_provider': self.vm_provider_box.currentText().split('（')[0],
            'vm_name': self.vm_name_edit.text().strip(),
            'vm_path': self.vm_path_edit.text().strip(),
            'bridge_host': self.vm_host_edit.text().strip(),
            'vm_start_cmd': self.vm_start_edit.text().strip(),
            'vm_stop_cmd': self.vm_stop_edit.text().strip(),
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

    def _require_vault(self):
        """模块加载失败时给出明确提示，避免点击按钮抛 AttributeError。"""
        if self._vc and self._vl and self._vp:
            return True
        detail = self._vault_error or '仅 Windows 绿色包支持'
        msg = f'独立空间模块不可用：{detail}'
        self.status_label.setText(msg)
        self.output.appendPlainText(msg)
        if not self._suppress_dialog:
            show_toast(self.window(), msg, title='独立空间不可用', tone='danger')
        return False

    def _run(self, fn, *args, **kwargs):
        if not self._require_vault() or self._busy:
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
        if not self._require_vault():
            return
        self._run(self._vl.doctor)

    def _install(self):
        if not self._require_vault():
            return
        self._apply_settings(installed=True)
        cfg = self._settings()
        self._run(self._vl.install, 'default',
                  disguise=self.disguise_box.currentText(),
                  bridge_disguise=self.bridge_disguise_box.currentText(),
                  shortcut=self.shortcut_check.isChecked(),
                  backend=cfg.get('backend', 'container'),
                  vm_provider=cfg.get('vm_provider', 'auto'),
                  vm_name=cfg.get('vm_name', ''),
                  vm_path=cfg.get('vm_path', ''),
                  vm_start_cmd=cfg.get('vm_start_cmd', ''),
                  vm_stop_cmd=cfg.get('vm_stop_cmd', ''),
                  bridge_host=cfg.get('bridge_host', ''))

    def _start(self):
        if not self._require_vault():
            return
        self._apply_settings(installed=False)
        self._run(self._vl.start, 'default',
                  bridge_disguise=self.bridge_disguise_box.currentText(),
                  force=True)

    def _stop(self):
        if not self._require_vault():
            return
        self._run(self._vl.stop, 'default', stop_bridge=True)

    def _uninstall(self):
        if not self._require_vault():
            return
        self._run(self._vl.uninstall, 'default', purge_data=False)
