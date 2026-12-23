import time

from src.char.BaseChar import BaseChar


class Aemeath(BaseChar):
    """爱弥斯(定制 v1.5.15)。

    上游原版逻辑: 队里有副C时, 只有"变奏入场 + 两个队友都满协奏退场且 buff
    未超时"(has_all_buff)才出招, 否则站场待机立即切人。实测该条件几乎永远
    不成立(副C轮转经常在协奏未满时被切走, last_buff_time 不打点), 导致爱弥
    斯每次上场 0.3 秒内被切走, 全场零输出(技能动作日志恒 0 次)。

    定制改动: 只要变奏入场(has_intro)就正常输出 —— 强化E/大招/二段大仍由
    模板判定(lib2_available/enhance_e_available)兜底, 不会乱放; 未入场且
    队里有副C时保持上游待机行为(不抢站场)。
    """

    LIBERATION_COOLDOWN = 25
    LIBERATION_FORCE_DURATION = 30
    LIB2_PREPARE_WINDOW = 8
    INTRO_LIBERATION_DELAY = 14

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.enhance_e_cast_this_turn = False
        self.lib2_cast_this_turn = False
        self.must_cast_lib2_this_turn = False

    def _phone_mirror(self):
        return bool(getattr(getattr(self.task, 'touch', None), 'is_phone_mirror', False))

    def _template_threshold(self, threshold=0.7):
        # 投屏低清 + 编码压缩会把 PC 小模板分数压低，0.7 下 lib2/强化E 永远认不出。
        return 0.48 if self._phone_mirror() else threshold

    def lib2_available(self):
        return bool(self.task.find_one('aemeath_lib2', threshold=self._template_threshold()))

    def waits_for_intro(self):
        teammates = [char for char in getattr(self.task, 'chars', []) if char and char is not self]
        # 双人队只有治疗队友时无法集齐两份增益，由爱弥斯直接站场输出。
        if len(teammates) == 1 and teammates[0].is_healer:
            return False
        # 三人队有副C时只在变奏入场输出，两个队友都不是副C时由爱弥斯站场输出。
        return len(teammates) != 2 or any(char.is_sub_dps for char in teammates)

    def do_perform(self):
        self.enhance_e_cast_this_turn = False
        self.lib2_cast_this_turn = False
        self.must_cast_lib2_this_turn = self.has_all_buff() and self.has_intro
        if not self.has_intro and self.waits_for_intro():
            # 没有变奏入场且队里有副C: 保持上游待机行为(不抢站场), 只处理重击
            while self.has_long_action():
                if self.handle_heavy():
                    self.sleep(0.3)
            return self.switch_next_char()

        if self.has_intro:
            self.continues_normal_attack(2.1)

        self.perform_everything()

        self.switch_next_char()

    def lib(self):
        is_lib2 = self.lib2_available()
        liberated = self.click_liberation(wait_if_cd_ready=0)
        if not liberated:
            return False
        if is_lib2:
            self.lib2_cast_this_turn = True
            return True
        if self._phone_mirror():
            # 手机端低清模板认不出二段大图标，但第一次大招按完后间隔一小段
            # 再按一次 R 就能接上二段；没到窗口时只是白点，不会误伤。
            self.sleep(0.6)
            self.task.send_key('r', after_sleep=0.2)
            self.lib2_cast_this_turn = True
        return True

    def record_enhance_e(self):
        self.enhance_e_cast_this_turn = True

    def required_action_pending(self):
        return (self.has_intro and not self.enhance_e_cast_this_turn) or (
                self.must_cast_lib2_this_turn and not self.lib2_cast_this_turn)

    def continue_after_action(self, start):
        if self.has_long_action():
            return time.time()
        if self.required_action_pending():
            return start
        return None

    def perform_everything(self):
        start = time.time()
        while self.time_elapsed_accounting_for_freeze(start) < 12:
            self.cycle_start()
            if self.handle_heavy():
                start = time.time()
                if not self.f_break():
                    self.sleep(0.1)
                self.check_combat()
                continue
            if self.lib():
                if self.lib2_cast_this_turn:
                    return
                action_performed = True
            elif self.enhance_e_available():
                if self.click_resonance(has_animation=True, send_click=True, animation_min_duration=0.5,
                                        time_out=1.5)[0]:
                    self.record_enhance_e()
                    self.click_echo(time_out=0)
                    self.task.next_frame()
                self.lib()
                if self.lib2_cast_this_turn:
                    return
                action_performed = True
            else:
                self.click()
                action_performed = False
            if action_performed:
                start = self.continue_after_action(start)
                if start is None:
                    return
            self.cycle_sleep()

    def enhance_e_available(self):
        threshold = self._template_threshold()
        return self.task.find_one('aemeath_e1', threshold=threshold) or self.task.find_one(
            'aemeath_e2', threshold=threshold)

    def heavy_wait_highlight_down(self):
        self.task.mouse_down()
        ret = self.task.wait_until(lambda: not self.has_long_action(), time_out=1.2)
        self.task.mouse_up()
        self.sleep(0.01)
        return ret

    def handle_heavy(self):
        if not self.has_long_action():
            return False
        if self.heavy_wait_highlight_down():
            return True
        return False

    def on_combat_end(self, chars):
        self.switch_other_char()
