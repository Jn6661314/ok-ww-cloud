"""一键重启当前 ok-ww 实例（保留原启动入口与提权状态）。

用在「减特征设置」这类**进程级**开关上：影子运行时、PEB 身份层、总开关这类改动
装上后没法在运行中干净还原，只能重启一次。

重启命令用 ``sys.orig_argv`` 重建, 所以：
* 从影子宿主启动的, 重启后仍然走影子链路(不会退回普通 python.exe);
* 从普通入口启动的, 重启后仍然走普通入口。

提权: 影子链路注入输入需要管理员权限, 重启子进程要带上 ``runas``(ShellExecuteW),
否则重启后会退化成非管理员, 输入注入失效。
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
import time

from ok import Logger

logger = Logger.get_logger(__name__)

# 等主进程退出后多久拉起新进程(秒)
WAIT_EXIT_SECONDS = 20.0
POLL_INTERVAL = 0.2


def _is_admin() -> bool:
    if os.name != 'nt':
        return True
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False


def _original_command():
    """重建本次启动的命令行。

    ``sys.orig_argv`` 是解释器看到的真实 argv(不含解释器自身时由我们补上);
    影子宿主下它是 ``[AppService.exe, startup.py]``, 原样重建即可保持影子链路。
    """
    argv = list(getattr(sys, 'orig_argv', None) or [])
    if not argv:
        argv = [sys.executable] + list(sys.argv)
    executable = argv[0]
    args = argv[1:]
    # sys.executable 可能已被 stealthfw 改成影子 exe, 但 argv[0] 才是真实入口。
    if not os.path.isfile(executable):
        executable = sys.executable
    return executable, args


def _spawn_elevated(executable: str, args: list[str], cwd: str) -> bool:
    """用 ShellExecuteW(runas) 拉起, 保证管理员权限。"""
    if os.name != 'nt':
        try:
            subprocess.Popen([executable] + args, cwd=cwd, close_fds=True)
            return True
        except OSError:
            return False
    params = subprocess.list2cmdline(args) if args else ''
    try:
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, 'runas', executable, params, cwd, 1)
        # ShellExecuteW 返回 >32 表示成功
        return int(rc) > 32
    except Exception as error:
        logger.warning(f'restart elevated launch failed: {error}')
        try:
            subprocess.Popen([executable] + args, cwd=cwd, close_fds=True)
            return True
        except OSError:
            return False


def _spawn_plain(executable: str, args: list[str], cwd: str) -> bool:
    try:
        flags = 0x00000008 | 0x00000200 | 0x01000000  # DETACHED|NEW_GROUP|BREAKAWAY_FROM_JOB
        try:
            subprocess.Popen([executable] + args, cwd=cwd, close_fds=True,
                             creationflags=flags)
        except OSError:
            flags &= ~0x01000000
            subprocess.Popen([executable] + args, cwd=cwd, close_fds=True,
                             creationflags=flags)
        return True
    except OSError as error:
        logger.warning(f'restart launch failed: {error}')
        return False


def restart_after_exit(timeout: float = WAIT_EXIT_SECONDS, dry_run: bool = False) -> bool:
    """在当前进程退出后拉起新实例。返回是否成功安排。

    立即返回 True 表示已安排; 真正的拉起发生在本进程退出之后(由下面的线程完成)。

    ``dry_run=True`` 只做参数准备与线程安排, **不真正拉起进程** —— 测试必须用这个,
    否则测试进程会互相重启成无限循环。
    """
    executable, args = _original_command()
    cwd = os.getcwd()
    pid = os.getpid()
    need_admin = _is_admin()

    if dry_run:
        logger.info(f'restart dry-run: would launch {executable} {args} (admin={need_admin})')
        return True

    def worker():
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                import psutil
                if not psutil.pid_exists(pid):
                    break
            except Exception:
                break
            time.sleep(POLL_INTERVAL)
        time.sleep(0.5)
        if need_admin:
            ok = _spawn_elevated(executable, args, cwd)
        else:
            ok = _spawn_plain(executable, args, cwd)
        logger.info(f'restart launched: {executable} {args} ok={ok}')

    thread = threading.Thread(target=worker, daemon=True, name='okww-restart')
    thread.start()
    return True


def request_restart(window=None, message: str = '正在重启以使新的防封设置生效…',
                    dry_run: bool = False):
    """请求重启：起线程等待本进程退出, 然后退出应用。

    window 给了就顺手关掉(退出流程由框架处理)。
    ``dry_run=True`` 只准备, 不退出进程 —— 测试用。
    """
    from ok.ui.qt.kit.feedback import show_toast

    logger.info('restart requested by user')
    if window is not None:
        try:
            show_toast(window, message, title='即将重启')
        except Exception:
            pass
    if dry_run:
        return True
    restart_after_exit()

    def quit_later():
        import time
        time.sleep(1.0)
        try:
            from PySide6.QtWidgets import QApplication
            app = QApplication.instance()
            if app is not None:
                app.quit()
        except Exception:
            pass
        os._exit(0)

    threading.Thread(target=quit_later, daemon=True, name='okww-restart-quit').start()
    return True
