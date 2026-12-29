"""单电脑双机共享工具: 配置读写、令牌生成、宿主桥探测、Web 控制台启动脚本。

桌面端「双机模式」页签与 Web 控制台共用这里的逻辑，避免两边校验/路径规则不一致。
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import socket
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

DEFAULT_BRIDGE_BIND = '0.0.0.0'
DEFAULT_BRIDGE_PORT = 8766
DEFAULT_WEB_HOST = '0.0.0.0'
DEFAULT_WEB_PORT = 8800
DEFAULT_TIMEOUT = 5.0
DEFAULT_JPEG_QUALITY = 85
DEFAULT_DISGUISE = 'none'
DISGUISE_CHOICES = ('none', 'uu', 'moonlight', 'todesk')
DISGUISE_LABELS = (
    ('不伪装（原始）', 'none'),
    ('UU远程', 'uu'),
    ('Moonlight', 'moonlight'),
    ('ToDesk', 'todesk'),
)


def normalize_disguise(value) -> str:
    k = str(value or 'none').strip().lower()
    return k if k in DISGUISE_CHOICES else DEFAULT_DISGUISE

WEB_LAUNCHER_NAME = '启动-双机Web控制台.cmd'

_URL_RE = re.compile(r'^https?://', re.IGNORECASE)


def config_path(path=None) -> Path:
    """dualpc.json 路径；OKWW_DUALPC_CONFIG 优先，与 config._load_dualpc_config 一致。"""
    if path:
        return Path(path)
    return Path(os.environ.get('OKWW_DUALPC_CONFIG') or Path('configs') / 'dualpc.json')


def app_root() -> Path:
    """ok-ww working 根目录（ok_cli_entry.py 所在目录）。"""
    cwd = Path.cwd()
    if (cwd / 'ok_cli_entry.py').is_file():
        return cwd
    return Path(__file__).resolve().parents[2]


def _to_int(value, default, low=None, high=None):
    try:
        out = int(float(str(value).strip()))
    except (TypeError, ValueError):
        out = default
    if low is not None:
        out = max(low, out)
    if high is not None:
        out = min(high, out)
    return out


def _to_float(value, default, low=None, high=None):
    try:
        out = float(str(value).strip())
    except (TypeError, ValueError):
        out = default
    if low is not None:
        out = max(low, out)
    if high is not None:
        out = min(high, out)
    return out


def normalize_url(url: str) -> str:
    """补 http:// 并去掉末尾斜杠；空串原样返回。"""
    url = str(url or '').strip().rstrip('/')
    if url and not _URL_RE.match(url):
        url = 'http://' + url
    return url


def validate_url(url: str) -> str:
    url = normalize_url(url)
    if not url:
        raise ValueError('请填写宿主桥地址，例如 http://192.168.61.1:8766')
    if any(ch.isspace() for ch in url):
        raise ValueError('宿主桥地址格式不对，不能包含空格，应类似 http://192.168.61.1:8766')
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ('http', 'https') or not parsed.netloc:
        raise ValueError('宿主桥地址格式不对，应类似 http://192.168.61.1:8766')
    return url


def normalize_settings(data, validate: bool = False) -> dict:
    data = data if isinstance(data, dict) else {}
    enabled = bool(data.get('enabled'))
    url = normalize_url(data.get('url'))
    if validate and url:
        url = validate_url(url)
    token = str(data.get('token') or '').strip()
    if validate and enabled and not url:
        raise ValueError('启用双机模式前请填写宿主桥地址')
    if not url:
        enabled = False
    web_port = _to_int(data.get('web_port'), DEFAULT_WEB_PORT, 1, 65535)
    web_token = str(data.get('web_token') or '').strip()
    return {
        'enabled': enabled,
        'url': url,
        'token': token,
        'monitor': _to_int(data.get('monitor'), 0, 0, 16),
        'timeout': _to_float(data.get('timeout'), DEFAULT_TIMEOUT, 0.5, 60.0),
        'jpeg_quality': _to_int(data.get('jpeg_quality'), DEFAULT_JPEG_QUALITY, 30, 95),
        'web_port': web_port,
        'web_token': web_token,
        'disguise': normalize_disguise(data.get('disguise')),
    }


def load_settings(path=None) -> dict:
    """读取并归一化配置；文件不存在/损坏时返回默认关闭配置。"""
    p = config_path(path)
    data = {}
    try:
        if p.is_file():
            with open(p, 'r', encoding='utf-8') as f:
                data = json.load(f) or {}
    except Exception:
        data = {}
    return normalize_settings(data, validate=False)


def save_settings(data, path=None):
    """校验后原子写入 dualpc.json，返回 (归一化配置, 保存路径)。"""
    settings = normalize_settings(data, validate=True)
    p = config_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='dualpc.', suffix='.tmp', dir=str(p.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(settings, f, ensure_ascii=False, indent=2)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
    return settings, p


def generate_token(nbytes: int = 12) -> str:
    """生成 URL/命令行安全的口令（仅字母数字与 -_）。"""
    return secrets.token_urlsafe(nbytes)


def _is_lan_ipv4(ip: str) -> bool:
    parts = ip.split('.')
    if len(parts) != 4:
        return False
    if ip.startswith('127.') or ip.startswith('169.254.') or ip == '0.0.0.0':
        return False
    return True


def local_lan_ips():
    """本机可用于虚拟机访问的 IPv4 地址（默认路由地址排在最前）。"""
    ordered = []

    def add(ip):
        if _is_lan_ipv4(ip) and ip not in ordered:
            ordered.append(ip)

    for target in ('10.255.255.255', '192.168.1.1', '8.8.8.8'):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(0.2)
            s.connect((target, 9))
            add(s.getsockname()[0])
            s.close()
        except Exception:
            pass
    try:
        for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            add(item[4][0])
    except Exception:
        pass
    return ordered


def bridge_urls(bind: str, port: int):
    """按监听地址给出可访问的桥地址列表（第一个优先给虚拟机用）。"""
    port = int(port)
    bind = str(bind or '').strip()
    if bind in ('', '0.0.0.0', '::'):
        urls = [f'http://{ip}:{port}' for ip in local_lan_ips()]
        local = f'http://127.0.0.1:{port}'
        if local not in urls:
            urls.append(local)
        return urls
    if bind in ('127.0.0.1', 'localhost'):
        return [f'http://127.0.0.1:{port}']
    return [f'http://{bind}:{port}']


def web_console_urls(port: int, token: str = '', host: str = ''):
    """Web 控制台可访问地址；本机 127.0.0.1 排最前。"""
    port = int(port or DEFAULT_WEB_PORT)
    suffix = f'/?token={token}' if token else '/'
    urls = [f'http://127.0.0.1:{port}{suffix}']
    if host in ('', '0.0.0.0', '::'):
        for ip in local_lan_ips():
            urls.append(f'http://{ip}:{port}{suffix}')
    elif host not in ('127.0.0.1', 'localhost'):
        urls.append(f'http://{host}:{port}{suffix}')
    return urls


def _bridge_headers(token: str):
    return {'X-Bridge-Token': token} if token else {}


def _http_error_message(exc, url: str):
    code = getattr(exc, 'code', None)
    if code == 403:
        return '令牌不匹配（403）：请确认虚拟机与宿主桥的访问令牌完全一致'
    if code == 404:
        return f'宿主桥地址不对（404）：{url} 不是屏幕桥服务'
    if code:
        return f'宿主桥返回 HTTP {code}'
    return f'连接宿主桥失败：{exc}'


def check_bridge_health(url: str, token: str = '', timeout: float = 1.0) -> dict:
    """轻量探测宿主桥 /health（用于独立被控端进程状态确认）。"""
    try:
        base = validate_url(url)
    except ValueError as e:
        return {'ok': False, 'error': str(e)}
    req = urllib.request.Request(base + '/health', headers=_bridge_headers(token))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode('utf-8', errors='replace')
        data = json.loads(body) if body else {}
        out = {'ok': True, 'url': base}
        if isinstance(data, dict):
            out.update(data)
        return out
    except urllib.error.HTTPError as e:
        return {'ok': False, 'error': _http_error_message(e, url), 'code': getattr(e, 'code', None)}
    except Exception as e:  # noqa: BLE001
        return {'ok': False, 'error': _http_error_message(e, url)}


def probe_bridge(url: str, token: str = '', timeout: float = 3.0,
                 include_preview: bool = False, monitor: int = 0,
                 jpeg_quality: int = 70) -> dict:
    """探测宿主桥：GET /info，可选同时拉一张缩略预览。不抛异常，返回 dict。"""
    try:
        base = validate_url(url)
    except ValueError as e:
        return {'ok': False, 'error': str(e)}
    timeout = max(0.5, min(float(timeout or 3.0), 15.0))
    base = base.rstrip('/')
    headers = _bridge_headers(token)
    try:
        req = urllib.request.Request(base + '/info', headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            info = json.loads(resp.read().decode('utf-8', errors='replace') or '{}')
    except urllib.error.HTTPError as e:
        return {'ok': False, 'error': _http_error_message(e, base), 'status': e.code}
    except urllib.error.URLError as e:
        reason = getattr(e, 'reason', e)
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return {'ok': False, 'error': f'连接超时（{timeout:g} 秒）：检查宿主 IP、8766 端口和防火墙'}
        return {'ok': False, 'error': f'无法连接宿主桥 {base}：{reason}'}
    except (TimeoutError, socket.timeout):
        return {'ok': False, 'error': f'连接超时（{timeout:g} 秒）：检查宿主 IP、8766 端口和防火墙'}
    except Exception as e:  # noqa: BLE001
        return {'ok': False, 'error': f'探测失败：{e}'}
    if not isinstance(info, dict) or not info.get('ok'):
        return {'ok': False, 'error': '宿主桥返回异常：不是有效的屏幕桥服务'}
    screen = info.get('screen') or {}
    fg_hwnd = int(info.get('foreground') or 0)
    fg_title = ''
    for win in info.get('windows') or []:
        try:
            if int(win.get('hwnd') or 0) == fg_hwnd:
                fg_title = str(win.get('title') or '')
                break
        except Exception:
            continue
    fg_text = fg_title or ('无标题窗口' if fg_hwnd else '无前台窗口')
    result = {
        'ok': True,
        'url': base,
        'version': info.get('version'),
        'screen': {
            'width': int(screen.get('width') or 0),
            'height': int(screen.get('height') or 0),
        },
        'foreground': fg_hwnd,
        'foreground_title': fg_title,
        'windows_count': len(info.get('windows') or []),
        'summary': (f"连接成功 · 主屏 {int(screen.get('width') or 0)}×{int(screen.get('height') or 0)}"
                    f" · 前台窗口：{fg_text}"),
    }
    if include_preview:
        try:
            path = f'/screenshot?format=jpg&quality={_to_int(jpeg_quality, 70, 30, 95)}'
            mon = _to_int(monitor, 0, 0, 16)
            if mon:
                path += f'&monitor={mon}'
            req = urllib.request.Request(base + path, headers=headers)
            with urllib.request.urlopen(req, timeout=max(timeout, 4.0)) as resp:
                data = resp.read()
                w = resp.headers.get('X-Screen-Width')
                h = resp.headers.get('X-Screen-Height')
            if data:
                result['preview'] = ('data:image/jpeg;base64,'
                                     + base64.b64encode(data).decode('ascii'))
                result['preview_size'] = {'width': _to_int(w, result['screen']['width']),
                                          'height': _to_int(h, result['screen']['height'])}
        except Exception as e:  # noqa: BLE001
            result['preview_error'] = f'连接正常，但获取预览画面失败：{e}'
    return result


def find_python_exe() -> str:
    """给 Web 启动脚本找可用的 python.exe。"""
    exe = Path(sys.executable)
    if exe.name.lower() == 'pythonw.exe':
        sibling = exe.with_name('python.exe')
        if sibling.is_file():
            return str(sibling)
    if exe.name.lower() in ('python.exe', 'python', 'python3'):
        return str(exe)
    candidate = app_root().parent / 'python' / 'python.exe'
    if candidate.is_file():
        return str(candidate)
    return str(exe)


def write_web_launcher(working_dir=None, port: int = DEFAULT_WEB_PORT, host: str = DEFAULT_WEB_HOST) -> dict:
    """在 working 目录生成「启动-双机Web控制台.cmd」，返回路径与命令。"""
    root = Path(working_dir or app_root())
    port = _to_int(port, DEFAULT_WEB_PORT, 1, 65535)
    host = str(host or DEFAULT_WEB_HOST)
    python = find_python_exe()
    script = root / 'ok_cli_entry.py'
    bat = root / WEB_LAUNCHER_NAME
    if script.is_file():
        run_part = f'"{python}" "ok_cli_entry.py" web --host {host} --port {port}'
    else:
        run_part = f'"{python}" -m ok web --host {host} --port {port}'
    content = (
        '@echo off\r\n'
        'chcp 65001 >nul\r\n'
        'cd /d "%~dp0"\r\n'
        'title ok-ww Dual-PC Web Console\r\n'
        f'echo Starting ok-ww web console at http://127.0.0.1:{port}/ ...\r\n'
        f'{run_part}\r\n'
        'echo.\r\n'
        'echo Web console stopped. If there was an error, see the messages above.\r\n'
        'pause\r\n'
    )
    bat.write_text(content, encoding='ascii', errors='replace')
    return {
        'bat_path': str(bat),
        'working_dir': str(root),
        'port': port,
        'command': run_part,
    }