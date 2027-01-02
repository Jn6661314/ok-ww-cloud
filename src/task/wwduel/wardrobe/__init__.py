"""Adaptation of the grid reader and loadout controls from
KZHIWEI/ok-wuthering-waves, src/task/square_up/setup.py, licensed under AGPL-3.0.
https://github.com/KZHIWEI/ok-wuthering-waves/tree/320d7f1e7bf35075962e2e72c87f4e060f908c57

Use blanks first. At capacity only an unused script-created card with its
original name, slot, profile and icons verified can enter the editor.
"""
import re
from collections import Counter

import cv2

from .cards import (card_features, challenge_features, has_curios, model_in_single_slot, read_emblem,
                    same_challenge, same_icons, selected, slot_rows)
from .loadout import EMBLEMS, InvalidPlan, Plan, choose_dice, choose_curios, full_name

COLUMNS = (.0797, .1477, .2156, .2844)
MAIN = (.55, .75, .92, .92)
DICE_TAB, CURIO_TAB = (.115, .14), (.25, .14)
TAB_CORNER = {DICE_TAB: .06, CURIO_TAB: .3}
DETAILS = (.008, .02, .17, .10)
PICKING = (.06, .07, .35, .17)
NEW = (.1, .31, .45, .95)
PRESET_LIMIT = 8
# Plans used at different ranks need not occupy slots at the same time.
BUILD_LIMIT = 10
# The selected card can land at 0.839. Its lowest icon and the full
# selection border are both visible there, above the grid mask.
ROW_TOP, ROW_BOTTOM = .232, .854
RISK = re.compile('押注|下注|投入|押入|赌注|旧瓶盖|消耗|购买|支付|充值|兑换|扣除')


def has_dialog(frame):
    h, w = frame.shape[:2]
    message = frame[round(.42*h):round(.535*h), round(.32*w):round(.68*w), :3]
    return (message.min(axis=2) > 190).mean() > .58


class SetupError(RuntimeError):
    """A screen or an allowed transition could not be verified."""


def slot_requirements(task):
    """Automatic routes distinguish unlocked capacity from attainable gear."""
    match = getattr(task, 'duel_match', None) or {}
    if 'slots' not in match:
        return 0, 0
    count = match['slots']
    unlocked = match.get('unlocked_slots', count)
    if type(count) is not int or type(unlocked) is not int or not 1 <= count <= unlocked <= 3:
        raise SetupError('路线收藏品槽位数据异常')
    return count, unlocked


class _KeepCurrent(Exception):
    """Known, recoverable equipment limitation before saving anything."""


class Gear:
    def __init__(self, task):
        self.task = task
        self.profile = getattr(task, 'duel_profile', '')
        self.required, self.unlocked = slot_requirements(task)
        self._draft = False
        self.revising = None
        self.pending = None

    def _check_profile(self):
        if not self.profile or self.profile != getattr(self.task, 'duel_profile', ''):
            raise SetupError('配装期间角色发生变化')

    def _shot(self):
        self._check_profile()
        frame = self.task.next_frame()
        if frame is None:
            raise SetupError('配装期间未收到画面')
        h, w = frame.shape[:2]
        if abs(w / h - 16 / 9) > .015:
            raise SetupError('装备页面比例发生变化')
        if has_dialog(frame):
            body = ''.join(b.name for b in self.task.ocr(.23, .37, .77, .57, frame=frame, threshold=.45))
            if RISK.search(''.join(body.split())):
                raise SetupError('检测到装备消耗提示，未确认')
            raise SetupError('配装期间出现确认框，未点击')
        return frame

    def _find(self, region, text, frame=None, *, exact=False):
        if frame is None:
            frame = self._shot()
        for box in self.task.ocr(*region, frame=frame, threshold=.52):
            label = ''.join(box.name.split())
            if label == text or (not exact and text in label):
                return box
        return None

    def _wait(self, region, text, *, exact=False):
        # 新版 ok-script 的 wait_until 不再接受 refresh_frame（它每轮自己 next_frame），
        # 条件里的 _find -> _shot 仍会校验画面并取最新帧。
        box = self.task.wait_until(lambda: self._find(region, text, exact=exact), time_out=5)
        if not box:
            raise SetupError(f'未找到「{text}」，配装已停止')
        return box

    def _click(self, x, y, after_sleep=.55):
        self._check_profile()
        self.task.executor.check_enabled()
        if self.task.click(x, y, down_time=.08, after_sleep=after_sleep) is False:
            raise SetupError('配装点击未送达')

    def _close_list(self):
        # Only discard an unsaved attempt opened and verified by this Gear.
        for _ in range(5):
            if self._draft and (getattr(self,'blank',None) or self.revising) and not self.pending:
                self._check_profile()
                f=self.task.next_frame()
                if f is not None and self._find((.2,.24,.67,.36),'方案未保存',f):
                    from .. import sense
                    def unsaved(frame):
                        text=sense.text(self.task,frame,(.19,.252,.81,.681))
                        return ('方案未保存' in text and '退出将放弃编辑是否保存' in text
                                and '确定' in text and not RISK.search(text))
                    if not unsaved(f):
                        raise SetupError('未确认空白方案提示')
                    sense.once(self.task,f)
                    f=self.task.next_frame()
                    cancel=self._find((.24,.58,.45,.69),'取消',f,exact=True)
                    if not cancel or not unsaved(f):
                        raise SetupError('未确认取消按钮')
                    self._click(*cancel.center(),after_sleep=1.15)
                    self._draft=False
                    continue
            frame = self._shot()
            if self._find(DETAILS, '挑战详情', frame):
                return
            if not (self._find(DETAILS, '装备调整', frame) or
                    (self._draft and (self._find(PICKING, '选择残象徽记', frame) or
                                      self._find(MAIN, '完成调整', frame, exact=True)))):
                raise SetupError('无法确认装备界面，未继续操作')
            from .. import sense
            if not self._draft and sense.close_icon(frame):
                self._click(.942,.06,after_sleep=1.15)
            else:
                self.task.send_key('esc', down_time=.1, after_sleep=1.15)
        self._wait(DETAILS, '挑战详情')

    def _list_frame(self):
        frame = self._shot()
        if not self._find(DETAILS, '装备调整', frame) or not self._find(MAIN, '编辑', frame, exact=True):
            raise SetupError('未确认装备方案列表')
        if getattr(self.task,'duel_trace',None):
            from ..records import trace
            trace(self.task,'frame',scene='gear',image=frame)
        return frame

    def _blank(self, frame, rows):
        """Require a numbered predecessor just above the blank's label."""
        blank = self._find(NEW, '空白方案', frame, exact=True)
        if not blank or not rows:
            return None
        last = max(rows)
        y = rows[last]
        if not (.16 < blank.center()[1] / frame.shape[0] - y < .24) or int(last) >= PRESET_LIMIT:
            return None
        icons = card_features(frame, y)
        if not same_icons(frame, y, icons):
            return None
        return blank, {'last': last, 'anchor': icons, 'slot': f'{int(last)+1:02d}'}

    def _new_slot(self):
        frame = self._list_frame()
        rows = slot_rows(self.task, frame)
        blank = self._blank(frame, rows)
        if (not blank or blank[1]['slot'] != self.blank['slot'] or
                not same_icons(frame, rows[self.blank['last']], self.blank['anchor'])):
            raise _KeepCurrent('空白方案位置未能复核')
        self._click(*blank[0].center(), after_sleep=.8)
        frame = self._shot()
        create = self._find(MAIN, '新建方案', frame, exact=True)
        if not create or not self._find(DETAILS, '装备调整', frame) or self._find(MAIN, '编辑', frame, exact=True):
            raise _KeepCurrent('未确认新建方案按钮')
        self._click(*create.center(), after_sleep=1)
        self._wait(PICKING, '选择残象徽记')
        self._draft = True

    def _pick_emblem(self, plan):
        # Bedrock is the first unlock. Fate is always available during onboarding.
        for key in 'd' * 8 + 'a' * 8:
            frame = self._shot()
            text = ''.join(b.name for b in self.task.ocr(.68, .09, .90, .19, frame=frame))
            text = ''.join(text.split())
            level = re.search(r'等级\D?([123])', text)
            if not self._find(PICKING, '选择残象徽记', frame):
                raise SetupError('已离开徽记选择页')
            names = [s for s in EMBLEMS if s in text]
            name = names[0] if len(names) == 1 else ''
            wanted = plan.core if plan else '深岩徽记'
            if name == wanted or (not plan and name == '命运徽记' and key == 'a'):
                button = self._find((.80, .84, .985, .93), '下一步', frame, exact=True)
                if button and not self._find((.65, .73, .98, .95), '未解锁', frame):
                    # Fate remains level 1 even when additional slots unlock.
                    slots = self.unlocked or (int(level[1]) if level else 1)
                    if plan and len(plan.items) > slots:
                        raise _KeepCurrent('未确认足够的收藏品槽位')
                    self._click(*button.center(), after_sleep=1)
                    self._wait(MAIN, '完成调整')
                    return name, slots
            self.task.send_key(key, down_time=.10, after_sleep=.7)
        raise _KeepCurrent(f'未确认可用的{wanted}')

    def _cells(self):
        """Items on the left of the edit page: [(name, x, y, equipped)], from left to right and top to bottom."""
        frame = self._shot()
        if not self._draft or not self._find(MAIN, '完成调整', frame, exact=True):
            raise SetupError('未确认脚本正在调整的方案')
        h, w = frame.shape[:2]
        cells = []
        for box in self.task.ocr(.03, .28, .34, .86, frame=frame, threshold=.50):
            cx, name_y = box.center()[0] / w, box.center()[1] / h
            column = min(COLUMNS, key=lambda c: abs(c - cx))
            row = name_y - .066             # Rows may not line up after scrolling, so derive the position from the text
            # Pips may be read as "000" and new items have a "New" tag; real names have Chinese characters or a longer word
            if (len(box.name) < 3 or not re.search('[一-龥]{2}|[A-Za-z]{4}', box.name)
                    or abs(column - cx) > .03 or not .24 < row < .785):
                continue
            # The cloud encoder can turn a gold border almost white. A hovered
            # but unselected cell has a white outline and no horizontal minus.
            edge = frame[round((row - .02) * h):round((row + .02) * h),
                         round((column - .035) * w):round((column - .027) * w), :3]
            b, g, r = edge.astype(int).transpose(2, 0, 1)
            gold = ((r > 155) & (g > 155) & (r - b > 12) & (g - b > 8)).mean(axis=0).max()
            sign = frame[round((row - .053) * h):round((row - .038) * h),
                         round((column + .021) * w):round((column + .030) * w), :3]
            minus = (sign.min(axis=2) > 168).mean(axis=1).max()
            name = full_name(box.name, self._is_special(frame, column, name_y))
            if not name or any(x == column and abs(y - row) < .045 for _, x, y, _ in cells):
                continue
            cells.append((name, column, row, bool(gold > .55 and minus > .48)))
        cells.sort(key=lambda c: (round(c[2] / .15), c[1]))
        if getattr(self.task,'duel_trace',None):
            from ..records import trace
            trace(self.task,'grid',visible=[c[0] for c in cells],active=[c[0] for c in cells if c[3]])
        return cells

    @staticmethod
    def _is_special(frame, column, name_y):
        """Whether the strip below an item is purple; name_y is the height of its name, just below the strip."""
        h, w = frame.shape[:2]
        strip = frame[round((name_y - .022) * h):round((name_y - .008) * h),
                      round((column - .02) * w):round((column + .02) * w), :3]
        if not strip.size:
            return False
        rows = strip.reshape(strip.shape[0], -1, 3).mean(axis=1)
        b, g, r = rows[rows.sum(axis=1).argmax()]
        return bool(b > r > g + 40)

    def _scroll_grid(self, direction, amount=4):
        interaction=self.task.executor.interaction
        if getattr(self.task.executor,'renderer',None)=='canvas':
            # Glide along the gutter between the columns, clear of the dice.
            x=round(.1135*self.task.width)
            span=.28 if amount==4 else .40
            start=.54-direction*span/2
            interaction.drag(x,round(start*self.task.height),x,round((start+direction*span)*self.task.height))
            self.task.sleep(.52)
            return
        if hasattr(interaction,'restore_game_input'):
            # In the OK-WW cloud stream one event moves ~0.024 of a screen.
            # Do not hold the button: release over a die can toggle it.
            for _ in range(12 if amount==4 else 18):
                self.task.executor.check_enabled()
                interaction.scroll(round(.173*self.task.width),round(.511*self.task.height),3*direction)
                self.task.sleep(.065)
            self.task.sleep(.52)
            return
        # Background scrolling goes to the real cursor unless the list is held down first. Press between two columns, not on
        # an item
        x, y, interaction = round(.1135 * self.task.width), round(.5 * self.task.height), self.task.executor.interaction
        if not hasattr(interaction, 'mouse_down') or not hasattr(interaction, 'mouse_up'):
            self.task.executor.check_enabled()
            self.task.scroll(x, y, direction * amount)
            self.task.sleep(.6)
            return
        # Read the new viewport after one wheel event. Two back-to-back
        # events can skip a row when both arrive together on a cloud client.
        self.task.executor.check_enabled()
        interaction.move(x, y)
        self.task.sleep(.16)
        try:
            interaction.mouse_down(x, y)
            self.task.sleep(.12)
            self.task.scroll(x, y, direction * amount)
            self.task.sleep(.18)
        finally:
            interaction.mouse_up()
        self.task.sleep(.35)

    def _grid_view(self):
        frame = self._shot()
        h, w = frame.shape[:2]
        crop = frame[round(.24 * h):round(.86 * h), round(.04 * w):round(.32 * w), :3]
        return cv2.resize(crop, (140, 176), interpolation=cv2.INTER_AREA).astype(int)

    def _scroll_moved(self, direction, amount=4):
        """Scroll once and return whether the list moved. Compares the picture, as half a row brings up no new names."""
        before = self._grid_view()
        self._scroll_grid(direction, amount)
        return bool((abs(self._grid_view() - before).max(axis=2) > 30).mean() > .03)

    def _scroll_to_top(self):
        still = 0
        for _ in range(12):
            still = 0 if self._scroll_moved(1, 20) else still + 1
            if still == 2:                  # Scrolls are sometimes lost, so the top is only reached after two without movement
                return

    def _unequip(self, cells=None):
        """Unequip everything on this page and return its cells. Clicks are sometimes lost, so check afterwards."""
        if cells is None:
            cells = self._cells()
        for _ in range(3):
            worn = [cell for cell in cells if cell[3]]
            for _, x, y, _ in worn:
                self._click(x + .0255, y - .046, after_sleep=.4)     # The minus sign in the top right corner
            if not worn:
                break
            self.task.sleep(.2)
            cells = self._cells()
        return cells

    def _fill_blank(self, target, retained=()):
        """Equip a fixed, capacity-filling target during one forward pass."""
        wanted, seen, worn = Counter(target), Counter(), Counter(retained)
        still = 0
        for _ in range(24):
            cells = self._cells()
            present = Counter(name for name, _, _, active in cells if active)
            if present - worn:
                # Remove only unexpected choices in this verified blank draft.
                # A selection from another row can surface after scrolling.
                excess=present-worn
                for name,x,y,active in cells:
                    if active and excess[name]>0:
                        self._click(x+.0255,y-.046,after_sleep=.42)
                        excess[name]-=1
                self.task.sleep(.23)
                cells=self._cells()
                if Counter(c[0] for c in cells if c[3])-worn:
                    return None
            seen |= Counter(c[0] for c in cells)
            # Count only newly confirmed selections, never an equipped icon
            # already seen on the preceding, overlapping page.
            visible = Counter(name for name, _, _, active in cells if not active)
            expected = (wanted - worn) & visible
            if expected and Counter(self._wear(expected, cells)) != expected:
                return None
            worn.update(expected)
            if worn == wanted:
                return list((seen | worn).elements()), list(worn.elements())
            still = 0 if self._scroll_moved(-1) else still + 1
            if still == 2:
                return None
        return None

    def _replace(self, choose):
        """Unequip everything, then equip choose(all names). Returns (all names, names actually equipped)."""
        seen, pages, still, moved = Counter(), 0, 0, True
        for _ in range(24):                 # Unequip and collect names until the list stops moving; one scroll is about one row
            page = [c[0] for c in self._unequip()]
            # Items with the same name are next to each other, so take the most seen on one page; joining pages would count
            # some twice after a misread
            merged = seen | Counter(page)
            # The first page is not full (16 fit, with some room for misreads). Pages scrolled by half a row are not full
            # either, so later ones do not count
            if not pages and len(page) < 14:
                try:
                    choose(list(merged.elements()))
                except _KeepCurrent:
                    # OCR may have missed a few cells on a full grid. Scroll before
                    # concluding a requested item has not been obtained.
                    pass
                else:
                    seen = merged
                    break
            still = 0 if moved or merged != seen else still + 1
            if still == 2:                  # Scrolls are sometimes lost, so the bottom is only reached after two without movement
                break
            seen = merged
            moved = self._scroll_moved(-1)
            pages += 1
        names = list(seen.elements())
        if pages:
            self._scroll_to_top()
        wanted, worn = choose(names), []
        self.task.sleep(.4)
        for i in range(pages + 1):
            worn += self._wear(Counter(wanted) - Counter(worn))
            if len(worn) >= len(wanted) or i == pages:
                break
            self._scroll_grid(-1)
        return names, worn

    def _open_tab(self, tab):
        """Switch to the dice or curio tab, and return once it is really shown."""
        def selected():
            frame = self._shot()
            if not self._draft or not self._find(MAIN, '完成调整', frame, exact=True):
                raise SetupError('未确认正在调整的方案')
            h, w = frame.shape[:2]
            x, y = TAB_CORNER[tab], tab[1]
            return frame[round((y - .01) * h):round((y + .01) * h),
                              round((x - .004) * w):round((x + .004) * w), :3].mean() > 180
        for _ in range(4):
            if selected():
                self.task.sleep(.5)              # Wait for the list to refresh
                return
            self._click(*tab, after_sleep=.8)
        if not selected():
            raise SetupError('未能确认配装页签')

    def _adjust(self,tab,target):
        """Keep matching equipment. Revisit earlier rows only if items are missing."""
        self._open_tab(tab)
        wanted=Counter(target)
        retained=Counter()
        still=0
        for page in range(18):
            cells=self._cells()
            active=Counter(c[0] for c in cells if c[3])
            # The cloud client sorts equipped items first on opening a tab.
            # If all slots are visible we already know the entire old set.
            # Keep that position to pick replacements in a single pass.
            entire=page==0 and active.total()==len(target)
            if not page and not entire:
                self._scroll_to_top()
                cells=self._cells()
                active=Counter(c[0] for c in cells if c[3])
                entire=active.total()==len(target)
            expected=active & wanted
            unwanted=active-wanted
            for retry in range(3):
                if not unwanted:
                    break
                for name,x,y,wearing in cells:
                    if wearing and unwanted[name]:
                        self._click(x+.0255,y-.046,after_sleep=.46+.14*retry)
                        unwanted[name]-=1
                self.task.sleep(.25)
                cells=self._cells()
                active=Counter(c[0] for c in cells if c[3])
                unwanted=active-wanted
            if unwanted or (entire and active!=expected):
                raise _KeepCurrent('无法确认已卸下多余装备')
            retained |= active
            if retained==wanted:
                return list(target),list(target)
            if entire:
                break
            still=0 if self._scroll_moved(-1) else still+1
            if still>=2:
                break
        if not entire:
            self._scroll_to_top()
        result=self._fill_blank(target,retained)
        if not result:
            raise _KeepCurrent('调整后的装备未逐项核实')
        return result

    def _fill(self, tab, choose):
        """Change the equipment, and try once more if something is missing. Returns (all names, names actually equipped)."""
        target = None
        if self._draft and (getattr(self, 'blank', None) or self.revising) and getattr(self.task, 'duel_build', None):
            plan = Plan.read(self.task.duel_build)
            desired = plan.dice if tab == DICE_TAB else plan.items
            capacity = 6 if tab == DICE_TAB else self.unlocked
            if len(desired) == capacity and Counter(choose(desired)) == Counter(desired):
                target = desired
        if self.revising:
            if not target:
                raise _KeepCurrent('缺少完整配装目标')
            return self._adjust(tab,target)
        for attempt in range(2):
            self._open_tab(tab)
            if attempt:                     # The last try may have ended at the bottom of the list
                self._scroll_to_top()
            elif target:
                result = self._fill_blank(target)
                if result is not None:
                    return result
                # A partial pass is no longer a blank slot. Reset the whole
                # grid before retrying, including items on earlier pages.
                continue
            names, worn = self._replace(choose)
            if sorted(worn) == sorted(choose(names)):
                break
        return names, worn

    def _wear(self, wanted, cells=None):
        """Equip what is wanted on the current page. Returns what was actually equipped."""
        if cells is None:
            cells = self._cells()
        start = Counter(c[0] for c in cells if c[3])
        worn, stuck = start, 0
        # Clicks are sometimes lost, so go by what is equipped; a locked slot can never be filled
        for _ in range(10):
            missing = wanted - (worn - start)
            if not missing or stuck >= 3:
                break
            clicked = False
            for name, x, y, equipped in cells:
                if not equipped and missing[name] > 0:
                    missing[name] -= 1
                    self._click(x, y, after_sleep=.45)
                    clicked = True
            if not clicked:
                break
            self.task.sleep(.3)
            cells = self._cells()
            now = Counter(c[0] for c in cells if c[3])
            stuck = 0 if now.total() > worn.total() else stuck + 1
            worn = now
        return list((worn - start).elements())

    def _current_slot(self):
        """Number of the preset marked as active, or an empty string if unreadable."""
        for _ in range(4):
            frame = self._shot()
            if tag := self._find((.37, .08, .49, .95), '当前使用', frame):
                h, w = frame.shape[:2]
                top = tag.y / h
                if top<.80:
                    for box in self.task.ocr(.428,top+.081,.486,min(.995,top+.205),frame=frame,threshold=.55):
                        if re.fullmatch(r'0[1-9]|1[0-9]',box.name):
                            return box.name
                crop = frame[round((top + .09) * h):round((top + .19) * h), round(.42 * w):round(.48 * w)]
                if crop.size:
                    crop = cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
                    crop = cv2.copyMakeBorder(crop, 40, 40, 40, 40, cv2.BORDER_REPLICATE)
                    for box in self.task.ocr(frame=crop):
                        if number := re.fullmatch(r'0[1-9]|1[0-9]', ''.join(box.name.split())):
                            return number.group()
            self.task.sleep(.4)
        return ''

    def _records(self):
        """Unscoped legacy records have no owner. Never import them into a role."""
        if not isinstance(self.profile, str) or not self.profile.strip():
            raise _KeepCurrent('角色未核实')
        profiles = self.task.config.get('_duel_profiles', {})
        state = profiles.get(self.profile, {}) if isinstance(profiles, dict) else None
        if not isinstance(state, dict) or not isinstance(state.get('presets', []), list):
            raise _KeepCurrent('角色方案记录异常')
        records = {}
        for row in state.get('presets', []):
            if (not isinstance(row, dict) or not isinstance(row.get('slot'), str)
                    or not re.fullmatch(r'0[1-9]|1[0-9]', row['slot'])
                    or not Plan.restore(row.get('build')) or row['slot'] in records):
                raise _KeepCurrent('角色方案记录异常')
            records[row['slot']] = row
        self.pending = state.get('pending')
        if self.pending is not None:
            p = self.pending
            if (not isinstance(p, dict) or not Plan.restore(p.get('build'))
                    or not isinstance(p.get('last'), str) or not re.fullmatch(r'0[1-9]|1[0-8]', p['last'])
                    or p.get('slot') != f"{int(p['last'])+1:02d}" or p['slot'] in records):
                raise _KeepCurrent('角色待核实记录异常')
        return records

    def _store(self, records, pending=None):
        """Commit a single write-ahead record through OK-WW or LaunchSettings."""
        self._check_profile()
        state = {'presets': list(records.values()), 'pending': pending}
        profiles = dict(self.task.config.get('_duel_profiles', {}))
        profiles[self.profile] = state
        self.task.config['_duel_profiles'] = profiles
        if self.task.config.get('_duel_profiles', {}).get(self.profile) != state:
            raise SetupError('无法保存角色配装记录')
        self.pending = pending

    def _recover(self, records, frame, rows, blank):
        """A failed save may be retried only if the very same blank is still empty."""
        p = self.pending
        if not p or p['last'] not in rows:
            return
        if not any(same_icons(frame, rows[p['last']], p.get('anchor'), legacy=old)
                   for old in (False, True)):
            return
        slot = p['slot']
        if slot in rows and read_emblem(frame, rows[slot]) == p['build'][0]:
            # Power could have failed before capturing the new icons. Charge
            # this slot to the cap, but never infer its dice or curios.
            records[slot] = {'slot': slot, 'build': p['build'], 'icons': ''}
        elif not blank or blank[1]['slot'] != slot:
            return
        self._store(records)

    def _scroll_list(self, amount):
        self._check_profile()
        if getattr(self.task.executor,'renderer',None)=='canvas':
            x=round(.25*self.task.width)
            delta=.09 if amount>0 else -.09
            self.task.executor.interaction.drag(x,round((.54-delta)*self.task.height),
                                                x,round((.54+delta)*self.task.height))
            self.task.sleep(.50)
            return
        # One wheel event moves the cloud list by 0.024 of the screen,
        # irrespective of delta. Seven events keep two card rows in common.
        for _ in range(7):
            self.task.executor.check_enabled()
            self.task.scroll(.25, .6, 3 if amount>0 else -3)
            self.task.sleep(.075)
        self.task.sleep(.50)

    def _locate(self, slot, current):
        for attempt in range(PRESET_LIMIT+1):
            frame = self._list_frame()
            rows = slot_rows(self.task, frame)
            if slot in rows and ROW_TOP < rows[slot] < ROW_BOTTOM and read_emblem(frame, rows[slot]):
                return frame, rows[slot]
            if attempt < PRESET_LIMIT:
                down=rows[slot]>=ROW_BOTTOM if slot in rows else slot>max(rows,default=current)
                self._scroll_list(-22 if down else 22)
        raise _KeepCurrent(f'无法定位方案 {slot}')

    def _saved_row(self, slot, previous, core):
        # Saving briefly darkens the bottom cards. Never store a fingerprint
        # from that animation or click again while the list is settling.
        icons=None
        for _ in range(5):
            frame=self._list_frame()
            y=slot_rows(self.task,frame).get(slot)
            if (y and ROW_TOP<y<ROW_BOTTOM and read_emblem(frame,y)==core
                    and (not self.required or has_curios(frame,self.required,self.unlocked,y))):
                if icons and same_icons(frame,y,icons):
                    return frame,y
                icons=card_features(frame,y)
            else:
                icons=None
            self.task.sleep(.32)
        if y is None or not ROW_TOP<y<ROW_BOTTOM:
            frame,y=self._locate(slot,previous)
            icons=card_features(frame,y)
            self.task.sleep(.24)
            frame=self._list_frame()
            y=slot_rows(self.task,frame).get(slot)
            if y and same_icons(frame,y,icons) and read_emblem(frame,y)==core:
                return frame,y
        raise _KeepCurrent('保存后未能连续核对方案图标')

    def _reuse(self, current, slot, icons, core):
        """Only activate a verified card. No button for editing or deleting is used."""
        frame, y = self._locate(slot, current)
        if (not same_icons(frame, y, icons) or read_emblem(frame, y) != core
                or (self.required and not has_curios(frame, self.required, self.unlocked, y))):
            raise _KeepCurrent(f'方案 {slot} 的装备无法复核')
        if current != slot:
            self._click(.26, y - .072, after_sleep=.8)
            frame = self._list_frame()
            y = slot_rows(self.task, frame).get(slot)
            use = self._find(MAIN, '使用方案', frame, exact=True)
            if not (use and y and selected(frame, y) and same_icons(frame, y, icons)
                    and read_emblem(frame, y) == core
                    and (not self.required or has_curios(frame, self.required, self.unlocked, y))):
                raise _KeepCurrent(f'未确认选中方案 {slot}')
            self._click(*use.center(), after_sleep=1.15)
        if self._current_slot() != slot:
            raise SetupError(f'无法确认当前使用方案 {slot}')
        self.task.info_set('配装', f'已核对方案 {slot} · {core}')

    def _original(self,frame,slot,row):
        """Only an unchanged, automatically created card can be edited."""
        if row.get('slot')!=slot or not row.get('icons'):
            return False
        y=slot_rows(self.task,frame).get(slot)
        if not y or not ROW_TOP<y<ROW_BOTTOM or not same_icons(frame,y,row['icons']):
            return False
        from .. import sense
        return (read_emblem(frame,y)==row['build'][0] and
                sense.text(self.task,frame,(.285,y-.025,.438,y+.031)).startswith('默认方案名称'))

    def _recycle(self,current,records,plan):
        reserve=getattr(self.task,'duel_reserved',None)
        if self.pending or not isinstance(reserve,frozenset) or len(plan.items)!=self.unlocked:
            raise _KeepCurrent('未确认可调整的旧方案')
        def changes(slot):
            old=Plan.restore(records[slot]['build'])
            count=(old.core!=plan.core)+(Counter(plan.dice)-Counter(old.dice)).total()
            count+=(Counter(plan.items)-Counter(old.items)).total()
            # Retain the general-purpose route card when a retired specialist
            # can cover the job. It also handles the extra collection fights.
            from .. import routes
            return old==routes.library().fills['full'].build,count,slot!=current,slot
        candidates=[k for k,v in records.items() if v.get('icons')
                    and (old:=Plan.restore(v['build'])) and old!=plan and old not in reserve]
        for slot in sorted(candidates,key=changes):
            row=records[slot]
            try:
                frame,y=self._locate(slot,current)
            except _KeepCurrent:
                continue
            if not self._original(frame,slot,row):
                continue
            # Select a card, never enter a player's editor to inspect it.
            if not selected(frame,y):
                self._click(.26,y-.072,after_sleep=.91)
            for _ in range(2):
                frame=self._list_frame()
                y=slot_rows(self.task,frame).get(slot)
                edit=self._find(MAIN,'编辑',frame,exact=True)
                if (not edit or not y or not selected(frame,y)
                        or not self._original(frame,slot,row)):
                    break
                self.task.sleep(.15)
            else:
                if self._records().get(slot)!=row or self.pending:
                    raise _KeepCurrent('旧方案记录已改变')
                self.task.info_set('配装',f'列表已满 · 调整脚本方案 {slot} · {row["build"][0]} → {plan.core}')
                self._click(*edit.center(),after_sleep=1.04)
                self._wait(MAIN,'完成调整',exact=True)
                self.revising=slot
                self._draft=True
                self._click(.93,.42,after_sleep=.96)
                self._wait(PICKING,'选择残象徽记')
                actual=self._new_build(plan)
                if not self._draft or self._records().get(slot)!=row or self.pending:
                    raise _KeepCurrent('原方案变化，未保存')
                save=self._wait(MAIN,'完成调整',exact=True)
                self._click(*save.center(),after_sleep=1.14)
                self._draft=False
                self._wait(MAIN,'编辑',exact=True)
                frame,y=self._saved_row(slot,current,actual.core)
                icons=card_features(frame,y)
                updated=dict(slot=slot,build=actual.saved(),icons=icons)
                if (not selected(frame,y) or not self._original(frame,slot,updated)
                        or not has_curios(frame,self.required,self.unlocked,y)):
                    raise _KeepCurrent('保存后未核实调整结果')
                # Keep the previous signature until the new card is read back.
                # A power cut leaves a mismatch, never an editable unknown card.
                records[slot]=updated
                self._store(records)
                self._reuse(current,slot,icons,actual.core)
                return actual
        raise _KeepCurrent('没有可安全调整的脚本方案，保留已有方案')

    def _select(self, current, records, plan):
        """Prefer exact builds. A fallback must also fit the current rank."""
        exact = next((r for r in records.values() if Plan.restore(r['build']) == plan), None)
        if exact and exact.get('icons'):
            try:
                self._reuse(current, exact['slot'], exact['icons'], plan.core)
                return plan
            except _KeepCurrent:
                # A deleted or edited slot is not proof of ownership. Scan for
                # a usable badge and do not duplicate the disputed plan.
                pass
        if current != '01' or exact:
            # The list opens around the active card, often near the very end.
            # Search the earlier presets too before deciding a new one is needed.
            for _ in range(PRESET_LIMIT):
                if '01' in slot_rows(self.task,self._list_frame()):
                    break
                self._scroll_list(30)
        fallback = None
        strict = getattr(self.task, 'require_emblem', False)
        last_view = None
        still = 0
        for attempt in range(PRESET_LIMIT+1):
            frame = self._list_frame()
            rows = slot_rows(self.task, frame)
            blank = self._blank(frame, rows)
            self._recover(records, frame, rows, blank)
            recorded = any(Plan.restore(r['build']) == plan for r in records.values())
            can_create = (not recorded and not self.pending and len(records) < PRESET_LIMIT
                          and (self.required > 0 or plan.core != '命运徽记'))
            for slot, y in rows.items():
                if not ROW_TOP < y < ROW_BOTTOM:
                    continue
                core = read_emblem(frame, y)
                if not core or (core != plan.core and (strict or not self.required)):
                    continue
                if self.required and not has_curios(frame, self.required, self.unlocked, y):
                    continue
                icons = card_features(frame, y)
                priority = (core == plan.core, slot == current)
                if same_icons(frame, y, icons) and (not fallback or priority > fallback[0]):
                    fallback = (priority, slot, icons, core)
            if (fallback and fallback[3] == plan.core and not self.pending
                    and (not can_create or (strict and not self.required)
                         or plan.core == '命运徽记')):
                break
            if blank:
                if (can_create and not (fallback and plan.core == '命运徽记')
                        and blank[1]['slot'] not in records and blank[1]['slot'] != current):
                    self.blank = blank[1]
                    actual = self._new_build(plan)
                    self._save(current, actual, records)
                    return actual
                break
            view=max(rows.items()) if rows else None
            still=(still+1 if view and last_view and view[0]==last_view[0]
                   and abs(view[1]-last_view[1])<.009 else 0)
            if still >= 2:
                break
            last_view = view
            if attempt < PRESET_LIMIT:
                self._scroll_list(-22)
        if fallback:
            _, slot, icons, core = fallback
            # This is an observed card, not evidence of the planned dice tier.
            self._reuse(current, slot, icons, core)
            return None
        if self.pending:
            raise _KeepCurrent('上次保存尚未核实')
        if (not blank and not recorded and still>=2 and rows and int(max(rows))==PRESET_LIMIT
                and self.required and plan.core!='命运徽记'):
            return self._recycle(current,records,plan)
        raise _KeepCurrent('未找到可复用的同徽记方案或可用空位')

    def _new_build(self, plan):
        if not self.revising:
            self._new_slot()
        emblem, slots = self._pick_emblem(plan)
        self.task.info_set('配装', f'{emblem} · 选择方块')

        def require(wanted, owned):
            if Counter(wanted) - Counter(owned):
                raise _KeepCurrent('未识别到全部推荐装备')
            return list(wanted)

        pick_dice = (lambda owned: require(plan.dice, owned)) if plan else choose_dice
        pick_items = (lambda owned: require(plan.items, owned)) if plan else (lambda owned: choose_curios(owned, slots))
        dice, equipped = self._fill(DICE_TAB, pick_dice)
        if len(equipped) != 6 or Counter(equipped) != Counter(pick_dice(dice)):
            raise _KeepCurrent('未能复核六颗方块')
        self.task.info_set('配装', '选择收藏品')
        items, chosen = self._fill(CURIO_TAB, pick_items)
        if Counter(chosen) != Counter(pick_items(items)):
            raise _KeepCurrent('未能复核收藏品')
        actual = Plan.read(dict(core=emblem, dice=equipped, items=chosen, level=slots))
        if plan and actual != plan:
            raise _KeepCurrent('实际装备与目标不一致')
        return actual

    def _save(self, previous, actual, records):
        slot = self.blank['slot']
        if (not self._draft or self.pending or len(records) >= PRESET_LIMIT or int(slot)>PRESET_LIMIT
                or slot == previous or slot in records):
            raise SetupError('未确认可保存的新方案')
        # Journal before the only persistent action. After saving, bind the new
        # card to this role before attempting a separate activation click.
        self._store(records, {**self.blank, 'build': actual.saved()})
        save = self._wait(MAIN, '完成调整', exact=True)
        self._click(*save.center(), after_sleep=1)
        self._draft = False
        self._wait(MAIN, '编辑', exact=True)
        frame, y = self._saved_row(slot,previous,actual.core)
        # Saving does not activate the new card. Scrolling a clipped new row
        # into view can return selection to the old, still-active preset.
        if (not y or read_emblem(frame, y) != actual.core
                or (self.required and not has_curios(frame, self.required, self.unlocked, y))):
            raise _KeepCurrent('新方案保存状态待核实')
        if not selected(frame, y):
            anchor = slot_rows(self.task, frame).get(self.blank['last'])
            if not anchor or not same_icons(frame, anchor, self.blank['anchor']):
                raise _KeepCurrent('新方案与原空白位置不符')
        icons = card_features(frame, y)
        if not same_icons(frame, y, icons):
            raise _KeepCurrent('新方案图标不清楚')
        current = previous if self._find(MAIN, '使用方案', frame, exact=True) else self._current_slot()
        if current not in (previous, slot):
            raise _KeepCurrent('当前使用的方案不明确')
        records[slot] = {'slot': slot, 'build': actual.saved(), 'icons': icons}
        self._store(records)
        self._reuse(current, slot, icons, actual.core)

    def _check_starter(self, plan):
        """A player's Fate card can have a different set of starting dice."""
        if self.unlocked != 1 or plan.core != '命运徽记' or plan.items != ('机兵模型',):
            return
        from ..cube.vision.regions import BattleRegions
        matcher = self.task._recognizer._icon_matcher
        frame = self._shot()
        if read_emblem(frame) != plan.core or not model_in_single_slot(frame, matcher):
            return
        dice = matcher.scan_challenge_detail_dice(
            frame, BattleRegions.CHALLENGE_PLAYER_DICE_XS, BattleRegions.CHALLENGE_PLAYER_DICE_Y)
        if (len(dice) == 6 and all(d in self.task._rules.dice for d in dice)
                and tuple(sorted(self.task._rules.dice[d].name for d in dice)) == plan.dice):
            self.task._verified_build = plan

    def prepare(self, page):
        """Return True when the caller must verify challenge details again."""
        task = self.task
        task._verified_build = None
        opened = False
        confirmed = None
        try:
            plan = Plan.read(getattr(task, 'duel_build', None))
            if self.required and len(plan.items) != self.required:
                raise SetupError('路线配装与应携带的收藏品数量不符')
            records = self._records()
            active = getattr(task, '_duel_active', None)
            if active and len(active) == 3 and active[:2] == (self.profile, plan):
                frame = self._shot()
                if (same_challenge(frame, active[2], self.unlocked or 3)
                        and read_emblem(frame) == plan.core and page.slots_ok):
                    task._verified_build = plan
                    task.info_set('配装', f'沿用已核对的{plan.core}方案')
                    return False
            task._duel_active = None
            if (page.emblem == plan.core and page.slots_ok and
                    ((not self.required and getattr(task, 'require_emblem', False))
                     or plan.core == '命运徽记') and not self.pending
                    and not any(Plan.restore(r['build']) == plan and r.get('icons') for r in records.values())):
                self._check_starter(plan)
                task.info_set('配装', f'沿用当前{plan.core}方案')
                return False
            task.info_set('配装', '检查装备方案')
            frame = self._shot()
            button = self._find((.015, .60, .18, .68), '装备调整', frame, exact=True)
            if not button or not self._find(DETAILS, '挑战详情', frame):
                raise SetupError('挑战详情发生变化，未打开配装')
            self._click(*button.center(), after_sleep=1.1)
            self._wait(MAIN, '编辑', exact=True)
            opened = True
            current = self._current_slot()
            if not current:
                raise _KeepCurrent('无法核对当前方案编号')
            confirmed = self._select(current, records, plan)
        except (_KeepCurrent, InvalidPlan) as exc:
            if self.revising and self._draft:
                task.duel_retry_gear=True
            task.info_set('配装', f'{exc}，回到详情复核装备' if self.required else f'{exc}，沿用当前方案')
        if opened:
            self._close_list()
            if confirmed:
                frame = self._shot()
                for _ in range(3):
                    if read_emblem(frame) or not self._find(DETAILS,'挑战详情',frame):
                        break
                    task.sleep(.21)
                    frame=self._shot()
                if (read_emblem(frame) == confirmed.core and
                        (not self.required or has_curios(frame, self.required, self.unlocked))):
                    task._duel_active = (self.profile, confirmed, challenge_features(frame, self.unlocked or 3))
                    task._verified_build = confirmed
        return opened
