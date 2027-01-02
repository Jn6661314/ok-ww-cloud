"""Short, marker-guided climbs on the unlocked Old Eden vehicle."""
import re
import time
from math import atan2, hypot, pi
import cv2
import numpy as np

from . import sense
from .marker import locate_marker
from .travel import Paused, shot, turn, walk, _miss, restore_focus

# White pixels in 16x16 key icons from 1080p play. No character or world images.
_SCAN=0x0000000000000000034006701c18100c10041c1c063003600000000000000000
_READY=0x00c0028002c004c000e000e00180011200220122032a02220222002204320410
_EXIT=0x80008003c002e004b009c801c001c000000000000000000000000000000000
_PILOT=0x00000038607b00f800f001b0013002a0038003c003800f006f07030000000000
_GLIDE=0x5000f003f80260047e007e00730030e01870e07090e0e0c0c0000000000
_KICK=0x380038803e00780098000800010002000a001e000000180010001000100
_BATTLE_EXIT=0x0080008000e000e010e001d800d001c200820280034000000000010001000000

_GROW=np.ones((3,3),np.uint8)
_GROWN={}


def _bits(value):
    return np.unpackbits(np.frombuffer(value.to_bytes(32,'big'),dtype=np.uint8)).reshape(16,16)


def _dilated(value):
    result=_GROWN.get(value)
    if result is None:
        result=cv2.dilate(_bits(value),_GROW)
        _GROWN[value]=result
    return result


def _shape_match(icon,template,limit):
    """Exact bit count on PC frames; tolerate one pixel of cloud-stream drift.

    The 1600x900 cloud stream re-rasterises the 16x16 key icons captured at
    1080p: a ready suit read 17-19 bits off for every threshold tried, so the
    hamming limit alone never recognised it and the run always stayed on foot.
    One pixel of slack (both directions) still rejects every other template.
    """
    if (icon^template).bit_count()<=limit:
        return True
    a=_bits(icon)
    return (int((a&(1-_dilated(template))).sum())<=1
            and int((_bits(template)&(1-cv2.dilate(a,_GROW))).sum())<=1)


def _gliding(f):
    return _shape_match(_key(f,.795),_GLIDE,10) and _shape_match(_key(f,.845),_KICK,10)


def _combat_suit(f):
    # When attacked, T becomes the combat dismount and E is a charge.
    # Require both shapes. A charge icon alone also occurs during flight.
    return _shape_match(_key(f,.795),_BATTLE_EXIT,8) and _shape_match(_key(f,.845),_KICK,9)


def _key(f,x,threshold=183):
    h,w=f.shape[:2]
    a,b,r=round(w*x),round(h*.896),round(w*.0156)
    mask=f[b-r:b+r,a-r:a+r,:3].min(axis=2)>threshold
    small=cv2.resize(mask.astype('float32'),(16,16),interpolation=cv2.INTER_AREA)
    return int.from_bytes(np.packbits(small>.47).tobytes(),'big')


def mode(f):
    if not sense.hud(f):
        return ''
    tool=_key(f,.795)
    # Between tall buildings both the T and E icons may change, even when
    # the player is hovering. Do not hand a suit over to the walking logic.
    if (_shape_match(tool,_EXIT,6) or _shape_match(_key(f,.845),_PILOT,12)
            or _gliding(f) or _combat_suit(f)):
        return 'pilot'
    # The hotbar is translucent. Pale sandstone behind T can merge with the
    # suit's white silhouette. Keep the same shape test at higher contrasts.
    if (_shape_match(tool,_READY,11) or
            any(_shape_match(_key(f,.795,v),_READY,11) for v in (200,216,224))):
        return 'ready'
    if _shape_match(tool,_SCAN,8):
        return 'scan'
    return ''


def _keys(t):
    keys=getattr(t,'duel_hotkeys',None)
    if keys is None:
        keys=t.get_global_config('Game Hotkey') if getattr(t.executor,'global_config',None) else {}
    wheel=str(keys.get('Wheel Key','tab')).lower()
    tool=str(keys.get('Tool Key','t')).lower()
    if (wheel==tool or tool=='tab' or any(len(k)!=1 or not k.isascii() or not k.isalnum()
                          for k in (wheel,tool) if k!='tab')):
        raise Paused('工具键或轮盘键不受支持，未触发工具')
    return wheel,tool


def _arc(f,hover=False):
    """The equipped tool has a white outer arc. Hover adds a separate inner arc."""
    h,w=f.shape[:2]
    angles=np.arange(8)[:,None,None]*np.pi/4+np.linspace(-.225,.225,23)
    radius=(np.arange(136,151) if hover else np.arange(156,166))[None,:,None]*(h/1080)
    x=np.rint(w/2+radius*np.cos(angles)).astype(int)
    y=np.rint(h/2+radius*np.sin(angles)).astype(int)
    white=f[y,x,:3].min(axis=3).max(axis=1)>198
    hits=np.flatnonzero(white.mean(axis=1)>.80)
    return int(hits[0]) if len(hits)==1 else None


def _point(t,slot):
    angle=slot*np.pi/4
    radius=t.height*.218
    t.executor.interaction.move(round(t.width/2+radius*np.cos(angle)),
                                round(t.height/2+radius*np.sin(angle)))


def _hover(t,current,slot):
    _point(t,slot)
    t.sleep(.33)
    panel=shot(t)
    if _arc(panel)!=current or _arc(panel,True)!=slot:
        return ''
    label=sense.text(t,panel,(.415,.388,.585,.506))
    if not label or '松开以切换' not in sense.text(t,panel,(.397,.497,.604,.617)):
        return ''
    return label


def tool(t,restore=False):
    """Use the OK-WW hold/point/release gesture without moving the desktop cursor."""
    f=shot(t)
    saved=getattr(t,'_wheel_origin',None)
    if not sense.hud(f) or sense.confirm(t,f) or _piloting(t,f):
        return False
    if restore and (not saved or mode(f)!='ready'):
        return False
    if not restore and mode(f)=='ready':
        return True
    wheel,_=_keys(t)
    io=t.executor.interaction
    selected=opened=False
    current=None
    try:
        t.send_key_down(wheel)
        t.sleep(.88)
        panel=shot(t)
        # A blurred minimap arrow and bright ground can pass hud() while
        # the wheel is open. Require the toolbar label and both arc checks.
        if '编辑' not in sense.text(t,panel,(.43,.76,.62,.884)):
            return False
        opened=True
        current=_arc(panel)
        if restore:
            slot,label,_,icon=saved
            # The vehicle has no outer arc on some clients. Recheck its
            # original wheel position as well as the equipped HUD icon.
            if current not in (None,saved[2]) or _hover(t,current,saved[2])!='载具':
                return False
        else:
            if current is None:
                return False
            prior=_hover(t,current,current)
            if not prior or (mode(f)=='scan' and prior!='感知'):
                return False
            label='载具'
            if prior==label:
                # The wheel already rests on the suit (a cloud frame can read
                # as on foot while the icon is fine): keep that slot, release
                # and let the check below confirm it really is equipped.
                slot=current
            else:
                # Default lower left first, then the rest of this character's wheel.
                hint=getattr(t,'_vehicle_slot',3)
                slot=next((n for n in dict.fromkeys((hint,3,*range(8)))
                           if n!=current and _hover(t,current,n)==label),None)
                if slot is None:
                    t.info_set('阶段','未在轮盘核实载具，改走地面')
                    return False
        if _hover(t,current,slot)!=label or (restore and _hover(t,current,slot)!=label):
            return False
        if not restore:
            t._wheel_origin=(current,prior,slot,_key(f,.795))
            t._vehicle_slot=slot
        selected=True
    finally:
        try:
            if opened and not selected:
                if current is not None:
                    _point(t,current)
                else:
                    io.move(t.width//2,t.height//2)
                t.sleep(.20)
        finally:
            io.send_key_up(wheel)
            t.sleep(.68)
    # A cloud frame can still show the wheel or previous tool after release.
    stable=0
    for _ in range(9):
        f=shot(t)
        if sense.confirm(t,f):
            return False
        state=mode(f)
        matched=(sense.hud(f) and state not in ('ready','pilot') and
                 _shape_match(_key(f,.795),icon,14)) if restore else state=='ready'
        stable=stable+1 if matched else 0
        if stable>=2:
            break
        t.sleep(.20)
    else:
        return False
    if restore:
        t._wheel_origin=None
    t.info_set('阶段',f'已核实工具 · {label}')
    return True


def hovering(t,f):
    return ('ctrl' in sense.text(t,f,(.273,.574,.383,.722),target_height=1440).lower())


def _piloting(t,f):
    return mode(f)=='pilot' or (not mode(f) and sense.hud(f) and hovering(t,f))


def _controlled(t):
    f=shot(t)
    if sense.confirm(t,f):
        raise Paused('载具切换时出现确认提示')
    if sense.hud(f):
        return f
    # Cloud buffering can briefly replace the entire HUD in mid-flight.
    # Stay on this page, release every input, then await two playable frames.
    t.executor.interaction.release()
    t.info_set('阶段','飞行画面暂时中断 · 已松键，等待原画面恢复')
    stable=0
    for _ in range(60):
        t.sleep(.45)
        f=shot(t)
        if sense.confirm(t,f):
            raise Paused('载具切换时出现确认提示')
        stable=stable+1 if sense.hud(f) else 0
        if stable==2:
            t.info_set('阶段','飞行画面已恢复 · 复核载具与方向')
            return f
    raise Paused('载具控制画面已变化')


def _settled(t,want):
    # On a cloud transfer the former icon can persist through the suit animation.
    until=time.monotonic()+4.5
    seen=0
    while time.monotonic()<until:
        f=shot(t)
        if sense.confirm(t,f):
            raise Paused('载具切换时出现确认提示')
        state=mode(f)
        seen=seen+1 if state==want else 0
        if seen>=2:
            return f
        t.sleep(.21)
    return _controlled(t)


def _mount(t,*,recover=False):
    """Retry a missed T only if the on-foot toolbar is still stable."""
    t.send_key(_keys(t)[1],down_time=.13,after_sleep=1.35)
    f=_settled(t,'pilot')
    if recover and mode(f)=='ready' and not sense.prompt(t,f):
        restore_focus(t)
        f=_settled(t,'ready')
        if mode(f)=='ready' and not sense.prompt(t,f):
            t.info_set('阶段','载具未响应 · 已确认仍在步行，原地重试')
            t.send_key(_keys(t)[1],down_time=.15,after_sleep=1.35)
            f=_settled(t,'pilot')
    return f


def land(t):
    f=_controlled(t)
    if not _piloting(t,f):
        return
    t.info_set('阶段','下降并收起隧铠')
    for attempt in range(2):
        if attempt:
            # A second T sent to an inactive cloud surface has no effect.
            # Use the same guarded in-world reactivation as F1 recovery.
            restore_focus(t)
            f=_controlled(t)
            if _piloting(t,f) and (hovering(t,f) or _gliding(f)):
                t.info_set('阶段','载具未能落地 · 后退脱离障碍再下降')
                walk(t,('s','ctrl'),1.18)
                f=_controlled(t)
        for _ in range(3):
            if not _piloting(t,f) or not (hovering(t,f) or _gliding(f)):
                break
            walk(t,('ctrl',),1.45)
            f=_controlled(t)
        if mode(f)=='pilot' and not _gliding(f) and not hovering(t,f):
            t.send_key(_keys(t)[1],down_time=.15,after_sleep=1.25)
            f=_settled(t,'ready')
        if not _piloting(t,f):
            return
    if _piloting(t,f):
        _miss(t,'未能复核载具已收起')


def _tunnel_landing(t):
    # The tunnel's blue lighting can briefly hide both suit icons. A
    # negative pilot read is not permission to jump up the scaffolding.
    seen=0
    landed=False
    for _ in range(12):
        f=_controlled(t)
        if mode(f)=='ready':
            seen+=1
            if seen==2:
                return
        else:
            seen=0
            if not landed and _piloting(t,f):
                land(t)
                landed=True
        t.sleep(.19)
    _miss(t,'雷迪欧 · 未确认已在公路下铠')


def city_beacon(t,f):
    point=sense.ground_xy(t,f)
    return bool(point and abs(point[0]-12950)<=8 and abs(point[1]+5732)<=8)


def terrace_beacon(t,f):
    # The 92 m upper beacon has open sky before the first of three walls.
    point=sense.ground_xy(t,f)
    return bool(point and abs(point[0]-12867)<=4 and abs(point[1]+5776)<=4)


def _bar_point(t,f):
    # The full OCR detector can merge the height into the clock over water.
    # On this confirmed beacon the comma can merge with the minus sign.
    reader=getattr(t.executor,'reader',None)
    if reader:
        result=reader.ocr(sense.crop(f,(.019,.971,.119,.998)),det=False,cls=False)
        if result and result[0]:
            raw,conf=result[0][0]
            m=re.fullmatch(r'\s*(128\d{2})[,，.:]?(-5[78]\d{2})[,，.:]?(\d{3})\s*',raw)
            if m and conf>=.92 and 155<=int(m[3])<=255:
                return tuple(map(int,m.groups()))
            # A fully merged separator is only accepted at the exact
            # confirmed spawn, before any horizontal translation.
            m=re.fullmatch(r'\s*128675776[,，.:](\d{3})\s*',raw)
            if m and conf>=.97 and 169<=int(m[1])<=235:
                return 12867,-5776,int(m[1])
    pos=sense.coordinates(t,f)
    if pos and 12800<=pos[0]<=12899 and -5899<=pos[1]<=-5700 and 155<=pos[2]<=255:
        return pos


_DIRECTIONS=('w','wd','d','sd','s','sa','a','wa')
_PORCH=(12830,-5847)


def _bar_passage(t,heading):
    """Follow the rail to the open passage left of the shutter, then turn in."""
    if heading is None:
        return
    previous=None
    key=stalls=blanks=0
    for _ in range(13):
        f=shot(t)
        if not sense.hud(f) or sense.confirm(t,f) or sense.prompt(t,f) or mode(f)=='pilot':
            return
        point=_bar_point(t,f)
        if not point or not (12822<=point[0]<=12843 and -5859<=point[1]<=-5835
                             and 172<=point[2]<=177):
            blanks+=1
            if blanks>=4:
                return
            t.sleep(.25)
            continue
        x,y,_=point
        # These two axes are parallel and perpendicular to the rail. The
        # left lamp is at (12828,-5853), the closed shutter to the right.
        along=x+y
        depth=x-y
        if depth>=18687 or depth<18672 or not 6970<=along<=7003:
            return
        if previous:
            dx,dy=x-previous[0],y-previous[1]
            moved=hypot(dx,dy)
            if moved>7:
                return
            stalls=stalls+1 if moved<1.2 else 0
            if stalls>=3:
                return
            if moved>=2.8:
                heading=atan2(dy,dx)-key*pi/4
        if not 6978<=along<=6984:
            # Back clear of either doorpost before traversing the frontage.
            if depth>=18680 and (along<=6977 or along>=6986):
                dx,dy=-2,2
            else:
                dx,dy=12829-x,-5848-y
            t.info_set('阶段','芙蕾雅 · 沿栏杆对准左侧通道')
        else:
            dx,dy=12835-x,-5854-y
            t.info_set('阶段','芙蕾雅 · 从灯柱和木箱之间进门')
        key=round((atan2(dy,dx)-heading)*4/pi)%8
        previous=x,y
        walk(t,_DIRECTIONS[key],max(.21,min(.50,hypot(dx,dy)/6.8)))


def _bar_porch(t):
    # Freya is INSIDE the bar, at ~174 m. The roof at 192 m and the
    # tanks at 197 m are directly above her. Approach the front walk.
    t.info_set('阶段','芙蕾雅 · 越过外墙，改从酒吧正门落地')
    walk(t,('space',),3.45)
    turn(t,0,round(.22*t.height))
    previous=heading=None
    key=climbs=idle=unreadable=0
    target=_PORCH
    for _ in range(31):
        view=_controlled(t)
        if not _piloting(t,view):
            return
        pos=_bar_point(t,view)
        if (not pos or not 12808<=pos[0]<=12885 or not -5880<=pos[1]<=-5755
                or previous and hypot(pos[0]-previous[0],pos[1]-previous[1])>57):
            # Over the bright water a stationary camera can hide the strip
            # indefinitely. Change only pitch, preserving the measured yaw.
            unreadable+=1
            if unreadable in (3,7,12):
                turn(t,0,round((-.22 if unreadable==7 else .13)*t.height))
            t.sleep(.16)
            continue
        unreadable=0
        x,y,z=pos
        if previous is None and hypot(x-12867,y+5776)>13:
            t.sleep(.17)
            continue
        if z<199:
            if climbs>=3:
                _miss(t,'芙蕾雅 · 未能越过外墙，停止向墙面前进')
            climbs+=1
            if z<=175 or climbs==2:
                restore_focus(t)
            t.info_set('阶段','芙蕾雅 · 复核高度，升到墙顶上方')
            walk(t,('space',),min(3.6,(215-z)/12.5))
            continue
        gap=hypot(x-target[0],y-target[1])
        if gap<=1.6 and 18675<=x-y<=18679:
            t.info_set('阶段','芙蕾雅 · 在正门外下降，核对楼层')
            walk(t,('ctrl',),min(4,(z-172)/12.7))
            ground=_controlled(t)
            if not _piloting(t,ground):
                return
            point=_bar_point(t,ground)
            if point and 180<=point[2]<=198 and target==_PORCH:
                # A projecting canopy caught the descent. Move out from the
                # wall rather than climbing toward the marker under the roof.
                t.info_set('阶段','芙蕾雅 · 避开雨棚，向门前外沿移位')
                target=(12829,-5846)
                continue
            land(t)
            _bar_passage(t,heading)
            return
        if previous:
            moved=hypot(x-previous[0],y-previous[1])
            if moved<1:
                idle+=1
                if idle>2:
                    _miss(t,'芙蕾雅 · 未确认水平位移')
                restore_focus(t)
            else:
                idle=0
                if heading is None or moved>=4:
                    heading=atan2(y-previous[1],x-previous[0])-key*pi/4
        if heading is None:
            m=locate_marker(view)
            if not m:
                t.sleep(.18)
                continue
            dx=m.x/t.width-.5
            if abs(dx)>.045:
                shift=(.25 if dx>0 else -.25) if m.edge and abs(dx)>.16 else dx*.56
                turn(t,round(shift*t.width),0)
                continue
            if m.edge:
                turn(t,0,round((-.16 if m.y<t.height*.5 else .14)*t.height))
                continue
            duration=2.8
        else:
            key=round((atan2(target[1]-y,target[0]-x)-heading)*4/pi)%8
            duration=min(1.65,max(.14,(gap-.45)/14))
        previous=(x,y)
        t.info_set('追踪',f'芙蕾雅 · 酒吧正门水平距离 {round(gap)} 米')
        walk(t,_DIRECTIONS[key],duration)
    _miss(t,'芙蕾雅 · 未复核正门位置，不向屋顶俯冲')


def _upper_block(t,*,terrace=False):
    if terrace:
        _bar_porch(t)
        return True
    target=(12843,-5867)
    buffer=14
    t.info_set('阶段','芙蕾雅 · 从楼下起飞，越过外墙到上层平台')
    walk(t,('space',),8.6)
    view=_controlled(t)
    if not _piloting(t,view):
        return
    pos=sense.coordinates(t,view)
    if pos and 110<=pos[2]<188:
        walk(t,('space',),min(5.5,(207-pos[2])/12.5))
    turn(t,0,round(.22*t.height))
    for _ in range(16):
        view=_controlled(t)
        m=locate_marker(view)
        if not _piloting(t,view) or not m:
            break
        pos=sense.coordinates(t,view)
        if not pos or not 12800<=pos[0]<=12965 or not -5890<=pos[1]<=-5710:
            break
        gap=hypot(pos[0]-target[0],pos[1]-target[1])
        if gap<22 or pos[2]<180:
            break
        dx=m.x/t.width-.5
        if m.edge and abs(dx)>.16:
            turn(t,round((.25 if dx>0 else -.25)*t.width),0)
        elif abs(dx)>.045:
            turn(t,round(dx*t.width*.56),0)
        elif m.edge and m.y/t.height<.38:
            turn(t,0,round(-.16*t.height))
        else:
            t.info_set('追踪',f'芙蕾雅 · 隧铠 {round(gap)} 米 · 水平距离')
            walk(t,'w',min(4.2,max(.5,(gap-buffer)/12.5)))


_TOWER_SEAT=(12033,-4104)


def _tower_position(t,f):
    """Only for the observed approach from the southern canyon."""
    reader=getattr(t.executor,'reader',None)
    if reader:
        result=reader.ocr(sense.crop(f,(.019,.971,.119,.998)),det=False,cls=False)
        if result and result[0]:
            raw,confidence=result[0][0]
            m=re.fullmatch(r'\s*(12[01]\d\d)[,，.:]?(-4[12]\d\d)[,，.:]?([23]\d\d)\s*',raw)
            if m and confidence>=.91:
                return tuple(map(int,m.groups()))
    return sense.coordinates(t,f)


def tower_table(t,f):
    pos=_tower_position(t,f)
    xy=pos[:2] if pos else sense.ground_xy(t,f)
    return bool(xy and (not pos or 271<=pos[2]<=275)
                and hypot(xy[0]-_TOWER_SEAT[0],xy[1]-_TOWER_SEAT[1])<=3)


def _tower_deck(t,f):
    # From the 274 m beacon the die points down before the parapet.
    # The old 127 m beacon approaches from the opposite side of the tower.
    origin=_tower_position(t,f)
    if not origin or not (12034<=origin[0]<=12118 and -4205<=origin[1]<=-4121
                          and 277<=origin[2]<=318):
        return False
    t.info_set('阶段','威吉老爹 · 从峡谷越过围栏，再落到塔顶座椅旁')
    if origin[2]<286:
        walk(t,('space',),.92)
    previous=origin
    key=stalls=missing=0
    heading=None
    walk(t,'w',1.07)
    for _ in range(24):
        view=_controlled(t)
        if not _piloting(t,view):
            return True
        pos=_tower_position(t,view)
        if (not pos or not 12014<=pos[0]<=12120 or not -4210<=pos[1]<=-4086
                or not 270<=pos[2]<=322 or hypot(pos[0]-previous[0],pos[1]-previous[1])>44):
            missing+=1
            if missing in (2,5,9):
                turn(t,0,round((-.25 if missing==5 else .14)*t.height))
            if missing>=12:
                return None
            t.sleep(.18)
            continue
        missing=0
        x,y,z=pos
        gap=hypot(x-_TOWER_SEAT[0],y-_TOWER_SEAT[1])
        if gap<=2.25:
            return True
        if z<282:
            walk(t,('space',),1.03)
            continue
        moved=hypot(x-previous[0],y-previous[1])
        if moved<1:
            stalls+=1
            if stalls>=3:
                return None
            restore_focus(t)
        elif moved>=4 or heading is None:
            heading=atan2(y-previous[1],x-previous[0])-key*pi/4
            stalls=0
        if heading is not None:
            key=round((atan2(_TOWER_SEAT[1]-y,_TOWER_SEAT[0]-x)-heading)*4/pi)%8
        previous=pos
        t.info_set('追踪',f'威吉老爹 · 塔顶座椅水平距离 {round(gap)} 米')
        walk(t,_DIRECTIONS[key],min(2.25 if heading is not None else .65,max(.18,(gap-.8)/13.6)))
    return None


def _tower_approach(t,f):
    """Match the clear west side of the 127 m beacon route, above the deck."""
    pos=sense.coordinates(t,f)
    if not pos or not (12028<=pos[0]<=12042 and -4070<=pos[1]<=-4056 and 285<=pos[2]<=301):
        return False
    if pos[0]>12032:
        # Descending toward the die from x=12037 runs into the tower door.
        t.info_set('阶段','威吉老爹 · 保持高度，从塔楼左侧接近')
        walk(t,'a',min(.9,(pos[0]-12030)/12.5))
    view=_controlled(t)
    here=sense.coordinates(t,view)
    dot=locate_marker(view)
    if (not _piloting(t,view) or not here or not dot or dot.edge or abs(dot.x/t.width-.5)>.135
            or not 12026<=here[0]<=12033 or abs(here[1]-pos[1])>3 or abs(here[2]-pos[2])>4):
        return pos[0]>12032
    walk(t,'w',min(2.65,(here[1]+4092)/12.5))
    return True


def fly(t,name,f,attempt,*,short_hop=None,terrace=False,hall_entry=False):
    """Prefer a clear vertical takeoff at long or obstructed spawns."""
    state=mode(f)
    mark=locate_marker(f) if name in ('灰脚','耶格尔','精明的女士','威吉老爹') else None
    distance=sense.metres(t,f,mark) if mark and not mark.edge else None
    rooftops=name=='灰脚' and distance is not None and 232<=distance<=246
    if name=='灰脚' and not rooftops:
        rooftops=city_beacon(t,f)
    ridge=(name=='耶格尔' and not short_hop and mark is not None
           and (distance is not None and 170<=distance<=258 or
                distance is None and mark.edge and mark.y/t.height>.6))
    if name=='耶格尔' and not ridge and not short_hop and mark and mark.edge:
        # A carried suit can arrive facing away from the 238 m marker.
        # The side arrow has no distance until we turn past the cliff.
        xy=sense.ground_xy(t,f)
        ridge=bool(xy and hypot(xy[0]-12118,xy[1]+4300)<=12)
    airborne=state=='pilot' and hovering(t,f)
    cliff=False
    if (name=='威吉老爹' and not airborne and distance and 148<=distance<=165
            and abs(mark.x/t.width-.5)<.09):
        origin=sense.coordinates(t,f)
        cliff=bool(origin and abs(origin[0]-11978)<=8 and abs(origin[1]+4064)<=8 and 124<=origin[2]<=144)
    hub=name in ('德雷斯','雷迪欧') and not airborne and not short_hop
    palace=name=='精明的女士' and not airborne and distance is not None and 32<=distance<=90
    try:
        if state not in ('ready','pilot'):
            if not tool(t):
                t.info_set('阶段',f'{name} · 未切到载具，改走地面')
                return 'unverified'
            state='ready'
        if hub or palace:
            from .cavern import beacon
            if state=='pilot':
                land(t)
            f=beacon(t,ruins=name=='雷迪欧',palace=palace)
            state=mode(f)
        if state=='ready':
            if mode(_controlled(t))!='ready':
                return 'unverified'
            f=_mount(t,recover=bool(terrace or ridge or hall_entry or cliff or name=='沉默的男人'))
        if not _piloting(t,f):
            t.info_set('阶段',f'{name} · 未确认骑上隧铠，改走地面')
            if ridge or terrace:
                return 'unverified'
            return
        t.info_set('阶段',f'隧铠升空 · {name}')
        if hall_entry:
            from . import hall
            hall.cross_to_steps(t,name)
            return
        if short_hop and not airborne:
            origin=sense.coordinates(t,f)
            walk(t,('space',),1.5)
            fresh=_controlled(t)
            now=sense.coordinates(t,fresh)
            if origin and now and abs(now[2]-origin[2])<4:
                t.info_set('阶段',f'{name} · 上方被挡，改走地面')
                return
            dot=locate_marker(fresh)
            if dot and _piloting(t,fresh) and abs(dot.x/t.width-.5)<.085:
                walk(t,'w',min(1.85,(short_hop-6)/12.4))
                if name=='布兰登' and 60<=short_hop<=70:
                    # Keep the last ~26 m for walking. Continuing to follow
                    # the indoor marker in flight puts us on the circular roof.
                    view=_controlled(t)
                    pos=sense.ground_xy(t,view)
                    mark=locate_marker(view)
                    if (mark and not mark.edge and abs(mark.x/t.width-.5)<.14
                            and _piloting(t,view)):
                        t.info_set('阶段','布兰登 · 在红棚前降落，步行进门')
                        if pos and 11741<=pos[0]<=11765 and -5566<=pos[1]<=-5539:
                            gap=pos[1]+5562
                        else:
                            # A missing coordinate must not bypass early
                            # landing. Cross-check against the marker range.
                            distance=sense.metres(t,view,mark)
                            gap=distance-29 if distance and 34<=distance<=51 else 0
                        if gap>1:
                            walk(t,'w',min(1.58,gap/12.4))
                    return
        elif hub and name=='雷迪欧':
            from .cavern import western_tunnel
            western_tunnel(t)
        elif hub:
            from .cavern import southern_arch
            southern_arch(t)
        elif palace:
            # The event spawn is behind the cinema wall. From the open
            # terrace, cross the atrium before descending to the balcony.
            walk(t,('space',),1.65)
            turn(t,0,round(.29*t.height))
            for leg in (2.55,2.55,1.4):
                for _ in range(5):
                    view=_controlled(t)
                    dot=locate_marker(view)
                    if not _piloting(t,view) or not dot:
                        break
                    dx=dot.x/t.width-.50
                    if abs(dx)>.037:
                        turn(t,round(dx*t.width*(.85 if dot.edge else .58)),0)
                        continue
                    walk(t,'w',leg)
                    break
                else:
                    break
                if not dot:
                    break
        elif ridge:
            # The direct descent crosses the trigger for 旧战之殇 IV.
            # Gain clearance before the first horizontal movement.
            t.info_set('阶段','耶格尔 · 先升到岩脊上方，越过战斗区')
            for _ in range(2 if airborne else 3):
                walk(t,('space',),3.35)
                view=_controlled(t)
                if not _piloting(t,view):
                    return 'unverified'
            pos=sense.coordinates(t,view)
            if (pos and abs(pos[0]-12118)<=14 and abs(pos[1]+4300)<=14
                    and 90<=pos[2]<162):
                return 'unverified'
            turn(t,0,round(.28*t.height))
            crossed=misses=0
            for _ in range(16):
                view=_controlled(t)
                dot=locate_marker(view)
                if not _piloting(t,view):
                    break
                if not dot:
                    misses+=1
                    if misses>=4:
                        break
                    turn(t,0,round(.123*t.height))
                    continue
                dx=dot.x/t.width-.5
                if abs(dx)>.052:
                    turn(t,round(dx*t.width*(.91 if dot.edge else .62)),0)
                    continue
                if dot.edge and dot.y/t.height<.5:
                    break
                walk(t,'w',2.5)
                crossed+=1
                if crossed>=5:
                    break
            if crossed<3:
                _miss(t,'耶格尔 · 未确认越过岩脊，不向战斗区步行')
        elif name=='芙蕾雅' and (terrace or city_beacon(t,f)):
            if _upper_block(t,terrace=terrace):
                return
        elif rooftops:
            # The 239 m street-level spawn faces a solid 160 m building.
            # Clear the entire block before descending into the intersection.
            t.info_set('阶段','灰脚 · 越过楼群后从路口下降')
            pos=sense.coordinates(t,_controlled(t))
            if not pos or pos[2]<207:
                climb=8.95 if not pos else max(.6,min(9.4,(218-pos[2])/12.6))
                walk(t,('space',),climb)
            turn(t,0,round(.31*t.height))
            for _ in range(5):
                view=_controlled(t)
                m=locate_marker(view)
                if not m or not _piloting(t,view):
                    break
                dx=m.x/t.width-.50
                if m.edge and abs(dx)>.16:
                    turn(t,round((.25 if dx>0 else -.25)*t.width),0)
                    continue
                if abs(dx)>.012:
                    turn(t,round(dx*t.width*.54),0)
                    continue
                d=sense.metres(t,view,m)
                if not d or not 252<=d<=295:
                    break
                for seconds in (6.0,6.0,5.35):
                    view=_controlled(t)
                    m=locate_marker(view)
                    if not m or not _piloting(t,view) or abs(m.x/t.width-.50)>.085:
                        break
                    walk(t,'w',seconds)
                else:
                    view=_controlled(t)
                    m=locate_marker(view)
                    if m and m.y/t.height>.65 and _piloting(t,view):
                        walk(t,('ctrl',),5.4)
                break
        elif cliff:
            # The low beacon faces a rock lip 8 m above the arrival point.
            # Back out over the valley before climbing toward the 267 m mesa.
            t.info_set('阶段','威吉老爹 · 后撤避开岩檐，从峡谷升空')
            walk(t,'s',1.68)
            for _ in range(3):
                view=_controlled(t)
                if not _piloting(t,view):
                    break
                xyz=sense.coordinates(t,view)
                if xyz and xyz[2]>=265:
                    break
                walk(t,('space',),min(4.3,max(.4,(273-xyz[2])/13)) if xyz else 3.75)
        elif not airborne:
            walk(t,('space',),7.6 if name=='文崔斯' else 3.8)
            if name=='文崔斯':
                # This beacon starts 96 m below the first ledge and another
                # ~45 m below the mesa. The icon disappears into the sky.
                f=_controlled(t)
                if mode(f)=='pilot':
                    walk(t,('space',),4.35)
                    turn(t,0,round(.19*t.height))
        best=None
        same=lost=0
        advanced=False
        previous=None
        outlier=None
        grounded=None
        refocused=False
        descent=None
        passed_tower=False
        blocked_drop=0
        end=time.monotonic()+105
        for i in range(38):
            if time.monotonic()>end:
                break
            f=_controlled(t)
            if not _piloting(t,f):
                f=_settled(t,'pilot')
                if not _piloting(t,f):
                    break
            m=locate_marker(f)
            if m is None:
                lost+=1
                if lost>4:
                    break
                if lost==2:
                    turn(t,0,round((268 if i>4 or name=='文崔斯' else -165)*t.height/1080))
                t.sleep(.32)
                continue
            lost=0
            dx=m.x/t.width-.5
            y=m.y/t.height
            if name=='芙蕾雅' and y>.54:
                pos=sense.coordinates(t,f)
                if pos and (pos[0]-12843)**2+(pos[1]+5867)**2<22**2 and 166<=pos[2]<=249:
                    if pos[2]<=182:
                        t.info_set('阶段','芙蕾雅 · 落在上层平台，步行靠近')
                        break
                    if descent is not None and pos[2]>=descent-2:
                        break
                    descent=pos[2]
                    walk(t,('ctrl',),min(3.4,max(.55,(pos[2]-177)/13)))
                    continue
            # Distances on the HUD are three-dimensional. At the junction
            # the table is on the street, 58 m below the overhang.
            if name=='灰脚' and y>.55:
                pos=sense.coordinates(t,f)
                if pos and (pos[0]-13153)**2+(pos[1]+5611)**2<=42**2:
                    if pos[2]<=96:
                        t.info_set('阶段','灰脚 · 已到街口，落地步行')
                        break
                    if 96<pos[2]<=250:
                        t.info_set('阶段','灰脚 · 已到路口上方，沿楼间空隙下降')
                        if descent is not None and pos[2]>=descent-2:
                            blocked_drop+=1
                        else:
                            blocked_drop=0
                        descent=pos[2]
                        if blocked_drop>=3:
                            break
                        if blocked_drop:
                            walk(t,('s' if blocked_drop==1 else 'a','ctrl'),.83)
                        else:
                            walk(t,('ctrl',),min(3.6,max(.6,(pos[2]-91)/13)))
                        continue
            dist=sense.metres(t,f,m)
            if dist is not None and previous and abs(previous-dist)>52:
                if outlier is None or abs(outlier-dist)>16:
                    outlier=dist
                    dist=None
                else:
                    outlier=previous=best=None
                    same=0
            elif dist is not None:
                outlier=None
            if dist is not None:
                t.info_set('追踪',f'{name} · 隧铠 {dist} 米')
                if (name=='威吉老爹' and not passed_tower and 43<=dist<=95
                        and not m.edge and abs(dx)<.075):
                    deck=_tower_deck(t,f)
                    if deck:
                        return
                    if deck is None:
                        passed_tower=True
                        continue
                if (name=='威吉老爹' and not passed_tower and 38<=dist<=52
                        and not m.edge and abs(dx)<.078 and .55<y<.85 and _tower_approach(t,f)):
                    passed_tower=advanced=True
                    continue
                if name=='布兰登' and dist<=46:
                    t.info_set('阶段','布兰登 · 避开屋顶，在门前落地')
                    if dist>33 and abs(dx)<.105:
                        walk(t,'w',min(1.35,(dist-30)/12.4))
                    break
                # The pump canopy is directly over the table. Land outside
                # the forecourt and finish on foot, including the ambush.
                if name=='沉默的男人' and dist<=31:
                    t.info_set('阶段','加油站 · 在顶棚前降落，从外侧步行接近')
                    break
                if name=='迪伦' and dist<=24:
                    # The table is on a narrow shoreline. The generic final
                    # lunge clears the rocks but drops the player in the sea.
                    t.info_set('阶段','迪伦 · 在岸边提前降落，沿岸步行接近')
                    break
                if name=='雷迪欧' and dist<=36:
                    t.info_set('阶段','雷迪欧 · 在脚手架前降落，沿公路步行')
                    break
                if dist<=14:
                    if name=='威吉老妈':
                        # The dock extends around the table. Flying all the
                        # way to the die passes over it and inverts the arrow.
                        t.info_set('阶段','威吉老妈 · 提前降落，沿码头步行')
                        break
                    # The die is at the edge of a mesa. A vertical descent
                    # while still 10 m away drops the pilot under the lip.
                    if 6<=dist and not m.edge and abs(dx)<.085 and y<.77:
                        t.info_set('阶段',f'{name} · 越过平台边缘再降落')
                        if y<.57:
                            walk(t,('space',),.85 if y<.40 else .44)
                            if not _piloting(t,_controlled(t)):
                                break
                        walk(t,('w',),min(.82,(dist-1)/12))
                    break
                # A camera turn alone is not evidence of a blocked flight.
                if best is None or dist<best-2:
                    same=0
                elif advanced:
                    same+=1
                advanced=False
                best=dist if best is None else min(dist,best)
                previous=dist
                if (name=='迪伦' and same>=2 and not refocused and dist>70
                        and not m.edge and abs(dx)<.064 and hovering(t,f)
                        and not sense.prompt(t,f)):
                    # Two commanded strides failed in open air. Reacquire
                    # keyboard input, then re-read the HUD before moving.
                    refocused=True
                    fix=getattr(t.executor.interaction,'restore_game_input',None)
                    if fix:
                        t.info_set('阶段','迪伦 · 空中停滞，重新聚焦并复核航向')
                        fix()
                        t.sleep(.26)
                        continue
            if same>=8:
                break
            # A ridge can leave the pilot standing above the die. The
            # out-of-frame arrow has no metres, so the distance counter
            # alone will never expire. Require two grounded observations
            # at the same position before handing off to on-foot navigation.
            if (best is not None and best<=43 and y>.68 and abs(dx)<.09
                    and not hovering(t,f)):
                xy=sense.ground_xy(t,f)
                if xy and grounded and max(abs(xy[i]-grounded[i]) for i in (0,1))<=1:
                    t.info_set('阶段',f'{name} · 隧铠已落地，步行接近下方目标')
                    break
                grounded=xy
            else:
                grounded=None
            if m.edge:
                if abs(dx)>.09:
                    yaw=(1 if dx>0 else -1)*(525 if abs(dx)>.225 else 220)
                    turn(t,round(yaw*t.width/1920),0)
                elif y<.4:
                    if i%3==1:
                        turn(t,0,round(-192*t.height/1080))
                    else:
                        walk(t,('space',) if i<4 else ('space','d' if attempt%2==0 else 'a'),1.86)
                else:
                    if i%3==0:
                        turn(t,0,round(180*t.height/1080))
                    else:
                        walk(t,('ctrl',),1.35)
                continue
            if abs(dx)>.064:
                turn(t,round(dx*t.width*.56),0)
                continue
            # At this tower a right turn leads back between the columns.
            # After a stalled forward move, take the open coastal side.
            coast=(name=='群山' and dist is not None and 45<=dist<=72 and y<.65)
            if same in (3,5) or (coast and same==1):
                if coast:
                    t.info_set('阶段','群山 · 从塔楼左侧绕到临海平台')
                side='a' if coast else ('d' if (attempt+same//2)%2 else 'a')
                walk(t,(('ctrl' if y>.62 else 'space'),side),1.85)
                same+=1
                continue
            d=dist or previous or 45
            if y<.29:
                keys=('w','space')
            elif y>.69 and not (name=='文崔斯' and d>32 or name=='灰脚' and d>91
                                or name=='安布罗司' and d>88):
                keys=('ctrl',) if d<44 or y>.75 else ('w','ctrl')
            else:
                keys=('w',)
            stop_short=19 if name=='迪伦' else 9
            walk(t,keys,min(2.3,max(.35,(d-stop_short)/14)))
            advanced=True
        if name=='雷迪欧':
            _tunnel_landing(t)
    finally:
        event=getattr(t.executor,'exit_event',None)
        request=getattr(t,'_guide_request',None)
        if not (event and event.is_set() or request and request.is_set()):
            f=shot(t)
            if _piloting(t,f) and not sense.confirm(t,f):
                land(t)
            if getattr(t,'_wheel_origin',None) and mode(shot(t))=='ready':
                if not tool(t,restore=True):
                    t.info_set('阶段','未能核实原工具已恢复，未编辑轮盘')

