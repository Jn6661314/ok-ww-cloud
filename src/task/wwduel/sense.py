"""Screen reads for the Simplified Chinese 16:9 game. All coordinates are ratios."""
import re
from dataclasses import dataclass
import numpy as np
import cv2
from .rivals import PAGES, ROSTER, match_name, clean

def close_icon(frame):
    if frame is None:
        return False
    # Four separated tapered strokes on the activity's top-right close icon.
    area=crop(frame,(.918,.018,.971,.112))
    h,w=area.shape[:2]
    components=cv2.connectedComponentsWithStats((area.min(axis=2)>118).astype('uint8'))[2][1:]
    centres=[((x+a/2)/w,(y+b/2)/h) for x,y,a,b,pixels in components
             if .11<a/w<.26 and .11<b/h<.26 and .004<pixels/(h*w)<.022]
    return all(any(abs(col-i)<.06 and abs(row-j)<.06 for col,row in centres)
               for i in (.345,.57) for j in (.33,.54))


def boxes(t, f, area, **kw):
    if f is None:
        return []
    return t.ocr(*area, frame=f, threshold=.52, **kw)

def text(t, f, area, **kw):
    return clean(''.join(b.name for b in boxes(t, f, area, **kw)))

def crop(f, area):
    h,w = f.shape[:2]
    x,y,a,b = area
    return f[round(y*h):round(b*h),round(x*w):round(a*w),:3]

def hud(f):
    """Gold player arrow in the minimap and white hotkeys, also visible in flight."""
    if f is None:
        return False
    roi = crop(f, (.048,.082,.086,.144))
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    gold = cv2.inRange(hsv,(17,95,178),(37,255,255))
    if np.mean(gold>0) < .038:
        return False
    keys = crop(f, (.745,.916,.971,.964))
    return np.mean(keys.min(axis=2)>185) > .021

def coordinates(t,f):
    """Optional in-world position from the bottom-left HUD, never the player ID."""
    if not hud(f):
        return None
    for b in boxes(t,f,(0,.951,.21,1),target_height=1440):
        m=re.match(r'\s*(\d{5})[,，]\s*(-\d{4})(?:[,，]\s*|(?=-))(-?\d{1,4})\b',b.name)
        if m and b.confidence>=.81:
            return tuple(map(int,m.groups()))
    return None


def ground_xy(t,f):
    """World coordinates for short displacement checks. Ignore height and clock."""
    if not hud(f):
        return None
    reader=getattr(t.executor,'reader',None)
    if reader:
        result=reader.ocr(crop(f,(.019,.971,.119,.998)),det=False,cls=False)
        if result and result[0]:
            raw,confidence=result[0][0]
            # In the fixed coordinate strip a compressed comma can look like
            # a period or a colon. Never infer a missing sign or digit.
            m=re.match(r'^(-?\d{4,5})[,，.:](-?\d{3,5})[,，.:]-?\d',raw.strip())
            if m and confidence>=.90:
                return int(m[1]),int(m[2])
    point=coordinates(t,f)
    return point[:2] if point else None


def metres(t, f, mark):
    if not mark or mark.edge:
        return None
    h,w = f.shape[:2]
    x,y = mark.x/w,mark.y/h
    s = text(t,f,(x-.032,y+.014,x+.032,y+.049),target_height=1560)
    m = re.search(r'(\d{1,4})[米mM]', s)
    return int(m.group(1)) if m else None

def _tags(t,f,*,at_table=False):
    """Gold name tags. A generic event label cannot identify an opponent."""
    for box in boxes(t,f,(.18,.065,.828,.702),target_height=1080):
        name=match_name(box.name)
        if not name and at_table:
            # The character can cover half of the gold nameplate. Only at
            # a verified challenge prompt, accept a unique visible end.
            part=clean(box.name)
            if len(part)>=2:
                matches=[s for s in ROSTER if s.startswith(part) or s.endswith(part)]
                if len(matches)==1:
                    name=matches[0]
        if not name:
            continue
        x,y=box.center()
        patch=f[max(0,box.y-2):box.y+box.height+2, max(0,box.x-2):box.x+box.width+2,:3]
        if not patch.size:
            continue
        b,g,r=cv2.split(patch.astype('int16'))
        if np.mean((r>146)&(r-b>35)&(g>b+16))>.04:
            yield name, x/f.shape[1], y/f.shape[0]

def npc(t,f,goal):
    positions=((x,y) for name,x,y in _tags(t,f) if name==goal)
    return min(positions,key=lambda p:abs(p[0]-.5),default=None)

def table_name(t,f):
    """Disambiguate a challenge prompt in the hall using the physical table."""
    if not prompt(t,f):
        return None
    tags={n for n,_,_ in _tags(t,f,at_table=True)}
    if len(tags)>1:
        from . import hall
        tags={name for name in tags if hall.at_table(t,f,name)}
    return tags.pop() if len(tags)==1 else None

def near_target(t,f,goal,mark,*,tracked_close=False):
    """An interaction prompt alone may refer to another activity."""
    if not goal or not prompt(t,f):
        return False
    # A jump or suit landing can leave the only visible opponent at
    # the edge of the name-tag region while F is already in range.
    visible={name for name,x,y in _tags(t,f,at_table=True)}
    if visible and visible!={goal}:
        if goal not in visible:
            return False
        from . import hall
        return hall.at_table(t,f,goal)
    distance=metres(t,f,mark)
    if distance is not None:
        return distance<=8 and abs(mark.x/f.shape[1]-.5)<.25
    if not visible and mark is None and goal=='沉默的男人':
        # The idle animation can cover the name even with the duel prompt.
        from . import station
        if station.position(t,f,at_table=True):
            return True
    return visible=={goal} or (mark is None and (tracked_close or
            '到达目标附近' in text(t,f,(.286,.155,.712,.232))))


def prompt(t,f):
    """Require the actual F challenge line rather than any nearby character."""
    if not hud(f):
        return False
    labels=boxes(t,f,(.663,.382,.869,.645),target_height=1440)
    for box in labels:
        if clean(box.name) not in ('挑战','再次挑战','发起挑战','方块对决','命运博弈','开始挑战','开始对决','再次对决','发起对决'):
            continue
        x,y=box.center()
        if not .676 < x/f.shape[1] < .801:
            continue
        ypos=y/f.shape[0]
        key=crop(f,(.631,ypos-.017,.652,ypos+.017))
        if np.mean(key.min(axis=2)>190)>.27:
            return True
    return False

def _white(f, area):
    return float(np.mean(crop(f,area).min(axis=2)>195))

SESSION_END_WORDS=('别处登录','其他设备登录','异地登录','账号已登出','连接已断开','时长不足','时长已用完')

def session_end_reason(t,f):
    """Return the matched cloud-session wording ('' when the screen is not that dialog)."""
    if min(f.shape[:2])<360 or _white(f,(.32,.428,.68,.54))<.73:
        return ''
    message = text(t,f,(.27,.395,.74,.56))
    return next((w for w in SESSION_END_WORDS if w in message),'')

def session_ended(t,f):
    return bool(session_end_reason(t,f))


def dialogue_icons(f):
    # The overworld menu icons on a sunlit sky can occupy all three boxes.
    # The minimap arrow and ability hotkeys disappear during a dialogue.
    return (all(_white(f,(x-.014,.033,x+.014,.082))>.155 for x in (.836,.886,.936))
            and not hud(f))

def notice(t,f):
    """全屏说明弹窗（如「梦路的异常物件」）：左侧深色说明文字 + 底部居中的白色「确认」按钮。

    命中时返回按钮中心坐标，否则 None。会花钱/消耗的确认框一律不碰。
    """
    if f is None or hud(f):
        return None
    area=(.40,.86,.60,.975)
    if float(np.mean(crop(f,area).min(axis=2)>190))<.08:
        return None
    hits=[b for b in boxes(t,f,area) if clean(b.name) in ('确认','继续','知道了')]
    if len(hits)!=1:
        return None
    body=text(t,f,(.0,.24,.45,.52),target_height=1440)
    if len(body)<12 or any(w in body for w in ('消耗','购买','支付','兑换','押注','瓶盖','充值')):
        return None
    return hits[0].center()


def confirm(t,f):
    panel=crop(f,(.32,.424,.68,.527))
    if float(np.mean(panel.min(axis=2)>190))<.6:
        return ''
    body=text(t,f,(.25,.397,.755,.549))
    if not re.search('确[认定]',text(t,f,(.555,.57,.767,.693))):
        return ''
    if any(word in body for word in ('消耗','购买','支付','兑换','押注','瓶盖','充值')):
        return 'blocked'
    if '快速旅行' in body and ('追踪目标' in body or '位置更接近' in body or '附近信标' in body):
        return 'travel'
    if '剧情' in body and '跳过' in body:
        return 'skip'
    return 'blocked'

def _empty_square(f,label):
    # The duel uses a faint square, unlike the world dialogue's white circle.
    # Confirm an unmarked, raised interior and two darker side margins.
    h,w=f.shape[:2]
    x,y=label.x-round(.030*h),label.center()[1]
    if not (.406<x/w<.46 and .54<y/h<.59):
        return None
    gray=cv2.cvtColor(f,cv2.COLOR_BGR2GRAY)
    r=round(h*.008)
    patch=gray[y-r:y+r,x-r:x+r]
    sides=np.hstack([gray[y-r:y+r,x-3*r:x-2*r],gray[y-r:y+r,x+2*r:x+3*r]])
    if (patch.std()<5 and sides.std()<6 and 8<patch.mean()-sides.mean()<55
            and 120<patch.mean()<235):
        return x,y


def once(t,f):
    """Only called inside a verified free travel, dialogue or empty-slot prompt."""
    if not getattr(t.executor,'feature_set',None):
        return False
    from .records import trace
    trace(t,'frame',scene='prompt',image=f)
    hits=[]
    for height in (1440,1080):
        labels=boxes(t,f,(.262,.502,.73,.637),target_height=height)
        hits=[b for b in labels if re.search('不再(提示|提醒|显示|弹出|询问)',clean(b.name))]
        if len(hits)==1:
            break
    if len(hits)!=1:
        return False
    label=hits[0]
    # Use OK-WW's empty radio template only, anchored to the actual text.
    # A checked box is never toggled off.
    hit=t.find_one('skip_dialog_check',horizontal_variance=.19,vertical_variance=.10,
                   threshold=.71,frame=f)
    position=hit.center() if hit is not None else _empty_square(f,label)
    if not position:
        t.info_set('提示','未确认空白勾选框')
        return False
    x,y=map(int,position)
    if not (.25<x/t.width<.58 and .505<y/t.height<.626
            and -.016<(label.x-x)/t.width<.046 and abs(label.center()[1]-y)<.019*t.height):
        t.info_set('提示','勾选框与提示文字未对齐')
        return False
    t.executor.check_enabled()
    t.click(x,y,down_time=.09,after_sleep=.38)
    updated=t.next_frame()
    trace(t,'frame',scene='prompt',image=updated)
    r=max(3,round(.005*t.height))
    before=f[y-r:y+r,x-r:x+r,:3]
    after=updated[y-r:y+r,x-r:x+r,:3]
    if abs(before.astype('int16')-after).mean()>12 and not _empty_square(updated,label):
        t.info_set('提示','已核对勾选状态 · '+clean(label.name))
    else:
        t.info_set('提示','点击后未核实勾选，保留下一次复核')
    return True


def title(line):
    return '命运博弈' in line or '方块对决' in line

def active_page(f):
    bright=[_white(f,(.054,y-.023,.081,y+.023)) for y in (.283+.089*i for i in range(7))]
    i=int(np.argmax(bright))
    return i+1 if bright[i]>.48 and sum(v>.38 for v in bright)==1 else 0

def row_center(i):
    return .2827+.0822*i

# Sample 24 rays across the rim of the 22 px status badge at 1080p.
_angles=np.arange(24)*np.pi/12
_rim=tuple(np.rint(13.5+np.arange(8,14)[:,None]*axis(_angles)).astype(int)
           for axis in (np.sin,np.cos))


def _empty_ring(f,x,y):
    """A sharpened ring can have as many bright pixels as the padlock."""
    area=crop(f,(x-.0075,y-.0133,x+.0075,y+.0133))
    gray=cv2.resize(cv2.cvtColor(area,cv2.COLOR_BGR2GRAY),(28,28))
    center=gray[10:18,10:18]
    if center.std()>17:
        return False
    peaks=gray[_rim].max(axis=0)
    return np.count_nonzero(peaks>np.median(center)+24)>=21


def stamp(f,row,slot=0):
    """Require a small, localised badge. Blank or ambiguous crops are not open."""
    if f is None or row not in range(8) or slot not in (0,1):
        return 'unknown'
    x=.1553+.0212*slot
    y=row_center(row)+.0141
    patch=crop(f,(x-.0058,y-.0103,x+.0058,y+.0103))
    if min(patch.shape[:2])<10:
        return 'unknown'
    b,g,r=cv2.split(patch.astype('int16'))
    green=(g>81)&(g>r+29)&(b>r+16)
    # Reject solid washes (loading, highlight, or an occluding pointer).
    if .19<green.mean()<.94:
        return 'done'
    if green.mean()>.055:
        return 'unknown'
    if _empty_ring(f,x,y):
        return 'open'
    # A selected row has a white background. A lock also has a dark centre.
    white=np.mean(np.minimum(np.minimum(b,g),r)>208)
    dark=np.mean(np.maximum(np.maximum(b,g),r)<135)
    if white>.10 and dark>.17:
        return 'locked'
    if white>.06 and dark>.10:
        return 'unknown'
    # Only a distinct icon surrounded by the row background is evidence of open.
    # Comparing both flanks avoids classifying a horizontal stripe as an icon.
    left=crop(f,(x-.0098,y-.0045,x-.0071,y+.0045))
    right=crop(f,(x+.0071,y-.0045,x+.0098,y+.0045))
    a,bg=(np.median(z,axis=(0,1)) for z in (left,right))
    if np.max(np.abs(a-bg))>38:
        return 'unknown'
    contrast=np.max(np.abs(patch-(a+bg)*.5),axis=2)
    if (contrast>32).mean()>.13 and np.std(patch,axis=(0,1)).max()>10:
        return 'open'
    return 'unknown'

@dataclass
class MapView:
    page: int
    read: dict
    detail: str
    level: int

def read_map(t,f):
    p=active_page(f)
    # "Next opponent" can open another page without lighting the Roman
    # numeral. Require the event heading and multiple row-aligned names.
    if not p and (hud(f) or not title(text(t,f,(.008,.02,.266,.097)))):
        return None
    labels=boxes(t,f,(.138,.241,.274,.882),target_height=1250)
    by_row={}
    for box in labels:
        cy=box.center()[1]/f.shape[0]
        n=round((cy-.268)/.0822)
        if 0<=n<8 and abs(cy-(row_center(n)-.014))<.027:
            by_row.setdefault(n,[]).append(box)
    names={n:match_name(''.join(b.name for b in sorted(items,key=lambda b:b.x)))
           for n,items in by_row.items()}
    if not p:
        pages={ROSTER[v].page for n,v in names.items() if v and ROSTER[v].row==n}
        if len(pages)!=1:
            return None
        p=pages.pop()
    matched={v:n for n,v in names.items() if v and n<len(PAGES[p]) and v==PAGES[p][n].name}
    if len(matched)<2:
        return None
    # The red strip behind a gatekeeper's name can merge its text with the
    # stamps in the list OCR. Retry that line alone, never infer it by position.
    gate=PAGES[p][-1]
    if gate.name not in matched:
        y=row_center(gate.row)
        line=text(t,f,(.144,y-.034,.27,y+.002),target_height=1944)
        if match_name(line)==gate.name:
            matched[gate.name]=gate.row
    rank=text(t,f,(.115,.096,.272,.163))
    m=re.search(r'命运等级([1-8])(?!\d)',rank)
    if not m and not title(text(t,f,(.008,.02,.266,.097))) and len(matched)<3:
        return None
    name=match_name(text(t,f,(.681,.14,.971,.195)))
    if not name and gate.name in matched:
        name=match_name(text(t,f,(.681,.14,.971,.195),target_height=1620))
    return MapView(p,matched,name,int(m.group(1)) if m else 0)
