# -*- coding: utf-8 -*-
"""手机投屏: 官方角色头像库(ORB 定身份)。

为什么要这一套
--------------
手机队伍栏画的是"整个上半身立绘", 分辨率还随手机/投屏窗变。之前两条路都不稳:

* PC 脸部模板 + 灰度互相关: 构图不同, 分数挤在 0.73~0.85, 换台手机就翻车;
* 现场学模板: 只要学错一次(self-echo), 错标签就被固化成模板, 越用越偏。

官方头像库是**客户端 UI 资源里的同一张立绘图**(``T_IconRoleHead256_*_UI.png``,
从手机版 3.8.x 的 pak 里解出来 / 或者素材库里同源的那批), 和队伍栏里画的是
同一份美术资源, 只是尺寸不同。所以这里不用"像素相关", 用 **ORB 特征点 + 比值
检验 + RANSAC 单应**: 同一个角色几十上百个内点, 不同角色基本只有个位数。
它不依赖分辨率、不依赖背景、也不需要现场学, 天生就能跨手机/跨投屏比例。

实测(2026-12-16, V2408A 投屏):
  真机学到的 char_aemeath -> 官方 53 号 35~56 内点, 第二名 4;
  char_denia              -> 官方 64 号 43~59 内点, 第二名 4;
  char_verina             -> 官方 3 号   65~77 内点, 第二名 4。
不同渲染之间仍有巨大差距, 阈值可以放得很稳妥。

本模块只做纯图像计算, 不碰任务/抓屏对象, 方便单测。
"""

from __future__ import annotations

import json
import os
import re

import cv2
import numpy as np

# 官方头像存放目录(相对 <working>/assets/phone_ui)
OFFICIAL_SUBDIR = os.path.join('phone_ui', 'official_avatars')

# ORB 参数: nfeatures 给足(小图上特征点本来就不多), fastThreshold 放低,
# 否则立绘的柔和边缘会一个点都提不出来。
ORB_FEATURES = 1500
ORB_FAST_THRESHOLD = 5
# 两边都先放大到差不多的高度再提特征: 手机槽位裁切只有 100~150px 高,
# 官方头像 256px, 放大后特征点数量能对上, 内点数稳定得多。
SCENE_MIN_SIDE = 160
TEMPLATE_MIN_SIDE = 200
# 半透明 PNG 要垫个底色, 否则 alpha=0 的区域变成纯黑, 会提出一堆假边缘。
ALPHA_BG = 40
# 比值检验 + RANSAC 重投影阈值(和内点统计口径一致)
RATIO = 0.75
RANSAC_REPROJ = 4.0
# 判定门槛: 同角色实测 25~140 内点, 不同角色 <=5, 14 是很保守的下限。
MIN_INLIERS = 12
# 第一名要比第二名多这么多倍才算"认出来了", 防止两个相近皮肤互相咬住。
MARGIN_RATIO = 2.0

_NAME_RE = re.compile(r'^char_(.+)\.(png|jpg|jpeg)$', re.I)


def load_gray_icon(path, min_side=TEMPLATE_MIN_SIDE, bg=ALPHA_BG):
    """读一张(可能带 alpha 的)贴图 -> 灰度图; 太小的放大到 min_side。"""
    image = cv2.imread(path, cv2.IMREAD_UNCHANGED)
    if image is None or image.size == 0:
        return None
    if image.ndim == 3 and image.shape[2] == 4:
        alpha = image[:, :, 3:4].astype(np.float32) / 255.0
        image = (image[:, :, :3].astype(np.float32) * alpha
                 + bg * (1.0 - alpha)).astype(np.uint8)
    if image.ndim == 2:
        gray = image
    else:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    if min_side and max(gray.shape) < min_side:
        scale = min_side / float(max(gray.shape))
        gray = cv2.resize(gray, (int(gray.shape[1] * scale), int(gray.shape[0] * scale)),
                          interpolation=cv2.INTER_CUBIC)
    return gray


def orb_features(gray):
    """提 ORB 特征; 图太小/纹理太少时返回 (None, None)。"""
    if gray is None or gray.size == 0:
        return None, None
    if min(gray.shape) < 8:
        return None, None
    orb = cv2.ORB_create(nfeatures=ORB_FEATURES, fastThreshold=ORB_FAST_THRESHOLD)
    keypoints, descriptors = orb.detectAndCompute(gray, None)
    if descriptors is None or len(keypoints) < 6:
        return None, None
    return keypoints, descriptors


def homography_inliers(scene_points, scene_desc, template_points, template_desc):
    """两张图之间的 RANSAC 内点数(同角色几十上百, 不同角色 ≈ 0)。"""
    if scene_desc is None or template_desc is None:
        return 0
    if len(scene_points) < 4 or len(template_points) < 12:
        return 0
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    pairs = matcher.knnMatch(scene_desc, template_desc, k=2)
    good = [first for first, second in (pair for pair in pairs if len(pair) == 2)
            if first.distance < RATIO * second.distance]
    if len(good) < 4:
        return 0
    src = np.float32([scene_points[g.queryIdx].pt for g in good]).reshape(-1, 1, 2)
    dst = np.float32([template_points[g.trainIdx].pt for g in good]).reshape(-1, 1, 2)
    _, mask = cv2.findHomography(src, dst, cv2.RANSAC, RANSAC_REPROJ)
    if mask is None:
        return 0
    return int(mask.sum())


class OfficialAvatarBank:
    """官方角色头像库: 目录里 ``char_<名字>.png``, 用 ORB 认身份。"""

    def __init__(self, folder=None):
        self.folder = folder
        self._entries = None   # [(canonical, gray, keypoints, descriptors)]
        self._aliases = {}     # {'moning_new': 'moning'} 之类, 来自 names.json

    # ---- 加载 -----------------------------------------------------------
    def load(self, force=False):
        if self._entries is not None and not force:
            return self._entries
        entries = []
        self._aliases = {}
        if self.folder and os.path.isdir(self.folder):
            self._read_aliases()
            for name in sorted(os.listdir(self.folder)):
                matched = _NAME_RE.match(name)
                if not matched:
                    continue
                gray = load_gray_icon(os.path.join(self.folder, name))
                keypoints, descriptors = orb_features(gray)
                if descriptors is None:
                    continue
                entries.append(('char_' + matched.group(1), gray, keypoints, descriptors))
        self._entries = entries
        return entries

    def _read_aliases(self):
        """``names.json`` 里记的 id 只是备注; 别名表用于把旧模板名并到新名字。"""
        path = os.path.join(self.folder, 'names.json')
        if not os.path.isfile(path):
            return
        try:
            data = json.load(open(path, encoding='utf-8'))
        except (OSError, ValueError):
            return
        for alias, target in (data.get('aliases') or {}).items():
            if alias and target:
                self._aliases[str(alias).lower()] = str(target).lower()

    def __len__(self):
        return len(self.load())

    def names(self):
        return [entry[0] for entry in self.load()]

    def has(self, canonical):
        return orbit_key(canonical) in {orbit_key(n) for n in self.names()}

    # ---- 识别 -----------------------------------------------------------
    def identify(self, search, allowed=None, min_inliers=None, margin_ratio=None):
        """在 ``allowed`` 范围内认这张槽位裁切, 认不出返回 None。

        Args:
            search: 槽位裁切(BGR 或灰度都行)
            allowed: 只在这几个人里挑(canonical 名或任意写法); None = 全库
            min_inliers: 内点门槛, 默认 MIN_INLIERS
            margin_ratio: 第一名/第二名倍数门槛, 默认 MARGIN_RATIO

        Returns:
            {'name': 'char_x', 'key': 'x', 'score': 0~1, 'inliers': n,
             'source': 'official'} 或 None
        """
        entries = self.load()
        if not entries or search is None or getattr(search, 'size', 0) == 0:
            return None
        allowed_keys = {orbit_key(n) for n in (allowed or []) if orbit_key(n)}
        scene = search
        if scene.ndim == 3:
            scene = cv2.cvtColor(scene, cv2.COLOR_BGR2GRAY)
        if max(scene.shape) < SCENE_MIN_SIDE:
            scale = SCENE_MIN_SIDE / float(max(scene.shape))
            scene = cv2.resize(scene, (int(scene.shape[1] * scale),
                                       int(scene.shape[0] * scale)),
                               interpolation=cv2.INTER_CUBIC)
        scene_points, scene_desc = orb_features(scene)
        if scene_desc is None:
            return None
        scored = []
        for canonical, _gray, keypoints, descriptors in entries:
            key = orbit_key(canonical)
            if allowed_keys and key not in allowed_keys:
                continue
            inliers = homography_inliers(scene_points, scene_desc, keypoints, descriptors)
            if inliers:
                scored.append((inliers, canonical, key))
        if not scored:
            return None
        scored.sort(reverse=True)
        top_inliers, top_name, top_key = scored[0]
        second = scored[1][0] if len(scored) > 1 else 0
        need = MIN_INLIERS if min_inliers is None else min_inliers
        ratio = MARGIN_RATIO if margin_ratio is None else margin_ratio
        if top_inliers < need:
            return None
        if second and top_inliers < second * ratio:
            return None
        return {'name': top_name, 'key': top_key,
                'score': round(min(1.0, top_inliers / 40.0), 4),
                'inliers': top_inliers, 'source': 'official'}


def orbit_key(name):
    """角色名归一: ``char_Aemeath`` / ``Aemeath`` / ``char_aemeath.png`` 都变 ``aemeath``。"""
    if not name:
        return ''
    text = str(name).strip().lower()
    text = re.sub(r'\.(png|jpg|jpeg|bmp)$', '', text)
    text = text.rsplit('.', 1)[-1]
    text = text.replace('char_', '')
    text = re.sub(r'\d+x\d+.*$', '', text)
    return re.sub(r'[^0-9a-z\u4e00-\u9fff]', '', text)
