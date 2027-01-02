"""Duel runner for OK-WW's one-time task API.

Adapted from Ryshcyn/ok-cube-duel v1.2.5 (MIT). See cube/LICENSE and cube/__init__.py.
"""
from collections import Counter
from dataclasses import replace
from typing import Literal
import re
import time

from src.task.BaseWWTask import BaseWWTask

from . import plan
from .records import trace
from .cube.engine.battle_solver import BattleSolver, compute_net_settle_multiplier
from .cube.engine.models import (
    ActionType,
    BattlePhase,
    ARCHETYPE_BY_NAME,
    CORE_BADGE_CN,
    CoreBadgeArchetype,
    TurnTrackers,
    WeatherModifiers,
)
from .cube.engine.rules_loader import RulesRepository
from .cube.engine.scoring import ScoringEngine
from .cube.vision.actuator import BattleTimeout, UiActuator
from .cube.vision.battle_recognizer import BattleRecognizer, _ocr_text, _parse_int
from .cube.vision.regions import BattleRegions


RISK_MAP = {
    "保守": "conservative",
    "均衡": "balanced",
    "激进": "aggressive",
}


def is_3_5_digit_confusion(a: int, b: int) -> bool:
    """Return True if two unequal integers differ ONLY by 3<->5 digit confusions."""
    if a == b or a < 0 or b < 0:
        return False
    sa, sb = str(a), str(b)
    if len(sa) != len(sb):
        return False
    diff_found = False
    for ca, cb in zip(sa, sb):
        if ca == cb:
            continue
        if (ca, cb) not in (("3", "5"), ("5", "3")):
            return False
        diff_found = True
    return diff_found


class DuelBattleBase(BaseWWTask):
    """Drive one battle as part of a longer route."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.default_config.update({"策略风格": "按对手", "自动2倍速": True})
        self.config_type["策略风格"] = {"type": "drop_down", "options": ["按对手", "保守", "均衡", "激进"]}
        self._rules = RulesRepository()
        self._scoring = ScoringEngine(self._rules)
        self._recognizer = BattleRecognizer()
        self._actuator = UiActuator()
        self._tried_alt_badges = set()
        self._battle_reset()

    def _reset_battle_session_state(self) -> None:
        self._duel_phase = self._duel_hot = 0
        self._final_settlement = False
        self._observed_caps = {}
        self._roll_enemy_hp = None
        self._weather = plan.weather(getattr(self, 'duel_match', None))
        self._weather_inspected = False
        self._hud_inspected = False
        self._hud_core_badge_confirmed = False
        self._hud_click_attempts = 0
        self._detected_core_badge_level = 3
        self._session_dice_pool = ()
        self._remaining_dice_pool = []
        self._turn_number = 1
        self._has_rolled_in_battle = False
        self._last_phase = BattlePhase.OUT_OF_BATTLE
        self._benefit_marks = 0
        self._hot_dice_triggered = False
        self._tried_alt_badges.clear()
        self._turn_trackers = TurnTrackers()
        self._locked_enemy_hp = None
        self._pending_enemy_hp = None
        self._prev_turn_enemy_hp = None
        self._pending_board_sig = None
        self._pending_die_ids = ()
        self._turn_elixir_pip = None
        self._turn_banked_score = 0
        self._joined_mid_turn = False
        self._last_board_log_sig = None
        self._cached_settle_mod_key = None
        self._cached_settle_mod_pct = None
        self._consecutive_select_failures = 0
        self._anim_wait_since = 0.0

    def _try_passive_challenge_scan(self) -> None:
        """When sitting on 挑战详情 (开始挑战 visible), passively read & cache the player's 6 dice."""
        frame = getattr(self, "frame", None)
        if frame is None:
            return
        start_txt = _ocr_text(self, BattleRegions.CHALLENGE_START_BTN)
        if "开始挑战" not in start_txt:
            return
        pool = self._recognizer._icon_matcher.scan_challenge_detail_dice(
            frame, BattleRegions.CHALLENGE_PLAYER_DICE_XS, BattleRegions.CHALLENGE_PLAYER_DICE_Y
        )
        if len(pool) != 6:
            self._pending_challenge_pool = ()
            return
        # 2-frame debounce: require 2 identical consecutive frames so fade-in animations never corrupt the pool!
        if pool != self._pending_challenge_pool:
            self._pending_challenge_pool = pool
            return
        pool = plan.verified_pool(pool, getattr(self, '_verified_build', None), self._rules)
        if pool != self._equipped_dice_pool:
            self._equipped_dice_pool = pool
            counts = Counter(pool)
            desc = "、".join(
                f"{self._rules.dice[did].name}×{cnt}" for did, cnt in counts.items() if did in self._rules.dice
            )
            self.log_info(f"[挑战详情直认6骰] {desc}")

    def _log_weather(self, source: str) -> None:
        w = self._weather
        flags = []
        if w.min_select_count > 1:
            flags.append(f"最少选{w.min_select_count}颗")
        if w.max_select_count < 10:
            flags.append(f"最多选{w.max_select_count}颗")
        if w.min_settle_score > 0:
            flags.append(f"最低结算分{w.min_settle_score}")
        if w.single_die_extra_pips:
            flags.append(f"剩1骰额外合法点{w.single_die_extra_pips}")
        if w.penalized_pips:
            pips = '、'.join(str(n) for n in w.penalized_pips)
            flags.append(f'含 {pips} 的组合按 {w.penalized_mult:.0%} 计分')
        if w.prefer_hot_dice:
            flags.append('优先连击')
        if w.prefer_single_die:
            flags.append('优先单骰')
        if w.avoid_select_one:
            flags.append("避开单选1颗")
        if w.avoid_even_select:
            flags.append("避开选偶数颗")
        if w.high_bust_penalty:
            flags.append("空掷高伤保守")
        if w.reroll_halve_risk:
            flags.append("重投减半保守")
        if w.disable_badges:
            flags.append("禁用我方残象徽记与收藏品")
        if w.damage_cap_active:
            flags.append("单次伤害封顶")
        if w.select_self_damage:
            flags.append("每次选取自伤")
        if w.avoid_pair_triple_damage:
            flags.append("避开同点/对子自伤")
        if w.require_hot_dice_to_kill:
            flags.append("需连击斩杀")
        if w.early_turns_penalty:
            pct = int(round((w.early_turns_penalty_pct or 0.30) * 100))
            flags.append(f"前两回合结算-{pct}%")
        if w.odd_turn_penalty:
            pct = int(round((w.odd_turn_penalty_pct or 0.15) * 100))
            flags.append(f"奇数回合结算-{pct}%")
        if w.no_hot_dice_penalty_pct > 0.0:
            pct = int(round(w.no_hot_dice_penalty_pct * 100))
            flags.append(f"未连击结算-{pct}%")
        desc = "、".join(flags) if flags else "无特殊选骰限制"
        label = w.name or "已识别"
        self.log_info(f"[{source}] 特殊效果: {label} ({desc})")
        self.info_set("特殊效果", f"{label} ({desc})")

    def _get_solver(self) -> BattleSolver:
        choice = self.config.get("策略风格","按对手")
        policy = getattr(self,'duel_policy',None)
        risk = (plan.STYLES[policy] if policy is not None and choice=='按对手'
                else RISK_MAP.get(choice,'balanced'))
        return BattleSolver(self._scoring, risk_profile=risk)

    def _get_core_badge(self) -> CoreBadgeArchetype:
        return self._detected_core_badge

    def _battle_reset(self):
        self._calibration_board = False
        self._rejected_roll=None
        self._rejected_picks=set()
        self._reset_battle_session_state()
        self._detected_core_badge = CoreBadgeArchetype.FATE
        self._detected_badge_ids = ()
        self._equipped_dice_pool = self._pending_challenge_pool = ()
        self._in_battle = False
        self._battle_started = self._battle_last_seen = 0.0
        self._battle_ocr_frame = None
        self._battle_ocr_cache = {}
        self._battle_result_action = None
        self._battle_stats_seen = False
        self._no_combo_since = 0.0
        self._speed_clicks = 0
        self._battle_last_popup = None
        self._battle_popup_count = 0
        self._battle_roll_count = 0
        self._actuator.reset_watchdog()

    def enable(self):
        if not self.enabled:
            self._battle_reset()
        return super().enable()

    def _battle_boxes(self, rect):
        """Only reuse a region on the exact same captured frame."""
        self.executor.check_enabled()
        frame = self.frame
        if frame is None:
            raise BattleTimeout("方块对决未收到画面")
        if frame is not self._battle_ocr_frame:
            self._battle_ocr_frame = frame
            self._battle_ocr_cache.clear()
        if rect not in self._battle_ocr_cache:
            self._battle_ocr_cache[rect] = self.ocr(*rect, frame=frame, threshold=.50) or []
        return self._battle_ocr_cache[rect]

    def arm_battle(self):
        """Call just before starting a match, after selecting a non-wagered difficulty."""
        self._battle_reset()
        verified = getattr(self, '_verified_build', None)
        if verified and not self._weather.disable_badges:
            self._detected_core_badge = ARCHETYPE_BY_NAME[verified.core]
            self._detected_badge_ids = tuple(b.id for b in self._rules.badges.values() if b.name in verified.items)
            if getattr(self, 'duel_match', None):
                self._detected_core_badge_level = self.duel_match['build']['level']
        for i in range(2):
            if i:
                self.sleep(.15)
            if self.next_frame() is None:
                raise BattleTimeout("未能读取挑战详情")
            self._try_passive_challenge_scan()
        if self._weather.code in (40104,40118):
            self._equipped_dice_pool = self._pending_challenge_pool = ()
        self._battle_last_seen = self._battle_started = time.monotonic()

    def _result_phase(self):
        """Use the actual OCR box: the confirmation button shifts on level-up."""
        self._battle_result_action = None
        def button(rect, *labels):
            return next((box for box in self._battle_boxes(rect)
                         if box.name.replace(' ', '') in labels), None)

        summary = (.62, .34, .82, .41)
        if "得分统计" in _ocr_text(self, summary):
            next_button = button((.64, .69, .87, .80), "下一步")
            if next_button is None:
                # Cloud compression or the mouse can split the text in the
                # wider crop. Still require a complete label in a second ROI.
                next_button = button((.705, .71, .79, .785), "下一步")
            if next_button is not None and (self._battle_started or "数据回顾" in _ocr_text(self, BattleRegions.VICTORY_STATS_HEADER)):
                self._battle_result_action = next_button
                return BattlePhase.VICTORY_NEXT
            retry = button((.57, .69, .89, .83), "再次挑战")
            if (retry is not None and _ocr_text(self, (.55, .46, .64, .51)) == "0"
                    and (self._in_battle or "数据回顾" in _ocr_text(self, BattleRegions.VICTORY_STATS_HEADER))):
                leave = button((.38, .69, .92, .84), "退出", "返回", "离开", "确定", "结束挑战")
                if leave is not None:
                    self._battle_result_action = leave
                    return BattlePhase.DEFEAT

        confirm = button((.63, .835, .95, .938), "确定", "确认")
        if confirm is None:
            return BattlePhase.OUT_OF_BATTLE
        reward = _ocr_text(self, (.39, .48, .61, .70))
        heading = _ocr_text(self, (.30, .16, .70, .49))
        failed = "挑战失败" in heading or "对决失败" in heading
        won = "获胜奖励" in reward or (
            self._battle_stats_seen and "下一个对手" in _ocr_text(self, BattleRegions.RESULT_NEXT_BTN)
        )
        if failed == won or (failed and not self._in_battle):
            return BattlePhase.OUT_OF_BATTLE
        if won and not self._battle_started and "下一个对手" not in _ocr_text(self, BattleRegions.RESULT_NEXT_BTN):
            return BattlePhase.OUT_OF_BATTLE
        self._battle_result_action = confirm
        if won and getattr(self,'duel_follow','') and self._battle_stats_seen:
            nxt=button(BattleRegions.RESULT_NEXT_BTN,'下一个对手')
            if nxt is not None:
                self._battle_result_action=nxt
        return BattlePhase.DEFEAT if failed else BattlePhase.VICTORY

    def _battle_phase(self, *, joining=False):
        """Never use generic UI words such as '确定' or '继续' as a battle marker."""
        r = BattleRegions
        view = "查看方块" in _ocr_text(self, (.83, .323, .97, .40))
        prompt = "需要计分" in _ocr_text(self, r.SELECT_PROMPT)
        speed = bool(re.search(r"[12][.,][05][Xx×]?", _ocr_text(self, r.SPEED_BTN)))
        roll_or_end = _ocr_text(self, r.SETTLE_BTN)
        if view or speed or prompt:
            if "投掷" in roll_or_end and (view or speed):
                return BattlePhase.PLAYER_ROLL
            if prompt or ("结算" in roll_or_end and "重投" in _ocr_text(self, r.REROLL_BTN)):
                if self._recognizer.detect_pips_from_frame(self.frame, include_dice_id=False):
                    return BattlePhase.PLAYER_SELECT
            if "本回合得分" in _ocr_text(self, r.ENEMY_TURN_SCORE_LABEL) and (view or speed):
                return BattlePhase.ENEMY_TURN
            if view and (speed or "计分规则" in _ocr_text(self, (.12, .10, .28, .17))):
                return BattlePhase.ANIMATION_WAIT

        # The setup tab can also show a rule panel. Only dismiss it after a
        # known challenge start, and only on a positively identified screen.
        if "开始挑战" in _ocr_text(self, r.CHALLENGE_START_BTN):
            return BattlePhase.OUT_OF_BATTLE
        if self._battle_started or joining:
            hint = _ocr_text(self, r.POPUP_CONTINUE_HINT)
            if "继续" in hint and "特殊效果" in _ocr_text(self, (.36, .015, .64, .11)):
                return BattlePhase.POPUP_CLICK_CONTINUE
            if self._battle_started and ("最后一页" in hint or "确认" in hint or "确定" in hint):
                panel = _ocr_text(self, r.TUTORIAL_LEFT_PANEL)
                if any(label in panel for label in ("方块", "基本操作", "计分", "连击与空掷", "徽记", "特殊效果", "挑战赛选手", "生命阶段")):
                    return BattlePhase.POPUP_TUTORIAL
        return BattlePhase.OUT_OF_BATTLE if joining else self._result_phase()

    def battle_tick(self, frame=None) -> str:
        """Drive a verified duel. The supplied frame must still be OK-WW's latest frame."""
        self.executor.check_enabled()
        if frame is None or frame is not self.frame:
            frame = self.next_frame()
        if frame is None:
            raise BattleTimeout("未收到新的游戏画面，已暂停对局操作")
        h, w = frame.shape[:2]
        if abs(w / h - 16 / 9) > .012:
            raise BattleTimeout("方块对决需要 16:9 游戏画面")
        now = time.monotonic()
        if self._battle_started and now - self._battle_started >= 600:
            raise BattleTimeout("单场方块对决超过 10 分钟，已停止操作")

        phase = self._battle_phase()
        if phase != BattlePhase.PLAYER_SELECT:
            self._pending_board_sig = None
        if phase == BattlePhase.OUT_OF_BATTLE:
            if not self._battle_started:
                return "outside"
            # A cleared Manfred rematch goes straight from the victory stats
            # to the overworld, with no first-clear reward page. Require the
            # two-frame stats result plus a stable return to the world. The
            # interaction key may vanish when the camera turns away from him.
            if (self._battle_stats_seen and getattr(self,'duel_rematch',False)
                    and self._weather.code==40412 and self._duel_phase==2):
                from . import sense, hall
                def returned(f):
                    return (f is not None and sense.hud(f) and not sense.confirm(self,f)
                            and (self._final_settlement or
                                 (sense.prompt(self,f) and hall.at_table(self,f,'曼弗雷德'))))
                if returned(frame):
                    self.sleep(.25)
                    again=self.next_frame()
                    if returned(again):
                        self.info_set('阶段','已核对胜利统计和返回画面 · 曼弗雷德')
                        self._battle_reset()
                        return "victory"
            if now - self._battle_last_seen >= (35 if self._in_battle else 60):
                raise BattleTimeout("未能确认对局或结算画面，已停止操作")
            return "playing"

        if not self._battle_started:
            self._battle_started = now
        self._battle_last_seen = now
        if not self._in_battle:
            self._in_battle = True
            self._joined_mid_turn = phase in (BattlePhase.PLAYER_SELECT, BattlePhase.ANIMATION_WAIT)
            self.log_info(f"已识别方块对决，开始接管 ({phase.value})")
        if phase in (BattlePhase.POPUP_CLICK_CONTINUE, BattlePhase.POPUP_TUTORIAL, BattlePhase.VICTORY_NEXT):
            self._battle_popup_count = self._battle_popup_count + 1 if self._battle_last_popup == phase else 1
            if self._battle_popup_count > 4:
                raise BattleTimeout("方块对决的弹窗未关闭，已停止重复点击")
        self._battle_last_popup = phase
        if phase in (BattlePhase.PLAYER_SELECT, BattlePhase.ENEMY_TURN):
            self._battle_roll_count = 0
        if phase in (BattlePhase.VICTORY_NEXT, BattlePhase.VICTORY, BattlePhase.DEFEAT):
            self.sleep(.18)
            if self.next_frame() is None or phase != self._result_phase():
                return "playing"
            box = self._battle_result_action
            if getattr(box,'name','').replace(' ','')=='下一个对手':
                self.info_set('阶段',f'下一个对手 · 继续核对{self.duel_follow}')
            self.executor.check_enabled()
            if not self.click(*box.center(), after_sleep=.95, down_time=.07):
                raise BattleTimeout("结算按钮点击未送达")
            if phase == BattlePhase.VICTORY_NEXT:
                self._battle_stats_seen = True
                if getattr(self,'duel_rematch',False):
                    self.info_set('阶段','已核对复战得分统计和下一步')
                return "playing"
            result = "victory" if phase == BattlePhase.VICTORY else "defeat"
            self._battle_reset()
            return result

        if phase == BattlePhase.POPUP_TUTORIAL:
            hint = _ocr_text(self, BattleRegions.POPUP_CONTINUE_HINT)
            if "最后一页" in hint:
                self._actuator.click_norm(self, (.758, .806), after_sleep=.6)
            else:
                button = next((x for x in self._battle_boxes(BattleRegions.POPUP_CONTINUE_HINT)
                               if x.name.replace(" ", "") in ("确认", "确定")), None)
                if button is not None:
                    self.executor.check_enabled()
                    self.click(*button.center(), after_sleep=.7, down_time=.07)
            return "playing"

        self._battle_act(phase)
        return "playing"

    def _battle_act(self, phase: BattlePhase) -> bool:
        # Handle battle-start special effect popup ("点击任意空白处继续") -> read weather first!
        # R3 fix: never overwrite an already-detected stage weather with an empty/non-weather mid-battle popup!
        if phase == BattlePhase.POPUP_CLICK_CONTINUE:
            parsed_w = self._recognizer.read_weather_from_screen(self, wide_panel=False)
            if parsed_w.is_non_empty() or not self._weather.is_non_empty():
                self._weather = plan.weather(getattr(self, 'duel_match', None), parsed_w)
                self._weather_inspected = True
                self._log_weather("开局弹窗")
            else:
                self.log_info(f"检测到非场地提示弹窗，保留已识别特殊效果: {self._weather.name or '已识别'}")
            self.log_info("自动点击空白处继续")
            self._actuator.click_popup_continue(self)
            self._actuator.reset_watchdog()
            self._last_phase = phase
            return True

        # Wait states (enemy turn / roll animation)
        if phase in (BattlePhase.ENEMY_TURN, BattlePhase.ANIMATION_WAIT, BattlePhase.LOADING_VS):
            self.info_set("当前状态", phase.value)
            if phase == BattlePhase.ANIMATION_WAIT:
                now = time.monotonic()
                if self._anim_wait_since <= 0.0:
                    self._anim_wait_since = now
                elif now - self._anim_wait_since >= 25.0:
                    raise BattleTimeout("骰子动画超过 25 秒未结束")
            else:
                self._anim_wait_since = 0.0
            # Track 热焰徽记 energy from enemy turn (~2 rolls -> +1 energy) and bust detection
            if phase == BattlePhase.ENEMY_TURN and self._last_phase != BattlePhase.ENEMY_TURN:
                review=getattr(self,'duel_review',None)
                if review and review.handover():
                    self._turn_trackers.prev_turn_busted = True
                if self._detected_core_badge == CoreBadgeArchetype.FLAME:
                    heat_cap = 7 if self._detected_core_badge_level >= 3 else 8
                    if self._last_phase == BattlePhase.PLAYER_SELECT:
                        # Player busted into enemy turn -> lose half heat energy (or exit blazing to 0)
                        if self._turn_trackers.heat_energy >= heat_cap:
                            self._turn_trackers.heat_energy = 0.0
                        else:
                            self._turn_trackers.heat_energy = float(int(self._turn_trackers.heat_energy) // 2)
                        self._turn_trackers.prev_turn_busted = True
                    self._turn_trackers.heat_energy = min(float(heat_cap), self._turn_trackers.heat_energy + 1.0)
            self._last_phase = phase
            return True

        self._anim_wait_since = 0.0
        # Mid-battle join: if we haven't inspected weather yet and top-left 「特殊效果」 icon is visible,
        # click it once to read the stage effect, then close the panel!
        if not self._weather_inspected and self._recognizer.has_top_left_weather_icon(self):
            self.log_info("中途接管检测到左上角「特殊效果」，自动点击查看当前场地规则")
            self._actuator.click_weather_icon(self)
            self.sleep(0.35)
            self._actuator.refresh_frame(self)
            parsed_w = self._recognizer.read_weather_from_screen(self, wide_panel=True)
            if parsed_w.is_non_empty() or not self._weather.is_non_empty():
                self._weather = plan.weather(getattr(self, 'duel_match', None), parsed_w)
            self._weather_inspected = True
            self._log_weather("中途查看")
            # Dismiss the opened special-effect overlay by clicking blank area
            if "特殊效果" in _ocr_text(self, (.36, .015, .64, .11)) and "继续" in _ocr_text(self, BattleRegions.POPUP_CONTINUE_HINT):
                self._actuator.click_popup_continue(self)
            self._actuator.reset_watchdog()
            self._last_phase = phase
            return True

        # Frame-1 HUD confirmation of Core Badge & Collectibles:
        # 1) Skip when 倾覆·Ⅳ disables player's Core Badge and Collectibles
        # 2) Cap click attempts (R4 fix) so failed tooltip OCR never loops forever
        if self._weather.disable_badges:
            if not self._hud_inspected:
                self._detected_core_badge = CoreBadgeArchetype.FATE
                self._detected_core_badge_level = 1
                self._hud_core_badge_confirmed = True
                self._detected_badge_ids = ()
                self._hud_inspected = True
                self.log_info("[特殊效果 倾覆·Ⅳ] 场地无视我方残象徽记与收藏品，已强制切换为基础标准规则 (命运徽记/无收藏品)")
                self.info_set("识别核心徽记", "已禁用(倾覆·Ⅳ)")
                self.info_set("识别收藏品", "已禁用(倾覆·Ⅳ)")
        elif (
            (not self._hud_inspected or not self._hud_core_badge_confirmed)
            and self._hud_click_attempts < 2
            and getattr(self, "frame", None) is not None
        ):
            self._hud_click_attempts += 1
            click_cb, click_lv, click_badges = self._recognizer.inspect_hud_by_clicking(self, self._actuator)
            hud_cb = click_cb or self._recognizer.detect_hud_core_badge(self.frame)
            if hud_cb is not None:
                self._detected_core_badge = hud_cb
                self._detected_core_badge_level = click_lv if click_cb is not None else self._detected_core_badge_level
                self._hud_core_badge_confirmed = True
            hud_badges = click_badges or self._recognizer.detect_hud_collectibles(self.frame)
            # Some tooltip transitions expose only one of three equipped
            # curios. Keep the verified card when the HUD confirms a subset.
            if hud_badges and not (getattr(self,'_verified_build',None)
                    and Counter(hud_badges) < Counter(self._detected_badge_ids)):
                self._detected_badge_ids = hud_badges
            if not self._hud_inspected or hud_cb is not None or self._hud_click_attempts >= 2:
                self._hud_inspected = True
                b_names = [self._rules.badges[i].name for i in self._detected_badge_ids if i in self._rules.badges]
                cb_cn = CORE_BADGE_CN.get(self._get_core_badge(), self._get_core_badge().value)
                src_tag = "点击图标实锤" if click_cb is not None else "HUD图像直认"
                self.log_info(
                    f"[{src_tag}] 核心徽记={cb_cn}(等级{self._detected_core_badge_level}, 锁定={self._hud_core_badge_confirmed}) | 收藏品={b_names or '无'}"
                )
                self.info_set("识别核心徽记", f"{cb_cn}(等级{self._detected_core_badge_level})")
                self.info_set("识别收藏品", "、".join(b_names) if b_names else "无")

            # A slow tooltip can still be closing. Reclassify the board
            # before taking the first roll or selecting dice.
            return True

        # Active player states: PLAYER_ROLL or PLAYER_SELECT
        self._final_settlement=False
        core_badge = CoreBadgeArchetype.FATE if self._weather.disable_badges else self._get_core_badge()
        active_badge_ids = () if self._weather.disable_badges else self._detected_badge_ids
        full_pool = self._session_dice_pool or self._equipped_dice_pool
        if full_pool and not self._remaining_dice_pool:
            self._remaining_dice_pool = list(full_pool)
        match_pool = tuple(self._remaining_dice_pool) if self._remaining_dice_pool else full_pool
        heat_cap = 7 if self._detected_core_badge_level >= 3 else 8
        visual_blazing = (
            self._recognizer.detect_hud_blazing_state(getattr(self, "frame", None))
            if core_badge == CoreBadgeArchetype.FLAME
            else False
        )
        blazing = (
            (visual_blazing or self._turn_trackers.heat_energy >= heat_cap)
            if core_badge == CoreBadgeArchetype.FLAME
            else False
        )
        hud_elixir_pip = (
            self._recognizer.detect_hud_elixir_pip(getattr(self, "frame", None))
            if core_badge == CoreBadgeArchetype.ELIXIR
            else None
        )
        if hud_elixir_pip is not None:
            self._turn_elixir_pip = hud_elixir_pip
        elixir_pip = self._turn_elixir_pip if core_badge == CoreBadgeArchetype.ELIXIR else None
        settle_mod_key = (self._turn_number, self._hot_dice_triggered)
        need_read_settle_mod = (phase == BattlePhase.PLAYER_SELECT) and (settle_mod_key != self._cached_settle_mod_key)
        state = self._recognizer.read_battle_state(
            self,
            core_badge=core_badge,
            weather=self._weather,
            equipped_badge_ids=active_badge_ids,
            equipped_dice_pool=full_pool,
            remaining_dice_pool=match_pool,
            blazing_state=blazing,
            benefit_marks=self._benefit_marks,
            hot_dice_triggered=self._hot_dice_triggered,
            turn_number=self._turn_number,
            elixir_pip=elixir_pip,
            core_badge_level=1 if self._weather.disable_badges else self._detected_core_badge_level,
            turn_trackers=self._turn_trackers,
            phase=phase,
            read_settle_mod=need_read_settle_mod,
        )
        # Reuse the already required stable-row frame for obscured dice.
        # Only infer an identity when the remaining multiset is unambiguous.
        verified=getattr(self,'_verified_build',None)
        board_sig=(state.turn_score,tuple((d.pip,d.selected) for d in state.active_dice))
        if (verified and state.active_dice and phase==BattlePhase.PLAYER_SELECT
                and self._weather.code not in (40104,40118,40305)
                and len(state.active_dice)==len(match_pool)
                and len(full_pool)==6 and all(i in self._rules.dice for i in full_pool)
                and sorted(self._rules.dice[i].name for i in full_pool)==sorted(verified.dice)
                and not (Counter(match_pool)-Counter(full_pool))):
            ids=tuple(d.dice_id for d in state.active_dice)
            if None in ids:
                prev=self._pending_die_ids if board_sig==self._pending_board_sig else ()
                if len(prev)==len(ids) and all(not a or not b or a==b for a,b in zip(ids,prev)):
                    ids=tuple(a or b for a,b in zip(ids,prev))
                known=Counter(i for i in ids if i is not None)
                unassigned=Counter(match_pool)-known
                if not (known-Counter(match_pool)) and len(unassigned)<=1:
                    for j,die in enumerate(state.active_dice):
                        if die.dice_id is None:
                            state.active_dice[j]=replace(die,dice_id=ids[j] or next(iter(unassigned)))
        if phase == BattlePhase.PLAYER_SELECT:
            if need_read_settle_mod:
                self._cached_settle_mod_key = settle_mod_key
                self._cached_settle_mod_pct = state.settle_mod_pct
            else:
                state.settle_mod_pct = self._cached_settle_mod_pct
        # R9-a: Guard enemy_hp against single-frame 3<->5 OCR jumps within the same turn
        if state.enemy_hp is not None:
            # Some opponents carry +400 HP. Require the opening roll and
            # an independent selection frame to agree before using that cap.
            match=getattr(self,'duel_match',None)
            if match and self._duel_phase < len(match['hp']):
                stage=self._duel_phase
                if phase==BattlePhase.PLAYER_ROLL:
                    self._roll_enemy_hp=(stage,state.enemy_hp)
                elif (phase==BattlePhase.PLAYER_SELECT and self._roll_enemy_hp==(stage,state.enemy_hp)
                      and state.enemy_hp==match['hp'][stage]+400):
                    self._observed_caps[stage]=state.enemy_hp
            state.enemy_hp = self._sanitize_enemy_hp(state.enemy_hp, phase)

        # Auto-infer & persist Elixir pip from 桂冠方块 (80893002) for the entire turn when HUD emblem wasn't matched!
        if (
            core_badge == CoreBadgeArchetype.ELIXIR
            and state.elixir_pip is None
            and not self._hot_dice_triggered
            and state.phase == BattlePhase.PLAYER_SELECT
        ):
            for d in state.active_dice:
                if d.dice_id == 80893002 and d.pip in (2, 3, 4, 6):
                    state.elixir_pip = d.pip
                    self._turn_elixir_pip = d.pip
                    break

        # R5: 2-frame debounce on real frames during PLAYER_SELECT so roll-animation tail frames never trigger clicks
        if phase == BattlePhase.PLAYER_SELECT and getattr(self, "frame", None) is not None and state.active_dice:
            if board_sig != self._pending_board_sig:
                self._pending_die_ids = tuple(d.dice_id for d in state.active_dice)
                self._pending_board_sig = board_sig
                self._last_phase = phase
                return True
        else:
            self._pending_board_sig = None

        # Auto-build session 6-dice pool from the first full 6-dice roll so subsequent rerolls use 1-to-1 matching!
        if (
            not self._session_dice_pool
            and self._recognizer._icon_matcher.valid_pool([d.dice_id for d in state.active_dice])
        ):
            self._session_dice_pool = tuple(d.dice_id for d in state.active_dice)
            self._remaining_dice_pool = list(self._session_dice_pool)
            counts = Counter(self._session_dice_pool)
            pool_desc = "、".join(
                f"{self._rules.dice[did].name}×{cnt}" for did, cnt in counts.items() if did in self._rules.dice
            )
            self.log_info(f"[场上6骰自动建池] {pool_desc}")
            self.info_set("本局骰子池", pool_desc)

        # Auto 2.0X speed toggle
        if self.config.get("自动2倍速", True) and state.is_speed_2x is False and self._speed_clicks < 2:
            self._speed_clicks += 1
            self._actuator.ensure_speed_2x(self, state.is_speed_2x)
            return True

        # Watchdog check
        state_key = f"{state.phase.value}:{state.turn_score}:{[d.pip for d in state.active_dice]}"
        timeout = float(self.config.get("防卡死超时秒", 20))
        if self._actuator.check_watchdog(state_key, timeout_sec=timeout):
            raise BattleTimeout(f"方块对决状态停滞超过 {timeout:.0f} 秒，已停止操作")

        # Prevent turn_score double-counting when dice are already selected on screen (e.g. after an aborted tick):
        # FateDice UI's 本回合得分 immediately includes currently-selected dice, whereas BattleSolver adds gain_score on top!
        raw_ui_turn_score = state.turn_score
        if state.phase == BattlePhase.PLAYER_SELECT and state.turn_score > 0 and state.active_dice:
            sel_pips = tuple(d.pip for d in state.active_dice if d.selected)
            if sel_pips:
                sel_eval = self._scoring.score_exact_subset(
                    sel_pips,
                    core_badge=state.core_badge,
                    elixir_pip=state.elixir_pip,
                    equipped_badge_ids=state.equipped_badge_ids,
                    core_badge_level=state.core_badge_level,
                    turn_trackers=state.turn_trackers,
                    benefit_marks=state.benefit_marks,
                    turn_number=state.turn_number,
                    player_hp=state.player_hp,
                    enemy_hp=state.enemy_hp,
                )
                if sel_eval is not None:
                    state.turn_score = max(0, state.turn_score - sel_eval[0])
                elif not self._joined_mid_turn:
                    state.turn_score = min(state.turn_score, self._turn_banked_score)
            elif (
                not self._joined_mid_turn
                and len(state.active_dice) >= 6
                and self._turn_trackers.select_count == 0
                and not self._hot_dice_triggered
                and self._turn_banked_score == 0
            ):
                # Candy and the horn can already have credited points before
                # the first selection. Never count an unverified preselection.
                initial = 30 * (80895021 in state.equipped_badge_ids) + 50 * (80895030 in state.equipped_badge_ids)
                if state.turn_score != initial and not state.blazing_state:
                    state.turn_score = 0

        # Emit structured on-board recognition log (deduplicated per board state, covers WAIT/bust too)
        if state.phase == BattlePhase.PLAYER_SELECT and state.active_dice:
            board_log_sig = (
                self._turn_number,
                tuple((d.pip, d.dice_id, d.selected, d.debuffed) for d in state.active_dice),
                state.turn_score,
                raw_ui_turn_score,
                state.enemy_hp,
                state.settle_mod_pct,
                state.elixir_pip,
            )
            if board_log_sig != self._last_board_log_sig:
                self._last_board_log_sig = board_log_sig
                def _fmt_rec_die(d):
                    nm = self._rules.dice[d.dice_id].name if d.dice_id in self._rules.dice else "未知"
                    flags = ("✓" if d.selected else "") + ("*减益" if d.debuffed else "")
                    return f"#{d.index}:{d.pip}({nm}{flags})"
                dice_line = ", ".join(_fmt_rec_die(d) for d in state.active_dice)
                mode_tag = (
                    f"池内匹配(剩{len(match_pool)})" if match_pool else "开放集直认"
                )
                eff_mult = compute_net_settle_multiplier(
                    weather=self._weather,
                    equipped_badge_ids=state.equipped_badge_ids,
                    turn_number=state.turn_number,
                    hot_dice_triggered=self._hot_dice_triggered,
                    player_hp=state.player_hp,
                    enemy_hp=state.enemy_hp,
                    settle_mod_pct=state.settle_mod_pct,
                )
                mult_src = "UI角标" if state.settle_mod_pct is not None else "规则推算"
                mult_tag = f" | 结算倍率={eff_mult:.0%}({mult_src})" if (abs(eff_mult - 1.0) >= 0.01 or state.settle_mod_pct is not None) else ""
                elix_tag = f" | 灵药点={state.elixir_pip}" if state.elixir_pip is not None else ""
                score_tag = (
                    f"{state.turn_score}(UI={raw_ui_turn_score})"
                    if raw_ui_turn_score != state.turn_score
                    else f"{state.turn_score}"
                )
                self.log_info(
                    f"[场上识别] 第{self._turn_number}回合 | {mode_tag} | 骰子=[{dice_line}] | 我方HP={state.player_hp} 敌方HP={state.enemy_hp} | 回合分={score_tag}{mult_tag}{elix_tag}"
                )
                self.info_set("场上识别", f"[{dice_line}]")

        solver = self._get_solver()
        advisor = getattr(self, '_advisor', None)
        suggestion = None
        def choose(view, choices):
            nonlocal suggestion
            suggestion = advisor.advise(self, view, choices)
            return suggestion
        # A red selection overrides the theoretical scoring model. Replan a
        # different subset on this roll, never retry the same rejected mask.
        roll_key=(state.turn_number,tuple(d.pip for d in state.active_dice))
        if roll_key!=getattr(self,'_rejected_roll',None):
            self._rejected_roll=roll_key
            self._rejected_picks=set()
        picked=frozenset(d.index for d in state.active_dice if d.selected)
        if (picked and state.phase==BattlePhase.PLAYER_SELECT
                and self._recognizer.has_red_invalid_selection(self.frame,state.active_dice)):
            self._rejected_picks.add(picked)
        if state.elixir_pip and any(any(state.active_dice[i].pip==state.elixir_pip
                for i in rejected) for rejected in self._rejected_picks):
            # A misread elixir overlay can invent a scoring single. Keep
            # ordinary pairs/triples and recompute using only proved faces.
            state=replace(state,elixir_pip=None)
        decision = solver.decide(state, advise=choose if advisor else None,rejected=self._rejected_picks)
        # If the exact planned selection contains a pip-1 die labeled as 星痕方块 (80893014) and the game marks it red
        # (e.g. wildcard already spent or mislabeled normal 1), re-solve treating those dice as ordinary 1s.
        selected_stars = {d.index for d in state.active_dice if d.selected and d.pip == 1 and d.dice_id == 80893014}
        if (
            selected_stars
            and {d.index for d in state.active_dice if d.selected} == set(decision.select_indices)
            and self._recognizer.has_red_invalid_selection(getattr(self, "frame", None), state.active_dice)
        ):
            plain_dice = [replace(d, dice_id=None) if d.index in selected_stars else d for d in state.active_dice]
            alternative = solver.decide(replace(state, active_dice=plain_dice))
            if alternative.select_indices and set(alternative.select_indices) != set(decision.select_indices):
                self.log_info("星痕组合显示红框，本次按普通 1 点重新选骰")
                decision = alternative
        if state.player_hp is not None and state.enemy_hp is not None:
            self.info_set("战况", f"我方 {state.player_hp} · 对手 {state.enemy_hp}")
        self.info_set("当前决策", decision.reason)

        if decision.action == ActionType.ROLL:
            review=getattr(self,'duel_review',None)
            if review and review.handover():
                self._turn_trackers.prev_turn_busted=True
            self._no_combo_since = 0.0
            self._hot_dice_triggered = False
            self._turn_banked_score = 0
            self._joined_mid_turn = False
            self._consecutive_select_failures = 0
            self._cached_settle_mod_key = None
            self._cached_settle_mod_pct = None
            # B7 fix: increment turn_number when starting a new turn (covers both settled AND busted previous turns!)
            if self._has_rolled_in_battle and self._last_phase != BattlePhase.PLAYER_ROLL:
                self._turn_number += 1
            self._has_rolled_in_battle = True
            self._turn_elixir_pip = None
            self._duel_hot = 0
            self._turn_trackers.reset_for_new_turn(prev_busted=self._turn_trackers.prev_turn_busted)
            if self._detected_core_badge == CoreBadgeArchetype.FLAME:
                heat_cap = 7 if self._detected_core_badge_level >= 3 else 8
                self._turn_trackers.heat_energy = min(float(heat_cap), self._turn_trackers.heat_energy + 1.0)
            full_pool = self._session_dice_pool or self._equipped_dice_pool
            self._remaining_dice_pool = list(full_pool) if full_pool else []
            self._prev_turn_enemy_hp = self._locked_enemy_hp
            self._locked_enemy_hp = state.enemy_hp
            self._pending_enemy_hp = None
            self.log_info(f"执行: 点击「投掷」(第{self._turn_number}回合)")
            if self._battle_roll_count >= 3:
                raise BattleTimeout("投掷按钮未响应，已停止重复点击")
            self._battle_roll_count += 1
            self._actuator.click_roll(self)
            self._last_phase = phase
            return True

        if decision.action == ActionType.WAIT:
            self._last_phase = phase
            if state.phase == BattlePhase.PLAYER_SELECT and state.active_dice:
                now = time.monotonic()
                if self._no_combo_since <= 0.0:
                    self._no_combo_since = now
                elif now - self._no_combo_since >= 3.5:
                    # Game did not bust after 3.5s -> likely an unconfigured Core Badge or special die rule
                    if self._try_fallback_recovery(state, solver):
                        self._no_combo_since = 0.0
                        return True
            return True

        if decision.action in (ActionType.REROLL, ActionType.SETTLE):
            self._no_combo_since = 0.0
            def _fmt_die(d):
                nm = self._rules.dice[d.dice_id].name if d.dice_id in self._rules.dice else "未知"
                return f"{d.pip}({nm}{'*减益' if d.debuffed else ''})"
            sel_set = set(decision.select_indices)
            all_desc = ", ".join(_fmt_die(d) for d in state.active_dice)
            sel_desc = ", ".join(_fmt_die(d) for d in state.active_dice if d.index in sel_set)
            rem_desc = ", ".join(_fmt_die(d) for d in state.active_dice if d.index not in sel_set) or "无(全消)"
            elixir_tag = f" | 灵药点={state.elixir_pip}" if state.elixir_pip is not None else ""
            self.log_info(
                f"[场上骰子] 全部=[{all_desc}] | 选中=[{sel_desc}] | 留骰=[{rem_desc}] | 本回合分={state.turn_score} | 连击={self._hot_dice_triggered}{elixir_tag}"
            )
            if decision.alternatives_summary:
                self.log_info(f"[方案对比] {decision.alternatives_summary}")
            recording = getattr(self, 'duel_trace', None) is not None
            if recording and (not self._calibration_board or any(d.dice_id is None for d in state.active_dice)):
                trace(self, 'frame', scene='board', image=self.frame)
                self._calibration_board = True
            executed = self._execute_select_and_act(state, decision, raw_ui_turn_score=raw_ui_turn_score,
                                                     numeric=(suggestion is decision))
            if executed:
                self._rejected_picks.clear()
            if recording:
                trace(self, 'decision', pips=[int(d.pip) for d in state.active_dice],
                      chosen=[int(i) for i in decision.select_indices], action=(executed or decision.action).name,
                      proposed=decision.action.name,
                      expected=int(decision.expected_turn_score or 0), numeric=suggestion is decision,
                      hp=[int(state.player_hp or 0), int(state.enemy_hp or 0)], applied=bool(executed),
                      turn=int(state.turn_number or 0))
            self._pending_board_sig = None
            self._last_phase = phase
            return True

        self._last_phase = phase
        return False

    def _sanitize_enemy_hp(self, raw_hp: int, phase: BattlePhase) -> int:
        """Guard enemy_hp against single-frame 3<->5 OCR glitches within a turn."""
        if phase == BattlePhase.PLAYER_ROLL or self._locked_enemy_hp is None:
            self._locked_enemy_hp = raw_hp
            self._pending_enemy_hp = None
            return raw_hp
        if raw_hp == self._locked_enemy_hp:
            self._pending_enemy_hp = None
            return self._locked_enemy_hp
        # Intra-turn 3<->5 jump (e.g. 550 -> 350 or 350 -> 550): require 2 consecutive identical frames to accept!
        if is_3_5_digit_confusion(raw_hp, self._locked_enemy_hp):
            if self._pending_enemy_hp == raw_hp:
                self._locked_enemy_hp = raw_hp
                self._pending_enemy_hp = None
                return raw_hp
            self._pending_enemy_hp = raw_hp
            self.log_info(f"[3↔5血量防线] 敌方HP疑似误读 ({self._locked_enemy_hp} -> {raw_hp})，暂保留 {self._locked_enemy_hp}")
            return self._locked_enemy_hp
        self._locked_enemy_hp = raw_hp
        self._pending_enemy_hp = None
        return raw_hp

    def _subtract_from_remaining_pool(self, state, selected_indices) -> None:
        """R10: Subtract selected dice IDs from remaining_dice_pool so next reroll matches strictly remaining dice."""
        if not self._remaining_dice_pool:
            return
        for idx in selected_indices:
            if idx < len(state.active_dice):
                did = state.active_dice[idx].dice_id
                if did is not None and did in self._remaining_dice_pool:
                    self._remaining_dice_pool.remove(did)

    def _try_fallback_recovery(self, state, solver: BattleSolver) -> bool:
        """Try one alternate scoring rule only if the badge could not be verified.

        Never probe arbitrary dice. The same highlight and score checks must
        pass before an alternative can trigger a reroll or settlement.
        """
        if self._hud_core_badge_confirmed:
            return False
        for badge in (CoreBadgeArchetype.FATE, CoreBadgeArchetype.RESONANCE, CoreBadgeArchetype.DANCE):
            if badge == state.core_badge or badge in self._tried_alt_badges:
                continue
            alt = replace(state, core_badge=badge)
            decision = solver.decide(alt)
            if decision.action not in (ActionType.REROLL, ActionType.SETTLE):
                continue
            self._tried_alt_badges.add(badge)
            self.log_info(f"复核徽记计分规则 {CORE_BADGE_CN[badge]}")
            if not self._execute_select_and_act(alt, decision):
                return False
            self._detected_core_badge = badge
            self._tried_alt_badges.clear()
            return True
        return False

    def _execute_select_and_act(self, state, decision, raw_ui_turn_score: int = None, *, numeric=False) -> ActionType | Literal[False]:
        """Click only the delta dice needed to match `decision.select_indices`, then verify & act.
        Return the action actually taken after live score checks, or False if rejected.
        """
        target_set = set(decision.select_indices)
        current_selected = {d.index for d in state.active_dice if d.selected}
        pre_click_score = state.turn_score if raw_ui_turn_score is None else raw_ui_turn_score

        # Toggle off wrongly selected dice first, then toggle on missing target dice
        to_unselect = sorted(current_selected - target_set)
        to_select = sorted(target_set - current_selected)
        click_indices = to_unselect + to_select

        # Color/HDR blind-spot guard: if visual highlight saw 0 dice selected yet UI 本回合得分 ALREADY matches
        # our exact expected_turn_score (and no invalid warning/red border), dice are already selected — do NOT toggle them off!
        score_already_confirmed = False
        if (
            click_indices
            and not current_selected
            and pre_click_score > state.turn_score
            and decision.expected_turn_score > 0
            and abs(pre_click_score - decision.expected_turn_score) <= 5
            and not state.has_no_combo_hint
            and not self._recognizer.has_red_invalid_selection(getattr(self, "frame", None), state.active_dice)
        ):
            score_already_confirmed = True
            click_indices = []
            self.log_info(
                f"[选骰得分闭环确认] UI本回合得分已为 {pre_click_score} (匹配目标 {decision.expected_turn_score})，跳过重复点击避免反选"
            )

        if click_indices:
            centers = [state.active_dice[i].center for i in click_indices if i < len(state.active_dice)]
            is_pm = self._actuator.is_post_message(self)
            self._actuator.select_dice(self, centers)
            self.sleep(0.24 if is_pm else 0.19)
            self._actuator.refresh_frame(self)

            # Closed-loop selection verification on real frames (fast highlight-only pass, skipping DiceNet 3D CNN!):
            # Never blindly click REROLL (especially planned Hot Dice!) if cloud lag dropped a die click!
            if getattr(self, "frame", None) is not None and len(state.active_dice) > 0:
                score_verified = False
                selection_matched = False
                for retry in range(2):
                    post_dice = self._recognizer.detect_pips_from_frame(self.frame, include_dice_id=False)
                    if [d.pip for d in post_dice] != [d.pip for d in state.active_dice]:
                        return False
                    actual_sel = {d.index for d in post_dice if d.selected}
                    if actual_sel == target_set:
                        selection_matched = True
                        break
                    # HDR/WGC color-shift fallback: if visual highlight reads [] (0 dice) yet UI 本回合得分
                    # cleanly jumped to match expected_turn_score with no red-invalid border, trust the score!
                    if not actual_sel and decision.expected_turn_score > 0:
                        cur_score = self._recognizer.read_turn_score(self)
                        cur_red = self._recognizer.has_red_invalid_selection(self.frame, state.active_dice)
                        if (
                            cur_score is not None
                            and cur_score > state.turn_score
                            and abs(cur_score - decision.expected_turn_score) <= 5
                            and not cur_red
                        ):
                            score_verified = True
                            self.log_info(
                                f"[选骰得分闭环确认] 高亮检测为空但实测得分={cur_score} 精确匹配目标 {decision.expected_turn_score}，确认选骰完成"
                            )
                            break
                    # Delayed cloud frames can show the entire old selection.
                    # Wait once instead of toggling every die back off.
                    if actual_sel == current_selected:
                        self.sleep(.38)
                        self._actuator.refresh_frame(self)
                        if retry == 0:
                            continue
                        break
                    if self._battle_phase() != BattlePhase.PLAYER_SELECT:
                        return False
                    missing = sorted(target_set - actual_sel)
                    extra = sorted(actual_sel - target_set)
                    fix_idxs = extra + missing
                    if not fix_idxs:
                        break
                    self.log_info(
                        f"[选骰闭环校验] 实际选中={sorted(actual_sel)} != 目标={sorted(target_set)}，第{retry + 1}次补点 {fix_idxs}"
                    )
                    # On retries, slightly shift Y within the 3D die hitbox (0.470 / 0.452) and use longer hold
                    retry_y = 0.470 if retry == 0 else 0.452
                    fix_pts = [
                        (state.active_dice[i].center[0], retry_y)
                        for i in fix_idxs
                        if i < len(state.active_dice)
                    ]
                    self._actuator.select_dice(self, fix_pts, click_delay=0.22, down_time=0.065)
                    self.sleep(0.26 if is_pm else 0.20)
                    self._actuator.refresh_frame(self)

                # Final safety gate: skip redundant re-scan if retry loop already matched or score-verified!
                if not score_verified and not selection_matched:
                    final_dice = self._recognizer.detect_pips_from_frame(self.frame, include_dice_id=False)
                    if [d.pip for d in final_dice] != [d.pip for d in state.active_dice]:
                        return False
                    if final_dice:
                        final_sel = {d.index for d in final_dice if d.selected}
                        if final_sel != target_set:
                            # Final score check before intercepting (handles HDR/color shift on last retry)
                            cur_score = self._recognizer.read_turn_score(self)
                            cur_red = self._recognizer.has_red_invalid_selection(self.frame, state.active_dice)
                            if not (
                                not final_sel
                                and cur_score is not None
                                and cur_score > state.turn_score
                                and decision.expected_turn_score > 0
                                and abs(cur_score - decision.expected_turn_score) <= 5
                                and not cur_red
                            ):
                                self._consecutive_select_failures += 1
                                msg = (
                                    f"[选骰安全拦截] 补点后实际选中={sorted(final_sel)} != 目标={sorted(target_set)} "
                                    f"(实测分={cur_score}, 目标分={decision.expected_turn_score}, 连续失败={self._consecutive_select_failures})，禁止盲目操作，等待下一帧重算"
                                )
                                if self._consecutive_select_failures >= 3:
                                    raise BattleTimeout(msg)
                                self.log_info(msg)
                                return False

        # Closed-loop check: re-read live turn_score via dedicated 0-9 DigitRecognizer AND invalid-combo warning
        digit_score = None
        digit_conf = 0.0
        if getattr(self, "frame", None) is not None and self._recognizer._digit_recognizer.loaded:
            digit_score, digit_conf = self._recognizer._digit_recognizer.read_int(
                self.frame, BattleRegions.TURN_SCORE_VALUE, min_conf=0.52, ignore_left_icon=False
            )
        live_score = digit_score if (digit_score is not None and digit_conf >= 0.55) else _parse_int(_ocr_text(self, BattleRegions.TURN_SCORE_VALUE))
        # R9-a: 3<->5 cross-check against engine theoretical score (only when NOT high-confidence DigitRecognizer!)
        if (
            live_score is not None
            and digit_conf < 0.72
            and decision.expected_turn_score > 0
            and is_3_5_digit_confusion(live_score, decision.expected_turn_score)
        ):
            self.log_info(
                f"[3↔5得分防线] UI得分 {live_score} 与理论分 {decision.expected_turn_score} 呈3/5混淆，刷新复核"
            )
            self._actuator.refresh_frame(self)
            re_score = self._recognizer.read_turn_score(self)
            if re_score is not None and not is_3_5_digit_confusion(re_score, decision.expected_turn_score):
                live_score = re_score
            else:
                live_score = decision.expected_turn_score

        no_combo_hint = _ocr_text(self, BattleRegions.NO_COMBO_HINT)
        has_red_invalid = self._recognizer.has_red_invalid_selection(getattr(self, "frame", None), state.active_dice)
        # "当前未选中任何得分组合" is a ~1.5s fading toast: if live_score cleanly increased above state.turn_score
        # with no coral-red invalid border, the toast is stale from an earlier click and must NOT reject a valid pick!
        score_rose_cleanly = (
            live_score is not None
            and live_score > state.turn_score
            and not has_red_invalid
        )
        has_invalid_warning = has_red_invalid or (
            (("未选中任何得分组合" in no_combo_hint) or ("未选中" in no_combo_hint))
            and not score_rose_cleanly
        )
        # Note: under 灵药徽记, picking a single Elixir die deals direct damage with +0 score (valid GREEN highlight!),
        # so do NOT flag unchanged score as invalid when picking Elixir pip(s) without red border / warning!
        is_elixir_zero_score_pick = (
            state.core_badge == CoreBadgeArchetype.ELIXIR
            and state.elixir_pip is not None
            and any(state.active_dice[i].pip == state.elixir_pip for i in target_set if i < len(state.active_dice))
        )
        # 丰饶 IV allows a zero-score 2/6 only on the last remaining die.
        zero_legal = is_elixir_zero_score_pick or (
            len(state.active_dice) == 1 and target_set == {0}
            and state.active_dice[0].pip in self._weather.single_die_extra_pips
        )
        score_unchanged_after_new_pick = (
            bool(to_select)
            and (not zero_legal)
            and state.turn_score > 0
            and live_score is not None
            and live_score == state.turn_score
        )
        action = decision.action
        hot_kill_blocked = self._weather.require_hot_dice_to_kill and (not self._hot_dice_triggered)
        damage_cap_blocked = (
            self._weather.damage_cap_active and state.enemy_hp is not None and state.enemy_hp > self._weather.damage_limit
        )
        settle_mult = compute_net_settle_multiplier(
            weather=self._weather,
            equipped_badge_ids=state.equipped_badge_ids,
            turn_number=state.turn_number,
            hot_dice_triggered=self._hot_dice_triggered,
            player_hp=state.player_hp,
            enemy_hp=state.enemy_hp,
            settle_mod_pct=state.settle_mod_pct,
        )
        effective_live_score = int(round(live_score * settle_mult)) if live_score is not None else None
        if (live_score is not None and not has_invalid_warning and not score_unchanged_after_new_pick):
            if live_score < self._weather.min_settle_score:
                action = ActionType.REROLL
            elif self._weather.damage_cap_active and effective_live_score >= self._weather.damage_limit:
                action = ActionType.SETTLE
        # Keep a lethal roll open only on Manfred's middle bar, when a
        # verified resonance selection guarantees a scoring follow-up.
        leftover = [d for d in state.active_dice if d.index not in target_set]
        can_heal = (
            numeric and action == ActionType.REROLL
            and self._weather.code == 40412 and self._duel_phase == 1 and self._duel_hot < 3
            and state.core_badge == CoreBadgeArchetype.RESONANCE
            and getattr(self, 'duel_match', None) and state.player_hp
            and state.player_hp < self.duel_match['health'] - 100
            and len(state.equipped_dice_pool) >= 5
            and (not leftover or (len(leftover) == 2 and self._duel_hot == 0
                                  and any(d.dice_id == 80893009 for d in leftover)))
        )
        clears_bar = (
            (not has_invalid_warning)
            and (not score_unchanged_after_new_pick)
            and (not hot_kill_blocked)
            and (not damage_cap_blocked)
            and effective_live_score is not None
            and live_score >= self._weather.min_settle_score
            and state.enemy_hp is not None
            and effective_live_score >= state.enemy_hp > 0
        )
        if clears_bar and not can_heal:
            action = ActionType.SETTLE
            if abs(settle_mult - 1.0) >= 0.01:
                self.log_info(
                    f"实测本回合得分 {live_score} (结算倍率 {settle_mult:.0%} -> 实际伤害 {effective_live_score}) >= 敌方HP {state.enemy_hp}，触发斩杀结算"
                )
            else:
                self.log_info(f"实测本回合得分 {live_score} >= 敌方HP {state.enemy_hp}，触发斩杀结算")

        # Self-healing: invalid combos either drop live_score to 0 (first roll), leave banked turn_score
        # unchanged after picking new dice, OR display "当前未选中任何得分组合".
        already_selected_valid = (
            (not has_invalid_warning)
            and (not click_indices)
            and bool(target_set)
            and (
                score_already_confirmed
                or all(state.active_dice[i].selected for i in target_set if i < len(state.active_dice))
            )
        )
        if ((live_score == 0 and not already_selected_valid and not zero_legal)
                or has_invalid_warning or score_unchanged_after_new_pick):
            self._consecutive_select_failures += 1
            if (has_invalid_warning or score_unchanged_after_new_pick) and click_indices:
                msg = (
                    f"检测到无效选骰 (live={live_score}, base={state.turn_score}, "
                    f"徽记锁定={CORE_BADGE_CN.get(state.core_badge, state.core_badge.value)}, 连续失败={self._consecutive_select_failures})，等待下一帧重新识别"
                )
            else:
                msg = (
                    f"选骰无效 (live={live_score}, hint={no_combo_hint or '无'}, 连续失败={self._consecutive_select_failures})，跳过本次操作等待下一帧重试"
                )
            if has_red_invalid:
                if frozenset(target_set) not in self._rejected_picks:
                    self._actuator.reset_watchdog()
                self._rejected_picks.add(frozenset(target_set))
                self.info_set('重试','游戏判定组合无效，重新选择计分方块')
            if self._consecutive_select_failures >= (6 if has_red_invalid else 3):
                raise BattleTimeout(msg)
            self.log_info(msg)
            return False

        # A disappearing label, changed hand, or open modal invalidates the
        # plan. Do not issue an action using pre-animation coordinates.
        if self._battle_phase() != BattlePhase.PLAYER_SELECT:
            return False
        post = self._recognizer.detect_pips_from_frame(self.frame, include_dice_id=False)
        if [d.pip for d in post] != [d.pip for d in state.active_dice]:
            return False
        visible = {d.index for d in post if d.selected}
        if visible != target_set and not (
            not visible and live_score is not None and live_score > state.turn_score
            and abs(live_score - decision.expected_turn_score) <= 5
        ):
            return False
        self._consecutive_select_failures = 0
        # Update per-turn trackers on valid selection
        self._turn_trackers.select_count += 1
        self._turn_trackers.is_first_roll_of_turn = False
        for idx in target_set:
            if idx < len(state.active_dice):
                self._turn_trackers.picked_pips_mask |= 1 << state.active_dice[idx].pip
        if len(target_set) >= 4:
            self._turn_trackers.first_4plus_used = True
        if len(target_set) <= 2:
            self._turn_trackers.first_2minus_used = True
        if "个" in decision.reason:
            self._turn_trackers.first_triple_used = True
        if any(label in decision.reason for label in ("个", "对子", "三对")):
            self._turn_trackers.group_used = True
        if "顺子" in decision.reason:
            self._turn_trackers.run_used = True
        if "顺子" in decision.reason and len(target_set) >= 4:
            self._turn_trackers.first_4straight_used = True
        if decision.reason.count("对子") >= 2:
            self._turn_trackers.first_2pairs_used = True
        if state.core_badge == CoreBadgeArchetype.DANCE and len(target_set) >= 5:
            self._turn_trackers.dance_l3_used = True
        if state.core_badge == CoreBadgeArchetype.ELIXIR and state.elixir_pip is not None:
            elix_cnt = sum(
                1 for idx in target_set if idx < len(state.active_dice) and state.active_dice[idx].pip == state.elixir_pip
            )
            self._turn_trackers.elixir_triggers_used += elix_cnt
        if state.core_badge == CoreBadgeArchetype.FLAME and not state.blazing_state:
            heat_cap = 7 if state.core_badge_level >= 3 else 8
            for idx in target_set:
                if idx < len(state.active_dice):
                    did = state.active_dice[idx].dice_id
                    if did == 80893022:
                        self._turn_trackers.heat_energy = min(float(heat_cap), self._turn_trackers.heat_energy + 2.0)
                    elif did in (80893025, 80893019):
                        self._turn_trackers.heat_energy = min(float(heat_cap), self._turn_trackers.heat_energy + 1.0)

        if action == ActionType.SETTLE:
            self.log_info(f"执行结算: {decision.reason} (UI得分={live_score})")
            self._actuator.click_settle(self)
            self._final_settlement=bool(clears_bar and self._duel_phase==2
                                      and self._weather.code==40412)
            if clears_bar and getattr(self, 'duel_match', None):
                self._duel_phase = min(self._duel_phase + 1, len(self.duel_match['hp']) - 1)
            self._hot_dice_triggered = False
            self._turn_banked_score = 0
            self._turn_trackers.prev_turn_busted = False
            if state.core_badge == CoreBadgeArchetype.FLAME and state.blazing_state:
                self._turn_trackers.heat_energy = 0.0
            full_pool = self._session_dice_pool or self._equipped_dice_pool
            self._remaining_dice_pool = list(full_pool) if full_pool else []
        else:
            self._turn_banked_score = live_score if live_score is not None else decision.expected_turn_score
            if state.core_badge == CoreBadgeArchetype.FLAME and not state.blazing_state:
                heat_cap = 7 if state.core_badge_level >= 3 else 8
                self._turn_trackers.heat_energy = min(float(heat_cap), self._turn_trackers.heat_energy + 1.0)
            if len(target_set) == len(state.active_dice):
                self._hot_dice_triggered = True
                self._duel_hot += 1
                self._turn_trackers.walkman_used = True
                self._turn_trackers.camera_active = True
                full_pool = self._session_dice_pool or self._equipped_dice_pool
                self._remaining_dice_pool = list(full_pool) if full_pool else []
            else:
                rem_after = len(state.active_dice) - len(target_set)
                if rem_after == 1 and 80895020 in (state.equipped_badge_ids or ()):
                    self._turn_trackers.fool_ship_used_in_battle = True
                self._subtract_from_remaining_pool(state, target_set)
            self.log_info(f"执行重投: {decision.reason} (UI得分={live_score})")
            self._actuator.click_reroll(self)
            # Wait briefly for reroll animation to begin so next tick does not double-click reroll
            self.sleep(0.55)
        if getattr(self,'duel_review',None):
            self.duel_review.play(state,replace(decision,action=action))
        return action
