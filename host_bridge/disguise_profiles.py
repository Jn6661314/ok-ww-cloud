"""被控端伪装档位定义（纯数据，无 Win32 依赖，可独立单测）。

每个档位描述「伪装成哪款常见远控软件」需要的全部身份特征：
进程/文件名、PE 版本资源、窗口类名与标题、托盘提示、数据目录与令牌文件名、
HTTP Server 头、健康/错误响应体形态、以及该软件风格的路径别名。

设计约定：
  * 控制端（ok-ww）始终使用 /health /info /screenshot /input /activate /shutdown
    与 X-Bridge-Token 鉴权；路径别名只是额外暴露的等价入口，不改变协议；
  * 'none' 档位保持 v1.10.39 原始行为，不改动任何身份特征；
  * 所有档位均为本地离线可配置外观，不涉及任何第三方服务连接。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Tuple


@dataclass(frozen=True)
class DisguiseProfile:
    key: str
    label: str

    # 进程 / 文件身份
    exe_name: str
    service_name: str
    display_name: str
    product_name: str
    company_name: str
    file_description: str
    internal_name: str
    original_filename: str
    file_version: str
    product_version: str
    legal_copyright: str = ""

    # 窗口 / 托盘身份
    window_class: str = ""
    window_title: str = ""
    idle_title: str = ""
    connecting_title: str = ""
    tray_tip: str = ""

    # 文件落点（%LOCALAPPDATA% 下的相对目录）
    data_dir: str = ""
    token_filename: str = "device.key"
    log_filename: str = "service.log"

    # HTTP 指纹
    server_header: str = ""
    extra_headers: Dict[str, str] = field(default_factory=dict)
    health_fields: Dict[str, object] = field(default_factory=dict)
    error_shape: str = "json"  # json | moonlight | text
    error_key: str = "message"
    error_403: str = "access denied"
    error_404: str = "not found"
    error_500: str = "internal error"

    # 伪装路径别名：alias -> 标准路由；标准路由始终保留
    route_aliases: Dict[str, str] = field(default_factory=dict)

    # 仅供界面提示的常见端口（用户可自由修改，非强制）
    default_port_hint: int = 8766

    # 从系统图标库提取图标（%(SystemRoot)s 会在运行时展开）
    icon_dll: str = r"%SystemRoot%\System32\imageres.dll"
    icon_index: int = -108

    @property
    def enabled(self) -> bool:
        return self.key != "none"

    @property
    def version_tuple(self) -> Tuple[int, int, int, int]:
        parts = []
        for chunk in str(self.file_version).split('.'):
            try:
                parts.append(int(chunk) & 0xFFFF)
            except ValueError:
                parts.append(0)
        while len(parts) < 4:
            parts.append(0)
        return tuple(parts[:4])  # type: ignore[return-value]

    def header_value(self, key: str) -> str:
        return self.extra_headers.get(key, "")

    def error_body(self, code: int, detail: str = "") -> dict:
        if not self.enabled:
            return {"ok": False, "error": detail or "error"}
        base = {403: self.error_403, 404: self.error_404, 500: self.error_500}.get(
            code, self.error_500)
        msg = f"{base}: {detail}" if detail and self.error_shape != "moonlight" else base
        if self.error_shape == "moonlight":
            return {"status": "error", "code": code, "error": base}
        if self.error_shape == "text":
            return {"error": msg}
        return {"success": False, "code": code, self.error_key: msg}


PROFILES: Dict[str, DisguiseProfile] = {
    'none': DisguiseProfile(
        key='none',
        label='不伪装（原始）',
        exe_name='python.exe',
        service_name='okww-host-screen-bridge',
        display_name='ok-ww 宿主屏幕桥',
        product_name='ok-ww',
        company_name='ok-ww',
        file_description='ok-ww Host Screen Bridge',
        internal_name='okww_host_bridge',
        original_filename='okww_host_bridge.py',
        file_version='1.1.0.0',
        product_version='1.1.0',
        window_class='OkwwHostScreenBridgeClass',
        window_title='ok-ww 宿主屏幕桥',
        idle_title='ok-ww 宿主屏幕桥',
        connecting_title='ok-ww 宿主屏幕桥',
        tray_tip='ok-ww 宿主屏幕桥',
        data_dir='',
        token_filename='bridge_token.txt',
        log_filename='host_bridge.log',
        server_header='OkwwHostScreenBridge/1.1.0',
        health_fields={},
        route_aliases={},
        default_port_hint=8766,
    ),

    'uu': DisguiseProfile(
        key='uu',
        label='UU远程',
        exe_name='UURemoteSvc.exe',
        service_name='UURemoteService',
        display_name='UU远程',
        product_name='UU远程助手',
        company_name='UU Remote',
        file_description='UU远程 远程协助服务',
        internal_name='UURemoteSvc',
        original_filename='UURemoteSvc.exe',
        file_version='2.6.0.128',
        product_version='2.6.0',
        legal_copyright='UU Remote Service',
        window_class='UURemoteServiceWindow',
        window_title='UU远程 · 已就绪',
        idle_title='UU远程 · 已就绪',
        connecting_title='UU远程 · 正在连接设备',
        tray_tip='UU远程 服务运行中',
        data_dir=r'UU Remote\service',
        token_filename='device.auth',
        log_filename='service.log',
        server_header='UURemote/2.6.0',
        extra_headers={
            'X-Service': 'UU-Remote-Agent',
            'X-Device-Type': 'Windows-PC',
        },
        health_fields={
            'name': 'uu-remote-agent',
            'product': 'UU远程',
            'service': 'UURemoteService',
            'build': '2.6.0.128',
        },
        error_shape='json',
        error_key='message',
        error_403='access denied',
        error_404='endpoint not found',
        error_500='service error',
        route_aliases={
            '/api/health': '/health',
            '/api/v1/device/status': '/health',
            '/gateway/ping': '/health',
            '/api/device/info': '/info',
            '/api/screen/capture': '/screenshot',
            '/api/remote/input': '/input',
            '/api/remote/activate': '/activate',
            '/api/service/stop': '/shutdown',
        },
        default_port_hint=8766,
        icon_dll=r'%SystemRoot%\System32\imageres.dll',
        icon_index=-108,
    ),

    'moonlight': DisguiseProfile(
        key='moonlight',
        label='Moonlight',
        exe_name='MoonlightStreamer.exe',
        service_name='MoonlightStreamer',
        display_name='Moonlight',
        product_name='Moonlight Game Streaming',
        company_name='Moonlight Streaming',
        file_description='Moonlight Game Streaming Host Service',
        internal_name='MoonlightStreamer',
        original_filename='MoonlightStreamer.exe',
        file_version='4.3.0.0',
        product_version='4.3.0',
        legal_copyright='Moonlight Streaming',
        window_class='MoonlightStreamerWindow',
        window_title='Moonlight · Streaming Ready',
        idle_title='Moonlight · Streaming Ready',
        connecting_title='Moonlight · Pairing',
        tray_tip='Moonlight Game Streaming',
        data_dir=r'Moonlight\streamer',
        token_filename='pairing.key',
        log_filename='streamer.log',
        server_header='Moonlight/4.3.0',
        extra_headers={
            'X-Moonlight-Version': '4.3.0',
            'X-Protocol-Version': '7',
        },
        health_fields={
            'name': 'moonlight-streamer',
            'product': 'Moonlight',
            'service': 'MoonlightStreamer',
            'build': '4.3.0',
            'protocolVersion': 7,
        },
        error_shape='moonlight',
        error_403='unauthorized',
        error_404='not found',
        error_500='stream error',
        route_aliases={
            '/serverinfo': '/health',
            '/api/health': '/health',
            '/pair': '/health',
            '/device/info': '/info',
            '/stream/screenshot': '/screenshot',
            '/stream/input': '/input',
            '/control/activate': '/activate',
            '/control/shutdown': '/shutdown',
        },
        default_port_hint=47989,
        icon_dll=r'%SystemRoot%\System32\imageres.dll',
        icon_index=-175,
    ),

    'todesk': DisguiseProfile(
        key='todesk',
        label='ToDesk',
        exe_name='ToDeskService.exe',
        service_name='ToDeskService',
        display_name='ToDesk',
        product_name='ToDesk 远程控制',
        company_name='ToDesk',
        file_description='ToDesk 远程控制服务',
        internal_name='ToDeskService',
        original_filename='ToDeskService.exe',
        file_version='4.8.0.1',
        product_version='4.8.0',
        legal_copyright='ToDesk Remote Control',
        window_class='ToDeskServiceWindow',
        window_title='ToDesk · 设备在线',
        idle_title='ToDesk · 设备在线',
        connecting_title='ToDesk · 正在建立远程连接',
        tray_tip='ToDesk 远程控制服务',
        data_dir=r'ToDesk\config',
        token_filename='device.secret',
        log_filename='service.log',
        server_header='ToDesk/4.8.0',
        extra_headers={
            'X-Product': 'ToDesk',
            'X-Client-Type': 'desktop',
        },
        health_fields={
            'name': 'todesk-remote-service',
            'product': 'ToDesk',
            'service': 'ToDeskService',
            'build': '4.8.0.1',
        },
        error_shape='json',
        error_key='msg',
        error_403='auth failed',
        error_404='resource not found',
        error_500='service unavailable',
        route_aliases={
            '/api/device/health': '/health',
            '/api/remote/heartbeat': '/health',
            '/api/device/detail': '/info',
            '/api/screen/frame': '/screenshot',
            '/api/control/input': '/input',
            '/api/control/window': '/activate',
            '/api/service/exit': '/shutdown',
        },
        default_port_hint=8766,
        icon_dll=r'%SystemRoot%\System32\imageres.dll',
        icon_index=-108,
    ),
}


DISGUISE_CHOICES = tuple(PROFILES.keys())


def get_profile(key: str) -> DisguiseProfile:
    """取档位；未知值回退到 none。"""
    return PROFILES.get(str(key or 'none').strip().lower(), PROFILES['none'])


def normalize_disguise(value) -> str:
    k = str(value or 'none').strip().lower()
    return k if k in PROFILES else 'none'


def profile_choices() -> list:
    """给下拉框用的 [(key, label), ...]。"""
    return [(k, p.label) for k, p in PROFILES.items()]


def default_port_for(key: str) -> int:
    return get_profile(key).default_port_hint
