"""okww-vault 独立虚拟空间启动器（可选安装，默认不启用）。

把 ok-ww 本体放进 OS 级独立空间运行；游戏本体留在真机主会话，
两边只通过本地回环的宿主屏幕桥（host_bridge）传递画面与输入。

用法：
    python vault/vault_launcher.py install [--profile default] [--disguise todesk]
    python vault/vault_launcher.py start   [--profile default] [--bridge-disguise uu]
    python vault/vault_launcher.py status  [--profile default]
    python vault/vault_launcher.py stop    [--profile default]
    python vault/vault_launcher.py uninstall [--profile default] [--purge-data]
    python vault/vault_launcher.py doctor

隔离层（无 Hyper-V / VMware / Windows Sandbox，不引入 ACE 的虚拟机特征）：
  Medium IL 受限令牌（DISABLE_MAX_PRIVILEGE + 禁用管理员 SID）/ 实验性 AppContainer + Low IL
  + 独立 WindowStation/Desktop + Job Object
  + 私有 APPDATA/LOCALAPPDATA/TEMP/配置根 + 私有运行时镜像 + 可选 Windows 子会话 + 可选 PE 伪装。

边界：Windows 进程枚举 API 与 ACE 内核驱动仍能看到系统进程名/PID；
本模式把用户态句柄/窗口/资源可探测面压到最低，不承诺内核级不可见，不承诺防封。
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import secrets
import shutil
import sys
import time
import urllib.error
import urllib.request
from ctypes import wintypes
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from vault import vault_config as vc  # noqa: E402
from vault import win_vault as wv  # noqa: E402
from vault import vm_provider as vp  # noqa: E402

LAUNCHER_NAME = 'vault_launcher.py'
SHORTCUT_NAME = 'okww-vault.lnk'


# ---------------------------------------------------------------------------
# 路径探测
# ---------------------------------------------------------------------------

def detect_app_root(explicit=None) -> Path:
    """定位含 main.py 与 host_bridge/ 的 ok-ww 工作目录。"""
    candidates = []
    if explicit:
        candidates.append(Path(explicit).expanduser().resolve())
    env = os.environ.get('OKWW_VAULT_APP_ROOT')
    if env:
        candidates.append(Path(env).expanduser().resolve())
    cwd = Path.cwd().resolve()
    candidates.extend([cwd, _ROOT, _ROOT / 'data' / 'working',
                       cwd / 'data' / 'working', _ROOT.parent / 'working'])
    for path in candidates:
        if (path / 'main.py').is_file() and (path / 'host_bridge' / 'okww_host_bridge.py').is_file():
            return path
    return candidates[0] if candidates else cwd


def detect_python_exe(app_root: Path) -> Path:
    """优先绿色包自带的 python.exe，其次当前解释器。"""
    for rel in ('python/python.exe', 'python\\python.exe', '../python/python.exe', 'python.exe'):
        candidate = (app_root / rel).resolve()
        if candidate.is_file() and candidate.name.lower() == 'python.exe':
            return candidate
    return Path(sys.executable).resolve()


def detect_okww_command(app_root: Path, settings: dict) -> list[str]:
    """构造容器内 okww 的启动命令（默认走 python main.py，避免官方更新器还原补丁）。"""
    entry = str(settings.get('okww_entry') or '').strip()
    python_exe = detect_python_exe(app_root)
    if entry:
        target = Path(entry)
        if not target.is_absolute():
            target = (app_root / target).resolve()
        if target.suffix.lower() in ('.exe', '.cmd', '.bat'):
            return [str(target)]
        return [str(python_exe), str(target)] if target.suffix.lower() == '.py' else [str(target)]
    main_py = app_root / 'main.py'
    if main_py.is_file():
        return [str(python_exe), str(main_py)]
    exe = app_root / 'ok-ww.exe'
    if exe.is_file():
        return [str(exe)]
    raise FileNotFoundError(f'未找到 ok-ww 入口（{app_root}），请用 --app-root 指定')


def _bridge_script(app_root: Path) -> Path:
    return app_root / 'host_bridge' / 'okww_host_bridge.py'


def _bridge_health(url: str, token: str = '') -> bool:
    # 本地回环通信必须绕过系统代理（Windows 下 urllib 会读 WinINET 代理，
    # 代理返回的 404 会让健康检查误判桥未就绪）。
    try:
        req = urllib.request.Request(url.rstrip('/') + '/health')
        if token:
            req.add_header('X-Bridge-Token', token)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=2.0) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


# ---------------------------------------------------------------------------
# 可选 PE 伪装（复用 host_bridge 已有实现）
# ---------------------------------------------------------------------------

def _load_disguise_helpers(app_root: Path):
    bridge_dir = app_root / 'host_bridge'
    if not bridge_dir.is_dir():
        return None
    if str(bridge_dir) not in sys.path:
        sys.path.insert(0, str(bridge_dir))
    try:
        import disguise_profiles  # noqa: F401
        import pe_disguise  # noqa: F401
        import disguise_launcher  # noqa: F401
        return {'profiles': disguise_profiles, 'pe': pe_disguise, 'launcher': disguise_launcher}
    except ImportError:
        return None


def build_bridge_command(app_root: Path, profile: str, port: int, token: str,
                         disguise: str, *, bind: str = '127.0.0.1') -> tuple[list[str], str]:
    """构造主会话宿主屏幕桥命令（令牌走环境变量，不进命令行）。"""
    script = _bridge_script(app_root)
    if not script.is_file():
        raise FileNotFoundError(f'未找到宿主屏幕桥：{script}')
    helpers = _load_disguise_helpers(app_root)
    if helpers and disguise != 'none':
        info = helpers['launcher'].build_launcher(
            profile_key=disguise,
            python_exe=str(detect_python_exe(app_root)),
            bridge_dir=script.parent,
            target_dir=str(vc.profile_root(profile) / 'bridge'),
        )
        cmd = helpers['launcher'].build_command(
            info, bind=bind, port=port, tray=False)
        env = dict(os.environ)
        env['OKWW_BRIDGE_TOKEN'] = token
        env['OKWW_VAULT_BRIDGE'] = '1'
        return cmd, env
    cmd = [str(detect_python_exe(app_root)), str(script),
           '--bind', bind, '--port', str(port)]
    env = dict(os.environ)
    env['OKWW_BRIDGE_TOKEN'] = token
    env['OKWW_VAULT_BRIDGE'] = '1'
    return cmd, env


def build_container_disguise(app_root: Path, profile: str, disguise: str,
                             *, python_exe: str = '', script_path: str = '') -> tuple[list[str], str]:
    """给容器内 okww 入口生成伪装 exe（可选）；返回 (command, actual_layer)。"""
    if disguise == 'none':
        return [], 'none'
    helpers = _load_disguise_helpers(app_root)
    if not helpers:
        return [], 'none'
    script = script_path or str(app_root / 'main.py')
    target_dir = str(vc.profile_root(profile) / 'runtime')
    try:
        prof = helpers['profiles'].get_profile(disguise)
        created = helpers['pe'].create_disguised_exe(
            prof, python_exe=python_exe or str(detect_python_exe(app_root)),
            target_dir=target_dir, isolated_dir=target_dir)
        exe = created.get('exe_path')
        # exe 在 runtime 根目录，必须同时在同目录准备 python312.dll 与 ._pth，
        # 否则启动会直接以 0xC0000135（找不到 DLL）退出。
        if created.get('ok') and created.get('isolated') and exe and Path(exe).is_file():
            return [str(exe), script], created.get('mode', 'software')
    except Exception:
        pass
    return [], 'none'


# ---------------------------------------------------------------------------
# 安装 / 卸载
# ---------------------------------------------------------------------------

def install(profile: str = vc.DEFAULT_PROFILE, *, disguise: str = 'none',
            bridge_disguise: str = 'none', app_root: Path | None = None,
            shortcut: bool = False, bridge_port: int = 8766,
            backend: str | None = None, vm_provider: str | None = None,
            vm_name: str | None = None, vm_path: str | None = None,
            vm_start_cmd: str | None = None, vm_stop_cmd: str | None = None,
            bridge_host: str | None = None,
            bridge_bind_vm: str | None = None) -> dict:
    """可选安装：创建私有根、写配置；容器模式下按需准备 AppContainer。幂等。"""
    profile = vc.normalize_profile(profile)
    app_root = detect_app_root(app_root)
    dirs = vc.ensure_private_dirs(profile)
    settings = vc.load_settings(profile)
    backend = backend if backend in vc.BACKEND_CHOICES else settings.get('backend', 'container')
    updates = {
        'enabled': True,
        'profile': profile,
        'disguise': disguise if disguise in vc.DISGUISE_CHOICES else 'none',
        'bridge_disguise': bridge_disguise if bridge_disguise in vc.DISGUISE_CHOICES else 'none',
        'bridge_port': int(bridge_port),
        'backend': backend,
    }
    if vm_provider in vc.VM_PROVIDER_CHOICES:
        updates['vm_provider'] = vm_provider
    for key, value in (('vm_name', vm_name), ('vm_path', vm_path),
                       ('vm_start_cmd', vm_start_cmd), ('vm_stop_cmd', vm_stop_cmd),
                       ('bridge_host', bridge_host), ('bridge_bind_vm', bridge_bind_vm)):
        if value is not None:
            updates[key] = str(value).strip()
    settings.update(updates)
    vc.save_settings(settings, profile)

    ac_name = vc.app_container_name(profile)
    ac_info = {'name': ac_name, 'sid': '', 'created': False, 'granted': False}
    if backend == 'container' and wv.IS_WINDOWS and wv.capabilities()['app_container_api']:
        try:
            ac_info = wv.create_app_container(ac_name, f'okww-vault {profile}')
            ac_info['created'] = True
            # 默认使用受限令牌+私有桌面，不用 AppContainer；只有显式开启时才遍历 ACL，
            # 避免每次安装都对整个 runtime 做几万次安全描述符写入而卡住。
            if settings.get('app_container'):
                ac_info.update(wv.prepare_private_acl(dirs['root'], ac_info['sid']))
                ac_info['granted'] = bool(ac_info.get('app_container_granted'))
        except OSError as error:
            ac_info['error'] = str(error)

    shortcut_path = ''
    if shortcut and wv.IS_WINDOWS:
        shortcut_path = str(vc.profile_root(profile) / SHORTCUT_NAME)
        _write_shortcut(shortcut_path, profile, app_root)

    state = vc.load_state(profile)
    state.update({
        'profile': profile,
        'installed': True,
        'installed_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'app_container': ac_info,
        'shortcut': shortcut_path,
        'app_root': str(app_root),
    })
    vc.save_state(state, profile)
    return state


def uninstall(profile: str = vc.DEFAULT_PROFILE, *, purge_data: bool = False) -> dict:
    """卸载容器（默认保留私有数据；--purge-data 才删除目录）。"""
    profile = vc.normalize_profile(profile)
    stop(profile)
    state = vc.load_state(profile)
    ac_name = vc.app_container_name(profile)
    removed = wv.delete_app_container(ac_name) if wv.IS_WINDOWS else False
    shortcut = state.get('shortcut') or str(vc.profile_root(profile) / SHORTCUT_NAME)
    if shortcut and Path(shortcut).is_file():
        try:
            Path(shortcut).unlink()
        except OSError:
            pass
    settings = vc.load_settings(profile)
    settings['enabled'] = False
    vc.save_settings(settings, profile)
    state = {
        'profile': profile,
        'installed': False,
        'app_container_removed': bool(removed),
        'data_purged': False,
    }
    if purge_data:
        root = vc.profile_root(profile)
        if root.is_dir() and root != vc.vault_root():
            shutil.rmtree(root)
            state['data_purged'] = True
    else:
        vc.save_state(state, profile)
    return state


def _write_shortcut(path: str, profile: str, app_root: Path) -> None:
    """用 PowerShell WScript.Shell 创建快捷方式，不写全局启动项。"""
    try:
        python_exe = detect_python_exe(app_root)
        launcher = _HERE / LAUNCHER_NAME
        import subprocess
        encoded = (
            f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{path}');"
            f"$s.TargetPath='{python_exe}';"
            f"$s.Arguments='\"{launcher}\" start --profile {profile} --app-root \"{app_root}\"';"
            f"$s.WorkingDirectory='{app_root}';"
            f"$s.Description='okww-vault isolated workspace';$s.Save()"
        )
        subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', encoded],
                       check=False, capture_output=True, timeout=15)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 启动隔离容器
# ---------------------------------------------------------------------------

def _spawn_isolated(profile: str, app_root: Path, *, no_bridge: bool = False,
                    attach: bool = False) -> dict:
    """在当前会话内真正创建隔离层并启动 okww 本体（也可被子会话调用）。"""
    import subprocess

    settings = vc.load_settings(profile)
    dirs = vc.ensure_private_dirs(profile)
    state = vc.load_state(profile)
    token = state.get('bridge_token') or ''
    url = f"http://{settings.get('bridge_bind', '127.0.0.1')}:{int(settings.get('bridge_port', 8766))}"
    if not no_bridge and token:
        vc.write_bridge_dualpc_config(profile, url=url, token=token)

    from vault import private_runtime as pr

    cmd = detect_okww_command(app_root, settings)
    mirrored = pr.mirror_runtime(app_root, dirs['root']) if wv.IS_WINDOWS else {}
    if mirrored.get('python_exe') and mirrored.get('main_py'):
        cmd = [mirrored['python_exe'], mirrored['main_py']]
    disguise_layer = 'none'
    if settings.get('disguise', 'none') != 'none':
        disguised_cmd, disguise_layer = build_container_disguise(
            app_root, profile, settings['disguise'],
            python_exe=mirrored.get('python_exe') or str(detect_python_exe(app_root)),
            script_path=mirrored.get('main_py'))
        if disguised_cmd:
            cmd = disguised_cmd
    env = vc.build_private_env(profile, bridge_url=url, bridge_token=token if not no_bridge else '')

    layers = {'token': 'none', 'desktop': 'none', 'job': False, 'disguise': disguise_layer,
              'private_profile': bool(settings.get('private_profile', True)),
              'private_runtime': mirrored.get('stats', {}),
              'child_session': bool(settings.get('child_session', False) and wv.is_child_session())}

    token_handle = None
    winsta = None
    job = None
    ac_sid = ''
    try:
        ac_name = vc.app_container_name(profile)
        ac_sid = wv.app_container_sid_string(ac_name) if settings.get('app_container') else ''
        low_il = bool(settings.get('low_il_token', False))
        # 默认的 Medium IL 受限令牌与当前用户同 SID，现有私有目录 ACL 已可直接读写；
        # 不要无条件递归重写全部 runtime 的 ACL/标签（几万个子项会卡住数分钟）。
        if low_il or ac_sid:
            layers['acl'] = wv.prepare_private_acl(dirs['root'], ac_sid)
        if low_il or not ac_sid:
            token_handle, layers['token'], layers['token_detail'] = wv.build_isolated_token(
                ac_name, low_il=low_il)
        desktop_name = ''
        if settings.get('private_desktop', True) and wv.IS_WINDOWS:
            station = f'okwwv_{vc.normalize_profile(profile)}'
            winsta, desktop_name, detail = wv.create_private_desktop(station, 'vault')
            layers['desktop'] = desktop_name if desktop_name else 'none'
            layers['desktop_detail'] = detail
        job_name = ''
        watch_stamp = int(time.time() * 1000)
        if settings.get('job_object', True) and wv.IS_WINDOWS:
            job_name = f'okww-vault-{vc.normalize_profile(profile)}-{os.getpid()}-{watch_stamp}'
            job = wv.create_job(job_name)
            layers['job'] = job is not None

        if ac_sid:
            try:
                launched = wv.start_isolated_process(
                    cmd, env, str(dirs['root']), desktop=desktop_name,
                    app_container_sid=ac_sid, capabilities_list=('internet_client_server',))
                layers['token'] = 'appcontainer'
                layers['app_container_sid'] = ac_sid
            except OSError as error:
                layers['appcontainer_degraded'] = str(error)
                if token_handle is None:
                    token_handle, layers['token'], layers['token_detail'] = wv.build_isolated_token(ac_name)
                launched = wv.start_isolated_process(
                    cmd, env, str(dirs['root']), token=token_handle, desktop=desktop_name)
        else:
            launched = wv.start_isolated_process(
                cmd, env, str(dirs['root']), token=token_handle, desktop=desktop_name)
        layers['launch_api'] = launched['api']
        pid = launched['pid']
        # 短等待采样：仅记录秒退容器的状态；常驻进程不写该字段
        time.sleep(0.8)
        if not wv.is_alive(pid):
            code = wv.exit_code(pid)
            layers['early_exit_code'] = (
                f'0x{code & 0xFFFFFFFF:08X}' if code is not None and code >= 0 else 'exited')
        if job:
            layers['job_assigned'] = bool(wv.assign_job(job, pid))
            if layers['job_assigned'] and not attach:
                # 交给独立看管进程持有 job 句柄，主进程退出后清理容器子树。
                # 用命名 job + ready 文件握手，看护进程以 close_fds=True 启动，避免继承调用方的 stdout 管道。
                ready_file = dirs['root'] / f'watch_{pid}_{watch_stamp}.ready'
                subprocess.Popen(
                    [str(detect_python_exe(app_root)), str(_HERE / LAUNCHER_NAME),
                     '_watch', '--pid', str(pid), '--job-name', job_name,
                     '--ready', str(ready_file)],
                    cwd=str(dirs['root']), close_fds=True,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                for _ in range(60):
                    if ready_file.is_file():
                        break
                    time.sleep(0.05)
                if ready_file.is_file() and ready_file.read_text(encoding='utf-8', errors='ignore') == 'ready':
                    wv.set_job_kill_on_close(job)
                    layers['job_watcher'] = True
                else:
                    layers['job_watcher'] = False
            elif layers['job_assigned'] and attach:
                wv.set_job_kill_on_close(job)
        state.update({
            'profile': profile,
            'pid': pid,
            'command': cmd,
            'layers': layers,
            'started_at': time.strftime('%Y-%m-%d %H:%M:%S'),
            'bridge_url': url if not no_bridge else '',
            'app_root': str(app_root),
        })
        vc.save_state(state, profile)
        if attach:
            try:
                while wv.is_alive(pid):
                    time.sleep(0.5)
            except KeyboardInterrupt:
                pass
            wv.terminate(pid)
            state['pid'] = 0
            vc.save_state(state, profile)
        return state
    finally:
        if token_handle:
            wv._kernel32().CloseHandle(token_handle)
        wv.close_private_desktop(winsta)
        if job:
            wv.close_job(job)


def _start_bridge(app_root: Path, profile: str, port: int, token: str,
                  disguise: str = 'none', *, bind: str = '127.0.0.1') -> dict:
    """在主会话启动宿主屏幕桥（如已在运行则复用）。"""
    import subprocess

    url = f'http://127.0.0.1:{int(port)}'
    if _bridge_health(url, token):
        state = vc.load_state(profile)
        return {'pid': int(state.get('bridge_pid') or 0), 'reused': True, 'url': url}
    cmd, env = build_bridge_command(app_root, profile, port, token, disguise, bind=bind)
    flags = 0
    if os.name == 'nt':
        flags = getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    proc = subprocess.Popen(
        cmd, env=env, cwd=str(app_root), creationflags=flags,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(20):
        if _bridge_health(url, token):
            return {'pid': int(proc.pid), 'reused': False, 'url': url}
        time.sleep(0.3)
    return {'pid': int(proc.pid), 'reused': False, 'url': url, 'health': 'pending'}


def _start_vm(profile: str, app_root: Path, settings: dict, *, no_bridge: bool = False) -> dict:
    """虚拟机模式：拉起宿主桥并启动配置好的 Windows 虚拟机（容器层不加载）。"""
    port = int(settings.get('bridge_port', 8766))
    host = vp.detect_bridge_host(settings.get('bridge_host'))
    vm_url = f'http://{host}:{port}'
    state = vc.load_state(profile)
    token = state.get('bridge_token') or vc.generate_token()
    state['bridge_token'] = token
    vc.save_state(state, profile)
    bridge_info = {}
    if not no_bridge:
        bind = str(settings.get('bridge_bind_vm') or '0.0.0.0')
        bridge_info = _start_bridge(
            app_root, profile, port, token,
            settings.get('bridge_disguise', 'none'), bind=bind)
    state['bridge_bind'] = str(settings.get('bridge_bind_vm') or '0.0.0.0')
    state['vm_bridge_url'] = vm_url
    state['vm_bridge_host'] = host
    state['bridge_pid'] = bridge_info.get('pid', int(state.get('bridge_pid') or 0))
    state['bridge_url'] = bridge_info.get('url', f'http://127.0.0.1:{port}')
    state['started_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
    if not no_bridge:
        vc.write_bridge_dualpc_config(profile, url=vm_url, token=token)
        state['dualpc_config'] = str(vc.dualpc_config_path(profile))
        state['root'] = str(vc.profile_root(profile))
    vc.save_state(state, profile)
    vm_info = vp.start_vm(settings, state, bridge_host=host, bridge_token=token)
    state['vm_provider_used'] = vm_info['provider']
    vc.save_state(state, profile)
    return {
        'backend': 'vm',
        'vm': vm_info,
        'vm_bridge_url': vm_url,
        'dualpc_config': state.get('dualpc_config', ''),
        'hint': f'在虚拟机内启动 okww 并导入私有根 configs/dualpc.json（桥地址 {vm_url}）',
        'bridge': bridge_info,
    }


def start(profile: str = vc.DEFAULT_PROFILE, *, app_root: Path | None = None,
          no_bridge: bool = False, bridge_disguise: str | None = None,
          force: bool = False, attach: bool = False, child_session: bool | None = None) -> dict:
    """启动独立虚拟空间中的 okww（容器模式或虚拟机模式）。"""
    profile = vc.normalize_profile(profile)
    settings = vc.load_settings(profile)
    if not settings['enabled'] and not force:
        raise RuntimeError('vault 尚未安装：先运行 python ok_import/okww_vault/vault/vault_launcher.py install')
    if bridge_disguise is not None:
        settings['bridge_disguise'] = bridge_disguise
    if child_session is not None:
        settings['child_session'] = bool(child_session)
    app_root = detect_app_root(app_root)
    dirs = vc.ensure_private_dirs(profile)
    if settings.get('backend', 'container') == 'vm':
        return _start_vm(profile, app_root, settings, no_bridge=no_bridge)
    state = vc.load_state(profile)
    old_pid = int(state.get('pid') or 0)
    if old_pid and old_pid != os.getpid() and wv.is_alive(old_pid):
        if not force:
            state['already_running'] = True
            return state
        wv.terminate(old_pid)
        for _ in range(30):
            if not wv.is_alive(old_pid):
                break
            time.sleep(0.1)
        if wv.is_alive(old_pid):
            raise RuntimeError(f'旧容器进程 {old_pid} 无法结束，请先停止独立空间')
        state['pid'] = 0
        vc.save_state(state, profile)
    token = state.get('bridge_token') or vc.generate_token()
    state['bridge_token'] = token
    vc.save_state(state, profile)

    bridge_info = {}
    if not no_bridge:
        bridge_info = _start_bridge(
            app_root, profile, int(settings.get('bridge_port', 8766)),
            token, settings.get('bridge_disguise', 'none'))
        state['bridge_pid'] = bridge_info.get('pid', 0)
        state['bridge_url'] = bridge_info.get('url', '')
        vc.save_state(state, profile)

    # 可选：把启动器自身投到独立 Windows 子会话执行，游戏仍留在主会话
    if settings.get('child_session') and wv.IS_WINDOWS and not wv.is_child_session():
        caps = wv.capabilities()
        if caps.get('child_sessions_enabled'):
            from ok.child_session import launcher as cs_launcher, win_api as cs_win_api
            child_id = cs_win_api.child_session_id()
            if child_id:
                python_exe = detect_python_exe(app_root)
                args = (f'"{_HERE / LAUNCHER_NAME}" _spawn --profile {profile} '
                        f'--app-root "{app_root}"'
                        + (' --no-bridge' if no_bridge else ''))
                ok, msg = cs_launcher.launch_in_session(
                    child_id, str(python_exe), args, working_dir=str(dirs['root']), elevate=False)
                if ok:
                    state['delegated_child_session'] = int(child_id)
                    vc.save_state(state, profile)
                    return {'delegated': True, 'child_session': int(child_id), 'bridge': bridge_info}
                state['child_session_error'] = msg
                vc.save_state(state, profile)

    result = _spawn_isolated(profile, app_root, no_bridge=no_bridge, attach=attach)
    result['bridge'] = bridge_info
    return result


def _watch(pid: int, job_handle: int = 0, job_name: str = '', ready_path: str = '') -> int:
    """独立看管进程：持有 job 句柄，容器主进程退出后清理其子进程树。"""
    handle = None
    if job_handle:
        handle = ctypes.c_void_p(int(job_handle))
    elif job_name:
        opened = wv.open_job(job_name)
        if opened:
            handle = ctypes.c_void_p(int(opened))
    if ready_path:
        try:
            Path(ready_path).write_text('ready' if handle else 'failed', encoding='utf-8')
        except OSError:
            pass
    try:
        if not handle:
            return 1
        while wv.is_alive(pid):
            time.sleep(0.5)
        wv.terminate_job(handle)
    finally:
        if handle:
            wv.close_job(handle)
    return 0


def stop(profile: str = vc.DEFAULT_PROFILE, *, stop_bridge: bool = False) -> dict:
    """停止独立空间内的 okww / 虚拟机（可选同时停止主会话屏幕桥）。"""
    profile = vc.normalize_profile(profile)
    settings = vc.load_settings(profile)
    state = vc.load_state(profile)
    result = {'pid': 0, 'stopped': False, 'bridge_stopped': False,
              'backend': settings.get('backend', 'container')}
    if settings.get('backend', 'container') == 'vm':
        try:
            vm_result = vp.stop_vm(
                settings, state,
                bridge_host=vp.detect_bridge_host(settings.get('bridge_host')),
                bridge_token=state.get('bridge_token', ''))
            result['vm'] = vm_result
            result['stopped'] = True
        except Exception as error:
            result['vm_error'] = str(error)
            pid = int(state.get('vm_pid') or 0)
            result['stopped'] = bool(pid and wv.terminate(pid))
            state['vm_pid'] = 0
    else:
        pid = int(state.get('pid') or 0)
        result['pid'] = pid
        result['stopped'] = bool(pid and wv.terminate(pid))
    if stop_bridge:
        bpid = int(state.get('bridge_pid') or 0)
        result['bridge_stopped'] = bool(bpid and wv.terminate(bpid))
        state['bridge_pid'] = 0
    if settings.get('backend', 'container') != 'vm':
        state['pid'] = 0
    vc.save_state(state, profile)
    return result


def status(profile: str = vc.DEFAULT_PROFILE) -> dict:
    """返回当前独立空间状态（不输出令牌）。"""
    profile = vc.normalize_profile(profile)
    settings = vc.load_settings(profile)
    state = vc.load_state(profile)
    backend = settings.get('backend', 'container')
    pid = int(state.get('pid') or 0)
    bpid = int(state.get('bridge_pid') or 0)
    port = int(settings.get('bridge_port', 8766))
    url = state.get('bridge_url') or (
        f"http://{settings.get('bridge_bind', '127.0.0.1')}:{port}")
    vm_url = state.get('vm_bridge_url') or vc.vm_bridge_url(settings)
    vm_info = vp.vm_status(settings, state=state) if backend == 'vm' else {}
    return {
        'profile': profile,
        'backend': backend,
        'installed': bool(state.get('installed') or settings.get('enabled')),
        'enabled': bool(settings.get('enabled')),
        'okww_pid': pid,
        'okww_alive': vm_info.get('running', False) if backend == 'vm' else wv.is_alive(pid),
        'vm_provider': settings.get('vm_provider', 'auto') if backend == 'vm' else '',
        'vm_provider_used': state.get('vm_provider_used', ''),
        'vm_name': settings.get('vm_name') or settings.get('vm_path') or '',
        'vm_detail': vm_info.get('detail', ''),
        'vm_bridge_url': vm_url if backend == 'vm' else '',
        'bridge_pid': bpid,
        'bridge_alive': wv.is_alive(bpid),
        'bridge_url': url,
        'bridge_healthy': _bridge_health(url, state.get('bridge_token', '')),
        'layers': state.get('layers', {}),
        'started_at': state.get('started_at', ''),
        'root': str(vc.profile_root(profile)),
        'app_container': vc.app_container_name(profile),
        'app_container_sid': wv.app_container_sid_string(vc.app_container_name(profile)),
    }


def doctor(app_root: Path | None = None) -> dict:
    """能力探测 + 技术边界说明，用于安装前自检。"""
    app_root = detect_app_root(app_root)
    caps = wv.capabilities()
    bridge = _bridge_script(app_root)
    vm_providers = vp.detect_providers()
    return {
        'capabilities': caps,
        'backend': vc.load_settings().get('backend', 'container'),
        'vm_providers': vm_providers,
        'vm_available_providers': [k for k, v in vm_providers.items() if v['available']],
        'vm_bridge_host': vp.detect_bridge_host(),
        'app_root': str(app_root),
        'okww_entry': [str(x) for x in detect_okww_command(app_root, vc.load_settings())]
        if (app_root / 'main.py').is_file() else [],
        'bridge_script': str(bridge),
        'bridge_present': bridge.is_file(),
        'disguise_helpers': _load_disguise_helpers(app_root) is not None,
        'boundary': (
            '容器模式无 Hyper-V/VMware 依赖，游戏留在真机主会话，okww 在 OS 级隔离空间运行；'
            '虚拟机模式需本机已装 VMware/VirtualBox/Hyper-V 等平台并准备 Windows 虚拟机，'
            '在 VM 内运行 okww 并连接宿主屏幕桥。两种模式均不承诺绕过 ACE 检测或防封。'
        ),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='okww-vault 独立虚拟空间启动器')
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('install', 'uninstall', 'start', 'stop', 'status', 'doctor', '_spawn', '_watch'):
        p = sub.add_parser(name)
        p.add_argument('--profile', default=vc.DEFAULT_PROFILE)
        if name == 'install':
            p.add_argument('--disguise', choices=vc.DISGUISE_CHOICES, default='none')
            p.add_argument('--bridge-disguise', choices=vc.DISGUISE_CHOICES, default='none')
            p.add_argument('--bridge-port', type=int, default=8766)
            p.add_argument('--shortcut', action='store_true')
            p.add_argument('--backend', choices=vc.BACKEND_CHOICES, default=None)
            p.add_argument('--vm-provider', choices=vc.VM_PROVIDER_CHOICES, default=None)
            p.add_argument('--vm-name', default=None)
            p.add_argument('--vm-path', default=None)
            p.add_argument('--vm-start-cmd', default=None)
            p.add_argument('--vm-stop-cmd', default=None)
            p.add_argument('--bridge-host', default=None)
            p.add_argument('--bridge-bind-vm', default=None)
        if name == 'uninstall':
            p.add_argument('--purge-data', action='store_true')
        if name in ('install', 'start', 'doctor', '_spawn'):
            p.add_argument('--app-root', default=None)
        if name in ('start', '_spawn'):
            p.add_argument('--no-bridge', action='store_true')
            p.add_argument('--attach', action='store_true')
        if name == 'start':
            p.add_argument('--bridge-disguise', choices=vc.DISGUISE_CHOICES, default=None)
            p.add_argument('--child-session', action='store_true', default=None)
            p.add_argument('--force', action='store_true')
        if name == 'stop':
            p.add_argument('--stop-bridge', action='store_true')
        if name == '_watch':
            p.add_argument('--pid', type=int, required=True)
            p.add_argument('--job', type=int, default=0)
            p.add_argument('--job-name', default='')
            p.add_argument('--ready', default='')
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    cmd = args.command
    try:
        if cmd == 'install':
            result = install(args.profile, disguise=args.disguise,
                             bridge_disguise=args.bridge_disguise,
                             app_root=detect_app_root(args.app_root),
                             shortcut=args.shortcut, bridge_port=args.bridge_port,
                             backend=args.backend, vm_provider=args.vm_provider,
                             vm_name=args.vm_name, vm_path=args.vm_path,
                             vm_start_cmd=args.vm_start_cmd, vm_stop_cmd=args.vm_stop_cmd,
                             bridge_host=args.bridge_host,
                             bridge_bind_vm=args.bridge_bind_vm)
        elif cmd == 'uninstall':
            result = uninstall(args.profile, purge_data=args.purge_data)
        elif cmd == 'start':
            result = start(args.profile, app_root=detect_app_root(args.app_root),
                           no_bridge=args.no_bridge, bridge_disguise=args.bridge_disguise,
                           force=args.force, attach=args.attach,
                           child_session=args.child_session)
        elif cmd == 'stop':
            result = stop(args.profile, stop_bridge=args.stop_bridge)
        elif cmd == 'status':
            result = status(args.profile)
        elif cmd == 'doctor':
            result = doctor(detect_app_root(args.app_root))
        elif cmd == '_spawn':
            result = _spawn_isolated(vc.normalize_profile(args.profile),
                                     detect_app_root(args.app_root),
                                     no_bridge=args.no_bridge, attach=args.attach)
        elif cmd == '_watch':
            return _watch(args.pid, args.job, args.job_name, args.ready)
        else:
            raise ValueError(f'未知命令: {cmd}')
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0
    except Exception as error:
        print(json.dumps({'error': str(error)}, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
