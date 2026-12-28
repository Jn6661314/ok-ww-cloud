import time

from ok import Logger
from ok import TriggerTask
from src.task.AutoCombatTask import AutoCombatTask
from src.task.BaseWWTask import BaseWWTask, f_white_color
from src.task.task_icons import task_icon

logger = Logger.get_logger(__name__)


class AutoPickTask(TriggerTask, BaseWWTask):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "🌸 Auto Pick"
        self.icon = task_icon('pickup')
        self.description = "Auto Pick Flowers in Game World"
        self.default_config.update({
            '_enabled': True,
            'Pick Up White List': ['吸收', 'Absorb'],
            'Pick Up Black List': ['开始合成', '领取奖励', 'Claim', '合成台', '开始烹饪']
        })

    def send_fs(self):
        self.scene.reset_abyss_start()
        # if self.debug:
        #     self.screenshot('pick_up', show_box=True)
        self.send_key('f')
        self.sleep(0.2)
        self.send_key('f')
        self.sleep(0.2)
        self.send_key('f')
        self.sleep(0.2)

    def run(self):
        phone_mirror = getattr(getattr(self, 'touch', None), 'is_phone_mirror', False) is True
        # 投屏下场景 in_team 经常读不到，不能让它挡住「吸收」OCR；
        # 只认白名单文字，认不到就不点，不会误触。
        if not phone_mirror and not self.scene.in_team(self.in_team_and_world):
            self.scene.reset_abyss_start()
            return
        combat = self.get_task_by_class(AutoCombatTask)
        if phone_mirror:
            white = self.config.get('Pick Up White List') or ['吸收', 'Absorb']
            try:
                found = self.ocr_match_with_invert(0.0, 0.0, 1.0, 1.0, match=white,
                                                   name='phone_pickup_ocr') or []
            except Exception as e:
                self.log_debug(f'手机投屏: 自动吸收 OCR 失败 {e}')
                found = []
            if not found:
                return combat.check_abyss_start(False)
            box = sorted(found, key=lambda b: b.y)[0]
            self.click_box(box, after_sleep=0.6)
            combat.check_abyss_start(True)
            logger.info(f'手机投屏: 自动触屏吸收 {box}')
            return True
        start = time.time()
        while time.time() - start < 1:
            f = self.find_one('pick_up_f_hcenter_vcenter', box=self.f_search_box,
                              threshold=0.8)
            if not f:
                return combat.check_abyss_start(False)
            percent = self.calculate_color_percentage(f_white_color, f)
            if percent < 0.5:
                combat.check_abyss_start(True)
                self.log_debug(f'f white color percent: {percent} wait')
                self.next_frame()
                continue
            # Match only the selected interaction's icon, independent of its text.
            icon_search = f.copy(x_offset=f.width * 2, width_offset=f.width * 4,
                                 height_offset=f.height * 2, y_offset=-f.height)
            if self.find_one('pick_up_xinyao_icon', box=icon_search, threshold=0.8):
                combat.check_abyss_start(True)
                return False
            dialog_search = f.copy(x_offset=f.width * 3, width_offset=f.width * 2, height_offset=f.height * 2,
                                   y_offset=-f.height,
                                   name='search_dialog')

            text_area = dialog_search.copy(x_offset=dialog_search.width, width_offset=f.width * 6,
                                           height_offset=0,
                                           y_offset=0)
            dialog_3_dots = self.find_feature('dialog_3_dots', box=dialog_search,
                                              threshold=0.6)

            if dialog_3_dots:
                if self.config.get('Pick Up White List'):
                    f = self.find_f_with_text(self.config.get('Pick Up White List'))
                    if f:
                        logger.info(f'found Pick Up White List {f}')
                        self.send_fs()
                        return True
            else:
                if self.config.get('Pick Up Black List'):
                    f = self.find_f_with_text(self.config.get('Pick Up Black List'))
                    if f:
                        logger.info(f'found Pick Up Black List: {f}')
                        combat.check_abyss_start(True)
                        return False
                self.send_fs()
                return True
            combat.check_abyss_start(True)
            self.next_frame()
