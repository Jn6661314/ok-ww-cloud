# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


"""终焉矩阵 / 冥歌海墟执行层融入现有底座的静态/单元验证（不实机）。

来源: coco-ww v2.0.0 (AGPL-3.0); 移植修改 2026-12-12。
这些测试只验证符号链、导入、覆盖表语义与注册，不证明实战能打通两个本。
"""
import os
import re
import unittest
from pathlib import Path

WORK = Path(os.getcwd())

MATRIX_FILES = [
    'src/task/MatrixTask.py',
    'src/endgame/matrix_run.py',
    'src/endgame/matrix_buffs.py',
]
WASTES_FILES = [
    'src/task/WastesTask.py',
    'src/endgame/wastes_run.py',
]


class _BridgeBase:
    task_module = None
    task_class_name = None
    files = ()
    min_calls = 30

    def test_module_imports_and_mro(self):
        import importlib
        module = importlib.import_module(self.task_module)
        task_class = getattr(module, self.task_class_name)
        names = [c.__name__ for c in task_class.__mro__]
        self.assertIn('BaseCombatTask', names)
        self.assertIn('WWOneTimeTask', names)

    def test_maa_entry(self):
        import importlib
        module = importlib.import_module(self.task_module)
        task_class = getattr(module, self.task_class_name)
        self.assertTrue(hasattr(task_class, 'maa_entry'))

    def test_rehearsal_config_exists(self):
        import importlib
        module = importlib.import_module(self.task_module)
        task_class = getattr(module, self.task_class_name)
        self.assertEqual(task_class.CONFIG_REHEARSAL, '只编队不开打')

    def test_all_self_calls_resolve(self):
        """所有 self.X() 都能在 Task 实例上解析到（允许少量间接属性）。"""
        import importlib
        module = importlib.import_module(self.task_module)
        task_class = getattr(module, self.task_class_name)
        obj = task_class.__new__(task_class)  # 绕过 __init__, 只验方法解析
        calls = set()
        for rel in self.files:
            text = (WORK / rel).read_text(encoding='utf-8')
            calls.update(re.findall(r'\bself\.([A-Za-z_]\w*)\s*\(', text))
        self.assertGreater(len(calls), self.min_calls)
        # 这些是 self.heads / self.device 等子对象上的方法, 不在 task 本身
        allowed_indirect = {
            'has', 'image', 'variant_images', 'click', 'ocr', 'send_key', 'sleep',
            'next_frame', 'screenshot', 'capture', 'info_set', 'log_info',
        }
        unresolved = sorted(n for n in calls if n not in allowed_indirect and not hasattr(obj, n))
        self.assertEqual(unresolved, [], f'{self.task_class_name} 未解析的方法: {unresolved}')

    def test_registered_in_plugin_manifest(self):
        import json
        manifest_path = Path(__file__).resolve().parent.parent / 'ok_import' / 'ok_coco_battle' / 'manifest.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        tasks = manifest.get('tasks', [])
        names = {entry[1] for entry in tasks if isinstance(entry, (list, tuple)) and len(entry) >= 2}
        self.assertIn(self.task_class_name, names)

    def test_source_attribution_header(self):
        for rel in self.files:
            text = (WORK / rel).read_text(encoding='utf-8')
            self.assertIn('coco-ww v2.0.0', text, f'{rel} 缺 AGPL 来源声明')


class TestEndgameMatrixBridge(_BridgeBase, unittest.TestCase):
    task_module = 'src.task.MatrixTask'
    task_class_name = 'MatrixTask'
    files = MATRIX_FILES
    min_calls = 60

    def test_matrix_run_pure_logic_imports(self):
        from src.endgame import matrix_run, matrix_buffs
        self.assertTrue(hasattr(matrix_run, 'MATRIX_TITLE_RE'))
        self.assertTrue(callable(matrix_buffs.resolve))


class TestEndgameWastesBridge(_BridgeBase, unittest.TestCase):
    task_module = 'src.task.WastesTask'
    task_class_name = 'WastesTask'
    files = WASTES_FILES
    min_calls = 40

    def test_wastes_run_pure_logic_imports(self):
        from src.endgame import wastes_run
        self.assertTrue(callable(wastes_run.parse_page))
        self.assertTrue(hasattr(wastes_run, 'LEVEL_RE'))

    def test_load_resist_now_real(self):
        """wastes_run 部署后 settings 的 load_resist 兜底应自动切回真实实现。"""
        from src.endgame import wastes_run
        from src.endgame.settings import load_resist
        self.assertTrue(callable(load_resist))
        self.assertTrue(callable(wastes_run.load_resist))


class TestEndgamePlanTabWiring(unittest.TestCase):
    """GUI 接线的静态校验（不实例化 Qt 控件，只验 AST）。"""

    def test_three_run_buttons_and_shared_start(self):
        import ast
        from pathlib import Path
        src = (WORK / 'src/gui/EndgamePlanTab.py').read_text(encoding='utf-8')
        tree = ast.parse(src)
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'EndgamePlanTab')
        methods = {n.name: n for n in cls.body if isinstance(n, ast.FunctionDef)}
        for name in ('start_tower', 'start_matrix', 'start_wastes'):
            self.assertIn(name, methods)
        # 三个 start_* 都应调用共用的 _start_run_task
        for name in ('start_tower', 'start_matrix', 'start_wastes'):
            calls = [n.func.attr for n in ast.walk(methods[name]) if isinstance(n, ast.Call)
                     and isinstance(n.func, ast.Attribute)]
            self.assertIn('_start_run_task', calls, f'{name} 未走共用启动路径')
        # __init__ 里三个按钮都要 connect
        init_src = ast.get_source_segment(src, methods['__init__']) or ''
        for btn in ('tower_button', 'matrix_button', 'wastes_button'):
            self.assertIn(f'self.{btn}.clicked.connect', init_src, f'{btn} 未接信号')

    def test_guard_blocks_stream_windows_and_browser(self):
        import ast
        from pathlib import Path
        src = (WORK / 'src/gui/EndgamePlanTab.py').read_text(encoding='utf-8')
        tree = ast.parse(src)
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'EndgamePlanTab')
        guard = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == '_guard_pc_only')
        guard_src = ast.get_source_segment(src, guard) or ''
        for flag in ('stream_window_mode', 'phone_mirror_mode', 'phone_mirror_engine_mode'):
            self.assertIn(flag, guard_src)
        self.assertIn("'browser'", guard_src)


class TestEndgameSharedBase(unittest.TestCase):
    def test_team_changed_exception_semantics(self):
        """矩阵/海墟的换队捕获依赖 TeamChangedException 继承 BaseException。"""
        from src.task.BaseCombatTask import TeamChangedException
        self.assertTrue(issubclass(TeamChangedException, BaseException))
        self.assertFalse(issubclass(TeamChangedException, Exception))

    def test_overrides_builtin_available(self):
        from src.endgame.team_code import TEAM_CODE_OVERRIDE_BUILTIN
        self.assertEqual(TEAM_CODE_OVERRIDE_BUILTIN, 'builtin')


if __name__ == '__main__':
    unittest.main()
