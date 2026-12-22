# -*- coding: utf-8 -*-
"""页面级生命周期测试：云游戏光标隐藏 / 还原脚本在真实 headless 浏览器里的行为。

对应上游 PR #1947 审阅意见：切回本机或关闭隐藏选项后，先等观察器回调执行，
再修改页面、刷新页面，确认光标仍然可见：

  - 还原时 MutationObserver 已断开（移除样式节点本身就是一次 childList 变更，
    不断开会被回调立刻把样式加回来）；
  - 保留在 window 上的就绪 / 指针锁监听器已摘除；
  - 禁用标记写进 localStorage，跨刷新 / 后续导航保留；上下文 init 脚本
    仍会在下次导航运行，但读到禁用标记就直接退出；
  - DOM 变更后、刷新后光标都保持可见；再次显式开启时先清禁用标记再重装。

Playwright / 浏览器不在测试依赖里：环境装不上时整个模块跳过。
"""
import importlib.util
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = os.environ.get('OKWW_WORK', r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
os.chdir(WORK)
sys.path.insert(0, str(WORK))

PLAYWRIGHT_SPEC = importlib.util.find_spec('playwright')
HAS_PLAYWRIGHT = PLAYWRIGHT_SPEC is not None

PAGE_HTML = '''<!doctype html><html><head><title>cursor lifecycle</title></head>
<body><div id="game"></div></body></html>'''


def _load_browser():
    spec = importlib.util.spec_from_file_location(
        '_cloud_cursor_lifecycle_bc_test', ROOT / 'ok' / 'device' / 'capture_methods' / 'browser.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bc = _load_browser() if HAS_PLAYWRIGHT else None


class _BlankHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGE_HTML.encode('utf-8')
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@unittest.skipUnless(HAS_PLAYWRIGHT, 'playwright is not installed')
class CloudCursorPageLifecycleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), _BlankHandler)
        cls.server.daemon_threads = True
        cls.server_thread = threading.Thread(target=cls.server.serve_forever,
                                             daemon=True)
        cls.server_thread.start()
        cls.base_url = 'http://127.0.0.1:%d/' % cls.server.server_address[1]

        from playwright.sync_api import sync_playwright
        cls.pw = sync_playwright().start()

        cls.browser = None
        last_exc = None
        for channel in ('msedge', 'chrome', None):
            try:
                kwargs = {'headless': True}
                if channel:
                    kwargs['channel'] = channel
                cls.browser = cls.pw.chromium.launch(**kwargs)
                break
            except Exception as exc:  # noqa: BLE001 - try the next channel
                last_exc = exc
        if cls.browser is None:
            cls.pw.stop()
            cls.server.shutdown()
            raise unittest.SkipTest('no browser could be launched: %s' % last_exc)

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, 'browser', None) is not None:
            cls.browser.close()
        if getattr(cls, 'pw', None) is not None:
            cls.pw.stop()
        if getattr(cls, 'server', None) is not None:
            cls.server.shutdown()
            cls.server.server_close()

    def setUp(self):
        self.context = self.browser.new_context()
        self.page = self.context.new_page()

    def tearDown(self):
        self.context.close()

    def _cursor(self, selector):
        return self.page.eval_on_selector(
            selector, 'el => getComputedStyle(el).cursor')

    def test_revert_stays_visible_after_dom_mutation_and_reload(self):
        # 上下文注册一次隐藏脚本（与生产一致），每次导航 / 刷新都会运行。
        self.context.add_init_script(
            script='(%s)()' % bc.HIDE_CURSOR_JS)
        self.page.goto(self.base_url)
        self.page.wait_for_load_state('load')

        # 隐藏已生效：样式节点在，视口节点 cursor:none。
        self.assertTrue(
            self.page.evaluate(
                "!!document.getElementById('__okHideCursorStyle')"))
        self.assertEqual('none', self._cursor('html'))
        self.assertEqual('none', self._cursor('body'))

        # 切回本机设备：执行还原脚本。
        self.page.evaluate(bc.REMOVE_CURSOR_JS)
        # 让排队的观察器回调先 flush，再做断言。
        self.page.wait_for_timeout(60)

        # 观察器与监听器已摘除，守卫已清，样式节点已删，body 光标还原。
        self.assertIsNone(
            self.page.evaluate('window.__okHideCursorObserver'))
        self.assertIsNone(
            self.page.evaluate('window.__okHideCursorHandlers'))
        self.assertFalse(
            self.page.evaluate(
                "!!document.getElementById('__okHideCursorStyle')"))
        self.assertEqual('', self.page.evaluate(
            "document.body ? document.body.style.cursor : ''"))
        self.assertEqual(
            '1', self.page.evaluate(
                "localStorage.getItem('__okHideCursorDisabled')"))

        # 改页面（游戏 UI 重建节点）：仍连着的观察器会触发 install() 把样式加回来，
        # 这里不得发生。
        self.page.evaluate(
            "const d = document.createElement('div'); d.id = 'rebuild';"
            " document.body.appendChild(d);")
        self.page.wait_for_timeout(80)
        self.assertFalse(
            self.page.evaluate(
                "!!document.getElementById('__okHideCursorStyle')"))
        self.assertNotEqual('none', self._cursor('html'))
        self.assertNotEqual('none', self._cursor('body'))

        # 刷新：上下文 init 脚本在 document-start 再跑一次，持久化禁用标记必须
        # 让它直接退出；刷新后光标仍可见。
        self.page.reload()
        self.page.wait_for_load_state('load')
        self.assertFalse(
            self.page.evaluate(
                "!!document.getElementById('__okHideCursorStyle')"))
        self.assertNotEqual('none', self._cursor('html'))
        self.assertNotEqual('none', self._cursor('body'))

    def test_reapply_reinstalls_hide_and_clears_disabled_flag(self):
        self.context.add_init_script(
            script='(%s)()' % bc.HIDE_CURSOR_JS)
        self.page.goto(self.base_url)
        self.page.wait_for_load_state('load')

        self.page.evaluate(bc.REMOVE_CURSOR_JS)
        self.page.wait_for_timeout(60)

        # 再次选择浏览器设备：显式开启路径先清禁用标记，再装隐藏脚本。
        self.page.evaluate(bc.CLEAR_DISABLED_JS)
        self.page.evaluate(bc.HIDE_CURSOR_JS)
        self.page.wait_for_timeout(60)
        self.assertTrue(
            self.page.evaluate(
                "!!document.getElementById('__okHideCursorStyle')"))
        self.assertEqual('none', self._cursor('html'))
        self.assertIsNone(
            self.page.evaluate(
                "localStorage.getItem('__okHideCursorDisabled')"))


if __name__ == '__main__':
    unittest.main()
