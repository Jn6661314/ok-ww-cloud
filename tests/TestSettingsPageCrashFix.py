# -*- coding: utf-8 -*-
"""设置页空白 + 重复页签回归测试（2026-12-19 实机 bug）。

Bug 1：config.py 云游戏配置给整数项写了 'type': 'int'，但 ok-script 的
config_editor 不认识该显式类型（int 靠默认值自动推断为 NumberEditor），
构造设置页时抛 ValueError: Unknown config type 'int' → 整页空白。

Bug 2：配置备份/迁移已内嵌到「设置」页并可搜索，但 custom_tabs 仍单独注册
UserDataTab，导致「游戏」分组多出一个重复页签。

用 AST 解析 config.py，不依赖完整框架启动。
"""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def parse_config():
    return ast.parse((ROOT / 'config.py').read_text(encoding='utf-8'))


def find_dict_literal(node, key_hint):
    """找到包含 key_hint 字符串的 dict 字面量（AST 节点）。"""
    for n in ast.walk(node):
        if isinstance(n, ast.Dict):
            for k in n.keys:
                if isinstance(k, ast.Constant) and k.value == key_hint:
                    return n
    return None


def dict_str_value(d, key):
    for k, v in zip(d.keys, d.values):
        if isinstance(k, ast.Constant) and k.value == key:
            out = []
            for sub in ast.walk(v):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                    out.append(sub.value)
            return out
    return []


class TestSettingsPageCrashFix(unittest.TestCase):
    def test_no_illegal_int_type_in_cloud_config(self):
        """云游戏配置里不能有 'type': 'int'（会让整个设置页构造失败）。"""
        tree = parse_config()
        # 全局禁止任何 config_type 用 'type': 'int'（编辑器不支持）
        found = []
        for n in ast.walk(tree):
            if isinstance(n, ast.Dict):
                for k, v in zip(n.keys, n.values):
                    if isinstance(k, ast.Constant) and k.value == 'type' \
                            and isinstance(v, ast.Constant) and v.value == 'int':
                        found.append(n)
        self.assertEqual([], found,
                         "config.py 里仍有 'type': 'int'，设置页会抛 ValueError 空白")

    def test_nest_retry_keys_use_number_editor(self):
        """聚落重锁超时/次数仍分组显示，但不声明非法 type。"""
        tree = parse_config()
        # 找到 config_type 那个 dict：它的某个 key 是 '聚落重锁超时(秒)'，
        # 且对应 value 是含 'group' 的 dict（default_config 里对应值是 int）。
        target = None
        for n in ast.walk(tree):
            if not isinstance(n, ast.Dict):
                continue
            for k, v in zip(n.keys, n.values):
                if not (isinstance(k, ast.Constant) and k.value == '聚落重锁超时(秒)'):
                    continue
                if isinstance(v, ast.Dict):
                    target = v
                    break
            if target is not None:
                break
        self.assertIsNotNone(target, '找不到云游戏 config_type 中聚落重锁的定义')
        vals = [c.value for c in ast.walk(target)
                if isinstance(c, ast.Constant) and isinstance(c.value, str)]
        self.assertIn('聚落/4C 刷声骸', vals, '聚落重锁项应保留分组')
        self.assertNotIn('int', vals, '不应声明 type=int')

    def test_userdata_tab_not_in_custom_tabs(self):
        """配置备份/迁移不应再作为独立页签注册（设置页已内嵌）。"""
        tree = parse_config()
        d = find_dict_literal(tree, 'src.gui.UserDataTab')
        self.assertIsNone(d, 'custom_tabs 仍注册了 UserDataTab，会出现重复页签')

    def test_settings_page_still_embeds_userdata_actions(self):
        """设置页仍需内嵌 UserDataActions，保证备份功能没被一起删掉。"""
        text = (ROOT / 'ok/ui/qt/settings/settings_page.py').read_text(encoding='utf-8')
        self.assertIn('UserDataActions', text)
        self.assertIn('_add_userdata_section', text)


if __name__ == '__main__':
    unittest.main()
