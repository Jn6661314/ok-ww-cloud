# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


"""多账号配置对话框只能有一个保存入口。

历史问题: 对话框底部有「保存并关闭」，内嵌的多账号配置页页脚又有一个「保存配置」。
两个按钮写同一份 MultiAccountConfig.json, 但只有页脚那个会弹 "Configuration saved"
toast, 于是用户点「保存并关闭」后觉得"没保存"。修复: 对话框里把页脚按钮隐藏,
保存统一走 validate() -> save_accounts()。
"""
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from src.gui.MultiAccountConfigDialog import MultiAccountConfigDialog
from src.gui.MultiAccountConfigTab import MultiAccountConfigTab

SAVE_LABELS = ('保存配置', 'Save and Close')


class FakeTask:
    """对话框只需要这几项: tr / executor.config_folder / running / 状态卡字段。"""

    running = False
    enabled = False
    start_time = 0
    name = 'MultiAccountDailyTask'
    info = {}

    def __init__(self, config_folder):
        self.executor = SimpleNamespace(config_folder=config_folder)

    def tr(self, text):
        return text


class MultiAccountDialogSingleSaveTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _dialog(self, config_folder):
        parent = QWidget()
        parent.resize(1200, 800)
        dialog = MultiAccountConfigDialog(parent, FakeTask(config_folder))
        dialog.show()
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(parent.deleteLater)
        return dialog

    def _visible_save_buttons(self, dialog):
        return [button.text() for button in dialog.findChildren(QPushButton)
                if button.isVisibleTo(dialog) and button.text() in SAVE_LABELS]

    def test_dialog_shows_exactly_one_save_button(self):
        with tempfile.TemporaryDirectory() as folder:
            dialog = self._dialog(folder)
            self.assertEqual(self._visible_save_buttons(dialog), ['Save and Close'])

    def test_embedded_footer_save_button_is_hidden(self):
        with tempfile.TemporaryDirectory() as folder:
            dialog = self._dialog(folder)
            self.assertTrue(dialog.editor.save_button.isHidden())
            # 新增账号必须还看得见: 别把整条页脚一起隐藏了
            self.assertFalse(dialog.editor.add_button.isHidden())

    def test_validate_still_saves(self):
        with tempfile.TemporaryDirectory() as folder:
            dialog = self._dialog(folder)
            with patch.object(dialog.editor, 'save_accounts', return_value=True) as save:
                self.assertTrue(dialog.validate())
            save.assert_called_once_with(notify=False)

    def test_validate_does_not_save_while_task_running(self):
        with tempfile.TemporaryDirectory() as folder:
            task = FakeTask(folder)
            task.running = True
            parent = QWidget()
            dialog = MultiAccountConfigDialog(parent, task)
            with patch.object(dialog.editor, 'save_accounts') as save:
                self.assertTrue(dialog.validate())
            save.assert_not_called()

    def test_standalone_tab_keeps_its_own_save_button(self):
        # 页脚按钮只是"在对话框里"隐藏; 作为独立页面直接用时仍然要能保存
        tab = MultiAccountConfigTab()
        self.addCleanup(tab.deleteLater)
        self.assertFalse(tab.save_button.isHidden())


if __name__ == '__main__':
    unittest.main()
