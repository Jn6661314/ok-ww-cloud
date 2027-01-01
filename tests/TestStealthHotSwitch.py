"""「减特征设置」热切换的回归测试。

背景
----
``process_hook`` / ``artifacts`` 两层是运行时属性替换, 装上后能干净还原, 所以
改完开关可以立即热切换, 不用重启 ok-ww。``shadow_runtime`` 改的是 PEB 命令行/
环境块/模块链表/线程名——进程级, 装上后没法还原, 只能手动退出并重启生效。
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

WORK = os.environ.get('OKWW_WORK', r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
os.chdir(WORK)
sys.path.insert(0, WORK)


def _owner(obj):
    if obj is None:
        return 'absent'
    if getattr(obj, '_sfw', False):
        return 'stealthfw'
    if getattr(obj, '_stealth_lite', False):
        return 'stealth_lite'
    return 'original'


class HotSwitchTest(unittest.TestCase):
    """热切换: 装上 -> 卸掉 -> 再装上, 不用重启。"""

    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix='okww_hot_')
        self._appdata_backup = os.environ.get('APPDATA')
        os.environ['APPDATA'] = self._tmp
        self.addCleanup(self._restore)

        from src import stealth_lite
        self.stealth_lite = stealth_lite
        stealth_lite.uninstall()
        stealth_lite._state['enabled'] = False
        stealth_lite._state['layers'] = {}

    def _restore(self):
        try:
            self.stealth_lite.uninstall()
        except Exception:
            pass
        if self._appdata_backup is None:
            os.environ.pop('APPDATA', None)
        else:
            os.environ['APPDATA'] = self._appdata_backup
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _write_config(self, **kwargs):
        path = Path(self._tmp) / 'ok-ww-custom' / 'stealth_lite.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        base = {'enable': True, 'only_pc_exe': False, 'shadow_runtime': True,
                'process_hook': True, 'artifacts': True,
                'scrub_shell_history': False, '_legacy': False}
        base.update(kwargs)
        path.write_text(json.dumps(base), encoding='utf-8')

    def _probe(self):
        from ok.util import window as ok_window
        return _owner(getattr(ok_window, 'get_exe_by_hwnd', None))

    def test_hot_switch_installs_layers(self):
        self._write_config()
        result = self.stealth_lite.apply_now()
        self.assertIn('process_hook', result['applied'])
        self.assertIn('artifacts', result['applied'])
        self.assertEqual(self._probe(), 'stealth_lite')

    def test_hot_switch_defers_shadow_runtime(self):
        """影子运行时是进程级, 只能手动重启生效 -> 必须出现在 deferred 里。"""
        self._write_config()
        result = self.stealth_lite.apply_now()
        self.assertIn('shadow_runtime', result['deferred'])

    def test_hot_switch_uninstalls_when_disabled(self):
        self._write_config()
        self.stealth_lite.apply_now()
        self.assertEqual(self._probe(), 'stealth_lite')
        self._write_config(enable=False)
        self.stealth_lite.apply_now()
        self.assertEqual(self._probe(), 'original')
        self.assertFalse(self.stealth_lite.status().get('layers'))

    def test_hot_switch_round_trip(self):
        """装上 -> 卸掉 -> 再装上, 每次都干净。"""
        self._write_config()
        self.stealth_lite.apply_now()
        self.assertEqual(self._probe(), 'stealth_lite')
        self._write_config(enable=False)
        self.stealth_lite.apply_now()
        self.assertEqual(self._probe(), 'original')
        self._write_config()
        self.stealth_lite.apply_now()
        self.assertEqual(self._probe(), 'stealth_lite')

    def test_apply_now_yields_to_stealthfw(self):
        """stealthfw 已接管时, 热切换让路, 不重复安装。"""
        import stealthfw
        self._write_config()
        stealthfw._state.installed = True
        stealthfw._state.enabled = True
        try:
            result = self.stealth_lite.apply_now()
            self.assertTrue(result['stealthfw'])
            self.assertEqual(result['applied'], [])
        finally:
            stealthfw._state.installed = False
            stealthfw._state.enabled = False


if __name__ == '__main__':
    unittest.main()
