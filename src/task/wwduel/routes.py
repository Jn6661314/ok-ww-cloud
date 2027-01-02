"""Pure task planning. A route orders possible actions; it is never proof of completion."""
from collections import Counter
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import combinations
import json
import math
from pathlib import Path

from . import plan
from .rivals import ROSTER, BOSSES
from .wardrobe import BUILD_LIMIT
from .wardrobe.loadout import Plan, LIMITS, CURIOS, choose_dice

FAST, CLEAR, ALL = '快速拿满奖励', '全图首胜', '全部任务完成'
GOALS = {FAST:'fast', CLEAR:'clear', ALL:'all'}
FIVE = {**GOALS, FAST:'five'}
# These three wins only bridge the 51-win milestone. The other steps
# either give a first clear, unlock equipment, or earn a missing emblem.
EXTRA_ORDER = (('热心的机械师','简单'), ('塞维尼','困难'), ('米米','困难'))
EXTRA = frozenset(EXTRA_ORDER)
FINAL = BOSSES[-1]
WIN_LIMIT = 96
# One verified opening and exit, matching simulator/progression.py. The
# expected seconds on each Step already include re-entry after a defeat.
OPENING_SECONDS = 60
MAP_KEYS = frozenset((r.name, mode) for r in ROSTER.values()
                     for mode in ((r.normal, '困难') if r.hard else (r.normal,)))
FIRSTS = frozenset((r.name,r.normal) for r in ROSTER.values())


@dataclass(frozen=True)
class Step:
    name: str
    mode: str
    rank: int
    build: Plan
    policy: int
    tune: tuple
    lower: float
    seconds: float
    emblem: int = 0
    cut: float | None = None
    owned_items: int | None = None

    @property
    def target(self):
        return (self.name,self.mode)

    @property
    def key(self):
        return f"{self.name}/{self.mode}/{self.emblem}"

    @property
    def attempts(self):
        return 16 if self.lower < .6 else 10

    def assign(self, task, rank):
        if rank < self.rank or rank > 8:
            raise ValueError('当前等级与路线不符')
        stats = library().ranks[rank-1]
        slots = stats['slots']
        needed = slots if self.owned_items is None else min(slots,self.owned_items)
        if needed < 1 or len(self.build.items) != needed:
            raise ValueError('开局前须按当前等级更新收藏品')
        build = dict(core=self.build.core, dice=list(self.build.dice),
                     items=list(self.build.items), level=stats['cap'])
        task.duel_match = dict(plan.entry(*self.target), rank=rank, health=stats['hp'],
                               build=build, policy=self.policy, tune=list(self.tune),
                               slots=needed, unlocked_slots=slots, cut=self.cut)
        task.duel_policy, task.duel_tune = self.policy, list(self.tune)
        task.duel_build = build
        task.require_emblem = bool(self.emblem)
        task.info_set('对手', f'{self.name} · {self.mode} · {self.build.core}')
        task.info_set('打法', plan.LABELS[self.policy]+' · '+plan.NOTES[task.duel_match['weather']])


@dataclass(frozen=True)
class Library:
    plans: dict
    loot: dict
    ranks: tuple
    fills: dict


def cover(done, target):
    done.add(target)
    if target[1] == '困难':
        done.add((target[0], '简单'))


def inventory(done, loot):
    bag = Counter({'苍白方块':6, '翠蓝方块':1, '深黄方块':1, '机兵模型':1, '命运徽记':1})
    for key in done:
        bag.update(loot[key])
    return bag


def can_wear(step, bag):
    b = step.build
    return Counter((*b.dice, *b.items, b.core)) <= bag


@lru_cache(None)
def library():
    doc = json.loads(Path(__file__).with_name('routes.json').read_text('utf-8'))
    targets = doc['targets']
    keys = [(m['name'],m['mode']) for m in targets]
    if doc['version'] != 4 or len(keys) != 64 or set(keys) != MAP_KEYS:
        raise ValueError('自动路线与活动地图不一致')
    for i, m in enumerate(targets):
        base = plan.entry(*keys[i])
        if base['id'] != m['id'] or base['index'] != i:
            raise ValueError('自动路线对手编号不符')
    ranks = tuple(doc['ranks'])
    hp = (1800,2500,3500,4250,5000,5750,6500,6500)
    slots = (1,1,1,2,2,3,3,3)
    if [(r['level'],r['hp'],r['cap'],r['slots']) for r in ranks] != list(zip(range(1,9),hp,slots,slots)):
        raise ValueError('命运等级数据不符')
    emblems = {name:int(num) for num,name in doc['emblems'].items()}
    steps = {}
    for code, raw in doc['steps'].items():
        name,mode = keys[raw['i']]
        b = Plan.read(raw['build'])
        k,policy,tune = raw['level'],raw['policy'],tuple(raw['tune'])
        cut = raw.get('cut')
        if (not 1<=k<=7 or raw['build']['level'] != ranks[k-1]['cap']
                or len(b.items)!=ranks[k-1]['slots']
                or (cut is not None and (type(cut) not in (int,float) or not 0<=cut<=1500))
                or not 0 < raw['lower'] <= 1 or not 0 < raw['seconds'] < 3600
                or type(policy) is not int or not 0<=policy<len(plan.STYLES)
                or len(tune) not in (12,13,30,48,49,50)
                or (len(tune)==50 and plan.entry(name,mode)['weather']!=40117)
                or not all(type(x) in (int,float) and abs(x)<=1500 for x in tune)):
            raise ValueError('自动路线参数错误 '+code)
        emblem = emblems[b.core] if name==FINAL else 0
        steps[int(code)] = Step(name,mode,k,b,policy,tune,raw['lower'],raw['seconds'],emblem,cut)
    paths = {key:tuple(steps[i] for i in ids) for key,ids in doc['plans'].items()}
    return Library(paths,dict(zip(keys,(x['rewards'] for x in targets))),ranks,
                   {k:steps[v] for k,v in doc['fills'].items()})


@lru_cache(None)
def verify():
    """Check all task payloads without loading any game or session."""
    lib = library()
    result = {}
    for name, length in (('fast',51),('five',51),('clear',53),('all',60)):
        steps = lib.plans[name]
        done, medals, builds = set(),set(),set()
        for step in steps:
            level = 1+sum((b,'挑战赛') in done for b in BOSSES)
            if step.emblem:
                if (FIRSTS-{(FINAL,'挑战赛')}-done or step.emblem not in range(2,8)
                        or step.emblem in medals):
                    raise ValueError('曼弗雷德前置或徽记冲突')
                medals.add(step.emblem)
            elif step.target in done or medals:
                raise ValueError('首胜路线重复或顺序不符')
            if min(level,7)!=step.rank or not can_wear(step,inventory(done,lib.loot)):
                raise ValueError('装备或等级尚未解锁 '+step.key)
            cover(done,step.target)
            if step.build.core!='命运徽记':
                builds.add(step.build)
        earned = inventory(done,lib.loot)
        dice = sum(earned[x] for x in LIMITS)
        items = len(set(earned).intersection(CURIOS)|{'机兵模型'})
        points = 17500+300*min(20,length//3)+1500*(len(medals)-(dice<45)-(items<30))
        if (len(steps)!=length or not FIRSTS<=done or len(builds)>BUILD_LIMIT or dice<35 or items<15
                or points<30000 or (name in ('clear','all') and done!=MAP_KEYS)
                or (name=='all' and points!=32500)):
            raise ValueError('自动路线不满足目标 '+name)
        result[name] = (len(steps), len(done), len(medals), len(builds), points)
    shared={s.build for path in lib.plans.values() for s in path if s.build.core!='命运徽记'}
    if len(shared)>BUILD_LIMIT or lib.fills['full'].build not in shared:
        raise ValueError('跨路线配装种类超过预算或缺少通用配装')
    for step in lib.fills.values():
        if step.mode!='简单' or step.name!='怀亚特' or not can_wear(step,inventory(MAP_KEYS,lib.loot)):
            raise ValueError('补胜路线错误')
    return result


@dataclass(frozen=True)
class Map:
    level: int
    done: frozenset
    opened: frozenset

    @classmethod
    def read(cls,level,states):
        done = set()
        for key in MAP_KEYS:
            if states.get(key)=='done':
                cover(done,key)
        prefix = [states.get((n,'挑战赛')) for n in BOSSES]
        if type(level) is not int or not 1<=level<=8:
            # Derive rank only from a complete ordered run of challenge stamps.
            first = next((i for i,x in enumerate(prefix) if x!='done'),7)
            if any(x not in ('open','locked','done') for x in prefix) or 'done' in prefix[first:]:
                raise ValueError('看不清当前命运等级')
            level = first+1
        for i,state in enumerate(prefix,1):
            if ((i<level and state in ('open','locked')) or
                    (state=='done' and i>=level and i!=7)):
                raise ValueError('命运等级与挑战赛进度矛盾')
        opened = frozenset(k for k in MAP_KEYS-done if states.get(k)=='open')
        return cls(level,frozenset(done),opened)

    def won(self,step):
        # Refresh at rank changes and before accepting a completed route.
        # A confirmed final-table win may lead straight to a different badge.
        done=set(self.done)
        cover(done,step.target)
        return Map(self.level,frozenset(done),self.opened-done)


def maxed(stash):
    return (stash is not None and
            ((stash.level is not None and stash.level>=30) or
             (stash.points is not None and stash.points>=30000)))


def complete(goal, view, stash):
    if not (FIRSTS if goal==FAST else MAP_KEYS)<=view.done:
        return False
    if not maxed(stash) or stash.paid is not True:
        return False
    if goal==ALL:
        return (stash.all_tasks is True and stash.badges==frozenset(range(2,8))
                and stash.wins is not None and stash.wins>=60)
    return True


def scenario(goal,six=True):
    return (GOALS if six else FIVE)[goal]


def _at_rank(step, level, bag, path):
    """Resolve out-of-order saves against the current inventory, never future drops."""
    slots=library().ranks[level-1]['slots']
    owned=set(bag).intersection(CURIOS)
    count=min(slots,len(owned))
    if len(step.build.items)==slots and can_wear(step,bag):
        return step
    # Prefer a proven full build at this rank, including the common endgame
    # elixir deck when finishing an earlier page. Never substitute a boss emblem.
    usable=(s for s in path if s.rank<=level and not s.emblem
            and len(s.build.items)==count and can_wear(s,bag))
    best=max(usable,key=lambda s:s.rank,default=None)
    if best:
        build=best.build
    else:
        # A returning player can have beaten only gatekeepers and have no
        # second curio yet. Collect the next missing item before any other work.
        core=next(c for c in ('灵药徽记','聚响徽记','深岩徽记','命运徽记') if bag[c])
        # A temporary build must not consume one preset per incidental drop.
        # Keep the starter and rank rewards stable until a planned deck fits.
        pool=('暗金方块','暗绿方块','翠蓝方块','苍白方块')
        dice=choose_dice([n for n in pool for _ in range(bag[n])])
        order=('机兵模型','气泡陷阱','晶体阵列','虹色糖果','旧闹钟',*CURIOS)
        items=[n for n in dict.fromkeys(order) if n in owned][:count]
        build=Plan.read(dict(core=core,dice=dice,items=items,level=slots))
    return replace(step,build=build,owned_items=len(owned),cut=None,tune=step.tune[:30])


def _need_extra(view,stash,target):
    if maxed(stash):
        return False
    if stash is None or stash.wins is None:
        return True
    # Count each required future first win only once. The mechanic's hard
    # fight is still needed for the second turquoise after an easy win.
    pending=len(FIRSTS-view.done-{(FINAL,'挑战赛')})
    if ('热心的机械师','简单') in view.done and ('热心的机械师','困难') not in view.done:
        pending+=1
    known=stash.badges
    if known is None and (FINAL,'挑战赛') in view.done:
        return True
    shortfall=51-(stash.wins+pending+6-len(known or ()))
    # Prefer the mechanic's easy win at the same table, then the faster
    # of the two optional hard rematches. Never revisit a completed tier.
    available=[key for key in EXTRA_ORDER if key in view.opened]
    return target in available[:max(0,shortfall)]


def _map_finish(goal,view,stash,lib):
    """A hard first clear gives two stamps, but only one win towards 60."""
    path=lib.plans['all'] if goal==ALL else lib.plans['clear']
    optional=set()
    if goal==ALL:
        # One fight per outstanding table plus one per missing final emblem.
        # Keep only the cheapest of the trained same-table double fights.
        tables={n for n,_ in MAP_KEYS-view.done if n!=FINAL}
        need=max(0,60-stash.wins-len(tables)-(6-len(stash.badges)))
        pairs=[s for s in path if s.rank==7 and s.mode=='简单' and
               s.target in view.opened and (s.name,'困难') in view.opened]
        optional={s.name for s in sorted(pairs,key=lambda s:(s.seconds,-s.lower))[:need]}
    return tuple(s for s in path if s.mode!='简单' or (s.name,'困难') not in view.opened
                 or s.name in optional)


def _curio_finish(view,stash,lib,bag):
    """Compare the remaining cost of 30 curios with the last boss emblem."""
    path=lib.plans['fast']
    if (stash.curios is None or stash.curios>=30 or stash.dice is None
            or len(stash.badges)>=6 or maxed(stash)):
        return path
    # Project only required first wins and the second turquoise die. Never
    # count an optional drop twice when a user already won its hard tier.
    required=[s for s in path if not s.emblem and s.target not in EXTRA and s.target not in view.done]
    if any(s.target not in view.opened for s in required):
        return path
    done=set(view.done)
    for s in required:
        cover(done,s.target)
    future=inventory(done,lib.loot)
    missing=30-stash.curios-len((future.keys()-bag.keys()).intersection(CURIOS))
    if missing<=0 or stash.dice+sum(future[x]-bag[x] for x in LIMITS)<45:
        return path
    # Each eligible hard tier has a distinct new curio. Replace its easy
    # fight if still pending. Otherwise charge the full cost of the rematch.
    pending={s.name:s for s in required}
    choices=[]
    for hard in lib.plans['clear']:
        if hard.mode!='困难' or hard.target not in view.opened or not can_wear(hard,bag):
            continue
        if not (set(lib.loot[hard.target]).intersection(CURIOS)-future.keys()):
            continue
        old=pending.get(hard.name)
        choices.append((hard.seconds-(old.seconds if old else 0),
                        hard.lower/(old.lower if old else 1),hard))
    if len(choices)<missing:
        return path
    saved=next(s for s in reversed(path) if s.emblem and s.emblem not in stash.badges)
    # The ten collectible drops give at most 252 combinations.
    best=saved.seconds+OPENING_SECONDS
    chosen=()
    for picks in combinations(choices,missing):
        extra=sum(s.name not in pending for _,_,s in picks)
        wins=stash.wins+len(required)+extra+5-len(stash.badges)
        cost=sum(sec for sec,_,_ in picks)+OPENING_SECONDS*extra
        if wins<51 or cost>=best or math.prod(rate for _,rate,_ in picks)<saved.lower:
            continue
        best=cost
        chosen=tuple(s for _,_,s in picks)
    # A confirmed hard win removes both tiers. Keep the easy option behind
    # it so a blocked optional hard tier cannot strand a required first win.
    return chosen+path


def ordinary(goal,view,stash,*,six=True):
    """Return only visible eligible opponents with already attainable rewards."""
    lib=library()
    bag=inventory(view.done,lib.loot)
    path=lib.plans[scenario(goal,six)]
    if goal==FAST and maxed(stash):
        path=lib.plans['fast']
    elif view.level>=7 and can_wear(lib.fills['full'],bag):
        counts=(stash is not None and stash.wins is not None and stash.wins_exact
                and stash.badges is not None)
        if goal==CLEAR or (goal==ALL and counts):
            path=_map_finish(goal,view,stash,lib)
        elif goal==FAST and six and counts:
            path=_curio_finish(view,stash,lib,bag)
    short=len(set(bag).intersection(CURIOS))<lib.ranks[view.level-1]['slots']
    deferred=[]
    for step in path:
        if step.emblem or step.target not in view.opened or step.rank>view.level:
            continue
        if step.mode=='挑战赛' and (view.level>len(BOSSES) or step.name!=BOSSES[view.level-1]):
            continue
        if goal==FAST:
            if maxed(stash):
                if step.mode=='困难' and (step.name,'简单') in (view.done|view.opened):
                    continue
            elif six and step.target in EXTRA and not _need_extra(view,stash,step.target):
                continue
        if short and not any(n in CURIOS and not bag[n] for n in lib.loot[step.target]):
            continue
        if not can_wear(step,bag) and step.rank==view.level and not short:
            deferred.append(step)
            continue
        yield _at_rank(step,view.level,bag,path)
    # If a supply encounter is locked or has already exhausted retries, play
    # another visible match with owned gear instead of guessing what dropped.
    for step in deferred:
        yield _at_rank(step,view.level,bag,path)


def remaining(goal,view,stash,*,six=True):
    """Only after all map objectives. Never interpret an unknown stamp as open."""
    if not (FIRSTS-{(FINAL,'挑战赛')})<=view.done:
        return []
    if goal!=FAST and MAP_KEYS-{(FINAL,'挑战赛')}-view.done:
        return []
    lib=library()
    path=lib.plans[scenario(goal,six)]
    bag=inventory(view.done,lib.loot)
    played=(FINAL,'挑战赛') in view.done
    known = stash.badges if stash else None
    if not played:
        if ((FINAL,'挑战赛') not in view.opened or view.level<7 or known or
                (stash and getattr(stash,'confirmed_badges',()))):
            return []
        return [s for s in path if s.emblem and can_wear(s,bag)]
    if stash is None or view.level<7 or (goal!=ALL and maxed(stash)):
        return []
    if goal==ALL and stash.all_tasks is True:
        return []
    if known is None:
        return []
    planned = [s for s in path if s.emblem and s.emblem not in known]
    if not planned and len(known)<6:
        planned = [s for s in lib.plans['all'] if s.emblem and s.emblem not in known]
    planned = [s for s in planned if can_wear(s,bag)]
    if goal==ALL and planned:
        return planned
    if goal==FAST and stash.dice is not None and 35<=stash.dice<45:
        # Favor remaining hard drops before choosing a slower, sixth emblem.
        candidates=[s for s in lib.plans['clear'] if s.mode=='困难' and s.target in view.opened
                    and any(x in LIMITS for x in lib.loot[s.target]) and can_wear(s,bag)]
        if candidates:
            return candidates
    # A hard-first player may need a few additional wins despite a green map.
    filler=lib.fills['full']
    can_fill=(stash.wins is not None and 0<=stash.wins<60
              and filler.target in view.done and can_wear(filler,bag))
    if can_fill and goal!=ALL and stash.points is not None and 0<stash.points<30000:
        n=math.ceil((30000-stash.points)/300)*3-stash.wins%3
        if n+stash.wins<=60 and (not planned or
                n*(filler.seconds+OPENING_SECONDS) < planned[0].seconds+OPENING_SECONDS):
            return [filler]
    if goal==FAST and len(known)>=4 and stash.curios is not None and stash.curios<30:
        # A missing sixth emblem (e.g. no empty preset) can sometimes be
        # replaced by finishing the collectible milestone from free drops.
        held=set(bag)&set(CURIOS)
        extras=[]
        for s in lib.plans['clear']:
            if s.mode!='困难' or s.target not in view.opened or not can_wear(s,bag):
                continue
            gain=(set(lib.loot[s.target])&set(CURIOS))-held
            if gain:
                extras.append(s)
                held.update(gain)
        if stash.curios+len(held-(set(bag)&set(CURIOS)))>=30:
            planned.extend(extras)
    if planned:
        return planned
    if can_fill and (goal==ALL or len(known)==6):
        return [filler]
    return []
