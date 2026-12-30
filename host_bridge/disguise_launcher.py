"""被控端伪装启动器：生成远控软件外观的 exe 并以它拉起宿主屏幕桥。

用法：
    python disguise_launcher.py --profile todesk --bind 0.0.0.0 --port 8766
    python disguise_launcher.py --profile moonlight --install-only
    python disguise_launcher.py --profile uu --stop --bind 0.0.0.0 --port 8766

实现层次（从上到下）：
  1. 进程映像：在 python.exe 同目录创建同名副本（如 ToDeskService.exe），
     写入 RT_VERSION / RT_ICON / RT_GROUP_ICON，任务管理器里看不到 python.exe；
  2. 命令行：入口脚本重命名为 svc_core.py，参数只有 --service --bind --port，
     令牌与伪装档位走环境变量，不出现在命令行和日志里；
  3. 窗口/托盘/控制台/线程描述：由 win32_disguise 负责；
  4. HTTP 指纹/响应/路径别名/令牌落点：由 okww_host_bridge.py 按档位负责。

若目标目录不可写或资源更新失败，自动降级为软件层伪装（仍隐藏身份特征）。
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from disguise_profiles import DISGUISE_CHOICES, get_profile  # noqa: E402
import pe_disguise  # noqa: E402
from okww_host_bridge import resolve_token, request_shutdown  # noqa: E402

CORE_COPY_NAME = 'svc_core.py'


def build_launcher(profile_key='todesk', python_exe=None, bridge_dir=None,
                   target_dir=None) -> dict:
    """生成伪装 exe 与短名核心脚本，返回可用于启动的描述字典。"""
    profile = get_profile(profile_key)
    bridge_dir = Path(bridge_dir or _HERE).resolve()
    python_exe = Path(python_exe or sys.executable).resolve()
    src_script = bridge_dir / 'okww_host_bridge.py'
    if not src_script.is_file():
        raise FileNotFoundError(f'未找到被控端主脚本: {src_script}')

    if target_dir is not None:
        # target_dir 不在 python.exe 同目录，必须同步生成 python312._pth 并链接运行时 DLL，
        # 否则伪装 exe 启动时找不到 python312.dll（0xC0000135）。
        isolated = str(Path(target_dir).resolve())
    elif profile.data_dir:
        local = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local')
        isolated = str(local / profile.data_dir)
    else:
        isolated = None
    created = pe_disguise.create_disguised_exe(
        profile, python_exe=str(python_exe), target_dir=target_dir, isolated_dir=isolated)

    exe_path = created.get('exe_path') or ''
    exe_ok = bool(created.get('ok') and exe_path)
    if exe_ok and isolated and not created.get('isolated'):
        exe_ok = False
        exe_path = ''
    if not exe_ok:
        exe_path = ''

    # 隔离模式下把核心脚本也放进伪装目录，使命令行完全不含 ok-ww / python 路径
    core_dir = Path(exe_path).parent if exe_path else bridge_dir
    script = core_dir / CORE_COPY_NAME
    try:
        if not script.is_file() or script.read_bytes() != src_script.read_bytes():
            shutil.copy2(src_script, script)
        if core_dir != bridge_dir:
            for mod in ('disguise_profiles.py', 'pe_disguise.py', 'win32_disguise.py'):
                shutil.copy2(bridge_dir / mod, core_dir / mod)
    except OSError:
        script = src_script

    return {
        'profile': profile.key,
        'exe_path': exe_path,
        'script_path': str(script),
        'mode': ('exe' if exe_ok else 'software') if created.get('ok') else 'software',
        'isolated': bool(created.get('isolated')),
        'resources': created.get('resources', {}),
        'error': created.get('error', ''),
        'python_exe': str(python_exe),
    }


def build_command(info: dict, bind='0.0.0.0', port=8766, token='',
                  token_file='', tray=False, verbose=False) -> list:
    """构造不含敏感信息的命令行（令牌走环境变量）。"""
    profile = get_profile(info['profile'])
    if info['mode'] == 'exe' and info['exe_path']:
        cmd = [info['exe_path'], info['script_path'], '--service']
    else:
        cmd = [info['python_exe'], info['script_path'],
               '--disguise', profile.key, '--service']
    cmd += ['--bind', str(bind), '--port', str(int(port))]
    if token_file:
        cmd += ['--token-file', str(token_file)]
    if tray:
        cmd.append('--tray')
    if verbose:
        cmd.append('--verbose')
    return cmd


def build_env(info: dict, token='', bind='0.0.0.0') -> dict:
    env = os.environ.copy()
    profile = get_profile(info['profile'])
    env['OKWW_BRIDGE_DISGUISE'] = profile.key
    if token:
        env['OKWW_BRIDGE_TOKEN'] = str(token)
    else:
        env.pop('OKWW_BRIDGE_TOKEN', None)
    env['PYTHONUNBUFFERED'] = '1'
    env['PYTHONIOENCODING'] = 'utf-8'
    return env


def launch(profile_key='todesk', bind='0.0.0.0', port=8766, token='',
           token_file='', tray=False, verbose=False, python_exe=None,
           bridge_dir=None, target_dir=None, install_only=False):
    profile = get_profile(profile_key)
    info = build_launcher(profile.key, python_exe=python_exe,
                          bridge_dir=bridge_dir, target_dir=target_dir)
    if not token:
        token, _path, _source, _gen = resolve_token(
            bind, '', token_file, generate_if_needed=not is_loopback(bind),
            profile=profile)
    cmd = build_command(info, bind=bind, port=port, token=token,
                        token_file=token_file, tray=tray, verbose=verbose)
    env = build_env(info, token=token, bind=bind)
    if install_only:
        return {'info': info, 'cmd': cmd, 'env': env, 'proc': None}
    proc = subprocess.Popen(
        cmd,
        cwd=str(Path(info['script_path']).parent),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL if not verbose else None,
        stderr=subprocess.DEVNULL if not verbose else None,
        close_fds=True,
        creationflags=(
            getattr(subprocess, 'DETACHED_PROCESS', 0x00000008)
            | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0x00000200)
        ) if os.name == 'nt' else 0,
        start_new_session=True if os.name != 'nt' else False,
    )
    return {'info': info, 'cmd': cmd, 'env': env, 'proc': proc}


def is_loopback(bind) -> bool:
    return str(bind or '').strip().lower() in ('127.0.0.1', 'localhost', '::1', '[::1]')


def main(argv=None):
    ap = argparse.ArgumentParser(description='被控端伪装启动器')
    ap.add_argument('--profile', default='todesk', choices=DISGUISE_CHOICES)
    ap.add_argument('--bind', default='0.0.0.0')
    ap.add_argument('--port', type=int, default=8766)
    ap.add_argument('--token', default='')
    ap.add_argument('--token-file', default='')
    ap.add_argument('--tray', action='store_true')
    ap.add_argument('--install-only', action='store_true', help='只生成伪装 exe，不启动')
    ap.add_argument('--stop', action='store_true', help='请求已运行的被控端退出')
    ap.add_argument('--verbose', action='store_true')
    args = ap.parse_args(argv)

    profile = get_profile(args.profile)
    if args.stop:
        token, _path, _source, _gen = resolve_token(
            args.bind, args.token, args.token_file, generate_if_needed=False,
            profile=profile)
        ok, raw = request_shutdown(args.bind, args.port, token)
        print(('已请求停止 ' if ok else '停止失败: ') + ('' if ok else raw), flush=True)
        return 0 if ok else 1

    result = launch(
        profile_key=profile.key, bind=args.bind, port=args.port,
        token=args.token, token_file=args.token_file, tray=args.tray,
        verbose=args.verbose, install_only=args.install_only)
    info = result['info']
    print(f"[disguise:{profile.key}] mode={info['mode']} exe={info['exe_path'] or '(software)'}", flush=True)
    if args.install_only:
        print('已生成伪装启动文件，可用下列命令启动：')
        print('  ' + ' '.join(result['cmd']))
        return 0
    print(f"[disguise:{profile.key}] started pid={result['proc'].pid} on {args.bind}:{args.port}", flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
