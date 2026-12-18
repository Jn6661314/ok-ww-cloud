"""设置页里的「配置备份 / 迁移」——一键导出、导入用户配置。

只搬用户数据（账号登录态、多账号配置、键位校准），不碰任何代码。
导出为桌面上的 zip；导入时先把当前数据备份到 _userdata_backup_<时间戳>，
再覆盖式还原，完成后提示重启。核心逻辑在 src/user_data_transfer.py。
"""
from pathlib import Path

from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel

from ok import Icon
from ok.ui.qt.kit.buttons import Button
from ok.ui.qt.kit.dialogs import Dialog
from ok.ui.qt.kit.feedback import show_toast
from ok.ui.qt.widget.CustomTab import CustomTab

from src import user_data_transfer as udt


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


class UserDataTab(CustomTab):
    """配置备份 / 迁移页。"""

    @property
    def name(self):
        return '配置备份 / 迁移'

    @property
    def icon(self):
        return Icon.APPLICATION

    def __init__(self):
        super().__init__()
        header = QHBoxLayout()
        title = QLabel('配置备份 / 迁移')
        title.setProperty('role', 'subtitle')
        header.addWidget(title)
        header.addStretch(1)
        self.addLayout(header)

        self.add_widget(QLabel(
            '把账号登录态、多账号配置和键位校准导出成一个 zip，换新版本包时再导入。\n'
            '不包含任何代码；不读取、不上传你的账号内容。'))
        self.add_widget(QLabel(
            '包含：configs/（多账号与任务配置）、cache/playwright/（浏览器登录态）、'
            'cloud_profiles/。\n不含：源码、日志、截图、Playwright 运行时缓存。'))

        row = QHBoxLayout()
        self.export_button = Button('导出配置', icon='download', variant='primary')
        self.import_button = Button('导入配置', icon='share')
        self.export_button.clicked.connect(self._export)
        self.import_button.clicked.connect(self._import)
        row.addWidget(self.export_button)
        row.addWidget(self.import_button)
        row.addStretch(1)
        self.addLayout(row)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        self.add_widget(self.status_label)
        self._refresh_status()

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
        show_toast(self.window(), message, title=title, error=error)

    def _export(self):
        working = self._working_dir()
        default = str(udt.default_export_path(working))
        path, _ = QFileDialog.getSaveFileName(
            self.window(), self.tr('导出配置到'), default, self.tr('Zip 文件 (*.zip)'))
        if not path:
            return
        try:
            result = udt.export_config(working, Path(path))
            size_mb = result['bytes'] / 1048576
            self._toast(
                self.tr('已导出 {files} 个文件（{size:.1f} MB）到：\n{path}').format(
                    files=result['files'], size=size_mb, path=path),
                title=self.tr('导出成功'))
        except Exception as exc:
            self.logger.warning(f'user data export failed: {exc}')
            self._toast(str(exc), title=self.tr('导出失败'), error=True)
        self._refresh_status()

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(
            self.window(), self.tr('选择配置导出包'), '', self.tr('Zip 文件 (*.zip)'))
        if not path:
            return
        try:
            info = udt.inspect_archive(Path(path))
        except Exception as exc:
            self._toast(str(exc), title=self.tr('文件无效'), error=True)
            return
        dialog = Dialog(
            self.window(),
            self.tr('确认导入配置'),
            self.tr('将导入 {files} 个文件（约 {size:.1f} MB）。\n\n'
                    '当前配置会先自动备份，再被覆盖。\n'
                    '导入完成后请重启 ok-ww。\n\n'
                    '确定继续吗？').format(
                files=info.get('files', 0), size=info.get('bytes', 0) / 1048576),
            ok_text=self.tr('确认导入'),
            cancel_text=self.tr('取消'),
        )
        if not dialog.exec():
            return
        dialog.deleteLater()
        try:
            result = udt.import_config(self._working_dir(), Path(path))
            self._toast(
                self.tr('已导入 {files} 个文件。\n当前数据备份在：\n{backup}\n\n请重启 ok-ww。').format(
                    files=result['files'], backup=result['backup']),
                title=self.tr('导入成功'))
        except Exception as exc:
            self.logger.warning(f'user data import failed: {exc}')
            self._toast(str(exc), title=self.tr('导入失败'), error=True)
        self._refresh_status()
