import re
import time


from ok import Logger, run_task
from config import config
from src.Labels import Labels
from src.task.BaseWWTask import BaseWWTask
from src.task.WWOneTimeTask import WWOneTimeTask
from src.task.task_icons import task_icon

logger = Logger.get_logger(__name__)


class GardenTask(WWOneTimeTask, BaseWWTask):
    GARDEN_TARGET_POINTS = 6000
    GARDEN_TARGET_POINTS_RE = re.compile('6000')
    # 手机端只读底部进度条上独立的 6000；不能把卡片说明里的 3000-6000
    # 当成“已达上限”，否则周常会被误判成已完成。
    GARDEN_POINTS_EXACT_RE = re.compile(r'^\s*6000\s*$|已达到上限|已達到上限')
    GARDEN_LABEL = re.compile(r'(?:本[周週])?[游遊][历歷]值|Weekly\s*(?:Points|Progress)', re.I)
    GARDEN_CAP = re.compile(r'已[达達]到?上限|Limit\s*Reached', re.I)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "🎡 自动周常乐园"
        self.icon = task_icon('garden')
        self.group_name = 'Daily Activities'
        self.group_icon = task_icon('category-daily')
        self.description = "Detect and click garden actions until the task is stopped."
        self.garden_features = [
            label.value for label in Labels
            if label.value.startswith("garden_")
        ]
        self.garden_priority_features = [
            "garden_get_skip",
            "garden_not_interested_confirm",
        ]

    def _is_phone_mirror(self):
        return bool(getattr(getattr(self, 'touch', None), 'is_phone_mirror', False))

    def run(self):
        WWOneTimeTask.run(self)
        self.ensure_main()
        if self.open_garden_weekly_page() is False:
            self.log_warning(self.tr('未找到周常乐园入口，本次跳过，避免固定坐标误点'))
            return
        if self.is_weekly_garden_completed():
            self.log_info(self.tr('Garden task completed; limit reached'), notify=True)
            return
        if self._is_phone_mirror():
            # 必须先看清列表页底部的 6000 游历值，再点卡片进详情/游戏。
            if not self._phone_click_garden_card():
                self.log_warning(self.tr('投屏未找到周常乐园卡片'))
                return
            self._phone_prepare_garden_start()
        else:
            # PC 指南书里需要再点一次卡片中心。
            self.click(0.246, 0.486, after_sleep=1)
        while True:
            self.sleep(0.1)
            target = self.find_best_garden_feature()
            self.sleep(0.2)
            if target:
                self.info_set("current task", target.name)
                if target.name == 'garden_get_skip':
                    self.sleep(1)
                    self.log_info(self.tr('click garden_get_confirm'))
                    if gold := self.find_one('garden_get_gold', horizontal_variance=0.9):
                        self.click(gold, after_sleep=1)
                    elif purple := self.find_one('garden_get_purple', horizontal_variance=0.9):
                        self.click(purple, after_sleep=1)
                    else:
                        self.click(0.5, 0.2, after_sleep=1)
                    if not self._phone_click_pick_confirm():
                        self.click(self.get_box_by_name('garden_get_confirm_gray'), after_sleep=1)
                    continue
                elif target.name == 'garden_not_interested':
                    not_interested = self.find_feature('garden_not_interested', vertical_variance=0.4)
                    self.click(not_interested[-1], after_sleep=1)
                    if not self._phone_click_pick_confirm():
                        self.click(self.get_box_by_name('garden_not_interested_confirm'), after_sleep=1)
                    continue
                elif target.name == 'garden_start_game':
                    # At Garden Entrance, choose blessing1
                    self._choose_first_blessing()
                self.log_info(self.tr('click {name} {confidence:.3f}').format(name=target.name, confidence=target.confidence))
                self.click(target, after_sleep=1)
            else:
                # 手机端结算后会弹「进入下一天」；PC 的 garden_next_day 模板
                # 认不出这个手机按钮，先按文字点，避免卡在当前天。
                if self._phone_click_next_day():
                    continue
                # 第二天起每天开局都要重新选祝福：之前这条链路只在首次进入前
                # 跑一次，进入循环后祝福页只认 PC 的 garden_start_game 模板并走
                # 1920x1080 固定坐标，投屏下模板失配就卡在祝福页空转。
                if self._phone_prepare_next_day():
                    continue
                garden_restart = self.find_one('a_garden_restart')
                garden_back = self.find_one('a_garden_back')
                if garden_restart and garden_back:
                    # 避免因点击太快，导致[挑战失败]页面中点击[返回主页]失败
                    self.sleep(2)
                    texts = self.ocr(0.373, 0.346, 0.859, 0.615)
                    self.log_info(self.tr('Garden finished: {texts}').format(texts=texts))
                    if self.is_garden_done(texts):
                        self.click(garden_back, after_sleep=1)
                        if self.wait_feature('garden_start_game', settle_time=1, time_out=5):
                            self.back(after_sleep=1)
                        if self.wait_book('gray_book_quest', time_out=30):
                            self.click(0.927, 0.893, after_sleep=2)
                            self.click(0.927, 0.893, after_sleep=1)
                        break
                    else:
                        self.click(garden_restart, after_sleep=1)
                self.sleep(0.2)
        self.log_info(self.tr('Garden task completed; limit reached'), notify=True)

    def _click_activity_trace_phone(self, time_out=6):
        """投屏下点指南书左侧第一个「活跃行迹」图标，带重试。

        用户录屏确认：入口是第一个菱形图标，不是文字；图标刚渲染出来时第一帧
        偶尔认不出，给几秒重试，避免整条周常任务因为一帧没认出来直接跳过。
        """
        if self.phone_ui_icon_click('activity_trace', after_sleep=1.5):
            return True
        from src import phone_mirror_button_detect as detect
        deadline = time.monotonic() + time_out
        while True:
            frame = self.executor.nullable_frame()
            hit = detect.detect_ui_icons(frame).get('activity_trace') if frame is not None else None
            if hit:
                x, y = hit['center']
                self.log_info(self.tr('投屏：图标识别点击活跃行迹页签'))
                self.click(x, y, after_sleep=1.5)
                return True
            if time.monotonic() >= deadline:
                return False
            self.sleep(0.5)

    def open_garden_weekly_page(self):
        if self._is_phone_mirror():
            # 不在大世界时先退回主界面，避免把当前活动/副本页面当成指南书乱点。
            self.ensure_main(time_out=60)
            # 手游里周常乐园在指南书左侧第一个「活动行迹」页签里。
            # 只打开指南书面板，不调用 openF2Book('gray_book_quest')——后者会
            # 再点一次「培养目标」行，把页面带到素材获取，正是那个莫名其妙的点击。
            if not self.open_touch_book():
                self.log_warning(self.tr('投屏未能打开索拉指南'))
                return False
            if not self._click_activity_trace_phone():
                self.log_warning(self.tr('投屏未找到活动行迹页签图标'))
                return False
            # 实机确认：活跃行迹页里入口叫「周度游历」，卡片是「幻梦游园·狂想」。
            tour = self.ocr(0.20, 0.08, 0.80, 0.35,
                            match=re.compile(r'周度游历|周常乐园'),
                            name='garden_weekly_tab') or []
            if not tour:
                self.log_warning(self.tr('投屏未找到周度游历页签'))
                return False
            self.click(tour[0], after_sleep=1.5, name='garden_weekly_tab')
            # 停在这里让调用方先看底部 6000 游历值，别急着点卡片把列表切走。
            return True
        self.openF2Book('gray_book_quest')
        self.sleep(1)
        self.click(0.343, 0.129, after_sleep=1)
        self.click(0.927, 0.893, after_sleep=3)
        self.click(0.927, 0.893, after_sleep=2)
        return True

    def _phone_click_next_day(self):
        """手机端结算页按 OCR 点「进入下一天」，不依赖 PC 模板。"""
        if not self._is_phone_mirror():
            return False
        boxes = self.ocr(0.10, 0.35, 0.95, 0.98,
                         match=re.compile(r'进入下一天|進入下一天|下一天'),
                         name='garden_next_day') or []
        if not boxes:
            return False
        self.click(boxes[-1], after_sleep=1.5, name='garden_next_day')
        return True

    def _phone_prepare_next_day(self):
        """投屏下第二天起的开局：祝福页/开始游戏一律走 OCR。

        先做一次便宜的探针 OCR（只在真的停在祝福页/开局页时才展开），避免空闲
        循环里每轮都跑完整五步 OCR。命中后复用首次开局的 `_phone_prepare_garden_start`。
        """
        if not self._is_phone_mirror():
            return False
        probe = self.ocr(0.15, 0.10, 1.0, 1.0,
                         match=re.compile(r'选择祝福|選擇祝福|开始游戏|開始遊戲'),
                         name='garden_next_day_probe') or []
        if not probe:
            return False
        return self._phone_prepare_garden_start()

    def _phone_click_pick_confirm(self):
        """三选一/声骸页选中后按 OCR 点底部「确认」。

        用户截图确认：手机端卡片打了绿勾，但 PC 的 garden_get_confirm_gray
        模板认不出浅绿色按钮；脚本只认模板就会卡在已选中不下一步。
        """
        if not self._is_phone_mirror():
            return False
        for _ in range(3):
            confirms = self.ocr(0.45, 0.70, 0.98, 0.98,
                                match=re.compile(r'^\s*确认\s*$|^\s*確認\s*$'),
                                name='garden_pick_confirm') or []
            if confirms:
                self.click(confirms[-1], after_sleep=1, name='garden_pick_confirm')
                return True
            self.sleep(0.4)
        return False

    def _phone_prepare_garden_start(self):
        """按 PC 原流程做投屏版：选祝福 → 第一张 → 确认 → 阶段确认 → 开始。

        用户提供的手机截图确认：祝福页有四张「祝福·…」卡，底部「确认」；
        接着还有「乐园阶段1/7目标」页，也要点一次「确认」，最后才是开始游戏。
        """
        choose = self.ocr(0.20, 0.55, 0.95, 0.98,
                          match=re.compile(r'选择祝福|選擇祝福'),
                          name='garden_choose_blessing') or []
        if choose:
            self.click(choose[0], after_sleep=1.5, name='garden_choose_blessing')

        blessings = self.ocr(0.25, 0.15, 0.95, 0.75,
                             match=re.compile(r'祝福·|祝福・'),
                             name='garden_blessing') or []
        if blessings:
            # 原脚本 PC 流程选第一个祝福；手机截图里第一张也是已装备那张。
            self.click(blessings[0], after_sleep=1, name='garden_blessing')

        # 祝福页确认 + 阶段目标页确认，两页文案相同，最多点两次。
        for _ in range(2):
            confirms = self.ocr(0.35, 0.60, 0.95, 0.98,
                                match=re.compile(r'^\s*确认\s*$|^\s*確認\s*$'),
                                name='garden_confirm') or []
            if not confirms:
                break
            self.click(confirms[-1], after_sleep=1.5, name='garden_confirm')

        start = self.ocr(0.50, 0.55, 1.0, 1.0,
                         match=re.compile(r'开始游戏|開始遊戲'),
                         name='garden_start_game_text') or []
        if start:
            self.click(start[0], after_sleep=2, name='garden_start_game_text')
            return True
        return False

    def _phone_click_garden_card(self):
        """在周度游历列表页按 OCR 点「幻梦游园·狂想」卡片，不点敬请期待。"""
        cards = self.ocr(0.05, 0.20, 0.85, 0.85,
                         match=re.compile(r'幻梦游园|游园|狂想|敬请期待'),
                         name='garden_card') or []
        if not cards:
            return False
        real = [box for box in cards
                if '幻梦' in str(getattr(box, 'name', ''))
                or '游园' in str(getattr(box, 'name', ''))]
        self.click((real or cards)[0], after_sleep=2, name='garden_card')
        self.log_info(self.tr('投屏：OCR 点击周度游历卡片'))
        return True

    def is_weekly_garden_completed(self):
        if self._is_phone_mirror():
            # 实机复核：底部游历值的独立 6000 在画面更靠下的位置；之前只扫
            # 0.50~0.75 会漏掉它，于是“已满”仍被当成未满继续启动周常。
            regions = [(0.05, 0.70, 0.45, 0.98), (0.05, 0.50, 0.40, 0.75)]
            for region in regions:
                current = self.ocr(*region, match=self.GARDEN_POINTS_EXACT_RE,
                                   name='phone_garden_points')
                if current:
                    self.log_info(self.tr('Garden current: {current}').format(current=current))
                    return True
            self.log_info(self.tr('Garden current: []'))
            return False
        current = self.ocr(0.102, 0.793, 0.284, 0.956)
        self.log_info(self.tr('Garden current: {current}').format(current=current))
        return self.is_garden_done(current, guide=True)

    def is_garden_done(self, texts, *, guide=False):
        done = self._garden_status(texts, guide=guide)
        if done is None:
            raise RuntimeError(self.tr('Failed to read {label}. Stopped. Check the game screen and retry.').format(
                label=self.tr('Check Weekly Garden')))
        return done

    @staticmethod
    def _garden_pair_matches(a, b, *, stacked, wide):
        if not hasattr(a, 'x') or not hasattr(b, 'x'):
            return True  # Text-only observations have no layout.
        height = max(a.height, b.height)
        overlap = min(a.y + a.height, b.y + b.height) - max(a.y, b.y)
        if overlap >= min(a.height, b.height) / 2:
            return a.x < b.x and (wide or b.x <= a.x + a.width + height)
        # Only the guide puts a label below its value. The two must share a column.
        return (stacked and a.y < b.y <= a.y + a.height + height
                and max(a.x, b.x) < min(a.x + a.width, b.x + b.width))

    @classmethod
    def _garden_status(cls, texts, *, guide=False):
        """Only a confirmed score can authorize a run or restart. This says nothing about claimed rewards."""
        boxes = list(texts or ())
        parts = [str(getattr(box, 'name', box)).strip().replace('／', '/') for box in boxes]
        # Tiny decorative print can be recognized just under the guide's points label.
        # Keep full-size, overlapping or competing readings subject to the usual checks.
        if (guide and len(boxes) == 3 and all(hasattr(b, 'x') for b in boxes)
                and re.fullmatch(r'[0-9]{1,4}', parts[0]) and cls.GARDEN_LABEL.fullmatch(parts[1])):
            score, label, extra = boxes
            gap = extra.y - (label.y + label.height)
            if (score.y + score.height <= label.y and min(score.confidence, label.confidence) >= 0.9
                    and extra.confidence < 0.7 and 0 < extra.height <= label.height / 3
                    and 0 <= gap <= label.height / 4
                    and extra.width >= label.width / 2
                    and label.x <= extra.x < extra.x + extra.width <= label.x + label.width
                    and '/' not in parts[2] and not cls.GARDEN_LABEL.search(parts[2])
                    and not cls.GARDEN_CAP.search(parts[2]) and not re.fullmatch(r'[0-9]{2,}', re.sub(r'[ .,]', '', parts[2]))):
                boxes, parts = boxes[:2], parts[:2]
        # OCR may split the fraction at the slash. Never join numbers across rows.
        for i in range(1, len(parts)):
            split = parts[i - 1].endswith('/') or parts[i].startswith('/')
            if guide or split or cls.GARDEN_LABEL.fullmatch(parts[i - 1].rstrip(' :：')):
                if not cls._garden_pair_matches(boxes[i - 1], boxes[i],
                                                stacked=guide and not split, wide=not guide and not split):
                    return None

        text = re.sub(r'\s*/\s*', '/', ' '.join(parts)).strip()
        fields = cls.GARDEN_LABEL.split(text)
        if len(fields) > 2 or text.count('/') > 1:
            return None
        if len(fields) == 2:
            before, after = (field.strip(' :：') for field in fields)
            # The results screen has other statistics before the weekly points row.
            if before and after and (guide or '/' in before or cls.GARDEN_CAP.search(before)
                                     or re.fullmatch(r'[\d., +\-]+', before)):
                return None
            text = after or before
            if cls.GARDEN_CAP.fullmatch(text):
                return True

        # The guide shows a score above its label. A bare 6000 can be the last reward threshold.
        suffix = rf'/{cls.GARDEN_TARGET_POINTS}'
        if guide and len(fields) == 2:
            suffix = rf'(?:{suffix})?'
        score = re.fullmatch(rf'(0|[1-9][0-9]{{0,3}}){suffix}', text)
        if not score or int(score[1]) > cls.GARDEN_TARGET_POINTS:
            return None
        return int(score[1]) == cls.GARDEN_TARGET_POINTS

    def find_best_garden_feature(self):
        matches = []
        for feature_name in self.garden_features:
            if not self.feature_exists(feature_name):
                continue
            if feature_name == 'garden_get_confirm_gray' or feature_name == 'garden_not_interested_confirm':
                continue
            if feature_name == 'garden_not_interested':
                matches.extend(self.find_feature(feature_name, vertical_variance=0.4))
            else:
                matches.extend(self.find_feature(feature_name))
        for priority_feature in self.garden_priority_features:
            priority_matches = [
                match for match in matches
                if match.name == priority_feature
            ]
            if priority_matches:
                return max(priority_matches, key=lambda box: box.confidence)
        return max(matches, key=lambda box: box.confidence, default=None)

    def _choose_first_blessing(self):
        """At Garden Entrance, choose first blessing"""
        # 投屏/触屏下这三个坐标是按 1920x1080 标定的 PC 点位, 一律不走。
        if self._is_phone_mirror():
            self._phone_prepare_garden_start()
            return
        # click blessing botton
        self.click(965 / 1920, 860 / 1080, after_sleep=2)
        # choose blessing1(Add-on)
        self.click(700 / 1920, 666 / 1080, after_sleep=2)
        # confirm
        self.click(1600 / 1920, 900 / 1080, after_sleep=2)


if __name__ == "__main__":
    run_task(config, task=GardenTask, debug=True)
