"""「方块对决·命运博弈」全自动任务（OK-WW 原生任务入口，云鸣潮与本地 PC 客户端通用）。

整合自 Reisaku0/WuwaSquareUp-Assistant（AGPL-3.0，commit 0567588a）：
自动寻路、飞行/隧铠、自动配装、选骰决策、领奖核对与断点续跑。
另含 KZHIWEI 的自动配装（AGPL-3.0）与 Ryshcyn/ok-cube-duel（MIT）的计分/选骰/识别。

云鸣潮浏览器设备出错（画面卡住、断线、识别超时）时交给 src.cloud_recovery：重启浏览器 →
重新进入游戏 → 从断点继续；配置/前置条件/正常收尾类暂停不重启。
本地 PC 客户端设备同样能跑完整流程，只是没有云浏览器可以重启，出错直接暂停并写明原因。
"""
from contextlib import contextmanager
import ctypes
import re
import time

from ok.task.task import BaseTask
from src.task.BaseWWTask import BaseWWTask
from src.task.WWOneTimeTask import WWOneTimeTask
from src.task.task_icons import task_icon

from .wwduel import menu, sense, plan, routes, records, stash
from .wwduel.journey import Journey, Unfinished
from .wwduel.live import ScreenPort
from .wwduel.advisor import Advisor
from .wwduel.battle import DuelBattleBase, BattleTimeout
from .wwduel.prep import SetupMixin
from .wwduel.rivals import ROSTER, match_name
from .wwduel.travel import (FLIGHT_OPTION, FLIGHT_OPTIONS, FLIGHT_PRIORITY,
                            NAV_OPTION, NAV_OFF, Paused, converse, shot)

NAV_OPTIONS = (NAV_OFF, *ROSTER)


@contextmanager
def exclusive_session(name=r'Local\OKWW_WuwaBlockDuel',busy='方块对决任务已在运行'):
    """Protect a Windows session. By default only one task can control a match."""
    api = ctypes.WinDLL('kernel32', use_last_error=True)
    api.CreateMutexW.argtypes = (ctypes.c_void_p,ctypes.c_int,ctypes.c_wchar_p)
    api.CreateMutexW.restype = ctypes.c_void_p
    api.CloseHandle.argtypes = (ctypes.c_void_p,)
    handle = api.CreateMutexW(None,False,name)
    if not handle:
        raise Paused('无法检查正在运行的任务')
    try:
        if ctypes.get_last_error()==183:
            raise Paused(busy)
        yield
    finally:
        api.CloseHandle(handle)


class BlockDuelTask(WWOneTimeTask, SetupMixin, DuelBattleBase):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.init_setup()
        self.name = '方块对决·命运博弈'
        self.icon = task_icon('category-onetime')
        self.description = ('云鸣潮 / 本地 PC 客户端，简中 16:9（≥1280×720，建议全屏或无边框窗口）。默认「自动推进」会自动寻路、按「隧铠寻路」设置使用隧铠飞行、配装、挑战、领奖并支持断点续跑；「只打牌」模式才由玩家跑图和开局；「指定寻路对象」只自动走到该对象身边，不对话、不发起挑战。不兑换、不押注。')
        self.default_config.update({
            '运行模式':'自动推进', '指定对手':'自动', NAV_OPTION:NAV_OFF, '指定难度':'自动',
            '目标路线':routes.FAST, '最多对局':routes.WIN_LIMIT, '新建推荐配装':True,
            FLIGHT_OPTION:FLIGHT_PRIORITY,
            self.CLOUD_RESTART_OPTION:'5',
            '_duel_runs':{},
            '指定对手使用专属方案':True,
        })
        self.config_description.update({
            FLIGHT_OPTION:'优先使用：露天普通对手≥40米时先上隧铠直飞；仅远距/特殊地形：保留原来的长距离和高台触发条件。',
            NAV_OPTION:'只寻路：只自动寻路到选中对象身边就停下（可含隧铠飞行），不对话、不进挑战详情、不发起挑战，也不配装/领奖；'
                       '选「不寻路」时按「运行模式」正常执行。',
            self.CLOUD_RESTART_OPTION:'仅云鸣潮(浏览器)设备生效：出错（画面卡住、断线、识别超时）时自动重启浏览器并重新进入游戏，'
                                      '之后从断点继续方块对决。0 为关闭（出错即暂停）；1/3/5 为最多自动重启次数。'
                                      '本地 PC 客户端出错直接暂停，不会重启。',
        })
        for k, opts in {
            '运行模式':['自动推进','只打牌','只到挑战详情','仅当前对局','识别七页地图','只核对进度'],
            '目标路线':list(routes.GOALS),
            '指定对手':['自动',*ROSTER],
            NAV_OPTION:list(NAV_OPTIONS),
            '指定难度':['自动','简单','困难'],
            FLIGHT_OPTION:list(FLIGHT_OPTIONS),
            self.CLOUD_RESTART_OPTION:['0','1','3','5'],
        }.items():
            self.config_type[k] = {'type':'drop_down','options':opts}

    def click(self, x=-1, y=-1, move_back=False, name=None, interval=-1, move=True,
              down_time=0.02, after_sleep=0, key='left', hcenter=False, vcenter=False):
        """Use BaseTask's PC/cloud click semantics (BaseWWTask.click rewrites down_time/move)."""
        return BaseTask.click(self, x=x, y=y, move_back=move_back, name=name, interval=interval,
                              move=move, down_time=down_time, after_sleep=after_sleep, key=key,
                              hcenter=hcenter, vcenter=vcenter)

    def check_for_monthly_card(self):
        # BaseWWTask.sleep 的凌晨月卡检查依赖 BaseCombatTask.in_combat，且会暂停当前
        # 对局最多 120 秒；方块对决任务内部不需要这个副作用（登录页的月卡弹窗仍由 wait_login 处理）。
        return 0

    def next_frame(self):
        frame = super().next_frame()
        reason = sense.session_end_reason(self,frame) if frame is not None else ''
        if reason:
            if '时长' in reason:
                # 云游戏时长用完：重启浏览器也进不去，不要自动重启。
                raise Paused(f'云鸣潮游玩时长已用完（{reason}），自动重启无法恢复')
            raise Paused('云鸣潮会话已结束或已在别处登录，未确认弹窗')
        if frame is not None and getattr(self,'_track_profile',False):
            records.identify(self,frame)
        return frame

    def validate_config(self, key, value):
        if key=='最多对局' and (type(value) is not int or not 1<=value<=routes.WIN_LIMIT):
            return f'最多对局应为 1 到 {routes.WIN_LIMIT} 之间的整数'
        if key==FLIGHT_OPTION and value not in FLIGHT_OPTIONS:
            return f'隧铠寻路应为 {"/".join(FLIGHT_OPTIONS)} 之一'
        if key==NAV_OPTION and value not in NAV_OPTIONS:
            return f'指定寻路对象应为「{NAV_OFF}」或对手名称之一'

    # 云鸣潮出错后自动重启浏览器的次数（0 = 关闭）。复用 src.cloud_recovery。
    CLOUD_RESTART_OPTION = '云鸣潮出错自动重启次数'
    # 配置/前置条件/正常收尾类暂停：重启浏览器也修不好（或本就不该重跑），直接停下。
    _STOP_PAUSES = (
        '请检查指定对手、难度和最多对局设置', '请检查指定寻路对象设置', '尚未解锁，无法前往',
        '无法识别运行模式', '目标路线无法识别',
        '请在挑战详情或对局内启动', '没有可核实的待挑战目标', '该对手没有指定的挑战难度',
        '方块对决任务已在运行', '无法检查正在运行的任务', '角色标识已变更', '游玩时长已用完',
        '达到本次对局预算', '同一目标多次失败', '仍有目标无法抵达或核对装备',
        '未经规划的重复挑战', '任务进度未增加',
    )

    def _reset_duel_state(self):
        """每次进入流程（含出错重启后的重跑）都从干净状态开始；胜/负场累计保留。"""
        self.duel_match = None
        self.duel_follow = ''
        self._vehicle_slot = 3
        self._wheel_origin = None
        self._walk_attempts = {}
        self._local_target = None
        self.duel_policy = self.duel_tune = None
        self.duel_trace = None
        self.require_emblem = False
        self._track_profile = True
        self.duel_profile = self._candidate_profile = ''
        self._next_profile_check = 0
        self._verified_build = None
        self._advisor = Advisor()
        self.duel_build = None
        self._duel_active = None
        self._battle_reset()

    def _cloud_restart_limit(self):
        """云鸣潮出错后允许自动重启浏览器几次；0 表示关闭，保持原来的「出错即暂停」。"""
        try:
            return max(0, int(self.config.get(self.CLOUD_RESTART_OPTION, '5')))
        except (TypeError, ValueError):
            return 5

    def _restart_worthwhile(self, error):
        """画面卡住/断线/识别超时这类云鸣潮出错值得重启浏览器；配置和收尾类暂停不算。"""
        message = str(error)
        return not any(key in message for key in self._STOP_PAUSES)

    def _stop_paused(self, error):
        self.stopped_reason = str(error)
        records.trace(self,'paused',reason=type(error).__name__)
        self.info_set('阶段',f'已暂停 · {error}')
        self.log_info(f'本次获胜 {getattr(self,"wins",0)} 场，{error}')
        return False

    # 安卓模拟器 / 手机投屏没有 PC 键鼠与 16:9 画面，直接拒绝并说明可选设备。
    UNSUPPORTED_DEVICE = ('请选择云鸣潮浏览器或本地 PC 客户端设备'
                          '（本任务不支持安卓模拟器 / 手机投屏，画面需 16:9）')

    def _duel_device(self):
        """当前设备类型：'cloud' = 云鸣潮浏览器，'pc' = 本地 PC 客户端，'' = 不支持。

        两种设备都能跑完整流程；只有云鸣潮浏览器有「出错自动重启浏览器」的恢复链，
        本地 PC 客户端出错按原样暂停。
        """
        if self.is_browser():
            return 'cloud'
        try:
            if self.is_adb():
                return ''
        except (AttributeError, TypeError):
            pass
        return 'pc'

    def run(self):
        self.wins = 0
        self.duel_defeats = 0
        self._duel_played = 0
        self.stopped_reason = ''
        device = self._duel_device()
        if not device:
            return self._stop_paused(Paused(self.UNSUPPORTED_DEVICE))
        if device != 'cloud':
            # 本地 PC 客户端：没有云浏览器可以重启，出错按原来的方式暂停并写明原因。
            try:
                return self._run_duel_once()
            except (Paused, BattleTimeout, Unfinished) as error:
                return self._stop_paused(error)
        limit = self._cloud_restart_limit()
        if not limit:
            return self._run_duel_once()
        from src.cloud_recovery import run_with_cloud_recovery
        self.log_info('云鸣潮: 出错将自动重启浏览器，重新进入游戏后从断点继续方块对决')
        try:
            return run_with_cloud_recovery(self, self._run_duel_once, name=self.name,
                                           max_restarts=limit, resume_dungeon=False)
        except (Paused, BattleTimeout, Unfinished) as error:
            # 重启次数用完或同一错误反复出现：按原来的方式暂停并写清原因。
            return self._stop_paused(error)

    def _run_duel_once(self):
        self._reset_duel_state()
        self.info_set('状态', '运行中')
        try:
            WWOneTimeTask.run(self)
            self._prepare_cloud_session()
            with exclusive_session():
                if getattr(self,'duel_calibrate',False):
                    self.duel_trace=records.Trace(getattr(self,'duel_trace_root',None))
                    self.info_set('诊断',str(self.duel_trace.folder))
                self._run_route()
        except (Paused, BattleTimeout, Unfinished) as error:
            if not self._restart_worthwhile(error):
                return self._stop_paused(error)
            records.trace(self,'paused',reason=type(error).__name__)
            self.info_set('阶段',f'出错 · {error}')
            raise  # 交给 cloud_recovery：重启浏览器 → 重新进入游戏 → 从断点继续
        finally:
            self._track_profile=False
            self._advisor.close()
        return True

    _CLOUD_ENTRY_RE = re.compile(
        r'开始游戏|进入游戏|点击连接|登录|登入|正在排队|预计等待时间|高速排队|前方\s*\d+\s*人|'
        r'正在下载|正在校验|正在更新|编译着色器|云服务错误|退出游戏')
    _ACTIVITY_UI_RE = re.compile(r'方块对决|命运博弈|挑战详情|开始挑战|装备调整|秘藏|命运等级')
    _LOADING_RE = re.compile(r'加载|载入|正在进入|请稍候|连接中|下载中|校验中|更新中|编译着色器|排队')

    def _prepare_cloud_session(self):
        """If started on a home/login/queue/loading page, reuse our BaseWWTask login flow.

        BlockDuelTask normally expects the game to be inside the world/activity.  Our fork's
        BaseWWTask.wait_login already knows the cloud queue screens (including the wait budget
        parsed in src.cloud_queue) and the local PC login screen; call it only when the screen
        actually looks like a login / queue / startup page so an already-open activity or map
        is never touched.  Both cloud browser and local PC client devices reuse this.
        """
        cloud = self.is_browser()
        if hasattr(self, '_reset_cloud_queue_watch'):
            self._reset_cloud_queue_watch()
        try:
            boxes = self.ocr(log=False)
            joined = ''.join(getattr(b, 'name', '') or '' for b in boxes)
            frame = self.executor.frame
        except Exception as err:
            self.log_info(f'启动前画面检查跳过: {err}')
            return
        if sense.hud(frame) or self._ACTIVITY_UI_RE.search(joined):
            return
        if not self._CLOUD_ENTRY_RE.search(joined):
            return
        waiting = '等待云鸣潮进入游戏' if cloud else '等待进入游戏（登录 / 加载）'
        self.info_set('阶段', waiting)
        # logged_in 是全局 app 标志：云鸣潮会话结束/出错回到首页后它仍停在 True
        # （in_team 置的），wait_login 的整个登录 / 点「开始游戏」分支会被跳过，于是在
        # 首页原地空转。画面已经确认不是大世界/活动界面，先复位再进入等待循环。
        try:
            if getattr(self, 'logged_in', False):
                self.logged_in = False
        except Exception:
            pass
        deadline = time.monotonic() + 4 * 3600
        handled = False
        wait_ui_until = 0.0
        while time.monotonic() < deadline:
            self.executor.check_enabled()
            try:
                if cloud and re.search(r'云服务错误|服务器断开|断开连接', joined):
                    # 云鸣潮断线弹窗（如【云服务错误：4012】/1020）只有 确定/退出游戏 一个按钮：
                    # wait_login 不认它，必须走 BaseWWTask.handle_cloud_disconnect 点掉并重新进入。
                    self.info_set('阶段', '云鸣潮已断开连接 · 重新进入游戏')
                    if self.handle_cloud_disconnect():
                        return
                BaseWWTask.wait_login(self)
                handled = True
                if not wait_ui_until:
                    wait_ui_until = time.monotonic() + 180
            except Paused:
                raise
            except Exception as err:
                self.log_info(f'{waiting}: {err}')
            try:
                boxes = self.ocr(log=False)
                joined = ''.join(getattr(b, 'name', '') or '' for b in boxes)
                frame = self.executor.frame
            except Exception:
                joined = ''
                frame = None
            if sense.hud(frame) or self._ACTIVITY_UI_RE.search(joined):
                return
            if self._CLOUD_ENTRY_RE.search(joined) or self._LOADING_RE.search(joined):
                self.sleep(1)
                continue
            if not handled:
                return
            # After clicking start/login the cloud stream often shows a blank or
            # loading frame; keep waiting briefly for the world/activity UI
            # instead of letting the task fail on its first frame.
            if time.monotonic() >= wait_ui_until:
                return
            self.sleep(1)
        raise Paused('等待云鸣潮进入游戏超时，请手动进入游戏后重试' if cloud
                     else '等待进入游戏超时，请手动进入游戏后重试')

    def _run_route(self):
        nav = self.config.get(NAV_OPTION, NAV_OFF)
        if nav not in ('', NAV_OFF, None):
            # 指定寻路对象：只自动寻路，不发起挑战，也不做配装/对话/领奖等任何事情。
            if nav not in ROSTER:
                raise Paused('请检查指定寻路对象设置')
            self.info_set('阶段', f'仅寻路 · 前往{nav}')
            menu.navigate_only(self, nav)
            return
        mode = self.config.get('运行模式','自动推进')
        if mode=='只打牌':
            from wwduel.table import play_tables
            self._track_profile=False
            play_tables(self)
            return
        target = self.config.get('指定对手','自动')
        target = '' if target=='自动' else target
        difficulty = self.config.get('指定难度','自动') if target else '自动'
        limit = self.config.get('最多对局',routes.WIN_LIMIT) if not target and mode=='自动推进' else 1
        if ((target and target not in ROSTER) or self.validate_config('最多对局',limit)
                or difficulty not in ('自动','简单','困难')):
            raise Paused('请检查指定对手、难度和最多对局设置')
        if mode=='只核对进度':
            port=ScreenPort(self)
            receipt=port.inspect(claim=False) if stash.current_page(self,shot(self)) else None
            view=port.scan()
            if receipt is None:
                receipt=port.inspect(claim=False)
            self.info_set('阶段',f'已核对 {len(view.done)}/64 档首胜 · 秘藏'
                          +('确认领完' if receipt.paid is True else '未能确认领完')
                          +' · 未开局或领取')
            return
        if mode=='识别七页地图':
            f = shot(self)
            if sense.dialogue_icons(f) and not sense.hud(f):
                speaker = match_name(sense.text(self,f,(.30,.706,.70,.808)))
                if speaker:
                    converse(self,speaker,after=True)
            menu.scan(self)
            self.info_set('阶段','地图核对结束')
            return
        if mode not in ('自动推进','只到挑战详情','仅当前对局'):
            raise Paused('无法识别运行模式')
        if mode=='自动推进' and not target:
            goal=self.config.get('目标路线',routes.FAST)
            if goal not in routes.GOALS:
                raise Paused('目标路线无法识别')
            records.trace(self,'start',goal=goal,limit=limit)
            # 出错重启后沿用同一份「最多对局」预算，不会每重启一次就多打一整轮。
            journey=Journey(goal,limit,played=getattr(self,'_duel_played',0))
            try:
                journey.run(ScreenPort(self))
            finally:
                self._duel_played=journey.played
            return

        # Explicit single-opponent and inspection tools do not run the full route.
        f=shot(self)
        name=self.challenge_name()
        if not name and sense.dialogue_icons(f) and not sense.hud(f):
            speaker=match_name(sense.text(self,f,(.30,.706,.70,.808)))
            if speaker and (not target or speaker==target):
                converse(self,speaker,after=True)
                name=self.challenge_name()
        if not name and mode=='仅当前对局' and not target:
            result=self.resume_battle()
            if result=='playing':
                result=self.finish_battle()
            if result in ('victory','defeat'):
                self.wins=int(result=='victory')
                self.info_set('阶段','当前对局获胜' if self.wins else '当前对局落败')
                return
        if not name:
            if mode=='仅当前对局':
                raise Paused('请在挑战详情或对局内启动')
            choice=menu.choose(self,target,difficulty,set())
            if not choice:
                raise Paused('没有可核实的待挑战目标')
            name,kind,f=choice
            menu.travel(self,name,f)
            if self.challenge_name()!=name:
                raise Paused('挑战详情与地图不符')
        else:
            if target and target!=name:
                raise Paused(f'当前对手是{name}，与指定对手不同')
            rival=ROSTER[name]
            kind=rival.normal if rival.main or difficulty=='自动' else difficulty
        if mode=='只到挑战详情':
            self.info_set('阶段',f'已找到{name}，停在挑战详情')
            return
        if (name,kind) not in routes.MAP_KEYS:
            raise Paused('该对手没有指定的挑战难度')
        plan.assign(self,name,kind,manual=bool(target))
        equip=(mode=='自动推进' and self.duel_build is not None
               and self.config.get('新建推荐配装',True))
        if not self.start_challenge(kind,auto_equip=equip):
            raise Paused(self.info_get('开局') or '未确认开局')
        self.wins=int(self.finish_battle()=='victory')
        self.info_set('阶段','单局获胜' if self.wins else '单局落败')

    def finish_battle(self):
        while True:
            result=self.battle_tick()
            if result in ('victory','defeat'):
                return result
            if result!='playing':
                raise Paused('对局画面未确定')
            self.sleep(.24)

    def resume_battle(self):
        """Only resume a positively identified live duel or its result."""
        frame=shot(self)
        if sense.hud(frame) or sense.read_map(self,frame):
            return 'outside'
        hint=sense.text(self,frame,(.35,.88,.65,.97))
        if (('继续' in hint and '特殊效果' in sense.text(self,frame,(.36,.015,.64,.11)))
                or (any(x in hint for x in ('最后一页','确认','确定')) and
                    any(x in sense.text(self,frame,(.03,.25,.36,.50)) for x in
                        ('挑战赛选手','生命阶段','特殊效果','连击与空掷','计分规则')))):
            self._battle_last_seen=self._battle_started=time.monotonic()
            return 'playing'
        return self.battle_tick(frame)
