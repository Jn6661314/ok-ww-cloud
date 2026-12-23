# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


"""定制层适配的自动打本规划：手动配队能进计划、工坊底座缺失时安全降级、GUI 可导入。

coco 原版规划逻辑的 88 项单测见 TestEndgamePlanner/Roster/LastRuns；
这里只补我们这条定制分支特有的部分（不引入 coco 工坊/变体底座）。
"""
import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from src.endgame import axis_catalog, planner
from src.endgame.characters import all_characters, zh_name
from src.endgame.roster import Roster
from src.endgame.settings import OPTIONS_DEFAULT, plan_options


class EndgameCustomTest(unittest.TestCase):
    def setUp(self):
        self.entries = axis_catalog.build_catalog(include_local=False, include_native=True)
        self.roster = Roster()
        for name in ('Aemeath', 'Linnai', 'Mornye', 'Verina', 'Sanhua', 'Camellya'):
            if name in all_characters():
                self.roster.set_owned(name)
                self.roster.set_chain(name, 6)

    def test_native_catalog_usable_without_workshop(self):
        natives = axis_catalog.native_entries()
        self.assertGreater(len(natives), 0)
        self.assertTrue(all(entry.runs_custom_code is False for entry in natives))
        self.assertTrue(all(entry.source == axis_catalog.SOURCE_NATIVE for entry in natives))
        self.assertTrue(any(entry.source == axis_catalog.SOURCE_NATIVE for entry in self.entries))

    def test_refresh_workshop_is_noop_in_custom_build(self):
        # 不联网、不误删已有缓存；工坊轴来自随包的离线种子，不走 refresh。
        self.assertEqual(axis_catalog.refresh_workshop_codes(), 0)
        self.assertGreater(sum(1 for e in self.entries if e.source == axis_catalog.SOURCE_WORKSHOP), 0)

    def test_manual_team_is_honored(self):
        team = ('Aemeath', 'Linnai', 'Mornye')
        value = planner.team_value(team)
        slot = planner.slot_id((planner.MODE_TOWER, planner.TOWER_MIDDLE, 4))
        options = plan_options(dict(OPTIONS_DEFAULT), planner.MODE_TOWER)
        options.teams = {slot: value}
        plan = planner.plan_mode(planner.MODE_TOWER, self.entries, self.roster, options)
        picked = {row.key: row for row in plan.picks}
        self.assertIn((planner.MODE_TOWER, planner.TOWER_MIDDLE, 4), picked)
        row = picked[(planner.MODE_TOWER, planner.TOWER_MIDDLE, 4)]
        self.assertEqual(tuple(row.candidate.members), team)
        self.assertTrue(row.manual)

    def test_all_three_modes_plan_without_execution_modules(self):
        # 未引入 wastes_run / TeamVariants / Workshop / 打本 Task，规划仍要能出结果。
        for mode in (planner.MODE_TOWER, planner.MODE_MATRIX, planner.MODE_WASTES):
            options = plan_options(dict(OPTIONS_DEFAULT), mode)
            plan = planner.plan_mode(mode, self.entries, self.roster, options)
            self.assertGreater(len(plan.picks), 0, mode)
            for row in plan.picks:
                self.assertEqual(len(row.candidate.members), 3)
                self.assertTrue(row.candidate.usable)

    def test_plan_tab_imports(self):
        from src.gui.EndgamePlanTab import _all_slots
        slots = _all_slots()
        self.assertIn(f'{planner.MODE_TOWER}|{planner.TOWER_MIDDLE}|4', slots)
        self.assertIn(f'{planner.MODE_WASTES}|9|upper', slots)
        self.assertGreater(len(slots), 50)


if __name__ == '__main__':
    unittest.main()
