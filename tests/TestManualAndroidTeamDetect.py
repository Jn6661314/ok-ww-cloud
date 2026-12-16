"""配置页「识别当前编队」按钮的桥接测试。"""

import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
os.chdir(WORK)
sys.path.insert(0, WORK)

from src import android_team_detect as detect  # noqa: E402


class FakeDetectTask:

    def __init__(self, identity=('A', 'B', 'C')):
        self.identity = identity
        self.android_config = {
            'MuMu 编队角色1': 'Old1',
            'MuMu 编队角色2': 'Old2',
            'MuMu 编队角色3': '',
            'MuMu 编队': 'Old1,Old2',
        }
        self._android_reveal_done = True
        self._android_team_lock = ('Old1', 'Old2', None)
        self.during_call = None
        self.calls = 0

    def android_detect_team_identity_reveal(self):
        self.calls += 1
        self.during_call = dict(self.android_config)
        return self.identity


class PickTaskTest(unittest.TestCase):

    def test_prefers_running_task(self):
        running = FakeDetectTask()
        other = FakeDetectTask()
        executor = SimpleNamespace(current_task=running, onetime_tasks=[other])
        self.assertIs(detect.pick_task(executor), running)

    def test_falls_back_to_precreated_task(self):
        task = FakeDetectTask()
        executor = SimpleNamespace(current_task=None, onetime_tasks=[object(), task], trigger_tasks=[])
        self.assertIs(detect.pick_task(executor), task)

    def test_returns_none_without_capable_task(self):
        self.assertIsNone(detect.pick_task(SimpleNamespace(current_task=None)))


class DetectOnceTest(unittest.TestCase):

    def test_resets_guards_and_restores_manual_team(self):
        task = FakeDetectTask(identity=('A', 'B', 'C'))
        identity = detect.detect_once(task)
        self.assertEqual(identity, ('A', 'B', 'C'))
        self.assertFalse(task._android_reveal_done)
        self.assertIsNone(task._android_team_lock)
        self.assertEqual(task.during_call['MuMu 编队角色1'], '')
        self.assertEqual(task.during_call['MuMu 编队角色2'], '')
        self.assertEqual(task.during_call['MuMu 编队'], '')
        # 识别失败/成功后都要把用户手填值放回去, 由 write_back 决定覆盖。
        self.assertEqual(task.android_config['MuMu 编队角色1'], 'Old1')
        self.assertEqual(task.android_config['MuMu 编队'], 'Old1,Old2')


class WriteBackTest(unittest.TestCase):

    def test_writes_official_names_to_three_slots(self):
        config = {}
        written = detect.write_back(('canonical_a', 'canonical_b', None), config,
                                    lambda name: {'canonical_a': 'Cartethyia',
                                                  'canonical_b': 'Mornye'}.get(name, name))
        self.assertEqual(written, ['Cartethyia', 'Mornye', ''])
        self.assertEqual(config['MuMu 编队角色3'], '')
        # 旧版逗号串也要同步, 不然用户在新旧界面看到的是两套编队。
        self.assertEqual(config['MuMu 编队'], 'Cartethyia,Mornye')

    def test_persists_when_config_supports_save(self):
        saved = []

        class Config(dict):
            def save_file(self):
                saved.append(True)

        config = Config()
        detect.write_back(('a', 'b', 'c'), config, str)
        self.assertEqual(len(saved), 1)

    def test_write_back_notifies_ui_to_refresh_dropdowns(self):
        """识别后必须刷新设置页控件，否则用户看着像没填进去，后续还会被空值覆盖。"""
        config = {}
        with patch.object(detect, 'notify_config_written') as notify:
            written = detect.write_back(('A', 'B', 'C'), config, str)
        self.assertEqual(written, ['A', 'B', 'C'])
        notify.assert_called_once()
        self.assertIs(notify.call_args.args[0], config)

    def test_no_identity_does_not_touch_config(self):
        config = {'MuMu 编队角色1': 'Keep'}
        self.assertEqual(detect.write_back(None, config, str), [])
        self.assertEqual(config['MuMu 编队角色1'], 'Keep')


class SubmitManualDetectTest(unittest.TestCase):

    def test_submits_job_to_executor_and_reports(self):
        jobs = []

        class Executor:
            def submit(self, job, name=None):
                jobs.append((job, name))

        og = SimpleNamespace(executor=Executor())
        task = SimpleNamespace(touch=SimpleNamespace(is_phone_mirror=True))
        reports = []
        with patch('ok.og', og), \
                patch.object(detect, 'pick_task', return_value=task), \
                patch.object(detect, 'detect_once', return_value=('A', 'B', 'C')), \
                patch.object(detect, 'write_back', return_value=['A', 'B', 'C']), \
                patch.object(detect, '_notify', side_effect=lambda ok, message: reports.append((ok, message))):
            with patch.object(task, 'android_config', {}, create=True):
                ok, message = detect.submit_manual_detect()
                result = jobs[0][0]()
        self.assertTrue(ok)
        self.assertIn('后台开始', message)
        self.assertEqual(jobs[0][1], 'manual detect android team')
        # 真正执行时不应该在 Qt 线程抓屏。
        self.assertTrue(result[0])
        self.assertEqual(reports, [(True, result[1])])
        self.assertIn('MuMu 编队', result[1])

    def test_rejects_non_phone_mirror(self):
        jobs = []

        class Executor:
            def submit(self, job, name=None):
                jobs.append(job)

        og = SimpleNamespace(executor=Executor())
        task = SimpleNamespace(touch=SimpleNamespace(is_phone_mirror=False))
        with patch('ok.og', og), \
                patch.object(detect, 'pick_task', return_value=task), \
                patch.object(detect, '_notify') as notify:
            ok, message = detect.submit_manual_detect()
            result = jobs[0]()  # job 仍然依赖上面的 patch, 必须在上下文里执行
        self.assertTrue(ok, '提交本身成功, 失败原因在后台 job 里')
        self.assertFalse(result[0])
        self.assertIn('不是手机投屏', result[1])
        notify.assert_called_once_with(False, result[1])

    def test_reports_detection_failure_reason(self):
        jobs = []

        class Executor:
            def submit(self, job, name=None):
                jobs.append(job)

        og = SimpleNamespace(executor=Executor())
        task = SimpleNamespace(
            touch=SimpleNamespace(is_phone_mirror=True),
            _android_detect_last_error='队伍栏头像不足两个或置信度太低',
        )
        with patch('ok.og', og), \
                patch.object(detect, 'pick_task', return_value=task), \
                patch.object(detect, 'detect_once', return_value=None), \
                patch.object(detect, '_notify') as notify:
            detect.submit_manual_detect()
            result = jobs[0]()
        self.assertFalse(result[0])
        self.assertIn('识别失败', result[1])
        self.assertIn('置信度太低', result[1])
        notify.assert_called_once_with(False, result[1])


class AvatarCalibrationTest(unittest.TestCase):

    def test_display_name_maps_to_canonical(self):
        task = SimpleNamespace(tr=lambda s: s)
        self.assertEqual(detect._display_to_canonical('Aemeath', task), 'char_aemeath')
        self.assertEqual(detect._display_to_canonical('Verina', task), 'char_verina')

    def test_calibrates_slots_from_user_assignments(self):
        store = SimpleNamespace(load=lambda force=False: None)
        task = SimpleNamespace(touch=SimpleNamespace(is_phone_mirror=True),
                               android_avatar_store=lambda: store,
                               tr=lambda s: s)
        frame = object()
        with patch('ok.og', SimpleNamespace(executor=object())), \
                patch.object(detect, 'pick_task', return_value=task), \
                patch('src.android_team_avatars.find_slot_bars', return_value=[(1, 2, 3, 4), (5, 6, 7, 8)]), \
                patch('src.android_team_avatars.learn_slot', return_value='/tmp/a.png') as learn:
            ok, message = detect.calibrate_avatar_slots([(1, 'Verina')], frame)
        self.assertTrue(ok)
        self.assertIn('Verina', message)
        learn.assert_called_once()
        self.assertEqual(learn.call_args.args[1], (5, 6, 7, 8))
        self.assertEqual(learn.call_args.args[2], 'char_verina')

    def test_submits_calibration_for_selected_slot(self):
        jobs = []

        class Executor:
            def submit(self, job, name=None):
                jobs.append((job, name))

        store = SimpleNamespace(load=lambda force=False: None)
        task = SimpleNamespace(
            touch=SimpleNamespace(is_phone_mirror=True),
            android_config={'自定义校准角色': 'Aemeath', '自定义校准槽位': '右'},
            android_avatar_store=lambda: store,
            android_team_avatar_slots=lambda: (object(), [{'bar': 'left'}, {'bar': 'right'}]),
        )
        og = SimpleNamespace(executor=Executor())
        reports = []
        with patch('ok.og', og), \
                patch.object(detect, 'pick_task', return_value=task), \
                patch('src.android_team_avatars.learn_slot', return_value='/tmp/aemeath.png') as learn, \
                patch.object(detect, '_notify', side_effect=lambda ok, message: reports.append((ok, message))), \
                patch.object(detect, 'bring_okww_to_front'):
            ok, message = detect.submit_manual_avatar_calibration()
            result = jobs[0][0]()
        self.assertTrue(ok)
        self.assertIn('后台开始', message)
        self.assertTrue(result[0])
        learn.assert_called_once()
        self.assertEqual(learn.call_args.args[1], 'right')
        self.assertEqual(learn.call_args.args[2], 'char_aemeath')
        self.assertEqual(reports, [(True, result[1])])


if __name__ == '__main__':
    unittest.main()
