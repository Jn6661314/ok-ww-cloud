"""配置备份 / 迁移 —— 一键导出、导入用户配置。

只搬用户数据（账号登录态、多账号配置、键位校准），不碰任何代码。
导出为 zip；导入时先把当前数据备份到 _userdata_backup_<时间戳>，再覆盖还原。

本文件提供两个入口：
- ``UserDataActions``：纯 QWidget（按钮 + 状态），可被设置页内嵌、可被搜索。
- ``UserDataTab``：包成独立 CustomTab（保留旧入口，兼容已有用户习惯）。

核心逻辑在 src/user_data_transfer.py。
"""
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ok import Icon, Logger
from ok.ui.qt.kit.buttons import Button
from ok.ui.qt.kit.dialogs import Dialog
from ok.ui.qt.kit.feedback import show_toast
from ok.ui.qt.widget.CustomTab import CustomTab

from src import user_data_transfer as udt

logger = Logger.get_logger(__name__)


def resolve_working_dir(tab_file: Path) -> Path:
    """从 ``<working>/src/gui/UserDataTab.py`` 反推 working 根目录。

    抽成纯函数便于测试：UI 的 ``_working_dir()`` 与回归测试共用同一份逻辑，
    避免再次出现"少上溯两级导致导出空包"的问题。
    """
    path = Path(tab_file).resolve()
    # path.parents[0]=src/gui, [1]=src, [2]=working
    if path.name == 'UserDataTab.py' and path.parent.name == 'gui' and path.parent.parent.name == 'src':
        return path.parents[2]
    # 兜底：按目录特征向上找含 configs/ 或 cache/ 的 working 根
    for parent in path.parents:
        if (parent / 'configs').is_dir() or (parent / 'cache').is_dir():
            return parent
    return path.parent


class UserDataActions(QWidget):
    """导出/导入按钮与状态（纯 QWidget，可嵌进设置页）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        row = QHBoxLayout()
        self.export_button = Button('导出配置', icon='download', variant='primary')
        self.import_button = Button('导入配置', icon='share')
        self.export_button.clicked.connect(self._export)
        self.import_button.clicked.connect(self._import)
        row.addWidget(self.export_button)
        row.addWidget(self.import_button)
        row.addStretch(1)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(row)
        layout.addWidget(self.status_label)
        self._refresh_status()

    def _tr(self, text):
        try:
            from ok import og
            if og.app:
                return og.app.tr(text)
        except Exception:
            pass
        return text

    def _working_dir(self) -> Path:
        """working 根目录（见 resolve_working_dir）。"""
        return resolve_working_dir(Path(__file__))

    def _refresh_status(self):
        working = self._working_dir()
        counts = []
        for rel in udt.COPY_DIRS:
            base = working / rel
            if base.is_dir():
                n = sum(1 for p in base.rglob('*') if p.is_file())
                counts.append(f'{rel}: {n} 个文件')
        self.status_label.setText(
            '当前可导出的数据：\n  ' + ('\n  '.join(counts) if counts else '（暂无用户数据）')
            + '\n\n导入会先备份当前数据，再覆盖式还原；完成后建议重启。')

    def _toast(self, message, title='提示', error=False):
        # ok-script 的 show_toast 用 tone 参数（danger/warning/success/neutral），
        # 不是 error；传 error 会抛 TypeError，连报错提示都弹不出来。
        show_toast(self.window(), message, title=title, tone='danger' if error else 'neutral')

    def _export(self):
        working = self._working_dir()
        default = str(udt.default_export_path(working))
        path, _ = QFileDialog.getSaveFileName(
            self.window(), self._tr('导出配置到'), default, self._tr('Zip 文件 (*.zip)'))
        if not path:
            return
        try:
            result = udt.export_config(working, Path(path))
            size_mb = result['bytes'] / 1048576
            skipped = result.get('skipped') or []
            msg = self._tr('已导出 {files} 个文件（{size:.1f} MB）到：\n{path}').format(
                files=result['files'], size=size_mb, path=path)
            if skipped:
                msg += '\n\n' + self._tr(
                    '{n} 个文件被浏览器占用，未导出：\n{sample}\n'
                    '这些是正在使用的浏览器缓存，不影响账号登录态与任务配置。').format(
                        n=len(skipped), sample='\n'.join(skipped[:3]))
            self._toast(msg, title=self._tr('导出成功'))
        except Exception as exc:
            logger.warning(f'user data export failed: {exc}')
            self._toast(str(exc), title=self._tr('导出失败'), error=True)
        self._refresh_status()

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(
            self.window(), self._tr('选择配置导出包'), '', self._tr('Zip 文件 (*.zip)'))
        if not path:
            return
        try:
            info = udt.inspect_archive(Path(path))
        except Exception as exc:
            self._toast(str(exc), title=self._tr('文件无效'), error=True)
            return
        dialog = Dialog(
            self.window(),
            self._tr('确认导入配置'),
            self._tr('将导入 {files} 个文件（约 {size:.1f} MB）。\n\n'
                     '当前配置会先自动备份，再被覆盖；备份失败的文件会保持原样。\n'
                     '导入完成后请重启 ok-ww。\n\n'
                     '确定继续吗？').format(
                files=info.get('files', 0), size=info.get('bytes', 0) / 1048576),
            ok_text=self._tr('确认导入'),
            cancel_text=self._tr('取消'),
        )
        if not dialog.exec():
            return
        dialog.deleteLater()

        # 登录态必须由用户独立确认，不能只看包内 manifest 标记。
        # 直接数实际成员，防止伪造标记混进登录态。
        login_count = udt.count_login_files(Path(path))
        include_login = False
        if login_count:
            login_dialog = Dialog(
                self.window(),
                self._tr('是否导入登录态'),
                self._tr('这个包里有 {n} 个浏览器登录态文件（Cookie / 账号 profile）。\n\n'
                         '导入登录态可恢复云鸣潮的登录状态，但这属于敏感数据。\n'
                         '确认要一起导入吗？').format(n=login_count),
                ok_text=self._tr('导入登录态'),
                cancel_text=self._tr('不导入，仅配置'),
            )
            include_login = bool(login_dialog.exec())
            login_dialog.deleteLater()

        try:
            result = udt.import_config(self._working_dir(), Path(path),
                                       include_login=include_login)
            skipped = result.get('skipped') or []
            msg = self._tr('已导入 {files} 个文件。\n当前数据备份在：\n{backup}').format(
                files=result['files'], backup=result['backup'])
            if result.get('login_files'):
                msg += '\n\n' + self._tr(
                    '登录态：{state}').format(
                        state=self._tr('已导入') if include_login else self._tr('已跳过（仅导入任务配置）'))
            if skipped:
                # 备份失败 → 原文件保持不变；写入失败 → 未覆盖。明确告知用户。
                msg += '\n\n' + self._tr(
                    '{n} 个文件未导入（备份失败或原文件被占用，已保持原样）：\n{sample}').format(
                        n=len(skipped), sample='\n'.join(skipped[:3]))
            msg += '\n\n' + self._tr('请重启 ok-ww。')
            self._toast(msg, title=self._tr('导入成功'))
        except Exception as exc:
            logger.warning(f'user data import failed: {exc}')
            self._toast(str(exc), title=self._tr('导入失败'), error=True)
        self._refresh_status()


class UserDataTab(CustomTab):
    """独立页签入口（兼容旧习惯）。设置页里另有内嵌入口，可被搜索。"""

    @property
    def name(self):
        return '配置备份 / 迁移'

    @property
    def icon(self):
        return Icon.APPLICATION

    def __init__(self):
        super().__init__()
        from PySide6.QtWidgets import QHBoxLayout as _H
        header = _H()
        title = QLabel('配置备份 / 迁移')
        title.setProperty('role', 'subtitle')
        header.addWidget(title)
        header.addStretch(1)
        self.addLayout(header)
        self.add_widget(QLabel(
            '把账号登录态、多账号配置和键位校准导出成一个 zip，换新版本包时再导入。\n'
            '不包含任何代码；不读取、不上传你的账号内容。'))
        self.actions = UserDataActions()
        self.add_widget(self.actions)

    # 兼容旧测试/调用：转发到 actions
    @property
    def export_button(self):
        return self.actions.export_button

    @property
    def import_button(self):
        return self.actions.import_button

    @property
    def status_label(self):
        return self.actions.status_label

    def _working_dir(self):
        return self.actions._working_dir()

    def _refresh_status(self):
        return self.actions._refresh_status()

    def _toast(self, *a, **kw):
        return self.actions._toast(*a, **kw)

    def _export(self):
        return self.actions._export()

    def _import(self):
        return self.actions._import()
