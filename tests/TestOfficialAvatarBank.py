# -*- coding: utf-8 -*-
"""官方头像库(ORB 定身份)的回归测试。

用仓库/working 里真实落盘的 ``assets/phone_ui/official_avatars`` 当头图纸:
把某张官方头像缩一半、加噪点、换个底色当作"投屏截出来的槽位图", 看能不能认回
自己, 并且白名单能挡住别人。真机实测的判别力(同角色 34~77 内点, 不同角色 <=4)
靠的就是这套特征比对, 所以这里必须真跑 cv2 而不是造假数据。
"""

import os
import sys
import unittest

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src import android_official_avatars as off  # noqa: E402
from src import android_team_avatars as ava  # noqa: E402


def _assets_dir():
    work = os.environ.get('OKWW_WORK')
    for base in ([work] if work else []) + [ROOT]:
        path = os.path.join(base, 'assets', 'phone_ui', 'official_avatars')
        if os.path.isdir(path):
            return path
    return None


class TestOfficialAvatarBank(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = _assets_dir()
        if not cls.folder:
            raise unittest.SkipTest('没有 assets/phone_ui/official_avatars')
        cls.bank = off.OfficialAvatarBank(cls.folder)
        cls.bank.load()

    def test_bank_has_current_roster(self):
        names = set(self.bank.names())
        self.assertGreaterEqual(len(names), 40)
        # 用户当前编队的三个人必须在库里(否则白名单永远认不出来)
        for want in ('char_aemeath', 'char_denia', 'char_verina'):
            self.assertIn(want, names)

    def test_identify_self_from_half_size_noisy_crop(self):
        rng = np.random.default_rng(7)
        for name in ('char_aemeath', 'char_denia', 'char_verina'):
            path = os.path.join(self.folder, name + '.png')
            icon = cv2.imread(path, cv2.IMREAD_UNCHANGED)
            self.assertIsNotNone(icon, path)
            if icon.shape[2] == 4:
                alpha = icon[:, :, 3:4].astype(np.float32) / 255.0
                icon = (icon[:, :, :3].astype(np.float32) * alpha
                        + 35 * (1 - alpha)).astype(np.uint8)
            small = cv2.resize(icon, (icon.shape[1] // 2, icon.shape[0] // 2),
                               interpolation=cv2.INTER_AREA)
            noisy = np.clip(small.astype(np.float32)
                            + rng.normal(0, 4, small.shape), 0, 255).astype(np.uint8)
            found = self.bank.identify(noisy)
            self.assertIsNotNone(found, name)
            self.assertEqual(found['name'], name)
            self.assertEqual(found['source'], 'official')
            self.assertGreaterEqual(found['inliers'], off.MIN_INLIERS)

    def test_allowed_filter_blocks_others(self):
        path = os.path.join(self.folder, 'char_aemeath.png')
        icon = cv2.imread(path, cv2.IMREAD_UNCHANGED)
        if icon.shape[2] == 4:
            alpha = icon[:, :, 3:4].astype(np.float32) / 255.0
            icon = (icon[:, :, :3].astype(np.float32) * alpha
                    + 35 * (1 - alpha)).astype(np.uint8)
        small = cv2.resize(icon, (128, 128), interpolation=cv2.INTER_AREA)
        # 白名单里只有别人 -> 必须认不出来, 绝不能返回爱弥斯
        self.assertIsNone(self.bank.identify(small, allowed=['Denia', 'Verina']))
        # 白名单里有她 -> 认得出来
        got = self.bank.identify(small, allowed=['Denia', 'Aemeath'])
        self.assertEqual(got['name'], 'char_aemeath')

    def test_blank_crop_is_never_matched(self):
        blank = np.full((140, 120, 3), 90, np.uint8)
        self.assertIsNone(self.bank.identify(blank))

    def test_read_team_prefers_official_bank(self):
        """read_team 传了 official 时, 官方库的结果优先于模板排名。"""
        path = os.path.join(self.folder, 'char_aemeath.png')
        icon = cv2.imread(path, cv2.IMREAD_UNCHANGED)
        if icon.shape[2] == 4:
            alpha = icon[:, :, 3:4].astype(np.float32) / 255.0
            icon = (icon[:, :, :3].astype(np.float32) * alpha
                    + 35 * (1 - alpha)).astype(np.uint8)
        crop = cv2.resize(icon, (110, 120), interpolation=cv2.INTER_AREA)
        found = ava.identify_slot_in(crop, ['Aemeath', 'Denia'], official=self.bank)
        self.assertIsNotNone(found)
        self.assertEqual(found['name'], 'char_aemeath')
        self.assertEqual(found['source'], 'official')


if __name__ == '__main__':
    unittest.main()
