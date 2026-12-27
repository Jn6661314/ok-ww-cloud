# -*- coding: utf-8 -*-
"""全角色头像采集: 轮编队排计划 + 以编队为准的标签 + 断点续采。

关键约束来自实测:
  - 手游队伍栏只画**待命**头像, 当前出战的头像被收起 -> 想采某人必须让他待命;
  - 一组 3 人队换 3 次出战就能覆盖 3 个人;
  - 采集时标签必须来自计划(编队是脚本自己排的), 用识别结果当标签会把错名字
    反复写回库(self-echo), 头像越学越不准。
"""
import os
import sys
import tempfile
import unittest

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
if os.path.isdir(WORK):
    os.chdir(WORK)
sys.path.insert(0, WORK)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import android_avatar_harvest as harvest  # noqa: E402


def slot(name=None, score=0.0, bar=(200.0, 1700.0, 90.0)):
    return {'name': name, 'score': score, 'bar': bar}


class PlanTest(unittest.TestCase):

    def test_every_character_is_covered_once(self):
        names = ['a', 'b', 'c', 'd', 'e', 'f', 'g']
        batches = harvest.plan_batches(names)
        covered = [name for batch in batches for name in batch['members']]
        self.assertEqual(sorted(covered), sorted(names), '每个人都要被排进某一批')

    def test_batch_has_one_step_per_member(self):
        batch = harvest.plan_batches(['a', 'b', 'c'])[0]
        self.assertEqual(len(batch['steps']), 3)
        self.assertEqual([step['on_field'] for step in batch['steps']], ['a', 'b', 'c'])

    def test_standby_never_includes_on_field(self):
        for batch in harvest.plan_batches(['a', 'b', 'c', 'd', 'e']):
            for step in batch['steps']:
                self.assertNotIn(step['on_field'], step['standby'])
                self.assertEqual(len(step['standby']), len(batch['members']) - 1)

    def test_each_member_is_harvested_twice(self):
        batch = harvest.plan_batches(['a', 'b', 'c'])[0]
        counts = {name: 0 for name in batch['members']}
        for step in batch['steps']:
            for name in step['standby']:
                counts[name] += 1
        self.assertEqual(counts, {'a': 2, 'b': 2, 'c': 2}, '每人 3 步里被采 2 次')

    def test_partial_batch_keeps_remaining_members(self):
        batches = harvest.plan_batches(['a', 'b', 'c', 'd'])
        self.assertEqual(len(batches), 2)
        self.assertEqual(batches[1]['members'], ['d'])
        self.assertEqual(batches[1]['steps'][0]['standby'], [])

    def test_empty_roster(self):
        self.assertEqual(harvest.plan_batches([]), [])
        self.assertIn('角色表为空', harvest.describe_plan([]))

    def test_describe_plan_is_readable_chinese(self):
        text = harvest.describe_plan(harvest.plan_batches(['爱弥斯', '维里奈', '德妮娅']))
        self.assertIn('第 1/1 批', text)
        self.assertIn('步骤 1/3', text)
        self.assertIn('让 爱弥斯 出战', text)
        self.assertIn('待命位 维里奈、德妮娅', text)


class ProgressTest(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix='harvest-')
        self.path = os.path.join(self.dir, 'progress.json')

    def test_mark_and_reload(self):
        progress = harvest.HarvestProgress(self.path)
        progress.mark('aemeath', 0.93)
        progress.mark('aemeath', 0.95)
        progress.save()
        again = harvest.HarvestProgress(self.path)
        self.assertEqual(again.count('aemeath'), 2)
        self.assertTrue(again.done('aemeath', target_shots=2))
        self.assertFalse(again.done('verina', target_shots=2))

    def test_missing_file_is_fine(self):
        progress = harvest.HarvestProgress(os.path.join(self.dir, 'nope.json'))
        self.assertEqual(progress.count('x'), 0)

    def test_broken_file_does_not_raise(self):
        with open(self.path, 'w', encoding='utf-8') as f:
            f.write('{not json')
        self.assertEqual(harvest.HarvestProgress(self.path).count('x'), 0)

    def test_coverage(self):
        progress = harvest.HarvestProgress(self.path)
        progress.mark('a')
        progress.mark('a')
        self.assertAlmostEqual(progress.coverage(['a', 'b']), 0.5)


class SessionTest(unittest.TestCase):

    def _session(self, names=('a', 'b', 'c'), progress=None):
        return harvest.HarvestSession(harvest.plan_batches(list(names)),
                                      progress=progress or harvest.HarvestProgress(
                                          os.path.join(tempfile.mkdtemp(), 'p.json')))

    def test_next_step_asks_for_first_batch(self):
        session = self._session()
        step = session.next_step()
        self.assertEqual(step['on_field'], 'a')
        self.assertEqual(step['standby'], ['b', 'c'])
        self.assertIn('请让 a 出战', session.describe_step(step))

    def test_labels_follow_plan_order_not_recognition(self):
        session = self._session()
        labeled, reason = session.label_slots([slot(), slot()])
        self.assertEqual(reason, 'ok')
        self.assertEqual([item['name'] for item in labeled], ['b', 'c'],
                         '标签来自计划, 认不出也照贴')

    def test_contradicting_recognition_skips_step(self):
        session = self._session()
        labeled, reason = session.label_slots([slot('char_denia', 0.91), slot()])
        self.assertIsNone(labeled, '认出来是别人就不能硬入库, 否则污染模板库')
        self.assertIn('计划里应该是', reason)

    def test_low_confidence_same_name_is_accepted(self):
        session = self._session()
        labeled, reason = session.label_slots([slot('char_b', 0.30), slot()])
        self.assertEqual(reason, 'ok')
        self.assertEqual([item['name'] for item in labeled], ['b', 'c'])

    def test_slot_count_mismatch_is_refused(self):
        session = self._session()
        labeled, reason = session.label_slots([slot()])
        self.assertIsNone(labeled)
        self.assertIn('槽位', reason)

    def test_done_members_are_skipped(self):
        progress = harvest.HarvestProgress(os.path.join(tempfile.mkdtemp(), 'p.json'))
        for name in ('a', 'b', 'c'):
            progress.mark(name)
            progress.mark(name)
        session = harvest.HarvestSession(harvest.plan_batches(['a', 'b', 'c']),
                                         progress=progress)
        self.assertTrue(session.finish())
        self.assertIsNone(session.next_step())
        self.assertIn('采集完成', session.describe_step())


class CaptureTest(unittest.TestCase):

    def test_capture_learns_with_plan_labels(self):
        calls = []

        class Store(object):
            pass

        import src.android_team_avatars as ava
        original = ava.learn_slot

        def fake_learn(frame, bar, canonical, store, force=False):
            calls.append((canonical, bar))
            return f'/tmp/{canonical}.png'
        ava.learn_slot = fake_learn
        try:
            progress = harvest.HarvestProgress(os.path.join(tempfile.mkdtemp(), 'p.json'))
            session = harvest.HarvestSession(harvest.plan_batches(['a', 'b', 'c']),
                                             progress=progress, store=Store())
            saved, reason = session.capture('frame', [slot(bar=(1.0, 2.0, 3.0)),
                                                      slot(bar=(4.0, 5.0, 6.0))])
        finally:
            ava.learn_slot = original
        self.assertEqual(saved, 2)
        self.assertEqual([name for name, _ in calls], ['b', 'c'])
        self.assertEqual(progress.count('b'), 1)
        self.assertEqual(progress.count('c'), 1)
        self.assertIn('入库 2/2', reason)


if __name__ == '__main__':
    unittest.main()
