import os
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

from ok.device.capture import HwndWindow, BrowserCaptureMethod, update_capture_method, NemuIpcCaptureMethod, \
    ADBCaptureMethod
from ok.device.capture_methods.base import BaseWindowsCaptureMethod
from ok.device.interaction import PostMessageInteraction, GenshinInteraction, ForegroundPostMessageInteraction, \
    PynputInteraction, PyDirectInteraction, BrowserInteraction, ADBInteraction
from ok.core.events import communicate
from ok.device.interaction_methods.child_session import ChildSessionInteraction
from ok.util.os_support import IS_WINDOWS
from ok.util.collection import parse_ratio
from ok.util.config import Config
from ok.util.file import delete_if_exists
from ok.util.handler import Handler
from ok.util.logger import Logger
from ok.util.process import kill_exe
from ok.util.window import windows_graphics_available, find_hwnd

logger = Logger.get_logger(__name__)

# v3.8.18 框架新增的「子会话」抓屏/交互名(app config 'child_session')。
# 我们基于旧版打的补丁里缺这个常量和两个方法, 框架在 start_controller /
# child_session_tab 里会直接调用, 缺了就抛 AttributeError(连任务都起不来)。
CHILD_SESSION = 'ChildSession'

# 手机投屏抓屏适配层(裁工具条/黑边 + 归一化分辨率 + 坐标换算)。
# 这个模块是我们新增的文件, 旧版本 ok-ww 里没有, 导入失败时退化成普通抓屏。
try:
    from ok.device.capture_methods.phone_mirror import PhoneMirrorCaptureMethod
except Exception:  # pragma: no cover - 只在旧版本目录里才会发生
    PhoneMirrorCaptureMethod = None

# 手机投屏(内置引擎): 画面来自投屏内核的本机 socket, 点击直接变成手机触点。
# 这两个模块是我们新增的, 旧版本 ok-ww 里没有, 导入失败时退化成普通投屏窗口。
try:
    from ok.device.capture_methods.phone_mirror_socket import PhoneMirrorSocketCaptureMethod
except Exception:  # pragma: no cover - 只在旧版本目录里才会发生
    PhoneMirrorSocketCaptureMethod = None

try:
    from ok.device.interaction_methods.phone_mirror import PhoneMirrorInteraction
except Exception:  # pragma: no cover - 只在旧版本目录里才会发生
    PhoneMirrorInteraction = None

# NectarLink 桌面投屏窗口: 输入还是真实鼠标, 但按键要走手机键位表变成点击。
# 不用普通 PynputInteraction, 否则任务会把投屏窗口当 PC(发 esc/F2 而不是触点)。
try:
    from ok.device.interaction_methods.phone_mirror_desktop import DesktopPhoneMirrorInteraction
except Exception:  # pragma: no cover - 只在旧版本目录里才会发生
    DesktopPhoneMirrorInteraction = None

# 单电脑双机: 抓宿主主屏 + 向宿主注入键鼠(经 host_screen_bridge.py)。
try:
    from ok.device.capture_methods.remote_desktop import RemoteDesktopCaptureMethod
except Exception:  # pragma: no cover
    RemoteDesktopCaptureMethod = None

try:
    from ok.device.interaction_methods.remote_desktop import RemoteDesktopInteraction
except Exception:  # pragma: no cover
    RemoteDesktopInteraction = None

# 安卓设备(真机/模拟器)启动流程里用 adb 拉起游戏的节流参数。
# 模拟器开机后游戏不会自动运行, 需要显式发 LAUNCHER intent;
# 而 do_start 在"等待设备就绪"的循环里会被反复调用, 所以两次拉起之间要留冷却。
ADB_GAME_START_COOLDOWN = 20
# 模拟器刚开机时 adb 可能还没连上, 这里最多等这么久再判定"设备没就绪"。
ADB_DEVICE_READY_TIMEOUT = 60


def resolve_emulator_window_exe(exe_path, instance_name=None):
    """Resolve an emulator launcher path to the instance window executable."""
    if not exe_path:
        return exe_path

    normalized_path = os.path.normpath(exe_path)
    if os.path.basename(normalized_path).lower() != 'mumunxmain.exe':
        return exe_path

    match = re.search(r'-(\d+(?:\.\d+)+)-\d+$', instance_name or '')
    version = match.group(1) if match else '12.0'
    install_root = os.path.dirname(os.path.dirname(normalized_path))
    return os.path.join(
        install_root, 'nx_device', version, 'shell', 'MuMuNxDevice.exe')


def method_name(method):
    return method.__name__ if isinstance(method, type) else str(method)


def _running_in_child_session():
    try:
        from ok.child_session import win_api
        is_child, reason = win_api.in_child_session()
        if is_child:
            logger.info(f'app is already in a child session ({reason}); disabling ChildSession')
        return bool(is_child)
    except Exception as e:
        logger.debug(f'in_child_session check failed: {e}')
        return False


class DeviceManager:

    def __init__(self, app_config, exit_event=None, global_config=None):
        logger.info('__init__ start')
        self._device = None
        self._adb = None
        self.executor = None
        self.capture_method = None
        self.global_config = global_config
        self._adb_lock = threading.Lock()
        self._adb_game_start_at = 0.0
        if app_config.get('adb'):
            self.packages = app_config.get('adb').get('packages')
        else:
            self.packages = None
        supported_resolution = app_config.get(
            'supported_resolution', {})
        self.supported_ratio = parse_ratio(supported_resolution.get('ratio'))
        self.supported_resolution = supported_resolution
        # 试验性: 把远控/串流软件( UU远程 / ToDesk / 向日葵 / Parsec ... )的窗口当 PC 设备。
        # 打开后 windows 设备不再按"鸣潮客户端 exe + UnrealWindow"匹配, 而是按窗口标题匹配。
        self.stream_window_mode = False
        # 远控串流热更新: 首次开启时把被改写的窗口匹配/输入方式存一份快照,
        # 关掉开关时用它恢复默认 PC 客户端(以前只有"开"没有"关", 必须重启)。
        self._stream_window_backup = None
        # 手机投屏(NectarLink): 窗口里是安卓手机画面。抓屏与输入仍走 windows 链路
        # (抓窗口 + 真实键鼠点击, 由投屏软件转到手机), 但任务侧按安卓端处理。
        self.phone_mirror_mode = False
        # 内置投屏引擎: 不抓任何窗口, 画面由自带的投屏内核经本机 socket 推来,
        # 点击直接变成手机上的触点(不再需要安装 NectarLink 桌面端)。
        self.phone_mirror_engine_mode = False
        self.phone_mirror_engine = None
        # 单电脑双机: 虚拟机里的 ok-ww 通过宿主主屏桥(host_screen_bridge.py)
        # 抓宿主主屏、向宿主注入键鼠。设备是 windows 伪设备, 不走窗口匹配。
        self.remote_desktop_config = app_config.get('remote_desktop') or {}
        self.remote_desktop_mode = bool(self.remote_desktop_config.get('enabled'))
        # 本次会话里用户是否明确选了云游戏。启动时 devices.json 里残留的
        # preferred=browser 不算 —— 那是上次退出时留下的状态, 不能让后台刷新
        # 一直守着它, 否则投屏窗口在线也刷不出"在线/选中"。
        self._cloud_device_selected = False
        # 已经最大化过的投屏窗口(hwnd), 避免反复抢用户窗口。
        self._phone_mirror_maximized_hwnd = 0
        # 云游戏窗口(浏览器): 不最大化、不裁工具条, 见 set_stream_window 的 cloud 参数。
        self.phone_mirror_cloud = False
        # MuMu 网桥模式 adb 自动发现的结果缓存 {模拟器名: (serial or None, 时间戳)}。
        # 没有缓存时每次设备刷新都会 arp + 逐 IP 端口探测, 把设备列表拖慢几十秒。
        self._bridge_cache = {}
        
        windows_config = app_config.get('windows')
        if windows_config is not None and not IS_WINDOWS:
            # Windows 窗口抓屏需要 Win32; ADB/图片设备仍可用。
            logger.warning('ignoring the windows capture config: it is only supported on Windows')
            windows_config = None
        self.windows_capture_config = windows_config
        self.adb_capture_config = app_config.get('adb')
        self.browser_config = app_config.get('browser')
        self.in_child_session = _running_in_child_session() if windows_config else False
        # Optional: run the Windows game in a child session (requires a 'windows' config
        # and cannot be used when the app is already running inside a child session).
        self.child_session_config = (
            app_config.get('child_session')
            if windows_config and not self.in_child_session
            else None
        )
        self._child_session_client = None
        self._pc_hwnd_window = None
        self._temp_capture = None
        self._temp_interaction = None
        self.debug = app_config.get('debug')
        self.interaction = None
        self.device_dict = {}
        self.exit_event = exit_event
        self.resolution_dict = {}
        default_capture = 'windows' if windows_config else (
            'browser' if app_config.get('browser') else 'adb')
        self.config = Config("devices",
                             {"preferred": "", "pc_full_path": "", 'capture': default_capture, 'selected_exe': '',
                              'selected_hwnd': 0, 'interaction': ''})
        self.handler = Handler(exit_event, 'RefreshAdb')
        if self.windows_capture_config is not None:
            if isinstance(self.windows_capture_config.get('exe'), str):
                self.windows_capture_config['exe'] = [self.windows_capture_config.get('exe')]

            self.hwnd_window = HwndWindow(exit_event, self.windows_capture_config.get('title'),
                                          self.windows_capture_config.get('exe'),
                                          hwnd_class=self.windows_capture_config.get('hwnd_class'),
                                          global_config=self.global_config, device_manager=self,
                                          top_hwnd_class=self.windows_capture_config.get('top_hwnd_class'))
            interaction = self.windows_capture_config.get('interaction')
            if isinstance(interaction, list):
                if interaction:
                    selected_interaction = interaction[0]
                else:
                    selected_interaction = 'Pynput'
            else:
                selected_interaction = interaction

            if self.in_child_session:
                # Temporary override for this run: switch to the first available default
                # capture without overwriting the saved devices config. Prefer Pynput only
                # when the app actually configures Pynput as a supported interaction (e.g.
                # ['PostMessage', 'Pynput']), so custom interaction classes such as
                # NTEInteraction are not overridden.
                default_captures = self.available_capture_methods({'device': 'windows'})
                self._temp_capture = default_captures[0] if default_captures else default_capture
                default_interactions = self.available_interaction_methods({'device': 'windows'})
                if 'Pynput' in default_interactions:
                    self._temp_interaction = 'Pynput'
                    selected_interaction = 'Pynput'
                else:
                    self._temp_interaction = (
                        default_interactions[0]
                        if default_interactions
                        else method_name(selected_interaction or 'Pynput')
                    )
            else:
                saved_interaction = self.config.get('interaction')
                if saved_interaction:
                    if isinstance(interaction, list):
                        for item in interaction:
                            item_name = item.__name__ if isinstance(item, type) else item
                            if saved_interaction == item_name:
                                selected_interaction = item
                                break
                    else:
                        item_name = interaction.__name__ if isinstance(interaction, type) else interaction
                        if saved_interaction == item_name:
                            selected_interaction = interaction
                # The ChildSession capture and interaction only work together.
                if self.config.get('capture') == CHILD_SESSION and self.child_session_config:
                    selected_interaction = CHILD_SESSION
                    if saved_interaction != CHILD_SESSION:
                        self.config['interaction'] = CHILD_SESSION

            if selected_interaction == 'PostMessage':
                self.win_interaction_class = PostMessageInteraction
            elif selected_interaction == 'Genshin':
                self.win_interaction_class = GenshinInteraction
            elif selected_interaction == 'ForegroundPostMessage':
                self.win_interaction_class = ForegroundPostMessageInteraction
            elif selected_interaction == 'Pynput':
                self.win_interaction_class = PynputInteraction
            elif selected_interaction == 'PyDirect':
                self.win_interaction_class = PyDirectInteraction
            elif selected_interaction:
                self.win_interaction_class = selected_interaction
            else:
                self.win_interaction_class = PynputInteraction
        else:
            self.hwnd_window = None

        logger.info('__init__ end')

    def stop_hwnd(self):
        if self.hwnd_window:
            logger.info(f'stop_hwnd {self.hwnd_window.exe_full_path}')
            if self.hwnd_window.exe_full_path:
                kill_exe(abs_path=self.hwnd_window.exe_full_path)

    def close(self):
        """Stop capture resources before Qt/Python teardown begins."""
        hwnd_window = self.hwnd_window
        if hwnd_window is not None:
            hwnd_window.stop()

        capture_method = self.capture_method
        self.capture_method = None
        if capture_method is not None:
            try:
                capture_method.close()
            except Exception as e:
                logger.error(f'capture method close failed: {e}')
        self.end_child_session()

    def mark_child_session_started(self):
        """Record that this app signed in the child session, so it signs it out again on exit."""
        self._child_session_started = True

    def end_child_session(self):
        """Sign out on exit the child session this app started.

        Windows gives each user one child session, shared with other apps such as OK-Manager:
        a session this app never started belongs to someone else and is left running.
        """
        if not self.child_session_config or getattr(self, '_child_session_ended', False):
            return
        self._child_session_ended = True
        if not getattr(self, '_child_session_started', False):
            logger.info('child session was not started by this app; leaving it signed in')
            return
        try:
            from ok.child_session import host
            logger.info('signing out the child session')
            host.sign_out_child_session(self.child_session_client())
        except Exception as e:
            logger.error(f'child session sign-out failed: {e}')

    def select_hwnd(self, exe, hwnd):
        self.config['selected_exe'] = exe
        self.config['selected_hwnd'] = hwnd

    # ------------------------------------------------------------------
    # 试验性: 远控 / 串流软件窗口作为设备
    #
    # UU远程、ToDesk、向日葵、Parsec、Moonlight 这类软件, 本质是把被控电脑的画面
    # 显示成本机的一个窗口, 再把本机的键鼠事件转发过去。所以"抓这个窗口 + 往里发
    # 真实键鼠事件"就等于在操作被控电脑上的游戏, 不需要任何远程专用逻辑。
    #
    # 两个必须注意的点:
    #   1. 远控软件不处理窗口消息(PostMessage 打到它窗口上不会转发), 必须用 Pynput;
    #   2. 窗口客户区必须是 16:9 且画面铺满, 否则坐标换算和识图会整体偏移。
    # ------------------------------------------------------------------
    def _pc_browser_config(self):
        """PC 端云鸣潮浏览器配置：应用「云游戏 → 云鸣潮打开地址」自定义覆盖。

        只用于 PC 浏览器设备；「云鸣潮 安卓UA」仍使用 browser_config 中的
        内置官方地址，不受 PC 自定义地址影响。
        """
        from src.cloud_url import resolve_cloud_url
        cfg = dict(self.browser_config or {})
        cfg['url'] = resolve_cloud_url(cfg, self.global_config)
        return cfg

    def _ensure_cloud_phone_browser_started(self):
        """云·鸣潮安卓UA: 没有云游戏窗口时自动启动安卓UA浏览器(含触摸桥)。"""
        try:
            from src.cloud_phone_browser import ensure_started
            url = (getattr(self, 'browser_config', None) or {}).get('url')
            return ensure_started(getattr(self, 'global_config', None), url=url)
        except Exception as e:
            logger.warning(f'云·鸣潮安卓UA: 自动启动浏览器失败: {e}')
            return False

    def _stop_cloud_phone_browser(self):
        """关闭由本程序自动启动的安卓UA浏览器(手工打开的窗口不受影响)。"""
        try:
            from src.cloud_phone_browser import stop
            stop()
        except Exception as e:
            logger.debug(f'云·鸣潮安卓UA: 停止自动启动浏览器失败: {e}')

    def set_stream_window(self, title, force_pynput=True, phone=False, cloud=False):
        """把窗口标题匹配 ``title`` 的远控/串流窗口当作 windows 设备。

        Args:
            title: 窗口标题关键字, 字符串会被编译成忽略大小写的正则; 也可直接传 re.Pattern。
                   传 None / 空串时进入"列出所有窗口"模式: 清掉所有过滤, 让设备下拉里
                   出现所有可见窗口(含远控窗口), 由用户手动选——不再静默退回默认 PC 客户端。
            force_pynput: 强制用 PynputInteraction(真实键鼠事件), 远控软件基本都要求这样。
            phone: True 表示窗口里是**安卓手机**画面(NectarLink 手机投屏)。抓屏与输入
                   仍走 windows 链路(抓窗口 + 真实键鼠点击, 由投屏软件转到手机), 但设备
                   会打上 ``phone_mirror`` 标记, 让任务侧按安卓端处理(编队识别/切人等)。
            cloud: True 表示窗口是**浏览器里的云游戏**(如云·鸣潮 + 安卓 UA)。与 NectarLink
                   的区别是画面比例与尺寸由网页自己决定: 不能把窗口最大化(最大化后网页
                   视口不变, 抓到的帧是大窗口、游戏画面只占左上角), 也不该按投屏软件
                   的"手机画面矩形"去裁工具条。

        Returns:
            bool: 是否成功切换。
        """
        if self.windows_capture_config is None:
            logger.warning('stream window mode needs a windows device config')
            return False

        # 热更新: 第一次进入远控串流时保存原始窗口匹配/输入方式, 供关闭时恢复。
        # 只在快照为空时保存 —— 切换 Preset/改 Window Title 会重复调用本方法,
        # 那时 windows_capture_config 已被改写, 再存一次会把"远控配置"当成原值。
        if getattr(self, '_stream_window_backup', None) is None:
            self._stream_window_backup = self._capture_stream_window_backup()

        pattern = None
        if title:
            pattern = title if hasattr(title, 'search') else re.compile(str(title).strip(), re.IGNORECASE)
            if not getattr(pattern, 'pattern', ''):
                pattern = None

        new_cloud_phone = bool(phone) and bool(cloud)
        if getattr(self, 'phone_mirror_cloud', False) and not new_cloud_phone:
            # 从云·鸣潮安卓UA切到 NectarLink 或普通串流: 关掉自动启动的安卓UA浏览器。
            self._stop_cloud_phone_browser()
        self.stream_window_mode = True
        # 手机投屏: 窗口里是安卓手机画面, 任务侧要按安卓端处理。
        self.phone_mirror_mode = bool(phone)
        # 云游戏(浏览器窗口): 不做窗口最大化, 画面就是整块网页。
        self.phone_mirror_cloud = new_cloud_phone
        if phone:
            # 配置热更新重新打开投屏: 之前的云游戏选择已经作废, 允许刷新把
            # preferred 从残留的 browser 纠正回投屏设备。
            self._cloud_device_selected = False
        # 清掉鸣潮客户端的 exe / 窗口类限制, 改成只按标题匹配远控窗口;
        # top_hwnd_class 原本用于 PC 登录器, 对远控窗口没有意义。
        # 没填标题时 pattern=None, update_pc_device 会枚举所有可见窗口供用户在下拉里选。
        self.windows_capture_config['exe'] = None
        self.windows_capture_config['title'] = pattern
        self.windows_capture_config['hwnd_class'] = None
        self.windows_capture_config['top_hwnd_class'] = None
        if phone and DesktopPhoneMirrorInteraction is not None:
            # 投屏窗口里是手机画面: 虽然输入仍走 Pynput 鼠标, 但按键必须
            # 按手机键位表变成窗口里的点击, 再由投屏软件/云页面触摸桥转成手机触点。
            # 用普通 PynputInteraction 会让任务走 PC 语义(esc/F2), 正是这次的问题。
            self.win_interaction_class = DesktopPhoneMirrorInteraction
            self.config['interaction'] = 'Pynput'
            if cloud:
                logger.info('云·鸣潮安卓UA: 输入改用手机键位映射/云页面触摸桥')
            else:
                logger.info('NectarLink 桌面投屏: 输入改用手机键位映射(按键 -> 投屏点击)')
        elif force_pynput:
            self.win_interaction_class = PynputInteraction
            self.config['interaction'] = 'Pynput'
        if self.hwnd_window is not None:
            # 远控窗口的尺寸由远控软件(画质/缩放)决定, 程序自动 resize 只会把画面
            # 拉变形或引入黑边, 所以直接禁用自动调整; 分辨率不对仍然会告警。
            self.hwnd_window.try_resize_to = lambda *args, **kwargs: False
            # HwndWindow 在 __init__ 里已经按 PC 客户端参数建好了, 这里重新指向远控窗口。
            # 无标题模式传 None, 待用户在设备下拉里选定窗口后再由框架填具体窗口。
            self.hwnd_window.update_window(pattern, None, 0, 0, -1, None, None)
        logger.info(f'stream window mode enabled, title pattern: {getattr(pattern, "pattern", None)}, '
                    f'phone mirror: {self.phone_mirror_mode}')
        return True

    def _capture_stream_window_backup(self):
        """保存远控串流改写前的窗口匹配/输入方式(供关闭时恢复)。"""
        backup = {
            'win_interaction_class': getattr(self, 'win_interaction_class', None),
            'interaction': self.config.get('interaction'),
            'try_resize_to': getattr(self.hwnd_window, 'try_resize_to', None) if self.hwnd_window else None,
            'window_args': None,
        }
        cfg = self.windows_capture_config
        if cfg is not None:
            backup['capture'] = {key: cfg.get(key) for key in
                                 ('exe', 'title', 'hwnd_class', 'top_hwnd_class')}
        window = self.hwnd_window
        if window is not None:
            # update_window(title, exe_name, frame_width, frame_height, player_id,
            #               hwnd_class, top_hwnd_class)
            backup['window_args'] = (window.title, window.exe_names,
                                     window.frame_width, window.frame_height,
                                     getattr(window, 'player_id', -1),
                                     window.hwnd_class, window.top_hwnd_class)
        return backup

    def disable_stream_window(self):
        """关闭远控/串流: 恢复默认 PC 客户端匹配与输入方式(热更新用)。

        以前 ``set_stream_window`` 只有"开"没有"关", 关掉配置里的开关后必须
        重启 ok-ww 才能恢复 PC 客户端。这里把 ``_capture_stream_window_backup``
        存的快照还原, 并把设备列表刷新回鸣潮客户端。内置投屏引擎不由本方法管
        (由 ``set_phone_mirror_engine(None)`` 清), 两者互不干扰。

        Returns:
            bool: 是否真的从远控串流模式退出来。
        """
        backup = getattr(self, '_stream_window_backup', None)
        was_stream = bool(getattr(self, 'stream_window_mode', False))
        was_cloud_phone = bool(getattr(self, 'phone_mirror_cloud', False))
        if backup is None and not was_stream:
            if was_cloud_phone:
                self._stop_cloud_phone_browser()
            return False
        if backup is not None:
            cfg = self.windows_capture_config
            if cfg is not None and isinstance(backup.get('capture'), dict):
                for key, value in backup['capture'].items():
                    cfg[key] = value
            if backup.get('win_interaction_class') is not None:
                self.win_interaction_class = backup['win_interaction_class']
            if backup.get('interaction') is not None:
                self.config['interaction'] = backup['interaction']
            window = self.hwnd_window
            if window is not None:
                if backup.get('try_resize_to') is not None:
                    window.try_resize_to = backup['try_resize_to']
                if backup.get('window_args') is not None:
                    try:
                        window.update_window(*backup['window_args'])
                    except Exception as e:
                        logger.warning(f'restore hwnd_window failed: {e}')
        # 清掉远控/手机投屏窗口标记; 内置引擎状态单独保留, 由上层按模式处理。
        self.stream_window_mode = False
        self.phone_mirror_mode = False
        self.phone_mirror_cloud = False
        self._stream_window_backup = None
        if was_cloud_phone:
            self._stop_cloud_phone_browser()
        logger.info('stream window mode disabled, restored default PC client config')
        return True

    def set_phone_mirror_engine(self, engine):
        """切到内置投屏引擎(画面来自本机 socket, 不再抓窗口)。

        Args:
            engine: SidecarEngine 实例; None 表示关掉内置引擎。
        """
        if engine is not None and getattr(self, 'phone_mirror_cloud', False):
            self._stop_cloud_phone_browser()
            self.phone_mirror_cloud = False
        self.phone_mirror_engine = engine
        self.phone_mirror_engine_mode = engine is not None
        if engine is not None:
            self._cloud_device_selected = False
            # 投屏设备在任务侧要按安卓端处理(编队识别/切人/大世界判定)。
            self.phone_mirror_mode = True
            self.stream_window_mode = True
        logger.info(f'phone mirror engine mode: {self.phone_mirror_engine_mode}')

    def check_stream_window_resolution(self):
        """远控/串流模式下检查窗口比例, 不匹配时告警(不阻断, 实验性)。"""
        if not self.stream_window_mode:
            return None
        if self.phone_mirror_mode:
            # 手机投屏: 手机画面比例由设备决定(常见 20:9 横屏), 16:9 检查对手机
            # 没有意义 —— 强行按 16:9 裁会把画面切掉。ok-ww 抓的已经是裁掉
            # NectarLink 工具条和黑边后的手机画面, 坐标按画面区换算, 所以这里
            # 只汇报当前画面尺寸, 不报警告。
            getter = getattr(getattr(self, 'capture_method', None), 'picture_size', None)
            if getattr(self, 'phone_mirror_engine_mode', False):
                picture = getter() if callable(getter) else None
                if picture:
                    logger.info(f'手机投屏画面区 {picture[0]}x{picture[1]}; '
                                f'已归一化到模板原生分辨率, 点击坐标按画面区换算。')
                return None
            window = self.hwnd_window
            if window is None:
                return None
            width = getattr(window, 'width', 0) or getattr(window, 'client_width', 0)
            height = getattr(window, 'height', 0) or getattr(window, 'client_height', 0)
            if width <= 0 or height <= 0:
                return None
            picture = None
            getter = getattr(getattr(self, 'capture_method', None), 'picture_size', None)
            if callable(getter):
                picture = getter()
            if picture:
                logger.info(f'手机投屏画面区 {picture[0]}x{picture[1]} (窗口客户区 {width}x{height}); '
                            f'已归一化到模板原生分辨率, 点击坐标按画面区换算。')
            else:
                logger.info(f'手机投屏窗口客户区 {width}x{height}; 画面区识别中, '
                            f'点击坐标会自动换算成手机屏幕比例。')
            return None
        window = self.hwnd_window
        if window is None:
            return None
        width = getattr(window, 'width', 0) or getattr(window, 'client_width', 0)
        height = getattr(window, 'height', 0) or getattr(window, 'client_height', 0)
        if width <= 0 or height <= 0:
            return None
        ratio = width / height
        if self.supported_ratio is None or abs(ratio - self.supported_ratio) <= 0.02:
            return None
        size = f'{width}x{height}'
        message = (f'远控/串流窗口比例是 {size} (宽高比 {ratio:.3f}), 不是 16:9。'
                   f'请把远控窗口拉成 16:9 并让画面铺满客户区, 同时确认被控电脑上的游戏是全屏运行, '
                   f'否则点击坐标和识图会整体偏移。')
        logger.warning(message)
        try:
            communicate.notification.emit(message, None, True, True, None, None, None)
        except Exception as e:
            logger.debug(f'emit stream window warning failed: {e}')
        return message

    def maximize_phone_mirror_window(self):
        """把投屏窗口最大化, 拿到最大的画面分辨率。

        NectarLink 对最大化/全屏窗口不会再自动改尺寸(源码 MirrorWindow.qml 的
        screenResizeTimer 对 Maximized/FullScreen 直接 return), 所以最大化之后
        窗口尺寸是稳定的, ok-ww 才能把画面归一化到模板原生分辨率; 否则用户
        随手拖一下窗口, 画面比例就变一次, 模板资源也要跟着重载一遍。

        代价是投屏窗口会盖住屏幕(自动化运行时无所谓)。失败不影响继续用。
        """
        window = self.hwnd_window
        if window is None:
            return False
        hwnd = getattr(window, 'hwnd', 0)
        if not hwnd:
            return False
        if getattr(self, '_phone_mirror_maximized_hwnd', 0) == hwnd:
            return True
        try:
            import win32con
            import win32gui
            if not win32gui.IsWindow(hwnd):
                return False
            if win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
            window.do_update_window_size()
            self._phone_mirror_maximized_hwnd = hwnd
            logger.info(f'投屏窗口已最大化: 客户区 {window.width}x{window.height}')
            return True
        except Exception as e:
            logger.warning(f'投屏窗口最大化失败(不影响使用): {e}')
            return False

    def strip_cloud_window_title_bar(self):
        """(保留给支持的窗口)去掉原生标题栏/边框, 让客户区就是整块窗口。

        注意: 浏览器(Edge/Chrome --app)的标题栏是 Chromium **客户端装饰**,
        不在窗口样式里, SetWindowLong 动不了它 —— 云游戏窗口那条标题栏由抓屏层
        按几何裁掉(``PhoneMirrorCaptureMethod.cloud_window``), 这里只处理带原生
        标题栏的窗口。失败不影响继续用。
        """
        window = self.hwnd_window
        hwnd = getattr(window, 'hwnd', 0)
        if not hwnd or getattr(self, '_cloud_title_bar_hidden_hwnd', 0) == hwnd:
            return True
        try:
            from ok.util.window import hide_title_bar
            ok = hide_title_bar(hwnd)
            if ok:
                self._cloud_title_bar_hidden_hwnd = hwnd
                window.do_update_window_size()
                logger.info(f'云游戏窗口已去掉标题栏: 客户区 {window.width}x{window.height}')
            return ok
        except Exception as e:
            logger.warning(f'云游戏窗口去标题栏失败(不影响使用): {e}')
            return False

    def refresh(self):
        logger.debug('calling refresh')
        return self.handler.post(self.do_refresh, remove_existing=True, skip_if_running=True)

    @property
    def adb(self):
        with self._adb_lock:
            if self._adb is None:
                import adbutils
                logger.debug(f'init adb')
                from adbutils._utils import _get_bin_dir
                bin_dir = _get_bin_dir()
                exe = os.path.join(bin_dir, "adb.exe" if os.name == 'nt' else 'adb')
                from adbutils._utils import _is_valid_exe
                if os.path.isfile(exe) and _is_valid_exe(exe):
                    os.environ['ADBUTILS_ADB_PATH'] = exe
                    logger.info(f'set ADBUTILS_ADB_PATH {os.getenv("ADBUTILS_ADB_PATH")}')
                else:
                    logger.error(f'set ADBUTILS_ADB_PATH failed {exe}')
                self._adb = adbutils.AdbClient(host="127.0.0.1", socket_timeout=4)
                from adbutils import AdbError
                try:
                    self._adb.device_list()
                except AdbError as e:
                    self.try_kill_adb(e)
            return self._adb

    def try_kill_adb(self, e=None):
        logger.error('try kill adb server', e)
        import psutil
        for proc in psutil.process_iter():
            if proc.name() == 'adb.exe' or proc.name() == 'adb':
                logger.info(f'kill adb by process name {proc.cmdline()}')
                try:
                    proc.kill()
                except Exception as e:
                    logger.error(f'kill adb server failed', e)
        logger.info('try kill adb end')

    def adb_connect(self, addr, try_connect=True):
        from adbutils import AdbError
        try:
            for device in self.adb.list():
                if self.exit_event.is_set():
                    logger.error(f"adb_connect exit_event is set")
                    return None
                if device.serial == addr:
                    if device.state == 'offline':
                        logger.info(f'adb_connect offline disconnect first {addr}')
                        self.adb.disconnect(addr)
                    else:
                        logger.info(f'adb_connect already connected {addr}')
                        return self.adb.device(serial=addr)
            if try_connect:
                ret = self.adb.connect(addr, timeout=5)
                logger.info(f'adb_connect try_connect {addr} {ret}')
                return self.adb_connect(addr, try_connect=False)
            else:
                logger.info(f'adb_connect {addr} not in device list {self.adb.list()}')
        except AdbError as e:
            logger.error(f"adb connect error {addr}", e)
            self.try_kill_adb(e)
        except Exception as e:
            logger.error(f"adb connect error return none {addr}", e)

    # MuMu 网桥 adb 自动发现的探测结果缓存时长(秒)。缓存期内不再做 arp +
    # 逐 IP 端口探测, 否则设备列表每次刷新都会被拖慢几十秒。
    BRIDGE_FALLBACK_TTL = 120

    def adb_connect_bridge_fallback(self, emulator):
        """MuMu 网桥(bridge)模式回退: 127.0.0.1:adb_port 无人监听时,
        从 ARP 表发现虚拟机的局域网 IP, 尝试其 5555/16384 adb 端口。

        MuMu 15 开启网桥后, 模拟器获得独立局域网 IP 且 NAT 端口转发不生效,
        adb 必须连 `<vm_ip>:5555`。IP 由 DHCP 分配、每次开机可能变化,
        因此动态发现, 但结果缓存 ``BRIDGE_FALLBACK_TTL`` 秒: 缓存期内直接
        复用上次的 serial(或失败结论), 不再全网探测。
        """
        name_and_path = f"{getattr(emulator, 'name', '')} {getattr(emulator, 'path', '')}".lower()
        if 'mumu' not in name_and_path:
            return None
        now = time.time()
        cached = self._bridge_cache.get(getattr(emulator, 'name', ''))
        if cached is not None and now - cached[1] < self.BRIDGE_FALLBACK_TTL:
            serial = cached[0]
            if serial and self.adb_connect(serial) is not None:
                return serial
            return None
        try:
            import subprocess
            # 中文 Windows 的 arp 输出是 GBK 编码, 不能用 text=True 的默认 utf-8 解码
            proc = subprocess.run(['arp', '-a'], capture_output=True, timeout=10,
                                  creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            out = proc.stdout.decode(errors='replace')
            candidates = []
            for m in re.finditer(r'(\d+\.\d+\.\d+\.\d+)', out):
                ip = m.group(1)
                if (ip.startswith('127.') or ip.startswith('224.') or ip.startswith('239.')
                        or ip.endswith('.255') or ip in candidates):
                    continue
                candidates.append(ip)
            for ip in candidates:
                for port in (5555, 16384):
                    try:
                        with socket.create_connection((ip, port), timeout=0.25):
                            pass
                    except OSError:
                        continue
                    serial = f'{ip}:{port}'
                    device = self.adb_connect(serial)
                    if device is not None:
                        logger.info(f'MuMu bridge adb discovered {serial} for {emulator.name}')
                        self._bridge_cache[emulator.name] = (serial, now)
                        return device
        except Exception as e:
            logger.error(f'MuMu bridge adb fallback error', e)
        self._bridge_cache[emulator.name] = (None, now)
        return None

    def get_devices(self):
        devices = list(self.device_dict.values())
        def sort_key(d):
            device_type = d.get('device')
            if device_type == 'adb':
                return 0
            if device_type == 'windows':
                return 1
            if device_type == 'browser':
                return 2
            return 3
        return sorted(devices, key=sort_key)

    def _replace_pc_devices(self, pc_devices):
        """Replace window records from the previous Windows enumeration."""
        old_pc_keys = [key for key in self.device_dict if key == 'pc' or key.startswith('pc_')]
        for key in old_pc_keys:
            del self.device_dict[key]
        self.device_dict.update(pc_devices)

    def update_pc_device(self):
        if getattr(self, 'remote_desktop_mode', False):
            # 单电脑双机: 画面来自宿主主屏桥, 本机没有窗口; 同样造一个常驻伪设备。
            imei = 'pc_remote_desktop'
            width, height = 1920, 1080
            try:
                api = RemoteDesktopCaptureMethod(self.remote_desktop_config.get('url') or '',
                                                 exit_event=self.exit_event,
                                                 token=self.remote_desktop_config.get('token', ''),
                                                 timeout=self.remote_desktop_config.get('timeout', 5.0))
                info = api.info()
                screen = (info or {}).get('screen') or {}
                width = int(screen.get('width') or width)
                height = int(screen.get('height') or height)
                api.close()
            except Exception as e:  # noqa: BLE001
                logger.debug(f'双机远程主屏: 读取宿主主屏尺寸失败(用默认 {width}x{height}): {e}')
            pc_device = {"address": "", "imei": imei, "device": "windows",
                         "model": "", "nick": "双机远程主屏",
                         "width": width, "height": height,
                         "hwnd": "双机远程主屏", "capture": "windows",
                         "connected": True, "full_path": "",
                         "real_hwnd": 0, "exe": None,
                         "remote_desktop": True,
                         "resolution": f"{width}x{height}"}
            self._replace_pc_devices({imei: pc_device})
            return imei
        if getattr(self, 'phone_mirror_engine_mode', False):
            # 内置投屏引擎没有窗口, 但框架需要一个"设备"来挂抓屏和输入。
            imei = 'pc_phone_mirror'
            pc_device = {"address": "", "imei": imei, "device": "windows",
                         "model": "", "nick": "手机投屏",
                         "width": 1920, "height": 1080,
                         "hwnd": "手机投屏", "capture": "windows",
                         "connected": True, "full_path": "",
                         "real_hwnd": 0, "exe": None,
                         "phone_mirror": True,
                         "resolution": "1920x1080"}
            self._replace_pc_devices({imei: pc_device})
            return imei
        if self.windows_capture_config is not None:
            if not self.windows_capture_config.get('exe') and not self.windows_capture_config.get('hwnd_class') and not self.windows_capture_config.get('title'):
                from ok.util.window import find_all_visible_windows, get_window_bounds
                windows = find_all_visible_windows()
                pc_devices = {}
                for hwnd, title, exe_name, full_path in windows:
                    x, y, _, _, width, height, m_scaling = get_window_bounds(hwnd)
                    if width > 0 and height > 0:
                        imei = f"pc_{hwnd}"
                        pc_device = {
                            "address": "", "imei": imei, "device": "windows",
                            "model": "", "nick": title, "width": width,
                            "height": height, "hwnd": title, "capture": "windows",
                            "connected": True, "full_path": full_path,
                            "real_hwnd": hwnd, "exe": exe_name,
                            "resolution": f"{width}x{height}"
                        }
                        if self.phone_mirror_mode:
                            pc_device["phone_mirror"] = True
                        pc_devices[imei] = pc_device
                self._replace_pc_devices(pc_devices)
                return None

            # 远控/串流模式下只按窗口标题匹配: exe 可能残留上次选中的 PC 客户端路径,
            # 这里必须忽略, 否则会拿鸣潮 exe 去过滤远控窗口。
            exe_filter = None if self.stream_window_mode else (
                    self.windows_capture_config.get('exe') or self.config.get('selected_exe'))
            name, hwnd, full_path, x, y, width, height, hwnds = find_hwnd(self.windows_capture_config.get('title'),
                                                                   exe_filter, 0, 0,
                                                                   player_id=-1,
                                                                   class_name=self.windows_capture_config.get(
                                                                       'hwnd_class'),
                                                                   selected_hwnd=0 if self.stream_window_mode
                                                                   else self.config.get('selected_hwnd'),
                                                                   top_hwnd_class=self.windows_capture_config.get('top_hwnd_class'))
            if self.stream_window_mode and not hwnd:
                if getattr(self, 'phone_mirror_cloud', False):
                    # 云·鸣潮安卓UA 的窗口是浏览器本身, 没开窗口时绝不能退回
                    # NectarLink 投屏占位设备, 否则下拉和启动流程都会把浏览器
                    # 云游戏误当成手机投屏窗口。
                    imei = 'pc_phone_mirror_cloud'
                    pc_device = {
                        "address": "", "imei": imei, "device": "windows",
                        "model": "", "nick": "云·鸣潮 安卓UA(等待浏览器窗口)",
                        "width": 0, "height": 0, "hwnd": "云鸣潮 安卓UA",
                        "capture": "windows", "connected": False,
                        "full_path": self.config.get('pc_full_path') or "",
                        "real_hwnd": 0, "exe": None,
                        "phone_mirror": True,
                    }
                    self._replace_pc_devices({imei: pc_device})
                    return None
                if self.phone_mirror_mode:
                    # 桌面端投屏要像云鸣潮浏览器那样"常驻": 窗口暂时没开也要在
                    # 设备下拉里看得到同一个条目, 否则刷新后 preferred 丢失、
                    # imei 跟着 hwnd 变, 用户会觉得"exe 设备不见了"。
                    imei = 'pc_phone_mirror_desktop'
                    pc_device = {
                        "address": "", "imei": imei, "device": "windows",
                        "model": "", "nick": "NectarLink 手机投屏(桌面端)",
                        "width": 0, "height": 0, "hwnd": "NectarLink 手机投屏",
                        "capture": "windows", "connected": False,
                        "full_path": self.config.get('pc_full_path') or "",
                        "real_hwnd": 0, "exe": None,
                        "phone_mirror": True, "desktop_exe": True,
                    }
                    self._replace_pc_devices({imei: pc_device})
                    return None
                # 其它远控窗口还没打开: 不建"未连接"的占位设备, 让启动流程去等
                # 窗口出现, 而不是走进"启动游戏"分支误报"游戏路径不存在"。
                self._replace_pc_devices({})
                return None
            exe_list = exe_filter
            if isinstance(exe_list, str):
                exe_list = [exe_list]
            nick = name or (exe_list[0] if exe_list else "PC")
            # 投屏/云游戏窗口用固定 imei(和云鸣潮的 'browser' 一样常驻), 不能跟着
            # hwnd 变 —— 窗口重启后 hwnd 会换, 设备下拉里就成了另一个设备。
            # 云·鸣潮安卓UA 是浏览器云游戏, 必须和 NectarLink 桌面投屏分开,
            # 否则会共用 preferred/占位设备, 切过去还是落在手机投屏窗口上。
            if getattr(self, 'phone_mirror_cloud', False) and self.stream_window_mode:
                imei = 'pc_phone_mirror_cloud'
            elif self.phone_mirror_mode and self.stream_window_mode:
                imei = 'pc_phone_mirror_desktop'
            else:
                imei = f"pc_{hwnd}" if hwnd else "pc"
            pc_device = {"address": "", "imei": imei, "device": "windows",
                         "model": "", "nick": nick, "width": width,
                         "height": height,
                         "hwnd": nick, "capture": "windows",
                         "connected": hwnd > 0,
                         "full_path": full_path or self.config.get('pc_full_path'),
                         "real_hwnd": hwnd,
                         "exe": exe_list
                         }
            if self.phone_mirror_mode:
                # 手机投屏/云鸣潮安卓UA: 窗口里是安卓手机画面, 任务侧按安卓端处理(编队识别/切人等)。
                pc_device["phone_mirror"] = True
                if (self.stream_window_mode and not getattr(self, 'phone_mirror_cloud', False)
                        and not getattr(self, 'phone_mirror_engine_mode', False)):
                    pc_device["desktop_exe"] = True
            logger.info(f'update_pc_device pc_device: {pc_device}')
            if full_path and full_path != self.config.get('pc_full_path'):
                logger.info(f'start update_pc_device pc_full_path {full_path}')
                self.config['pc_full_path'] = full_path

            if width != 0:
                pc_device["resolution"] = f"{width}x{height}"
            self._report_child_session_window(pc_device)
            self._replace_pc_devices({imei: pc_device})
            return imei

    def _report_child_session_window(self, pc_device):
        """With the ChildSession capture the game window lives in the child session, not on
        this desktop; report its state there."""
        from ok.device.capture_methods.child_session import ChildSessionCaptureMethod
        if self._active_capture() != CHILD_SESSION or not isinstance(self.capture_method,
                                                                     ChildSessionCaptureMethod):
            return
        window = self.capture_method.hwnd_window
        pc_device['connected'] = window.exists
        if window.exists:
            pc_device['width'], pc_device['height'] = window.width, window.height
            pc_device['resolution'] = f'{window.width}x{window.height}'

    def update_browser_device(self):
        # 与 BrowserCaptureMethod.start_browser 同一套 WGC 守卫: 只有 WebRTC 路径
        # 读页面解码后的 <video>, 不依赖 Windows Graphics Capture, 可以在 WGC 不可用
        # 的系统(如 Win10)列出; 默认(省略)WGC 路径和显式 wgc 选择在该环境保持隐藏,
        # 避免设备列表出现一个启动时会被 start_browser 拒绝的设备。被门禁挡住时
        # 把残留的 browser 条目一并移除。两种模式都要定位 Win32 窗口, 非 Windows 直接隐藏。
        capture_mode = self.browser_config.get('capture', 'wgc') if self.browser_config else 'wgc'
        if (not IS_WINDOWS or not self.browser_config or
                (capture_mode != 'webrtc' and not windows_graphics_available())):
            self.device_dict.pop('browser', None)
            return
        width, height = self.browser_config.get('resolution', (1280, 720))
        nick = self.browser_config.get('nick', 'Browser')
        connected = False
        if isinstance(self.capture_method, BrowserCaptureMethod):
            connected = self.capture_method.connected()
        self.device_dict['browser'] = {
            "address": self._pc_browser_config().get('url'),
            "imei": 'browser',
            "device": "browser",
            "nick": nick,
            "width": width,
            "height": height,
            "connected": connected,
            "resolution": f"{width}x{height}"
        }

    def _ensure_preferred_phone_mirror(self):
        """投屏模式把 preferred 指到对应的常驻投屏/云窗口设备。

        设备刷新会替换 pc_* 条目, devices.json 里上次选的 imei 可能已经不存在;
        preferred 一丢, 任务侧 is_adb() 就退回 PC 分支, 手填的安卓编队不再生效。
        """
        preferred = self.get_preferred_device()
        # 三种投屏/云窗口各有自己的常驻 imei; 选错那个 preferred 会让任务在
        # 桌面端、云·鸣潮安卓UA、内置引擎之间走错设备。
        if getattr(self, 'phone_mirror_engine_mode', False):
            wanted = 'pc_phone_mirror'
        elif getattr(self, 'phone_mirror_cloud', False):
            wanted = 'pc_phone_mirror_cloud'
        else:
            wanted = 'pc_phone_mirror_desktop'
        if (preferred is not None and preferred.get('phone_mirror')
                and preferred.get('imei') == wanted):
            return
        # 用户明确切到云游戏后, 后台刷新不能再把他拉回投屏窗口:
        # 打开下拉选「云游戏」→ device_manager.start() → do_refresh() 这条链路
        # 曾经把 preferred 改回 pc_*, 浏览器刚起来就被关掉, 表现为切不到云游戏。
        #
        # 但"本次会话明确选过"是必要条件。日志 2026-12-06 00:16:31 的情况是:
        # 配置还是手机投屏, 上一次会话选云游戏留下的 preferred=browser 被一起
        # 读回来, 守卫把每次刷新都挡住, 投屏窗口明明在线却刷不出在线/选中,
        # 必须手动切一次云网页再切回去。启动时不能把旧 browser 当用户选择。
        phone_mirror_active = (
            getattr(self, 'phone_mirror_mode', False)
            or getattr(self, 'phone_mirror_engine_mode', False)
            or getattr(self, 'stream_window_mode', False)
        )
        cloud_selected_now = (
            getattr(self, '_cloud_device_selected', False)
            or not phone_mirror_active
        )
        if preferred is not None and preferred.get('device') == 'browser' and cloud_selected_now:
            logger.info('手机投屏: 当前设备是云游戏, 刷新不改回投屏设备。')
            return
        candidates = [d for d in self.device_dict.values() if d.get('phone_mirror')]
        if not candidates:
            return
        chosen = next((d for d in candidates if d.get('imei') == wanted), None)
        if chosen is None:
            if wanted == 'pc_phone_mirror_cloud':
                return
            chosen = candidates[0]
        imei = chosen.get('imei')
        if imei and self.config.get('preferred') != imei:
            logger.info(f'手机投屏: 设备列表刷新, preferred 改为 {imei}')
            self.config['preferred'] = imei

    def is_desktop_phone_mirror(self, device=None):
        """是否是抓 NectarLink 桌面窗口的投屏设备（不是内置引擎/云·鸣潮UA）。"""
        if getattr(self, 'phone_mirror_engine_mode', False):
            return False
        if getattr(self, 'phone_mirror_cloud', False):
            return False
        device = device if device is not None else self.get_preferred_device()
        if not device or not device.get('phone_mirror') or not device.get('desktop_exe'):
            return False
        return bool(getattr(self, 'stream_window_mode', False)
                    and getattr(self, 'phone_mirror_mode', False))

    def sync_desktop_phone_mirror_state(self, device=None):
        """按当前窗口重新计算桌面投屏设备的在线状态。

        设备列表里的 connected 由 find_hwnd 算出, 但 do_start() 随后会用
        capture_method.connected() 覆盖。WGC 还没建好 frame_pool 时那一帧是
        False, 界面就会显示断开, 必须切一次设备才恢复。这里按窗口真实存在
        再同步一次, 让 UI 和启动流程看到同一个在线状态。
        """
        if not self.is_desktop_phone_mirror(device):
            return None
        device = device if device is not None else self.get_preferred_device()
        title = self.windows_capture_config.get('title')
        if not title:
            return bool(device.get('connected'))
        try:
            from ok.util.window import find_hwnd
            name, hwnd, full_path, x, y, width, height, hwnds = find_hwnd(
                title, None, 0, 0, selected_hwnd=0, class_name=None,
                top_hwnd_class=None)
        except Exception as e:
            logger.debug(f'投屏设备状态刷新失败: {e}')
            return bool(device.get('connected'))
        online = hwnd > 0
        device['connected'] = online
        device['real_hwnd'] = hwnd
        if online:
            device['hwnd'] = name or device.get('hwnd') or 'NectarLink 手机投屏'
            device['width'] = width
            device['height'] = height
            device['resolution'] = f"{width}x{height}"
            if full_path:
                device['full_path'] = full_path
        return online

    def refresh_desktop_phone_mirror_hwnd(self):
        """让 HwndWindow 立刻按当前投屏窗口重新定位。

        update_window() 在宽高没变时不会主动定位窗口; 后台线程首次轮询之前,
        do_start() 已经读到了 exists=False 并写回设备表。这里同步刷一次, 避免
        "窗口在线但 UI 显示断开" 的时序竞态。
        """
        window = getattr(self, 'hwnd_window', None)
        if window is None:
            return False
        # HwndWindow.do_update_window_size() 开头会检查 device_manager.capture_method:
        # 还停留在 BrowserCaptureMethod 时(刚从云游戏切回投屏)会直接跳过定位,
        # 于是 WGC 拿到的永远是 exists=False, 任务会一直"等待游戏启动"。
        # 定位窗口与抓屏通道无关, 先临时摘掉旧抓屏对象再同步; use_windows_capture()
        # 随后会按新的窗口状态重建真正的抓屏通道。
        old_capture = getattr(self, 'capture_method', None)
        try:
            self.capture_method = None
            # 官方升级会把 devices.json 的 selected_exe 重置成鸣潮客户端。HwndWindow
            # 定位时会把它当 exe 过滤条件, 于是 title=NectarLink + exe=Client.exe
            # 永远匹配不到; update_pc_device 早就忽略了 selected_exe, 这里也要同步。
            preferred = self.get_preferred_device()
            if preferred and preferred.get('real_hwnd'):
                self.config['selected_exe'] = None
                self.config['selected_hwnd'] = preferred['real_hwnd']
            window.do_update_window_size()
        except Exception as e:
            logger.debug(f'投屏窗口同步失败: {e}')
        finally:
            self.capture_method = old_capture
        return bool(getattr(window, 'exists', False))

    def do_refresh(self, current=False):
        # 先把不需要网络探测的设备(投屏伪设备 / PC 窗口 / 云浏览器)放进列表并
        # 立刻发信号。以前要等 ADB/模拟器扫描(网桥模式下可能 arp + 逐 IP 探测
        # 十几秒)和 do_start(内核最多等 30 秒)全部结束才发一次, 界面上就是
        # 进去以后空好几秒。慢设备扫到后再补发一次, 列表 diff 更新即可。
        try:
            self.update_pc_device()
            self.update_browser_device()
        except Exception as e:
            logger.error('refresh error', e)

        if self.exit_event.is_set():
            return
        if getattr(self, 'phone_mirror_mode', False) or getattr(self, 'phone_mirror_engine_mode', False):
            self._ensure_preferred_phone_mirror()
        communicate.adb_devices.emit(True)

        try:
            # 手机投屏只用投屏通道, 没有必要再花十几秒去连 ADB / 模拟器。
            if not (getattr(self, 'phone_mirror_mode', False)
                    or getattr(self, 'phone_mirror_engine_mode', False)
                    or getattr(self, 'remote_desktop_mode', False)):
                self.refresh_emulators(current)
                self.refresh_phones(current)
        except Exception as e:
            logger.error('refresh error', e)

        if self.exit_event.is_set():
            return
        try:
            self.do_start(notify=False)
        finally:
            # do_start 可能把 connected 写成抓屏通道的瞬时状态; 桌面投屏以
            # 窗口是否真的存在为准, 否则 UI 会显示断开直到用户切换设备。
            if self.is_desktop_phone_mirror():
                self.sync_desktop_phone_mirror_state()
            communicate.adb_devices.emit(True)

        logger.debug(f'refresh {self.device_dict}')

    def refresh_phones(self, current=False):
        if self.adb_capture_config is None:
            return

        def refresh_one(adb_device):
            imei = self.adb_get_imei(adb_device)
            if imei is not None:
                preferred = self.get_preferred_device()
                if current and preferred is not None and preferred['imei'] != imei:
                    logger.debug(f"refresh current only skip others {preferred['imei']} != {imei}")
                    return None
                found = False
                for device in self.device_dict.values():
                    if device.get('adb_imei') == imei:
                        found = True
                        break
                if not found:
                    width, height = self.get_resolution(adb_device)
                    logger.debug(f'refresh_phones found an phone {adb_device}')
                    phone_device = {"address": adb_device.serial, "device": "adb", "connected": True, "imei": imei,
                                    "nick": adb_device.prop.model or imei, "player_id": -1,
                                    "resolution": f'{width}x{height}', "adb_imei": imei}
                    return imei, phone_device
            return None

        devices = list(self.adb.iter_device())
        if self.exit_event.is_set():
            return
            
        try:
            with ThreadPoolExecutor(max_workers=min(len(devices), 8) if devices else 1) as executor:
                results = list(executor.map(refresh_one, devices))

            for result in results:
                if result:
                    imei, device = result
                    self.device_dict[imei] = device
        except RuntimeError as e:
            if 'shutdown' in str(e):
                logger.debug(f'ThreadPoolExecutor failed during shutdown: {e}')
            else:
                raise
        logger.debug(f'refresh_phones done')

    def refresh_emulators(self, current=False):
        if self.adb_capture_config is None:
            return
        if not IS_WINDOWS:
            # Emulator discovery reads Windows install locations; ADB devices are
            # still found by refresh_phones.
            return
        from ok.alas.emulator_windows import EmulatorManager
        manager = EmulatorManager()
        installed_emulators = manager.all_emulator_instances
        logger.info(f'installed emulators {installed_emulators}')

        def refresh_one(emulator):
            preferred = self.get_preferred_device()
            if current and preferred is not None and preferred['imei'] != emulator.name:
                logger.debug(f"refresh current only skip others {preferred['imei']} != {emulator.name}")
                return None
            adb_device = self.adb_connect(emulator.serial)
            if adb_device is None:
                # MuMu 网桥(bridge)模式下 NAT 的 127.0.0.1:port 不会被监听,
                # adb 端口挂在虚拟机自己的局域网 IP 上, 需要自动发现。
                adb_device = self.adb_connect_bridge_fallback(emulator)
            if adb_device is not None:
                adb_width, adb_height = self.get_resolution(adb_device)
            else:
                adb_width, adb_height = 0, 0
            window_exe = resolve_emulator_window_exe(emulator.path, emulator.name)
            name, hwnd, full_path, x, y, width, height, _ = find_hwnd(
                None, window_exe, adb_width, adb_height, emulator.player_id)
            logger.info(
                f'adb_connect emulator result {window_exe} {emulator.player_id} {emulator.type} {adb_device} hwnd_size {width, height} adb_size {adb_width, adb_height} {name, hwnd}')
            connected = adb_device is not None
            address = adb_device.serial if adb_device is not None else emulator.serial
            emulator_device = {"address": address, "device": "adb", "full_path": emulator.path,
                               "connected": connected, "imei": emulator.name, "player_id": emulator.player_id,
                               "nick": name or emulator.name, "emulator": emulator}
            if adb_device is not None:
                emulator_device["resolution"] = f"{adb_width}x{adb_height}"
                emulator_device["adb_imei"] = self.adb_get_imei(adb_device)
            return emulator.name, emulator_device

        if self.exit_event.is_set():
            return
            
        try:
            with ThreadPoolExecutor(max_workers=min(len(installed_emulators), 8) if installed_emulators else 1) as executor:
                results = list(executor.map(refresh_one, installed_emulators))

            for result in results:
                if result:
                    name, device = result
                    self.device_dict[name] = device
        except RuntimeError as e:
            if 'shutdown' in str(e):
                logger.debug(f'ThreadPoolExecutor failed during shutdown: {e}')
            else:
                raise
        logger.info(f'refresh emulators {self.device_dict}')
    def get_resolution(self, device=None):
        if device is None:
            device = self.device
        width, height = 0, 0
        if device is not None:
            if resolution := self.resolution_dict.get(device.serial):
                return resolution
            frame = self.do_screencap(device)
            if frame is not None:
                height, width, _ = frame.shape
                logger.info(f'get_resolution capture frame frame.shape {width, height}')
                if self.supported_ratio is None or abs(width / height - self.supported_ratio) < 0.01:
                    self.resolution_dict[device.serial] = (width, height)
                else:
                    logger.warning(f'resolution error {device.serial} {self.supported_ratio} {width, height}')
            else:
                logger.info(f'get_resolution capture frame is None')
        return width, height

    def set_preferred_device(self, imei=None, index=-1):
        logger.debug(f"set_preferred_device {imei} {index}")
        if index != -1:
            imei = self.get_devices()[index]['imei']
        elif imei is None:
            imei = self.config.get("preferred")
        preferred = self.device_dict.get(imei)
        if preferred is None:
            if len(self.device_dict) > 0:
                connected_device = None
                for device in self.device_dict.values():
                    if device.get('connected') or connected_device is None:
                        connected_device = device
                logger.info(f'first start use first or connected device {connected_device}')
                preferred = connected_device
                imei = preferred['imei']
            else:
                logger.warning(f'no devices')
                return
        # 只有显式选中的设备才是"用户这次真的要云游戏"; 启动时从 devices.json
        # 读回来的 browser 不会走这里, 所以不会被误当成新选择。
        self._cloud_device_selected = bool(preferred.get('device') == 'browser')
        if self.config.get("preferred") != imei:
            logger.info(f'preferred device did change {imei}')
            self.config["preferred"] = imei
            if preferred.get('device') == 'windows' and preferred.get('real_hwnd'):
                self.select_hwnd(preferred.get('exe'), preferred.get('real_hwnd'))
            self.start()
        logger.debug(f'preferred device: {preferred}')

    def shell_device(self, device, *args, **kwargs):
        logger.debug(f'adb shell {device} {args} {kwargs}')
        if device is not None:
            try:
                return device.shell(*args, **kwargs)
            except Exception as e:
                error_msg = str(e).lower()
                if 'offline' in error_msg or 'closed' in error_msg:
                    logger.warning(f"shell_device: Device {device.serial} offline or closed, disconnecting to force reconnect. ({e})")
                    try:
                        self.adb.disconnect(device.serial)
                    except Exception as disc_e:
                        logger.error(f'shell_device disconnect failed: {disc_e}')
                raise
        else:
            raise Exception('Device is none')

    def adb_get_imei(self, device):
        try:
            return (self.shell_device(device, "settings get secure android_id", timeout=5) or
                    self.shell_device(device, "service call iphonesubinfo 4", timeout=5) or device.prop.model)
        except Exception as e:
            logger.error(f"adb_get_imei exception: {e}")
            return None

    def do_screencap(self, device) -> np.ndarray | None:
        if device is None:
            return None
        try:
            png_bytes = self.shell_device(device, "screencap -p", encoding=None, timeout=10)
            if png_bytes is not None and len(png_bytes) > 0:
                image_data = np.frombuffer(png_bytes, dtype=np.uint8)
                image = cv2.imdecode(image_data, cv2.IMREAD_COLOR)
                if image is not None:
                    return image
                else:
                    logger.error(f"Screencap image decode error, probably disconnected")
        except Exception as e:
            logger.error('screencap', e)

    def adb_ui_dump(self):
        device = self.device
        if device:
            try:
                dump_output = self.shell_device(device, ["uiautomator", "dump"], encoding='utf-8', timeout=60)
                match = re.search(r"/sdcard/.*\.xml", dump_output)
                if match:
                    dump_file_path = match.group(0)
                    logger.debug(f"Dumped UI file at: {dump_file_path}")
                    xml_content = None
                    local_file_path = os.path.join('temp', 'window_dump.xml')

                    if not os.path.exists('temp'):
                        os.makedirs('temp')

                    delete_if_exists(local_file_path)

                    device.sync.pull(dump_file_path, local_file_path)
                    if os.path.isfile(local_file_path):
                        with open(local_file_path, 'r', encoding='utf-8') as f:
                            xml_content = f.read()
                    return xml_content
                else:
                    logger.error(f"Error: Could not extract the file path from the output:  {dump_output}")
                    return None
            except Exception as e:
                logger.error('adb_ui_dump exception', e)

    def child_session_client(self):
        """v3.8.18 框架要的 agent client; 只有当真用了子会话时才会创建。"""
        if getattr(self, '_child_session_client', None) is None:
            from ok.child_session.client import AgentClient
            from ok.child_session.host import project_dir
            self._child_session_client = AgentClient(project_dir())
        return self._child_session_client

    def uses_child_session(self):
        """是否走子会话。

        我们的定制分支主推手机投屏 / 云游戏 / MuMu, 都不用子会话。
        就算配置里留着官方的 'child_session' 项、设备也是 windows,
        只要抓屏方式不是 ChildSession 就返回 False, 免得 start_device
        误进 _start_child_session 分支(那条路对投屏伪设备是死路)。
        """
        if getattr(self, 'phone_mirror_mode', False) or getattr(self, 'phone_mirror_engine_mode', False):
            return False
        if getattr(self, 'remote_desktop_mode', False):
            return False
        preferred = self.get_preferred_device()
        return (bool(getattr(self, 'child_session_config', None)) and preferred is not None
                and preferred.get('device') == 'windows'
                and self._active_capture() == CHILD_SESSION)

    def get_preferred_device(self):
        imei = self.config.get("preferred")
        preferred = self.device_dict.get(imei)
        return preferred

    def _active_capture(self):
        temp = self.__dict__.get('_temp_capture')
        return temp if temp is not None else self.config.get('capture')

    def _active_interaction(self):
        temp = self.__dict__.get('_temp_interaction')
        return temp if temp is not None else self.config.get('interaction')

    def get_preferred_capture(self):
        """Return the capture method in effect for the preferred device.

        devices.json 的 capture 是全局单值：从 PC/云游戏切到 MuMu 后可能残留
        另一个设备类型的值（如 'browser'）。保存值不在当前设备支持的方法里时，
        回退到 app config 为该设备声明的方法（MuMu 默认 ipc），再退到第一个
        可用方法。

        注意 'windows' 对模拟器是**合法**抓屏方式（窗口抓屏 WGC/BitBlt），
        拉海洛方块依赖它的屏幕坐标 get_abs_cords 与 Pynput 真实键盘旋转，
        不能当残留纠偏掉。
        """
        selected = DeviceManager._active_capture(self)
        available = self.available_capture_methods()
        if not available or selected in available:
            return selected
        preferred = self.get_preferred_device()
        if preferred and preferred.get('device') == 'adb':
            declared = (getattr(self, 'adb_capture_config', None) or {}).get('capture_method')
            if declared in available:
                return method_name(declared)
        return available[0]

    def get_preferred_interaction(self):
        """Return the interaction method in effect for the preferred device."""
        selected = DeviceManager._active_interaction(self)
        available = self.available_interaction_methods()
        if not available or selected in available:
            return selected
        return available[0]

    def available_capture_methods(self, device=None):
        """Return valid capture method identifiers for a selected device."""
        device = device or self.get_preferred_device()
        if not device:
            return []
        kind = device.get('device')
        if kind == 'windows':
            if getattr(self, 'remote_desktop_mode', False):
                return ['RemoteDesktop']
            configured = (self.windows_capture_config or {}).get('capture_method', [])
            methods = configured if isinstance(configured, list) else [configured]
            return [method_name(item) for item in (methods or ['windows']) if item]
        if kind == 'browser':
            return ['browser']
        # 模拟器/安卓设备: adb + ipc(MuMu) + windows(窗口抓屏)。
        # windows 必须保留 —— 拉海洛方块靠它拿屏幕坐标(get_abs_cords)并用
        # Pynput 真实键盘走 MuMu 键位映射旋转方块, IPC/adb 抓屏做不到。
        methods = ['adb', 'windows']
        emulator = device.get('emulator')
        if emulator is not None:
            try:
                from ok.alas.emulator_windows import Emulator
                if (emulator and emulator.type == Emulator.MuMuPlayer12
                        and 'MuMuPlayerGlobal' not in str(emulator.path)):
                    methods.append('ipc')
            except (AttributeError, ImportError):
                pass
        return methods

    def available_interaction_methods(self, device=None):
        """Return valid interaction method identifiers for a selected device."""
        device = device or self.get_preferred_device()
        if not device:
            return []
        kind = device.get('device')
        if kind == 'windows':
            if getattr(self, 'remote_desktop_mode', False):
                return ['RemoteDesktop']
            configured = (self.windows_capture_config or {}).get('interaction', [])
            methods = configured if isinstance(configured, list) else [configured]
            # The ChildSession capture only works with the ChildSession interaction, and
            # that interaction only reaches a game running in the child session.
            if self.child_session_config and DeviceManager._active_capture(self) == CHILD_SESSION:
                return [CHILD_SESSION]
            return [method_name(item) for item in (methods or ['Pynput']) if item]
        if kind == 'browser':
            return ['BrowserInteraction']
        if kind == 'adb':
            return ['ADBInteraction']
        return ['Default Interaction']

    def set_hwnd_name(self, hwnd_name):
        preferred = self.get_preferred_device()
        if preferred.get("hwnd") != hwnd_name:
            preferred['hwnd'] = hwnd_name
            if self.hwnd_window:
                self.hwnd_window.title = hwnd_name
            self.config.save_file()

    def set_capture(self, capture):
        if capture == CHILD_SESSION and not self.child_session_config:
            logger.warning('ChildSession capture ignored: child session is disabled')
            return
        if getattr(self, 'in_child_session', False):
            if self._active_capture() != capture:
                self._temp_capture = capture
                self.start()
            return
        if self.config.get("capture") != capture:
            self.config['capture'] = capture
            self.start()

    def set_interaction(self, interaction):
        interaction_name = interaction.__name__ if isinstance(interaction, type) else interaction
        if interaction_name == CHILD_SESSION and not self.child_session_config:
            logger.warning('ChildSession interaction ignored: child session is disabled')
            return
        
        config_interaction = self.windows_capture_config.get('interaction') if self.windows_capture_config else None
        if isinstance(interaction, str):
            if isinstance(config_interaction, list):
                for item in config_interaction:
                    if isinstance(item, type) and item.__name__ == interaction:
                        interaction = item
                        break
            elif isinstance(config_interaction, type) and config_interaction.__name__ == interaction:
                interaction = config_interaction

        if interaction_name not in self.available_interaction_methods({'device': 'windows'}) \
                and self._active_capture() == CHILD_SESSION and self.child_session_config:
            logger.warning(f'interaction {interaction_name} ignored: the ChildSession capture '
                           f'only works with the ChildSession interaction')
            return
        if self._active_interaction() != interaction_name:
            if getattr(self, 'in_child_session', False):
                self._temp_interaction = interaction_name
            else:
                self.config['interaction'] = interaction_name
            if interaction == CHILD_SESSION:
                self.win_interaction_class = ChildSessionInteraction
            elif interaction == 'PostMessage':
                self.win_interaction_class = PostMessageInteraction
            elif interaction == 'Genshin':
                self.win_interaction_class = GenshinInteraction
            elif interaction == 'ForegroundPostMessage':
                self.win_interaction_class = ForegroundPostMessageInteraction
            elif interaction == 'Pynput':
                self.win_interaction_class = PynputInteraction
            elif interaction and interaction != 'PyDirect':
                self.win_interaction_class = interaction
            else:
                self.win_interaction_class = PyDirectInteraction
            self.start()

    def get_hwnd_name(self):
        preferred = self.get_preferred_device()
        return preferred.get('hwnd')

    def ensure_hwnd(self, title, exe, frame_width=0, frame_height=0, player_id=-1, hwnd_class=None, top_hwnd_class=None):
        if self.hwnd_window is None:
            self.hwnd_window = HwndWindow(self.exit_event, title, exe, frame_width, frame_height, player_id,
                                          hwnd_class, global_config=self.global_config, device_manager=self, top_hwnd_class=top_hwnd_class)
        else:
            self.hwnd_window.update_window(title, exe, frame_width, frame_height, player_id, hwnd_class, top_hwnd_class)

    def use_windows_capture(self):
        if getattr(self, 'remote_desktop_mode', False):
            self._use_remote_desktop_capture()
            return
        if getattr(self, 'phone_mirror_engine_mode', False):
            self._use_phone_mirror_engine_capture()
        selected_method = self._active_capture()
        if selected_method == CHILD_SESSION and self.child_session_config:
            self._use_child_session_capture()
            return
        selected_method = self.config.get('capture')
        valid_methods = self.windows_capture_config.get('capture_method', [])
        if not selected_method or selected_method not in valid_methods:
             if valid_methods:
                 selected_method = valid_methods[0]
        # 投屏模式外面裹了一层适配器, 这里先取回真正的抓屏方法: 否则框架按
        # 类型判断("不是 WGC 就重建")会把适配器丢掉, 画面区裁剪就失效了。
        inner = self.capture_method
        if PhoneMirrorCaptureMethod is not None and isinstance(inner, PhoneMirrorCaptureMethod):
            inner = inner.inner
        self.capture_method = update_capture_method(self.windows_capture_config, inner, self.hwnd_window,
                                                    exit_event=self.exit_event, selected_method=selected_method)
        if self.capture_method is None:
            logger.error(f'cant find a usable windows capture')
        else:
            if (self.phone_mirror_mode and PhoneMirrorCaptureMethod is not None
                    and isinstance(self.capture_method, BaseWindowsCaptureMethod)):
                # 投屏: 窗口客户区里混着 NectarLink 的工具条和黑边, 裹一层适配器
                # 只保留手机画面, 并把画面归一化到模板原生分辨率(帧尺寸恒定,
                # 窗口被拖动时框架也不用反复重载模板资源)。
                self.capture_method = PhoneMirrorCaptureMethod(self.capture_method)
                logger.info('投屏抓屏已启用画面适配: 裁掉工具条/黑边 + 归一化到 1080 高的模板分辨率')
            logger.info(f'capture method {type(self.capture_method)}')
            if self.interaction:
                self.interaction.capture = self.capture_method

    def _use_remote_desktop_capture(self):
        """单电脑双机: 抓宿主主屏 + 向宿主注入键鼠 (host_screen_bridge.py)。"""
        cfg = self.remote_desktop_config or {}
        url = (cfg.get('url') or '').rstrip('/')
        old = self.capture_method
        if (isinstance(old, RemoteDesktopCaptureMethod) and old.base_url == url
                and getattr(self, 'remote_desktop_interaction', None) is not None):
            self.interaction = self.remote_desktop_interaction
            self.interaction.capture = old
            return
        if old is not None:
            try:
                old.close()
            except Exception:
                pass
        self.capture_method = RemoteDesktopCaptureMethod(
            url, exit_event=self.exit_event, token=cfg.get('token', ''),
            timeout=cfg.get('timeout', 5.0), monitor=cfg.get('monitor', 0),
            jpeg_quality=cfg.get('jpeg_quality', 85))
        self.remote_desktop_interaction = RemoteDesktopInteraction(
            self.capture_method, token=cfg.get('token', ''), timeout=cfg.get('timeout', 5.0))
        self.interaction = self.remote_desktop_interaction
        logger.info(f'单电脑双机: 采集/操作 = RemoteDesktop → {url or "(未配置 url)"}')

    def _use_phone_mirror_engine_capture(self):
        """内置投屏引擎: 画面从本机 socket 收, 不抓窗口。"""
        engine = self.phone_mirror_engine
        if engine is None or PhoneMirrorSocketCaptureMethod is None:
            logger.error('手机投屏: 投屏内核没起来, 无法抓屏')
            self.capture_method = None
            return
        if engine.port is None:
            # 这个引擎对象手里没有端口, 不代表内核没跑: ok-ww 重启过、或者上一次
            # 启动流程被取消, 内核进程还活着但当前对象没接上它(日志里能看到"内核
            # 就绪, 画面端口 xxxxx"和"还没就绪"交替刷屏)。start() 会先读 link.json,
            # 端口还能连通就直接复用 —— 比干等 2 秒再报错有用得多。
            # 只在这个引擎对象**从没**拉起过内核时自愈: 它的 process 是 None,
            # 说明端口信息纯粹是丢了。process 有值(哪怕是刚崩的)就别在这里反复
            # 重启 —— 那会让内核和手机端的「允许」提示刷屏。
            if engine.process is None and not engine.running:
                logger.info(f'手机投屏: 引擎没持有端口(id={id(engine)}), 尝试接回已在运行的内核')
                try:
                    engine.start()
                except Exception as e:
                    logger.debug(f'手机投屏: 自愈拉起投屏内核失败({e})')
            # 内核还活着 = 还在等手机上线 / 等手机上点「允许」, 多等一会儿;
            # 内核已经退了 = 没必要等, 直接把它报的原因说出来。
            timeout = 30.0 if engine.running else 2.0
            if not engine.wait_ready(timeout=timeout):
                reason = engine.failure_reason
                if reason:
                    logger.error(f'手机投屏: 投屏内核还没就绪: {reason}')
                else:
                    logger.error('手机投屏: 投屏内核还没就绪, '
                                 '请在手机上的 NectarLink 里点「允许」投屏')
                self.capture_method = None
                return
        old = self.capture_method
        if isinstance(old, PhoneMirrorSocketCaptureMethod):
            if old.port == engine.port and old.connected():
                # 已经连着同一个端口, 别每次启动流程都把 socket 重建一遍:
                # 重建的那几十毫秒里 connected() 是 False, 框架会顺手把设备
                # 判成"未连接"。
                logger.info(f'手机投屏: 复用已连上的画面通道, 端口 {engine.port}')
                old.adopted_by_task = True
                if self.interaction:
                    self.interaction.capture = self.capture_method
                return
            old.close()
        # 预览窗口可能已经先开了同一条 socket。直接接手它，别再开第二条：
        # 两条连接会让内核对每个客户端各拷一份全尺寸画面，还会各排一队，
        # 任一客户端慢一点预览画面就会越来越滞后。
        shared = PhoneMirrorSocketCaptureMethod.active_for_port(engine.port)
        if shared is not None:
            logger.info(f'手机投屏: 接手预览窗口已连上的画面通道, 端口 {engine.port}')
            shared.adopted_by_task = True
            self.capture_method = shared
            if self.interaction:
                self.interaction.capture = shared
            return
        self.capture_method = PhoneMirrorSocketCaptureMethod(engine.port, exit_event=self.exit_event)
        self.capture_method.adopted_by_task = True
        if not self.capture_method.start():
            # start() 已经等过首次连接; 到这儿还没连上, 说明回环端口不对或者内核刚退。
            logger.error(f'手机投屏: 连不上投屏内核的画面端口 {engine.port}')
        logger.info(f'手机投屏: 已连接投屏内核, 画面端口 {engine.port}')
        if self.interaction:
            self.interaction.capture = self.capture_method

    def start(self):
        self.handler.post(self.do_start, remove_existing=True, skip_if_running=True)

    def _sync_start(self, timeout=10.0):
        handler = getattr(self, 'handler', None)
        if handler is None or getattr(handler, 'thread', None) is threading.current_thread():
            self.do_start()
            return
        done = threading.Event()

        def _run():
            try:
                self.do_start()
            finally:
                done.set()

        if not handler.post(_run):
            self.do_start()
            return
        deadline = time.monotonic() + timeout
        while not done.is_set() and not self.exit_event.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                logger.warning('_sync_start timed out waiting for do_start')
                break
            done.wait(timeout=min(0.1, remaining))

    def get_local_overlay_source(self):
        """Return the local Win32 capture window for overlay attachment, or None."""
        from ok.device.capture_methods.child_session import ChildSessionCaptureMethod
        if isinstance(self.capture_method, (BrowserCaptureMethod, ChildSessionCaptureMethod)):
            return None
        hwnd_window = self.hwnd_window
        return None if getattr(hwnd_window, 'is_child_session', False) else hwnd_window

    def do_start(self, notify=True):
        logger.debug(f'do_start')
        preferred = self.get_preferred_device()
        if preferred is None:
            if self.device_dict:
                self.set_preferred_device()
            if notify:
                communicate.adb_devices.emit(True)
            return

        if preferred['device'] == 'windows' and getattr(self, 'remote_desktop_mode', False):
            # 单电脑双机: 没有本机窗口要定位/裁剪, 直接上宿主主屏桥。
            self.use_windows_capture()
            preferred['connected'] = bool(
                self.capture_method is not None and self.capture_method.connected())
        elif preferred['device'] == 'windows':
            title = self.windows_capture_config.get('title')
            exe = self.windows_capture_config.get('exe')
            if not exe and not title and preferred.get('real_hwnd'):
                exe = preferred.get('exe')

            if self.stream_window_mode:
                if self.phone_mirror_mode:
                    if getattr(self, 'phone_mirror_engine_mode', False):
                        # 内置投屏引擎: 画面来自本机 socket, 根本没有窗口, 也不做
                        # 16:9 裁剪 —— 手机画面比例由手机决定。
                        pass
                    else:
                        # 手机投屏: 窗口客户区里是手机画面(可能带 NectarLink 工具条
                        # 和黑边), 不做 16:9 参考尺寸裁剪 —— 手机画面比例由手机决定,
                        # 强行按 16:9 裁会把画面切掉。抓屏时由投屏适配层裁到画面区。
                        if getattr(self, 'phone_mirror_cloud', False):
                            # 云·鸣潮 安卓UA: 与 PC 端云鸣潮一样自动启动浏览器。
                            # 先关掉 PC 云浏览器, 释放共享的 playwright profile 锁。
                            old_capture = getattr(self, 'capture_method', None)
                            if isinstance(old_capture, BrowserCaptureMethod):
                                try:
                                    old_capture.close()
                                except Exception as e:
                                    logger.warning(f'关闭旧云游戏浏览器失败: {e}')
                                self.capture_method = None
                            if not self._ensure_cloud_phone_browser_started():
                                logger.warning('云·鸣潮安卓UA: 自动启动浏览器暂未就绪, 稍后刷新会继续尝试')
                        self.ensure_hwnd(title, exe,
                                         hwnd_class=self.windows_capture_config.get('hwnd_class'),
                                         top_hwnd_class=self.windows_capture_config.get('top_hwnd_class'))
                        # update_window 宽高没变化时不会立刻找窗口; 后台线程尚未
                        # 轮询到之前, capture.connected() 会按 exists=False 返回,
                        # UI 就短暂(有时一直到切换设备前)显示"已断开"。
                        self.refresh_desktop_phone_mirror_hwnd()
                        # 最大化后 NectarLink 不再自动改窗口尺寸, 画面尺寸稳定,
                        # 归一化后的帧尺寸也就恒定(模板不用反复重载)。
                        # 云游戏(浏览器)例外: 最大化只把浏览器窗口拉满, 网页视口仍是
                        # 启动时的大小, 抓到的帧会变成"大窗口 + 左上角一小块游戏画面",
                        # 模板与坐标换算全部失效, 所以这里跳过。
                        if not getattr(self, 'phone_mirror_cloud', False):
                            self.maximize_phone_mirror_window()
                        # 云游戏窗口: 标题栏是浏览器自己画的(Chromium 客户端装饰),
                        # 去不掉也不该去; 抓屏层按几何把这条裁掉(cloud_window)。
                else:
                    # 远控窗口一般带标题栏(甚至可能有黑边), 传一个 16:9 参考尺寸后
                    # find_hwnd 会先在窗口内部找 16:9 的画面区域, HwndWindow 也会按
                    # 比例裁掉多出来的高度, 这样抓屏内容和坐标换算才能对上。
                    ref_width = preferred.get('width') or 1920
                    self.ensure_hwnd(title, exe, ref_width, max(1, int(ref_width * 9 / 16)),
                                     hwnd_class=self.windows_capture_config.get('hwnd_class'),
                                     top_hwnd_class=self.windows_capture_config.get('top_hwnd_class'))
            else:
                self.ensure_hwnd(title, exe,
                                 hwnd_class=self.windows_capture_config.get('hwnd_class'),
                                 top_hwnd_class=self.windows_capture_config.get('top_hwnd_class'))
            self.use_windows_capture()
            if getattr(self, 'phone_mirror_cloud', False) and getattr(
                    self.capture_method, 'cloud_window', None) is not None:
                # 投屏抓屏层: 帧里那条浏览器标题栏按几何裁掉(见
                # PhoneMirrorCaptureMethod._cloud_picture_rect)。
                self.capture_method.cloud_window = True
            if getattr(self, 'phone_mirror_engine_mode', False) and PhoneMirrorInteraction is not None:
                # 内置引擎: 点击直接发给手机, 不用真实鼠标, 也不需要窗口在前台。
                if not isinstance(self.interaction, PhoneMirrorInteraction):
                    self.interaction = PhoneMirrorInteraction(self.capture_method)
                else:
                    self.interaction.capture = self.capture_method
            elif not isinstance(self.interaction, self.win_interaction_class):
                self.interaction = self.win_interaction_class(self.capture_method, self.hwnd_window)
            elif self.interaction:
                self.interaction.capture = self.capture_method
            if getattr(self, 'phone_mirror_engine_mode', False):
                # 内置引擎是个**伪设备**: 没有窗口、没有 exe, 也没有"外部设备"可以
                # 断线。它能不能用由 capture 层回答(内核没起来时 check_device_error
                # 会报), 所以这里恒为 True。
                #
                # 千万别写成 `capture_method.connected()`: 那是 socket 某一瞬间的
                # 状态, 落在线程重连的间隙里就把设备改成"未连接", 而启动流程对
                # "未连接的 windows 设备"只有两条路 —— 要求以管理员重启, 或者
                # 去启动游戏 exe(内置引擎没有 exe, 于是报"游戏路径不存在")。
                preferred['connected'] = True
            else:
                connected = self.capture_method is not None and self.capture_method.connected()
                if (not connected and self.is_desktop_phone_mirror(preferred)
                        and getattr(self.hwnd_window, 'exists', False)):
                    # WGC 刚绑定窗口时 frame_pool 可能还没建好, 但窗口本身已在线。
                    # 这里按抓屏通道存在先把设备标成在线, 真正能不能抓到帧仍由
                    # check_device_error / capture_method.connected() 后续把关。
                    connected = self.capture_method is not None
                preferred['connected'] = connected
            self.check_stream_window_resolution()
        elif preferred['device'] == 'browser':
            # 切到 PC 端云鸣潮: 释放安卓UA自动启动的浏览器及其 profile 锁。
            self._stop_cloud_phone_browser()
            if not isinstance(self.capture_method, BrowserCaptureMethod):
                if self.capture_method is not None:
                    self.capture_method.close()
                self.capture_method = BrowserCaptureMethod(
                    self._pc_browser_config(), self.exit_event, global_config=self.global_config)
                communicate.overlay_source_changed.emit()
            if not isinstance(self.interaction, BrowserInteraction):
                self.interaction = BrowserInteraction(self.capture_method)

            if not self.capture_method.connected():
                self.capture_method.start_browser()

            preferred['connected'] = self.capture_method.connected()
        else:
            self._stop_cloud_phone_browser()
            width, height = self.get_resolution()
            # 安卓设备下 capture 必须按当前设备纠偏：从 PC/云游戏切过来时
            # devices.json 可能残留 'windows'，照它走会去找启动器 exe 而 hwnd=0，
            # 明明 adb 已连上却报"设备未连接"。
            capture = self.get_preferred_capture()
            if capture == "windows":
                window_exe = resolve_emulator_window_exe(
                    preferred.get('full_path'), getattr(preferred.get('emulator'), 'name', None))
                self.ensure_hwnd(None, window_exe, width, height, preferred['player_id'])
                logger.info(f'do_start use windows capture {self.hwnd_window.title}')
                self.use_windows_capture()
                # 模拟器窗口抓屏 + 窗口消息交互(如 adb 配置里 interaction=PostMessage):
                # 把模拟器当普通 Windows 窗口驱动, 由模拟器自己的键位映射转成触屏操作。
                if (self.config.get('interaction') and self.win_interaction_class is not None
                        and self.win_interaction_class is not ADBInteraction
                        and self.hwnd_window is not None and self.capture_method is not None
                        and hasattr(self.capture_method, 'get_abs_cords')):
                    if not isinstance(self.interaction, self.win_interaction_class):
                        self.interaction = self.win_interaction_class(self.capture_method, self.hwnd_window)
                    else:
                        self.interaction.capture = self.capture_method
            else:
                if capture == 'ipc':
                    if not isinstance(self.capture_method, NemuIpcCaptureMethod):
                        if self.capture_method is not None:
                            self.capture_method.close()
                        self.capture_method = NemuIpcCaptureMethod(self, self.exit_event)
                    self.capture_method.update_emulator(self.get_preferred_device().get('emulator'))
                    logger.info(f'use ipc capture {preferred}')
                else:
                    if not isinstance(self.capture_method, ADBCaptureMethod):
                        logger.debug(f'use adb capture')
                        if self.capture_method is not None:
                            self.capture_method.close()
                        self.capture_method = ADBCaptureMethod(self, self.exit_event, width=width,
                                                               height=height)
                        logger.info(f'use adb capture {preferred}')
                if preferred.get('full_path'):
                    logger.info(f'ensure_hwnd for debugging {preferred} {width, height}')
                    emulator = preferred.get('emulator')
                    window_exe = resolve_emulator_window_exe(
                        preferred.get('full_path'), getattr(emulator, 'name', None))
                    self.ensure_hwnd(None, window_exe,
                                     width, height,
                                     preferred['player_id'])
                elif self.hwnd_window is not None:
                    self.hwnd_window.stop()
                    self.hwnd_window = None
                # 非窗口抓屏(ipc / adb 截图)一律走 ADBInteraction:
                # 输入由 BaseWWTask.send_key 叠一层真实键盘事件交给模拟器键位映射。
                # 窗口消息交互只在上面 capture == 'windows' 的分支里创建。
                if not isinstance(self.interaction, ADBInteraction):
                    self.interaction = ADBInteraction(self, self.capture_method, width, height)
                else:
                    self.interaction.capture = self.capture_method
                    self.interaction.width = width
                    self.interaction.height = height

            # 安卓设备启动: 模拟器/真机开机后游戏不会自动运行,
            # 这里等设备就绪后用 adb 把鸣潮拉起来(已经在前台则跳过)。
            try:
                self.adb_start_game()
            except Exception as e:
                logger.warning(f'do_start adb_start_game failed: {e}')

        if notify:
            communicate.adb_devices.emit(True)

    def update_resolution_for_hwnd(self):
        if self.hwnd_window is not None and self.hwnd_window.frame_aspect_ratio == 0 and self.adb_capture_config:
            width, height = self.get_resolution()
            logger.debug(f'update resolution for {self.hwnd_window} {width}x{height}')
            self.hwnd_window.update_frame_size(width, height)

    @property
    def device(self):
        if preferred := self.get_preferred_device():
            if self._device is None:
                logger.debug(f'get device connect {preferred}')
                self._device = self.adb_connect(preferred.get('address'))
            if self._device is not None and self._device.serial != preferred.get('address'):
                logger.info(f'get device adb device addr changed {preferred}')
                self._device = self.adb_connect(preferred.get('address'))
        else:
            logger.error(f'self.get_preferred_device returned None')
        return self._device

    def adb_kill_server(self):
        if self.adb is not None:
            self.adb.server_kill()
            logger.debug('adb kill_server')

    @property
    def width(self):
        if self.capture_method is not None:
            return self.capture_method.width
        return 0

    @property
    def height(self):
        if self.capture_method is not None:
            return self.capture_method.height
        return 0

    def update_device_list(self):
        pass

    def clear_devices(self):
        logger.info('clear_devices')
        self.device_dict.clear()
        self.config['preferred'] = ''
        self._cloud_device_selected = False
        self.config['selected_hwnd'] = 0
        self.config['pc_full_path'] = ''
        self._device = None
        self.resolution_dict.clear()

    def shell(self, *args, **kwargs):
        device = self.device
        logger.debug(f'adb shell {device} {args} {kwargs}')
        if device is not None:
            return self.shell_device(device, *args, **kwargs)
        else:
            raise Exception('Device is none')

    def device_connected(self):
        preferred = self.get_preferred_device()
        if preferred['device'] == 'windows' or preferred['device'] == 'browser':
            return True
        elif self.device is not None:
            try:
                state = self.shell('echo 1', timeout=3)
                logger.debug(f'device_connected check device state is {state}')
                return state is not None
            except Exception as e:
                logger.error(f'device_connected error occurred, {e}')

    def get_exe_path(self, device):
        if self.phone_mirror_mode and device.get('device') == 'windows':
            # 投屏/云游戏: 鸣潮跑在手机或浏览器云端, 本机没有可启动的 exe。
            if getattr(self, 'phone_mirror_cloud', False):
                logger.info('云·鸣潮安卓UA模式: 游戏在浏览器云游戏窗口里, 本机不启动游戏; '
                            '由内置启动器自动打开安卓UA浏览器窗口(含触摸桥)。')
            else:
                logger.info('手机投屏模式: 游戏在手机上运行, 本机不启动游戏; '
                            '请确认 NectarLink 的手机投屏窗口已打开。')
            return None
        path = device.get('full_path')
        if device.get(
                'device') == 'windows' and self.windows_capture_config:
            if not path or path == "none":
                path = None
            if calculate := self.windows_capture_config.get(
                    'calculate_pc_exe_path'):
                calculate_path = path
                if isinstance(calculate, str):
                    path = calculate
                else:
                    try:
                        path = calculate(calculate_path)
                    except Exception as e:
                        logger.error(
                            f'calculate_pc_exe_path failed for caller path {calculate_path}: {e}', e)
                        return None
                logger.info(
                    f'calculate_pc_exe_path caller path {calculate_path}, result {path}')
                if isinstance(path, str) and '://' in path:
                    logger.info(f'path is a url skip checking {path}')
                    return path
            if path and os.path.exists(path):
                return path
            return None
        if not path:
            return None
        elif emulator := device.get('emulator'):
            from ok.alas.platform_windows import get_emulator_exe
            return get_emulator_exe(emulator)
        else:
            return None

    def adb_check_installed(self, packages):
        installed = self.shell('pm list packages', timeout=30)
        if isinstance(packages, str):
            packages = [packages]
        for package in packages:
            if package in installed:
                return package

    def adb_check_in_front(self, packages):
        if not packages:
            return True
        front = self.device is not None and self.device.app_current()
        logger.debug(f'adb_check_in_front {front}')
        if front:
            if isinstance(packages, str):
                packages = [packages]
            for package in packages:
                if package == front.package:
                    return True

    def adb_start_package(self, package):
        self.shell(f'monkey -p {package} -c android.intent.category.LAUNCHER 1')

    def adb_ensure_in_front(self):
        front = self.adb_check_in_front(self.packages)
        logger.debug(f'adb_ensure_in_front {front}')
        if front:
            return front
        elif installed := self.adb_check_installed(self.packages):
            self.adb_start_package(installed)
            return True

    def adb_wait_device_ready(self, timeout=None):
        """等待安卓设备(模拟器)开机就绪。

        模拟器刚起来时 adb 可能还没连上, 或者系统还在开机动画中, 此时执行
        命令会失败。这里轮询到设备能正常回命令为止, 返回是否就绪。
        """
        timeout = ADB_DEVICE_READY_TIMEOUT if timeout is None else timeout
        deadline = time.time() + timeout
        while not self.exit_event.is_set():
            try:
                if self.device is None:
                    # adb 还没连上(模拟器仍在开机): 这里不空等,
                    # 交给"等待设备就绪"的循环下一轮再试。
                    logger.debug('adb_wait_device_ready: device not connected yet')
                    return False
                if self.shell('echo ok', timeout=5):
                    return True
            except Exception as e:
                logger.debug(f'adb_wait_device_ready: device not ready yet ({e})')
            if time.time() >= deadline:
                return False
            time.sleep(1)
        return False

    def adb_start_game(self, force=False):
        """安卓设备启动流程里用 adb 拉起鸣潮。

        模拟器/真机开机后游戏并不会自动运行, 这里显式发 LAUNCHER intent 把
        鸣潮拉起来。已经在前台就不做任何事; 有冷却时间, 避免"等待设备就绪"
        的循环里反复拉起。返回是否成功拉起(或本来就在前台)。
        """
        if not self.packages:
            logger.debug('adb_start_game: no packages configured')
            return False
        now = time.time()
        if not force and now - self._adb_game_start_at < ADB_GAME_START_COOLDOWN:
            logger.debug('adb_start_game: cooling down, skip')
            return False
        try:
            if self.adb_check_in_front(self.packages):
                logger.debug('adb_start_game: game already in front')
                self._adb_game_start_at = now
                return True
            if not self.adb_wait_device_ready():
                logger.warning('adb_start_game: 安卓设备未就绪, 稍后重试拉起游戏')
                return False
            installed = self.adb_check_installed(self.packages)
        except Exception as e:
            logger.warning(f'adb_start_game: 查询游戏包名失败: {e}')
            return False
        if not installed:
            logger.warning(f'adb_start_game: 未找到鸣潮包名 {self.packages}')
            return False
        logger.info(f'adb_start_game: 拉起鸣潮 {installed}')
        try:
            self.adb_start_package(installed)
        except Exception as e:
            logger.warning(f'adb_start_game: 拉起鸣潮失败: {e}')
            return False
        self._adb_game_start_at = now
        return True

    def update_capture(self, config: dict):
        import time
        logger.info(f'update_capture {config}')
        if 'windows' in config:
            win_config = config['windows']
            reset_selected_hwnd = any(
                key in win_config for key in ('title', 'exe', 'hwnd_class', 'top_hwnd_class', 'selected_hwnd')
            )
            selected_hwnd = self.config.get('selected_hwnd')
            self.clear_devices()
            if not reset_selected_hwnd:
                self.config['selected_hwnd'] = selected_hwnd
            for key in ('title', 'hwnd_class', 'top_hwnd_class'):
                if key in win_config:
                    self.windows_capture_config[key] = win_config[key]
            if 'exe' in win_config:
                exe_val = win_config['exe']
                self.windows_capture_config['exe'] = [exe_val] if isinstance(exe_val, str) else exe_val
                self.config['selected_exe'] = exe_val if isinstance(exe_val, str) else exe_val[0]
            if 'selected_hwnd' in win_config:
                self.config['selected_hwnd'] = win_config['selected_hwnd']

            imei = self.update_pc_device()
            if not imei:
                raise Exception("Cannot find window")

            pc = self.device_dict.get(imei)
            if not pc or not pc.get('connected'):
                logger.error(f"Cannot find window. PC device data: {pc}, config: {self.windows_capture_config}")
                raise Exception("Cannot find window")

            self.set_preferred_device(imei)

            # Capture first: it decides which interactions are allowed (ChildSession pairs them).
            if 'capture_method' in win_config:
                self.set_capture(win_config['capture_method'])
            elif 'capture' in win_config:
                self.set_capture(win_config['capture'])
            if 'interaction' in win_config:
                self.set_interaction(win_config['interaction'])

            self._sync_start()

            if 'resolution' in win_config:
                resolution = win_config['resolution']
                if getattr(self, 'hwnd_window', None):
                    for _ in range(50):
                        if self.hwnd_window.hwnd:
                            break
                        time.sleep(0.1)
                    if self.hwnd_window.hwnd:
                        logger.info(f'update_capture try_resize_to {resolution}')
                        res = self.hwnd_window.try_resize_to([resolution])
                        if not res:
                            raise Exception(f"Failed to resize window to {resolution}")
            if getattr(self, 'hwnd_window', None):
                self.hwnd_window.do_update_window_size()
                logger.info(f'update_capture window size {self.hwnd_window.width}x{self.hwnd_window.height}')

        elif 'adb' in config:
            adb_config = config['adb']
            self.clear_devices()
            if 'packages' in adb_config:
                self.packages = adb_config['packages']

            self.refresh_phones()
            self.refresh_emulators()

            connected_adb = None
            for device in self.get_devices():
                if device.get('device') == 'adb' and device.get('connected'):
                    connected_adb = device
                    break

            if not connected_adb:
                raise Exception("Cannot find an connected ADB device")

            self.set_preferred_device(connected_adb['imei'])

            if 'interaction' in adb_config:
                self.set_interaction(adb_config['interaction'])
            if 'capture_method' in adb_config:
                self.set_capture(adb_config['capture_method'])
            elif 'capture' in adb_config:
                self.set_capture(adb_config['capture'])

            if self.packages:
                if not self.adb_ensure_in_front():
                    raise Exception("Failed to start app packages")

            if 'resolution' in adb_config:
                resolution = adb_config['resolution']
                current_res = self.get_resolution()
                if current_res[0] != resolution[0] or current_res[1] != resolution[1]:
                    try:
                        self.shell(f"wm size {resolution[0]}x{resolution[1]}")
                        self.resolution_dict.clear() # clear cache
                    except Exception as e:
                        raise Exception(f"Failed to resize ADB to {resolution}: {e}")

        elif 'browser' in config:
            browser_config = config['browser']
            self.clear_devices()
            if not getattr(self, 'browser_config', None):
                self.browser_config = {}
            self.browser_config.update(browser_config)

            self.update_browser_device()
            bd = self.device_dict.get('browser')
            if not bd:
                 raise Exception("Cannot initialize browser device")

            self.set_preferred_device('browser')
            self.set_capture('browser')

            if 'resolution' in browser_config:
                resolution = browser_config['resolution']
                try:
                    if getattr(self, 'capture_method', None) and hasattr(self.capture_method, 'page'):
                         async def _resize():
                             await self.capture_method.page.set_viewport_size({'width': resolution[0], 'height': resolution[1]})
                         self.capture_method.run_in_loop(_resize())
                except Exception as e:
                    raise Exception(f"Failed to resize browser to {resolution}: {e}")

    def ensure_capture(self, config: dict):
        import time
        logger.info(f'ensure_capture {config}')
        self.clear_devices()
        if 'windows' in config:
            win_config = config['windows']
            for key in ('title', 'hwnd_class', 'top_hwnd_class'):
                if key in win_config:
                    self.windows_capture_config[key] = win_config[key]
                else:
                    self.windows_capture_config.pop(key, None)
            if 'exe' in win_config:
                exe_val = win_config['exe']
                self.windows_capture_config['exe'] = [exe_val] if isinstance(exe_val, str) else exe_val
                self.config['selected_exe'] = exe_val if isinstance(exe_val, str) else exe_val[0]
                
            self.config['selected_hwnd'] = 0
                
            imei = self.update_pc_device()
            if not imei:
                raise Exception("Cannot find window")
            
            pc = self.device_dict.get(imei)
            if not pc or not pc.get('connected'):
                logger.error(f"Cannot find window. PC device data: {pc}, config: {self.windows_capture_config}")
                raise Exception("Cannot find window")
            
            self.set_preferred_device(imei)
            
            # Capture first: it decides which interactions are allowed (ChildSession pairs them).
            if 'capture_method' in win_config:
                self.set_capture(win_config['capture_method'])
            else:
                self.set_capture('windows')
            if 'interaction' in win_config:
                self.set_interaction(win_config['interaction'])

            self._sync_start()
                
            if 'resolution' in win_config:
                resolution = win_config['resolution']
                if getattr(self, 'hwnd_window', None):
                    for _ in range(50):
                        if self.hwnd_window.hwnd:
                            break
                        time.sleep(0.1)
                    if self.hwnd_window.hwnd:
                        logger.info(f'ensure_capture try_resize_to {resolution}')
                        res = self.hwnd_window.try_resize_to([resolution])
                        if not res:
                            raise Exception(f"Failed to resize window to {resolution}")
            if getattr(self, 'hwnd_window', None):
                self.hwnd_window.do_update_window_size()
                logger.info(f'ensure_capture window size {self.hwnd_window.width}x{self.hwnd_window.height}')

        elif 'adb' in config:
            adb_config = config['adb']
            if 'packages' in adb_config:
                self.packages = adb_config['packages']
                
            self.refresh_phones()
            self.refresh_emulators()
            
            connected_adb = None
            for device in self.get_devices():
                if device.get('device') == 'adb' and device.get('connected'):
                    connected_adb = device
                    break
                    
            if not connected_adb:
                raise Exception("Cannot find an connected ADB device")
                
            self.set_preferred_device(connected_adb['imei'])
            
            if 'interaction' in adb_config:
                self.set_interaction(adb_config['interaction'])
            if 'capture_method' in adb_config:
                self.set_capture(adb_config['capture_method'])
            elif self._active_capture() not in ('adb', 'ipc'):
                self.set_capture('adb')
                
            if self.packages:
                if not self.adb_ensure_in_front():
                    raise Exception("Failed to start app packages")
                    
            if 'resolution' in adb_config:
                resolution = adb_config['resolution']
                current_res = self.get_resolution()
                if current_res[0] != resolution[0] or current_res[1] != resolution[1]:
                    try:
                        self.shell(f"wm size {resolution[0]}x{resolution[1]}")
                        self.resolution_dict.clear() # clear cache
                    except Exception as e:
                        raise Exception(f"Failed to resize ADB to {resolution}: {e}")

        elif 'browser' in config:
            browser_config = config['browser']
            if not getattr(self, 'browser_config', None):
                self.browser_config = {}
            self.browser_config.update(browser_config)
            
            self.update_browser_device()
            bd = self.device_dict.get('browser')
            if not bd:
                 raise Exception("Cannot initialize browser device")
            
            self.set_preferred_device('browser')
            self.set_capture('browser')
            
            if 'resolution' in browser_config:
                resolution = browser_config['resolution']
                try:
                    if getattr(self, 'capture_method', None) and hasattr(self.capture_method, 'page'):
                         async def _resize():
                             await self.capture_method.page.set_viewport_size({'width': resolution[0], 'height': resolution[1]})
                         self.capture_method.run_in_loop(_resize())
                except Exception as e:
                    raise Exception(f"Failed to resize browser to {resolution}: {e}")
