"""单电脑双机（实验性）桌面端设置与操作页。

把「启动独立被控端/屏幕桥 → 虚拟机填地址/令牌并测试 → 启动 Web 控制台 → 浏览器跑任务」
四步做成完整界面，并内嵌常见问题排查。被控端（宿主屏幕桥）是独立的
host_bridge/okww_host_bridge.py 子进程，不在 ok-ww 进程内运行，也不会随 ok-ww 退出而停止。
"""
from __future__ import annotations

import base64
import os
import subprocess
import threading
from pathlib import Path

from PySide6.QtCore import QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QSpinBox, QVBoxLayout, QWidget,
)

from ok import Icon, Logger
from ok.dualpc import dualpc_config as dpc
from ok.dualpc.bridge_runtime import BridgeRuntime
from ok.ui.qt.kit.buttons import Button
from ok.ui.qt.kit.cards import Card, SettingGroup, SettingRow
from ok.ui.qt.kit.feedback import Pill, show_toast
from ok.ui.qt.kit.labels import Label
from ok.ui.qt.kit.switch import Switch
from ok.ui.qt.widget.CustomTab import CustomTab

logger = Logger.get_logger(__name__)


def _make_edit(text='', placeholder='', width=280) -> QLineEdit:
    edit = QLineEdit()
    edit.setText(str(text or ''))
    if placeholder:
        edit.setPlaceholderText(placeholder)
    edit.setClearButtonEnabled(True)
    edit.setFixedWidth(width)
    return edit


def _make_spin(value, low, high, width=130, suffix='') -> QSpinBox:
    spin = QSpinBox()
    spin.setRange(int(low), int(high))
    spin.setValue(int(value))
    spin.setFixedWidth(width)
    if suffix:
        spin.setSuffix(suffix)
    return spin


class DualPcTab(CustomTab):
    probe_done = Signal(dict)

    def __init__(self):
        super().__init__()
        self._runtime = BridgeRuntime()
        self._probe_inflight = False
        self._last_web_url = ''
        self._preview_pixmap = None

        header = QHBoxLayout()
        header.setSpacing(10)
        header.addWidget(Label('单电脑双机', 'display', self))
        self.status_pill = Pill('未启用', 'neutral', self)
        header.addWidget(self.status_pill)
        header.addStretch(1)
        self.reload_button = Button('重新读取配置', 'refresh', size='small', parent=self)
        self.reload_button.clicked.connect(self.reload_from_disk)
        header.addWidget(self.reload_button)
        self.addLayout(header)

        intro = Label(
            '同一台电脑上开一台虚拟机：宿主机真正打开游戏并运行「独立被控端（屏幕桥）」，'
            '虚拟机里跑 ok-ww 的无界面 core + Web 控制台。被控端是独立进程，不在 ok-ww 进程里运行，'
            '关闭 ok-ww 也不会停止它。按下面 4 步配置即可，不需要手写 JSON。', 'secondary', self, word_wrap=True)
        self.add_widget(intro)

        self._build_status_section()
        self._build_host_section()
        self._build_vm_section()
        self._build_web_section()
        self._build_run_section()
        self._build_help_section()

        self.probe_done.connect(self._on_probe_done)
        self.reload_from_disk()
        self._refresh_bridge_view()

    @property
    def name(self):
        return '双机模式'

    @property
    def icon(self):
        return Icon.APPLICATION

    # ------------------------------------------------------------------ sections
    def _build_status_section(self):
        self.status_group = SettingGroup('当前状态', self)
        self.status_row = self.status_group.add_row(
            SettingRow('双机配置（configs/dualpc.json）', '', None))
        self.config_desc = self.status_row.description_label
        self.config_desc.setVisible(True)
        self.config_desc.setMaximumWidth(560)
        self.add_widget(self.status_group)

    def _build_host_section(self):
        self.host_group = SettingGroup('第 1 步 · 启动独立被控端（屏幕桥，开游戏的那台电脑）', self)

        self.bind_edit = _make_edit(dpc.DEFAULT_BRIDGE_BIND, '0.0.0.0', 180)
        self.host_group.add_row(SettingRow(
            '监听地址',
            '默认 0.0.0.0，允许虚拟机访问；只在本机测试可填 127.0.0.1。', self.bind_edit))

        self.bridge_port_spin = _make_spin(dpc.DEFAULT_BRIDGE_PORT, 1, 65535, 130)
        self.host_group.add_row(SettingRow(
            '被控端端口', '默认 8766；若被占用可换一个，虚拟机里填同样的端口。', self.bridge_port_spin))

        self.disguise_combo = QComboBox(self)
        for label, key in dpc.DISGUISE_LABELS:
            self.disguise_combo.addItem(label, key)
        self.disguise_combo.setFixedWidth(180)
        self.host_group.add_row(SettingRow(
            '被控端伪装',
            '把被控端的进程名、文件属性、图标、窗口、HTTP 指纹伪装成 UU远程 / Moonlight / ToDesk；'
            '仅改变外观，连接协议与令牌鉴权不变。',
            self.disguise_combo))

        self.bridge_token_edit = _make_edit('', '对外监听必填，可点「生成」', 210)
        self.gen_bridge_btn = Button('生成', 'refresh', size='small', parent=self)
        self.gen_bridge_btn.clicked.connect(lambda: self.bridge_token_edit.setText(dpc.generate_token()))
        token_ctl = QWidget(self)
        token_row = QHBoxLayout(token_ctl)
        token_row.setContentsMargins(0, 0, 0, 0)
        token_row.setSpacing(6)
        token_row.addWidget(self.bridge_token_edit)
        token_row.addWidget(self.gen_bridge_btn)
        token_row.addStretch(1)
        token_ctl.setFixedWidth(320)
        self.host_group.add_row(SettingRow(
            '访问令牌',
            '监听 0.0.0.0 或局域网地址时必填；留空只能监听 127.0.0.1。宿主和虚拟机必须填同一个令牌。',
            token_ctl))

        self.bridge_pill = Pill('未启动', 'neutral', self)
        self.bridge_row = self.host_group.add_row(SettingRow(
            '独立被控端状态', '', self.bridge_pill))
        self.bridge_state_desc = self.bridge_row.description_label
        self.bridge_state_desc.setVisible(True)
        self.bridge_state_desc.setMaximumWidth(560)
        self.add_widget(self.host_group)

        self.bridge_actions = QHBoxLayout()
        self.bridge_actions.setSpacing(8)
        self.bridge_start_btn = Button('启动被控端', 'play', 'primary', parent=self)
        self.bridge_stop_btn = Button('停止被控端', 'stop', 'secondary', parent=self)
        self.bridge_stop_btn.setEnabled(False)
        self.copy_bridge_cmd_btn = Button('复制独立启动命令', 'share', 'subtle', parent=self)
        self.copy_bridge_info_btn = Button('复制连接信息', 'share', 'subtle', parent=self)
        self.bridge_start_btn.clicked.connect(self.start_bridge)
        self.bridge_stop_btn.clicked.connect(self.stop_bridge)
        self.copy_bridge_cmd_btn.clicked.connect(self._copy_bridge_command)
        self.copy_bridge_info_btn.clicked.connect(self._copy_bridge_info)
        self.bridge_actions.addWidget(self.bridge_start_btn)
        self.bridge_actions.addWidget(self.bridge_stop_btn)
        self.bridge_actions.addWidget(self.copy_bridge_cmd_btn)
        self.bridge_actions.addWidget(self.copy_bridge_info_btn)
        self.bridge_actions.addStretch(1)
        self.addLayout(self.bridge_actions)

        self.bridge_detail = Label(
            '点「启动被控端」会以独立进程启动 host_bridge\\okww_host_bridge.py（不在 ok-ww 进程内），'
            '关闭 ok-ww 后仍会继续运行；需要停止时点「停止被控端」。'
            '运行任务时游戏窗口必须保持在宿主机最前台，且不要动宿主的键盘鼠标。',
            'secondary', self, word_wrap=True)
        self.add_widget(self.bridge_detail)

    def _build_vm_section(self):
        self.vm_group = SettingGroup('第 2 步 · 在虚拟机配置远程主屏（跑 ok-ww 的那台）', self)

        self.enabled_switch = Switch(False, self)
        self.vm_group.add_row(SettingRow(
            '启用双机远程主屏',
            '开启后本机不再启动游戏客户端，采集和键鼠都转发给宿主屏幕桥。', self.enabled_switch))

        self.url_edit = _make_edit('', 'http://192.168.61.1:8766', 320)
        self.vm_group.add_row(SettingRow(
            '宿主桥地址',
            '宿主机上「复制连接信息」里的地址；VMware NAT 下通常是 VMnet8 的宿主 IPv4。',
            self.url_edit))

        self.token_edit = _make_edit('', '与宿主机屏幕桥的令牌一致', 320)
        self.vm_group.add_row(SettingRow(
            '访问令牌', '粘贴宿主机屏幕桥的访问令牌；无令牌时留空。', self.token_edit))

        self.monitor_spin = _make_spin(0, 0, 16, 130)
        self.vm_group.add_row(SettingRow(
            '显示器编号', '0 = 宿主主屏；多显示器时可填 1、2… 选对应屏幕。', self.monitor_spin))

        self.timeout_spin = _make_spin(5, 1, 30, 130, ' 秒')
        self.vm_group.add_row(SettingRow(
            '请求超时', '宿主响应慢或网络抖动时可以提高，默认 5 秒。', self.timeout_spin))

        self.quality_spin = _make_spin(85, 30, 95, 130)
        self.vm_group.add_row(SettingRow(
            '截图质量', '远程主屏 JPEG 质量，默认 85；降低可省带宽。', self.quality_spin))
        self.add_widget(self.vm_group)

        self.vm_actions = QHBoxLayout()
        self.vm_actions.setSpacing(8)
        self.probe_btn = Button('测试连接并预览', 'search', 'secondary', parent=self)
        self.save_btn = Button('保存配置', 'check', 'primary', parent=self)
        self.probe_btn.clicked.connect(self.test_connection)
        self.save_btn.clicked.connect(self._save_clicked)
        self.vm_actions.addWidget(self.probe_btn)
        self.vm_actions.addWidget(self.save_btn)
        self.vm_actions.addStretch(1)
        self.addLayout(self.vm_actions)

        self.probe_label = Label('尚未测试连接。', 'secondary', self, word_wrap=True)
        self.add_widget(self.probe_label)

        self.preview_card = Card(look='inset')
        preview_layout = QVBoxLayout(self.preview_card)
        preview_layout.setContentsMargins(10, 10, 10, 10)
        self.preview_label = QLabel('测试连接后在这里显示宿主主屏预览')
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setMinimumHeight(180)
        self.preview_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        preview_layout.addWidget(self.preview_label)
        self.preview_card.setVisible(False)
        self.add_widget(self.preview_card)

    def _build_web_section(self):
        self.web_group = SettingGroup('第 3 步 · 在虚拟机启动 Web 控制台', self)

        self.web_port_spin = _make_spin(dpc.DEFAULT_WEB_PORT, 1, 65535, 130)
        self.web_group.add_row(SettingRow(
            'Web 控制台端口', '默认 8800；被占用时可换一个端口。', self.web_port_spin))

        self.web_token_edit = _make_edit('', '可选；建议生成一个令牌', 210)
        gen_web = Button('生成', 'refresh', size='small', parent=self)
        gen_web.clicked.connect(lambda: self.web_token_edit.setText(dpc.generate_token()))
        web_token_ctl = QWidget(self)
        web_token_row = QHBoxLayout(web_token_ctl)
        web_token_row.setContentsMargins(0, 0, 0, 0)
        web_token_row.setSpacing(6)
        web_token_row.addWidget(self.web_token_edit)
        web_token_row.addWidget(gen_web)
        web_token_row.addStretch(1)
        web_token_ctl.setFixedWidth(320)
        self.web_group.add_row(SettingRow(
            'Web 访问令牌', '浏览器打开控制台时用 ?token=… 或 X-Web-Token；留空则无需登录。',
            web_token_ctl))

        self.web_group.add_row(SettingRow(
            '启动说明',
            '点下方按钮会保存配置、在 working 目录生成「启动-双机Web控制台.cmd」并打开独立命令行窗口；'
            '之后也可以直接双击这个 cmd 启动。'))
        self.add_widget(self.web_group)

        self.web_actions = QHBoxLayout()
        self.web_actions.setSpacing(8)
        self.launch_web_btn = Button('保存并启动 Web 控制台', 'play', 'primary', parent=self)
        self.open_web_btn = Button('打开控制台', 'globe', 'secondary', parent=self)
        self.open_web_btn.setEnabled(False)
        self.launch_web_btn.clicked.connect(self.launch_web_console)
        self.open_web_btn.clicked.connect(self.open_web_console)
        self.web_actions.addWidget(self.launch_web_btn)
        self.web_actions.addWidget(self.open_web_btn)
        self.web_actions.addStretch(1)
        self.addLayout(self.web_actions)

        self.web_detail = Label(
            'Web 控制台启动后，在虚拟机的浏览器打开 http://127.0.0.1:8800/ （带令牌时自动拼 ?token=）。',
            'secondary', self, word_wrap=True)
        self.add_widget(self.web_detail)

    def _build_run_section(self):
        group = SettingGroup('第 4 步 · 在浏览器里运行任务', self)
        steps = [
            ('1. 打开控制台',
             '点上方「打开控制台」，或在虚拟机浏览器输入页面提示的地址；首次启动可能需要等 10~20 秒。'),
            ('2. 选择任务并开始',
             '在任务列表里点选任务，点击「开始任务」。第一次建议先跑一个简单任务，确认画面实时刷新、键鼠能操作。'),
            ('3. 运行期间',
             '宿主上的游戏窗口必须保持最前台，不要锁屏、休眠或切到别的窗口；运行期间不要动宿主机键鼠。'),
            ('4. 暂停 / 停止',
             '控制台「暂停」暂停/继续任务循环；「停止」立即结束当前任务。'),
        ]
        for title, desc in steps:
            group.add_row(SettingRow(title, desc))
        self.add_widget(group)

    def _build_help_section(self):
        group = SettingGroup('常见问题排查', self)
        items = [
            ('版本要求',
             '请使用 v1.10.39 及以上版本；被控端已拆成独立进程，不再在 ok-ww 进程内运行，也不随 ok-ww 退出。'),
            ('关闭 ok-ww 后屏幕桥会停吗',
             '不会。被控端是独立进程；需在双机页签点「停止被控端」，或使用 host_bridge 目录里的停止脚本/'
             'okww_host_bridge.py --stop。'),
            ('被控端是否还在 ok-ww 进程里',
             '不是。点「启动被控端」启动的是 host_bridge\\okww_host_bridge.py 独立子进程，界面会显示单独 PID；'
             '也可以把 host_bridge 目录单独拷到被控机运行「启动-宿主屏幕桥.cmd」。'),
            ('被控端伪装有什么用',
             '选择 UU远程 / Moonlight / ToDesk 后，被控端会生成对应名称与版本属性的 exe 副本，'
             '并伪装窗口、托盘、HTTP Server 头与错误响应格式；令牌鉴权和截图/键鼠协议不变，'
             '虚拟机里的连接信息也不用改。可在被控机单独运行 host_bridge\\disguise_launcher.py --profile todesk。'),
            ('测试连接返回 403 / 令牌不匹配',
             '确认宿主机「访问令牌」和虚拟机「访问令牌」完全一致（不要多带空格）；监听对外地址时令牌必填，'
             '设置令牌后连 /health 也会校验。'),
            ('连接超时 / 无法连接',
             '确认宿主桥监听了 0.0.0.0、Windows 防火墙放行了 8766 端口、虚拟机网络为 NAT 或桥接；'
             'VMware NAT 下宿主地址通常是 VMnet8 网卡的 IPv4，可在宿主机 ipconfig 查看。'),
            ('有画面但点击没反应',
             '宿主游戏窗口必须在前台；若游戏以管理员权限运行，屏幕桥也要用管理员权限启动。'
             'SendInput 无法操作更高权限（UIPI）的窗口。'),
            ('画面黑屏 / 锁屏',
             '屏幕桥抓的是宿主整块主屏；宿主不要锁屏、睡眠或关闭显示器，游戏窗口不要最小化。'),
            ('修改配置后没生效',
             'dualpc.json 只在启动时读取：点「保存配置」后需要重启 ok-ww / Web 控制台。'),
            ('画面尺寸或坐标不对',
             '用「显示器编号」选对屏幕（0=主屏，1/2=扩展屏）；多显示器或高 DPI 缩放时优先让游戏窗口位于所选屏幕。'),
        ]
        for title, desc in items:
            group.add_row(SettingRow(title, desc))
        self.add_widget(group)
        self.add_widget(Label('单电脑双机为实验性功能；虚拟机端如遇到部署问题，请附日志反馈。',
                              'caption', self, word_wrap=True))

    # ------------------------------------------------------------------ config I/O
    def _form_settings(self) -> dict:
        return {
            'enabled': bool(self.enabled_switch.isChecked()),
            'url': self.url_edit.text(),
            'token': self.token_edit.text(),
            'monitor': self.monitor_spin.value(),
            'timeout': self.timeout_spin.value(),
            'jpeg_quality': self.quality_spin.value(),
            'web_port': self.web_port_spin.value(),
            'web_token': self.web_token_edit.text(),
            'disguise': self.disguise_combo.currentData() or dpc.DEFAULT_DISGUISE,
        }

    def reload_from_disk(self):
        settings = dpc.load_settings()
        self.enabled_switch.setChecked(bool(settings['enabled']))
        self.url_edit.setText(settings['url'])
        self.token_edit.setText(settings['token'])
        self.monitor_spin.setValue(int(settings['monitor']))
        self.timeout_spin.setValue(int(round(float(settings['timeout']))))
        self.quality_spin.setValue(int(settings['jpeg_quality']))
        self.web_port_spin.setValue(int(settings['web_port']))
        self.web_token_edit.setText(settings['web_token'])
        idx = self.disguise_combo.findData(dpc.normalize_disguise(settings.get('disguise')))
        self.disguise_combo.setCurrentIndex(max(0, idx))
        self._refresh_config_status(settings)
        self._refresh_web_url(settings)

    def _refresh_config_status(self, settings=None):
        settings = settings or dpc.load_settings()
        path = dpc.config_path()
        env_override = bool(os.environ.get('OKWW_REMOTE_DESKTOP'))
        if env_override:
            self.status_pill.setText('环境变量强开')
            self.status_pill.set_tone('warning')
            self.config_desc.setText(
                f'检测到环境变量 OKWW_REMOTE_DESKTOP={os.environ.get("OKWW_REMOTE_DESKTOP")}，'
                f'它会覆盖配置文件。配置文件：{path.resolve()}')
            return
        if settings['enabled'] and settings['url']:
            self.status_pill.setText('已启用')
            self.status_pill.set_tone('success')
            self.config_desc.setText(
                f'已启用远程主屏 → {settings["url"]}  ｜  配置文件：{path.resolve()}')
        else:
            self.status_pill.setText('未启用')
            self.status_pill.set_tone('neutral')
            self.config_desc.setText(f'未启用双机模式；配置文件：{path.resolve()}')

    def _refresh_web_url(self, settings=None):
        settings = settings or dpc.load_settings()
        port = int(self.web_port_spin.value())
        token = self.web_token_edit.text().strip()
        urls = dpc.web_console_urls(port, token, '0.0.0.0')
        self._last_web_url = urls[0]
        self.open_web_btn.setEnabled(True)
        self.web_detail.setText(
            'Web 控制台地址（虚拟机本机）：' + urls[0] + '\n'
            + ('局域网访问：' + urls[1] if len(urls) > 1 else '')
            + '\n启动后首次加载需等待 10~20 秒；修改配置后需重启 Web 控制台生效。')

    def _save_settings(self):
        try:
            settings, path = dpc.save_settings(self._form_settings())
        except Exception as e:  # noqa: BLE001
            self._toast(f'保存失败：{e}', '配置无效', danger=True)
            return None
        self.enabled_switch.setChecked(bool(settings['enabled']))
        self.url_edit.setText(settings['url'])
        self.token_edit.setText(settings['token'])
        self.timeout_spin.setValue(int(round(float(settings['timeout']))))
        self.quality_spin.setValue(int(settings['jpeg_quality']))
        self.web_port_spin.setValue(int(settings['web_port']))
        self.web_token_edit.setText(settings['web_token'])
        idx = self.disguise_combo.findData(dpc.normalize_disguise(settings.get('disguise')))
        self.disguise_combo.setCurrentIndex(max(0, idx))
        self._refresh_config_status(settings)
        self._refresh_web_url(settings)
        return path

    def _save_clicked(self):
        path = self._save_settings()
        if path:
            self._toast(f'已保存到 {path}。重启 ok-ww / Web 控制台后生效。', '配置已保存')
            self.probe_label.setText('配置已保存。修改只在下次启动 ok-ww / Web 控制台后生效。')

    def _toast(self, message, title='提示', danger=False):
        try:
            show_toast(self.window(), message, title=title, tone='danger' if danger else 'neutral')
        except Exception:
            logger.info(f'{title}: {message}')

    # ------------------------------------------------------------------ host bridge
    def _bridge_command_line(self):
        bind = self.bind_edit.text().strip() or dpc.DEFAULT_BRIDGE_BIND
        port = int(self.bridge_port_spin.value())
        token = self.bridge_token_edit.text().strip()
        disguise = dpc.normalize_disguise(self.disguise_combo.currentData())
        if disguise == 'none':
            cmd = f'python host_bridge\\okww_host_bridge.py --bind {bind} --port {port}'
        else:
            cmd = (f'python host_bridge\\disguise_launcher.py --profile {disguise}'
                   f' --bind {bind} --port {port}')
        if token:
            cmd = f'set "OKWW_BRIDGE_TOKEN={token}" && ' + cmd
        return cmd

    def _copy_bridge_command(self):
        QApplication.clipboard().setText(self._bridge_command_line())
        self._toast('已复制独立被控端启动命令（在宿主机 working 目录 cmd 里运行，不需要启动 ok-ww）。', '已复制')

    def _copy_bridge_info(self):
        status = self._runtime.status()
        urls = status.get('urls') or dpc.bridge_urls(
            self.bind_edit.text().strip() or dpc.DEFAULT_BRIDGE_BIND,
            int(self.bridge_port_spin.value()))
        token = (status.get('token') if status.get('running') else '') or self.bridge_token_edit.text().strip()
        lines = ['宿主桥地址: ' + (urls[0] if urls else ''),
                 '访问令牌: ' + (token or '（未设置）')]
        QApplication.clipboard().setText('\n'.join(lines))
        self._toast('已复制宿主桥地址和令牌，粘贴到虚拟机「双机模式」页即可。', '已复制连接信息')

    def start_bridge(self):
        try:
            bind = self.bind_edit.text().strip() or dpc.DEFAULT_BRIDGE_BIND
            port = int(self.bridge_port_spin.value())
            token = self.bridge_token_edit.text().strip()
            if bind not in ('127.0.0.1', 'localhost', '::1', '[::1]') and not token:
                token = dpc.generate_token()
                self.bridge_token_edit.setText(token)
                self._toast('监听对外地址必须设置访问令牌，已自动生成，请把它填到虚拟机。', '已生成访问令牌')
            disguise = dpc.normalize_disguise(self.disguise_combo.currentData())
            status = self._runtime.start(bind, port, token, disguise=disguise)
            self._refresh_bridge_view()
            label = dict(dpc.DISGUISE_LABELS).get(disguise, '不伪装')
            self._toast(
                f'独立被控端已启动（PID {status.get("pid")}，伪装：{label}），'
                '关闭 ok-ww 不会停止它。运行任务时请让游戏窗口保持在宿主机最前台。', '被控端已启动')
        except Exception as e:  # noqa: BLE001
            self._refresh_bridge_view()
            self._toast(f'启动独立被控端失败：{e}', '启动失败', danger=True)

    def stop_bridge(self):
        try:
            stopped = self._runtime.stop()
        except Exception as e:  # noqa: BLE001
            self._refresh_bridge_view()
            self._toast(f'停止独立被控端失败：{e}', '停止失败', danger=True)
            return
        self._refresh_bridge_view()
        self._toast('独立被控端已停止。' if stopped else '独立被控端本来就没有运行。', '已停止')

    def _refresh_bridge_view(self):
        status = self._runtime.status()
        if status.get('running'):
            healthy = status.get('healthy', True)
            self.bridge_pill.setText('运行中' if healthy else '异常')
            self.bridge_pill.set_tone('success' if healthy else 'warning')
            urls = status.get('urls') or []
            pid = status.get('pid', '-')
            self.bind_edit.setText(str(status.get('bind') or ''))
            self.bridge_port_spin.setValue(int(status.get('port') or dpc.DEFAULT_BRIDGE_PORT))
            self.bridge_token_edit.setText(str(status.get('token') or ''))
            disguise_label = dict(dpc.DISGUISE_LABELS).get(
                dpc.normalize_disguise(status.get('disguise')), '不伪装')
            self.bridge_state_desc.setText(
                f'独立进程 PID {pid}  ｜  监听 {status["bind"]}:{status["port"]}'
                + (f'  ｜  虚拟机可访问：{urls[0]}' if urls else '')
                + f'  ｜  伪装：{disguise_label}  ｜  不随 ok-ww 退出')
            if healthy:
                self.bridge_detail.setText(
                    '可用地址：' + '  /  '.join(urls)
                    + '\n把第一个局域网地址和访问令牌填到虚拟机的第 2 步；被控端运行在独立进程中，'
                      '现在关闭 ok-ww 或本窗口都不会停止它，需要停止请点「停止被控端」。\n'
                      '运行任务期间请保持游戏窗口在宿主机最前台，并保持被控端进程存活。'
                      f'\n日志：{status.get("log_path") or self._runtime.log_path()}')
            else:
                self.bridge_detail.setText(
                    f'独立被控端进程（PID {pid}）仍在，但健康检查失败：{status.get("error") or "未知错误"}\n'
                    f'可以点「停止被控端」后重新启动；日志：{status.get("log_path") or self._runtime.log_path()}')
            self.bridge_start_btn.setEnabled(False)
            self.bridge_stop_btn.setEnabled(True)
        else:
            self.bridge_pill.setText('未启动')
            self.bridge_pill.set_tone('neutral')
            self.bridge_state_desc.setText('独立被控端未运行（不在 ok-ww 进程内）')
            self.bridge_detail.setText(
                '点「启动被控端」会以独立进程启动 host_bridge\\okww_host_bridge.py，'
                '界面会显示单独的 PID；关闭 ok-ww 后它仍会继续运行，需要停止时点「停止被控端」。'
                '\n也可以把 host_bridge 目录单独拷到被控机，双击「启动-宿主屏幕桥.cmd」完全脱离 ok-ww 运行。'
                '\n启动后把生成的地址和令牌填到虚拟机；运行任务时游戏窗口必须保持在宿主机最前台，'
                '且不要动宿主的键盘鼠标。')
            self.bridge_start_btn.setEnabled(True)
            self.bridge_stop_btn.setEnabled(False)

    # ------------------------------------------------------------------ probe
    def test_connection(self):
        if self._probe_inflight:
            return
        try:
            url = dpc.validate_url(self.url_edit.text())
        except ValueError as e:
            self.probe_label.setText(str(e))
            return
        token = self.token_edit.text().strip()
        timeout = float(self.timeout_spin.value())
        monitor = int(self.monitor_spin.value())
        quality = min(int(self.quality_spin.value()), 75)
        self._probe_inflight = True
        self.probe_btn.setEnabled(False)
        self.probe_label.setText(f'正在连接 {url} …')
        self.preview_card.setVisible(False)

        def worker():
            result = dpc.probe_bridge(url, token=token, timeout=timeout,
                                      include_preview=True, monitor=monitor,
                                      jpeg_quality=quality)
            try:
                self.probe_done.emit(result)
            except RuntimeError:
                pass

        threading.Thread(target=worker, name='dualpc-probe', daemon=True).start()

    def _on_probe_done(self, result: dict):
        self._probe_inflight = False
        self.probe_btn.setEnabled(True)
        if not result.get('ok'):
            self.probe_label.setText('连接失败：' + str(result.get('error') or '未知错误'))
            self.preview_card.setVisible(False)
            return
        text = result.get('summary') or '连接成功'
        if result.get('preview_error'):
            text += '\n' + result['preview_error']
        self.probe_label.setText(text)
        preview = result.get('preview')
        if preview and preview.startswith('data:image/'):
            try:
                raw = base64.b64decode(preview.split(',', 1)[1])
                pix = QPixmap()
                pix.loadFromData(raw, 'JPG')
                if not pix.isNull():
                    self._preview_pixmap = pix
                    scaled = pix.scaledToWidth(640, Qt.TransformationMode.SmoothTransformation)
                    self.preview_label.setPixmap(scaled)
                    self.preview_label.setText('')
                    self.preview_card.setVisible(True)
                    return
            except Exception as e:  # noqa: BLE001
                logger.warning(f'双机预览图解码失败: {e}')
        self.preview_card.setVisible(False)

    # ------------------------------------------------------------------ web console
    def launch_web_console(self):
        if self._save_settings() is None:
            return
        path = dpc.write_web_launcher(
            working_dir=dpc.app_root(),
            port=int(self.web_port_spin.value()),
            host=dpc.DEFAULT_WEB_HOST,
        )
        settings = dpc.load_settings()
        urls = dpc.web_console_urls(settings['web_port'], settings['web_token'], dpc.DEFAULT_WEB_HOST)
        self._last_web_url = urls[0]
        self.open_web_btn.setEnabled(True)
        try:
            if os.name == 'nt':
                os.startfile(path['bat_path'])  # noqa: S606 - open generated launcher in a new console
            else:
                subprocess.Popen(['sh', path['bat_path']], cwd=path['working_dir'])
        except Exception as e:  # noqa: BLE001
            self._toast(
                f'启动脚本已生成：{path["bat_path"]}\n自动打开失败：{e}\n请手动双击该脚本。',
                '无法自动启动', danger=True)
            return
        self.web_detail.setText(
            '已在新命令行窗口启动 Web 控制台。\n'
            + '虚拟机本机地址：' + urls[0] + '\n'
            + ('宿主机浏览器访问：' + urls[1] + '\n' if len(urls) > 1 else '')
            + '提示：等 10~20 秒加载完成；在控制台里选择任务并开始。')
        self._toast(f'已启动 Web 控制台：{urls[0]}', '已启动')

    def open_web_console(self):
        url = self._last_web_url
        if not url:
            settings = dpc.load_settings()
            url = dpc.web_console_urls(int(self.web_port_spin.value()),
                                       self.web_token_edit.text().strip())[0]
        QDesktopServices.openUrl(QUrl(url))