"""低侵入「减特征」层（四层独立开关，全部默认关闭）。

参考 OKWW-GB / stealthfw 的原理，但**不改游戏逻辑、不承诺防封**。真正决定
是否封号的是服务端行为统计（固定路线、毫秒级反应、长时间运行），客户端只能
去掉"可被本地扫描归类的额外证据"。

四层开关（``%APPDATA%/ok-ww-custom/stealth_lite.json``）
--------------------------------------------------------
``enable``          总开关。false（或缺省）= 本模块完全不改动任何东西。
``only_pc_exe``     仅本地 PC 客户端 exe 生效（默认 true）。云游戏、手机投屏、
                    远控串流窗口一律跳过——这些场景没有本地 ACE 可规避。
``shadow_runtime``  影子运行时层：PEB 命令行/环境块/工作目录清洗、模块摘链、
                    线程名中性化。**默认 false**（高侵入，需重启才完整生效）。
                    注意：不含"换个影子 exe 启动"那一步（要改启动器+目录联接，
                    与便携包/用户数据目录冲突），只做进程内可回滚的部分。
``process_hook``    进程内 hook 层：syscall 直发 PostMessage/SendInput、输入抖动、
                    BlockInput no-op、低权限进程探测、采集节拍抖动。默认 false。
``artifacts``       痕迹清理层：日志内容脱敏、关遥测(Analytics/OpenVINO GA4)、
                    关自动更新检查、禁自动快捷方式。默认 false。
``scrub_shell_history``  artifacts 层内的高危子开关：删指向本安装的 Recent/UserAssist
                    条目。**默认 false**（会改用户目录/注册表，需显式开启）。

生效方式
--------
``process_hook`` / ``artifacts`` 是运行时属性替换，可热切换：设置页保存后选
「立即热切换」即可，不用重启（见 :func:`apply_now`）。
``shadow_runtime`` 改的是 PEB 命令行/环境块/模块链表/线程名，进程级装上后没法
干净还原，只能手动退出并重新启动 ok-ww 生效（不再自动重启整个软件）。

与 stealthfw 的关系
------------------
移植进来的 stealthfw（OKWW-GB 防封层）改的是同一批运行时对象。本模块在检测到
stealthfw 已接管时整体让路，避免互相覆盖；stealthfw 本身也读本模块的总开关与
``only_pc_exe``（见 ``stealthfw/gate.py``）。

向后兼容
--------
旧配置只有 ``enable``/``only_pc_exe`` 两个键（v1.9.x 写法）。若文件里**没有任何**
新的层开关键且 enable=true，自动启用 artifacts + process_hook 的"输入抖动"
两项（即旧行为：日志脱敏、关遥测、输入抖动），**不会**开启影子运行时。

所有 patch 都幂等、可回滚；``uninstall()`` 还原全部层。任何一步失败只记录到
``status()``，不抛异常、不影响任务逻辑。
"""

from __future__ import annotations

import ctypes
import hashlib
import importlib
import json
import logging
import os
import random
import sys
import threading
import time

from src import stealth_lite_native as native

_SFW_TAG = '_stealth_lite'

# 单进程内全局状态；所有 patch 集中记录以便完整回滚。
_state = {
    'enabled': False,
    'layers': {},          # layer_name -> list[str] 已应用的子项
    'restore': [],         # [(module, attr, original)] 逆序还原
    'lock': threading.RLock(),
}

# 日志里要替换的产品/路径特征（长串在前，避免短的先命中）。
_REPLACEMENTS = [
    ('ok-wuthering-waves', '<app>'),
    ('ok-ww-cloud', '<app>'),
    ('ok-ww', '<app>'),
    ('Wuthering Waves', '<game>'),
    ('鸣潮', '<game>'),
]

_APP_MARKERS = ('ok-ww', 'ok_ww', 'ok-wuthering-waves', 'ok-script', 'ok_script', 'pyappify')
_ENV_NAME_MARKERS = ('PYTHONPATH', 'PYTHONHOME', 'PYTHONSTARTUP', 'PYTHONUSERBASE',
                     'PYTHONEXECUTABLE', 'VIRTUAL_ENV', 'CONDA_', 'PIP_INDEX_URL', 'PIP_TARGET')
_ENV_PATH_LIKE = {'PATH', 'PSMODULEPATH', 'PATHEXT', 'PYTHONPATH', 'LIB', 'INCLUDE'}


# ===========================================================================
# 通用工具
# ===========================================================================
def _user_home() -> str:
    try:
        return os.path.expanduser('~')
    except Exception:
        return ''


def sanitize_text(text: str) -> str:
    """把日志文本里的产品名与本机路径替换成占位符。纯字符串处理，可单测。"""
    if not isinstance(text, str):
        return text
    home = _user_home()
    if home:
        text = text.replace(home, '<home>')
        text = text.replace(home.replace('\\', '/'), '<home>')
    localappdata = os.environ.get('LOCALAPPDATA', '')
    if localappdata:
        text = text.replace(localappdata, '<localappdata>')
        text = text.replace(localappdata.replace('\\', '/'), '<localappdata>')
    for needle, repl in _REPLACEMENTS:
        text = text.replace(needle, repl)
    return text


def _has_marker(text: str) -> bool:
    low = (text or '').lower()
    return any(marker in low for marker in _APP_MARKERS)


def _record(module, attr: str, wrapper) -> None:
    """记录一次属性替换以便回滚；wrapper 上打幂等标记。"""
    setattr(wrapper, _SFW_TAG, True)
    setattr(module, attr, wrapper)
    _state['restore'].append((module, attr, getattr(wrapper, '_sfw_original', None)))


def _get_module(name: str):
    module = sys.modules.get(name)
    if module is None:
        try:
            module = importlib.import_module(name)
        except Exception:
            return None
    return module


def status() -> dict:
    """只读报告：总开关、各层已应用子项、底层能力。供日志/诊断，不抛异常。"""
    return {
        'enabled': _state['enabled'],
        'layers': {k: list(v) for k, v in _state['layers'].items()},
        'capabilities': native.capabilities(),
    }


# ===========================================================================
# 痕迹清理层（artifacts）
# ===========================================================================
def _install_log_sanitizer() -> None:
    original = logging.LogRecord.getMessage
    if getattr(original, _SFW_TAG, False):
        return

    def get_message(self):
        msg = original(self)
        try:
            return sanitize_text(msg)
        except Exception:
            return msg

    get_message._sfw_original = original
    logging.LogRecord.getMessage = get_message
    setattr(get_message, _SFW_TAG, True)
    _state['restore'].append((logging.LogRecord, 'getMessage', original))


def disable_analytics(config) -> bool:
    """把 analytics 段置空以阻止遥测实例创建。返回是否改动了配置。"""
    if not isinstance(config, dict):
        return False
    value = config.get('analytics')
    if not value:
        return False
    config['analytics'] = None
    return True


def _artifacts_disable_analytics(config) -> str:
    changed = disable_analytics(config)
    Analytics = getattr(_get_module('ok.util.Analytics'), 'Analytics', None)
    if Analytics is not None and not getattr(Analytics.__init__, _SFW_TAG, False):
        original_init = Analytics.__init__

        def __init__(self, *args, **kwargs):
            self.report_url = None
            self.app_config = {}
            self.device_manager = None
            self._config = None
            self._user_properties = None
            self._fv = 1
            self.disabled = True

        __init__._sfw_original = original_init
        _record(Analytics, '__init__', __init__)
        # send_alive 是个方法，置空即可（回滚时置回原方法）
        current_alive = getattr(Analytics, 'send_alive', None)
        noop = lambda self, *a, **k: None
        noop._sfw_original = current_alive
        _record(Analytics, 'send_alive', noop)
    return 'config-nulled' if changed else 'no-config'


def _artifacts_disable_openvino() -> str:
    backend = _get_module('openvino_telemetry.backend.backend_ga4')
    if backend is None:
        return 'n/a'
    original = getattr(backend, '_send_func', None)
    if original is None:
        return 'n/a'
    if getattr(original, _SFW_TAG, False):
        return 'already'
    noop = lambda *a, **k: None
    noop._sfw_original = original
    _record(backend, '_send_func', noop)
    return 'ga4-off'


def _artifacts_disable_update() -> str:
    """关闭主窗口启动时的自动更新检查（手动检查仍可用）。"""
    window = _get_module('ok.ui.qt.MainWindow')
    cls = getattr(window, 'MainWindow', None)
    if cls is None:
        return 'n/a'
    current = getattr(cls, '_startup_update_check', None)
    if current is None:
        return 'n/a'
    if getattr(current, _SFW_TAG, False):
        return 'already'

    def noop(self, *args, **kwargs):
        logger.debug('startup update check skipped by stealth_lite')

    noop._sfw_original = current
    _record(cls, '_startup_update_check', noop)
    return 'startup-check-off'


def _artifacts_disable_shortcuts() -> str:
    pyappify = _get_module('pyappify')
    if pyappify is None:
        return 'n/a'
    current = getattr(pyappify, 'create_shortcut', None)
    if current is None:
        return 'n/a'
    if getattr(current, _SFW_TAG, False):
        return 'already'

    def noop(*args, **kwargs):
        return []

    noop._sfw_original = current
    _record(pyappify, 'create_shortcut', noop)
    return 'disabled'


def _artifacts_scrub_shell() -> str:
    """只清理明确指向本安装目录的 Recent 快捷方式 / UserAssist 项。"""
    if sys.platform != 'win32':
        return 'skipped'
    removed = 0
    app_dir = os.path.abspath(os.getcwd())

    def matches(text: str) -> bool:
        low = (text or '').lower()
        return _has_marker(low) or (app_dir and app_dir.lower() in low)

    # Recent 目录：只删内容里出现本工具/安装路径的 .lnk
    try:
        recent = os.path.join(os.environ.get('APPDATA', ''), 'Microsoft', 'Windows', 'Recent')
        if os.path.isdir(recent):
            for name in os.listdir(recent):
                if not name.lower().endswith('.lnk'):
                    continue
                full = os.path.join(recent, name)
                try:
                    with open(full, 'rb') as handle:
                        blob = handle.read()
                    text = blob.decode('utf-16-le', 'ignore') + blob.decode('latin-1', 'ignore')
                    if matches(text):
                        os.unlink(full)
                        removed += 1
                except OSError:
                    pass
    except Exception:
        pass

    # UserAssist：ROT13 编码的路径，只删匹配项
    try:
        import codecs
        import winreg
        base = r'Software\Microsoft\Windows\CurrentVersion\Explorer\UserAssist'
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base) as root:
            for index in range(winreg.QueryInfoKey(root)[0]):
                guid = winreg.EnumKey(root, index)
                try:
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                        fr'{base}\{guid}\Count', 0,
                                        winreg.KEY_READ | winreg.KEY_SET_VALUE) as count:
                        names = [winreg.EnumValue(count, i)[0]
                                 for i in range(winreg.QueryInfoKey(count)[1])]
                        for value_name in names:
                            if matches(codecs.decode(value_name, 'rot_13')):
                                try:
                                    winreg.DeleteValue(count, value_name)
                                    removed += 1
                                except OSError:
                                    pass
                except OSError:
                    continue
    except Exception:
        pass
    return f'removed {removed}'


def _install_artifacts(config, *, jitter=False, scrub_shell=False) -> list[str]:
    applied = []
    _install_log_sanitizer()
    applied.append('log-sanitize')
    applied.append('analytics:' + _artifacts_disable_analytics(config))
    applied.append('openvino:' + _artifacts_disable_openvino())
    applied.append('update:' + _artifacts_disable_update())
    applied.append('shortcuts:' + _artifacts_disable_shortcuts())
    if scrub_shell:
        # 高危: 会改用户 Recent 目录/注册表, 必须显式开启
        applied.append('shell:' + _artifacts_scrub_shell())
    if jitter:
        applied.append('jitter:legacy')
    return applied


# ===========================================================================
# 进程内 hook 层（process_hook）
# ===========================================================================
def _install_input_jitter(interaction_classes) -> list[str]:
    patched = []
    for cls in interaction_classes:
        for attr in ('send_key', 'click'):
            original = cls.__dict__.get(attr)
            if not callable(original) or getattr(original, _SFW_TAG, False):
                continue

            def make(orig):
                def jittered(self, *args, **kwargs):
                    time.sleep(random.uniform(0.002, 0.016))
                    return orig(self, *args, **kwargs)
                jittered._sfw_original = orig
                return jittered

            _record(cls, attr, make(original))
            patched.append(f'{cls.__name__}.{attr}')
    return patched


def _install_jitter_classes() -> list[str]:
    classes = []
    for name in ('ok.device.interaction_methods.pynput.PynputInteraction',
                 'ok.device.interaction_methods.post_message.PostMessageInteraction'):
        module_name, _, cls_name = name.rpartition('.')
        module = _get_module(module_name)
        if module is not None:
            cls = getattr(module, cls_name, None)
            if cls is not None:
                classes.append(cls)
    return _install_input_jitter(classes)


def _hook_post_message() -> str:
    win32gui = _get_module('win32gui')
    if win32gui is None:
        return 'n/a'
    current = getattr(win32gui, 'PostMessage', None)
    if current is None:
        return 'n/a'
    if getattr(current, _SFW_TAG, False):
        return 'already'

    def post_message(hwnd, message, wparam=0, lparam=0):
        time.sleep(random.uniform(0.002, 0.016))
        if native.post_message(int(hwnd), int(message), int(wparam), int(lparam)):
            return None
        return current(hwnd, message, wparam, lparam)

    post_message._sfw_original = current
    _record(win32gui, 'PostMessage', post_message)
    return 'syscall-or-export'


def _hook_send_input() -> str:
    genshin = _get_module('ok.device.interaction_methods.genshin')
    if genshin is None:
        return 'n/a'
    current = getattr(genshin, 'SendInput', None)
    if current is None:
        return 'n/a'
    if getattr(current, _SFW_TAG, False):
        return 'already'

    def send_input(count, pointer, size, _original=current):
        result = native.send_input_parts(count, pointer, size)
        return result if result else _original(count, pointer, size)

    send_input._sfw_original = current
    _record(genshin, 'SendInput', send_input)
    return 'syscall-or-export'


def _hook_block_input() -> str:
    if sys.platform != 'win32':
        return 'skipped'
    user32 = ctypes.windll.user32
    if getattr(user32, '_stealth_lite_block', False):
        return 'already'

    def block_input(enable):
        return True  # no-op：避免 BlockInput 这个自动化标志 API

    block_input._sfw_original = None
    _record(user32, 'BlockInput', block_input)
    user32._stealth_lite_block = True
    return 'no-op'


def _hook_window_probe() -> str:
    """对游戏进程只申请 PROCESS_QUERY_LIMITED_INFORMATION。"""
    patched = []
    for module_name in ('ok.util.win32_window', 'ok.util.window'):
        module = _get_module(module_name)
        if module is None or 'get_exe_by_hwnd' not in vars(module):
            continue
        current = vars(module)['get_exe_by_hwnd']
        if getattr(current, _SFW_TAG, False):
            continue

        def get_exe_by_hwnd(hwnd, _original=current):
            try:
                import win32gui
                import win32process
                if not win32gui.IsWindow(hwnd):
                    return '', '', ''
                _thread, pid = win32process.GetWindowThreadProcessId(hwnd)
                if pid <= 0:
                    return '', '', ''
                path = native.process_path(pid)
                name = os.path.basename(path) if path else ''
                cmdline = native.process_command_line(pid)
                return name, path, cmdline
            except Exception:
                return '', '', ''

        get_exe_by_hwnd._sfw_original = current
        _record(module, 'get_exe_by_hwnd', get_exe_by_hwnd)
        patched.append(module_name)
    return ','.join(patched) or 'n/a'


def _hook_capture_jitter() -> str:
    base = _get_module('ok.device.capture_methods.base')
    cls = getattr(base, 'BaseCaptureMethod', None)
    if cls is None:
        return 'n/a'
    current = getattr(cls, 'get_frame', None)
    if current is None:
        return 'n/a'
    if getattr(current, _SFW_TAG, False):
        return 'already'

    def get_frame(self, busy_wait=0, _original=current):
        frame = _original(self, busy_wait)
        if random.random() < 0.125:
            time.sleep(random.uniform(0.001, 0.006))
        return frame

    get_frame._sfw_original = current
    _record(cls, 'get_frame', get_frame)
    return 'wrapped'


def _install_process_hook(*, jitter=False) -> list[str]:
    applied = []
    applied.append('post_message:' + _hook_post_message())
    applied.append('send_input:' + _hook_send_input())
    applied.append('block_input:' + _hook_block_input())
    applied.append('window_probe:' + _hook_window_probe())
    applied.append('capture_jitter:' + _hook_capture_jitter())
    if jitter:
        applied.append('jitter:' + ','.join(_install_jitter_classes()))
    return applied


# ===========================================================================
# 影子运行时层（shadow_runtime）
# ===========================================================================
def _neutral_name(prefix: str) -> str:
    seed = hashlib.sha1(os.urandom(16)).hexdigest()[:4]
    return f'{prefix}-{seed}'


def _shadow_scrub_command_line() -> str:
    """PEB 命令行含产品名时改写成中性 loader 形式。"""
    raw = native.command_line()
    if not raw:
        return 'empty'
    if not _has_marker(raw):
        return 'clean'
    exe = os.path.abspath(sys.executable)
    replacement = f'"{exe}" "{_neutral_name("entry")}.py"'
    return 'rewritten' if native.set_command_line(replacement) else 'failed'


def _shadow_scrub_environment() -> str:
    """PEB 环境块：丢掉暴露产品的变量，PATH 类只删含标记的段。"""
    if sys.platform != 'win32':
        return 'skipped'
    app_dir = os.path.abspath(os.getcwd())
    entries = native.environment_entries()
    if not entries:
        return 'empty'
    kept = []
    dropped = 0
    for offset, name, value in entries:
        upper = name.upper()
        if any(upper.startswith(marker) for marker in _ENV_NAME_MARKERS):
            dropped += 1
            continue
        if upper in _ENV_PATH_LIKE:
            parts = [p for p in (value or '').split(';') if p]
            kept_parts = [p for p in parts
                          if not _has_marker(p)
                          and not (app_dir and app_dir.lower() in p.lower())]
            if len(kept_parts) != len(parts):
                value = ';'.join(kept_parts)
                dropped += 1
        elif _has_marker(value) or (app_dir and app_dir.lower() in (value or '').lower()):
            dropped += 1
            continue
        kept.append((offset, name, value))
    if dropped == 0:
        return 'clean'
    return 'rebuilt' if native.rebuild_environment(kept) else f'failed(dropped {dropped})'


def _shadow_scrub_cwd() -> str:
    """仅当当前目录含产品名时报告（不伪造不存在的影子路径）。"""
    raw = native.current_directory()
    if not raw:
        return 'empty'
    return 'marked' if _has_marker(raw) else 'clean'


def _shadow_unlink_modules(names) -> str:
    unlinked = []
    for name in names or ():
        try:
            if native.unlink_module(name):
                unlinked.append(name)
        except Exception:
            pass
    return ','.join(unlinked) if unlinked else 'none'


def _shadow_neutral_threads() -> str:
    base_init = threading.Thread.__init__
    if getattr(base_init, _SFW_TAG, False):
        return 'already'
    prefix = _neutral_name('Worker')

    def __init__(self, *args, **kwargs):
        base_init(self, *args, **kwargs)
        try:
            self.name = prefix + '-' + hashlib.sha1(
                str(self.name).encode('utf-8', 'ignore')).hexdigest()[:3]
        except Exception:
            pass

    __init__._sfw_original = base_init
    _record(threading.Thread, '__init__', __init__)
    return 'patched'


def _install_shadow_runtime(config) -> list[str]:
    applied = []
    applied.append('cmdline:' + _shadow_scrub_command_line())
    applied.append('env:' + _shadow_scrub_environment())
    applied.append('cwd:' + _shadow_scrub_cwd())
    applied.append('modules:' + _shadow_unlink_modules(('python312.dll', 'python3.dll')))
    applied.append('threads:' + _shadow_neutral_threads())
    return applied


# ===========================================================================
# 配置读取（含旧格式兼容）
# ===========================================================================
def config_path() -> str:
    """配置文件绝对路径（UI 与启动早期安装共用，避免两处路径漂移）。"""
    base = os.environ.get('APPDATA') or os.path.expanduser('~')
    return os.path.join(base, 'ok-ww-custom', 'stealth_lite.json')


def save_config(cfg: dict) -> str:
    """由设置界面写入配置。写全所有键，避免旧格式兼容分支误判。

    原子写（临时文件 + os.replace），不会留下半截 JSON。返回写入路径。
    """
    data = {
        'enable': bool(cfg.get('enable', True)),
        'only_pc_exe': bool(cfg.get('only_pc_exe', True)),
        'shadow_runtime': bool(cfg.get('shadow_runtime', False)),
        'process_hook': bool(cfg.get('process_hook', False)),
        'artifacts': bool(cfg.get('artifacts', False)),
        'scrub_shell_history': bool(cfg.get('scrub_shell_history', False)),
    }
    path = config_path()
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    temp = path + '.tmp'
    with open(temp, 'w', encoding='utf-8') as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    os.replace(temp, path)
    return path


def load_config() -> dict:
    """读配置。默认总开关开（基础防封）、only_pc_exe=true；读失败按默认，绝不抛异常。

    默认值说明：
    * ``enable`` 默认 **True** —— 基础防封默认开启。移植进来的 stealthfw 装在
      stealth_main.py（防封版启动器），它读这份配置的 ``enable`` 决定是否安装；
      默认开启后用户不需要先去设置页勾选，直接用「启动-防封版.cmd」即可。
    * 四个分层仍默认全关 —— 那是本模块自己实验性的低侵入层，不随默认开启一起装。
      stealthfw 自己提供完整实现（拟人化 P1~P4 + 影子运行时），优先级更高。

    旧格式（只有 enable/only_pc_exe，无任何层开关键）且 enable=true 时，
    自动启用 artifacts + process_hook 的"输入抖动"以还原 v1.9.x 行为；
    shadow_runtime 永远不因旧格式自动开启。
    """
    result = {
        'enable': True,
        'only_pc_exe': True,
        'shadow_runtime': False,
        'process_hook': False,
        'artifacts': False,
        'scrub_shell_history': False,
        '_legacy': False,
    }
    try:
        path = config_path()
        if not os.path.isfile(path):
            return result
        with open(path, 'r', encoding='utf-8') as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            return result
        result['enable'] = bool(data.get('enable', True))
        result['only_pc_exe'] = bool(data.get('only_pc_exe', True))
        result['scrub_shell_history'] = bool(data.get('scrub_shell_history', False))
        layer_keys = ('shadow_runtime', 'process_hook', 'artifacts')
        if any(key in data for key in layer_keys):
            for key in layer_keys:
                result[key] = bool(data.get(key, False))
        elif result['enable']:
            # 旧格式兼容：脱敏/遥测/输入抖动，不开影子运行时。
            result['artifacts'] = True
            result['process_hook'] = True
            result['_legacy'] = True
    except Exception:
        pass
    return result


def load_enabled() -> bool:
    return load_config()['enable']


def is_local_pc_exe(device_manager) -> bool:
    """当前是否为本地 PC 游戏客户端（鸣潮 Windows exe）。"""
    if device_manager is None:
        return False
    for flag in ('stream_window_mode', 'phone_mirror_mode', 'phone_mirror_engine_mode'):
        if getattr(device_manager, flag, False):
            return False
    try:
        if getattr(device_manager, 'in_child_session', False):
            return False
    except Exception:
        pass
    try:
        preferred = device_manager.get_preferred_device()
    except Exception:
        preferred = None
    if preferred is not None:
        if isinstance(preferred, dict):
            if str(preferred.get('device', '')).lower() == 'browser':
                return False
            if preferred.get('phone_mirror'):
                return False
        return True
    # Globals 在 device_manager.refresh() 之前做启动门禁，此时 device_dict 还是空的，
    # get_preferred_device() 必然返回 None；不能直接当成"非本地 PC"，否则本地 PC
    # 也会被误判跳过。回退看 devices.json 里保存的 preferred：空或 pc* 视为本地 PC，
    # browser / adb 序列号等非 pc 设备继续跳过（投屏/串流模式已由上面的 flag 拦掉）。
    try:
        saved = str(device_manager.config.get('preferred') or '').strip().lower()
    except Exception:
        saved = ''
    if not saved:
        return True
    return saved.startswith('pc')


def should_enable(device_manager, config: dict | None = None) -> bool:
    cfg = config or load_config()
    if not cfg['enable']:
        return False
    if cfg['only_pc_exe']:
        return is_local_pc_exe(device_manager)
    return True


# ===========================================================================
# 安装 / 回滚
# ===========================================================================
logger = logging.getLogger(__name__)


def _has_any_layer(cfg: dict) -> bool:
    return bool(cfg['shadow_runtime'] or cfg['process_hook'] or cfg['artifacts'])


def _stealthfw_owns() -> bool:
    """移植进来的 stealthfw 是否已经接管了运行时对象。

    stealthfw（OKWW-GB 防封层）在 stealth_main.py 里先装，改的是同一批对象
    （ok.util.window / 输入后端 / capture / logger / 快捷方式）。它打的标记是
    ``_sfw``，本模块用的是 ``_stealth_lite``。两者同时生效会互相覆盖——
    后装的会盖掉先装的，所以要判断让路。
    """
    try:
        import stealthfw
    except ImportError:
        return False
    try:
        if not stealthfw.installed():
            return False
    except Exception:
        return False
    return True


def install(config=None, *, enabled: bool, layers: dict | None = None) -> bool:
    """按层开关安装。enabled=false 时完全不动，返回 False。

    ``layers`` 可显式指定 ``shadow_runtime/process_hook/artifacts`` 三项布尔值
    （用于测试或调用方覆盖配置文件）；缺省时读 ``load_config()``。
    """
    with _state['lock']:
        if not enabled:
            return False
        if _state['enabled']:
            return True
        cfg = load_config()
        if layers:
            cfg.update({k: bool(v) for k, v in layers.items() if k in cfg})
        if not _has_any_layer(cfg):
            return False
        # stealthfw 已经接管时, 本层让路: 它是用户显式开启的防封层, 优先级更高,
        # 而且它的实现更完整(拟人化 P1~P4)。重复安装只会互相覆盖。
        if _stealthfw_owns():
            logger.info('stealth lite 让位给 stealthfw(已接管运行时对象)')
            return False

        legacy = bool(cfg.get('_legacy')) and not layers
        applied = {}
        try:
            if cfg['artifacts']:
                applied['artifacts'] = _install_artifacts(
                    config, jitter=legacy, scrub_shell=bool(cfg.get('scrub_shell_history')))
            if cfg['process_hook']:
                # 旧格式只装输入抖动；新格式装完整 hook 层。
                applied['process_hook'] = (
                    ['jitter:' + ','.join(_install_jitter_classes())]
                    if legacy else _install_process_hook(jitter=False))
            if cfg['shadow_runtime']:
                applied['shadow_runtime'] = _install_shadow_runtime(cfg)
        except Exception as exc:
            logger.warning(f'stealth_lite install partial failure: {exc}')

        _state['layers'] = applied
        _state['enabled'] = True
        return True


def install_input_jitter() -> None:
    """兼容旧调用：仅在 process_hook 层已启用时确保抖动已装。

    新格式 process_hook 在 install() 内已装好全部 hook；旧格式由 legacy 分支
    装好。此函数保留给可能在 install 之前单独调用的历史代码。
    """
    with _state['lock']:
        if not _state['enabled']:
            return
        if 'process_hook' in _state['layers']:
            return
        _state['layers']['process_hook'] = ['jitter:' + ','.join(_install_jitter_classes())]


def apply_now(config=None, *, device_manager=None) -> dict:
    """按当前配置热切换各层：先卸载再重装，不重启 ok-ww。

    只有**进程内可逆**的层能这样切换：``process_hook``（输入 syscall / 抖动 /
    BlockInput / 窗口探测 / 采集节拍）与 ``artifacts``（日志脱敏 / 遥测 / 更新检查 /
    快捷方式）。它们都是运行时属性替换, 有原函数可还原。

    ``shadow_runtime`` 改的是 PEB 命令行/环境块/模块链表/线程名——**进程级**,
    装上后没法干净还原, 所以它只在下次启动生效。

    stealthfw 在场时整体让路(它优先级更高且实现更完整), 这里不动它。

    返回 {'applied': [...], 'deferred': [...], 'stealthfw': bool}。
    """
    cfg = load_config()
    layers = {k: bool(cfg.get(k)) for k in ('shadow_runtime', 'process_hook', 'artifacts')}
    with _state['lock']:
        if _stealthfw_owns():
            return {'applied': [], 'deferred': [], 'stealthfw': True}
        # 卸载当前状态, 再按新配置重装(热切换的关键)。
        uninstall()
        if not cfg.get('enable'):
            return {'applied': [], 'deferred': [], 'stealthfw': False}
        # shadow_runtime 进程级不可逆 -> 留给下次启动, 这里不装。
        hot = {'shadow_runtime': False, 'process_hook': layers['process_hook'],
               'artifacts': layers['artifacts']}
        if not (hot['process_hook'] or hot['artifacts']):
            return {'applied': [], 'deferred': ['shadow_runtime'] if layers['shadow_runtime'] else [],
                    'stealthfw': False}
        install(config=config, enabled=True, layers=hot)
        applied = sorted(_state['layers'].keys())
        deferred = ['shadow_runtime'] if layers['shadow_runtime'] else []
        return {'applied': applied, 'deferred': deferred, 'stealthfw': False}


def uninstall() -> None:
    """逆序还原全部 patch（主要用于测试/关闭）。"""
    with _state['lock']:
        for module, attr, original in reversed(_state['restore']):
            try:
                if original is None:
                    # 标记为 None 的（如 BlockInput no-op）：尽量删掉动态属性
                    try:
                        delattr(module, attr)
                    except Exception:
                        pass
                    continue
                setattr(module, attr, original)
            except Exception:
                pass
        _state['restore'] = []
        _state['layers'] = {}
        _state['enabled'] = False
        try:
            native.restore()
        except Exception:
            pass
        # 清掉 ctypes.windll.user32 上的幂等标记
        if sys.platform == 'win32':
            try:
                if getattr(ctypes.windll.user32, '_stealth_lite_block', False):
                    delattr(ctypes.windll.user32, '_stealth_lite_block')
            except Exception:
                pass

def is_enabled() -> bool:
    return _state['enabled']


# ---- 句柄权限收敛工具（不主动 hook） ------------------------------------
def query_process_name(pid: int) -> str:
    """只读查询进程名：用 QUERY_LIMITED_INFORMATION，句柄即开即关。

    不读命令行、不读内存，避免对受保护游戏进程申请 PROCESS_VM_READ。
    非 Windows 或查询失败返回空串。
    """
    if sys.platform != 'win32' or not pid:
        return ''
    return native.process_name(pid)
