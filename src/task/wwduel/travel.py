"""Short feedback-controlled moves. A missed cloud frame never authorizes a click."""
from contextlib import ExitStack
from math import ceil, dist
import time
from .marker import locate_marker
from .rivals import match_name
from . import sense as see


class Paused(RuntimeError):
    pass


class NavigationMiss(Paused):
    """Only raised in a stable overworld where re-opening the map is safe."""


class GuideRequested(Exception):
    """Unwind the old navigation path before waiting for manual movement."""


FLIGHT_OPTION='隧铠寻路'
FLIGHT_PRIORITY='优先使用'
FLIGHT_SMART='仅远距/特殊地形'
FLIGHT_OPTIONS=(FLIGHT_PRIORITY,FLIGHT_SMART)
NAV_OPTION='指定寻路对象'
NAV_OFF='不寻路'
PRIORITY_FLIGHT_MIN=40
# 城区台阶、室内、栈桥和已经单独调过路线的点位继续走地面，
# 避免为了多飞一段反而落进障碍区。
_PRIORITY_ON_FOOT=frozenset({
    '艾莉盖特','怀亚特','马仪','塞维尼','华宴侍者','安布罗司',
    '芙蕾雅','迪伦','布兰登','灰脚','耶格尔','威吉老爹',
    '精明的女士','德雷斯','雷迪欧','文崔斯','群山','沉默的男人',
})


def flight_preference(t):
    cfg=getattr(t,'config',None) or {}
    try:
        value=cfg.get(FLIGHT_OPTION,FLIGHT_PRIORITY)
    except Exception:
        value=FLIGHT_PRIORITY
    return value if value in FLIGHT_OPTIONS else FLIGHT_PRIORITY


def nav_target(t):
    """「指定寻路对象」选中的名字；没开或配置读不到时返回空串。"""
    cfg=getattr(t,'config',None) or {}
    try:
        value=cfg.get(NAV_OPTION,NAV_OFF)
    except Exception:
        value=NAV_OFF
    if value in (None,'',NAV_OFF):
        return ''
    return str(value)


def priority_flight_enabled(t,*,name,marker,native,distance,flown,ground,hall_room=()):
    if flight_preference(t)!=FLIGHT_PRIORITY or flown or not native or marker is None:
        return False
    if ground or name in _PRIORITY_ON_FOOT or name in hall_room:
        return False
    if marker.edge or distance is None or distance<PRIORITY_FLIGHT_MIN:
        return False
    return True


def _frame(t):
    t.executor.check_enabled()
    f=t.next_frame()
    if (f is None or f.ndim!=3 or f.shape[2] not in (3,4)
            or f.shape[0]<720 or abs(f.shape[1]/f.shape[0]-16/9)>.015):
        raise Paused('请使用 16:9 游戏画面（云鸣潮或本地 PC 客户端全屏/无边框窗口），最低 1280×720')
    request=getattr(t,'_guide_request',None)
    if request is not None and request.is_set() and see.hud(f) and not see.confirm(t,f):
        raise GuideRequested()
    return f


def _race_guide(t,f):
    """Recognize the first-visit guide, never the race start or reward UI."""
    if see._white(f,(.026,.321,.066,.393))<.075 or see.hud(f) or see.confirm(t,f):
        return
    title=see.text(t,f,(.018,.28,.47,.40),target_height=1440)
    if '雨幕竞速' not in title:
        return
    footer=(.26,.88,.74,.97)
    if ('最后一页后可关闭' in see.text(t,f,footer)
            and see._white(f,(.71,.79,.784,.826))>.15):
        return '翻页',.758,.806
    for label in see.boxes(t,f,footer,target_height=1440):
        if see.clean(label.name) in ('确定','确认','关闭','点击空白处关闭'):
            return '关闭',label.center()[0]/f.shape[1],label.center()[1]/f.shape[0]


def shot(t):
    f=_frame(t)
    cfg=getattr(t,'config',None) or {}
    # 「指定寻路对象」只寻路的流程同样要能自动关掉说明弹窗 / 教学页。
    if (not getattr(t,'_track_profile',False)
            or (cfg.get('运行模式')!='自动推进' and not nav_target(t))
            or getattr(t,'_guide_request',None) and t._guide_request.is_set()):
        return f
    for _ in range(4):
        action,stage=_guide_action(t,f)
        if not action:
            break
        t.sleep(.19)
        f=_frame(t)
        second,_=_guide_action(t,f)
        if not second or action[0]!=second[0] or dist(action[1:],second[1:])>.013:
            break
        t.info_set('阶段',stage+' · '+action[0])
        t.executor.check_enabled()
        t.click(*second[1:],down_time=.1,after_sleep=.82)
        f=_frame(t)
        if action[0]=='关闭':
            break
    return f


def _guide_action(t,f):
    """First-visit guides: the race tutorial or a notice dialog with a bottom 确认."""
    action=_race_guide(t,f)
    if action:
        return action,'雨幕竞速教学'
    point=see.notice(t,f)
    if point:
        h,w=f.shape[:2]
        return ('确认',point[0]/w,point[1]/h),'说明弹窗'
    return None,''


def _miss(t,reason):
    for _ in range(2):
        f=shot(t)
        if not see.hud(f) or see.confirm(t,f) or see.dialogue_icons(f):
            raise Paused(f'{reason}，当前不在可操作的大世界')
        t.sleep(.15)
    raise NavigationMiss(reason)


def restore_focus(t):
    fix=getattr(t.executor.interaction,'restore_game_input',None)
    if not fix:
        return
    fix()
    f=shot(t)
    if see.hud(f) and not see.confirm(t,f) and not see.dialogue_icons(f):
        t.info_set('阶段','大世界按键未响应 · 重新聚焦游戏窗口')
        if see.prompt(t,f):
            # A result can leave the focus outside the stream even though
            # the F hint has returned. Keep the pointer off the prompt.
            try:
                t.send_key_down('alt')
                t.sleep(.18)
                f=shot(t)
                if see.hud(f) and not see.confirm(t,f) and see.prompt(t,f):
                    t.click(.5,.47,down_time=.065,after_sleep=.18)
            finally:
                t.executor.interaction.send_key_up('alt')
            t.sleep(.54)
        else:
            t.click(.5,.47,down_time=.065,after_sleep=.72)


def turn(t, dx, dy):
    # Alt temporarily gives the cursor to the UI. Recenter it before sending
    # relative camera movements so the pointer never reaches the Chrome edge.
    io=t.executor.interaction
    t.executor.check_enabled()
    try:
        t.send_key_down('alt')
        t.sleep(.18)
        io.move(t.width//2,t.height//2)
        t.sleep(.12)
    finally:
        io.send_key_up('alt')
    t.sleep(.18)
    steps=max(1,ceil(max(abs(dx),abs(dy))/45))
    for i in range(1,steps+1):
        t.executor.check_enabled()
        io.move(round(t.width/2+dx*i/steps),round(t.height/2+dy*i/steps))
    t.sleep(.39)


def walk(t, keys, seconds, jump=False):
    io=t.executor.interaction
    # Install every release before the corresponding press. A cancelled press
    # or one failed release must not prevent releasing the other movement keys.
    with ExitStack() as held:
        for key in keys:
            t.executor.check_enabled()
            held.callback(io.send_key_up,key)
            t.send_key_down(key)
        if jump:
            t.sleep(.12)
            try:
                t.send_key_down('space')
                t.sleep(.1)
            finally:
                io.send_key_up('space')
        t.sleep(seconds)
    t.sleep(.32)


def activity_icon(t,f):
    if '终端' not in see.text(t,f,(.04,.019,.172,.1)):
        return None
    labels=see.boxes(t,f,(.352,.229,.657,.36),target_height=1250)
    hits=[b for b in labels if see.clean(b.name)=='活动']
    if len(hits)==1:
        x,y=hits[0].center()
        if .37<x/t.width<.63 and .245<y/t.height<.344:
            return x/t.width,y/t.height-.10
    return None


def terminal(t,f):
    return bool(activity_icon(t,f))


def speaker_name(t,f):
    name=match_name(see.text(t,f,(.30,.706,.70,.808)))
    if name:
        return name
    # Some opponents have an unnamed narrator in place of a nameplate.
    # Only accept a full event roster name at the start of the narration.
    from .rivals import ROSTER
    text=see.text(t,f,(.16,.809,.84,.907))
    if text.startswith('这个无法者看起来对你') and '命运博弈的游戏盘' in text:
        return '灰脚'
    names=[r for r in ROSTER if text.startswith(see.clean(r)) and len(text)>len(r)+3]
    return names[0] if len(names)==1 else None


def station_dialogue(t,f):
    # This exact post-ambush dialogue can still be open on a cloud reconnect.
    if not see.dialogue_icons(f) or see.text(t,f,(.27,.695,.75,.816),target_height=1440)!='兰德里':
        return False
    line=see.text(t,f,(.16,.806,.85,.897),target_height=1440)
    return '这下有救了' in line and '无法者打跑了' in line


def converse(t, name, after=False):
    end=time.monotonic()+(65 if after else 35)
    last_skip=0
    world_since=None
    known=False
    retry_at=time.monotonic()+2.2
    taps=0
    while time.monotonic()<end:
        f=shot(t)
        popup=see.confirm(t,f)
        if popup:
            if popup!='skip' or not last_skip or time.monotonic()-last_skip>=5:
                raise Paused('对话中出现非预期确认框，未点击')
            if see.once(t,f) and see.confirm(t,shot(t))!='skip':
                raise Paused('勾选后对话提示发生变化')
            t.click(.655,.629,down_time=.08,after_sleep=.65)
            last_skip=0
            continue
        if after and see.read_map(t,f):
            return
        if after and (see.hud(f) or terminal(t,f)):
            # The HUD may flash once before the NPC's closing dialogue.
            if world_since is None:
                world_since=time.monotonic()
            if time.monotonic()-world_since>=2.25:
                return
            t.sleep(.34)
            continue
        world_since=None
        if '挑战详情' in see.text(t,f,(.005,.02,.22,.105)):
            return
        if (not after and name and not known and not last_skip and taps<2
                and time.monotonic()>=retry_at and see.hud(f)
                and see.near_target(t,f,name,None)):
            # An F press can be swallowed just after the result animation.
            # Only retry at a positively identified table, never in a dialog.
            if taps:
                restore_focus(t)
            t.sleep(.22)
            check=shot(t)
            if (see.hud(check) and not see.confirm(t,check)
                    and see.near_target(t,check,name,None)
                    and any(n==name for n,_,_ in see._tags(t,check,at_table=True))):
                taps+=1
                t.info_set('阶段',f'{name} · 仍在同一牌桌，重新交互 {taps}/2')
                t.send_key('f',down_time=.18,after_sleep=.72)
                retry_at=time.monotonic()+2.4
                continue
        skip=None
        if getattr(t.executor,'feature_set',None) and not see.hud(f):
            from src.task.SkipBaseTask import SkipBaseTask
            skip=SkipBaseTask.find_skip(t)
        if skip or see.dialogue_icons(f):
            speaker=speaker_name(t,f)
            if name=='兰德里' and station_dialogue(t,f):
                speaker=name
                if (last_skip and time.monotonic()-last_skip>2 and taps<2 and
                        any(b.name.strip().upper()=='F' and .59<b.center()[0]/t.width<.62
                            and .625<b.center()[1]/t.height<.664
                            for b in see.boxes(t,f,(.57,.32,.943,.734),target_height=1440))):
                    taps+=1
                    t.info_set('阶段','加油站 · 继续兰德里的救援对白')
                    t.click(.69,.645,down_time=.1,after_sleep=.92)
                    last_skip=0
                    continue
            if speaker and name and speaker!=name:
                raise Paused(f'对话对象是{speaker}，与目标{name}不同')
            if speaker or (name and not after and
                    '命运博弈' in see.text(t,f,(.16,.805,.84,.915))):
                known=True
            if known and time.monotonic()-last_skip>2:
                if skip:
                    t.info_set('对话',f'OK-WW 跳过 {name}')
                    t.click(*skip.center(),down_time=.08,after_sleep=.34)
                else:
                    if name=='兰德里':
                        t.info_set('阶段','加油站 · 跳过兰德里的救援对白')
                    t.click(.054,.06,down_time=.09,after_sleep=.55)
                last_skip=time.monotonic()
                continue
        t.sleep(.32)
    if after:
        raise Paused('对局结束后尚未回到大世界')
    raise Paused('未进入挑战详情，已停止。可在挑战详情直接重新运行')


class _QuestMotion:
    """Bridge the existing OK-WW quest helpers to short, released cloud inputs."""
    _last_nav_thumb=None
    _last_unstuck_step=0

    def __init__(self,t):
        self.t=t
        self.io=t.executor.interaction
        self.frame=None
        self._held=set()
        self._right=False
        self._threat=None

    def __getattr__(self,name):
        return getattr(self.t,name)

    def jump(self,after_sleep):
        self.t.send_key('space',down_time=.10,after_sleep=after_sleep)

    def send_key_down(self,key):
        self._held.add(key)
        self.t.send_key_down(key)

    def send_key_up(self,key):
        self.io.send_key_up(key)
        self._held.discard(key)

    def mouse_down(self,key):
        self._right=True
        self.io.mouse_down(key=key)

    def mouse_up(self,key):
        self.io.mouse_up(key=key)
        self._right=False

    def middle_click(self,down_time,after_sleep):
        self.io.click(-1,-1,move=False,key='middle',down_time=down_time)
        self.t.sleep(after_sleep)

    def _stop_all_movement(self):
        with ExitStack() as release:
            for key in tuple(self._held):
                release.callback(self.send_key_up,key)
            if self._right:
                release.callback(self.mouse_up,'right')

    def unstuck(self,index,high):
        from src.task.MainQuestTask import MainQuestTask
        self._last_unstuck_step=index-1
        try:
            return MainQuestTask._try_unstuck_maneuver(
                self,(5,9,13,17)[index-1],elevation='up' if high else None)
        finally:
            self._stop_all_movement()

    def on_wall(self,f):
        # The cloud key label sits 26 px to the right of the native 1080p
        # layout. Retain OK-WW's original template and confidence threshold.
        return bool(self.t.find_one('on_the_wall',threshold=.68,frame=f,
                                    horizontal_variance=.025,vertical_variance=.018))

    def wall_run(self,keys,seconds):
        try:
            for k in keys:
                self.send_key_down(k)
            self.mouse_down('right')
            self.t.sleep(seconds)
        finally:
            self._stop_all_movement()
        self.t.sleep(.36)

    def moved(self,f):
        from src.task.MainQuestTask import MainQuestTask
        self.frame=f
        return MainQuestTask._nav_scene_moving(self)

    def obstructed(self,f):
        """Check the first enemy bar before rotating away or mounting."""
        from src.task.quest_combat import enemy_bar_x
        from .flight import mode
        if mode(f)=='pilot':
            self._threat=None
            return False
        now=time.monotonic()
        if enemy_bar_x(f) is None:
            if self._threat is not None and now-self._threat>1.5:
                self._threat=None
            return False
        repeated=self._threat is not None and now-self._threat<=1.5
        self._threat=now
        if repeated:
            return True
        self.t.sleep(.13)
        fresh=shot(self.t)
        return (see.hud(fresh) and mode(fresh)!='pilot' and not see.confirm(self.t,fresh)
                and not see.prompt(self.t,fresh) and enemy_bar_x(fresh) is not None)

    def clear_path(self,name,*,party=True):
        from src.task.quest_combat import enemy_bar_x
        from src.combat.CombatCheck import CombatCheck
        self.get_target_names=lambda: ('has_target_cloud','no_target_cloud')
        self.cloud_lock_icon_gold_ratio=lambda: CombatCheck.cloud_lock_icon_gold_ratio(self)
        if party:
            # Reuse exactly the party loader and character rotations used
            # in the station ambush. A short health bar or a solo trial can
            # evade AutoCombatTask, so only fall back on a fresh threat.
            from .station import _helpers
            combat,_=_helpers(self.t)
            for attempt in range(2):
                f=shot(self.t)
                if not see.hud(f) or see.confirm(self.t,f) or see.prompt(self.t,f):
                    return
                if (enemy_bar_x(f) is None and not combat.cloud_has_target()
                        and not combat.has_health_bar()):
                    break
                self.t.info_set('阶段',f'遇敌 · OK-WW 自动战斗 · {name}')
                combat.scene.reset()
                combat.deadline=time.monotonic()+55
                try:
                    if not combat.run():
                        break
                finally:
                    self.io.release()
                self.t.sleep(.38)
        self.t.info_set('阶段',f'复核附近敌情 · {name}')
        until=time.monotonic()+35
        last_lock=0
        attacks=0
        quiet=0
        while time.monotonic()<until:
            self.frame=f=shot(self.t)
            if not see.hud(f) or see.confirm(self.t,f) or see.prompt(self.t,f):
                quiet=0
                if see.confirm(self.t,f) or see.prompt(self.t,f):
                    return
                self.t.sleep(.30)
                continue
            locked=CombatCheck.cloud_has_target(self)
            if enemy_bar_x(f) is None and not locked:
                # The next attacker can be off screen while the previous
                # enemy fades. Check again after a brief wait and relock.
                quiet+=1
                if quiet>=4:
                    break
                if quiet==2 and attacks:
                    self.middle_click(.09,.29)
                    last_lock=time.monotonic()
                self.t.sleep(.32)
                continue
            quiet=0
            if not attacks:
                self.t.info_set('阶段',f'补充锁敌 · 清理后继续前往{name}')
            if not locked and time.monotonic()-last_lock>2:
                last_lock=time.monotonic()
                self.middle_click(.09,.29)
                continue
            if not locked:
                self.t.sleep(.25)
                continue
            if attacks%9 in (0,4):
                self.t.send_key('e' if attacks%9==0 else 'q',after_sleep=.36)
            else:
                self.io.click(-1,-1,move=False,key='left',down_time=.12)
                self.t.sleep(.14)
            attacks+=1
        else:
            _miss(self.t,f'{name} 路线仍在战斗，改为重新定位')
        self._threat=None
        self.t.info_set('阶段',f'重新识别{name}的位置')


def _dylan_far(t,f,marker,distance):
    """Only the distant beacon has a verified flight across the river."""
    from . import flight
    if (not marker or marker.edge or not distance or not 390<=distance<=410
            or flight.mode(f)!='ready' or see.prompt(t,f)):
        return False
    t.sleep(.19)
    fresh=shot(t)
    if not see.hud(fresh) or see.confirm(t,fresh) or flight.mode(fresh)!='ready' or see.prompt(t,fresh):
        return False
    again=locate_marker(fresh)
    if not again or again.edge or dist((marker.x,marker.y),(again.x,again.y))>t.width*.026:
        return False
    metres=see.metres(t,fresh,again)
    return metres is not None and 390<=metres<=410 and abs(metres-distance)<=3


def approach(t, name, *, timeout=165, from_beacon=False, stop_at_target=False):
    """Use only a verified die target or the expected gold name. No blind movement.

    stop_at_target=True 时只负责走到对象身边：交互键（挑战）出现并经两帧确认后
    原地停下返回 'arrived'，不按 F、不对话、不进挑战详情。
    """
    from . import flight,hall,station
    end=time.monotonic()+timeout
    blank=0
    last_distance=None
    unexpected_range=None
    stagnant=lost=seen=0
    best=None
    progress=time.monotonic()
    last_x=last_y=.5
    edge_count=unstuck=0
    edge_origin=None
    near_until=0.
    native=_QuestMotion(t) if getattr(t.executor,'feature_set',None) else None
    attempts=getattr(t,'_walk_attempts',{})
    attempt=attempts.get(name,0)
    t._walk_attempts=attempts
    attempts[name]=attempt+1
    flanked=False
    porch=False
    roof_y=None
    roof_exit=False
    pier_approach=pier_checked=False
    flown=missed_launch=False
    if getattr(t,'_walk_street',None)==name:
        # Already past the corner. Stay in the open lane down to the table.
        t._walk_street=False
        flown=flanked=True
    skirmishes=wall_steps=0
    below=detours=0
    wall_since=None
    wall_distance=None
    stride_origin=None
    stuck_steps=sidesteps=0
    approach_steps=0
    passed_counter=False
    passed_palm=False
    cleared_cactus=False
    close_waited=False
    reacquired=at_table=False
    guided=tried_coords=checked_table=checked_ambush=checked_entry=False
    seat_hop=False
    seat_position=None
    wall_side='a' if (attempt%2==1) != (name=='芙蕾雅') else 'd'
    while time.monotonic()<end:
        f=shot(t)
        if see.confirm(t,f):
            raise Paused('寻路中出现确认框，未执行移动或交互')
        if not see.hud(f):
            if '挑战详情' in see.text(t,f,(.008,.02,.20,.10)):
                return
            if terminal(t,f):
                t.send_key('esc',after_sleep=.8)
                continue
            blank+=1
            if blank>36:
                raise Paused('未检测到大世界画面，未发送移动键')
            t.sleep(.4)
            continue
        blank=0
        marker=locate_marker(f)
        recent=time.monotonic()<near_until
        # The party portraits can cover the seated NPC after a direct
        # landing. Keep both challenge-prompt checks and the name check
        # in the opened detail, even when the tracker has disappeared.
        if (not recent and name=='威吉老爹' and marker is None
                and see.prompt(t,f) and flight.tower_table(t,f)):
            recent=True
            near_until=time.monotonic()+3
        if see.near_target(t,f,name,marker,tracked_close=recent):
            t.sleep(.15)
            fresh=shot(t)
            if not see.confirm(t,fresh) and see.near_target(t,fresh,name,locate_marker(fresh),tracked_close=recent):
                if stop_at_target:
                    attempts.pop(name,None)
                    t._failed_climb=None
                    t.info_set('阶段',f'已到达{name} · 仅寻路，未发起挑战')
                    return 'arrived'
                t.info_set('阶段',f'与{name}交互')
                t.executor.check_enabled()
                t.send_key('f',down_time=.12,after_sleep=.58)
                attempts.pop(name,None)
                t._failed_climb=None
                return converse(t,name)
            continue
        # A combat suit can survive a transfer. Never use the character
        # rotation (in particular E) until we have seen the foot toolbar.
        if native and name=='沉默的男人' and flight._combat_suit(f):
            flight.land(t)
            if flight.mode(flight._settled(t,'ready'))!='ready':
                _miss(t,'加油站 · 未确认已下铠，暂停角色战斗')
            continue
        if native and native.obstructed(f) and not see.prompt(t,f):
            if skirmishes>=2:
                _miss(t,f'{name} 同一路段连续遇敌，改走其他路线')
            skirmishes+=1
            started=time.monotonic()
            native.clear_path(name)
            end+=time.monotonic()-started
            progress=time.monotonic()
            lost=stagnant=edge_count=0
            # Enemy lock-on can rotate the camera by half a turn.
            last_distance=best=None
            near_until=0.
            close_waited=False
            continue
        if (native and name=='沉默的男人' and from_beacon and marker and not (seen or flown)
                and flight.mode(f)=='ready' and not see.prompt(t,f)):
            # Only take the early launch at this known spawn. Waiting for
            # the first distance to appear lets the patrol catch the suit.
            here=see.ground_xy(t,f)
            if here and dist(here,station._BEACON)<=10:
                from_beacon=False
                started=time.monotonic()
                flown=station.from_plateau(t,f)
                end+=time.monotonic()-started
                progress=time.monotonic()
                continue
        if native and from_beacon and name in hall.ROOM and marker and not seen and not flown and attempt<2:
            if hall.high_start(t,f) and not see.prompt(t,f):
                # Do not dive toward an indoor die from the 142–159 m terrace.
                # The close beacons and moves between tables stay on foot.
                flown=True
                started=time.monotonic()
                flight.fly(t,name,f,attempt,hall_entry=True)
                end+=time.monotonic()-started
                progress=time.monotonic()
                guided=tried_coords=False
                continue
        if ((guided or tried_coords) and not checked_entry and native and from_beacon
                and name in hall.ROOM and not recent):
            # A walk or glide can enter the court long after the initial probe.
            # On the high spawn the first probe can be 28 m above the steps.
            # The die may stay at the screen edge with no distance readout.
            ranged=last_distance is not None and 9<=last_distance<=58
            pos=hall._point(t,f) if ranged else None
            if ((pos and pos[1]<=-2949 and pos[2]<=-569 and 12008<=pos[0]<=12052)
                    or (flown and not ranged and hall.at_steps(t,f))):
                checked_entry=True
                guided=tried_coords=False
        if (native and guided and name=='乔瓦娜' and not checked_table and marker
                and last_distance is not None and last_distance<=12 and not native.on_wall(f)):
            pos=hall._point(t,f)
            if pos and -571<=pos[2]<=-569 and dist(pos[:2],hall.TABLES[name][:2])<=12:
                checked_table=True
                guided=tried_coords=False
        if not guided and native and name in hall.ROOM and (marker or not tried_coords):
            tried_coords=True
            guided=True
            started=time.monotonic()
            if hall.guide(t,name,f):
                near_until=time.monotonic()+8
                approach_steps+=1
            elif not marker:
                # Allow another attempt if the stream supplies its marker late.
                guided=False
            end+=time.monotonic()-started
            progress=time.monotonic()
            if guided:
                continue
        if recent and not close_waited:
            close_waited=True
            t.sleep(.28)
            continue
        moving=native.moved(f) if native else True
        origin,stride_origin=stride_origin,None
        if marker is None:
            lost+=1
            if (lost<=3 and seen and not recent
                    and '到达目标附近' in see.text(t,f,(.286,.155,.712,.232))):
                t.info_set('阶段',f'{name} · 已到达附近，按名牌找桌位')
                near_until=time.monotonic()+9
                recent=True
                approach_steps+=1
            # Nearby, the game deliberately removes the tracker. Let F
            # appear before tilting the camera or taking another step.
            if recent and lost<=2:
                t.sleep(.24)
                continue
            tag=see.npc(t,f,name)
            prompted=see.prompt(t,f)
            close=recent or (last_distance is not None and last_distance<=10)
            if (not stop_at_target and native and name=='沉默的男人' and (from_beacon or flown) and not checked_ambush and lost>=2
                    and not tag and not prompted and
                    (last_distance is not None and last_distance<=35 or station.position(t,f))):
                from . import menu
                checked_ambush=True
                started=time.monotonic()
                if menu.check_ambush(t):
                    return
                end+=time.monotonic()-started
                progress=time.monotonic()
                lost=0
                continue
            # A hop over the seats can overshoot the table just as the
            # tracker vanishes. Recover on the same floor before a retransfer.
            if (native and name in hall.ROOM and close and lost>=7
                    and not checked_table and not prompted):
                checked_table=True
                if hall.guide(t,name,f,local=True):
                    lost=0
                    near_until=time.monotonic()+6
                continue
            if (name=='沉默的男人' and from_beacon and native and lost>=3 and
                    not (seen or flown or tag or prompted or close)):
                from_beacon=False
                started=time.monotonic()
                flown=station.from_plateau(t,f)
                end+=time.monotonic()-started
                lost=0
                progress=time.monotonic()
                continue
            if (pier_approach and recent and lost in (3,4) and not prompted and not tag
                    and abs(last_x-.5)<.17 and not (native and native.on_wall(f))):
                # The map pin ends beyond the chairs. From the road the F
                # prompt appeared two steps earlier, at (11463,-2916).
                xy=see.ground_xy(t,f)
                if xy and dist(xy,(11463,-2916))<=5:
                    pier_checked=True
                    t.info_set('阶段','安布罗司 · 在海边桌旁复核挑战键')
                    x0,y0=xy
                    if y0>=-2914:
                        walk(t,'s',min(.46,(y0+2916)/7))
                    elif abs(x0-11463)>=2:
                        walk(t,'d' if x0>11463 else 'a',min(.45,abs(x0-11463)/7))
                    elif y0<=-2918:
                        walk(t,'w',.22)
                    else:
                        t.sleep(.32)
                    continue
            if recent and lost==5 and approach_steps and not prompted and not tag and not pier_checked:
                t.info_set('阶段',f'{name} · 退半步复核挑战键')
                walk(t,'s',.36)
                continue
            # Near the top or bottom of the screen the game hides the metres
            # label. Only tilt the camera until we see the confirmed die again.
            if not seen and lost in (2,5,8) and not prompted and not tag:
                # A nearly white sky can erase the edge chevron. Scan vertically,
                # still requiring the full die and distance before any movement.
                pitch=(-308 if lost==2 else 508 if lost==5 else -200)
                turn(t,0,round(pitch*t.height/1080))
                continue
            if seen and not recent and lost in (2,5) and not tag and not prompted and (last_y<.34 or last_y>.63):
                pitch=-245 if last_y<.34 else 215
                turn(t,round((last_x-.5)*t.width*.60),round(pitch*t.height/1080))
                continue
            if tag is not None and (name or seen):
                # The last step may cross the route deadline just as F appears.
                # Allow one short table approach, still requiring two verified
                # prompts before interacting.
                if not at_table:
                    at_table=True
                    end=max(end,time.monotonic()+9)
                if not reacquired and lost>=6:
                    lost=1
                    reacquired=True
                x,y=tag
                t.info_set('阶段',f'已找到{name} · 靠近桌旁')
                if prompted:
                    t.sleep(.18)
                elif abs(x-.5)>.106:
                    turn(t,int((x-.5)*t.width*.53),0)
                else:
                    approach_steps+=1
                    walk(t,'w',.13 if recent else .23 if y<.40 else .17)
            elif prompted:
                # F is in range. Move the camera off the character's back,
                # not the character past the opponent.
                if lost in (3,7,10):
                    offset=(.22,-.37,.25) if name in hall.ROOM else (-.14,.17,.17)
                    turn(t,round(offset[(3,7,10).index(lost)]*t.width),0)
                else:
                    t.sleep(.2)
            elif seen and lost<=2 and abs(last_x-.5)<.085 and last_distance is not None and last_distance<=12:
                walk(t,'w',.18)
            elif (close or not seen or last_distance is None) and 6<=lost<=11:
                # Search one circle from the same spot before reopening the map.
                t.info_set('阶段',f'{name} · 原地转动视角查找金色名牌')
                turn(t,round(.33*t.width),0)
            else:
                t.sleep(.35)
            if lost>=12:
                _miss(t,f'{name} 的追踪标记已消失，未识别到挑战键')
            continue
        seen+=1
        lost=0
        distance=see.metres(t,f,marker)
        x,y=marker.x/t.width,marker.y/t.height
        below=below+1 if marker.edge and y>.66 else 0
        reversed_edge=(marker.edge and edge_count and .32<=y<=.57 and abs(y-last_y)<.055
                       and abs(x-last_x)>.50)
        last_x,last_y=x,y
        dx=x-.5
        if distance is not None and last_distance is not None and abs(distance-last_distance)>30:
            # A decorative stroke beside "25 米" can turn the very first
            # reading into 125. Never let it veto every subsequent measurement.
            if unexpected_range is None or abs(distance-unexpected_range)>8:
                unexpected_range=distance
                distance=None
            else:
                unexpected_range=last_distance=best=None
                stagnant=0
        elif distance is not None:
            unexpected_range=None
        if (distance is not None and last_distance is not None and last_distance<=10
                and distance>last_distance+4 and not marker.edge and not flown):
            # A pole beside '5米' can turn it into '15米'. A long step here
            # overshoots the NPC just as the game removes the marker.
            t.sleep(.16)
            fresh=shot(t)
            again=locate_marker(fresh) if see.hud(fresh) and not see.confirm(t,fresh) else None
            if (not again or again.edge or see.metres(t,fresh,again)!=distance
                    or see.prompt(t,fresh)):
                continue
            if abs(again.x-marker.x)>t.width*.025 or abs(again.y-marker.y)>t.height*.04:
                continue
        if distance is not None and distance<=4 and abs(dx)<.16:
            near_until=time.monotonic()+9
            approach_steps+=1
        elif distance is not None and distance>7:
            near_until=0.
            close_waited=False
        t.info_set('追踪',f'{name} · '+(f'{distance} 米' if distance is not None else '校正方向'))
        t.log_debug(f'跟随骰子 {x:.3f} {y:.3f} edge={marker.edge} d={distance}')
        if distance is not None:
            if best is None or distance < best-1:
                best=distance
                progress=time.monotonic()
                unstuck=0
            stagnant=stagnant+1 if last_distance is not None and distance>=last_distance-1 else 0
            last_distance=distance
        elapsed=time.monotonic()-progress
        palace=name=='精明的女士' and distance is not None and 32<=distance<=90
        # The darts wall is 5 m from the 67 m spawn. Launch before running
        # into it, and leave room to land in front of the bar canopy.
        darts=(name=='布兰登' and distance is not None and 60<=distance<=70)
        short=(not flown and native and darts and abs(dx)<.07 and y<.55 and flight.mode(f)!='pilot')
        # A blocked sidewalk is not a launch site. The shaded tables and
        # the short urban routes stay on foot even on the second attempt.
        freya=not flown and native and name=='芙蕾雅' and not recent
        terrace=(freya and (distance is None or 86<=distance<=98)
                 and flight.terrace_beacon(t,f))
        upper=terrace or (freya and (distance is None or distance>=145) and flight.city_beacon(t,f))
        ground=(name in ('怀亚特','马仪','塞维尼','华宴侍者','安布罗司') or name in hall.ROOM
                or name=='芙蕾雅' and not upper
                or (name=='迪伦' and not attempt and not (native and from_beacon and not flown
                    and _dylan_far(t,f,marker,distance))))
        if ground and native and not flown and flight.mode(f)=='pilot':
            flight.land(t)
            flown=True
            continue
        long_flight=(distance is not None and (distance>=115 or
                     distance>=95 and name in ('雷迪欧','乔伊斯','活泼的淘金客','憨厚的淘金客')))
        priority=priority_flight_enabled(t,name=name,marker=marker,native=native,
                                        distance=distance,flown=flown,ground=ground,
                                        hall_room=hall.ROOM)
        if short or priority or (not flown and marker and native and not ground and (upper or palace or flight.mode(f)=='pilot' or long_flight
                or (name in ('德雷斯','文崔斯') and seen>1 and marker.edge and y<.3)
                or (name=='耶格尔' and marker.edge and y>.60 and not recent))):
            flown=True
            started=time.monotonic()
            result=flight.fly(t,name,f,attempt,short_hop=distance if short else None,terrace=bool(terrace))
            if result=='unverified' and not missed_launch:
                missed_launch=True
                flown=False
                if name=='耶格尔':
                    restore_focus(t)
                t.sleep(.45)
            elif result=='unverified' and name=='耶格尔':
                _miss(t,'耶格尔 · 起飞未确认，不穿越战斗区')
            end+=time.monotonic()-started
            progress=time.monotonic()
            unexpected_range=last_distance=best=None
            lost=stagnant=edge_count=wall_steps=0
            continue
        on_wall=native and native.on_wall(f)
        if (native and name=='耶格尔' and from_beacon and distance is not None
                and 162<=distance<=247):
            xy=see.ground_xy(t,f)
            if xy and 12108<=xy[0]<=12195 and -4330<=xy[1]<=-4260:
                _miss(t,'耶格尔 · 仍在战斗区前，停止地面接近')
        if (native and name=='贝拉克' and not flanked and not on_wall and not marker.edge
                and distance is not None and 24<=distance<=31 and abs(dx)<.09
                and not see.prompt(t,f)):
            pos=hall._point(t,f)
            if pos and dist(pos,(12032,-2952,-572))<=4:
                # From the high terrace the direct bearing runs into a palm.
                # The successful detour backed up, then went right to the stairs.
                flanked=True
                t.info_set('阶段','贝拉克 · 从花坛右侧上红毯台阶')
                walk(t,'s',.35)
                free=shot(t)
                if (see.hud(free) and not see.confirm(t,free) and locate_marker(free)
                        and not see.prompt(t,free) and not native.on_wall(free)):
                    walk(t,'d',.74)
                continue
        if (name=='安布罗司' and not pier_approach and not marker.edge
                and distance is not None and 6<=distance<=22 and abs(dx)<.12):
            xy=see.ground_xy(t,f)
            if xy and 11457<=xy[0]<=11469 and -2938<=xy[1]<=-2919:
                pier_approach=True
        # The first beacon faces a stack of crates on the upper deck. The die
        # points below the railing, so walking straight at it hits the boxes.
        if (name=='艾莉盖特' and not flanked and not on_wall and not recent
                and y>.54 and abs(dx)<.07 and not see.prompt(t,f)):
            deck=(53<=last_distance<=65 if last_distance is not None else
                  from_beacon and marker.edge and below>=3 and y>.74 and not moving)
            if deck:
                flanked=True
                t.info_set('阶段','艾莉盖特 · 沿木箱右侧穿过平台')
                walk(t,'d',.62)
                clear=shot(t)
                if (see.hud(clear) and not see.confirm(t,clear) and not see.prompt(t,clear)
                        and locate_marker(clear) and not (native and native.on_wall(clear))):
                    walk(t,('w','lshift'),1.12,jump=True)
                continue
        # The booth backs in the hall stop movement without showing a
        # climb icon. At 2 m the normal quest recovery (>3 m) never fires.
        if (native and not seat_hop and name in hall.ROOM and not marker.edge
                and distance is not None and distance<=4 and abs(dx)<.09
                and stagnant>=2 and elapsed>=1.4 and not on_wall and not see.prompt(t,f)):
            here=hall._point(t,f)
            table=hall.TABLES[name]
            if here and abs(here[2]-table[2])<=1 and dist(here,table)<=4.5:
                if here==seat_position:
                    seat_hop=True
                    t.info_set('阶段',f'{name} · 桌边受阻，短跳后复核挑战键')
                    walk(t,'w',.14,jump=True)
                    t.sleep(.46)
                    near_until=time.monotonic()+7
                    progress=time.monotonic()
                    stagnant=0
                    continue
                seat_position=here
        if on_wall:
            t._failed_climb=name
        if (name=='怀亚特' and not cleared_cactus and not on_wall and not marker.edge
                and distance is not None and 18<=distance<=27 and abs(dx)<.06):
            xy=see.ground_xy(t,f)
            if xy and 11326<=xy[0]<=11329 and -3123<=xy[1]<=-3117 and not see.prompt(t,f):
                # The cactus at the corner stops wall running. Approach the
                # straight section of the railing, then reacquire the die.
                cleared_cactus=True
                t.info_set('阶段','怀亚特 · 从仙人掌右侧靠近直墙')
                walk(t,'d',min(.73,(11332-xy[0])/6.8))
                continue
        if (name=='布兰登' and not passed_counter and not marker.edge and not on_wall
                and -.115<dx<.069 and .18<y<.57 and not see.prompt(t,f)):
            # The door and the table are on opposite sides of the circular
            # counter. Walk beside the stools, without retargeting through
            # the shelves until we have cleared their far edge.
            p=see.ground_xy(t,f)
            if p and 11753<=p[0]<=11763 and -5581<=p[1]<=-5570:
                passed_counter=True
                t.info_set('阶段','布兰登 · 从圆形吧台右侧绕到牌桌')
                if p[1]<=-5579:
                    walk(t,'s',.42)
                for key,seconds in (('d',min(1.64,max(.46,(11766-p[0])/6.9))),
                                    ('w',min(1.5,(p[1]+5586)/6.9)),('w',.92)):
                    free=shot(t)
                    if (not see.hud(free) or see.confirm(t,free) or see.prompt(t,free)
                            or not locate_marker(free) or native and native.on_wall(free)):
                        break
                    here=see.ground_xy(t,free)
                    if here and key=='w':
                        if here[1]<=-5586:
                            break
                        seconds=min(seconds,(here[1]+5586)/6.9)
                    walk(t,key,seconds)
                continue
        if (name=='马仪' and not passed_palm and not on_wall and not marker.edge
                and distance is not None and 18<=distance<=31 and abs(dx)<.09):
            xy=see.ground_xy(t,f)
            if xy and 11455<=xy[0]<=11465 and -2986<=xy[1]<=-2973:
                passed_palm=True
                t.info_set('阶段','马仪 · 从树右侧绕到下坡口')
                walk(t,'d',.49)
                fresh=shot(t)
                if (see.hud(fresh) and not see.confirm(t,fresh) and locate_marker(fresh)
                        and not see.prompt(t,fresh) and not (native and native.on_wall(fresh))):
                    walk(t,'w',.93,jump=True)
                continue
        if (name=='塞维尼' and not on_wall and marker.edge
                and y>.70 and abs(dx)<.073 and not see.prompt(t,f)):
            # On the upper approach the die points down, with no metre label.
            # Follow the confirmed strip to the street side of the awning.
            # Only actual displacement buys another turn with an offscreen die.
            pos=see.ground_xy(t,f)
            if (roof_exit and roof_y is not None and pos and 11338<=pos[0]<=11351
                    and -3096<=pos[1]<=-3089):
                # Across the lip the same down arrow now points behind us.
                roof_y=None
                flanked=True
                turn(t,round((535 if dx>0 else -535)*t.width/1920),0)
                continue
            if (not roof_exit and pos and 11338<=pos[0]<=11351 and -3088<=pos[1]<=-3064
                    and (roof_y is None or pos[1]<roof_y-1)):
                roof_y=pos[1]
                edge_count=stagnant=0
                progress=time.monotonic()
                if roof_y<=-3081:
                    roof_exit=True
                    t.info_set('阶段','塞维尼 · 从雨棚外沿落到街面')
                    walk(t,'w',min(1.52,(roof_y+3091)/6.6))
                    t.sleep(.65)
                    near_until=time.monotonic()+8
                    approach_steps+=1
                else:
                    t.info_set('阶段','塞维尼 · 沿屋顶越过矮墙')
                    walk(t,'w',.88,jump=True)
                continue
        if name=='塞维尼' and not marker.edge and distance is not None and distance<=19:
            # The street beacon starts at 16 m. From the lower beacon (41 m)
            # the wall at 26–27 m is a climbable ledge, not the porch. Let
            # the normal wall runner and distance checks handle that approach.
            if on_wall:
                # A step up onto the porch briefly shows the vault icon.
                # Wait for it to clear before treating it as a climb.
                t.sleep(.48)
                next_view=shot(t)
                if (not see.hud(next_view) or see.confirm(t,next_view)
                        or not native.on_wall(next_view) or see.prompt(t,next_view)):
                    continue
                if detours>=2 and elapsed>13:
                    _miss(t,'廊下两次绕行未能靠近，返回街口换线')
                detours+=1
                t.send_key('x',down_time=.1,after_sleep=.52)
                free=shot(t)
                if (see.hud(free) and not see.confirm(t,free) and not see.prompt(t,free)
                        and not native.on_wall(free) and locate_marker(free)):
                    t.info_set('阶段','塞维尼 · 退半步从廊柱侧面上台阶')
                    walk(t,'s',.30)
                    free=shot(t)
                    if (see.hud(free) and not see.confirm(t,free) and not see.prompt(t,free)
                            and not native.on_wall(free) and locate_marker(free)):
                        walk(t,'d' if detours%2 else 'a',.42)
                        flanked,porch=True,False
                continue
            if elapsed>13 and not recent:
                _miss(t,'未到达廊下牌桌，返回街口换线')
            if (not flanked and distance is not None and 13<=distance<=19
                    and not marker.edge and abs(dx)<.057 and .18<y<.62):
                flanked=True
                t.info_set('阶段','塞维尼 · 从车右侧沿台阶绕过廊柱')
                walk(t,'d',max(.37,min(.86,.55+dx*3.5)))
                for sec in (min(1.15,(distance-5)/8),.42):
                    check=shot(t)
                    if (not see.hud(check) or see.confirm(t,check) or see.prompt(t,check)
                            or not locate_marker(check) or native and native.on_wall(check)):
                        break
                    walk(t,'w',sec)
                continue
            if (flanked and not porch and distance is not None and 4<=distance<=13
                    and not marker.edge and abs(dx)<.085 and .16<y<.62 and not see.prompt(t,f)):
                # The lamp posts occupy x=11342–43 and the car/column x=11347–48.
                # Line up with the gap BEFORE crossing the front of the car.
                pos=see.ground_xy(t,f)
                if pos and 11340<=pos[0]<=11351 and -3094<=pos[1]<=-3083:
                    x0,y0=pos
                    if x0<=11343 or x0>=11347:
                        side='a' if x0<=11343 else 'd'
                        t.info_set('阶段',f'塞维尼 · 向{"左" if side=="a" else "右"}对准柱间通道')
                        if y0>=-3087:
                            walk(t,'s',.30)
                            free=shot(t)
                            if (not see.hud(free) or see.confirm(t,free) or see.prompt(t,free)
                                    or not locate_marker(free) or native and native.on_wall(free)):
                                continue
                        walk(t,side,min(.62,max(.18,(abs(x0-11345)-.48)/6.6)))
                        continue
                    if y0>=-3089:
                        porch=True
                        t.info_set('阶段','塞维尼 · 从柱间跨上台阶')
                        walk(t,'w',.38 if y0<=-3087 else .21,jump=True)
                        t.sleep(.46)
                        continue
        if not on_wall:
            wall_since=wall_distance=None
        elif (wall_since is None or distance is not None and
                (wall_distance is None or distance<wall_distance-1)):
            wall_since=time.monotonic()
            wall_distance=last_distance
        # An animated climb alone does not prove progress. Give an uphill
        # marker more time but leave a facade as soon as the table is below.
        underfoot=below>=2 or (y>.67 and last_distance is not None and last_distance<=18)
        stalled=on_wall and time.monotonic()-wall_since>=(8 if y<.34 else 4.5)
        if on_wall and (underfoot or stalled) and not see.prompt(t,f):
            side=('a' if name=='灰脚' or dx<0 else 'd')
            if detours:
                side='d' if side=='a' else 'a'
            detours+=1
            reason='目标在下方' if underfoot else '攀爬未缩短距离'
            t.info_set('阶段',f'{name} · {reason}，脱墙绕行')
            t.send_key('x',down_time=.12,after_sleep=.36)
            if detours>2:
                _miss(t,f'{name} 两次绕行仍受阻，重新传送')
            free=shot(t)
            if see.hud(free) and not see.confirm(t,free) and not see.prompt(t,free):
                walk(t,'s',.72)
            free=shot(t)
            if (see.hud(free) and not see.confirm(t,free) and
                    not see.prompt(t,free) and not native.on_wall(free) and locate_marker(free)):
                if last_distance and last_distance<=10:
                    walk(t,side,.76)
                else:
                    walk(t,(side,'lshift'),1.35)
            wall_steps=below=0
            wall_since=wall_distance=None
            continue
        if (on_wall and name in hall.ROOM and last_distance is not None
                and last_distance<=6 and not see.prompt(t,f)):
            # A chair or a divider can show the same icon as a cliff. One
            # long wall run here crosses the whole seating bay.
            wall_steps+=1
            if wall_steps<=2:
                t.info_set('阶段',f'{name} · 短步跨过桌旁障碍')
                native.wall_run('w',.24 if last_distance<=3 else .45)
            else:
                t.send_key('x',down_time=.10,after_sleep=.38)
                wall_steps=0
            continue
        if on_wall and last_distance and last_distance<=6 and wall_steps<2 and y<.53:
            wall_steps+=1
            t.info_set('阶段',f'{name} · 翻过近处障碍')
            native.wall_run('w',.48)
            continue
        if on_wall:
            # The camera sticks to the cliff, so turning it can spin forever.
            # Gain height first, then traverse the ledge in a consistent
            # direction instead of climbing straight back into the overhang.
            wall_steps+=1
            if wall_steps>12 or elapsed>41:
                _miss(t,f'{name} 岩壁无法通过，换方向重试')
            if wall_steps==1 or (moving and elapsed<7 and wall_steps<4):
                t.info_set('阶段',f'沿岩壁向上 · {name}')
                native.wall_run('w',1.75)
            elif wall_steps in (2,3,5,6,9):
                t.info_set('阶段',f'{name} · 沿岩壁'+('向右' if wall_side=='d' else '向左')+'横移')
                native.wall_run(wall_side,1.82 if wall_steps in (3,6) else 1.1)
            elif wall_steps in (7,10):
                t.info_set('阶段',f'{name} · 脱离反坡换路')
                t.send_key('x',down_time=.10,after_sleep=.25)
                walk(t,(wall_side,'lshift'),1.30,jump=True)
            else:
                native.wall_run(('w',wall_side),1.45)
            continue
        wall_steps=0
        if origin is not None and distance is not None and stagnant and abs(dx)<.16:
            pos=see.ground_xy(t,f)
            stuck_steps=stuck_steps+1 if pos and dist(pos,origin)<=1 else 0
            if stuck_steps>=2 and sidesteps<2 and not see.prompt(t,f):
                side=wall_side if sidesteps==0 else ('a' if wall_side=='d' else 'd')
                sidesteps+=1
                stuck_steps=0
                t.info_set('阶段',f'{name} · 两步坐标未推进，退后横移绕障')
                walk(t,'s',.35)
                free=shot(t)
                if (see.hud(free) and not see.confirm(t,free) and locate_marker(free)
                        and not see.prompt(t,free) and not native.on_wall(free)):
                    walk(t,side,.74)
                continue
        elif not stagnant:
            stuck_steps=0
        if seen>7 and elapsed>(14 if ground and distance and distance>18 else 32):
            _miss(t,f'{name} 可能位于不同高度或被障碍物挡住，已松开移动键')
        # OK-WW's MainQuestTask escalates a stall at 5/9/13/17 seconds.
        # Use that order with short cloud-safe key presses. Do not follow the
        # unrelated gold story marker or run through a disappearing target.
        if (stagnant>=2 and not marker.edge and distance is not None and distance>3
                and abs(dx)<.205 and unstuck<4 and elapsed>=(5,9,13,17)[unstuck]):
            unstuck+=1
            t.info_set('阶段',f'绕过障碍 · {name} · {unstuck}/4')
            if native:
                if unstuck==2 and not moving and last_distance>10 and not native.on_wall(f):
                    restore_focus(t)
                elif unstuck==3 and last_distance>8 and attempt:
                    # Change sides on successive failed transfers. Clear the
                    # obstacle before steering back to the die.
                    walk(t,('d' if attempt%2 else 'a','lshift'),1.35,jump=True)
                else:
                    native.unstuck(unstuck,last_distance>15 or y<.36)
            else:
                walk(t,'w' if unstuck==1 else 'sd' if unstuck==2 else 'sa',.60,jump=unstuck in (1,4))
            continue
        if marker.edge:
            edge_count+=1
            # A beacon can face almost 180 degrees away from the die. Its
            # arrow travels from the bottom around the side to the top of
            # the HUD. Allow the last turn only when it actually moved.
            if edge_count==1:
                edge_origin=(x,y)
            if edge_count>11 and (edge_count>16 or not edge_origin or y>.36
                                  or dist(edge_origin,(x,y))<.25):
                _miss(t,'目标在视野外，无法安全靠近')
            if (not flown and last_distance is None and not recent
                    and edge_count<=5 and y>.60 and abs(dx)>.04):
                # Rotate first. Looking down at a behind-the-player arrow
                # just points the camera at the ground beside the beacon.
                turn(t,round((1 if dx>0 else -1)*535*t.width/1920),0)
                continue
            pitch=180 if y>.60 else -182 if y<.32 else 0
            if abs(dx)>.078:
                # A full turn can throw a level arrow from one edge to the
                # opposite edge. Reacquire with a smaller turn before walking.
                yaw=(1 if dx>0 else -1)*(568 if abs(dx)>.20 and not reversed_edge else 235)
            else:
                yaw=round(dx*1920*.86)
            turn(t,round(yaw*t.width/1920),round(pitch*t.height/1080))
            if abs(dx)<.062 and edge_count>=3 and (y<.4 or last_distance is not None):
                f2=shot(t)
                again=locate_marker(f2)
                if (again and again.edge and see.hud(f2) and not see.confirm(t,f2)
                        and abs(again.x/t.width-.5)<.062
                        and (again.y/t.height<.4 or last_distance is not None)):
                    walk(t,'w',.40,jump=True)
            continue
        edge_count=0
        if abs(dx)>.06 or y<.175 or y>.81:
            tilt=-220 if y<.175 else 220 if y>.81 else 0
            turn(t,int(dx*t.width*.57),round(tilt*t.height/1080))
            continue
        # A repeated approach should not hit the same overhang again.
        # The ridge on the 152 m Jessica spawn opens on the right.
        if (not flanked and name=='怀亚特' and distance and 52<=distance<=58
                and not marker.edge and abs(dx)<.045 and not on_wall):
            # At the Buffalo Rock counter, diagonal sprinting can clip the
            # stool before it clears the awning. Cross the gap first.
            flanked=True
            t.info_set('阶段','怀亚特 · 从柜台左侧步行出街')
            walk(t,'a',1.12 if not attempt else 1.38)
            clear=shot(t)
            if (see.hud(clear) and not see.confirm(t,clear) and not see.prompt(t,clear)
                    and locate_marker(clear) and not (native and native.on_wall(clear))):
                walk(t,('w','lshift'),1.47,jump=True)
            continue
        if (not flanked and distance and abs(dx)<.045 and
                ((name=='杰西卡' and 101<=distance<=122)
                 or (name=='淘金客猎手' and from_beacon and 75<=distance<=86)
                 or (attempt and not ground and name!='杰西卡' and distance>54))):
            flanked=True
            side='d' if name=='杰西卡' or attempt%2 else 'a'
            t.info_set('阶段',f'{name} · '+('向右' if side=='d' else '向左')+'绕行')
            walk(t,('w',side,'lshift'),1.55,jump=True)
            continue
        if distance is not None and distance<=4 and not close_waited:
            continue
        jump=distance is not None and distance>25 and y>.55
        secs=.60 if distance is None else min(1.55,max(.15,(distance-3)/10))
        if distance is not None and distance>=32 and abs(dx)<.043 and not marker.edge:
            walk(t,('w','lshift'),secs,jump=jump)
        else:
            if name=='塞维尼' and not flanked and distance is not None and 19<distance<=31:
                # Reacquire the 13–19 m landmark before crossing the car.
                secs=min(secs,(distance-16)/7)
            if native and distance is not None and 5<=distance<=31 and secs>=.28:
                stride_origin=see.ground_xy(t,f)
                if (name=='怀亚特' and stride_origin and 11323<=stride_origin[0]<=11332
                        and -3135<=stride_origin[1]<=-3125):
                    # A full stride here can cross the upper street before
                    # the camera clears the railing, hiding the roof marker.
                    secs=min(secs,.53)
            walk(t,'w',secs,jump=jump)
    _miss(t,f'前往{name}超时')
