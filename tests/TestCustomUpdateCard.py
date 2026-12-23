# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


"""CustomUpdateCard / DownloadSourceDialog 的 UI 回归测试。

需要 PySide6（项目自带 python 已具备）。网络层一律 mock。
"""
import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from src import update_check as u
from src.gui.CustomUpdateCard import CustomUpdateCard, DownloadSourceDialog


class TestCustomUpdateCard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.release = u.ReleaseInfo(
            version='v9.9.9',
            title='v9.9.9 新版本',
            notes='修复若干问题',
            url='https://github.com/Jn6661314/ok-ww-cloud/releases/tag/v9.9.9',
            published_at='2026-12-13T00:00:00Z',
            quark_url='https://pan.quark.cn/s/testquark',
            baidu_url='https://pan.baidu.com/s/testbaidu?pwd=1234',
        )

    def _card(self, current_version='v1.9.3'):
        return CustomUpdateCard(current_version=current_version, show_notes=True)

    def test_initial_state(self):
        card = self._card()
        self.assertIn('v1.9.3', card.version_label.text())
        self.assertTrue(card.download_button.isHidden())
        self.assertTrue(card.check_button.isEnabled())

    def test_new_version_shows_download_and_signals(self):
        card = self._card()
        availability = []
        card.update_available_changed.connect(availability.append)
        with patch('src.update_check.check', return_value=(self.release, None, False)):
            card.check_for_updates()
            card._check_finished.emit((self.release, None, False))  # 主线程直接投递，避免线程时序
        self.assertEqual(availability, [True])
        self.assertFalse(card.download_button.isHidden())
        self.assertIn('v9.9.9', card.status_label.text())
        self.assertIn('v9.9.9', card.notes_label.text())

    def test_automatic_check_emits_new_version(self):
        card = self._card()
        versions = []
        card.new_version_available.connect(versions.append)
        card._automatic = True
        card._apply_check_result((self.release, None, False))
        self.assertEqual(versions, ['v9.9.9'])

    def test_up_to_date_hides_download(self):
        card = self._card(current_version='v9.9.9')
        availability = []
        card.update_available_changed.connect(availability.append)
        card._apply_check_result((self.release, None, True))
        self.assertEqual(availability, [False])
        self.assertTrue(card.download_button.isHidden())
        self.assertIn('已是最新版本', card.status_label.text())

    def test_network_error_shows_message(self):
        card = self._card()
        availability = []
        card.update_available_changed.connect(availability.append)
        card._apply_check_result((None, '无法连接 GitHub：boom', False))
        self.assertEqual(availability, [False])
        self.assertIn('无法连接', card.status_label.text())
        self.assertTrue(card.download_button.isHidden())

    def test_stale_cache_shows_error_but_keeps_download(self):
        card = self._card()
        card._apply_check_result((self.release, '无法连接 GitHub：boom', True))
        self.assertFalse(card.download_button.isHidden())
        self.assertIn('显示上次检查结果', card.status_label.text())

    def test_incremental_button_hidden_initially(self):
        card = self._card()
        self.assertTrue(card.incremental_button.isHidden())
        self.assertEqual(card.incremental_button.objectName(), 'incremental_update_button')

    def test_incremental_probe_available_shows_button(self):
        card = self._card()
        card._apply_check_result((self.release, None, False))
        entry = {'version': 'v9.9.9'}
        card._apply_incremental_probe((entry, {'releases': [entry]}))
        self.assertFalse(card.incremental_button.isHidden())
        self.assertIn('增量', card.status_label.text())
        self.assertIsNotNone(card._incremental)

    def test_incremental_progress_shows_percent(self):
        card = self._card()
        card._apply_incremental_progress(512, 1024, 'raw.githubusercontent.com')
        self.assertEqual(card.update_progress.maximum(), 1024)
        self.assertEqual(card.update_progress.value(), 512)
        self.assertIn('50%', card.status_label.text())
        self.assertIn('raw.githubusercontent.com', card.status_label.text())

    def test_incremental_probe_unavailable_keeps_download_only(self):
        card = self._card()
        card._apply_check_result((self.release, None, False))
        card._apply_incremental_probe(None)
        self.assertTrue(card.incremental_button.isHidden())
        self.assertFalse(card.download_button.isHidden())
        self.assertIsNone(card._incremental)

    def test_update_to_version_prefers_incremental(self):
        card = self._card()
        card.release = self.release
        card._incremental = ({'version': 'v9.9.9'}, {})
        with patch.object(card, '_start_incremental') as inc, \
             patch.object(card, '_show_download_dialog') as net:
            card.update_to_version('v9.9.9')
            inc.assert_called_once()
            net.assert_not_called()

    def test_update_to_version_falls_back_to_download(self):
        card = self._card()
        card.release = self.release
        card._incremental = None
        with patch.object(card, '_start_incremental') as inc, \
             patch.object(card, '_show_download_dialog') as net:
            card.update_to_version('v9.9.9')
            inc.assert_not_called()
            net.assert_called_once()

    def test_up_to_date_hides_incremental(self):
        card = self._card(current_version='v9.9.9')
        card._apply_check_result((self.release, None, True))
        self.assertTrue(card.incremental_button.isHidden())
        self.assertTrue(card.download_button.isHidden())

    def test_update_to_version_opens_dialog(self):
        card = self._card()
        card.release = self.release
        with patch.object(DownloadSourceDialog, 'exec', return_value=True) as mocked:
            card.update_to_version('v9.9.9')
        mocked.assert_called_once()

    def test_update_to_version_refreshes_when_mismatch(self):
        card = self._card()
        card.release = self.release
        with patch('src.update_check.check', return_value=(self.release, None, False)) as mocked, \
             patch.object(DownloadSourceDialog, 'exec', return_value=True):
            card.update_to_version('v-different')
        mocked.assert_called_once()
        self.assertTrue(mocked.call_args.kwargs.get('force'))


class TestDownloadSourceDialog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.parent = QWidget()
        self.release = u.ReleaseInfo(
            version='v9.9.9', title='v9.9.9', notes='', url='https://example.com',
            published_at='', quark_url='https://pan.quark.cn/s/qq',
            baidu_url='https://pan.baidu.com/s/bb?pwd=1234')

    def test_dialog_has_both_sources(self):
        dialog = DownloadSourceDialog(self.parent, self.release)
        buttons = {b.objectName(): b for b in dialog.findChildren(QPushButton)}
        self.assertIn('download_quark', buttons)
        self.assertIn('download_baidu', buttons)

    def test_click_quark_opens_its_url(self):
        dialog = DownloadSourceDialog(self.parent, self.release)
        buttons = {b.objectName(): b for b in dialog.findChildren(QPushButton)}
        with patch('src.gui.CustomUpdateCard.QDesktopServices.openUrl') as mocked, \
             patch.object(dialog, 'accept'):
            buttons['download_quark'].click()
        mocked.assert_called_once()
        self.assertEqual(mocked.call_args.args[0].toString(), self.release.quark_url)

    def test_click_baidu_opens_its_url(self):
        dialog = DownloadSourceDialog(self.parent, self.release)
        buttons = {b.objectName(): b for b in dialog.findChildren(QPushButton)}
        with patch('src.gui.CustomUpdateCard.QDesktopServices.openUrl') as mocked, \
             patch.object(dialog, 'accept'):
            buttons['download_baidu'].click()
        mocked.assert_called_once()
        self.assertEqual(mocked.call_args.args[0].toString(), self.release.baidu_url)


if __name__ == '__main__':
    unittest.main()
