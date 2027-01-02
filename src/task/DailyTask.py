import re
import time


from ok import Logger, TaskDisabledException
from src.Labels import Labels
from src.task import guide_targets as guide
from src.task.BaseWWTask import number_re
from src.task.CultivationTask import CultivationTask
from src.task.FarmEchoTask import FarmEchoTask
from src.task.ForgeryTask import ForgeryTask
from src.task.GardenTask import GardenTask
from src.task.MergeEchoTask import MergeEchoTask
from src.task.NightmareNestTask import NightmareNestTask
from src.task.TacetTask import TacetTask
from src.task.SimulationTask import SimulationTask
from src.task.WWOneTimeTask import WWOneTimeTask
from src.task.BaseCombatTask import BaseCombatTask
from src.task.BaseWWTask import CONTINUE_PROMPT_PATTERN, NOTIFICATION_RED
from src.task.EchoBoxMixin import EchoBoxMixin
from src.task.task_icons import task_icon

logger = Logger.get_logger(__name__)

BATTLE_PASS_TITLE = re.compile(r'^(?:先[约約][电電][台臺]|Pioneer\s*Podcast|先駆ラジオ)$', re.I)
BATTLE_PASS_UNLOCK = re.compile(r'^(?:立即解[锁鎖]|Unlock Now)$', re.I)
BATTLE_PASS_CONFIRM = re.compile(r'^(?:确定|確定|Confirm|OK)$', re.I)
CHECK_WEEKLY_GARDEN = 'Check Weekly Garden'
AUTO_FARM_NIGHTMARE_NEST = 'Auto Farm all Nightmare Nest'
MERGE_ECHO_IF_DISCARDED_OVER_1000 = 'Merge Echo If discarded > 1000'
TELEPORT_AND_FARM_4C_ECHO = 'Teleport and Farm 4C Echo'
ADDITIONAL_TASKS = 'Additional Tasks to Run After Daily Task'
USE_ECHO_BOX_FOR_DAILY = 'Use Echo Box for Daily Echo'

# 手游端(MuMu/安卓)活跃行迹页: 布局与 PC 不同, PC 专属坐标/OCR 区域全部落空
# (实测安卓端连续 "total daily points 未识别" -> 保守跳过体力),
# 改为宽域 OCR: 先定位"活跃行迹"子页签, 再全页搜 x/180 与 x/100 形式的读数。
ANDROID_ACTIVITY_TRACE_RE = re.compile(r'活跃行迹|活躍行跡|每日活跃|每日活躍')
ANDROID_DAILY_PROGRESS_RE = re.compile(r'(\d{1,3})\s*[/／]\s*180')
ANDROID_DAILY_POINTS_RE = re.compile(r'(\d{1,3})\s*[/／]\s*(100|200)')
ANDROID_ACTIVITY_PAGE_RE = re.compile(r'活跃度|活躍度')
# 实测手游「活跃行迹」页的当前活跃度是单独一个数字(如 120)，下面才是「活跃度」
# 标签和 20/40/60/80/100 里程碑 —— 没有 PC 的 "120/100" 形式。单靠分母 regex
# 必然读不到，因此额外接受纯数字，并用它与「活跃度」标签的距离排除里程碑。
ANDROID_DAILY_POINTS_FREE_RE = re.compile(r'^\s*(\d{1,3})\s*$')
# 手机投屏每日任务：所有入口/奖励按钮都按文字找，不再用 PC 的固定比例坐标。
# 只认「活跃行迹」这个页签自己的名字。早先带上「培养目标/每日任务/征程」是为了
# 兼容别的版本，但手游指南书首页的分类列表里本来就有「培养目标」——OCR 会命中
# 列表项并把页签点成"已在该分类上"，实机表现为连点两次却始终没打开活跃行迹。
ANDROID_ACTIVITY_TAB_RE = re.compile(r'活跃行迹|活躍行跡')
BATTLE_PASS_TEXT_RE = re.compile(r'先约电台|先約電台|Battle\s*Pass', re.IGNORECASE)
# 弹窗里的固定文字(标题/商店入口/经验上限)。用来确认"面板真的开了", 而不是
# 靠"画面里有没有数字"——大世界 HUD 的延迟数字会骗过那种判断。
BATTLE_PASS_PAGE_RE = re.compile(
    r'先约电台|先約電台|等级购买|等級購買|经验上限|經驗上限|大众频道|大眾頻道')
CLAIM_TEXT_RE = re.compile(r'(?:全部|一键|一鍵)?领取|領取|Claim', re.IGNORECASE)
CLAIMED_TEXT_RE = re.compile(r'已领取|已領取|Claimed', re.IGNORECASE)
CULTIVATION_TARGET = 'Cultivation Target'
CLAIM_VERSION_REWARDS = 'Claim Version Rewards'

EVENTS_HEADER = re.compile(r'^(推荐活动|推薦活動|Featured Events|Recommended Events|Events)$', re.I)
GIFT_EVENT = re.compile(r'赠礼|贈禮|签到|簽到|献礼|獻禮|\b(?:gifts?|check[ -]?in|log[ -]?in)\b', re.I)
CLAIM_CARD = re.compile(r'^(可[领領]取|Claimable|Claim)$', re.I)
CHECK_IN_STATE = re.compile(r'^(?:[待已](?:签到|簽到|[领領]取)|Claimed|Locked|Not Claimed)$', re.I)
CLAIM_GIFT = re.compile(r'^(?:(?:免费|免費|全部|可)?[领領]取(?:[奖獎][励勵])?|Claim(?: All| Rewards?)?)$', re.I)
GIFT_RESTRICTIONS = re.compile(r'购买|購買|消耗|充值|自选|自選|兑换|兌換|purchase|spend|select one|exchange', re.I)
REWARD_POPUP = re.compile(r'^(?:获得|獲得|获得物品|獲得物品|获得奖励|獲得獎勵|Items Obtained|Rewards Obtained)$', re.I)


class DailyTask(EchoBoxMixin, WWOneTimeTask, BaseCombatTask):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "📅 Daily Task"
        self.icon = task_icon('daily')
        self.group_name = 'Daily Activities'
        self.group_icon = task_icon('category-daily')
        self.support_schedule_task = True
        self.support_tasks = ["Tacet Suppression", "Forgery Challenge", "Simulation Challenge", CULTIVATION_TARGET]
        self.default_config = {
            CLAIM_VERSION_REWARDS: True,
            'Which to Farm': self.support_tasks[0],
            'Which Tacet Suppression to Farm': 1,  # starts with 1
            'Which Forgery Challenge to Farm': 1,  # starts with 1
            'Material Selection': 'Shell Credit',
            'Farm Nightmare Nest for Daily Echo': True,
            USE_ECHO_BOX_FOR_DAILY: False,
            ADDITIONAL_TASKS: [CHECK_WEEKLY_GARDEN],
        }
        self.config_description = {
            CLAIM_VERSION_REWARDS: 'Check event gifts and collect all mail attachments at the start of each run.',
            'Which Tacet Suppression to Farm': 'The Tacet Suppression number in the F2 list.',
            'Which Forgery Challenge to Farm': 'The Forgery Challenge number in the F2 list.',
            'Which to Farm': 'Cultivation Target follows the Guidebook cultivation target and the '
                             'Cultivation Resource Farm task settings (Simplified Chinese, 16:9).',
            'Material Selection': 'Resonator EXP / Weapon EXP / Shell Credit',
            'Farm Nightmare Nest for Daily Echo': 'Farm 1 Echo from Nightmare Nest to complete Daily Task when needed.',
            USE_ECHO_BOX_FOR_DAILY: 'When needed, use an Echo box from the Bag to obtain an Echo and complete daily activities.',
            ADDITIONAL_TASKS: 'Nightmare Nest runs after stamina farming. If Tacet Suppression yielded rewards, '
                              'daily rewards are claimed before Nightmare Nest.',
        }
        material_option_list = ['Resonator EXP', 'Weapon EXP', 'Shell Credit']
        self.config_type = {
            'Which to Farm': {
                'type': "drop_down",
                'options': self.support_tasks,
                'sub_configs': {
                    'Tacet Suppression': ['Which Tacet Suppression to Farm'],
                    'Forgery Challenge': ['Which Forgery Challenge to Farm'],
                    'Simulation Challenge': [
                        'Material Selection'],
                    CULTIVATION_TARGET: [],
                }
            },
            'Material Selection': {
                'type': 'drop_down',
                'options': material_option_list
            },
            ADDITIONAL_TASKS: {
                'type': 'multi_selection',
                'options': [
                    CHECK_WEEKLY_GARDEN,
                    AUTO_FARM_NIGHTMARE_NEST,
                    MERGE_ECHO_IF_DISCARDED_OVER_1000,
                    TELEPORT_AND_FARM_4C_ECHO,
                ],
            },
        }
        self.add_exit_after_config()
        self.description = "Login, claim monthly card, farm echo, and claim daily reward"

    def post_init(self):
        super().post_init()
        guide.install_target_editor(self)

    def run(self):
        if getattr(self, 'mac_foreground', False):
            from src.macos_daily import run_daily
            return run_daily(self)
        self.validate_additional_tasks()

        WWOneTimeTask.run(self)
        self.logged_in = False
        self.ensure_main(time_out=180)
        self.leave_realm_after_login()
        self.redeem_codes_once()
        version_rewards = self.config.get(CLAIM_VERSION_REWARDS, True)
        if version_rewards:
            self.claim_version_rewards()

        used_stamina, daily_reward_ready = self.open_daily()
        points_unknown = getattr(self, '_daily_points_unknown', False)
        # 云游戏 OCR 偶尔读不到活跃度: 读不到时不要当作 0, 否则活跃度已满也会白刷体力.
        need_stamina = not daily_reward_ready and not points_unknown and used_stamina < 180
        target = self.config.get('Which to Farm', self.support_tasks[0])
        additional_tasks = self.config.get(ADDITIONAL_TASKS) or []
        farm_all_nests = AUTO_FARM_NIGHTMARE_NEST in additional_tasks
        cultivation_task = None
        if target == CULTIVATION_TARGET:
            # Check the game language, independent of the OK-WW interface language.
            simplified = self.game_lang == 'zh_CN'
            if simplified:
                cultivation_task = self.get_task_by_class(CultivationTask)
            if cultivation_task is None:
                if simplified:
                    message = self.tr('Cultivation Target was not loaded. Farming Tacet Suppression instead.')
                else:
                    message = self.tr('Could not detect Simplified Chinese from the game window title. '
                                      'Check the game language and restart the game. Farming Tacet Suppression instead.')
                self.log_info(message, notify=True)
                target = self.support_tasks[0]
        farm_daily_echo = (
            self.config.get('Farm Nightmare Nest for Daily Echo')
            and not daily_reward_ready
            and not points_unknown
            and target != self.support_tasks[0]
            # The cultivation target already clears its echo set Nightmare Nest when it runs.
            and not (cultivation_task and need_stamina and cultivation_task.nightmare_enabled())
        )

        tacet_farmed = False
        if need_stamina:
            if target == self.support_tasks[0]:
                spent = self.get_task_by_class(TacetTask).farm_tacet(
                    daily=True, used_stamina=used_stamina, config=self.config)
                tacet_farmed = spent > 0
            elif target == CULTIVATION_TARGET:
                try:
                    spent = cultivation_task.farm_cultivation(daily=True, used_stamina=used_stamina)
                    tacet_farmed = spent > 0
                except TaskDisabledException:
                    raise
                except Exception as e:
                    self.log_error(self.tr('CultivationTask Failed'), e)
                    self.ensure_main(time_out=180)
            elif target == self.support_tasks[1]:
                self.get_task_by_class(ForgeryTask).farm_forgery(daily=True, used_stamina=used_stamina,
                                                                 config=self.config)
            else:
                self.get_task_by_class(SimulationTask).farm_simulation(daily=True, used_stamina=used_stamina,
                                                                       config=self.config)
            self.sleep(4)

        if tacet_farmed:
            self.claim_daily()

        if farm_all_nests or farm_daily_echo:
            nightmare_task = self.get_task_by_class(NightmareNestTask)
            try:
                if not tacet_farmed:
                    # Keep the guidebook open for the daily reward claim.
                    nightmare_task.ensure_main = lambda *args, **kwargs: None
                if farm_all_nests:
                    self.log_debug('Auto Farm all Nightmare Nest')
                    self.run_task_by_class(NightmareNestTask)
                else:
                    self.log_debug('Farm Nightmare Nest for Daily Echo')
                    nightmare_task.run_capture_mode()
            except TaskDisabledException:
                raise
            except Exception as e:
                self.log_error(self.tr('NightmareNestTask Failed'), e)
                self.screenshot('NightmareNestTask')
                self.ensure_main(time_out=180)
            finally:
                if not tacet_farmed:
                    nightmare_task.__dict__.pop('ensure_main', None)

        if not tacet_farmed:
            self.claim_daily()

        if not version_rewards:
            self.claim_mail()
        self.sleep(1)
        battle_pass_opened = self.claim_battle_pass()
        self.run_additional_tasks()
        if self.config.get(USE_ECHO_BOX_FOR_DAILY, False):
            self.complete_daily_with_echo_box()
        if battle_pass_opened:
            self.log_info(self.tr('Daily Task Completed'), notify=True)
        else:
            self.log_warning(self.tr('Daily tasks finished. Battle Pass rewards skipped because the page was not detected.'),
                             notify=True)

    def complete_daily_with_echo_box(self):
        """原日常领取完成后检查积分，必要时使用一个箱子，成功后复用原领取方法。

        不改变梦魇或体力流程；积分读不清、无箱子或开箱失败时继续后续日常。
        """
        completed = False
        try:
            self._echo_box_step(self.tr('Checking daily activity after claiming rewards'))
            self.open_daily()
            points = self._wait_for_daily_points()
            if points is None:
                self.log_info(self.tr('Could not read daily activity. No Echo box was used.'))
            elif points < 100:
                self.ensure_main()
                if self.use_one_echo_box():
                    self.ensure_main()
                    self.log_info(self.tr('Claiming daily rewards after using one Echo box'))
                    self.claim_daily()
                    completed = True
        except TaskDisabledException:
            raise
        except Exception as error:
            self.log_error(self.tr('Echo box daily completion failed; continuing daily tasks: {error}').format(
                error=error))
            self.screenshot('DailyEcho_box_failed')

        # 满分、读不清和无箱子时也可能停留在清单或背包，结束时恢复主界面。
        # 不使用 finally 恢复页面，确保手动停止后不再操作游戏。
        try:
            self.ensure_main()
        except TaskDisabledException:
            raise
        except Exception as error:
            self.log_error(self.tr('Could not return to the open world after the Echo box step: {error}').format(
                error=error))
            self.screenshot('DailyEcho_return_failed')
        return completed

    def validate_additional_tasks(self):
        additional_tasks = self.config.get(ADDITIONAL_TASKS) or []
        if TELEPORT_AND_FARM_4C_ECHO in additional_tasks:
            farm_echo_task = self.get_task_by_class(FarmEchoTask)
            if farm_echo_task.config.get('Teleport to Boss', 'No') == 'No':
                raise Exception(
                    self.tr(
                        'Teleport and Farm 4C Echo requires "Teleport to Boss" to be enabled in Farm Echo Task.'
                    )
                )
        if AUTO_FARM_NIGHTMARE_NEST in additional_tasks:
            nightmare_task = self.get_task_by_class(NightmareNestTask)
            if not nightmare_task.config.get('Which to Farm'):
                raise Exception(
                    self.tr(
                        'Auto Farm all Nightmare Nest requires at least one "Which to Farm" option.'
                    )
                )
        return True

    def leave_realm_after_login(self, time_out=20):
        """重登后若角色仍在副本内, 先退出副本再打开日常界面。

        ensure_main() 在游戏加载时按 Esc, 若此时在副本内会弹出"是否离开"对话框,
        且队伍 HUD 还显示着导致 is_main() 误判为大世界。这里主动确认退出。
        """

        def in_open_world():
            if self.in_world():
                return True
            if self.in_realm():
                self.log_info('Daily Task started inside a realm, leaving it first')
                self.esc_world_confirm()
            elif self.find_one([Labels.confirm_btn_hcenter_vcenter, Labels.confirm_btn_highlight_hcenter_vcenter]):
                self.log_info('a dialog covers the HUD after login, closing it')
                self.back(after_sleep=2)
            return False

        if not self.wait_until(in_open_world, time_out=time_out, raise_if_not_found=False) and not self.in_world():
            self.log_info('world icon not found after login, continuing')

    def run_additional_tasks(self):
        additional_tasks = self.config.get(ADDITIONAL_TASKS) or []
        if CHECK_WEEKLY_GARDEN in additional_tasks:
            self.check_weekly_garden()
        if MERGE_ECHO_IF_DISCARDED_OVER_1000 in additional_tasks:
            self.check_discarded_echo()
        if TELEPORT_AND_FARM_4C_ECHO in additional_tasks:
            self.log_info(self.tr('Daily task completed, start teleport to farm 4C echo'), notify=True)
            self.run_task_by_class(FarmEchoTask)

    def check_weekly_garden(self):
        self.info_set('current task', 'check weekly garden')
        self.log_info(self.tr('check weekly garden'))
        try:
            garden_task = self.get_task_by_class(GardenTask)
            if garden_task.open_garden_weekly_page() is False:
                self.log_warning(self.tr('未找到周常乐园入口，本次跳过'))
                return
            if garden_task.is_weekly_garden_completed():
                self.log_info(self.tr('weekly garden already completed'))
                return
            self.log_info(self.tr('weekly garden not completed, run GardenTask'))
            self.run_task_by_class(GardenTask)
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_error(self.tr('GardenTask Failed'), e)
            self.screenshot('GardenTask')
            self.ensure_main(time_out=180)

    def check_discarded_echo(self):
        self.info_set('current task', 'check discarded echo')
        self.log_info(self.tr('check discarded echo'))
        merge_echo_task = self.get_task_by_class(MergeEchoTask)
        old_notify_if_not_enough = merge_echo_task.notify_if_not_enough
        try:
            merge_echo_task.notify_if_not_enough = False
            self.run_task_by_class(MergeEchoTask)
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_error(self.tr('MergeEchoTask Failed'), e)
            self.screenshot('MergeEchoTask')
            self.ensure_main(time_out=180)
        finally:
            merge_echo_task.notify_if_not_enough = old_notify_if_not_enough

    def _phone_ocr_click(self, patterns, box=(0.0, 0.0, 1.0, 1.0),
                         after_sleep=1.0, name=None, exclude=None):
        """投屏端通用 OCR 点击：命中文字框就点它，不猜固定坐标。"""
        boxes = self.ocr(*box, match=[patterns] if not isinstance(patterns, (list, tuple))
                         else list(patterns), name=name) or []
        for item in boxes:
            text = str(getattr(item, 'name', '') or '')
            if exclude is not None and exclude.search(text):
                continue
            self.log_info(self.tr('投屏：OCR 点击 {text}').format(text=text))
            self.click(item, after_sleep=after_sleep)
            return item
        return None

    def _battle_pass_opened(self) -> bool:
        touch = getattr(self, 'touch', None)
        phone_mirror = bool(touch is not None and getattr(touch, 'is_phone_mirror', False))
        if phone_mirror:
            # 手游弹窗排版不同, 但标题/按钮文字是稳的。早先在大半屏里找"任意数字",
            # 大世界 HUD 自己就有 86ms / 21849/21849 这类数字, 会把"没打开"判成
            # "已打开", 于是直接跳过先约电台。
            return bool(self.ocr(0.2, 0.0, 1.0, 1.0, match=BATTLE_PASS_PAGE_RE,
                                 name='battle_pass_page'))
        # PC / 云游戏: 用官方 v4.0.1 的严格判定(排除大世界 HUD 与终端页)。
        return self.battle_pass_open()

    def _phone_close_wrong_panel(self):
        """图标点到别的页面(角色/唤取/图鉴)时先关掉, 再继续找先约电台。"""
        touch = getattr(self, 'touch', None)
        try:
            if touch is not None and callable(getattr(touch, 'close_panel', None)):
                touch.close_panel(after_sleep=1)
            else:
                self.back(after_sleep=1)
        except Exception as error:
            self.log_debug(f'close wrong panel failed: {error}')
        return True

    def _open_battle_pass(self) -> bool:
        """唤起先约电台界面.

        PC / 云游戏完全走官方 v4.0.1: 云游戏用 Esc 打开终端再点「先约电台」标题
        正上方的图标(浏览器吞 Alt, 官方已改为不按 Alt), PC 仍按 Alt + 右上角。
        手机投屏没有 Alt、也没有 PC 布局, 单独走校准触点 → 图标模板 → OCR 三条路。
        """
        touch = getattr(self, 'touch', None)
        phone_mirror = bool(getattr(touch, 'is_phone_mirror', False))
        if not phone_mirror:
            if self.is_browser():
                # Escape opens the Terminal without holding a browser modifier.
                self.send_key('esc')
                entry = self.wait_until(self._terminal_battle_pass, time_out=5, settle_time=0.3)
                if not entry:
                    return False
                # The icon is directly above its caption in the first row.
                self.click(entry.center()[0], round(self.height * 0.19))
            else:
                try:
                    self.send_key_down('alt')
                    self.sleep(0.05)
                    self.click_relative(0.86, 0.05)
                finally:
                    self.send_key_up('alt')
            return self.wait_until(self.battle_pass_open, time_out=10, settle_time=1)
        # 用户明确要求：先用手校准过的触点，OCR 只作为没校准/校准失效时的兜底。
        if callable(getattr(touch, 'mapped_key', None)) and touch.mapped_key('battle_pass'):
            self.send_key('battle_pass', after_sleep=2)
            if self._battle_pass_opened():
                return True
        # 投屏端没有 Alt。手游顶栏的「先约电台」是方形唱片图标, 与 PC 的罗盘
        # 不同, 先用真机裁的图标模板; 找不到再退回 PC 线稿模板。两者都按帧像素
        # 点击, 不再照 PC 的 0.86/0.90/0.95 去点右上空地。
        for label in ('battle_pass_phone', 'battle_pass'):
            if not self.phone_ui_icon_click(label, after_sleep=1.5):
                continue
            if self._battle_pass_opened():
                return True
            # 图标点到相邻页(角色/唤取)时先关掉, 否则接下来的 OCR 和
            # 终端兜底都在这张页面上乱找。
            self._phone_close_wrong_panel()
        if self._phone_ocr_click(BATTLE_PASS_TEXT_RE, after_sleep=2, name='battle_pass_entry'):
            if self._battle_pass_opened():
                return True
        # 图形识别 + OCR 都不行时，退回终端文字入口。
        try:
            self.back(after_sleep=1.5)
            if self._phone_ocr_click(BATTLE_PASS_TEXT_RE, after_sleep=2,
                                     name='terminal_battle_pass'):
                return self._battle_pass_opened()
        except Exception as error:
            self.log_debug(f'terminal battle pass fallback failed: {error}')
        return False

    def _terminal_battle_pass(self):
        if not self.find_one(Labels.esc_setting):
            return None
        entries = self.ocr(0.40, 0.20, 0.94, 0.36, match=BATTLE_PASS_TITLE)
        return entries[0] if len(entries) == 1 else None

    def battle_pass_open(self):
        """先约电台页面判定(官方 v4.0.1)。

        比"画面里有数字"严: 大世界 HUD 自己就有数字, 单看数字会把没打开判成
        已打开。云游戏还要排除终端页(esc_setting) —— 那页也有文字会命中 OCR。
        """
        # A number alone can also appear over the world HUD.
        if self.in_team()[0] or self.in_world():
            return False
        if self.is_browser():
            if self.find_one(Labels.esc_setting):
                return False
            if len(self.ocr(0.048, 0.03, 0.23, 0.095, match=BATTLE_PASS_TITLE)) != 1:
                return False
            # The level badge sits to the left of the XP fraction.
            return len(self.ocr(0.12, 0.17, 0.20, 0.26,
                                match=re.compile(r'^(?:Lv\.?\s*)?\d{1,3}$', re.I))) == 1
        return bool(self.ocr(0.2, 0.13, 0.32, 0.22, match=re.compile(r'\d+')))

    def _battle_pass_reward_button(self):
        # Read a single frame. The paid unlock and free dismissal share a row.
        # With the paid channel unlocked the game skips that prompt and leaves
        # a reward summary that expects a click on its continue text.
        texts = self.ocr(0.16, 0.18, 0.84, 0.96, threshold=0.8)
        if not self.find_boxes(texts, REWARD_POPUP, self.box_of_screen(0.35, 0.19, 0.65, 0.34)):
            return None
        if self.find_boxes(texts, GIFT_RESTRICTIONS):
            return None
        unlock = self.find_boxes(texts, BATTLE_PASS_UNLOCK)
        confirm = self.find_boxes(texts, BATTLE_PASS_CONFIRM)
        if unlock or confirm:
            if len(unlock) != 1 or len(confirm) != 1:
                return None
            if not self.find_boxes(unlock, boundary=self.box_of_screen(0.21, 0.85, 0.46, 0.96)):
                return None
            if self.find_boxes(confirm, boundary=self.box_of_screen(0.54, 0.85, 0.79, 0.96)):
                return confirm[0]
            return None
        prompts = self.find_boxes(texts, CONTINUE_PROMPT_PATTERN,
                                  self.box_of_screen(0.22, 0.82, 0.78, 0.96))
        return prompts[0] if len(prompts) == 1 else None

    def _wait_for_battle_pass_rewards(self):
        confirmed = False

        def page_ready():
            nonlocal confirmed
            if button := self._battle_pass_reward_button():
                if not confirmed:
                    self.click(button, after_sleep=0.5)
                    confirmed = True
                return False
            return self.battle_pass_open()

        return self.wait_until(page_ready, time_out=10, settle_time=1)

    def claim_battle_pass(self):
        self.log_info(self.tr('battle pass'))
        touch = getattr(self, 'touch', None)
        if touch is not None and getattr(touch, 'is_phone_mirror', False) is True:
            if not self._open_battle_pass():
                self.log_warning(self.tr('Battle Pass page not detected. Skipping rewards.'),
                                 screenshot=True)
                self.ensure_main()
                return False
            # 手游弹窗里「领取」按钮的位置随奖励行数变化，固定 0.68/0.91 常点到空地。
            clicked = 0
            for _ in range(6):
                if not self._phone_ocr_click(CLAIM_TEXT_RE, after_sleep=0.8,
                                             name='battle_pass_claim',
                                             exclude=CLAIMED_TEXT_RE):
                    break
                clicked += 1
            self.log_info(self.tr('投屏：先约电台 OCR 领取 {count} 次').format(count=clicked))
            touch.close_panel(after_sleep=1)
            self.ensure_main()
            return True
        # PC / 云游戏: 官方 v4.0.1 原文 —— 每次点「领取」前后都先确认奖励弹窗
        # (付费解锁/免费关闭)并点掉, 旧的盲点坐标会把下一次领取点进弹窗里。
        opened = self._open_battle_pass()
        if opened:
            self.click_relative(0.04, 0.3, after_sleep=1)
            self.click_relative(0.68, 0.91, hcenter=True, after_sleep=3)
            self.click_relative(0.04, 0.17, after_sleep=2)
            # Never send the claim coordinate through a dialog left by the first tab.
            opened = self._wait_for_battle_pass_rewards()
            if opened:
                self.click_relative(0.68, 0.91, hcenter=True, after_sleep=2)
                opened = self._wait_for_battle_pass_rewards()
        if not opened:
            self.log_warning(self.tr('Battle Pass page not detected. Skipping rewards.'),
                             screenshot=True)
        self.ensure_main()
        return bool(opened)

    def open_daily(self):
        self.log_info(self.tr('open_daily'))
        self.openF2Book("gray_book_quest")
        touch = getattr(self, 'touch', None)
        is_touch = bool(touch is not None and touch.is_touch)
        if not is_touch:
            # PC/云游戏的征程页要用这个坐标切到活跃行迹；手游页左侧图标栏里
            # 这个点落在内容区，反而会把已打开的活跃行迹页切走。
            self.click(0.17, 0.12, after_sleep=1)
        current = None
        if self.is_adb():
            # 手游端: 先确认"活跃行迹"子页打开。手游页没有 x/180 读数，
            # current 改由活跃度点数推导(见下面)，别再拿 /180 的 regex 硬读。
            self._android_open_activity_trace()
        else:
            progress = self.ocr(0.1, 0.1, 0.5, 0.75, match=re.compile(r'^(\d+)/180$'))
            if not progress:
                self.click(0.974, 0.6, after_sleep=1)
                progress = self.ocr(0.1, 0.1, 0.5, 0.75, match=re.compile(r'^(\d+)/180$'))
            if progress:
                current = int(progress[0].name.split('/')[0])
            else:
                current = 0
        if current is not None:
            self.info_set('current daily progress', current)
        self._daily_points_unknown = False
        points = self.get_total_daily_points()
        # 识别失败绝不能当成 0, 否则活跃度已满还会白刷一遍体力.
        daily_reward_ready = points is not None and points >= 100
        if current is None:
            # 手游「活跃行迹」页不显示 x/180; 活跃度满了就当体力进度已满，
            # 没满但读数可信时留给后续的体力任务补足。
            current = 180 if daily_reward_ready else 0
            self.info_set('current daily progress', current)
        if is_touch and touch is not None and getattr(touch, 'is_phone_mirror', False):
            touch.close_panel()
        return current, daily_reward_ready
        # 请注意：如果任务【累计消耗180点结晶波片】已完成，current 也可能为 0，因为翻页后也有可能识别不到已用体力。

    def _android_activity_tab_by_icon(self):
        """用真机裁下来的图标模板找「活跃行迹」页签, 返回帧像素中心。

        手游指南书左侧是纯图标栏, 硬写 (0.062,0.17) 换个分辨率就点空;
        这里复用投屏 UI 图标形状指纹（assets/phone_ui/activity_trace.png）。
        """
        try:
            from src import phone_mirror_button_detect as detect
            frame = self.executor.nullable_frame()
            hit = detect.detect_ui_icons(frame).get('activity_trace')
            if not hit:
                return None
            x, y = hit['center']
            self.log_debug(f'activity_trace icon -> ({x}, {y}) score {hit.get("score")}')
            return (float(x), float(y))
        except Exception as error:
            self.log_debug(self.tr('活跃行迹图标识别失败: {error}').format(error=error))
            return None

    def _android_open_activity_trace(self, time_out=6):
        """手游端: 确保"活跃行迹"子页已打开。

        手游征程页的子页签位置与 PC 不同, PC 坐标 (0.17,0.12) 未必选中活跃行迹。
        先检查页面上是否已出现活跃度读数; 没有就先用用户给的图标模板做图形识别,
        再退回 OCR 文字/旧图标模板。绝不写死 (0.062,0.17) 这类比例坐标。
        """
        deadline = time.time() + time_out
        while True:
            if self.ocr(0.0, 0.0, 1.0, 1.0, match=ANDROID_ACTIVITY_PAGE_RE,
                        name='android_activity_page'):
                return True
            # 用户明确要求：这个页签是纯图形，优先按图形识别。
            icon_point = self._android_activity_tab_by_icon()
            if icon_point is not None:
                self.log_info(self.tr('投屏：图标识别点击活跃行迹页签 {point}').format(
                    point=icon_point))
                # 传帧像素坐标走 click(); click_relative 会再叠校准偏移,
                # 那样会整体偏一个图标宽, 点到旁边的页签。
                self.click(icon_point[0], icon_point[1], after_sleep=1)
            else:
                tab = self.ocr(0.0, 0.0, 1.0, 0.5, match=ANDROID_ACTIVITY_TAB_RE,
                               name='android_activity_tab')
                if tab:
                    self.log_info(self.tr('投屏：OCR 点击活跃行迹页签 {text}').format(
                        text=getattr(tab[0], 'name', '')))
                    self.click(tab[0], after_sleep=1)
                else:
                    finder = getattr(self, 'find_android_book_tab', None)
                    guide = finder('gray_book_quest') if callable(finder) else None
                    if guide is not None:
                        self.log_info(self.tr('投屏：图标模板点击征程页签'))
                        self.click(guide, after_sleep=1)
                    else:
                        self.log_debug(self.tr('投屏：图标/OCR/模板都没找到征程页签'))
            if self.ocr(0.0, 0.0, 1.0, 1.0, match=ANDROID_ACTIVITY_PAGE_RE,
                        name='android_activity_page'):
                return True
            if time.time() >= deadline:
                self.log_warning(self.tr('安卓端未找到「活跃行迹」页签, 活跃度可能识别失败'))
                return False
            self.sleep(0.5)
        # 请注意：如果任务【累计消耗180点结晶波片】已完成，current 也可能为 0，因为翻页后也有可能识别不到已用体力。

    def get_total_daily_points(self):
        """读取当前每日活跃度; 识别不到返回 None 而不是 0.

        云游戏下 OCR 偶尔读不到活跃度数字 (日志里出现过 120 被读成 0), 单次
        失败直接当成 0 会误判成"活跃度未满"并重复消耗体力. 这里换两个区域、
        重试几次, 仍读不到就明确标记未知, 让调用方保守跳过体力任务.
        """
        if self.is_adb():
            return self._android_total_daily_points()
        # 先用上游 3.8.18 的严格读取接口（有效区分有效的 0 与识别失败），
        # 读不到再走下面的宽区域重试；两者都失败才标记未知。
        points = self._read_daily_points()
        if points is not None:
            self.info_set('total daily points', points)
            return points
        regions = [(0.19, 0.8, 0.30, 0.93), (0.15, 0.75, 0.35, 0.95)]
        for _ in range(3):
            for x, y, to_x, to_y in regions:
                points_boxes = self.ocr(x, y, to_x, to_y, match=number_re)
                if not points_boxes:
                    continue
                try:
                    points = int(re.sub(r'\D', '', points_boxes[0].name))
                except (TypeError, ValueError):
                    continue
                if 0 <= points <= 200:
                    self.info_set('total daily points', points)
                    return points
            self.sleep(0.5)

        self._daily_points_unknown = True
        self.info_set('total daily points', self.tr('未识别'))
        self.log_warning(self.tr('无法确认当前活跃度，为避免浪费体力将跳过体力刷取。'))
        return None

    def _android_total_daily_points(self):
        """手游端活跃行迹页: 读当前活跃度点数。

        手游页实测把点数显示成单独一个数字(如 120)，下面是「活跃度」标签和
        20/40/60/80/100 里程碑；只有里程碑格子里才有 x/100 文字。所以先按
        老布局找 x/100，再退回"纯数字 + 离底部'活跃度'标签最近"，用距离
        排除里程碑数字(它们离标签水平方向远得多)。
        """
        regions = [(0.0, 0.05, 1.0, 1.0), (0.0, 0.3, 0.7, 1.0)]
        # 实测布局: 当前活跃度是底部进度条左端的单独数字(如 120), 下面才是
        # 「活跃度」标签; 20/40/60/80/100 里程碑都在更右边。这个窄条里只有当前值,
        # 比"全页找数字再按距离猜"稳, 先走它。
        for _ in range(3):
            boxes = self.ocr(0.10, 0.78, 0.34, 0.96,
                             match=ANDROID_DAILY_POINTS_FREE_RE,
                             name='android_daily_points_bar')
            values = []
            for box in boxes:
                m = ANDROID_DAILY_POINTS_FREE_RE.match(box.name)
                if m and 0 <= int(m.group(1)) <= 200:
                    values.append((int(m.group(1)), box))
            if len(values) == 1:
                points = values[0][0]
                self.info_set('total daily points', points)
                return points
            self.sleep(0.4)
        for _ in range(3):
            for region in regions:
                anchors = self.ocr(*region, match=ANDROID_ACTIVITY_PAGE_RE,
                                   name='android_activity_anchor')
                # 「活跃度」在页面顶部页签和底部标签各出现一次；底部那个才是
                # 点数的标签，顶部页签离里程碑很远，参与选择会选错。
                bottom_anchors = [a for a in anchors if a.y > 0.7 * self.height] or anchors
                boxes = self.ocr(*region, match=ANDROID_DAILY_POINTS_RE,
                                 name='android_daily_points')
                candidates = []
                for box in boxes:
                    m = ANDROID_DAILY_POINTS_RE.search(box.name)
                    if not m:
                        continue
                    points, total = int(m.group(1)), int(m.group(2))
                    if 0 <= points <= total:
                        candidates.append((points, box))
                if not candidates:
                    free = self.ocr(*region, match=ANDROID_DAILY_POINTS_FREE_RE,
                                    name='android_daily_points_free')
                    for box in free:
                        m = ANDROID_DAILY_POINTS_FREE_RE.match(box.name)
                        if not m:
                            continue
                        points = int(m.group(1))
                        if 0 <= points <= 200:
                            candidates.append((points, box))
                if not candidates:
                    continue
                if bottom_anchors:
                    chosen = min(candidates, key=lambda pc: min(
                        (pc[1].x - a.x) ** 2 + (pc[1].y - a.y) ** 2
                        for a in bottom_anchors))
                else:
                    chosen = candidates[0]
                points = chosen[0]
                self.info_set('total daily points', points)
                return points
            self.sleep(0.5)

        self._daily_points_unknown = True
        self.info_set('total daily points', self.tr('未识别'))
        self.log_warning(self.tr('无法确认当前活跃度，为避免浪费体力将跳过体力刷取。'))
        return None

    def _read_daily_points(self):
        """只读取活跃度数字，不包含下方标题与里程碑；识别失败返回 None。"""
        boxes = self.ocr(0.175, 0.82, 0.285, 0.885,
                         match=re.compile(r'^\s*[0-9]{1,3}\s*$'), threshold=0.8)
        if len(boxes) == 1 and re.fullmatch(r'\s*[0-9]{1,3}\s*', boxes[0].name):
            return int(boxes[0].name.strip())
        return None

    def _wait_for_daily_points(self):
        """等待连续两帧一致，用元组保留有效的 0 点。"""
        previous = None

        def read_stable():
            nonlocal previous
            points = self._read_daily_points()
            result = (points,) if points is not None and points == previous else None
            previous = points
            return result

        result = self.wait_until(read_stable, time_out=5, settle_time=0)
        if result is not None:
            self.info_set('total daily points', result[0])
            return result[0]
        return None

    def claim_version_rewards(self):
        self.info_set('current task', 'check version rewards')
        try:
            self.send_key('f1', after_sleep=1.5)
            self.check_event_gifts()
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_warning(f'Skipping event gifts: {e}')
        self.ensure_main(time_out=20)

        # Version launch gifts and maintenance compensation arrive by mail.
        # Move the usual daily mail collection here on enabled runs.
        try:
            self.claim_mail(only_if_new=True)
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_warning(f'Skipping version mail: {e}')
            self.ensure_main(time_out=20)

    def check_event_gifts(self):
        # F1 opens the recommended list. Pages overlap, and claiming a gift
        # can remove its notification without removing the event.
        visited = set()
        for _ in range(3):
            texts = self.ocr(log=False)
            if not self.find_boxes(texts, EVENTS_HEADER, self.box_of_screen(0, 0, 0.3, 0.12)):
                return
            sidebar = self.box_of_screen(0.078, 0.12, 0.21, 0.95)
            for event in self.find_boxes(texts, GIFT_EVENT, sidebar):
                if event.name in visited:
                    continue
                visited.add(event.name)
                self.click(event, after_sleep=1.2)
                if not self.claim_event_gift(event.name):
                    return
            # The red overflow arrow jumps to the next group of notifications.
            arrow = self.box_of_screen(0.135, 0.925, 0.153, 0.945)
            if self.calculate_color_percentage(NOTIFICATION_RED, arrow) < 0.25:
                return
            self.click(arrow, after_sleep=1)

    def claim_event_gift(self, name):
        texts = self.ocr(log=False)
        title = self.box_of_screen(0.5, 0.09, 1, 0.25)
        if not any(b.name == name for b in self.find_boxes(texts, boundary=title)):
            return True
        if self.find_boxes(texts, GIFT_RESTRICTIONS, self.box_of_screen(0.22, 0.1, 1, 0.96)):
            return True
        # A check-in card must have sibling day states. A one-off gift has a
        # standalone claim button at the bottom. Never follow previews or links.
        cards = self.box_of_screen(0.5, 0.3, 1, 0.86)
        targets = self.find_boxes(texts, CLAIM_CARD, cards)
        if len(targets) > 1:
            grid = self._check_in_days(name, texts)
            if grid:
                return self._claim_check_in_days(name, grid)
        if not self.find_boxes(texts, CHECK_IN_STATE, cards):
            targets = self.find_boxes(texts, CLAIM_GIFT, self.box_of_screen(0.74, 0.87, 0.98, 0.96))
        if len(targets) != 1:
            return True
        return self._claim_one_gift(name, targets[0])

    def _claim_one_gift(self, name, button):
        self.log_info(f'Claiming event gift: {name}')
        self.click(button, after_sleep=1.5)
        if not self.ocr(0.3, 0.15, 0.7, 0.35, match=REWARD_POPUP, log=False):
            # Stop on an unexpected dialog. Returning to the world will cancel it.
            return False
        self.back(after_sleep=1)
        return True

    def _check_in_days(self, name, texts):
        # Require a complete, numbered CN seven-day grid. The last card spans two columns.
        if not self.find_boxes(texts, EVENTS_HEADER, self.box_of_screen(0, 0, 0.3, 0.12)):
            return
        if len(self.find_boxes(texts, name, self.box_of_screen(0.5, 0.09, 1, 0.25))) != 1:
            return
        if self.find_boxes(texts, GIFT_RESTRICTIONS, self.box_of_screen(0.22, 0.1, 1, 0.96)):
            return
        panel = self.box_of_screen(0.5, 0.3, 1, 0.86)
        labels = self.find_boxes(texts, re.compile(r'^(?:可领取|已领取|待签到)$'), panel)
        digits = self.find_boxes(texts, re.compile(r'^0[1-7]$'), panel)
        if len(labels) != 7 or len(digits) != 7 or self.find_boxes(texts, REWARD_POPUP):
            return
        if self.find_boxes(texts, re.compile('补签|支付|确认|奖励预览'), self.box_of_screen(0.22, 0.1, 1, 0.96)):
            return

        # Match each day to its own label, independent of OCR traversal order.
        def at(box, x, y):
            bx, by = box.center()
            return (box.confidence >= 0.93 and abs(bx / self.width - x) < 0.025
                    and abs(by / self.height - y) < 0.025)

        result = []
        for day in range(7):
            row, col = divmod(day, 4)
            x = 0.568 + col * 0.1094
            number = [b.name for b in digits if at(b, x, 0.346 + row * 0.272)]
            label = [b for b in labels if at(b, x + (0.081 if day == 6 else 0.027), 0.544 + row * 0.272)]
            if number != [f'{day + 1:02}'] or len(label) != 1:
                return
            if result and result[-1].name == '待签到' and label[0].name != '待签到':
                return
            result.append(label[0])
        return result

    def _claim_check_in_days(self, name, grid):
        expected = [box.name for box in grid]
        # One claim per observed day. Never proceed from a stale button or changed page.
        while '可领取' in expected:
            self.next_frame()
            grid = self._check_in_days(name, self.ocr(log=False))
            if not grid or [box.name for box in grid] != expected:
                return False
            day = expected.index('可领取')
            if not self._claim_one_gift(name, grid[day]):
                return False
            expected[day] = '已领取'
            grid = self._check_in_days(name, self.ocr(log=False))
            if not grid or [box.name for box in grid] != expected:
                return False
        return True

    def claim_daily(self):
        self.info_set('current task', 'claim daily')
        self.openF2Book('gray_book_quest')
        touch = getattr(self, 'touch', None)
        if touch is not None and getattr(touch, 'is_phone_mirror', False) is True:
            # 手游指南书不是 PC 布局：0.885/0.250 与 0.930/0.882 都会点在内容区。
            # 而且 openF2Book 打开的是「素材获取」首页, 领取按钮只在「活跃行迹」页,
            # 所以先切到活跃行迹页, 再按「领取 / 全部领取」文字定位。
            self._android_open_activity_trace()
            clicked = 0
            for _ in range(4):
                if not self._phone_ocr_click(CLAIM_TEXT_RE, after_sleep=0.8,
                                             name='daily_reward_claim',
                                             exclude=CLAIMED_TEXT_RE):
                    break
                clicked += 1
            self.log_info(self.tr('投屏：每日奖励 OCR 领取 {count} 次').format(count=clicked))
            # 领完奖励还停在指南书里；用户校准的返回键可能落在指南书图标上，
            # 直接点面板右上角的 X 才关得掉。
            touch.close_panel(after_sleep=1)
            self.ensure_main(time_out=10)
            return
        if not self.find_one('boss_proceed', box=self.box_of_screen(0.803, 0.189, 0.960, 0.312)):
            self.log_info(self.tr('no_boss_proceed, click claim'))
            # Click [Guidebook] in [Terminal] interface
            self.click(0.885, 0.250, after_sleep=2)
        self.log_info(self.tr('claim daily reward via  coordinate'))
        self.click(0.930, 0.882, after_sleep=1)
        self.ensure_main(time_out=10)

    # claim_mail 不再 override: v4.0.1 的 BaseWWTask.claim_mail(only_if_new)
    # 已含信封/时钟判定与红点判断, 投屏跳过逻辑也在其中(以 is_adb 分流)。


from ok import run_task
from config import config

if __name__ == "__main__":
    run_task(config, task=DailyTask, debug=True)
