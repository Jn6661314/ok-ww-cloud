# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


"""手机投屏队伍栏识别: 血条定位槽位 + 手机头像多变体模板。

这些用例全部是纯图像计算(不碰抓屏/任务对象), 用合成帧构造"队伍栏",
保证换手机/换分辨率也能定位, 并且"出战放大"和"非出战"两种姿态都能认。
"""
import importlib.util
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

# 直接按文件路径加载: 测试套件里别的用例会把部署目录(working)塞到 sys.path
# 最前面, ``from src import ...`` 拿到的是 working 里的 src, 未必含新模块。
_MODULE_PATH = Path(__file__).resolve().parents[1] / 'src' / 'android_team_avatars.py'
_spec = importlib.util.spec_from_file_location('android_team_avatars_for_test', _MODULE_PATH)
ava = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ava)


def _frame(width=2400, height=1080):
    """深色底 + 右侧渐变背景, 模拟投屏归一化帧。"""
    frame = np.full((height, width, 3), 40, dtype=np.uint8)
    gradient = np.tile(np.linspace(30, 90, width, dtype=np.uint8), (height, 1))
    frame[:, :, 1] = gradient
    return frame


def _draw_bar(frame, bar_y, bar_cx, length):
    half = length // 2
    x0, x1 = int(bar_cx - half), int(bar_cx + half)
    frame[int(bar_y) - 1:int(bar_y) + 2, x0:x1] = (235, 238, 240)
    return frame


def _textured(seed, height, width):
    rng = np.random.default_rng(seed)
    return rng.integers(60, 220, size=(height, width, 3), dtype=np.uint8)


def _draw_avatar(frame, bar_y, bar_cx, seed, scale=1.0):
    """在血条上方画一块有纹理的"立绘", 不同 seed 纹理不同。"""
    rng = np.random.default_rng(seed)
    h = int(120 * scale)
    w = int(90 * scale)
    patch = rng.integers(60, 220, size=(h, w, 3), dtype=np.uint8)
    y0 = int(bar_y - 10 - h)
    x0 = int(bar_cx - w // 2)
    frame[y0:y0 + h, x0:x0 + w] = patch
    return frame


def _team_frame(seeds=(1, 2), big_index=None, bar_ys=(320, 458), bar_cx=2165, length=96):
    frame = _frame()
    for index, (seed, bar_y) in enumerate(zip(seeds, bar_ys)):
        scale = 1.25 if index == big_index else 1.0
        _draw_avatar(frame, bar_y, bar_cx, seed, scale)
    # 血条最后画: 出战立绘会被放大到盖住上一条血条的 y, 先画立绘才能保证
    # 每个队员的血条都在(真实游戏里血条永远在最上层)。
    for bar_y in bar_ys[:len(seeds)]:
        _draw_bar(frame, bar_y, bar_cx, length)
    return frame


class FindSlotBarsTest(unittest.TestCase):
    def setUp(self):
        # 合成帧是按出厂区域画的；本机若校准过队伍栏区域, configs 里的
        # phone_mirror_team_bar_region.json 会在 find_slot_bars 里覆盖扫描范围,
        # 让第三、四条血条落到范围外。这组用例固定用出厂区域。
        self._saved = (ava.STRIP_X, ava.STRIP_Y, ava._REGION_LOADED)
        ava.STRIP_X = ava.DEFAULT_STRIP_X
        ava.STRIP_Y = ava.DEFAULT_STRIP_Y
        ava._REGION_LOADED = True

    def tearDown(self):
        ava.STRIP_X, ava.STRIP_Y, ava._REGION_LOADED = self._saved

    def test_two_bars_found_in_order(self):
        frame = _team_frame()
        bars = ava.find_slot_bars(frame)
        self.assertEqual(len(bars), 2)
        self.assertLess(bars[0][0], bars[1][0])

    def test_bars_found_over_bright_saturated_background(self):
        # 实机 2026-12-15: 右侧是金色草地 + 青色晶体, 老写法"每行取最长亮段"
        # 被背景抢走, 两条血条一条都找不到。饱和的高亮背景不该影响血条。
        frame = _team_frame()
        h, w = frame.shape[:2]
        frame[int(0.10 * h):int(0.80 * h), int(0.82 * w):] = (20, 150, 235)  # 金色草
        frame[int(0.40 * h):int(0.52 * h), int(0.93 * w):] = (235, 200, 60)  # 青色晶体
        for bar_y, bar_cx in ((320, 2165), (458, 2165)):
            _draw_bar(frame, bar_y, bar_cx, 96)
        bars = ava.find_slot_bars(frame)
        self.assertEqual(len(bars), 2, bars)
        self.assertAlmostEqual(bars[0][0], 320, delta=2)
        self.assertAlmostEqual(bars[1][0], 458, delta=2)

    def test_bright_white_panel_is_not_a_bar(self):
        # 一大块近白面板(尺寸远超血条)不能被当成血条。
        frame = _team_frame(seeds=(1,))
        h, w = frame.shape[:2]
        frame[int(0.55 * h):int(0.75 * h), int(0.86 * w):int(0.99 * w)] = 245
        bars = ava.find_slot_bars(frame)
        self.assertEqual(len(bars), 1, bars)
        self.assertAlmostEqual(bars[0][0], 320, delta=2)

    def test_short_energy_bar_is_dropped(self):
        frame = _team_frame()
        # 一条明显更短的亮线(能量条/等级条), 不能顶掉真血条
        frame[411:414, 2120:2197] = (235, 238, 240)
        bars = ava.find_slot_bars(frame)
        self.assertEqual(len(bars), 2)
        self.assertAlmostEqual(bars[0][0], 320, delta=3)

    def test_no_bars_on_empty_frame(self):
        self.assertEqual(ava.find_slot_bars(_frame()), [])

    def test_bar_count_equals_team_size(self):
        frame = _team_frame(seeds=(1, 2, 3), bar_ys=(280, 418, 556))
        self.assertEqual(len(ava.find_slot_bars(frame)), 3)


class VariantStoreTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix='okww_ava_')
        self.store = ava.AvatarTemplateStore(self.folder)

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def test_first_save_is_plain_name(self):
        patch = _frame(120, 120)
        path = self.store.save('char_lupa', patch)
        self.assertTrue(path and os.path.basename(path) == 'char_lupa.png')

    def test_duplicate_is_skipped(self):
        # 必须有纹理: 纯渐变背景没有任何边缘, 相似度无从谈起(不能当重复样本)
        patch = _textured(5, 120, 120)
        self.assertIsNotNone(self.store.save('char_lupa', patch))
        self.assertIsNone(self.store.save('char_lupa', patch.copy()))
        self.assertEqual(len(self.store.variants('char_lupa')), 1)

    def test_different_variant_is_appended(self):
        first = _team_frame(seeds=(1,), big_index=None)[:120, 2000:2120]
        second = _team_frame(seeds=(7,), big_index=None)[:120, 2000:2120]
        self.assertIsNotNone(self.store.save('char_lupa', first))
        path = self.store.save('char_lupa', second)
        self.assertTrue(path and os.path.basename(path) == 'char_lupa#2.png')
        self.assertEqual(len(ava.AvatarTemplateStore(self.folder).variants('char_lupa')), 2)

    def test_force_overwrites_oldest_when_full(self):
        for seed in range(1, ava.MAX_VARIANTS + 1):
            self.assertIsNotNone(self.store.save('char_lupa', _textured(seed, 120, 120)))
        self.assertIsNone(self.store.save('char_lupa', _textured(99, 120, 120)))
        path = self.store.save('char_lupa', _textured(99, 120, 120), force=True)
        self.assertTrue(path and os.path.exists(path))
        self.assertEqual(os.path.basename(path), 'char_lupa.png')
        self.assertEqual(len(ava.AvatarTemplateStore(self.folder).variants('char_lupa')),
                         ava.MAX_VARIANTS)

    def test_variant_filename_parsing(self):
        self.store.save('char_lupa', _team_frame(seeds=(1,))[:120, 2000:2120])
        os.makedirs(self.folder, exist_ok=True)
        cv2.imwrite(os.path.join(self.folder, 'char_lupa#3.png'),
                    _team_frame(seeds=(9,))[:120, 2000:2120])
        self.assertEqual(sorted(ava.AvatarTemplateStore(self.folder).names()),
                         ['char_lupa'])
        self.assertEqual(len(ava.AvatarTemplateStore(self.folder).variants('char_lupa')), 2)


class ReadTeamTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix='okww_ava_')
        self.store = ava.AvatarTemplateStore(self.folder)

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def _learn(self, frame, names):
        bars = ava.find_slot_bars(frame)
        for bar, name in zip(bars, names):
            ava.learn_slot(frame, bar, name, self.store)

    def test_empty_store_returns_none_names(self):
        slots = ava.read_team(_team_frame(), self.store)
        self.assertEqual([s['name'] for s in slots], [None, None])
    def test_identifies_learned_team(self):
        frame = _team_frame(seeds=(1, 2))
        self._learn(frame, ['char_lupa', 'char_chisa'])
        self.assertEqual([s['name'] for s in ava.read_team(frame, self.store)],
                         ['char_lupa', 'char_chisa'])

    def test_current_slot_grown_still_identified(self):
        """出战角色头像会被放大, 学过两种姿态后仍要认出来。"""
        small = _team_frame(seeds=(1, 2))
        big = _team_frame(seeds=(1, 2), big_index=1)
        self._learn(small, ['char_lupa', 'char_chisa'])
        self._learn(big, ['char_lupa', 'char_chisa'])
        names = [s['name'] for s in ava.read_team(big, self.store)]
        self.assertEqual(names, ['char_lupa', 'char_chisa'])

    def test_unknown_character_is_not_guessed(self):
        self._learn(_team_frame(seeds=(1, 2)), ['char_lupa', 'char_chisa'])
        stranger = _team_frame(seeds=(11, 12))
        names = [s['name'] for s in ava.read_team(stranger, self.store)]
        self.assertEqual(names, [None, None])


class PcFaceBankTest(unittest.TestCase):
    """电脑端 char_* 素材: 缩放必须按模板自身的截取分辨率换算。"""

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix='okww_pc_')

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def _write_template(self, name, capture_w, texture):
        cv2.imwrite(os.path.join(self.folder, f'{name}_{capture_w}x{capture_w // 2}_10_10.png'),
                    texture)

    def test_parses_name_and_capture_width(self):
        self._write_template('char_aaa', 3840, _textured(1, 40, 40))
        self._write_template('char_bbb', 1920, _textured(2, 30, 30))
        self._write_template('char_1_text', 1920, _textured(3, 14, 16))
        bank = ava.PcFaceBank(self.folder)
        self.assertEqual(len(bank), 2)  # char_N_text 不算角色

    def test_alias_map_merges_variants(self):
        self._write_template('char_ccc', 3840, _textured(4, 40, 40))
        self._write_template('char_ccc2', 1920, _textured(5, 30, 30))
        bank = ava.PcFaceBank(self.folder, {'char_ccc2': 'char_ccc'})
        self.assertEqual(len(bank.scores(_textured(6, 200, 200), 2400)), 1)

    def test_scale_follows_capture_resolution(self):
        """4K 截的模板在 2400 宽的帧里对 0.625 倍, 1080p 截的要 1.25 倍。"""
        texture_4k = _textured(7, 64, 64)
        texture_1080 = _textured(8, 40, 40)
        self._write_template('char_4k', 3840, texture_4k)
        self._write_template('char_1080', 1920, texture_1080)

        frame_w = 2400
        scene = np.full((400, 400, 3), 60, np.uint8)
        big = cv2.resize(texture_4k, None, fx=frame_w / 3840, fy=frame_w / 3840,
                         interpolation=cv2.INTER_AREA)
        scene[40:40 + big.shape[0], 60:60 + big.shape[1]] = big
        small = cv2.resize(texture_1080, None, fx=frame_w / 1920, fy=frame_w / 1920,
                           interpolation=cv2.INTER_CUBIC)
        scene[240:240 + small.shape[0], 260:260 + small.shape[1]] = small

        bank = ava.PcFaceBank(self.folder)
        gray = cv2.cvtColor(scene, cv2.COLOR_BGR2GRAY)
        ranked = bank.scores(gray, frame_w)
        names = [name for _, name, _ in ranked]
        self.assertIn('char_4k', names)
        self.assertIn('char_1080', names)
        scales = {name: scale for _, name, scale in ranked}
        self.assertAlmostEqual(scales['char_4k'], 0.625, delta=0.03)
        self.assertAlmostEqual(scales['char_1080'], 1.25, delta=0.04)


class IdentifySlotTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix='okww_pcbank_')

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def test_identify_uses_pc_bank(self):
        texture = _textured(11, 64, 64)
        cv2.imwrite(os.path.join(self.folder, 'char_aaa_3840x2160_10_10.png'), texture)
        cv2.imwrite(os.path.join(self.folder, 'char_bbb_3840x2160_10_10.png'), _textured(12, 64, 64))
        bank = ava.PcFaceBank(self.folder)
        scene = np.full((300, 300, 3), 50, np.uint8)
        scaled = cv2.resize(texture, None, fx=0.625, fy=0.625, interpolation=cv2.INTER_AREA)
        scene[60:60 + scaled.shape[0], 70:70 + scaled.shape[1]] = scaled
        found = ava.identify_slot(scene, None, bank, frame_width=2400)
        self.assertIsNotNone(found)
        self.assertEqual(found['name'], 'char_aaa')


class CurrentSlotIndexTest(unittest.TestCase):
    def test_detects_enlarged_slot(self):
        self.assertEqual(ava.current_slot_index([1.0, 1.25]), 1)

    def test_returns_none_when_all_equal(self):
        self.assertIsNone(ava.current_slot_index([1.0, 1.02]))

    def test_returns_none_with_single_slot(self):
        self.assertIsNone(ava.current_slot_index([1.0]))


if __name__ == '__main__':
    unittest.main()
