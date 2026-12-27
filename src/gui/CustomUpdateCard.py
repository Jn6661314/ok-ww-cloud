"""定制版「检查更新」卡片：解析 GitHub Releases，弹出网盘二选一让用户自行下载安装。

替换官方 UpdateCard（走 pyappify 自动更新）+ MirrorChyan 更新源。对外暴露与原卡片
相同的信号与方法名，MainWindow 现有的连接无需改动：

* ``update_available_changed(bool)``  —— About 导航红点
* ``new_version_available(str)``     —— 自动检查发现新版本时的 toast
* ``check_for_updates(automatic)``   —— 按钮 / 启动自动检查
* ``update_to_version(version)``     —— toast 的「更新」按钮

新版本有两种更新方式，优先增量、失败回退网盘：

* 增量更新：从独立更新仓取文件清单，只下变化的文件、校验 SHA256，
  由独立助手进程在程序退出后替换并重启（见 update_sources / apply_update_helper）。
* 网盘下载：增量不可用时，弹窗让用户选夸克/百度自己下载整包。

网盘链接只从 release 正文按白名单域名提取（见 update_check），提取不到用内置长期链接。
远端文本一律当作数据显示，绝不执行。
"""

import threading
import time

from PySide6.QtCore import QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QProgressBar, QVBoxLayout, QWidget

from ok.ui.qt.kit.buttons import Button
from ok.ui.qt.kit.dialogs import Dialog
from ok.ui.qt.kit.feedback import ProgressRing, show_toast
from ok.ui.qt.kit.labels import Label
from ok.ui.qt.kit.theme import theme
from ok.util.logger import Logger
from src import update_check, update_sources

logger = Logger.get_logger(__name__)


class DownloadSourceDialog(Dialog):
    """让用户选夸克网盘或百度网盘；点某个按钮即在浏览器打开对应下载页。"""

    def __init__(self, parent, release):
        title = self.tr('选择下载网盘')
        message = self.tr('新版本 {version} 已发布。请选择一个网盘下载完整安装包，'
                          '下载后按 release 页面说明手动更新。').format(version=release.version)
        super().__init__(parent, title, message, ok_text=self.tr('关闭'), width=520)
        self.release = release

        for key, label, _fallback in update_check.DOWNLOADS:
            # 优先用 release 正文里解析出的链接，取不到才用内置长期链接。
            url = getattr(release, f'{key}_url', None) or _fallback
            button = Button(label, 'download', 'primary' if key == 'quark' else 'secondary',
                            parent=self.panel)
            button.setObjectName(f'download_{key}')
            button.clicked.connect(lambda _checked=False, k=key, u=url: self._open(k, u))
            self.body.addWidget(button)

        hint = Label(self.tr('提示：网盘文件夹里保留全部历史版本，可按需选择。'),
                     'caption', self.panel, word_wrap=True)
        self.body.addWidget(hint)

    def tr(self, text):
        from PySide6.QtCore import QCoreApplication
        return QCoreApplication.translate('DownloadSourceDialog', text)

    def _open(self, key, url):
        logger.info(f'opening download source {key!r}: {url}')
        try:
            QDesktopServices.openUrl(QUrl(url))
        except Exception as error:
            logger.error(f'opening download url failed: {error}', error)
            show_toast(self, self.tr('无法打开浏览器，请手动复制 release 页面里的下载链接。'),
                       title=self.tr('打开失败'), tone='danger')
        self.accept()


class CustomUpdateCard(QWidget):
    """GitHub Releases 版更新卡片，接口与原 UpdateCard 对齐。"""

    update_available_changed = Signal(bool)
    new_version_available = Signal(str)
    check_started = Signal()
    _check_finished = Signal(object)
    _incremental_ready = Signal(object)  # (entry, index) 或 None；探测增量可用性完成
    _incremental_result = Signal(object)  # (ok: bool, message: str)
    _incremental_progress = Signal(int, int, str)  # (done bytes, total bytes, note)

    def __init__(self, parent=None, current_version=None, show_notes=True):
        super().__init__(parent)
        self.current_version = current_version or update_check.CURRENT_VERSION
        self.release = None
        self.error_message = None
        self._busy = False
        self._automatic = False
        self.show_notes = show_notes
        self._incremental = None  # 当前版本的 (entry, index)，可用时非空
        self._updating = False
        self._last_progress_at = 0.0

        self.version_label = Label(self.tr('当前版本：{version}').format(version=self.current_version),
                                   'secondary', self)
        self.status_label = Label(self.tr('点击「检查更新」查看是否有新版本。'), 'secondary', self,
                                  word_wrap=True)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setMinimumWidth(0)
        self.status_label.setOpenExternalLinks(False)

        self.check_progress = ProgressRing(16, parent=self)
        self.check_progress.hide()
        self.check_button = Button(self.tr('检查更新'), 'refresh', parent=self)
        self.check_button.setObjectName('check_update_button')
        self.check_button.clicked.connect(lambda _checked=False: self.check_for_updates())

        self.incremental_button = Button(self.tr('增量更新'), 'refresh', 'primary', parent=self)
        self.incremental_button.setObjectName('incremental_update_button')
        self.incremental_button.setToolTip(self.tr('只下载变化的文件，自动校验并重启程序'))
        self.incremental_button.hide()
        self.incremental_button.clicked.connect(self._start_incremental)

        self.download_button = Button(self.tr('网盘下载'), 'download', 'secondary', parent=self)
        self.download_button.setObjectName('goto_download_button')
        self.download_button.hide()
        self.download_button.clicked.connect(self._show_download_dialog)

        self.update_progress = QProgressBar(self)
        self.update_progress.setObjectName('incremental_update_progress')
        self.update_progress.setRange(0, 0)  # 未开始前用不确定模式
        self.update_progress.setValue(0)
        self.update_progress.hide()

        controls = QHBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(10)
        controls.addWidget(self.version_label)
        controls.addWidget(self.status_label, 1)
        controls.addWidget(self.check_progress)
        controls.addWidget(self.check_button)
        controls.addWidget(self.incremental_button)
        controls.addWidget(self.download_button)

        self.notes_label = Label('', 'body', self, word_wrap=True)
        self.notes_label.setTextFormat(Qt.TextFormat.PlainText)
        self.notes_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.notes_label.setOpenExternalLinks(False)
        self.notes_label.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addLayout(controls)
        layout.addWidget(self.update_progress)
        layout.addWidget(self.notes_label)

        self._check_finished.connect(self._apply_check_result)
        self._incremental_ready.connect(self._apply_incremental_probe)
        self._incremental_result.connect(self._apply_incremental_result)
        self._incremental_progress.connect(self._apply_incremental_progress)
        theme.install(self)
        self._show_last_update_result()

    # --- 对外接口（兼容 MainWindow）------------------------------------------

    def check_for_updates(self, automatic=False):
        """从 GitHub 检查最新版本。``automatic`` 时用缓存，手动点击强制刷新。"""
        if self._busy:
            return
        self._automatic = bool(automatic)
        self._busy = True
        self._set_busy(True)
        self.check_started.emit()
        self._set_status(self.tr('正在检查更新…'))
        threading.Thread(target=self._do_check, args=(not automatic,),
                         daemon=True, name='custom-update-check').start()

    def update_to_version(self, version=None):
        """toast 的「更新」按钮：优先增量，增量不可用则打开网盘选择对话框。"""
        if version and self.release and str(version) != self.release.version:
            self.release, self.error_message, _ = update_check.check(force=True)
        if self.release is None:
            self._set_status(self.error_message or self.tr('暂时无法获取下载地址，请稍后重试。'),
                             error=True)
            return
        if self._incremental:
            self._start_incremental()
        else:
            self._show_download_dialog()

    # --- 内部 ----------------------------------------------------------------

    def _show_last_update_result(self):
        """把上一次增量更新的结局摆出来，避免「提示成功但版本没变」没人知道。"""
        try:
            state = update_sources.last_update_result()
        except Exception as error:  # 读不到就静默，不能影响卡片
            logger.warning(f'reading last update result failed: {error}')
            return
        if not state:
            return
        kind = state.get('state')
        target = state.get('to') or '?'
        if kind == 'applied':
            self._set_status(self.tr('上次增量更新已落地到 {to}。若上面的「当前版本」还不是 {to}，'
                                     '说明启动的是另一份安装。').format(to=target))
        elif kind == 'abandoned':
            self._set_status(self.tr('上次增量更新没有落地：{reason}；可改用网盘下载整包。').format(
                reason=state.get('reason') or self.tr('未知原因')), error=True)
        elif kind == 'rolled_back':
            self._set_status(self.tr('上次增量更新换文件失败，已回滚到原版本（详情见 logs/update.log）。'),
                             error=True)

    def _do_check(self, force):
        try:
            release, error, from_cache = update_check.check(force=force)
            self._check_finished.emit((release, error, from_cache))
        except Exception as error:  # 兜底：任何异常都不能让 UI 卡在 busy
            logger.error(f'update check crashed: {error}', error)
            self._check_finished.emit((None, str(error), False))

    def _apply_check_result(self, result):
        release, error, from_cache = result
        self._busy = False
        self._set_busy(False)
        self.release = release
        self.error_message = error

        self._incremental = None
        if release is None:
            self.update_available_changed.emit(False)
            self._set_status(error or self.tr('检查失败，请稍后重试。'), error=True)
            self.incremental_button.hide()
            self.download_button.hide()
            self.notes_label.hide()
            return

        available = update_check.has_update(release, self.current_version)
        self.update_available_changed.emit(available)

        if available:
            self._set_status(self.tr('发现新版本 {version}（当前 {current}），正在检查增量更新…')
                             .format(version=release.version, current=self.current_version))
            self.download_button.show()
            self._probe_incremental(release.version)
        else:
            self._set_status(self.tr('已是最新版本（{version}）。').format(version=release.version))
            self.incremental_button.hide()
            self.download_button.hide()

        notes = release.title + ('\n\n' + release.notes if release.notes else '')
        self.notes_label.setText(notes.strip())
        self.notes_label.setVisible(self.show_notes and bool(notes.strip()))

        if error:
            # 网络失败但用缓存时照常显示，同时把原因附在状态后面，不打断用户。
            self._set_status(self.status_label.text() + '  ' +
                             self.tr('（网络不可用，显示上次检查结果：{error}）').format(error=error),
                             error=False)
        elif from_cache:
            self.status_label.setToolTip(self.tr('结果来自本地缓存（30 分钟内）。'))
        else:
            self.status_label.setToolTip('')

        if self._automatic and available:
            self.new_version_available.emit(release.version)
        self._automatic = False

    # --- 增量更新 ------------------------------------------------------------

    def _probe_incremental(self, version):
        """后台探测该版本是否有可用增量清单，结果通过信号回主线程。"""
        def work():
            try:
                available, entry, index, _reason = update_sources.probe_incremental(
                    version, current_version=self.current_version)
                self._incremental_ready.emit((entry, index) if available else None)
            except Exception as error:  # 探测失败不应打断检查更新主流程
                logger.warning(f'incremental probe failed: {error}')
                self._incremental_ready.emit(None)

        threading.Thread(target=work, daemon=True, name='incremental-probe').start()

    def _apply_incremental_probe(self, result):
        """探测完成：有增量则亮出增量按钮，否则保持网盘按钮。"""
        if result is None:
            self._incremental = None
            self.incremental_button.hide()
            if self.release is not None:
                self._set_status(self.tr('发现新版本 {version}（当前 {current}）。')
                                 .format(version=self.release.version,
                                         current=self.current_version))
            return
        entry, index = result
        self._incremental = (entry, index)
        self.incremental_button.show()
        if self.release is not None:
            self._set_status(self.tr('发现新版本 {version}，可增量更新（当前 {current}）。')
                             .format(version=self.release.version, current=self.current_version))

    def _start_incremental(self):
        """后台下载校验增量文件并启动助手，完成后提示将重启。"""
        if self._updating or not self._incremental:
            return
        entry, index = self._incremental
        version = self.release.version if self.release else None
        if not version:
            return
        self._updating = True
        self.incremental_button.setEnabled(False)
        self.download_button.setEnabled(False)
        self._set_busy(True)
        self._last_progress_at = 0.0
        self.update_progress.setRange(0, 0)
        self.update_progress.setValue(0)
        self.update_progress.show()
        self._set_status(self.tr('正在下载增量更新…（正在读取更新清单）'))

        def report(done, total, note):
            self._incremental_progress.emit(int(done), int(total), str(note))

        def work():
            try:
                update_sources.start_incremental_update(
                    version, current_version=self.current_version,
                    entry=entry, index=index, spawn=True, progress=report)
                self._incremental_result.emit((True, self.tr('换文件助手已接管，程序即将重启完成更新。')))
            except Exception as error:
                logger.error(f'incremental update failed: {error}', error)
                self._incremental_result.emit((False, str(error)))

        threading.Thread(target=work, daemon=True, name='incremental-apply').start()

    def _apply_incremental_progress(self, done, total, note):
        """把下载字节数显示成进度条 + 百分比，卡住时也能看到停在哪个文件/源。"""
        now = time.monotonic()
        finished = total > 0 and done >= total
        if not finished and now - self._last_progress_at < 0.12:
            return
        self._last_progress_at = now
        if total > 0:
            self.update_progress.setRange(0, total)
            self.update_progress.setValue(min(done, total))
            percent = min(100, int(done * 100 / total))
            text = self.tr('正在下载增量更新：{percent}%（{done} / {total} · {note}）')
        else:
            self.update_progress.setRange(0, 0)
            percent = 0
            text = self.tr('正在下载增量更新：{note}（大小未知，请稍候）')
        short_note = str(note or '')[-90:]
        self._set_status(text.format(percent=percent, done=done, total=total,
                                     note=short_note))

    def _apply_incremental_result(self, result):
        ok, message = result
        self._updating = False
        self.update_progress.hide()
        self._set_busy(False)
        self.incremental_button.setEnabled(True)
        self.download_button.setEnabled(True)
        if ok:
            self._set_status(message)
            show_toast(self, message, title=self.tr('更新已就绪'), tone='success')
            # 助手进程会等主程序退出后换文件并重启；这里请求主程序退出。
            from PySide6.QtCore import QTimer
            QTimer.singleShot(1200, self._request_quit)
        else:
            self._set_status(self.tr('增量更新失败：{error}；可改用网盘下载。')
                             .format(error=message), error=True)
            show_toast(self, self.tr('增量更新失败，请使用网盘下载。'),
                       title=self.tr('更新失败'), tone='danger')

    def _request_quit(self):
        """请求主程序退出，让助手进程接管换文件。"""
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _show_download_dialog(self):
        release = self.release
        if release is None:
            return
        dialog = DownloadSourceDialog(self, release)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def _set_busy(self, busy):
        self.check_button.setEnabled(not busy)
        self.check_progress.setVisible(busy)

    def _set_status(self, message, error=False):
        self.status_label.setText(message)
        self.status_label.setStyleSheet(
            f'color: {theme.color("danger").name()};' if error else '')
