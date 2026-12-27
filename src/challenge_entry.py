"""挑战入口（「单人挑战」→ 队伍页）的判定与兜底。

为什么单独一个模块
------------------
周本（战歌重奏）、讨伐强敌、无音清剿的入口都是同一套：
「选推荐等级 → 点单人挑战 → 队伍页（快速编队 / 开启挑战）→ 开启挑战」。

这一步在云鸣潮和手机投屏上是“点了没反应就永远卡住”的高发点：

1. 队伍页只认 PC 模板 ``team_start_challenge``。云游戏分辨率一变、投屏又
   是安卓 UI，模板直接失配 —— 画面其实已经进了队伍页，代码却判成“没进”，
   上层抛错；
2. 详情页里「单人挑战」的位置随窗口尺寸/语言浮动，固定 OCR 区域
   (0.55, 0.75, 1.0, 0.98) 会漏掉按钮，点了等于没点；
3. 上面两种失败都会被云游戏恢复链当成“页面卡死”去重启浏览器。重启后回到
   同一个详情页，再点同一次，于是无限重启 —— 用户看到的就是
   “周本一直卡在单人挑战那边，一直重启”。

本模块提供：

- ``ChallengeEntryStuck``：明确的“卡在挑战入口”错误，带
  ``no_cloud_restart`` 标记，让恢复链停止重启并把原因写给用户；
- ``team_page_visible``：模板 + OCR 文字 + 已进本 三路判定；
- ``find_solo_button``：窄区域优先、宽区域兜底、再不行放宽文字找按钮；
- ``ensure_team_page``：点完之后多路等待，还不行就重找按钮再点。
"""

from __future__ import annotations

import re
import time

# 详情页右下的挑战按钮。实测在 (0.55,0.75)-(1.0,0.98)，窄区域先试。
SOLO_TEXTS = ('单人挑战', '单人挑戰', '双人挑战', '雙人挑戰')
# 认不出就用宽区域 + 放宽文字，先保证“点得下去”。
SOLO_FUZZY = re.compile(
    r'单人挑战|单人挑戰|双人挑战|雙人挑戰|开始挑战|開始挑戰|开启挑战|開啟挑戰|挑战|挑戰')
SOLO_SEARCH_BOXES = ((0.55, 0.75, 1.0, 0.98), (0.30, 0.55, 1.0, 1.0))

# 队伍页底部按钮。只认明确文案，不用泛化的「队伍」二字 —— 背包/编队界面
# 里也会出现「队伍」，认错就会点错。
TEAM_TEXTS = ('开启挑战', '開啟挑戰', '开始挑战', '開始挑戰', '快速编队', '快速編隊')
TEAM_BOTTOM_BOX = (0.0, 0.60, 1.0, 1.0)
TEAM_FEATURES = ('team_start_challenge', 'team_close')

# 点完之后给画面一点反应时间（云游戏延迟 + 转场动画）。
POLL_INTERVAL = 0.5


class ChallengeEntryStuck(RuntimeError):
    """卡在挑战入口（单人挑战/队伍页），本地点不动，重启治不了。

    重启浏览器/刷新页面后仍是同一个详情页，重启只会把一次失败放大成
    “一直重启”，因此带 ``no_cloud_restart`` 标记：恢复链直接停下并说明
    原因，把画面交回给用户。
    """

    no_cloud_restart = True


def _tr(task, text):
    try:
        return task.tr(text)
    except Exception:
        return text


def _safe(call, default=None):
    try:
        return call()
    except Exception:  # 截图/识别抖动不能把判定打断
        return default


def team_page_visible(task):
    """队伍页/已进本是否已经到位（云游戏、手机投屏、PC 通用）。

    三条判据任一命中即算：
      1. PC 模板 ``team_start_challenge`` / ``team_close``；
      2. 画面底部出现「开启挑战 / 快速编队」等文字；
      3. 已经在大世界 HUD 里（说明确实进本了，队伍页只是过渡画面）。
    """
    for name in TEAM_FEATURES:
        if _safe(lambda name=name: task.find_one(name)):
            return True
    if _safe(lambda: task.ocr_contains(TEAM_TEXTS, box=TEAM_BOTTOM_BOX)):
        return True
    if _safe(lambda: bool(task.in_team_and_world())):
        return True
    return False


def _pick_button(boxes):
    """按钮一般压在右下角：取 y 最大（最低）的那个。"""
    try:
        return max(boxes, key=lambda box: box.y)
    except Exception:
        return boxes[0] if boxes else None


def find_solo_button(task, boxes=None, log=None):
    """找「单人挑战」按钮：窄区域 → 宽区域 → 放宽文字。找不到返回 None。"""
    for region in (boxes or SOLO_SEARCH_BOXES):
        hits = _safe(lambda region=region: task.ocr(*region, match=list(SOLO_TEXTS))) or []
        if hits:
            return _pick_button(hits)
    for region in (boxes or SOLO_SEARCH_BOXES):
        hits = _safe(lambda region=region: task.ocr(*region, match=SOLO_FUZZY)) or []
        if hits:
            if log is not None:
                log(f'挑战入口: 窄区域没认出「单人挑战」，按放宽文字命中 {getattr(hits[0], "name", "")!r}')
            return _pick_button(hits)
    return None


def wait_team_page(task, time_out=20):
    """等队伍页出现，命中立刻返回 True。"""
    start = time.time()
    while True:
        if team_page_visible(task):
            return True
        if time.time() - start >= time_out:
            return False
        task.sleep(POLL_INTERVAL)


def ensure_team_page(task, anchor=None, time_out=20, retries=2, label='挑战入口'):
    """确认点完「单人挑战」真的进了队伍页。

    Args:
        anchor: 刚才点过的按钮框；第一次重试还点它，之后再重新找。
        time_out: 每次等待的上限。
        retries: 额外补点的次数（0 表示只等不点）。

    Returns:
        bool: 是否进了队伍页/已经进本。
    """
    if wait_team_page(task, time_out=time_out):
        return True

    for attempt in range(max(0, int(retries))):
        button = anchor if (attempt == 0 and anchor is not None) else None
        if button is None:
            button = find_solo_button(task, log=task.log_info)
        if button is None:
            break
        task.log_info(_tr(task, '{label}: 再点一次「单人挑战」(第 {count} 次)').format(
            label=label, count=attempt + 2))
        _safe(lambda: task.click(button, after_sleep=1.5))
        # 有的入口点完会先弹「确认/本次登录不再提示」一类弹窗，顺手关掉。
        _safe(lambda: task.wait_click_skip_dialog_confirm(time_out=1))
        if wait_team_page(task, time_out=time_out):
            return True

    return team_page_visible(task)


def stuck_message(task, label='挑战入口'):
    """卡住时给用户看的原因：还停在详情页，还是画面根本不是入口。"""
    if find_solo_button(task) is not None:
        return _tr(task, '{label}: 还停在「单人挑战」详情页，点下去没有进入队伍页').format(label=label)
    return _tr(task, '{label}: 画面里既没有「单人挑战」也没有队伍页，无法自动继续').format(label=label)
