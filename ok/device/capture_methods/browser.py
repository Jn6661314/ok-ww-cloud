import asyncio
import concurrent.futures
import ctypes
import os
import re
import threading
import time
from urllib.parse import urlsplit
from ctypes import wintypes

import cv2
import numpy as np
import win32con
import win32gui

from ok.core.events import communicate
from ok.task.exceptions import CaptureBusyException, CaptureException
from ok.util.logger import Logger
from ok.util.window import DWMWA_EXTENDED_FRAME_BOUNDS, windows_graphics_available, find_hwnd

from ok.device import browser_cdp
from ok.device.capture_methods.base import BaseCaptureMethod
from ok.device.capture_methods.browser_webrtc import (
    PEER_CONNECTION_REGISTRY_JS,
    STATUS_ENDED,
    TAP_JS,
    WebRtcFrameReceiver,
    parse_message,
    place_in_viewport,
)
from ok.device.capture_methods.windows_graphics import WindowsGraphicsCaptureMethod

logger = Logger.get_logger(__name__)

# WebRTC capture mode: how often to look for (or re-check) the page's video, and how long a
# page screenshot may take when there is no video.
TAP_CHECK_INTERVAL = 1.0
SCREENSHOT_TIMEOUT_MS = 3000
FRAME_SOURCE_TIMEOUT = 10
TAP_RETRY_AFTER_FAILURE = 30

# 启动/关闭的硬超时, 以及关闭超时后强杀进程的兜底。
# 云鸣潮冷启动 = 起 Chrome + 导航(默认 navigation_timeout 60s) + 页面初始化, 超过 15 秒
# 是常态。旧值用 run_in_loop 的默认 15 秒, 一次正常启动会被当成超时取消, 自动重启于是
# 卡在"旧实例已关、新实例没起来"这一步。
STARTUP_TIMEOUT = 90
CLOSE_TIMEOUT = 8
# 只认这些浏览器进程名, 避免误杀用户自己的其他程序。
BROWSER_PROCESS_NAMES = {'chrome.exe', 'msedge.exe', 'chromium.exe', 'brave.exe', '360se.exe'}


def profile_user_data_dir() -> str:
    """本应用浏览器 profile 目录(与 _launch_browser_async 里的 user_data_dir 一致)。"""
    return os.path.abspath(os.path.join('cache', 'playwright'))


def profile_browser_pids(user_data_dir: str | None = None) -> list[int]:
    """命令行里带本应用 profile 目录的浏览器进程(含僵死但没退出的)。"""
    target = os.path.normcase(user_data_dir or profile_user_data_dir())
    try:
        import psutil
    except Exception:  # pragma: no cover - psutil 随运行时一起发布
        return []
    pids = []
    for proc in psutil.process_iter(['pid', 'name', 'cmdline']):
        try:
            if (proc.info.get('name') or '').lower() not in BROWSER_PROCESS_NAMES:
                continue
            cmdline = proc.info.get('cmdline') or []
            if any(target in os.path.normcase(part) for part in cmdline if part):
                pids.append(proc.info['pid'])
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            continue
    return pids


def kill_profile_browsers(user_data_dir: str | None = None, wait: float = 3.0) -> int:
    """强杀仍占用本应用 profile 的浏览器进程, 返回杀掉的进程数。

    自动重启卡死的死结就在这里: 页面冻结时 ``browser.close()`` 会一直等进程自己退出,
    协程卡在 await 里永远不会返回, 旧进程又一直占着 ``cache/playwright`` —— 新实例
    起不来、profile 也换不了, 表现就是"点了自动重启就再也不动"。只杀命令行里带我们
    这个 profile 目录的进程, 用户自己开的 Chrome 不受影响。
    """
    try:
        import psutil
    except Exception:  # pragma: no cover
        return 0
    target_pids = profile_browser_pids(user_data_dir)
    if not target_pids:
        return 0
    killed = []
    for pid in target_pids:
        try:
            proc = psutil.Process(pid)
            proc.kill()
            killed.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            continue
    if killed:
        try:
            psutil.wait_procs(killed, timeout=wait)
        except Exception:  # pragma: no cover - 只能尽力而为
            pass
    return len(killed)

# 云游戏页面的指针锁处理有三档(配置「云游戏」->「锁定鼠标模式」):
#   real(默认): 放行浏览器原生 requestPointerLock。锁定后事件坐标被冻结, SDK 用
#       「冻结坐标 + 位移累计」, 结果精确; 同时浏览器按规范收掉系统光标——这就是
#       「隐藏系统鼠标光标」的实现方式(与 ok-cloud-pointer-lock / 云鸣潮真实鼠标锁插件
#       同一套逻辑)。按 Alt/Esc 呼出菜单或页面释放锁定时浏览器自动恢复光标, 不需要
#       往页面注入 cursor:none 样式。代价是锁定期间鼠标被窗口捕获、要求窗口在前台。
#   off: 拒绝页面的锁定请求, 页面始终按"未锁定"处理, 鼠标坐标就是画面内的绝对
#       位置, 系统光标始终可见。关闭「隐藏系统鼠标光标」或自动任务临时接管时用它。
#   fake(旧): 只伪造 DOM 状态(见 FAKE_POINTER_LOCK_JS)。SDK 会误以为已锁定而进入
#       「绝对坐标 + 位移累计」分支, 同一段位移被算两遍 → 光标越滑越偏、冲出画面。
#       仅为复现历史问题保留。
POINTER_LOCK_OFF_JS = '''() => {
  if (window.__okPointerLockOff) {
    return true;
  }
  window.__okPointerLockOff = true;
  const deny = function () {
    return Promise.reject(new DOMException('pointer lock disabled by ok-ww', 'NotSupportedError'));
  };
  Element.prototype.requestPointerLock = deny;
  if (window.HTMLElement && HTMLElement.prototype.requestPointerLock) {
    HTMLElement.prototype.requestPointerLock = deny;
  }
  Object.defineProperty(Document.prototype, 'pointerLockElement', {
    configurable: true,
    get() { return null; },
  });
  Document.prototype.exitPointerLock = function () {};
  // 页面可能已把原生函数缓存到元素自身。
  for (const el of document.querySelectorAll('video, canvas')) {
    if (Object.prototype.hasOwnProperty.call(el, 'requestPointerLock')) {
      el.requestPointerLock = deny;
    }
  }
  return true;
}'''

# Pages ask for pointer lock on mouse down (e.g. cloud game SDKs). The automated browser window is
# usually not the OS foreground window, so Chromium rejects the lock (pointerlockerror) and such pages
# fall back to cursor mode, drop the click or send Esc. Fake a granted lock; pages still release it
# through exitPointerLock exactly as with a real lock. Disable with browser config 'fake_pointer_lock': False.
FAKE_POINTER_LOCK_JS = '''() => {
  if (window.__okFakePointerLock === undefined) {
    window.__okFakePointerLock = null;
    Object.defineProperty(Document.prototype, 'pointerLockElement', {configurable: true,
      get() { return window.__okFakePointerLock; }});
    window.__okRequestPointerLock = function () {
      if (window.__okFakePointerLock !== this) {
        window.__okFakePointerLock = this;
        document.dispatchEvent(new Event('pointerlockchange'));
      }
      return Promise.resolve();
    };
    Element.prototype.requestPointerLock = window.__okRequestPointerLock;
    Document.prototype.exitPointerLock = function () {
      if (window.__okFakePointerLock) {
        window.__okFakePointerLock = null;
        document.dispatchEvent(new Event('pointerlockchange'));
      }
    };
  }
  // Already loaded pages may have cached the native function on the element itself.
  for (const el of document.querySelectorAll('video, canvas')) {
    if (Object.prototype.hasOwnProperty.call(el, 'requestPointerLock')) {
      el.requestPointerLock = window.__okRequestPointerLock;
    }
  }
  return true;
}'''

# 可逆指针锁桥接: 与上面两段只读/单向脚本不同, 它保留原生 requestPointerLock/
# exitPointerLock 的引用, 因此 **运行中可以在 real / fake / off 三档之间来回切换**,
# 不需要重载页面(云游戏重新加载 = 重连、丢进度)。
#
# 它同时是「云鸣潮视角锁」这类第三方插件的底座: 插件只调 setMode(), 不再各自重刷
# prototype, 也就不会出现两个 JS 抢同一份 DOM 状态、切档后 SDK 状态错乱的问题。
# 语义与三档一致:
#   real - 完全还原原生实现(锁定期间事件坐标被冻结);
#   fake - 伪造已锁定(仅为复现旧问题保留);
#   off  - 拒绝锁定请求, pointerLockElement 恒为 null(纯绝对坐标)。
LIVE_POINTER_LOCK_BRIDGE_JS = '''(mode) => {
  if (!window.__okPointerLockBridge) {
    const nativeReq = Element.prototype.requestPointerLock;
    const nativeExit = Document.prototype.exitPointerLock;
    const nativeDesc = Object.getOwnPropertyDescriptor(Document.prototype, 'pointerLockElement');
    const deny = function () {
      return Promise.reject(new DOMException('pointer lock disabled by ok-ww', 'NotSupportedError'));
    };
    const fakeReq = function () {
      if (window.__okFakePointerLock !== this) {
        window.__okFakePointerLock = this;
        document.dispatchEvent(new Event('pointerlockchange'));
      }
      return Promise.resolve();
    };
    const fakeExit = function () {
      if (window.__okFakePointerLock) {
        window.__okFakePointerLock = null;
        document.dispatchEvent(new Event('pointerlockchange'));
      }
    };
    const bridge = {
      mode: null,
      nativeRequest: nativeReq,
      setMode(next) {
        const target = next === 'real' ? 'real' : (next === 'fake' ? 'fake' : 'off');
        const changed = bridge.mode !== target;
        let nativeLocked = false;
        try {
          nativeLocked = !!(nativeDesc && nativeDesc.get && nativeDesc.get.call(document));
        } catch (e) {}
        // 先无条件还原原生实现, 再按目标档位覆盖; 这样任何档位都能从任何档位切过去。
        Element.prototype.requestPointerLock = nativeReq;
        Document.prototype.exitPointerLock = nativeExit;
        try {
          if (nativeDesc) {
            Object.defineProperty(Document.prototype, 'pointerLockElement', nativeDesc);
          } else {
            delete Document.prototype.pointerLockElement;
          }
        } catch (e) {}
        window.__okFakePointerLock = null;
        if (target !== 'real' && nativeLocked) {
          // 运行中从真实锁定切走时先真正释放 OS 级指针锁, 否则系统光标仍被窗口捕获
          try { nativeExit.call(document); } catch (e) {}
        }
        let elementFn = nativeReq;
        if (target === 'fake') {
          window.__okRequestPointerLock = fakeReq;
          Element.prototype.requestPointerLock = fakeReq;
          Document.prototype.exitPointerLock = fakeExit;
          Object.defineProperty(Document.prototype, 'pointerLockElement', {
            configurable: true,
            get() { return window.__okFakePointerLock; },
          });
          elementFn = fakeReq;
        } else if (target === 'off') {
          Element.prototype.requestPointerLock = deny;
          if (window.HTMLElement && HTMLElement.prototype.requestPointerLock) {
            HTMLElement.prototype.requestPointerLock = deny;
          }
          Document.prototype.exitPointerLock = function () {};
          Object.defineProperty(Document.prototype, 'pointerLockElement', {
            configurable: true,
            get() { return null; },
          });
          elementFn = deny;
        }
        // 页面可能已把某个函数缓存到元素自身, 逐元素纠正。
        for (const el of document.querySelectorAll('video, canvas')) {
          if (Object.prototype.hasOwnProperty.call(el, 'requestPointerLock')) {
            el.requestPointerLock = elementFn;
          }
        }
        bridge.mode = target;
        if (changed) {
          document.dispatchEvent(new Event('pointerlockchange'));
        }
        return target;
      },
    };
    window.__okPointerLockBridge = bridge;
  }
  return window.__okPointerLockBridge.setMode(mode || window.__okPointerLockBridge.mode || 'real');
}'''


def _bridge_init_script(mode: str) -> str:
    """把桥接包成可注册为 init script 的自执行串, 每次页面加载按 ``mode`` 落档。"""
    target = mode if mode in ('real', 'fake', 'off') else _POINTER_LOCK_DEFAULT
    return f'(() => {{ const apply = {LIVE_POINTER_LOCK_BRIDGE_JS}; apply("{target}"); }})()'


# Pages normally report themselves hidden/unfocused when their window is in the
# background, and web games stop accepting input in that state. Report the page as
# always visible and focused so automation keeps working while the browser window
# is behind other windows. Disable with browser config 'background_input': False.
BACKGROUND_INPUT_JS = '''() => {
  if (window.__okBackgroundInput === undefined) {
    window.__okBackgroundInput = true;
    Object.defineProperty(document, 'hasFocus', {configurable: true, value: () => true});
    Object.defineProperty(document, 'hidden', {configurable: true, get: () => false});
    Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => 'visible'});
    window.addEventListener('blur', () => window.dispatchEvent(new Event('focus')));
    window.dispatchEvent(new Event('focus'));
  }
  return true;
}'''

# 云游戏页面里禁止浏览器默认右键菜单(返回/刷新/另存为)。自动化偶尔会发
# 右键(视角/清理残留按键), 菜单弹在登录页或游戏画面上会挡住操作。
SUPPRESS_CONTEXT_MENU_JS = '''() => {
  if (window.__okContextMenuSuppressed) return true;
  window.__okContextMenuSuppressed = true;
  window.addEventListener('contextmenu', (event) => event.preventDefault(), true);
  return true;
}'''

# 隐藏浏览器页面内渲染的光标。
#
# 背景: 云游戏是另一个进程的 Chrome/Edge 窗口。Win32 ``ShowCursor`` 维护的是
# 线程级可见性计数, 从自动化进程线程调用只能隐藏本线程窗口的光标, 压不到浏览器
# 窗口所属线程——所以画面上一直叠着系统箭头。页面层把光标置成 ``none`` 后,
# Chromium 不再为该视口计算/绘制光标, 这是跨进程场景下真正能去掉箭头的办法。
# 点击/转向走 CDP 内部通道, 不受 cursor 样式影响。开关关闭时不注入这段脚本。
#
# 健壮性: 观察器实例与就绪/锁事件处理器都挂在 ``window`` 上保留, 还原脚本可以
# 先 disconnect/移除它们——否则移除样式节点本身就是一次 childList 变更, 观察器
# 回调会立刻把样式加回来。禁用状态写 ``localStorage`` 跨刷新/后续导航保留;
# 主动再次启用前先清掉这个标记。
HIDE_CURSOR_JS = '''() => {
  const HIDE_TEXT = 'html, body, video, canvas, iframe, * { cursor: none !important; }';
  // 登录页反过来: 强制把光标亮出来, 连同页面自己写的 cursor:none 一起盖掉。
  const SHOW_TEXT = 'html, body, video, canvas, iframe, * { cursor: auto !important; }';

  // 登录/选服界面要点手机号、输验证码、拖滑块, 光标被藏掉基本没法操作。
  const loginVisible = () => {
    try {
      for (const el of document.querySelectorAll('input')) {
        const type = (el.getAttribute('type') || 'text').toLowerCase();
        if (['tel', 'password', 'number', 'text', 'email'].indexOf(type) === -1) {
          continue;
        }
        if (el.offsetParent === null) {
          continue;
        }
        return true;
      }
      if (/login|passport|signin|register/i.test(location.href)) {
        return true;
      }
    } catch (e) {}
    return false;
  };

  let disabled = false;
  try {
    disabled = localStorage.getItem('__okHideCursorDisabled') === '1';
  } catch (e) {}
  if (!disabled) {
    try {
      localStorage.removeItem('__okHideCursorDisabled');
    } catch (e) {}
  }
  const wantHide = !disabled;

  const apply = () => {
    const root = document.documentElement;
    if (!root) {
      return false;
    }
    const login = loginVisible();
    const hide = wantHide && !login;
    let style = document.getElementById('__okHideCursorStyle');
    if (login || hide) {
      if (!style) {
        style = document.createElement('style');
        style.id = '__okHideCursorStyle';
        (document.head || root).appendChild(style);
      }
      const text = hide ? HIDE_TEXT : SHOW_TEXT;
      if (style.textContent !== text) {
        style.textContent = text;
      }
    } else if (style) {
      style.remove();
    }
    if (document.body) {
      document.body.style.cursor = hide ? 'none' : '';
    }
    window.__okHideCursor = hide;
    return hide;
  };

  const watch = () => {
    if (window.__okHideCursorObserved || !document.documentElement) {
      return;
    }
    const observer = new MutationObserver(apply);
    observer.observe(document.documentElement, {
      childList: true, subtree: true,
    });
    window.__okHideCursorObserver = observer;
    window.__okHideCursorObserved = true;
  };

  const handlers = ['DOMContentLoaded', 'readystatechange', 'pointerlockchange'];
  if (!window.__okHideCursorListening) {
    window.__okHideCursorListening = true;
    const onReady = () => { apply(); watch(); };
    window.__okHideCursorHandlers = {
      DOMContentLoaded: onReady,
      readystatechange: onReady,
      pointerlockchange: onReady,
    };
    handlers.forEach((type) => document.addEventListener(type, onReady));
  }

  apply();
  watch();
  return apply();
}'''

# 离开浏览器设备时尽力移除页面层光标: 先断开观察器、摘除保留的监听器, 再丢掉
# 注入样式、还原 body 光标, 并把禁用标记持久化, 跨刷新/后续导航生效。
REMOVE_CURSOR_JS = '''() => {
  if (window.__okHideCursorObserver) {
    try {
      window.__okHideCursorObserver.disconnect();
    } catch (e) {}
    window.__okHideCursorObserver = null;
  }

  if (window.__okHideCursorHandlers) {
    for (const type of Object.keys(window.__okHideCursorHandlers)) {
      document.removeEventListener(type, window.__okHideCursorHandlers[type]);
    }
    window.__okHideCursorHandlers = null;
  }

  const style = document.getElementById('__okHideCursorStyle');
  if (style) style.remove();
  if (document.body) document.body.style.cursor = '';

  window.__okHideCursor = undefined;
  window.__okHideCursorObserved = undefined;
  window.__okHideCursorListening = undefined;
  try {
    localStorage.setItem('__okHideCursorDisabled', '1');
  } catch (e) {}
  return true;
}'''

# 主动再次启用隐藏前清掉持久化的禁用标记; 上下文 init 脚本在后续导航仍会读它。
CLEAR_DISABLED_JS = '''() => {
  try {
    localStorage.removeItem('__okHideCursorDisabled');
  } catch (e) {}
  return true;
}'''

# 云游戏配置页名与光标开关键(与 config.py 里的 ConfigOption 保持一致)。
_CLOUD_CONFIG_NAME = '云游戏'
_CLOUD_HIDE_CURSOR_KEY = '隐藏系统鼠标光标'
_CLOUD_POINTER_LOCK_KEY = '锁定鼠标模式'
# 配置里的中文选项 -> 内部模式标识。'真实锁定(实验)' 是旧版选项名, 保留映射避免
# 老配置文件(或已保存的旧值)切档失败。
_POINTER_LOCK_MODES = {'绝对坐标': 'off', '真实锁定': 'real', '真实锁定(实验)': 'real',
                       '伪锁定(旧)': 'fake'}
# 内部标识 -> 配置里的规范选项名(运行中切档要写回配置时用)。
_POINTER_LOCK_LABELS = {'real': '真实锁定', 'off': '绝对坐标', 'fake': '伪锁定(旧)'}
# 默认走真实锁定: 「隐藏系统鼠标光标」开启时用浏览器原生指针锁隐藏系统光标
# (与云鸣潮真实鼠标锁插件一致), 解锁/呼出菜单时光标自动回来。
# 开关关闭时 _pointer_lock_mode() 会统一降级为 off, 因此缺省不会把光标藏掉。
_POINTER_LOCK_DEFAULT = 'real'

# 「云页面触摸模式」: 有些云游戏(云·鸣潮)提供手机端页面, 只有按安卓 UA + 触摸设备打开时
# 才绑 touch 事件; 桌面 UA 打开会走"鼠标 + 指针锁", 点到画面上只会被当成重新加锁。
# 该模式在 goto 之前落好 UA / 触摸模拟 / 移动端视口, 页面加载时就按手机绑事件。
_CLOUD_TOUCH_MODE_KEY = '云页面触摸模式'
ANDROID_TOUCH_UA = ('Mozilla/5.0 (Linux; Android 14; 23127PN0CC Build/UKQ1.230804.001) '
                    'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36')
_MAX_TOUCH_POINTS = 5


def touch_launch_options(width, height) -> dict:
    """触摸模式下 launch_persistent_context 需要覆盖的参数。"""
    return {
        'user_agent': ANDROID_TOUCH_UA,
        'viewport': {'width': width, 'height': height},
        'device_scale_factor': 1,
        'is_mobile': True,
        'has_touch': True,
    }


def touch_emulation_commands(width, height) -> list:
    """goto 之前必须发出的 CDP 命令; 顺序固定, 触摸要早于页面脚本执行。"""
    return [
        ('Emulation.setTouchEmulationEnabled', {'enabled': True,
                                                'maxTouchPoints': _MAX_TOUCH_POINTS}),
        # 关掉"用鼠标事件模拟触摸": 开着会让真实鼠标拖动也被合成成触摸, 调试时更迷惑。
        ('Emulation.setEmitTouchEventsForMouse', {'enabled': False, 'configuration': 'mobile'}),
        ('Emulation.setDeviceMetricsOverride', {'width': int(width), 'height': int(height),
                                                'deviceScaleFactor': 1, 'mobile': True}),
    ]


class BrowserCaptureMethod(BaseCaptureMethod):
    """Run the target page in the installed Edge or Chrome, driven over the DevTools Protocol, and capture it.

    Browser config keys (app config 'browser'):
        url: page to open.
        resolution: page viewport (width, height); default (1280, 720).
        channels: installed browsers to try in order; default ['msedge', 'chrome']. Adding
            'chromium' uses a browser downloaded by Playwright (`playwright install chromium`).
        args: extra browser command-line arguments.
        navigation_timeout: seconds to wait for the page to load; default 60, 0 waits without limit.
        fake_pointer_lock: grant pointer lock requests without OS focus; default True.
        capture: 'wgc' (default) captures the browser window with Windows Graphics Capture.
            'webrtc' reads the decoded frames of the page's largest WebRTC <video> directly (or,
            when the page draws the stream on a canvas, the video track its peer connection
            receives), which keeps working while the window is minimized but captures only the
            video (page elements over or around it are black) and uses more CPU. While the page
            shows no such video, frames come from page screenshots, which are slower.
    """
    name = "Browser Capture"
    description = "Capture from Browser using the DevTools Protocol and Windows Graphics Capture"
    capture_mode = 'wgc'

    def __init__(self, config, exit_event, global_config=None):
        super().__init__()
        self.config = config
        self.exit_event = exit_event
        self.global_config = global_config
        self._audio_mute = None
        res = config.get('resolution', (1280, 720))
        self._size = (res[0], res[1])
        logger.info(f'BrowserCaptureMethod init {self._size}')
        self.browser = None
        self.page = None
        self.latest_frame = None
        self.wgc_capture = None
        self.capture_mode = config.get('capture', 'wgc')
        self._webrtc = None
        self._tap_offset = (0.0, 0.0)
        self._next_tap_check = 0.0
        self._frame_source = None
        self._frame_lock = threading.Lock()
        # 一次性自动任务运行中为 True：真实指针锁会把 CDP 的点技能移动当成转视角，
        # 临时按“绝对坐标”跑，任务结束恢复配置档位。
        self._automation_active = False
        # 关闭可能被任务线程和抓帧线程同时触发(exit_event 分支), 串行化避免同一 loop
        # 被两个线程同时 run_until_complete 而互锁。
        self._closing_lock = threading.Lock()
        self._profile_dir = profile_user_data_dir()
        self._loopback_origins = set()
        self.loop = asyncio.new_event_loop()
        self.loop_thread = threading.Thread(target=self._start_loop, daemon=True, name="BrowserLoop")
        self.loop_thread.start()

        self.hwnd = 0
        self.x_offset = 0
        self.y_offset = 0
        self.last_width = 0
        self.last_height = 0
        self.last_hwnd = 0
        self.exe_full_path = None

    def _cloud_options(self) -> dict:
        """读「云游戏」配置字典; 读不到(或不是字典)时返回空字典。"""
        try:
            gc = getattr(self, 'global_config', None)
            option = gc.get_config(_CLOUD_CONFIG_NAME) if gc is not None else None
            return option if isinstance(option, dict) else {}
        except Exception as e:
            logger.debug(f'cloud config read failed: {e}')
            return {}

    def _hide_cursor_enabled(self) -> bool:
        """「隐藏系统鼠标光标」开关; 读不到配置时按关闭处理, 不动页面状态。"""
        return bool(self._cloud_options().get(_CLOUD_HIDE_CURSOR_KEY, False))

    def _pointer_lock_mode(self) -> str:
        """页面指针锁处理档位: ``off`` / ``real`` / ``fake``。

        「隐藏系统鼠标光标」的逻辑与「云鸣潮真实鼠标锁」插件一致: 开启时放行浏览器
        原生指针锁(real), 由浏览器在锁定期间收掉系统光标; 按 Alt/Esc 呼出菜单或页面
        释放锁定时光标自动回来。不再往页面注入 ``cursor:none`` 样式, 避免菜单/登录页
        光标被一起藏掉。

        关闭隐藏开关时统一降级为 ``off``(拒绝锁定请求, 坐标始终是绝对位置), 保证
        系统光标一定可见。自动任务(矩阵/深塔/日常等)运行中也是 ``off``, 防止 CDP
        移动鼠标点技能时被当成转视角。

        ``off`` 也是配置读不到时的安全兜底; browser 配置里显式
        ``fake_pointer_lock: False`` 时, ``fake`` 档同样降级为 ``off``。
        """
        option = self._cloud_options()
        if not bool(option.get(_CLOUD_HIDE_CURSOR_KEY, False)):
            return 'off'
        mode = _POINTER_LOCK_MODES.get(option.get(_CLOUD_POINTER_LOCK_KEY), _POINTER_LOCK_DEFAULT)
        if mode == 'fake' and not self.config.get('fake_pointer_lock', True):
            mode = 'off'
        if mode == 'real' and getattr(self, '_automation_active', False):
            # 自动任务（矩阵/深塔/日常/刷声骸等）运行时 CDP 会移动鼠标点技能和菜单；
            # 真实锁定下这些移动会被云游戏当成转视角输入，镜头被带着乱转、回不正。
            # 任务期间临时用绝对坐标，不改用户配置，任务结束恢复真实锁定。
            return 'off'
        return mode

    def effective_pointer_lock_mode(self) -> str:
        """当前页面实际应生效的档位（已考虑自动化任务临时降档）。"""
        return self._pointer_lock_mode()

    def _register_pointer_lock_init_script(self, mode: str, timeout: int = 3) -> None:
        """把最新档位补注册到 context init script，页面刷新/导航后仍按新档位生效。

        热切换「隐藏系统鼠标光标」时启动阶段注册的 init script 里还是旧档位；不补注册
        的话刷新一次就会退回旧模式(例如热开启后刷新变回不锁鼠标)。
        """
        mode = mode if mode in ('real', 'fake', 'off') else _POINTER_LOCK_DEFAULT
        if getattr(self, '_pointer_lock_init_mode', None) == mode:
            return
        browser = getattr(self, 'browser', None)
        loop = getattr(self, 'loop', None)
        if browser is None or loop is None or not loop.is_running():
            return
        try:
            self.run_in_loop(
                browser.add_init_script(script=_bridge_init_script(mode)), timeout=timeout)
            self._pointer_lock_init_mode = mode
        except Exception as exc:
            logger.debug(f'cloud pointer lock init script register failed: {exc}')

    def set_automation_active(self, active: bool):
        """一次性自动任务开始/结束时切换临时档位，不写配置、不重载页面。"""
        active = bool(active)
        if active == getattr(self, '_automation_active', False):
            return
        self._automation_active = active
        mode = self._pointer_lock_mode()
        self._register_pointer_lock_init_script(mode)
        page = getattr(self, 'page', None)
        if page is None or page.is_closed():
            logger.info(f'cloud pointer lock: automation active={active}, next page mode={mode}')
            return

        async def _apply():
            if page.is_closed():
                return None
            return await page.evaluate(LIVE_POINTER_LOCK_BRIDGE_JS, mode)

        applied = self.run_in_loop(_apply(), timeout=3)
        logger.info(f'cloud pointer lock: automation active={active}, applied={applied}')

    def revert_page_cursor(self) -> None:
        """离开浏览器设备时尽力移除页面层 ``cursor:none``(断开观察器/监听器并还原样式)。"""
        page = getattr(self, 'page', None)
        if page is None or page.is_closed():
            return

        async def _eval():
            await page.evaluate(REMOVE_CURSOR_JS)

        try:
            self.run_in_loop(_eval())
        except Exception as exc:
            logger.debug(f'cloud cursor revert failed: {exc}')

    # ---- 运行中切档(插件/面板入口) -------------------------------------------
    def _cloud_config_write(self, key: str, value) -> bool:
        """写回「云游戏」配置项; 配置对象不可写时返回 False。"""
        try:
            gc = getattr(self, 'global_config', None)
            cfg = gc.get_config(_CLOUD_CONFIG_NAME) if gc is not None else None
            if cfg is None:
                return False
            cfg[key] = value
            return True
        except Exception as exc:
            logger.debug(f'cloud config write failed: {key}={value}: {exc}')
            return False

    def set_pointer_lock_mode(self, mode: str, persist: bool = True, timeout: int = 15):
        """运行中切指针锁档位, 返回页面里实际生效的档位。

        ``mode`` 接受内部标识(``real``/``fake``/``off``)或配置里的中文选项名
        (``真实锁定``/``绝对坐标``/``伪锁定(旧)``)。切档走可逆桥接, **不重载页面**,
        所以不会丢云游戏连接与进度。没有活着的页面时只写配置并返回 ``None``。
        自动任务运行中时 ``real`` 会临时按 ``off`` 生效，配置仍保存 ``real``。
        """
        target = _POINTER_LOCK_MODES.get(mode, mode)
        if target not in ('real', 'fake', 'off'):
            logger.warning(f'cloud pointer lock: unknown mode {mode!r}, ignored')
            return None
        if target == 'real' and not self._hide_cursor_enabled():
            # 真实锁定会让浏览器按规范收掉系统光标; 光标开关关着时用户会以为"开关失灵"。
            # 这里只告警不拦截: 插件的显式动作应该照做, 由调用方决定要不要一起开光标。
            logger.warning('cloud pointer lock: real lock requested while '
                           f'"{_CLOUD_HIDE_CURSOR_KEY}" is off; the system cursor will be hidden '
                           'by the browser, keep "隐藏系统鼠标光标" on to stay consistent')
        if persist:
            self._cloud_config_write(_CLOUD_POINTER_LOCK_KEY,
                                    _POINTER_LOCK_LABELS.get(target, '真实锁定'))
        page = getattr(self, 'page', None)
        if page is None or page.is_closed():
            return None
        effective = self._pointer_lock_mode()
        self._register_pointer_lock_init_script(effective, timeout=min(3, timeout))

        async def _apply():
            if page.is_closed():
                return None
            return await page.evaluate(LIVE_POINTER_LOCK_BRIDGE_JS, effective)

        return self.run_in_loop(_apply(), timeout=timeout)

    def apply_hide_cursor(self, enabled: bool, persist: bool = True):
        """运行中开关「隐藏系统鼠标光标」, 返回页面里实际生效的指针锁档位。

        采用与「云鸣潮真实鼠标锁」插件相同的逻辑: 开启 = 放行原生真实指针锁，由
        浏览器在锁定期间收掉系统光标；关闭 = 绝对坐标(off)，不锁鼠标、光标始终可见。
        不再往页面注入/还原 ``cursor:none``；只顺手清一次旧版本遗留在复用页面里的样式。
        """
        enabled = bool(enabled)
        if persist:
            self._cloud_config_write(_CLOUD_HIDE_CURSOR_KEY, enabled)
        page = getattr(self, 'page', None)
        if page is not None and not page.is_closed():
            async def _cleanup():
                if page.is_closed():
                    return None
                # 旧版本可能用 cursor:none 藏过光标；复用页面先移除残留样式。
                try:
                    await page.evaluate(REMOVE_CURSOR_JS)
                except Exception:
                    pass
                return True

            try:
                self.run_in_loop(_cleanup(), timeout=3)
            except Exception as exc:
                logger.debug(f'cloud cursor legacy cleanup failed: {exc}')
        # 关键动作: 按新开关值落指针锁档位(开=real 原生锁定隐藏, 关=off 绝对坐标)。
        result = None
        try:
            result = self.set_pointer_lock_mode(self._pointer_lock_mode(), persist=False, timeout=3)
        except Exception as exc:
            logger.debug(f'cloud pointer lock sync after hide cursor failed: {exc}')
        return result

    def _start_loop(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def run_in_loop(self, coro, timeout=15):
        if self.loop.is_running():
            # 保存真正的 Task, 超时才能取消。concurrent.futures.Future.cancel() 对已经开始
            # 执行的协程无效: 旧实现超时后协程仍在 loop 里 await(页面冻结时永远不返回),
            # loop.stop() 也就永远不生效, 于是重启链路卡在关闭这一步。
            holder = {}

            async def _tracked():
                holder['task'] = asyncio.current_task()
                return await coro

            future = asyncio.run_coroutine_threadsafe(_tracked(), self.loop)
            try:
                return future.result(timeout=timeout)
            except concurrent.futures.TimeoutError:
                # A stalled browser (cloud game page frozen, CDP not answering)
                # used to block the caller forever with no log output at all.
                # Cancel the stuck coroutine and let the caller retry instead.
                task = holder.get('task')
                if task is not None:
                    self.loop.call_soon_threadsafe(task.cancel)
                logger.warning(f'Playwright call timed out after {timeout}s, cancelled and continuing. '
                               f'Check the browser window if this happens repeatedly.')
            except Exception as e:
                logger.error(f"Browser execution error: {e}")
        return None

    async def _start_browser_async(self):
        # A start that fails part way (navigation timeout, window not found) must not leave a page
        # behind: connected() and start_browser() treat a live page as a started browser.
        try:
            await self._launch_browser_async()
        except Exception:
            await self._close_async()
            if self.wgc_capture:
                self.wgc_capture.close()
                self.wgc_capture = None
            self.browser = None
            self.page = None
            self.hwnd = 0
            raise

    async def _apply_touch_emulation(self, width, height) -> bool:
        """导航前把页面切成安卓触摸设备; 失败只记日志(退回鼠标模式)。"""
        try:
            if getattr(self, '_touch_session', None) is None:
                self._touch_session = await self.page.context.new_cdp_session(self.page)
            for method, params in touch_emulation_commands(width, height):
                await self._touch_session.send(method, params)
            logger.info(f'cloud touch mode: android UA + touch emulation ({width}x{height})')
            return True
        except Exception as e:
            logger.warning(f'cloud touch mode setup failed, keep mouse mode: {e}')
            return False

    async def _launch_browser_async(self):
        self._loopback_origins = set()
        self._touch_session = None

        width, height = self._size


        disable_features = ["CalculateNativeWinOcclusion"]

        args = [
            f"--window-size={width},{height}",
            "--force-device-scale-factor=1",
            "--high-dpi-support=1",
            "--disable-infobars",
            "--disable-background-timer-throttling",
            "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding",
        ]


        args.append(f"--disable-features={','.join(disable_features)}")
        args.extend(self.config.get('args', []))

        # Named after the library that used to drive the browser; kept so existing sign-ins survive.
        user_data_dir = os.path.join('cache', 'playwright')

        touch_mode = bool(self._cloud_options().get(_CLOUD_TOUCH_MODE_KEY, False))
        channels = self.config.get('channels', ['msedge', 'chrome'])
        launch_kwargs = {'viewport': {'width': width, 'height': height},
                         'device_scale_factor': 1}
        if touch_mode:
            # 安卓手机页面: UA 与触摸能力必须在启动参数里就给到, 页面首帧就按手机渲染。
            launch_kwargs = touch_launch_options(width, height)
        for channel in channels:
            try:
                logger.info(f'Attempting to launch browser channel: {channel}')
                self.browser = await browser_cdp.launch_persistent_context(
                    user_data_dir=user_data_dir,
                    channel=channel,
                    headless=False,
                    args=args,
                    **launch_kwargs,
                )
                logger.info(f'Successfully launched {channel}')
                break
            except Exception as e:
                logger.warning(f"Failed to launch {channel}: {e}")

        if self.browser is None:
            raise Exception("Failed to launch system browser.")

        pointer_lock_mode = self._pointer_lock_mode()
        # 三档统一走可逆桥接: 启动时按配置落档, 之后就能 set_pointer_lock_mode() 运行中
        # 切档而不重载页面。旧的单向脚本(POINTER_LOCK_OFF_JS / FAKE_POINTER_LOCK_JS)
        # 不再进启动路径: 它们没有保留原生引用, 一旦注入就再也回不到 real 档。
        # 「隐藏系统鼠标光标」现在靠 real 档的原生指针锁实现, 不再注入 cursor:none。
        await self.browser.add_init_script(script=_bridge_init_script(pointer_lock_mode))
        self._pointer_lock_init_mode = pointer_lock_mode
        logger.info(f'cloud pointer lock mode: {pointer_lock_mode}')
        if self.config.get('background_input', True):
            await self.browser.add_init_script(script=f'({BACKGROUND_INPUT_JS})()')
        await self.browser.add_init_script(script=f'({SUPPRESS_CONTEXT_MENU_JS})()')
        if self.capture_mode == 'webrtc':
            await self.browser.add_init_script(script=f'({PEER_CONNECTION_REGISTRY_JS})()')

        await asyncio.sleep(0.1)

        self.page = None
        url = self.config.get('url')

        if len(self.browser.pages) > 1:
            for p in self.browser.pages:
                if p.url == "about:blank":
                    try:
                        await p.close()
                    except:
                        pass

        if url:
            for p in self.browser.pages:
                logger.debug(f'BrowserCaptureMethod checking page: {p.url}')
                if p.url.rstrip('/') == url.rstrip('/'):
                    self.page = p
                    logger.info(f'Reusing existing page with URL: {p.url}')
                    break

        if self.page is None:
            if self.browser.pages:
                self.page = self.browser.pages[0]
            else:
                self.page = await self.browser.new_page()

            if touch_mode:
                # 触摸模拟必须先于导航: 页面脚本一执行就决定绑 mouse 还是 touch 分支,
                # 加载完再开触摸, 云游戏 SDK 仍按鼠标处理, 点画面完全没反应。
                await self._apply_touch_emulation(width, height)

            if url:
                # Seconds; 0 waits without limit.
                timeout = self.config.get('navigation_timeout', 60)
                await self.page.goto(url, timeout=timeout * 1000)

        if pointer_lock_mode:
            # 复用页面在 init script 注册前就已加载, 补一次桥接并落档。
            await self.page.evaluate(LIVE_POINTER_LOCK_BRIDGE_JS, pointer_lock_mode)
        if self.capture_mode == 'webrtc':
            # Connections a reused page already created stay unregistered until it reloads.
            await self.page.evaluate(PEER_CONNECTION_REGISTRY_JS)
        if self.config.get('background_input', True):
            # A reused page was loaded before the init script was registered.
            await self.page.evaluate(BACKGROUND_INPUT_JS)
        # 清掉旧版本(用页面样式藏光标)在复用页面里留下的 cursor:none；
        # 新逻辑只靠上面的原生指针锁桥接隐藏系统光标。
        try:
            await self.page.evaluate(REMOVE_CURSOR_JS)
        except Exception as exc:
            logger.debug(f'legacy cursor cleanup skipped: {exc}')

        await self.page.bring_to_front()
        await self.page.set_viewport_size({'width': width, 'height': height})
        # 每次(重新)拿到页面就把代数 +1: 页面重载/浏览器重启后, Playwright 的虚拟
        # 指针会回到 (0, 0), 交互层靠这个代数把"上一次落点"一起清掉。
        self._page_epoch = getattr(self, '_page_epoch', 0) + 1

        for p in self.browser.pages:
            if p != self.page:
                try:
                    await p.close()
                except:
                    pass

        logger.info(f'BrowserCaptureMethod start browser {width, height} {url}')

        found = False
        for _ in range(20):
            target_title = await self.page.title()
            if target_title:
                title_pattern = re.compile(re.escape(target_title))
                res = find_hwnd(title_pattern, ['chrome.exe', 'msedge.exe', 'chromium.exe'], width, height)
                if res[1] > 0:
                    self.hwnd = res[1]
                    self.exe_full_path = res[2]
                    self.x_offset = res[3]
                    self.y_offset = res[4]

                    if not self.update_window_geometry():
                        await asyncio.sleep(0.1)
                        continue

                    logger.info(
                        f"Browser window '{target_title}' found: {self.hwnd} offsets: {self.x_offset},{self.y_offset} size: {self._size}")
                    if self.capture_mode != 'webrtc':
                        self.wgc_capture = BrowserWGC(self)
                    if getattr(self, 'global_config', None) is not None:
                        from ok.device.browser_audio import BrowserAudioMute
                        self._audio_mute = BrowserAudioMute(
                            self.page,
                            lambda: win32gui.GetForegroundWindow() == self.hwnd,
                            lambda: self.global_config.get_config('Basic Options').get(
                                'Mute Game while in Background'), self.exit_event)
                        self._audio_mute.start()
                    found = True
                    break
            await asyncio.sleep(0.5)

        if not found:
            raise CaptureException(f'Browser window not found for page {self.page.url}')

    def get_viewport_rect(self):
        """Return the visible page renderer's bounds in screen coordinates."""
        rects = []

        def collect(hwnd, _):
            if (win32gui.IsWindowVisible(hwnd)
                    and win32gui.GetClassName(hwnd) == 'Chrome_RenderWidgetHostHWND'):
                left, top, right, bottom = win32gui.GetClientRect(hwnd)
                if right > left and bottom > top:
                    x, y = win32gui.ClientToScreen(hwnd, (left, top))
                    rects.append((x, y, x + right - left, y + bottom - top))
            return True

        win32gui.EnumChildWindows(self.hwnd, collect, None)
        return max(rects, key=lambda r: (r[2] - r[0]) * (r[3] - r[1]), default=None)

    def update_window_geometry(self):
        viewport = self.get_viewport_rect()
        if viewport is None:
            return False
        client_x, client_y = win32gui.ClientToScreen(self.hwnd, (0, 0))
        _, _, client_w, client_h = win32gui.GetClientRect(self.hwnd)
        self.x_offset = viewport[0] - client_x
        self.y_offset = viewport[1] - client_y
        width, height = self._size
        # The fixed page viewport can extend below the native window when
        # Chromium displays an infobar. Grow the window instead of losing pixels.
        missing_w = max(0, self.x_offset + width - client_w)
        missing_h = max(0, self.y_offset + height - client_h)
        if missing_w or missing_h:
            left, top, right, bottom = win32gui.GetWindowRect(self.hwnd)
            win32gui.SetWindowPos(self.hwnd, 0, 0, 0,
                                 right - left + missing_w, bottom - top + missing_h,
                                 win32con.SWP_NOMOVE | win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
            return False
        return True

    async def _close_async(self):
        logger.info(f'BrowserCaptureMethod _close_async')
        if getattr(self, '_audio_mute', None) is not None:
            await self._audio_mute.close()
            self._audio_mute = None
        if self.page:
            try:
                await self.page.close()
            except:
                pass
        if self.browser:
            try:
                await self.browser.close()
            except:
                pass
        return True

    def _ensure_loop(self):
        """确保 loop 线程活着。

        ``close()`` 只 stop 不销毁实例; 设备被复用时(切回浏览器设备、重启后仍用同一
        个 capture 对象)上一次关闭留下的 loop 已经停了, 直接 run_in_loop 永远返回
        None, 页面就永远起不来。这里按需重建 loop 线程。
        """
        if getattr(self, 'loop', None) is None or getattr(self, 'loop_thread', None) is None:
            return  # 测试替身没有真 loop
        if self.loop.is_running():
            return
        if self.loop_thread.is_alive():
            # 线程还活着但 loop 已 stop(关闭途中): 等它退出再重建, 避免两个 loop 并存。
            self.loop_thread.join(timeout=3)
            if self.loop_thread.is_alive():
                return
        if not self.loop.is_closed():
            try:
                self.loop.close()
            except Exception:
                pass
        self.loop = asyncio.new_event_loop()
        self.loop_thread = threading.Thread(target=self._start_loop, daemon=True, name="BrowserLoop")
        self.loop_thread.start()

    def start_browser(self, timeout=STARTUP_TIMEOUT):
        # WebRTC 帧来自页面解码后的 <video>, 不依赖 Windows Graphics Capture,
        # 所以 WGC 不可用的系统不能挡住 WebRTC 设备; 仅 WGC 回退路径要求 WGC。
        if self.capture_mode != 'webrtc' and not windows_graphics_available():
            raise CaptureException("Windows Graphics Capture is not supported on this system.")
        if self.page is not None and not self.page.is_closed():
            return
        self._ensure_loop()
        for attempt in (1, 2):
            self.run_in_loop(self._start_browser_async(), timeout=timeout)
            if self.page is not None and not self.page.is_closed():
                return
            logger.warning(f'Browser start attempt {attempt} left no live page; '
                           f'killing leftover browser processes holding this profile before retrying')
            killed = kill_profile_browsers(self._profile_dir)
            if killed:
                logger.warning(f'Killed {killed} stuck browser process(es) after a failed start')
            # 启动失败时可能留下半开的 browser/page, 先收拾干净再重试, 否则第二次启动
            # 会复用那个坏掉的对象。
            self.run_in_loop(self._close_async(), timeout=CLOSE_TIMEOUT)
            if attempt == 1:
                time.sleep(1)
        if self.page is None or self.page.is_closed():
            # 保持旧行为: 不抛异常, 由调用方按 connected() 判定失败(设备启动/重启链会重试)。
            logger.error('Browser failed to start: no usable page after retry')

    def close(self):
        logger.info(f'BrowserCaptureMethod close browser')
        if not self._closing_lock.acquire(timeout=CLOSE_TIMEOUT):
            # 另一个线程正在关(exit_event 分支和任务线程都可能调), 让它关完即可。
            logger.warning('BrowserCaptureMethod close is already running, skipping concurrent close')
            return
        try:
            if self._webrtc is not None:
                self._webrtc.close()
                self._webrtc = None
            if self.wgc_capture:
                self.wgc_capture.close()
                self.wgc_capture = None

            if self.loop.is_running():
                closed = self.run_in_loop(self._close_async(), timeout=CLOSE_TIMEOUT)
                if not closed:
                    # 页面冻结时 await browser.close() 等不到进程退出, loop 线程会一直卡在
                    # await 里; 强杀这个 profile 的浏览器进程, 让关闭真正完成。
                    killed = kill_profile_browsers(self._profile_dir)
                    if killed:
                        logger.warning(f'Browser close timed out, killed {killed} stuck browser process(es)')
                    closed = self.run_in_loop(self._close_async(), timeout=CLOSE_TIMEOUT)
                self.loop.call_soon_threadsafe(self.loop.stop)
            else:
                try:
                    if not self.loop.is_closed():
                        self.loop.run_until_complete(self._close_async())
                except Exception as e:
                    logger.warning(f"Failed to run _close_async in stopped loop: {e}")
                logger.info(f'BrowserCaptureMethod close not loop.is_running')

            self.browser = None
            self.page = None
            self.latest_frame = None
            if self.loop_thread.is_alive():
                self.loop_thread.join(timeout=2)

            self.hwnd = 0
            self.last_hwnd = 0
        finally:
            try:
                self._closing_lock.release()
            except RuntimeError:  # pragma: no cover - 不应发生
                pass

    def do_get_frame(self):
        return self.do_get_frame_wait(0)

    def do_get_frame_wait(self, timeout):
        if self.exit_event.is_set():
            logger.info(f'BrowserCaptureMethod self.exit_event.is_set()')
            self.close()
            return None

        if self.page is None or self.page.is_closed():
            if self.loop.is_running() and self.page is None:
                pass
            elif self.page is not None:
                logger.warning('BrowserCaptureMethod page closed')
                self.page = None
                self.browser = None
                communicate.notification.emit('Paused because browser exited', None, True, True, "start", None, None)
            return None

        if self.capture_mode == 'webrtc':
            acquired = self._frame_lock.acquire(timeout=timeout) if timeout > 0 else self._frame_lock.acquire(False)
            if not acquired:
                raise CaptureBusyException('Browser capture is busy')
            try:
                return self._webrtc_or_screenshot_frame()
            finally:
                self._frame_lock.release()

        if self.wgc_capture:
            if not self.update_window_geometry():
                return None
            return self.wgc_capture.do_get_frame_wait(timeout)

        return None

    def _webrtc_or_screenshot_frame(self):
        frame, source = self._webrtc_frame(), 'WebRTC video'
        if frame is None:
            frame, source = self._screenshot_frame(), 'page screenshot'
        if frame is not None and source != self._frame_source:
            logger.info(f'BrowserCaptureMethod capturing from {source}')
            self._frame_source = source
        return frame

    def _webrtc_frame(self):
        if self._webrtc is None:
            self._webrtc = WebRtcFrameReceiver()
        if time.monotonic() >= self._next_tap_check:
            # Also re-checks a running tap: the page may have replaced or moved its video.
            self._next_tap_check = time.monotonic() + TAP_CHECK_INTERVAL
            result, offset = self._run_quietly(self._install_tap_async()) or ('error', None)
            if result != 'ok':
                if result == 'ws-failed':
                    logger.warning('BrowserCaptureMethod page cannot connect to the WebRTC frame receiver; '
                                   f'retrying in {TAP_RETRY_AFTER_FAILURE}s')
                    self._next_tap_check = time.monotonic() + TAP_RETRY_AFTER_FAILURE
                self._webrtc.disconnect()
                return None
            self._tap_offset = offset
        message = self._webrtc.request()
        if message is None:
            return None
        status, frame, content_rect, element_rect = parse_message(message)
        if status == STATUS_ENDED:
            self._webrtc.disconnect()
            self._next_tap_check = 0.0
        if frame is None:
            return None
        return place_in_viewport(frame, content_rect, element_rect, self._size, self._tap_offset)

    async def _install_tap_async(self):
        """Stream from the largest live WebRTC video in any frame of the page.

        Returns ('ok', offset of that frame in the page), ('no-video', None) or ('ws-failed', None).
        """
        page = self.page
        frames = [page.main_frame] + [f for f in page.frames if f != page.main_frame]
        result = 'no-video'
        for frame in frames:
            try:
                await self._allow_loopback_async(frame.url)
                status = await frame.evaluate(TAP_JS, {'wsUrl': self._webrtc.url})
                if status == 'ws-failed':
                    result = status
                if status != 'ok':
                    continue
                if frame == page.main_frame:
                    return 'ok', (0.0, 0.0)
                box = await (await frame.frame_element()).bounding_box()
                if box is not None:
                    return 'ok', (box['x'], box['y'])
            except Exception as e:
                logger.debug(f'WebRTC tap not installed in {frame.url}: {e}')
        return result, None

    async def _allow_loopback_async(self, url):
        """Let a public page reach the loopback frame receiver without Chrome's Local Network Access prompt."""
        parts = urlsplit(url)
        if parts.scheme not in ('http', 'https'):
            return
        origin = f'{parts.scheme}://{parts.netloc}'
        if origin in self._loopback_origins:
            return
        self._loopback_origins.add(origin)
        try:
            await self.browser.grant_permissions(['local-network-access'], origin=origin)
        except Exception as e:
            logger.info(f'BrowserCaptureMethod cannot grant local network access to {origin}: {e}')

    def _screenshot_frame(self):
        data = self._run_quietly(self.page.screenshot(type='png', timeout=SCREENSHOT_TIMEOUT_MS))
        if not data:
            return None
        return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)

    def _run_quietly(self, coro):
        """run_in_loop without error logs: frame polling failures are expected (navigation, minimized)."""
        if not self.loop.is_running():
            coro.close()
            return None
        try:
            return asyncio.run_coroutine_threadsafe(coro, self.loop).result(FRAME_SOURCE_TIMEOUT)
        except Exception as e:
            logger.debug(f'BrowserCaptureMethod frame source failed: {e}')
            return None

    def connected(self):
        connected = self.page is not None and not self.page.is_closed()
        return connected



class BrowserWindowAdapter:
    def __init__(self, capture):
        self.capture = capture

    @property
    def hwnd(self):
        return self.capture.hwnd

    @property
    def exists(self):
        return self.capture.connected() and self.capture.hwnd > 0

    @property
    def app_exit_event(self):
        return self.capture.exit_event

    @property
    def width(self):
        return self.capture.width

    @property
    def height(self):
        return self.capture.height

    @property
    def exe_full_path(self):
        return self.capture.exe_full_path

    @property
    def capture_target_signature(self):
        return (
            self.hwnd,
            self.width,
            self.height,
            self.capture.x_offset,
            self.capture.y_offset,
            self.capture.exe_full_path,
        )

    def get_abs_cords(self, x, y):
        try:
            return win32gui.ClientToScreen(
                self.capture.hwnd, (self.capture.x_offset + x, self.capture.y_offset + y))
        except:
            return x, y



class BrowserWGC(WindowsGraphicsCaptureMethod):

    def __init__(self, browser_method):
        self.browser_method = browser_method
        super().__init__(BrowserWindowAdapter(browser_method))

    def crop_image(self, frame):
        if frame is None:
            return None

        fh, fw = frame.shape[:2]
        target_w = int(getattr(self.hwnd_window, "width", 0) or 0)
        target_h = int(getattr(self.hwnd_window, "height", 0) or 0)
        if target_w <= 0 or target_h <= 0:
            return frame

        # WGC excludes the invisible resize borders, whereas renderer offsets
        # are relative to the native client area. Convert both to screen space.
        bounds = wintypes.RECT()
        result = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            self.browser_method.hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(bounds), ctypes.sizeof(bounds))
        if result != 0:
            return None
        screen_x, screen_y = self.hwnd_window.get_abs_cords(0, 0)
        x = screen_x - bounds.left
        y = screen_y - bounds.top
        if x < 0 or y < 0 or x + target_w > fw or y + target_h > fh:
            return None
        return frame[y:y + target_h, x:x + target_w]
