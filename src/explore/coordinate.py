"""左下角坐标读数：切图 → CTC 解码 → 文本解析。

游戏在客户区左下角常驻一行 ``x, y`` 形式的世界坐标。P0 只把这条链路搭好，模型文件
按下面的约定放进来即可（不随包分发）：

    <working>/assets/models/coordinate-ctc/coord_ctc.onnx

模型契约（与 :class:`CoordinateReader` 的默认值一致）::

    输入   float32[1, 3, 32, 320]，RGB，取值 0..1，从上到下就是那一行坐标
    输出   float32[T, 1, C] 或 [1, T, C] 的逐帧 logits
    C      = 1 + len(charset)，第 0 类为 CTC blank
    charset= "0123456789-," （默认，见 :data:`DEFAULT_CHARSET`）

云游戏画质（视频压缩、缩放模糊）和本地客户端最好各训一版；同样的预处理和解析两版通用。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np

from .hud_layout import CTC_HEIGHT, CTC_WIDTH, Layout, Pixels

DEFAULT_CHARSET = '0123456789-,'

#: 坐标绝对值上限。游戏内坐标是几千到几万，这里给足余量，只用来挡明显不是坐标的数字。
MAX_ABS_COORDINATE = 200_000

_PAIR_RE = re.compile(r'(-?\d{1,7})\s*[,，、]\s*(-?\d{1,7})')
_TRIPLE_RE = re.compile(
    r'(-?\d{1,7})\s*[,，、]\s*(-?\d{1,7})\s*(?:[,，、]\s*(-?\d{1,7}))?')
_NOT_BEFORE_RE = re.compile(r'[\d.]$')
_INT_RE = re.compile(r'-?\d{1,7}')


@dataclass(frozen=True)
class CoordinateLine:
    """一行坐标读数；``z`` 是高度，读不到时为 ``None``。"""

    x: int
    y: int
    raw: str = ''
    z: Optional[int] = None

    def __str__(self) -> str:  # pragma: no cover - 仅调试/日志用
        if self.z is None:
            return f'{self.x}, {self.y}'
        return f'{self.x}, {self.y}, {self.z}'


def _looks_like_date(x: int, y: int) -> bool:
    """挡「把旁边日期读成坐标」：``2026, 09`` 这种。

    日期在画面里是 ``2026.09.09``，正常不会被逗号切开；但 OCR 把点误判成逗号时就会
    出现 ``2026, 09`` 这种可疑组合，必须跳过而不是当成坐标。
    """
    return 1900 <= x <= 2100 and 0 <= y <= 12


def parse_coordinate_line(text: str) -> Optional[CoordinateLine]:
    """从一行文字里取出第一个像坐标的数字对；取不到返回 ``None``。

    容错范围：全角逗号、多余空格、前后夹着别的字（日期、高度、等级）。判定顺序是
    「先找数字对 → 排除日期形 → 排除超范围」，三道都不中才算数。
    """
    if not text:
        return None
    for match in _PAIR_RE.finditer(text):
        before = text[match.start() - 1:match.start()] if match.start() else ''
        if _NOT_BEFORE_RE.search(before):
            # 这是长数字的尾段（例如 12345, 67 里的 345, 67），不是一对独立坐标。
            continue
        x, y = int(match.group(1)), int(match.group(2))
        if abs(x) > MAX_ABS_COORDINATE or abs(y) > MAX_ABS_COORDINATE:
            continue
        if _looks_like_date(x, y):
            continue
        return CoordinateLine(x, y, text.strip())
    return None


def parse_coordinate_triple(text: str) -> Optional[CoordinateLine]:
    """取出游戏 HUD 那行 ``x,y,z`` 三元坐标；取不到退回二元解析。

    实机读数形如 ``12025,-2934,-568``（云游戏帧里逗号很清楚）。同一行右侧紧跟
    ``2026-12-26 15:47:03+8 HD``，所以：
    1. 先按「逗号分隔的三元组」匹配，命中且数值合理就直接用；
    2. 不中再退回旧的二元解析（有些分辨率/字体下 z 会被截掉）。
    日期形 ``2026, 09`` 依旧排除，超范围的也排除。
    """
    if not text:
        return None
    for match in _TRIPLE_RE.finditer(text):
        before = text[match.start() - 1:match.start()] if match.start() else ''
        if _NOT_BEFORE_RE.search(before):
            continue
        x, y = int(match.group(1)), int(match.group(2))
        z = int(match.group(3)) if match.group(3) else None
        if abs(x) > MAX_ABS_COORDINATE or abs(y) > MAX_ABS_COORDINATE:
            continue
        if z is not None and abs(z) > MAX_ABS_COORDINATE:
            z = None
        if _looks_like_date(x, y):
            continue
        return CoordinateLine(x, y, text.strip(), z)
    return parse_coordinate_line(text)


@dataclass(frozen=True)
class CtcResult:
    """CTC 解码结果。``confidence`` 是保留帧上的平均最大概率，可用来挡住乱码。"""

    text: str
    confidence: float


def decode_ctc(logits: np.ndarray,
               charset: str = DEFAULT_CHARSET,
               blank: int = 0) -> CtcResult:
    """贪心 CTC 解码：逐帧 argmax → 合并重复 → 去 blank → 映射字符。

    ``logits`` 允许 ``(T, C)``、``(1, T, C)`` 或 ``(T, 1, C)``。不做 beam search：
    一行坐标只有十来个字符，贪心足够，也便于在测试里逐帧构造。
    """
    array = np.asarray(logits)
    if array.ndim == 3 and array.shape[1] == 1:
        array = array[:, 0, :]          # (T, 1, C)
    elif array.ndim == 3 and array.shape[0] == 1:
        array = array[0]                # (1, T, C)
    elif array.ndim == 3:
        raise ValueError(f'expect batch 1, got shape {array.shape}')
    if array.ndim != 2:
        raise ValueError(f'expect (T, C) logits, got shape {array.shape}')

    expected = len(charset) + 1
    if array.shape[1] != expected:
        raise ValueError(f'expect {expected} classes for charset of {len(charset)}, '
                         f'got {array.shape[1]}')

    shifted = array - array.max(axis=1, keepdims=True)
    probabilities = np.exp(shifted)
    probabilities /= probabilities.sum(axis=1, keepdims=True)
    best = probabilities.argmax(axis=1)
    best_probability = probabilities.max(axis=1)

    chars = []
    kept = []
    previous = None
    for frame, index in enumerate(best):
        if index == blank:
            previous = index
            continue
        if index == previous:
            continue
        chars.append(charset[index - 1] if 0 < index <= len(charset) else '')
        kept.append(best_probability[frame])
        previous = index

    confidence = float(np.mean(kept)) if kept else 0.0
    return CtcResult(''.join(chars), confidence)


def _resize(image: np.ndarray, width: int, height: int) -> np.ndarray:
    """缩放到模型输入尺寸；有 cv2 用双线性，没有就退到最近邻。"""
    try:
        import cv2  # noqa: PLC0415 - 可选依赖，只在需要时导入
    except Exception:
        rows = np.linspace(0, image.shape[0] - 1, height).round().astype(int)
        cols = np.linspace(0, image.shape[1] - 1, width).round().astype(int)
        return image[rows][:, cols]
    return cv2.resize(image, (width, height), interpolation=cv2.INTER_LINEAR)


def prepare_ctc_input(strip: np.ndarray,
                      width: int = CTC_WIDTH,
                      height: int = CTC_HEIGHT) -> np.ndarray:
    """把一条坐标长条变成模型输入：``(1, 3, height, width)`` float32，RGB，0..1。

    输入可以是 ``HxW``（灰度）或 ``HxWx3/4``（BGR/BGRA，OpenCV 顺序）。
    """
    image = np.asarray(strip)
    if image.size == 0:
        raise ValueError('empty strip')
    if image.ndim == 2:
        image = np.repeat(image[:, :, None], 3, axis=2)
    elif image.ndim == 3 and image.shape[2] == 4:
        image = image[:, :, :3]
    elif image.ndim != 3 or image.shape[2] != 3:
        raise ValueError(f'unsupported strip shape {image.shape}')

    resized = _resize(image.astype(np.uint8, copy=False), width, height)
    rgb = resized[:, :, ::-1]
    tensor = rgb.astype(np.float32) / 255.0
    return np.ascontiguousarray(tensor.transpose(2, 0, 1)[None, ...])


class CoordinateReader:
    """坐标读数器：持有一个 onnxruntime 会话，负责切图 → 推理 → 解析。

    没有模型文件或没装 onnxruntime 时构造不报错，``available()`` 为 False，
    :meth:`read_strip` / :meth:`read` 抛 ``RuntimeError`` 并说明该放什么文件。
    """

    def __init__(self,
                 model_path,
                 charset: str = DEFAULT_CHARSET,
                 width: int = CTC_WIDTH,
                 height: int = CTC_HEIGHT,
                 session=None):
        self.model_path = str(model_path) if model_path is not None else None
        self.charset = charset
        self.width = width
        self.height = height
        self._session = session
        self._error: Optional[str] = None

    def available(self) -> bool:
        if self._session is not None:
            return True
        if self._error:
            return False
        try:
            self._ensure_session()
        except Exception as error:  # noqa: BLE001 - 只记录，交给调用方判断
            self._error = str(error)
            return False
        return True

    def _ensure_session(self):
        if self._session is not None:
            return self._session
        import os

        if not self.model_path or not os.path.isfile(self.model_path):
            raise RuntimeError(
                f'坐标模型不存在：{self.model_path}；'
                f'请把 CTC 模型放到该路径（输入 1x3x{self.height}x{self.width}，'
                f'字符集 {self.charset!r}，第 0 类为 blank）')
        try:
            import onnxruntime as ort  # noqa: PLC0415 - 可选依赖
        except Exception as error:  # noqa: BLE001
            raise RuntimeError('坐标识别需要 onnxruntime，当前环境未安装') from error
        self._session = ort.InferenceSession(self.model_path, providers=['CPUExecutionProvider'])
        return self._session

    def read_strip(self, strip: np.ndarray) -> Optional[CoordinateLine]:
        """对一条坐标长条直接读数；解码不出坐标返回 ``None``。"""
        session = self._ensure_session()
        tensor = prepare_ctc_input(strip, width=self.width, height=self.height)
        inputs = session.get_inputs()
        output = session.run(None, {inputs[0].name: tensor})[0]
        result = decode_ctc(np.asarray(output)[0], charset=self.charset)
        return parse_coordinate_line(result.text)

    def read_crop(self, strip: Pixels, frame) -> Optional[CoordinateLine]:
        """对已经算好的像素框读一次；长条太小说明画面还没进入游戏，返回 ``None``。"""
        if strip.width < 8 or strip.height < 4:
            return None
        line = strip.crop(frame)
        if line is None or getattr(line, 'size', 0) == 0:
            return None
        return self.read_strip(line)

    def read(self, frame, layout: Layout) -> Optional[CoordinateLine]:
        """整帧读数：按布局取出坐标长条再识别。"""
        _readout, strip = layout.coordinate_boxes()
        return self.read_crop(strip, frame)


def coordinate_sequence_delta(previous: Optional[CoordinateLine],
                              current: Optional[CoordinateLine]) -> Optional[Tuple[int, int]]:
    """两次读数的位移；任一缺失时返回 ``None``，便于调用方判断「还在动 / 停住了」。"""
    if previous is None or current is None:
        return None
    return current.x - previous.x, current.y - previous.y
