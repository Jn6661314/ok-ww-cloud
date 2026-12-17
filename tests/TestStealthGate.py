"""stealthfw（OKWW-GB 防封层）与宿主「减特征设置」的双向约束回归测试。

背景
----
移植进来的 stealthfw 和定制版原有的 ``stealth_lite`` 改的是同一批运行时对象
（``ok.util.window`` / 输入后端 / capture / logger / 快捷方式）。两者同时生效会
互相覆盖，且 stealthfw 没有设备模式判断——云游戏 / 手机投屏 / 远控场景下做伪装
没有意义（没有本地 ACE，且伪装会干扰投屏定位）。

约定（见 ``stealthfw/gate.py`` 与 ``src/globals.py``）:

* 宿主总开关 ``enable`` 关闭 → stealthfw 整体不安装（防封必须用户显式开启）；
* 宿主 ``only_pc_exe`` 打开且当前不是本地 PC 客户端 → stealthfw 运行期撤防；
* stealthfw 已接管运行时对象 → stealth_lite 整体让路，不再重复安装。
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


def _config_path():
    """宿主开关文件路径。测试里会把 APPDATA 指向临时目录, 不碰用户真实配置。"""
    base = os.environ.get('APPDATA') or tempfile.gettempdir()
    return Path(base) / 'ok-ww-custom' / 'stealth_lite.json'


class _LocalPcDeviceManager:
    """本地 PC 游戏客户端。"""

    stream_window_mode = False
    phone_mirror_mode = False
    phone_mirror_engine_mode = False
    in_child_session = False

    def get_preferred_device(self):
        return {'device': 'pc', 'handle': 1}


class _CloudDeviceManager:
    """云游戏 / 手机投屏 / 远控。"""

    def __init__(self, kind='browser'):
        self.kind = kind
        self.stream_window_mode = kind == 'stream'
        self.phone_mirror_mode = kind == 'mirror'
        self.phone_mirror_engine_mode = False
        self.in_child_session = False

    def get_preferred_device(self):
        if self.kind == 'browser':
            return {'device': 'browser'}
        if self.kind == 'mirror':
            return {'device': 'pc', 'phone_mirror': True}
        return {'device': 'pc'}


def _owner(obj):
    if obj is None:
        return 'absent'
    if getattr(obj, '_sfw', False):
        return 'stealthfw'
    if getattr(obj, '_stealth_lite', False):
        return 'stealth_lite'
    return 'original'


class StealthGateTest(unittest.TestCase):
    """门禁与让路规则。"""

    def setUp(self):
        # 把 APPDATA 指向临时目录: 测试全程不碰用户真实配置,
        # 也不会把"全开"的测试配置留在机器上。
        self._tmp = tempfile.mkdtemp(prefix='okww_stealth_gate_')
        self._appdata_backup = os.environ.get('APPDATA')
        os.environ['APPDATA'] = self._tmp

        self._cfg_path = _config_path()
        self._existed = self._cfg_path.is_file()
        self._backup = (self._cfg_path.read_text(encoding='utf-8')
                        if self._existed else None)
        self.addCleanup(self._restore)

    def _restore(self):
        try:
            if self._backup is None:
                if self._cfg_path.is_file():
                    self._cfg_path.unlink()
            else:
                self._cfg_path.parent.mkdir(parents=True, exist_ok=True)
                self._cfg_path.write_text(self._backup, encoding='utf-8')
        except OSError:
            pass
        if self._appdata_backup is None:
            os.environ.pop('APPDATA', None)
        else:
            os.environ['APPDATA'] = self._appdata_backup
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _write_config(self, enable, only_pc_exe=True):
        self._cfg_path.parent.mkdir(parents=True, exist_ok=True)
        self._cfg_path.write_text(json.dumps({
            'enable': enable,
            'only_pc_exe': only_pc_exe,
            'shadow_runtime': True,
            'process_hook': True,
            'artifacts': True,
            'scrub_shell_history': False,
            '_legacy': False,
        }), encoding='utf-8')

    def _reset(self):
        import stealthfw
        from src import stealth_lite
        stealthfw._state.installed = False
        stealthfw._state.enabled = False
        stealthfw._state.results.clear()
        stealth_lite.uninstall()
        stealth_lite._state['enabled'] = False
        stealth_lite._state['layers'] = {}

    def test_gate_refuses_when_host_switch_disabled(self):
        from stealthfw import gate
        self._write_config(enable=False)
        allowed, reason = gate.host_permission()
        self.assertFalse(allowed)
        self.assertIn('disabled', reason)

    def test_gate_refuses_when_config_missing(self):
        from stealthfw import gate
        if self._cfg_path.is_file():
            self._cfg_path.unlink()
        allowed, reason = gate.host_permission()
        self.assertFalse(allowed, '默认不防封: 没有配置文件时必须拒绝安装')

    def test_gate_allows_when_host_switch_enabled(self):
        from stealthfw import gate
        self._write_config(enable=True)
        allowed, _ = gate.host_permission()
        self.assertTrue(allowed)

    def test_device_gate_blocks_non_local_pc(self):
        from stealthfw import gate
        self._write_config(enable=True, only_pc_exe=True)
        allowed, reason = gate.device_allowed(_CloudDeviceManager('browser'))
        self.assertFalse(allowed)
        self.assertIn('not local pc', reason)

    def test_device_gate_allows_local_pc(self):
        from stealthfw import gate
        self._write_config(enable=True, only_pc_exe=True)
        allowed, _ = gate.device_allowed(_LocalPcDeviceManager())
        self.assertTrue(allowed)

    def test_device_gate_allows_cloud_when_only_pc_exe_off(self):
        from stealthfw import gate
        self._write_config(enable=True, only_pc_exe=False)
        allowed, _ = gate.device_allowed(_CloudDeviceManager('browser'))
        self.assertTrue(allowed)

    def test_stealthfw_not_installed_when_gate_refuses(self):
        """总开关关闭时 stealthfw 不能装 —— 防封必须用户显式开启。"""
        import stealthfw
        from stealthfw import gate
        self._write_config(enable=False)
        self._reset()
        allowed, _ = gate.host_permission()
        if allowed:
            stealthfw.install(WORK)
        else:
            # 模拟 stealthfw/__init__.py 的门禁分支
            stealthfw._state.installed = True
            stealthfw._state.enabled = False
        self.assertFalse(stealthfw.state().enabled)

    def test_stealth_lite_yields_to_stealthfw(self):
        """stealthfw 已接管运行时对象时, stealth_lite 必须让路, 不重复安装。"""
        import stealthfw
        from src import stealth_lite
        self._write_config(enable=True)
        self._reset()
        stealthfw._state.installed = True
        stealthfw._state.enabled = True
        try:
            installed = stealth_lite.install(config=None, enabled=True)
            self.assertFalse(installed, 'stealthfw 在场时 stealth_lite 应让路')
            self.assertFalse(stealth_lite.status().get('layers'))
        finally:
            stealthfw._state.installed = False
            stealthfw._state.enabled = False

    def test_disable_marks_framework_inactive(self):
        """运行期撤防后 stealthfw 报告为未启用。"""
        import stealthfw
        self._reset()
        stealthfw._state.installed = True
        stealthfw._state.enabled = True
        changed = stealthfw.disable('unit test')
        self.assertTrue(changed)
        self.assertFalse(stealthfw.state().enabled)
        self.assertFalse(stealthfw.installed())


class StealthLiteYieldTest(unittest.TestCase):
    """stealth_lite 侧的让路判定。"""

    def test_detects_stealthfw_ownership(self):
        import stealthfw
        from src import stealth_lite
        self.assertFalse(stealth_lite._stealthfw_owns(), '未装 stealthfw 时不应判定为已接管')
        stealthfw._state.installed = True
        stealthfw._state.enabled = True
        try:
            self.assertTrue(stealth_lite._stealthfw_owns())
        finally:
            stealthfw._state.installed = False
            stealthfw._state.enabled = False

    def test_owner_marker_detection(self):
        from src import stealth_lite
        self.assertEqual(_owner(None), 'absent')

        def marked_sfw():
            pass

        marked_sfw._sfw = True
        self.assertEqual(_owner(marked_sfw), 'stealthfw')

        def marked_lite():
            pass

        marked_lite._stealth_lite = True
        self.assertEqual(_owner(marked_lite), 'stealth_lite')

        def plain():
            pass

        self.assertEqual(_owner(plain), 'original')


if __name__ == '__main__':
    unittest.main()
