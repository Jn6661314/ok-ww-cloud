"""Safe Chinese challenge-page controls for OK-WW. No wager actions are implemented.

Layout and inventory handling adapted from KZHIWEI, ok-wuthering-waves PR 1977,
320d7f1e7bf35075962e2e72c87f4e060f908c57, AGPL-3.0. See wardrobe/__init__.py.
"""
from dataclasses import dataclass
import re

from .rivals import BOSSES, match_name
from .wardrobe import Gear, MAIN, RISK, SetupError, has_dialog, slot_requirements
from .wardrobe.cards import has_curios, read_emblem, slot_rows
from .wardrobe.loadout import InvalidPlan, Plan

TITLE = (.008, .02, .17, .10)
NAME = (.63, .45, .885, .513)
START = (.38, .86, .62, .965)
BUILD = (.015, .60, .18, .68)
TABS = (.26, .655, .75, .715)
RANKED = (.39, .52, .61, .63)
REWARDS = (.28, .718, .72, .86)
# The red backgrounds are sampled clear of the numbers, labels and completion ticks.
LAYOUTS = {
    ('简单', '困难', '对决'): (.338, .501, .664),
    ('简单', '对决'): (.419, .581),
}


def _boxes(task, frame, area):
    return task.ocr(*area, frame=frame, threshold=.58)


def _text(task, frame, area):
    return ''.join(''.join(b.name.split()) for b in _boxes(task, frame, area))


def _button(task, frame, area, text):
    return next((b for b in _boxes(task, frame, area) if ''.join(b.name.split()) == text), None)


def _rival(task, frame):
    if frame is None or abs(frame.shape[1] / frame.shape[0] - 16 / 9) > .015:
        return ''
    if '挑战详情' not in _text(task, frame, TITLE):
        return ''
    boxes = sorted(_boxes(task, frame, NAME), key=lambda b: b.x)
    return match_name(''.join(b.name for b in boxes if b.center()[1] < frame.shape[0] * .503))


def leave_list_if_confirmed(task) -> bool:
    """Resume from a preset list, never from an editor, a popup or a draft."""
    previous = None
    for _ in range(2):
        frame = task.next_frame()
        if frame is None or abs(frame.shape[1] / frame.shape[0] - 16 / 9) > .015:
            return False
        if '装备调整' not in _text(task, frame, TITLE) or not (
                _button(task, frame, MAIN, '编辑') or _button(task, frame, MAIN, '新建方案')):
            return False
        if (has_dialog(frame) or _button(task, frame, (.56, .56, .80, .71), '确定')
                or RISK.search(_text(task, frame, (.23, .37, .77, .57)))):
            return False
        visible = tuple(sorted((slot, badge) for slot, y in slot_rows(task, frame).items()
                               if (badge := read_emblem(frame, y))))
        if not visible or (previous and visible != previous):
            return False
        if not previous:
            task.sleep(.18)
        previous = visible
    task.executor.check_enabled()
    task.send_key('esc', down_time=.08, after_sleep=1.15)
    for _ in range(5):
        frame = task.next_frame()
        if (_rival(task, frame) and not has_dialog(frame) and _button(task, frame, START, '开始挑战')
                and _button(task, frame, BUILD, '装备调整')
                and not _button(task, frame, (.56, .56, .80, .71), '确定')):
            return True
        task.sleep(.3)
    return False


def _tab_colour(frame, x):
    h, w = frame.shape[:2]
    # Two separated samples: a mostly red or mostly white background must agree.
    y = slice(round(h * .680), round(h * .693))
    colours = []
    for offset in (-.053, -.043):
        b, g, r = frame[y, round((x + offset - .004) * w):round((x + offset + .004) * w), :3].mean(axis=(0, 1))
        colours.append('red' if r > 126 and r - max(b, g) > 53 else
                       'white' if min(b, g, r) > 169 and max(b, g, r) - min(b, g, r) < 54 else '')
    return colours[0] if colours[0] == colours[1] else ''


@dataclass(frozen=True)
class _Page:
    name: str
    selected: str
    target: float
    start: tuple[int, int]
    build: tuple[int, int]
    emblem: str = ''
    slots_ok: bool = True


def _cleared_final(task, frame, name, expected):
    # After the first clear the boss banner disappears. Both reward cards
    # instead carry white ticks. Never use this layout to identify a new NPC.
    if (name != BOSSES[-1] or name != expected
            or not (getattr(task, 'require_emblem', False) or task.config.get('运行模式')=='只打牌')
            or '首胜奖励' not in _text(task, frame, REWARDS)):
        return False
    h, w = frame.shape[:2]
    def bright(x, y):
        area = frame[round(h*(y-.006)):round(h*(y+.006)),
                     round(w*(x-.003)):round(w*(x+.003)), :3]
        return (area.min(axis=2)>207).mean()
    for x in (.4705, .5295):
        if (min(bright(x+dx,y) for dx,y in
                ((-.011,.789),(-.006,.8),(.0065,.788),(.014,.774))) < .21
                or bright(x-.008,.772) > .25):
            return False
    return True


def _inspect(task, difficulty, expected, *, frame=None):
    if frame is None:
        frame = task.next_frame()
    name = _rival(task, frame)
    if not name or (expected and expected != name):
        raise SetupError('对手姓名不清楚或已切换')
    start = _button(task, frame, START, '开始挑战')
    build = _button(task, frame, BUILD, '装备调整')
    if not start or not build:
        raise SetupError('未同时确认装备调整和开始挑战')
    labels = []
    for box in sorted(_boxes(task, frame, TABS), key=lambda b: b.x):
        label = re.search('简单|困难|对决', ''.join(box.name.split()))
        if label:
            labels.append((label.group(), box.center()[0] / frame.shape[1]))
    if difficulty == '挑战赛':
        if (name not in BOSSES or labels or
                ('挑战赛' not in _text(task, frame, RANKED) and
                 not _cleared_final(task, frame, name, expected))):
            raise SetupError('未确认挑战赛标志及守关对手')
        selected, target = difficulty, 0.
    else:
        names = tuple(label for label, _ in labels)
        positions = LAYOUTS.get(names)
        if name in BOSSES or not positions or difficulty not in names:
            raise SetupError(f'{name} 的「{difficulty}」难度不可用或标签不完整')
        if any(abs(pos - x) > .032 for (_, pos), x in zip(labels, positions)):
            raise SetupError('难度栏位置异常')
        colours = [_tab_colour(frame, x) for x in positions]
        if colours.count('red') != 1 or '' in colours:
            raise SetupError('无法确认难度选中状态')
        selected = names[colours.index('red')]
        target = positions[names.index(difficulty)]
    if selected == difficulty and RISK.search(_text(task, frame, REWARDS)):
        raise SetupError('检测到押注或消耗提示')
    if has_dialog(frame) or _button(task, frame, (.56, .56, .80, .71), '确定'):
        raise SetupError('挑战详情存在未处理的确认框')
    count, unlocked = slot_requirements(task)
    slots_ok = not count or has_curios(frame, count, unlocked)
    if count and count == unlocked and slots_ok:
        # The red diamond is also shown for newly unlocked equipment.
        hint = _text(task, frame, (.182, .618, .402, .66))
        slots_ok = '槽位' not in hint and '空的收藏品' not in hint
    return _Page(name, selected, target, start.center(), build.center(), read_emblem(frame), slots_ok)


def _choose(task, difficulty, expected):
    """Require two stable, independently captured readings after the last tab click."""
    previous = None
    taps = 0
    for _ in range(6):
        try:
            page = _inspect(task, difficulty, expected)
        except SetupError as err:
            previous, reason = None, str(err)
            task.sleep(.25)
            continue
        expected = page.name
        if page.selected != difficulty:
            if taps >= 2:
                raise SetupError(f'{difficulty} 未解锁或切换未生效')
            task.executor.check_enabled()
            task.click(page.target, .686, down_time=.08, after_sleep=.8)
            previous, reason = None, '等待难度切换'
            taps += 1
            continue
        if previous == page.name:
            return page
        previous, reason = page.name, '挑战画面尚未稳定'
        task.sleep(.18)
    raise SetupError(reason)


def _enter(task, difficulty, page, profile):
    task.executor.check_enabled()
    strict = getattr(task, 'require_emblem', False)
    wanted = task._verified_build.core if task._verified_build else ''
    count, unlocked = slot_requirements(task)
    if not page.slots_ok:
        task.duel_build_blocked = True
        raise SetupError(f'未核实已携带 {count} 件收藏品，保留在挑战详情')
    if strict:
        try:
            wanted = Plan.read(task.duel_build).core
        except InvalidPlan:
            wanted = ''
        # Fail closed even when automatic equipment is disabled. No stored
        # slot, OCR prediction or opponent emblem can authorize a challenge.
        page = _inspect(task, difficulty, page.name)
        for _ in range(3):
            if page.emblem or page.selected!=difficulty or not page.slots_ok:
                break
            task.sleep(.22)
            page=_inspect(task,difficulty,page.name)
        if page.selected != difficulty:
            raise SetupError('开局前难度发生变化')
    if task._verified_build and page.emblem and page.emblem != task._verified_build.core:
        task._verified_build = task._duel_active = None
    task.arm_battle()
    # A new screenshot is mandatory after the dice scan; never reuse its old button.
    latest = _inspect(task, difficulty, page.name)
    if (wanted and page.emblem in ('',wanted) and latest.emblem in ('',wanted)
            and not (latest.emblem==page.emblem==wanted)):
        # A moving highlight can obscure an icon for a frame. Reacquire two
        # consecutive reads, never accept a different badge or difficulty.
        task.info_set('配装','徽记图标暂时不清晰，重新核对')
        for _ in range(5):
            if (latest.selected!=difficulty or not latest.slots_ok
                    or latest.emblem not in ('',wanted)
                    or latest.emblem==page.emblem==wanted):
                break
            task.sleep(.22)
            page,latest=latest,_inspect(task,difficulty,page.name)
    if latest.selected != difficulty:
        raise SetupError('开局前难度发生变化')
    if profile != getattr(task, 'duel_profile', ''):
        raise SetupError('开局前角色发生变化')
    if getattr(task, 'duel_trace', None):
        from .records import trace
        trace(task, 'frame', scene='detail', image=task.frame)
    task.duel_emblem = latest.emblem if latest.emblem == page.emblem else ''
    if not page.slots_ok or not latest.slots_ok:
        task.duel_build_blocked = True
        raise SetupError(f'开局复核未见 {count} 件收藏品，保留在挑战详情')
    if strict and (not wanted or task.duel_emblem != wanted):
        task.duel_build_blocked = True
        raise SetupError(f'未能连续核实{wanted or "目标徽记"}，保留在挑战详情')
    if task._verified_build and task.duel_emblem != task._verified_build.core:
        raise SetupError('开局前配装发生变化')
    task.executor.check_enabled()
    if not task.click(*latest.start, down_time=.09, after_sleep=1.3):
        raise SetupError('开始挑战点击未送达')
    confirmed = False
    for _ in range(8):
        frame = task.next_frame()
        if frame is not None:
            message = _text(task, frame, (.28, .415, .72, .54))
            if RISK.search(message):
                raise SetupError('检测到消耗确认，已停止')
            button = _button(task, frame, (.56, .56, .80, .71), '确定')
            if button:
                if confirmed or '槽位' not in message or '开始挑战' not in message:
                    raise SetupError('出现未识别的确认框')
                if count and count == unlocked:
                    # A full plan cannot legitimately produce this warning.
                    # Do not suppress it. Only tell the route to move on after
                    # confirming we have returned to the same challenge page.
                    task.executor.check_enabled()
                    task.send_key('esc', down_time=.08, after_sleep=.8)
                    _choose(task, difficulty, page.name)
                    task.duel_build_blocked = True
                    raise SetupError('游戏提示有未装备的收藏品槽位，已取消挑战')
                from .sense import once
                if once(task,frame):
                    frame=task.next_frame()
                    message=_text(task,frame,(.28,.415,.72,.54))
                    button=_button(task,frame,(.56,.56,.80,.71),'确定')
                    if not button or RISK.search(message) or '槽位' not in message or '开始挑战' not in message:
                        raise SetupError('勾选后空位提示已变化，未确认')
                task.executor.check_enabled()
                task.click(*button.center(), down_time=.08, after_sleep=1)
                confirmed = True
            elif '挑战详情' not in _text(task, frame, TITLE) and not _button(task, frame, START, '开始挑战'):
                return
        task.sleep(.4)
    raise SetupError('未确认进入对局，未重复点击')


class SetupMixin:
    def init_setup(self):
        self.default_config.update({'_duel_preset': '', '_duel_build': [],
                                    '_duel_presets': [], '_duel_pending': False,
                                    '_duel_profiles': {}})
        self.duel_profile = self.duel_emblem = ''
        self.require_emblem = self.duel_build_blocked = False
        self._duel_active = self._verified_build = None
        self.duel_build = None
        self._prep_rival = ''

    def challenge_name(self) -> str:
        """Read and remember the canonical opponent on the current challenge page."""
        self._prep_rival = _rival(self, self.next_frame())
        return self._prep_rival

    def start_challenge(self, difficulty: str, *, auto_equip: bool) -> bool:
        self._verified_build = None
        self.duel_build_blocked = False
        self.duel_emblem = ''
        profile = getattr(self, 'duel_profile', '')
        expected, self._prep_rival = self._prep_rival, ''
        try:
            if difficulty not in ('简单', '困难', '挑战赛'):
                raise SetupError('仅支持简单、困难或挑战赛')
            self.info_set('开局', '核对对手与难度')
            page = _choose(self, difficulty, expected)
            if profile != getattr(self, 'duel_profile', ''):
                raise SetupError('选择对手时角色发生变化')
            if auto_equip and profile and self.duel_build is not None:
                # A freshly saved row may still be scrolling when first read.
                # Re-enter once to resolve the save journal and activate it.
                for attempt in range(2):
                    gear = Gear(self)
                    self.duel_retry_gear=False
                    if gear.prepare(page):
                        page = _choose(self, difficulty, page.name)
                    if self.duel_retry_gear and not attempt:
                        self.info_set('配装','调整未生效 · 留在当前对手重试一次')
                        continue
                    if page.slots_ok and not (gear.required and gear.pending):
                        break
            self.info_set('开局', f'{page.name} · {difficulty}')
            _enter(self, difficulty, page, profile)
            return True
        except SetupError as err:
            self.info_set('开局', str(err))
            self.log_info(f'方块对决已暂停，{err}')
            return False
