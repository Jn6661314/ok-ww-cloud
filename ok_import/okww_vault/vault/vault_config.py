"""okww-vault 配置、私有根目录与安装状态（可选组件，默认不启用）。

所有数据都落在 %LOCALAPPDATA%\\okww-vault\\<profile>\\ 下（或 OKWW_VAULT_ROOT 覆盖），
不写系统服务、不装驱动、不建 Hyper-V 交换机、不改用户主目录的其他部分。
"""
from __future__ import annotations

import json
import os
import re
import secrets
import tempfile
from pathlib import Path

DEFAULT_PROFILE = 'default'
DISGUISE_CHOICES = ('none', 'uu', 'moonlight', 'todesk')
_PROFILE_RE = re.compile(r'^[A-Za-z0-9_-]{1,40}$')
_APP_CONTAINER_PREFIX = 'okww.vault.'

DEFAULT_SETTINGS = {
    # 只有显式 install 后才为 true；不安装时原版启动方式完全不变。
    'enabled': False,
    'profile': DEFAULT_PROFILE,
    # 隔离层（全部是 OS 级对象，无硬件虚拟化特征）
    'app_container': False,     # 实验性：AppContainer SID（需能力 SID 校验通过，失败自动降级）
    'low_il_token': False,      # 默认 Medium IL 受限令牌；Low IL 为实验性（部分环境阻止 DLL 加载）
    'private_desktop': True,    # 独立 WindowStation + Desktop
    'job_object': True,         # 生命周期约束（防残留子进程）
    'private_profile': True,    # APPDATA / LOCALAPPDATA / TEMP 重定向到私有根
    'child_session': False,     # 可选：再叠加一层独立 Windows 子会话
    # 外观与桥
    'disguise': 'none',         # 容器进程 PE 伪装档位
    'bridge_disguise': 'none',  # 主会话屏幕桥 PE 伪装档位
    'bridge_bind': '127.0.0.1',
    'bridge_port': 8766,
    'okww_entry': '',           # 留空则自动探测 ok-ww.exe / main.py
    # 启动模式：container=OS 级隔离容器（默认），vm=虚拟机模式
    'backend': 'container',
    'vm_provider': 'auto',      # auto / hyperv / vmware / virtualbox / qemu / custom
    'vm_name': '',              # Hyper-V / VirtualBox 虚拟机名称
    'vm_path': '',              # VMware .vmx 或 QEMU 磁盘镜像路径
    'vm_start_cmd': '',         # 自定义启动命令（支持 {name}/{path}/{host}/{port}/{token} 占位符）
    'vm_stop_cmd': '',          # 自定义停止命令（可选）
    'bridge_bind_vm': '0.0.0.0',  # VM 模式下宿主桥监听地址
    'bridge_host': '',          # VM 内访问宿主机的地址；留空自动探测
}

BACKEND_CHOICES = ('container', 'vm')
VM_PROVIDER_CHOICES = ('auto', 'hyperv', 'vmware', 'virtualbox', 'qemu', 'custom')


def vm_bridge_url(settings=None, *, host='', port=None) -> str:
    """VM 内 okww 连接宿主屏幕桥的地址（容器模式仍用 127.0.0.1）。"""
    settings = settings or {}
    from . import vm_provider
    bind_host = str(host or settings.get('bridge_host') or '').strip()
    if not bind_host:
        bind_host = vm_provider.detect_bridge_host()
    number = int(port or settings.get('bridge_port') or 8766)
    return f'http://{bind_host}:{number}'


def normalize_profile(name=None) -> str:
    value = str(name or DEFAULT_PROFILE).strip()
    if not _PROFILE_RE.match(value):
        raise ValueError('profile 只能是 1-40 位字母、数字、下划线或连字符')
    return value


def app_container_name(profile=None) -> str:
    return (_APP_CONTAINER_PREFIX + normalize_profile(profile))[:110]


def vault_root() -> Path:
    override = os.environ.get('OKWW_VAULT_ROOT')
    if override:
        return Path(override).expanduser().resolve()
    local = os.environ.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
    return (Path(local) / 'okww-vault').resolve()


def profile_root(profile=None) -> Path:
    return vault_root() / normalize_profile(profile)


def private_dirs(profile=None) -> dict:
    """容器内 APPDATA / LOCALAPPDATA / TEMP / HOME 的落点。"""
    root = profile_root(profile)
    return {
        'root': root,
        'appdata': root / 'profile' / 'Roaming',
        'localappdata': root / 'profile' / 'Local',
        'temp': root / 'temp',
        'configs': root / 'configs',
        'logs': root / 'logs',
        'cache': root / 'cache',
        'runtime': root / 'runtime',
    }


def ensure_private_dirs(profile=None) -> dict:
    dirs = private_dirs(profile)
    for key, path in dirs.items():
        path.mkdir(parents=True, exist_ok=True)
    return dirs


def config_path(profile=None) -> Path:
    return profile_root(profile) / 'vault.json'


def state_path(profile=None) -> Path:
    return profile_root(profile) / 'state.json'


def dualpc_config_path(profile=None) -> Path:
    """容器内 okww 读取的双机配置（由 config.py 的 OKWW_DUALPC_CONFIG 指向）。"""
    return profile_root(profile) / 'configs' / 'dualpc.json'


def load_settings(profile=None) -> dict:
    path = config_path(profile)
    result = dict(DEFAULT_SETTINGS)
    result['profile'] = normalize_profile(profile)
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                for key in DEFAULT_SETTINGS:
                    if key in data:
                        result[key] = data[key]
        except (OSError, ValueError):
            pass
    return result


def save_settings(settings: dict, profile=None) -> Path:
    profile = normalize_profile(profile or settings.get('profile'))
    merged = dict(DEFAULT_SETTINGS)
    merged.update({k: v for k, v in settings.items() if k in DEFAULT_SETTINGS})
    merged['profile'] = profile
    path = config_path(profile)
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_json(path, merged)
    return path


def load_state(profile=None) -> dict:
    path = state_path(profile)
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    return {}


def save_state(state: dict, profile=None) -> Path:
    profile = normalize_profile(profile or state.get('profile'))
    path = state_path(profile)
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_json(path, state)
    return path


def generate_token() -> str:
    return secrets.token_urlsafe(32)


def _atomic_json(path: Path, data: dict) -> None:
    fd, tmp = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write('\n')
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


# Windows CreateProcess 的 Unicode 环境块上限为 32767 字符；超出会截断甚至导致
# 子进程启动异常。同时剔除宿主 IDE/终端专用变量，减少容器内的环境痕迹。
_MAX_ENV_CHARS = 30000
_KEEP_EXACT = {'PYTHONDONTWRITEBYTECODE', 'PYTHONIOENCODING', 'PYTHONUTF8'}
_KEEP_PREFIXES = ('OKWW_', 'SYSTEMROOT', 'WINDIR', 'PATH', 'PATHEXT', 'TEMP', 'TMP',
                  'APPDATA', 'LOCALAPPDATA', 'USERPROFILE', 'USERNAME', 'COMPUTERNAME',
                  'OS', 'PROCESSOR_', 'NUMBER_OF_PROCESSORS', 'COMSPEC', 'HOME')
_DROP_PREFIXES = ('VSCODE_', 'CODEBUDDY_', 'WORKBUDDY_', 'BASH_FUNC_', 'GIT_', 'TERM_SESSION',
                  'WT_SESSION', 'CONDA_', 'VIRTUAL_ENV', 'PYENV_', 'NODE_', 'NPM_', 'ELECTRON_',
                  'QT_', 'MSYS', 'MINGW', 'XDG_', 'SSH_', 'AWS_', 'AZURE_', 'AI_DOC_',
                  'BT_PYTHON', 'TENCENT_DOCX_')
_DROP_EXACT = {'PROMPT', 'PSModulePath', 'OneDrive', 'SESSIONNAME', 'HOMEDRIVE', 'HOMEPATH',
               'PYTHONPATH', 'PYTHONHOME', 'PYTHONSTARTUP', 'PYTHONINSPECT',
               # 本地回环画面/输入桥不能被系统代理拦截
               'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY', 'FTP_PROXY',
               'http_proxy', 'https_proxy', 'all_proxy', 'no_proxy', 'ftp_proxy'}


def _trim_env(env: dict) -> dict:
    filtered = {}
    for key, value in env.items():
        if key in _DROP_EXACT or key.upper().startswith(_DROP_PREFIXES):
            continue
        filtered[key] = str(value)
    size = lambda d: sum(len(k) + len(v) + 2 for k, v in d.items()) + 1
    if size(filtered) <= _MAX_ENV_CHARS:
        return filtered
    # 优先剔除可选变量（含异常长的宿主变量），直到总大小满足上限
    essential = {k: v for k, v in filtered.items()
                 if k in _KEEP_EXACT or k.upper().startswith(_KEEP_PREFIXES)}
    optional = {k: v for k, v in filtered.items() if k not in essential}
    for key in sorted(optional, key=lambda k: -len(optional[k])):
        if size(essential) + sum(len(k) + len(v) + 2 for k, v in optional.items()) <= _MAX_ENV_CHARS:
            break
        del optional[key]
    if size(essential) > _MAX_ENV_CHARS:
        # 极端情况：截断 PATH 等非关键长值
        for key in list(essential):
            if key.upper() not in ('PATH', 'PYTHONPATH') and size(essential) > _MAX_ENV_CHARS:
                del essential[key]
        if size(essential) > _MAX_ENV_CHARS and 'PATH' in essential:
            essential['PATH'] = essential['PATH'][:_MAX_ENV_CHARS // 2]
    essential.update(optional)
    return essential


def build_private_env(profile=None, *, bridge_url='', bridge_token='', extra=None) -> dict:
    """构造容器进程的私有环境块（敏感令牌只走环境，不进命令行）。"""
    profile = normalize_profile(profile)
    dirs = ensure_private_dirs(profile)
    env = dict(os.environ)
    env['OKWW_VAULT'] = '1'
    env['OKWW_VAULT_PROFILE'] = profile
    env['OKWW_VAULT_ROOT'] = str(dirs['root'])
    env['APPDATA'] = str(dirs['appdata'])
    env['LOCALAPPDATA'] = str(dirs['localappdata'])
    env['TEMP'] = str(dirs['temp'])
    env['TMP'] = str(dirs['temp'])
    env['HOME'] = str(dirs['root'])
    env['USERPROFILE'] = str(dirs['root'])
    # 不让容器内的组件复用宿主的用户级遥测/更新缓存路径
    env['OKWW_DUALPC_CONFIG'] = str(dualpc_config_path(profile))
    if bridge_url:
        env['OKWW_BRIDGE_URL'] = bridge_url
    if bridge_token:
        env['OKWW_BRIDGE_TOKEN'] = bridge_token
    if extra:
        env.update({str(k): str(v) for k, v in extra.items()})
    return _trim_env(env)


def write_bridge_dualpc_config(profile=None, *, url: str, token: str) -> Path:
    """把本地屏幕桥写入容器的私有 dualpc.json，供 okww 的 RemoteDesktop 设备使用。"""
    path = dualpc_config_path(profile)
    payload = {
        'enabled': True,
        'url': url,
        'token': token,
        'web_port': 8800,
        'web_token': '',
        'jpeg_quality': 85,
        'timeout': 5.0,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_json(path, payload)
    return path
