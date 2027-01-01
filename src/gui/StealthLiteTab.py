"""设置界面里的「减特征设置」开关页。

只负责把勾选框写到 %APPDATA%/ok-ww-custom/stealth_lite.json；真正的安装仍在
Globals 启动早期（设备模式确定后、Analytics 实例创建前）由 stealth_lite.install
完成，所以**改完需手动退出并重新启动 ok-ww**（本页不提供整软件自动重启）。
不在 UI 进程里现场安装 hook，避免半装状态。

四层默认值全关；本页不承诺防封，游戏逻辑/角色代码/识别模型一行未改。
"""
import os

from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel

from ok import Icon, Logger
from ok.ui.qt.kit.buttons import Button
from ok.ui.qt.kit.dialogs import Dialog
from ok.ui.qt.kit.feedback import show_toast
from ok.ui.qt.widget.CustomTab import CustomTab

from src import stealth_lite

logger = Logger.get_logger(__name__)


def _stealthfw_state():
    """移植进来的 stealthfw(OKWW-GB 防封层) 的当前状态。

    返回 (installed: bool, detail: str)。没部署 stealthfw 时 installed=False。
    """
    try:
        import stealthfw
    except ImportError:
        return False, '未部署 stealthfw（用原版 ok-ww.exe 启动）'
    try:
        if not stealthfw.installed():
            state = stealthfw.state()
            if not getattr(state, 'installed', False):
                return False, '本次不是通过防封版入口启动（请用「启动-防封版.cmd」；或旧窗口未退出）'
            reason = ''
            for name, _ok, detail in reversed(getattr(state, 'results', []) or []):
                if name in ('host-gate', 'disabled', 'disabled-at-runtime') and detail:
                    reason = str(detail)
                    break
            if reason == 'host switch disabled by user':
                return False, '总开关已关闭（减特征设置里 enable=false）'
            if reason == 'not local pc exe (cloud/mirror/stream)':
                return False, '当前不是本地 PC 客户端（云游戏/手机投屏/远程串流按设置已跳过）'
            if reason:
                return False, f'本次启动未启用 stealthfw（{reason}）'
            return False, '本次启动未启用 stealthfw'
        failures = stealthfw.state().failures()
        if failures:
            return True, '已启用，但有层失败：' + '; '.join(
                f'{name}({detail})' for name, _, detail in failures)
        return True, '已启用（影子运行时 + 拟人化 P1~P4）'
    except Exception as exc:
        return False, f'stealthfw 状态未知: {exc}'


# (配置键, 勾选框标题, 说明) —— 顺序即界面顺序。
SWITCHES = [
    ('enable', '总开关：启用防封层（默认开启）',
     '默认开启基础防封。用「启动-防封版.cmd」启动即生效；关掉则 stealthfw 整体不装。'),
    ('only_pc_exe', '仅在本机 PC 游戏客户端生效（默认开启）',
     '云游戏、手机投屏、远程串流一律跳过（建议保持开启）。stealthfw 也遵守这条。'),
    ('process_hook', '进程内 hook（实验）',
     '输入 syscall 直发、1~16ms 抖动、BlockInput 置空、低权限进程探测、采集节拍抖动。'),
    ('artifacts', '痕迹清理',
     '日志内容脱敏、关闭遥测/GA4、关闭自动更新检查与自动快捷方式。'),
    ('shadow_runtime', '影子运行时（高侵入，谨慎）',
     'PEB 命令行/环境块清洗、模块摘链、线程名中性化；只含进程内可回滚部分，需手动重启。'),
    ('scrub_shell_history', '清理 Recent/UserAssist（高危，默认关）',
     '删除指向本安装的快捷方式与注册表项；会动用户目录，单独显式开启才生效。'),
]


class StealthLiteTab(CustomTab):
    def __init__(self):
        super().__init__()
        self.checkboxes = {}
        # 无头环境(QT_QPA_PLATFORM=offscreen, 单元测试)下不弹模态对话框:
        # 模态框会阻塞事件循环, 测试会挂死。真机环境正常弹。
        self._suppress_apply_dialog = (
            os.environ.get('QT_QPA_PLATFORM', '').lower() == 'offscreen'
        )

        header = QHBoxLayout()
        title = QLabel('减特征设置（实验性）')
        title.setProperty('role', 'subtitle')
        header.addWidget(title)
        header.addStretch(1)
        self.reload_button = Button('重新加载', icon='refresh')
        self.save_button = Button('保存设置', icon='check', variant='primary')
        header.addWidget(self.reload_button)
        header.addWidget(self.save_button)
        self.addLayout(header)

        self.add_widget(QLabel(
            '四层开关全部默认关闭。这里只写配置，进程级改动需手动退出并重启 ok-ww 后生效；'
            '只降低本地扫描命中的概率，不承诺防封。'))
        for key, label, hint in SWITCHES:
            box = QCheckBox(label)
            box.setToolTip(hint)
            self.checkboxes[key] = box
            row = QHBoxLayout()
            row.addWidget(box)
            row.addStretch(1)
            self.addLayout(row)
            hint_label = QLabel('    ' + hint)
            hint_label.setWordWrap(True)
            self.add_widget(hint_label)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        self.add_widget(self.status_label)

        self.save_button.clicked.connect(self._save_and_ask)
        self.reload_button.clicked.connect(self._reload)
        self._reload()

    @property
    def name(self):
        return '减特征设置'

    @property
    def icon(self):
        return Icon.APPLICATION

    # ---------- 配置读写 ----------
    def _reload(self):
        cfg = stealth_lite.load_config()
        for key, box in self.checkboxes.items():
            box.setChecked(bool(cfg.get(key, False)))
        self._refresh_status()

    def _save(self):
        """只写配置文件，不弹模态框（纯逻辑，便于测试与复用）。"""
        cfg = {key: box.isChecked() for key, box in self.checkboxes.items()}
        try:
            path = stealth_lite.save_config(cfg)
        except Exception as exc:
            logger.warning(f'stealth lite save failed: {exc}')
            show_toast(self.window(), f'保存失败：{exc}', title='错误', error=True)
            return None
        self._refresh_status()
        return path

    def _save_and_ask(self):
        """「保存设置」按钮: 写盘后问用户怎么生效。"""
        path = self._save()
        if path:
            self._ask_apply(path)

    def _ask_apply(self, path: str):
        """保存后问用户怎么生效：热切换 / 稍后手动（不自动重启整个软件）。

        - 热切换: 只重装进程内可逆的层(process_hook / artifacts), 不用重启;
        - 影子运行时、PEB 身份层、总开关这类进程级改动，需要用户手动退出并重启 ok-ww。

        没有真实父窗口时(单元测试/无头环境)不弹模态框, 直接提示手动重启。
        """
        parent = self.window()
        saved_tip = self.tr('已保存，请手动退出并重新启动 ok-ww 后全部生效')
        if self._suppress_apply_dialog:
            show_toast(parent, saved_tip, title='已保存')
            return
        if parent is None or not hasattr(parent, 'isVisible'):
            show_toast(parent, saved_tip, title='已保存')
            return
        try:
            dialog = Dialog(
                parent,
                self.tr('设置已保存'),
                self.tr('配置已写入：%s\n\n'
                        '「进程内 hook」和「痕迹清理」可以立即热切换；'
                        '「影子运行时」与总开关属于进程级改动，请手动退出并重新启动 ok-ww 后生效。'
                        '本页面不会自动重启 ok-ww。'
                        % path),
                ok_text=self.tr('立即热切换'),
                cancel_text=self.tr('稍后手动'),
            )
            accepted = dialog.exec()
            dialog.deleteLater()
        except Exception as exc:
            logger.warning(f'stealth lite apply dialog failed: {exc}')
            accepted = False

        if accepted:
            self._hot_switch()
            return
        show_toast(self.window(), saved_tip, title='已保存')

    def _hot_switch(self):
        """热切换进程内可逆的层，不重启。"""
        try:
            result = stealth_lite.apply_now()
            if result.get('stealthfw'):
                show_toast(self.window(),
                           self.tr('stealthfw 已接管运行时对象，减特征层本次未改动'),
                           title='已跳过')
                return
            applied = ', '.join(result.get('applied') or []) or '无'
            deferred = ', '.join(result.get('deferred') or [])
            text = self.tr('已立即生效：%s' % applied)
            if deferred:
                text += self.tr('；%s 需手动重启才生效' % deferred)
            show_toast(self.window(), text, title='已生效')
        except Exception as exc:
            logger.warning(f'stealth lite hot switch failed: {exc}')
            show_toast(self.window(), self.tr('热切换失败：%s' % exc), title='错误', error=True)
        self._refresh_status()

    def _refresh_status(self):
        state = stealth_lite.status()
        layers = ', '.join(sorted(state.get('layers') or {})) or '无'
        fw_installed, fw_detail = _stealthfw_state()
        lines = [
            f'配置文件：{stealth_lite.config_path()}',
            f'stealthfw 防封层：{fw_detail}',
            f'当前进程：{"已启用" if state.get("enabled") else "未启用（或需手动重启）"}',
            f'当前已应用层：{layers}',
            f'底层能力：{state.get("capabilities")}',
        ]
        if fw_installed:
            lines.append('说明：stealthfw 接管运行时对象时，本页的分层开关会整体让位'
                         '（避免两套互相覆盖）；stealthfw 由「启动-防封版.cmd」启动，'
                         '并遵守本页的总开关与「仅本机 PC」两条限制。')
        lines.append('提示：影子运行时与清理 Recent/UserAssist 有侵入性，按需开启；'
                     '修改保存后不会自动重启，进程级改动手动重启 ok-ww 生效。')
        self.status_label.setText('\n'.join(lines))
