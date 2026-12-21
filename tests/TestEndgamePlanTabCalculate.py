"""自动打本配队页「计算配队」的回归：复写层不能把整页计算带崩，异常也要落到结果框。

历史 bug：深塔计划里的 CopiedRow（复写的层）没有 candidate 属性，calculate() 直接
row.candidate.members 抛 AttributeError；槽内异常只打到控制台，界面上就是「点了没反应」。
"""
import os
import sys
import unittest

WORK = os.environ.get('OKWW_WORK', r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
os.chdir(WORK)
if WORK not in sys.path:
    sys.path.insert(0, WORK)

from src.endgame import axis_catalog, planner  # noqa: E402
from src.endgame.roster import load_book  # noqa: E402
from src.endgame.settings import load_settings  # noqa: E402
from src.gui.EndgamePlanTab import EndgamePlanTab  # noqa: E402


class FakeResult:
    def __init__(self):
        self.text = None

    def setPlainText(self, text):
        self.text = text


class TestEndgamePlanTabCalculate(unittest.TestCase):
    def make_tab(self):
        tab = EndgamePlanTab.__new__(EndgamePlanTab)
        tab.book = load_book()
        tab.settings = load_settings()
        tab.result = FakeResult()
        return tab

    def test_default_settings_render_without_crash(self):
        """默认存档里深塔带复写层：点计算不能抛异常，三个玩法都要出文字。"""
        tab = self.make_tab()
        EndgamePlanTab.calculate(tab)
        text = tab.result.text or ''
        self.assertIn('【逆境深塔】', text)
        self.assertIn('【终焉矩阵】', text)
        self.assertIn('【冥歌海墟】', text)

    def test_copied_row_is_listed(self):
        """复写层要单独一行写清楚是谁、每人扣多少疲劳。"""
        tab = self.make_tab()
        original = planner.plan_mode

        def fake_plan_mode(mode, entries, roster, options=None):
            if mode != planner.MODE_TOWER:
                return original(mode, entries, roster, options)
            plan = planner.ModePlan(mode)
            plan.rows.append(planner.CopiedRow('残响之塔 1~3 层', (mode, 'left', 'copy', 1), ('Rover',), 6))
            plan.rows.append(planner.EmptySlot('残响之塔 4 层', (mode, 'left', 4), '没人'))
            return plan

        planner.plan_mode = fake_plan_mode
        try:
            EndgamePlanTab.calculate(tab)
        finally:
            planner.plan_mode = original
        text = tab.result.text or ''
        self.assertIn('残响之塔 1~3 层：', text)
        self.assertIn('复写，每人扣 6 疲劳', text)
        self.assertIn('残响之塔 4 层：排不上（没人）', text)

    def test_unexpected_error_writes_result(self):
        """规划真挂了也要在结果框里说话，不能又是点了没反应。"""
        tab = self.make_tab()
        original = axis_catalog.build_catalog
        axis_catalog.build_catalog = lambda **kwargs: (_ for _ in ()).throw(RuntimeError('爆了'))
        try:
            EndgamePlanTab.calculate(tab)
        finally:
            axis_catalog.build_catalog = original
        text = tab.result.text or ''
        self.assertTrue(text.startswith('配队计算失败：'), text)
        self.assertIn('爆了', text)


if __name__ == '__main__':
    unittest.main()
