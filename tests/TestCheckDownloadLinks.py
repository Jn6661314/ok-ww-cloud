"""tools/check_download_links.py 的单元测试（只测纯函数，不访问网络）。"""

import os
import sys

WORK = os.environ.get(
    'OKWW_WORK',
    r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
if not os.path.isdir(WORK):
    WORK = os.environ.get('OKWW_WORK', os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(WORK)
sys.path.insert(0, WORK)

import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / 'tools'))

import check_download_links as links  # noqa: E402


class ShapeTest(unittest.TestCase):
    def test_truncated_baidu_id_is_dead(self):
        self.assertFalse(links.shape_ok('https://pan.baidu.com/s/1hdb_xhYkJqwOLQ'))

    def test_normal_baidu_id_is_ok(self):
        self.assertTrue(links.shape_ok('https://pan.baidu.com/s/1faot6HdV_PhcGAKEdNrohQ?pwd=9r4l'))

    def test_quark_id(self):
        self.assertTrue(links.shape_ok('https://pan.quark.cn/s/655d16c907b6'))
        self.assertFalse(links.shape_ok('https://pan.quark.cn/s/abc'))


class ClassifyTest(unittest.TestCase):
    def test_404_is_dead(self):
        self.assertEqual(links.classify('baidu', 404, ''), 'dead')

    def test_baidu_password_page_is_ok(self):
        self.assertEqual(links.classify('baidu', 200, '<div>请输入提取码</div>'), 'ok')

    def test_baidu_error_page_is_dead(self):
        self.assertEqual(links.classify('baidu', 200, '你访问的页面不存在'), 'dead')

    def test_quark_page_is_ok(self):
        self.assertEqual(links.classify('quark', 200, '保存到网盘'), 'ok')

    def test_other_status_is_unknown(self):
        self.assertEqual(links.classify('baidu', 503, ''), 'unknown')


class CollectTest(unittest.TestCase):
    def test_collect_and_dedupe(self):
        with tempfile.TemporaryDirectory() as folder:
            releases = Path(folder) / 'releases'
            releases.mkdir()
            (releases / 'v1.0.0.md').write_text(
                '百度：https://pan.baidu.com/s/1faot6HdV_PhcGAKEdNrohQ\n'
                '夸克：https://pan.quark.cn/s/655d16c907b6\n', encoding='utf-8')
            (releases / 'v1.0.1.md').write_text(
                '同一条：https://pan.baidu.com/s/1faot6HdV_PhcGAKEdNrohQ\n', encoding='utf-8')
            found = links.collect_links(folder)
        self.assertEqual(len(found), 2)
        self.assertTrue(any('pan.baidu.com' in url for url in found))

    def test_builtin_links_from_update_check(self):
        found = links.builtin_links(REPO)
        self.assertEqual(len(found), 2)
        self.assertTrue(found[0].startswith('https://pan.'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
