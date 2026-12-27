"""投屏下周常「第二天起」的祝福页处理。

实机流程：结算点「进入下一天」-> 新一天开局又要选祝福 -> 阶段目标确认 -> 开始游戏。
修改前这条链路只在首次进入前跑一次（`_phone_prepare_garden_start`），进入 while
循环后祝福页只认 PC 的 `garden_start_game` 模板并走 1920x1080 固定坐标，投屏下
模板失配就一直卡在祝福页。这里锁住修复后的行为：

  1. 循环里认到「选择祝福 / 开始游戏」文字 -> 走 OCR 五步，不点 PC 固定坐标；
  2. 认不到就什么都不点（空闲轮不能乱点）；
  3. `_choose_first_blessing` 在投屏下绝不点 1920x1080 的三个固有点。
"""

import os
import sys
import unittest
from types import SimpleNamespace

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
os.chdir(WORK)
sys.path.insert(0, WORK)

from src.task.GardenTask import GardenTask  # noqa: E402


def box(name, x, y):
    return SimpleNamespace(name=name, x=x, y=y, width=60, height=30)


class _FakeGarden:
    """把 GardenTask 需要的几个 self.* 换成记录器, 不碰设备。"""

    def __init__(self, phone=True, screen_texts=None):
        self._phone = phone
        self.touch = SimpleNamespace(is_phone_mirror=phone)
        self.screen_texts = screen_texts or {}
        self.clicks = []
        self.ocr_calls = []

    # --- 被 GardenTask 调用的接口 ---
    def _is_phone_mirror(self):
        return GardenTask._is_phone_mirror(self)

    def ocr(self, x1, y1, x2, y2, match=None, name=None, **kwargs):
        self.ocr_calls.append(name)
        texts = self.screen_texts.get(name) or []
        return [box(text, 100, 100) for text in texts]

    def click(self, *args, **kwargs):
        self.clicks.append({'args': args, 'kwargs': kwargs})

    def log_info(self, *args, **kwargs):
        pass

    def log_warning(self, *args, **kwargs):
        pass

    def tr(self, text, **kwargs):
        return text

    def sleep(self, *args, **kwargs):
        pass


class PhoneNextDayBlessingTest(unittest.TestCase):

    def _task(self, **kwargs):
        fake = _FakeGarden(**kwargs)
        # 只借用 GardenTask 的方法（未绑定），状态由 _FakeGarden 提供
        for method in ('_phone_prepare_next_day', '_phone_prepare_garden_start',
                       '_choose_first_blessing', '_is_phone_mirror'):
            setattr(fake, method, getattr(GardenTask, method).__get__(fake, _FakeGarden))
        return fake

    def test_next_day_blessing_uses_ocr_when_blessing_page_shown(self):
        task = self._task(screen_texts={
            'garden_next_day_probe': ['选择祝福'],
            'garden_choose_blessing': ['选择祝福'],
            'garden_blessing': ['祝福·疾风'],
            'garden_confirm': ['确认'],
            'garden_start_game_text': ['开始游戏'],
        })
        self.assertTrue(task._phone_prepare_next_day())
        names = [call['kwargs'].get('name') for call in task.clicks]
        self.assertIn('garden_blessing', names, '第二天起必须重新选祝福')
        self.assertIn('garden_start_game_text', names, '必须点到开始游戏')

    def test_empty_screen_clicks_nothing(self):
        task = self._task(screen_texts={})
        self.assertFalse(task._phone_prepare_next_day())
        self.assertEqual(task.clicks, [], '空闲轮不能乱点')

    def test_probe_runs_before_full_sequence(self):
        task = self._task(screen_texts={})
        task._phone_prepare_next_day()
        self.assertEqual(task.ocr_calls, ['garden_next_day_probe'],
                         '探针没命中就不该继续跑五步 OCR')

    def test_first_blessing_never_uses_pc_fixed_points_on_phone(self):
        task = self._task(screen_texts={
            'garden_choose_blessing': ['选择祝福'],
            'garden_blessing': ['祝福·疾风'],
            'garden_start_game_text': ['开始游戏'],
        })
        task._choose_first_blessing()
        fixed = {(round(965 / 1920, 4), round(860 / 1080, 4)),
                 (round(700 / 1920, 4), round(666 / 1080, 4)),
                 (round(1600 / 1920, 4), round(900 / 1080, 4))}
        for call in task.clicks:
            args = call['args']
            self.assertGreater(len(args), 0)
            first = args[0]
            self.assertFalse(isinstance(first, (int, float)),
                             f'投屏下不能点固定比例坐标: {call}')

    def test_pc_path_still_uses_fixed_points(self):
        task = self._task(phone=False, screen_texts={})
        task._choose_first_blessing()
        self.assertEqual(len(task.clicks), 3, 'PC 分支行为不变')


if __name__ == '__main__':
    unittest.main()
