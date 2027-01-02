import os
import re
import time

import cv2
import numpy as np

import sys
from copy import copy

from ok import find_boxes_by_name, Logger, calculate_color_percentage, TaskDisabledException
from ok import find_color_rectangles, get_mask_in_color_range, is_pure_black
from src import text_white_color
from src.Labels import Labels
from src.char.Roccia import Roccia
from src.task.BaseWWTask import BaseWWTask, invert_for_ocr

logger = Logger.get_logger(__name__)
_PHONE_TARGET_LOCK_TEMPLATE = None
# 云游戏血条消失后仍视为战斗中的秒数, 之后才检查结束条件(声骸识别)
CLOUD_HEALTH_LOST_GRACE = 3
# 没有锁定目标且看不到血条持续超过该秒数时, 认定怪物已经死亡/消失, 结束自动战斗。
# 比 target_enemy 的单次超时更可靠: 即使血条因云游戏压缩闪烁, 也不会无限续命。
NO_ENEMY_EXIT_SECONDS = 2.0
# 云游戏专属的无敌人退出窗口, 必须大于 CLOUD_HEALTH_LOST_GRACE。
# 之前所有端共用 2 秒, 而云游戏血条宽限是 3 秒 —— 宽限还没到期就被 no_enemy_for()
# 判成"没敌人", 战斗中途中断去走奖励; 官方 TacetTask 要等 walk_to_treasure 30 秒
# 超时才发现"战斗仍在进行", 表现就是敌人没打完却莫名其妙停了。
CLOUD_NO_ENEMY_EXIT_SECONDS = 6.0
# 云游戏单帧战斗检测失败后的确认时间: 大招动画结束/技能特效切换的那一帧,
# 锁定图标和血条可能同时缺失, 立刻 raise NotInCombatException 会把还在打的目标判死。
CLOUD_CHECK_FALSE_GRACE = 2.0
# 云游戏重锁时血条消失多久才认定目标死亡: 串流延迟 + 技能特效遮挡下 1.2 秒太短。
CLOUD_RETARGET_HEALTH_LOST = CLOUD_HEALTH_LOST_GRACE
# 云游戏锁定图标: 锁定时骷髅外圈为金色, 未锁定为灰色。视频压缩后 has/no_target_cloud 模板分数只差约 0.01,
# 只用模板定位图标(位置随角色技能栏布局变化), 再看图标内金色像素占比判断是否锁定。
CLOUD_LOCK_SEARCH_BOX = (0.62, 0.85, 0.84, 0.95)
CLOUD_LOCK_GOLD_RATIO = 0.02
# 云游戏画面有串流延迟, 中键锁定后要等更久才能看到金圈, 点得太快会把刚锁定的目标又切掉
CLOUD_RETARGET_INTERVAL = 0.8
CLOUD_RETARGET_SETTLE = 0.4
# PC 重锁: 中键是锁定/解锁切换键。点完如果立刻用点击前的旧帧判定, 就会以为还没锁上
# 而再点一次, 而锁定状态下再按中键会解除锁定, 于是形成"锁上-解除"的高频振荡
# (日志里每 0.6s 一条 target lost)。所以点完先等锁定生效、刷新帧, 再判定。
RETARGET_SETTLE = 0.2
RETARGET_CLICK_INTERVAL = 0.45
# 串流血条的渐变/压缩会让同一条血条仅约 60% 像素落在颜色范围内。
CLOUD_HEALTH_BAR_FILL = 0.6
# 安卓(手游)端谐振破坏检测:
# PC 的 f_break 模板是 "F" 键帽图标, 手游端提示是触摸图标+文字, 永远匹配不上,
# 导致 MuMu 从不触发谐振破坏。安卓端改为两层检测:
#   1. f_break_full(谐振条满的美术图标, 跨端一致)模板, 阈值放宽到 0.85;
#   2. OCR 在屏幕中央区域找 "破坏/谐振" 提示文字, 记录文字位置。
# 找到后把 box 存到 _f_break_box, f_break() 直接点击该位置, 不再按 F 键。
ANDROID_BREAK_OCR_RE = re.compile(r'破坏|谐振|处决|斩杀')
ANDROID_BREAK_FULL_THRESHOLD = 0.85
# 投屏低清: 谐振破坏美术图标被压缩, 模板分下降; 0.85 会把提示判成没有 -> 不按惩戒。
PHONE_MIRROR_BREAK_FULL_THRESHOLD = 0.72
# OCR 检测区域: 谐振破坏提示出现在屏幕中央偏上, 取中央区域控制 OCR 耗时。
ANDROID_BREAK_OCR_BOX = (0.2, 0.2, 0.75, 0.75)
# 投屏下 OCR 节流: 从 1s 缩到 0.5s, 破绽窗口较短时也能及时捕捉。
PHONE_MIRROR_BREAK_OCR_INTERVAL = 0.5
# 安卓(手游)端战斗坚持参数: MuMu 上 boss 潜地/无敌帧/切波次期间血条会消失一段时间,
# PC 端有 has_health(血条仍在)时的 30 秒耐心路径, 但安卓端 has_target 和血条是同一个
# 判定, 血条一没就走 target_enemy_time_out(默认 3 秒) -> break out of combat,
# 表现为"打着打着莫名其妙不打了"。安卓端改为:
ANDROID_RETARGET_TIMEOUT = 8    # 无血条时重锁定耐心 3 -> 8 秒
ANDROID_RETARGET_RETRY = 6      # 重锁定失败后先重试一次再退出战斗
ANDROID_NO_ENEMY_EXIT = 4.0     # 连续无敌人退出窗口 2 -> 4 秒
ANDROID_FRAME_DEAD_MAX = 20     # 整帧全黑(抓屏故障)最多坚持秒数, 超过走正常判定
# 投屏脱战前多确认几次: 击杀后血条确实会消失, 但大招特效/波次切换那几帧里
# 血条、锁定、boss 名字条会一起漏检, 一次确认就收工会把"还有 30% 血的 BOSS"
# 判成打完了(实测 run10)。3 次 1.2 秒 = 最多多等 3.6 秒, 代价很小。
PHONE_MIRROR_GIVEUP_CONFIRM_TRIES = 3
PHONE_MIRROR_GIVEUP_CONFIRM_INTERVAL = 1.2
# ---- 顶部 boss 名字条兜底(辅助证据, 不是找怪的判据) ----
# 场景: 云游戏里中键丢包 -> 只按一次就以为"锁上了", 而 has_target 读的是锁定金圈,
# 于是金圈不来、红血条又被技能特效/串流压缩盖住(has_health_bar 还要求恰好 1 块),
# 连续 6 秒读不到就 reset_to_false 脱战, 角色站桩被打死。
# 这条兜底只看"顶部 boss 名字条还在不在": 有名字条 = 这一场没打完, 只用来阻止提前脱战,
# 不参与进战/找怪, 也不会让角色主动开打。
# 默认关闭(2026-12-26 按用户要求改为开关): 「设置→云游戏→战斗判定→顶部Boss文字兜底」。
BOSS_BANNER_BOX = (1269 / 3840, 40 / 2160, 2533 / 3840, 152 / 2160)
# boss 名字是浅色低饱和文字; 阈值按占框像素比给, 纯场景/天空基本为 0。
# 换算下来约等于「框里出现 3 个汉字以上」的文字量, 低于它(单个 kr 水印之类)不算。
BOSS_BANNER_TEXT_RATIO = 0.010
# 上界: 占比高到这个程度说明整条框被场景刷亮(雪地/天空/大片白光), 不是文字。
BOSS_BANNER_TEXT_RATIO_MAX = 0.35
# 除了"浅色像素够多", 还要求它是"碎的": 名字笔画会留下若干小连通块,
# 而云/雪/光斑只有一两块且单块很大。至少这么多个连通块才认。
BOSS_BANNER_MIN_GLYPHS = 3
# 算作"笔画"的连通块面积下界(960 宽缩放后的像素数), 太小的是压缩噪点。
BOSS_BANNER_GLYPH_AREA = 8
# 单块面积上界(占框面积比): 超过它的是整块亮斑, 不是字。
BOSS_BANNER_GLYPH_MAX_SHARE = 0.02
# 检图节流: 只在临界点附近才会走到, 2 秒一次足够, 也避免逐帧算掩膜。
BOSS_BANNER_INTERVAL = 2.0
# 上限: 只有名字条一项证据时最多续命这么久, 之后照常脱战 —— 防止某个常驻 UI
# 文字把战斗判据永远撑住(表现为怪死了也不去拾取)。
BOSS_BANNER_MAX_HOLD = 20.0

# ---------------------------------------------------------------------------
# 顶部 Boss 名字 OCR (反色兜底)
# 实机反馈: 名字是纯白字, 背景花点一多正常 OCR 就整条读不出来("丢判断")。
# 方案: 先正常读; 读到的有效字符太少(< BOSS_NAME_OCR_MIN_CHARS)就把同一块
# 裁图反色(白字→黑字)再读一遍, 取字符更多的那份当结果。正常读得到时零额外开销,
# 反色只作兜底, 不参与进战/找怪, 只用来给 check_boss_name / 等首领出现提供文字证据。
# ---------------------------------------------------------------------------
BOSS_NAME_OCR_BOX = (1269 / 3840, 10 / 2160, 2533 / 3840, 140 / 2160)
BOSS_NAME_OCR_MIN_CHARS = 2


# 与拾取 OCR 共用同一套反色预处理（函数对象一致，便于单测直接断言）。
_invert_for_ocr = invert_for_ocr


def ocr_text_chars(texts):
    """OCR 文本框列表里的有效字符数(去空白)。"""
    total = 0
    for box in texts or []:
        name = getattr(box, 'name', None)
        if name is None and isinstance(box, str):
            name = box
        total += len(str(name or '').strip())
    return total


class CombatCheck(BaseWWTask):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._in_combat = False
        self.skip_combat_check = False
        self.boss_lv_template = None
        self.boss_lv_mask = None
        self._in_liberation = False  # return True
        self.has_count_down = False
        self.sleep_check_interval = 0.4
        self.last_out_of_combat_time = 0
        self.boss_lv_box = None
        self.boss_health_box = None
        self.boss_health = None
        self.last_break_check_time = 0
        self.out_of_combat_reason = ""
        self.last_in_realm_not_combat = 0
        self._last_liberation = 0
        self.target_enemy_time_out = 3
        self.switch_char_time_out = 5
        self.combat_end_condition = None
        self.has_lavitator = False
        self.target_enemy_error_notified = False
        self._cloud_health_lost_at = 0
        self._no_enemy_since = 0
        self._cloud_check_false_since = 0
        self.cds = {
        }
        self.esc_count = 0
        self.can_break = False
        self._f_break_box = None
        self._android_frame_dead_since = 0
        # 聚落等场景: 敌人(如双极)飞出范围时, 原地多试几次锁敌再放弃, 而不是
        # 一路追出聚落。默认 0 = 保持框架原有行为, 只有任务显式开启才生效。
        self.target_enemy_retry_count = 0
        self.target_enemy_retry_timeout = 5
        self.target_lost_give_up = False
        self._target_retried_this_episode = False
        # 工坊持宏轴（心锁守等）把忙标记直接写到 task 上。它们自己吞掉 MacroBroken，
        # 只退出当前一圈；外层 while self.in_combat() 还被 scene 缓存判成战斗中，
        # 下一帧又进 loop —— 表现就是没敌人还在空挥。忙标记全部释放时请求一次真复检。
        self.__dict__.setdefault('_ww_macro_busy_flag', False)
        self.__dict__.setdefault('_three_fire_macro_busy_flag', False)
        self._combat_recheck_pending = False
        self._combat_recheck_reason = ''
        # 宏收手后的当帧双重确认：宏已连续 NO_ENEMY_ABORT 秒读不到怪才交回，
        # 框架当帧若也读不到任何目标/血条/boss 就立即脱战，不再让云宽限从零
        # 重计时（否则宏每 5 秒收手一次、云窗口 3+6=9 秒永远到不了期 -> 空挥）。
        self._macro_released_confirm = False
        # 4C/F2 副本：只认结束文字提示，没读到就继续打，不再用血条消失/重锁
        # 判断战斗是否结束（角色会自动追怪，重锁中键反而会锁上又解开）。
        self.combat_wait_end_notice = False
        self.combat_notice_hold_seconds = 90.0
        self._combat_notice_hold_since = 0
        self._combat_notice_hold_logged = False

    # ---- 宏交回框架后的战斗复检 ----
    # 这两个属性是 deliberately 的属性而不是普通字段：工坊脚本自带的 mark_busy()
    # 会绕开 MacroKit，直接写 task._ww_macro_busy / task._three_fire_macro_busy。
    # 用属性拦住 False 的那一刻，框架才能在下一帧强制重新判战斗。
    @property
    def _ww_macro_busy(self):
        return bool(self.__dict__.get('_ww_macro_busy_flag', False))

    @_ww_macro_busy.setter
    def _ww_macro_busy(self, value):
        self._set_macro_busy_flag('_ww_macro_busy_flag', value)

    @property
    def _three_fire_macro_busy(self):
        return bool(self.__dict__.get('_three_fire_macro_busy_flag', False))

    @_three_fire_macro_busy.setter
    def _three_fire_macro_busy(self, value):
        self._set_macro_busy_flag('_three_fire_macro_busy_flag', value)

    def _set_macro_busy_flag(self, key, value):
        old = bool(self.__dict__.get(key, False))
        new = bool(value)
        if old == new:
            return
        self.__dict__[key] = new
        other = ('_three_fire_macro_busy_flag' if key == '_ww_macro_busy_flag'
                 else '_ww_macro_busy_flag')
        if new:
            # 新一轮宏开始：上一轮遗留的复检请求作废。
            self._combat_recheck_pending = False
            self._combat_recheck_reason = ''
            self._macro_released_confirm = False
            return
        if bool(self.__dict__.get(other, False)):
            # 还有一面忙标记没释放（Hsin 先清 _ww 再清 _three_fire）。
            return
        self.request_combat_recheck('macro released')

    def clear_scene_combat_cache(self):
        """清掉 scene 层的战斗中缓存，让下一次 in_combat() 真的判一次。"""
        scene = getattr(self, 'scene', None)
        if scene is None:
            return
        clearer = getattr(scene, 'clear_in_combat', None)
        if callable(clearer):
            clearer()
        elif hasattr(scene, '_in_combat'):
            scene._in_combat = None

    def request_combat_recheck(self, reason='combat recheck'):
        """宏收手后标记需要复检；实际判定在 do_check_in_combat() 里消费。"""
        self._combat_recheck_pending = True
        self._combat_recheck_reason = reason
        if reason == 'macro released':
            # 宏自己已连续 NO_ENEMY_ABORT 秒读不到怪才交回；当帧再做一次严格
            # 确认即可脱战，不必把云宽限从零重计时（那会和宏周期错配成空挥）。
            self._macro_released_confirm = True
        self.clear_scene_combat_cache()

    def tap_target(self, **kwargs):
        """锁敌: PC/云游戏用鼠标中键; 安卓端(MuMu/手机投屏)用 Y 键。

        MuMu 走 is_adb() 分支, 中键点击不会触发游戏内锁敌,
        必须用 Y 键(模拟器键位映射里的锁定目标键)才能锁定并进入战斗。

        手机投屏必须显式判定: 设备列表刷新间隙 is_adb() 会短暂返回 False,
        这时落到 middle_click 会让桌面端物理鼠标从普攻位置大幅移动到画面
        中心, NectarLink 读成触摸滑动(上滑=回主页), 战斗中应用直接退出。
        投屏下锁敌只用已校准的 y 键点一下屏幕, 绝不发中键。
        """
        phone_mirror = getattr(getattr(self, 'touch', None), 'is_phone_mirror', False) is True
        if phone_mirror:
            # 手游右下有明确的索敌按钮(白色准星图标, y 键已恢复校准)。
            # 优先点它；只有用户还没校准 y 时才退回一次普攻兜底，绝不用中键
            # (物理鼠标从中键位置划到画面中心会被 NectarLink 读成上滑回主页)。
            try:
                from src import phone_mirror_keymap as keymap
                if keymap.lookup('y') is not None:
                    return self.send_key('y', **kwargs)
            except Exception:
                pass
            logger.debug('手机投屏: y 索敌键未校准, 用一次普攻兜底')
            return self.click(**kwargs)
        if self.is_adb():
            return self.send_key('y', **kwargs)
        return self.middle_click(**kwargs)

    @property
    def in_liberation(self):
        return self._in_liberation

    @in_liberation.setter
    def in_liberation(self, value):
        self._in_liberation = value
        if value:
            self._last_liberation = time.time()

    def on_combat_check(self):
        return True

    def reset_to_false(self, reason=""):
        self.out_of_combat_reason = reason
        self.do_reset_to_false()
        return False

    def do_reset_to_false(self):
        self.cds = {}
        self._in_combat = False
        self.skip_combat_check = False
        self.boss_lv_mask = None
        self.esc_count = 0
        self.boss_lv_template = None
        self.in_liberation = False  # return True
        self.has_count_down = False
        self.last_out_of_combat_time = 0
        self.boss_lv_box = None
        self.boss_health = None
        self.boss_health_box = None
        self._cloud_health_lost_at = 0
        self._no_enemy_since = 0
        self._cloud_check_false_since = 0
        self.reset_boss_banner_hold()
        self._combat_notice_hold_since = 0
        self._combat_notice_hold_logged = False
        self._combat_end_notice_at = 0
        self._combat_end_notice_hit = False
        self.last_in_realm_not_combat = 0
        self.has_lavitator = False
        self.can_break = False
        self._f_break_box = None
        self.scene.set_not_in_combat()
        return False

    def check_f_break(self):
        if self.can_break:
            return True
        if self.is_adb():
            return self._android_check_f_break()
        if self.find_one(Labels.f_break_full, threshold=0.92):
            self.logger.debug('found f_break_full')
            self.can_break = True
            return True
        if not self.can_break and not self._in_liberation and time.time() - self.last_break_check_time > 1:
            self.last_break_check_time = time.time()
            if self.find_one('f_break', box=self.box_of_screen(0.2, 0.2, 0.75,
                                                               0.8, hcenter=True, vcenter=True), target_height=720):
                if not self.is_pick_f():
                    self.can_break = True
                    return True

    def _android_check_f_break(self):
        """安卓(MuMu)端谐振破坏检测: 模板找谐振条图标 + OCR 找"破坏"提示文字。

        PC 的 f_break 模板是 F 键帽, 手游端是触摸图标, 模板匹配不到。
        检测成功时把提示位置存入 _f_break_box, 供 f_break() 点击。
        OCR 有开销, 限制 1 秒一次; f_break_full 模板便宜, 每次调用都查。
        """
        phone_mirror = getattr(getattr(self, 'touch', None), 'is_phone_mirror', False) is True
        threshold = PHONE_MIRROR_BREAK_FULL_THRESHOLD if phone_mirror else ANDROID_BREAK_FULL_THRESHOLD
        box = self.find_one(Labels.f_break_full, threshold=threshold)
        if box is not None:
            self.logger.debug('android found f_break_full')
            self._f_break_box = box
            self.can_break = True
            return True
        if self._in_liberation:
            self._f_break_box = None
            return False
        interval = PHONE_MIRROR_BREAK_OCR_INTERVAL if phone_mirror else 1
        if time.time() - self.last_break_check_time <= interval:
            return False
        self.last_break_check_time = time.time()
        center = self.box_of_screen(*ANDROID_BREAK_OCR_BOX, hcenter=True, vcenter=True,
                                    name='android_break_ocr')
        try:
            matches = self.ocr(box=center, match=ANDROID_BREAK_OCR_RE)
        except Exception as e:
            self.logger.debug(f'android f_break ocr failed: {e}')
            matches = None
        if matches:
            self._f_break_box = max(matches, key=lambda b: b.y + b.height / 2)
            self.logger.debug('android found break prompt by ocr')
            self.can_break = True
            return True
        self._f_break_box = None
        return False

    def f_break(self):
        if self.can_break or self.check_f_break():
            start = time.time()
            # 手机投屏: 斩杀/谐振破坏与交互 F 是两个不同的按钮, 可以独立校准。
            # 只在投屏且用户点过这个键时才改走 f_break 触点; 没校准/PC/MuMu
            # 全部保持原来的逻辑(点识别到的提示位置 / 按 F)。
            touch = getattr(self, 'touch', None)
            mapped_break = touch.mapped_key('f_break') if touch is not None else None
            while time.time() - start < 0.5 or (time.time() - start < 5 and (self.can_break or self.check_f_break())):
                if mapped_break:
                    self.send_key(mapped_break, after_sleep=0.1)
                elif self.is_adb():
                    box = getattr(self, '_f_break_box', None)
                    if box is not None:
                        # 手游端必须点击提示图标/文字本身, 按 F 键(或键位映射)没有谐振破坏
                        x, y = box.center()
                        self.click(x, y, after_sleep=0.1)
                    else:
                        # can_break 被其它路径置位但没有坐标: 尽力而为, 普攻 + F
                        self.click(after_sleep=0.1)
                        self.send_key('f', after_sleep=0.1)
                else:
                    self.send_key('f', after_sleep=0.1)
                    self.click(after_sleep=0.1)
                self.can_break = False
            return True

    def check_count_down(self):
        count_down_area = self.box_of_screen_scaled(3840, 2160, 1820, 266, 2100,
                                                    340, name="check_count_down", hcenter=True)
        count_down = self.calculate_color_percentage(text_white_color,
                                                     count_down_area)

        if self.has_count_down:
            if count_down < 0.03:
                numbers = self.ocr(box=count_down_area, match=count_down_re)
                if self.debug:
                    self.screenshot(f'count_down disappeared {count_down:.2f}%')
                logger.info(f'count_down disappeared {numbers} {count_down:.2f}%')
                if not numbers:
                    self.has_count_down = False
                    return False
                else:
                    return True
            else:
                return True
        else:
            if count_down > 0.03:
                numbers = self.ocr(box=count_down_area, match=count_down_re)
                if numbers:
                    self.has_count_down = True
                logger.info(f'set count_down to {self.has_count_down}  {numbers} {count_down:.2f}%')
            return self.has_count_down

    @property
    def target_area_box(self):
        return self.box_of_screen(0.1, 0.10, 0.9, 0.9, hcenter=True, name="target_area_box")

    def is_boss(self):
        return self.find_one('boss_break_shield') or self.find_one('boss_break_lock')

    def reset_no_enemy_timers(self):
        """重新给战斗检测一个完整窗口。

        大招动画期间 in_liberation 会让 in_combat() 直接放行, 但"无敌人"计时器
        不会走; 动画一结束, 旧的计时器可能已经超时, 立刻被判脱战(实测停在
        Mornye:click_liberation end 的同一秒)。动画开始/结束都要重置。
        """
        self._no_enemy_since = 0
        self._cloud_health_lost_at = 0
        self._cloud_check_false_since = 0

    def no_enemy_for(self, seconds=None):
        """连续没有目标/血条的时间是否超过阈值。

        安卓端默认 4 秒: boss 潜地/无敌帧/切波次期间血条消失是正常的,
        2 秒就把战斗判死会导致"打着打着莫名其妙不打了"。
        """
        if seconds is None:
            if getattr(self, 'target_enemy_retry_count', 0) and not self.is_adb():
                # 开了"原地重锁"的任务: 给足 lock timeout 再判定无敌人,
                # 否则 2 秒就退出战斗, 根本来不及重锁飞走的目标。
                seconds = self.target_enemy_retry_timeout
            elif self.is_adb():
                seconds = ANDROID_NO_ENEMY_EXIT
            elif self.is_browser():
                # 云游戏: 必须比 CLOUD_HEALTH_LOST_GRACE 长, 否则宽限期内就被判脱战。
                seconds = CLOUD_NO_ENEMY_EXIT_SECONDS
            else:
                seconds = NO_ENEMY_EXIT_SECONDS
        now = time.monotonic()
        if not getattr(self, '_no_enemy_since', 0):
            self._no_enemy_since = now
            return False
        return now - self._no_enemy_since >= seconds

    def _retry_target_before_give_up(self, has_health=False):
        """锁不到目标时原地重试 N 次(不移动, 不追击)。

        返回 True 表示重锁成功、战斗应继续；返回 False 表示确实丢了目标，
        调用方结束战斗并置 target_lost_give_up，由任务决定下一步(例如换聚落)。
        """
        retries = int(getattr(self, 'target_enemy_retry_count', 0) or 0)
        if retries <= 0 or self.is_adb():
            return False
        if not has_health:
            # 看不到任何血条 = 敌人已经被打死(正常清场), 不是"飞走/丢失"。这时重锁
            # 只会白等 retries * timeout 秒, 还会把 target_lost_give_up 置真,
            # 让任务误判目标丢失而跳过聚落、跳过找声骸。
            return False
        if self._target_retried_this_episode:
            return False
        self._target_retried_this_episode = True
        for attempt in range(1, retries + 1):
            self.log_warning(
                self.tr('目标锁定失败，原地重锁 {current}/{total}（每次最多 {timeout} 秒）')
                .format(current=attempt, total=retries,
                        timeout=self.target_enemy_retry_timeout))
            if self.target_enemy(wait=True, time_out=self.target_enemy_retry_timeout,
                                 check_health=has_health):
                self._no_enemy_since = 0
                self.target_lost_give_up = False
                return True
            self.sleep(0.4)
        self.target_lost_give_up = True
        self.log_warning(self.tr('多次重锁仍失败，放弃当前目标。'))
        return False

    def _android_frame_is_dead(self):
        """MuMu 抓屏偶发整帧黑/空: 把黑帧当"无敌人"会误退出战斗。

        返回 True 表示当前帧不可用, 战斗判定应保持 in_combat 等抓屏恢复,
        最多坚持 ANDROID_FRAME_DEAD_MAX 秒, 超时走正常判定让上层处理。
        """
        frame = getattr(self, 'frame', None)
        if frame is None:
            dead = True
        else:
            try:
                dead = bool(is_pure_black(frame))
            except Exception:
                dead = False
        if not dead:
            self._android_frame_dead_since = 0
            return False
        now = time.time()
        if not getattr(self, '_android_frame_dead_since', 0):
            self._android_frame_dead_since = now
            logger.warning('android combat: black/empty frame, keep in combat')
            return True
        if now - self._android_frame_dead_since > ANDROID_FRAME_DEAD_MAX:
            self._android_frame_dead_since = 0
            return False
        return True

    def _hold_for_combat_notice(self):
        """副本里没目标时继续打的宽限期；超过上限才允许走旧的无敌人超时逻辑。"""
        now = time.monotonic()
        if not self._combat_notice_hold_since:
            self._combat_notice_hold_since = now
            if not self._combat_notice_hold_logged:
                self._combat_notice_hold_logged = True
                self.log_info('未检测到目标/血条，但还没出现战斗结束文字，保持战斗继续输出')
            return True
        if now - self._combat_notice_hold_since > max(10.0, float(self.combat_notice_hold_seconds)):
            self.log_warning(f'等待战斗结束文字超过 {self.combat_notice_hold_seconds:.0f}s，按无敌人超时兜底')
            self._combat_notice_hold_since = 0
            return False
        return True

    def do_check_in_combat(self, target):
        # 安卓端(如 MuMu)掉线弹窗必须在战斗判定前处理。触发任务(AutoCombatTask)
        # 和战斗循环都不经过 is_main(), 之前只有 is_main() 检查掉线, 导致弹窗
        # 遮暗画面 -> check_health_bar() 恒 False -> 一直 target lost retarget,
        # 最后 break out of combat, 表现就是"卡住不动、也不重新登录"。
        # 点掉弹窗 + logged_in=False 后, 由 AutoLoginTask 每 5 秒自动重新登录。
        if self.is_adb() and self.handle_android_disconnect():
            return self.reset_to_false(reason='android disconnected')
        if self.is_adb() and self._android_frame_is_dead():
            return self.scene.set_in_combat()
        if getattr(self, '_combat_recheck_pending', False):
            reason = self._combat_recheck_reason
            self._combat_recheck_pending = False
            self._combat_recheck_reason = ''
            # 宏里 skip_combat_check=True 时框架判据整圈关着；交回框架后必须把
            # scene 缓存清掉，否则旧的 in_combat=True 会让这次复检直接短路。
            self.clear_scene_combat_cache()
            if getattr(self, '_macro_released_confirm', False):
                self._macro_released_confirm = False
                # 宏自己连续 NO_ENEMY_ABORT 秒(奉眠轴 5s)读不到怪、中键重锁也
                # 失败才 MacroBroken 交回 —— 这是比框架判据更强、更及时的信号。
                # 当帧再做一次严格确认(锁定目标/血条/boss 任一在就继续打)；
                # 若确实什么都没有，立即脱战。绝不能走后面的云宽限重计时:
                # 云游戏 3s 血条宽限 + 6s 无敌人窗口 = 9s，而宏每 5s 就收手
                # 一次并 reset 计时器，窗口永远到不了期 -> L1~L34 无限空挥。
                # check_health_bar() 内部已含 is_boss()，无需重复调用。
                has_health = self.check_health_bar()
                if not self.has_target() and not has_health:
                    logger.info('macro released, no target/health/boss on recheck, exit combat')
                    return self.reset_to_false(reason='macro released no enemy')
                logger.info('macro released but target/health still visible, keep fighting')
                self.reset_no_enemy_timers()
            else:
                # 非宏收手的复检(手动重新判): 保持原有重置宽限行为。
                self.reset_no_enemy_timers()
            logger.info(f'macro released, recheck combat ({reason})')
        if self.in_liberation:
            return True
        if self._in_combat:
            if self.scene.in_combat() is not None:
                return self.scene.in_combat()
            self.check_f_break()
            if current_char := self.get_current_char():
                if current_char.skip_combat_check():
                    return self.scene.set_in_combat()
            if not self.on_combat_check():
                self.log_info(self.tr('on_combat_check failed'))
                return self.reset_to_false(reason='on_combat_check failed')
            if getattr(self, 'combat_wait_end_notice', False) and self.combat_end_notice_present():
                return self.reset_to_false(reason='combat end notice')
            has_target = self.has_target()
            if has_target:
                self._no_enemy_since = 0
                self._combat_notice_hold_since = 0
                self._target_retried_this_episode = False
                self.target_lost_give_up = False
                self.last_in_realm_not_combat = 0
                return self.scene.set_in_combat()
            has_health = self.check_health_bar()
            if has_health:
                self._no_enemy_since = 0
                self._combat_notice_hold_since = 0
                self._target_retried_this_episode = False
                self.target_lost_give_up = False
                # 血条回来了: 这一轮遮挡结束, 兜底的续命窗口重新计时
                self.reset_boss_banner_hold()
            elif self.boss_banner_present():
                # 顶部名字条还挂着, 但红色血条这一帧没读到: 串流压缩把血条切成两段、
                # 大招特效盖住、或者中键丢包根本没锁上。按"还有敌人"处理, 别让
                # 6 秒无敌人窗口把还在打的场判成脱战(角色站桩被打死)。
                has_health = True
                self._no_enemy_since = 0
                self._combat_notice_hold_since = 0
                self._target_retried_this_episode = False
                self.target_lost_give_up = False
            if getattr(self, 'combat_wait_end_notice', False) and not has_target:
                # 4C/F2 副本：没读到结束文字就不脱战、不再补点中键重锁。
                # 角色会自动追怪；这里只检查结束文字/结束条件，等到就立刻退出战斗。
                if self.combat_end_condition is not None and self.combat_end_condition():
                    return self.reset_to_false(reason='end condition reached')
                if self._hold_for_combat_notice():
                    self.last_in_realm_not_combat = 0
                    return self.scene.set_in_combat()
            if (self.is_browser() or self.is_adb()) and self.cloud_health_bar_grace(has_health):
                # 云游戏: 未锁定但敌人血条仍在(或刚消失不久)即视为战斗中,
                # 且要先于结束条件判断, 避免技能特效/血条闪烁让声骸识别误判战斗结束。
                # 但如果血条是特效误判而反复闪烁, 仍要在连续无目标超时后退出。
                if self.no_enemy_for():
                    if self._retry_target_before_give_up(has_health):
                        return self.scene.set_in_combat()
                    return self.reset_to_false(reason='no enemy alive')
                self.last_in_realm_not_combat = 0
                return self.scene.set_in_combat()
            if self.no_enemy_for():
                if self._retry_target_before_give_up(has_health):
                    return self.scene.set_in_combat()
                return self.reset_to_false(reason='no enemy alive')
            if self.combat_end_condition is not None and self.combat_end_condition():
                return self.reset_to_false(reason='end condition reached')
            if getattr(self, 'target_enemy_retry_count', 0) and not self.is_adb():
                # 聚落场景: 敌人飞走时不要因为残留血条等 30 秒, 5 秒后就走重锁流程。
                retarget_timeout = self.target_enemy_retry_timeout
            elif has_health:
                retarget_timeout = 30
            elif self.is_adb():
                # 安卓端 has_target 和血条是同一个判定, 血条一没就走默认 3 秒,
                # boss 潜地/无敌帧/切波次会被误判战斗结束; 延长耐心并重试一次。
                retarget_timeout = ANDROID_RETARGET_TIMEOUT
            else:
                retarget_timeout = self.target_enemy_time_out
            if self.target_enemy(wait=True, time_out=retarget_timeout, check_health=has_health):
                logger.debug(f'retarget enemy succeeded')
                return self.scene.set_in_combat()
            if self.should_check_monthly_card() and self.handle_monthly_card():
                return self.scene.set_in_combat()
            logger.info('target_enemy failed, try recheck break out of combat')
            # 手机投屏: 左侧任务栏还写着「清理残象 2/3」这类未完成的 n/m 时,
            # 说明这一波残象还没打完, 血条/锁定消失只是切波次的瞬间, 不能脱战。
            # 读不到进度返回 False, 不干预原有判据(不猜)。
            if (getattr(getattr(self, 'touch', None), 'is_phone_mirror', False) is True
                    and self.task_progress_incomplete(force=True)):
                logger.info('phone mirror task progress incomplete, keep fighting')
                return self.scene.set_in_combat()
            if self._retry_target_before_give_up(has_health):
                return self.scene.set_in_combat()
            if getattr(getattr(self, 'touch', None), 'is_phone_mirror', False) is True:
                # 手游击杀后血条会消失, 但波次切换/敌人潜地/解放特效期间血条也会
                # 短暂不可见。投屏没有锁定图标可读, 只能多等一会儿再确认一次。
                # 实测(2026-12-28 run10): 二段大特效那几帧里血条/锁定/boss 名字条
                # 会同时漏检, 原来只确认一次(2 秒)就直接脱战 —— BOSS 还有约 30% 血
                # 却被判"打完了", 脚本收工走人, 留在原地的角色随后被打死, 用户看到
                # 的就是"自动战斗打得赢却老是输"。改成连读 3 次, 任意一次读到
                # 血条/目标/boss 名字条就继续打。
                kept = False
                for retry in range(PHONE_MIRROR_GIVEUP_CONFIRM_TRIES):
                    self.sleep(PHONE_MIRROR_GIVEUP_CONFIRM_INTERVAL)
                    if self.has_health_bar() or self.target_visible():
                        logger.debug(f'phone mirror retarget retry {retry} succeeded')
                        kept = True
                        break
                    if self.boss_banner_present():
                        logger.info(f'phone mirror retarget retry {retry}: boss banner still there, keep fighting')
                        kept = True
                        break
                if kept:
                    self.reset_no_enemy_timers()
                    return self.scene.set_in_combat()
                logger.info('phone mirror: 连续确认都没有敌人, 结束战斗')
            if self.is_adb():
                # 一次失败不直接退出: 重试一轮, 避免血条短暂消失误判结束战斗。
                self.sleep(1.5)
                if self.target_enemy(wait=True, time_out=ANDROID_RETARGET_RETRY, check_health=has_health):
                    logger.debug('android retarget retry succeeded')
                    return self.scene.set_in_combat()
                logger.error('android retarget retry failed, break out of combat')
            if self.is_browser() and not self.no_enemy_for():
                # target_enemy() 的 3 秒超时不能绕过云游戏 6 秒无敌人窗口:
                # 大招/特效期间目标会短暂不可见, 重锁失败也要坚持到窗口结束。
                logger.info('cloud retarget failed but no-enemy window still open, keep fighting')
                return self.scene.set_in_combat()
            return self.reset_to_false(reason='target enemy failed')
        else:
            from src.task.AutoCombatTask import AutoCombatTask
            chars_loaded = self.load_chars()
            has_target = self.has_target()
            if not has_target and target:
                self.log_debug('try target')
                self.tap_target(after_sleep=0.1)
            in_combat = has_target or ((self.config.get('Auto Target') or not isinstance(self,
                                                                                         AutoCombatTask)) and self.check_health_bar())
            if in_combat:
                if not has_target and not self.target_enemy(wait=True):
                    if not self.target_enemy_error_notified:
                        self.target_enemy_error_notified = True
                        self.log_error(self.tr('Target enemy failed, please disable Nvidia/AMD Filter or Sharpening!'),
                                       notify=True)
                    return False
                self.has_lavitator = self.find_one('edge_levitator', threshold=0.65)
                self.log_info(self.tr('enter combat {has_lavitator}').format(has_lavitator=self.has_lavitator))
                self._in_combat = chars_loaded or self.load_chars()
                return self._in_combat

    def in_combat(self, target=False):
        self.in_sleep_check = True
        try:
            return self.do_check_in_combat(target)
        except TaskDisabledException:
            raise
        except Exception as e:
            logger.error(f'do_check_in_combat:', e)
        finally:
            self.in_sleep_check = False

    def ensure_levitator(self):  # 目前未使用
        if not self.config.get('Check Levitator', True):
            return True
        if levi := self.find_one('edge_levitator', threshold=0.6):
            self.log_debug('edge levitator found {}'.format(levi))
            return True
        if self.has_char(Roccia):
            if self.find_one('levitator_roccia', threshold=0.6):
                return True
        if self.is_open_world_auto_combat():
            return False
        start = time.time()
        self.sleep(0.2)
        if levi := self.find_one('edge_levitator', threshold=0.6):
            self.log_debug('recheck edge levitator found {}'.format(levi))
            return True
        while time.time() - start < 1 and self.in_team()[0]:
            self.send_key_down(self.key_config.get('Wheel Key'))
            self.sleep(0.4)
        if self.in_team()[0]:
            self.log_info(self.tr('can not open wheel'))
            self.send_key_up(self.key_config.get('Wheel Key'))
            self.sleep(0.1)
            return False
        levitator = self.wait_feature('wheel_levitator', threshold=0.65, box=self.box_of_screen(0.27, 0.16, 0.68, 0.76))
        self.sleep(0.1)
        if not levitator:
            self.send_key_up(self.key_config.get('Wheel Key'))
            raise Exception('no levitator tool in the tab wheel!')
        # With the ChildSession interaction the game runs in a separate session: move()
        # already places that session's cursor, and the host cursor must stay untouched.
        on_host = sys.platform == 'win32' and type(self.executor.interaction).__name__ != 'ChildSessionInteraction'
        if on_host:
            import win32api
        old = win32api.GetCursorPos() if on_host else None
        self.move(levitator.x, levitator.y)
        if on_host:
            abs_pos = self.executor.interaction.capture.get_abs_cords(levitator.x, levitator.y)
            win32api.SetCursorPos(abs_pos)
        self.sleep(0.1)
        self.send_key_up(self.key_config.get('Wheel Key'))
        self.sleep(0.2)
        if on_host:
            win32api.SetCursorPos(old)
        if not self.wait_feature('edge_levitator', threshold=0.6, time_out=1):
            if self.has_char(Roccia):
                if self.find_one('levitator_roccia', threshold=0.6):
                    return True
        self.log_debug(f'ensuring leviator succees {levitator}')
        return self.target_enemy()

    def log_time(self, start, name):
        logger.debug(f'check cost {name} {time.time() - start}')
        return True

    def ocr_lv_text(self):
        lvs = self.ocr(box=self.target_area_box,
                       match=re.compile(r'lv\.\d{1,3}', re.IGNORECASE),
                       target_height=540, name='lv_text')
        return lvs

    def get_target_names(self):
        has_name = 'has_target'
        no_name = 'no_target'
        if self.is_browser():
            has_name += '_cloud'
            no_name += '_cloud'
        elif self.width == 1600:
            has_name += '_169'
            no_name += '_169'
        return has_name, no_name

    def allow_target_box_short_combat_check(self):
        if hasattr(self, 'get_current_char') and (current_char := self.get_current_char(raise_exception=False)):
            return getattr(current_char, 'target_box_short_combat_check', False)
        return False

    def phone_mirror_target_locked(self):
        """手机投屏: 用用户给的锁定标记模板判断目标是否已经锁定。

        手游没有 PC 的 has_target 菱形框，敌人头顶的白色锁定标记才是锚点。
        之前 has_target() 在投屏下永远匹配 PC 模板，于是已经锁定还会疯狂按 Y，
        并且 in_combat() 也拿不到 has_target，反复误判脱战。
        """
        global _PHONE_TARGET_LOCK_TEMPLATE
        frame = getattr(self, 'frame', None)
        if frame is None or frame.size == 0:
            return False
        if _PHONE_TARGET_LOCK_TEMPLATE is None:
            # 该模板是投屏专用 cv2 素材, 不是 ok-ww feature, 绝不能放进 assets/templates:
            # FeatureSet 会强制校验该目录下每个 png 的文件名格式, 非法名字会让整个 feature
            # 加载失败, 所有任务崩溃。新位置 assets/phone_ui; 旧位置仅作兼容回退读取。
            for rel in (('assets', 'phone_ui', 'phone_target_lock.png'),
                        ('assets', 'templates', 'phone_target_lock.png')):
                path = os.path.join(os.getcwd(), *rel)
                loaded = cv2.imread(path, cv2.IMREAD_COLOR)
                if loaded is not None and loaded.size:
                    _PHONE_TARGET_LOCK_TEMPLATE = loaded
                    break
        template = _PHONE_TARGET_LOCK_TEMPLATE
        if template is None or template.size == 0:
            return False
        h, w = frame.shape[:2]
        # 标记出现在敌人身上，投屏战斗里敌人基本都在画面中部；
        # 避开右侧队伍栏/技能栏和底部交互文字，减少误报。
        roi = frame[int(h * 0.08):int(h * 0.72), int(w * 0.12):int(w * 0.88)]
        if roi.size == 0:
            return False
        best = 0.0
        for scale in (0.8, 1.0, 1.25, 1.55, 1.9):
            scaled = cv2.resize(template, None, fx=scale, fy=scale,
                                interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
            if scaled.shape[0] >= roi.shape[0] or scaled.shape[1] >= roi.shape[1]:
                continue
            result = cv2.matchTemplate(roi, scaled, cv2.TM_CCOEFF_NORMED)
            best = max(best, float(result.max()))
        return best >= 0.78

    def _target_region(self, name):
        box = self.get_box_by_name(name)
        # The Mac HUD puts the lock glyph up to 16 px farther right.
        if self.mac_foreground and (self.width, self.height) == (1920, 1080):
            box = copy(box)
            box.width += 22
        return box

    def has_target(self, double_check=False):
        if getattr(getattr(self, 'touch', None), 'is_phone_mirror', False) is True:
            return self.phone_mirror_target_locked() or self.check_health_bar()
        if self.is_browser():
            return self.cloud_has_target()
        if self.is_adb():
            # 安卓端(如 MuMu)是手游 UI, 没有 PC 端的锁定图标(骷髅准星),
            # 找 has_target 模板永远匹配不到 -> 一直 "target lost, retarget",
            # 即使手动锁定了敌人也不会进入攻击循环。
            # 手游里"有敌人头顶红色血条"即等价于"有可战斗目标"。
            return self.check_health_bar()
        threshold = 0.6
        has_name, no_name = self.get_target_names()
        best = self.find_best_match_in_box(self._target_region(has_name).scale(1.1), [has_name, no_name],
                                           threshold=threshold)
        if not best:
            best = self.find_best_match_in_box(self._target_region('box_target_enemy_long'),
                                               [has_name, no_name],
                                               threshold=threshold)
        if not best:
            best = self.find_best_match_in_box(self._target_region('target_box_long2'), [has_name, no_name],
                                               threshold=threshold)
        if not best and self.allow_target_box_short_combat_check() and self.find_best_match_in_box(
                self._target_region('target_box_short'), [has_name, no_name], threshold=threshold):
            return True

        if not best:
            best = self.find_best_match_in_box(self._target_region(has_name).scale(1.1, 2.0),
                                               [has_name, no_name],
                                               threshold=threshold)
            if best and self.esc_count == 0:
                if double_check:
                    logger.error(f'try fix bear echo')
                    self.send_key('esc', after_sleep=2)
                    self.send_key('esc', after_sleep=1.5)
                    self.esc_count = 1
                    return False
                else:
                    self.sleep(1)
                    return self.has_target(double_check=True)
        return best and best.name == has_name

    def cloud_health_bar_grace(self, has_health, grace=CLOUD_HEALTH_LOST_GRACE):
        """云游戏: 血条可见, 或消失未超过 grace 秒(低血量/特效/压缩导致的闪烁), 返回 True。"""
        now = time.time()
        if has_health:
            self._cloud_health_lost_at = 0
            return True
        if not self._cloud_health_lost_at:
            self._cloud_health_lost_at = now
        return now - self._cloud_health_lost_at < grace

    def cloud_lock_icon_gold_ratio(self):
        """云游戏: 定位锁定图标, 返回其中金色像素占比; 找不到图标返回 None。"""
        icon = self.find_best_match_in_box(self.box_of_screen(*CLOUD_LOCK_SEARCH_BOX), list(self.get_target_names()),
                                           threshold=0.6)
        if not icon or self.frame is None:
            return None
        crop = self.frame[icon.y:icon.y + icon.height, icon.x:icon.x + icon.width]
        if crop.size == 0:
            return None
        gold = cv2.inRange(cv2.cvtColor(crop, cv2.COLOR_BGR2HSV), (15, 90, 150), (35, 255, 255))
        return np.count_nonzero(gold) / gold.size

    def cloud_has_target(self):
        """云游戏: 锁定图标外圈为金色即已锁定。"""
        ratio = self.cloud_lock_icon_gold_ratio()
        return ratio is not None and ratio >= CLOUD_LOCK_GOLD_RATIO

    def target_visible(self):
        """PC 看锁定图标; 云游戏/手机投屏则"锁定图标或敌人血条"任一可见即可。

        投屏画面没有 PC 那个锁定菱形, 只有敌人头顶血条, 原来单看 has_target()
        会一直判"没目标" -> target_enemy 连续失败 -> 每次开打十几秒就被判脱战。
        """
        if self.is_browser():
            return self.has_target() or self.check_health_bar()
        if getattr(getattr(self, 'touch', None), 'is_phone_mirror', False) is True:
            return self.has_target() or self.check_health_bar()
        return self.has_target()

    def target_enemy(self, wait=True, time_out=None, check_health=False):
        if not wait:
            self.tap_target()
            return
        if self.target_visible():
            return True
        timeout = self.target_enemy_time_out if time_out is None else time_out
        logger.info(f'target lost try retarget {timeout}')
        start = time.time()
        health_lost_start = None
        is_browser = self.is_browser()
        # 投屏/ADB 用 Y 键锁敌且边等边普攻, 节奏保持原来的 0.2, 不改变既有手感;
        # PC 中键是锁定/解锁切换键, 用上游放宽的 0.45 + settle 避免"锁上-解除"振荡;
        # 云游戏串流延迟大, 沿用 0.8 + 更长的 settle。
        phone_mirror = getattr(getattr(self, 'touch', None), 'is_phone_mirror', False) is True
        if is_browser:
            interval, settle = CLOUD_RETARGET_INTERVAL, CLOUD_RETARGET_SETTLE
        elif phone_mirror or self.is_adb():
            interval, settle = 0.2, RETARGET_SETTLE
        else:
            interval, settle = RETARGET_CLICK_INTERVAL, RETARGET_SETTLE
        # 云游戏画面延迟下血条会闪断数秒, 1.2 秒就提前放弃重锁会把活目标判死。
        health_lost_patience = CLOUD_RETARGET_HEALTH_LOST if is_browser else 1.2
        while time.time() - start < timeout:
            # 点锁定键 -> 等游戏应用锁定 -> 刷新帧 -> 再判定。
            # 不能用点击前的旧帧判定后马上补点: 已锁定时再按会解除锁定, 形成"锁上-解除"振荡。
            # 使用 BaseTask.sleep 避免经由 BaseWWTask.sleep -> check_for_monthly_card 重入 in_combat。
            if self.tap_target(interval=interval):
                remaining = timeout - (time.time() - start)
                if remaining > 0:
                    super(BaseWWTask, self).sleep(min(settle, remaining))
            if self.is_adb():
                # 等待 Y 键锁敌期间继续普攻(安卓无坐标点击=右下角攻击按钮),
                # 敌人重新出现/血条恢复时保持输出, 而不是站着干等。
                self.click(after_sleep=0.1)
            self.next_frame()
            if self.target_visible():
                return True
            if check_health:
                # 云游戏分支的 target_visible() 已在当前帧检查过 check_health_bar(), 避免重复识图
                if is_browser or not self.check_health_bar():
                    if health_lost_start is None:
                        health_lost_start = time.time()
                    elif time.time() - health_lost_start > health_lost_patience:
                        logger.info('health bar disappeared during retarget')
                        return False
                else:
                    health_lost_start = None
        return False

    def has_health_bar(self):
        # 安卓端(手游 UI)血条带抗锯齿/渐变, 红色填充率只有 0.8~0.9;
        # PC 用的 0.95 会把手游血条全部漏掉 -> 一直认为没有敌人。
        phone_mirror = getattr(getattr(self, 'touch', None), 'is_phone_mirror', False) is True
        adb = self.is_adb() is True or phone_mirror
        if self._in_combat:
            min_height = self.height_of_screen(9 / 2160)
            max_height = min_height * 3
            min_width = self.width_of_screen(12 / 3840)
        else:
            min_height = self.height_of_screen(9 / 2160)
            max_height = min_height * 3
            min_width = self.width_of_screen(100 / 3840)

        browser = self.is_browser()
        # 手游血条允许更低的填充率, 并要求横向条形以排除伤害数字/技能特效
        health_threshold = 0.8 if adb else (CLOUD_HEALTH_BAR_FILL if browser else 0.95)
        boxes = find_color_rectangles(self.frame, enemy_health_color_red, min_width, min_height,
                                       max_height=max_height, threshold=health_threshold)
        if adb:
            boxes = [box for box in boxes if box.width >= box.height * 3 and box.width >= self.width_of_screen(100 / 3840)]
        if browser:
            # 放宽颜色填充后仍要求横向条形, 排除伤害数字和零散红色特效。
            boxes = [box for box in boxes if box.width >= box.height * 3]

        if len(boxes) > 0:
            self.draw_boxes('enemy_health_bar_red', boxes, color='blue')
            return True
        else:
            # 云游戏视频压缩会让少量血条像素偏离颜色范围, 放宽填充比例
            # 手机投屏(NectarLink)的 boss 血条实测更“瘦”: 实机抓帧 2400x1080 下
            # 高度只有 7px, 红色填充率 0.74, 而且高光/描边让它不是单一块。
            # 旧逻辑(0.95 填充 + 必须恰好 1 块)于是永远判“没敌人” ->
            # _in_combat 一直 False -> 普攻点到屏幕正中(空点), 只剩切人有动作。
            boss_threshold = 0.68 if adb else (0.85 if self.is_browser() else 0.95)
            # PC 窄于 16:9 时，Boss 血条仍贴近顶边，垂直居中会把搜索框移到血条下方。
            center_y = browser or self.width * 9 >= self.height * 16
            boss_box = self.box_of_screen(1269 / 3840, 58 / 2160, 2533 / 3840, 200 / 2160,
                                          hcenter=True, vcenter=center_y)
            if adb:
                # 手游 boss 血条贴屏幕顶端, 横向几乎占满中间一段; 直接扫顶部条带
                boss_box = self.box_of_screen(0.0, 0.0, 1.0, 0.16)
            boxes = find_color_rectangles(self.frame, boss_health_color, min_width, min_height * 1.3,
                                          box=boss_box,
                                          threshold=boss_threshold)
            if adb and len(boxes) > 1:
                # 只取最宽的那条(真正的 boss 血条), 其它零星红色特效丢掉
                boxes = [max(boxes, key=lambda b: b.width)]
            if len(boxes) == 1:
                self.boss_health_box = boxes[0]
                self.boss_health_box.width = 10
                self.boss_health_box.x += 6
                self.boss_health = self.boss_health_box.crop_frame(self.frame)
                self.draw_boxes('boss_health', boxes, color='blue')
                return True
        return False

    def check_health_bar(self):
        return self.has_health_bar() or self.is_boss()

    def _boss_banner_metrics(self):
        """顶部名字条的 (浅色像素占比, 像字的连通块数); 读不到帧返回 None。

        只算"这条框里有没有字", 不做语义 OCR: 云串流压缩下名字笔画会糊,
        逐帧 OCR 又贵又不稳。但只按颜色占比会被明亮场景骗过 —— 雪地、天空、
        大片白光都能把整条框刷成浅色低饱和 —— 所以还要求它是"碎的":
        名字笔画会留下若干小连通块, 而云/雪/光斑只有一两块且单块很大。
        """
        frame = getattr(self, 'frame', None)
        if frame is None or getattr(frame, 'size', 0) == 0:
            return None
        box = self.box_of_screen(*BOSS_BANNER_BOX, hcenter=True, vcenter=True)
        crop = box.crop_frame(frame)
        if crop is None or getattr(crop, 'size', 0) == 0 or getattr(crop, 'ndim', 0) != 3:
            return None
        if crop.shape[1] > 960:
            scale = 960 / crop.shape[1]
            crop = cv2.resize(crop, (960, max(1, int(crop.shape[0] * scale))))
        pixels = crop.astype(np.int16)
        max_channel = pixels.max(axis=2)
        min_channel = pixels.min(axis=2)
        mask = ((max_channel >= 185) & ((max_channel - min_channel) <= 45)).astype(np.uint8)
        ratio = float(np.count_nonzero(mask)) / mask.size
        if ratio < BOSS_BANNER_TEXT_RATIO or ratio > BOSS_BANNER_TEXT_RATIO_MAX:
            # 太少 = 没字; 太多 = 整条框被场景刷亮, 不用再数连通块
            return ratio, 0
        max_area = max(BOSS_BANNER_GLYPH_AREA, int(mask.size * BOSS_BANNER_GLYPH_MAX_SHARE))
        count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        glyphs = sum(1 for i in range(1, count)
                     if BOSS_BANNER_GLYPH_AREA <= stats[i, cv2.CC_STAT_AREA] <= max_area)
        return ratio, glyphs

    def boss_banner_text_ratio(self):
        """顶部名字条里浅色像素占框的比例; 读不到帧返回 None（仅用于日志与测试）。"""
        metrics = self._boss_banner_metrics()
        return None if metrics is None else metrics[0]

    def boss_banner_is_text(self, metrics=None):
        """这条框里像不像"名字条文字": 浅色占比在区间内, 且碎成至少三块。

        明亮场景（雪地/天空/光斑）要么把整条框刷亮（占比超上界）, 要么只是一
        两块大面积亮斑（连通块太少/太大）, 都过不了这一关。
        """
        if metrics is None:
            metrics = self._boss_banner_metrics()
        if metrics is None:
            return False
        ratio, glyphs = metrics
        return ratio >= BOSS_BANNER_TEXT_RATIO and glyphs >= BOSS_BANNER_MIN_GLYPHS

    def boss_banner_enabled(self):
        """「云游戏→顶部Boss文字兜底」开关; 读不到一律按关闭处理。

        默认关闭(用户 2026-12-26 决定): 这条判据只当辅助, 想用的人在
        「设置→云游戏→战斗判定」自己打开; 关着时完全退回旧判据。
        """
        try:
            from ok import og
            executor = getattr(og, 'executor', None)
            global_config = getattr(executor, 'global_config', None) if executor is not None else None
            if global_config is None:
                return False
            cloud = global_config.get_config('云游戏') or {}
            if isinstance(cloud, dict):
                return bool(cloud.get('顶部Boss文字兜底', False))
        except Exception as exc:
            logger.debug(f'boss banner config read failed: {exc}')
        return False

    def reset_boss_banner_hold(self):
        """兜底的续命窗口重新计时（名字条消失、或血条已经回来时调用）。

        只在第一次遮挡时记起点是不够的: 第 10 秒血条被盖一次、第 60 秒又被盖,
        起点还是第 10 秒, `now - since` 一算 50 秒就直接放弃了。所以窗口必须
        跟着"这一轮遮挡"走: 名字条一消失 / 血条一恢复, 计时归零。
        """
        self._boss_banner_since = 0
        self._boss_banner_hit = False

    def boss_banner_present(self):
        """顶部 boss 名字条还在 -> 这一场没打完。

        只作辅助证据: 不参与找怪、不会让角色主动开打, 只用来阻止"中键丢包 +
        血条被盖住"导致的提前脱战。带节流和最长续命时间, 防止某个常驻 UI
        文字把战斗判据永远撑住。默认关闭, 由「顶部Boss文字兜底」开关控制。
        """
        if not self.boss_banner_enabled():
            return False
        if not (self.is_browser() or self.is_adb()):
            return False
        now = time.time()
        if now - getattr(self, '_boss_banner_checked_at', 0.0) < BOSS_BANNER_INTERVAL:
            return getattr(self, '_boss_banner_hit', False)
        self._boss_banner_checked_at = now
        metrics = self._boss_banner_metrics()
        hit = self.boss_banner_is_text(metrics)
        if hit:
            since = getattr(self, '_boss_banner_since', 0.0) or now
            self._boss_banner_since = since
            if now - since > BOSS_BANNER_MAX_HOLD:
                logger.info(f'boss banner held too long ({now - since:.1f}s), give up')
                hit = False
        else:
            # 名字条不见了: 这一段遮挡结束, 下一次遮挡重新计 20 秒
            self._boss_banner_since = 0
        if hit != getattr(self, '_boss_banner_hit', False):
            ratio = None if metrics is None else metrics[0]
            logger.info(f'boss banner {"found" if hit else "gone"} ratio={ratio}')
        self._boss_banner_hit = hit
        return hit

    def keep_boss_text_white(self):
        cropped = self.boss_lv_box.crop_frame(self.frame)
        mask, area = get_mask_in_color_range(cropped, boss_white_text_color)
        if area / mask.shape[0] * mask.shape[1] < 0.05:
            mask, area = get_mask_in_color_range(cropped, boss_orange_text_color)
            if area / mask.shape[0] * mask.shape[1] < 0.05:
                mask, area = get_mask_in_color_range(cropped,
                                                     boss_red_text_color)
                if area / mask.shape[0] * mask.shape[1] < 0.05:
                    logger.error(f'keep_boss_text_white cant find text with the correct color')
                    return None, 0
        return cropped, mask

    def ocr_boss_name(self, box=None):
        """读顶部首领名字条: 正常 OCR 读不到字时反色兜底再读一遍。

        名字是纯白字, 花背景/亮背景一多正常 OCR 经常整条读不出来。先正常读;
        有效字符 < BOSS_NAME_OCR_MIN_CHARS 才把同一块裁图反色(frame_processor)
        再读一遍, 取字符更多的结果。正常读得到时不发起第二次 OCR。
        """
        if box is None:
            box = self.box_of_screen(*BOSS_NAME_OCR_BOX, hcenter=True)
        texts = self.ocr(box=box, target_height=540, name='boss_lv_text') or []
        chars = ocr_text_chars(texts)
        if chars >= BOSS_NAME_OCR_MIN_CHARS:
            return texts
        inverted = self.ocr(box=box, target_height=540, name='boss_lv_text',
                            frame_processor=_invert_for_ocr) or []
        inv_chars = ocr_text_chars(inverted)
        if inv_chars > chars:
            logger.info(f'boss name OCR: 正常读到 {chars} 字, 反色兜底读到 {inv_chars} 字')
            return inverted
        return texts


count_down_re = re.compile(r'\d\d')


def keep_only_white(frame):
    frame[frame != 255] = 0
    return frame


target_enemy_color_yellow = {
    'r': (0x84, 0xAD),  # Red range
    'g': (0x84, 0xAF),  # Green range
    'b': (0x20, 0x6F)  # Blue range
}  # 207,75,60

enemy_health_color_red = {
    'r': (174, 225),  # Red range
    'g': (55, 85),  # Green range
    'b': (55, 76)  # Blue range
}  # 207,75,60

enemy_health_color_black = {
    'r': (10, 55),  # Red range
    'g': (28, 50),  # Green range
    'b': (18, 70)  # Blue range
}

boss_white_text_color = {
    'r': (200, 255),  # Red range
    'g': (200, 255),  # Green range
    'b': (200, 255)  # Blue range
}

boss_orange_text_color = {
    'r': (218, 218),  # Red range
    'g': (178, 178),  # Green range
    'b': (68, 68)  # Blue range
}

boss_red_text_color = {
    'r': (200, 230),  # Red range
    'g': (70, 90),  # Green range
    'b': (60, 80)  # Blue range
}

boss_health_color = {
    'r': (245, 255),  # Red range
    'g': (30, 185),  # Green range
    'b': (4, 75)  # Blue range
}

aim_color = {
    'r': (150, 213),  # Red range
    'g': (148, 185),  # Green range
    'b': (22, 62)  # Blue range
}
