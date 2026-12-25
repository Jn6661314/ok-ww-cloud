"""Per-account browser profiles for 云鸣潮 (cloud Wuthering Waves).

ok-script launches the browser with one fixed persistent profile
(``cache/playwright``), so every account shares the same cookie jar and two
accounts cannot stay logged in at the same time.

This module keeps one complete Chromium profile per account under
``data/cloud_profiles/<account>/`` and swaps the whole directory in and out of
``cache/playwright`` while the browser is closed.  Nothing in ok-script has to
change: the framework keeps using ``cache/playwright`` and simply finds the
other account's cookies there.

The module only uses the standard library plus the framework's capture classes,
so it can also be imported from ``config.py`` before the GUI is up.
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

CONFIG_FOLDER = Path('configs')
DATA_FOLDER = Path('data')
STATE_FILE = CONFIG_FOLDER / 'cloud_browser.json'
# The directory ok-script hardcodes for the browser's persistent profile.
LIVE_PROFILE = Path('cache') / 'playwright'
# Marker inside the live profile telling which account it currently belongs to.
MARKER_NAME = '.okww_account'
DEFAULT_ACCOUNT = 'default'

# 重启浏览器是"关掉旧实例 → 换 profile → 起新实例"的三步串行操作, 两个线程同时进来
# 会互相关掉对方刚建好的实例(任务线程在恢复, 另一个线程在切账号), 表现就是双方都卡在
# 等一个永远起不来的页面。这里串行化, 并给自己设上限: 拿不到锁就立刻放弃, 绝不排队。
RESTART_LOCK_TIMEOUT = 60
# 关浏览器后等进程真正退出(释放 profile 目录)的时间; 超时则强杀, 不再无限等。
BROWSER_EXIT_TIMEOUT = 15
_RESTART_LOCK = threading.Lock()


def kill_stale_browsers(wait: float = 3.0) -> int:
    """强杀仍占着本应用浏览器 profile 的浏览器进程, 返回数量。

    页面冻结时优雅关闭永远等不到进程退出(见 BrowserCaptureMethod.close), 这里给出
    重启链路的硬兜底: 进程被杀 → profile 目录解锁 → 新实例能起来。
    """
    try:
        from ok.device.capture_methods.browser import kill_profile_browsers
    except Exception as error:  # pragma: no cover - depends on live runtime
        print(f'cloud_browser: cannot import browser capture helpers: {error}', file=sys.stderr)
        return 0
    return kill_profile_browsers(None, wait=wait)


def profile_browser_pids() -> list[int]:
    try:
        from ok.device.capture_methods.browser import profile_browser_pids as pids
    except Exception:  # pragma: no cover
        return []
    try:
        return pids()
    except Exception:  # pragma: no cover
        return []


def wait_browser_exit(timeout: float = BROWSER_EXIT_TIMEOUT) -> bool:
    """等浏览器进程退出; 返回 True 表示确实退干净了。"""
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        if not profile_browser_pids():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.3)

_SAFE_RE = re.compile(r'[^A-Za-z0-9._-]+')


def safe_account_name(account_key: str) -> str:
    """Turn an account id into a portable, collision-free folder name."""
    key = str(account_key).strip()
    base = _SAFE_RE.sub('_', key).strip('._')[:60] or 'account'
    digest = hashlib.sha256(key.encode('utf-8')).hexdigest()[:8]
    return f'{base}-{digest}'


def profiles_root() -> Path:
    return DATA_FOLDER / 'cloud_profiles'


def profile_dir(account_key: str | None) -> Path:
    return profiles_root() / (safe_account_name(account_key) if account_key else DEFAULT_ACCOUNT)


def storage_state_path(account_key: str | None) -> Path:
    return profile_dir(account_key) / 'storage_state.json'


def _read_state() -> dict:
    try:
        with STATE_FILE.open(encoding='utf-8') as stream:
            state = json.load(stream)
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def get_active_account() -> str | None:
    account = _read_state().get('active_account')
    return str(account) if account else None


def set_active_account(account_key: str | None) -> Path:
    """Remember which account's profile the cloud device should start with."""
    target = profile_dir(account_key)
    target.mkdir(parents=True, exist_ok=True)
    state = _read_state()
    state['active_account'] = account_key or None
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=STATE_FILE.parent,
                                         prefix='.cloud_browser-', suffix='.tmp',
                                         delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(state, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, STATE_FILE)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
    return target


def list_profiles() -> list[str]:
    root = profiles_root()
    if not root.exists():
        return []
    return sorted(path.name for path in root.iterdir() if path.is_dir())


# --- profile directory swapping ------------------------------------------------

def _read_marker(profile: Path) -> str | None:
    try:
        with (profile / MARKER_NAME).open(encoding='utf-8') as stream:
            account = json.load(stream).get('account')
        return str(account) if account else None
    except (OSError, ValueError, AttributeError):
        return None


def _write_marker(profile: Path, account_key: str | None) -> None:
    try:
        profile.mkdir(parents=True, exist_ok=True)
        with (profile / MARKER_NAME).open('w', encoding='utf-8') as stream:
            json.dump({'account': account_key or DEFAULT_ACCOUNT}, stream)
    except OSError as error:  # pragma: no cover - filesystem only
        print(f'cloud_browser: failed to write profile marker: {error}', file=sys.stderr)


_REPLACE_RETRIES = 8
_REPLACE_DELAY = 0.4


def _replace_dir(source: Path, target: Path) -> None:
    """Move ``source`` onto ``target``, replacing it.

    Chromium keeps profile files locked for a while after ``close()`` returns.
    Never delete a locked target to work around that: the old behaviour wiped
    whatever it could and left a half-written profile behind, which is another
    way a browser restart appeared to "lose" the account.  Retry the rename,
    roll back if the old profile was already moved aside, and fail loudly if
    the profile cannot be swapped safely.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    retired = target.with_name(target.name + '.retired')
    last_error: OSError | None = None
    for attempt in range(_REPLACE_RETRIES):
        try:
            if retired.exists():
                shutil.rmtree(retired)
            if target.exists():
                os.replace(target, retired)
            os.replace(source, target)
        except OSError as error:
            last_error = error
            # If the old profile was moved aside but the new one could not be
            # moved in, put it back instead of leaving it under .retired.
            if retired.exists() and not target.exists():
                try:
                    os.replace(retired, target)
                except OSError:  # pragma: no cover - still locked
                    pass
            if error.errno == errno.EXDEV:
                break
            if attempt + 1 < _REPLACE_RETRIES:
                time.sleep(_REPLACE_DELAY)
                continue
        else:
            if retired.exists():
                shutil.rmtree(retired, ignore_errors=True)
            return

    if last_error is not None and last_error.errno == errno.EXDEV:
        # 跨盘符: 上面失败时已经把旧 profile 还原回 target 了, 而 copytree 不能写进
        # 已存在的目录(否则必然 FileExistsError)。所以先把它再挪开(同盘符重命名),
        # 复制失败就把旧 profile 放回去, 不留写一半的目录。
        if retired.exists():
            shutil.rmtree(retired, ignore_errors=True)
        if target.exists():
            os.replace(target, retired)
        try:
            shutil.copytree(source, target)
        except OSError:
            if retired.exists() and not target.exists():
                try:
                    os.replace(retired, target)
                except OSError:  # pragma: no cover - still locked
                    pass
            raise
        if retired.exists():
            shutil.rmtree(retired, ignore_errors=True)
        shutil.rmtree(source, ignore_errors=True)
        return

    raise RuntimeError(
        f'cloud_browser: cannot swap browser profile {source} -> {target}: {last_error}'
    ) from last_error


def live_profile_account() -> str | None:
    """Which account the browser profile at ``cache/playwright`` belongs to."""
    return _read_marker(LIVE_PROFILE)


def profile_matches(account_key: str | None) -> bool:
    """True when ``cache/playwright`` already holds ``account_key``'s login state."""
    return bool(account_key) and LIVE_PROFILE.is_dir() and live_profile_account() == account_key


def resolve_account(account_key: str | None = None) -> str | None:
    """Which account owns the login state we are about to use.

    Error recovery/restart paths call ``restart_browser`` without an explicit
    account.  Guessing ``default`` there swaps in an unrelated (often empty)
    profile and logs the user out.  The marker inside the live profile is the
    authority on which cookies are actually loaded; ``cloud_browser.json`` is
    the fallback when the marker has not been written yet.
    """
    if account_key:
        return str(account_key)
    return live_profile_account() or get_active_account()


def prepare_live_profile(account_key: str | None) -> bool:
    """Make the live profile directory belong to ``account_key``.

    Must only be called while the browser is closed: Windows locks the files of
    a running Chromium profile.  Returns True when the directory already held
    that account (nothing was swapped).
    """
    account_key = account_key or DEFAULT_ACCOUNT
    if profile_matches(account_key):
        set_active_account(account_key)
        return True

    if LIVE_PROFILE.exists():
        # Whoever is logged in right now keeps the session they just used.
        _replace_dir(LIVE_PROFILE, profile_dir(live_profile_account() or DEFAULT_ACCOUNT))

    saved = profile_dir(account_key)
    if saved.exists():
        _replace_dir(saved, LIVE_PROFILE)
    else:
        LIVE_PROFILE.mkdir(parents=True, exist_ok=True)
    _write_marker(LIVE_PROFILE, account_key)
    set_active_account(account_key)
    return False


def adopt_live_profile(account_key: str | None) -> bool:
    """Claim the profile already open in the browser for ``account_key``.

    Used on the first run after upgrading: the browser is logged in but no
    per-account profile exists yet, so the live directory becomes that account's
    profile instead of being replaced by an empty one (which would log the user
    out for no reason).
    """
    if not account_key or not LIVE_PROFILE.is_dir() or live_profile_account():
        return False
    _write_marker(LIVE_PROFILE, account_key)
    set_active_account(account_key)
    return True


def migrate_legacy_profile(account_key: str | None = None) -> Path:
    """Move an existing ``cache/playwright`` profile into an account folder.

    Used once when upgrading an installation that was already logged in but has
    no per-account profiles yet.
    """
    target = profile_dir(account_key)
    if LIVE_PROFILE.exists() and not profile_matches(account_key):
        _replace_dir(LIVE_PROFILE, target)
        _write_marker(target, account_key)
    else:
        target.mkdir(parents=True, exist_ok=True)
        _write_marker(target, account_key)
    return target


# --- live browser helpers ------------------------------------------------------

def get_browser_capture(task=None):
    """Return the running BrowserCaptureMethod, or None in PC-client mode."""
    executor = getattr(task, 'executor', None)
    manager = getattr(executor, 'device_manager', None)
    capture = getattr(manager, 'capture_method', None)
    if capture is None:
        return None
    if capture.__class__.__name__ != 'BrowserCaptureMethod':
        return None
    return capture


def _run(capture, coroutine):
    """Run a coroutine on Playwright's private event loop and return its result."""
    runner = getattr(capture, 'run_in_loop', None)
    if runner is None:
        return None
    return runner(coroutine)


def _is_cdp_context(context) -> bool:
    """ok-script 3.0.27+ drives the browser over CDP instead of Playwright."""
    return context is not None and not hasattr(context, 'storage_state')


async def _save_cdp_state(page, path: Path) -> None:
    """Build a Playwright-compatible storage_state from CDP (no storage_state() API)."""
    state = {'cookies': [], 'origins': []}
    session = getattr(page, '_session', None)
    if session is not None and hasattr(session, 'send'):
        try:
            raw = await session.send('Network.getAllCookies')
            for c in raw.get('cookies', []):
                # CDP uses sameParty/sourcePort where Playwright uses sameSite (title case).
                same_site = c.get('sameSite', '')
                state['cookies'].append({
                    'name': c.get('name', ''),
                    'value': c.get('value', ''),
                    'domain': c.get('domain', ''),
                    'path': c.get('path', '/'),
                    'expires': c.get('expires', -1),
                    'httpOnly': bool(c.get('httpOnly', False)),
                    'secure': bool(c.get('secure', False)),
                    'sameSite': same_site[:1].upper() + same_site[1:] if same_site else 'Lax',
                })
        except Exception as error:  # pragma: no cover - depends on live browser
            print(f'cloud_browser: CDP cookies read failed: {error}', file=sys.stderr)
    try:
        origins = await page.evaluate("""() => {
            const out = [];
            try {
                out.push({origin: location.origin,
                          localStorage: Object.keys(localStorage).map(k => ({name: k, value: localStorage.getItem(k)}))});
            } catch (e) {}
            return out;
        }""")
        state['origins'] = origins or []
    except Exception:  # pragma: no cover - depends on live browser
        pass
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')


async def _save_async(capture, path: Path) -> bool:
    context = getattr(capture, 'browser', None)
    if context is None:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if _is_cdp_context(context):
            page = getattr(capture, 'page', None)
            if page is None:
                return False
            await _save_cdp_state(page, path)
        else:
            await context.storage_state(path=str(path))
        return path.exists()
    except Exception as error:  # pragma: no cover - depends on live browser
        print(f'cloud_browser: failed to save storage state: {error}', file=sys.stderr)
        return False


async def _reload_async(capture) -> bool:
    page = getattr(capture, 'page', None)
    if page is None:
        return False
    if hasattr(page, 'reload'):
        await page.reload()
    else:
        # CDP Page has no reload(); navigate to the current URL instead.
        await page.goto(page.url, timeout=30000)
    return True


async def _restart_async(capture) -> bool:
    """Navigate back to the cloud game entry URL (harder than a plain reload)."""
    page = getattr(capture, 'page', None)
    if page is None:
        return False
    capture_config = getattr(capture, 'config', None)
    url = capture_config.get('url') if isinstance(capture_config, dict) else None
    if url:
        try:
            if hasattr(page, 'goto') and not hasattr(page, 'reload'):
                # CDP Page.goto takes no wait_until argument.
                await page.goto(url, timeout=30000)
            else:
                await page.goto(url, wait_until='domcontentloaded', timeout=30000)
            return True
        except Exception:
            pass
    if hasattr(page, 'reload'):
        await page.reload()
    else:
        await page.goto(page.url, timeout=30000)
    return True


def reload_page(task=None) -> bool:
    """Reload the cloud game page."""
    capture = get_browser_capture(task)
    if capture is None:
        return False
    return bool(_run(capture, _reload_async(capture)))


def restart_page(task=None) -> bool:
    """Restart the cloud game page by navigating to the configured entry URL."""
    capture = get_browser_capture(task)
    if capture is None:
        return False
    return bool(_run(capture, _restart_async(capture)))


def save_current(task=None, account_key: str | None = None) -> bool:
    """Write a cookies/localStorage snapshot of the live browser for an account.

    The snapshot is a portable backup: the full Chromium profile directory is
    what actually gets restored, but the JSON survives even if the profile is
    rebuilt by a browser update.
    """
    capture = get_browser_capture(task)
    if capture is None:
        return False
    # Prefer the profile that is actually open: cloud_browser.json can be
    # updated ahead of the live profile (cloud_launch --account X), and saving
    # X's cookies under that stale id would give the wrong account a snapshot.
    account = resolve_account(account_key)
    result = _run(capture, _save_async(capture, storage_state_path(account)))
    if not result:
        return False
    # The live profile now belongs to this account even if it was never marked.
    if account and LIVE_PROFILE.exists():
        _write_marker(LIVE_PROFILE, account)
        set_active_account(account)
    return True


def _close_capture(manager) -> None:
    capture = getattr(manager, 'capture_method', None)
    if capture is None:
        return
    try:
        capture.close()
    except Exception as error:  # pragma: no cover - depends on live browser
        print(f'cloud_browser: failed to close previous browser: {error}', file=sys.stderr)
    manager.capture_method = None


def restart_browser(task=None, account_key=None, save_previous=True, deadline=None) -> bool:
    """Save the current account, then launch a fresh browser for ``account_key``.

    Injecting cookies into a running page is not enough for 云鸣潮: the page
    keeps the previous account's session in memory/WebSocket, so the next
    account can silently stay logged out.  Closing the browser and starting a
    new one on that account's own profile directory is the reliable path.

    ``save_previous=False`` is used by the error-recovery path, where the old
    browser may be frozen and saving its storage state would only stall the
    restart (no account switch is happening there anyway).

    ``deadline`` 是 ``time.monotonic()`` 的绝对时刻: 调用方(恢复链路)有总时限,
    超时后它已经放弃并把界面交回用户, 这里就不该再建一个新实例去抢设备 —— 否则
    用户看到的是"明明超时了, 又莫名弹出一个浏览器"。
    """
    if not _RESTART_LOCK.acquire(timeout=RESTART_LOCK_TIMEOUT):
        print('cloud_browser: another browser restart is still running, skipping this one',
              file=sys.stderr)
        return False
    try:
        return _restart_browser_locked(task, account_key, save_previous, deadline)
    finally:
        try:
            _RESTART_LOCK.release()
        except RuntimeError:  # pragma: no cover
            pass


def _deadline_passed(deadline) -> bool:
    return deadline is not None and time.monotonic() >= deadline


def _restart_browser_locked(task, account_key, save_previous, deadline=None) -> bool:
    executor = getattr(task, 'executor', None)
    manager = getattr(executor, 'device_manager', None)
    if manager is None:
        print('cloud_browser: no device manager available, cannot restart browser', file=sys.stderr)
        return False

    # Resolve before closing the browser: error recovery calls us without an
    # account, and loading `default` there would silently log the active
    # account out.  save_current() still snapshots whichever account is live
    # right now, not the one we are switching to.
    account = resolve_account(account_key)

    if save_previous:
        save_current(task)

    _close_capture(manager)

    # 关掉之后进程可能还活着(页面冻结时 browser.close() 收不到退出), 此时 profile 目录
    # 仍被锁着, 换目录必然失败。等一小会儿, 等不到就强杀, 绝不再无限期地依赖优雅关闭。
    if not wait_browser_exit(BROWSER_EXIT_TIMEOUT):
        killed = kill_stale_browsers()
        print(f'cloud_browser: browser did not exit after close, killed {killed} process(es)',
              file=sys.stderr)
        wait_browser_exit(5)

    if _deadline_passed(deadline):
        print('cloud_browser: restart deadline already passed, skipping restart', file=sys.stderr)
        return False

    try:
        prepare_live_profile(account)
    except Exception as error:  # pragma: no cover - depends on live filesystem
        # 换目录失败通常意味着 profile 仍被占用; 不中断重启(下面仍会尝试起新实例),
        # 但要留下明确日志, 否则用户只会看到"重启没反应"。
        print(f'cloud_browser: cannot swap browser profile: {error}', file=sys.stderr)

    if _deadline_passed(deadline):
        # 到这里还没建实例: 直接收手, 把设备留给用户和恢复链的下一步。
        print('cloud_browser: restart timed out before launching, giving up', file=sys.stderr)
        return False

    try:
        from ok.device.capture import BrowserCaptureMethod
        from ok.device.interaction import BrowserInteraction
    except Exception as error:
        print(f'cloud_browser: cannot import browser classes: {error}', file=sys.stderr)
        return False

    browser_config = getattr(manager, 'browser_config', None) or {}
    capture = BrowserCaptureMethod(
        browser_config, getattr(manager, 'exit_event', None),
        global_config=getattr(manager, 'global_config', None))
    manager.capture_method = capture
    manager.interaction = BrowserInteraction(capture)
    try:
        capture.start_browser()
    except Exception as error:  # pragma: no cover - depends on live browser
        print(f'cloud_browser: failed to start browser: {error}', file=sys.stderr)
    if capture.connected():
        return True

    # 第一次没起来: 清掉残留进程再收一次尾, 让调用方(或下一轮恢复)从干净状态重试。
    killed = kill_stale_browsers()
    if killed:
        print(f'cloud_browser: killed {killed} stale browser process(es) after a failed restart',
              file=sys.stderr)
    try:
        capture.close()
    except Exception:  # pragma: no cover
        pass
    return False


def switch_account(task, account_key: str) -> bool:
    """Switch the cloud device to ``account_key`` and restart the browser."""
    if not account_key:
        return False
    return restart_browser(task, account_key=account_key)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='云鸣潮 account browser profiles')
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('list', help='List saved browser profiles')
    sub.add_parser('active', help='Show the active account')
    activate_parser = sub.add_parser('activate', help='Switch to an account')
    activate_parser.add_argument('account')
    save_parser = sub.add_parser('save', help='Save the current browser login state')
    save_parser.add_argument('account', nargs='?')
    sub.add_parser('migrate', help='Import the legacy cache/playwright profile')
    args = parser.parse_args(argv)

    if args.command == 'list':
        print('\n'.join(list_profiles()) or '(no profiles yet)')
        print(f'active: {get_active_account() or "(none)"}')
    elif args.command == 'active':
        print(get_active_account() or '(none)')
    elif args.command == 'activate':
        print(f'profile: {prepare_live_profile(args.account)}')
    elif args.command == 'save':
        if args.account:
            set_active_account(args.account)
        print('saved' if save_current(None) else 'no running cloud browser to save')
    elif args.command == 'migrate':
        print(f'profile: {migrate_legacy_profile()}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
