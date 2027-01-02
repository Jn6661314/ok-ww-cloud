"""Approach lower-level opponents through the correct cavern entrance."""
import time
from math import atan2,dist,pi,remainder
import numpy as np
import cv2

from . import sense
from .marker import locate_marker
from .travel import Paused, _miss, shot, turn, walk


def _hub(t,f,ruins=False):
    # The map scale, exploration icons and pinned user markers can all vary.
    # Match the blue round beacon near the place label, then read the detail.
    h,w=f.shape[:2]
    if not ruins:
        marks=[v for v in sense.boxes(t,f,(.075,.125,.87,.87),target_height=1296)
               if sense.clean(v.name)=='水牛岩']
        if len(marks)!=1:
            return None
        x,y=marks[0].center()
    b,g,r=cv2.split(f[:,:,:3].astype('int16'))
    mask=((b>180)&(b-r>23)&(g>127)).astype('uint8')
    size=2*round(h*.0037)+1
    closed=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((size,size),'uint8'))
    hits=[]
    for u,v,a,k,area in cv2.connectedComponentsWithStats(closed)[2][1:]:
        cx,cy=u+a//2,v+k//2
        if not (.036<a/h<.054 and .036<k/h<.054 and .85<a/k<1.17 and .55<area/(a*k)<.90):
            continue
        if ruins:
            if .082<cx/w<.49 and .19<cy/h<.69:
                hits.append((int(cx),int(cy)))
        elif .004<(x-cx)/w<.109 and .025<(cy-y)/h<.238 and .10<cx/w<.82 and cy/h<.854:
            hits.append((int(cx),int(cy)))
    return hits[0] if len(hits)==1 else None


def _map(t,f,region='布法罗南脉'):
    return (not sense.hud(f) and not sense.confirm(t,f)
            and region in sense.text(t,f,(.002,.022,.202,.14))
            and '切换地图' in sense.text(t,f,(.637,.859,.926,.975)))


def _palace(t,f):
    """Small beacon east of 旧伊甸. Always recheck its name before fast travel."""
    h,w=f.shape[:2]
    places=[b for b in sense.boxes(t,f,(.10,.15,.85,.82),target_height=1440)
            if '旧伊甸' in sense.clean(b.name)]
    if len(places)!=1:
        return None
    x,y=places[0].center()
    b,g,r=cv2.split(f[:,:,:3].astype('int16'))
    mask=((b>186)&(b-r>45)&(g>131)&(g-r>27)).astype('uint8')
    size=round(.006*h)|1
    joined=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((size,size),'uint8'))
    points=[]
    for u,v,a,k,area in cv2.connectedComponentsWithStats(joined)[2][1:]:
        cx,cy=int(u+a//2),int(v+k//2)
        if (.012<a/h<.043 and .026<k/h<.067 and .27<a/k<.93 and
                .012<(cx-x)/w<.134 and abs(cy-y)/h<.05):
            points.append((cx,cy))
    return points[0] if len(points)==1 else None


def beacon(t,ruins=False,*,palace=False):
    from .menu import button
    region,place=('荒弃平原','战争遗址') if ruins else ('布法罗南脉','水牛岩')
    if palace:
        region,place='沉落海','卡文迪什公馆'
    beacon_type='小型信标' if palace else '中枢信标'
    f=shot(t)
    if not sense.hud(f) or not locate_marker(f) or sense.confirm(t,f):
        raise Paused('未核实洞窟追踪标记')
    t.info_set('阶段','从卡文迪什公馆露台飞越中庭' if palace else
               '从战争遗址西侧进入弃梦隧道' if ruins else '从水牛岩南侧进入穹泉山')
    io=t.executor.interaction
    # The first healthy HUD can appear several seconds before the teleport
    # releases input. Reopen only while the same tracked overworld is visible.
    for attempt in range(3):
        if attempt:
            t.info_set('阶段',f'等待传送结束 · 再次打开地图 {attempt}/2')
            if attempt==2:
                from .travel import restore_focus
                restore_focus(t)
            f=shot(t)
            if not sense.hud(f) or sense.confirm(t,f) or not locate_marker(f):
                break
        t.send_key('m',down_time=.14,after_sleep=1.18)
        f=shot(t)
        if not sense.hud(f):
            break
        t.sleep(.8)
        f=shot(t)
        if not sense.hud(f) or not locate_marker(f) or sense.confirm(t,f):
            break
    else:
        _miss(t,'传送后地图按键未响应，重新确认落点')
    for count in range(4):
        for _ in range(6):
            f=shot(t)
            if _map(t,f,region):
                break
            if sense.confirm(t,f):
                raise Paused('打开地图后出现其他确认，未继续')
            t.sleep(.45)
        else:
            if sense.hud(f):
                _miss(t,'地图未就绪，重新确认落点')
            if ('切换地图' in sense.text(t,f,(.637,.859,.926,.975)) and
                    '切换地图' in sense.text(t,shot(t),(.637,.859,.926,.975))):
                t.send_key('esc',after_sleep=1.2)
                _miss(t,'未核实所选区域，返回后重新定位')
            raise Paused(f'未能核实{region}地图')
        hub=_palace(t,f) if palace else _hub(t,f,ruins)
        if hub:
            break
        if count==3 or ruins or palace:
            t.send_key('esc',after_sleep=1.1)
            _miss(t,f'未找到{place}{beacon_type}')
        # Pan south without modifying the player's zoom or map markers.
        try:
            io.mouse_down(round(.645*t.width),round(.766*t.height))
            t.sleep(.12)
            for i in range(1,25):
                io.move(round(.645*t.width),round((.766-i*.40/24)*t.height))
            t.sleep(.39)
        finally:
            io.mouse_up()
        t.sleep(.74)
    io.move(*hub)
    t.sleep(.30)
    t.click(*hub,down_time=.11,after_sleep=.93)
    for _ in range(2):
        f=shot(t)
        go=button(t,f,(.672,.872,.988,.974),'快速旅行')
        if (sense.text(t,f,(.671,.012,.922,.112))!=beacon_type
                or place not in sense.text(t,f,(.67,.116,.989,.182))
                or not go or sense.confirm(t,f)):
            raise Paused(f'未核实{place}{beacon_type}，未传送')
        t.sleep(.16)
    t.click(*go.center(),down_time=.12,after_sleep=2.05)
    until=time.monotonic()+55
    while time.monotonic()<until:
        f=shot(t)
        if sense.confirm(t,f):
            raise Paused(f'{place}传送出现额外确认')
        if sense.hud(f) and locate_marker(f):
            t.sleep(.81)
            return shot(t)
        t.sleep(.4)
    raise Paused(f'{place}传送后未核实追踪标记')


def _side_door(t,name):
    """Leave via the planter and road seen on the previous Buffalo Rock run."""
    t.info_set('阶段',f'{name} · 从酒吧侧门绕到街口')
    keys=('w','wd','d','sd','s','sa','a','wa')
    way=[(11416,-3030),(11433,-3036),(11443,-3025)]
    previous=bearing=None
    key=5 # Transfer normally faces the counter. The exit is behind-left.
    stalls=0
    street_hits=steps=blind=0
    lamp=refocused=False
    # Give the sunlit exit a separate reading budget. A missing coordinate
    # is neither a failed movement nor permission to keep moving.
    for _ in range(44 if name=='马仪' else 24):
        f=shot(t)
        if not sense.hud(f) or sense.confirm(t,f) or sense.dialogue_icons(f):
            raise Paused('离开酒吧时画面发生变化')
        xy=sense.ground_xy(t,f)
        if name=='马仪' and previous:
            # The sunlit street washes out the HUD coordinates. Past the
            # planter the tracked die sweeps from the left to the right.
            # Neither the spawn position nor a right-facing arrow alone
            # is enough to release the guide.
            marker=locate_marker(f)
            x0,y0=previous
            past_planter=11414<=x0<=11437 and -3045<=y0<=-3029
            road=xy and dist(previous,xy)<=17 and 11422<=xy[0]<=11439 and -3045<=xy[1]<=-3032
            right=marker and .71<marker.x/t.width<.86 and .43<marker.y/t.height<.67
            street_hits=street_hits+1 if past_planter and right else 0
            if marker and ((past_planter and road) or street_hits>=2):
                t.info_set('阶段','马仪 · 已绕过花坛，沿街步行接近')
                t._walk_street=name
                return
        if not xy or (previous and dist(previous,xy)>17):
            blind+=1
            if name=='马仪' and blind in (3,7,11) and locate_marker(f) and not sense.prompt(t,f):
                turn(t,0,round((155 if blind==3 else -275 if blind==7 else 120)*t.height/1080))
            t.sleep(.21)
            continue
        blind=0
        x,y=xy
        if not (11393<=x<=11456 and -3053<=y<=-3009) or not locate_marker(f):
            break
        # The lower fork reaches the road just west of the original
        # waypoint. Continuing into the bushes can hide the tracking die.
        if (x>=11438 and y>=-3031) or (name in ('马仪','安布罗司') and dist(xy,way[-1])<=7):
            t.info_set('阶段','已到街口 · 步行接续追踪')
            t._walk_street=name
            return
        if previous:
            moved=dist(previous,xy)
            stalls=stalls+1 if moved<1.8 else 0
            if name=='马仪' and stalls==2 and not refocused:
                # Inactive stream after Alt: focusing the canvas alone can
                # leave movement suspended. Recheck the HUD before retrying.
                from .travel import restore_focus
                refocused=True
                restore_focus(t)
                stalls=0
                continue
            if name=='安布罗司' and stalls==2:
                focus=getattr(t.executor.interaction,'restore_game_input',None)
                if focus:
                    focus()
            if stalls>=3:
                break
            # Same eight directions as the indoor table guide. Reconstruct
            # the bearing from actual travel, ignoring short collision slides.
            if moved>=2.5:
                measured=atan2(y-previous[1],x-previous[0])-key*pi/4
                if bearing is None or abs(remainder(measured-bearing,2*pi))<.68:
                    bearing=measured
        if steps>=15:
            break
        steps+=1
        if (name=='马仪' and previous and not lamp and 11408<=x<=11414 and -3033<=y<=-3026
                and not sense.prompt(t,f)):
            # At the left-pointing tracking arrow, diagonal movement meets
            # the post at (11412,-3031). Cross the low planter sideways.
            marker=locate_marker(f)
            if marker and marker.edge and marker.x/t.width<.27:
                lamp=True
                previous,key=xy,6
                t.info_set('阶段','马仪 · 横跳越过花坛，避开街灯')
                walk(t,'a',1.16,jump=True)
                continue
        while len(way)>1 and (dist(way[0],xy)<4 or x>=way[0][0]+1):
            way.pop(0)
        target=way[0]
        if bearing is not None:
            key=round((atan2(target[1]-y,target[0]-x)-bearing)*4/pi)%8
        if stalls==2:
            key=(key+(1 if y<-3030 else -1))%8
        seconds=min(1.43 if previous else 1.1,max(.29,dist(target,xy)/7.5))
        previous=xy
        t.info_set('寻路',f'酒吧侧门 {xy} → {target} · {keys[key]}')
        walk(t,keys[key],seconds,jump=stalls==1 or 11407<=x<=11413)
    _miss(t,'酒吧出口未确认，重新核对方位')


def outside_bar(t,f,name='安布罗司'):
    """Verify the indoor event spawn twice before leaving via the side door."""
    def inside(frame):
        pos=sense.ground_xy(t,frame)
        return pos and abs(pos[0]-11402)<=5 and abs(pos[1]+3024)<=5
    if name in ('安布罗司','马仪'):
        # The spawn banner and suit animation obscure individual readings.
        # Confirm two observations across several frames, not two in a row.
        from .flight import _piloting, land
        hits=0
        dismounted=False
        for _ in range(8):
            if sense.confirm(t,f):
                raise Paused('酒吧落点出现确认框')
            if sense.hud(f) and locate_marker(f) and inside(f):
                hits+=1
                if hits>=2:
                    if not _piloting(t,f):
                        if sense.prompt(t,f):
                            return
                        return _side_door(t,name)
                    if not dismounted:
                        land(t)
                        dismounted=True
                        hits=0
            t.sleep(.22)
            f=shot(t)
        if hits and dismounted and _piloting(t,f):
            _miss(t,'收起载具后仍未核实步行状态')
        return
    if not inside(f):
        return
    t.sleep(.23)
    f=shot(t)
    if not inside(f):
        return
    if not locate_marker(f):
        _miss(t,'仍在酒吧，重新确认追踪标记')
    return _side_door(t,name)


def western_tunnel(t):
    """Descend between the first two buildings, before the roof over the road."""
    from .flight import _controlled,_piloting
    t.info_set('阶段','雷迪欧 · 从西口沿公路下穿')
    def read(tilt=0,*,launch=False):
        for i in range(8 if launch else 5):
            f=_controlled(t)
            m=locate_marker(f)
            if m and _piloting(t,f):
                if not m.edge:
                    d=sense.metres(t,f,m)
                    if d is not None and 0<d<320:
                        t.info_set('追踪',f'雷迪欧 · 西口 {d} 米')
                        return m.x/t.width,d
                elif launch and i in (1,4) and abs(m.x/t.width-.5)>.16:
                    # At the ruins beacon a partial initial turn leaves the
                    # die on the right edge. Pitch alone never centers it.
                    turn(t,round((.19 if m.x>t.width/2 else -.19)*t.width),0)
                elif tilt and (i==1 or launch and i==5):
                    turn(t,0,round(tilt*t.height/1080))
            t.sleep(.22)
        _miss(t,'未核实弃梦隧道航向')
    walk(t,('space',),1.2)
    turn(t,round(.46*t.width),round(.38*t.height))
    for adjustment in range(7):
        x,d=read(225,launch=True)
        if not 280<=d<=315:
            _miss(t,'战争遗址起飞点不符')
        if abs(x-.484)<.013:
            break
        if adjustment==6:
            _miss(t,'未对准战争遗址西口')
        turn(t,round((x-.484)*t.width*.55),0)
    walk(t,'w',4.1)
    if not _piloting(t,_controlled(t)):
        _miss(t,'西口飞行中断')
    walk(t,('w','ctrl'),4.45)
    x,d=read(288)
    if not (135<d<225 and .39<x<.61):
        _miss(t,'未到达楼间下穿位置')
    walk(t,('ctrl',),5.55)
    x,d=read(-210)
    if not (115<d<205 and .39<x<.61):
        _miss(t,'西口下方未检测到公路航向')
    turn(t,round((x-.48)*t.width*.54),0)
    walk(t,'w',min(4.,(d-94)/12.5))
    x,d=read(238)
    if 62<d<132 and .37<x<.63:
        walk(t,('w','ctrl'),min(4.3,(d-51)/13))


def southern_arch(t):
    from .flight import _piloting
    t.info_set('阶段','德雷斯 · 从河道上空穿过南洞口')
    walk(t,('space',),3.55)
    def read(launch=False):
        for i in range(7):
            f=shot(t)
            if sense.confirm(t,f):
                raise Paused('飞行中出现确认框')
            m=locate_marker(f)
            if (launch and m and m.edge and i in (1,4) and _piloting(t,f)
                    and m.x/t.width<.32 and .19<m.y/t.height<.65):
                turn(t,round(-.22*t.width),0)
                continue
            if m and not m.edge and _piloting(t,f):
                d=sense.metres(t,f,m)
                if d is not None and 0<d<470:
                    return m.x/t.width,d
            t.sleep(.24)
        _miss(t,'未核实南洞口航向')
    turn(t,round(-.354*t.width),0)
    x,d=read(launch=True)
    if not 390<=d<=435 or not .20<x<.57:
        _miss(t,'水牛岩起飞点不符')
    # Aim just left of the die. The desired offset grows as the arch nears.
    turn(t,round((x-.565)*t.width*.65),0)
    descending=False
    for _ in range(12):
        x,d=read()
        t.info_set('追踪',f'德雷斯 · 南洞口 {d} 米')
        if d<122:
            # Inside the blue transition volume the T icon disappears.
            # Hand the last section to normal marker steering in the cave.
            t.info_set('阶段','德雷斯 · 已穿过南洞口，继续洞内追踪')
            return
        offset=.5+21/d
        if abs(x-offset)>.022:
            turn(t,round((x-offset)*t.width*.60),0)
            continue
        if d<=251 and not descending:
            walk(t,('w','ctrl'),1.45)
            descending=True
        else:
            limit=239 if d>251 else 108
            walk(t,'w',min(7.3,max(.58,(d-limit)/12.2)))
    _miss(t,'南洞口航向反复偏离')

