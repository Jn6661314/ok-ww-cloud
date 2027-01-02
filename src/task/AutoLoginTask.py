import re
import time

from ok import TriggerTask, Logger
from src.scene.WWScene import WWScene
from src.task.BaseWWTask import BaseWWTask
from src.task.task_icons import task_icon

logger = Logger.get_logger(__name__)

LOGIN_MONTHLY_CARD_WINDOW = 60  # seconds after login in which the monthly card can still pop up


class AutoLoginTask(BaseWWTask, TriggerTask):
    _saw_login = False
    _monthly_card_deadline = 0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.default_config = {'_enabled': True}
        self.trigger_interval = 5
        self.name = "🔑 Auto Login"
        self.icon = task_icon('login')
        self.description = "Auto Login After Game Starts"

    def run(self):
        if getattr(self, 'mac_foreground', False):
            from src.macos_entry import enter_world
            return enter_world(self)
        if self.logged_in and self._cloud_entry_ready():
            # 云鸣潮会话结束/刷新回首页后，全局 logged_in 不会自己复位；不复位
            # 本任务就永远不会去点首页的「开始游戏 / 进入游戏」。
            self.logged_in = False
        if self.logged_in:
            # The world is visible for a moment before the monthly card covers it.
            if time.monotonic() < self._monthly_card_deadline and self.handle_monthly_card():
                self._monthly_card_deadline = 0
                return True
        elif self.scene.in_team(self.in_team_and_world):
            self.logged_in = True
            self._after_login()
        else:
            result = self.wait_login()
            if self.login_screen_visible:
                self._saw_login = True
            if self.logged_in:
                self._after_login()
            return result

    def _cloud_entry_ready(self):
        """云鸣潮首页的「开始游戏 / 进入游戏」按钮可见（页面截图，不是游戏画面）。"""
        try:
            if not self.is_browser():
                return False
            return bool(self.ocr(box=self.box_of_screen(.66, .64, .97, .80),
                                 match=re.compile('开始游戏|进入游戏'), log=False))
        except Exception:
            return False

    def _after_login(self):
        if self._saw_login and self.monthly_card_config.get('Check Monthly Card'):
            self._monthly_card_deadline = time.monotonic() + LOGIN_MONTHLY_CARD_WINDOW
        self._saw_login = False
