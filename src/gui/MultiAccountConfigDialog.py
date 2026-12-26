from ok.ui.qt.kit.dialogs import Dialog

from src.gui.MultiAccountConfigTab import MultiAccountConfigTab


class MultiAccountConfigDialog(Dialog):
    """Edit the local account plan from the normal multi-account task settings."""

    def __init__(self, parent, task):
        # 多账号表格列多、任务名/账号名长，440/1040 的宽度都会把内容挤成两行。
        # 给足 1600，Dialog._fit 仍会按父窗口宽度自动收敛（见 _fit）。
        super().__init__(parent, task.tr('Multi-account configuration'),
                         ok_text=task.tr('Save and Close'), cancel_text=task.tr('Close'),
                         width=1600)
        self.task = task
        self.editor = MultiAccountConfigTab(execution_owner=task)
        self.editor.executor = task.executor
        # Start/stop belongs to the task page, including scheduling and cancellation.
        self.editor.start_button.hide()
        self.editor.stop_button.hide()
        # 保存入口也只留一个: 对话框底部已经有「保存并关闭」(validate 里调 save_accounts),
        # 内嵌页脚的「保存配置」再留一个会让人分不清哪个生效——两个按钮写的是同一份
        # MultiAccountConfig.json, 但一个会弹 toast、一个不弹, 看起来像"点了没保存"。
        self.editor.save_button.hide()
        self.body.addWidget(self.editor)

    def _fit(self):
        window = self.parentWidget()
        # 不再把宽度压回 1040：让基类按 1600 上限和父窗口宽度自适应。
        self.editor.setFixedHeight(min(720, max(160, window.height() - 260)))
        self.panel.layout().invalidate()
        self.panel.layout().activate()
        super()._fit()

    def validate(self):
        # Only a task that is *actually running* owns the plan.  An enabled
        # task may merely be queued or re-enabled by a schedule after a
        # restart; treating that as "running" silently skipped save_accounts
        # and made the user's saved configuration appear to disappear.
        if getattr(self.task, 'running', False):
            return True
        return self.editor.save_accounts(notify=False)
