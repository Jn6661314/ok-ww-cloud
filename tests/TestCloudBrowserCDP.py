# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


"""Tests for cloud_browser compatibility with ok-script 3.0.27 CDP capture.

CDP's Page has no reload()/storage_state() and goto() takes no wait_until.
These tests use mocks only; no live browser is needed.
"""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from src import cloud_browser as cb


def run(coro):
    return asyncio.run(coro)


class FakeCDPSession:
    def __init__(self, cookies):
        self._cookies = cookies

    async def send(self, method, params=None):
        if method == 'Network.getAllCookies':
            return {'cookies': self._cookies}
        return {}


class FakeCDPPage:
    """Mimics browser_cdp.Page: url, goto(url, timeout), evaluate; no reload()."""

    def __init__(self, cookies=None, origins=None):
        self.url = 'https://mc.kurogames.com/cloud/'
        self.goto_calls = []
        self._session = FakeCDPSession(cookies or [])
        self._origins = origins or []

    async def goto(self, url, timeout=30000):
        self.goto_calls.append((url, timeout))

    async def evaluate(self, expression, arg=None):
        return self._origins


class FakePlaywrightPage:
    """Mimics Playwright Page: has reload() and goto(wait_until=...)."""

    def __init__(self):
        self.goto_calls = []

    def reload(self):
        return asyncio.sleep(0)

    async def goto(self, url, wait_until=None, timeout=30000):
        self.goto_calls.append((url, wait_until, timeout))


class TestCDPDetection(unittest.TestCase):

    def test_cdp_context_detected_by_missing_storage_state(self):
        context = MagicMock(spec=[])  # no storage_state attribute
        self.assertTrue(cb._is_cdp_context(context))

    def test_playwright_context_detected(self):
        context = MagicMock()
        context.storage_state = MagicMock()
        self.assertFalse(cb._is_cdp_context(context))


class TestReloadCompat(unittest.TestCase):

    def test_cdp_reload_navigates_to_current_url(self):
        page = FakeCDPPage()
        capture = MagicMock()
        capture.page = page
        self.assertTrue(run(cb._reload_async(capture)))
        self.assertEqual(page.goto_calls, [(page.url, 30000)])

    def test_playwright_reload_uses_reload(self):
        page = FakePlaywrightPage()
        capture = MagicMock()
        capture.page = page
        self.assertTrue(run(cb._reload_async(capture)))
        self.assertEqual(page.goto_calls, [])


class TestRestartCompat(unittest.TestCase):

    def test_cdp_restart_goto_has_no_wait_until(self):
        page = FakeCDPPage()
        capture = MagicMock()
        capture.page = page
        capture.config = {'url': 'https://mc.kurogames.com/cloud/#/'}
        self.assertTrue(run(cb._restart_async(capture)))
        self.assertEqual(len(page.goto_calls), 1)
        self.assertEqual(page.goto_calls[0][0], capture.config['url'])


class TestStorageStateCDP(unittest.TestCase):

    def test_cdp_saves_playwright_compatible_json(self):
        cookies = [{
            'name': 'sid', 'value': 'abc', 'domain': '.kurogames.com', 'path': '/',
            'expires': -1, 'httpOnly': True, 'secure': True, 'sameSite': 'Lax',
        }]
        page = FakeCDPPage(cookies=cookies, origins=[{'origin': 'https://x', 'localStorage': []}])
        capture = MagicMock()
        capture.browser = MagicMock(spec=[])  # CDP: no storage_state
        capture.page = page
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'state.json'
            self.assertTrue(run(cb._save_async(capture, path)))
            data = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(len(data['cookies']), 1)
        self.assertEqual(data['cookies'][0]['name'], 'sid')
        self.assertTrue(data['cookies'][0]['httpOnly'])
        self.assertEqual(data['cookies'][0]['sameSite'], 'Lax')
        self.assertEqual(len(data['origins']), 1)


if __name__ == '__main__':
    unittest.main()
