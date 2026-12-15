import os
import sys
import unittest

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO not in sys.path:
    sys.path.insert(0, REPO)

from src import android_team_avatars as ava  # noqa: E402


def _portrait(seed):
    """造一张有纹理的"头像", 不同 seed 纹理不同, 用来做模板匹配。"""
    rng = np.random.RandomState(seed)
    img = rng.randint(40, 210, (60, 60, 3)).astype(np.uint8)
    return img


class _FakeStore:
    def __init__(self, templates):
        self._templates = templates

    def __len__(self):
        return len(self._templates)

    def all_variants(self):
        return list(self._templates.items())


class TestNormCharName(unittest.TestCase):
    def test_template_filename(self):
        self.assertEqual(ava.norm_char_name('char_aemeath_512x512_1_1.png'), 'aemeath')

    def test_labels_prefix_and_case(self):
        self.assertEqual(ava.norm_char_name('Labels.char_Shorekeeper'), 'shorekeeper')

    def test_empty(self):
        self.assertEqual(ava.norm_char_name(None), '')
        self.assertEqual(ava.norm_char_name('  '), '')


class TestIdentifySlotIn(unittest.TestCase):
    def test_rejects_names_outside_team(self):
        target = _portrait(7)
        store = _FakeStore({'char_rover': [target]})
        found = ava.identify_slot_in(target, ['Aemeath', 'Chisa', 'Shorekeeper'],
                                     store=store, threshold=0.3, margin=0.0)
        self.assertIsNone(found)

    def test_picks_team_member(self):
        target = _portrait(11)
        store = _FakeStore({'char_aemeath': [target], 'char_chisa': [_portrait(12)]})
        found = ava.identify_slot_in(target, ['Aemeath', 'Chisa'], store=store,
                                     threshold=0.3, margin=0.0)
        self.assertIsNotNone(found)
        self.assertEqual(found['name'], 'aemeath')

    def test_empty_allowed_returns_none(self):
        self.assertIsNone(ava.identify_slot_in(_portrait(3), [], store=_FakeStore({})))


if __name__ == '__main__':
    unittest.main()
