"""COCO 战斗总开关：默认关（插件未修完）、关闭时回退原版战斗逻辑，显式开启才启用。"""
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


if __name__ == '__main__':
    unittest.main()
