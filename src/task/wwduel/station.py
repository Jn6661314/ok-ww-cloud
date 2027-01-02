"""Local recovery for the gas station ambush that blocks 沉默的男人."""
import math
import re
import time

from . import sense
from .travel import NavigationMiss, Paused, _QuestMotion, approach, shot, turn, walk, converse, station_dialogue

_HOSTAGE=(13267,-5008)
_TABLE=(13270,-4999)
_NAME='沉默的男人'
_BEACON=(13419,-5209)


def from_plateau(t,f):
    """Approach by horizontal distance, even if the ambush hides the tracker."""
    from . import flight
    if position(t,f) or flight.mode(f)!='ready' or sense.confirm(t,f):
        return False
    here=sense.ground_xy(t,f)
    if here and math.dist(here,_BEACON)>38:
        return False
    if flight.mode(flight._controlled(t))!='ready':
        return False
    t.info_set('阶段','加油站 · 升空核对高原信标')
    try:
        if not flight._piloting(t,flight._mount(t,recover=True)):
            return False
        # Grass can obscure the coordinate strip at ground level. Do not
        # move horizontally until two independent frames confirm the spawn.
        walk(t,('space',),3.6)
        previous=None
        bearing=None
        misses=stalled=0
        keys=('w','wd','d','sd','s','sa','a','wa')
        for _ in range(24):
            view=flight._controlled(t)
            if not flight._piloting(t,view):
                return False
            xy=sense.ground_xy(t,view)
            if (not xy or not 13224<=xy[0]<=13465 or not -5255<=xy[1]<=-4968
                    or previous and math.dist(xy,previous)>62):
                misses+=1
                if misses>=5:
                    return False
                t.sleep(.23)
                continue
            misses=0
            distance=math.dist(xy,_HOSTAGE)
            if previous is None:
                if math.dist(xy,_BEACON)>38:
                    return False
                t.sleep(.25)
                fresh=flight._controlled(t)
                again=sense.ground_xy(t,fresh)
                if not flight._piloting(t,fresh) or not again or math.dist(again,xy)>3:
                    continue
                key=0
            else:
                if distance<=28:
                    t.info_set('阶段','加油站 · 已到站外，降落复核救援任务')
                    return True
                x,y=xy
                if math.dist(xy,previous)<3:
                    stalled+=1
                    if stalled>2:
                        return False
                    walk(t,('space',),1.3)
                else:
                    stalled=0
                    bearing=math.atan2(y-previous[1],x-previous[0])-key*math.pi/4
                if bearing is not None:
                    target=math.atan2(_HOSTAGE[1]-y,_HOSTAGE[0]-x)
                    key=round((target-bearing)*4/math.pi)%8
            t.info_set('追踪',f'{_NAME} · 隧铠 {round(distance)} 米 · 水平距离')
            walk(t,keys[key],.9 if not previous else min(3.6,max(.55,(distance-19)/12.5)))
            previous=xy
        return False
    finally:
        request=getattr(t,'_guide_request',None)
        if not (request and request.is_set()):
            flight.land(t)


def position(t,f,*,at_table=False):
    """Only read the in-game coordinate label, and stay inside this station."""
    if not sense.hud(f):
        return None
    point=None
    reader=getattr(t.executor,'reader',None)
    if reader:
        # Text detection can split the coordinate at a comma on the bright
        # forecourt. The tight single-line crop excludes the adjacent clock.
        result=reader.ocr(sense.crop(f,(.019,.971,.119,.998)),det=False,cls=False)
        if result and result[0]:
            label,confidence=result[0][0]
            hit=re.fullmatch(r'(\d{5})[,，](-\d{4})[,，](\d{3})',label.replace(' ',''))
            if hit and confidence>=.88:
                point=tuple(map(int,hit.groups()))
    point=point or sense.coordinates(t,f)
    if point:
        x,y,z=point
        if at_table:
            if abs(z-330)<=2 and math.dist((x,y),_TABLE)<=3.5:
                return x,y
        elif 313<=z<=345 and math.dist((x,y),_HOSTAGE)<=47:
            return x,y
    return None


def _helpers(t):
    """Run native OK-WW tasks on the same camera and cancellable input stream."""
    from src.task.AutoCombatTask import AutoCombatTask
    from src.task.SkipDialogTask import AutoDialogTask
    from src.scene.WWScene import WWScene
    host=t.executor
    if getattr(host,'global_config',None) is None:
        # The standalone cloud launcher has no GUI configuration manager.
        # Give the two tasks private copies of the OK-WW defaults.
        from config import config
        from types import SimpleNamespace
        defaults={o.name:dict(o.default_config) for o in config['global_configs']}
        host.global_config=SimpleNamespace(get_config=defaults.__getitem__)
    if host.scene is None:
        host.scene=WWScene()

    class Combat(AutoCombatTask):
        logged_in=True

        def is_open_world_auto_combat(self):
            # This adapter only runs AutoCombatTask. The generic type switch
            # also imports DailyTask and its optional conversion dictionaries.
            return not self.in_realm()

        def load_chars(self):
            loaded=super().load_chars()
            if loaded:
                party=[c.name for c in self.chars if c]
                if party:
                    t.info_set('阶段','OK-WW 识别队伍 · '+'、'.join(party))
            return loaded

        def in_combat(self,*args,**kwargs):
            if time.monotonic()>self.deadline:
                return False
            return super().in_combat(*args,**kwargs)

    class Dialog(AutoDialogTask):
        logged_in=True

        def try_click_skip(self):
            skip=self.find_skip()
            if skip:
                self.click_box(skip,after_sleep=.26)
                return True
            return False

    combat,dialog=Combat(host,t._app),Dialog(host,t._app)
    for helper in (combat,dialog):
        helper.config=dict(helper.default_config)
        helper.scene=host.scene
        helper.on_create()
    combat.config['Check Levitator']=False
    combat.config['Switch to Healer before and after Combat']=False
    return combat,dialog


def _help(t,f):
    words=sense.boxes(t,f,(.66,.375,.88,.656),target_height=1440)
    for b in words:
        text=sense.clean(b.name)
        if text not in ('兰德里','与兰德里对话','救援','救助','解救','解救人质','救下他','查看情况','松绑','救人'):
            continue
        y=b.center()[1]/f.shape[0]
        if sense._white(f,(.631,y-.017,.652,y+.017))>.27:
            return True
    return False


def _step(t,pos,goal,previous,scan):
    """Measure the last stride before steering. Never walk on a stale heading."""
    dist=math.dist(pos,goal)
    if dist<=1.05:
        turn(t,round(t.width*.27),round(t.height*.105) if scan==1 else 0)
        return
    if previous and math.dist(previous,pos)>1:
        angle=math.atan2(goal[1]-pos[1],goal[0]-pos[0])
        heading=math.atan2(pos[1]-previous[1],pos[0]-previous[0])
        yaw=math.remainder(angle-heading,2*math.pi)
        if abs(yaw)>.13:
            turn(t,round(max(-.44,min(.44,yaw*.33))*t.width),0)
            f=shot(t)
            if (not sense.hud(f) or sense.confirm(t,f) or sense.prompt(t,f) or _help(t,f)):
                return
    # A 2.2 m orbit shows the plea above his head but never the F key.
    # Step across the last metre before scanning for an interaction.
    walk(t,'w',min(.95 if previous else .35,max(.11,(dist-.42)/6.5)))


def rescue(t,f):
    """Only entered after a confirmed 打劫？劫持！ lock on the correct detail."""
    if not getattr(t.executor,'feature_set',None) or sense.confirm(t,f):
        return False
    if position(t,f) is None:
        t.sleep(.36)
        f=shot(t)
    if position(t,f) is None or sense.confirm(t,f):
        return False
    from src.task.quest_combat import enemy_bar_x
    from .flight import mode,land
    if mode(f)=='pilot':
        land(t)
    t.info_set('阶段','加油站 · 就近寻找兰德里')
    combat,dialog=_helpers(t)
    end=time.monotonic()+155
    previous=None
    talked=engaged=False
    quiet=idle=missed_bars=0
    last_skip=0
    scans=walks=lost=search=0
    local=(_HOSTAGE,(13266,-5008),(13267,-5009),(13266,-5007),(13268,-5008))
    while time.monotonic()<end:
        f=shot(t)
        popup=sense.confirm(t,f)
        if popup:
            if popup!='skip' or not last_skip or time.monotonic()-last_skip>6:
                raise Paused('加油站出现其他确认框，未点击')
            if sense.once(t,f) and sense.confirm(t,shot(t))!='skip':
                raise Paused('加油站跳过剧情确认框发生变化')
            t.click(.655,.629,down_time=.08,after_sleep=.6)
            last_skip=0
            continue
        if not sense.hud(f):
            quiet=missed_bars=0
            if station_dialogue(t,f):
                t.info_set('阶段','加油站 · 已清敌，核对兰德里的对话')
                converse(t,'兰德里',after=True)
                engaged=True
                previous=None
                continue
            if sense.dialogue_icons(f) or dialog.find_skip():
                line=sense.text(t,f,(.28,.692,.72,.815))
                if '兰德里' in line or '无法者' in line or talked and '漂泊者' in line:
                    talked=True
                    # The native run() also accepts confirmations without reading the text.
                    if time.monotonic()-last_skip>2 and dialog.try_click_skip():
                        t.info_set('阶段','加油站 · OK-WW 自动对话')
                        last_skip=time.monotonic()
            t.sleep(.35)
            continue
        pos=position(t,f)
        if not pos:
            quiet=missed_bars=0
            lost+=1
            if lost>=5:
                return False
            t.sleep(.38)
            continue
        lost=0
        objective=sense.text(t,f,(.003,.19,.268,.37))
        attack='击败无法者' in objective
        bar=enemy_bar_x(f) is not None
        # Reconnection can return us mid-wave, without the interaction flag.
        fighting=attack or (bar and (talked or engaged or _QuestMotion(t).obstructed(f)))
        if fighting or (engaged and combat.cloud_has_target()):
            # AutoCombatTask.run() reports that it acted, not that the last
            # wave is dead. A nameplate can be visible throughout the ambush.
            engaged=True
            quiet=scans=0
            t.info_set('阶段','加油站 · OK-WW 自动战斗')
            combat.scene.reset()
            combat.deadline=min(end,time.monotonic()+50)
            # A lingering lock prevents approach, but cannot alone authorize attacks.
            try:
                acted=fighting and combat.run()
            finally:
                t.executor.interaction.release()
            previous=None
            idle=0 if acted else idle+1
            missed_bars=missed_bars+1 if bar and not acted else 0
            if idle>=8:
                raise Paused('加油站连续未能出手，已停止，未重新传送')
            if missed_bars>=2:
                # Short bars and a solo party can both evade the native combat trigger.
                missed_bars=0
                check=shot(t)
                if (not sense.confirm(t,check) and position(t,check) is not None
                        and enemy_bar_x(check) is not None and not sense.prompt(t,check)
                        and not _help(t,check)):
                    try:
                        _QuestMotion(t).clear_path(_NAME,party=False)
                    except NavigationMiss as error:
                        raise Paused('加油站战斗尚未结束，未重新传送') from error
            elif not acted and attack and not bar:
                turn(t,round(.30*t.width),0)
            t.sleep(.48)
            continue
        missed_bars=0
        if engaged and quiet<2:
            quiet+=1
            t.sleep(.45)
            continue
        idle=0
        if sense.near_target(t,f,_NAME,None) or (engaged and sense.npc(t,f,_NAME)):
            t.info_set('阶段','加油站 · 就地挑战沉默的男人')
            approach(t,_NAME,timeout=30)
            return True
        if _help(t,f) and math.dist(pos,_HOSTAGE)<=7:
            check=shot(t)
            if not sense.confirm(t,check) and sense.hud(check) and _help(t,check):
                talked=True
                t.info_set('阶段','加油站 · 已核实救援交互，接近兰德里')
                t.send_key('f',down_time=.11,after_sleep=1.2)
                previous=None
                scans=0
            continue
        target=_TABLE if engaged else local[search]
        gap=math.dist(pos,target)
        scans=scans+1 if gap<=1.05 else 0
        if scans>4 and not engaged and search+1<len(local):
            search+=1
            previous=None
            scans=0
            continue
        if scans>8 or walks>=45:
            return False
        t.info_set('追踪',f'沉默的男人 · {"牌桌" if engaged else "救援"} {round(gap)} 米')
        _step(t,pos,target,previous,scans)
        previous=pos
        walks+=1
    raise Paused('加油站事件未能确认结束，未重新传送')
