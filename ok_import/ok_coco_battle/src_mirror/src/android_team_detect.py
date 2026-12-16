"""配置页「识别当前编队」按钮: 手动发起一次手机版编队图像确认。

背景
----
手游队伍栏一次只画两个头像。``BaseWWTask.android_detect_team_identity_reveal()``
会按一次切人键, 用"消失/留下/新出现"的头像差确认完整三人编队并锁定。但它有
几个一次性守卫(``_android_reveal_done`` / 已手填编队 / 已锁定), 自动流程只跑
一次, 用户没法在配置页主动重认。

本模块提供脚本级入口: 借 ``og.executor`` 上现成的 task 实例(正在跑的
``current_task``, 或启动时预创建的 onetime task)在 executor 线程上跑一次识别,
把结果写回「MuMu 编队角色1/2/3」下拉和旧版「MuMu 编队」文本框。复用实例而不是
重写画面/触点逻辑, 行为与自动识别完全一致; 走 executor.submit 是为了不和
任务线程抢抓屏后端。

识别失败不会静默: 会带着具体原因弹通知, 并写到日志。
"""

from ok import Logger

logger = Logger.get_logger(__name__)


def pick_task(executor):
    """挑一个挂了识别能力的 task 实例: 正在跑的优先, 否则预创建的。"""
    task = getattr(executor, 'current_task', None)
    if hasattr(task, 'android_detect_team_identity_reveal'):
        return task
    for pool in ('onetime_tasks', 'trigger_tasks'):
        for candidate in getattr(executor, pool, None) or []:
            if hasattr(candidate, 'android_detect_team_identity_reveal'):
                return candidate
    return None


def detect_once(task, keymap_save=None, wait_seconds=0.3):
    """在 task 上强制跑一次 reveal 识别, 返回 identity(可含 None)或 None。

    手游队伍栏一次只画两个头像, 3 人队必须点一次切人键才能看到第三人, 所以这里
    仍然走 ``android_detect_team_identity_reveal``; 但它内部读头像的那一步
    (``_android_visible_team_portraits``)已经换成"血条定位 + 手机头像模板",
    识别准确率从 0.73 挤在一起变成 0.93+ 明显胜出。

    强制的几件事:
      * 复位 ``_android_reveal_done`` —— 否则第二次点按钮直接被守卫挡掉;
      * 清掉 ``_android_team_lock`` 与手填编队 —— reveal 开头会跳过已锁定/
        已手填的情况, 手动识别就是要覆盖它们;
      * 重新扫盘头像模板, 用户可能刚补过模板;
      * 清空上次失败原因, 失败时从 ``_android_detect_last_error`` 读具体原因。
    """
    if task is None:
        return None
    if keymap_save is not None:
        keymap_save({'1': (0.89, 0.27), '2': (0.90, 0.37)})
    task._android_reveal_done = False
    task._android_team_lock = None
    task._android_detect_last_error = ''
    store = getattr(task, 'android_avatar_store', None)
    if callable(store):
        try:
            store().load(force=True)
        except Exception:
            pass
    # 临时清空手填编队, 让 reveal 不被 android_configured_team() 短路。
    cfg = getattr(task, 'android_config', None)
    saved = None
    if isinstance(cfg, dict):
        saved = {k: cfg.get(k) for k in ('MuMu 编队角色1', 'MuMu 编队角色2', 'MuMu 编队角色3', 'MuMu 编队')}
        for k in saved:
            cfg[k] = ''
    try:
        identity = task.android_detect_team_identity_reveal()
    finally:
        if isinstance(cfg, dict) and saved is not None:
            for k, v in saved.items():
                cfg[k] = v
    return identity


_REFRESH_HANDLER_INSTALLED = False
_FRONT_HANDLER_INSTALLED = False


def _install_config_refresh_handler():
    """识别结果写盘后把设置页的下拉控件同步刷新。

    之前只改了 Config 对象，界面上的三个下拉仍是空的：用户看着像没填进去，
    之后在设置页任何一次改动都会把控件里的空值写回磁盘，覆盖识别结果。
    """
    global _REFRESH_HANDLER_INSTALLED
    if _REFRESH_HANDLER_INSTALLED:
        return
    try:
        from ok.core.events import communicate

        def on_event(message):
            if getattr(message, 'name', '') != 'team_config_written':
                return
            written_config = message.args[0] if message.args else None
            try:
                from PySide6.QtWidgets import QApplication, QWidget
                app = QApplication.instance()
                if app is None:
                    return
                for top in app.topLevelWidgets():
                    for widget in [top, *top.findChildren(QWidget)]:
                        if getattr(widget, 'config', None) is not written_config:
                            continue
                        update = getattr(widget, 'update_config', None)
                        if callable(update):
                            update()
            except Exception as e:
                logger.debug(f'编队配置界面刷新失败: {e}')

        communicate.any.connect(on_event)
        _REFRESH_HANDLER_INSTALLED = True
    except Exception as e:
        logger.debug(f'编队配置刷新事件注册失败: {e}')


def notify_config_written(config):
    """从任务线程发事件，由框架调度回界面线程刷新下拉控件。"""
    try:
        _install_config_refresh_handler()
        from ok.core.events import EventMessage, communicate
        communicate.any.emit(EventMessage('team_config_written', (config,), {}))
    except Exception as e:
        logger.debug(f'编队配置刷新通知失败: {e}')


def write_back(identity, config, display_name):
    """把识别结果写回 MuMu 编队设置并落盘。

    新界面用三个下拉(``MuMu 编队角色1/2/3``), 旧界面用逗号串(``MuMu 编队``)。
    两处都写, 用户在哪看都能看到识别结果; 实际生效优先级仍是三个下拉。
    canonical 名(如 Labels.char_yuanwu)必须先用 ``canonical_display_name``
    转成官方名(如 Yuanwu), 否则下拉显示不出。
    """
    if not identity or config is None:
        return []
    canonical_display_name = display_name or (lambda name: str(name))
    written = []
    for index in range(3):
        canonical = identity[index] if index < len(identity) else None
        value = str(canonical_display_name(canonical)) if canonical else ''
        config[f'MuMu 编队角色{index + 1}'] = value
        written.append(value)
    config['MuMu 编队'] = ','.join(value for value in written if value)
    # 正常配置是 ok.util.config.Config, __setitem__ 已经会 save_file();
    # 这里再显式落一次, 兼容普通 dict/自定义配置对象, 保证"识别完自动填好"
    # 在重启后仍然在。
    save = getattr(config, 'save_file', None)
    if callable(save):
        save()
    notify_config_written(config)
    return written


def _install_front_handler():
    """识别完成时把 ok-ww 主窗口提到最前面。

    执行器线程不能直接操作 Qt 控件，走 communicate.any 回到界面线程。
    """
    global _FRONT_HANDLER_INSTALLED
    if _FRONT_HANDLER_INSTALLED:
        return
    try:
        from ok.core.events import communicate

        def on_event(message):
            if getattr(message, 'name', '') != 'okww_bring_to_front':
                return
            try:
                from PySide6.QtWidgets import QApplication
                app = QApplication.instance()
                if app is None:
                    return
                for top in app.topLevelWidgets():
                    title = str(top.windowTitle() or '')
                    if 'OK-WW' not in title and 'ok-ww' not in title.lower():
                        continue
                    if top.isMinimized():
                        top.showNormal()
                    top.show()
                    top.raise_()
                    top.activateWindow()
                    break
            except Exception as e:
                logger.debug(f'ok-ww 窗口置前失败: {e}')

        communicate.any.connect(on_event)
        _FRONT_HANDLER_INSTALLED = True
    except Exception as e:
        logger.debug(f'窗口置前事件注册失败: {e}')


def bring_okww_to_front():
    """从任务线程安全地请求把 ok-ww 主窗口弹到最上面。"""
    try:
        _install_front_handler()
        from ok.core.events import EventMessage, communicate
        communicate.any.emit(EventMessage('okww_bring_to_front', (), {}))
    except Exception as e:
        logger.debug(f'窗口置前通知失败: {e}')


def _notify(ok, message):
    """把识别结果送到界面通知(跨线程由框架事件总线调度回 Qt 主线程)。"""
    title = '编队识别成功' if ok else '编队识别失败'
    try:
        from ok.core.events import communicate
        communicate.notification.emit(message, title, not ok, False, None, None, None)
    except Exception as e:
        logger.debug(f'编队识别通知发送失败: {e}')


def _display_to_canonical(display, task=None):
    """显示名（Aemeath / 爱弥斯）转头像库 canonical 名（char_aemeath）。"""
    display = str(display or '').strip()
    if not display:
        return None
    try:
        from src.char.CharFactory import canonical_display_name, char_dict, resolve_char_alias
        if task is not None:
            found = resolve_char_alias(task, display)
            if found is not None:
                return str(getattr(found, 'value', found))
        for canonical, info in char_dict.items():
            names = {str(getattr(canonical, 'value', canonical)),
                     info['cls'].__name__,
                     str(canonical_display_name(canonical))}
            if display.casefold().replace(' ', '') in {
                    n.casefold().replace(' ', '') for n in names}:
                return str(getattr(canonical, 'value', canonical))
    except Exception as e:
        logger.debug(f'角色名映射失败，按原样使用: {e}')
    return display


def calibrate_avatar_slots(assignments, frame=None):
    """按用户标注直接学习多个槽位。

    ``assignments`` 是 ``[(slot_index, display_name), ...]``；``frame``
    由校准窗口提供（同一帧上画的框，用户点哪个就学哪个）。返回 (ok, message)。
    """
    try:
        from ok import og
        executor = getattr(og, 'executor', None)
    except Exception:
        executor = None
    task = pick_task(executor) if executor is not None else None
    if task is None:
        return False, '没有可复用的任务实例，请先启动一次自动战斗'
    if frame is None:
        frame, _ = task.android_team_avatar_slots()
    if frame is None:
        return False, '画面还没准备好，稍后再点保存'
    from src import android_team_avatars as ava
    bars = ava.find_slot_bars(frame)
    if not bars:
        return False, '画面里没有队伍栏，请先停在主界面'
    store = task.android_avatar_store()
    saved = []
    for slot_index, display in assignments:
        if slot_index < 0 or slot_index >= len(bars):
            continue
        canonical = _display_to_canonical(display, task)
        if not canonical:
            continue
        path = ava.learn_slot(frame, bars[slot_index], canonical, store, force=True)
        logger.info(f'头像校准写入: 槽位{slot_index + 1} {display} -> {canonical}: {path}')
        if path:
            saved.append(f'{display}')
    if not saved:
        return False, ('没有写入任何头像模板：请确认已选择角色、头像在绿框内；'
                       '若该角色模板已达上限，手动校准会自动覆盖最旧一张')
    try:
        store.load(force=True)
    except Exception:
        pass
    return True, '已校准头像: ' + ', '.join(saved)


def submit_manual_avatar_calibration(name='manual calibrate android avatar', on_done=None):
    """按用户指定的角色名 + 槽位，把当前队伍栏头像学成模板。

    自动识别只在本局编队候选里挑，用户手动指定身份最可靠；用于识别错人、
    新角色未收录、或手游头像变体太多的情况。只学用户点名的那一个槽位，
    不会污染其它角色模板。
    """
    def report(ok, message):
        logger.info(f'手动校准头像: {message}')
        if callable(on_done):
            try:
                on_done(ok, message)
            except Exception as e:
                logger.debug(f'手动校准头像回调失败: {e}')
        _notify(ok, message)
        bring_okww_to_front()

    try:
        from ok import og
    except Exception as e:
        message = f'拿不到全局对象: {e}'
        report(False, message)
        return False, message
    executor = getattr(og, 'executor', None)
    if executor is None:
        message = '任务执行器还没就绪，请先启动一次任务'
        report(False, message)
        return False, message

    def job():
        task = pick_task(executor)
        if task is None:
            return False, '没有可复用的任务实例，请先启动一次自动战斗'
        if not getattr(getattr(task, 'touch', None), 'is_phone_mirror', False):
            return False, '当前不是手机投屏模式，头像校准只用于手机投屏'
        cfg = getattr(task, 'android_config', None)
        if not isinstance(cfg, dict):
            getter = getattr(task, 'get_global_config', None)
            cfg = getter('MuMu 安卓 Config') if callable(getter) else None
        if not isinstance(cfg, dict):
            return False, '拿不到手机投屏配置'
        display = cfg.get('自定义校准角色', '')
        canonical = _display_to_canonical(display, task)
        if not canonical:
            return False, '请先在「自定义校准角色」里选一个角色'
        slot_label = str(cfg.get('自定义校准槽位', '左'))
        slot_index = 1 if slot_label == '右' else 0
        frame, slots = task.android_team_avatar_slots()
        if frame is None or not slots:
            return False, '画面里没有队伍栏，请先停在主界面且让待命头像显示出来'
        if slot_index >= len(slots):
            return False, f'画面里只有 {len(slots)} 个待命头像，没有「{slot_label}」槽位'
        from src import android_team_avatars as ava
        store = task.android_avatar_store()
        path = ava.learn_slot(frame, slots[slot_index]['bar'], canonical, store, force=True)
        if not path:
            return False, '头像裁剪失败，请把手机画面调清晰后再试'
        try:
            store.load(force=True)
        except Exception:
            pass
        return True, f'已把{slot_label}侧头像校准为 {display}（{canonical}）'

    def wrapped_job():
        ok, message = job()
        report(ok, message)
        return ok, message

    try:
        executor.submit(wrapped_job, name=name)
    except Exception as e:
        message = f'提交头像校准失败: {e}'
        report(False, message)
        return False, message
    return True, '头像校准已在后台开始，结果会弹窗提示'


def submit_manual_detect(name='manual detect android team', on_done=None):
    """脚本级入口: 提交识别 job 到 executor 线程, 返回 (ok, message)。

    按钮回调在 Qt 线程, 不能直接调 next_frame()/sleep() —— 会和任务线程抢
    抓屏后端(CaptureBusyException)。这里只提交, 识别与写回都在 job 里做。
    真正的成功/失败通过 ``on_done`` 和界面通知回报, 提交阶段只回报"已开始"。
    """

    def report(ok, message):
        logger.info(f'手动识别编队: {message}')
        if callable(on_done):
            try:
                on_done(ok, message)
            except Exception as e:
                logger.debug(f'手动识别编队回调失败: {e}')
        _notify(ok, message)
        # 不管成功失败都把 ok-ww 弹到最上面，用户不用猜识别什么时候结束。
        bring_okww_to_front()

    try:
        from ok import og
    except Exception as e:
        message = f'拿不到全局对象: {e}'
        report(False, message)
        return False, message
    executor = getattr(og, 'executor', None)
    if executor is None:
        message = '任务执行器还没就绪, 请先启动一次任务'
        report(False, message)
        return False, message

    def job():
        task = pick_task(executor)
        if task is None:
            return False, '没有可复用的任务实例, 请先启动一次自动战斗'
        if not getattr(getattr(task, 'touch', None), 'is_phone_mirror', False):
            return False, '当前不是手机投屏模式, 手动识别只用于手机投屏'
        identity = detect_once(task)
        if not identity or not any(identity):
            reason = getattr(task, '_android_detect_last_error', '') or '这帧没认出队伍头像'
            return False, f'识别失败: {reason}；请在主界面/队伍栏清晰时再点一次'
        try:
            from src.char.CharFactory import canonical_display_name
            config = task.android_config
            if not isinstance(config, dict):
                config = task.get_global_config('MuMu 安卓 Config')
            written = write_back(identity, config, canonical_display_name)
        except Exception as e:
            return False, f'写回编队配置失败: {e}'
        return True, '已识别并填入 MuMu 编队: ' + ', '.join(v for v in written if v)

    def wrapped_job():
        ok, message = job()
        report(ok, message)
        return ok, message

    try:
        executor.submit(wrapped_job, name=name)
    except Exception as e:
        message = f'提交识别任务失败: {e}'
        report(False, message)
        return False, message
    return True, '识别已在后台开始, 结果会弹窗提示'
