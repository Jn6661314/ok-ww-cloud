# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


import unittest
from unittest.mock import Mock

from src.char.Aemeath import Aemeath
from src.char.BaseChar import BaseChar, CharType
from src.char.ShoreKeeper import ShoreKeeper


class TestAemeathRotation(unittest.TestCase):
    def run_turn(self, *teammates, intro):
        task = Mock()
        aemeath = Aemeath(task, 0)
        task.chars = [aemeath, *teammates]
        aemeath.has_intro = intro
        aemeath.has_long_action = Mock(return_value=False)
        task.find_one.side_effect = lambda template, **kwargs: template == 'aemeath_e1'
        task.time_elapsed_accounting_for_freeze.side_effect = [0, 13]
        actions = Mock()
        for name in ('continues_normal_attack', 'click_liberation', 'click_resonance',
                     'click_echo', 'switch_next_char'):
            setattr(aemeath, name, getattr(actions, name))
        actions.click_liberation.return_value = False
        actions.click_resonance.return_value = (True, None)

        aemeath.do_perform()

        self.assertFalse(aemeath.must_cast_lib2_this_turn)
        return [name for name, _, _ in actions.mock_calls]

    def test_lone_healer_allows_enhanced_resonance_before_switch(self):
        healer = ShoreKeeper(None, 1, char_type=CharType.HEALER)
        rotation = ['click_liberation', 'click_resonance', 'click_echo', 'click_liberation', 'switch_next_char']
        for intro in (False, True):
            with self.subTest(intro=intro):
                expected = ['continues_normal_attack'] + rotation if intro else rotation
                self.assertEqual(self.run_turn(healer, intro=intro), expected)

    def test_sub_dps_teams_still_wait_for_full_buffs(self):
        """定制差异：官方原版要求「变奏入场 + 两个队友都满协奏退场」才出招，
        实测该条件几乎不成立，爱弥斯每次上场 0.3 秒就被切走、全场零输出。
        定制版改为只要有变奏入场就正常输出（强化E/二段大仍由模板判定兜底），
        没有入场且队里有副C时仍保持上游的待机切人行为。
        见 src/char/Aemeath.py 的类注释。
        """
        sub_dps = BaseChar(None, 1, char_type=CharType.SUB_DPS)
        healer = ShoreKeeper(None, 2, char_type=CharType.HEALER)
        rotation = ['click_liberation', 'click_resonance', 'click_echo', 'click_liberation',
                    'switch_next_char']
        for teammates in ((sub_dps,), (sub_dps, healer)):
            with self.subTest(teammates=len(teammates)):
                self.assertEqual(self.run_turn(*teammates, intro=False), ['switch_next_char'])
                self.assertEqual(self.run_turn(*teammates, intro=True),
                                 ['continues_normal_attack'] + rotation)
