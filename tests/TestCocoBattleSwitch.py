# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


"""COCO 战斗总开关：默认关（插件未修完）、关闭时回退原版战斗逻辑，显式开启才启用。"""
import importlib
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from ok.util.config import Config

from src import coco_battle
from src.gui.EndgamePlanTab import EndgamePlanTab
from src.task.MatrixTask import MatrixTask
from src.task.TowerTask import TowerTask
from src.task.WastesTask import WastesTask


class CocoBattleSwitchTest(unittest.TestCase):

    def test_defaults_to_disabled_without_config(self):
        with patch.object(coco_battle, 'og', SimpleNamespace(global_config=None)):
            self.assertFalse(coco_battle.coco_battle_enabled(None))

    def test_defaults_to_disabled_on_config_read_error(self):
        class Boom:
            def get_config(self, name):
                raise RuntimeError('boom')
        with patch.object(coco_battle, 'og', SimpleNamespace(global_config=Boom())):
            self.assertFalse(coco_battle.coco_battle_enabled(None))

    def test_missing_key_defaults_to_disabled(self):
        with patch.object(coco_battle, 'og', SimpleNamespace(
                global_config=SimpleNamespace(get_config=lambda name: {}))):
            self.assertFalse(coco_battle.coco_battle_enabled(None))

    def test_explicit_enable_relies_on_config_true(self):
        with patch.object(coco_battle, 'og', SimpleNamespace(
                global_config=SimpleNamespace(get_config=lambda name: {'Enable': True}))):
            self.assertTrue(coco_battle.coco_battle_enabled(None))

    def test_config_option_default_is_false(self):
        import config
        opt = next(o for o in config.config['global_configs']
                   if getattr(o, 'name', '') == 'COCO 战斗')
        self.assertFalse(opt.default_config['Enable'])

    def test_task_global_config_can_disable(self):
        # 用纯内存配置，避免真实 configs/COCO 战斗.json 的内容干扰断言
        # （Config 会从磁盘读，用户实际配置可能是 Enable=true）。
        in_memory = Config('COCO 战斗', {'Enable': False})
        with patch.object(in_memory, 'get', side_effect=lambda k, d=None: False if k == 'Enable' else d):
            task = SimpleNamespace(get_global_config=lambda name: in_memory)
            self.assertFalse(coco_battle.coco_battle_enabled(task))

    def test_disabled_warning_logged_once(self):
        task = SimpleNamespace(log_warning=Mock())
        self.assertTrue(coco_battle.note_coco_battle_disabled(task, '深塔'))
        self.assertFalse(coco_battle.note_coco_battle_disabled(task, '深塔'))
        task.log_warning.assert_called_once()

    def test_endgame_tasks_refuse_to_run_when_disabled(self):
        for module, cls, label in (
                ('src.task.MatrixTask', MatrixTask, '终焉矩阵'),
                ('src.task.WastesTask', WastesTask, '冥歌海墟'),
                ('src.task.TowerTask', TowerTask, '深塔')):
            with self.subTest(cls=cls.__name__), \
                    patch(f'{module}.coco_battle_enabled', return_value=False), \
                    patch(f'{module}.note_coco_battle_disabled') as note, \
                    patch('src.task.WWOneTimeTask.WWOneTimeTask.run') as base_run:
                task = object.__new__(cls)
                task.run()
                note.assert_called_once()
                self.assertEqual(note.call_args.args[1], label)
                base_run.assert_not_called()

    def test_plan_tab_refuses_to_start_when_disabled(self):
        tab = EndgamePlanTab.__new__(EndgamePlanTab)
        tab.window = Mock(return_value=None)
        with patch('src.coco_battle.coco_battle_enabled', return_value=False), \
                patch('ok.ui.qt.kit.feedback.show_toast') as toast, \
                patch('src.task.WWOneTimeTask.WWOneTimeTask.run') as base_run:
            tab._start_run_task('src.task.TowerTask', 'TowerTask', '深塔', Mock(isChecked=Mock(return_value=False)))
            toast.assert_called_once()
            base_run.assert_not_called()

    def test_browser_cloud_is_allowed_only_for_tower(self):
        tab = EndgamePlanTab.__new__(EndgamePlanTab)
        device_manager = SimpleNamespace(
            get_preferred_device=lambda: {'device': 'browser', 'imei': 'browser'}
        )
        with patch('ok.og', SimpleNamespace(device_manager=device_manager)):
            tab._guard_pc_only('深塔', allow_cloud=True)
            with self.assertRaisesRegex(RuntimeError, '不支持云游戏'):
                tab._guard_pc_only('终焉矩阵')

    def test_phone_mirror_still_blocked_for_tower(self):
        tab = EndgamePlanTab.__new__(EndgamePlanTab)
        device_manager = SimpleNamespace(
            phone_mirror_mode=True,
            get_preferred_device=lambda: {'device': 'browser', 'imei': 'browser'},
        )
        with patch('ok.og', SimpleNamespace(device_manager=device_manager)):
            with self.assertRaisesRegex(RuntimeError, '手机投屏'):
                tab._guard_pc_only('深塔', allow_cloud=True)

    def test_roster_checkbox_accepts_qt_int_state(self):
        from src.endgame.roster import RosterBook
        from src.endgame.characters import ROVER, ROVER_FORMS
        tab = EndgamePlanTab.__new__(EndgamePlanTab)
        tab.book = RosterBook()
        tab.manual_label = Mock()
        # PySide6 的 stateChanged 传进来是 int(2/0)，不是 Qt.CheckState 枚举。
        tab._toggle_used('Hsin', 2)
        self.assertTrue(tab.book.uses('Hsin'))
        self.assertIn('Hsin', tab.book.roster().owned_classes())
        tab._toggle_used('Hsin', 0)
        self.assertFalse(tab.book.uses('Hsin'))
        form = ROVER_FORMS[0]
        tab._toggle_rover_form(form, 0)
        self.assertFalse(tab.book.uses(ROVER, form))
        tab._toggle_rover_form(form, 2)
        self.assertTrue(tab.book.uses(ROVER, form))

    def test_start_tower_passes_cloud_allowance(self):
        tab = EndgamePlanTab.__new__(EndgamePlanTab)
        tab.tower_rehearsal = Mock()
        with patch.object(tab, '_start_run_task') as start:
            tab.start_tower()
            start.assert_called_once_with(
                'src.task.TowerTask', 'TowerTask', '深塔', tab.tower_rehearsal,
                allow_cloud=True,
            )

    def test_cloud_tower_task_starts_after_guard(self):
        tab = EndgamePlanTab.__new__(EndgamePlanTab)
        tab.window = Mock(return_value=None)
        tab.save_all = Mock()
        rehearsal = Mock(isChecked=Mock(return_value=False))
        task = SimpleNamespace(config={}, CONFIG_REHEARSAL=TowerTask.CONFIG_REHEARSAL)
        executor = SimpleNamespace(get_task_by_class=lambda cls: task)
        device_manager = SimpleNamespace(
            get_preferred_device=lambda: {'device': 'browser', 'imei': 'browser'}
        )
        # 只拦截深塔模块的加载；其余模块（如 tasks_page）走真实 import_module，
        # 否则 patch 解析 target 时会拿到被打桩的命名空间，找不到 task_active。
        real_import = importlib.import_module

        def fake_import(name, *args, **kwargs):
            if name == 'src.task.TowerTask':
                return SimpleNamespace(TowerTask=TowerTask)
            return real_import(name, *args, **kwargs)

        with patch('src.coco_battle.coco_battle_enabled', return_value=True), \
                patch('ok.og', SimpleNamespace(device_manager=device_manager, executor=executor)), \
                patch('importlib.import_module', side_effect=fake_import), \
                patch('ok.ui.qt.tasks.tasks_page.task_active', return_value=False), \
                patch('ok.ui.qt.tasks.tasks_page.start_task') as start_task:
            tab._start_run_task(
                'src.task.TowerTask', 'TowerTask', '深塔', rehearsal, allow_cloud=True
            )
            start_task.assert_called_once_with(task, tab)
            self.assertFalse(task.config[TowerTask.CONFIG_REHEARSAL])


if __name__ == '__main__':
    unittest.main()
