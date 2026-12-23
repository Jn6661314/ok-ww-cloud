# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


"""设置菜单搜索栏 + 云游戏配置合并进设置菜单的回归测试。

不启动真实设置页（需要完整 MainWindow 状态），只验证：
1. 匹配逻辑能按分区名/说明/配置键名/键说明命中云游戏项；
2. config.py 的云游戏配置不再标 show_at_tab（否则会被移出设置菜单）；
3. restore 部署清单包含被覆盖的 settings_page.py。
"""
import ast
import unittest
from pathlib import Path
from types import SimpleNamespace

from ok.ui.qt.settings.settings_page import _section_search_text, section_matches

ROOT = Path(__file__).resolve().parents[1]


def cloud_section():
    """模拟云游戏配置在设置页里的分区。"""
    return SimpleNamespace(
        title_label=SimpleNamespace(text=lambda: '云鸣潮兼容'),
        description_label=SimpleNamespace(text=lambda: '云鸣潮(浏览器云游戏)兼容设置'),
        group='云鸣潮兼容',
        config={'兼容模式Enable': False, '画面分辨率': '1600x900'},
        option=SimpleNamespace(
            name='云游戏',
            display_name=None,
            description='云鸣潮(浏览器云游戏)兼容设置',
            config_description={
                '兼容模式Enable': '开启后不再自动反复按 ESC，需重启 ok-ww',
                '画面分辨率': '云游戏浏览器窗口/画布分辨率，默认 1600x900',
            },
            config_type={
                '兼容模式Enable': {'group': '云鸣潮兼容'},
                '画面分辨率': {'type': 'drop_down', 'options': ['1600x900'], 'group': '云鸣潮兼容'},
            },
        ),
    )


class TestSettingsSearch(unittest.TestCase):
    def test_empty_needle_matches_everything(self):
        self.assertTrue(section_matches(cloud_section(), ''))
        self.assertTrue(section_matches(cloud_section(), '   '))

    def test_search_by_option_name(self):
        self.assertTrue(section_matches(cloud_section(), '云游戏'))

    def test_search_by_group_name(self):
        self.assertTrue(section_matches(cloud_section(), '云鸣潮兼容'))

    def test_search_by_config_key(self):
        self.assertTrue(section_matches(cloud_section(), '兼容模式'))
        self.assertTrue(section_matches(cloud_section(), '分辨率'))

    def test_search_by_key_description(self):
        self.assertTrue(section_matches(cloud_section(), '浏览器窗口'))

    def test_case_insensitive_and_unknown(self):
        section = cloud_section()
        section.option.description = 'Wuthering Waves cloud gaming'
        self.assertTrue(section_matches(section, 'CLOUD'))
        self.assertFalse(section_matches(section, '完全不存在的设置项'))

    def test_search_text_includes_keys_and_descriptions(self):
        text = _section_search_text(cloud_section())
        for needle in ('云游戏', '云鸣潮兼容', '兼容模式Enable', '画面分辨率', '1600x900'):
            self.assertIn(needle, text)

    def test_missing_attributes_do_not_break(self):
        self.assertFalse(section_matches(SimpleNamespace(), 'anything'))
        self.assertTrue(section_matches(SimpleNamespace(), ''))

    def test_cloud_config_not_shown_as_separate_tab(self):
        source = (ROOT / 'config.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                if any(isinstance(t, ast.Name) and t.id == 'cloud_config_option' for t in node.targets):
                    keywords = {kw.arg: kw.value for kw in node.value.keywords}
                    self.assertNotIn('show_at_tab', keywords,
                                     '云游戏配置必须留在设置菜单，不能再单独占 tab')
                    return
        self.fail('config.py 里找不到 cloud_config_option 定义')

    def test_restore_deploys_settings_page(self):
        source = (ROOT / 'restore.py').read_text(encoding='utf-8')
        # v4.0.1 起框架层 ok/ 整目录部署（settings_page.py 随目录一起走），不再逐文件列条目
        self.assertIn("'ok/'", source)
        self.assertTrue((ROOT / 'ok/ui/qt/settings/settings_page.py').is_file())


if __name__ == '__main__':
    unittest.main()
