"""「减特征设置」热切换与一键重启的回归测试。

背景
----
``process_hook`` / ``artifacts`` 两层是运行时属性替换, 装上后能干净还原, 所以
改完开关可以立即热切换, 不用重启 ok-ww。``shadow_runtime`` 改的是 PEB 命令行/
环境块/模块链表/线程名——进程级, 装上后没法还原, 只能重启生效。

``src/restart_helper.py`` 负责一键重启: 用 ``sys.orig_argv`` 重建启动命令,
所以从影子宿主启动的实例重启后仍然走影子链路(不会退回普通 python.exe)。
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
        """影子运行时是进程级, 只能重启生效 -> 必须出现在 deferred 里。"""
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


class RestartHelperTest(unittest.TestCase):
    """一键重启: 命令重建必须保留原启动入口。"""

    def test_original_command_is_not_empty(self):
        from src import restart_helper
        executable, args = restart_helper._original_command()
        self.assertTrue(executable)
        self.assertTrue(os.path.isfile(executable), f'重启目标不存在: {executable}')

    def test_original_command_uses_orig_argv(self):
        """影子宿主下 orig_argv[0] 是影子 exe, 重建后必须仍是它。"""
        from src import restart_helper
        argv = list(getattr(sys, 'orig_argv', None) or [])
        if not argv:
            self.skipTest('当前解释器没有 orig_argv')
        executable, args = restart_helper._original_command()
        self.assertEqual(os.path.normcase(executable), os.path.normcase(argv[0]))
        self.assertEqual(args, argv[1:])

    def test_restart_after_exit_dry_run(self):
        """dry_run 必须只准备参数, 不真的拉起进程(否则测试会互相重启)。"""
        from src import restart_helper
        self.assertTrue(restart_helper.restart_after_exit(timeout=0.1, dry_run=True))


if __name__ == '__main__':
    unittest.main()
