"""Local strategy lookup. Pure data only; never touches a game window or login."""
from dataclasses import replace
from functools import lru_cache
from collections import Counter
import json
from pathlib import Path

from .cube.engine.models import WeatherModifiers
from .rivals import ROSTER

STYLES=('conservative','balanced','aggressive','fast','chase',
        'balanced','conservative','aggressive','chase','aggressive')
LABELS=('保守','均衡','激进','速结','追分','保留连击组合','稳健连击','抢先破段','保命反打','冲刺连击')
# Terse action cues, keyed by the actual dungeon weather rather than OCR of Roman numerals.
NOTES={
 0:'有稳定斩杀就收手',
 40101:'单颗1和5翻倍，组合减半，优先保留单颗得分',
 40102:'双方行动结束各损失一成生命。尽量保留暗金凑对子，残血争取当回合结束',
 40103:'第5回合起总分增加三成',
 40104:'开局重分非传说方块，以实掷结果为准',
 40105:'治疗改为伤害，优先可触发治疗的组合',
 40106:'至少选两颗，避免只剩一颗重投',
 40107:'5变6，优先1或多颗同点',
 40108:'每次至多选四颗，留可计分的1或5',
 40109:'第三轮优先压低血量，避开半血复活，第四轮起争取斩杀',
 40110:'无连击时结算打六折，优先连击',
 40111:'奇数回合防空掷，偶数回合有一次补投',
 40112:'本回合连击后才能击败，收尾前清盘重投',
 40113:'按选中点数回血，残血优先高点数组合',
 40114:'单次伤害上限为阶段生命的四分之一。第三次选取可触发额外直伤，到上限就收手',
 40115:'保留两成以上生命，落后时争取提前斩杀',
 40116:'我方回血也会治疗对手，优先直接伤害',
 40117:'只看方块效果，保留暗金与双黑曜争取三同点。根据双方血量和本回合分数决定重投',
 40118:'开场交换一颗非传说方块，依据实际点数决策',
 40201:'空掷另扣500血，剩一两颗尽量止盈',
 40203:'限四回合，最后一回合不够斩杀就追分',
 40204:'重投有三成概率折半，已有高分就收手',
 40205:'尽量避开本回合被削弱的方块',
 40206:'低于500分不能有效结算',
 40207:'每选一次扣200血，用大组合减少选取次数，优先利用铅灰回血',
 40208:'每投出一个1扣150血，避免低收益重投',
 40209:'单选扣300血，优先多颗得分',
 40210:'选偶数颗扣444血，优先奇数颗',
 40301:'首次对子、三对或同点额外加200分',
 40302:'首次顺子额外加200分',
 40303:'不足300分时结算额外加300分',
 40304:'最后一颗2或6可零分保住连击',
 40305:'双方多一颗苍白，按实际可选数量计算',
 40306:'三次选取后结算可回血，低血优先凑三次',
 40307:'用最后一颗触发连击可增骰，本回合最多八颗',
 40308:'伤害反弹200，低血时合并伤害',
 40401:'首掷有额外5，优先清盘连击',
 40402:'首组对子或同点额外得分，第二阶段争取连击',
 40404:'1、5基础分下调，第二阶段尽量覆盖更多不同点数',
 40406:'灵药点可直接扣血，保留暗金与双黑曜。达到本阶段斩杀线就结算，溢出不继承',
 40408:'奇数回合减分，聚响留暗金凑对子。第二阶段预留反伤血量',
 40410:'连击可回血，第二阶段避免双方回血拖长战局',
 40412:'首轮连击前尽量把暗金留到最后两三颗。第二阶段缺血时争取安全连击回血，第三阶段能收就收',
}

@lru_cache(None)
def bundle():
    data=json.loads(Path(__file__).with_name('strategy.json').read_text('utf-8'))
    records=data['battles']
    full={(r.name,r.normal) for r in ROSTER.values()}|{(r.name,'困难') for r in ROSTER.values() if r.hard}
    index={(r['name'],r['mode']):r for r in records}
    if (data.get('version')!=3 or set(index)!=full or len(records)!=len(index) or
        any(r['index']!=i or r['weather'] not in NOTES or r['page']!=ROSTER[r['name']].page
            or not all(type(r[a]) is int and 0<=r[a]<len(STYLES) for a in ('policy','retry','specialPolicy'))
            or not all(len(r[a]) in (12,13,30,48,49) and all(type(x) in (int,float) and abs(x)<=1500 for x in r[a])
                       for a in ('tune','retryTune','specialTune'))
            for i,r in enumerate(records))):
        raise ValueError('策略库和地图不匹配')
    itinerary=tuple((records[i]['name'],records[i]['mode']) for i in data['order'])
    if len(set(itinerary))!=len(itinerary) or set(n for n,m in itinerary)!=set(ROSTER):
        raise ValueError('路线包含重复或缺失的对手')
    return index,itinerary

def entry(name,mode):
    return bundle()[0][name,mode]

def route():
    return bundle()[1]

def assign(task,name,mode,retry=False,manual=False,*,observe_only=False):
    r=entry(name,mode)
    task.duel_match=r
    use_specific=(manual and task.config.get('指定对手使用专属方案',False))
    task.duel_policy=r['specialPolicy'] if use_specific else r['retry'] if retry else r['policy']
    task.duel_tune=r['specialTune'] if use_specific else r['retryTune'] if retry else r['tune']
    selected=r['special'] if use_specific else r['build']
    # The starter is already equipped. Other plans require visual confirmation.
    task.duel_build=selected if not observe_only and (use_specific or selected['core']!='命运徽记') else None
    task.info_set('打法',f"{LABELS[task.duel_policy]} · {NOTES[r['weather']]}")
    if observe_only:
        return
    task.info_set('推荐',f"{selected['core']} · {'、'.join(selected['dice'])} · {'、'.join(selected['items'])}")

def verified_pool(raw,confirmed,rules):
    """Resolve same-icon tier ambiguity only for a visually verified loadout."""
    if not confirmed or len(raw)!=6 or not all(k in rules.dice for k in raw):
        return raw
    ids={d.name:d.id for d in rules.dice.values()}
    desired=[ids[d] for d in confirmed.dice]
    icon=lambda i:rules.dice[i].icon_file
    if Counter(map(icon,desired))!=Counter(map(icon,raw)):
        return raw
    # If multiple tiers are equipped and the same icon occurs twice, retain the
    # existing visual match. It is impossible to assign the two slots by icon alone.
    result=[]
    for i in raw:
        options={d for d in desired if icon(d)==icon(i)}
        result.append(next(iter(options)) if len(options)==1 else i)
    return tuple(result)


def weather(r,observed=None):
    # The dungeon ID fixes hard constraints even when the popup is interrupted.
    w=observed or WeatherModifiers()
    if not r:return w
    code=r['weather']
    if not code:return w
    rules={
       40101:dict(prefer_single_die=True),40106:dict(min_select_count=2),
       40108:dict(max_select_count=4),40110:dict(prefer_hot_dice=True,no_hot_dice_penalty_pct=.4),
       40112:dict(require_hot_dice_to_kill=True,prefer_hot_dice=True),
       40114:dict(damage_cap_active=True,damage_limit=r['hp'][0]//4),
       40117:dict(disable_badges=True),40201:dict(high_bust_penalty=True),
       40204:dict(reroll_halve_risk=True),40206:dict(min_settle_score=500),
       40207:dict(select_self_damage=True),40209:dict(avoid_select_one=True),
       40210:dict(avoid_even_select=True),40304:dict(single_die_extra_pips=(2,6)),
       40307:dict(prefer_hot_dice=True),40402:dict(prefer_hot_dice=True),
       40404:dict(penalized_pips=(1,5),penalized_mult=.8),
       40406:dict(avoid_pair_triple_damage=True),
       40408:dict(odd_turn_penalty=True,odd_turn_penalty_pct=.15),
       40410:dict(prefer_hot_dice=True),
       40412:dict(early_turns_penalty=True,early_turns_penalty_pct=.30,prefer_hot_dice=True),
    }
    return replace(w,name=w.name or NOTES[code],code=code,**rules.get(code,{}))
