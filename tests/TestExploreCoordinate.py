# 坐标读数链路的离线单测：文本解析容错、CTC 贪心解码、模型输入预处理、缺模型时的降级。
# 不碰真模型也不碰游戏画面：推理用一个假会话顶替，验证的是切图->张量->解码->解析的接线。
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from src.explore.coordinate import (
    DEFAULT_CHARSET,
    CoordinateLine,
    CoordinateReader,
    MAX_ABS_COORDINATE,
    coordinate_sequence_delta,
    decode_ctc,
    parse_coordinate_line,
    prepare_ctc_input,
)

_CLASS_OF = {char: index + 1 for index, char in enumerate(DEFAULT_CHARSET)}  # 0 是 blank
_CLASSES = len(DEFAULT_CHARSET) + 1


def ctc_logits(text, repeat=2, peak=8.0):
    """按文本造一份近似 one-hot 的逐帧 logits；每个字符占 ``repeat`` 帧，字符间插 blank。"""
    def row(class_index):
        values = np.full(_CLASSES, -peak, dtype=np.float32)
        values[class_index] = peak
        return values

    frames = [row(0)]
    for char in text:
        for _ in range(repeat):
            frames.append(row(_CLASS_OF[char]))
        frames.append(row(0))
    return np.stack(frames)


class FakeSession:
    """只实现 CoordinateReader 用到的那两个方法。"""

    def __init__(self, text):
        self.logits = ctc_logits(text)[None, ...]   # (1, T, C)
        self.fed = None

    def get_inputs(self):
        return [SimpleNamespace(name='input')]

    def run(self, output_names, feed):
        self.fed = feed['input']
        return [self.logits]


class TestParseCoordinate(unittest.TestCase):

    def test_plain_pair(self):
        line = parse_coordinate_line('123, -456')
        self.assertEqual((123, -456), (line.x, line.y))

    def test_full_width_comma_and_spaces(self):
        line = parse_coordinate_line('12 ， 34')
        self.assertEqual((12, 34), (line.x, line.y))

    def test_ignores_surrounding_text(self):
        line = parse_coordinate_line('高度 12   1234, -56')
        self.assertEqual((1234, -56), (line.x, line.y))

    def test_date_is_not_coordinate(self):
        self.assertIsNone(parse_coordinate_line('2026, 09'))

    def test_tail_of_longer_number_rejected(self):
        # 只有前一段是独立数字时才算一对，否则 3456789, 1 会被切成 345, 6789。
        self.assertIsNone(parse_coordinate_line('123456789, 1'))

    def test_out_of_range_rejected(self):
        self.assertIsNone(parse_coordinate_line(f'{MAX_ABS_COORDINATE + 1}, 1'))

    def test_empty_and_junk(self):
        for text in ('', None, 'no digits here', '12', '12.34.56'):
            self.assertIsNone(parse_coordinate_line(text))

    def test_raw_is_kept_for_logs(self):
        self.assertEqual('x 1, 2', parse_coordinate_line('x 1, 2').raw)

    def test_real_readout_with_stream_overlay(self):
        # 实机（云鸣潮 1600x900）左下角原文：三个值 + 紧贴右侧的串流水印。
        # 只取前两个当平面坐标，第三个是高度，日期时间必须被排除。
        line = parse_coordinate_line('12031, -2926, -570 2026-12-26 13:06:15-18 HD')
        self.assertEqual((12031, -2926), (line.x, line.y))

    def test_third_value_not_confused_with_y(self):
        self.assertEqual((12031, -2926), (parse_coordinate_line('12031,-2926,-570').x,
                                          parse_coordinate_line('12031,-2926,-570').y))


class TestDecodeCtc(unittest.TestCase):

    def test_collapses_repeats_and_blanks(self):
        result = decode_ctc(ctc_logits('12,34'), DEFAULT_CHARSET)
        self.assertEqual('12,34', result.text)
        self.assertGreater(result.confidence, 0.99)

    def test_accepts_both_batch_layouts(self):
        text = '-7,8'
        for logits in (ctc_logits(text)[None, ...], ctc_logits(text)[:, None, :]):
            self.assertEqual(text, decode_ctc(logits, DEFAULT_CHARSET).text)

    def test_wrong_class_count_rejected(self):
        with self.assertRaises(ValueError):
            decode_ctc(np.zeros((5, _CLASSES + 1), dtype=np.float32), DEFAULT_CHARSET)

    def test_batch_over_one_rejected(self):
        with self.assertRaises(ValueError):
            decode_ctc(np.zeros((2, 4, _CLASSES), dtype=np.float32), DEFAULT_CHARSET)

    def test_all_blank_gives_empty_text(self):
        logits = np.tile(ctc_logits('')[0], (5, 1))
        result = decode_ctc(logits, DEFAULT_CHARSET)
        self.assertEqual('', result.text)
        self.assertEqual(0.0, result.confidence)


class TestPrepareInput(unittest.TestCase):

    def test_shape_dtype_and_range(self):
        strip = np.full((20, 100, 3), 128, dtype=np.uint8)
        tensor = prepare_ctc_input(strip, width=320, height=32)
        self.assertEqual((1, 3, 32, 320), tensor.shape)
        self.assertEqual(np.float32, tensor.dtype)
        self.assertGreaterEqual(tensor.min(), 0.0)
        self.assertLessEqual(tensor.max(), 1.0)

    def test_bgr_is_converted_to_rgb(self):
        strip = np.zeros((8, 8, 3), dtype=np.uint8)
        strip[:, :] = (10, 20, 30)   # OpenCV 顺序：B=10 G=20 R=30
        tensor = prepare_ctc_input(strip, width=8, height=8)
        self.assertAlmostEqual(30 / 255, float(tensor[0, 0, 0, 0]), places=5)
        self.assertAlmostEqual(10 / 255, float(tensor[0, 2, 0, 0]), places=5)

    def test_gray_and_bgra_accepted(self):
        self.assertEqual((1, 3, 32, 320),
                         prepare_ctc_input(np.zeros((10, 10), np.uint8)).shape)
        self.assertEqual((1, 3, 32, 320),
                         prepare_ctc_input(np.zeros((10, 10, 4), np.uint8)).shape)

    def test_empty_and_bad_shape_rejected(self):
        with self.assertRaises(ValueError):
            prepare_ctc_input(np.zeros((0, 0), np.uint8))
        with self.assertRaises(ValueError):
            prepare_ctc_input(np.zeros((4, 4, 5), np.uint8))


class TestCoordinateReader(unittest.TestCase):

    def test_missing_model_degrades_with_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            readout = CoordinateReader(Path(tmp) / 'nope.onnx')
            self.assertFalse(readout.available())
            with self.assertRaises(RuntimeError) as caught:
                readout.read_strip(np.zeros((10, 40, 3), np.uint8))
            self.assertIn('nope.onnx', str(caught.exception))

    def test_read_strip_with_fake_session(self):
        session = FakeSession('-12,345')
        readout = CoordinateReader(None, session=session)
        self.assertTrue(readout.available())
        line = readout.read_strip(np.zeros((10, 40, 3), np.uint8))
        self.assertEqual(CoordinateLine(-12, 345, '-12,345'), line)
        self.assertEqual((1, 3, 32, 320), session.fed.shape)

    def test_read_uses_layout_strip(self):
        session = FakeSession('7,8')
        readout = CoordinateReader(None, session=session)
        from src.explore.hud_layout import layout_for
        frame = np.zeros((1080, 1920, 3), np.uint8)
        line = readout.read(frame, layout_for(1920, 1080))
        self.assertEqual((7, 8), (line.x, line.y))

    def test_tiny_strip_returns_none_without_inference(self):
        session = FakeSession('1,2')
        readout = CoordinateReader(None, session=session)
        from src.explore.hud_layout import Pixels
        self.assertIsNone(readout.read_crop(Pixels(0, 0, 4, 2), np.zeros((10, 10, 3), np.uint8)))
        self.assertIsNone(session.fed)

    def test_sequence_delta_needs_both(self):
        a = CoordinateLine(10, 20)
        b = CoordinateLine(15, 12)
        self.assertEqual((5, -8), coordinate_sequence_delta(a, b))
        self.assertIsNone(coordinate_sequence_delta(a, None))


if __name__ == '__main__':
    unittest.main()
