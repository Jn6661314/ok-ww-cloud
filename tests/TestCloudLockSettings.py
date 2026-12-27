"""「设置→云游戏→聚落/4C 刷声骸」的重锁参数对刷 4C 也生效。

用户反馈：聚落重锁超时/次数只在刷聚落里有用，刷 4C 时中键锁敌丢包一样会
把活 boss 判成没怪、脱战站桩。这组配置现在由 src/combat/lock_settings.py
统一读取，聚落(NightmareNestTask) 与刷 4C(FarmEchoTask.init_parameters)
共用；本地 PC 不被影响。
"""

import os
import sys
import unittest
from unittest.mock import patch

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
if WORK and os.path.isdir(WORK):
    os.chdir(WORK)
    if WORK not in sys.path:
        sys.path.insert(0, WORK)

from src.combat import lock_settings  # noqa: E402


class _Task:
    def __init__(self, browser=True):
        self._browser = browser
        self.target_enemy_time_out = None
        self.target_enemy_retry_timeout = None
        self.target_enemy_retry_count = None
        self.target_lost_give_up = True
        self._target_retried_this_episode = True

    def is_browser(self):
        return self._browser


class CloudLockConfigTest(unittest.TestCase):

    def test_reads_setting_values(self):
        with patch.object(lock_settings, 'cloud_lock_config', return_value=(8, 3)):
            self.assertEqual((8, 3), lock_settings.cloud_lock_config())

    def test_apply_on_cloud_overrides_task_defaults(self):
        task = _Task(browser=True)
        with patch.object(lock_settings, 'cloud_lock_config', return_value=(8, 3)):
            timeout, retries = lock_settings.apply_lock_settings(task, 1.2, 0, tag='farm echo')
        self.assertEqual((8, 3), (timeout, retries))
        self.assertEqual(8, task.target_enemy_time_out)
        self.assertEqual(8, task.target_enemy_retry_timeout)
        self.assertEqual(3, task.target_enemy_retry_count)
        self.assertFalse(task.target_lost_give_up)
        self.assertFalse(task._target_retried_this_episode)

    def test_local_pc_keeps_task_defaults(self):
        task = _Task(browser=False)
        with patch.object(lock_settings, 'cloud_lock_config', return_value=(8, 3)) as read:
            timeout, retries = lock_settings.apply_lock_settings(task, 3, 0)
        read.assert_not_called()
        self.assertEqual((3, 0), (timeout, retries))
        self.assertEqual(3, task.target_enemy_time_out)
        self.assertEqual(0, task.target_enemy_retry_count)

    def test_bad_config_values_fall_back(self):
        def as_int(value, default, low, high):
            return lock_settings._as_int(value, default, low, high)

        self.assertEqual(8, as_int('boom', 8, 1, 60))
        self.assertEqual(1, as_int(0, 8, 1, 60))
        self.assertEqual(8, as_int(99, 3, 0, 8))

    def test_global_config_read_failure_uses_defaults(self):
        with patch('ok.og.executor', None):
            self.assertEqual((lock_settings.DEFAULT_TIMEOUT, lock_settings.DEFAULT_RETRIES),
                             lock_settings.cloud_lock_config())


class FarmEchoUsesLockSettingsTest(unittest.TestCase):

    def test_init_parameters_applies_cloud_lock_settings(self):
        from src.task.FarmEchoTask import FarmEchoTask

        task = FarmEchoTask.__new__(FarmEchoTask)
        task._in_realm = True
        applied = {}

        def fake_apply(target, base_timeout, base_retries=0, tag=''):
            applied.update(base=base_timeout, retries=base_retries, tag=tag)
            target.target_enemy_time_out = 8
            target.target_enemy_retry_count = 3
            return 8, 3

        with patch('src.task.FarmEchoTask.apply_lock_settings', side_effect=fake_apply):
            task.init_parameters()

        # 刷 4C 的基准值仍是原来的 3 秒, 重锁次数默认 0(本地 PC 行为不变)
        self.assertEqual(3, applied['base'])
        self.assertEqual(0, applied['retries'])
        self.assertEqual(8, task.target_enemy_time_out)
        self.assertEqual(3, task.target_enemy_retry_count)
        self.assertEqual(5, task.switch_char_time_out)


if __name__ == '__main__':
    unittest.main()
