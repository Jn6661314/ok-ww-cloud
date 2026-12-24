# -*- coding: utf-8 -*-
"""刷 4C（FarmEchoTask）的云鸣潮异常自动重启开关。

云游戏出错（识别超时/页面卡死/断线）时，只要任务是「传送进本」模式，就交给
``src.cloud_recovery`` 重启浏览器、重新进入游戏、按配置传送回首领再重刷。
「Teleport to Boss = No」（自己走进副本）时不能用：重启会退回大世界，需要人工
跑图，所以继续走原来的领奖/月卡/断线轻量重试。

覆盖：
  1. 传送关掉 → 不启用；非浏览器设备 → 不启用；判断异常 → 不启用；
  2. 传送 + 云游戏 → run 交给 run_with_cloud_recovery，runner 就是 farm_once；
  3. 弹窗重试只重跑 farm_once，不再回到 run（避免两层重启次数相乘）。
"""
import os
import sys
from unittest.mock import Mock, patch

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)

import unittest

from src.task.FarmEchoTask import FarmEchoTask
from src.task.WWOneTimeTask import WWOneTimeTask


def make_task(config=None):
    task = object.__new__(FarmEchoTask)
    task.config = dict(config or {})
    task.info = {}
    task.name = 'Farm 4C'
    task.tr = str
    task.log_info = Mock()
    return task


class CloudRestartSwitchTest(unittest.TestCase):

    def test_disabled_when_teleport_is_no(self):
        task = make_task({'Teleport to Boss': 'No'})
        task.is_browser = lambda: True
        self.assertFalse(task.cloud_auto_restart_enabled())

    def test_enabled_when_teleport_and_browser(self):
        for value in ('Weekly Challenge', 'Boss Challenge', 'Special Nightmare'):
            task = make_task({'Teleport to Boss': value})
            task.is_browser = lambda: True
            self.assertTrue(task.cloud_auto_restart_enabled(), value)

    def test_disabled_when_not_a_browser_device(self):
        task = make_task({'Teleport to Boss': 'Boss Challenge'})
        task.is_browser = lambda: False
        self.assertFalse(task.cloud_auto_restart_enabled())

    def test_disabled_when_detection_raises(self):
        task = make_task({'Teleport to Boss': 'Boss Challenge'})

        def boom():
            raise RuntimeError('no device yet')

        task.is_browser = boom
        self.assertFalse(task.cloud_auto_restart_enabled())


class RunPathTest(unittest.TestCase):

    def test_plain_device_runs_farm_once_directly(self):
        task = make_task({'Teleport to Boss': 'Boss Challenge'})
        task.is_browser = lambda: False
        task.farm_once = Mock(return_value='done')
        self.assertEqual('done', task.run())
        task.farm_once.assert_called_once_with(3)

    def test_cloud_run_goes_through_recovery_with_farm_once(self):
        task = make_task({'Teleport to Boss': 'Boss Challenge'})
        task.is_browser = lambda: True
        task.farm_once = Mock(return_value='done')
        seen = {}

        def fake_recovery(task_arg, runner, **kwargs):
            seen['task'] = task_arg
            seen['kwargs'] = kwargs
            return runner()

        with patch('src.cloud_recovery.run_with_cloud_recovery', fake_recovery):
            self.assertEqual('done', task.run(2))
        self.assertIs(task, seen['task'])
        self.assertEqual(task.name, seen['kwargs']['name'])
        task.farm_once.assert_called_once_with(2)

    def test_popup_retry_does_not_reenter_run(self):
        """弹窗重试只重跑 farm_once：再进 run 会再包一层恢复链，重启次数相乘。"""
        task = make_task({'Teleport to Boss': 'Boss Challenge'})
        task.do_run = Mock(side_effect=[RuntimeError('boom'), 'ok'])
        task.handle_claim_button = Mock(return_value=True)
        task.handle_monthly_card = Mock(return_value=False)
        task.handle_cloud_disconnect = Mock(return_value=False)
        task.run = Mock(side_effect=AssertionError('must not re-enter run'))

        with patch.object(WWOneTimeTask, 'run', lambda self: None):
            self.assertEqual('ok', task.farm_once(1))
        self.assertEqual(2, task.do_run.call_count)
        task.run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
