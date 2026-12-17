"""与 ok / pyappify 的全部对接点。

**这是本框架唯一碰别人代码的地方，且只做运行时属性替换**：不写文件、不打补丁、
退出即消失。``ok`` 包本身一个字节未改，删掉本包就能回到原版行为。

每一项都满足三个条件：
1. 目标函数/属性在调用点才解析（``from x import y`` 之后解析不到，必须 patch 模块属性）；
2. 每个替换都带 ``_sfw`` 标记，重复安装直接跳过；
3. 失败只记录，不抛出——应用照常运行。

对接清单
--------
====================  ====================================================  ==========================
步骤                  手段                                                  解决什么
====================  ====================================================  ==========================
``input``             ``win32gui.PostMessage`` 换成 syscall 直发            输入注入链路可被用户态钩子记录
``window_probe``      ``ok.util.window.get_exe_by_hwnd`` 换成低权限查询      对游戏进程要 ``PROCESS_VM_READ``
``logger``            ``ok.util.logger.config_logger`` 注入中性文件名        日志文件名 ``ok-script.log``
``mutex_owner``       ``ok.util.process`` 三个文件读写函数统一改名          ``%TEMP%\\ok-script-*.pid``
``shortcut``          ``pyappify.create_shortcut`` 注入 name/target/icon     ``ok-ww.lnk`` 指向安装目录
``overlay_class``     ``win32_gdi._window_class_name`` 改值                 覆盖层窗口类名可枚举
``analytics``         ``ok.util.Analytics.Analytics.__init__`` 置空          遥测上报
``legacy_input``      ``user32.BlockInput`` / ``genshin.SendInput`` 替换     旧后端的 ``BlockInput`` 特征
``capture_jitter``    ``BaseCaptureMethod.get_frame`` 包一层计数            采集节拍过于规律
``window_sweep``      后台线程周期扫描自身窗口                               主窗/覆盖层标题与截屏排除
====================  ====================================================  ==========================
"""

from __future__ import annotations

import ctypes
import importlib
import logging
import os
import sys
import threading

from stealthfw import enabled, naming, setting

logger = logging.getLogger("stealthfw.adapters")

_NEUTRAL_ICON = None  # 进程内绘制的中性窗口图标单例（懒生成）

_steps: list[tuple[str, str]] = []


def apply() -> str:
    """按列表顺序打上所有对接点。"""
    for name, func in (
        ("input", patch_post_message),
        ("window_probe", patch_window_probe),
        ("logger", patch_logger),
        ("mutex_owner", patch_mutex_owner),
        ("shortcut", patch_shortcut),
        ("settings_cleanup", cleanup_launcher_settings),
        ("overlay_class", patch_overlay_class),
        ("window_title", patch_window_title),
        ("window_icon", patch_window_icon),
        ("analytics", patch_analytics),
        ("legacy_input", patch_legacy_input),
        ("capture_jitter", patch_capture_jitter),
        ("task_wait_jitter", patch_task_wait_jitter),
        ("dc_cleanup", patch_dc_cleanup),
        ("window_sweep", install_window_sweep),
    ):
        try:
            detail = func()
        except Exception as error:  # noqa: BLE001
            detail = f"failed({type(error).__name__}: {error})"
            logger.debug("adapter %s failed", name, exc_info=True)
        _steps.append((name, str(detail)))
    return " ".join(f"{name}:{detail}" for name, detail in _steps)


def applied() -> list[tuple[str, str]]:
    return list(_steps)


# --------------------------------------------------------------------------
# 1. 输入注入：win32gui.PostMessage -> 私有 syscall 存根
# --------------------------------------------------------------------------
def patch_post_message() -> str:
    import win32gui

    from stealthfw import input_guard

    current = win32gui.PostMessage
    if getattr(current, "_sfw", False):
        return "already"
    original = current

    def post_message(hwnd, message, wparam=0, lparam=0):
        try:
            input_guard.post_message(int(hwnd), int(message), int(wparam), int(lparam))
        except Exception:
            logger.debug("syscall PostMessage failed, using export", exc_info=True)
            return original(hwnd, message, wparam, lparam)
        return None

    post_message._sfw = True
    post_message._sfw_original = original
    win32gui.PostMessage = post_message
    direct = bool(setting("input.direct_syscall", True))
    return "syscall" if direct and input_guard.stub_ready() else "export"


# --------------------------------------------------------------------------
# 2. 外部进程探测：只申请 PROCESS_QUERY_LIMITED_INFORMATION
# --------------------------------------------------------------------------
def patch_window_probe() -> str:
    import win32gui
    import win32process

    from stealthfw import proc_guard

    # ok-ww v3.8.23 起实现搬到了 ok.util.win32_window，ok.util.window 只做
    # PEP 562 转发（内部调用点用的是 win32_window 的模块全局），所以两个模块
    # 都要看一遍：只 patch 真正定义了该函数的那一个。
    holders = []
    for module_name in ("ok.util.win32_window", "ok.util.window"):
        module = sys.modules.get(module_name)
        if module is None:
            try:
                module = importlib.import_module(module_name)
            except Exception:  # noqa: BLE001 - 旧版本没有这个模块
                continue
        if "get_exe_by_hwnd" in vars(module):
            holders.append(module)
    if not holders:
        return "missing"
    current = vars(holders[0]).get("get_exe_by_hwnd")
    if getattr(current, "_sfw", False):
        return "already"

    def get_exe_by_hwnd(hwnd, with_cmdline=True):
        try:
            if not win32gui.IsWindow(hwnd):
                return "", "", ""
            _thread, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid <= 0:
                return "", "", ""
            path = proc_guard.exe_path(pid)
            name = os.path.basename(path) if path else ""
            cmdline = proc_guard.command_line(pid) if with_cmdline else ""
            return name, path, cmdline
        except Exception:
            return "", "", ""

    get_exe_by_hwnd._sfw = True
    get_exe_by_hwnd._sfw_original = current
    for module in holders:
        module.get_exe_by_hwnd = get_exe_by_hwnd
    return "limited-access:" + ",".join(module.__name__ for module in holders)


# --------------------------------------------------------------------------
# 3. 日志文件名
# --------------------------------------------------------------------------
def patch_logger() -> str:
    from ok.util import logger as ok_logger

    current = ok_logger.config_logger
    if getattr(current, "_sfw", False):
        return "already"
    baseline = naming.get("log_basename") or "runtime"

    def config_logger(config=None, name=None):
        return current(config, baseline)

    config_logger._sfw = True
    config_logger._sfw_original = current
    ok_logger.config_logger = config_logger
    return baseline


# --------------------------------------------------------------------------
# 4. 单实例互斥体的临时文件
# --------------------------------------------------------------------------
def patch_mutex_owner() -> str:
    from ok.util import process as ok_process

    prefix = naming.get("temp_prefix") or "session"

    def disguise(path):
        if not isinstance(path, str):
            return path
        return path.replace("ok-script-", prefix + "-").replace(".pid", ".tmp")

    patched = []
    for attr in ("_read_owner_info", "_read_owner_pid", "_retain_mutex"):
        current = getattr(ok_process, attr, None)
        if current is None or getattr(current, "_sfw", False):
            continue
        if attr == "_retain_mutex":
            def wrapper(handle, owner_file, gui=False, _original=current):
                return _original(handle, disguise(owner_file), gui)
        else:
            def wrapper(owner_file, *args, _original=current, **kwargs):
                return _original(disguise(owner_file), *args, **kwargs)
        wrapper._sfw = True
        wrapper._sfw_original = current
        setattr(ok_process, attr, wrapper)
        patched.append(attr)
    return ",".join(patched) or "nothing-to-patch"


# --------------------------------------------------------------------------
# 5. 快捷方式
# --------------------------------------------------------------------------
def _shadow_shortcut_kwargs() -> dict:
    import pyappify  # noqa: F401 - 只为确认可用
    root = naming.get("shadow_dir")
    exe = naming.get("exe_name")
    loader = naming.get("loader_name")
    if not (root and exe and loader):
        return {}
    host = os.path.join(root, exe)
    entry = os.path.join(root, loader)
    if not (os.path.isfile(host) and os.path.isfile(entry)):
        return {}
    kwargs = {
        "name": os.path.splitext(exe)[0],
        "target": host,
        "arguments": f'"{entry}"',
        "working_dir": os.path.join(root, "app"),
    }
    icon = os.path.join(root, "app", "icons", "icon.ico")
    if os.path.isfile(icon):
        kwargs["icon"] = icon
    return kwargs


def patch_shortcut() -> str:
    import pyappify

    current = pyappify.create_shortcut
    if enabled("artifacts.disable_shortcuts", False):
        # 启动入口只留 MCWW 启动.cmd：不让程序每次启动往桌面/开始菜单写 lnk
        # （它按进程名命名，还会因为一次提权启动多出一个 "xxx (Admin)"）。
        if getattr(current, "_sfw_disabled", False):
            return "already-off"

        def create_shortcut(*args, **kwargs):
            return []

        create_shortcut._sfw_disabled = True
        create_shortcut._sfw_original = current
        pyappify.create_shortcut = create_shortcut
        return "disabled"
    if getattr(current, "_sfw", False):
        return "already"
    overrides = _shadow_shortcut_kwargs()
    if not overrides:
        return "shadow-not-ready"

    def create_shortcut(*args, **kwargs):
        for key, value in overrides.items():
            kwargs.setdefault(key, value)
        return current(*args, **kwargs)

    create_shortcut._sfw = True
    create_shortcut._sfw_original = current
    pyappify.create_shortcut = create_shortcut
    return overrides["name"]


def disable_shortcut_options() -> str:
    """设置页的"创建快捷方式"开关随 ``disable_shortcuts`` 一起失效。

    ``GlobalConfig.shortcut_supported()`` 只判 ``pyappify.create_shortcut`` 是否
    callable，而 disable 分支的 no-op 包装仍是 callable——设置页照常显示
    "创建开始菜单/桌面快捷方式"两个开关且默认开启，实际却永远不创建
    （2026-12-16 用户指出）。把判定函数一并替换成恒 False 后，
    ``register_basic_options`` 会按其既有的"不支持则隐藏"逻辑把两个开关隐藏。
    必须在 OK 构造之前调用（``configure`` 时点），注册时才会读到替换后的结果。
    """
    from ok.util import GlobalConfig

    if getattr(GlobalConfig.shortcut_supported, "_sfw_off", False):
        return "already"

    def shortcut_supported():
        return False

    shortcut_supported._sfw_off = True
    GlobalConfig.shortcut_supported = shortcut_supported
    return "off"


def cleanup_launcher_settings() -> str:
    """隐藏依附原版 pyappify 启动器（Studio Console）的设置项。

    原版 ok-ww 由启动器托管：登录自启、启动器装更新、启动器进程管理，所以
    设置页的「应用启动器」组才有意义。okwwgb 的唯一入口是「OKWW-GB 启动.cmd」
    （直启 python，无启动器进程，更新走自家更新卡片），整组设置全是死的
    （2026-12-16 维护者确认删除）：

    * 「自动启动 Studio Console」——没有 Studio Console 可自启
    * 「自动更新」——启动器不参与 okwwgb 的更新链路
    * 「打开启动器」——只会弹出官方启动器界面，与自有更新机制并存徒增困惑
    * 「启动后关闭启动器」——Basic Options 里残留的同名项一并隐藏

    必须在 install() 阶段（adapters.apply）执行，不能放 configure()：
    config.py 在 configure 之前导入并预创建 basic_config_option
    （config.py:129 create_basic_options 快照），OK 初始化会先注册这个旧对象，
    register_basic_options 复用它——configure 时点打补丁拦不住那条 UI 路径
    （2026-12-16 真机 22:05 会话实证：启动器组消失但开关仍在应用组）。
    """
    from ok.util import GlobalConfig

    # 返回 None → register_app_launcher_options 直接跳过整组注册
    GlobalConfig.create_app_launcher_options = lambda *args, **kwargs: None
    # 无启动器进程，「启动后关闭启动器」也没有意义；hidden=True 会被
    # _apply_basic_option_groups 保留（见快捷方式隐藏的同一机制）
    GlobalConfig._basic_options_type[GlobalConfig.KILL_LAUNCHER_AFTER_START] = {'hidden': True}
    return "launcher-options-off"


# --------------------------------------------------------------------------
# 6. 覆盖层窗口类名
# --------------------------------------------------------------------------
def patch_overlay_class() -> str:
    import ok.ui.overlay.win32_gdi as overlay

    target = naming.get("overlay_class")
    if not target:
        return "no-name"
    original = getattr(overlay, "_window_class_name", "")
    if original == target:
        return "already"
    overlay._window_class_name = target
    return f"{original} -> {target}"


# --------------------------------------------------------------------------
# 6b. 窗口标题源头收敛（v3：Qt 层包装，根治版本号泄漏）
# --------------------------------------------------------------------------
def patch_window_title() -> str:
    """包装 ``QWidget.setWindowTitle`` / ``QWindow.setTitle``：应用设置的任何
    标题只要带产品关键词或版本号（``Recorder v3.8.30.21 China``）就换成中性名。

    为什么巡检不够：Qt 内部始终持有原始标题串，换页签/窗口激活/FrameChanged
    都会重设 native title——后台线程追着改永远慢一拍（2026-12-14 真机复盘：
    巡检在跑、单测全过，任务管理器里标题依旧带版本号）。在源头把写入值
    换成中性名才是根治；``window_sweep`` 保留作兜底。

    普通对话框标题（"错误"、"确认"）不含关键词/版本号，原样保留。
    """
    try:
        from PySide6.QtGui import QWindow
        from PySide6.QtWidgets import QWidget
    except Exception:
        return "no-qt"
    neutral = setting("window.title") or naming.get("gui_title") or ""
    if not neutral:
        return "no-name"
    from stealthfw.win_guard import _title_needs_disguise

    done = []
    for cls, method in ((QWidget, "setWindowTitle"), (QWindow, "setTitle")):
        original = getattr(cls, method, None)
        if original is None:
            continue
        if getattr(original, "_sfw", False):
            continue

        def wrapper(self, title, *args, _orig=original, _neutral=neutral, _check=_title_needs_disguise, **kwargs):
            try:
                if isinstance(title, str) and _check(title):
                    title = _neutral
            except Exception:
                pass
            return _orig(self, title, *args, **kwargs)

        wrapper._sfw = True
        wrapper.__name__ = method
        setattr(cls, method, wrapper)
        done.append(cls.__name__)
    if not done:
        return "already"
    return f"guarded {'+'.join(done)} -> {neutral}"


# --------------------------------------------------------------------------
# 6c. 窗口图标中性化（v3.8.30.23）：任务管理器/Alt+Tab/标题栏显示的窗口图标
# --------------------------------------------------------------------------
def patch_window_icon() -> str:
    """包装 ``QWidget.setWindowIcon`` / ``QWindow.setIcon``：任何窗口图标都换成
    进程内绘制的通用中性图标（圆角方块，无任何产品/语言标识）。

    为什么不在 exe 层解决：exe 的图标资源已由 verres 换成 conhost 的
    （Explorer/任务管理器进程条目用它），但 Qt 窗口图标是应用代码显式设置的
    （可能是原产品 logo）——源头包装与窗口标题同款思路。
    """
    try:
        from PySide6.QtGui import QIcon, QWindow, QPixmap
        from PySide6.QtWidgets import QWidget
    except Exception:
        return "no-qt"

    done = []
    for cls, method in ((QWidget, "setWindowIcon"), (QWindow, "setIcon")):
        original = getattr(cls, method, None)
        if original is None:
            continue
        if getattr(original, "_sfw", False):
            continue

        def wrapper(self, icon=None, *args, _orig=original, **kwargs):
            # 图标**在调用时**才构建：QPixmap 在 QApplication 创建前实例化会让
            # Qt 直接 abort（apply 阶段 Qt 还没起来，setWindowIcon 调用都在其后）。
            neutral = _neutral_icon()
            if neutral is None:
                return _orig(self, icon, *args, **kwargs)
            return _orig(self, neutral, *args, **kwargs)

        wrapper._sfw = True
        wrapper.__name__ = method
        setattr(cls, method, wrapper)
        done.append(cls.__name__)
    if not done:
        return "already"
    return f"guarded {'+'.join(done)} -> neutral"


def _neutral_icon():
    """进程内绘制的中性图标（32x32 圆角方块），全局单例。

    只能在 QApplication 存在后调用（QPixmap 硬约束，否则 Qt abort）。
    """
    global _NEUTRAL_ICON
    if _NEUTRAL_ICON is not None:
        return _NEUTRAL_ICON
    try:
        from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QPen
        from PySide6.QtWidgets import QApplication
        if QApplication.instance() is None:
            return None
        pixmap = QPixmap(32, 32)
        pixmap.fill(QColor(0, 0, 0, 0))
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(96, 106, 116))
        painter.setPen(QPen(QColor(64, 70, 76), 1.5))
        painter.drawRoundedRect(3, 3, 26, 26, 6, 6)
        painter.end()
        icon = QIcon(pixmap)
        _NEUTRAL_ICON = icon
        return icon
    except Exception:
        logger.debug("neutral icon build failed", exc_info=True)
        return None


# --------------------------------------------------------------------------
# 7. 遥测
# --------------------------------------------------------------------------
def patch_analytics() -> str:
    from ok.util.Analytics import Analytics

    if getattr(Analytics.__init__, "_sfw", False):
        return "already"

    def __init__(self, *args, **kwargs):
        self.report_url = None
        self.app_config = {}
        self.device_manager = None
        self._config = None
        self._user_properties = None
        self._fv = 1
        self.disabled = True

    __init__._sfw = True
    Analytics.__init__ = __init__
    Analytics.send_alive = lambda self, *a, **k: None
    return "disabled"


# --------------------------------------------------------------------------
# 8. 旧输入后端（Genshin / PyDirect）里的高风险调用
# --------------------------------------------------------------------------
def patch_legacy_input() -> str:
    from stealthfw import input_guard

    patched = []
    user32 = ctypes.windll.user32
    if not getattr(user32, "_sfw_block_input", False):
        user32.BlockInput = lambda enable: input_guard.block_input(bool(enable))
        user32._sfw_block_input = True
        patched.append("BlockInput")
    try:
        import ok.device.interaction_methods.genshin as genshin
        if not getattr(genshin.SendInput, "_sfw", False):
            original = genshin.SendInput

            def send_input(count, pointer, size, _original=original):
                try:
                    return input_guard.send_input_parts(count, pointer, size)
                except Exception:
                    return _original(count, pointer, size)

            send_input._sfw = True
            send_input._sfw_original = original
            genshin.SendInput = send_input
            patched.append("SendInput")
    except Exception as error:
        logger.debug("genshin backend not patched: %s", error)
    return ",".join(patched) or "nothing-to-patch"


# --------------------------------------------------------------------------
# 9. 采集节拍
# --------------------------------------------------------------------------
def patch_capture_jitter() -> str:
    from ok.device.capture_methods.base import BaseCaptureMethod

    from stealthfw import capture_guard

    current = BaseCaptureMethod.get_frame
    if getattr(current, "_sfw", False):
        return "already"

    def get_frame(self, busy_wait=0):
        frame = current(self, busy_wait)
        capture_guard.tick()
        return frame

    get_frame._sfw = True
    get_frame._sfw_original = current
    BaseCaptureMethod.get_frame = get_frame
    return "wrapped"


# --------------------------------------------------------------------------
# 9b. 任务等待随机化（只加不减：任务编排层的衔接等待节奏）
# --------------------------------------------------------------------------
def patch_task_wait_jitter() -> str:
    """包装 ``TaskExecutor.sleep``：对较长的任务衔接等待只加不减地放大随机量。

    所有任务的衔接等待都汇于 ``TaskExecutor.sleep``——固定节拍的等待本身就是
    可识别特征（输入侧已有 input_guard human_delay，采集节拍已有 capture_jitter，
    这里补齐任务编排层）。只加不减：功能性等待不会被缩短，任务逻辑没有硬性
    上限风险；debug_mode 保持精确（调试需要确定性）；短等待不抖
    （behavior.task_wait_min_wait，默认 2s）。幅度可调
    （behavior.task_wait_max_extra，默认 25%）。
    """
    import random as _random
    from ok.task.TaskExecutor import TaskExecutor

    current = TaskExecutor.sleep
    if getattr(current, "_sfw", False):
        return "already"

    rng = _random.Random()

    def sleep(self, timeout: float):
        try:
            if timeout and not getattr(self, "debug_mode", False):
                # 注意不能用 `setting(...) or 默认值`——0 是合法配置（关掉抖动/
                # 阈值归零），会被 falsy 吞掉回退到默认（2026-12-17 实测踩坑）
                min_raw = setting("behavior.task_wait_min_wait")
                min_wait = 2.0 if min_raw is None else float(min_raw)
                extra_raw = setting("behavior.task_wait_max_extra")
                max_extra = 0.25 if extra_raw is None else float(extra_raw)
                if timeout >= min_wait and max_extra > 0:
                    # Beta(1.2, 4) 偏左重尾：多数只加 5% 左右，偶尔顶到上限——
                    # 比均匀分布更接近人类任务间隔的统计形态（P2 优化）
                    factor = min(rng.betavariate(1.2, 4.0) * 0.6, 1.0)  # 截断到上限
                    timeout = timeout + timeout * factor * max_extra
                else:
                    # 短等待第二档（P4，v3.8.31.03）：[min_wait/4, min_wait) 的
                    # 等待加 0~8% 极小抖动——0.5s 最多多 40ms，在人类操作误差
                    # 之内（随机化只加不减，不会出现"界面没出来就往下识别"），
                    # 但足以打散 0.5s/1.0s 固定值的统计聚集。0.5s 以下的微
                    # 等待不碰。behavior.task_wait_short_extra 可调（0=关）。
                    short_min = min_wait / 4.0
                    short_raw = setting("behavior.task_wait_short_extra")
                    short_max = 0.08 if short_raw is None else float(short_raw)
                    if timeout >= short_min and short_max > 0:
                        factor = min(rng.betavariate(1.2, 4.0) * 0.6, 1.0)
                        timeout = timeout + timeout * factor * short_max
        except Exception:
            logger.debug("task wait jitter skipped", exc_info=True)
        return current(self, timeout)

    sleep._sfw = True
    sleep._sfw_original = current
    TaskExecutor.sleep = sleep
    return "wrapped"


# --------------------------------------------------------------------------
# 10. 自身窗口巡检（替代修改 ok/__init__.py 的 show 钩子）
# --------------------------------------------------------------------------
_sweep_started = False


def install_window_sweep() -> str:
    global _sweep_started
    if _sweep_started:
        return "already"
    if not enabled("integrate.window_sweep", True):
        return "off"
    interval = float(setting("window.sweep_seconds", 5.0) or 5.0)
    _sweep_started = True

    def run():
        from stealthfw import win_guard
        # 前 20 秒密集扫描（Qt 会陆续创建主窗、托盘、覆盖层），之后降频
        for _ in range(40):
            try:
                win_guard.harden_own_windows()
            except Exception:
                logger.debug("window sweep failed", exc_info=True)
            threading.Event().wait(0.5)
        while True:
            threading.Event().wait(interval)
            try:
                win_guard.harden_own_windows()
            except Exception:
                logger.debug("window sweep failed", exc_info=True)

    thread = threading.Thread(target=run, name="window-sweep", daemon=True)
    thread.start()
    return f"every {interval}s"


# --------------------------------------------------------------------------
# 11. 启动时的自动更新检查（ok-ww v3.8.23 新增）
# --------------------------------------------------------------------------
def patch_root_heal() -> str:
    """app 启动 5 秒后后台自愈安装根（v3.8.30.15）。

    heal 代码随 app 文件走（软件内更新必达），因此无论哪一代 applier 装的机器、
    走的是增量还是整包，第一次启动 .15+ 后根级文件/stealth 树都会被修到与最新
    发行包一致——不再依赖"下一代 applier 才生效"。
    """
    try:
        import threading
        import time as _time
        from stealthfw import shadow as _shadow

        def _heal_worker():
            try:
                _time.sleep(5)
                result = _shadow.heal_install_from_app_file()
                logger.info("stealthfw: root heal -> %s", result)
            except Exception as error:  # noqa: BLE001
                logger.debug("stealthfw: root heal failed: %s", error)

        threading.Thread(target=_heal_worker, daemon=True).start()
        return "root-heal-thread-on"
    except Exception:  # noqa: BLE001
        return "failed"


def patch_auto_notify() -> str:
    """启动/检查后的版本提示（用户要求：有新版弹窗可跳转，无新版也提示）。

    - 有新版本：原生链路（update_card.new_version_available → 主窗口 toast）
      已覆盖；这里再给 toast 补一个「去更新」动作，点击跳到「关于」页。
    - 无新版本：检查完成后 toast「已是最新版本」（每次运行只提示一次）。
    """
    try:
        from ok.ui.qt.about.UpdateCard import UpdateCard
    except Exception:  # noqa: BLE001
        return "missing"
    if getattr(UpdateCard.__init__, "_sfw_notify", False):
        return "already"

    original = UpdateCard.__init__

    def patched(self, current_version, pyappify_module, *args, **kwargs):
        original(self, current_version, pyappify_module, *args, **kwargs)
        try:
            from ok.ui.qt.kit.feedback import show_toast

            state = {"toast_shown": False}

            def on_availability(available):
                try:
                    if available:
                        state["toast_shown"] = False
                        return
                    if state["toast_shown"]:
                        return
                    state["toast_shown"] = True
                    window = self.window()
                    show_toast(window, f"已是最新版本（{current_version}），无需更新。",
                               title="检查更新", duration=4000)
                except Exception:  # noqa: BLE001
                    logger.debug("stealthfw: up-to-date toast failed", exc_info=True)

            self.update_available_changed.connect(on_availability)
            self.new_version_available.connect(lambda version: _new_version_toast(self, version))
        except Exception:  # noqa: BLE001
            logger.debug("stealthfw: auto notify not wired", exc_info=True)

    patched._sfw_notify = True
    UpdateCard.__init__ = patched
    return "added"


def _new_version_toast(card, version):
    """发现新版本：toast 带「去更新」按钮，点击跳到「关于」页。"""
    try:
        from ok.ui.qt.kit.feedback import show_toast

        window = card.window()
        about_tab = getattr(window, "about_tab", None)

        def go():
            try:
                window.switch_to(about_tab)
            except Exception:  # noqa: BLE001
                logger.debug("stealthfw: switch to about failed", exc_info=True)

        show_toast(window, f"发现新版本 {version}（当前 {card.current_version}），"
                           "可一键增量更新。", title="应用更新", duration=0,
                   action=("去更新", go))
    except Exception:  # noqa: BLE001
        logger.debug("stealthfw: new version toast failed", exc_info=True)


def patch_note_trim() -> str:
    """软件内更新卡片只展示**版本更新内容**。

    Release 正文 = 更新内容 + `---` 分隔线 + 「下载与使用 / 校验说明」。卡片
    （ChangeLogView）原来把全文原样展示，又长又乱（用户实测反馈）。这里给
    ``pyappify.entry_notes`` 加一层截断：遇到 `---` 分隔线（即下载与校验说明的
    起点）就丢弃后面的行。Release 页保持全文不变。
    """
    import pyappify
    import pyappify.versions as _versions

    if getattr(pyappify.entry_notes, "_sfw_trim", False):
        return "already"
    original = pyappify.entry_notes

    def trimmed(entry, language=None):
        notes = original(entry, language)
        if not isinstance(notes, list):
            return notes
        out = []
        for line in notes:
            if str(line).strip() == "---":
                break
            out.append(line)
        return out

    trimmed._sfw_trim = True
    pyappify.entry_notes = trimmed
    _versions.entry_notes = trimmed
    return "added"


def patch_source_selector() -> str:
    """在「应用更新」卡片上补一个「更新源」下拉框（WWA 式）。

    官方 UpdateCard 没有源选择 UI，pyappify 后端却有 set_update_source
    （github / http / mirrorchyan，空串恢复自动）。卡片构建完成后往
    controls_layout 里加一个 ComboBox：自动 / GitHub / 国内镜像（CNB→AtomGit）。
    多于一个源才显示；设置写入 update-settings.json，重启后仍生效。
    """
    try:
        from ok.ui.qt.about.UpdateCard import UpdateCard
    except Exception:  # noqa: BLE001 - UI 结构变化时静默跳过
        return "missing"
    if getattr(UpdateCard.__init__, "_sfw_source", False):
        return "already"

    original = UpdateCard.__init__

    def patched(self, current_version, pyappify_module, *args, **kwargs):
        original(self, current_version, pyappify_module, *args, **kwargs)
        try:
            from PySide6.QtWidgets import QLabel

            from ok.ui.qt.kit.inputs import ComboBox
            from pyappify import package_update as pu

            info = pu.get_update_sources()
            types = list(dict.fromkeys(info.get("sources") or []))
            if len(types) < 2:
                return
            labels = {"github": "GitHub", "http": "国内镜像", "mirrorchyan": "MirrorChyan"}
            combo = ComboBox(parent=self)
            combo.addItem("自动")
            for item in types:
                combo.addItem(labels.get(item, item))
            selected = info.get("selected") if info.get("chosen") else None
            if selected in types:
                combo.setCurrentIndex(1 + types.index(selected))

            def on_change(index):
                try:
                    pu.set_update_source("" if index <= 0 else types[index - 1])
                    logger.info("stealthfw: update source set to %s",
                                "auto" if index <= 0 else types[index - 1])
                except Exception:  # noqa: BLE001 - 设置失败不阻塞界面
                    logger.debug("stealthfw: set_update_source failed", exc_info=True)

            combo.currentIndexChanged.connect(on_change)
            self.controls_layout.addWidget(QLabel("更新源"))
            self.controls_layout.addWidget(combo)
            # 「检查测试版本」复选框：本包不发布预发布版，用户明确要求移除入口。
            # 只隐藏不销毁——官方 _set_busy 仍引用它，deleteLater 会让检查更新
            # 一点就崩（libshiboken: Internal C++ object already deleted，实测）。
            test_box = getattr(self, "test_version_checkbox", None)
            if test_box is not None:
                test_box.setVisible(False)
        except Exception:  # noqa: BLE001 - 卡片结构异常时不阻塞
            logger.debug("stealthfw: source selector not added", exc_info=True)

    patched._sfw_source = True
    UpdateCard.__init__ = patched
    return "added"


def _package_install_dir() -> str | None:
    """zip 安装的 app 目录（含 ``pyappify-package.json``），不是 zip 安装返回 None。

    官方的 ``package_update.find_app_dir`` 按 ``sys.executable`` 往上找 python/
    目录——zip 安装（裸 python）能找到；**影子运行时宿主是 ConsoleHost.exe，
    影子目录里没有 python/，会找不到而误判成开发目录**，更新卡片因此整块消失
    （v3.8.28.10 用户实测）。所以这里补两个穿透 `app` 联接后的真实安装位置：
    stealthfw 模块自身的 realpath、进程 cwd 的 realpath，逐级向上找清单。
    找到后顺手设置官方支持的 ``PYAPPIFY_PACKAGE_DIR``，让更新器内部所有定位
    （版本列表 / 下载 / 应用）在影子运行时里同样可用。
    """
    try:
        from pyappify import package_update  # noqa: PLC0415

        found = package_update.find_app_dir()
        if found:
            return found
    except Exception:  # noqa: BLE001 - 无 pyappify 时继续用下面的穿透定位
        pass
    from pathlib import Path

    starts = [os.path.abspath(__file__), os.getcwd()]
    seen = set()
    # ok 框架会把应用搬进 <安装根>\runtime\data\apps\runtime\ 这样的副本里运行，
    # 副本里没有清单；所以除了“本级就是 app 目录”，还要在向上每一层探测
    # <层>\ok-ww\data\apps\ok-ww\pyappify-package.json（穿过 runtime 副本定位真实安装）。
    for start in starts:
        try:
            p = Path(os.path.realpath(start)).resolve()
        except OSError:
            continue
        for _ in range(10):
            key = str(p).lower()
            if key in seen:
                break
            seen.add(key)
            if (p / "pyappify-package.json").is_file():
                return str(p)
            nested = p / "ok-ww" / "data" / "apps" / "ok-ww" / "pyappify-package.json"
            if nested.is_file():
                return str(nested.parent)
            if p.parent == p:
                break
            p = p.parent
    return None


def patch_update_check() -> str:
    """按安装形态分流的更新入口控制。

    - **zip 安装**（app 目录带 ``pyappify-package.json`` 清单）：更新源已指向
      本项目仓库，包内代码/补丁/工坊插件都在清单里，软件内更新只会把它们换成
      我们发布的新版，**保留**「关于」页更新卡片供用户增量更新；只把启动时的
      自动检查关掉（避免 gettext 在 UI 语言未落定时被置成 Failed）。
    - **git 仓库运行**（开发机/源码目录，无清单）：更新器会把工作树切到别的
      tag，对开发是破坏性的——三处全断：启动检查、``UpdateCard.check_for_updates``、
      ``pyappify.get_version_list``（AboutTab 不再建更新卡片）。

    全部是运行时替换，退出即失效。
    """
    if not enabled("artifacts.disable_update", True):
        return "off"

    install_dir = _package_install_dir()
    package_install = install_dir is not None
    if package_install and install_dir:
        # 影子运行时里官方定位会失败：把真实安装目录交给更新器内部所有调用
        os.environ["PYAPPIFY_PACKAGE_DIR"] = install_dir

    if package_install:
        # zip 安装：保留卡片与手动检查，只关启动自动检查。
        try:
            from ok.ui.qt.MainWindow import MainWindow  # noqa: PLC0415

            current = getattr(MainWindow, "_startup_update_check", None)
            if current is not None and not getattr(current, "_sfw", False):
                # 启动自动检查：不再彻底禁用（v3.8.30.09 起），改为**延迟 15 秒**执行
                # 原生检查——原生链路自带「发现新版本」toast 与卡片状态；延迟能避开
                # 最初禁用时遇到的 gettext 在 UI 语言未落定时被置 Failed 的问题。
                from PySide6.QtCore import QTimer

                def _startup_update_check(self):
                    QTimer.singleShot(8000, lambda: current(self))

                _startup_update_check._sfw = True
                _startup_update_check._sfw_original = current
                MainWindow._startup_update_check = _startup_update_check
            patch_source_selector()
            patch_note_trim()
            patch_auto_notify()
            patch_root_heal()
            return "zip-update-card-on(startup-15s)"
        except Exception as error:  # noqa: BLE001
            return f"zip-partial({type(error).__name__})"

    # 非 zip 安装（git 开发机）：三处全断。
    try:
        from ok.ui.qt.MainWindow import MainWindow  # noqa: PLC0415
    except Exception as error:  # noqa: BLE001
        return f"missing({type(error).__name__})"

    current = getattr(MainWindow, "_startup_update_check", None)
    if current is not None and not getattr(current, "_sfw", False):
        def _startup_update_check(self):
            logger.info("startup update check skipped: this build is updated by hand")

        _startup_update_check._sfw = True
        _startup_update_check._sfw_original = current
        MainWindow._startup_update_check = _startup_update_check

    # 卡片层兜底：任何路径调 check_for_updates 都不发请求。
    try:
        from ok.ui.qt.about.UpdateCard import UpdateCard  # noqa: PLC0415

        card_current = getattr(UpdateCard, "check_for_updates", None)
        if card_current is not None and not getattr(card_current, "_sfw", False):
            def _no_check(self, *args, **kwargs):
                logger.info("update check disabled (manual downloads only)")
                return None

            _no_check._sfw = True
            _no_check._sfw_original = card_current
            UpdateCard.check_for_updates = _no_check
    except Exception:  # noqa: BLE001 - 不同版本 UI 结构可能不同，缺了就跳过
        logger.debug("update card not patchable", exc_info=True)

    # 让 AboutTab 认为在线版本接口不存在，从而不创建「应用更新」整块。
    try:
        import pyappify  # noqa: PLC0415

        original = getattr(pyappify, "get_version_list", None)
        if callable(original):
            pyappify._sfw_get_version_list_original = original
            pyappify.get_version_list = None
    except Exception:  # noqa: BLE001
        logger.debug("pyappify not patchable", exc_info=True)

    return "disabled(ui+startup)" if current is not None else "ui-only"


# --------------------------------------------------------------------------
# 11b. GDI 释放兜底：DeleteDC 偶发卡死会让关闭流程停住
# --------------------------------------------------------------------------
def patch_dc_cleanup(timeout: float = 0.5) -> str:
    """``bitblt_utils.try_delete_dc`` 直接调 ``dc.DeleteDC()``，Windows 偶发阻塞。

    实测退出时卡在这里，3 秒后被看门狗强杀。这里把调用丢进 daemon 线程并只等
    ``timeout`` 秒：正常情况几微秒返回，卡住就放弃（进程马上就结束，泄漏一个
    DC 无实际影响）。只在清理路径调用，不在抓帧热路径上。
    """
    from ok.device.capture_methods import bitblt_utils

    current = getattr(bitblt_utils, "try_delete_dc", None)
    if current is None:
        return "missing"
    if getattr(current, "_sfw", False):
        return "already"

    def try_delete_dc(dc, _original=current):
        if dc is None:
            return False
        result = {}

        def _work():
            try:
                result["ok"] = _original(dc)
            except Exception:  # noqa: BLE001
                result["ok"] = False

        worker = threading.Thread(target=_work, name="dc-cleanup", daemon=True)
        worker.start()
        worker.join(timeout)
        return bool(result.get("ok", False))

    try_delete_dc._sfw = True
    try_delete_dc._sfw_original = current
    bitblt_utils.try_delete_dc = try_delete_dc
    return f"timeout={timeout}s"


# --------------------------------------------------------------------------
# 12. 日志页跟随改名后的日志文件（ok-ww 的 LogPage 写死 logs/ok-script.log）
# --------------------------------------------------------------------------
def patch_log_page() -> str:
    """把日志页的默认路径指向``config_logger``真正写的那个文件。

    ok-ww 的 ``LogPage()`` 不带参数时默认读 ``cwd/logs/ok-script.log``，而第 3 步
    已经把日志基名换成 ``activity-699a`` 这类中性名，于是页面永远显示
    “等待 ok-script.log”。这里只注入默认值，调用方显式传了路径就照旧。
    """
    target = naming.get("log_basename") or "runtime"
    try:
        from ok.ui.qt.shell import log_page as page
        from ok.util.file import get_relative_path
    except Exception as error:  # noqa: BLE001
        return f"missing({type(error).__name__})"

    target_file = get_relative_path(os.path.join("logs", f"{target}.log"))
    current = page.LogPage.__init__
    if getattr(current, "_sfw", False):
        return "already"

    def __init__(self, log_file=None, parent=None, **kwargs):
        return current(self, log_file or target_file, parent, **kwargs)

    __init__._sfw = True
    __init__._sfw_original = current
    page.LogPage.__init__ = __init__
    return os.path.basename(target_file)


# --------------------------------------------------------------------------
# 13. OpenVINO 遥测：把发送函数变成空操作
# --------------------------------------------------------------------------
def patch_openvino_telemetry() -> str:
    """GA4 后端把 urlopen 放进线程池且没设超时，断网/被墙时退出会卡死。

    ``openvino_telemetry.backend.backend_ga4._send_func`` 是整个包里唯一的出口，
    置空即可：不发数据、不再阻塞 ``concurrent.futures`` 的线程，退出恢复正常。
    顺带也符合本框架“关遥测”的设定。
    """
    if getattr(patch_openvino_telemetry, "_done", False):
        return "already"
    try:
        from openvino_telemetry.backend import backend_ga4
    except Exception as error:  # noqa: BLE001
        return f"n/a({type(error).__name__})"

    backend_ga4._send_func = lambda *args, **kwargs: None
    patch_openvino_telemetry._done = True
    return "ga4-off"


def uninstall() -> None:
    """把本模块打上的补丁全部撤回（测试用）。"""
    for module_name, attr in (
        ("win32gui", "PostMessage"),
        ("ok.util.win32_window", "get_exe_by_hwnd"),
        ("ok.util.window", "get_exe_by_hwnd"),
        ("ok.util.logger", "config_logger"),
        ("pyappify", "create_shortcut"),
    ):
        module = sys.modules.get(module_name)
        if module is None:
            continue
        current = getattr(module, attr, None)
        original = getattr(current, "_sfw_original", None)
        if original is not None:
            setattr(module, attr, original)
    from ok.device.capture_methods.base import BaseCaptureMethod
    original = getattr(BaseCaptureMethod.get_frame, "_sfw_original", None)
    if original is not None:
        BaseCaptureMethod.get_frame = original
    from ok.ui.qt.MainWindow import MainWindow
    original = getattr(MainWindow._startup_update_check, "_sfw_original", None)
    if original is not None:
        MainWindow._startup_update_check = original
    _steps.clear()
