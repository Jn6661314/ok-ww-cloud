# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


"""disable() 必须还原 configure() 对 config 的注入。

云游戏/手机投屏场景下, 设备模式要到 Globals 里才确定, 而 configure() 在更早的
stealth_main.py 里已经把 config 的 interaction / capture_method / gui_title /
analytics 改成了伪装值。如果 disable() 不还原, 会留下"patch 卸了但 config 还是
伪装的"半装状态 —— StealthPostMessage 输入后端继续生效, 会干扰浏览器/云游戏
输入与云鸣潮登录态。
"""
import unittest

from ok import Logger

logger = Logger.get_logger(__name__)


class ConfigRestoreTest(unittest.TestCase):
    """configure 注入 -> disable 还原。"""

    def setUp(self):
        import stealthfw
        self.sfw = stealthfw
        self._saved = (stealthfw._state.installed, stealthfw._state.enabled,
                       list(getattr(stealthfw._state, '_config_restore', []) or []))
        stealthfw._state.installed = True
        stealthfw._state.enabled = True
        stealthfw._state._config_restore = []

    def tearDown(self):
        (self.sfw._state.installed, self.sfw._state.enabled,
         self.sfw._state._config_restore) = self._saved

    @staticmethod
    def _sample_config():
        return {
            'windows': {
                'interaction': ['PostMessage', 'Pynput'],
                'capture_method': ['WGC', 'BitBlt_RenderFull'],
            },
            'gui_title': 'OK-WW',
            'analytics': {'enabled': True},
        }

    def test_disable_restores_input_backend(self):
        from stealthfw import configure, disable
        config = self._sample_config()
        original = list(config['windows']['interaction'])
        configure(config)
        self.assertNotEqual(config['windows']['interaction'], original)
        disable('unit test: cloud')
        self.assertEqual(config['windows']['interaction'], original)

    def test_disable_restores_analytics(self):
        from stealthfw import configure, disable
        config = self._sample_config()
        original = dict(config['analytics'])
        configure(config)
        self.assertIsNone(config['analytics'])
        disable('unit test: cloud')
        self.assertEqual(config['analytics'], original)

    def test_disable_restores_capture_method(self):
        from stealthfw import configure, disable
        config = self._sample_config()
        original = list(config['windows']['capture_method'])
        configure(config)
        disable('unit test: cloud')
        self.assertEqual(config['windows']['capture_method'], original)

    def test_disable_restores_gui_title(self):
        """即使 configure 没改标题(没装 naming), disable 也不该破坏原值。"""
        from stealthfw import configure, disable
        config = self._sample_config()
        original = config['gui_title']
        configure(config)
        disable('unit test: cloud')
        self.assertEqual(config['gui_title'], original)

    def test_disable_clears_restore_list(self):
        from stealthfw import configure, disable
        config = self._sample_config()
        configure(config)
        self.assertTrue(getattr(self.sfw._state, '_config_restore', []))
        disable('unit test: cloud')
        self.assertFalse(getattr(self.sfw._state, '_config_restore', []))

    def test_disable_twice_is_safe(self):
        from stealthfw import configure, disable
        config = self._sample_config()
        configure(config)
        disable('unit test: cloud')
        self.assertFalse(disable('unit test: cloud again'))


if __name__ == '__main__':
    import unittest
    unittest.main()
