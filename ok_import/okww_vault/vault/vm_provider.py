"""okww-vault 虚拟机模式提供器（Hyper-V / VMware / VirtualBox / QEMU / 自定义命令）。

默认后端仍是 OS 级隔离容器（container）；选择 vm 后端时，由本模块调用本机已有的
虚拟化平台启动一台准备好的 Windows 虚拟机，宿主屏幕桥改为监听可供 VM 访问的地址，
并把 dualpc.json 里的桥地址指向宿主机 IP。

本模块只做能力探测与进程启停，不创建/修改系统服务、虚拟交换机或磁盘镜像；
没有安装虚拟化平台时会给出明确原因，由用户自行选择可用提供器或退回容器模式。
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import socket
import subprocess
import time
from pathlib import Path

BACKENDS = ('container', 'vm')
PROVIDERS = ('auto', 'hyperv', 'vmware', 'virtualbox', 'qemu', 'custom')
_PROVIDER_ORDER = ('hyperv', 'vmware', 'virtualbox', 'qemu', 'custom')

_VMWARE_ROOTS = (
    r'C:\Program Files (x86)\VMware\VMware Workstation',
    r'C:\Program Files\VMware\VMware Workstation',
    r'C:\Program Files (x86)\VMware\VMware Player',
    r'C:\Program Files\VMware\VMware Player',
)
_VBOX_ROOTS = (
    r'C:\Program Files\Oracle\VirtualBox',
    r'C:\Program Files (x86)\Oracle\VirtualBox',
)
_QEMU_ROOTS = (
    r'C:\Program Files\QEMU',
    r'C:\Program Files (x86)\QEMU',
)


def _first_existing(names, roots=()) -> str:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    for root in roots:
        for name in names:
            candidate = Path(root) / name
            if candidate.is_file():
                return str(candidate)
    return ''


def _run_cmd(cmd, *, timeout=30):
    """同步执行外部命令，返回 (returncode, stdout, stderr)。"""
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding='utf-8', errors='replace',
            timeout=timeout, check=False)
        return proc.returncode, proc.stdout or '', proc.stderr or ''
    except (OSError, subprocess.SubprocessError) as error:
        return -1, '', str(error)


def _start_detached(cmd, *, cwd=None, env=None):
    """后台启动自定义/QEMU 命令，不阻塞 UI 线程。"""
    flags = 0
    if os.name == 'nt':
        flags = getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    proc = subprocess.Popen(
        cmd, cwd=cwd, env=env, creationflags=flags,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return proc.pid


def _ps_quote(value: str) -> str:
    return str(value).replace("'", "''")


def detect_providers(settings=None) -> dict:
    """探测可用的虚拟机提供器；只读，不修改任何系统状态。"""
    settings = settings or {}
    ps = shutil.which('powershell.exe') or shutil.which('powershell')
    hyperv_exe = ''
    if ps and os.name == 'nt':
        try:
            probe = subprocess.run(
                [ps, '-NoProfile', '-NonInteractive', '-Command',
                 "$ErrorActionPreference='Stop'; $null=Get-Command Get-VM; (Get-VM | Measure-Object).Count"],
                capture_output=True, text=True, encoding='utf-8', errors='replace',
                timeout=8, check=False)
            if probe.returncode == 0:
                hyperv_exe = ps
        except (OSError, subprocess.SubprocessError):
            pass
    vmware_exe = _first_existing(('vmrun.exe',), _VMWARE_ROOTS)
    vbox_exe = _first_existing(('VBoxManage.exe',), _VBOX_ROOTS)
    qemu_exe = _first_existing(('qemu-system-x86_64.exe', 'qemu-system-x86_64'), _QEMU_ROOTS)
    custom_cmd = str(settings.get('vm_start_cmd') or '').strip()
    return {
        'hyperv': {
            'available': bool(hyperv_exe),
            'executable': hyperv_exe,
            'reason': '' if hyperv_exe else '未启用 Hyper-V 或缺少 Get-VM 模块',
        },
        'vmware': {
            'available': bool(vmware_exe),
            'executable': vmware_exe,
            'reason': '' if vmware_exe else '未找到 VMware Workstation/Player 的 vmrun.exe',
        },
        'virtualbox': {
            'available': bool(vbox_exe),
            'executable': vbox_exe,
            'reason': '' if vbox_exe else '未找到 VirtualBox 的 VBoxManage.exe',
        },
        'qemu': {
            'available': bool(qemu_exe),
            'executable': qemu_exe,
            'reason': '' if qemu_exe else '未找到 qemu-system-x86_64',
        },
        'custom': {
            'available': bool(custom_cmd),
            'executable': custom_cmd,
            'reason': '' if custom_cmd else '未填写自定义启动命令',
        },
    }


def resolve_provider(settings: dict, provider: str | None = None) -> tuple[str, dict]:
    """按配置选择可用提供器，返回 (provider_name, provider_info)。"""
    wanted = str(provider or settings.get('vm_provider') or 'auto').lower()
    if wanted not in PROVIDERS:
        raise ValueError(f'不支持的虚拟机提供器: {wanted}')
    detected = detect_providers(settings)
    if wanted == 'auto':
        for name in _PROVIDER_ORDER:
            if detected[name]['available']:
                return name, detected[name]
        summary = '；'.join(f'{k}: {v["reason"]}' for k, v in detected.items())
        raise RuntimeError('未检测到可用的虚拟机平台，请先安装 VMware/VirtualBox/Hyper-V 或填写自定义启动命令。' + summary)
    info = detected[wanted]
    if not info['available']:
        raise RuntimeError(f'虚拟机提供器 {wanted} 不可用：{info["reason"]}')
    return wanted, info


def _vm_name(settings: dict) -> str:
    return str(settings.get('vm_name') or '').strip()


def _vm_path(settings: dict) -> str:
    return str(settings.get('vm_path') or '').strip()


def _render_template(text: str, settings: dict, state: dict, *,
                     bridge_host: str, bridge_port: int, token: str) -> str:
    values = {
        'name': _vm_name(settings),
        'path': _vm_path(settings),
        'vmx': _vm_path(settings),
        'host': bridge_host,
        'bind': str(settings.get('bridge_bind_vm') or '0.0.0.0'),
        'port': str(int(settings.get('bridge_port') or bridge_port)),
        'token': token,
        'root': str(state.get('root') or ''),
        'config': str(state.get('dualpc_config') or ''),
    }
    def replace(match):
        return values.get(match.group(1), match.group(0))
    return re.sub(r'\{([a-z_]+)\}', replace, str(text or ''))


def _split_command(text: str) -> list[str]:
    return shlex.split(text, posix=(os.name != 'nt'))


def redact_command(cmd, token='') -> str:
    """日志/UI 输出中隐藏桥令牌。"""
    text = cmd if isinstance(cmd, str) else subprocess.list2cmdline([str(x) for x in cmd])
    if token:
        text = text.replace(token, '***')
    return re.sub(r'(OKWW_BRIDGE_TOKEN[=: ]+)[^\s"\']+', r'\1***', text)


def vm_status(settings: dict, provider: str | None = None, state: dict | None = None) -> dict:
    """查询虚拟机运行状态（只读）。"""
    state = state or {}
    try:
        name, info = resolve_provider(settings, provider)
    except Exception as error:
        return {'provider': provider or settings.get('vm_provider', 'auto'),
                'running': False, 'detail': str(error)}
    exe = info['executable']
    vm_name = _vm_name(settings)
    vm_path = _vm_path(settings)
    out = ''
    if name == 'hyperv':
        if not vm_name:
            return {'provider': name, 'running': False, 'detail': '未填写虚拟机名称'}
        code, out, err = _run_cmd([exe, '-NoProfile', '-NonInteractive', '-Command',
                                   f'(Get-VM -Name \'{_ps_quote(vm_name)}\' -ErrorAction SilentlyContinue).State'])
        if code != 0:
            return {'provider': name, 'running': False, 'detail': err.strip() or 'Hyper-V 查询失败'}
        running = out.strip().lower() == 'running'
        return {'provider': name, 'running': running, 'detail': out.strip() or '未找到虚拟机'}
    if name == 'vmware':
        if not vm_path:
            return {'provider': name, 'running': False, 'detail': '未填写 .vmx 路径'}
        code, out, err = _run_cmd([exe, '-T', 'ws', 'list'], timeout=15)
        if code != 0:
            return {'provider': name, 'running': False, 'detail': err.strip() or 'vmrun list 失败'}
        target = str(Path(vm_path).resolve()).casefold()
        running = any(target in line.strip().casefold() for line in out.splitlines())
        return {'provider': name, 'running': running, 'detail': '运行中' if running else '已关机'}
    if name == 'virtualbox':
        if not vm_name:
            return {'provider': name, 'running': False, 'detail': '未填写虚拟机名称'}
        code, out, err = _run_cmd([exe, 'showvminfo', vm_name, '--machinereadable'], timeout=15)
        if code != 0:
            return {'provider': name, 'running': False, 'detail': err.strip() or '未找到虚拟机'}
        running = 'VMState="running"' in out
        return {'provider': name, 'running': running, 'detail': '运行中' if running else '已关机'}
    # QEMU / 自定义命令：以记录的进程存活为准
    from . import win_vault as wv
    pid = int(state.get('vm_pid') or 0)
    running = bool(pid and wv.is_alive(pid))
    return {'provider': name, 'running': running,
            'detail': f'进程 PID {pid}' if running else '未运行'}


def start_vm(settings: dict, state: dict, *, provider: str | None = None,
             bridge_host: str = '127.0.0.1', bridge_token: str = '') -> dict:
    """启动虚拟机，返回包含 provider / name / command / running 的结果。"""
    name, info = resolve_provider(settings, provider)
    exe = info['executable']
    vm_name = _vm_name(settings)
    vm_path = _vm_path(settings)
    cmd = []
    pid = 0
    if name == 'hyperv':
        if not vm_name:
            raise ValueError('虚拟机模式需要填写 Hyper-V 虚拟机名称')
        cmd = [exe, '-NoProfile', '-NonInteractive', '-Command',
               f"Start-VM -Name '{_ps_quote(vm_name)}'"]
        code, _out, err = _run_cmd(cmd, timeout=45)
        if code != 0:
            raise RuntimeError(err.strip() or 'Hyper-V 启动失败（可能需要管理员权限）')
    elif name == 'vmware':
        if not vm_path or not Path(vm_path).is_file():
            raise ValueError(f'虚拟机模式需要填写有效的 VMware .vmx 路径：{vm_path or "(空)"}')
        cmd = [exe, '-T', 'ws', 'start', vm_path, 'nogui']
        code, _out, err = _run_cmd(cmd, timeout=60)
        if code != 0:
            raise RuntimeError(err.strip() or 'VMware 启动失败')
    elif name == 'virtualbox':
        if not vm_name:
            raise ValueError('虚拟机模式需要填写 VirtualBox 虚拟机名称')
        cmd = [exe, 'startvm', vm_name, '--type', 'headless']
        code, _out, err = _run_cmd(cmd, timeout=60)
        if code != 0:
            raise RuntimeError(err.strip() or 'VirtualBox 启动失败')
    else:
        template = str(settings.get('vm_start_cmd') or '').strip()
        if not template:
            if name == 'qemu':
                if not vm_path or not Path(vm_path).is_file():
                    raise ValueError('QEMU 模式需要填写磁盘镜像路径或自定义启动命令')
                template = f'"{exe}" -m 4096 -hda "{vm_path}"'
            else:
                raise ValueError('自定义虚拟机模式需要填写启动命令')
        rendered = _render_template(template, settings, state,
                                    bridge_host=bridge_host,
                                    bridge_port=int(settings.get('bridge_port') or 8766),
                                    token=bridge_token)
        cmd = _split_command(rendered)
        if not cmd:
            raise ValueError('自定义启动命令为空')
        pid = _start_detached(cmd, cwd=str(state.get('root') or None))
        state['vm_pid'] = pid
    return {
        'provider': name,
        'name': vm_name or vm_path,
        'started': True,
        'pid': pid,
        'command': redact_command(cmd, bridge_token),
    }


def stop_vm(settings: dict, state: dict, *, provider: str | None = None,
            bridge_host: str = '127.0.0.1', bridge_token: str = '') -> dict:
    """停止虚拟机（可选先执行自定义停止命令，再按 pid 兜底）。"""
    name, info = resolve_provider(settings, provider)
    exe = info['executable']
    vm_name = _vm_name(settings)
    vm_path = _vm_path(settings)
    cmd = []
    code = 0
    err = ''
    if name == 'hyperv':
        if not vm_name:
            raise ValueError('未填写 Hyper-V 虚拟机名称')
        cmd = [exe, '-NoProfile', '-NonInteractive', '-Command',
               f"Stop-VM -Name '{_ps_quote(vm_name)}' -Force -TurnOff"]
        code, _out, err = _run_cmd(cmd, timeout=45)
    elif name == 'vmware':
        if not vm_path:
            raise ValueError('未填写 VMware .vmx 路径')
        cmd = [exe, '-T', 'ws', 'stop', vm_path, 'hard']
        code, _out, err = _run_cmd(cmd, timeout=45)
    elif name == 'virtualbox':
        if not vm_name:
            raise ValueError('未填写 VirtualBox 虚拟机名称')
        cmd = [exe, 'controlvm', vm_name, 'poweroff']
        code, _out, err = _run_cmd(cmd, timeout=45)
    else:
        template = str(settings.get('vm_stop_cmd') or '').strip()
        if template:
            rendered = _render_template(template, settings, state,
                                        bridge_host=bridge_host,
                                        bridge_port=int(settings.get('bridge_port') or 8766),
                                        token=bridge_token)
            cmd = _split_command(rendered)
            if cmd:
                _run_cmd(cmd, timeout=30)
        from . import win_vault as wv
        pid = int(state.get('vm_pid') or 0)
        if pid and wv.terminate(pid):
            state['vm_pid'] = 0
    if code != 0:
        raise RuntimeError(err.strip() or f'{name} 停止失败')
    state['vm_pid'] = 0
    return {'provider': name, 'name': vm_name or vm_path, 'stopped': True,
            'command': redact_command(cmd, bridge_token)}


def detect_bridge_host(preferred: str = '') -> str:
    """给出 VM 内访问宿主机的地址；优先 VMware NAT / Hyper-V 默认交换机网段。"""
    preferred = str(preferred or '').strip()
    if preferred:
        return preferred
    if os.name != 'nt':
        return '127.0.0.1'
    try:
        hostname = socket.gethostname()
        addresses = sorted({info[4][0] for info in socket.getaddrinfo(
            hostname, None, socket.AF_INET) if info[4][0]})
    except OSError:
        addresses = []
    # 优先 VMnet8（VMware NAT）、VMnet1、vEthernet（Hyper-V 默认交换机）
    try:
        code, out, _err = _run_cmd(['ipconfig'], timeout=5)
        if code == 0:
            blocks = re.split(r'\r?\n\r?\n', out)
            hints = ('vmnet8', 'vmnet1', 'default switch', 'vethernet')
            for hint in hints:
                for block in blocks:
                    if hint in block.lower():
                        match = re.search(r'IPv4[^:]*:\s*(\d+\.\d+\.\d+\.\d+)', block)
                        if match:
                            ip = match.group(1)
                            if not ip.startswith(('127.', '169.254.')) and ip not in addresses:
                                addresses.insert(0, ip)
    except Exception:
        pass
    usable = [ip for ip in addresses if not ip.startswith(('127.', '169.254.'))]
    return usable[0] if usable else '127.0.0.1'
