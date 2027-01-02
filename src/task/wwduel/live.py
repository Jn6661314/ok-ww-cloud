"""Link the pure planner to positively identified Chinese game screens."""
import threading
from . import menu, sense, stash, records, prep, routes
from .battle import BattleTimeout
from .journey import MissedTarget, QuestOccupied, Unfinished
from .records import trace
from .routes import Map, MAP_KEYS, maxed
from .travel import Paused, NavigationMiss, GuideRequested, approach, converse, shot, speaker_name


class ScreenPort:
    def __init__(self, task):
        self.t = task
        self.unconfirmed_wins = 0
        self.repeat_wins = None
        self._checked = None
        self._entry_stash = None
        self._initial_read = False
        self.nearby = None
        self.last_table = None

    def check(self):
        self.t.executor.check_enabled()

    def restore(self, goal):
        return records.restore(self.t,goal)

    def save(self, run, view, phase, step=None):
        if hasattr(self.t.executor,'budget_used'):
            self.t.executor.budget_used=run.played+int(phase=='待核对结果')
        records.checkpoint(self.t,run,view,phase,step)
        trace(self.t,'checkpoint',phase=phase,attempts=run.played,six=run.six,
              key=step.key if step else '',done=len(view.done))
        if phase=='已核实领取':
            self.t.info_set('阶段',f'{run.goal} · 已核实完成和领取')

    def progress(self, run, view, step):
        self._offer_help=run.missed[step.key]>=2
        self.t.duel_follow=run.following
        self.t.duel_reserved=run.reserved
        self.t.info_set('首胜进度',f'命运等级 {view.level} · {len(routes.FIRSTS & view.done)}/{len(routes.FIRSTS)} 人 · {len(view.done)}/{len(MAP_KEYS)} 档')
        self.t.info_set('进度',f'{run.goal} · 已覆盖 {len(view.done)}/{len(MAP_KEYS)} 档 · '
                        f'本次第 {run.played+1} 局 · 此目标第 {run.losses[step.key]+1} 次')
        trace(self.t,'target',key=step.key,losses=run.losses[step.key],rank=view.level)

    def _return(self, name):
        t=self.t
        f=shot(t)
        if sense.read_map(t,f) or stash.current_page(t,f):
            return
        if not name:
            for _ in range(30):
                if sense.hud(f) or sense.read_map(t,f):
                    return
                if sense.dialogue_icons(f):
                    name=speaker_name(t,f)
                    if name:break
                if t.challenge_name():
                    return
                t.sleep(.4)
                f=shot(t)
            if not name:
                raise Paused('接管对局结束，尚未确认游戏返回位置')
        converse(t,name,after=True)

    def record_result(self,result):
        # A resumed game and a newly started one have the same settlement.
        # Never count an attempt, a map rescan, or a battle with no verdict.
        t=self.t
        if result=='victory':
            t.wins+=1
            t.info_set('胜场',t.wins)
        elif result=='defeat':
            t.duel_defeats=getattr(t,'duel_defeats',0)+1
            t.info_set('负场',t.duel_defeats)

    def enter(self):
        t=self.t
        self._initial_read=True
        t.info_set('阶段','核对游戏画面及已有进度')
        t._guard_entry=True
        f=shot(t)
        if sense.confirm(t,f)=='travel':
            # The opening map scan cancels an old travel request and
            # verifies this account before selecting a fresh destination.
            return False
        if sense.hud(f):
            t.sleep(.18)
            shot(t)  # corroborate the profile on a second HUD frame
            return False
        if sense.read_map(t,f):
            return False
        if stash.current_page(t,f):
            self._entry_stash=self.inspect(claim=False)
            return False
        if prep.leave_list_if_confirmed(t) or t.challenge_name():
            menu.leave_detail(t)
            return False
        if sense.dialogue_icons(f):
            name=speaker_name(t,f)
            if name:
                converse(t,name,after=True)
                return False
        # Do not infer an opponent or medal from a previous invocation.
        result=t.resume_battle()
        if result=='playing':
            result=t.finish_battle()
        if result in ('victory','defeat'):
            self.record_result(result)
            self._return('')
            return True
        return False

    def _leave_if_needed(self):
        if self.t.challenge_name():
            menu.leave_detail(self.t)

    def scan(self):
        t=self.t
        self._leave_if_needed()
        self.nearby=None
        t._entry_table=None
        world=shot(t)
        if sense.hud(world):
            for _ in range(2):
                self.nearby=sense.table_name(t,world)
                if self.nearby:
                    break
                t.sleep(.21)
                world=shot(t)
        t.info_set('阶段','核对各页对手及难度')
        for turn in range(3):
            level,states=menu.snapshot(t,opening=self._initial_read)
            self.nearby=t._entry_table or self.nearby
            try:
                view=Map.read(level,states)
            except ValueError as problem:
                if turn==2:
                    raise Unfinished(str(problem)) from problem
                t.sleep(.45)
                continue
            # _stable has already retried uncertain slots locally. The planner
            # can use verified objectives and never credits an unknown stamp.
            t.info_set('地图识别',f'命运等级 {view.level} · 已首胜 {len(routes.FIRSTS & view.done)}/{len(routes.FIRSTS)} 人 · 已确认 {len(view.done)}/64 档')
            trace(t,'map',rank=view.level,
                  states={'/'.join(k):v for k,v in states.items()})
            return view
        raise Unfinished('无法核对活动地图')

    def inspect(self,*,claim,rematch=None):
        if not claim and self._entry_stash is not None:
            initial,self._entry_stash=self._entry_stash,None
            return initial
        # An uncertain repeat only needs a read. Never consume a claim for it.
        if not claim and self._checked is not None:
            saved,self._checked=self._checked,None
            return saved
        self._checked=None
        t=self.t
        self._leave_if_needed()
        t.info_set('阶段','领取并核对免费奖励' if claim else '复核秘藏和任务进度')
        initial,self._initial_read=self._initial_read,False
        state=stash.inspect(t,claim=claim,rematch=rematch,normalize_tasks=initial and not claim)
        trace(t,'stash',claim=claim,level=state.level,points=state.points,wins=state.wins,
              badges=sorted(state.badges) if state.badges is not None else None,
              paid=state.paid,all_tasks=state.all_tasks,dice=state.dice,curios=state.curios,
              wins_exact=state.wins_exact,confirmed_badges=sorted(state.confirmed_badges),
              claim_receipt=state.claim_receipt,last_page_clear=state.last_page_clear)
        t.info_set('秘藏',f"等级 {state.level if state.level is not None else '待核对'} · "
                   f"胜场 {state.wins if state.wins is not None else '待核对'}")
        return state

    def verify_repeat(self, step, previous):
        """Three-win quests can have a display granularity of three games."""
        def accepted(state):
            self._checked=state
            if step.emblem:
                self.last_table=step.name
            return True
        repeat=(step.emblem and previous and previous.badges and previous.dice is not None
                and previous.curios is not None and self.t.config.get('目标路线')==routes.FAST)
        for turn in range(2):
            self.t.sleep(.5)
            current=self.inspect(claim=False,rematch=previous if repeat and not turn else None)
            if step.emblem:
                if step.emblem in (current.badges or getattr(current,'confirmed_badges',())):
                    return accepted(current)
                if (current.paid is True and maxed(current)
                        and self.t.config.get('目标路线')!=routes.ALL):
                    return accepted(current)
            elif previous is not None:
                if ((current.wins is not None and previous.wins is not None
                     and current.wins>previous.wins) or
                    (current.points is not None and previous.points is not None
                     and current.points>previous.points) or
                    (current.all_tasks is True and previous.all_tasks is not True)):
                    self.unconfirmed_wins=0
                    return accepted(current)
                if (not previous.wins_exact and previous.wins is not None
                        and current.wins==previous.wins):
                    if self.repeat_wins!=previous.wins:
                        self.unconfirmed_wins=0
                        self.repeat_wins=previous.wins
                    self.unconfirmed_wins+=1
                    return self.unconfirmed_wins<3 and accepted(current)
        return False

    def select(self,step,repeated,retry):
        t=self.t
        stop=getattr(t.executor,'exit_event',None)
        if not hasattr(stop,'guide'):
            return self._select(step,repeated,retry)
        # A new event belongs exclusively to this attempt. No request for
        # one opponent may pause the next game or a different opponent.
        request=threading.Event()
        t._guide_request=stop.guide=request
        try:
            t.info_set('带路',('建议接管' if getattr(self,'_offer_help',False) else '可接管')+' · '+step.name)
            try:
                return self._select(step,repeated,retry)
            except GuideRequested:
                t._guide_request=None
                t.executor.interaction.release()
                try:
                    return self._guided(step.name,request)
                except NavigationMiss as error:
                    raise MissedTarget(str(error)) from error
        finally:
            t._guide_request=stop.guide=None
            t.info_set('带路','结束')

    def _guided(self,name,request):
        # Read-only until the requested table is confirmed twice. Do not
        # infer identity from proximity, a generic F prompt or a waypoint.
        t=self.t
        t.info_set('带路','手动 · '+name)
        last=''
        while True:
            f=shot(t)
            state=''
            if not sense.confirm(t,f):
                if sense.hud(f):
                    if sense.prompt(t,f):
                        if sense.table_name(t,f)==name:
                            state='near'
                        elif not request.is_set():
                            t.info_set('带路','等待离桌 · '+name)
                    elif not request.is_set():
                        state='auto'
                elif prep._rival(t,f)==name:
                    state='detail'
                elif sense.dialogue_icons(f) and speaker_name(t,f)==name:
                    state='dialogue'
            if state and state==last:
                break
            last=state
            t.sleep(.42)
        t.executor.exit_event.guide=None
        request.clear()
        t.info_set('带路','自动 · '+name)
        if state=='dialogue':
            converse(t,name)
        elif state!='detail':
            approach(t,name,timeout=25 if state=='near' else 165)
        if t.challenge_name()!=name:
            raise Paused('手动带路后对手未核实，未开局')
        return True

    def _select(self,step,repeated,retry):
        t=self.t
        self._repeated=repeated
        try:
            nearby,self.nearby=self.nearby,None
            previous,self.last_table=self.last_table,None
            same_table=step.name in (previous,nearby)
            if same_table and not t.challenge_name() and not sense.hud(shot(t)):
                here=menu._return_to_world(t)
                if sense.near_target(t,here,step.name,None):
                    t.info_set('阶段',f'原地续打 · {step.name}')
                    approach(t,step.name,timeout=12)
                    return True
            # For a difficulty change at the same table stay with the NPC.
            # A matching prompt, nameplate and fresh difficulty check still apply.
            if retry or same_table:
                name=t.challenge_name()
                if not name:
                    f=shot(t)
                    if (sense.hud(f) and sense.prompt(t,f)
                            and sense.near_target(t,f,step.name,None)):
                        approach(t,step.name,timeout=8)
                        name=t.challenge_name()
                    elif (step.emblem and sense.hud(f) and getattr(t.executor,'feature_set',None)):
                        from . import hall
                        if hall.guide(t,step.name,f,local=True) or previous==step.name:
                            t.info_set('阶段',f'大厅内原地接续 · {step.name}')
                            approach(t,step.name,timeout=20)
                            name=t.challenge_name()
                if name==step.name:
                    t.info_set('阶段',f'原地续打 · {step.name}')
                    return True
            self._leave_if_needed()
            from . import hall
            if ((previous in hall.ROOM or nearby in hall.ROOM or
                    (retry and step.name=='曼弗雷德')) and step.name in hall.TABLES and
                    getattr(t.executor,'feature_set',None)):
                # The activity's default teleport can leave the same building.
                # Verify the map selection first and the actual floor on return.
                if menu._target(t,*step.target,repeated) is None:
                    return False
                here=menu._return_to_world(t)
                if (sense.near_target(t,here,step.name,None) or
                        hall.guide(t,step.name,here,local=True)):
                    t.info_set('阶段',f'大厅内原地接续 · {step.name}')
                    approach(t,step.name,timeout=20)
                    if t.challenge_name()!=step.name:
                        raise Paused(f'未核实大厅对手{step.name}，未开局')
                    return True
            return menu.select(t,*step.target,allow_repeat=repeated)
        except menu.Occupied as error:
            t.info_set('阶段',f'{error} · 稍后复查')
            raise QuestOccupied(str(error)) from error
        except NavigationMiss as error:
            # F may load after the tracker disappears. Reuse only an exact
            # challenge prompt at the same table, never a shop or a talk key.
            if not repeated:
                here=shot(t)
                if (sense.hud(here) and not sense.confirm(t,here)
                        and sense.table_name(t,here)==step.name):
                    t.info_set('阶段',f'{step.name} · 原地复核挑战键')
                    try:
                        approach(t,step.name,timeout=8)
                    except NavigationMiss:
                        pass
                    else:
                        if t.challenge_name()!=step.name:
                            raise Paused(f'未核实{step.name}，未开局')
                        return True
            t.info_set('阶段',f'{step.name}重新定位 · {error}')
            raise MissedTarget(str(error)) from error

    def play(self,step,level):
        self._entry_stash=None
        self._checked=None
        t=self.t
        observed=getattr(t,'duel_level',0)
        if observed and min(observed,7)!=min(level,7):
            raise Paused('开局前命运等级变化，未启动挑战')
        name=t.challenge_name()
        if not name:
            t.sleep(.22)
            name=t.challenge_name()
        if name!=step.name:
            raise Paused('开局前对手变化，未启动挑战')
        step.assign(t,level)
        t.duel_rematch=bool(step.emblem and self._repeated)
        t.info_set('阶段',f'核对挑战 · {step.name} · {step.mode}')
        equip=t.duel_build is not None and t.config.get('新建推荐配装',True)
        t.duel_build_blocked=False
        if not t.start_challenge(step.mode,auto_equip=equip):
            if t.duel_build_blocked:
                # The challenge has not started. A different missing badge
                # can be prepared on this same, positively identified page.
                self.last_table=step.name
                return 'blocked'
            raise Paused(t.info_get('开局') or '未确认开局')
        t.info_set('阶段',f'对局中 · {step.name}')
        t.duel_review=records.Review()
        try:
            result=t.finish_battle()
        except BattleTimeout:
            # A delayed result may have returned to the overworld. Only rescan
            # from a verified stable world/map, never retry an unconfirmed click.
            for _ in range(2):
                t.sleep(.45)
                frame=shot(t)
                if sense.confirm(t,frame) or not (sense.hud(frame) or sense.read_map(t,frame)):
                    raise
            t._battle_reset()
            t.duel_review.finish(t,step.key,'rescan')
            return 'rescan'
        if result in ('victory','defeat'):
            self.last_table=step.name
            self.record_result(result)
        if result=='victory':
            # A successful local approach is not a navigation miss on the next visit.
            t._local_target=None
        t.duel_review.finish(t,step.key,result)
        self._return(step.name)
        return result
