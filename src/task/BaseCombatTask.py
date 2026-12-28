import re
import time
import unicodedata

import cv2
import numpy as np

from ok import Logger
from ok import safe_get
from src import text_white_color
from src.char import BaseChar
from src.char.BaseChar import SwitchPriority, dot_color  # noqa
from src.char.CharFactory import apply_team_char_classes, get_char_by_pos
from src.combat.CombatCheck import CombatCheck, CLOUD_CHECK_FALSE_GRACE
from src.task.BaseWWTask import isolate_white_text_to_black, isolate_dim_text_to_black, binarize_for_matching

logger = Logger.get_logger(__name__)
cd_regex = re.compile(r'\d{1,2}\.\d')

# 手游(MuMu/安卓)协奏环检测框: 元素图标中心实测 (0.388, 0.917)@1920x1080,
# 图标直径约 70px(PC 约 50px), 协奏弧贴在图标外沿(半径约 37~42px@1920)。
# PC 框(1431,1942,1557,2068)@3840 的环带半径只有 22~27px@1920, 在手游上
# 完全扫不到弧 -> current_con 恒 0 -> 延奏(has_intro)永远不触发, 表现为
# "不切人/不触发延奏"。安卓端改用以手游图标为中心的大框: 环带半径
# 0.351~0.423 * 框高(210px@3840) = 36.9~44.4px@1920, 恰好覆盖协奏弧,
# 且元素图标本体(半径 35px)落在环带内孔里, 不会被误计成弧。
ANDROID_CON_BOX = (1385, 1875, 1595, 2085)  # (x1, y1, x2, y2) @3840x2160

# 手机投屏分辨率低 + 视频压缩, 技能图标的"纯白"会被压成 235~250 的灰白。
# PC 端仍用原来的严格白色区间, 投屏下放宽, 否则 liberation_available() 恒 False,
# 表现就是"能量满了但角色死活不放大招"。
PHONE_MIRROR_WHITE_TOLERANCE = 20
PHONE_MIRROR_LIB_READY_THRESHOLD = 0.66
# 手机投屏抓的是 NectarLink 串流, 色度抽稀 + 有损压缩会让协奏环颜色明显偏移。
# 和云游戏 CLOUD_CON_COLOR_TOLERANCE 同理, 投屏下也要放宽颜色区间, 否则
# measure_con_arc 只覆盖 3/72、4/72 -> get_current_con 恒 0 -> has_intro 永不触发
# -> 选人逻辑在 unbuffed_subdps/healer 之间无限横跳、根本没时间普攻攒协奏。
PHONE_MIRROR_CON_TOLERANCE = 14
# 协奏环"满"的判定: PC 要求整圈 72 段全覆盖才返回 1, 投屏压缩后个别段会被
# 压偏/缺失, 覆盖到这个比例就认为环已闭合(可释放)。不猜: 仍需接近整圈。
PHONE_MIRROR_CON_FULL_RATIO = 0.9
# 高频切人止血: 投屏无 intro 时, 当前角色上场不足该秒数不允许再被切出,
# 逼选人逻辑回到普攻攒协奏, 而不是在辅助之间来回横跳(日志里 0.1~0.7s 横跳)。
PHONE_MIRROR_MIN_SWITCH_DWELL = 1.5
# 大招/技能释放后等待动画的窗口: 串流延迟比本地慢, 0.4s 太短会误报 no effect。
PHONE_MIRROR_LIB_ANIM_WAIT = 1.2
# 切人预算: 投屏下队伍栏头像识别一旦失配, 一次切人会一路重试到 10 秒上限。
# 实测单场战斗 12 次切人累计 87 秒(约 41% 时间在等识别, 期间零输出), 表现为
# "打得动但 Boss 血条不动"。超过该秒数就放弃这次切人, 留在当前角色继续输出。
PHONE_MIRROR_SWITCH_BUDGET = 3.5
# 切人熔断: 队伍栏头像识别在投屏下极不稳定(实测一场战斗 28 次"队伍栏未识别"),
# 每次失败的切人仍要花 1~3.5 秒重试, 期间一次普攻都没有 —— 三分钟战斗里
# 85 秒(46%)耗在切人上, 表现就是"角色站着不动, 打不赢"。
# 连续失败到该次数就熔断一段时间: 不切人, 留在场上把连招打完。
PHONE_MIRROR_SWITCH_FUSE_FAILS = 2
PHONE_MIRROR_SWITCH_FUSE_SECONDS = 8.0
# 熔断/放弃切人时这一轮输出打多久: 要够长才打得出伤害, 又不能长到漏判脱战。
PHONE_MIRROR_FUSE_ATTACK_SECONDS = 1.2
# 无 intro 时投屏下的辅助冷却: 手游画面读不到协奏环 -> 辅助永远"没上 buff",
# 选人逻辑就会 main dps <-> 辅助 1.5~2 秒一次地横跳, 主 DPS 根本留不住场。
# 同一辅助在该秒数内最多被切进去一次, 其余时间留在主 DPS 上输出。
PHONE_MIRROR_UNBUFFED_SUPPORT_COOLDOWN = 6.0
# 投屏读队伍栏要做多帧重试: 战场特效/伤害数字经常盖住待命头像, 单帧失败率极高。
PHONE_MIRROR_TEAM_READ_TRIES = 3
PHONE_MIRROR_TEAM_READ_INTERVAL = 0.12


class NotInCombatException(Exception):
    """未处于战斗状态异常。"""
    pass


class CharDeadException(NotInCombatException):
    """角色死亡异常。"""
    pass


class CharRevivedException(CharDeadException):
    """角色已复活，用于中断当前战斗上下文并让任务重新进入。"""
    pass


# 来源: wk321425/coco-ww v2.0.0 (AGPL-3.0), 移植修改 2026-12-12。
# 打本过程中检测到队伍成员被换掉(海墟上下半过图)时抛出, 中断当前轴。
# 继承 BaseException 而不是 Exception: 队伍轴的 `except Exception` 不能吞掉它,
# 同时 BaseChar.perform 的 `except BaseException` 仍能松键。日常/云游戏/投屏不用,
# 只有显式开启换队检测的打本任务才会触发, 不影响现有战斗流程。
class TeamChangedException(BaseException):
    """战斗过程中队伍成员已更换, 需中断当前执行上下文。"""
    pass


mismatched_names = {
    "Douling": "Buling",
    "Xigelika": "Sigrika",
    "Linnai": "Lynae",
    "Luhesi": "Luuk Herssen",
    "Xiangliyao": "Xiangli Yao",
    "ShoreKeeper": "Shorekeeper",
    "Rover": "Rover",
    "YangYangSp": "Yangyang: Xuanling",
}


class BaseCombatTask(CombatCheck):
    owns_switch_healer_config = False
    """基础战斗任务类，封装了游戏"鸣潮"中角色自动化操作的通用逻辑。"""
    CD_OCR_REFERENCE_ASPECT_RATIO = 16 / 9
    CD_OCR_SLOTS = (
        ('resonance', 0.82, 0.86),
        ('echo', 0.86, 0.91),
        ('liberation', 0.91, 0.97),
    )
    hot_key_verified = False  # 热键是否已验证
    freeze_durations = []  # 记录冻结/卡肉的持续时间

    def __init__(self, *args, **kwargs):
        """初始化战斗任务。

        Args:
            *args: 传递给父类的参数。
            **kwargs: 传递给父类的关键字参数。
        """
        super().__init__(*args, **kwargs)
        self.chars = [None, None, None]  # 角色列表
        self.char_texts = ['char_1_text', 'char_2_text', 'char_3_text']  # 角色文本标识符列表
        self.mouse_pos = None  # 当前鼠标位置
        self.combat_start = 0  # 战斗开始时间戳
        self._abyss_force_combat_until = 0
        self._abyss_combat_active = False
        self._abyss_timer_checked_at = 0
        self._abyss_timer_value = None

        self.char_texts = ['char_1_text', 'char_2_text', 'char_3_text']
        self.add_text_fix({'Ｅ': 'e'})
        self.use_liberation = True
        # 由副本恢复循环维护: 本轮从信标直接进本时, 退本即回到信标并自动回血
        self.realm_entry_at_heal_point = False

    def reset_combat_state(self, reason='combat reset'):
        self.reset_to_false(reason)
        self.chars = [None, None, None]
        self.freeze_durations = []

    def add_freeze_duration(self, start, duration=-1.0, freeze_time=0.1):
        """添加冻结持续时间。用于精确计算技能冷却等。

        Args:
            start (float): 冻结开始时间。
            duration (float, optional): 冻结持续时间。如果为-1.0, 则根据当前时间计算。默认为 -1.0。
            freeze_time (float, optional): 认为发生冻结的最小持续时间。默认为 0.1。
        """
        if duration < 0:
            duration = time.time() - start
        if start > 0 and duration > freeze_time:
            current_time = time.time()
            self.freeze_durations = [item for item in self.freeze_durations if item[0] > current_time - 60]
            self.freeze_durations.append((start, duration, freeze_time))

    def time_elapsed_accounting_for_freeze(self, start, intro_motion_freeze=False):
        """计算扣除冻结时间后经过的时间。

        Args:
            start (float): 开始时间戳。
            intro_motion_freeze (bool, optional): 是否考虑角色入场动画的特殊冻结。默认为 False。

        Returns:
            float: 扣除冻结后实际经过的时间 (秒)。
        """
        if start < 0:
            return 10000
        to_minus = 0
        for freeze_start, duration, freeze_time in self.freeze_durations:
            if start < freeze_start:
                if intro_motion_freeze:
                    if freeze_time == -100:
                        freeze_time = 0
                elif freeze_time == -100:
                    continue
                to_minus += duration - freeze_time
        if to_minus != 0:
            self.log_debug(f'time_elapsed_accounting_for_freeze to_minus {to_minus}')
        return time.time() - start - to_minus

    def send_key_and_wait_animation(self, key, check_function, total_wait=7, enter_animation_wait=0.6):
        """发送按键并等待动画完成。

        Args:
            key (str): 要发送的按键。
            check_function (callable): 检查动画是否结束的函数，返回 True 表示动画已结束。
            total_wait (int, optional): 总等待超时时间 (秒)。默认为 7。
            enter_animation_wait (float, optional): 进入动画的等待时间 (秒)。默认为 0.6。
        """
        start = time.time()
        animation_start = 0
        while time.time() - start < total_wait:
            if check_function():
                if animation_start > 0:
                    self._in_liberation = False
                    # 动画期间战斗检测被放行, 无敌人计时器却没有暂停。不重置的话
                    # 动画结束第一帧就用旧计时器判脱战(实测与目标标记仍在冲突)。
                    self.reset_no_enemy_timers()
                    logger.debug(f'animation ended')
                    return
                else:
                    if time.time() - start > enter_animation_wait:
                        logger.info(f'send_key_and_wait_animation failed to enter animation')
                        return
                    logger.debug(f'animation not started send key {key}')
                    self.send_key(key, after_sleep=0.1)
            else:
                if animation_start == 0:
                    animation_start = time.time()
                    self.reset_no_enemy_timers()
                    logger.debug(f'animation started: {animation_start}')
                self._in_liberation = True
                self.next_frame()
        # 动画检测超时时 _in_liberation 可能仍为 True, 会让 in_combat() 永远返回 True,
        # 导致怪物已经死了还在继续自动战斗。超时必须清掉这个标志。
        self._in_liberation = False
        self.reset_no_enemy_timers()
        logger.info(f'send_key_and_wait_animation timed out {key}')

    def refresh_cd(self):
        if self.scene.cd_refreshed:
            return
        current_char = self.get_current_char()
        if current_char is None:
            # 角色尚未加载时不要读取 .index, 否则 AttributeError 打断战斗。
            self.log_debug('refresh_cd: no current char, skip')
            return
        index = current_char.index
        cds = self.cds.get(index)
        if cds is None:
            cds = {}
            self.cds[index] = cds
        cds['time'] = time.time()
        cds['resonance'] = 0
        cds['liberation'] = 0
        cds['echo'] = 0
        cd_x = self._cd_ocr_relative_x
        texts = self._cd_ocr_text(cd_x(0.82), 0.86, cd_x(0.97), 0.93)
        resonance_boundary = self.width_of_screen(cd_x(0.86))
        liberation_boundary = self.width_of_screen(cd_x(0.91))
        crossed_slots = set()
        for text in texts:
            left = text.x
            right = left + max(0, getattr(text, 'width', 0))
            if left < resonance_boundary < right or left < liberation_boundary < right:
                for slot_name, slot_x1, slot_x2 in self.CD_OCR_SLOTS:
                    if left < self.width_of_screen(cd_x(slot_x2)) and right > self.width_of_screen(cd_x(slot_x1)):
                        crossed_slots.add(slot_name)
                continue
            cd = convert_cd(text)
            if left < resonance_boundary:
                cds['resonance'] = cd
            elif left > liberation_boundary:
                cds['liberation'] = cd
            else:
                cds['echo'] = cd
        slot_processor = (
            isolate_dim_text_to_black
            if getattr(self, '_cd_dim_text', False)
            else isolate_white_text_to_black
        )
        for slot_name, slot_x1, slot_x2 in self.CD_OCR_SLOTS:
            if slot_name not in crossed_slots:
                continue
            slot_texts = self.ocr(cd_x(slot_x1), 0.86, cd_x(slot_x2), 0.93,
                                  frame_processor=slot_processor, match=cd_regex)
            if slot_texts:
                cds[slot_name] = convert_cd(slot_texts[0])
        self.scene.cd_refreshed = True
        self.log_debug(f'cd refreshed: {cds} {time.time() - cds["time"]}')

    def _cd_ocr_text(self, x1, y1, x2, y2):
        """近白阈值读不到 CD 数字时回退到暗态阈值, 并记住本次是暗态。"""
        dim = getattr(self, '_cd_dim_text', False)
        if dim:
            texts = self.ocr(x1, y1, x2, y2,
                             frame_processor=isolate_dim_text_to_black, match=cd_regex)
            if texts:
                return texts
            self._cd_dim_text = False
            return self.ocr(x1, y1, x2, y2,
                            frame_processor=isolate_white_text_to_black, match=cd_regex)
        texts = self.ocr(x1, y1, x2, y2,
                         frame_processor=isolate_white_text_to_black, match=cd_regex)
        if texts:
            return texts
        dim_texts = self.ocr(x1, y1, x2, y2,
                             frame_processor=isolate_dim_text_to_black, match=cd_regex)
        if dim_texts:
            self._cd_dim_text = True
        return dim_texts

    def _cd_ocr_relative_x(self, x):
        """Translate a 16:9 HUD x-coordinate to the current screen width.

        The skill row keeps its size relative to screen height, so ultrawide
        displays add horizontal space outside the 16:9 HUD layout.
        """
        screen_width = self.width_of_screen(1)
        reference_width = min(screen_width, self.height_of_screen(1) * self.CD_OCR_REFERENCE_ASPECT_RATIO)
        return 1 - (1 - x) * reference_width / screen_width

    def get_cd(self, box_name, char_index=None):
        self.refresh_cd()
        if char_index is None:
            current_char = self.get_current_char()
            if current_char is None:
                return 0
            char_index = current_char.index
        if cds := self.cds.get(char_index):
            time_elapsed = self.time_elapsed_accounting_for_freeze(cds['time'])
            return cds[box_name] - time_elapsed
        else:
            return 0

    def close_revive_popup(self):
        """关闭角色死亡弹窗。

        优先点击弹窗按钮 (避免 ESC 注入偶发不生效)，依次尝试:
        cancel_button → btn_dialog_close → 最后回退 ESC。
        供 BaseCombatTask 与 DomainTask 的死亡恢复共用, 保证关弹窗稳定。

        Returns:
            bool: True 表示通过点击按钮关闭, False 表示回退到了 ESC。
        """
        if getattr(getattr(self, 'touch', None), 'is_phone_mirror', False):
            # 手游的复活弹窗是黑底白字「确认」，PC 的 cancel_button 模板认不出，
            # ESC 在投屏下又送不到手机 —— 之前弹窗一直挂着，复活恢复直接失败。
            confirm = self.find_confirm_button(threshold=0.6)
            if confirm:
                self.click(confirm, after_sleep=1)
                return True
        if self.wait_click_feature(['cancel_button_hcenter_vcenter',
                                    'cancel_button_highlight_hcenter_vcenter'],
                                   raise_if_not_found=False,
                                   time_out=1.2,
                                   click_after_delay=0.2,
                                   threshold=0.7):
            return True
        btn_dialog_close = self.find_one('btn_dialog_close', threshold=0.8)
        if btn_dialog_close:
            self.click(btn_dialog_close, move_back=True)
            return True
        self.send_key('esc', after_sleep=2)
        self.sleep(1)
        return False

    def revive_action(self):
        """角色死亡恢复：关闭弹窗 → 传最近传送点回血。"""
        try:
            self.close_revive_popup()  # ① 关闭复活弹窗 (点按钮优先, esc 兜底)
            if self.realm_entry_at_heal_point and self.in_realm():
                self.ensure_main(time_out=120)  # 退本回到信标, 游戏自动回血
                logger.info('revive_action: left realm at heal point, skip teleport')
                return True
            self.revive_at_tower_and_heal()
            logger.info(f'revive_action success')
            return True
        except Exception as e:
            logger.error(f'revive_action failed', e)
            return False

    def get_revive_search_boss_name(self):
        revive_search_names = {
            'zh_CN': '无冠者',
            'zh_TW': '無冠者',
            'en_US': 'Crownless',
        }
        return revive_search_names.get(self.game_lang, '无冠者')

    def revive_at_tower_and_heal(self):
        """搜索对应语言的无冠者/Crownless→探测打开地图→找最近传送点回血。

        不再依赖已被移除的 go_to_tower。改用 F2 图鉴搜索对应语言的目标名称后点"探测"，
        游戏会把地图定位到固定位置，从该位置寻找传送点回血，结果稳定可复现。
        只点一次"探测"，等待地图打开后再操作，防止二次点击误触地图上的传送图标。
        前提：调用前已回到大世界 (副本内死亡需先退本)。
        """
        # 官方 v3.8.33 加固: 副本内复活时队伍 HUD 可能仍可见, 会被误判成"已在大世界",
        # 进而 openF2Book 在错误页面上继续找培养目标。每次开书前先确认真的回到大世界,
        # 且没有复活确认弹窗; 未打开地图时从大世界重开一次, 仍不行才报失败。
        for _ in range(2):
            self.ensure_main(time_out=120)  # 退本后可能仍在加载黑屏, 给足超时
            if not self.wait_until(lambda: self.in_world() and not self.find_one(
                    'revive_confirm_hcenter_vcenter', threshold=0.8), time_out=20,
                    raise_if_not_found=False):
                logger.warning('revive_at_tower_and_heal: open world not detected after revival')
                continue
            # ① F2 图鉴 → 全部怪物 → 搜索对应语言的无冠者 (先不点页签, 确认大世界后再点)
            gray_book = self.openF2Book("gray_book_all_monsters", select_tab=False)
            if self.in_team_and_world() or self.find_one('revive_confirm_hcenter_vcenter', threshold=0.8):
                logger.warning('revive_at_tower_and_heal: party HUD or revive prompt still visible')
                continue
            self.click_box(gray_book, after_sleep=1.5)
            self.click(0.13, 0.14, after_sleep=0.5)  # 搜索图标
            self.input_text(self.get_revive_search_boss_name())
            self.sleep(0.3)
            self.click(0.20, 0.14, after_sleep=0.3)  # 点搜索框确保焦点
            self.send_key('enter', after_sleep=0.5)  # 回车确认搜索, 刷新结果列表
            self.click(0.13, 0.24, after_sleep=0.5)  # 选中第一条结果
            # ② 点"探测"打开地图并定位到目标 boss (只点一次, 避免地图打开后误触传送点)
            self.click(0.89, 0.92, after_sleep=1)
            # ③ 等待地图打开 (检测地图传送点), 打开后在已开地图上找最近传送点回血
            if self.wait_until(lambda: self.find_best_match_in_box(
                    self.box_of_screen(0.1, 0.1, 0.9, 0.9),
                    ['map_way_point', 'map_way_point_big'], 0.6) is not None,
                               time_out=4, raise_if_not_found=False):
                self._travel_to_nearest_waypoint()
                return
            logger.warning('revive_at_tower_and_heal: map not opened, retry探测')
        raise RuntimeError(self.tr('Can not find a teleport to heal'))

    def teleport_to_heal(self):
        """按 M 开图, 就近找传送点回血 (供 FarmEchoTask 在 boss 点使用)。"""
        self.ensure_main(time_out=10)
        self.log_info(self.tr('click m to open the map'))
        start = time.time()
        while self.in_team_and_world() and time.time() - start < 20:
            self.send_key('m', after_sleep=2)
        self._travel_to_nearest_waypoint()

    def _travel_to_nearest_waypoint(self):
        """在已打开的地图界面上, 按距离从近到远尝试传送点, 等回到大世界。"""
        self.sleep(2)
        area = self.box_of_screen(0.1, 0.1, 0.9, 0.9)
        teleports = []
        # 官方 v3.8.33 加固: 传送点图标可能要等地图动画稳定后才画全, 单帧扫不到
        # 就误报"找不到传送点"。改成最多 3 轮扫描(每轮间隔 1 秒), 扫到即停。
        for scan in range(3):
            if scan:
                self.sleep(1)
            for name in ('map_way_point', 'map_way_point_big'):
                for box in self.find_feature(name, box=area, threshold=0.6):
                    if all(abs(box.x - other.x) > 30 or abs(box.y - other.y) > 30
                           for other in teleports):
                        teleports.append(box)
            if teleports:
                break
        if not teleports:
            raise RuntimeError(self.tr('Can not find a teleport to heal'))
        center_x, center_y = self.width / 2, self.height / 2
        teleports.sort(key=lambda box: (box.x + box.width / 2 - center_x) ** 2
                       + (box.y + box.height / 2 - center_y) ** 2)
        travel = None
        for teleport in teleports:
            self.click(teleport, after_sleep=1)
            travel = self.wait_feature('gray_teleport', raise_if_not_found=False, time_out=3)
            if travel:
                break
            # 传送点与其它图标重叠时, 游戏会先弹出图标选择列表, 点地图空白关闭后换下一个传送点
            self.click(0.06, 0.5, after_sleep=1)
        if not travel:
            raise RuntimeError(self.tr('Can not find the travel button'))
        self.click_box(travel, relative_x=1.5)
        self.wait_in_team_and_world(time_out=120)
        self.sleep(2)

    def raise_not_in_combat(self, message):
        """抛出未在战斗状态的异常。

        Args:
            message (str): 异常信息。
            exception_type (Exception, optional): 要抛出的异常类型。默认为 NotInCombatException。
        """
        exception_type = None
        # 带上 CombatCheck 判定的具体原因(目标失败/无敌人/结束条件), 便于区分
        # "真打完了"和"大招动画后一帧误判", 不再只看到笼统的 not in combat。
        # 上游 v3.8.21 把这条从 error 降为 info 减少噪音, 这里保留 reason 但用 info。
        reason = getattr(self, 'out_of_combat_reason', '')
        logger.info(f'{message} reason={reason}')
        if self.wait_feature('revive_confirm_hcenter_vcenter', threshold=0.8, time_out=2):
            self.log_info(self.tr('raise_not_in_combat char dead'))
            if self.reset_to_false(reason=message):
                logger.error(f'reset to false failed: {message}')
            from src.task.AutoCombatTask import AutoCombatTask
            if not isinstance(self, AutoCombatTask) and self.revive_action():
                exception_type = CharRevivedException
                self.info_set('Revive', 'Success')
            else:
                exception_type = CharDeadException
                self.info_set('Revive', 'Failed')
        elif self.reset_to_false(reason=message):
            logger.error(f'reset to false failed: {message}')
        if exception_type is None:
            exception_type = NotInCombatException
        raise exception_type(message)

    def do_reset_to_false(self):
        self.scene.reset_abyss_start()
        self._abyss_force_combat_until = 0
        self._abyss_combat_active = False
        self._abyss_timer_checked_at = 0
        self._abyss_timer_value = None
        self._cloud_check_false_since = 0
        return super().do_reset_to_false()

    def do_check_in_combat(self, target):
        if time.monotonic() < self._abyss_force_combat_until:
            return True
        # A lost lock-on during an Abyss phase is not the end of the challenge.
        # Require actual timer OCR instead of trusting white HUD pixels.
        if getattr(self, '_abyss_combat_active', False) and self.in_team()[0]:
            remaining = self.get_abyss_remaining_time()
            if remaining is not None and remaining > 0:
                return self.scene.set_in_combat()
        return super().do_check_in_combat(target)

    def get_abyss_remaining_time(self, force=False):
        now = time.monotonic()
        if not force and now - getattr(self, '_abyss_timer_checked_at', 0) < 0.4:
            return self._abyss_timer_value
        self._abyss_timer_checked_at = now
        box = self.box_of_screen_scaled(3840, 2160, 1820, 266, 2100, 340,
                                        name='abyss_remaining_time', hcenter=True)
        self._abyss_timer_value = None
        for item in self.ocr(box=box):
            text = unicodedata.normalize('NFKC', item.name).strip()
            if match := re.fullmatch(r'(\d{1,2}):([0-5]\d)(?:[:.](\d{1,2}))?', text):
                fraction = int(match[3]) / 10 ** len(match[3]) if match[3] else 0
                self._abyss_timer_value = int(match[1]) * 60 + int(match[2]) + fraction
                break
        return self._abyss_timer_value

    def find_abyss_start_marker(self, box=None):
        # Exclude the identical quest icon at the left edge of the HUD.
        if box is None:
            box = self.box_of_screen(0.15, 0.15, 0.85, 0.85)
        return (self.find_one('abyss_start_marker', box=box, threshold=0.75)
                or self.find_one('abyss_tower_start_marker', box=box, threshold=0.75,
                                 frame_processor=binarize_for_matching))

    def check_abyss_start(self, has_f):
        now = time.monotonic()
        last_seen = self.scene.abyss_start_seen_at
        if not has_f:
            if last_seen is None or now - last_seen >= 5:
                self.scene.reset_abyss_start()
                return False
            if self.scene.abyss_f_disappeared_at is None:
                self.scene.abyss_f_disappeared_at = now
            elif now - self.scene.abyss_f_disappeared_at > 0.5:
                self.scene.reset_abyss_start()
                return False
        marker = self.find_abyss_start_marker(box=None if has_f else self.scene.abyss_start_marker_box)
        if has_f:
            self.scene.abyss_start_seen_at = time.monotonic() if marker else None
            self.scene.abyss_f_disappeared_at = None
            # Keep some margin for the marker's motion while it fades out.
            self.scene.abyss_start_marker_box = marker.scale(1.5) if marker else None
            return False
        if marker:
            # F can disappear slightly before the start marker fades out.
            return False
        self.scene.reset_abyss_start()
        if not self.in_team()[0] or not self.load_chars():
            return False
        self.log_info(self.tr('Abyss start prompt disappeared, force enter combat'))
        return self.force_abyss_combat(started_at=last_seen)

    def force_abyss_combat(self, started_at=None):
        self._in_combat = True
        self._abyss_combat_active = True
        self._abyss_force_combat_until = (time.monotonic() if started_at is None else started_at) + 5
        return self.scene.set_in_combat()

    def dismiss_abyss_character_info(self):
        """Close the optional character introduction shown by some Abyss arenas."""
        header = self.ocr(
            box=self.box_of_screen(0.38, 0.16, 0.85, 0.25),
            match=re.compile(
                r'^\s*(?:战斗特色|戰鬥特色|Combat\s+(?:Features|Characteristics|Style))\s*$', re.I))
        if not header:
            return False
        # This overlay's top-right close control skips all introduction pages.
        self.click(0.942, 0.058, after_sleep=0.5)
        self.next_frame()
        return True

    def restart_combat_in_abyss(self):
        """Restart the current Abyss challenge and return with combat active.

        Call from an Abyss arena, its pause/result screen, or its selected floor.
        Combat detection is forced true for five seconds after pressing F;
        subsequent combat loops use the usual checks again.
        """
        rechallenge_text = re.compile(r'^\s*(?:重新挑战|重新挑戰|再次挑战|再次挑戰|Rechallenge)\s*$',
                                      re.IGNORECASE)
        confirm_text = re.compile(r'^\s*(?:确认|確認|确定|確定|Confirm)\s*$', re.IGNORECASE)
        start_text = re.compile(r'^\s*(?:挑战开始|挑戰開始|开始挑战|開始挑戰|开启挑战|開啟挑戰|Start\s*Challenge)\s*$', re.I)

        def dismiss_arena_details():
            if self.dismiss_abyss_character_info():
                return True
            if self.ocr(box=self.box_of_screen(0.02, 0.25, 0.35, 0.4),
                        match=re.compile(r'^\s*(?:环境特性|環境特性|Environment(?:al)?\s*(?:Details|Features))\s*$', re.I)):
                self.send_key('esc', after_sleep=0.5)
                self.next_frame()
                return True
            return False

        def find_start_for_restart():
            # This help overlay may appear after the arena has already loaded.
            dismiss_arena_details()
            marker = self.find_abyss_start_marker()
            if not marker:
                handle_restart_dialog()
            return marker

        def handle_restart_dialog():
            # Result screens ask whether to reuse the current team. A result
            # can also replace the pause menu if its timer expires meanwhile.
            if dismiss_arena_details():
                return
            if buttons := self.ocr(box=self.box_of_screen(0.5, 0.5, 0.8, 0.75), match=confirm_text):
                self.click(buttons[0], after_sleep=1)
            elif buttons := self.ocr(match=rechallenge_text):
                self.click(buttons[0], after_sleep=1)
            elif buttons := self.ocr(box=self.box_of_screen(0.55, 0.75, 0.98, 0.98), match=start_text):
                # Tower success returns to the still-selected floor/team.
                self.click(buttons[0], after_sleep=1)

        previous_skip = self.skip_combat_check
        self.reset_to_false(reason='restart Abyss challenge')
        self.skip_combat_check = True
        try:
            dismiss_arena_details()
            result_confirm_text = re.compile(r'^\s*(?:确认成绩|確認成績|Confirm\s*Results?)\s*$', re.I)
            result_button = self.ocr(box=self.box_of_screen(0.3, 0.7, 0.7, 0.95), match=result_confirm_text)
            if not result_button and self.ocr(box=self.box_of_screen(0.3, 0.2, 0.7, 0.4),
                                              match=re.compile(r'挑战成功|挑戰成功|Challenge\s*(?:Complete|Success)', re.I)):
                result_button = self.wait_ocr(match=result_confirm_text, time_out=5)
            if result_button:
                self.click(result_button[0], after_sleep=1)
                if self.ocr(box=self.box_of_screen(0.2, 0.3, 0.8, 0.6),
                            match=re.compile(r'是否覆盖|是否覆蓋|overwrite', re.I)):
                    self.send_key('esc', after_sleep=0.5)
            rechallenge = self.ocr(match=rechallenge_text)
            if not rechallenge and not self.find_abyss_start_marker():
                if start_buttons := self.ocr(box=self.box_of_screen(0.55, 0.75, 0.98, 0.98), match=start_text):
                    self.click(start_buttons[0], after_sleep=1)
                    self.wait_until(self.find_abyss_start_marker, time_out=30,
                                    raise_if_not_found=True, post_action=handle_restart_dialog)
                else:
                    # Active combat and dead characters both use the pause menu.
                    self.send_key('esc', after_sleep=1)
                    rechallenge = self.wait_ocr(match=rechallenge_text, time_out=5)
            if rechallenge:
                self.click(rechallenge[0], after_sleep=1)
                self.wait_until(self.find_abyss_start_marker, time_out=30,
                                raise_if_not_found=True, post_action=handle_restart_dialog)
            if not self.walk_to_box(find_start_for_restart,
                                    end_condition=self.find_f_with_text, time_out=30):
                raise RuntimeError(self.tr('Could not reach the Abyss challenge start'))
            if not self.load_chars():
                raise RuntimeError(self.tr('Could not load the Abyss team'))
            self.send_key('f')
            return self.force_abyss_combat()
        finally:
            self.skip_combat_check = previous_skip

    def wait_combat(self, target=True, time_out=10, raise_if_not_found=True):
        start = time.time()
        result = None
        while time.time() - start < time_out:
            if result := self.in_combat():
                break
            if target:
                self.tap_target(interval=0.5)
            self.sleep(0.02)

        if raise_if_not_found and not result:
            raise Exception(self.tr('wait condition failed while walking'))
        return result

    def available(self, name, check_color=True, check_cd=True):
        """检查指定名称的技能或动作是否可用 (通过颜色百分比和冷却时间判断)。

        Args:
            name (str): 技能或动作的名称 (例如 'resonance', 'echo')。

        Returns:
            bool: 如果可用则返回 True, 否则 False。
        """
        if check_color:
            current = self.box_highlighted(name)
        else:
            current = 1
        if current > 0 and (not check_cd or not self.has_cd(name)):
            return True

    def box_highlighted(self, name):
        color = text_white_color
        if getattr(getattr(self, 'touch', None), 'is_phone_mirror', False):
            # 低清投屏下纯白会被压成灰白, 严格阈值会把"大招可用"判成不可用。
            color = widen_color_range(color, PHONE_MIRROR_WHITE_TOLERANCE)
        current = self.calculate_color_percentage(color,
                                                  self.get_box_by_name(f'box_{name}'))
        if current > 0:
            current = 1
        else:
            current = 0
        return current

    def phone_mirror_hud_visible(self):
        """投屏战斗中队伍栏是否可见；不可见通常就是解放动画/切人动画。

        不能复用 PC 的字符编号模板，也不能只信场景判定：战斗特效会让
        android_world 误判不在大世界，结果每按一次 R 都当成动画开始站 7 秒。
        队伍栏血条是最直接的锚点：find_slot_bars 有结果就说明 HUD 在。
        """
        try:
            from src import android_team_avatars as ava
            frame = None
            executor = getattr(self, 'executor', None)
            if executor is not None:
                frame = executor.nullable_frame()
            if frame is None:
                frame = getattr(self, 'frame', None)
            if frame is not None and ava.find_slot_bars(frame):
                return True
        except Exception:
            pass
        try:
            return bool(self.in_team_android()[0])
        except Exception:
            return bool(getattr(self, 'in_team', lambda: (False,))()[0])

    def phone_mirror_wait_liberation_end(self, timeout=7):
        """投屏大招动画期间不点任何东西，等队伍栏重新出现再放行。"""
        if not getattr(self, 'in_liberation', False):
            return False
        self.reset_no_enemy_timers()
        self.log_info('手机投屏: 大招动画中，暂停普攻/切人')
        start = time.time()
        stable = 0
        while time.time() - start < timeout:
            if self.phone_mirror_hud_visible():
                stable += 1
                if stable >= 2:
                    break
            else:
                stable = 0
            self.next_frame()
            self.sleep(0.1)
        self.in_liberation = False
        self.reset_no_enemy_timers()
        self.log_info(f'手机投屏: 大招动画结束，恢复操作 {time.time() - start:.1f}s')
        return True

    def phone_mirror_check_liberation_animation(self, monitor_window=2.0):
        """非阻塞地监测刚才按下的 R 有没有进入动画。

        按键本身绝不能卡主循环；这里每帧被调用一次，只有连续两帧看不到
        队伍栏才判定真进动画，然后才进入等待。没进动画就立刻返回，战斗继续。
        """
        now = time.time()
        if now > getattr(self, '_pm_lib_monitor_until', 0.0):
            return False
        if self.phone_mirror_hud_visible():
            self._pm_lib_false_frames = 0
            return False
        self._pm_lib_false_frames = getattr(self, '_pm_lib_false_frames', 0) + 1
        if self._pm_lib_false_frames < 2:
            return False
        self._pm_lib_monitor_until = 0.0
        self._pm_lib_false_frames = 0
        self.in_liberation = True
        self.reset_no_enemy_timers()
        self.log_info('手机投屏: 大招动画开始，暂停普攻/切人')
        return self.phone_mirror_wait_liberation_end()

    def phone_mirror_button_state(self, key):
        """投屏按钮现在是不是"亮着可用"——返回 (state, info)。

        为什么不用模板分数: 实测同一个技能图标, 就绪时 0.99, 进了冷却遮罩只剩
        0.507 并偏 8 dev px, 任何固定阈值都会在两种状态里错一种; 而"整体被压暗"
        这件事本身稳定得多(同状态噪声 <= 0.02), 见 src/android_skill_state.py。
        """
        from src import android_skill_state as sks
        if not _is_phone_mirror(self):
            return sks.UNKNOWN, {'reason': '不是手机投屏'}
        try:
            from src import phone_mirror_keymap as km
            point = km.lookup(key)
        except Exception as e:
            return sks.UNKNOWN, {'reason': f'读键位失败 {e}'}
        if point is None:
            return sks.UNKNOWN, {'reason': f'键位 {key} 没校准'}
        frame = None
        executor = getattr(self, 'executor', None)
        if executor is not None:
            try:
                frame = executor.nullable_frame()
            except Exception:
                frame = None
        if frame is None:
            frame = getattr(self, 'frame', None)
        if frame is None:
            return sks.UNKNOWN, {'reason': '没有画面'}
        trackers = getattr(self, '_pm_button_trackers', None)
        if trackers is None:
            trackers = {}
            self._pm_button_trackers = trackers
        tracker = trackers.get(key)
        if tracker is None:
            tracker = sks.SkillStateTracker(name=str(key))
            trackers[key] = tracker
        state, info = tracker.observe(frame, point)
        if state != getattr(self, '_pm_button_last_state', {}).get(key):
            self._pm_button_last_state = dict(getattr(self, '_pm_button_last_state', {}) or {},
                                              **{key: state})
            self.log_info(f'手机投屏: 按钮 {key} '
                          f'{sks.describe(state, info)}')
        return state, info

    def phone_mirror_press_liberation(self, key=None, press_gap=1.2):
        """投屏下按一次大招；按键不阻塞，动画监测交给主循环。

        之前按完 R 就原地等 1.5~7 秒，R 没能量被游戏忽略时也会白站，
        这就是“打着打着莫名其妙停顿”。现在只发键并开一个 2 秒监测窗。
        """
        now = time.time()
        if now - getattr(self, '_pm_lib_last_press', 0.0) < press_gap:
            return False
        key = key or self.get_liberation_key() or 'r'
        # 按钮明显暗着(冷却/能量没满)就别点: 实测这两种状态在画面上是同一回事
        # —— 一层半透明黑把整块压暗。省下的点击换成"再等一轮", 不会漏放:
        # 状态一旦回到就绪, 下一轮(3.5s)就会点出去。连跳 6 次强制点一次,
        # 万一判据在这个画面上不成立, 也不会变成整局不放。
        try:
            state, info = self.phone_mirror_button_state(key)
            from src import android_skill_state as sks
            if state == sks.COOLDOWN and getattr(self, '_pm_lib_skip_streak', 0) < 6:
                self._pm_lib_skip_streak = getattr(self, '_pm_lib_skip_streak', 0) + 1
                self.log_debug(f'手机投屏: 大招键 {key} 现在暗着, 这轮先不点 '
                               f'({sks.describe(state, info)})')
                return False
            self._pm_lib_skip_streak = 0
        except Exception as e:
            self.log_debug(f'手机投屏: 大招按钮状态判定失败, 按盲点继续 {e}')
        self._pm_lib_last_press = now
        if self.send_key(key) is False:
            self.log_warning(f'手机投屏: 大招键 {key} 未校准, 已跳过')
            return False
        self._pm_lib_monitor_until = now + 2.0
        self._pm_lib_false_frames = 0
        self.log_info(f'手机投屏: 盲点一次大招({key})')
        return True

    def phone_mirror_try_liberation(self, interval=3.5):
        """投屏战斗循环里定时盲点一次大招。

        手游大头像/技能圈都没有可读的"能量是否满""冷却还剩多少" —— PC 用来
        取样的 box_liberation 在投屏画面上是场地中央的空地, 角色脚本里的可用
        判定永远失真, 结果就是整局一次解放都不放。技能没满时点一下游戏自己
        忽略, 没有任何副作用; 满了就当场放出去, 所以这里按固定间隔盲点。
        """
        if not getattr(self, 'use_liberation', True):
            return False
        now = time.time()
        if now - getattr(self, '_pm_lib_at', 0.0) < interval:
            return False
        self._pm_lib_at = now
        try:
            if self.in_liberation:
                # 动画检测偶尔会卡住 True（尤其放完被切人/复活）。
                # 第一次发现就必须记时间，否则以后每次都“刚开始等”，
                # 永远清不掉这个脏状态，表现为整局一次大招都不按。
                since = getattr(self, '_pm_lib_in_since', 0.0)
                if not since:
                    self._pm_lib_in_since = now
                    self.log_info('手机投屏: 大招动画状态卡住，开始 6 秒超时清理')
                    return False
                if now - since < 6:
                    return False
                self.in_liberation = False
                self._pm_lib_in_since = 0.0
                self.log_info('手机投屏: 清掉卡住的大招动画状态')
        except Exception:
            pass
        key = self.get_liberation_key() or 'r'
        pressed = self.phone_mirror_press_liberation(key=key)
        if pressed:
            self._pm_lib_in_since = now
        return pressed

    def combat_once(self, wait_combat_time=200, raise_if_not_found=True, target=False):
        """执行一次完整的战斗流程。

        Args:
            wait_combat_time (int, optional): 等待进入战斗状态的超时时间 (秒)。默认为 200。
            raise_if_not_found (bool, optional): 如果未找到战斗状态是否抛出异常。默认为 True。
        """
        if wait_combat_time > 0:
            result = self.wait_combat(target=target, time_out=wait_combat_time, raise_if_not_found=raise_if_not_found)
        if self.switch_healer_enabled():
            self.load_chars()
            self.switch_healer()
        self.info['Combat Count'] = self.info.get('Combat Count', 0) + 1
        # 每场战斗重新计切人失败次数: 上一场残留的熔断不该带进下一场。
        self._pm_switch_fuse_reset()
        try:
            # 战斗期间才给浏览器按键连发(修"掉包")，见 src/browser_key_repeat.py。
            # 只包住真正的战斗循环: 等待/收尾阶段的按键仍单发, 免得切人键连切两人。
            from src import browser_key_repeat
            with browser_key_repeat.combat_scope():
                self._combat_loop()
        except CharDeadException as e:
            raise e
        except NotInCombatException as e:
            logger.info(f'combat_once out of combat break {e}')
        self.combat_end()
        if self.switch_healer_enabled():
            self.switch_healer()
        self.wait_in_team_and_world(time_out=10, raise_if_not_found=False)
        return result

    def _handle_revive_popup_in_combat(self):
        """战斗循环里发现「选择复苏物品」弹窗就点确认。

        实测(2026-12-28 run8): 队友倒下弹出该框后, 战斗循环还在 while
        self.in_combat() 里转, 但没有任何一步去接这个框 —— 画面里 BOSS 血条
        一分钟不动, 最后 CombatCheck 判 boss banner held too long (48.7s),
        直接把这一轮当"打完了"退出(实际是团灭)。点确认 = 用复苏道具把人拉起来,
        比空等/退出划算得多。
        """
        now = time.time()
        if now - (getattr(self, '_revive_popup_checked_at', 0.0) or 0.0) < 0.5:
            return False
        self._revive_popup_checked_at = now
        if not self.find_one('revive_confirm_hcenter_vcenter', threshold=0.8):
            return False
        logger.info('combat loop: 检测到复苏弹窗, 点确认复活继续打')
        self.close_revive_popup()
        self.sleep(0.5)
        return True

    def _combat_loop(self):
        """战斗主循环（原 combat_once 的内层 while，拆出来便于包按键连发作用域）。"""
        if self.combat_axis_enabled():
            try:
                if self._combat_loop_axis():
                    # 排轴打完这一场也要走同一套收尾判定，别让复活弹窗被漏掉
                    self._revive_popup_after_combat()
                    return
            except (CharDeadException, NotInCombatException):
                raise
            except Exception as error:
                # 排轴本身出错不能把整场战斗赔进去：记一行日志，回退到角色脚本继续打
                logger.warning(f'排轴战斗异常，回退角色脚本: {error}', exc_info=True)
        while True:
            while self.in_combat():
                if self._handle_revive_popup_in_combat():
                    continue
                logger.debug(f'combat_once loop {self.chars}')
                current_char = self.get_current_char()
                if current_char is None:
                    # 角色对象还没就绪(安卓端偶发 load_chars 尚未标记当前角色),
                    # 重新加载一次再试, 不要直接 .perform() 抛 AttributeError 打断战斗。
                    self.log_warning('combat_once: no current char, reload chars and retry')
                    self.load_chars()
                    self.sleep(0.1)
                    continue
                if _is_phone_mirror(self):
                    self.phone_mirror_try_liberation()
                current_char.perform()
            # 战斗循环退出后再看一眼复苏弹窗: 投屏下队友倒下时队伍 HUD 还在,
            # 老逻辑的 not in_team() 条件永远不成立 -> 弹窗没人接, 30 秒后挑战失败。
            if not self._revive_popup_after_combat():
                break
            # 点确认复活成功: 等战斗判定重新成立(复活有 1~2 秒起身动画), 再接着打
            resumed = False
            for _ in range(16):
                if self.in_combat():
                    resumed = True
                    break
                self.sleep(0.5)
            if not resumed:
                break

    def _revive_popup_after_combat(self):
        """战斗循环结束后处理复苏弹窗。

        Returns:
            bool: True 表示弹窗还在且已经点掉(角色已被复活, 应该继续打);
                  False 表示没有弹窗, 这一场确实结束了。
        """
        # v3.8.19: 复活弹窗交给刷声骸任务处理, 别在战斗里误判成脱战。
        revive_popup = 'revive_confirm_hcenter_vcenter'
        if not self.find_one(revive_popup, threshold=0.8):
            return False
        if _is_phone_mirror(self):
            # 投屏(手游)里"选择复苏物品"是黑底白字确认框, 队伍 HUD 不会被收起来,
            # in_team() 仍是 True; 原来那句 `and not self.in_team()[0]` 导致永远进不去,
            # 弹窗一直挂着 -> 角色躺尸 -> 挑战失败(用户看到的"打不赢")。
            self.next_frame()
            if not self.find_one(revive_popup, threshold=0.8):
                return False
            logger.info('combat end: 投屏检测到复苏弹窗, 点确认复活继续打')
            self.close_revive_popup()
            return True
        if not self.in_team()[0]:
            self.next_frame()
            if self.find_one(revive_popup, threshold=0.8) and not self.in_team()[0]:
                self.raise_not_in_combat('combat_once ended with revive popup')
        return False

    # ---------------- 排轴（战斗时间轴）模式 ----------------
    def combat_axis_enabled(self):
        """设置 → 云游戏 → 战斗排轴Enable。读不到就当关闭，配置问题不能打断战斗。"""
        try:
            from src.combat.axis_settings import axis_enabled
            return bool(axis_enabled())
        except Exception as error:
            logger.debug(f'combat axis switch read failed: {error}')
            return False

    def _combat_loop_axis(self):
        """按固定排轴打完这一场：返回 True 表示本场已由排轴接管。"""
        from src.combat import axis_settings
        from src.combat.axis_driver import (AxisDriver, AXIS_ATTACK_CLICK_INTERVAL,
                                            AXIS_HEAVY_HOLD_MS, AXIS_COMBAT_CHECK_INTERVAL)
        from src.task import CombatAxis as axis

        mode = axis_settings.mode_for_task(self)
        store = axis_settings.load_axis_store()
        modules = axis.active_modules(store, mode)
        driver = AxisDriver(self)
        clock = axis.RotationClock(
            modules, driver.now(), AXIS_ATTACK_CLICK_INTERVAL,
            axis.active_slot_times(store, mode), axis.active_slot_order(store, mode),
            background_idle=True, start_slot=driver.current_slot())
        runner = axis.AxisRunner(driver, clock, heavy_hold_ms=AXIS_HEAVY_HOLD_MS,
                                 on_event=lambda name, *args: logger.debug(
                                     f'axis event {name} {args}'))
        self.log_info(f'排轴: 按 {mode} 轴开打（{len(modules)} 个模块）')
        next_combat_check = 0.0
        try:
            while True:
                now = driver.now()
                if now >= next_combat_check:
                    # 战斗判定走原逻辑（含云游戏弱判据/重锁），每秒一次，别拖慢输入节奏
                    if not self.in_combat():
                        break
                    next_combat_check = now + AXIS_COMBAT_CHECK_INTERVAL
                if not runner.step(now):
                    break
                self.sleep(axis.AxisRunner.TICK)
        finally:
            driver.release()
        return True

    def _axis_select_slot(self, slot):
        """切到指定角色位并确认。排轴的关键前提：确认不到就不许拿这个位子的轴开打。"""
        index = slot - 1
        try:
            if self.is_adb() or _is_phone_mirror(self):
                if not self.android_switch_by_avatar(index):
                    logger.info(f'排轴: 点{slot}号位头像失败，跳过本轮')
                    return False
                verdict = self.android_confirm_switch(index, timeout=1.8)
                if verdict is True:
                    return True
                if verdict is False:
                    return False
                # 头像被动画/特效挡住时不下结论，用队伍栏整体状态再复核一次
                try:
                    _, current, _ = self.in_team()
                except Exception:
                    return False
                return current == index
            # PC / 云桌面：队伍快捷键 + 头像复核
            self.send_key(str(slot), 65, after_sleep=0.05)
            self.next_frame()
            try:
                _, current, _ = self.in_team()
            except Exception:
                return True
            return current is None or current == index
        except Exception as error:
            logger.warning(f'排轴切人异常 slot={slot}: {error}')
            return False

    def run_in_circle_to_find_echo(self, circle_count=3):
        """通过绕圈移动来尝试拾取声骸。

        Args:
            circle_count (int, optional): 绕圈的次数。默认为 3。

        Returns:
            bool: 如果成功拾取到声骸则返回 True, 否则 False。
        """
        directions = ['w', 'a', 's', 'd']
        step = 0.8
        duration = 0.8
        total_index = 0
        for count in range(circle_count):
            logger.debug(f'running first circle_count{circle_count} circle {total_index} duration:{duration}')
            for direction in directions:
                if total_index > 2 and (total_index + 1) % 2 == 0:
                    if not (count == circle_count - 1 and direction == directions[-1]):
                        duration += step

                if self.send_key_and_wait_f(direction, False, time_out=duration, running=True,
                                            target_text=self.absorb_echo_text()):
                    if self.pick_f():
                        return True
                total_index += 1

    def _oldest_switch_target(self, chars):
        chars = [char for char in chars if char is not None]
        if not chars:
            return None
        return min(chars, key=lambda char: (char.last_switch_in_time, char.index))

    def _unbuffed_support_target(self, candidates, allow_healer=True):
        role_order = ('is_healer', 'is_sub_dps') if allow_healer else ('is_sub_dps',)
        for role in role_order:
            target = self._oldest_switch_target([
                char for char in candidates
                if getattr(char, role) and char.buff_time > 0 and not char.has_buff()
            ])
            if target:
                return target
        return None

    def _switch_rule_3_target(self, candidates, allow_healer=True):
        unbuffed_support = self._unbuffed_support_target(candidates, allow_healer)
        if unbuffed_support:
            return unbuffed_support

        main_dps = [char for char in candidates if char.is_main_dps]
        if main_dps:
            return self._oldest_switch_target(main_dps)

        return self._oldest_switch_target(candidates)

    def _target_has_switch_cd(self, char):
        return char.time_elapsed_accounting_for_freeze(char.last_switch_time) <= 1

    def _log_switch_candidate(self, char, priority):
        buff_active = char.has_buff()
        buff_remaining = self._buff_remaining(char) if buff_active else 0
        switch_cd = char.last_switch_time >= 0 and self._target_has_switch_cd(char)
        logger.debug(
            f'switch selection candidate={char} index={char.index} role={char.char_type} '
            f'priority={priority} buff_active={buff_active} buff_remaining={buff_remaining:.2f} '
            f'buff_time={char.buff_time} last_buff_time={char.last_buff_time:.3f} '
            f'switch_cd={switch_cd} last_switch_time={char.last_switch_time:.3f}')

    def _log_switch_choice(self, current_char, target, has_intro, reason):
        logger.info(
            f'switch selection result current={current_char}({current_char.char_type}) '
            f'target={target}({target.char_type}) has_intro={has_intro} reason={reason}')
        return target

    def _buff_remaining(self, char):
        if char.buff_time <= 0 or not char.has_buff():
            return 0
        return max(0, char.buff_time - char.time_elapsed_accounting_for_freeze(char.last_buff_time))

    def _lowest_buff_remaining_target(self, candidates):
        buffers = [char for char in candidates if not char.is_main_dps and char.buff_time > 0]
        if not buffers:
            return None
        return min(buffers, key=lambda char: (self._buff_remaining(char), char.last_switch_in_time, char.index))

    def _unbuffed_non_main_target(self, current_char, candidates):
        if current_char.is_main_dps or current_char.buff_time <= 0:
            return None
        unbuffed_non_main = [
            char for char in candidates
            if not char.is_main_dps and char.buff_time > 0
               and not char.has_buff()
        ]
        return self._oldest_switch_target(unbuffed_non_main)

    def _choose_intro_switch_target(self, candidates):
        unbuffed_support = self._unbuffed_support_target(candidates)
        if unbuffed_support:
            return unbuffed_support

        role_order = ('is_main_dps', 'is_sub_dps', 'is_healer')
        for char_type in role_order:
            target = self._oldest_switch_target([char for char in candidates if getattr(char, char_type)])
            if target:
                return target
        return None

    def _choose_switch_target_by_buff_time(self, current_char, candidates):
        if not candidates:
            return current_char

        if current_char.is_main_dps:
            lowest_buff_remaining = self._lowest_buff_remaining_target(candidates)
            if lowest_buff_remaining:
                return lowest_buff_remaining

        if self._support_chain_limit_reached(current_char):
            main_dps = [char for char in candidates if char.is_main_dps]
            if main_dps:
                return self._oldest_switch_target(main_dps)

        unbuffed_non_main = self._unbuffed_non_main_target(current_char, candidates)
        if unbuffed_non_main:
            return unbuffed_non_main

        if current_char.is_sub_dps or current_char.is_healer:
            main_dps = [char for char in candidates if char.is_main_dps]
            if main_dps:
                return self._oldest_switch_target(main_dps)

        return self._switch_rule_3_target(candidates)

    def _support_chain_limit_reached(self, current_char):
        """True when a support was itself reached by a support-to-support switch without intro.

        Supports only count as buffed after leaving with full concerto. When they keep
        leaving early, unbuffed supports would hand the field to each other and the
        main DPS never gets a turn, so allow one such hand-off and then return.
        """
        return (not current_char.is_main_dps
                and getattr(self, 'support_chain_without_intro', 0) >= MAX_SUPPORT_CHAIN_WITHOUT_INTRO)

    def _record_switch_chain(self, current_char, switch_to, has_intro):
        if has_intro or current_char.is_main_dps or switch_to.is_main_dps:
            self.support_chain_without_intro = 0
        else:
            self.support_chain_without_intro = getattr(self, 'support_chain_without_intro', 0) + 1

    def _choose_switch_target(self, current_char, has_intro, target_low_con=False):
        candidates = [
            char for char in self.chars
            if char is not None and char != current_char
        ]
        if not candidates:
            return current_char

        prioritized_candidates = []
        locked_healers = []
        for char in candidates:
            switch_priority = char.get_switch_priority(current_char=current_char, has_intro=has_intro,
                                                       target_low_con=target_low_con)
            if char.healer_full_con_switch_locked():
                if switch_priority > SwitchPriority.NO:
                    locked_healers.append(char)
                switch_priority = SwitchPriority.NO
            self._log_switch_candidate(char, switch_priority)
            if switch_priority > SwitchPriority.NO:
                prioritized_candidates.append((switch_priority, char))

        if not prioritized_candidates:
            if locked_healers and (not current_char.is_healer or has_intro):
                target = min(locked_healers, key=lambda char: (
                    char.HEALER_FULL_CON_SWITCH_LOCKOUT
                    - char.time_elapsed_accounting_for_freeze(char.last_full_con_switch_time),
                    char.last_switch_in_time, char.index))
                return self._log_switch_choice(current_char, target, has_intro, 'healer_lockout_fallback')
            return self._log_switch_choice(
                current_char, current_char, has_intro, 'no_candidate_above_no_priority')

        highest_priority = max(priority for priority, _ in prioritized_candidates)
        candidates = [char for priority, char in prioritized_candidates if priority == highest_priority]

        if has_intro:
            if highest_priority >= SwitchPriority.MUST:
                target = self._oldest_switch_target(candidates) or current_char
                return self._log_switch_choice(
                    current_char, target, has_intro, f'priority_{highest_priority}')
            target = self._choose_intro_switch_target(candidates) or current_char
            if target != current_char and not target.is_main_dps and not target.has_buff():
                reason = f'intro_unbuffed_{target.char_type.value.lower()}'
            else:
                reason = 'intro_role_order_main_sub_healer'
            return self._log_switch_choice(current_char, target, has_intro, reason)

        candidates_without_switch_cd = [char for char in candidates if not self._target_has_switch_cd(char)]
        if candidates_without_switch_cd:
            candidates = candidates_without_switch_cd

        chain_limited = self._support_chain_limit_reached(current_char)
        target = self._choose_switch_target_by_buff_time(current_char, candidates)
        if (_is_phone_mirror(self) and target != current_char and not target.is_main_dps
                and not target.has_buff()):
            # 投屏画面读不到协奏环 -> 辅助永远"没上 buff", 选人逻辑会在
            # 主 DPS <-> 无 buff 辅助之间 1.5~2 秒一次横跳(run5 实测 31 次切人,
            # 85 秒耗在切人上), 主 DPS 根本留不住场。同一辅助冷却期内不再被切进去。
            since = time.time() - (getattr(target, 'last_switch_in_time', 0) or 0)
            if since < PHONE_MIRROR_UNBUFFED_SUPPORT_COOLDOWN:
                return self._log_switch_choice(
                    current_char, current_char, has_intro,
                    f'phone_mirror_support_cooldown_keep_field({target} {since:.1f}s)')
        if chain_limited and target.is_main_dps:
            reason = 'support_chain_limit_return_to_main_dps'
        elif target != current_char and not target.is_main_dps and not target.has_buff():
            reason = f'unbuffed_{target.char_type.value.lower()}'
        elif current_char.is_main_dps and not target.is_main_dps:
            reason = 'lowest_support_buff_remaining'
        elif not current_char.is_main_dps and target.is_main_dps:
            reason = 'support_buffs_active_return_to_main_dps'
        else:
            reason = 'fallback_role_order'
        return self._log_switch_choice(current_char, target, has_intro, reason)

    def _apply_intro_flags(self, current_char, switch_to, has_intro):
        switch_to.has_intro = has_intro
        switch_to.has_sub_dps_intro = has_intro and current_char.is_sub_dps

    @staticmethod
    def _android_switch_key_delivered(task, sent) -> bool:
        """投屏下 send_key 明确返回 False 就说明切人键没变成触点, 不能推进下标。"""
        if sent is False and getattr(getattr(task, 'touch', None), 'is_phone_mirror', False):
            return False
        return True

    def _pm_switch_fused(self):
        """投屏切人熔断中? 熔断期间一律不切人, 留在场上输出。"""
        return time.time() < (getattr(self, '_pm_switch_fuse_until', 0.0) or 0.0)

    def _pm_switch_fuse_hit(self, reason):
        """记一次切人失败; 连续失败到阈值就熔断一段时间。"""
        streak = (getattr(self, '_pm_switch_fail_streak', 0) or 0) + 1
        self._pm_switch_fail_streak = streak
        if streak < PHONE_MIRROR_SWITCH_FUSE_FAILS:
            return
        self._pm_switch_fail_streak = 0
        self._pm_switch_fuse_until = time.time() + PHONE_MIRROR_SWITCH_FUSE_SECONDS
        logger.warning(f'手机投屏: 连续 {streak} 次切人失败({reason}), 熔断 '
                       f'{PHONE_MIRROR_SWITCH_FUSE_SECONDS}s 不切人, 留在场上把连招打完')

    def _pm_switch_fuse_reset(self):
        """切人成功: 失败计数与熔断一起清掉。"""
        self._pm_switch_fail_streak = 0
        self._pm_switch_fuse_until = 0.0

    def _pm_switch_target_readable(self):
        """投屏切人前先确认队伍栏读得出当前出战角色。

        读不出还硬切, 只能盲按固定键位(键 1/2 是固定屏幕点, 谁站在那儿就切到谁),
        切完又没法复核, 脚本只好把下标改成目标角色 —— 之后就拿错角色的连招轴
        打怪, 用户看到的就是"角色代码不匹配、像在乱打"。
        返回 (是否可读, 原因)。
        """
        # 实战画面里待命头像经常被伤害数字/特效/技能动画盖住, 单帧几乎必然失败
        # (run9/run10 日志: "可见 1 人"/"头像都认不出" 占了绝大多数)。多抓几帧
        # 重试能显著提高可读率 —— 只要有一帧认全就够切人用, 代价是几十毫秒。
        last_reason = '队伍栏未识别出当前角色'
        for attempt in range(PHONE_MIRROR_TEAM_READ_TRIES):
            try:
                state = self.android_team_state(allow_learn=False)
            except Exception as e:
                last_reason = f'读队伍栏失败 {e}'
                state = {}
            if state.get('current_index') is not None:
                return True, 'ok'
            last_reason = state.get('reason') or last_reason
            if attempt + 1 < PHONE_MIRROR_TEAM_READ_TRIES:
                self.next_frame()
                self.sleep(PHONE_MIRROR_TEAM_READ_INTERVAL)
        return False, last_reason

    def switch_next_char(self, current_char, post_action=None, free_intro=False, target_low_con=False):
        """切换到下一个最优角色。

        Args:
            current_char (BaseChar): 当前角色对象。
            post_action (callable, optional): 切换后执行的动作 (回调函数)。默认为 None。
            free_intro (bool, optional): 是否强制认为拥有入场技 (通常在协奏值满时)。默认为 False。
            target_low_con (bool, optional): 是否优先切换到协奏值较低的角色。默认为 False。
        """
        if _is_phone_mirror(self):
            # 刚按过的 R 可能正在进入动画；真进动画才等，没进就立刻切人。
            self.phone_mirror_check_liberation_animation()
            if getattr(self, 'in_liberation', False):
                logger.info('switch_next_char(phone mirror): 大招动画中，等结束再切人')
                self.phone_mirror_wait_liberation_end()
            if self._pm_switch_fused():
                # 刚连着切人失败过: 这段时间不切人, 把当前角色的连招打完再试。
                logger.debug('switch_next_char(phone mirror): 切人熔断中, 留在场上输出')
                current_char.continues_normal_attack(PHONE_MIRROR_FUSE_ATTACK_SECONDS)
                return
        has_intro = free_intro
        current_con = 0
        self.update_lib_portrait_icon()
        if not has_intro:
            current_con = current_char.get_current_con()
            if current_con > 0.8 and current_con != 1:
                logger.info(f'switch_next_char current_con {current_con:.2f} almost full, sleep and check again')
                self.sleep(0.05)
                self.next_frame()
                current_con = current_char.get_current_con()
            if current_con == 1:
                has_intro = True

        # 手机投屏止血: 协奏环在串流画面里经常读成 0, has_intro 恒 False, 选人逻辑
        # 会在 unbuffed_subdps/healer 之间无限横跳 — 日志里 0.1~0.7s 切一次, 全程
        # 没有时间普攻, 协奏永远攒不满(死循环)。无 intro 时要求当前角色至少上场
        # PHONE_MIRROR_MIN_SWITCH_DWELL 秒才允许再被切出, 逼它先普攻攒协奏。
        # 只在投屏 + 无 intro 生效; 有 intro(正常延奏切人)和 PC/云完全不变。
        if not has_intro and _is_phone_mirror(self):
            last_in = getattr(current_char, 'last_switch_in_time', 0) or 0
            if last_in > 0 and time.time() - last_in < PHONE_MIRROR_MIN_SWITCH_DWELL:
                logger.debug(f'switch_next_char(phone mirror): 当前角色上场不足 '
                             f'{PHONE_MIRROR_MIN_SWITCH_DWELL}s, 先普攻攒协奏不切人')
                current_char.continues_normal_attack(0.2)
                return
        switch_to = self._choose_switch_target(current_char, has_intro, target_low_con=target_low_con)
        if not switch_to or switch_to == current_char:
            logger.warning(f"{current_char} can't find next char to switch to, performing too fast add a normal attack")
            current_char.continues_normal_attack(0.2)
            return
        if (not has_intro and _is_phone_mirror(self)
                and not switch_to.is_main_dps and not switch_to.is_sub_dps):
            readable, why = self._pm_switch_target_readable()
            if not readable:
                # 切辅助/治疗时, 队伍栏读不出当前出战角色就只能盲按固定键位:
                # 键 1/2 是固定屏幕点, 谁站在那儿就切到谁, 切完也没法复核 ->
                # 后面拿错角色的连招轴打怪。这种"为了上 buff 而盲切"的收益是负的,
                # 宁可这一轮不切人。
                # 切回主 DPS / 副 DPS 不放这个门禁: 那时留在治疗身上才是最亏的
                # (实测卡在维里奈身上整场不放输出), 盲切过去就算落错人也是输出了的
                # 角色, 等队伍栏认出来再纠正下标。
                logger.info(f'switch_next_char(phone mirror): 队伍栏认不出当前角色({why}), '
                            f'本次不切辅助, 留在 {current_char} 继续输出')
                self._pm_switch_fuse_hit(f'队伍栏不可读: {why}')
                current_char.continues_normal_attack(PHONE_MIRROR_FUSE_ATTACK_SECONDS)
                return
        self._apply_intro_flags(current_char, switch_to, has_intro)
        logger.info(
            f'switch_next_char {current_char}({current_char.char_type}) -> {switch_to}({switch_to.char_type}) '
            f'has_intro {switch_to.has_intro} has_sub_dps_intro {switch_to.has_sub_dps_intro} '
            f'current_con {current_con}')
        # if self.debug:
        #     self.screenshot(f'switch_next_char_{current_con}')
        from src.char.ShoreKeeper import ShoreKeeper
        last_click = 0
        tried_keys = set()
        avatar_tries = 0
        start = time.time()
        while True:
            if _is_phone_mirror(self) and time.time() - start > PHONE_MIRROR_SWITCH_BUDGET:
                # 头像识别失配时这里会一直重试到 10 秒上限, 期间一次输出都没有。
                # 放弃切换留在当前角色打, 比"为了切人空转 10 秒"更划算。
                logger.warning(
                    f'switch_next_char(phone mirror): 切人超预算 {PHONE_MIRROR_SWITCH_BUDGET}s 仍未切到 '
                    f'{switch_to}, 放弃本次切人, 留在 {current_char} 继续输出')
                self._pm_switch_fuse_hit('切人超预算')
                current_char.continues_normal_attack(0.6)
                return
            in_team, current_index, _ = self.in_team()
            already_switched = in_team and current_index == switch_to.index
            if not already_switched and not (isinstance(switch_to, ShoreKeeper) and has_intro):
                self.check_combat()
            now = time.time()
            if self.is_adb():
                # 安卓端用脚本维护的逻辑下标, 不依赖 in_team() 的画面判定 ——
                # 切人/intro 动画期间 HUD 圆形头像会短暂消失, in_team_android()
                # 会返回 -1, 用它会让下面 current_index 判定永远失败并等 10 秒
                # 抛 failed switch chars, 表现为切人卡死/战斗反复中断。
                current_index = getattr(self, '_android_current_index', 0)
                in_team = True
            else:
                _, current_index, _ = self.in_team()
            if in_team and current_index == current_char.index:
                self.update_lib_portrait_icon()
                if not has_intro and current_char.is_con_full():
                    self.sleep(0.02)
                    if current_char.is_con_full():
                        has_intro = True
                        switch_to = self._choose_switch_target(current_char, has_intro,
                                                               target_low_con=target_low_con)
                        if not switch_to or switch_to == current_char:
                            logger.warning(
                                f"{current_char} can't find next char to switch to after intro "
                                f"refresh, performing too fast add a normal attack")
                            current_char.continues_normal_attack(0.2)
                            return
                        logger.info(
                            f'switch_next_char refreshed target after intro became available: '
                            f'{switch_to}')
                self._apply_intro_flags(current_char, switch_to, has_intro)
                if has_intro:
                    current_char.f_break(check_f_on_switch=True)
            if not already_switched:
                if switch_to.wait_switch():
                    self.click()
                    self.sleep(0.1)
                    continue
                if now - last_click > 0.1:
                    if ((self.is_adb() or _is_phone_mirror(self)) and avatar_tries < 3
                            and self.android_switch_by_avatar(switch_to.index)):
                        # 手机投屏: 直接点目标角色的头像(实时识别), 不按固定键位。
                        # 手游队伍栏头像会随出战角色换位置, 固定键切过去常常是别人,
                        # 之后就会拿错角色的连招轴打 —— 用户看到的"乱打"。
                        avatar_tries += 1
                        last_click = now
                        # 点出去 != 游戏收到了。触点没命中/被特效顶掉时这一下是静默
                        # 失败的, 以前点完就把 _android_current_index 改成目标角色,
                        # 下面 is_adb() 分支又无条件采信这个下标, 于是"没切过去"
                        # 也照样报成功 —— 后面用错角色的连招轴打怪。
                        # 现在改成"点完再识别一次确认", 时间窗写法见
                        # BaseWWTask.android_confirm_switch。
                        verdict = self.android_confirm_switch(switch_to.index, timeout=1.2)
                        if verdict is False:
                            logger.warning(
                                f'switch_next_char: 点头像没切到 {switch_to}, 不推进下标'
                                f'(仍是 {getattr(self, "_android_current_index", 0)}), 重试')
                            self.sleep(0.15)
                            continue
                        if verdict is None:
                            self.log_debug(
                                f'switch_next_char: 切人动画期间队伍栏未刷新, 先按已切到 '
                                f'{switch_to} 处理, 随后由 in_team 复核')
                        self._android_current_index = switch_to.index
                        self.sleep(0.05)
                        continue
                    if self.is_adb():
                        # 安卓端 MuMu 只有 1/2 两颗切换键, 映射按配置的编队动态
                        # 推导(键 1 -> 编队靠后的非出战队友), 不做战斗中的画面
                        # 识别(用户要求: 战斗特效会干扰 OCR, 以编队为准)。
                        # 发键后推进脚本维护的逻辑下标, 否则下面
                        # `current_index != switch_to.index` 会一直成立, 10 秒后
                        # 抛 raise_not_in_combat('failed switch chars')。
                        switch_key = self.android_switch_key(switch_to.index, exclude=tried_keys)
                        sent = self.send_key(switch_key)
                        tried_keys.add(switch_key)
                        if not self._android_switch_key_delivered(self, sent):
                            # 手机投屏下切人键没校准就是白按。以前无条件推进
                            # _android_current_index, 后面会用错角色的连招打,
                            # 看起来就是"所有角色都只会普攻+偶尔技能"。
                            logger.warning(
                                f'switch_next_char(android): 切人键 {switch_key} 没发出去, '
                                f'不推进当前角色下标(仍是 {getattr(self, "_android_current_index", 0)})')
                            if _is_phone_mirror(self):
                                # 键位被校准到和别人的头像重合时输入层会直接拒发
                                # (见 phone_mirror_desktop._switch_key_blocked)。
                                # 再循环下去只是把 3.5 秒预算耗完, 期间零输出,
                                # 所以立刻放弃这次切人, 留在场上打。
                                logger.warning('switch_next_char(phone mirror): 切人键不可用'
                                               '(校准重合/未校准), 放弃本次切人')
                                self._pm_switch_fuse_hit('切人键不可用')
                                current_char.continues_normal_attack(0.6)
                                return
                            continue
                        # 发出去也要验: 键位映射是按编队推导的, 两个键可能落在同一个
                        # 头像上, 发成功不等于切成功。验不过就换另一颗键, 不推进下标。
                        if self.android_confirm_switch(switch_to.index, timeout=0.9) is False:
                            logger.warning(
                                f'switch_next_char(android): 切人键 {switch_key} 按下后队伍栏仍是 '
                                f'{self.android_current_char_name()}, 换另一颗键重试')
                            continue
                        self._android_current_index = switch_to.index
                        self.log_debug(f'switch_next_char(android): key {switch_key}, '
                                       f'logical index -> {switch_to.index}')
                    else:
                        self.send_key(switch_to.index + 1)
                    self.sleep(0.001)
                    last_click = now
                    self.log_debug('switch not detected, send click')
                    self.click()
                    self.sleep(0.001)
                in_team, current_index, _ = self.in_team()
            if self.is_adb():
                # 安卓端始终用脚本维护的逻辑下标, in_team() 在切人动画期间
                # 会因 HUD 圆形头像消失返回 -1, 不能用它判定切人是否完成。
                current_index = getattr(self, '_android_current_index', 0)
            if not in_team and not self.is_adb():
                # PC/云游戏: in_team() 不可靠时用 HUD 等待动画结束。
                logger.info(f'not in team while switching chars_{current_char}_to_{switch_to} {now - start}')
                # if self.debug:
                #     self.screenshot(f'not in team while switching chars_{current_char}_to_{switch_to} {now - start}')
                # Intro animations can briefly hide the whole party HUD.
                # Wait for it to return before deciding that combat ended.
                if now - start > self.switch_char_time_out:
                    self.raise_not_in_combat(
                        f'switch too long failed chars_{current_char}_to_{switch_to}, {now - start}')
                self.next_frame()
                continue
            if self.is_adb() and not in_team:
                # 安卓端(手游 UI): 切人/intro 动画期间右上角圆形头像和雷达会
                # 短暂变化, in_android_world() 判定为 False, 但脚本维护的
                # _android_current_index 是可靠的(发键后立即推进)。此时不能
                # 因为 HUD 短暂消失就等 5 秒再 raise_not_in_combat —— 那会
                # 每次切人都中断战斗, 表现为"MuMu 不战斗/打着打着停了"。
                # 逻辑下标已在发键后推进, 直接走下面 current_index 判定即可。
                self.log_debug(f'switch_next_char(android): in_team false during animation, '
                               f'use logical index={current_index}')
            if current_index != switch_to.index:
                if now - start > 10:
                    if self.debug:
                        self.screenshot(f'switch_not_detected_{current_char}_to_{switch_to}')
                    self.raise_not_in_combat('failed switch chars')
            else:
                self.in_liberation = False
                self._pm_switch_fuse_reset()
                if not has_intro:
                    current_char.f_break(check_f_on_switch=True)
                current_char.switch_out(con_full=has_intro)
                switch_to.is_current_char = True
                switch_to.last_switch_in_time = time.time()
                self._record_switch_chain(current_char, switch_to, has_intro)
                if has_intro:
                    current_time = time.time()
                    self.add_freeze_duration(current_time, switch_to.intro_motion_freeze_duration, -100)
                    current_char.last_outro_time = current_time
                break
            self.next_frame()

        if post_action:
            logger.debug(f'post_action {post_action}')
            post_action(switch_to, has_intro)
        logger.info(f'switch_next_char end {(current_char.last_switch_time - start):.3f}s')

    def find_mouse_forte(self):
        # 投屏低清: 回路图标二值化后匹配分下降, 0.6 会把"已满"判成没满 -> 不放重击。
        threshold = 0.48 if _is_phone_mirror(self) else 0.6
        return self.find_one('mouse_forte', horizontal_variance=0.025, vertical_variance=0.015,
                             threshold=threshold, frame_processor=binarize_for_matching)

    def find_e_forte(self):
        threshold = 0.48 if _is_phone_mirror(self) else 0.6
        return self.find_one('e_forte', horizontal_variance=0.025, threshold=threshold,
                             frame_processor=lambda img: binarize_for_matching(img, 220))

    def get_liberation_key(self):
        """获取共鸣解放技能的按键。

        Returns:
            str: 共鸣解放技能的按键字符串。
        """
        return self.key_config['Liberation Key']

    def get_echo_key(self):
        """获取声骸技能的按键。

        Returns:
            str: 声骸技能的按键字符串。
        """
        return self.key_config['Echo Key']

    def get_resonance_key(self):
        """获取共鸣技能的按键。

        Returns:
            str: 共鸣技能的按键字符串。
        """
        return self.key_config['Resonance Key']

    def has_resonance_cd(self):
        """检查共鸣技能是否在冷却中。

        Returns:
            bool: 如果在冷却中则返回 True, 否则 False。
        """
        return self.has_cd('resonance')

    def has_cd(self, box_name, char_index=None):
        """检查指定UI区域是否处于冷却状态 (通过检测特定颜色的点和数字)。

        Args:
            box_name (str): UI区域的名称 (例如 'resonance', 'echo', 'liberation')。

        Returns:
            bool: 如果在冷却中则返回 True, 否则 False。
        """
        return self.get_cd(box_name, char_index) > 0.2

    def get_current_char(self, raise_exception=False) -> BaseChar:
        """获取当前操作的角色对象。

        Args:
            raise_exception (bool, optional): 如果找不到当前角色是否抛出异常。默认为 True。

        Returns:
            BaseChar: 当前角色对象 (`BaseChar`) 或 None。
        """
        for char in self.chars:
            if char and char.is_current_char:
                return char
        # 安卓端(MuMu)队伍栏是圆形头像, 无法从画面读出当前出战角色下标。
        # 若 load_chars() 尚未运行或角色对象被重置, is_current_char 会全部为 False,
        # 直接返回 None 会让 combat_once() 的 .perform() / refresh_cd() 的 .index
        # 抛 AttributeError, 战斗刚进入就崩溃。这里按脚本维护的逻辑下标兜底选一个
        # 角色, 保证战斗链路永远拿得到当前角色对象。
        if self.is_adb():
            index = getattr(self, '_android_current_index', 0)
            if not isinstance(index, int) or not 0 <= index < len(self.chars):
                index = 0
            fallback = self.chars[index]
            if fallback is None:
                fallback = next((c for c in self.chars if c is not None), None)
            if fallback is not None:
                fallback.is_current_char = True
                self.log_debug(f'get_current_char(android): fallback to {fallback} index={fallback.index}')
                return fallback
        if raise_exception and not self.in_team()[0]:
            self.raise_not_in_combat('can find current char!!')
        # self.load_chars()
        return None

    def combat_end(self):
        """战斗结束时调用的清理方法。"""
        current_char = self.get_current_char(raise_exception=False)
        if current_char:
            current_char.on_combat_end(self.chars)
        for char in self.chars:
            if char:
                char.reset_state()

    def switch_healer(self):
        if self.switch_healer_enabled():
            current_char = self.get_current_char()
            has_healer = any(
                char and char.is_healer
                and char.get_switch_priority(current_char=current_char, has_intro=False)
                > SwitchPriority.NO
                for char in self.chars
            )
            if current_char and not current_char.is_healer and has_healer:
                current_char.switch_other_char(allow_auto_combat=True)

    def switch_healer_enabled(self):
        config_task = self
        if not self.owns_switch_healer_config:
            from src.task.AutoCombatTask import AutoCombatTask
            config_task = self.get_task_by_class(AutoCombatTask)
        return bool(config_task and config_task.config.get('Switch to Healer before and after Combat'))

    def _cloud_combat_check_failed(self):
        """云游戏: 单帧检测失败不立刻退出, 连续失败超过宽限才确认脱战。

        大招动画结束、技能特效切换时, 锁定图标和血条可能同一帧消失, 目标标记
        其实还在(任务没完成)。旧代码一帧 False 就 raise NotInCombatException,
        表现为"正打着就停了"。
        """
        if self.in_combat():
            self._cloud_check_false_since = 0
            return False
        now = time.monotonic()
        since = getattr(self, '_cloud_check_false_since', 0)
        if not since:
            self._cloud_check_false_since = now
            return False
        return now - since >= CLOUD_CHECK_FALSE_GRACE

    def _combat_check_failed(self):
        browser = getattr(self, 'is_browser', lambda: False)()
        return self._cloud_combat_check_failed() if browser else not self.in_combat()

    def sleep_check(self):
        """休眠指定时间, 并在休眠前后检查战斗状态。

        Args:
            timeout (float): 休眠的秒数。
            check_combat (bool, optional): 是否在休眠前检查战斗状态。默认为 True。
        """
        if self.skip_combat_check:
            return
        # self.log_debug(f'sleep_check {self._in_combat}')
        if self._in_combat:
            self.next_frame()
            if self._combat_check_failed():
                self.raise_not_in_combat('sleep check not in combat')

    def check_combat(self):
        """检查当前是否处于战斗状态, 如果不是则抛出异常。"""
        if self.skip_combat_check:
            return
        if self._in_combat and self._combat_check_failed():
            # if self.debug:
            #     self.screenshot('not_in_combat_calling_check_combat')
            self.raise_not_in_combat('combat check not in combat')

    def set_key(self, key, box):
        current_key = self.key_config.get(key)
        # If the user explicitly configured mouse4, mouse5 or xbutton, never override it
        if current_key and current_key.lower() in ['mouse4', 'mouse5', 'xbutton1', 'xbutton2']:
            return
        best = self.find_best_match_in_box(box, ['t', 'e', 'r', 'q'], threshold=0.7)
        logger.debug(f'set_key best match {key}: {best}')
        if best and best.name != self.key_config[key]:
            self.key_config[key] = best.name
            self.log_info(self.tr('set_key {key} to {name}').format(key=key, name=best.name))

    def has_short_action(self):
        """是否有短动作条"""
        return self.find_one(self.get_target_names()[0], box='target_box_short', threshold=0.6)

    def load_hotkey(self, force=False):
        """加载或自动设置游戏内技能热键。

        Args:
            force (bool, optional): 是否强制重新加载热键。默认为 False。
        """
        if not self.hot_key_verified or force:
            self.hot_key_verified = True
            scale = 1.2
            if not self.has_short_action():
                # self.set_key('Resonance Key', self.get_box_by_name('e').scale(scale))
                self.set_key('Echo Key', self.get_box_by_name('r').scale(scale))
                self.set_key('Liberation Key', self.get_box_by_name('q').scale(scale))
                # self.set_key('Tool Key', self.get_box_by_name('t').scale(scale))

            self.info_set('Liberation Key', self.get_liberation_key())
            # self.info_set('Resonance Key', self.get_resonance_key())
            self.info_set('Echo Key', self.get_echo_key())
            # self.info_set('Tool Key', self.key_config['Tool Key'])
        return self.key_config

    def has_char(self, char_cls):
        for char in self.chars:
            if isinstance(char, char_cls):
                return char

    def load_chars(self):
        """加载队伍中的角色信息。"""
        self.load_hotkey()
        if (getattr(getattr(self, 'touch', None), 'is_phone_mirror', False)
                and not getattr(self, '_phone_mirror_keymap_logged', False)):
            # 角色连招全靠这些触点。启动时把已校准键打出来, 缺键直接告警,
            # 用户不用再从"只会普攻"反推是哪颗技能键没绑。
            self._phone_mirror_keymap_logged = True
            try:
                from src import phone_mirror_keymap as keymap
                self.log_info(f'手机投屏键位: {keymap.describe()}')
                missing = [name for name, _label in keymap.CALIBRATION_KEYS
                           if keymap.lookup(name) is None]
                # 用户可能把大招/声骸/共鸣绑到自定义键, 那些键不在校准表里,
                # 以前既不会提示也不会发触点 —— "满能量不放大招"很难定位。
                for getter in (self.get_liberation_key, self.get_echo_key,
                               self.get_resonance_key):
                    try:
                        key = getter()
                    except Exception:
                        continue
                    if key and str(key) not in missing and keymap.lookup(key) is None:
                        missing.append(str(key))
                if missing:
                    self.log_warning('手机投屏未校准的键: ' + ', '.join(missing)
                                     + '；这些技能在投屏下不会生效，请点「校准键位」补齐')
                if (all(keymap.lookup(k) is not None for k in keymap.DIRECTION_KEYS)
                        and keymap.joystick_layout() is None):
                    self.log_warning('手机投屏 WASD 校准点不构成摇杆，已停用拖动以防划屏；'
                                     '请重新点「自动定位按钮」或按上/下/左/右手动校准')
            except Exception as e:
                logger.debug(f'phone mirror keymap status failed: {e}')
        in_team, current_index, count = self.in_team()
        if not in_team:
            return
        previous_char_identity = self._char_identity(self.chars)
        if self.is_adb():
            # 安卓端: 编队锁定/手填编队优先 —— 手游右上角是圆形头像(比 PC 大约
            # 1.7 倍), PC 头像模板固定尺度直接匹配必然弱匹配(实测同一队 2 秒内
            # 读出 4 种组合, char_type 乱漂导致切人/奶妈逻辑全废)。锁定后完全
            # 跳过画面识别(用户要求"编队为准、战斗期间不识别")。
            if not self.load_chars_android(current_index):
                return
        else:
            # self.log_info('load chars')
            self.chars[0] = get_char_by_pos(self, self.get_box_by_name('box_char_1'), 0, safe_get(self.chars, 0))
            self.chars[1] = get_char_by_pos(self, self.get_box_by_name('box_char_2'), 1, safe_get(self.chars, 1))

            if count == 3:
                new_char = get_char_by_pos(self, self.get_box_by_name('box_char_3'), 2, safe_get(self.chars, 2))
                if len(self.chars) == 2:
                    self.chars.append(new_char)
                else:
                    self.chars[2] = new_char
            else:
                if len(self.chars) == 3:
                    self.chars = self.chars[:2]
                    logger.info(f'team size changed to 2')

        apply_team_char_classes(self, self.chars)

        for char in self.chars:
            if char is not None:
                char.reset_state()
                if char.index == current_index:
                    char.is_current_char = True
                else:
                    char.is_current_char = False
        self.combat_start = time.time()
        self.support_chain_without_intro = 0
        if len(self.chars) >= 2:
            if self._char_identity(self.chars) != previous_char_identity:
                translated_names = []
                for c in self.chars:
                    if c is not None:
                        if hasattr(c, 'ensure_display_form'):
                            c.ensure_display_form()
                        official_name = getattr(c, 'display_name', None) or mismatched_names.get(
                            c.name, c.name
                        )
                        # 单元测试时 self._app 为 None，此时不进行翻译，直接回传原名
                        translated_name = self.tr(official_name) if self._app is not None else official_name
                        translated_names.append(translated_name)
                self.info_set('Chars', ', '.join(translated_names))
                for c in self.chars:
                    self.log_info(self.tr('loaded chars success {c} {confidence}').format(c=c, confidence=c.confidence))
            return True

    @staticmethod
    def _char_identity(chars):
        return tuple((char.char_name, char.name) if char is not None else None for char in chars)

    def load_chars_android(self, current_index):
        """安卓端角色加载: 编队锁定优先, 失败时退回上游 PC 框模板识别。

        身份来源优先级:
          1. 全局配置 'MuMu 安卓 Config'->'MuMu 编队'(用户手填, 编队为准);
          2. 投票锁定的编队(队伍栏缩放识别, 连续一致后锁定);
          3. 首次无锁定时先做一次缩放识别并投票, 多数票先顶上;
          4. 全部失败 -> 退回上游 get_char_by_pos(PC 框)老行为, 保证战斗不中断。
        """
        try:
            identity = self.android_locked_team_identity()
            if identity and not getattr(self, '_manual_team_logged', False):
                # 让用户在日志里能直接看到手机投屏确实吃了手填编队, 不用猜。
                self._manual_team_logged = True
                try:
                    from src.char.CharFactory import canonical_display_name
                    shown = ', '.join(canonical_display_name(n) for n in identity if n)
                    self.log_info(f'手动编队生效(MuMu 安卓 Config, 手机投屏同样适用): {shown}')
                except Exception:
                    pass
            if identity is None:
                identity = self.android_detect_team_identity()
        except Exception as e:
            # 识别环节任何异常都不能炸掉 load_chars(自恢复要求): 记日志后走兜底
            self.log_error(f'android team identity failed, fallback to upstream: {e}')
            identity = None
        if identity and len([name for name in identity if name]) >= 2:
            if self.android_build_chars_from_identity(tuple(identity), current_index):
                return True
        # 兜底: 上游老路径(PC box_char 框模板识别)。手游头像比 PC 大约 1.7 倍,
        # 这条路径识别会抖动, 但至少保持战斗可用, 且仍能拿到技能/键位信息。
        logger.warning('安卓/投屏编队身份不足或识别失败, 回退 PC 头像模板; '
                       '角色类可能降级为通用连招, 建议手填编队或点「识别当前编队」')
        self.chars[0] = get_char_by_pos(self, self.get_box_by_name('box_char_1'), 0, safe_get(self.chars, 0))
        self.chars[1] = get_char_by_pos(self, self.get_box_by_name('box_char_2'), 1, safe_get(self.chars, 1))
        count = self.android_team_size()
        if count == 3:
            new_char = get_char_by_pos(self, self.get_box_by_name('box_char_3'), 2, safe_get(self.chars, 2))
            if len(self.chars) == 2:
                self.chars.append(new_char)
            else:
                self.chars[2] = new_char
        elif len(self.chars) == 3:
            self.chars = self.chars[:2]
        return True

    @staticmethod
    def should_update(the_char, old_char):
        """判断是否应该更新角色对象 (例如, 识别到新角色或角色类型变化)。

        Args:
            the_char (BaseChar): 新的角色对象。
            old_char (BaseChar): 旧的角色对象。

        Returns:
            bool: 如果需要更新则返回 True, 否则 False。
        """
        return (type(the_char) is BaseChar and old_char is None) or (
                type(the_char) is not BaseChar and old_char != the_char)

    def box_resonance(self):
        """获取共鸣技能冷却UI区域的盒子对象。

        Returns:
            Box: 盒子对象。
        """
        return self.get_box_by_name('box_resonance_cd')

    def get_resonance_cd_percentage(self):
        """获取共鸣技能冷却UI区域白色像素百分比。

        Returns:
            float: 白色像素百分比。
        """
        return self.calculate_color_percentage(white_color, self.get_box_by_name('box_resonance_cd'))

    def get_resonance_percentage(self):
        """获取共鸣技能UI区域可用状态的白色像素百分比。

        Returns:
            float: 白色像素百分比。
        """
        return self.calculate_color_percentage(white_color, self.get_box_by_name('box_resonance'))

    def is_con_full(self):
        """检查当前角色的协奏值是否已满。

        Returns:
            bool: 如果协奏值已满则返回 True, 否则 False。
        """
        return self.get_current_con() == 1

    def _ensure_ring_index(self):
        """确保当前角色协奏值环的颜色索引已识别。

        Returns:
            int: 协奏值环的颜色索引。
        """
        if self.get_current_char().ring_index < 0:
            box = self.get_con_box()

            tolerance = cloud_con_tolerance(self)
            best_index = 0
            best_percentage = 0
            for i in range(len(con_colors)):
                percent = self.calculate_color_percentage(widen_color_range(con_colors[i], tolerance), box)
                if percent > best_percentage:
                    best_percentage = percent
                    best_index = i
            self.get_current_char().ring_index = best_index
            self.log_debug(
                f'_ensure_ring_index {self.get_current_char()} to {self.get_current_char().ring_index} {con_templates[best_index]}')
        return self.get_current_char().ring_index

    def get_con_box(self):
        """获取协奏值能量环的UI区域盒子对象。

        Returns:
            Box: 盒子对象。
        """
        if self.is_adb():
            x1, y1, x2, y2 = ANDROID_CON_BOX
            return self.box_of_screen_scaled(3840, 2160, x1, y1, x2, y2, name='con_full_android',
                                             hcenter=True)
        return self.box_of_screen_scaled(3840, 2160, 1431, 1942, 1557, 2068, name='con_full',
                                         hcenter=True)

    def get_current_con(self):
        """获取当前角色的协奏值百分比。

        The concerto bar is a coloured arc on a grey track. It does not fill as a
        single clockwise sweep, so the value is the share of the ring's angle
        covered by element-coloured pixels. This needs no per-resolution
        calibration and counts short arcs that a minimum-area filter would drop.

        Returns:
            float: 协奏值百分比 (0.0 到 1.0)。只有整圈都被覆盖时才返回 1。
        """
        box = self.get_con_box()
        target_index = self._ensure_ring_index()
        phone_mirror = _is_phone_mirror(self)
        frame = box.crop_frame(self.frame)
        percent = self.measure_con_arc(
            frame, target_index,
            tolerance=PHONE_MIRROR_CON_TOLERANCE if phone_mirror else 0,
            full_ratio=PHONE_MIRROR_CON_FULL_RATIO if phone_mirror else 1.0)
        box.confidence = percent
        self.draw_boxes(f'is_con_full_{self}', box)
        return percent

    def measure_con_arc(self, image, ring_index, tolerance=0, full_ratio=1.0):
        """Return the fraction (0..1) of the concerto ring covered by its element colour.

        Args:
            image (numpy.ndarray): BGR crop of the con box (``get_con_box``).
            ring_index (int): Index into ``con_colors`` / ``Elements``.
            tolerance (int): 颜色容差, 云/投屏压缩链路 > 0, PC/MuMu 为 0。
            full_ratio (float): 视为"整圈闭合"的覆盖比例, 投屏 < 1。
        """
        if image is None or image.size == 0 or ring_index < 0:
            return 0
        h, w = image.shape[:2]
        if h < CON_REFERENCE_HEIGHT:
            # Below 1080p the band is too thin to put enough pixels in every bin,
            # so a full ring would never read as full.
            scale = CON_REFERENCE_HEIGHT / h
            image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
            h, w = image.shape[:2]
        center_y, center_x = (h - 1) / 2, (w - 1) / 2
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
        yy, xx = np.mgrid[0:h, 0:w]
        distance = np.hypot(yy - center_y, xx - center_x)
        band = (distance >= h * CON_RING_INNER_RATIO) & (distance <= h * CON_RING_OUTER_RATIO + 1)
        hue_diff = np.abs(hsv[..., 0].astype(np.int16) - con_hues[ring_index])
        hue_diff = np.minimum(hue_diff, 180 - hue_diff)
        hue_tol = CON_HUE_TOLERANCE + tolerance
        min_sat = max(0, CON_MIN_SATURATION - tolerance * 4)
        min_val = max(0, CON_MIN_VALUE - tolerance * 4)
        min_pixels = max(1, CON_MIN_PIXELS_PER_BIN - (tolerance // 7))
        mask = (band & (hue_diff <= hue_tol) & (hsv[..., 1] >= min_sat)
                & (hsv[..., 2] >= min_val))
        angles = (np.degrees(np.arctan2(xx - center_x, center_y - yy)) + 360) % 360
        bin_size = 360 / CON_ANGLE_BINS
        counts = np.bincount((angles[mask] / bin_size).astype(int) % CON_ANGLE_BINS,
                             minlength=CON_ANGLE_BINS)
        covered = counts >= min_pixels
        if covered.all():
            return 1
        if not covered.any():
            return 0
        # Bridge single-bin gaps left by the white tick marks crossing the ring.
        bridged = covered.copy()
        for i in range(CON_ANGLE_BINS):
            if not covered[i] and covered[i - 1] and covered[(i + 1) % CON_ANGLE_BINS]:
                bridged[i] = True
        ratio = float(bridged.sum()) / CON_ANGLE_BINS
        if ratio >= full_ratio:
            return 1
        return min(ratio, 0.99)

    def update_lib_portrait_icon(self):
        # self.ensure_con_lib_boxes()
        for i in range(len(self.chars)):
            char_index = i + 1
            char = self.chars[i]
            if not char.is_current_char and char.ring_index >= 0 and not char._liberation_available:
                box = self.get_box_by_name("lib_mark_char_{}".format(char_index))
                threshold = 0.8
                if getattr(getattr(self, 'touch', None), 'is_phone_mirror', False):
                    threshold = PHONE_MIRROR_LIB_READY_THRESHOLD
                match = self.find_one(lib_ready_templates[char.ring_index], box=box, threshold=threshold)
                if match:
                    char._liberation_available = True
                    self.log_debug('checking liberation_available by template {} {}'.format(char, match))
                    # self.screenshot('liberation_available_{}_{}_{}'.format(char, match.name, match.confidence))


white_color = {  # 用于检测UI元素可用状态的白色颜色范围。
    'r': (253, 255),  # Red range
    'g': (253, 255),  # Green range
    'b': (253, 255)  # Blue range
}

con_colors = [  # 不同角色属性的协奏值能量环的颜色范围列表。
    {
        'r': (205, 235),
        'g': (190, 222),  # for yellow spectro
        'b': (90, 130)
    },
    {
        'r': (150, 190),  # Red range
        'g': (95, 140),  # Green range for purple electric
        'b': (210, 249)  # Blue range
    },
    {
        'r': (200, 230),  # Red range
        'g': (100, 130),  # Green range    for red fire
        'b': (75, 105)  # Blue range
    },
    {
        'r': (60, 95),  # Red range
        'g': (150, 180),  # Green range    for blue ice
        'b': (210, 245)  # Blue range
    },
    {
        'r': (70, 110),  # Red range
        'g': (215, 250),  # Green range    for green wind
        'b': (155, 190)  # Blue range
    },
    {
        'r': (190, 220),  # Red range
        'g': (65, 105),  # Green range    for havoc
        'b': (145, 175)  # Blue range
    }
]

def _con_color_hue(color_range):
    center = np.uint8([[[sum(color_range['b']) // 2, sum(color_range['g']) // 2, sum(color_range['r']) // 2]]])
    return int(cv2.cvtColor(center, cv2.COLOR_BGR2HSV)[0, 0, 0])


con_hues = [_con_color_hue(color_range) for color_range in con_colors]  # OpenCV hue (0-179) per element
MAX_SUPPORT_CHAIN_WITHOUT_INTRO = 1  # support-to-support switches without intro before returning to main DPS
CON_RING_INNER_RATIO = 0.35119  # ring band radius as a fraction of the con box height
CON_RING_OUTER_RATIO = 0.42261
CON_ANGLE_BINS = 72  # 5 degrees per bin
CON_HUE_TOLERANCE = 8
CON_MIN_SATURATION = 100  # filled arc ~130-160; the empty grey track is ~40-65
CON_MIN_VALUE = 170  # filled arc ~215-235; the empty track is ~120-170
CON_MIN_PIXELS_PER_BIN = 3
CON_REFERENCE_HEIGHT = 63  # con box height at 1080p, where the values above were calibrated

# 云鸣潮(浏览器)抓的是 WebRTC 视频流, 4:2:0 色度抽稀 + 有损压缩会让协奏环颜色偏移,
# 原本只有约 30 宽的 RGB 区间极易漏检/误检 -> 协奏值算错 -> intro 预判错 -> 乱切人。
# 云模式对每个通道区间向外放宽 CLOUD_CON_COLOR_TOLERANCE, 本地客户端/MuMu 保持原样(零影响)。
CLOUD_CON_COLOR_TOLERANCE = 10


def widen_color_range(color_range, tolerance):
    """把颜色区间每个通道向外放宽 tolerance (clamp 到 0..255), 返回新字典。"""
    if not tolerance:
        return color_range
    widened = {}
    for channel, (low, high) in color_range.items():
        widened[channel] = (max(0, low - tolerance), min(255, high + tolerance))
    return widened


def _is_phone_mirror(task):
    return getattr(getattr(task, 'touch', None), 'is_phone_mirror', False) is True


def cloud_con_tolerance(task):
    """云游戏浏览器 / 手机投屏返回颜色容差, 其余情况返回 0 (PC/MuMu 零影响)。

    两种压缩链路都会让协奏环颜色偏移: 云是 WebRTC 4:2:0 有损, 投屏是
    NectarLink 串流。原来只有云放宽, 投屏端 current_con 恒 0 导致高频横跳、
    大招不触发; 现在投屏用单独的 (更大的) 容差。
    """
    executor = getattr(task, '_executor', None) or getattr(task, 'executor', None)
    if executor is None:
        return 0
    try:
        if _is_phone_mirror(task):
            return PHONE_MIRROR_CON_TOLERANCE
        return CLOUD_CON_COLOR_TOLERANCE if task.is_browser() else 0
    except Exception:
        return 0


con_templates = [  # 协奏值能量环的模板名称列表 (对应 `con_colors`)。
    'con_spectro',
    'con_electric',
    'con_fire',
    'con_ice',
    'con_wind',
    'con_havoc',
]

lib_ready_templates = [  # 头像右边大招可用对号
    'lib_ready_spectro',  # 3
    'lib_ready_electric',  # 3
    'lib_ready_fire',  # 2
    'lib_ready_ice',  # 2
    'lib_ready_wind',  # 1
    'lib_ready_havoc',  # 3
]

con_full_templates = [  # 头像右边表示当前角色 协奏满
    'con_full_spectro',  # 3
    'con_full_electric',  # 3
    'con_full_fire',  # 2
    'con_full_ice',  # 2
    'con_full_wind',  # 1
    'con_full_havoc',  # 3
]


def convert_cd(text):
    """
    Strips a string to only keep the first part that matches the regex pattern.
    Args:
      text: The input string.
      pattern: The regex pattern to match.
    Returns:
      The first matching substring, or None if no match is found.
    """
    try:
        return float(text.name)
    except ValueError:
        match = re.search(cd_regex, text.name)
        if match:
            return float(match.group(0))
        else:
            return 1
