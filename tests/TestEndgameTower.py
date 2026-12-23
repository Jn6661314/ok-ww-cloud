# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


"""深塔执行层融入现有底座的静态/单元验证（不实机）。

来源: coco-ww v2.0.0 / MaaWuwa-WSL2 v0.2.0 (AGPL-3.0); 移植修改 2026-12-12。
这些测试只验证符号链、离线解包、覆盖表语义，不证明实战能打通深塔。
"""
import ast
import os
import re
import unittest
from pathlib import Path
from types import SimpleNamespace

from src.endgame import team_code
from src.task.BaseCombatTask import NotInCombatException, TeamChangedException

WORK = Path(os.getcwd())
TOWER_FILES = [
    'src/task/TowerTask.py',
    'src/endgame/tower_run.py',
    'src/endgame/formation.py',
    'src/endgame/team_code.py',
]


class TestEndgameTowerBridge(unittest.TestCase):
    def test_team_changed_exception_is_base_exception(self):
        # 必须继承 BaseException: 队伍轴的 except Exception 不能吞掉换队中断。
        self.assertTrue(issubclass(TeamChangedException, BaseException))
        self.assertFalse(issubclass(TeamChangedException, Exception))
        self.assertTrue(issubclass(NotInCombatException, Exception))

    def test_override_builtin_constant(self):
        from src.char.CustomCharLoader import TEAM_CODE_OVERRIDE_BUILTIN
        self.assertEqual(TEAM_CODE_OVERRIDE_BUILTIN, 'builtin')

    def test_builtin_override_returns_builtin_class(self):
        """builtin 覆盖让 load_team_char_class 直接返回内置类，不碰队伍目录。"""
        from src.char.CustomCharLoader import load_team_char_class
        from src.char.BaseChar import BaseChar

        class DummyChar(BaseChar):
            pass

        # folder=TEAM_CODE_OVERRIDE_BUILTIN -> 立刻返回原类
        self.assertIs(
            load_team_char_class(DummyChar, ('Augsta', 'Changli', 'Verina'), 'builtin'),
            DummyChar,
        )

    def test_tower_task_imports_and_mro(self):
        from src.task.TowerTask import TowerTask
        names = [c.__name__ for c in TowerTask.__mro__]
        self.assertIn('BaseCombatTask', names)
        self.assertIn('WWOneTimeTask', names)

    def test_all_self_calls_resolve(self):
        """深塔 4 文件里所有 self.X() 都能在 TowerTask 实例上解析到。"""
        from src.task.TowerTask import TowerTask
        obj = TowerTask.__new__(TowerTask)  # 绕过 __init__, 只验方法解析
        calls = set()
        for rel in TOWER_FILES:
            text = (WORK / rel).read_text(encoding='utf-8')
            calls.update(re.findall(r'\bself\.([A-Za-z_]\w*)\s*\(', text))
        self.assertGreater(len(calls), 50)
        # HeadLibrary 的 has/image/variant_images 是 self.heads 上的, 允许排除
        allowed_indirect = {'has', 'image', 'variant_images'}
        unresolved = sorted(n for n in calls if n not in allowed_indirect and not hasattr(obj, n))
        self.assertEqual(unresolved, [], f'未解析的方法: {unresolved}')

    def test_tower_registered_in_plugin_manifest(self):
        # 任务改由 ok_coco_battle 插件注册；manifest 必须声明，启动按钮才拿得到实例。
        import json
        manifest_path = Path(__file__).resolve().parent.parent / 'ok_import' / 'ok_coco_battle' / 'manifest.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        tasks = manifest.get('tasks', [])
        names = {entry[1] for entry in tasks if isinstance(entry, (list, tuple)) and len(entry) >= 2}
        self.assertIn('TowerTask', names)


class TestEndgameTowerOfflineSeed(unittest.TestCase):
    def test_seed_unpack_and_overrides(self):
        from src.endgame.axis_catalog import load_cached_workshop_codes, workshop_entries

        codes = load_cached_workshop_codes()
        entries = workshop_entries(codes)
        downloadable = [e for e in entries if team_code.code_status(e) == team_code.CODE_DOWNLOAD]
        self.assertGreater(len(downloadable), 0)
        entry = downloadable[0]
        out = team_code.ensure_local_copy(entry)
        self.assertTrue(out.local_folder)
        self.assertEqual(out.status if hasattr(out, 'status') else team_code.code_status(out),
                         team_code.CODE_VARIANT)
        folder = Path(out.local_folder)
        self.assertTrue((folder / 'team.json').is_file())
        for member in out.members:
            self.assertTrue((folder / f'{member}.py').is_file(), f'缺轴脚本 {member}')
        overrides = team_code.build_overrides([out])
        self.assertIn(out.team_key, overrides)

    def test_missing_seed_is_not_masked(self):
        """种子里没有的轴不能假装解包成功。"""
        entry = SimpleNamespace(
            code={'filename': 'definitely_not_exists_999.zip'},
            members=('A', 'B', 'C'),
            filename='definitely_not_exists_999.zip',
            local_folder=None,
            is_live=False,
            runs_custom_code=True,
            team_key='fake',
        )
        out = team_code.ensure_local_copy(entry)
        self.assertIsNone(out.local_folder)


if __name__ == '__main__':
    unittest.main()
