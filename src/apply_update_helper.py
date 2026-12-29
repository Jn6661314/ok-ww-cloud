"""增量更新最后一步：等主程序退出 → 换文件 → 失败回滚 → 按原命令重启。

由 update_sources.prepare_update 生成 plan.json 后，用
`pythonw -X utf8 -I apply_update_helper.py <plan.json>` 启动，所以：

* 只能用标准库，不能 import 程序里的任何模块（`-I` 隔离）；
* 参数就是同目录的 plan.json。

换文件是一批的：原文件先挪进 backup/，新文件再挪到位；中途任何一步失败就按
journal 全部挪回去，程序还是原来那一版。日志写 logs/update.log。
"""

import ctypes
import errno
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
import uuid
from ctypes import wintypes
from pathlib import Path

WAIT_EXIT_SECONDS = 180
SYNCHRONIZE = 0x00100000
WAIT_TIMEOUT = 0x00000102
ERROR_ACCESS_DENIED = 5
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000


class Log:
    def __init__(self, root):
        self.path = Path(root) / 'logs' / 'update.log'

    def __call__(self, message):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, 'a', encoding='utf-8') as file:
                file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")
        except OSError:
            pass


STATE_FILE = 'helper.state'


def write_state(plan_path, state, **extra):
    """把助手进度写在 plan.json 旁边。

    UI 靠它确认「助手真的起来了」——助手是 DETACHED 起的独立进程，起不来时
    Popen 不会报错也不会留日志，只看下载成功就弹「成功」会骗到人。
    """
    data = {'state': state, 'pid': os.getpid(),
            'at': time.strftime('%Y-%m-%d %H:%M:%S')}
    data.update({key: value for key, value in extra.items() if value is not None})
    path = Path(plan_path).with_name(STATE_FILE)
    try:
        tmp = path.with_name(STATE_FILE + '.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        os.replace(str(tmp), str(path))
    except OSError:
        pass


def wait_for_exit(pid, timeout):
    """True = 进程已退出。"""
    if os.name != 'nt' or not pid:
        return True
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(SYNCHRONIZE, False, int(pid))
    if not handle:
        if ctypes.get_last_error() == ERROR_ACCESS_DENIED:
            time.sleep(10)  # 打不开句柄等不了，给它点时间自己退
        return True
    try:
        return kernel32.WaitForSingleObject(handle, int(timeout * 1000)) != WAIT_TIMEOUT
    finally:
        kernel32.CloseHandle(handle)


def _is_cross_device(error):
    return getattr(error, 'winerror', None) == 17 or getattr(error, 'errno', None) == errno.EXDEV


def _copy_replace(src, dst):
    """跨盘：先复制到目标目录同盘的临时文件，再原子替换，最后删源。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f'.{dst.name}.{uuid.uuid4().hex[:8]}.upd')
    try:
        shutil.copy2(str(src), str(tmp))
        os.replace(str(tmp), str(dst))
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise
    try:
        os.unlink(str(src))
    except OSError:
        pass


def move(src, dst):
    """同盘 os.replace；跨盘（暂存 C: / 安装 D:）退回复制+原子替换。

    被杀毒软件短暂占住、或目标刚退出还没释放句柄时重试。
    """
    src = Path(src)
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(40):
        try:
            try:
                os.replace(str(src), str(dst))
            except OSError as error:
                if not _is_cross_device(error):
                    raise
                _copy_replace(src, dst)
            return
        except PermissionError:
            if attempt == 39:
                raise
            time.sleep(0.25)


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as file:
        for chunk in iter(lambda: file.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def verify_staged(plan, log):
    """换文件前把暂存区整批核一遍。

    下载时已经校验过一次，但暂存文件在替换前还要在本机躺一会儿：杀毒软件、
    同步盘、磁盘问题都可能在这期间改动或截断它。此时宁可这一次不更新，
    也不能把坏文件挪进安装目录——那会变成一个打不开又说不清原因的版本。
    老版 plan 没有 hashes 字段时跳过（向后兼容）。
    """
    hashes = plan.get('hashes') or {}
    if not hashes:
        return
    files_dir = Path(plan['files_dir'])
    for rel in plan['replace']:
        src = files_dir / rel
        if not src.is_file():
            raise FileNotFoundError(f'暂存区少了 {rel}')
        want = hashes.get(rel)
        if not want:
            continue
        actual = sha256_file(src)
        if actual != want:
            log(f'staged file corrupt: {rel} {actual} != {want}')
            raise ValueError(f'暂存文件校验不通过（可能被杀毒软件改动）：{rel}')


def rollback(root, files_dir, backup_dir, journal, log):
    for rel, moved_old, placed_new in reversed(journal):
        dst = root / rel
        try:
            if placed_new and dst.exists():
                move(dst, files_dir / rel)  # 新文件放回暂存区，下次重试不用再下
            if moved_old:
                move(backup_dir / rel, dst)
        except Exception:
            log(f'rollback {rel} failed:\n{traceback.format_exc()}')


def remove_empty_dirs(root, deleted):
    for rel in deleted:
        folder = (root / rel).parent
        while folder != root and root in folder.parents:
            try:
                children = list(folder.iterdir())
                if [c.name for c in children] == ['__pycache__']:
                    shutil.rmtree(children[0])
                folder.rmdir()
            except OSError:
                break
            folder = folder.parent


def verify_applied(plan, log):
    """换完后按清单再核一遍落盘文件，防止拷贝截断/被杀软替换。"""
    hashes = plan.get('hashes') or {}
    if not hashes:
        return
    root = Path(plan['app_root'])
    for rel in plan['replace']:
        want = hashes.get(rel)
        if not want:
            continue
        dst = root / rel
        if not dst.is_file():
            raise FileNotFoundError(f'换文件后缺少 {rel}')
        actual = sha256_file(dst)
        if actual != want:
            log(f'applied file corrupt: {rel} {actual} != {want}')
            raise ValueError(f'换文件后校验不通过：{rel}')


def apply(plan, log):
    root = Path(plan['app_root'])
    files_dir = Path(plan['files_dir'])
    backup_dir = Path(plan['backup_dir'])
    if backup_dir.exists():
        shutil.rmtree(backup_dir)
    journal = []
    try:
        verify_staged(plan, log)  # 有坏文件就一个都不动，直接判失败
        for rel in plan['replace']:
            src, dst = files_dir / rel, root / rel
            if not src.is_file():
                raise FileNotFoundError(f'暂存区少了 {rel}')
            moved_old = dst.exists()
            if moved_old:
                move(dst, backup_dir / rel)
            journal.append([rel, moved_old, False])
            move(src, dst)
            journal[-1][2] = True
        for rel in plan['delete']:
            dst = root / rel
            if dst.exists():
                move(dst, backup_dir / rel)
                journal.append([rel, True, False])
        verify_applied(plan, log)
    except Exception:
        log(f'apply failed, rolling back {len(journal)} files:\n{traceback.format_exc()}')
        rollback(root, files_dir, backup_dir, journal, log)
        return False
    remove_empty_dirs(root, plan['delete'])
    return True


def restart(plan, log):
    spec = plan.get('restart')
    if not spec:
        return
    env = dict(os.environ)
    base_flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    attempts = [base_flags | CREATE_BREAKAWAY_FROM_JOB, base_flags] if os.name == 'nt' else [0]
    last_error = None
    last_tb = ''
    for flags in attempts:
        try:
            subprocess.Popen(spec['cmd'], cwd=spec['cwd'], env=env, close_fds=True,
                             creationflags=flags)
            if flags != attempts[0]:
                log('restarted without CREATE_BREAKAWAY_FROM_JOB')
            log(f"restarted: {spec['cmd']}")
            return True
        except PermissionError as error:
            last_error = error
            last_tb = traceback.format_exc()
        except OSError as error:
            last_error = error
            last_tb = traceback.format_exc()
            if getattr(error, 'winerror', None) not in (5, 87):
                break
    log(f'restart failed: {last_error!r}\n{last_tb}' if last_error else 'restart failed: no attempt')
    return False


def main(plan_path):
    plan = json.loads(Path(plan_path).read_text(encoding='utf-8'))
    log = Log(plan['app_root'])
    write_state(plan_path, 'started', from_version=plan.get('from'), to=plan['to'])
    log(f"update {plan.get('from')} -> {plan['to']}: replace {len(plan['replace'])}, "
        f"delete {len(plan['delete'])}, waiting for pid {plan['pid']}")
    if not wait_for_exit(plan['pid'], WAIT_EXIT_SECONDS):
        log(f"pid {plan['pid']} still running after {WAIT_EXIT_SECONDS}s, update not applied")
        write_state(plan_path, 'abandoned', from_version=plan.get('from'), to=plan['to'],
                    reason=f'主程序 {WAIT_EXIT_SECONDS} 秒内没有退出')
        return 1
    try:
        updated = apply(plan, log)
    except Exception:
        log(f'apply crashed:\n{traceback.format_exc()}')
        updated = False
    if updated:
        shutil.rmtree(plan['files_dir'], ignore_errors=True)
        log(f"updated to {plan['to']}")
        write_state(plan_path, 'applied', from_version=plan.get('from'), to=plan['to'])
    else:
        write_state(plan_path, 'rolled_back', from_version=plan.get('from'), to=plan['to'],
                    reason='换文件失败，已回滚到原版本')
    restart(plan, log)
    return 0 if updated else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
