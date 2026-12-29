"""管理独立运行的宿主被控端进程（host_bridge/okww_host_bridge.py）。

安全约定：ok-ww 桌面进程只负责以独立子进程方式启动/探测/停止被控端，
绝不把 BridgeServer 跑在 ok-ww 进程内，也不导入被控端的 Win32 注入代码。
子进程使用 DETACHED_PROCESS + CREATE_NEW_PROCESS_GROUP 启动，关闭 ok-ww 后继续运行。
"""
from __future__ import annotations

import ctypes
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from ok.dualpc.dualpc_config import (
    DEFAULT_BRIDGE_PORT,
    app_root,
    bridge_urls,
    check_bridge_health,
    config_path,
    find_python_exe,
)
from ok.util.logger import Logger

logger = Logger.get_logger(__name__)

_HOST_BRIDGE_SCRIPT = Path('host_bridge') / 'okww_host_bridge.py'
_STATE_FILE_NAME = 'host_bridge_runtime.json'


def _is_loopback_bind(bind: str) -> bool:
    return str(bind or '').strip().lower() in ('127.0.0.1', 'localhost', '::1', '[::1]')


def _probe_url(bind: str, port: int) -> str:
    b = str(bind or '').strip()
    target = '127.0.0.1' if b in ('', '0.0.0.0', '::', 'localhost') else b
    return f'http://{target}:{int(port)}'


def _pid_alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == 'nt':
        try:
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False
            try:
                code = ctypes.c_ulong(0)
                ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
                return bool(ok) and int(code.value) == STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return int(s.getsockname()[1])


class BridgeRuntime:
    """独立被控端子进程的生命周期管理（不随 ok-ww 退出）。"""

    def __init__(self, state_path=None):
        self._proc = None
        self._state = None
        self._state_path = Path(state_path) if state_path else (config_path().parent / _STATE_FILE_NAME)

    # ------------------------------------------------------------------ paths
    def script_path(self) -> Path:
        script = app_root() / _HOST_BRIDGE_SCRIPT
        if not script.is_file():
            raise RuntimeError(f'未找到独立被控端脚本：{script}（请更新到包含 host_bridge 目录的版本）')
        return script

    def log_path(self) -> Path:
        return app_root() / 'logs' / 'host_bridge.log'

    def state_path(self) -> Path:
        return self._state_path

    # ------------------------------------------------------------------ state
    def _read_state_file(self) -> dict:
        try:
            if self._state_path.is_file():
                data = json.loads(self._state_path.read_text(encoding='utf-8'))
                if isinstance(data, dict) and data.get('pid') and data.get('port'):
                    return data
        except Exception:
            pass
        return {}

    def _write_state_file(self, state: dict):
        p = self._state_path
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix='host_bridge_runtime.', suffix='.tmp', dir=str(p.parent))
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as f:
                    json.dump(state, f, ensure_ascii=False, indent=2)
                    f.write('\n')
                try:
                    os.chmod(tmp, 0o600)
                except OSError:
                    pass
                os.replace(tmp, p)
            finally:
                if os.path.exists(tmp):
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
        except Exception as e:  # noqa: BLE001
            logger.warning(f'写入被控端运行状态失败: {e}')

    def _clear_state(self):
        self._state = None
        self._proc = None
        try:
            if self._state_path.is_file():
                self._state_path.unlink()
        except OSError:
            pass

    def _current_state(self) -> dict:
        if self._state:
            return dict(self._state)
        data = self._read_state_file()
        if data:
            self._state = data
        return data

    def _tail_log(self, limit=2000) -> str:
        try:
            p = self.log_path()
            if not p.is_file():
                return ''
            raw = p.read_bytes()
            return raw[-limit:].decode('utf-8', errors='replace').strip()
        except Exception:
            return ''

    # ------------------------------------------------------------------ status
    def status(self) -> dict:
        state = self._current_state()
        if not state:
            return {
                'running': False, 'bind': '', 'port': 0, 'token': '',
                'urls': [], 'standalone': True, 'log_path': str(self.log_path()), 'disguise': 'none',
            }
        bind = str(state.get('bind') or '')
        port = int(state.get('port') or 0)
        token = str(state.get('token') or '')
        pid = state.get('pid')
        if self._proc is not None and self._proc.poll() is not None:
            # 由本对象启动的子进程已经退出
            self._clear_state()
            return {
                'running': False, 'bind': '', 'port': 0, 'token': '',
                'urls': [], 'standalone': True, 'log_path': str(self.log_path()), 'disguise': 'none',
            }
        if not _pid_alive(pid):
            self._clear_state()
            return {
                'running': False, 'bind': '', 'port': 0, 'token': '',
                'urls': [], 'standalone': True, 'log_path': str(self.log_path()), 'disguise': 'none',
            }
        health = check_bridge_health(_probe_url(bind, port), token=token, timeout=0.8)
        healthy = bool(health.get('ok'))
        if healthy and health.get('pid') and pid and int(health['pid']) != int(pid):
            # PID 不同但能访问，说明端口上是另一实例；不认领
            self._clear_state()
            return {
                'running': False, 'bind': '', 'port': 0, 'token': '',
                'urls': [], 'standalone': True, 'log_path': str(self.log_path()), 'disguise': 'none',
                'error': '端口上运行的不是本配置启动的被控端',
            }
        out = {
            'running': True,
            'healthy': healthy,
            'bind': bind,
            'port': port,
            'token': token,
            'pid': int(pid) if pid else None,
            'urls': list(bridge_urls(bind, port)),
            'standalone': True,
            'script_path': state.get('script') or str(app_root() / _HOST_BRIDGE_SCRIPT),
            'log_path': state.get('log') or str(self.log_path()),
            'version': health.get('version') if healthy else state.get('version', ''),
            'started_at': state.get('started_at'),
            'disguise': state.get('disguise', 'none'),
        }
        if not healthy:
            out['error'] = health.get('error') or '被控端进程存活但健康检查失败'
        return out

    @property
    def running(self) -> bool:
        return bool(self.status().get('running'))

    # ------------------------------------------------------------------ lifecycle
    def start(self, bind: str = '0.0.0.0', port: int = DEFAULT_BRIDGE_PORT,
              token: str = '', disguise: str = 'none') -> dict:
        st = self.status()
        if st.get('running'):
            raise RuntimeError(f'独立被控端已经在运行（PID {st.get("pid")}），请先停止')
        script = self.script_path()
        bind = str(bind or '0.0.0.0').strip()
        port = DEFAULT_BRIDGE_PORT if port is None else int(port)
        token = str(token or '').strip()
        disguise = str(disguise or 'none').strip().lower()
        if disguise not in ('none', 'uu', 'moonlight', 'todesk'):
            raise ValueError(f'未知的伪装档位: {disguise}')
        if not _is_loopback_bind(bind) and not token:
            raise ValueError('监听对外地址时必须设置访问令牌（访问令牌不能为空）')
        if port <= 0:
            port = _free_port()
        python_exe = find_python_exe()
        log_path = self.log_path()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if log_path.is_file() and log_path.stat().st_size > 5 * 1024 * 1024:
                old = log_path.with_suffix('.log.1')
                try:
                    if old.exists():
                        old.unlink()
                    log_path.replace(old)
                except OSError:
                    pass
        except OSError:
            pass

        env = os.environ.copy()
        if token:
            env['OKWW_BRIDGE_TOKEN'] = token
        else:
            env.pop('OKWW_BRIDGE_TOKEN', None)
        env['PYTHONUNBUFFERED'] = '1'
        env['PYTHONIOENCODING'] = 'utf-8'
        cmd = [python_exe, str(script), '--bind', bind, '--port', str(port)]
        if disguise != 'none':
            bridge_dir = str(script.parent)
            if bridge_dir not in sys.path:
                sys.path.insert(0, bridge_dir)
            import disguise_launcher  # 延迟导入，仅位于被控端目录
            info = disguise_launcher.build_launcher(
                profile_key=disguise, python_exe=python_exe, bridge_dir=bridge_dir)
            cmd = disguise_launcher.build_command(
                info, bind=bind, port=port, token=token, tray=False, verbose=False)
            env = disguise_launcher.build_env(info, token=token, bind=bind)
        creationflags = 0
        popen_kwargs = {}
        if os.name == 'nt':
            creationflags = (
                getattr(subprocess, 'DETACHED_PROCESS', 0x00000008)
                | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0x00000200)
            )
            popen_kwargs['creationflags'] = creationflags
        else:
            popen_kwargs['start_new_session'] = True

        proc = None
        try:
            with open(log_path, 'ab') as logf:
                logf.write(
                    f'\n===== start {time.strftime("%Y-%m-%d %H:%M:%S")} '
                    f'{bind}:{port} token={"on" if token else "off"} =====\n'.encode('utf-8')
                )
                logf.flush()
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(script.parent),
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=logf,
                    stderr=subprocess.STDOUT,
                    close_fds=True,
                    **popen_kwargs,
                )
        except OSError as e:
            raise RuntimeError(f'无法启动独立被控端进程：{e}') from e

        url = _probe_url(bind, port)
        deadline = time.time() + 6.0
        health = {}
        while time.time() < deadline:
            rc = proc.poll()
            if rc is not None:
                tail = self._tail_log()
                hint = f'；日志 {log_path}'
                if '10048' in tail or 'Address already in use' in tail or 'WinError 10048' in tail:
                    hint = f'；端口 {port} 已被占用，请换端口或关闭占用程序' + hint
                raise RuntimeError(f'独立被控端启动失败（退出码 {rc}）{hint}: {tail[-500:]}')
            h = check_bridge_health(url, token=token, timeout=0.5)
            if h.get('ok'):
                if h.get('pid') and int(h['pid']) != int(proc.pid):
                    self._terminate_proc(proc)
                    raise RuntimeError(f'端口 {port} 已被另一个屏幕桥占用（PID {h.get("pid")}）')
                health = h
                break
            time.sleep(0.12)
        if not health:
            self._terminate_proc(proc)
            tail = self._tail_log()
            raise RuntimeError(f'独立被控端启动超时（{url} 未响应）；日志 {log_path}: {tail[-400:]}')

        state = {
            'pid': int(proc.pid),
            'bind': bind,
            'port': int(port),
            'token': token,
            'script': str(script),
            'log': str(log_path),
            'started_at': time.time(),
            'version': health.get('version', ''),
            'standalone': True,
            'disguise': disguise,
        }
        self._proc = proc
        self._state = state
        self._write_state_file(state)
        logger.info(f'独立被控端已启动: pid={proc.pid} {bind}:{port} '
                    f'(token={"on" if token else "off"}, disguise={disguise})')
        return self.status()

    @staticmethod
    def _terminate_proc(proc):
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=1.0)
        except Exception:
            pass

    def _request_shutdown(self, base_url: str, token: str) -> tuple[bool, str]:
        headers = {'Content-Type': 'application/json'}
        if token:
            headers['X-Bridge-Token'] = token
        req = urllib.request.Request(base_url + '/shutdown', data=b'{}', headers=headers, method='POST')
        try:
            with urllib.request.urlopen(req, timeout=2.5) as resp:
                return True, resp.read().decode('utf-8', errors='replace')
        except urllib.error.HTTPError as e:
            return False, f'HTTP {e.code}'
        except Exception as e:  # noqa: BLE001
            return False, str(e)

    def stop(self) -> bool:
        state = self._current_state()
        if not state:
            return False
        bind = str(state.get('bind') or '')
        port = int(state.get('port') or 0)
        token = str(state.get('token') or '')
        pid = int(state.get('pid') or 0)
        base = _probe_url(bind, port)
        ok, raw = self._request_shutdown(base, token)
        if not ok and 'HTTP 403' in raw:
            raise RuntimeError('停止独立被控端失败：访问令牌不匹配（403）')
        deadline = time.time() + 3.0
        while time.time() < deadline:
            if not _pid_alive(pid):
                break
            # 也检查端口是否已经停止响应
            if not check_bridge_health(base, token=token, timeout=0.3).get('ok'):
                # 再确认一次进程是否真的退出，给 shutdown 一点时间
                time.sleep(0.15)
                if not _pid_alive(pid):
                    break
            time.sleep(0.12)
        if _pid_alive(pid):
            if self._proc is not None and self._proc.pid == pid:
                self._terminate_proc(self._proc)
            else:
                raise RuntimeError(
                    f'停止独立被控端失败（PID {pid} 仍在运行，{raw}）；'
                    f'可在任务管理器结束该进程或检查令牌'
                )
        self._clear_state()
        logger.info(f'独立被控端已停止: pid={pid}')
        return True