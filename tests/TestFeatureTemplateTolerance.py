"""模板目录里混进不合规文件时，不能把整个 feature 系统带崩。

现场：用户报告「启动任何任务都报 Invalid template filename 'phone_target_lock.png'」。
根因是 assets/templates 里留了旧版本残留的素材（v1.10.3 起已迁到 assets/phone_ui），
而 ``_template_files`` 以前对每个文件名都 ``_parse_crop_filename`` 并直接抛
``TemplateFormatError``，于是登录/战斗/日常全部加载失败。

现在的约定：
* 目录里的坏文件被跳过并 ``logger.warning``，其余 feature 正常。
* ``crop_filename()`` 这类「我们自己生成名字」的入口仍然严格报错，
  不能因为放宽扫描而写进非法名字。
* 目录为空、目录不存在时行为不变。
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ok.feature.FeatureSet import (  # noqa: E402
    TemplateFormatError,
    _parse_crop_filename,
    _template_files,
    crop_filename,
)


class TestTemplateFolderTolerance(unittest.TestCase):
    def test_good_and_bad_files_together(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ('pick_100x50_10_10.png', 'phone_target_lock.png',
                         'my screenshot.png', 'CON.png'):
                open(os.path.join(folder, name), 'wb').close()
            parsed = _template_files(folder)
            self.assertEqual([name for name, _ in parsed], ['pick_100x50_10_10.png'])
            self.assertEqual(parsed[0][1], ('pick', 100, 50, 10, 10))

    def test_empty_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(_template_files(folder), [])

    def test_parse_still_strict_for_single_name(self):
        with self.assertRaises(TemplateFormatError):
            _parse_crop_filename('phone_target_lock.png')
        self.assertEqual(_parse_crop_filename('a_b7_20x10_3_4.png'),
                         ('a_b7', 20, 10, 3, 4))

    def test_out_of_range_crop_is_skipped_not_raised(self):
        with tempfile.TemporaryDirectory() as folder:
            open(os.path.join(folder, 'ok_10x10_0_0.png'), 'wb').close()
            open(os.path.join(folder, 'bad_10x10_10_0.png'), 'wb').close()  # x == iw
            self.assertEqual([n for n, _ in _template_files(folder)], ['ok_10x10_0_0.png'])

    def test_crop_filename_still_validates_writer(self):
        self.assertEqual(crop_filename('feat', 30, 20, 1, 2), 'feat_30x20_1_2.png')
        with self.assertRaises(TemplateFormatError):
            crop_filename('feat/name', 30, 20, 1, 2)


class TestReadFeatureCropsTolerance(unittest.TestCase):
    """内容层面的坏数据（坏图 / 几何不符 / 重名）也只跳过，不抛异常。"""

    def _png(self, path, w=40, h=20):
        import numpy as np
        import cv2
        image = np.full((h, w, 3), 128, np.uint8)
        cv2.imwrite(path, image)

    def test_bad_png_geometry_and_duplicate_are_skipped(self):
        from ok.feature.FeatureSet import read_feature_crops
        with tempfile.TemporaryDirectory() as folder:
            self._png(os.path.join(folder, 'good_40x20_0_0.png'))
            with open(os.path.join(folder, 'broken_40x20_0_0.png'), 'wb') as fh:
                fh.write(b'not a png')
            self._png(os.path.join(folder, 'small_100x100_0_0.png'), 40, 20)  # 40 <= 100，合规
            self._png(os.path.join(folder, 'oob_40x20_9_0.png'), 40, 20)      # x+40 > 40 → 跳过
            self._png(os.path.join(folder, 'copy_40x20_0_0.png'), 40, 20)     # 不算重名
            features, boxes, _w, _h, keys = read_feature_crops(folder)
            self.assertEqual(set(features), {'good', 'small', 'copy'})
            self.assertNotIn('broken', features)
            self.assertNotIn('oob', features)

    def test_duplicate_category_keeps_first(self):
        from ok.feature.FeatureSet import read_feature_crops
        with tempfile.TemporaryDirectory() as folder:
            self._png(os.path.join(folder, 'a_40x20_0_0.png'))
            self._png(os.path.join(folder, 'a_40x20_1_1.png'))  # 同名类别、不同裁剪位置
            features, _boxes, _w, _h, _keys = read_feature_crops(folder)
            self.assertIn('a', features)
            self.assertEqual(list(features), ['a'])


if __name__ == '__main__':
    unittest.main()
