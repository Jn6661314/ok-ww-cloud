"""Goal-driven, bounded automatic play. No game dependencies in the scheduler."""
from collections import Counter
from dataclasses import dataclass, field, replace

from . import routes
from .routes import ALL, FINAL, complete


class Unfinished(RuntimeError):
    """A checkpoint was saved but finishing could not be verified."""


class MissedTarget(RuntimeError):
    """Safe to select another opponent from the world or the verified map."""


class QuestOccupied(MissedTarget):
    """Retry after travelling elsewhere, without pressing a locked button."""


def _earned(stash,view):
    """Include achieved tasks that may not yet have been cashed in."""
    if (stash is None or not routes.FIRSTS<=view.done or view.level<7 or
            None in (stash.wins,stash.badges,stash.dice,stash.curios)):
        return stash
    # All rank and first-win milestones are satisfied on this map.
    earned=(11500 + 1000*(stash.dice>=25) + 1000*(stash.dice>=35) + 1500*(stash.dice>=45)
            + 1000*(stash.curios>=15) + 1500*(stash.curios>=30)
            + 300*(stash.wins//3) + 1500*len(stash.badges))
    if routes.maxed(stash) or earned<=(stash.points or 0):
        return stash
    # An estimate can trigger a final inspection but never prove payment.
    return replace(stash,points=earned,paid=None)


def _credit(stash,view,step):
    """In-memory forecast after a verified win. Never certify a claim with it."""
    if stash is None:
        return None
    after=view.won(step)
    loot=routes.library().loot
    bag=routes.inventory(view.done,loot)
    gain=Counter(x for k in after.done-view.done for x in loot[k])
    wins=min(60,stash.wins+1) if stash.wins is not None else None
    dice=stash.dice
    if dice is not None:
        dice+=sum(q for x,q in gain.items() if x in routes.LIMITS)
    curios=stash.curios
    if curios is not None:
        curios+=len((set(gain)-set(bag)).intersection(routes.CURIOS))
    badges=stash.badges
    if step.emblem and badges is not None:
        badges=badges|{step.emblem}
    forecast=replace(stash,wins=wins,dice=dice,curios=curios,badges=badges,
                     paid=None,all_tasks=None,claim_receipt=False,last_page_clear=False)
    return _earned(forecast,after)


@dataclass
class Journey:
    goal: str
    limit: int = routes.WIN_LIMIT
    played: int = 0
    losses: Counter = field(default_factory=Counter)
    missed: Counter = field(default_factory=Counter)
    blocked: set = field(default_factory=set)
    delayed: dict = field(default_factory=dict)
    six: bool = True
    following: str = ''
    reserved: frozenset = frozenset()

    def __post_init__(self):
        if self.goal not in routes.GOALS or type(self.limit)!=int or not 1<=self.limit<=routes.WIN_LIMIT:
            raise ValueError('自动推进目标或对局预算无效')
        routes.verify()

    def _choose(self, actions):
        later=None
        for step in actions:
            key=step.key
            if key in self.blocked or self.losses[key]>=step.attempts or self.missed[key]>=4:
                continue
            if self.delayed.get(key,0)<=self.played:
                return step
            if later is None:
                later=step
        return later

    def _ordinary(self,view,stash,nearby=None,retry=None):
        steps=list(routes.ordinary(self.goal,view,stash,six=self.six))
        if retry:
            return self._choose(s for s in steps if s.key==retry) or self._choose(steps)
        step=self._choose(steps)
        tables=('贝拉克','米耶尔','乔瓦娜')
        if step and step.name in tables:
            # Preserve the equipped build. Finish a verified table first,
            # then the remaining ground-floor tables before going upstairs.
            for name in (nearby,*tables):
                if name not in tables:
                    continue
                adjacent=self._choose(s for s in steps if s.name==name and s.build==step.build
                                      and self.delayed.get(s.key,0)<=self.played)
                if adjacent:
                    return adjacent
        return step

    def run(self, io):
        """All effects go through io. Re-read durable game facts at every restart."""
        self.played += int(io.enter())
        saved = io.restore(self.goal)
        self.six = saved.get('six') is not False or self.goal==ALL
        view = None
        stash = None
        reviewed = False
        fresh = False
        retry = None
        waiting = None
        unchanged = stale = 0
        uncertain=Counter()
        rechecked=set()
        retraced=set()
        # Bound every branch, including transitions that never start a match.
        for _ in range(self.limit*5+24):
            io.check()
            if view is None:
                view = io.scan()
                fresh = True
                io.save(self,view,'核对')
                if waiting and waiting.target not in view.done:
                    unchanged += 1
                    if unchanged>=3:
                        raise Unfinished('胜利与地图进度不符，未重复挑战')
                    view = None
                    continue
                waiting = None
                unchanged = 0
                # At rank one the only route step uses starter gear. Check
                # rewards after the mandatory post-win map refresh instead.
                if stash is None and (view.level>1 or view.done):
                    stash=_earned(io.inspect(claim=False),view)

            if complete(self.goal,view,stash):
                if fresh:
                    io.save(self,view,'已核实领取')
                    return
                stale+=1
                if stale>=3:
                    raise Unfinished('奖励领取状态不稳定')
                view=None
                continue

            # An unreadable level after collection is not a points deficit.
            # Only recheck the receipt here, never schedule a filler match.
            if reviewed and (stash is None or (stash.level is None and stash.points is None)):
                stale+=1
                if stale>=3:
                    raise Unfinished('领奖后秘藏等级仍未确认，已保留进度')
                stash=io.inspect(claim=False)
                continue

            if self.played>=self.limit:
                if not fresh:
                    view=None
                    continue
                if not reviewed and (FINAL,'挑战赛') in view.done and routes.maxed(stash):
                    stash=io.inspect(claim=True)
                    reviewed=True
                    continue
                raise Unfinished('达到本次对局预算，仍有目标未确认')

            step=self._ordinary(view,stash,getattr(io,'nearby',None),retry)
            # The first confirmed win at the final table authorizes another
            # missing emblem there. Verify its map stamp before leaving the
            # table or claiming, not between consecutive badge wins.
            at_final=bool(waiting and waiting.name==routes.FINAL and waiting.emblem)
            if step is None and not fresh and at_final:
                step=self._choose(s for s in routes.remaining(self.goal,view,stash,six=self.six)
                                  if s.name==routes.FINAL and s.emblem)
            if step is None and not fresh:
                view=None
                retry=None
                continue
            if step is None:
                step=self._choose(routes.remaining(self.goal,view,stash,six=self.six))
            required=routes.FIRSTS if self.goal==routes.FAST else routes.MAP_KEYS
            if step is None and not reviewed and required<=view.done:
                # A victory authorizes planning the next distinct emblem only.
                # Enter the stash once at the end and require actual receipts.
                stash=io.inspect(claim=True)
                reviewed=True
                continue
            if step is None:
                if self.blocked or any(self.missed[k]>=4 for k in self.missed):
                    raise Unfinished('仍有目标无法抵达或核对装备，已保留进度')
                candidates=list(routes.ordinary(self.goal,view,stash,six=self.six))
                if any(self.losses[s.key]>=s.attempts for s in candidates+
                       routes.remaining(self.goal,view,stash,six=self.six)):
                    raise Unfinished('同一目标多次失败，已保留进度')
                stale+=1
                if stale>=3:
                    raise Unfinished('仍有档位、任务或奖励未能核实，请勿当作已完成')
                if reviewed:
                    stash=io.inspect(claim=False)
                    continue
                view=None
                continue

            repeated = step.target in view.done
            if repeated and not fresh and not (at_final and step.emblem and step.name==routes.FINAL):
                view=None
                continue
            if repeated and step.emblem and (not stash or stash.badges is None or step.emblem in stash.badges):
                raise Unfinished('徽记完成状态不明确，未重复开局')
            if repeated and not step.emblem and step.name!='怀亚特':
                raise Unfinished('未经规划的重复挑战')
            self.following=''
            after=_credit(stash,view,step)
            if step.mode!='挑战赛' and not repeated and self.played+1<self.limit:
                upcoming=self._ordinary(view.won(step),after)
                if upcoming and upcoming.name!=step.name:
                    self.following=upcoming.name
            # A full list may recycle a script-created card only when no
            # outstanding encounter on this route needs the original build.
            path=routes.library().plans[routes.scenario(self.goal,self.six)]
            badges=stash.badges if stash else None
            self.reserved=frozenset(s.build for s in path if s.key!=step.key and
                (s.emblem not in (badges or ()) if s.emblem else s.target not in view.done))
            io.progress(self,view,step)
            try:
                found=io.select(step,repeated,retry==step.key)
            except MissedTarget as problem:
                retry=None
                self.missed[step.key]+=1
                if isinstance(problem,QuestOccupied) or self.missed[step.key]>=3:
                    self.delayed[step.key]=self.played+2
                io.save(self,view,'重新定位',step)
                # A missed walk cannot change rank, rewards or match results.
                # If the next promotion is the only remaining route, keep the
                # confirmed snapshot for one recovery cycle. The target's
                # map row and the actual challenge still get checked.
                if (self.missed[step.key]==4 and step.mode=='挑战赛' and not repeated
                        and not isinstance(problem,QuestOccupied) and step.key not in retraced
                        and not self.blocked and self._ordinary(view,stash) is None):
                    retraced.add(step.key)
                    self.missed[step.key]=0
                continue
            if not found:
                stale+=1
                if stale>=3:
                    raise Unfinished('目标详情与地图反复不符')
                view=None
                retry=None
                continue
            retry=None
            io.save(self,view,'待核对结果',step)
            outcome=io.play(step,view.level)
            if outcome=='blocked':
                # A newly saved card can still be dimmed by the list animation.
                # Read the same table once more before buying a long detour
                # through hard-mode drops. This never credits or starts a game.
                if step.emblem and step.key not in rechecked:
                    rechecked.add(step.key)
                    retry=step.key
                    io.save(self,view,'原地复核徽记',step)
                    continue
                self.blocked.add(step.key)
                io.save(self,view,'装备未能核实',step)
                if not step.emblem:
                    view=None
                continue
            self.played+=1
            stale=0
            if outcome=='rescan':
                uncertain[step.key]+=1
                if uncertain[step.key]>2:
                    raise Unfinished('连续三次未确认对局结果，已保留进度')
                if repeated:
                    # A left-over result panel cannot be credited from a guess.
                    if not io.verify_repeat(step,stash):
                        raise Unfinished('上局结果无法从任务页确认')
                    stash=io.inspect(claim=False)
                    if step.emblem and fresh:
                        # The table's first-clear stamp was already verified.
                        # Only its task credit can change in a rematch.
                        stash=_earned(stash,view)
                        continue
                else:
                    stash=None
                view=None
                continue
            if outcome=='defeat':
                self.losses[step.key]+=1
                n=self.losses[step.key]
                io.save(self,view,'落败',step)
                if n in (4,8,12):
                    self.delayed[step.key]=self.played+2
                if n%2==0 and not step.emblem:
                    view=None
                else:
                    retry=step.key
                continue
            if outcome!='victory':
                raise Unfinished('未得到明确对局结果')

            uncertain.pop(step.key,None)
            self.losses.pop(step.key,None)
            self.missed.pop(step.key,None)
            self.delayed.pop(step.key,None)
            reviewed=False
            if repeated:
                if not step.emblem and not stash.wins_exact:
                    if not io.verify_repeat(step,stash):
                        raise Unfinished('任务进度未增加，停止无效重打')
                    stash=io.inspect(claim=False)
                else:
                    stash=after
                io.save(self,view,'获胜',step)
                continue
            if step.emblem and (after is None or after.badges is None):
                stash=None
                view=None
                continue
            view=view.won(step)
            stash=after
            io.save(self,view,'获胜',step)
            fresh=False
            waiting=step
            if step.mode=='挑战赛' and not step.emblem:
                view=None
        raise Unfinished('重复返回相同界面，已保留进度')
