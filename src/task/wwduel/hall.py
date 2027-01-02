"""Indoor approach to the ground-floor tables and the upper viewing boxes."""
from math import atan2, dist, pi, remainder
import re

from . import sense
from .marker import locate_marker
from .travel import shot, turn, walk, Paused

TABLES={'乔瓦娜':(12013,-2941,-565),'米耶尔':(12030,-2940,-570),
        '贝拉克':(12013,-2933,-570),'曼弗雷德':(12022,-2943,-570),
        '塔希娅':(12032,-2927,-570)}
ROOM=tuple(TABLES)
_TERRACE=(12123,-3043)
_FORECOURT=(12021,-2959)
_BALCONY=((12012,-2923),(12012,-2932),(12012,-2936),(12012,-2941))


def high_start(t,f):
    xy=sense.ground_xy(t,f)
    return bool(xy and dist(xy,_TERRACE)<=6)


def cross_to_steps(t,name):
    """Stay above the buttresses until directly over the open entrance court."""
    from . import flight
    t.info_set('阶段',f'{name} · 从高台升空，绕开外墙到正门')
    walk(t,('space',),2.35)
    keys=('w','wd','d','sd','s','sa','a','wa')
    previous=None
    key=idle=climbs=0
    for _ in range(24):
        f=flight._controlled(t)
        if not flight._piloting(t,f):
            return
        xy=sense.ground_xy(t,f)
        if (not xy or not 12010<=xy[0]<=12143 or not -3065<=xy[1]<=-2948
                or previous and dist(previous,xy)>48):
            t.sleep(.22)
            continue
        gap=dist(xy,_FORECOURT)
        if gap<=5:
            t.info_set('阶段',f'{name} · 已到红毯台阶外，垂直降落')
            return
        if previous is None:
            if dist(xy,_TERRACE)>8:
                return
            height=sense.coordinates(t,f)
            if height and dist(height[:2],xy)<=3 and 523<=abs(height[2])<=538:
                if climbs>=2:
                    return
                climbs+=1
                if climbs==1:
                    from .travel import restore_focus
                    restore_focus(t)
                    if not flight._piloting(t,flight._controlled(t)):
                        return
                walk(t,('space',),2.1)
                continue
            # A short probe establishes the actual heading after transfer.
            duration=.73
        elif dist(xy,previous)<2:
            idle+=1
            if idle>=3:
                return
            walk(t,('space',),1.16)
            duration=.51
        else:
            idle=0
            x,y=xy
            facing=atan2(y-previous[1],x-previous[0])-key*pi/4
            desired=atan2(_FORECOURT[1]-y,_FORECOURT[0]-x)
            key=round((desired-facing)*4/pi)%8
            duration=min(2.05,max(.22,(gap-2)/18))
        previous=xy
        t.info_set('追踪',f'{name} · 正门水平距离 {round(gap)} 米')
        walk(t,keys[key],duration)


def at_steps(t,f):
    """A dismounted character can still be falling well above the red carpet."""
    pos=_point(t,f)
    if not pos or dist(pos,(*_FORECOURT,-573))>6 or abs(pos[2]+573)>1:
        return False
    t.sleep(.22)
    fresh=shot(t)
    if not sense.hud(fresh) or sense.confirm(t,fresh):
        return False
    again=_point(t,fresh)
    return bool(again and abs(again[2]+573)<=1 and dist(again,pos)<=1.6
                and dist(again,(*_FORECOURT,-573))<=6)


def at_table(t,f,name):
    """Disambiguate overlapping nameplates only at an observed table location."""
    if name not in TABLES:
        return False
    pos=_point(t,f)
    return bool(pos and dist(pos,TABLES[name])<=2.5)


def _point(t,f):
    # Only accept the gaming hall, its stairs and the entrance court.
    # The coordinate commas and minus signs can merge into the carpet.
    if not sense.hud(f):
        return None
    reader=getattr(t.executor,'reader',None)
    if reader:
        result=reader.ocr(sense.crop(f,(.018,.973,.128,.998)),det=False,cls=False)
        if result and result[0]:
            raw,confidence=result[0][0]
            nums=re.sub(r'[^0-9]','',raw)
            if confidence>=.82 and re.fullmatch(r'1[12]\d{3}29\d\d5[67]\d2?',nums):
                xyz=(int(nums[:5]),-int(nums[5:9]),-int(nums[9:12]))
                if _inside(xyz):
                    return xyz
    xyz=sense.coordinates(t,f)
    if xyz and _inside(xyz):
        return xyz


def _inside(xyz):
    x,y,z=xyz
    return 11965<=x<=12085 and -2982<=y<=-2913 and -578<=z<=-560


def _path(pos,name):
    x,y,z=pos
    way=[]
    if y<=-2950 or (x<12010 and y<=-2936 and z<-569) or (x>=12030 and y<=-2949 and z<-570):
        # The straight line from the dartboard ends in a flower bed.
        # Walk along the front instead, turning in at the wide red stairs.
        if x>=12046:
            if y>-2963:
                way.append((x,-2966))
            elif x>=12063:
                way.append((12056,-2967))
            way.append((12036,-2965))
        if x<12010:
            if y>-2954:
                way.append((x,-2958))
            way.append((12005,-2958))
        way.extend(((12021,-2956),(12023,-2946)))
        x,y,z=12023,-2946,-570
    if name=='乔瓦娜':
        if z<=-567:
            if y< -2923:
                if x>=12027 or (x>=12022 and y<=-2944):
                    way.extend(((12030,y),(12030,-2924)))
                elif x<12018:
                    way.append((12019,y))
                way.append((12020,-2923))
            way.extend(((12022,-2918),(12010,-2918)))
        if z<=-567 or y>=-2925:
            way.append(_BALCONY[0])
        if z<=-567 or y>=-2933:
            way.append(_BALCONY[1])
        # Keep to the curtain side. The sofa at x=12015 beside the other
        # NPC can carry the next step over the rail and back to the bar.
        if z<=-567 or y>=-2935:
            way.append(_BALCONY[2])
        way.append(_BALCONY[3])
    elif name in ('米耶尔','塔希娅'):
        if x<12022:
            way.append((12019,-2946))
        if x<12028:
            way.append((12028,-2945))
        if name=='塔希娅' and y< -2931:
            if y< -2943:
                way.append((12030,-2941))
            way.append((12030,-2928))
    elif name=='曼弗雷德':
        if x>=12027:
            way.extend(((12030,-2944),(12023,-2945)))
        elif x<12018 or y>-2937:
            way.append((12019,-2941))
        way.append((12022,-2943))
    return way


def guide(t,name,f,*,local=False):
    if name not in ROOM:
        return
    pos=_point(t,f)
    if pos is None:
        t.sleep(.38)
        f=shot(t)
        pos=_point(t,f)
    if pos is None:
        return
    inside=12009<=pos[0]<=12037 and -2948<=pos[1]<=-2916 and -571<=pos[2]<=-569
    upper=name=='乔瓦娜' and 12009<=pos[0]<=12017 and -2946<=pos[1]<=-2916 and -566<=pos[2]<=-564
    if local and not (inside or upper):
        return
    if not local and not locate_marker(f):
        # The tracking die can vanish immediately after the dartboard teleport.
        # Require two consistent coordinate reads at a known start point.
        starts=((11976,-2959,-574),(12074,-2970,-565),(*_FORECOURT,-573))
        if not (inside or upper) and all(dist(pos,beacon)>6 for beacon in starts):
            return
        t.sleep(.22)
        again=_point(t,shot(t))
        if not again or dist(again,pos)>1.6:
            return
    # An adjacent table may be directly overhead. Only skip the aisle
    # on the same floor, even if the straight-line range is below 8 m.
    close=local and abs(pos[2]-TABLES[name][2])<=1 and dist(pos,TABLES[name])<=8
    way=[] if close else _path(pos,name)
    if local and (not way or dist(way[-1],TABLES[name][:2])>1):
        way.append(TABLES[name][:2])
    if not way:
        return
    t.info_set('阶段',f'{name} · 绕过吧台走西侧楼梯' if name=='乔瓦娜'
               else f'{name} · 沿大厅通道靠近牌桌')
    keys=('w','wd','d','sd','s','sa','a','wa')
    bearing=None
    previous=None
    last_key=stalls=0
    resets=stairs=0
    anomalies=0
    for _ in range(36):
        f=shot(t)
        if not sense.hud(f) or sense.confirm(t,f):
            raise Paused('大厅画面已切换，停止移动')
        pos=_point(t,f)
        if pos is None:
            t.sleep(.3)
            f=shot(t)
            pos=_point(t,f)
            if not sense.hud(f) or sense.confirm(t,f):
                return
            if pos is None:
                if resets>=4:
                    return
                # Change the background under the translucent coordinates.
                turn(t,0,(-1 if resets%2 else 1)*150)
                resets+=1
                continue
        xy=pos[:2]
        if previous and dist(previous,xy)>16:
            # A single wrong digit can move the readout to another block.
            if anomalies>=2:
                return
            anomalies+=1
            t.sleep(.3)
            continue
        if name in TABLES and dist(pos,TABLES[name])<=2.5 and sense.prompt(t,f):
            return True
        while way and dist(way[0],xy)<=(3.1 if way[0][1]<=-2955 else 1.85):
            way.pop(0)
        if name=='乔瓦娜' and (not way or way[0] in _BALCONY) and pos[2]<=-567:
            # Losing the rail at the turn drops us five metres. Do not
            # walk the upper-floor coordinates under the balcony.
            t.sleep(.2)
            fresh=shot(t)
            if not sense.hud(fresh) or sense.confirm(t,fresh):
                return
            again=_point(t,fresh)
            if not again or again[2]>-567 or dist(pos,again)>3:
                continue
            if stairs>=2:
                return
            stairs+=1
            way=_path(again,name)
            stalls=0
            previous=None
            t.info_set('阶段','乔瓦娜 · 仍在下层，返回西侧楼梯')
            continue
        if not way:
            return bool(name in TABLES and dist(pos,TABLES[name])<=2.5)
        if previous:
            moved=dist(previous,xy)
            stalls=stalls+1 if moved<1.2 else 0
            if stalls>=3:
                return
            if moved>=1.7:
                real=atan2(xy[1]-previous[1],xy[0]-previous[0])-last_key*pi/4
                if bearing is None or moved>=4 or abs(remainder(real-bearing,2*pi))<.63:
                    bearing=real
        target=way[0]
        desired=atan2(target[1]-xy[1],target[0]-xy[0])
        key=round((desired-bearing)*4/pi)%8 if bearing is not None else (0,4,2)[stalls]
        seconds=min(1.8 if bearing is not None else .6,max(.31,dist(target,xy)/4.95))
        if name=='乔瓦娜' and target in _BALCONY:
            seconds=min(seconds,.72)
        previous,last_key=xy,key
        t.info_set('大厅',f'{pos} → {target} · {keys[key]}')
        near_seat=(name=='乔瓦娜' and abs(pos[2]-TABLES[name][2])<=1 and dist(pos,TABLES[name])<=5)
        hop=stalls==1 and (pos[2]<-567 or xy[1]<=-2956 or near_seat)
        walk(t,keys[key],min(seconds,.18) if hop and near_seat else seconds,jump=hop)

