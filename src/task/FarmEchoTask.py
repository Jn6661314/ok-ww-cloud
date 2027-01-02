import re
import cv2
import time

import numpy as np

from ok import Logger, TaskDisabledException, WaitFailedException, color_range_to_bound
from src.challenge_entry import (
    ChallengeEntryStuck,
    ensure_team_page,
    find_solo_button,
    stuck_message,
    team_page_visible,
)
from src.task.BaseCombatTask import BaseCombatTask, CharDeadException, CharRevivedException, white_color
from src.task import boss_picker
from src.task.BaseWWTask import (
    BOOK_SINGLE_CHALLENGE_TEXTS,
    BOOK_SINGLE_SEARCH_BOX,
    FIELD_BOSS_COUNT,
    RECHALLENGE_TEXT,
    TEAM_SCREEN_FEATURES,
)
from src.task.WWOneTimeTask import WWOneTimeTask
from ok import find_boxes_by_name
from src.combat.lock_settings import apply_lock_settings
from src.combat.CombatCheck import BOSS_NAME_OCR_BOX, BOSS_NAME_OCR_MIN_CHARS, ocr_text_chars
from src.task.task_icons import task_icon

logger = Logger.get_logger(__name__)
DIRECT_REALM = object()
DIRECT_WORLD = object()

# ---------------------------------------------------------------------------
# #1992 快速流程 + 失误判断 (只取有界、可回退的部分)
# ---------------------------------------------------------------------------
# 等首领名字条 / 战斗判据出现的上限(秒)。名字条一出就能进战, 不用干等固定秒数;
# 读不到名字条(纯白字被花背景吃掉)时到头会自动回退原来的 wait_combat_time 兜底。
BOSS_APPEAR_TIMEOUT = 20
BOSS_APPEAR_POLL_INTERVAL = 1.0
# 点「重新挑战」后多久复查一次按钮还在不在(秒)。
RECHALLENGE_CHECK_INTERVAL = 0.8
# 每组重试次数(同一次状态里按钮一直挂着就补点), 以及最多容错几组。
RECHALLENGE_RETRIES_PER_GROUP = 2
RECHALLENGE_MAX_FAILED_GROUPS = 3
# 连续确认几次「按钮已消失」才算点击生效(云游戏单帧抖动/转场黑屏会误判消失)。
RECHALLENGE_VANISH_CONFIRMS = 2


class RealmRestartError(WaitFailedException):
    """未验证的重进本必须绕过通用弹窗/传送恢复，直接停掉避免无限循环 (#1649)。

    与官方 v3.8.35 对齐：进本后网络重连、"重新挑战"按钮延迟出现等场景，
    旧逻辑会 esc + 关双按钮弹窗，但认不出的双按钮弹窗会被当成领奖弹窗关掉，
    重进后又弹，陷入无限循环。这里改为显式识别重挑战状态，验证失败就停。
    """

    # 重挑战有没有进本没确认时不能重启浏览器：重启会把上下文丢掉，等于把「未确认」当「没进本」重来。
    no_cloud_restart = True

# ---------------------------------------------------------------------------
# 手机投屏兼容（NectarLink 真机投屏）
# ---------------------------------------------------------------------------
# 手游的画面/UI 布局与 PC 客户端不同，且手机端不认键盘事件（send_key('m')、
# 鼠标中键都是白按）。下列常量是投屏下的兜底触点比例（相对归一化帧 0..1）：
#   - 小地图：左上角圆形雷达，点它打开大地图（替代 PC 的 M 键）。
#     2026-12-15 实机标定：显示 1404x819 图上的 (150,168) → 画面区 (0.103,0.141)。
#   - 其余 PC 硬编码按钮一律先走模板（gray_button_challenge / gray_start_battle），
#     认不出才回退老坐标，避免投屏下点在错误位置。
# 这些坐标若与实际机型有偏差，应在「校准键位」里补一个 map 键覆盖。
PHONE_MIRROR_MINIMAP_CLICK = (0.103, 0.141)
#   - 大地图右侧的「缩小」按钮。手游地图会记住上次的缩放级别，放大状态里往往
#     看不到任何首领图标；逐级缩小后再找，避免误点「自定义标记」等其它图标。
#     2026-12-15 实机标定：2560x1494 客户区的 (2379,960) → 画面区 (0.933,0.685)。
PHONE_MIRROR_MAP_ZOOM_OUT_CLICK = (0.933, 0.685)
PHONE_MIRROR_MAP_ZOOM_RETRIES = 4
# 投屏下 find_echos(YOLO) 命中后隔这么久复检一次, 防技能特效/闪光单帧误报脱战。
PHONE_ECHO_CONFIRM_DELAY = 0.6

# 投屏地图上的首领徽章 = 白色描边 + 暗色内芯 + 白色怪物剪影。
# 实机 2026-12-15 抓帧：无音区是六边形徽章(46x52)，凝滞虚影是菱形(48x47)，
# 传送锚点/声骸图标整体亮白或金色，靠"内芯暗"这一条就能分开；
# 三个亮白图标的 dark 占比实测 0.00，两个首领徽章是 0.39 / 0.30。
PHONE_BOSS_ICON_SEARCH_BOX = (0.12, 0.10, 0.95, 0.80)
PHONE_BOSS_ICON_MIN_SIZE = 26
PHONE_BOSS_ICON_MAX_SIZE = 95
PHONE_BOSS_ICON_DARK_MIN = 0.22
PHONE_BOSS_ICON_WHITE_MIN = 0.10
PHONE_BOSS_ICON_WHITE_MAX = 0.62
PHONE_BOSS_ICON_FILL_MIN = 0.45


class FarmEchoTask(WWOneTimeTask, BaseCombatTask):
    owns_switch_healer_config = True

    PHONE_BOSS_ICON_SEARCH_BOX = PHONE_BOSS_ICON_SEARCH_BOX
    PHONE_BOSS_ICON_MIN_SIZE = PHONE_BOSS_ICON_MIN_SIZE
    PHONE_BOSS_ICON_MAX_SIZE = PHONE_BOSS_ICON_MAX_SIZE
    PHONE_BOSS_ICON_DARK_MIN = PHONE_BOSS_ICON_DARK_MIN
    PHONE_BOSS_ICON_WHITE_MIN = PHONE_BOSS_ICON_WHITE_MIN
    PHONE_BOSS_ICON_WHITE_MAX = PHONE_BOSS_ICON_WHITE_MAX
    PHONE_BOSS_ICON_FILL_MIN = PHONE_BOSS_ICON_FILL_MIN

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.description = "Click Start after Entering Dungeon or Teleporting to The Boss"
        self.name = "🌀 Farm 4C Echo in Dungeon/World"
        self.icon = task_icon('boss')
        self.group_name = 'Daily Activities'
        self.group_icon = task_icon('category-daily')
        self.default_config.update({
            'Teleport to Boss': 'No',
            'Boss Level': "80",
            'Boss': 'Other',
            'Repeat Farm Count': 10000,
            'Combat Wait Time': 0,
            'Echo Pickup Method': 'Walk',
            'Skip Echo Absorb': False,
            'Use Liberation': True,
            'Switch to Healer before and after Combat': True,
            'Which Weekly Boss to Teleport': 1,
            'Which Boss Challenge to Teleport': 1,
            **dict.fromkeys(boss_picker.IDS.values(), 0),  # 0 keeps selection by number.
            'Which Special Nightmare to Teleport': 1,
            'Cloud Error Restarts': '0',
        })
        self.config_description.update({
            'Boss': 'Select boss profile (includes Combat Wait Time)',
            'Teleport to Boss': 'Teleport to Boss in F2 Menu',
            'Boss Level': "Choose the Lowest that Drop a Echo",
            'Combat Wait Time': 'Wait time before each combat (seconds), overrides Boss profile if set',
            'Use Liberation': 'Do not use Liberation to Save Time',
            'Skip Echo Absorb': 'Do not absorb the dropped echoes while farming 4C. '
                                'The round ends without pickup: no walking around, '
                                'no 「吸收」 click, only the camera is centered again. '
                                'Useful when the echo bag is full or you only want the kill.',
            'Switch to Healer before and after Combat': 'Better Chance to Keep Character Alive',
            'Which Weekly Boss to Teleport': 'From Top to Bottom, Starting with 1',
            'Which Boss Challenge to Teleport': 'From Top to Bottom, Starting with 1',
            'Which Special Nightmare to Teleport': 'From Top to Bottom, Starting with 1',
            'Cloud Error Restarts': 'Cloud game only: how many times the browser may restart after a freeze, '
                                    'a disconnect or a screen that keeps timing out, before the task stops. '
                                    '0 keeps the old behaviour (no restart). Entering the cloud game again can '
                                    'queue or use play time, so this is off by default.',
        })
        self.find_echo_method = ['Yolo', 'Run in Circle', 'Walk']
        self.config_type['Teleport to Boss'] = {'type': "drop_down",
                                                'options': ['No', 'Weekly Challenge',
                                                            'Boss Challenge', 'Special Nightmare'],
                                                'sub_configs': {
                                                    'Weekly Challenge': ['Which Weekly Boss to Teleport', 'Boss Level'],
                                                    'Boss Challenge': ['Which Boss Challenge to Teleport',
                                                                       'Boss Level'],
                                                    'Special Nightmare': ['Which Special Nightmare to Teleport',
                                                                          'Boss Level'],
                                                }}
        self.config_type['Boss Level'] = {'type': "drop_down", 'options': ['50', '60', '70', '80', '90'], }
        self.config_type['Echo Pickup Method'] = {'type': "drop_down", 'options': self.find_echo_method}
        self.config_type['Cloud Error Restarts'] = {'type': "drop_down", 'options': ['0', '1', '3', '5']}
        self.boss_list = ['Other', 'Hyvatia', 'Fallacy of No Return', 'Sentry Construct', 'Lorelei', 'Lioness of Glory',
                          'Nightmare: Hecate', 'Fenrico', 'Nameless Explorer']
        self.config_type['Boss'] = {'type': "drop_down", 'options': self.boss_list}
        self.combat_end_condition = self.combat_end_condition_echo_found
        self.total_weekly_number = len(boss_picker.NAMES[boss_picker.WEEKLY])
        self.total_boss_number = FIELD_BOSS_COUNT
        # F2 Nightmare Purification list: nightmare nests, then special nightmares
        self.nightmare_structure = [5, 10]
        self.add_exit_after_config()
        self._has_treasure = False
        self._in_realm = False
        self._farm_start_time = time.time()
        self.last_night_change = 0
        self.aim_boss = None
        self.combat_wait_time = 0
        self.set_night = False
        self.bypass_end_wait = False
        self._teleport_walk_result = None
        self._just_entered_boss_realm = False
        self.boss_dict = {
            '伪作的神王': {'name': r'伪作的神王'},
            '异构武装': {'name': r'(异构武装|加尔古耶)', 'set_combat_wait': 5},
            '荣耀狮像': {'name': r'(狮像|亚狮诺索)', 'set_combat_wait': 5},
            '罗蕾莱': {'name': r'(罗蕾莱|夜之女皇)', 'set_night': True},
        }
        self.is_revived = False

    @property
    def skip_echo_absorb(self):
        """配置项「Skip Echo Absorb」：刷 4C 时不自动吸收声骸。

        开启后打完一波只回正视角，不找也不点「吸收」：PC 的 yolo/绕圈/走路拾取、
        投屏的 OCR 找声骸全部跳过，直接进下一轮。字符串值（配置读回来可能是
        字符串）也按真假解析，避免 'False' 被当成真。
        """
        value = self.config.get('Skip Echo Absorb', False)
        if isinstance(value, str):
            return value.strip().lower() in ('1', 'true', 'yes', 'on')
        return bool(value)

    def _is_phone_mirror(self):
        """当前是否为手机投屏设备（真机画面投到本机窗口）。

        只在投屏下启用下面的兼容分支；PC / 云游戏 / MuMu 完全走官方原逻辑。
        """
        try:
            return bool(getattr(getattr(self, 'touch', None), 'is_phone_mirror', False))
        except Exception:
            return False

    def combat_end_condition_echo_found(self):
        """场上出现声骸图标(YOLO) = 这一把打完了。

        手机投屏下多加两道门禁(2026-12-28 run14: BOSS 还剩约 38% 血、顶部名字
        条还挂着, 15:15:51 就判 `end condition reached` 提前脱战, 脚本收工走
        人, 角色留在原地被 BOSS 打死):

        1. 顶部 BOSS 名字条还像字 -> 不算打完(直接读 `_boss_banner_metrics`,
           不受「顶部Boss文字兜底」开关影响);
        2. 单帧命中不算, 隔 PHONE_ECHO_CONFIRM_DELAY 秒再抓一帧仍然有才算 ——
           金色技能特效/掉落闪光一闪就没了, 真掉在地上的声骸会一直亮着。

        PC/云游戏不受影响, 保持官方原判据。
        """
        found = self.find_echos()
        if not found or not self._is_phone_mirror():
            return found
        try:
            if self.boss_banner_is_text(self._boss_banner_metrics()):
                self.log_info('手机投屏: 看到疑似声骸但 BOSS 名字条还在, 不算战斗结束')
                return []
        except Exception as e:
            self.log_debug(f'boss banner metrics failed: {e}')
        self.sleep(PHONE_ECHO_CONFIRM_DELAY)
        self.next_frame()
        again = self.find_echos()
        if not again:
            self.log_info('手机投屏: 上一帧疑似声骸是特效误报(复检已消失), 继续战斗')
            return []
        return again

    def open_map(self):
        """打开大地图。PC/云游戏用 M 键（原逻辑）；手机投屏点左上角小地图。

        手游收不到 M 键的键盘事件，必须点小地图图标。点的位置用比例坐标，
        与分辨率/黑边无关（和 touch_mode 的图标坐标同一套基准）。
        """
        if not self._is_phone_mirror():
            self.send_key('m', after_sleep=2)
            return False
        self.log_info(self.tr('投屏：点左上角小地图打开地图'))
        self.click_relative(*PHONE_MIRROR_MINIMAP_CLICK, after_sleep=2)
        return True

    def _phone_ocr_click(self, texts, box, name):
        """按原脚本的 OCR 入口点按钮；命中就点，不再猜 PC 比例坐标。"""
        boxes = self.ocr(*box, match=list(texts), name=name) or []
        if not boxes:
            return False
        self.click(boxes[0], after_sleep=1, name=name)
        return True

    def _finish_touch_book_target(self):
        """触屏/投屏端点完书页入口后走完：详情页选等级/单人挑战 → 队伍页。"""
        if not getattr(self, '_skip_book_level_select', False) and self.select_book_challenge_level():
            self.log_info(self.tr('投屏：详情页已选等级并点单人挑战'))
        if not self.wait_until(
                lambda: self.ocr_contains(TEAM_SCREEN_TEXTS) or team_page_visible(self),
                time_out=15, settle_time=0.5):
            # 详情页点完「单人挑战」还停在原地（周本高发）：再补点一次。
            if ensure_team_page(self, time_out=8, retries=1, label=self.tr('挑战入口')):
                self.log_info(self.tr('投屏：补点「单人挑战」后已进入队伍界面'))
        if team_page_visible(self) or self.ocr_contains(TEAM_SCREEN_TEXTS):
            self.log_info(self.tr('投屏：已进入队伍界面'))
            return True
        confirm = self.wait_feature(['fast_travel_custom', 'gray_teleport', 'remove_custom'],
                                    time_out=6, raise_if_not_found=False)
        if confirm is not None:
            self.click(confirm, after_sleep=1)
        screen = self.wait_feature(list(TEAM_SCREEN_FEATURES), time_out=20,
                                   settle_time=0.5, raise_if_not_found=False)
        return screen is not None

    def _phone_wait_and_click_start_challenge(self, time_out=8):
        """点完「单人挑战」后，等手机端真正的「开启挑战」按钮并点掉。"""
        if not self._is_phone_mirror():
            return False
        for _ in range(max(1, int(time_out * 2))):
            boxes = self.ocr(0.0, 0.0, 1.0, 1.0,
                             match=re.compile(r'开启挑战|開始挑戰|开始挑战'),
                             name='phone_start_challenge') or []
            if boxes:
                self.click(boxes[-1], after_sleep=2, name='phone_start_challenge')
                return True
            self.sleep(0.5)
        return False

    def click_solo_challenge(self):
        """单人/队伍挑战确认。投屏下先按模板，再按 OCR，绝不点 PC 固定坐标。

        返回是否已经进了队伍页。点完仍停在「单人挑战」详情页时抛
        ``ChallengeEntryStuck``（带 no_cloud_restart）：这种卡点重启浏览器治
        不了，重启后还是同一个详情页，只会变成“一直重启”。
        """
        if self._is_phone_mirror():
            # 已经在队伍页：直接点「开启挑战」。
            if team_page_visible(self) and self._phone_wait_and_click_start_challenge(time_out=3):
                return True
            anchor = self.find_one('gray_button_challenge', threshold=0.7)
            if anchor:
                self.click_box(anchor, after_sleep=2, name='gray_button_challenge')
            else:
                # 固定区域漏按钮时放宽范围再找一次；窄区域认不出「单人挑战」
                # 时 find_solo_button 会退到更宽的框和更宽松的文字。
                anchor = find_solo_button(self, log=self.log_info)
                if anchor is not None:
                    self.click(anchor, after_sleep=1.5, name='phone_solo_challenge')
            if anchor is None:
                if team_page_visible(self):
                    return True
                self.log_warning(self.tr('投屏未找到挑战按钮(OCR)，本次不点击'))
                return False
            self.wait_click_skip_dialog_confirm(time_out=1)
            if not ensure_team_page(self, anchor=anchor, label=self.tr('挑战入口')):
                raise ChallengeEntryStuck(stuck_message(self, label=self.tr('挑战入口')))
            # 手机端点完「单人挑战」还会进队伍页，必须再点一次「开启挑战」。
            self._phone_wait_and_click_start_challenge()
            return True
        self.click(0.880, 0.911, after_sleep=2)
        # 结晶波片(含备用)不足时, 进队伍界面前会弹「无法获取奖励, 是否继续进入」;
        # 勾选本次登录不再提示并确认, 刷声骸不需要领奖励. 弹窗点击后立即出现, 不弹时只多等 1 秒
        self.wait_click_skip_dialog_confirm(time_out=1)
        return True

    def click_realm_confirm(self):
        """进本最终确认（原 click(0.908,0.919)）。投屏下优先 gray_start_battle 模板。"""
        if self._is_phone_mirror():
            hit = self.find_one('gray_start_battle', threshold=0.7)
            if hit:
                self.click_box(hit, after_sleep=5, name='gray_start_battle')
                return
            if self._phone_ocr_click(
                    (re.compile(r'开始挑战|开启挑战|进入挑战|确定|确认|挑战'),),
                    (0.50, 0.70, 1.0, 1.0), 'phone_realm_confirm'):
                return
            self.log_warning(self.tr('投屏未找到开始战斗按钮(OCR)，本次不点击'))
            return
        self.click(0.908, 0.919, after_sleep=5)

    def on_combat_check(self):
        if not self._in_realm:
            self.incr_drop(self.pick_f(handle_claim=True))
        self.in_realm_check(20)
        return True

    def _unbuffed_non_main_target(self, current_char, candidates):
        # 刷声骸以主C输出为主：奶没带变奏时不去切另一个没增益的奶，直接回主C
        if current_char.is_healer:
            candidates = [char for char in candidates if not char.is_healer]
        return super()._unbuffed_non_main_target(current_char, candidates)

    def revive_action(self):
        if self._in_realm and self._is_phone_mirror():
            # 投屏副本里死了: PC 那套「搜无冠者 -> 地图找最近传送点」全不生效
            # (搜索框/图标都是 PC 布局)。按玩家在手游里的做法来:
            # 关掉复活弹窗 -> 退本回到大世界(入口就在信标附近, 自动回血) ->
            # 由 do_run 重新传送进本。返回 False 让上层走「重新传送」分支,
            # 而不是把这次当成"已经原地复活、直接继续打"。
            try:
                self.close_revive_popup()
                self.ensure_main(time_out=120)
                self.realm_entry_at_heal_point = True
                self.log_info('手机投屏: 角色阵亡, 已退出副本回信标, 准备重新传送')
            except TaskDisabledException:
                raise
            except Exception as error:
                logger.error('phone mirror revive in realm failed', error)
            return False
        if self._in_realm:
            # 副本内只有开启传送才能回到 boss，此时先退本回血，由 do_run 重新传送
            if not self.teleport_to_boss_enabled():
                return False
            return super().revive_action()
        if self._is_phone_mirror():
            # 手游的 teleport_to_heal() 靠 M 键 + PC 传送点模板，投屏下全不生效。
            # 复用已验证的投屏传送链路：关复活弹窗 → 点小地图 → 首领传送回血。
            try:
                self.close_revive_popup()
                self.open_map()
                if self._phone_teleport_to_boss():
                    self.is_revived = True
                    return True
            except TaskDisabledException:
                raise
            except Exception as error:
                logger.error('phone mirror revive failed', error)
            return False
        try:
            self.close_revive_popup()
            self.teleport_to_heal()
            self.run_until(lambda: False, 's', 1, running=True)
            self.teleport_to_nearest_boss()
            self.sleep(0.5)
            self.run_until(lambda: self.in_combat() or self.find_treasure_icon(), 'w', time_out=12, running=True,
                           target=True)
            self.execute_treasure_hunt()
        except TaskDisabledException:
            raise
        except Exception as error:
            logger.error('Open-world boss recovery failed', error)
            return False
        self.is_revived = True
        return True

    def run(self, retries=3):
        """刷 4C 入口。

        云鸣潮(浏览器)且「Teleport to Boss」不为 No 时，交给云游戏恢复链：识别超时、
        页面卡死、断线这类异常会重启浏览器、重新进入游戏、按配置传送回 Boss 再重刷。
        不传送（自己走进副本）时重启后必须人工介入，反而更糟，所以保持原来的弹窗重试。
        """
        if self.cloud_auto_restart_enabled():
            from src.cloud_recovery import run_with_cloud_recovery
            self.log_info('云鸣潮: 出错将自动重启浏览器并传送回首领继续刷')
            return run_with_cloud_recovery(self, lambda: self.farm_once(retries),
                                           name=getattr(self, 'name', None))
        return self.farm_once(retries)

    def cloud_auto_restart_enabled(self):
        """是否启用云游戏异常自动重启：必须是浏览器云游戏，且开了传送。

        传送关掉时重启浏览器会退回大世界，还得用户手动跑图进本，不如沿用原有
        「领奖/月卡/断线」轻量重试。
        """
        try:
            if not self.teleport_to_boss_enabled():
                return False
            return bool(self.is_browser())
        except Exception as error:  # noqa: BLE001 - 判断不出来时按不启用处理
            logger.debug(f'farm 4c cloud restart check failed: {error}')
            return False

    def farm_once(self, retries=3):
        # 一条龙经 run_task_by_class 调用时执行器不会设置 start_time, 每小时声骸数会按 1970 年起算而恒为 0;
        # 领奖/月卡重试会再次进入 run, 已有计数时不重新计时
        if not self.info.get('Echo Count'):
            self.start_time = time.time()
        WWOneTimeTask.run(self)
        self.use_liberation = self.config.get('Use Liberation')
        try:
            return self.do_run()
        except TaskDisabledException as e:
            pass
        except RealmRestartError:
            # 重进本未验证成功，别再当通用弹窗去关（会把未知双按钮当领奖弹窗无限循环）
            raise
        except Exception as e:
            logger.error('farm 4c error, try handle monthly card', e)
            # 有上限: 认不出的双按钮弹窗会被当成领奖弹窗关掉, 重进后又弹, 无限循环 (#1649)
            # 这里重跑 farm_once 而不是 run: 云游戏自动重启由外层恢复链负责一次,
            # 否则两层各自计数、重启次数会相乘。
            if retries > 0 and (self.handle_claim_button() or self.handle_monthly_card()
                                or self.handle_cloud_disconnect()):
                return self.farm_once(retries - 1)
            raise

    def pick_echo_phone_mirror(self, time_out=12.0):
        """投屏端: 自动找掉落的声骸 -> 点「吸收」-> 交给主循环继续刷。

        手游的拾取是屏幕按钮(OCR 认「吸收」, 见 find_f_with_text 的投屏分支),
        不是 PC 那个白框 F。这里在打完一波、面前没可吸的东西时, 沿当前朝向
        往怪倒下的方向小步走, 边走边认「吸收」; 认到就点, 点完再认一次
        (一波会掉多个), 直到超时。绝不盲点固定坐标。
        """
        start = time.time()
        picked = False
        steps = 0
        # 先原地等一拍：击杀动画/掉落提示要先出现，立刻往前走会直接跑过声骸。
        self.sleep(0.6)
        while time.time() - start < time_out:
            # 角色/镜头移动时画面还在滑，先等稳定再 OCR，避免「吸收」文字认歪认丢。
            self.wait_screen_stable(max_wait=0.3)
            if self.find_f_with_text(target_text=self.absorb_echo_text()):
                picked = True
                steps = 0
                self.sleep(0.4)
                continue
            if picked:
                break
            # 小步移动 + 小步横移，避免一直按 W 跑出掉落范围（用户说的“乱跑”）。
            key = 'w' if steps % 3 != 2 else ('a' if steps % 2 else 'd')
            self.send_key(key, down_time=0.12, after_sleep=0.3)
            steps += 1
        if picked:
            self.log_info('手机投屏: 自动找到并吸收了掉落声骸')
        else:
            self.log_debug(f'手机投屏: 走了 {steps} 步没看到「吸收」')
        return picked

    def post_init(self):
        super().post_init()
        try:
            locale = self.executor.locale
            language = locale.name() if hasattr(locale, 'name') else str(locale)
            if language == 'zh_CN' or self.game_lang == 'zh_CN' or any(
                    self.config.get(key) for key in boss_picker.IDS.values()):
                boss_picker.install_ui(self)
        except (ImportError, AttributeError) as exc:
            logger.info(f'Boss portrait editor unavailable: {exc}')

    def _boss_profile(self):
        if self._portrait_target:
            mode, _, name, _ = self._portrait_target
            return boss_picker.PROFILES.get(name, 'Other') if mode == boss_picker.FIELD else 'Other'
        return self.config.get('Boss')

    def _teleport_mode(self):
        if self._portrait_target:
            return self._portrait_target[0]
        return self.config.get('Teleport to Boss', 'No')

    _portrait_target = None

    def do_run(self, max_recovery_retries=3):
        target = boss_picker.selected(self.config)
        if target and self.game_lang != 'zh_CN':
            raise RuntimeError('F2 portrait matching requires a Simplified Chinese game client')
        self._portrait_target = target
        try:
            self.aim_boss = None
            return self._farm_rounds(max_recovery_retries)
        finally:
            self._portrait_target = None

    def _farm_rounds(self, max_recovery_retries):
        count = 0
        recovery_retries = 0
        self.realm_entry_at_heal_point = False
        self._in_realm = self.in_realm()
        self.manage_boss_parameters()
        self.log_info(self.tr('in_realm: {_in_realm}').format(_in_realm=self._in_realm))
        self._farm_start_time = time.time()
        self._has_treasure = False
        self.is_revived = False
        self.init_parameters()
        if self.teleport_to_boss_enabled():
            self.teleport_to_configured_boss_and_prepare()
        while count < self.config.get("Repeat Farm Count", 0):
            round_start_count = count
            try:
                self.in_realm_check(60)
                self.log_debug(f'start farming {count} {self._in_realm}')
                if not self.is_revived:
                    self.manage_boss_interactions()
                else:
                    self.is_revived = False
                if self._just_entered_boss_realm:
                    self._just_entered_boss_realm = False
                elif not self.in_combat():
                    if self._in_realm and not self.in_world():
                        # 官方 v3.8.35: 用显式重挑战状态识别替换旧的 esc + 关双按钮弹窗，
                        # 避免把未知弹窗当领奖弹窗关掉后无限循环 (#1649)。
                        self.restart_in_realm()
                        self.sleep(0.1)
                    else:
                        if self._has_treasure:
                            self.wait_until(
                                lambda: self.find_treasure_icon() or self.in_combat(
                                    target=True) or self.find_f_with_text(),
                                time_out=5, raise_if_not_found=False)
                        if not self.in_combat():
                            self.log_info(self.tr('not in combat try click restart'))
                            if self.walk_to_treasure_and_restart():
                                self.handle_boss_restart_after_treasure()
                            else:
                                self.scroll_and_click_buttons()

                count += 1
                self.log_info(self.tr('start wait in combat'))
                if not self._in_realm and not self._has_treasure and not self.in_combat():
                    if self._is_phone_mirror() and self.teleport_to_boss_enabled():
                        # 投屏端小地图寻路不可用(地图图标/缩放比例都是 PC 布局),
                        # 之前打完一波就去戳小地图 -> 日志里 "投屏地图没找到首领,
                        # 缩小一级再试 x3 -> 本次跳过传送", 整个循环就断在这一步。
                        # 走 F2 书页重传即可(用户明确要求必须走书)。
                        self.log_debug('手机投屏: 跳过小地图找首领, 直接回书页重传')
                    else:
                        self.go_to_boss_minimap()
                    self.execute_treasure_hunt()

                self.sleep(self.combat_wait_time)
                self.log_info(self.tr('combat_wait_time: {combat_wait_time}').format(combat_wait_time=self.combat_wait_time))
                # #1992 快速流程: 首领名字条/战斗判据一成立就进战, 不用干等固定 5 秒;
                # 名字条读不出来时最多等到 BOSS_APPEAR_TIMEOUT, 返回 False 后照旧用
                # wait_combat_time=5 兜底, 不会把一轮战斗丢掉。
                appeared = self.wait_for_boss_appearance()
                self.combat_once(wait_combat_time=0.1 if appeared else 5, raise_if_not_found=False)

                if self.skip_echo_absorb:
                    # 「刷4C不自动吸收声骸」: 打完只把视角回正, 不找也不点「吸收」。
                    # 投屏那套 OCR 找声骸、PC 那套 yolo/绕圈/走路全部跳过, 直接进下一轮。
                    self.middle_click(after_sleep=0.2)
                    dropped = False
                    logger.info('farm echo: skip echo absorb enabled, no pickup this round')
                elif self.pick_echo():
                    logger.info(f'farm echo on the face')
                    dropped = True
                else:
                    self.middle_click(after_sleep=0.2)
                    if self.config.get('Echo Pickup Method', "Yolo") == "Yolo":
                        dropped = \
                            self.yolo_find_echo(turn=self._in_realm, use_color=False, time_out=self.yolo_time_out,
                                                threshold=self.yolo_threshold)[0]
                        logger.info(f'farm echo yolo find {dropped}')
                    elif self.config.get('Echo Pickup Method', "Yolo") == "Run in Circle":
                        dropped = self.run_in_circle_to_find_echo(circle_count=2)
                        logger.info(f'farm echo walk_circle_find_echo {dropped}')
                    else:
                        dropped = self._walk_for_farm_echo()
                        logger.info(f'farm echo walk_find_echo {dropped}')
                if not dropped and self._is_phone_mirror() and not self.skip_echo_absorb:
                    # 投屏端: PC 那套 yolo/绕圈找人靠模板与鼠标, 手游画面里
                    # 掉落是屏幕按钮触发, 统一走"走两步 -> OCR 认吸收 -> 点"。
                    # 开了「不自动吸收声骸」时这里也要跳过(否则 dropped=False 会掉进这条
                    # 分支, 照样走位 + 认「吸收」并点掉, 开关等于没开)。
                    dropped = self.pick_echo_phone_mirror()
                    logger.info(f'farm echo phone mirror find {dropped}')
                self.incr_drop(dropped)
                if self.should_esc_rechallenge_after_pickup():
                    self.esc_rechallenge_after_pickup()
                if not self.bypass_end_wait:
                    if dropped and not self._has_treasure:
                        self.wait_until(self.in_combat, raise_if_not_found=False, time_out=5)
                    else:
                        self.wait_until(self.in_combat, raise_if_not_found=False, time_out=1)
            except CharRevivedException:
                if not self.is_revived and not self.teleport_to_boss_enabled():
                    raise
                recovery_retries += 1
                if recovery_retries >= max_recovery_retries:
                    self.log_info(self.tr('farm 4c: exceeded recovery retries ({max_recovery_retries}), stop farming').format(max_recovery_retries=max_recovery_retries),
                                  notify=True)
                    return
                count = round_start_count  # 死亡那一轮不计入刷取次数
                if self.is_revived:
                    continue
                self.log_info(self.tr('farm 4c: death recovered, teleport to boss again'))
                self.realm_entry_at_heal_point = True  # 恢复后站在信标上; 走大世界进本时会被重置
                self.teleport_to_configured_boss_and_prepare()
                continue
            except (TaskDisabledException, CharDeadException, RealmRestartError):
                raise
            except Exception as e:
                if self.should_reteleport_after_farm_exception():
                    self.log_error(self.tr('Farm failed after walking into boss combat, teleporting again'), e)
                    self.is_revived = False
                    self.teleport_to_configured_boss_and_prepare()
                    continue
                raise

    def _walk_for_farm_echo(self):
        if self._is_phone_mirror():
            # 手机投屏有自己的轻点一步 → 稳定 → OCR 流程，交给后面那条分支。
            return False
        if not self._in_realm or self._boss_profile() != 'Fenrico':
            return self.walk_find_echo()
        target = self.absorb_echo_text()
        if target is None:
            return self.walk_find_echo()

        deadline = time.monotonic() + 10

        def check():
            if time.monotonic() >= deadline:
                return 'timeout'
            if self.in_combat():
                return 'combat'
            if self.find_f_with_text(target_text=target):
                return 'absorb'

        def wait(seconds):
            # A zero timeout means the framework default, not an immediate return.
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return 'timeout'
            return self.wait_until(check, time_out=min(seconds, remaining), settle_time=0)

        # do_run has already checked for a nearby echo and centered the camera.
        for key, seconds in (('w', 7), ('s', 2)):
            state = check()
            if not state and time.monotonic() < deadline:
                logger.info(f'Fenrico: searching for Absorb, {key} for up to {seconds}s')
                if self._is_phone_mirror():
                    # 投屏/云游戏按住方向键跑时画面一直在动，OCR 认不出「吸收」。
                    # 改成轻点一步 -> 停下等稳定 -> OCR，再走下一步。
                    while time.monotonic() < deadline:
                        self.send_key(key, down_time=0.18, after_sleep=0.25)
                        self.wait_screen_stable(max_wait=0.25)
                        state = check()
                        if state:
                            break
                else:
                    self.send_key_down(key)
                    try:
                        state = wait(seconds)
                    finally:
                        try:
                            self.send_key_up(key)
                        except TaskDisabledException:
                            # The normal key-up path checks cancellation before sending.
                            self.executor.interaction.send_key_up(key)
                            raise
            # Recheck after releasing the key, including at the end of each leg.
            if state not in ('combat', 'timeout'):
                state = wait(.5)
            if state == 'combat':
                logger.info('Fenrico: back in combat, stop searching')
                return False
            if state == 'timeout' or time.monotonic() >= deadline:
                break
            if state == 'absorb':
                self.send_key('f')
                if not self.handle_claim_button():
                    return True
        logger.info('Fenrico: no Echo collected within the search window')
        return False

    def realm_restart_state(self, *, allow_realm=True):
        """识别重进本时的画面状态，供 restart_in_realm 驱动。

        与官方 v3.8.35 对齐；手机投屏下 OCR 区域同样是归一化坐标，可复用。
        """
        if self.ocr(0.25, 0.48, 0.75, 0.63, match=re.compile(
                r'重新[连連]接|reconnecting|network error', re.IGNORECASE)):
            return None
        if self.find_one('claim_cancel_button_hcenter_vcenter'):
            # 同一个按钮边缘也会出现在无关的双按钮弹窗上，必须再用 OCR 确认是"重新挑战"。
            buttons = self.ocr(0.22, 0.56, 0.45, 0.70, match=RECHALLENGE_TEXT)
            return buttons[0] if len(buttons) == 1 else None
        if self.in_world():
            return 'world'
        if allow_realm and self.in_realm() and self.in_team()[0]:
            return 'realm'

    def click_rechallenge_and_wait(self, button):
        """点「重新挑战」并确认点击真的生效 (#1992 失误判断)。

        云游戏丢输入很常见: 点了一下按钮还挂着, 旧流程直接 wait_in_team_and_world(120)
        干等两分钟超时。这里每 RECHALLENGE_CHECK_INTERVAL 秒复查一次按钮还在不在:
        - 连续 RECHALLENGE_VANISH_CONFIRMS 次看不到按钮 → 生效, 返回 True;
        - 按钮还在 → 补点(每组 RECHALLENGE_RETRIES_PER_GROUP 次);
        - 连续 RECHALLENGE_MAX_FAILED_GROUPS 组都还在 → 返回 False, 交回调用方
          (restart_in_realm 只记警告继续刷, 不再空等 120 秒)。
        """
        self.click(button, after_sleep=0)
        vanish = 0
        retries = 0
        failed_groups = 0
        while failed_groups < RECHALLENGE_MAX_FAILED_GROUPS:
            self.sleep(RECHALLENGE_CHECK_INTERVAL)
            still = self.realm_restart_state(allow_realm=False)
            box = still if still and not isinstance(still, str) else None
            if box is None:
                vanish += 1
                self.log_info(self.tr('rechallenge click: button gone {vanish}/{total}').format(
                    vanish=vanish, total=RECHALLENGE_VANISH_CONFIRMS))
                if vanish >= RECHALLENGE_VANISH_CONFIRMS:
                    return True
                continue
            vanish = 0
            if retries < RECHALLENGE_RETRIES_PER_GROUP:
                retries += 1
                self.log_info(self.tr('rechallenge click: button still there, retry {retries}/{total}').format(
                    retries=retries, total=RECHALLENGE_RETRIES_PER_GROUP))
                self.click(box, after_sleep=0)
                continue
            failed_groups += 1
            self.log_info(self.tr('rechallenge click: group failed {groups}/{total}').format(
                groups=failed_groups, total=RECHALLENGE_MAX_FAILED_GROUPS))
            if failed_groups >= RECHALLENGE_MAX_FAILED_GROUPS:
                return False
            retries = 0
            self.click(box, after_sleep=0)
        return False

    def restart_in_realm(self):
        """进本后断线/卡住时，显式识别"重新挑战"并重进本；验证失败就停 (#1649)。"""
        state = self.wait_until(self.realm_restart_state, time_out=30)
        for _ in range(2):
            if state != 'realm':
                break
            self.send_key('esc', after_sleep=0.5)
            state = self.wait_until(lambda: self.realm_restart_state(allow_realm=False), time_out=10)
            if not state:
                # 漏看提示或重连后，用新的一帧再查一次。
                state = self.wait_until(self.realm_restart_state, time_out=30)
        if not state or state in ('world', 'realm'):
            raise RealmRestartError(self.tr('Could not verify the Rechallenge button. Stopped.'))
        if not self.click_rechallenge_and_wait(state):
            # #1992: 补点几组都还停在原地, 不再空等 120 秒(以前会误报重进失败);
            # 记警告交回主循环, 下一轮会重新识别状态并再点。
            self.log_warning(self.tr('rechallenge click did not take effect, continue farming'))
            return
        try:
            self.wait_in_team_and_world(time_out=120)
        except WaitFailedException as exc:
            raise RealmRestartError(self.tr('Rechallenge did not finish loading. Stopped.')) from exc

    def should_esc_rechallenge_after_pickup(self):
        """4C 副本打完+拾取完必须走 ESC→重新挑战；F2 梦魇BOSS不需要按。"""
        if self._teleport_mode() == 'Special Nightmare':
            return False
        if getattr(self, 'treat_as_not_in_realm', False):
            return False
        return bool(self._in_realm or self.in_realm())

    def _find_rechallenge_text(self):
        try:
            found = self.ocr_match_with_invert(
                box=self.box_of_screen(0.08, 0.12, 0.95, 0.95, name='esc_rechallenge_area'),
                match=RECHALLENGE_TEXT, name='esc_rechallenge_text') or []
        except TaskDisabledException:
            raise
        except Exception as error:
            self.log_debug(f'rechallenge OCR failed: {error}')
            found = []
        return found[0] if len(found) == 1 else (found[0] if found else None)

    def esc_rechallenge_after_pickup(self):
        """战斗结束+拾取完毕后强制按 ESC 并点「重新挑战」。

        旧流程只在「还在副本里」分支偶尔发 ESC，大卡副本打完经常直接走世界
        分支找不到按钮。这里固定顺序：确认脱战 → ESC → 识别重新挑战 → 点。
        点中并加载回来后置 _just_entered_boss_realm，避免下一轮开头再按一次。
        """
        if not self.should_esc_rechallenge_after_pickup():
            return False
        if self.in_combat():
            self.wait_until(lambda: not self.in_combat(), raise_if_not_found=False, time_out=3)
        if self.in_combat():
            self.log_warning('esc rechallenge skipped: still in combat')
            return False
        box = self._find_rechallenge_text()
        if box is None:
            self.log_info('after pickup: send ESC for rechallenge')
            self.send_key('esc', after_sleep=0.6)
            box = self.wait_until(self._find_rechallenge_text, raise_if_not_found=False, time_out=4)
        if not box:
            # 可能 ESC 打开菜单的动画还没完，再等一次；不要连续按 ESC 把菜单关掉。
            self.sleep(0.4)
            box = self._find_rechallenge_text()
        if not box:
            self.log_warning('after pickup: ESC menu 未识别到重新挑战按钮，留给下一轮状态识别处理')
            return False
        if not self.click_rechallenge_and_wait(box):
            self.log_warning(self.tr('rechallenge click did not take effect, continue farming'))
            return False
        try:
            self.wait_in_team_and_world(time_out=120)
        except WaitFailedException as exc:
            raise RealmRestartError(self.tr('Rechallenge did not finish loading. Stopped.')) from exc
        self._in_realm = True
        self._has_treasure = False
        self._just_entered_boss_realm = True
        self.log_info('after pickup: ESC → 重新挑战 完成')
        return True

    def execute_treasure_hunt(self):
        if not self.in_combat() and self.find_treasure_icon() and self.walk_to_treasure_and_restart():
            self.handle_boss_restart_after_treasure()

    def in_realm_check(self, time_threshold):
        if not self._in_realm and time.time() - self._farm_start_time < time_threshold:
            self._in_realm = self.in_realm()
            if self._in_realm:
                self.init_parameters()
                self.log_info(self.tr('in_realm: {_in_realm}').format(_in_realm=self._in_realm))

    def teleport_to_boss_enabled(self):
        return self._teleport_mode() != 'No'

    def should_reteleport_after_farm_exception(self):
        return self.teleport_to_boss_enabled() and self._teleport_walk_result == 'combat'

    def teleport_to_configured_boss_and_prepare(self):
        self._teleport_walk_result = None
        try:
            is_team = self.teleport_to_configured_boss()
            if is_team:
                walk_result = 'realm'
                self._just_entered_boss_realm = True
            else:
                walk_result = self.walk_after_boss_teleport()
        except Exception as e:
            raise RuntimeError(self.tr('Teleport to boss failed')) from e

        self._teleport_walk_result = walk_result
        self._has_treasure = False
        if walk_result == 'combat':
            self._in_realm = False
            self.treat_as_not_in_realm = True
        elif walk_result == 'realm':
            self._in_realm = True
            self.treat_as_not_in_realm = False
        else:
            raise RuntimeError(self.tr('Teleport to boss failed'))
        self.init_parameters()
        self.log_info(self.tr('teleport_to_boss prepared as {walk_result}').format(walk_result=walk_result))

    def _early_travel_confirm(self):
        if not self.find_one('claim_cancel_button_hcenter_vcenter'):
            return None
        message = ''.join(b.name for b in self.ocr(0.286, 0.438, 0.714, 0.527))
        if re.sub(r'[\s,，?？]', '', message) != '提前到达目标位置可能影响剧情体验是否确认前往':
            return None
        left = self.ocr(0.23, 0.59, 0.45, 0.67)
        right = self.ocr(0.55, 0.59, 0.77, 0.67)
        if len(left) == len(right) == 1 and left[0].name.strip() == '取消' and right[0].name.strip() == '确认':
            return right[0]

    def _on_book_detail_page(self):
        """OCR 判断当前是否停在「推荐等级 / 单人挑战」详情页。"""
        try:
            if self.book_level_boxes():
                return True
        except Exception:
            pass
        try:
            return self.find_book_text(BOOK_SINGLE_CHALLENGE_TEXTS,
                                       box=BOOK_SINGLE_SEARCH_BOX) is not None
        except Exception:
            return False

    def _wait_book_destination_with_detail(self, serial_number, structure):
        """点击书页入口后：地图/队伍/详情页三选一，详情页用 OCR 选等级进队。"""
        features = ['fast_travel_custom', 'gray_teleport', 'remove_custom', *TEAM_SCREEN_FEATURES]
        start = time.time()
        last_detail_check = 0.0
        while time.time() - start < 15:
            if self._early_travel_confirm():
                self.next_frame()
                button = self._early_travel_confirm()
                if button:
                    self.click(button, after_sleep=0.6)
                start = time.time()
                continue
            feature = self.find_one(features)
            if feature:
                return feature.name in TEAM_SCREEN_FEATURES
            if time.time() - last_detail_check >= 1.0:
                last_detail_check = time.time()
                if self._on_book_detail_page():
                    self.log_info(self.tr('识别到等级详情页，按 OCR 选择等级并进入挑战'))
                    self.select_book_challenge_level()
                    self.wait_click_skip_dialog_confirm(time_out=1)
                    if self.wait_until(
                            lambda: self.ocr_contains(TEAM_SCREEN_TEXTS) or team_page_visible(self),
                            time_out=15, settle_time=0.5, raise_if_not_found=False):
                        if not team_page_visible(self):
                            ensure_team_page(self, time_out=8, retries=1,
                                             label=self.tr('挑战入口'))
                        self.log_info(self.tr('已进入队伍界面'))
                        return True
                    if ensure_team_page(self, time_out=8, retries=1, label=self.tr('挑战入口')):
                        return True
            self.sleep(0.5)
        raise WaitFailedException(self.tr('未能进入队伍/地图界面'))

    def _wait_book_destination(self, serial_number, structure):
        mode = self._teleport_mode()
        if structure or mode not in ('Weekly Challenge', 'Boss Challenge'):
            return super()._wait_book_destination(serial_number, structure)
        if serial_number != 1:
            return self._wait_book_destination_with_detail(serial_number, structure)

        # The first Boss Challenge can load straight into the arena,
        # skipping both the map and the team selection screen.
        direct = mode == 'Boss Challenge'
        features = ['fast_travel_custom', 'gray_teleport', 'remove_custom', *TEAM_SCREEN_FEATURES]

        def destination(check_story):
            if check_story and self._early_travel_confirm():
                return 'story'
            feature = self.find_one(features)
            if feature:
                return feature.name
            if direct and self.in_team()[0]:
                if self.in_realm():
                    return DIRECT_REALM
                if self.in_world():
                    return DIRECT_WORLD

        def wait(check_story):
            return self.wait_until(lambda: destination(check_story), time_out=120 if direct else 10,
                                   settle_time=0.5, raise_if_not_found=True)

        state = wait(check_story=True)
        if state == 'story':
            self.next_frame()
            button = self._early_travel_confirm()
            if button:
                self.click(button, after_sleep=0.6)
            state = wait(check_story=False)
        if state is DIRECT_REALM or state is DIRECT_WORLD:
            return state
        return state in TEAM_SCREEN_FEATURES

    def _open_portrait_tab(self, feature):
        # The tabs stay anchored to the top even below mid-height on 16:10.
        if self.width / self.height >= 16/9 - .01:
            return self.open_boss_book(feature)
        self.sleep(.4)
        scale = self.width / 1920
        y = 658 if feature == 'zhange' else 529
        self.click(round(460 * scale), round(y * scale), name=feature, after_sleep=2)

    def teleport_to_configured_boss(self):
        teleport_to_boss = self._teleport_mode()
        self.ensure_main(time_out=180)
        # 注意: 手机投屏也必须走索拉指南(F2)书页 —— 大地图上的首领图标只能
        # 传到附近信标, 到不了真正的刷取点(用户实机确认 2026-12-15)。所以这里
        # 保持书页流程, 投屏差异只体现在"书怎么打开/页签怎么点"上
        # (见 BaseWWTask.open_touch_book / wait_book 的触屏分支)。
        structure = None
        if teleport_to_boss == 'Weekly Challenge':
            feature = 'zhange'
            serial_number = self.config.get('Which Weekly Boss to Teleport', 1)
            total_number = self.total_weekly_number
        elif teleport_to_boss == 'Boss Challenge':
            feature = 'qiangdi'
            serial_number = self.config.get('Which Boss Challenge to Teleport', 1)
            total_number = self.total_boss_number
        elif teleport_to_boss == 'Special Nightmare':
            feature = 'mengyan'
            serial_number = self.config.get('Which Special Nightmare to Teleport', 1)
            structure = self.nightmare_structure
            total_number = sum(structure)
        else:
            raise RuntimeError(self.tr('Unknown Teleport to Boss config: {teleport_to_boss}').format(teleport_to_boss=teleport_to_boss))

        label = self._portrait_target[2] if self._portrait_target else serial_number
        self.info_set('Teleport to Boss', f'{teleport_to_boss} {label}')
        # 特殊梦魇(大世界 4C)点「直接挑战」直接进队伍界面, 没有推荐等级详情页,
        # 让 click_on_book_target 跳过等级选择, 别白等 12 秒超时。
        self._skip_book_level_select = teleport_to_boss == 'Special Nightmare'
        self._book_challenge_level_selected = False
        self.openF2Book('gray_book_boss')
        # special nightmares are listed after the nightmare nests
        book_serial = serial_number + sum(structure[:-1]) if structure else serial_number
        if self._portrait_target:
            mode, code, name, sample = self._portrait_target
            self._open_portrait_tab(feature)
            button = boss_picker.BossRows.select(self, mode, name, sample)
            self.draw_boxes(boxes=button, color='red')
            self.click(button, after_sleep=.8)
            if getattr(getattr(self, 'touch', None), 'is_touch', False):
                is_team = self._finish_touch_book_target()
            else:
                is_team = self._wait_book_destination(code, structure)
        else:
            self.open_boss_book(feature)
            is_team = self.click_on_book_target(book_serial, total_number, structure)
        if is_team is DIRECT_WORLD:
            self.realm_entry_at_heal_point = False
            return False
        if is_team is DIRECT_REALM:
            return True
        if is_team:
            if teleport_to_boss == 'Weekly Challenge' and not getattr(
                    self, '_book_challenge_level_selected', False):
                # 只有没有详情页的入口才在这里补选等级/单人挑战；详情页里
                # select_book_challenge_level() 已经按配置选过并点过了，
                # 再点一次会把流程推回上一步，表现为“不会开启挑战”。
                self.click_configured_boss_level()
                self.click_solo_challenge()
            self.click_team_challenge()
            if self._is_phone_mirror():
                # 兜底：队伍页最后由 OCR 再确认一次「开启挑战」，确保真的进本。
                self._phone_wait_and_click_start_challenge(time_out=3)
        else:
            self.realm_entry_at_heal_point = False  # 传送到 boss 附近再走进本, 退本不会回到信标
            self.wait_click_travel()
        self.wait_in_team_and_world(time_out=120)
        self.sleep(2)
        return is_team

    def walk_after_boss_teleport(self):
        self.log_info(self.tr('walk after boss teleport until combat or F'))
        result = self.walk_until_f_or_combat(time_out=20)
        if result == 'combat':
            return 'combat'
        if result == 'f':
            self.enter_configured_boss_realm_from_f()
            return 'realm'
        raise RuntimeError(self.tr('Teleport to boss failed'))

    def walk_until_f_or_combat(self, direction='w', time_out=20):
        if self.wait_until(lambda: self.in_combat(target=True) or self.in_combat() or self.find_f_with_text(),
                           time_out=1.5, raise_if_not_found=False):
            if self.in_combat(target=True) or self.in_combat():
                return 'combat'
            return 'f'

        self.middle_click(after_sleep=0.2)
        self.send_key_down(direction)
        self.sleep(0.1)
        self.mouse_down(key='right')
        start = time.time()
        try:
            while time.time() - start < time_out:
                if self.in_combat(target=True) or self.in_combat():
                    return 'combat'
                if self.find_f_with_text():
                    return 'f'
                self.middle_click(interval=0.5)
                self.sleep(0.02)
        finally:
            self.send_key_up(direction)
            self.sleep(0.1)
            self.mouse_up(key='right')
        raise RuntimeError(self.tr('Teleport to boss failed: can not walk to combat or F'))

    def enter_configured_boss_realm_from_f(self):
        if not self.wait_until(self.find_f_with_text, time_out=2, raise_if_not_found=False):
            raise RuntimeError(self.tr('Teleport to boss failed: can not find F before entering realm'))
        self.send_key('f', after_sleep=3)
        self.click_configured_boss_level()
        self.sleep(1)
        self.click_solo_challenge()
        self.click_realm_confirm()
        self.wait_in_team_and_world(time_out=120)
        self._in_realm = True
        self.treat_as_not_in_realm = False
        self._has_treasure = False
        self._just_entered_boss_realm = True
        self.init_parameters()

    def click_configured_boss_level(self):
        boss_level = str(self.config.get('Boss Level', '80'))
        # 只认配置里的等级（80 / 80级 / 推荐等级 80 / Lv.80），不能让画面上的其他数字
        # 或 3000-6000 这类包含数字的文本把等级选择带偏。
        level_re = re.compile(
            r'^\s*(?:(?:推荐)?等级\s*|Lv\.?\s*)?' + re.escape(boss_level)
            + r'\s*(?:级)?\s*$', re.I)
        region = ((0.0, 0.0, 1.0, 1.0) if self._is_phone_mirror()
                  else (0.030, 0.113, 0.323, 0.660))
        level_boxes = self.wait_ocr(*region, match=level_re,
                                    raise_if_not_found=True, time_out=10, settle_time=1)
        if isinstance(level_boxes, list):
            level_box = level_boxes[0] if level_boxes else None
        else:
            level_box = level_boxes
        if not level_box:
            raise RuntimeError(self.tr('Can not find boss level {boss_level}').format(boss_level=boss_level))
        self.click_box(level_box)

    def handle_boss_restart_after_treasure(self):
        self._has_treasure = True
        self.log_info(self.tr('_has_treasure = True'))
        if self.teleport_to_boss_enabled() and self._in_realm:
            self.enter_configured_boss_realm_from_f()
        else:
            self.scroll_and_click_buttons()

    def manage_boss_parameters(self):
        boss = self._boss_profile()
        if boss in ('Sentry Construct', 'Lioness of Glory', 'Fallacy of No Return'):
            self.combat_wait_time = self.config.get("Combat Wait Time", 0) or 5
        elif boss in ('Hyvatia'):
            self.combat_wait_time = self.config.get("Combat Wait Time", 0) or 7
        else:
            self.combat_wait_time = self.config.get("Combat Wait Time", 0)
        if boss in ('Lady of the Sea'):
            self.log_debug('manage_boss_parameters Lady of the Sea')
            self._in_realm = True
        self.bypass_end_wait = boss in ('Fenrico', 'Fallacy of No Return', 'Lady of the Sea',
                                        'Nameless Explorer')
        self.treat_as_not_in_realm = boss in ('Nightmare: Hecate')
        self.log_info(
            self.tr('profile: {boss} {settings}').format(boss=boss, settings={'combat_wait_time': self.combat_wait_time, 'bypass_end_wait': self.bypass_end_wait, 'treat_as_not_in_realm': self.treat_as_not_in_realm})
        )

    def manage_boss_interactions(self):
        if self.in_combat():
            return
        boss = self._boss_profile()
        if boss != 'Other':
            if boss in ('Lorelei'):
                night_elapsed = time.time() - self.last_night_change
                self.log_info(self.tr('Night elapsed: {night_elapsed:.1f}s').format(night_elapsed=night_elapsed))
                if night_elapsed > 660:
                    self.change_time_to_night()
                    self.last_night_change = time.time()
            if boss in ('Fallacy of No Return'):
                if not self.find_f_with_text():
                    self.teleport_to_nearest_boss()
                    self.send_key('d', down_time=0.25, after_sleep=0.5)
                    self.send_key('w', after_sleep=0.5)
                if self.walk_until_f(time_out=20, check_combat=True, running=True):
                    self.scroll_and_click_buttons()
                self.wait_until(self.in_combat, raise_if_not_found=False, time_out=300)
            if boss in ('Fenrico') and not self._in_realm:
                while self.find_f_with_text():
                    self.sleep(1)
                    self.incr_drop(self.pick_echo())
                try:
                    self.teleport_to_nearest_boss()
                    self.sleep(2)
                except Exception:
                    self.log_info(self.tr('Fenrico teleport_to_nearest_boss failed'))
                    self.ensure_main()
                self.run_until(lambda: self.find_treasure_icon() or self.in_combat() or self.find_f_with_text(), 'w',
                               time_out=5, target=True)
                self.execute_treasure_hunt()
                self.wait_until(self.in_combat, raise_if_not_found=False, time_out=300)
            if boss in ('Lady of the Sea'):
                self.log_debug('manage_boss_interactions Lady of the Sea')
                self._in_realm = True
                if not self.in_world():
                    self.log_debug('manage_boss_interactions Lady of the Sea not self.in_world()')
                    self.send_key('esc', after_sleep=0.5)
                    self.wait_click_feature(
                        ['confirm_btn_hcenter_vcenter', 'confirm_btn_highlight_hcenter_vcenter'],
                        relative_x=-1, raise_if_not_found=True,
                        post_action=lambda: self.send_key('esc', after_sleep=1),
                        settle_time=1)
                    self.sleep(2)
                    self.wait_in_team_and_world(time_out=120)
                    self.sleep(2)
                if self.in_world():
                    self.log_debug('manage_boss_interactions Lady of the Sea self.in_world()')
                    self.pick_f()
                    self.sleep(2)
                    self.wait_in_team_and_world(time_out=120)
                    self.sleep(2)
                    self.wait_until(self.in_combat, raise_if_not_found=False, time_out=10)
            if boss == 'Nameless Explorer':
                # 无铭探索者无主动攻击欲望，重新挑战后需主动靠近触发战斗
                self._handle_unnamed_explorer()
            if boss not in self.boss_list:
                logger.warning(f'unknown boss profile {boss}, run as Other')

    def _explorer_state(self, *, after_restart=False):
        if self.in_combat():
            return 'combat'
        if not self.in_team()[0]:
            return None
        # The reward objective can remain visible after the F prompt disappears.
        if self.find_treasure_icon() or self.ocr(
                0, 0.22, 0.30, 0.32, match=re.compile(r'领取奖励|領取獎勵|Claim Rewards?', re.I)):
            return None if after_restart else 'reward'
        if self.is_boss() or self.ocr(
                0.28, 0, 0.72, 0.085,
                match=re.compile(r'无铭探索者|無銘探索者|Nameless Explorer|名もない探索者|이름없는 탐색자', re.I)):
            return 'spawn'

    def _handle_unnamed_explorer(self):
        # The same profile also has an overworld encounter. Keep its map
        # navigation separate from the F2 arena, including during loading.
        if not self._in_realm and self.in_world():
            self._approach_overworld_explorer()
            return
        # Reaching a chest or pressing F does not restart the F2 challenge.
        state = self._explorer_state() or self.wait_until(self._explorer_state, time_out=15)
        if state == 'reward':
            self.restart_in_realm()
            state = self.wait_until(lambda: self._explorer_state(after_restart=True), time_out=30)
        if state == 'combat':
            return
        # This boss can stay passive until approached. Never navigate the
        # overworld map from the arena, even if the approach fails.
        if state != 'spawn' or not self.run_until(self.in_combat, 'w', time_out=8, running=True, target=True):
            raise RealmRestartError(self.tr('boss not found'))

    def _approach_overworld_explorer(self):
        # 尝试走向宝箱图标并点击重新挑战
        if self.find_treasure_icon() or self.find_f_with_text():
            if self.walk_to_treasure_and_restart():
                self._has_treasure = True
            self.scroll_and_click_buttons()
        # 重新挑战后等待1秒让场景加载
        self.sleep(1)
        if not self.in_combat():
            if not self._has_treasure:
                self.teleport_to_nearest_boss()
                self.run_until(lambda: self.in_combat() or self.find_treasure_icon(), 'w', time_out=12, running=True,
                               target=True)
            else:
                # 无铭探索者重新挑战后，boss在前方一段距离处刷新，需主动向前跑靠近触发战斗
                self.run_until(lambda: self.in_combat(), 'w', time_out=8, running=True, target=True)
                if not self.in_combat():
                    # 向前跑仍未触发战斗，回退到小地图导航
                    self.go_to_boss_minimap(time_out=10)
            self.execute_treasure_hunt()
        # 等待进入战斗，无铭探索者可能需要更长时间
        self.wait_until(
            self.in_combat, raise_if_not_found=False, time_out=10
        )

    def init_parameters(self):
        # 云游戏血条会闪断: 「设置→云游戏→聚落/4C 刷声骸」里的重锁超时/次数
        # 对刷 4C 同样生效(以前只有刷聚落认这组配置)。非浏览器端沿用原值。
        apply_lock_settings(self, 3 if self._in_realm else 1.2, 0, tag='farm echo')
        self.switch_char_time_out = 5 if self._in_realm else 3
        self.yolo_threshold = 0.25 if self._in_realm else 0.65
        self.yolo_time_out = 12 if self._in_realm else 4
        # 副本/F2 4C：靠左侧/中间的结束文字脱战，没看到结束文字就继续打到出现；
        # 拾取完再强制 ESC→重新挑战，不再等 5 秒「是否重新进战」的空窗。
        self.combat_wait_end_notice = bool(self._in_realm or self.teleport_to_boss_enabled())
        if self.combat_wait_end_notice:
            self.bypass_end_wait = True

    def go_to_boss_minimap(self, threshold=0.5, time_out=15):
        start_time = time.time()
        current_direction = None
        current_adjust = None
        self.center_camera()
        while time.time() - start_time < time_out:
            self.sleep(0.01)
            if self.in_combat(target=True):
                break
            angle = self.get_mini_map_turn_angle('boss_check_mark_minimap', threshold=threshold, x_offset=-1,
                                                 y_offset=1)
            if angle is None:
                angle = 0
            current_direction, current_adjust, should_continue = self._navigate_based_on_angle(
                angle, current_direction, current_adjust
            )
            if should_continue:
                continue

        self._stop_movement(current_direction)
        if not self.in_combat(target=True):
            self.teleport_to_nearest_boss()
            self.sleep(0.5)
            self.run_until(lambda: self.in_combat() or self.find_treasure_icon(), 'w', time_out=12, running=True,
                           target=True)

    def _phone_player_arrow(self, hsv):
        """地图上玩家黄色箭头的归一化坐标(找不到就当在地图中心)。

        只在画面中部找: 实机(map1.png)全图找会被左上角的任务/事件黄色标记
        骗到, 实测返回 (0.07,0.32) 完全偏掉, 把"离玩家最近的首领"排错。
        大地图打开时玩家基本在地图中心附近, 限位后既能认准箭头也不会跑偏。
        """
        height, width = hsv.shape[:2]
        x1, y1 = int(0.28 * width), int(0.24 * height)
        x2, y2 = int(0.76 * width), int(0.78 * height)
        region = hsv[y1:y2, x1:x2]
        mask = cv2.inRange(region, np.array([18, 150, 180]), np.array([38, 255, 255]))
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        best, best_area = None, 0
        for contour in contours:
            bx, by, bw, bh = cv2.boundingRect(contour)
            if not (8 <= bw <= 40 and 8 <= bh <= 40):
                continue
            area = cv2.contourArea(contour)
            if area > best_area:
                best_area = area
                best = ((x1 + bx + bw / 2.0) / width, (y1 + by + bh / 2.0) / height)
        return best or (0.5, 0.5)

    def _find_phone_boss_icons(self, limit=6):
        """投屏大地图上的首领徽章候选(按离玩家箭头远近排序)。

        手游地图有三种长得差不多的方形图标, 实机 2026-12-15 抓帧确认:
          * 首领/无音区徽章 = 白色描边 + **暗色内芯** + 白色怪物剪影
            (无音区是六边形 46x52, 凝滞虚影是菱形 48x47);
          * 传送锚点、声骸图标 = 整体亮白/金色, 内芯不暗;
          * 任务/自定义标记 = 小且形状不成方形。
        老写法只按"近白色 + 宽高 35~75"取面积最大的一个, 实机会点到传送锚点
        (日志里点 (0.676,0.681) 就是), 详情面板根本没打开, 于是
        wait_click_travel 10 秒必然超时、整个刷4C 崩掉。这里加上"内芯暗"
        这一条硬条件, 并且返回**一组**候选交给调用方逐个验证。
        """
        frame = getattr(self, 'frame', None)
        if frame is None:
            return []
        height, width = frame.shape[:2]
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        value, saturation = hsv[:, :, 2], hsv[:, :, 1]
        mask = cv2.inRange(hsv, np.array([0, 0, 185]), np.array([180, 80, 255]))
        bx1, by1 = int(self.PHONE_BOSS_ICON_SEARCH_BOX[0] * width), int(self.PHONE_BOSS_ICON_SEARCH_BOX[1] * height)
        bx2, by2 = int(self.PHONE_BOSS_ICON_SEARCH_BOX[2] * width), int(self.PHONE_BOSS_ICON_SEARCH_BOX[3] * height)
        contours, _ = cv2.findContours(mask[by1:by2, bx1:bx2], cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        found = []
        for contour in contours:
            x, y, bw, bh = cv2.boundingRect(contour)
            area = cv2.contourArea(contour)
            if not (self.PHONE_BOSS_ICON_MIN_SIZE <= bw <= self.PHONE_BOSS_ICON_MAX_SIZE):
                continue
            if not (self.PHONE_BOSS_ICON_MIN_SIZE <= bh <= self.PHONE_BOSS_ICON_MAX_SIZE):
                continue
            if not (0.7 <= bw / float(bh) <= 1.45):
                continue
            if area / float(bw * bh) < self.PHONE_BOSS_ICON_FILL_MIN:
                continue
            approx = cv2.approxPolyDP(contour, 0.06 * cv2.arcLength(contour, True), True)
            if not (4 <= len(approx) <= 9):
                continue
            margin_x, margin_y = int(bw * 0.24), int(bh * 0.24)
            # 注意: 轮廓坐标是搜索区内的局部坐标, 取像素必须加上 bx1/by1 偏移,
            # 否则读到的是画面别处的亮度, 内芯判定全废(实测 dark 恒 0)。
            inner_v = value[by1 + y + margin_y:by1 + y + bh - margin_y,
                            bx1 + x + margin_x:bx1 + x + bw - margin_x]
            if inner_v.size == 0:
                continue
            dark = float((inner_v <= 95).mean())
            white = float((inner_v >= 185).mean())
            if dark < self.PHONE_BOSS_ICON_DARK_MIN:
                continue
            if not (self.PHONE_BOSS_ICON_WHITE_MIN <= white <= self.PHONE_BOSS_ICON_WHITE_MAX):
                continue
            # 轮廓坐标是搜索区内的局部坐标, 先换成整帧像素再算中心/排序,
            # 否则排序会按"局部坐标"来算, 离玩家最近的那个反而不选。
            abs_x, abs_y = bx1 + x, by1 + y
            center_x = (abs_x + bw / 2.0) / width
            center_y = (abs_y + bh / 2.0) / height
            found.append((center_x, center_y, abs_x, abs_y, bw, bh))
        if not found:
            return []
        arrow_x, arrow_y = self._phone_player_arrow(hsv)
        found.sort(key=lambda item: (item[0] - arrow_x) ** 2 + (item[1] - arrow_y) ** 2)
        return [self.box_of_screen(item[2] / width, item[3] / height,
                                   (item[2] + item[4]) / width, (item[3] + item[5]) / height)
                for item in found[:limit]]

    def _find_phone_boss_icon(self):
        icons = self._find_phone_boss_icons()
        return icons[0] if icons else None

    def _phone_close_map_panel(self):
        """关掉地图右侧的详情面板(点面板右上角的 X), 好去试下一个图标。"""
        try:
            return bool(self.touch.close_panel(after_sleep=0.6))
        except Exception as error:
            logger.debug(f'close map panel failed {error}')
            return False

    def _phone_teleport_to_boss(self, time_out=30):
        """投屏传送: 逐个试首领徽章, 只有详情面板真的出现旅行按钮才确认传送。

        实机证据(2026-12-15): 点开首领徽章后右侧详情页底部是「快速旅行」
        (OCR 置信度 1.0, 归一化 ~(0.834,0.921)); 点它弹
        「是否快速旅行至附近信标并追踪」, 勾选 + 确认后传送成功。
        """
        icons = self._find_phone_boss_icons()
        for attempt in range(PHONE_MIRROR_MAP_ZOOM_RETRIES - 1):
            if icons:
                break
            self.log_info(self.tr('投屏地图没找到首领，缩小一级再试 {n}').format(n=attempt + 1))
            self.click_relative(*PHONE_MIRROR_MAP_ZOOM_OUT_CLICK, after_sleep=0.7)
            icons = self._find_phone_boss_icons()
        if not icons:
            self.log_warning(self.tr('投屏地图缩小后仍未找到首领，本次跳过传送'))
            return False
        for index, box in enumerate(icons):
            frame_width = max(1, self.width_of_screen(1))
            frame_height = max(1, self.height_of_screen(1))
            click_x = (box.x + box.width / 2.0) / frame_width
            click_y = (box.y + box.height / 2.0) / frame_height
            self.log_info(self.tr('投屏：尝试首领图标 {i}/{n} {box}').format(
                i=index + 1, n=len(icons), box=box))
            self.log_info(self.tr('投屏：点击首领图标 归一化({x:.3f},{y:.3f}) 帧({fx}x{fy})').format(
                x=click_x, y=click_y, fx=frame_width, fy=frame_height))
            self.click_relative(click_x, click_y, after_sleep=0.7)
            if not self.wait_click_travel(time_out=4, raise_if_not_found=False):
                self.log_warning(self.tr('投屏：该图标没有快速旅行按钮，关掉面板换下一个'))
                self._phone_close_map_panel()
                continue
            if self.wait_in_team_and_world(time_out=time_out, raise_if_not_found=False):
                self.log_info(self.tr('投屏：已传送至首领附近'))
                return True
            self.log_warning(self.tr('投屏：确认传送后未回到大世界，换下一个图标'))
            self._phone_close_map_panel()
        return False

    def find_boss_check_mark(self):
        if self._is_phone_mirror():
            # 只认手游地图上的首领徽章(白边 + 暗色内芯)。这里绝不能回退 PC 模板：
            # 实机放大地图里 boss_check_mark 曾以 0.73 置信度命中「自定义标记」，
            # 点开的是标记面板，wait_click_travel() 等 10 秒必然超时。
            for attempt in range(PHONE_MIRROR_MAP_ZOOM_RETRIES):
                icon = self._find_phone_boss_icon()
                if icon:
                    return icon
                if attempt + 1 < PHONE_MIRROR_MAP_ZOOM_RETRIES:
                    self.log_info(self.tr('投屏地图没找到首领，缩小一级再试 {n}').format(n=attempt + 1))
                    self.click_relative(*PHONE_MIRROR_MAP_ZOOM_OUT_CLICK, after_sleep=0.7)
            return None
        else:
            search_box = self.box_of_screen(0.3, 0.3, 0.7, 0.7)
            check_threshold, no_check_threshold = 0.8, 0.7
        box = self.find_best_match_in_box(search_box,
                                          ['boss_check_mark'], threshold=check_threshold)
        if not box:
            boss_template = self.get_feature_by_name('boss_no_check_mark')
            original_mat = boss_template.mat
            (h, w) = boss_template.mat.shape[:2]
            center = (w // 2, h // 2)
            targets = []
            for angle in range(0, 270, 90):
                # Rotate the template image
                rotation_matrix = cv2.getRotationMatrix2D(center, -angle, 1.0)
                template = cv2.warpAffine(original_mat, rotation_matrix, (w, h))
                boxes = self.find_feature(box=search_box, template=template,
                                          threshold=no_check_threshold)
                targets.extend(boxes)
                box = max(targets, key=lambda box: box.confidence, default=None)
            if box is None:
                raise Exception(self.tr('boss not found'))
        return box

    def teleport_to_nearest_boss(self):
        # aim_boss 搜索框是 PC 布局；投屏下沿用原脚本的地图徽章识别路径。
        if self.aim_boss is not None and not self._is_phone_mirror():
            self.log_info(self.tr('teleport_to_nearest_boss {aim_boss}').format(aim_boss=self.aim_boss))
            self.ensure_main(time_out=180)
            self.openF2Book("gray_book_all_monsters")
            self.click(0.13, 0.14, after_sleep=0.5)
            self.input_text(self.aim_boss)
            self.click(0.39, 0.13, after_sleep=0.5)
            self.click(0.13, 0.24, after_sleep=0.5)
            self.click(0.89, 0.92, after_sleep=1)
            self.click(0.89, 0.92)
            self.wait_in_team_and_world(time_out=30, raise_if_not_found=False)
            return
        if self.aim_boss is not None:
            self.log_warning(self.tr('投屏下跳过 PC 首领搜索框，改用地图徽章识别'))
        if self._is_phone_mirror():
            # 投屏下若停在副本结算/指南书/活动页，直接开地图会点到错误 UI。
            self.ensure_main(time_out=60)
        self.open_map()

        boss = self._boss_profile()
        # 上层地图切换是 PC 固定坐标；投屏的地图徽章识别已经覆盖这个场景。
        if boss == 'Nameless Explorer' and not self._is_phone_mirror():
            self.click(0.06, 0.50, after_sleep=0.5)  # 无铭探索者图标在上层地图，切换到上层

        if self._is_phone_mirror():
            # 投屏: 候选徽章逐个点开验证, 详情页确实有「快速旅行/前往」才确认传送。
            self._phone_teleport_to_boss()
            return

        box = self.find_boss_check_mark()

        self.log_info(self.tr('teleport_to_nearest_boss {box}').format(box=box))
        if box:
            self.click_box(box)
            self.wait_click_travel()
            self.wait_in_team_and_world(time_out=30)

    def click_boss_octagon(self):
        # === 1. 读取图像 ===
        img = self.box_of_screen(0.3, 0.3, 0.7, 0.7).crop_frame(self.frame)

        # === 2. 提取白色部分（白边）===
        lower_white, upper_white = color_range_to_bound(white_color)
        mask = cv2.inRange(img, lower_white, upper_white)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))

        # 2. 找轮廓
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        # 3. 生成理想梯形轮廓（用于形状比对）
        h, w = self.frame.shape[:2]

        # 缩放比例
        scale_x = w / 2560
        scale_y = h / 1440

        # 原梯形轮廓
        trapezoid = np.array([
            [35, 0], [0, 35], [92, 36], [56, 0]
        ], np.int32).reshape((-1, 1, 2))

        # 等比例缩放
        trapezoid_scaled = np.zeros_like(trapezoid, dtype=np.int32)
        trapezoid_scaled[:, 0, 0] = (trapezoid[:, 0, 0] * scale_x).astype(np.int32)
        trapezoid_scaled[:, 0, 1] = (trapezoid[:, 0, 1] * scale_y).astype(np.int32)

        # 定义匹配阈值
        best_mat = None
        best_match = None
        best_ratio = 0

        for cnt in contours:
            cnt = cv2.convexHull(cnt)
            x, y, _, _ = cv2.boundingRect(cnt)
            for dx in range(-10, 11, 2):
                for dy in range(-10, 11, 2):
                    shifted = trapezoid_scaled + [x + dx, y + dy]
                    area_i, mat_i = cv2.intersectConvexConvex(cnt.astype(np.float32), shifted.astype(np.float32))
                    ratio = area_i / cv2.contourArea(trapezoid_scaled)
                    if ratio > best_ratio:
                        best_ratio = ratio
                        best_match = cnt
                        best_mat = mat_i

        # # 画出匹配到的轮廓
        # if best_match is not None:
        #     cv2.polylines(img, [best_match], isClosed=False, color=(0,255,0), thickness=2)

        # if best_mat is not None and len(best_mat) > 0:
        #     best_mat = best_mat.astype(np.int32)
        #     cv2.polylines(img, [best_mat], isClosed=False, color=(255,0,0), thickness=2)

        # # 显示结果
        # print(f'Best match ratio: {best_ratio:.2f}')
        # cv2.imshow("mask", mask)
        # cv2.imshow("Matched", img)
        # cv2.waitKey(1)

        # 点击轮廓中心
        if best_match is None:
            raise RuntimeError(self.tr('Can not find the boss octagon on map'))

        x0, y0 = self.width_of_screen(0.3), self.height_of_screen(0.3)
        x, y, w, h = cv2.boundingRect(best_match)
        cx = x0 + x + w // 2
        cy = y0 + y + h // 2
        self.click(cx, cy, after_sleep=1)

    def teleport_to_octagon_boss(self):
        """传送到八边形Boss图标。"""
        self.log_info(self.tr('click m to open the map'))
        self.open_map()

        self.click_boss_octagon()
        travel = self.wait_feature('gray_teleport', raise_if_not_found=True, time_out=3)
        if not travel:
            pop_up = self.find_feature('map_way_point', box='map_way_point_pop_up_box')
            if pop_up:
                self.click(pop_up, after_sleep=1)
                travel = self.wait_feature('gray_teleport', raise_if_not_found=True, time_out=3)
        if not travel:
            raise RuntimeError(self.tr('Can not find the travel button'))
        self.click_box(travel, relative_x=1.5)
        self.wait_in_team_and_world(time_out=20)
        self.sleep(2)

    def scroll_and_click_buttons(self):
        self.sleep(0.2)
        start = time.time()
        if self._has_treasure and not self.find_f_with_text():
            self.scroll_relative(0.5, 0.5, 1)
            self.sleep(0.2)
        while self.find_f_with_text() and not self.in_combat() and time.time() - start < 5:
            self.log_info(self.tr('scroll_and_click_buttons'))
            self.scroll_relative(0.5, 0.5, 1)
            self.sleep(0.2)
            self.send_key('f')
            if self.handle_claim_button():
                self._has_treasure = True

    def walk_to_treasure_and_restart(self):
        if self.find_treasure_icon():
            self.walk_to_box(self.find_treasure_icon, end_condition=self.find_f_with_text, y_offset=0.1)
            return True

    def choose_level(self, start):
        y = 0.17
        x = 0.15
        distance = 0.08

        logger.info(f'choose level {start}')
        self.click_relative(x, y + (start - 1) * distance)
        self.sleep(0.5)

        self.wait_click_feature('gray_button_challenge', raise_if_not_found=True,
                                click_after_delay=0.5)
        self.wait_click_feature('gray_confirm_exit_button', relative_x=-1, raise_if_not_found=False,
                                time_out=3, click_after_delay=0.5, threshold=0.8)
        self.wait_click_feature('gray_start_battle', relative_x=-1, raise_if_not_found=True,
                                click_after_delay=0.5, threshold=0.8)

    def check_boss_name(self):
        """读顶部首领名字条，设置 aim_boss；读到有效文字(>=2 字)返回 True。

        #121: 名字是纯白字，背景花点一多正常 OCR 会整条读不出来（“丢判断”）。
        改走 ocr_boss_name()：正常读不到时反色兜底再读一遍，取字符更多的结果。
        """
        # self.combat_wait_time = self.config.get("Combat Wait Time", 0)
        # self.set_night = self.config.get('Change Time to Night')
        if getattr(self, 'game_lang', 'zh_CN') != 'zh_CN':
            return False
        texts = self.ocr_boss_name(box=self.box_of_screen(
            *BOSS_NAME_OCR_BOX, hcenter=True))
        for key, value in self.boss_dict.items():
            s = value.get('name')
            fps_text = find_boxes_by_name(texts, re.compile(s, re.IGNORECASE))
            if fps_text:
                self.aim_boss = key
                # if value.get('set_combat_wait'):
                #     self.combat_wait_time = value.get('set_combat_wait')
                # if value.get('set_night'):
                #     self.set_night = True
                break
        if self.aim_boss is not None:
            logger.info(f'combat with {self.aim_boss}')
        else:
            logger.info(f"boss_string is {find_boxes_by_name(texts, [re.compile(r'(?i)^L[Vv].*')])}")
        return ocr_text_chars(texts) >= BOSS_NAME_OCR_MIN_CHARS

    def wait_for_boss_appearance(self, time_out=BOSS_APPEAR_TIMEOUT):
        """等首领名字条出现(或战斗判据成立)就立刻进战, 返回是否已确认可以开打。

        #1992 快速流程里的核心提速点: 旧流程固定 sleep(combat_wait_time) 后再
        combat_once(wait_combat_time=5)，名字条其实早就出来了还要干等。这里每秒看一次:
        - self.in_combat() 成立(血条/锁定/自动索敌读到) → 顺手 check_boss_name 记下
          是谁, 立刻返回 True;
        - 名字条 OCR 读到 >=2 字 → 置 in_combat 返回 True;
        - 读不到(纯白字被花背景吃掉) → 最多等 time_out 秒后返回 False, 调用方
          退回原来的 wait_combat_time=5 兜底, 不会因为读不出名字把一轮战斗丢掉。
        """
        if getattr(self, 'game_lang', 'zh_CN') != 'zh_CN':
            return False
        started_at = time.monotonic()
        deadline = started_at + max(0.0, float(time_out or 0))
        while True:
            if self.in_combat():
                self.check_boss_name()
                return True
            if self.check_boss_name():
                self._in_combat = True
                scene = getattr(self, 'scene', None)
                if scene is not None:
                    scene.set_in_combat()
                self.log_info(self.tr('boss name appeared, enter combat'))
                return True
            now = time.monotonic()
            if now >= deadline:
                return False
            self.sleep(min(BOSS_APPEAR_POLL_INTERVAL, deadline - now))


from ok import run_task
from config import config

if __name__ == "__main__":
    run_task(config, task=FarmEchoTask, debug=True)
