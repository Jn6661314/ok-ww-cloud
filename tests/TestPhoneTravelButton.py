"""手机投屏「快速旅行」按钮: 认字 + 弹窗确认。

实机(2026-12-15)确认: 手机地图详情页底部的按钮写的是「前往」而不是
「快速旅行」, 所以只匹配"快速旅行"时 OCR 永远空转, 刷 4C 卡在
`wait_click_travel` 10s 超时; 点完「前往」还会弹
「是否快速旅行至附近信标并追踪目标」(取消 / 确认 + 本次登录不再提示),
不点确认的话后面每一步都被这个弹窗挡住。
"""

import importlib.util
import os
import sys
import unittest
from types import SimpleNamespace

WORK = os.environ.get('OKWW_WORK', r"C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(WORK)
sys.path.insert(0, WORK)


def _load_repo_task():
    """按文件路径加载仓库里的 BaseWWTask。

    只 import 'src.task.BaseWWTask' 会拿到已安装 working 目录里的旧副本,
    测的就不是仓库代码了; 框架模块(ok.*)仍然从 working 解析。
    """
    spec = importlib.util.spec_from_file_location(
        'repo_BaseWWTask', os.path.join(REPO, 'src', 'task', 'BaseWWTask.py'))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


BaseWWTask = _load_repo_task().BaseWWTask
_block = sys.modules['repo_BaseWWTask']
PHONE_TRAVEL_CONFIRM_CHECKBOX = _block.PHONE_TRAVEL_CONFIRM_CHECKBOX
TRAVEL_BUTTON_TEXTS = _block.TRAVEL_BUTTON_TEXTS
TRAVEL_BUTTON_SEARCH_BOX = _block.TRAVEL_BUTTON_SEARCH_BOX
TRAVEL_BUTTON_SEARCH_BOX_FULL = _block.TRAVEL_BUTTON_SEARCH_BOX_FULL
TRAVEL_BUTTON_SEARCH_BOX_WIDE = _block.TRAVEL_BUTTON_SEARCH_BOX_WIDE


def box(name, x, y):
    return SimpleNamespace(name=name, x=x, y=y, width=60, height=30)


class TravelTextTest(unittest.TestCase):

    def test_mobile_label_is_matched(self):
        self.assertIn('前往', TRAVEL_BUTTON_TEXTS)

    def test_spaced_text_is_matched(self):
        patterns = [t for t in TRAVEL_BUTTON_TEXTS if hasattr(t, 'search')]
        self.assertTrue(any(p.search('快 速 旅 行') for p in patterns))
        self.assertTrue(any(p.search('前 往') for p in patterns))

    def test_pc_label_still_matched(self):
        self.assertIn('快速旅行', TRAVEL_BUTTON_TEXTS)


class FindTravelButtonTest(unittest.TestCase):

    def _task(self, hits):
        calls = []

        def ocr(x=0, y=0, to_x=1, to_y=1, match=None, **kwargs):
            calls.append((x, y, to_x, to_y))
            return hits.get((x, y, to_x, to_y), [])

        return SimpleNamespace(ocr=ocr, calls=calls, log_debug=lambda *a: None,
                               tr=lambda s: s), calls

    def test_falls_back_from_small_box_to_full_frame(self):
        found = box('前往', 2150, 995)
        task, calls = self._task({TRAVEL_BUTTON_SEARCH_BOX_FULL: [found]})
        result = BaseWWTask.find_travel_button_by_ocr(task)
        self.assertIs(result, found)
        self.assertEqual([tuple(c) for c in calls],
                         [TRAVEL_BUTTON_SEARCH_BOX, TRAVEL_BUTTON_SEARCH_BOX_WIDE,
                          TRAVEL_BUTTON_SEARCH_BOX_FULL])

    def test_stops_at_first_hit(self):
        found = box('前往', 2150, 995)
        task, calls = self._task({TRAVEL_BUTTON_SEARCH_BOX: [found]})
        result = BaseWWTask.find_travel_button_by_ocr(task)
        self.assertIs(result, found)
        self.assertEqual(len(calls), 1)

    def test_returns_none_when_nothing_matches(self):
        task, _ = self._task({})
        self.assertIsNone(BaseWWTask.find_travel_button_by_ocr(task))


class PhoneTravelConfirmTest(unittest.TestCase):

    def _task(self, confirm):
        clicks = []
        task = SimpleNamespace(
            clicks=clicks,
            find_confirm_button=lambda *a, **k: confirm,
            sleep=lambda *_: None,
            click=lambda *a, **k: clicks.append(a),
            log_info=lambda *a: None,
            tr=lambda s: s,
        )
        return task

    def test_clicks_checkbox_then_confirm(self):
        confirm = box('确认', 1497, 590)
        task = self._task(confirm)
        self.assertTrue(BaseWWTask.click_phone_travel_confirm(task))
        self.assertEqual(len(task.clicks), 2)
        self.assertEqual(task.clicks[0], PHONE_TRAVEL_CONFIRM_CHECKBOX)
        self.assertIs(task.clicks[1][0], confirm)

    def test_no_dialog_means_no_click(self):
        task = self._task(None)
        self.assertFalse(BaseWWTask.click_phone_travel_confirm(task))
        self.assertEqual(task.clicks, [])


class ClickTravelOnPhoneTest(unittest.TestCase):

    def test_ocr_travel_then_confirm_dialog(self):
        clicks = []
        travel = box('前往', 2152, 995)
        task = SimpleNamespace(
            clicks=clicks,
            touch=SimpleNamespace(is_phone_mirror=True),
            find_one=lambda *a, **k: None,
            find_travel_button_by_ocr=lambda: travel,
            click_phone_travel_confirm=lambda: clicks.append('confirm'),
            click=lambda *a, **k: clicks.append(a),
            click_relative=lambda *a, **k: clicks.append(a),
            width_of_screen=lambda percent: int(percent * 2400),
            height_of_screen=lambda percent: int(percent * 1080),
            log_info=lambda *a: None,
            tr=lambda s: s,
            sleep=lambda *_: None,
        )
        self.assertTrue(BaseWWTask.click_traval_button(task))
        # 点的是 OCR 框中心换算出的归一化比例(框很宽时点框中心才能落进按钮)
        self.assertEqual(clicks[0], (2182 / 2400, 1010 / 1080))
        self.assertIn('confirm', clicks)


if __name__ == '__main__':
    unittest.main()
