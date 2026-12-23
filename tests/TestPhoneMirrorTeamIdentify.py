# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


import importlib.util
import os
import unittest

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODULE_PATH = os.path.join(REPO, 'src', 'android_team_avatars.py')

# 注意: 直接 `from src import ...` 会命中已安装的开发副本(不是仓库这份), 必须按路径加载。
_spec = importlib.util.spec_from_file_location('repo_android_team_avatars', MODULE_PATH)
ava = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ava)


def _portrait(seed):
    """造一张有纹理的"头像", 不同 seed 纹理不同, 用来做模板匹配。"""
    rng = np.random.RandomState(seed)
    return rng.randint(40, 210, (60, 60, 3)).astype(np.uint8)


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

    def test_labels_prefix(self):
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
        # name 必须是**存盘用的 canonical**, 否则调用方拿去 learn_slot 会把
        # 同一个角色写成 char_aemeath / aemeath 两套模板(key 另存一份归一值)。
        self.assertEqual(found['name'], 'char_aemeath')
        self.assertEqual(found['key'], 'aemeath')

    def test_flat_template_is_not_a_match(self):
        """纯色模板不能让任何槽位"满分命中"(实测一张近乎全黑的卡面模板拿 1.000)。"""
        blank = np.zeros((60, 60, 3), dtype=np.uint8)
        store = _FakeStore({'char_aemeath': [blank]})
        found = ava.identify_slot_in(_portrait(5), ['Aemeath'], store=store,
                                     threshold=0.3, margin=0.0)
        self.assertIsNone(found)

    def test_empty_allowed_returns_none(self):
        self.assertIsNone(ava.identify_slot_in(_portrait(3), [], store=_FakeStore({})))


if __name__ == '__main__':
    unittest.main()
