"""Hands-off between duels. Only the battle driver may send game input."""
import time

from . import plan, prep, records, routes, sense
from .cube.engine.models import BattlePhase
from .cube.vision.actuator import BattleTimeout
from .cube.vision.battle_recognizer import _ocr_text
from .live import ScreenPort
from .rivals import ROSTER
from .travel import shot


def _preview(task,frame):
    """Read the player's own selection without changing tabs, loadouts or difficulty."""
    name=prep._rival(task,frame)
    if not name:
        return None
    try:
        page=prep._inspect(task,ROSTER[name].normal,name,frame=frame)
    except prep.SetupError:
        return None
    key=name,page.selected
    return key if key in routes.MAP_KEYS else None


def _reset(task):
    task.duel_match=task.duel_policy=task.duel_tune=task.duel_review=None
    task.duel_build=task._verified_build=None
    task.duel_follow=''
    task.duel_rematch=False
    task._battle_reset()


def play_tables(task):
    """Wait for two live frames. Setup, old results and the world are read-only."""
    port=ScreenPort(task)
    _reset(task)
    preview=previous=None
    expires=0
    seen=0
    blocked=False
    task.info_set('阶段','只打牌 · 等待开局')
    while True:
        frame=shot(task)
        world=sense.hud(frame)
        setup=not world and '开始挑战' in _ocr_text(task,prep.START)
        if world or setup:
            if task.duel_review:
                # A manually exited table is not a loss. A rematch can skip
                # the prize page after two verified victory statistics frames.
                if world and not blocked and task._battle_stats_seen and not sense.confirm(task,frame):
                    task.sleep(.22)
                    again=shot(task)
                    if sense.hud(again) and not sense.confirm(task,again):
                        port.record_result('victory')
                        task.duel_review.finish(task,label,'victory')
                _reset(task)
            seen=0
            blocked=False
            task.info_set('阶段','只打牌 · 等待开局')
            current=_preview(task,frame) if setup else None
            if not current or current!=previous:
                preview=None
                task._equipped_dice_pool=task._pending_challenge_pool=()
            if current:
                task._try_passive_challenge_scan()
                if current==previous:
                    preview=current
                    expires=time.monotonic()+12
            previous=current
            task.sleep(.23 if setup else .55)
            continue
        if blocked:
            task.sleep(.5)
            continue
        if not task.duel_review:
            previous=None
            phase=task._battle_phase(joining=True)
            if phase==BattlePhase.OUT_OF_BATTLE:
                seen=0
                task.sleep(.38)
                continue
            seen+=1
            if seen<2:
                task.sleep(.15)
                continue
            label='本局'
            pool=()
            if preview and time.monotonic()<=expires:
                label=preview[0]
                plan.assign(task,*preview,observe_only=True)
                task.info_set('对手',' · '.join(preview))
                pool=task._equipped_dice_pool
            preview=None
            task._battle_reset()
            if task._weather.code not in (40104,40118):
                task._equipped_dice_pool=pool
            task._battle_started=task._battle_last_seen=time.monotonic()
            task.duel_review=records.Review()
            task.info_set('阶段','对局中 · '+label)
        try:
            result=task.battle_tick(frame)
        except BattleTimeout as issue:
            # Do not restart a failed click loop on the same board.
            task.info_set('提示',str(issue))
            task.info_set('阶段','只打牌 · 请接手本局')
            blocked=True
        else:
            if result in ('victory','defeat'):
                port.record_result(result)
                task.duel_review.finish(task,label,result)
                _reset(task)
                seen=0
                task.info_set('阶段','只打牌 · 等待开局')
        task.sleep(.24)
