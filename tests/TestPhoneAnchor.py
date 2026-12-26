"""投屏锚点求解/二次识别（src/phone_anchor.py）的单元测试。

用假识别器覆盖 A 线验收里的四类失败归因，不需要真实投屏、不需要 OCR 引擎。
"""

import os
import sys
import unittest

import numpy as np

WORK = os.environ.get(
    'OKWW_WORK',
    r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
if not os.path.isdir(WORK):
    WORK = os.environ.get('OKWW_WORK', os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(WORK)
sys.path.insert(0, WORK)

from src.phone_anchor import (  # noqa: E402
    ICON_MIN_SCORE, KIND_ICON, KIND_TEXT, MISS, NO_EFFECT, OFF_TARGET, SCOPE_CHARACTER,
    SCOPE_UNIVERSAL, STATE_CHANGED, Anchor, AnchorError, AnchorNotFound, AnchorTable,
    Point, default_anchors)


def _frame(width=200, height=400):
    return np.zeros((height, width, 3), dtype=np.uint8)


class FakeRecognizer:
    """按 label/text 查表返回坐标；不查表的就返回 None。"""

    def __init__(self, texts=None, icons=None, present=None, change=None):
        self.texts = dict(texts or {})
        self.icons = dict(icons or {})
        self.present = set(present or ())
        self.change = float(change or 0.0)
        self.calls = []

    def find_text(self, frame, text, region):
        self.calls.append(('text', text))
        return self.texts.get(text)

    def find_icon(self, frame, label, region, min_score):
        self.calls.append(('icon', label))
        return self.icons.get(label)

    def text_present(self, frame, text, region):
        self.calls.append(('present', text))
        return text in self.present

    def region_change(self, before, after, region):
        return self.change


class AnchorValidationTest(unittest.TestCase):
    def test_region_required(self):
        with self.assertRaises(AnchorError):
            Anchor(key='x', kind=KIND_TEXT, value='任务', region=None)

    def test_region_must_be_inside_frame(self):
        with self.assertRaises(AnchorError):
            Anchor(key='x', kind=KIND_TEXT, value='任务', region=(0.5, 0.1, 1.2, 0.2))

    def test_region_must_not_be_almost_full_frame(self):
        # 全帧搜索是 1.4s 以上，锚点表在构造期就拒绝
        with self.assertRaises(AnchorError):
            Anchor(key='x', kind=KIND_TEXT, value='任务', region=(0.0, 0.0, 1.0, 1.0))

    def test_unknown_kind_and_scope(self):
        with self.assertRaises(AnchorError):
            Anchor(key='x', kind='blob', value='a', region=(0, 0, .2, .2))
        with self.assertRaises(AnchorError):
            Anchor(key='x', kind=KIND_TEXT, value='a', region=(0, 0, .2, .2), scope='global')

    def test_text_candidates_split(self):
        anchor = Anchor(key='x', kind=KIND_TEXT, value='追踪|取消追踪', region=(0, 0, .3, .2))
        self.assertEqual(anchor.texts, ['追踪', '取消追踪'])

    def test_click_threshold_for_text_is_on_target(self):
        anchor = Anchor(key='x', kind=KIND_TEXT, value='任务', region=(0, 0, .3, .2))
        self.assertGreaterEqual(anchor.click_threshold, 0.90)


class ResolveTest(unittest.TestCase):
    def setUp(self):
        self.table = AnchorTable([
            Anchor(key='task_entry', kind=KIND_TEXT, value='任务',
                   region=(0.75, 0.02, 0.99, 0.14)),
            Anchor(key='attack', kind=KIND_ICON, value='attack',
                   region=(0.55, 0.55, 1.0, 1.0), scope=SCOPE_CHARACTER),
        ])

    def test_text_resolve_returns_frame_point(self):
        rec = FakeRecognizer(texts={'任务': Point(410.0, 62.0, 0.998)})
        res = self.table.resolve('task_entry', _frame(), rec)
        self.assertEqual(res.point.as_tuple(), (410.0, 62.0))
        self.assertTrue(res.confident)

    def test_text_miss_is_attributed_to_miss(self):
        with self.assertRaises(AnchorNotFound) as ctx:
            self.table.resolve('task_entry', _frame(), FakeRecognizer())
        self.assertEqual(ctx.exception.kind, MISS)

    def test_low_score_text_is_refused_as_off_target(self):
        # A 线：0.60~0.65 的低分候选撞到地图缩略图
        rec = FakeRecognizer(texts={'任务': Point(200.0, 90.0, 0.63)})
        with self.assertRaises(AnchorNotFound) as ctx:
            self.table.resolve('task_entry', _frame(), rec)
        self.assertEqual(ctx.exception.kind, OFF_TARGET)

    def test_allow_weak_lets_low_score_through(self):
        rec = FakeRecognizer(texts={'任务': Point(200.0, 90.0, 0.63)})
        res = self.table.resolve('task_entry', _frame(), rec, allow_weak=True)
        self.assertFalse(res.confident)

    def test_icon_resolve_respects_min_score(self):
        rec = FakeRecognizer(icons={'attack': Point(600.0, 700.0, 0.44)})
        with self.assertRaises(AnchorNotFound) as ctx:
            self.table.resolve('attack', _frame(), rec)
        self.assertEqual(ctx.exception.kind, OFF_TARGET)

        rec = FakeRecognizer(icons={'attack': Point(600.0, 700.0, 0.88)})
        self.assertEqual(self.table.resolve('attack', _frame(), rec).point.x, 600.0)

    def test_unknown_key(self):
        with self.assertRaises(AnchorNotFound) as ctx:
            self.table.resolve('nope', _frame(), FakeRecognizer())
        self.assertEqual(ctx.exception.kind, MISS)

    def test_no_frame(self):
        with self.assertRaises(AnchorNotFound):
            self.table.resolve('task_entry', None, FakeRecognizer())

    def test_character_bound_anchor_dies_on_switch(self):
        dead = self.table.invalidate(SCOPE_CHARACTER)
        self.assertEqual(dead, ['attack'])
        self.assertEqual(self.table.generation, 1)
        with self.assertRaises(AnchorNotFound) as ctx:
            self.table.get('attack')
        self.assertEqual(ctx.exception.kind, STATE_CHANGED)
        # 重新标定后可用
        self.table.refresh(Anchor(key='attack', kind=KIND_ICON, value='attack',
                                  region=(0.55, 0.55, 1.0, 1.0), scope=SCOPE_CHARACTER))
        self.assertNotIn('attack', self.table.stale_keys())

    def test_universal_anchor_survives_switch(self):
        self.table.invalidate(SCOPE_CHARACTER)
        self.assertEqual(self.table.get('task_entry').key, 'task_entry')


class VerifyTest(unittest.TestCase):
    def setUp(self):
        self.table = AnchorTable([
            Anchor(key='track', kind=KIND_TEXT, value='追踪',
                   region=(0.55, 0.18, 0.98, 0.26),
                   expect_see=('取消追踪',), expect_gone=('追踪',)),
            Anchor(key='jump', kind=KIND_ICON, value='space',
                   region=(0.55, 0.35, 1.0, 1.0)),
        ])

    def test_expect_see(self):
        rec = FakeRecognizer(present={'取消追踪'})
        self.assertTrue(self.table.verify('track', _frame(), _frame(), rec).ok)

    def test_expect_gone_checks_absence(self):
        rec = FakeRecognizer(present=set())
        self.assertTrue(self.table.verify('track', _frame(), _frame(), rec).ok)

    def test_no_effect_when_nothing_changed(self):
        rec = FakeRecognizer(present={'追踪'})
        result = self.table.verify('track', _frame(), _frame(), rec)
        self.assertFalse(result.ok)
        self.assertEqual(result.kind, NO_EFFECT)

    def test_no_observable_cannot_pass(self):
        # 跳跃锚点没声明可观测量：不许判通过，也不许用帧差冒充
        rec = FakeRecognizer(change=0.9)
        result = self.table.verify('jump', _frame(), _frame(), rec)
        self.assertFalse(result.ok)
        self.assertIn('没有声明', result.detail)

    def test_state_probe_can_pass(self):
        rec = FakeRecognizer()
        result = self.table.verify('jump', _frame(), _frame(), rec,
                                   state_probe=lambda before, after: 'coords moved')
        self.assertTrue(result.ok)

    def test_missing_after_frame(self):
        rec = FakeRecognizer(present={'取消追踪'})
        self.assertFalse(self.table.verify('track', _frame(), None, rec).ok)


class RunActionTest(unittest.TestCase):
    def setUp(self):
        self.table = AnchorTable([
            Anchor(key='track', kind=KIND_TEXT, value='追踪',
                   region=(0.55, 0.18, 0.98, 0.26), expect_see=('取消追踪',)),
        ])

    def test_success_click_and_verify(self):
        rec = FakeRecognizer(texts={'追踪': Point(500.0, 200.0, 0.99)},
                             present={'取消追踪'})
        clicked = []
        result = self.table.run_action('track', _frame(), lambda x, y: clicked.append((x, y)),
                                       _frame(), rec)
        self.assertTrue(result.ok)
        self.assertEqual(clicked, [(500.0, 200.0)])

    def test_miss_never_clicks_and_never_falls_back(self):
        rec = FakeRecognizer()
        clicked = []
        result = self.table.run_action('track', _frame(), lambda x, y: clicked.append((x, y)),
                                       _frame(), rec)
        self.assertFalse(result.ok)
        self.assertEqual(result.failure, MISS)
        self.assertEqual(clicked, [])
        self.assertIsNone(result.point)

    def test_clicked_but_no_effect(self):
        rec = FakeRecognizer(texts={'追踪': Point(500.0, 200.0, 0.99)}, present={'追踪'})
        result = self.table.run_action('track', _frame(), lambda x, y: None, _frame(), rec)
        self.assertFalse(result.ok)
        self.assertEqual(result.failure, NO_EFFECT)


class PersistenceTest(unittest.TestCase):
    def test_roundtrip(self):
        import tempfile

        table = AnchorTable(default_anchors())
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'anchors.json')
            table.save(path)
            loaded = AnchorTable.load(path)
        self.assertEqual(sorted(loaded.keys()), sorted(table.keys()))
        space = loaded.get('space')
        self.assertEqual(space.region, table.get('space').region)
        self.assertEqual(space.kind, KIND_ICON)

    def test_bad_entry_skipped(self):
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'anchors.json')
            with open(path, 'w', encoding='utf-8') as handle:
                json.dump({'format': 1, 'anchors': [
                    {'key': 'good', 'kind': 'text', 'value': '任务',
                     'region': [0.7, 0.02, 0.99, 0.14]},
                    {'key': 'bad', 'kind': 'text', 'value': '任务',
                     'region': [0.0, 0.0, 1.0, 1.0]},
                    {'key': 'worse'},
                ]}, handle)
            table = AnchorTable.load(path)
        self.assertEqual(table.keys(), ['good'])


class DefaultAnchorsTest(unittest.TestCase):
    def test_universal_and_character_split(self):
        anchors = {a.key: a for a in default_anchors()}
        for key in ('space', 'dodge', 'y', 'f2', 'battle_pass_phone', 'minimap'):
            self.assertEqual(anchors[key].scope, SCOPE_UNIVERSAL, key)
        for key in ('attack', 'e', 'q', 'r'):
            self.assertEqual(anchors[key].scope, SCOPE_CHARACTER, key)

    def test_all_regions_are_narrow_enough(self):
        for anchor in default_anchors():
            x1, y1, x2, y2 = anchor.region
            self.assertLessEqual((x2 - x1) * (y2 - y1), 0.85, anchor.key)

    def test_icon_scores_not_below_negative_control(self):
        for anchor in default_anchors():
            self.assertGreaterEqual(anchor.min_score, ICON_MIN_SCORE, anchor.key)


if __name__ == '__main__':
    unittest.main(verbosity=2)
