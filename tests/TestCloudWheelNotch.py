# 云游戏页面只把一条滚轮事件当成一下滚轮, 单事件 500px 会让列表几乎不滚。
# 这里锁住 browser 交互层「拆成多格小位移」的行为。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)

import asyncio
import unittest
from types import SimpleNamespace

from ok.device.interaction_methods.browser import BrowserInteraction


class FakeMouse:

    def __init__(self):
        self.wheels = []
        self.moves = []

    async def move(self, x, y, steps=1):
        self.moves.append((x, y, steps))

    async def wheel(self, delta_x, delta_y):
        self.wheels.append((delta_x, delta_y))


class TestBrowserScrollNotch(unittest.TestCase):

    def make_interaction(self, lock_real=False):
        mouse = FakeMouse()
        page = SimpleNamespace(mouse=mouse)

        async def run(coro):
            return await coro

        capture = SimpleNamespace(page=page, run_in_loop=lambda coro: asyncio.run(coro))
        interaction = BrowserInteraction(capture)
        interaction._pointer_lock_real = lambda: lock_real
        return interaction, mouse

    def test_wheel_down_is_split_into_notches(self):
        interaction, mouse = self.make_interaction()

        interaction.scroll(960, 540, 5)

        self.assertEqual([(960, 540, 1)], mouse.moves)
        self.assertEqual(5, len(mouse.wheels))
        self.assertEqual(-500, sum(delta for _, delta in mouse.wheels))
        self.assertTrue(all(abs(delta) <= BrowserInteraction.WHEEL_NOTCH for _, delta in mouse.wheels))

    def test_wheel_up_keeps_direction(self):
        interaction, mouse = self.make_interaction()

        interaction.scroll(960, 540, -3)

        self.assertEqual(3, len(mouse.wheels))
        self.assertEqual(300, sum(delta for _, delta in mouse.wheels))
        self.assertTrue(all(delta > 0 for _, delta in mouse.wheels))

    def test_zero_amount_sends_no_wheel(self):
        interaction, mouse = self.make_interaction()

        interaction.scroll(960, 540, 0)

        self.assertEqual([], mouse.wheels)

    def test_huge_amount_is_capped_but_keeps_total(self):
        interaction, mouse = self.make_interaction()

        interaction.scroll(960, 540, 100)

        self.assertEqual(BrowserInteraction.WHEEL_NOTCH_MAX, len(mouse.wheels))
        self.assertEqual(-10000, sum(delta for _, delta in mouse.wheels))

    def test_scroll_without_coordinates_skips_the_move(self):
        interaction, mouse = self.make_interaction()

        interaction.scroll(-1, -1, 1)

        self.assertEqual([], mouse.moves)
        self.assertEqual(-100, sum(delta for _, delta in mouse.wheels))

    def test_real_lock_still_walks_the_pointer_in_steps(self):
        interaction, mouse = self.make_interaction(lock_real=True)

        interaction.scroll(1200, 900, 1)

        self.assertEqual(1, len(mouse.moves))
        self.assertGreater(mouse.moves[0][2], 1)


if __name__ == '__main__':
    unittest.main()
