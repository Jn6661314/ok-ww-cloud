import math
import os
import re
import time
import unicodedata
from datetime import datetime, timedelta
from typing import List

import numpy as np

from ok import BaseTask, Logger, find_boxes_by_name, og, find_color_rectangles, mask_white, Box
from ok import CannotFindException, TaskDisabledException, WaitFailedException
from ok.core.events import communicate
from ok import safe_get
from ok.task.exceptions import WaitFailedException
import cv2

from src.Labels import Labels
from src.cloud_queue import format_wait, format_waiting_message, parse_cloud_queue_texts, queue_timeout_seconds
from src.challenge_entry import ensure_team_page, team_page_visible
from src.game_launcher import wait_for_update_restart
from src.scene.WWScene import WWScene
from src.task.touch_mode import TouchMode, TOUCH_MENU_BACK_KEY, TOUCH_BOOK_CLICK, TOUCH_ACTIVITY_CLICK
from src.task import android_world
from src.task import android_book

logger = Logger.get_logger(__name__)
# 投屏下某个校准键没绑时只提示一次, 否则连招循环会把日志刷爆。
_PHONE_MIRROR_UNMAPPED_WARNED = set()


def phone_mirror_combat_no_move(task, key):
    """战斗中手机投屏不发方向/摇杆输入(大世界寻路不受影响)。

    手游战斗是站桩输出, 本来就不需要走位; 而投屏下 w/a/s/d 不是点一下
    方向图标, 而是「按住摇杆中心 -> 拖到方向 -> 松开」的滑动手势。它和
    技能点击/锁敌交错时会被 NectarLink 读成划屏, 甚至触发系统的上滑回
    主页, 表现就是战斗中画面莫名滑动、应用退出。

    ``send_key_up`` 永远放行, 否则之前按住的摇杆会卡住。写成模块级函数,
    让用 SimpleNamespace 直接调 send_key 的测试也能走同一判断。
    """
    if getattr(getattr(task, 'touch', None), 'is_phone_mirror', False) is not True:
        return False
    if str(key).strip().lower() not in ('w', 'a', 's', 'd'):
        return False
    return bool(getattr(task, '_in_combat', False))


def invert_for_ocr(image):
    """OCR 反色预处理：白字转黑字、亮背景转暗背景，提高浅色/白字识别率。"""
    if image is None:
        return image
    return 255 - image


number_re = re.compile(r'(\d+)')
stamina_re = re.compile(r'(\d+)/(\d+)')
LOGIN_TEXTS = ["登录", re.compile('Log|点击连接|Click to Connect', re.IGNORECASE), '登入']
CONNECT_TEXT = re.compile(
    r'[点點][击撃擊]\s*[连連联聯](?:[线線]|接)|Click\s+to\s+Connect', re.IGNORECASE)
LOGIN_CLICK_SETTLE_TIME = 4  # seconds; keep below AutoLoginTask trigger_interval (5) so triggers don't overlap
LOGIN_TIMEOUT = 600
UPDATE_PROGRESS = re.compile(
    r'正在(?:下[载載]|校[验驗]|[验驗][证證]|解[压壓]|更新|编译着色器|編譯著色器)|'
    r'Downloading|Verifying (?:game files|resources)|Updating resources|Compiling shaders', re.IGNORECASE)
UPDATE_ERROR = re.compile(
    r'(?:下[载載]|更新|校[验驗]|[验驗][证證]|网络|網路).{0,12}(?:失[败敗]|错误|錯誤|异常|異常|超[时時])|'
    r'(?:download|update|verification|network|connection).{0,20}(?:failed|error|timed out)|'
    r'failed to (?:download|update|verify)', re.IGNORECASE)
UPDATE_RESTART = re.compile(r'游戏即将重启|遊戲即將重啟|game (?:will|is about to) restart', re.IGNORECASE)
UPDATE_CONFIRM = re.compile(r'^(确认|確認|确定|確定|Confirm|OK)$', re.IGNORECASE)
RECHALLENGE_TEXT = re.compile(r'^\s*(?:重新挑战|重新挑戰|再次挑战|再次挑戰|Rechallenge)\s*$', re.IGNORECASE)
CONTINUE_PROMPT_PATTERN = re.compile(
    r'点击(?:任意)?空白处(?:继续|关闭)|點擊(?:任意)?空白處(?:繼續|關閉)|'
    r'(?:click|tap)\s+(?:anywhere|(?:the\s+)?blank\s+(?:area|space))\s+to\s+(?:continue|close)|'
    r'(?:click|tap)\s+to\s+continue',
    re.IGNORECASE,
)
# 云游戏网页弹窗, 如 【云服务错误：1020】检测到您已长时间未进行操作，已和服务器断开连接。
# 1020 弹窗按钮是"退出游戏", 4012 只有"确定"; 两者都会回到云游戏首页。
CLOUD_DISCONNECT_TEXTS = re.compile(r'云服务错误|服务器断开|断开连接')
CLOUD_EXIT_GAME_TEXTS = re.compile(r'^(退出游戏|确定)$')
CLOUD_RELOGIN_TIMEOUT = 600
# 安卓端(模拟器)"连接已断开"弹窗: 画面后面仍然是大世界, in_team 判定依然为 True,
# 任务会以为一切正常, 但所有点击都被弹窗挡住, 表现同样是"卡住不动"。
# 该弹窗只有"确认"一个按钮, 点掉后游戏会退回登录页, 由 wait_login 重新登录。
ANDROID_DISCONNECT_TEXTS = re.compile(r'连接已断开|連接已斷開|断开连接|斷開連接|重新登录|重新登錄|重新連線')
# 弹窗按钮文案: 常规"确认"外, 部分版本掉线弹窗的按钮就是"重新登录/重新连接",
# 不加进候选会让 OCR 找不到按钮, 弹窗永远点不掉(表现为"卡住不动")。
ANDROID_CONFIRM_TEXTS = ['确认', '確認', '重新登录', '重新登錄', '重新连接', '重新連線', '重新連接']
# 掉线频率统计: 短时间内反复掉线基本是模拟器/网络环境问题(脚本无法根治),
# 攒够次数提示一次用户检查 MuMu 网络设置, 避免每 3 分钟刷一条通知。
ANDROID_DISCONNECT_GUIDE_SHORT = (
    'MuMu 短时间内频繁掉线，脚本已自动重连；建议关闭 MuMu 的后台省电/限帧设置，'
    '详见日志中的完整排查建议。')
ANDROID_DISCONNECT_GUIDE = (
    'MuMu 频繁掉线完整排查建议:\n'
    '1. MuMu 设置中心 → 性能/其他: 关闭"后台挂机时限制帧率/智能省电"类选项;\n'
    '2. MuMu 挂机时不要最小化到托盘, 保持后台网络开启;\n'
    '3. 模拟器安装目录 Nemu\\EmulatorShell\\networkReset.bat 以管理员运行后重启模拟器;\n'
    '4. 仍频繁掉线可尝试更换 DNS(114.114.114.114)或使用游戏加速器。')
ANDROID_DISCONNECT_GUIDE_INTERVAL = 1800  # 同一条设置建议的再次提醒间隔(秒)
ANDROID_DISCONNECT_GUIDE_THRESHOLD = 3    # 10 分钟内掉线多少次后提醒
ANDROID_DISCONNECT_GUIDE_WINDOW = 600
# CLOUD ACCOUNT ENTRY PATCH: cloud game can take minutes to load after clicking
# "进入游戏"; the home-page button stays visible, so clicks must be throttled.
CLOUD_START_COOLDOWN = 60
# Graded cooldown (seconds): the first "开始游戏" click often does not register,
# so retry quickly a couple of times, then back off to avoid restarting the queue.
CLOUD_START_COOLDOWNS = (0, 8, 30, CLOUD_START_COOLDOWN)
# 云鸣潮网页排队界面识别: 按页面上的预计等待时间放宽等待预算, 最长 4 小时。
CLOUD_QUEUE_MAX_WAIT = 4 * 3600
CLOUD_QUEUE_LOG_INTERVAL = 60
# 「传送」按钮的两套判据:
#   1) PC 模板 —— fast_travel_custom(地图上的黑色圆点) / gray_teleport(灰色传送点)
#      / remove_custom。点开"残像聚落"后地图上出现灰色传送点时走这一套。
#   2) OCR  —— 新界面(云游戏/移动端)点开聚落后, 右侧详情页底部是一个黑底白字的
#      「快速旅行」按钮, PC 模板在上面完全匹配不上(实测最高匹配度只有 0.02~0.28,
#      阈值 0.7 永远达不到), 只能靠 OCR 认字定位。
#      OCR 文本可能是"快速旅行", 也可能夹空格, 所以精确串 + 容错正则一起用。
#      **手机投屏地图详情页的按钮其实写的是「前往」**(2026-12-15 实机确认:
#      右侧面板底部两个按钮 = 追踪 / 前往, 全画面 OCR 根本读不到"快速旅行"),
#      这就是刷 4C 时 wait_click_travel 10s 超时的根因。
TRAVEL_BUTTON_TEXTS = ('快速旅行', '快速传送', '前往',
                       re.compile(r'快\s*速\s*[旅传]\s*[行送]'), re.compile(r'前\s*往'))
TRAVEL_BUTTON_SEARCH_BOX = (0.4, 0.55, 1.0, 1.0)
# 投屏 UI 改版后按钮可能上移；先用原区域保证不误认，找不到再扩大右下区域。
TRAVEL_BUTTON_SEARCH_BOX_WIDE = (0.35, 0.25, 1.0, 1.0)
# 手机投屏的地图详情页布局跟 PC 差很远, 按钮可能在左侧或中间; 上面两块都空了
# 再全画面找一次(只认"快速旅行/快速传送"整串, 不会把地图上的地名误当按钮)。
TRAVEL_BUTTON_SEARCH_BOX_FULL = (0.0, 0.0, 1.0, 1.0)
# 「是否快速旅行至附近信标并追踪目标」弹窗: 勾选框"本次登录不再提示" + 确认按钮。
# 实机 2400x1080 归一化坐标(弹窗居中, 勾选框在中间那行左侧)。
PHONE_TRAVEL_CONFIRM_CHECKBOX = (0.454, 0.556)
# 弹窗一般 0.3s 内就出来; 10 次 x 0.3s = 3s 足够, 不要在这里长时间阻塞。
PHONE_TRAVEL_CONFIRM_RETRIES = 10
# 传送确认弹窗: PC 有 confirm_btn_* 模板, 移动端/新界面模板同样匹配不上, 用 OCR 兜底。
CONFIRM_BUTTON_TEXTS = ('确认', '確定', '确定', re.compile(r'确\s*认|確\s*認'))
CONFIRM_BUTTON_SEARCH_BOX = (0.3, 0.3, 0.7, 0.85)
# 安卓索拉指南左列的类别图标(PC 模板), 用于判断书是否已经打开
ANDROID_BOOK_TAB_FEATURES = ('gray_book_quest', 'gray_book_boss', 'gray_book_weekly', 'gray_book_all_monsters')
# 左列四个类别图标在归一化帧上的预期纵向位置(相对帧高)。实测 808 高画面里
# 分别是 y≈191/323/461/729。笔画 IoU 只有 0.4 出头时经常把「每日」匹配到
# 下面几行的图标上(实测 quest 命中 y=717), 点进去自然是错的页面。低置信
# 匹配必须再做一次位置合理性校验, 超过半个行距就判为误匹配。
ANDROID_BOOK_TAB_Y_RATIOS = {
    'gray_book_quest': 0.176,
    'gray_book_boss': 0.304,
    'gray_book_weekly': 0.437,
    'gray_book_all_monsters': 0.548,
}
# 左列页签的横向位置(相对帧宽)。实机 2026-12-15 量测: 图标列中心 x≈0.062。
ANDROID_BOOK_TAB_X_RATIO = 0.062
ANDROID_BOOK_TAB_Y_TOLERANCE = 0.09
# 首领书里的「无音区」子分类: PC 端 open_boss_book 点写死 (0.24, 0.73),
# 但移动端(手机投屏)书页布局完全不同 —— 实测日志 2026-12-02:
#   left_click wuyin (461, 788) -> can't find boss_proceed -> 每日任务中断
# 项目里本来就有 book_wuyin 模板(四角星图标, 1920x1080 @ 209,493)却从没用上。
# 触屏端改为先按模板定位再点, 定位不到才回退固定坐标。
ANDROID_BOOK_SUB_TAB_FEATURES = {
    'wuyin': 'book_wuyin',
}
# 子分类图标在书页面板内的搜索范围(相对全屏)。手机投屏书页是移动端布局,
# 无音区图标不在 PC 的 0.24/0.73; 给一个较宽的面板区域让模板自己找。
ANDROID_BOOK_SUB_TAB_BOX = (0.0, 0.12, 0.55, 0.92)
ANDROID_BOOK_SUB_TAB_THRESHOLD = 0.55
# ---- 移动端书页: 全部靠 OCR 认文字定位, 不用比例/固定坐标 ----------------
# 外层四个类别图标本身没有文字(OCR 认不到), 但书页左列永远是文字分类行:
#   ［素材获取］培养目标 / 模拟领域 / 凝素领域 / 讨伐强敌 / 战歌重奏 /
#              无音清剿 / 残象聚落
# 所以"书打开了吗"= OCR 认到任意一行分类文字; "点哪个分类"= OCR 点对应文字。
# 认文字对分辨率、UI 缩放、语言切换都免疫, 也不会因为图标高亮变色而失配。
BOOK_PAGE_TEXTS = ('素材获取', '培养目标', '模拟领域', '凝素领域', '讨伐强敌',
                   '战歌重奏', '无音清剿', '残象聚落', '索拉指南', '残象探寻')
BOOK_TAB_TEXTS = {
    'gray_book_boss': ('讨伐强敌', '讨伐'),
    'gray_book_weekly': ('战歌重奏', '战歌'),
    'gray_book_quest': ('培养目标', '每日任务'),
    'gray_book_all_monsters': ('残象聚落', '无音清剿'),
}
# 分类文字所在区域: 书页左半边的列表列。
BOOK_TEXT_SEARCH_BOX = (0.0, 0.04, 0.40, 0.96)
# 左列最下面一格(「梦魇拔除」)所在区域: 只取左列, 不含右侧奖励列表。
BOOK_LAST_CATEGORY_SEARCH_BOX = (0.05, 0.05, 0.31, 0.97)
# 右侧奖励列表区域: 用来确认"点完分类, 列表真的换成这个分类了"。
BOOK_LIST_SEARCH_BOX = (0.32, 0.08, 1.0, 0.98)
# 点按 OCR 框时额外抬高的比例(占画面高)。
# 旧值 0.06 是在「云窗口比整幅画面矮、抓帧把标题栏算进画面」时标定的补偿量;
# 现在窗口按 视频 540 + 标题栏/工具条 87 开(1200x636), 抓帧就是一整幅,
# OCR 框换算出来就是真实位置, 再抬反而点到上一行, 所以归零。
BOOK_TOUCH_Y_BIAS = 0.0
# 二级分类(PC 端 open_boss_book 的 name) 对应的文字。
BOOK_SUB_TAB_TEXTS = {
    'moni': ('模拟领域',),
    'ningsu': ('凝素领域', '凝素'),
    'qiangdi': ('讨伐强敌', '讨伐'),
    'zhange': ('战歌重奏', '战歌'),
    'wuyin': ('无音清剿', '无音'),
    'canxiang': ('残象聚落', '残象'),
    # 字形接近, OCR 常把「魇」读成「魔/魘」; 只认「梦魇」会让点分类后白等 5×5s。
    'mengyan': ('梦魇', '梦魔', '梦魘'),
}
# 列表行尾的挑战按钮: 移动端是「直接挑战」, PC 是「前往挑战」。
BOOK_PROCEED_TEXTS = ('直接挑战', '前往挑战', '挑战', '前往')
# 点「直接挑战」后弹出的详情页(讨伐强敌/战歌重奏/无音清剿/凝素领域/模拟领域
# 都是这一套): 左列是「推荐等级NN」, 右下是「单人挑战」。不点这两个按钮永远
# 进不了队伍界面。
BOOK_LEVEL_SEARCH_BOX = (0.03, 0.10, 0.42, 0.70)
BOOK_SINGLE_SEARCH_BOX = (0.55, 0.75, 1.0, 0.95)
BOOK_SINGLE_CHALLENGE_TEXTS = ('单人挑战', '双人挑战', '开始挑战', '开启挑战', '挑战')
BOOK_PROCEED_SEARCH_BOX = (0.0, 0.05, 1.0, 0.96)
# 移动端点完「直接挑战」进的是队伍界面(底部「快速编队 / 开启挑战」),
# PC 的 team_screen 模板在投屏上认不出来, 用文字代替。
TEAM_SCREEN_TEXTS = ('开启挑战', '快速编队', '队伍')
TEAM_SCREEN_SEARCH_BOX = (0.0, 0.0, 1.0, 1.0)
# MuMu 手游只有 1/2 两颗切换键, 对应当前编队中不在场的两个队友。
# 队伍识别以配置的编队为准, 不在战斗期间做画面 OCR(技能特效/伤害数字
# 会干扰徽章识别, 造成误判)。
# 绝不能发 3 键 —— 模拟器键位映射里没有绑定, 发了等于没按,
# 切到 3 号位就会永远失败并在 10 秒后中断战斗。
ANDROID_SWITCH_KEYS = ('1', '2')
# ---- 云鸣潮任务栏进度 OCR (v1.8.35) -------------------------------------
# 左侧任务追踪栏会显示「清理残象 2/3」「无音区挑战 1/3」这类进度。
# 云游戏血条/锁定图标在切波次时会短暂消失, 仅靠它们判断"打完了"会提前
# 走向奖励, 宝箱没刷新 -> walk_to_treasure 30 秒超时 -> 日常任务中断。
# 这里把任务栏的 n/m 当作"这一场到底打没打完"的权威判据; 只在浏览器端
# 使用, 且 1 秒内复用结果, 避免战斗每帧跑 OCR。
TASK_PROGRESS_BOX = (0.01, 0.10, 0.32, 0.50)
# 手机投屏任务栏: NectarLink 画面可能带裁剪/黑边, 左侧任务区比云游戏更靠上,
# 用更宽的范围覆盖; 读不到 n/m 时 get_task_progress 返回 None, 不会误判。
PHONE_MIRROR_TASK_PROGRESS_BOX = (0.0, 0.06, 0.42, 0.62)
TASK_PROGRESS_RE = re.compile(r'(?<!\d)(\d{1,2})\s*[/／]\s*(\d{1,2})(?!\d)')
TASK_PROGRESS_HINT_RE = re.compile(
    r'残象|殘象|残响|殘響|无音区|無音區|挑战|挑戰|清理|净化|淨化|Tacet|Discord', re.I)
TASK_PROGRESS_TTL = 1.0
# ---- 战斗结束文字提示（左侧任务栏 / 屏幕中间结算）----
# 4C 副本打完后游戏会在左侧任务栏或屏幕中间提示挑战结束，不能只靠血条/锁定
# 消失等几秒超时，更不能没看到结束提示就当成打完了。
COMBAT_END_NOTICE_RE = re.compile(
    r'挑战成功|挑戰成功|挑战完成(?!条件)|挑戰完成(?!條件)|挑战结束|挑戰結束|'
    r'战斗结束|戰鬥結束|战斗胜利|戰鬥勝利|挑战胜利|挑戰勝利|'
    r'讨伐成功|討伐成功|讨伐完成|討伐完成|征讨完成|征討完成|清理完成|清除完成|任务完成|任務完成|'
    r'Challenge\s*(?:Complete|Success|Clear)', re.I)
COMBAT_END_CENTER_BOX = (0.20, 0.20, 0.80, 0.72)
COMBAT_END_LEFT_BOX = (0.0, 0.06, 0.38, 0.60)
COMBAT_END_NOTICE_TTL = 0.6
# ---- 拾取提示：两条横向白线 + 裁剪 OCR ----
# 角色走动时全屏 OCR 容易漏字。画面出现提示框的上下两条白线就停步，
# 只在提示框附近裁剪识别；两次都读不到「吸收/拾取」再继续走。
PICKUP_PROMPT_BOX = (0.22, 0.28, 0.82, 0.80)
PICKUP_TEXT_RE = re.compile(r'吸收|拾取|收取|Absorb|Pick\s*up', re.I)
PICKUP_LINE_MAX_ATTEMPTS = 2
PICKUP_LINE_RETRY_INTERVAL = 0.28
PICKUP_LINE_SKIP_SECONDS = 1.2
# 云鸣潮找不到宝箱时最多续打几轮; 仍找不到就交回上层自恢复, 不让异常炸掉日常。
CLOUD_TREASURE_RETRIES = 3
# ---- 安卓编队锁定 (v1.5.13) --------------------------------------------
# 手游右上角队伍栏是圆形头像, 直径约 110px@1920x1080, 是 PC 端头像(约 64px)
# 的 1.7 倍。PC 头像模板(char_*)固定尺度直接匹配必然弱匹配 —— 实测同一队
# 2 秒内读出 4 种组合(漂泊者/渊武/仇远/绯雪乱串), char_type 随之漂移,
# 切人优先级/奶妈逻辑全废。
# 修复分三层:
#   1) 全局配置 'MuMu 安卓 Config'->'MuMu 编队' 手填角色名(最高优先级, 零识别);
#   2) 自动: 把队伍栏裁剪后缩放 0.58 倍到 PC 头像尺度再模板匹配(命中率高);
#   3) 连续 ANDROID_TEAM_LOCK_MIN_VOTES 次识别一致才锁定; 锁定后 load_chars
#      完全跳过模板匹配(战斗期间零 OCR, 响应"编队为准、战斗期不识别")。
ANDROID_TEAM_BAR_BOX = (0.850, 0.185, 0.970, 0.620)  # 队伍栏整体区域 (x1,y1,x2,y2)
ANDROID_TEAM_BAR_SCALE = 0.58  # 手游头像缩放到 PC 头像尺度的系数
# 每个编队槽位的头像中心 y(相对全屏)。头像中心 x 见 ANDROID_CHAR_CENTER_X_CANDIDATES。
# ⚠️ 2026-12-05 实机标定(用用户真实头像截图当模板, 在缩小后的 canvas 上匹配):
#   两个头像 canvas 中心 y=257/345(粉发/黑白发), x=1967; 反算得
#   y≈0.277/0.417/0.558, x≈0.880。此前改成 (0.166,0.305,0.444) 是**误判**
#   —— 那次抓的是被遮挡窗口的过期缓存帧, 且把 canvas 框画回原图导致假错位。
#   正确做法是「置顶窗口 + 全屏截图」抓实时帧, 并在 canvas 坐标系验证。
# 投屏画面区比例会在 2.2:1 与 2.1:1 之间抖动, 同一头像在不同比例帧里的
# 归一化 y 会整体偏移; 因此给出多组候选(本次实测组排第一), 识别时逐组
# 尝试并选"认出头像最多且置信度最高"的一组, 不再只信单一标定。
ANDROID_CHAR_SLOT_CENTER_Y = (0.240, 0.366, 0.492)
ANDROID_CHAR_SLOT_Y_CANDIDATES = (
    # 2026-12-15 实机标定(最大化 2560x1494 投屏窗, 20:9 横屏): 队伍栏两个
    # 头像中心落在归一化 1080 帧的 y≈259/395, 比旧标定高 40~55px。搜索框半
    # 径只有 40px, 旧值只能擦到头像边缘, 平方根识别不到 —— 新值排第一。
    (0.240, 0.366, 0.492),
    (0.277, 0.417, 0.558),  # 2026-12-05 旧标定(在本次画面上偏低)
    (0.259, 0.403, 0.547),  # 更早的标定, 兼容
    (0.166, 0.305, 0.444),  # 早期误标(缓存帧), 留作其它画面比例兜底
    (0.154, 0.300, 0.446),
)
# 头像中心 x 比例候选(相对帧宽)。2026-12-15 抓真实投屏帧核对: 0.909 正对
# 头像中心, 0.880 偏左约 73px —— 搜索框半径只有 40px, 用它必然擦不到头像,
# 这就是"只认出 2 个头像/认不出当前角色"的直接原因。0.880 留作其它画面比例兜底。
ANDROID_CHAR_CENTER_X_CANDIDATES = (0.909, 0.880)
ANDROID_TEAM_VOTE_WINDOW = 7  # 投票窗口(最近 N 次识别)
ANDROID_TEAM_LOCK_MIN_VOTES = 3  # 连续一致次数达到即锁定
ANDROID_TEAM_RECHECK_INTERVAL = 15  # 已锁定后复检间隔(秒), 用于自动跟随换队
# 自动识别阈值: 手游头像构图与 PC 模板不同, 低阈值必然张冠李戴(实测 0.6 时
# 同一队读出 渊武/仇远/漂泊者 乱串), 提到 0.72 只接受高置信匹配。
ANDROID_DETECT_THRESHOLD = 0.72
# 手机投屏分辨率低(实测画面被压到 720p 甚至更低), 头像模板匹配分数整体下降。
# 固定 0.72 会把正确角色也判成 None。改用"多尺度 + 分层阈值": 先用原阈值挑
# 高置信结果, 没有足够头像再逐步放宽; 放宽时要求第一名明显优于第二名,
# 避免低清画面把相似头像张冠李戴。
ANDROID_TEAM_BAR_SCALES = (0.58, 0.52, 0.64, 0.46)
ANDROID_DETECT_THRESHOLDS = (0.72, 0.62, 0.55)
ANDROID_DETECT_MIN_MARGIN = 0.04  # 放宽阈值时第一名至少要比第二名高这么多
NOTIFICATION_RED = {'r': (150, 255), 'g': (0, 100), 'b': (0, 150)}
f_white_color = {
    'r': (235, 255),  # Red range
    'g': (235, 255),  # Green range
    'b': (235, 255)  # Blue range
}
processed_feature = False
WIDE_MODE_UI_SCALE = 0.75
# 编队界面的判据。team_close 是可交互按钮, 鼠标悬停时会放大变形, 匹配分数掉到 0.62;
# team_start_challenge 在同一帧不随悬停变化, 且下一步本来就要点它。
TEAM_SCREEN_FEATURES = ('team_start_challenge', 'team_close')
BOOK_SCROLL_X = 0.973
BOOK_SCROLL_BOTTOM = 0.8806
BOOK_VISIBLE_ROWS = 4
FIELD_BOSS_COUNT = 25


def _login_window(task):
    manager = task.executor.device_manager
    device = manager.get_preferred_device()
    if device and device['device'] == 'windows' and manager.hwnd_window:
        return manager.hwnd_window.capture_target_signature[0]


def _resume_login(task, old_hwnd):
    task._update_hwnd = None
    if not wait_for_update_restart(task, old_hwnd):
        _login_timeout(task, True)
    task._update_seen = True


def _login_timeout(task, login_screen_visible):
    # A nested DailyTask shares the outer scheduled task's executor. Let it
    # report the failure and save its screenshot before quitting.
    active_task = task.executor.current_task
    if active_task is not None and active_task.exit_after_task:
        task.executor.submit(communicate.quit.emit, name='quit after login timeout')
    if login_screen_visible:
        raise CannotFindException(task.tr('Timed out on the game login screen.'))


class BaseWWTask(BaseTask):
    map_zoomed = False

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.monthly_card_config = self.get_global_config('Monthly Card Config')
        self.char_config = self.get_global_config('Character Config')
        self.key_config = self.get_global_config('Game Hotkey')  # 游戏热键配置
        # MuMu/安卓编队(可选, 用户手填则"编队为准"完全跳过画面识别)
        self.android_config = self.get_global_config('MuMu 安卓 Config')
        self.next_monthly_card_start = 0
        self.login_screen_visible = False
        self.scene: WWScene | None = None
        # 安卓触屏/PC/云 语义操作统一入口(返回与打开菜单在触屏是同一个按钮)
        self.touch = TouchMode(self)

    def is_browser(self):
        # 上游官方单测会用 __new__ 构造轻量 task（没有 _executor），不要把缺属性抛出去。
        try:
            return bool(super().is_browser())
        except (AttributeError, TypeError):
            return False

    def is_adb(self):
        """是否为安卓端设备。

        除了真机/模拟器(ADB), **手机投屏**(NectarLink 把手机画面投到本机窗口)
        也是安卓端: 画面就是手游画面, 编队识别/切人/大世界判定都该走安卓分支。
        它的抓屏与输入走 windows 链路(抓窗口 + 真实键鼠点击), 与 ADB 无关。

        框架原实现只看 device 字段('adb'/'emulator'), 这里补上手机投屏的判定。
        """
        device = None
        manager = None
        try:
            manager = self._executor.device_manager
            device = manager.get_preferred_device()
        except Exception:
            device = None
        # 投屏模式下 preferred 可能还指着上一次选的设备, 或干脆被刷新流程清掉。
        # 此时不能退回 PC 路径 —— 否则「MuMu 安卓 Config」的手动编队完全不生效,
        # 又去用 PC 的 char_N_text 徽章模板乱认(画面里根本没有那些徽章)。
        if not isinstance(device, dict):
            device = None
        if manager is not None and (
                getattr(manager, 'phone_mirror_engine_mode', False) is True
                or getattr(manager, 'phone_mirror_mode', False) is True):
            if device is None or device.get('phone_mirror') or device.get('device') == 'windows':
                return True
        if not device:
            return None
        if device.get('phone_mirror'):
            return True
        return device.get('device') == 'adb' or device.get('device') == 'emulator'

    def back(self, *args, after_sleep=0, **kwargs):
        """安卓触屏统一返回语义: back == 打开菜单 == 键位表的 ` 键(KEYCODE_GRAVE)。

        基类 back() 会发 esc(ADB 下即 KEYCODE_BACK), 在 MuMu 等模拟器上会弹
        "确定退出游戏"而不是返回/菜单。触屏下所有 back() 一律走 ` 键;
        PC/云游戏行为不变。
        """
        if getattr(getattr(self, 'touch', None), 'is_touch', False):
            self.send_key(TOUCH_MENU_BACK_KEY, after_sleep=after_sleep)
        else:
            super().back(*args, after_sleep=after_sleep, **kwargs)

    # ---- 安卓模拟器(Pynput 真实键盘)输入 ------------------------------------
    # MuMu 手游靠"键位映射"操作: 模拟器把【真实 Windows 键盘事件】转成屏幕触摸。
    # ADBInteraction.send_key 走 `input keyevent KEYCODE_xxx`, 是安卓系统层按键,
    # 手游根本不认 —— 表现就是: 手动按 Y 能锁敌, 脚本 send_key('y') 却毫无反应,
    # 技能键 e/q/r 发出去没有动画(click_liberation 一直 timeout)。
    # 这里在 ADB 模拟器(带 hwnd_window, 排除真机)上叠加一次 Pynput 真实键盘事件,
    # 等价于手动按键, 触发模拟器键位映射。手游不响应原生 keyevent, 故叠加不会
    # 造成"按两次"; 真机无 hwnd_window, 仍只走原本的 ADB keyevent, 行为不变。
    def _adb_keymap_available(self):
        if not self.is_adb():
            return False
        try:
            dm = getattr(self.executor, 'device_manager', None)
            if dm is None or getattr(dm, 'hwnd_window', None) is None:
                return False  # 真机 ADB 没有模拟器窗口
            from ok.device.interaction_methods.adb import ADBInteraction
            return isinstance(getattr(self.executor, 'interaction', None), ADBInteraction)
        except Exception:
            return False

    def _adb_focus_window(self):
        """Pynput 真实键盘只会送到前台窗口, 发送前先把 MuMu 窗口切到前台。

        上游 PynputInteraction 也用 is_foreground() 拒绝非前台输入; 这里沿用同一
        判据, 但主动 bring_to_front() 一次, 让后台运行的脚本也能触发键位映射。
        """
        if not self._adb_keymap_available():
            return False
        try:
            hwnd_window = self.executor.device_manager.hwnd_window
            is_foreground = getattr(hwnd_window, 'is_foreground', None)
            bring_to_front = getattr(hwnd_window, 'bring_to_front', None)
            if callable(is_foreground) and is_foreground():
                return True
            if callable(bring_to_front):
                bring_to_front()
                time.sleep(0.05)
                if callable(is_foreground) and not is_foreground():
                    logger.debug('adb keymap: MuMu window still not foreground, skip pynput key')
                    return False
            # 桩对象/无前景判据的实现: 不阻断原有输入通道。
            return True
        except Exception as e:
            logger.debug(f'adb focus window failed: {e}')
            return False

    @staticmethod
    def _parse_pynput_key(key):
        from pynput import keyboard
        k = str(key).lower()
        special = {
            'esc': keyboard.Key.esc, 'escape': keyboard.Key.esc,
            'enter': keyboard.Key.enter, 'return': keyboard.Key.enter,
            'space': keyboard.Key.space, ' ': keyboard.Key.space,
            'tab': keyboard.Key.tab,
            'shift': keyboard.Key.shift, 'lshift': keyboard.Key.shift_l,
            'rshift': keyboard.Key.shift_r,
            'ctrl': keyboard.Key.ctrl, 'control': keyboard.Key.ctrl,
            'lctrl': keyboard.Key.ctrl_l, 'rctrl': keyboard.Key.ctrl_r,
            'alt': keyboard.Key.alt, 'lalt': keyboard.Key.alt_l, 'ralt': keyboard.Key.alt_r,
        }
        if k in special:
            return special[k]
        if k.startswith('f') and k[1:].isdigit() and 1 <= int(k[1:]) <= 12:
            return getattr(keyboard.Key, k)
        if len(k) == 1:
            return k  # 字母/数字/反引号等单字符, pynput 直接接受
        return None

    def _adb_real_key(self, key, down_time=0.02, up=True):
        """用 Pynput 发真实键盘事件(触发模拟器键位映射)。返回是否成功。"""
        if not self._adb_keymap_available() or not self._adb_focus_window():
            return False
        try:
            parsed = self._parse_pynput_key(key)
            if parsed is None:
                return False
            from pynput import keyboard
            ctrl = keyboard.Controller()
            ctrl.press(parsed)
            if up:
                time.sleep(min(max(down_time, 0.01), 0.2))
                ctrl.release(parsed)
            return True
        except Exception as e:
            logger.debug(f'adb real key failed for {key}: {e}')
            return False

    def send_key(self, key, down_time=0.02, interval=-1, after_sleep=0):
        """触屏下把所有 esc 改写为键位表的 ` 键(返回/菜单是同一个按钮)。

        覆盖 BaseCombatTask / DailyTask / CombatCheck 等散落的 send_key('esc'),
        无需逐个修改; ADB 输入通道下 ` 会映射为 KEYCODE_GRAVE。

        安卓模拟器上叠加 Pynput 真实键盘, 触发 MuMu 键位映射(见 _adb_real_key)。
        """
        if getattr(getattr(self, 'touch', None), 'is_touch', False) and str(key).lower() in ('esc', 'escape'):
            key = TOUCH_MENU_BACK_KEY
        if phone_mirror_combat_no_move(self, key):
            logger.debug(f'手机投屏: 战斗中忽略移动键 {key}')
            return False
        if getattr(getattr(self, 'touch', None), 'is_phone_mirror', False) is True:
            # 框架的 validate_key 只认单字符和 VALID_NAMED_KEYS, battle_pass /
            # f2 / f_break 这类语义键不在其中 —— 以前一到这里就抛
            # HotkeyConfigException, 整条每日任务中断(日志里 12:56 那次)。
            # 手机投屏下它们本来就由 interaction 查键位表变成触点, 不该再过
            # 键盘校验; PC / MuMu 仍走原来的 send_key, 行为不变。
            # 只匹配校准项里的多字符键: esc/escape 这类别名仍按普通键处理,
            # 不要把 PC 上的 esc 也绕过去。
            try:
                from src import phone_mirror_keymap as keymap
                calibration_keys = {name for name, _label in keymap.CALIBRATION_KEYS}
                semantic_keys = {name for name in calibration_keys if len(name) > 1}
                semantic = key in semantic_keys
                # 游戏只认触点。没校准的键以前会静默发 Android keyevent /
                # PC 键盘事件, 两个都打不到手机上, 角色连招只剩普攻可用。
                # 明确提示一次并直接返回 False, 让切人逻辑不要推进下标。
                # 不能只查校准表里的固定名字: 用户把大招改成自定义键时,
                # 那个键不在表里, 以前会静默发 Android keyevent(白按),
                # 表现为"满能量但不放大招"。这里统一查实际映射。
                if keymap.lookup(key) is None:
                    if key not in _PHONE_MIRROR_UNMAPPED_WARNED:
                        _PHONE_MIRROR_UNMAPPED_WARNED.add(key)
                        logger.warning(
                            f'手机投屏: 键 {key} 未校准, 这次按键已跳过。'
                            '请在「手机投屏/远程串流」->「校准键位」里点一次, '
                            '否则角色连招/声骸技能/大招不会生效')
                    return False
            except Exception:
                semantic = False
            if semantic:
                self.executor.interaction.send_key(key, down_time=down_time)
                if after_sleep > 0:
                    self.sleep(after_sleep)
                return True
        if self._adb_keymap_available():
            self._adb_real_key(key, down_time=down_time)
        return super().send_key(key, down_time=down_time, interval=interval, after_sleep=after_sleep)

    def send_key_down(self, key, after_sleep=0):
        """安卓模拟器长按走位 / 手机投屏长按技能: 按下后保持到 send_key_up。"""
        if phone_mirror_combat_no_move(self, key):
            logger.debug(f'手机投屏: 战斗中忽略长按移动键 {key}')
            return False
        if getattr(getattr(self, 'touch', None), 'is_phone_mirror', False):
            # 工坊角色代码用 key_down/key_up 表达"按住这个技能/方向轴"。
            # 已校准的键在投屏下必须变成"手指按住", 不能走 PC 键盘事件。
            try:
                from src import phone_mirror_keymap as keymap
                if keymap.lookup(key) is not None:
                    interaction = getattr(self.executor, 'interaction', None)
                    if interaction is not None:
                        interaction.send_key_down(key)
                        if after_sleep > 0:
                            self.sleep(after_sleep)
                        return True
            except Exception as e:
                logger.debug(f'phone mirror key down failed for {key}: {e}')
        if self._adb_keymap_available():
            # ADBInteraction 没有 send_key_down/up, 不能回落到 super (会 AttributeError)。
            if self._adb_real_key(key, up=False) and after_sleep > 0:
                self.sleep(after_sleep)
            return
        return super().send_key_down(key, after_sleep=after_sleep)

    def send_key_up(self, key, after_sleep=0):
        """安卓模拟器松开走位键 / 手机投屏松开已校准的键。"""
        if getattr(getattr(self, 'touch', None), 'is_phone_mirror', False):
            try:
                from src import phone_mirror_keymap as keymap
                if keymap.lookup(key) is not None:
                    interaction = getattr(self.executor, 'interaction', None)
                    if interaction is not None:
                        interaction.send_key_up(key)
                        if after_sleep > 0:
                            self.sleep(after_sleep)
                        return True
            except Exception as e:
                logger.debug(f'phone mirror key up failed for {key}: {e}')
        if self._adb_keymap_available():
            try:
                parsed = self._parse_pynput_key(key)
                if parsed is not None:
                    from pynput import keyboard
                    keyboard.Controller().release(parsed)
                    if after_sleep > 0:
                        self.sleep(after_sleep)
            except Exception as e:
                logger.debug(f'adb real key up failed for {key}: {e}')
            return  # 同上: 绝不回落到 ADBInteraction 不存在的 send_key_up
        return super().send_key_up(key, after_sleep=after_sleep)

    @property
    def logged_in(self):
        return og.my_app.logged_in

    @logged_in.setter
    def logged_in(self, value):
        og.my_app.logged_in = value

    def is_open_world_auto_combat(self):
        from src.task.AutoCombatTask import AutoCombatTask
        from src.task.TacetTask import TacetTask
        from src.task.DailyTask import DailyTask
        if isinstance(self, AutoCombatTask):
            if not self.in_realm():
                return True
        elif isinstance(self, (TacetTask, DailyTask)):
            return True
        return False

    def zoom_map(self, esc=True):
        if not self.map_zoomed:
            self.log_info(self.tr('zoom map to max'))
            self.map_zoomed = True
            self.send_key('m', after_sleep=1)
            self.click_relative(0.94, 0.33, after_sleep=0.5)
            if esc:
                self.send_key('esc', after_sleep=1)

    def validate(self, key, value):
        message = self.validate_config(key, value)
        if message:
            return False, message
        else:
            return True, None

    def absorb_echo_text(self, ignore_config=False):
        if self.game_lang == 'zh_CN' or self.game_lang == 'en_US' or self.game_lang == 'zh_TW':
            return re.compile(r'(吸收|Absorb)')
        else:
            return None

    @property
    def absorb_echo_feature(self):
        return self.get_feature_by_lang('absorb')

    def get_feature_by_lang(self, feature):
        lang_feature = feature + '_' + self.game_lang
        if self.feature_exists(lang_feature):
            return lang_feature
        else:
            return None

    def set_check_monthly_card(self, next_day=False):
        if self.monthly_card_config.get('Check Monthly Card'):
            now = datetime.now()
            hour = self.monthly_card_config.get('Monthly Card Time')
            # Calculate the next 4 o'clock in the morning
            next_four_am = now.replace(hour=hour, minute=0, second=0, microsecond=0)
            if now >= next_four_am or next_day:
                next_four_am += timedelta(days=1)
            next_monthly_card_start_date_time = next_four_am - timedelta(seconds=30)
            # Subtract 1 minute from the next 4 o'clock in the morning
            self.next_monthly_card_start = next_monthly_card_start_date_time.timestamp()
            logger.info('set next monthly card start time to {}'.format(next_monthly_card_start_date_time))
        else:
            self.next_monthly_card_start = 0

    @property
    def f_search_box(self):
        f_search_box = self.get_box_by_name('pick_up_f_hcenter_vcenter')
        f_search_box = f_search_box.copy(x_offset=-f_search_box.width * 0.3,
                                         width_offset=f_search_box.width * 0.65,
                                         height_offset=f_search_box.height * 6.5,
                                         y_offset=-f_search_box.height * 5,
                                         name='search_dialog')
        return f_search_box

    def find_f_with_claim_text(self):
        return self.find_f_with_text(target_text=[re.compile('领取|領取|Claim', re.IGNORECASE)])

    def ocr_match_with_invert(self, *args, match=None, name=None, **kwargs):
        """先正常 OCR；匹配不到时把同一块图反色再读一遍（白字/亮背景兜底）。

        只有正常读到结果时零额外开销；反色只作兜底，不改变匹配条件。
        """
        boxes = self.ocr(*args, match=match, name=name, **kwargs) or []
        if boxes:
            return boxes
        if kwargs.get('frame_processor') is not None or not match:
            return boxes
        try:
            inverted = self.ocr(*args, match=match, name=name,
                                frame_processor=invert_for_ocr, **kwargs) or []
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_debug(f'OCR 反色兜底失败 {name or match}: {e}')
            return boxes
        if inverted:
            self.log_debug(f'OCR 反色兜底命中 {name or match}: {len(inverted)} 条')
        return inverted

    def wait_screen_stable(self, max_wait=0.35, threshold=6.0):
        """角色移动/镜头惯性时先等画面稳定，再做全屏 OCR，减少移动中漏字。

        每轮都主动 next_frame() 抓新帧：self.frame 在两次抓帧之间是同一张缓存，
        只 sleep 不抓帧会把旧画面误判成“已经稳定”。
        """
        def grab_small():
            try:
                frame = self.next_frame()
                if frame is None:
                    frame = self.frame
                if frame is None:
                    return None
                return cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (64, 36))
            except TaskDisabledException:
                raise
            except Exception:
                return None

        prev = grab_small()
        if prev is None:
            return
        deadline = time.monotonic() + max(0.0, float(max_wait or 0))
        while time.monotonic() < deadline:
            self.sleep(0.08)
            cur = grab_small()
            if cur is None:
                return
            if float(cv2.absdiff(prev, cur).mean()) < threshold:
                return
            prev = cur

    def find_f_with_text(self, target_text=None):
        phone_mirror = getattr(getattr(self, 'touch', None), 'is_phone_mirror', False) is True
        if phone_mirror and target_text is not None:
            # 手机投屏没有“F 拾取键”: 手游的拾取/吸收是屏幕上的按钮（如「吸收」）。
            # OCR 认目标文字，点文字中心；读不到时反色兜底（白字亮背景常漏认）。
            # 先等镜头稳定再 OCR，避免角色移动 / 画面滑动时识别漂移。
            try:
                self.wait_screen_stable()
                found = self.ocr_match_with_invert(
                    0.0, 0.0, 1.0, 1.0, match=target_text, name='phone_pickup_text') or []
            except TaskDisabledException:
                raise
            except Exception as e:
                self.log_debug(f'手机投屏: OCR 拾取文字失败 {e}')
                found = []
            if not found:
                return None
            box = sorted(found, key=lambda b: b.y)[0]
            self.click_box(box, after_sleep=0.6)
            self.log_info(f'手机投屏: 点拾取按钮 {box}')
            return box
        f = self.find_one(Labels.pick_up_f_hcenter_vcenter, box=self.f_search_box, threshold=0.8)
        if not f:
            return None
        if not target_text:
            return f

        start = time.time()
        percent = 0.0
        while time.time() - start < 1:
            percent = self.calculate_color_percentage(f_white_color, f)
            if percent > 0.5:
                break
            self.next_frame()
            self.log_debug(f'f white color percent: {percent} wait')
        if percent < 0.5:
            return None

        if target_text:
            search_text_box = f.copy(x_offset=f.width * 5.2, width_offset=f.width * 6, height_offset=4.5 * f.height,
                                     y_offset=-0.8 * f.height, name='search_text_box')
            text = self.ocr_match_with_invert(box=search_text_box, match=target_text,
                                              name='pickup_text') or []
            logger.debug(f'found f with text {text}, target_text {target_text}')
            if text:
                if text[0].y > search_text_box.y + f.height * 1:
                    logger.debug(f'found f with text {text} below, target_text {target_text}')
                    self.scroll_relative(0.5, 0.5, 1)
                return f
        else:
            return f

    def has_target(self):
        return False

    def walk_to_yolo_echo(self, time_out=8, update_function=None, echo_threshold=0.5):
        last_direction = None
        start = time.time()
        no_echo_start = 0
        while time.time() - start < time_out:
            self.next_frame()
            if self.pickup_prompt_white_lines_present():
                self._stop_last_direction(last_direction)
                last_direction = None
                if self.try_pickup_after_white_lines():
                    self.log_debug('pick echo success')
                    return True
                continue
            if self.pick_f():
                self.log_debug('pick echo success')
                self._stop_last_direction(last_direction)
                return True
            if self.in_combat():
                self.log_debug('pick echo has_target return fail')
                self._stop_last_direction(last_direction)
                return False
            echos = self.find_echos(threshold=echo_threshold)
            if not echos:
                if no_echo_start == 0:
                    no_echo_start = time.time()
                elif time.time() - no_echo_start > 3:
                    self.log_debug(f'walk front to_echo, no echos found, break')
                    break
                next_direction = 'w'
            else:
                no_echo_start = 0
                echo = echos[0]
                center_distance = echo.center()[0] - self.width_of_screen(0.5)
                threshold = 0.05 if not last_direction else 0.15
                if abs(center_distance) < self.height_of_screen(threshold):
                    if echo.y + echo.height > self.height_of_screen(0.65):
                        next_direction = 's'
                    else:
                        next_direction = 'w'
                elif center_distance > 0:
                    next_direction = 'd'
                else:
                    next_direction = 'a'
            last_direction = self._walk_direction(last_direction, next_direction)
            if update_function is not None:
                update_function()
        self._stop_last_direction(last_direction)

    def _walk_direction(self, last_direction, next_direction):
        if next_direction != last_direction:
            self._stop_last_direction(last_direction)
            if next_direction:
                self.send_key_down(next_direction)
        return next_direction

    def _stop_last_direction(self, last_direction):
        if last_direction:
            self.send_key_up(last_direction)
            self.sleep(0.01)
        return None

    def walk_to_box(self, find_function, time_out=30, end_condition=None, y_offset=0.05, x_threshold=0.07,
                    use_hook=False):
        start = time.time()
        while time.time() - start < time_out:
            if ended := self.do_walk_to_box(find_function, time_out=time_out - (time.time() - start),
                                            end_condition=end_condition, y_offset=y_offset,
                                            x_threshold=x_threshold, use_hook=use_hook):
                return ended

    def do_walk_to_box(self, find_function, time_out=30, end_condition=None, y_offset=0.05, x_threshold=0.07,
                       use_hook=False):
        if find_function:
            self.wait_until(lambda: (not end_condition or end_condition()) or find_function(), raise_if_not_found=True,
                            time_out=time_out)
        last_direction = None
        start = time.time()
        ended = False
        running = False
        last_target = None
        centered = False
        while time.time() - start < time_out:
            self.next_frame()
            if end_condition:
                ended = end_condition()
                if ended:
                    logger.info(f'do_walk_to_box ended {ended}')
                    break
            treasure_icon = find_function()
            if isinstance(treasure_icon, list):
                if len(treasure_icon) > 0:
                    treasure_icon = treasure_icon[0]
                else:
                    treasure_icon = None
            if treasure_icon:
                last_target = treasure_icon
            if last_target is None:
                next_direction = self.opposite_direction(last_direction)
                self.log_info(self.tr('find_function not found, change to opposite direction'))
            else:
                x, y = last_target.center()
                y = max(0, y - self.height_of_screen(y_offset))
                x_abs = abs(x - self.width_of_screen(0.5))
                threshold = 0.04 if not last_direction else x_threshold
                centered = centered or x_abs <= self.width_of_screen(threshold)
                if not centered:
                    if x > self.width_of_screen(0.5):
                        next_direction = 'd'
                    else:
                        next_direction = 'a'
                else:
                    if last_direction == 's':
                        center = 0.45
                    elif last_direction == 'w':
                        center = 0.6
                    else:
                        center = 0.5
                    if y > self.height_of_screen(center):
                        next_direction = 's'
                    else:
                        next_direction = 'w'
            if next_direction != last_direction:
                if last_direction:
                    self.send_key_up(last_direction)
                    self.sleep(0.001)
                last_direction = next_direction
                if next_direction:
                    self.send_key_down(next_direction)
            if running:
                if not self.find_one('on_the_wall', threshold=0.7):
                    self.log_info(self.tr('not on the wall, stop running'))
                    self.mouse_up(key='right')
            else:
                if next_direction == 'w' and self.find_one('on_the_wall', threshold=0.7):
                    self.log_info(self.tr('on the wall, start running'))
                    running = True
                    self.mouse_down(key='right')
                    self.sleep(0.1)
            if use_hook and next_direction == 'w':
                if self.find_one('tool_teleport', 0.75):
                    self.send_key(self.key_config['Tool Key'])
                    self.sleep(3)
                    continue
        if last_direction:
            self.send_key_up(last_direction)
            self.sleep(0.001)
        if running:
            self.send_key_up(self.key_config.get('Dodge Key'))
        if not end_condition:
            return last_direction is not None
        else:
            return ended

    def opposite_direction(self, direction):
        if direction == 'w':
            return 's'
        elif direction == 's':
            return 'w'
        elif direction == 'a':
            return 'd'
        elif direction == 'd':
            return 'a'
        else:
            return 'w'

    def get_direction(self, location_x, location_y, screen_width, screen_height, centered, current_direction):
        """
        Determines the direction ('w', 'a', 's', 'd') closest to the screen center.
        Args:
            location_x: The x-coordinate of the point.
            location_y: The y-coordinate of the point.
            screen_width: The width of the screen.
            screen_height: The height of the screen.
        Returns:
            A string "w", "a", "s", or "d".
        """
        if screen_width <= 0 or screen_height <= 0:
            # Handle invalid dimensions, default based on horizontal position
            return "a" if location_x < screen_width / 2 else "d"
        center_x = screen_width / 2
        center_y = screen_height / 2
        # Calculate vector from point towards the center
        delta_x = center_x - location_x
        delta_y = center_y - location_y
        # Determine dominant direction based on vector magnitude
        direction = None
        if (abs(delta_x) > abs(delta_y) or (not current_direction and abs(delta_x) > 0.05 * screen_height)
                or abs(delta_x) > 0.15 * screen_height):
            # More horizontal movement needed
            return "a" if delta_x > 0 else "d"

            # More vertical movement needed (or equal)
        return "w" if delta_y > 0 else "s"

    def find_treasure_icon(self):
        box = self.box_of_screen(0.03, 0.1, 0.97, 0.81, hcenter=True, vcenter=True)
        # Downscaling blurs the thin icon when it starts on odd pixels (0.79 instead of 0.99 at 1440p),
        # and a still scene never changes that. Check at full size before reporting it missing.
        return (self.find_one('treasure_icon', box=box, threshold=0.8, target_height=720)
                or self.find_one('treasure_icon', box=box, threshold=0.8))

    # 手游(安卓/MuMu)HUD 的普攻按钮中心, 相对截图 1920x1080 的比例。
    # 实测 MuMu 1500x845 截图上攻击按钮中心约 (1200, 655) -> (0.80, 0.775)。
    # PC 客户端"左键点屏幕任意处=普攻", 但手游只有点这个圆形按钮才是普攻;
    # 点屏幕中央(0.5,0.5)落在角色/空地上, 表现就是角色一动不动、怪不掉血。
    TOUCH_ATTACK_BUTTON = (0.80, 0.775)

    def _adb_attack_xy(self):
        """手游普攻按钮的执行器坐标(frame 1920x1080 等比换算)。

        自动定位/手动校准过的 ``attack`` 优先; 没校准过时沿用原来的
        0.80/0.775 实测值, 老用户不受影响。
        """
        try:
            from src import phone_mirror_keymap as keymap
            point = keymap.lookup('attack')
        except Exception:
            point = None
        if point is None:
            point = self.TOUCH_ATTACK_BUTTON
        return (self.width_of_screen(point[0]),
                self.height_of_screen(point[1]))

    def click(self, x=-1, y=-1, move_back=False, name=None, interval=-1, move=False, down_time=0.01, after_sleep=0,
              key="left"):
        if x == -1 and y == -1:
            if self.is_adb() and getattr(self, '_in_combat', False):
                # 手游战斗中: click() 无坐标是"普攻"语义(见 BaseChar.normal_attack /
                # continues_normal_attack / f_break)。必须点右下角攻击按钮, 不能点屏幕中心。
                x, y = self._adb_attack_xy()
            else:
                x = self.width_of_screen(0.5)
                y = self.height_of_screen(0.5)
            move = False
            down_time = 0.01
        else:
            down_time = 0.2
        return super().click(x, y, move_back, name, interval, move=move, down_time=down_time, after_sleep=after_sleep,
                             key=key)

    def mouse_down(self, x=-1, y=-1, name=None, key="left"):
        """长按普攻(重击): 手游里要把攻击按钮上的触点按住, 不是快速点一下。

        上游 ADBInteraction 没有 mouse_down, 直接调会抛 AttributeError 中断战斗
        (v1.5.6)。以前只认 MuMu 的 nemu 触摸, 手机投屏下没有这个通道就降级成
        一次普通点击 —— 表现就是"投屏模式不会重击"。现在两种投屏通道都提供
        真正的按住/松开: 内置引擎发 TOUCH_DOWN, 桌面端按住鼠标左键。
        PC/云游戏仍走上游实现, 行为不变。
        """
        if not self.is_adb():
            return super().mouse_down(x, y, name=name, key=key)
        if x == -1 and y == -1:
            # 与 click() 一致: 战斗中长按攻击按钮; 非战斗兜底屏幕中心。
            if getattr(self, '_in_combat', False):
                x, y = self._adb_attack_xy()
            else:
                x = self.width_of_screen(0.5)
                y = self.height_of_screen(0.5)
        interaction = getattr(self.executor, 'interaction', None)
        if getattr(getattr(self, 'touch', None), 'is_phone_mirror', False):
            holder = getattr(interaction, 'mouse_down', None)
            if callable(holder):
                try:
                    holder(x, y, name=name, key=key)
                    return True
                except Exception as e:
                    logger.warning(f'phone mirror mouse_down failed: {e}')
        capture = getattr(interaction, 'capture', None)
        nemu_impl = getattr(capture, 'nemu_impl', None)
        if nemu_impl is not None:
            try:
                nemu_impl.down(int(x), int(y))
                self._adb_mouse_down_xy = (int(x), int(y))
                return
            except Exception as e:
                logger.warning(f'adb mouse_down via nemu failed: {e}')
        # 兜底: 无长按通道时降级为一次普通点击, 至少保证战斗循环不崩溃中断
        try:
            self.click(x, y, name=name, key=key)
        except Exception as e:
            logger.warning(f'adb mouse_down fallback click failed: {e}')

    def mouse_up(self, name=None, key="left"):
        """结束长按: 投屏/ADB 各自松开刚才按住的触点。"""
        if not self.is_adb():
            return super().mouse_up(name=name, key=key)
        interaction = getattr(self.executor, 'interaction', None)
        if getattr(getattr(self, 'touch', None), 'is_phone_mirror', False):
            releaser = getattr(interaction, 'mouse_up', None)
            if callable(releaser):
                try:
                    return releaser(name=name, key=key)
                except Exception as e:
                    logger.warning(f'phone mirror mouse_up failed: {e}')
        capture = getattr(interaction, 'capture', None)
        nemu_impl = getattr(capture, 'nemu_impl', None)
        if nemu_impl is not None and getattr(self, '_adb_mouse_down_xy', None):
            try:
                nemu_impl.up()
            except Exception as e:
                logger.warning(f'adb mouse_up via nemu failed: {e}')
            finally:
                self._adb_mouse_down_xy = None

    def check_for_monthly_card(self):
        if not getattr(self, 'in_sleep_check', False) and self.should_check_monthly_card():
            start = time.time()
            logger.info(f'check_for_monthly_card start check')
            if self.in_combat():
                logger.info(f'check_for_monthly_card in combat return')
                return time.time() - start
            if self.in_team_and_world():
                logger.info(f'check_for_monthly_card in team send sleep until monthly card popup')
                monthly_card = self.wait_until(self.handle_monthly_card, time_out=120, raise_if_not_found=False)
                logger.info(f'wait monthly card end {monthly_card}')
                cost = time.time() - start
                return cost
        return 0

    def in_realm(self):
        return not bool(getattr(self, 'treat_as_not_in_realm', False)) and self.find_one('illusive_realm_exit',
                                                                                         threshold=0.7,
                                                                                         frame_processor=convert_bw) and self.in_team() and not self.find_one(
            'world_earth_icon', threshold=0.55,
            frame_processor=convert_bw)

    def in_world(self):
        return self.find_one('world_earth_icon', threshold=0.55,
                             frame_processor=convert_bw) and self.in_team() and not self.find_one('illusive_realm_exit',
                                                                                                  threshold=0.7,
                                                                                                  frame_processor=convert_bw)

    def in_illusive_realm(self):
        return self.find_one('new_realm_4') and self.in_realm() and self.find_one('illusive_realm_menu', threshold=0.6)

    def walk_until_f(self, direction='w', time_out=1, raise_if_not_found=True, backward_time=0, target_text=None,
                     check_combat=False, running=False):
        logger.info(f'walk_until_f direction {direction} target_text: {target_text}')
        if not self.find_f_with_text(target_text=target_text):
            # 视角朝前
            self.middle_click(after_sleep=0.2)
            if backward_time > 0:
                if self.send_key_and_wait_f('s', raise_if_not_found, backward_time, target_text=target_text,
                                            running=running, check_combat=check_combat):
                    logger.info('walk backward found f')
                    return True
            if self.send_key_and_wait_f(direction, raise_if_not_found, time_out, target_text=target_text,
                                        running=running, check_combat=check_combat):
                logger.info('walk forward found f')
                return True
            return False
        else:
            return True

    def get_stamina(self):
        boxes = self.wait_ocr(0.49, 0.0, 0.92, 0.10, raise_if_not_found=False,
                              match=[number_re, stamina_re])
        if not boxes:
            self.screenshot('stamina_error')
            return -1, -1, -1
        current = 0
        back_up = 0
        for box in boxes:
            if match := stamina_re.search(box.name):
                current = int(match.group(1))
            elif match := number_re.search(box.name):
                back_up = int(match.group(1))
        self.info_set('current_stamina', current)
        self.info_set('back_up_stamina', back_up)
        return current, back_up, current + back_up

    def use_stamina(self, once=60, must_use=0):
        self.sleep(1)
        current, back_up, total = self.get_stamina()
        if current >= once * 2:
            used = once * 2
            use_double = True
            logger.info(f"当前体力大于等于双倍, {current} >= {once * 2}")
        elif must_use > once and total >= once * 2:
            used = once * 2
            use_double = True
            logger.info(f"当前加备用大于日常剩余所需, 使用双倍, {must_use} >= {once} and {total} >= {once * 2}")
        else:
            used = once
            use_double = False
            logger.info(f"使用单倍体力")
        if use_double:
            btn = self.click_dialog_right_button()
        else:
            btn = self.click_dialog_left_button()
        if self.wait_feature('gem_add_stamina', horizontal_variance=0.4, vertical_variance=0.05,
                             time_out=2, settle_time=0.5):  # 看是否需要使用备用体力
            self.click_relative(0.70, 0.71, hcenter=True, after_sleep=1)  # 点击确认
            self.click_relative(0.70, 0.71, hcenter=True, after_sleep=1)
            self.back(after_sleep=1)
            self.click(btn, after_sleep=1)

        current -= used
        must_use -= used
        total -= used
        if total < once:
            logger.info(f"current stamina: {current} not enough to continue")
            can_continue = False
        elif must_use <= 0 and current < once:
            can_continue = False
            logger.info(f"current stamina: {current} must_use completed, no need to use back_up")
        else:
            can_continue = True
        return can_continue, used

    def send_key_and_wait_f(self, direction, raise_if_not_found, time_out, running=False, target_text=None,
                            check_combat=False):
        if time_out <= 0:
            return
        phone_mirror = getattr(getattr(self, 'touch', None), 'is_phone_mirror', False) is True
        if phone_mirror:
            # 投屏/云游戏: 不按住方向键拖动画面跑，轻点一步 -> 停下等稳定 -> OCR；
            # 否则角色移动时全屏文字一直在动，OCR 经常认不出拾取提示。
            deadline = time.monotonic() + time_out
            f_found = False
            while time.monotonic() < deadline:
                if self.find_f_with_text(target_text=target_text) or (check_combat and self.in_combat()):
                    f_found = True
                    break
                self.send_key(direction, down_time=0.18, after_sleep=0.25)
                self.wait_screen_stable(max_wait=0.25)
            if not f_found:
                if raise_if_not_found:
                    raise CannotFindException(self.tr('cant find the f to enter'))
                logger.warning(f"can't find the f to enter")
                return False
            return True
        self.send_key_down(direction)
        if running:
            self.sleep(0.1)
            self.mouse_down(key='right')
        f_found = self.wait_until(
            lambda: self.find_f_with_text(target_text=target_text) or (check_combat and self.in_combat()),
            time_out=time_out,
            raise_if_not_found=False)
        self.send_key_up(direction)
        if running:
            self.sleep(0.1)
            self.mouse_up(key='right')
        if not f_found:
            if raise_if_not_found:
                raise CannotFindException(self.tr('cant find the f to enter'))
            else:
                logger.warning(f"can't find the f to enter")
                return False
        return f_found

    def run_until(self, condiction, direction, time_out, raise_if_not_found=False, running=False, target=False,
                  post_walk=0):
        if time_out <= 0:
            return
        self.send_key_down(direction)
        if running:
            self.sleep(0.1)
            logger.debug(f'run_until condiction {condiction} direction {direction}')
            self.mouse_down(key='right')
        start = time.time()
        result = None
        while time.time() - start < time_out:
            if result := condiction():
                break
            if target:
                self.middle_click(interval=0.5)
            self.sleep(0.02)
        if result and post_walk:
            self.sleep(post_walk)
        self.send_key_up(direction)
        if running:
            self.sleep(0.1)
            self.mouse_up(key='right')

        if raise_if_not_found and not result:
            raise Exception(self.tr('wait condition failed while walking'))
        return result

    def is_moving(self):
        return False

    def handle_claim_button(self):
        if not self.wait_until(self.has_claim, raise_if_not_found=False, time_out=1.5):
            return False
        self.sleep(0.5)
        closed = False
        for attempt in range(2):
            if attempt:
                self.sleep(0.3)
                self.next_frame()
                if not self.has_claim():
                    closed = True
                    break
            self.send_key('esc')
            self.sleep(0.5)
            self.next_frame()
            if not self.has_claim():
                closed = True
                break
            logger.info(f'handle_claim_button: claim dialog still visible after ESC ({attempt + 1}/2)')
        if closed:
            logger.info('handle_claim_button closed a claim reward dialog')
        else:
            logger.warning('handle_claim_button: claim dialog still visible after two ESC presses')
        # True means a claim dialog was encountered; pick_echo uses False to classify the pickup.
        return True

    def has_claim_stamina(self):
        return not self.in_team()[0] and self.find_one('claim_stamina_sign')

    def has_claim(self):
        return not self.in_team()[0] and self.find_one('claim_cancel_button_hcenter_vcenter', horizontal_variance=0.05,
                                                       vertical_variance=0.1, threshold=0.8)

    def test_absorb(self):
        # self.set_image('tests/images/absorb.png')
        image = cv2.imread('tests/images/absorb.png')
        result = self.executor.ocr_lib(image, use_det=True, use_cls=False, use_rec=True)
        self.logger.info(f'ocr_result {result}')

    def find_echos(self, threshold=0.3):
        """
        Main function to load ONNX model, perform inference, draw bounding boxes, and display the output image.

        Args:
            onnx_model (str): Path to the ONNX model.
            input_image (ndarray): Path to the input image.

        Returns:
            list: List of dictionaries containing detection information such as class_id, class_name, confidence, etc.
        """
        # Load the ONNX model
        ret = og.my_app.yolo_detect(self.frame, threshold=threshold, label=0)

        for box in ret:
            box.y += box.height * 1 / 3
            box.height = 1
        self.draw_boxes("echo", ret)
        return ret

    def yolo_find_all(self, threshold=0.3):
        """
        Main function to load ONNX model, perform inference, draw bounding boxes, and display the output image.

        Args:
            onnx_model (str): Path to the ONNX model.
            input_image (ndarray): Path to the input image.

        Returns:
            list: List of dictionaries containing detection information such as class_id, class_name, confidence, etc.
        """
        # Load the ONNX model
        boxes = og.my_app.yolo_detect(self.frame, threshold=threshold, label=-1)
        ret = sorted(boxes, key=lambda detection: detection.confidence, reverse=True)
        return ret

    def pick_echo(self):
        if self.find_f_with_text(target_text=self.absorb_echo_text()):
            # 投屏下 find_f_with_text 已经点过「吸收」按钮, 再补一个 f 键会在
            # 画面中间多按一下(那个点是校准出来的交互位, 不是吸收按钮)。
            if getattr(getattr(self, 'touch', None), 'is_phone_mirror', False) is not True:
                self.send_key('f')
            if not self.handle_claim_button():
                self.log_debug('found a echo picked')
                return True

    def pick_f(self, handle_claim=True):
        if self.find_one('pick_up_f_hcenter_vcenter', box=self.f_search_box, threshold=0.8):
            self.send_key('f', after_sleep=1)
            if not handle_claim:
                return True
            if not self.handle_claim_button():
                self.log_debug('found a echo picked')
                return True

    def is_pick_f(self):
        f = self.find_one('pick_up_f_hcenter_vcenter', box=self.f_search_box,
                          threshold=0.8)
        if not f:
            return False
        dialog_search = f.copy(x_offset=f.width * 3, width_offset=f.width * 1.8, height_offset=f.height * 2,
                               y_offset=-f.height,
                               name='search_dialog')
        dialog_3_dots = self.find_feature('dialog_3_dots', box=dialog_search,
                                          threshold=0.6)
        return bool(dialog_3_dots)

    def get_task_progress(self, force=False):
        """读左侧任务栏的「清理残象 2/3」进度, 返回 (当前, 总数)。

        读不到返回 None —— 不猜。浏览器端(云鸣潮)与手机投屏端都启用:
        投屏切波次时血条/锁定会短暂消失, 仅靠它们判断"打完了"会提前脱战,
        紫色残响任务标记还在却停了。1 秒内复用结果, 避免每帧跑 OCR。
        PC / MuMu 不走这条路径。
        """
        phone_mirror = getattr(getattr(self, 'touch', None), 'is_phone_mirror', False) is True
        if not self.is_browser() and not phone_mirror:
            return None
        now = time.monotonic()
        if not force and now - getattr(self, '_task_progress_checked_at', 0) < TASK_PROGRESS_TTL:
            return getattr(self, '_task_progress', None)
        self._task_progress_checked_at = now
        texts = []
        try:
            task_box = PHONE_MIRROR_TASK_PROGRESS_BOX if phone_mirror else TASK_PROGRESS_BOX
            box = self.box_of_screen(*task_box, name='task_progress_box')
            items = self.ocr(box=box) or []
        except Exception as error:  # OCR 失败就退回原有的血条/计时器判据
            self.log_debug(f'task progress ocr failed: {error}')
            items = []
        for item in items:
            name = getattr(item, 'name', None)
            if name:
                texts.append(unicodedata.normalize('NFKC', str(name)).strip())
        hinted = [text for text in texts if TASK_PROGRESS_HINT_RE.search(text)]
        result = None
        # 优先取「清理残象 2/3」这种同一行带关键词的; 关键词和 n/m 分行时也兼容。
        for text in hinted:
            if match := TASK_PROGRESS_RE.search(text):
                result = (int(match[1]), int(match[2]))
                break
        if result is None and hinted:
            for text in texts:
                if match := TASK_PROGRESS_RE.search(text):
                    result = (int(match[1]), int(match[2]))
                    break
        self._task_progress = result
        return result

    def task_progress_incomplete(self, force=False):
        """只有明确读到「当前 < 总数」才算任务没打完; 读不到不干预。"""
        progress = self.get_task_progress(force=force)
        return bool(progress and progress[0] < progress[1])

    def combat_end_notice_present(self, force=False):
        """左侧任务栏或屏幕中间出现「挑战成功/挑战完成/战斗结束」等结束提示。

        仅在任务显式开启 `combat_wait_end_notice` 时调用；带节流，避免每帧 OCR。
        正常读不到时用反色再读一遍（白字叠在亮场景上时普通 OCR 容易漏）。
        """
        now = time.monotonic()
        if not force and now - getattr(self, '_combat_end_notice_at', 0.0) < COMBAT_END_NOTICE_TTL:
            return getattr(self, '_combat_end_notice_hit', False)
        self._combat_end_notice_at = now
        hit = False
        for key, box in (('center', COMBAT_END_CENTER_BOX), ('left', COMBAT_END_LEFT_BOX)):
            try:
                found = self.ocr_match_with_invert(
                    box=self.box_of_screen(*box, name=f'combat_end_{key}'),
                    match=COMBAT_END_NOTICE_RE, name=f'combat_end_{key}')
            except TaskDisabledException:
                raise
            except Exception as error:
                self.log_debug(f'combat end notice OCR failed ({key}): {error}')
                found = []
            if found:
                self.log_info(f'检测到战斗结束提示({key}): {found[0].name if hasattr(found[0], "name") else found[0]}')
                hit = True
                break
        self._combat_end_notice_hit = hit
        return hit

    def pickup_prompt_white_lines_present(self):
        """画面提示区是否出现上下两条细长横向白线（拾取提示框）。

        只做轻量颜色/形态检测，不跑 OCR；角色移动中也能用。看不清/没帧时返回
        False，绝不猜——没检测到线时继续维持原本的移动/识别节奏。
        """
        frame = getattr(self, 'frame', None)
        if frame is None or getattr(frame, 'size', 0) == 0 or getattr(frame, 'ndim', 0) != 3:
            return False
        h, w = frame.shape[:2]
        x1, y1, x2, y2 = (int(v) for v in (
            PICKUP_PROMPT_BOX[0] * w, PICKUP_PROMPT_BOX[1] * h,
            PICKUP_PROMPT_BOX[2] * w, PICKUP_PROMPT_BOX[3] * h))
        crop = frame[max(0, y1):min(h, y2), max(0, x1):min(w, x2)]
        if crop.size == 0 or crop.shape[0] < 10 or crop.shape[1] < 40:
            return False
        pixels = crop.astype(np.int16)
        max_c = pixels.max(axis=2)
        min_c = pixels.min(axis=2)
        white = ((max_c >= 200) & ((max_c - min_c) <= 45)).astype(np.uint8) * 255
        kernel_w = max(18, crop.shape[1] // 35)
        horizontal = cv2.morphologyEx(
            white, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (kernel_w, 1)))
        contours, _ = cv2.findContours(horizontal, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        lines = []
        for contour in contours:
            bx, by, bw, bh = cv2.boundingRect(contour)
            if bw < crop.shape[1] * 0.18:
                continue
            if bh > max(4, crop.shape[0] * 0.015):
                continue
            if bw / max(1, bh) < 10:
                continue
            lines.append((by, bx, bw))
        if len(lines) < 2:
            return False
        lines.sort()
        # 两条线的纵向间距要像提示框上下边，且长度相近；同一条粗线的碎片不算。
        for i in range(len(lines) - 1):
            y_a, x_a, w_a = lines[i]
            y_b, x_b, w_b = lines[i + 1]
            if y_b - y_a < 4:
                continue
            if abs(x_a - x_b) <= crop.shape[1] * 0.12 and 0.55 <= w_a / max(1, w_b) <= 1.8:
                return True
        return False

    def precise_pickup_ocr(self):
        """在提示框裁剪区做精准 OCR；命中就按 F 拾取并返回 True。"""
        box = self.box_of_screen(*PICKUP_PROMPT_BOX, name='pickup_prompt_ocr')
        found = self.ocr_match_with_invert(box=box, match=PICKUP_TEXT_RE, name='pickup_prompt_text') or []
        if not found:
            return False
        if getattr(getattr(self, 'touch', None), 'is_phone_mirror', False) is True:
            self.click_box(found[0], after_sleep=0.5)
        else:
            self.send_key('f', after_sleep=0.25)
        self.handle_claim_button()
        self._pickup_line_skip_until = time.monotonic() + PICKUP_LINE_SKIP_SECONDS
        self.log_info(f'拾取提示 OCR 命中，已按 F: {box}')
        return True

    def try_pickup_after_white_lines(self):
        """检测到两条白线后停步，裁剪 OCR 最多两次；成功返回 True。"""
        if time.monotonic() < getattr(self, '_pickup_line_skip_until', 0.0):
            return False
        self.sleep(0.18)
        self.wait_screen_stable(max_wait=0.25)
        for attempt in range(PICKUP_LINE_MAX_ATTEMPTS):
            self.next_frame()
            if self.precise_pickup_ocr():
                return True
            if attempt + 1 < PICKUP_LINE_MAX_ATTEMPTS:
                self.sleep(PICKUP_LINE_RETRY_INTERVAL)
                self.wait_screen_stable(max_wait=0.2)
        self._pickup_line_skip_until = time.monotonic() + PICKUP_LINE_SKIP_SECONDS
        self.log_debug('两条白线后连续两次裁剪 OCR 未读到拾取文字，继续移动')
        return False

    def walk_find_echo_precise(self, time_out=6, direction='w'):
        """PC 走路拾取：移动中只找提示白线，出现就停步做裁剪 OCR。

        两次都没读到「吸收/拾取」就继续走完剩余时间；走完仍没有返回 False，
        由刷取主循环接 ESC / 重新挑战。
        """
        deadline = time.monotonic() + max(0.0, float(time_out or 0))
        started = False
        try:
            while time.monotonic() < deadline:
                self.next_frame()
                if self.in_combat():
                    return False
                if self.pickup_prompt_white_lines_present():
                    if started:
                        self.send_key_up(direction)
                        started = False
                    if self.try_pickup_after_white_lines():
                        return True
                    continue
                if not started:
                    self.send_key_down(direction)
                    started = True
                self.sleep(0.05)
        finally:
            if started:
                try:
                    self.send_key_up(direction)
                except TaskDisabledException:
                    self.executor.interaction.send_key_up(direction)
                    raise
        return False

    def walk_to_treasure(self, send_f=True, raise_if_not_found=True, _cloud_retries=0):
        self.log_info(self.tr('start walk_to_treasure'))
        found = False
        if (self.is_browser() and _cloud_retries < CLOUD_TREASURE_RETRIES
                and self.task_progress_incomplete(force=True)):
            # 云鸣潮切波次时血条/锁定会短暂消失, 旧逻辑会误判脱战并直奔奖励;
            # 任务栏还写着 1/3 就说明这一场没打完, 先把残象清完再找宝箱。
            progress = self.get_task_progress(force=True)
            self.log_warning(self.tr('云鸣潮任务进度未完成({cur}/{total})，先续打残象再找宝箱')
                             .format(cur=progress[0], total=progress[1]))
            self.combat_once(target=True, wait_combat_time=20, raise_if_not_found=False)
            return self.walk_to_treasure(send_f=send_f,
                                         raise_if_not_found=raise_if_not_found,
                                         _cloud_retries=_cloud_retries + 1)
        try:
            found = bool(self.walk_to_box(self.find_treasure_icon, end_condition=self.find_f_with_claim_text))
            if not found:
                found = bool(self.walk_to_box(self.find_treasure_icon, end_condition=self.find_f_with_text))
        except WaitFailedException:
            found = False
            if self.is_browser():
                progress = self.get_task_progress(force=True)
                pending = bool(progress and progress[0] < progress[1])
                still_fighting = bool(self.wait_combat(target=True, time_out=5, raise_if_not_found=False))
                if (pending or still_fighting) and _cloud_retries < CLOUD_TREASURE_RETRIES:
                    self.log_warning(self.tr('云鸣潮宝箱未出现但挑战仍在进行，续打后重新找宝箱'))
                    self.combat_once(target=True, wait_combat_time=20, raise_if_not_found=False)
                    return self.walk_to_treasure(send_f=send_f,
                                                 raise_if_not_found=raise_if_not_found,
                                                 _cloud_retries=_cloud_retries + 1)
                # 交给上层 pick_f / has_claim_stamina 自恢复, 不再让 WaitFailedException 炸掉日常任务。
                self.log_warning(self.tr('walk_to_treasure: 云鸣潮宝箱未出现, 交回上层处理'))
                return False
            if not self.is_adb():
                raise
        if not found and self.is_adb():
            # 手游端: combat_once 可能在残象切波次/清怪间隙误判"战斗结束",
            # 走向奖励时其实还在打(现场截图: "清理残象 2/3" 血条仍在), 宝箱
            # 尚未刷新, 图标永远找不到; 上游恢复路径依赖 in_realm() 的 PC
            # 模板, 手游端识别不到, WaitFailedException 会炸掉整个每日任务。
            # 这里改为: 先回去把残象清完再走一次; 还找不到就交给外层的
            # pick_f / has_claim_stamina 判断(farm 循环自带 rechallenge 恢复)。
            self.log_warning(self.tr('walk_to_treasure: 未找到宝箱(可能残象未清完), 检查是否仍在战斗'))
            if self.wait_combat(target=True, time_out=5, raise_if_not_found=False):
                self.combat_once(target=True, wait_combat_time=5)
                return self.walk_to_treasure(send_f=send_f, raise_if_not_found=False)
            self.log_warning(self.tr('walk_to_treasure: 无战斗也无宝箱, 交回上层处理'))
            return

        if not found and not self.is_adb():
            raise WaitFailedException(self.tr('can not walk to treasure!'))
        if send_f:
            self.walk_until_f(time_out=2, backward_time=0, raise_if_not_found=raise_if_not_found)
        self.sleep(1)

    def yolo_find_echo(self, use_color=False, turn=True, update_function=None, time_out=8, threshold=0.5):
        max_echo_count = 0
        if self.pick_echo():
            self.sleep(0.5)
            return True, True
        front_box = self.box_of_screen(0.35, 0.35, 0.65, 0.53, hcenter=True)
        color_threshold = 0.02
        for i in range(4):
            if turn:
                self.center_camera()
            echos = self.find_echos(threshold=threshold)
            max_echo_count = max(max_echo_count, len(echos))
            self.log_debug(f'max_echo_count {max_echo_count}')
            if echos:
                self.log_info(self.tr('yolo found echo {echos}').format(echos=echos))
                # return self.walk_to_box(self.find_echos, time_out=15, end_condition=self.pick_echo), max_echo_count > 1
                return self.walk_to_yolo_echo(update_function=update_function, time_out=time_out), max_echo_count > 1
            if use_color:
                color_percent = self.calculate_color_percentage(echo_color, front_box)
                self.log_debug(f'pick_echo color_percent:{color_percent}')
                if color_percent > color_threshold:
                    # if self.debug:
                    #     self.screenshot('echo_color_picked')
                    self.log_debug(f'found color_percent {color_percent} > {color_threshold}, walk now')
                    # return self.walk_to_box(self.find_echos, time_out=15, end_condition=self.pick_echo), max_echo_count > 1
                    return self.walk_to_yolo_echo(update_function=update_function), max_echo_count > 1
            if not turn and i == 0:
                return False, max_echo_count > 1
            self.send_key('a', down_time=0.05)
            self.sleep(0.5)

        self.center_camera()
        return False, max_echo_count > 1

    def center_camera(self):
        # 云游戏: CDP 中键点击带坐标时 browser.py 会先把鼠标移到画面中心,
        # 游戏在指针锁定下把这次移动当成转向 -> 视角乱转、灵敏度不对。
        # 按设置走"原地中键"(不下发 move), 避免误转。
        if self.is_browser():
            from src import cloud_input
            # 停止时辅助函数会释放中键并把信号上抛，这里不会回退成第二次原点击。
            if cloud_input.middle_click_in_place(self, down_time=0.2):
                self.sleep(1)
                return
        self.click(0.5, 0.5, down_time=0.2, key='middle')
        self.sleep(1)

    def turn_direction(self, direction):
        if direction != 'w':
            self.send_key(direction, down_time=0.05, after_sleep=0.5)
        self.center_camera()

    def walk_find_echo(self, backward_time=1, time_out=3):
        if getattr(getattr(self, 'touch', None), 'is_phone_mirror', False) is True:
            if self.walk_until_f(time_out=time_out, backward_time=backward_time, target_text=self.absorb_echo_text(),
                                 raise_if_not_found=False, check_combat=True):  # find and pick echo
                logger.debug(f'farm echo found echo move forward walk_until_f to find echo')
                return self.pick_f()
            return False
        return self.walk_find_echo_precise(time_out=max(3, time_out + backward_time))

    def incr_drop(self, dropped):
        if dropped:
            self.info['Echo Count'] = self.info.get('Echo Count', 0) + 1
            self.info['Echo per Hour'] = round(
                self.info.get('Echo Count', 0) / max(time.time() - self.start_time, 1) * 3600)

    def should_check_monthly_card(self):
        if self.next_monthly_card_start > 0:
            if 0 < time.time() - self.next_monthly_card_start < 120:
                return True
        return False

    def sleep(self, timeout):
        return super().sleep(timeout - self.check_for_monthly_card())

    def wait_in_team_and_world(self, time_out=10, raise_if_not_found=True, esc=False):
        success = self.wait_until(self.in_team_and_world, time_out=time_out, raise_if_not_found=raise_if_not_found,
                                  post_action=lambda: self.back(after_sleep=2) if esc else None)
        if success:
            self.sleep(0.5)
        return success

    # ---- 云鸣潮无音区退出容错 (v1.8.37) -------------------------------------
    # 日志 2026-12-03 08:35/08:39: 云端会话已经停在无音区里, 按 Esc 后只等 1 秒
    # 就找对话框按钮, 云游戏延迟下必抛 CannotFindException -> 日常任务直接停止。
    # 这里给弹窗多帧重试机会; 仍找不到时"退不出去"交回上层重试, 绝不抛异常。
    CLOUD_DIALOG_RETRIES = 6
    CLOUD_DIALOG_RETRY_SLEEP = 0.7

    def _cloud_find_dialog_button(self, names):
        """云鸣潮弹窗按钮多帧重试; 找不到返回 None, 不抛异常。"""
        for attempt in range(self.CLOUD_DIALOG_RETRIES):
            try:
                for name in names:
                    button = self.find_one(name)
                    if button:
                        return button
            except Exception as error:  # 截图/识别抖动不能中断恢复
                self.log_debug(f'cloud dialog find failed: {error}')
            if attempt + 1 < self.CLOUD_DIALOG_RETRIES:
                self.sleep(self.CLOUD_DIALOG_RETRY_SLEEP)
                try:
                    self.next_frame()
                except Exception:
                    pass
        return None

    def cloud_exit_realm(self, send_esc=True):
        """云鸣潮从战斗副本安全退出; 返回是否已不在副本。

        PC / 安卓端仍走原来的 esc_world_confirm 语义, 只有云游戏浏览器端
        使用重试 + 不抛异常的版本。
        """
        if not self.is_browser():
            self.esc_world_confirm(send_esc=send_esc)
            return True
        if not self.in_realm():
            return True
        if send_esc:
            self.send_key('esc', after_sleep=0.5)
        button = self._cloud_find_dialog_button([
            Labels.confirm_btn_hcenter_vcenter,
            Labels.confirm_btn_highlight_hcenter_vcenter,
            'gray_confirm_exit_button',
        ])
        if button:
            self.click(button, after_sleep=1)
        else:
            self.log_debug('cloud_exit_realm: no confirm button after retries')
        self.wait_in_team_and_world(time_out=10, raise_if_not_found=False)
        return not self.in_realm()

    def esc_world_confirm(self, send_esc=True):
        if send_esc:
            self.send_key('esc', after_sleep=1)
        self.click_dialog_right_button()
        self.wait_in_team_and_world(time_out=120)

    def click_dialog_right_button(self):
        confirm = self.find_one([
            Labels.confirm_btn_hcenter_vcenter,
            Labels.confirm_btn_highlight_hcenter_vcenter,
        ])
        if not confirm:
            raise CannotFindException(self.tr("can't find dialog right button"))
        self.click(confirm, after_sleep=2)
        return confirm

    def esc_cancel(self, send_esc=True):
        if self.is_browser():
            # farm_tacet 找不到宝箱时会走到这里"取消挑战"。云鸣潮里弹窗出现得慢,
            # 旧代码 1 秒后抛 CannotFindException, 直接炸掉整个日常任务。
            if send_esc:
                self.send_key('esc', after_sleep=0.5)
            cancel = self._cloud_find_dialog_button([
                Labels.cancel_button_hcenter_vcenter,
                Labels.cancel_button_highlight_hcenter_vcenter,
            ])
            if cancel:
                self.click(cancel, after_sleep=1)
            else:
                self.log_debug('esc_cancel: no cancel button after retries')
            self.wait_in_team_and_world(time_out=20, raise_if_not_found=False)
            if self.in_realm() and not self.cloud_exit_realm(send_esc=False):
                self.log_warning(self.tr('云鸣潮取消挑战后仍在副本，稍后重试'))
            return
        if send_esc:
            self.send_key('esc', after_sleep=1)
        self.click_dialog_left_button()
        self.wait_in_team_and_world(time_out=120)

    def click_dialog_left_button(self) -> Box:
        cancel = self.find_one([
            Labels.cancel_button_hcenter_vcenter,
            Labels.cancel_button_highlight_hcenter_vcenter,
        ])
        if not cancel:
            raise CannotFindException(self.tr("can't find dialog left button"))
        self.click(cancel, after_sleep=2)
        return cancel

    def _reset_cloud_queue_watch(self):
        """开始一段新的云游戏等待前，清掉上一轮的排队识别状态。"""
        self._cloud_queue_active = False
        self._cloud_queue_last_seen = 0.0
        self._cloud_queue_first_seen = 0.0
        self._cloud_queue_deadline = 0.0
        self._cloud_queue_last_log = 0.0
        self._cloud_queue_last_signature = None

    def _is_cloud_game_device(self):
        """当前是不是云鸣潮：PC 云游戏浏览器，或仓库的「云·鸣潮 安卓UA」浏览器窗口。"""
        try:
            if self.is_browser():
                return True
        except Exception:
            pass
        try:
            manager = self._executor.device_manager
            if getattr(manager, 'phone_mirror_cloud', False) is True:
                return True
            device = manager.get_preferred_device()
            return isinstance(device, dict) and device.get('imei') == 'pc_phone_mirror_cloud'
        except Exception:
            return False

    def _note_cloud_queue(self, texts):
        """识别云鸣潮网页排队界面并更新等待预算。

        返回 ``CloudQueueState`` 表示当前在排队；没识别到返回 None。
        只对浏览器云游戏生效，PC/安卓分支不做额外解析。
        """
        if not self._is_cloud_game_device():
            return None
        state = parse_cloud_queue_texts(texts)
        if not state.active:
            return None
        now = time.time()
        if not getattr(self, '_cloud_queue_active', False):
            self._cloud_queue_first_seen = now
        self._cloud_queue_active = True
        self._cloud_queue_last_seen = now
        if state.wait_seconds is not None:
            budget = queue_timeout_seconds(
                state.wait_seconds, default_timeout=0, max_wait=CLOUD_QUEUE_MAX_WAIT)
            deadline = now + budget
            # 页面上的预计等待时间可能停留不动；用首次识别时间兜底，避免无限刷新。
            cap = getattr(self, '_cloud_queue_first_seen', now) + CLOUD_QUEUE_MAX_WAIT
            deadline = min(deadline, cap)
            self._cloud_queue_deadline = max(getattr(self, '_cloud_queue_deadline', 0.0), deadline)

        status = format_waiting_message(state.wait_seconds, state.people_ahead)
        try:
            self.info_set('current task', status)
        except Exception:
            pass
        signature = (state.wait_seconds, state.people_ahead)
        now_mono = time.monotonic()
        last_signature = getattr(self, '_cloud_queue_last_signature', None)
        elapsed = now_mono - getattr(self, '_cloud_queue_last_log', 0.0)
        wait_changed = signature != last_signature
        # 第一次识别、排队时间从“识别中”变成具体分钟数时立即写日志；
        # 后续数字变化最多 15 秒写一次，数字不变则每 60 秒刷新一次，避免刷屏。
        should_log = (last_signature is None
                      or (wait_changed
                          and (last_signature[0] is None or elapsed >= 15))
                      or elapsed >= CLOUD_QUEUE_LOG_INTERVAL)
        if should_log:
            self.log_info(status)
            logger.info(status)
            self._cloud_queue_last_log = now_mono
            self._cloud_queue_last_signature = signature
        return state

    def ensure_main(self, esc=True, time_out=30):
        # 云游戏兼容模式: 判不到大世界时不再自动按 ESC。云端 back 是 Playwright
        # 的 Escape, 识别框偏移时会每 2 秒按一次、连按 10 分钟卡死; 关掉后交给
        # cloud_recovery 的重启浏览器自恢复(wait_cloud_ready 本来就用 esc=False)。
        if esc and self.is_browser():
            try:
                from src import cloud_compat
                if cloud_compat.compat_enabled():
                    esc = False
            except Exception:
                pass
        self.info_set('current task', f'wait main esc={esc}')
        self.login_screen_visible = False
        self._update_hwnd = None
        if hasattr(self, '_reset_cloud_queue_watch'):
            self._reset_cloud_queue_watch()
        if not self.logged_in:
            time_out = LOGIN_TIMEOUT
        deadline = time.time() + max(0.0, float(time_out))
        # Finish each wait on an update frame so the framework never reports a
        # timeout during an update. Once progress disappears, login has its full budget.
        while True:
            self._update_seen = False
            remaining = max(0.1, deadline - time.time())
            if not self.wait_until(lambda: self.is_main(esc=esc) or self._update_seen,
                                   time_out=remaining, raise_if_not_found=False):
                queue_deadline = getattr(self, '_cloud_queue_deadline', 0.0)
                if queue_deadline > time.time():
                    self.log_info('正在等待云游戏进入，预计还有 '
                                  f'{format_wait(queue_deadline - time.time())}')
                    deadline = max(deadline, queue_deadline)
                    continue
                if not self.logged_in:
                    _login_timeout(self, self.login_screen_visible)
                raise Exception(self.tr('Please start in game world and in team!'))
            if not self._update_seen:
                break
            # 更新画面结束/切换后，恢复原来的完整等待预算。
            deadline = max(deadline, time.time() + max(0.0, float(time_out)))
        self.sleep(0.5)
        self.info_set('current task', f'in main esc={esc}')

    def _phone_modal_panel_visible(self):
        """投屏下识别常见面板标题：这些页面背景仍是队伍/HUD，不能当成大世界。"""
        if not getattr(getattr(self, 'touch', None), 'is_phone_mirror', False):
            return False
        try:
            boxes = self.ocr(0.0, 0.0, 0.62, 0.25,
                             match=re.compile(r'活跃行迹|周度游历|素材获取|幻梦游园|千道门扉|索拉指南'),
                             name='phone_modal_title') or []
            return bool(boxes)
        except Exception:
            return False

    def is_main(self, esc=True):
        # 投屏下指南书/活动页背后仍能看到队伍栏和技能 HUD，in_team_and_world()
        # 会把它们误判成"已在大世界"，于是 openF2Book 在错误页面上继续找培养目标。
        # 识别到面板标题就先返回大世界，再走原来的主界面判定。
        if self._phone_modal_panel_visible():
            self.log_info(self.tr('手机投屏: 当前在面板页，先返回大世界'))
            self.back(after_sleep=1.5)
            return False
        # 安卓端"连接已断开"弹窗必须在大世界判定之前处理:
        # 弹窗背后仍是大世界, in_team 会返回 True, 任务以为一切正常,
        # 但所有点击都被弹窗挡住, 于是表现为"卡住不动也不跳过"。
        if self.handle_android_disconnect():
            return False
        # An update can also close the client without a confirmation dialog.
        old_hwnd = getattr(self, '_update_hwnd', None)
        if old_hwnd and not self.logged_in and _login_window(self) != old_hwnd:
            _resume_login(self, old_hwnd)
            return False
        if self.in_team_and_world():
            self.logged_in = True
            if self.in_realm():
                if self.is_browser():
                    # 重启后云端会话可能仍在无音区里: 旧 esc_world_confirm() 只等 1 秒
                    # 就找确认按钮, 延迟下抛 CannotFindException 让 DailyTask 直接停止。
                    # 多帧重试仍退不出去就返回 False, 让 ensure_main 继续等/上层自恢复。
                    if not self.cloud_exit_realm():
                        return False
                else:
                    self.esc_world_confirm()
            return True
        if self.wait_login() or self.login_screen_visible:
            return False
        if self.handle_monthly_card():
            return False
        if self.handle_cloud_disconnect():
            return self.in_team_and_world()
        if esc:
            # 兼容模式兜底: 即便上层直接以 esc=True 调进来, 云端也不按 ESC。
            if self.is_browser():
                try:
                    from src import cloud_compat
                    if cloud_compat.compat_enabled():
                        return False
                except Exception:
                    pass
            self.log_debug('main esc')
            touch = getattr(self, 'touch', None)
            if touch is not None:
                touch.back(after_sleep=2)
            else:
                self.back(after_sleep=2)
            return False

    def find_cloud_disconnect(self):
        """云游戏断线弹窗: 返回 '退出游戏' 按钮, 否则 None。"""
        if not self.is_browser():
            return None
        texts = self.ocr(box=self.box_of_screen(0.2, 0.25, 0.8, 0.75, hcenter=True, vcenter=True),
                         name='cloud_disconnect', log=self.debug)
        if not self.find_boxes(texts, match=CLOUD_DISCONNECT_TEXTS):
            return None
        return self.find_boxes(texts, match=CLOUD_EXIT_GAME_TEXTS) or None

    def handle_cloud_disconnect(self):
        """云游戏断线(如长时间无操作的 1020/4012 错误)后退出到云游戏首页, 再点进入游戏重新登录。"""
        exit_game = self.find_cloud_disconnect()
        if not exit_game:
            return False
        self.log_info(self.tr('Cloud game disconnected, re-entering the game'), notify=True)
        self.click(exit_game[0], after_sleep=3)
        self.logged_in = False
        # wait_login 在云游戏首页点击"进入游戏", 进游戏后处理登录/月卡, 回到大世界后返回 True
        self._reset_cloud_queue_watch()
        deadline = time.time() + CLOUD_RELOGIN_TIMEOUT
        while True:
            remaining = max(0.1, deadline - time.time())
            if self.wait_until(self.wait_login, time_out=remaining, raise_if_not_found=False,
                               settle_time=1):
                break
            queue_deadline = getattr(self, '_cloud_queue_deadline', 0.0)
            if queue_deadline > time.time():
                self.log_info('正在等待云游戏进入，预计还有 '
                              f'{format_wait(queue_deadline - time.time())}')
                deadline = max(deadline, queue_deadline)
                continue
            raise WaitFailedException(self.tr('Timed out on the game login screen.'))
        return True

    def handle_android_disconnect(self):
        """安卓端(模拟器)"连接已断开"弹窗处理。

        MuMu 长时间挂机或网络抖动时, 游戏会弹出【连接已断开】对话框
        ("已与服务器断开连接, 请尝试重新登录")。此时画面背后仍然是大世界,
        in_team 判定依然为 True, 任务会认为一切正常, 但所有点击都被弹窗
        挡住, 表现和用户反馈的"卡住不动、不跳过、也没日志"一模一样。

        处理方式: 先用廉价的亮度预筛确认中央有大弹窗(否则不做 OCR),
        再 OCR 确认弹窗文案确实是断线提示, 点掉"确认", 把 logged_in 复位,
        让 wait_login 接手重新登录。
        """
        if not self.is_adb():
            return False
        # 战斗判定每帧都会调到这里; 点掉弹窗后有 2s sleep, 期间画面可能还是弹窗,
        # 不节流的话会重复点确认(弹窗消失后那一击可能落到登录页)。15s 内只处理一次,
        # 足够 AutoLoginTask(每 5s 一次)接手重新登录。
        now = time.time()
        if now - getattr(self, '_android_disconnect_handled_at', 0) < 15:
            return False
        frame = self.executor.nullable_frame()
        if frame is None:
            return False
        has_dialog, ratio = android_world.has_center_dialog(frame)
        if not has_dialog:
            return False
        self.log_debug(f'android: center dialog detected (bright ratio={ratio:.2f}), checking text')
        texts = self.ocr(box=self.box_of_screen(0.15, 0.2, 0.85, 0.8, hcenter=True, vcenter=True),
                         name='android_disconnect', log=self.debug)
        if not self.find_boxes(texts, match=ANDROID_DISCONNECT_TEXTS):
            return False
        confirm = self.find_boxes(texts, match=ANDROID_CONFIRM_TEXTS)
        if not confirm:
            return False
        self.log_info(self.tr('Game disconnected, closing the notice and logging in again'), notify=True)
        # OCR 结果按 y 排序, 最后一个"确认"就是弹窗底部的按钮
        self.click(confirm[-1], after_sleep=2)
        self.logged_in = False
        self._android_disconnect_handled_at = time.time()
        self._track_android_disconnect_frequency()
        return True

    def _track_android_disconnect_frequency(self):
        """统计掉线频率: 短时间内反复掉线提示用户检查模拟器/网络环境。

        实测(2026-11-25 日志)MuMu 挂机时每 180 秒整断线一次, 脚本只能自动
        重连, 根治要改 MuMu 设置(后台省电/网络)或网络环境。按窗口计数提醒,
        同一条建议最多每 30 分钟弹一次, 避免刷屏。
        """
        now = time.time()
        stamps = getattr(self, '_android_disconnect_times', [])
        stamps = [t for t in stamps if now - t < ANDROID_DISCONNECT_GUIDE_WINDOW]
        stamps.append(now)
        self._android_disconnect_times = stamps
        if len(stamps) < ANDROID_DISCONNECT_GUIDE_THRESHOLD:
            return
        if now - getattr(self, '_android_disconnect_guide_at', 0) < ANDROID_DISCONNECT_GUIDE_INTERVAL:
            return
        self._android_disconnect_guide_at = now
        self.log_warning(self.tr(ANDROID_DISCONNECT_GUIDE))
        self.log_warning(self.tr(ANDROID_DISCONNECT_GUIDE_SHORT), notify=True)

    def wait_login(self):
        self.login_screen_visible = False
        if not self.logged_in:
            if self.in_team_and_world():
                self.logged_in = True
                self._cloud_queue_active = False
                return True
            self.handle_monthly_card()
            if login_close := self.find_one('login_close', horizontal_variance=0.15, vertical_variance=0.1):
                self.click(login_close, after_sleep=1)
                self.log_info(self.tr('Close the notice!'))
                return False
            texts = self.ocr(log=self.debug)
            if queue := self._note_cloud_queue(texts):
                # 排队页面背景里可能还留着「进入游戏」按钮，不能继续点，否则会
                # 反复重排/重置队列；每 3 秒重读一次页面上的预计等待时间即可。
                self.sleep(3)
                return False

            if self.find_boxes(texts, match=UPDATE_RESTART):
                self.login_screen_visible = True
                confirm = self.find_boxes(texts, match=UPDATE_CONFIRM)
                if not confirm:
                    return False
                self.log_info(self.tr('Game update completed; the game will restart'))
                old_hwnd = _login_window(self)
                if self.click(confirm) and old_hwnd:
                    _resume_login(self, old_hwnd)
                return False
            # An error dialog can leave the download bar visible underneath.
            if self.find_boxes(texts, match=UPDATE_ERROR):
                self.login_screen_visible = True
                self.sleep(3)
                return False
            if progress := self.find_boxes(texts, match=UPDATE_PROGRESS):
                self.login_screen_visible = True
                now = time.monotonic()
                if now >= getattr(self, '_next_update_log', 0):
                    logger.info(f'Waiting for game update: {progress[0].name}')
                    self._next_update_log = now + 60
                self._update_seen = True
                self._update_hwnd = _login_window(self)
                self.sleep(3)
                return False

            login_box = self.box_of_screen(0.3, 0.3, 0.7, 0.7, hcenter=True, vcenter=True)
            if login := self.find_boxes(texts,
                                        boundary=login_box,
                                        match=LOGIN_TEXTS):
                self.login_screen_visible = True
                if not self.find_boxes(texts, boundary=login_box, match="+86"):
                    # the game may be auto logging in with saved credentials, wait and
                    # confirm the login button is still there before clicking (#1356)
                    self.sleep(LOGIN_CLICK_SETTLE_TIME)
                    texts = self.ocr(log=self.debug)
                    login = self.find_boxes(texts, boundary=login_box,
                                            match=LOGIN_TEXTS)
                    self.login_screen_visible = bool(login)
                    if login and not self.find_boxes(texts, boundary=login_box,
                                                     match="+86"):
                        self.click(login, after_sleep=1)
                        self.log_info(self.tr('Click the Login button!'))
                return False
            if agree := self.find_boxes(texts, boundary=login_box, match="同意"):
                self.log_debug(f'found agree {agree}')
                if self.find_boxes(texts, boundary=login_box, match=re.compile("隐私")):
                    self.click(agree, after_sleep=1)
                    self.log_info(self.tr('Click the Agree button!'))
                return False
            if start := self.find_boxes(texts, boundary='bottom_right', match=["开始游戏", re.compile("进入游戏")]):
                if not self.find_boxes(texts, boundary='bottom_right', match=LOGIN_TEXTS):
                    # CLOUD ACCOUNT ENTRY PATCH: graded cooldown. The first "开始游戏"
                    # click often does not register, so retry quickly; then back off so
                    # polling does not restart the cloud queue during loading.
                    now = time.time()
                    clicks = getattr(self, '_cloud_start_clicks', 0)
                    cooldown = CLOUD_START_COOLDOWNS[min(clicks, len(CLOUD_START_COOLDOWNS) - 1)]
                    if now - getattr(self, '_cloud_start_click_time', 0) >= cooldown:
                        self._cloud_start_click_time = now
                        self._cloud_start_clicks = clicks + 1
                        self.click(start, after_sleep=2)
                        self.log_info(self.tr('Click Start Game! ({clicks}) {start}')
                                      .format(clicks=clicks + 1, start=start))
                    return False
            if switch_login := self.find_one(Labels.switch_account, vertical_variance=0.1, threshold=0.7):
                if boxes := self.find_boxes(texts, boundary=self.box_of_screen(0.37, 0.63, 0.63, 0.99, hcenter=True,
                                                                               vcenter=True)):
                    self.login_screen_visible = bool(self.find_boxes(boxes, match=CONNECT_TEXT))
                    self.log_info(self.tr('wait_login {switch_login} {boxes}').format(switch_login=switch_login, boxes=boxes))
                    # 只有下半屏真的出现"点击连接/點擊連線"才点, 否则会把选服页/侧栏
                    # 的任意文字当成连接提示, 在登录页乱点。
                    if self.login_screen_visible:
                        self.click_relative(0.503, 0.926, hcenter=True, vcenter=True, after_sleep=3)
                    return False

    def in_team_and_world(self):
        return self.in_team()[
            0]  # and self.find_one(f'gray_book_button', threshold=0.7, canny_lower=50, canny_higher=150)

    def get_angle_between(self, my_angle, angle):
        if my_angle > angle:
            to_turn = angle - my_angle
        else:
            to_turn = -(my_angle - angle)
        if to_turn > 180:
            to_turn -= 360
        elif to_turn < -180:
            to_turn += 360
        return to_turn

    def get_my_angle(self):
        return self.rotate_arrow_and_find()[0]

    def rotate_arrow_and_find(self):
        arrow_template = self.get_feature_by_name('arrow')
        original_mat = arrow_template.mat
        max_conf = 0
        max_angle = 0
        max_target = None
        max_mat = None
        (h, w) = arrow_template.mat.shape[:2]
        # self.log_debug(f'turn_east h:{h} w:{w}')
        center = (w // 2, h // 2)
        target_box = self.get_box_by_name('arrow')
        # if self.debug:
        #     self.screenshot('arrow_original', original_ mat)
        for angle in range(0, 360):
            # Rotate the template image
            rotation_matrix = cv2.getRotationMatrix2D(center, -angle, 1.0)
            template = cv2.warpAffine(original_mat, rotation_matrix, (w, h))
            # mask = np.where(np.all(template == [0, 0, 0], axis=2), 0, 255).astype(np.uint8)

            target = self.find_one(box=target_box,
                                   template=template, threshold=0.01)
            # if self.debug and angle % 90 == 0:
            #     self.screenshot(f'arrow_rotated_{angle}', arrow_template.mat)
            if target and target.confidence > max_conf:
                max_conf = target.confidence
                max_angle = angle
                max_target = target
                # max_mat = template
        # arrow_template.mat = original_mat
        # arrow_template.mask = None
        # if self.debug and max_mat is not None:
        #     self.screenshot('max_mat',frame=max_mat)
        # self.log_debug(f'turn_east max_conf: {max_conf} {max_angle}')
        return max_angle, max_target

    def get_mini_map_turn_angle(self, feature, threshold=0.72, x_offset=0, y_offset=0):
        box = self.get_box_by_name('box_minimap')
        target = self.find_one(feature, box=box, threshold=threshold)
        if not target:
            self.log_info(self.tr('Can not find {feature} on minimap').format(feature=feature))
            return None
        else:
            self.log_debug(f'found {box} on minimap')
        target.x += target.width * x_offset
        target.y += target.height * y_offset
        direction_angle = calculate_angle_clockwise(box, target)
        my_angle = self.get_my_angle()
        to_turn = self.get_angle_between(my_angle, direction_angle)
        self.log_info(self.tr('angle: {my_angle}, to_turn: {to_turn}').format(my_angle=my_angle, to_turn=to_turn))
        return to_turn

    def _stop_movement(self, current_direction):
        """Releases keys and mouse to stop character movement."""
        if current_direction is not None:
            self.mouse_up(key='right')
            self.send_key_up(current_direction)

    def _navigate_based_on_angle(self, angle, current_direction, current_adjust):
        """
        Core navigation logic to adjust movement based on a target angle.
        This contains the shared logic from the original functions.

        Returns a tuple: (new_direction, new_adjust, should_continue)
        - new_direction: The updated movement direction ('w', 'a', 's', 'd').
        - new_adjust: The updated adjustment state.
        - should_continue: A boolean indicating if the calling loop should `continue`.
        """
        # 1. Handle minor adjustments if already moving forward
        if current_direction == 'w':
            if 10 <= angle <= 80:
                minor_adjust = 'd'
            elif -80 <= angle <= -10:
                minor_adjust = 'a'
            else:
                minor_adjust = None

            if minor_adjust:
                self.send_key_down(minor_adjust)
                self.sleep(0.1)
                self.middle_click(down_time=0.1)
                self.send_key_up(minor_adjust)
                self.sleep(0.01)
                # Tell the caller to continue to the next loop iteration
                return current_direction, current_adjust, True

        # 2. Clean up any previous adjustments
        if current_adjust:
            self.send_key_up(current_adjust)
            current_adjust = None

        # 3. Determine the major new direction based on the angle
        if -45 <= angle <= 45:
            new_direction = 'w'
        elif 45 < angle <= 135:
            new_direction = 'd'
        elif -135 < angle <= -45:
            new_direction = 'a'
        else:
            new_direction = 's'

        # 4. Change direction if needed
        if current_direction != new_direction:
            self.log_info(self.tr('changed direction {angle} {current_direction} -> {new_direction}').format(angle=angle, current_direction=current_direction, new_direction=new_direction))
            if current_direction:
                self.mouse_up(key='right')
                self.send_key_up(current_direction)
                self.wait_until(self.in_combat, time_out=0.2)
            self.turn_direction(new_direction)
            self.send_key_down('w')
            self.wait_until(self.in_combat, time_out=0.2)
            self.mouse_down(key='right')
            current_direction = 'w'  # After turning, we always move forward
            self.wait_until(self.in_combat, time_out=1)

        return current_direction, current_adjust, False

    # ---- 手机投屏队伍栏头像识别 (v1.9.10) -----------------------------------
    # 旧路径拿 PC 端"脸部特写"模板去匹配手游"上半身立绘", 分数全挤在 0.73~0.76,
    # 实测把 Lupa 认成 jiyan/rover/yuanwu/baizhi。现在改成:
    #   1) 用头像下方那条浅色血条定位槽位(血条数 = 队伍人数, 不依赖标定坐标);
    #   2) 用**手机画面自己学出来的**头像模板认角色(同分辨率同渲染, 0.93~0.98);
    #   3) 同一角色允许多张变体(非出战小图 / 出战放大图), 识别时取最高分。
    # 详见 src/android_team_avatars.py。
    ANDROID_AVATAR_SUBDIR = 'android_avatar'

    def android_avatar_template_dir(self):
        """手机头像模板目录, 默认 <working>/assets/android_avatar。"""
        override = getattr(self, 'android_avatar_dir', None)
        if override:
            return override
        import os
        root = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))))  # <working>/src/task/BaseWWTask.py -> <working>
        return os.path.join(root, 'assets', self.ANDROID_AVATAR_SUBDIR)

    def android_avatar_store(self):
        from src import android_team_avatars as ava
        store = getattr(self, '_android_avatar_store', None)
        if store is None:
            store = ava.AvatarTemplateStore(self.android_avatar_template_dir())
            self._android_avatar_store = store
        return store

    def android_pc_face_bank(self):
        """电脑端 ``char_*`` 脸部模板库(项目自带素材, 不用现场学)。

        这套模板是官方 4K 队伍栏头像的脸部截图, 手机上同一个角色的立绘里也包含
        同一张脸, 只要按"模板截取分辨率 -> 当前帧宽"换算缩放就能认出来(实测
        0.92~0.97, 第二名 0.76~0.84)。别名(char_chisa / char_chisa2 是同一角色
        的两张截图)按 CharFactory.char_dict 的 canonical_name 合并。
        """
        from src import android_team_avatars as ava
        bank = getattr(self, '_android_pc_face_bank', None)
        if bank is None:
            canonical_map = {}
            try:
                from src.char.CharFactory import char_dict
                for name, info in char_dict.items():
                    canonical = info.get('canonical_name')
                    if canonical:
                        # Labels 是 str Enum, str() 会变成 'Labels.char_x';
                        # 取 .value 才是其它路径共用的 'char_x'。
                        canonical_map[str(getattr(name, 'value', name))] = str(
                            getattr(canonical, 'value', canonical))
            except Exception as e:
                self.log_debug(f'读取角色别名失败: {e}')
            folder = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
                os.path.abspath(__file__)))), 'assets', 'templates')
            bank = ava.PcFaceBank(folder, canonical_map)
            bank.load()
            self._android_pc_face_bank = bank
        return bank

    def android_official_avatar_bank(self):
        """手游官方角色头像库(ORB 定身份), 目录 ``assets/phone_ui/official_avatars``。

        这批头像是从手机版客户端资源里解出来的**同一份立绘图**, 和队伍栏画的是
        同一张, 所以 ORB 内点数区分度极大(同角色 35~77, 不同角色 <=4), 换手机/
        改投屏比例都不影响。识别顺序是「先官方库, 认不出再退回模板排名」, 免得
        PC 脸部模板把爱弥斯认成漂泊者这种老毛病再出现。
        """
        from src import android_official_avatars as off
        bank = getattr(self, '_android_official_avatar_bank', None)
        if bank is None:
            root = os.path.dirname(os.path.dirname(os.path.dirname(
                os.path.abspath(__file__))))
            bank = off.OfficialAvatarBank(os.path.join(root, 'assets', off.OFFICIAL_SUBDIR))
            self._android_official_avatar_bank = bank
        return bank

    def android_team_avatar_slots(self, frame=None, allowed=None):
        """血条定位 + 头像识别, 返回 (frame, slots)。slots 元素见 read_team。

        注意: 手游队伍栏一次只画两个头像, 所以这里拿到的槽位数**不等于**队伍
        人数(3 人队的常态就是 2 个槽位), 它只表示"这一帧能看见谁"。

        ``allowed`` 是「只在这几个人里挑」的白名单, 来自手填编队。手填编队一旦
        过期(实测用户游戏里是爱弥斯/达妮娅/维里奈, 配置里还写着 Rover/Jiyan/
        Yuanwu), 白名单会把真角色全挡掉, 认出来全是 None, 切人只能退回固定键位
        -> 切错人 -> 用错轴乱打。所以白名单一个都没认出来时, 自动放开再认一次,
        并把结果记为一次"手填编队过期"提示。
        """
        from src import android_team_avatars as ava
        if frame is None:
            frame = self.executor.nullable_frame()
        if frame is None:
            return None, []
        slots = ava.read_team(frame, self.android_avatar_store(),
                              self.android_pc_face_bank(), allowed=allowed,
                              official=self.android_official_avatar_bank())
        if allowed and slots and all(not slot.get('name') for slot in slots):
            loose = ava.read_team(frame, self.android_avatar_store(),
                                  self.android_pc_face_bank(),
                                  official=self.android_official_avatar_bank())
            if any(slot.get('name') for slot in loose):
                if not getattr(self, '_android_stale_team_warned', False):
                    self._android_stale_team_warned = True
                    self.log_warning(
                        '手填编队和画面里的头像对不上(认出来的是 '
                        + ', '.join(str(s.get('name')) for s in loose if s.get('name'))
                        + ')，已按画面识别继续; 建议点一下「识别当前编队」或重选编队')
                return frame, loose
        return frame, slots

    def android_learn_visible_avatars(self, slots, frame=None, min_score=0.90):
        """把高置信度认出来的头像顺手存成变体(同角色不同姿态越用越全)。

        只有分数 >= min_score 才学, 免得把误识别固化成模板。

        标签来源要挑: ``source == 'pc'`` 是项目自带的官方立绘模板认出来的, 名字
        天然可靠, 学过之后再认就是手机同分辨率模板(实测 0.94~0.96), 越用越准;
        ``source == 'official'`` 是官方头像库用 ORB 字面量比对出来的(内点 35~77,
        第二名 <=4), 比任何像素相关都可信, 同样可以当标签源;
        纯靠手机旧模板自认(self-echo)只有分数极高时才学, 否则会把错标签反复
        写回库里 —— 这正是"头像越认越不准"的来源。
        """
        from src import android_team_avatars as ava
        if not slots or frame is None:
            return 0
        learned = 0
        for slot in slots:
            name = slot.get('name')
            score = float(slot.get('score') or 0)
            if not name:
                continue
            source = slot.get('source')
            if source == 'official':
                # 官方库认出来的, 内点数已经过门槛才走到这里
                pass
            elif source == 'pc':
                if score < min_score:
                    continue
            elif score < 0.95:
                continue
            if ava.learn_slot(frame, slot['bar'], name, self.android_avatar_store()):
                learned += 1
        if learned:
            self.log_info(f'手机投屏: 学会 {learned} 张队伍栏头像模板 '
                          f'(共 {len(self.android_avatar_store())} 个角色)')
        return learned

    def android_learn_team_avatars(self, slots=None, frame=None):
        """用手填编队当真值给头像打标签并学习。

        只在"看得见的槽位数 == 手填编队人数"时可用 —— 3 人队一次只画两个头像,
        这时无从判断看到的是哪两个, 只能等"识别当前编队"按钮/自动识别拿到完整
        编队后再学(见 android_learn_visible_avatars)。
        """
        from src import android_team_avatars as ava
        configured = self.android_configured_team()
        if not configured:
            return 0
        if frame is None or slots is None:
            frame, slots = self.android_team_avatar_slots(frame)
        if not frame or not slots or len(slots) != len(configured):
            return 0
        learned = 0
        for slot, canonical in zip(slots, configured):
            if ava.learn_slot(frame, slot['bar'], canonical, self.android_avatar_store()):
                learned += 1
        if learned:
            self.log_info(f'手机投屏: 按手填编队学会 {learned} 张队伍栏头像模板 '
                          f'(共 {len(self.android_avatar_store())} 个角色)')
        return learned

    def android_visible_portraits_from_bars(self):
        """用血条槽位 + 手机头像模板读出当前能看见的头像(按槽位顺序)。

        全部槽位都认出来才返回, 任何一个没认出来就返回 None, 交给老的坐标路径。
        """
        frame, slots = self.android_team_avatar_slots()
        if not slots:
            self._set_android_detect_error('队伍栏没找到血条(不在大世界?)')
            return None
        names = tuple(slot['name'] for slot in slots)
        self.log_debug('android avatar slots: ' + ', '.join(
            f"{s['index']}:{s['name']}@{s['score']:.3f}" for s in slots))
        if any(name is None for name in names):
            missing = [str(i + 1) for i, name in enumerate(names) if name is None]
            self._set_android_detect_error(
                f'槽位 {"/".join(missing)} 没认出来 (队伍栏 {len(slots)} 个头像, '
                f'已学 {len(self.android_avatar_store())} 个角色模板)')
            return None
        if len(set(names)) != len(names):
            self._set_android_detect_error(f'同一角色占了两个槽位: {names}')
            return None
        self._android_detect_last_error = ''
        try:
            self.android_learn_visible_avatars(slots, frame)
        except Exception as e:
            self.log_debug(f'学习头像模板失败: {e}')
        return names


    def android_team_size(self):
        """安卓端编队人数: 编队锁定/手填编队优先, 其次按已加载角色数, 默认 3 人队。

        不在战斗期间做画面 OCR 识别(用户要求): 技能特效/伤害数字会干扰
        队伍栏徽章识别, 造成误判。编队页配置几个人就是几人队。
        """
        identity = self.android_locked_team_identity()
        if identity:
            return len(identity)
        chars = getattr(self, 'chars', None) or []
        try:
            loaded = len([c for c in chars if c is not None])
        except Exception:
            loaded = 0
        if loaded >= 2:
            return min(loaded, 3)
        return 3

    # ---- 安卓编队锁定 (v1.5.13) --------------------------------------------

    def android_configured_team(self):
        """读取全局配置里手填的编队, 返回 canonical 名元组或 None。

        优先用「MuMu 编队角色1/2/3」三个下拉(官方名, 用户点选不会写错, 槽位顺序固定);
        下拉全空时才回退旧的逗号分隔字符串 'MuMu 编队'(兼容老配置/自定义顺序)。
        填了就是唯一事实来源, 完全不做画面识别。
        """
        from src.char.CharFactory import resolve_char_alias
        try:
            cfg = getattr(self, 'android_config', None) or {}
        except Exception:
            cfg = {}
        manual_keys = ('MuMu 编队角色1', 'MuMu 编队角色2', 'MuMu 编队角色3', 'MuMu 编队')
        if not any(str(cfg.get(key) or '').strip() for key in manual_keys):
            # 任务对象是在启动时建的; 用户中途在设置里填了编队, 老对象手里的
            # 副本还是空的。每次读盘前再取一次, 手机投屏/安卓都同样生效。
            try:
                live = self.get_global_config('MuMu 安卓 Config')
                if isinstance(live, dict) and any(str(live.get(key) or '').strip() for key in manual_keys):
                    cfg = live
                    self.android_config = live
            except Exception:
                pass

        # 新路径: 三个槽位下拉, 选官方名 -> canonical。按顺序, 跳过空槽位。
        slot_canonicals = []
        for key in ('MuMu 编队角色1', 'MuMu 编队角色2', 'MuMu 编队角色3'):
            value = str(cfg.get(key) or '').strip()
            if not value:
                continue
            canonical = resolve_char_alias(self, value)
            if canonical is None:
                self.log_warning(f'编队下拉里的角色名无法识别: {value!r}, 忽略该槽位')
                continue
            slot_canonicals.append(canonical)
        if len(slot_canonicals) in (2, 3):
            return tuple(slot_canonicals)
        if slot_canonicals:
            self.log_warning(f'编队下拉只选了 {len(slot_canonicals)} 个角色, 需要 2~3 个, 回退自动识别')

        # 旧路径: 逗号分隔字符串。
        raw = str(cfg.get('MuMu 编队') or '')
        if not raw.strip():
            return None
        names = []
        for token in raw.replace('，', ',').replace('、', ',').split(','):
            canonical = resolve_char_alias(self, token)
            if canonical is None:
                if token.strip():
                    self.log_warning(f'编队配置里的角色名无法识别: {token!r}, 忽略手填编队')
                return None
            names.append(canonical)
        if len(names) in (2, 3):
            return tuple(names)
        if names:
            self.log_warning(f'编队配置需要 2-3 个角色, 实际 {len(names)} 个, 忽略手填编队')
        return None

    def find_best_match_in_box_with_frame(self, box, to_find, threshold, frame,
                                          use_gray_scale=False, canny_lower=0, canny_higher=0,
                                          limit=1):
        """在**指定画面**上找置信度最高的特征。

        框架的 ``find_best_match_in_box`` 没有 frame 参数, 只能在主帧上匹配;
        而安卓编队识别要匹配的是缩小后的队伍栏画布, 传给 find_best_match_in_box
        会直接抛 TypeError(``unexpected keyword argument 'frame'``), 编队识别
        整个失效并回退到上游路径。这里自己实现一份: 逐个特征用
        ``find_one(..., frame=frame)`` 匹配, 取置信度最高的那个。

        画布尺寸必须与主帧一致(android_team_bar_snapshot 用 zeros_like 保证),
        否则 FeatureSet.check_size 会清空特征缓存并重载全部模板。
        """
        matches = []
        for feature_name in to_find:
            feature = self.find_one(feature_name, box=box, threshold=threshold,
                                    use_gray_scale=use_gray_scale,
                                    canny_lower=canny_lower, canny_higher=canny_higher,
                                    frame=frame)
            if feature:
                matches.append(feature)
        matches.sort(key=lambda item: item.confidence, reverse=True)
        if limit == 1:
            return matches[0] if matches else None
        return matches[:limit]

    def _android_detect_frame(self):
        """拿一帧用于编队识别(只读, 不推进抓屏)。

        ``executor.nullable_frame()`` 依赖后台解码线程把帧刷新到本地槽, 手动
        识别在 executor 线程刚启动时这槽可能还是 None —— 实测点一次按钮 0 秒
        就报"头像不足两个", 而同一时刻 ``task.frame`` 明明有画面。这里按
        nullable_frame → task.frame → executor.frame 顺序回退, 任何一个拿到
        就用; 都不行再明确返回 None, 由调用方报"画面未就绪"而不是误报识别失败。
        """
        frame = None
        try:
            frame = self.executor.nullable_frame()
        except Exception:
            frame = None
        if frame is not None:
            return frame
        for candidate in (getattr(self, 'frame', None),
                          getattr(getattr(self, 'executor', None), 'frame', None)):
            if candidate is not None:
                return candidate
        return None

    def android_team_bar_snapshot(self, scale=None, slot_y=None, center_x_ratio=None):
        """把手游右上角队伍栏缩放到 PC 头像尺度(不做逐帧模板匹配的预处理)。

        手游圆形头像直径约 110px@1920x1080, 是 PC 头像(约 64px)的 1.7 倍,
        PC 头像模板(char_*)固定尺度直接匹配必然弱匹配。把队伍栏区域缩小
        ANDROID_TEAM_BAR_SCALE 倍后贴回同尺寸黑画布 —— 画布尺寸与主帧一致,
        避免触发 FeatureSet.check_size 清空特征缓存; 头像位置按缩小后实际
        坐标计算搜索框。

        坐标一律按**实际帧尺寸**(frame.shape)算, 不用 screen_width/height ——
        投屏画面区在 2.2:1 与 1.71:1 间抖动时两者会不一致, 用后者会把框整体
        平移到没头像的地方(实测偏 80~170px)。

        返回 (画布, [每个槽位的搜索框 Box(画布坐标)])。识别失败返回 (None, [])。
        """
        frame = self._android_detect_frame()
        if frame is None:
            return None, []
        sh, sw = frame.shape[:2]
        x1, y1, x2, y2 = ANDROID_TEAM_BAR_BOX
        px1, py1 = int(x1 * sw), int(y1 * sh)
        px2, py2 = int(x2 * sw), int(y2 * sh)
        crop = frame[py1:py2, px1:px2]
        if crop.size == 0:
            return None, []
        scale = ANDROID_TEAM_BAR_SCALE if scale is None else float(scale)
        small = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        canvas = np.zeros_like(frame)
        ch, cw = small.shape[:2]
        canvas[py1:py1 + ch, px1:px1 + cw] = small
        boxes = []
        # 搜索框半径随缩放一起变: 0.46 倍时头像更小, 还用固定半径会把相邻
        # 头像也框进来, 低清画面更容易张冠李戴。
        half = max(12, int(40 * sh / 1080 * scale / ANDROID_TEAM_BAR_SCALE))
        cx_ratio = (ANDROID_CHAR_CENTER_X_CANDIDATES[0]
                    if center_x_ratio is None else center_x_ratio)
        center_x = px1 + (cx_ratio * sw - px1) * scale
        slot_positions = ANDROID_CHAR_SLOT_CENTER_Y if slot_y is None else slot_y
        for slot in slot_positions:
            center_y = py1 + (slot * sh - py1) * scale
            boxes.append(Box(center_x - half, center_y - half, half * 2, half * 2,
                             name='android_char_slot'))
        return canvas, boxes

    def android_team_bar_auto_locate(self):
        """自动定位队伍栏头像槽位(不依赖硬编码坐标, 换手机/分辨率也能用)。

        在队伍栏区域对每个角色模板做匹配, ``find_one`` 返回的 Box 自带匹配位置;
        把所有命中按 y 聚类(y 相近=同一槽位, 取置信度最高的角色), 按 y 排序
        即为槽位顺序。这样头像在画面哪个位置就定位到哪个位置, 不再靠标定常量。

        返回 [(center_x, center_y, name), ...] (按 y 从上到下), 少于 2 个槽位
        或全部低于阈值返回 None。找不到特征库/画面未就绪也返回 None(由调用方回退)。
        """
        from src.char.CharFactory import char_names
        frame = self._android_detect_frame()
        if frame is None:
            return None
        sh, sw = frame.shape[:2]
        x1, y1, x2, y2 = ANDROID_TEAM_BAR_BOX
        # 搜索区域: 队伍栏框; 用代表性缩放(0.58)的 canvas 匹配
        canvas, _ = self.android_team_bar_snapshot(scale=ANDROID_TEAM_BAR_SCALE)
        if canvas is None:
            return None
        search_box = Box(int(x1 * sw), int(y1 * sh),
                         int((x2 - x1) * sw), int((y2 - y1) * sh),
                         name='android_team_bar_search')
        min_conf = ANDROID_DETECT_THRESHOLD
        hits = []
        for name in char_names:
            try:
                found = self.find_one(name, box=search_box, threshold=min_conf,
                                      frame=canvas, limit=1)
            except Exception:
                continue
            if found is None or getattr(found, 'confidence', 0) < min_conf:
                continue
            cx = found.x + found.width / 2
            cy = found.y + found.height / 2
            # 只认队伍栏右侧区域, 过滤左侧任务图标等误匹配
            if cx < x1 * sw * 0.98 or cx > x2 * sw * 1.05:
                continue
            if cy < y1 * sh or cy > y2 * sh:
                continue
            hits.append((cx, cy, found.confidence, name))
        if not hits:
            return None
        # 按 y 聚类: 间距小于头像直径(约 70px@1080, 按帧高缩放)视为同一槽位
        hits.sort(key=lambda h: h[1])
        cluster_gap = max(28, 80 * sh / 1080)
        clusters = []
        for hit in hits:
            if clusters and hit[1] - clusters[-1][-1][1] <= cluster_gap:
                clusters[-1].append(hit)
            else:
                clusters.append([hit])
        slots = []
        for cluster in clusters:
            # 同槽位取置信度最高的角色, 中心 y 用所有命中加权平均。
            # 低清投屏下多个角色模板分数很接近(实机 Lupa 被 jiyan/rover/
            # yuanwu 同时高分命中), 单看最高分会把头像认成别人；第一名必须
            # 明显胜出才接受，否则宁可这个槽位留空交给下一条识别路径。
            cluster = sorted(cluster, key=lambda h: h[2], reverse=True)
            if (len(cluster) > 1
                    and cluster[0][2] - cluster[1][2] < ANDROID_DETECT_MIN_MARGIN):
                continue
            best = cluster[0]
            cx = sum(h[0] for h in cluster) / len(cluster)
            cy = sum(h[1] for h in cluster) / len(cluster)
            slots.append((cx, cy, best[3]))
        if len(slots) < 2:
            return None
        return slots

    def _set_android_detect_error(self, reason):
        """记下本次识别失败原因, 供手动识别按钮回报给用户。"""
        self._android_detect_last_error = reason
        self.log_debug(f'手机投屏编队识别: {reason}')

    def _android_visible_team_portraits(self):
        """读出当前画面上能看到的队伍头像(槽位顺序, 第一个是当前出战)。

        手机投屏优先走**血条 + 手机头像模板**这条路径(见
        src/android_team_avatars.py): 血条给出精确槽位, 手机模板是同分辨率同
        渲染学出来的, 实测正确角色 0.93~0.98、其它角色 <=0.67, 不会再把 Lupa
        认成 jiyan/rover/yuanwu。没学过模板或没认出任何一个时才回退老路径。

        老路径(下方)是拿 PC 端 4K 脸部特写模板在缩小 0.58 的队伍栏画布上匹配,
        实测分数全挤在 0.73~0.76, 第一名和第二名差不到 0.04 —— 这正是"自动
        编队识别角色压根不对"的根因, 现在只当兜底。
        """
        if getattr(getattr(self, 'touch', None), 'is_phone_mirror', False):
            try:
                names = self.android_visible_portraits_from_bars()
            except Exception as e:
                self.log_debug(f'血条头像识别异常: {e}')
                names = None
            if names:
                return names
        from src.char.CharFactory import char_names
        auto_locate = getattr(self, 'android_team_bar_auto_locate', None)
        if auto_locate is not None:
            try:
                slots = auto_locate()
            except Exception:
                slots = None
            if slots:
                names = tuple(slot[2] for slot in slots)
                self._android_detect_last_error = ''
                return names
        candidates = getattr(self, 'ANDROID_CHAR_SLOT_Y_CANDIDATES',
                             ANDROID_CHAR_SLOT_Y_CANDIDATES)
        x_candidates = getattr(self, 'ANDROID_CHAR_CENTER_X_CANDIDATES',
                               ANDROID_CHAR_CENTER_X_CANDIDATES)
        # y 组与 x 候选配对: 第一组(实机标定)优先配实测 x, 再试旧 x;
        # 其余 y 组配旧 x 兜底。避免 4x2 全组合带来的开销。
        pairs = []
        for idx, slot_y in enumerate(candidates):
            xs = x_candidates if idx == 0 else x_candidates[-1:]
            for cx in xs:
                pairs.append((slot_y, cx))
        frame_ready = False
        best = None
        best_conf = -1.0
        for slot_y, cx_ratio in pairs:
            for scale in ANDROID_TEAM_BAR_SCALES:
                canvas, boxes = self.android_team_bar_snapshot(
                    scale=scale, slot_y=slot_y, center_x_ratio=cx_ratio)
                if canvas is None or not boxes:
                    continue
                frame_ready = True
                for threshold in ANDROID_DETECT_THRESHOLDS:
                    found = []
                    confidence_sum = 0.0
                    for box in boxes:
                        matches = self.find_best_match_in_box_with_frame(
                            box, char_names, threshold, canvas, limit=2)
                        if not matches:
                            found.append(None)
                            continue
                        top = matches[0]
                        # 低阈值下相似头像容易误判, 必须第一名明显胜出才接受。
                        if (threshold < ANDROID_DETECT_THRESHOLD and len(matches) > 1
                                and top.confidence - matches[1].confidence
                                < ANDROID_DETECT_MIN_MARGIN):
                            found.append(None)
                            continue
                        found.append(top.name)
                        confidence_sum += top.confidence
                    names = [name for name in found if name]
                    if len(names) >= 2 and len(set(names)) == len(names):
                        # 先比认出的头像个数, 再比平均置信度 —— 宁可多认一个
                        # 也不选"两个但分数略高"的组合(旧标定就常漏掉第二个)。
                        score = (len(names) - 3) + confidence_sum / len(names)
                        if score > best_conf:
                            best_conf, best = score, tuple(found)
                if best is not None and best_conf >= ANDROID_DETECT_THRESHOLD:
                    break  # 高置信结果已经够用, 不再放宽
            if best is not None and best_conf >= ANDROID_DETECT_THRESHOLD:
                break
        if best is None:
            reason = ('投屏画面还没就绪' if not frame_ready
                      else '队伍栏头像不足两个或置信度太低')
            self._set_android_detect_error(reason)
            return None
        self._android_detect_last_error = ''
        return best

    def android_detect_team_identity_reveal(self):
        """手机投屏专用: 只显示两个头像时, 点一次键露出第三人并确认当前角色。

        手游队伍栏一次只画两个头像(当前 + 下一个)。先按图像认出这两个, 发一次
        切人键后再认一次:

          * 两张里**消失**的那个 = 切人前的当前角色;
          * 两张里**还在**的那个 = 切人后的当前角色;
          * 新出现的那个 = 之前看不到的第三个队友。

        把三者按"切人后"的槽位拼成完整编队并直接锁定, 同时更新
        ``_android_current_index`` —— 这一步真的在手机里切了人, 不同步逻辑
        下标的话后续切人判断会从头算起。识别不出来就返回 None 走老路径,
        绝不靠猜。PC / MuMu / 云游戏都不走这里。
        """
        if not getattr(getattr(self, 'touch', None), 'is_phone_mirror', False):
            return None
        if self.android_configured_team() or getattr(self, '_android_team_lock', None):
            return None
        if getattr(self, '_android_reveal_done', False):
            return None
        self._android_reveal_done = True
        try:
            from src import phone_mirror_keymap as keymap
        except Exception as e:
            self._set_android_detect_error(f'键位模块不可用: {e}')
            return None
        switch_key = next((k for k in ('1', '2') if keymap.lookup(k) is not None), None)
        if switch_key is None:
            reason = '没校准切人键 1/2, 无法用图像确认第三位队友'
            self._set_android_detect_error(reason)
            self.log_warning('手机投屏: ' + reason)
            return None

        # 手机队伍栏一次只画两个头像, 每点一次切人键就换掉"当前"那个, 露出下一个。
        # 判据仍是"切人后的槽位顺序 + 消失的那个填进空槽"(见下), 这里只增强容错:
        # 低清下某一帧可能认不出第三位, 就再点一次切人键累计, 最多两次。
        before = self._android_visible_team_portraits()
        if not before:
            return None
        seen_before = [name for name in before if name]
        if len(set(seen_before)) < 2:
            self._set_android_detect_error(f'切人前只认出 {len(set(seen_before))} 个不同头像')
            return None

        observed = list(dict.fromkeys(seen_before))  # 去重保序
        prev_seen = seen_before
        last_after = None
        for attempt in range(2):
            self.send_key(switch_key, after_sleep=0.2)
            try:
                self.next_frame()
            except Exception:
                pass
            after = self._android_visible_team_portraits()
            if not after:
                continue
            last_after = after
            seen_after = [name for name in after if name]
            for name in seen_after:
                if name not in observed:
                    observed.append(name)
            # 两帧里"还在"的那个 = 切人后的当前角色(队伍栏第一个), 留作日志。
            if any(n in prev_seen for n in seen_after):
                current = next(n for n in seen_after if n in prev_seen)
            prev_seen = seen_after
            if len(observed) >= 3:
                break

        if last_after is None:
            self._set_android_detect_error('切人后没能读到任何队伍头像')
            return None
        if len(observed) < 3:
            reason = (f'两次切人只累计认出 {len(observed)} 个不同头像 '
                      f'({observed}), 无法确认完整三人编队')
            self._set_android_detect_error(reason)
            self.log_debug('手机投屏编队图像确认失败: ' + reason)
            return None

        # 以最后一次切人后的槽位顺序为准(第一个就是当前出战角色), 把累计中
        # 还没出现在这个画面里的角色填进空槽位 —— 这就是"消失的那个"。
        identity = list(last_after)
        while len(identity) < 3:
            identity.append(None)
        missing = [n for n in observed if n not in identity]
        for i in range(len(identity)):
            if identity[i] is None and missing:
                identity[i] = missing.pop(0)
        if any(name is None for name in identity):
            self._set_android_detect_error('切人后仍有空槽位, 无法确认完整三人编队')
            return None
        identity = tuple(identity)
        # 同帧复核: 不切人再读一次, 当前出战角色必须一致。低清投屏下单次
        # 模板匹配会把相似头像认成别人(实机出现过 hiyuki2/chisa/jinhsi 乱入),
        # 单帧结果直接锁编队就是"自动识别角色压根不对"的根因。
        confirm = self._android_visible_team_portraits()
        if confirm and confirm[0] and confirm[0] != identity[0]:
            reason = f'复核当前角色不一致: {confirm[0]} vs {identity[0]}'
            self._set_android_detect_error(reason)
            self.log_debug('手机投屏编队图像确认失败: ' + reason)
            return None
        self._android_current_index = 0
        # 不在这里直接锁; 交给 android_vote_team_identity() 按投票门槛锁定,
        # 避免一次误识别就把整套编队锁死。
        self._android_detect_last_error = ''
        self.log_info(f'手机投屏编队图像确认: 累计认出 {observed}, '
                      f'候选编队 {identity}, 当前 {identity[0]} '
                      f'(槽位 {self._android_current_index})')
        return identity

    def android_detect_team_identity(self):
        """在缩放后的队伍栏画布上识别各槽位角色并投票。

        手游头像是"整个头部"圆形构图, PC 模板是"脸部特写"裁剪, 模板匹配天然
        不如 PC 端可靠(实测最高 0.7~0.9 且偶有张冠李戴), 因此:
          - 阈值提到 ANDROID_DETECT_THRESHOLD(0.72), 低于阈值的槽位记 None;
          - 投票锁定由 android_vote_team_identity 把关(连续一致才锁)。
        返回锁定/多数票身份元组(可含 None 槽位), 完全失败返回 None。
        """
        # 老路径兜底: 点一次切人键露出第三个头像再认。
        revealed = self.android_detect_team_identity_reveal()
        if revealed:
            # 走投票门槛, 不让单帧 reveal 结果直接成为编队事实。
            return self.android_vote_team_identity(revealed)
        canvas, boxes = self.android_team_bar_snapshot()
        if canvas is None or not boxes:
            return None
        from src.char.CharFactory import char_names
        found = []
        for box in boxes:
            matched = self.find_best_match_in_box_with_frame(box, char_names,
                                                              ANDROID_DETECT_THRESHOLD, canvas)
            found.append(matched.name if matched else None)
        self.log_debug(f'android team bar detect: {found}')
        if not any(found):
            return None
        return self.android_vote_team_identity(tuple(found))

    def android_vote_team_identity(self, identity):
        """对一次识别结果投票; 战斗中首次有效识别即锁定, 非战斗才要求连续一致。

        关键修复 (v1.8.18): 旧逻辑无论何时都要求连续 ANDROID_TEAM_LOCK_MIN_VOTES
        次识别一致才锁定。但战斗特效/伤害数字会干扰队伍栏头像识别, 每次读到的
        组合都不一样(实测每 0.1~0.2s 就在 渊武/折枝/漂泊者/奥古斯塔 间乱串),
        连续一致永远达不到 -> 从未锁定 -> load_chars 每帧重建角色 -> 身份/index
        全乱 -> 切人永远停在 1 号位。

        现在: 战斗中只要拿到一次有效识别(至少 1 个槽位)就立即锁定, 之后整场
        战斗用这个编队, 不再重识别/换锁 —— 符合用户「战斗期不识别、以编队为准」
        的要求。非战斗(选队/大世界)仍用连续一致门槛, 避免换队瞬间误锁。
        """
        from collections import Counter, deque
        votes = getattr(self, '_android_team_votes', None)
        if votes is None:
            votes = deque(maxlen=ANDROID_TEAM_VOTE_WINDOW)
            self._android_team_votes = votes
        votes.append(identity)
        lock = getattr(self, '_android_team_lock', None)
        scene = getattr(self, 'scene', None)
        # 与 android_locked_team_identity 一致: in_combat 为 True 或未知(None)
        # 都按战斗中处理, 只有明确 False(选队/大世界)才走非战斗投票逻辑。
        in_combat = scene is None or getattr(scene, 'in_combat', None) is not False

        # 战斗中: 已锁定就绝不换锁(单帧误读不能撼动); 未锁定拿到首次有效识别立即锁定。
        if in_combat and lock is not None:
            return lock
        if in_combat and identity is not None and any(identity):
            self._android_team_lock = tuple(identity)
            self._android_team_recheck_at = time.time()
            self._log_android_team_lock(tuple(identity), None)
            self._android_team_votes.clear()
            return tuple(identity)

        recent = list(votes)[-ANDROID_TEAM_LOCK_MIN_VOTES:]
        stable = len(recent) >= ANDROID_TEAM_LOCK_MIN_VOTES and all(
            v == recent[0] for v in recent)
        if stable and recent[0] is not None and any(recent[0]):
            if recent[0] != lock:
                self._log_android_team_lock(recent[0], lock)
            self._android_team_lock = recent[0]
            self._android_team_recheck_at = time.time()
            return recent[0]
        if lock is not None:
            return lock
        counts = Counter(v for v in votes if v and any(v))
        if counts:
            return counts.most_common(1)[0][0]
        return None

    def _log_android_team_lock(self, identity, old_lock):
        from src.char.CharFactory import canonical_display_name
        shown = ', '.join(canonical_display_name(n) for n in identity)
        message = f'安卓编队锁定: {shown}'
        if old_lock:
            message += f' (原: {", ".join(canonical_display_name(n) for n in old_lock)})'
        self.log_info(message)

    def android_locked_team_identity(self):
        """当前生效的编队身份: 手填配置 > 投票锁定。

        锁定已存在且明确不在战斗中(scene.in_combat is False)时, 每
        ANDROID_TEAM_RECHECK_INTERVAL 秒复检一次, 用户换队后自动重锁(自恢复);
        战斗中或战斗状态未知时完全不复检(用户要求战斗期间不识别)。
        """
        configured = self.android_configured_team()
        if configured:
            return configured
        lock = getattr(self, '_android_team_lock', None)
        if lock is None:
            return None
        scene = getattr(self, 'scene', None)
        if scene is None or scene.in_combat is not False:
            return lock  # 战斗中/状态未知: 绝不识别(用户要求)
        now = time.time()
        if now - getattr(self, '_android_team_recheck_at', 0) < ANDROID_TEAM_RECHECK_INTERVAL:
            return lock
        self._android_team_recheck_at = now
        self.log_debug('android team lock recheck')
        self.android_detect_team_identity()
        return getattr(self, '_android_team_lock', None)

    def android_build_chars_from_identity(self, identity, current_index):
        """按编队身份直接构建角色列表(不做画面识别), 返回是否成功。

        身份元组里允许 None 槽位(该槽保留旧角色对象), 但至少要能构建 2 个角色。
        """
        from src.char.CharFactory import build_char_by_canonical
        if not identity:
            return False
        old_chars = list(getattr(self, 'chars', None) or [None, None, None])
        built = []
        for i, canonical in enumerate(identity):
            built.append(build_char_by_canonical(self, canonical, i, safe_get(old_chars, i)))
        if len([c for c in built if c is not None]) < 2:
            return False
        self.chars = built
        return True

    def android_switch_key(self, index, exclude=()):
        """安卓端按编队槽位取实际切换键; PC/云仍用 index+1 的原有约定。

        MuMu 只有 1/2 两颗切换键, 分别绑在编队中两个非出战队友的按钮上。
        以配置的编队为准, 不做战斗中的画面识别(用户要求), 按实测规律推导:
        键 1 -> 编队靠后的非出战队友(实测出战 3 号位时键 1 切 2 号位),
        键 2 -> 编队靠前的。exclude 里的键是本轮切人已按过但没生效的,
        跳过后自动换另一颗键。任何路径都不会返回 3 —— 模拟器上没有这个键。
        """
        if not self.is_adb():
            return str(index + 1)
        team_size = self.android_team_size()
        current = getattr(self, '_android_current_index', 0)
        if not isinstance(current, int) or not 0 <= current < team_size:
            current = 0
        others = [i for i in range(team_size) if i != current]
        if index in others and len(others) <= len(ANDROID_SWITCH_KEYS):
            first = '1' if index == max(others) else '2'
            second = '2' if first == '1' else '1'
            for k in (first, second):
                if k not in exclude:
                    return k
            return first
        return str(index + 1)

    @property
    def mac_foreground(self):
        manager = getattr(getattr(self, 'executor', None), 'device_manager', None)
        return getattr(manager, 'macos_capture_area', None) == 'fullscreen'

    def in_team(self):
        # 安卓端(ADB/模拟器)队伍栏是圆形头像, 没有 PC 端的 1/2/3 数字徽章,
        # char_N_text 模板永远匹配不上(实测置信度仅 0.11~0.15), 会让
        # in_team_and_world() 恒为 False -> is_main() 恒为 False ->
        # ensure_main() 一直等到 600 秒超时, 表现为"卡住不动且没有日志"。
        # 安卓端改用与角色无关的 HUD 元素判定(小地图雷达黄色玩家箭头等)。
        # 手机投屏看着像 PC 窗口，但画面内容就是安卓客户端：没有 char_N_text。
        # 以前只有 is_adb() 走安卓 HUD 判定，投屏继续拿 PC 模板，结果永远
        # in_team=False —— 大招动画判定把它当成“动画开始”，每次按 R 都站 7 秒。
        if self.is_adb() or getattr(getattr(self, 'touch', None), 'is_phone_mirror', False):
            return self.in_team_android()

        options = {'horizontal_variance': 0.005} if getattr(self, 'mac_foreground', False) else {}
        c1 = self.find_one('char_1_text',
                           threshold=0.8, **options)
        c2 = self.find_one('char_2_text',
                           threshold=0.8, **options)
        c3 = self.find_one('char_3_text',
                           threshold=0.8, **options)
        arr = [c1, c2, c3]
        # logger.debug(f'in_team check {arr}')
        current = -1
        exist_count = 0
        for i in range(len(arr)):
            if arr[i] is None:
                if current == -1:
                    current = i
            else:
                exist_count += 1
        if exist_count == 2 or exist_count == 1:
            self.logged_in = True
            return True, current, exist_count + 1
        else:
            # 三个模板全落空时原先完全静默, 排查时看不到任何线索;
            # 这里把每个模板的实际置信度打出来。
            self.log_debug(f'in_team: no char_N_text matched (c1={c1}, c2={c2}, c3={c3})')
            return False, -1, exist_count + 1

    def in_team_android(self):
        """安卓端"在大世界且在队伍中"判定。

        安卓客户端右上角队伍栏是**圆形角色头像, 没有数字徽章**, PC 端的
        char_N_text 模板在这里永远匹配不上, 因此安卓端改用与角色无关的
        HUD 元素判断(详见 src/task/android_world.py):
          - 左上角小地图雷达里的黄色玩家箭头
          - 底部中央的共鸣者血条 / 大招能量球
          - 右侧队伍栏的白色血条

        返回值与 PC 端 in_team() 保持同构: (是否在队伍, 当前角色下标, 队伍人数)。
        """
        frame = self.executor.nullable_frame()
        if frame is None:
            self.log_debug('in_team(android): no frame available')
            return False, -1, 1

        in_world, reason = android_world.in_android_world(
            frame, phone_mirror=bool(getattr(getattr(self, 'touch', None),
                                             'is_phone_mirror', False)))
        if not in_world:
            if reason == 'black_frame':
                # MuMu 的 IPC 截图偶尔返回纯黑图, 此时任何模板匹配都不会命中,
                # 表现和"不在大世界"一样。这里必须明确区分, 否则排查方向会被带偏。
                self.log_warning(self.tr(
                    '安卓端截图全黑(MuMu 抓屏失败), 无法判定是否在大世界。'))
            else:
                self.log_debug(f'in_team(android): not in world ({reason})')
            return False, -1, 1

        self.logged_in = True
        # 以配置的编队为准, 不在战斗期间做画面 OCR 识别(用户要求):
        # 战斗中技能特效/伤害数字会干扰队伍栏徽章识别, 造成误判。
        # 队伍人数按编队(android_team_size), 当前角色用脚本维护的逻辑
        # 下标(切人时由 switch_next_char 推进)。
        team_size = self.android_team_size()
        current_index = getattr(self, '_android_current_index', 0)
        if not isinstance(current_index, int) or not 0 <= current_index < team_size:
            current_index = 0
        # 脚本维护的下标只是"我以为", 会漂移(切人失败/被 BOSS 打断/切人键没映射成功)。
        # 手机队伍栏一次只画 2 个头像, 消失的那个才是当前出战角色 —— 用画面反查一次,
        # 认准了就纠正下标, 免得拿错角色的连招轴打怪(表现: 只会切人不放技能)。
        # 队伍栏只读一次: 既用来纠正脚本下标, 也用来输出「识别到的当前角色」。
        try:
            state = self.android_team_state()
        except Exception as e:
            self.log_debug(f'手机投屏: 读队伍栏状态失败 {e}')
            state = {'current_index': None, 'reason': '读取异常'}
        detected = state.get('current_index')
        if detected is not None and detected != current_index:
            self.log_info(f'手机投屏: 队伍栏显示当前角色是 {self._android_char_label(self.android_configured_team()[detected])}, '
                          f'纠正脚本下标 {current_index} -> {detected}')
            current_index = detected
        self._android_current_index = current_index
        # 每帧都在 in_team 里读队伍栏, 顺手把「当前出战是谁」输出出来(变化才打),
        # 用户在战斗日志里就能直接看到识别结果, 不用去猜脚本以为他是谁。
        try:
            self.android_log_team_state(state, force=False, tag='手机投屏')
        except Exception:
            pass
        self.log_debug(
            f'in_team(android): in world ({reason}), team_size={team_size}, current={current_index}')
        return True, current_index, team_size

    def android_maybe_learn_team_bar(self, slots, frame, min_score=0.85, interval=120):
        """认对队伍栏时顺手把这两个头像学成模板, 下次认这三个人更稳。

        只在"已经能确定当前角色(可见两人互不重复且恰好缺一人)"时调用, 标签来自
        本局编队, 所以不会像全局识别那样把爱弥斯学成漂泊者; 同一分钟内只学一次。
        """
        now = time.time()
        if now - getattr(self, '_android_bar_learn_at', 0.0) < interval:
            return 0
        self._android_bar_learn_at = now
        try:
            return self.android_learn_visible_avatars(slots, frame, min_score=min_score)
        except Exception as e:
            self.log_debug(f'手机投屏: 学队伍栏头像失败 {e}')
            return 0

    def android_team_state(self, frame=None, allow_learn=True):
        """读一次队伍栏, 返回「当前出战 + 待命名单」的结构化结果。

        手游队伍栏只显示**待命**的队员(3 人队常态 2 个头像), 当前出战角色的头像
        被收起 —— 所以「配置编队里没出现在画面上的那个」就是当前角色。
        只有在槽位/头像都认得出、且恰好少一个人时才给 current_index, 认不准就是
        None 并在 reason 里写清为什么(调用方继续用脚本维护的下标, 不猜)。

        返回值:
          {'current_index': int|None, 'current_name': str|None,
           'current_label': str|None, 'visible': [{'name','label','score','slot'}],
           'configured': [...], 'reason': str}
        current_name 是规范化后的角色名(用于比较), current_label 是给人看的中文名。
        """
        state = {'current_index': None, 'current_name': None, 'current_label': None,
                 'visible': [], 'configured': self.android_configured_team() or [],
                 'reason': ''}
        configured = state['configured']
        if not configured:
            state['reason'] = '没配置编队'
            return state
        from src import android_team_avatars as ava
        try:
            _frame, slots = self.android_team_avatar_slots(frame, allowed=configured)
        except Exception as e:
            state['reason'] = f'读队伍栏失败 {e}'
            return state
        if not slots:
            state['reason'] = '队伍栏不可见(遮挡/动画中)'
            return state
        norm_cfg = [ava.norm_char_name(name) for name in configured]
        for slot in slots:
            name = ava.norm_char_name(slot.get('name'))
            score = round(float(slot.get('score') or 0), 2)
            # 认不出的槽位也留在列表里: 校准界面要把"这个框里的人我没认出来"
            # 直接画在画面上, 比只给一句"识别失败"好排查。
            state['visible'].append({'name': name or None, 'score': score,
                                     'slot': slot,
                                     'label': self._android_char_label(name) if name else None})
        strong = [item['name'] for item in state['visible'] if item['score'] >= 0.52]
        if not strong:
            state['reason'] = '头像都认不出(模板/校准待修)'
            return state
        if len(set(strong)) != len(strong):
            state['reason'] = '有两个槽位认成同一个人(识别串位)'
            return state
        if len(strong) != len(norm_cfg) - 1:
            state['reason'] = (f'可见 {len(strong)} 人, 编队 {len(norm_cfg)} 人, '
                               '凑不出唯一缺位(可能编队填错或有角色不显示)')
            return state
        missing = [i for i, name in enumerate(norm_cfg) if name not in strong]
        if len(missing) != 1:
            state['reason'] = '缺位不唯一'
            return state
        index = missing[0]
        state['current_index'] = index
        state['current_name'] = norm_cfg[index]
        state['current_label'] = self._android_char_label(configured[index])
        state['reason'] = 'ok'
        if allow_learn:
            # 这次认对了: 把看得见的两个头像按编队标签学下来, 越用越准。
            self.android_maybe_learn_team_bar(slots, _frame)
        return state

    def _android_char_label(self, canonical):
        """规范化角色名 -> 界面中文名; 转换失败就原样返回, 绝不抛异常。"""
        try:
            from src.char.CharFactory import canonical_display_name
            label = canonical_display_name(canonical)
            if label:
                return str(label)
        except Exception:
            pass
        text = str(canonical or '')
        for prefix in ('Labels.char_', 'char_'):
            if text.startswith(prefix):
                return text[len(prefix):]
        return text

    def android_current_char_name(self):
        """当前出战角色的中文名, 认不出返回 None(只要一个名字时用它)。"""
        return self.android_team_state(allow_learn=False).get('current_label')

    def android_describe_team_state(self, state=None):
        """把 android_team_state 的结果写成一行给用户看的文字。"""
        state = state or self.android_team_state(allow_learn=False)
        current = state.get('current_label')
        head = f'当前出战 {current}' if current else f'当前出战未识别({state.get("reason")})'
        standby = [f'{item["label"]}({item["score"]:.2f})'
                   for item in state.get('visible') or [] if item.get('label')]
        if standby:
            return head + ' | 待命 ' + ', '.join(standby)
        return head

    def android_log_team_state(self, state=None, force=False, tag='投屏'):
        """输出「识别到的当前角色」; 只在状态变化时打, 免得刷屏。

        用户要的是"输出里能看到现在识别到的是谁", 所以这条走 log_info,
        不是 debug —— 默认日志级别下必须看得见。
        """
        state = state or self.android_team_state(allow_learn=False)
        signature = (state.get('current_index'), tuple(
            (item.get('name'), item.get('score')) for item in state.get('visible') or []))
        if not force and signature == getattr(self, '_android_team_state_sig', None):
            return state
        self._android_team_state_sig = signature
        if state.get('current_index') is None:
            self.log_info(f'{tag}: 队伍栏未识别出当前角色 ({state.get("reason")})')
        else:
            self.log_info(f'{tag}: {self.android_describe_team_state(state)}')
        return state

    def android_confirm_switch(self, expected_index, timeout=1.8, interval=0.3,
                               disagree_limit=2):
        """点头像切人之后**再识别一次**确认到底切没切过去。

        为什么必须确认: 投屏画面里"点出去了"不等于"游戏收到了", 触点没命中、
        技能动画顶掉、按钮被特效盖住都会静默失败; 脚本只要自己把下标改成目标
        角色, 后面就会用错角色的连招轴打怪(表现: 站桩、乱按、不放技能)。

        为什么不能"点完立刻反查": 切人动画期间队伍栏还没刷新, 立刻读会读到旧
        角色 —— 这就是历史版本把校验整个删掉的原因, 结果从"误判失败"变成
        "永远报成功"。折中办法是给一个时间窗轮询:
          认到目标      -> True  (切人成功)
          连续两次认成别人 -> False (确实没切过去, 调用方重试)
          窗内一直读不到 -> None  (动画/遮挡中, 不下结论, 交给后续 in_team 复核)
        """
        if not isinstance(expected_index, int):
            return None
        deadline = time.time() + max(0.0, float(timeout))
        disagree = 0
        reads = 0
        while True:
            reads += 1
            state = self.android_team_state(allow_learn=False)
            index = state.get('current_index')
            if index == expected_index:
                self._android_team_state_sig = None
                self.android_log_team_state(state, force=True)
                return True
            if index is not None:
                disagree += 1
                if disagree >= disagree_limit:
                    self.log_debug(f'投屏: 切人复核失败, 队伍栏显示 '
                                   f'{state.get("current_label")} 而不是目标')
                    return False
            if time.time() >= deadline:
                self.log_debug(f'投屏: 切人复核超时({reads} 次读取, 队伍栏未给出结论)')
                return None
            self.sleep(interval)
            try:
                self.next_frame()
            except Exception:
                pass

    def android_current_char_from_team_bar(self):
        """从队伍栏反推当前出战角色, 返回配置编队里的下标; 认不准返回 None。"""
        return self.android_team_state().get('current_index')

    # ---- 全角色头像采集 (轮编队) -----------------------------------------
    def android_harvest_session(self, refresh=False):
        """拿采集会话(计划 + 进度 + 模板库), 第一次调用时排计划, 之后复用。

        计划按"角色表"排: 一批 3 人, 每批 3 步, 每步让不同的人出战, 这样队伍栏
        上露出来的正好是另外两个 —— 手游只画待命头像, 所以必须这么轮着来。
        """
        from src import android_avatar_harvest as harvest
        session = getattr(self, '_android_harvest_session', None)
        if session is not None and not refresh:
            return session
        roster = harvest.roster(self)
        session = harvest.HarvestSession(
            harvest.plan_batches(roster),
            progress=harvest.HarvestProgress(),
            store=self.android_avatar_store(),
            target_shots=harvest.TARGET_SHOTS,
            labeler=self._android_char_label)
        session.roster = roster
        self._android_harvest_session = session
        self.log_info(f'手机投屏: 采集计划已生成, {len(roster)} 个角色 / '
                      f'{len(session.batches)} 批编队, {session.coverage_text()}')
        return session

    def android_harvest_status(self):
        """一行中文: 下一步该让谁出战、采谁、采到哪了。"""
        session = self.android_harvest_session()
        return f'{session.describe_step()} · {session.coverage_text()}'

    def android_harvest_capture(self, frame=None, step=None):
        """采当前这一帧: 标签来自计划(编队是我们自己排的), 识别只做核对。

        返回 (入库张数, 说明); 编队没照计划设(槽位数不对/认出来是别人)时返回
        (0, 原因) 并跳过这一步, 绝不把错标签写进库。
        """
        from src import android_avatar_harvest as harvest
        from src import android_team_avatars as ava
        session = self.android_harvest_session()
        if frame is None:
            frame = self.executor.nullable_frame()
        if frame is None:
            return 0, '没有画面'
        try:
            slots = ava.read_team(frame, self.android_avatar_store(),
                                  self.android_pc_face_bank(),
                                  official=self.android_official_avatar_bank())
        except Exception as e:
            return 0, f'读队伍栏失败 {e}'
        saved, reason = session.capture(frame, slots, step)
        if saved:
            self.log_info(f'手机投屏: 头像采集 {reason} ({session.coverage_text()})')
        else:
            self.log_debug(f'手机投屏: 这一步没采到 {reason}')
        return saved, reason

    def android_harvest_plan_text(self):
        """完整计划(中文), 给校准界面/日志直接看。"""
        from src import android_avatar_harvest as harvest
        session = self.android_harvest_session()
        return harvest.describe_plan(session.batches, session.progress,
                                     labeler=self._android_char_label)

        # Function to check if a component forms a ring

    def android_switch_by_avatar(self, index, min_score=0.35):
        """手机投屏切人: 点目标角色在队伍栏上的实时头像, 点出去返回 True。

        手游队伍栏只画**待命**的两个头像, 位置随出战角色变化: 键位表里把
        1/2/3 校准在固定屏幕点上, 换人之后同一个键会指到别的角色身上
        (实测键位 1 与 3 落在同一个头像), 照键硬切必然切错人 —— 脚本随后
        用错角色的连招轴打怪, 表现就是"完全不按预设编队打、纯粹乱打"。
        这里改成实时识别: 血条定位队伍栏 -> 头像模板认出目标角色 -> 点它
        自己的头像, 不依赖任何固定坐标。认不出来就返回 False, 由调用方
        退回原来的键位路径。
        """
        if not getattr(getattr(self, 'touch', None), 'is_phone_mirror', False):
            return False
        configured = self.android_configured_team()
        if not configured or not isinstance(index, int) or not 0 <= index < len(configured):
            return False
        from src import android_team_avatars as ava
        frame, slots = self.android_team_avatar_slots(allowed=configured)
        if frame is None or not slots:
            return False
        target = ava.norm_char_name(configured[index])
        if not target:
            return False
        visible = [(ava.norm_char_name(slot.get('name')), round(float(slot.get('score') or 0), 2))
                   for slot in slots]
        candidates = []
        for slot in slots:
            name = ava.norm_char_name(slot.get('name'))
            score = float(slot.get('score') or 0)
            if name == target and score >= min_score:
                candidates.append((score, slot))
        if not candidates:
            self.log_info(
                f'投屏: 队伍栏没认出待切角色 {target} (可见 {visible})，退回键位切人')
            return False
        candidates.sort(key=lambda item: item[0], reverse=True)
        score, slot = candidates[0]
        x, y, w, h = ava.template_rect(slot['bar'], frame.shape)
        cx, cy = x + w / 2.0, y + h / 2.0
        try:
            self.click(cx, cy, name='switch avatar')
        except Exception as e:
            self.log_info(f'投屏点头像切人失败({target}): {e}')
            return False
        # 名字匹配就是权威结果——但它只证明"点在了目标头像上", 不证明"游戏切过去了"。
        # 切人动画期间队伍栏还没刷新, 立刻反查会拿到旧角色(历史上就是因为这个
        # 误判把校验整个删掉, 结果变成永远报成功)。现在把校验放到
        # android_confirm_switch 里做时间窗轮询: 点到 -> 等动画 -> 再识别 -> 才下结论。
        self.log_info(f'投屏: 点队伍栏头像切人 {target} @ ({cx:.0f}, {cy:.0f}) 分数 {score:.2f} 可见 {visible}')
        return True

    def find_monthly_card(self):
        # Mail screens can match this template at scores up to 0.72 (issue #1890).
        return self.find_one('monthly_card', threshold=0.75, horizontal_variance=0.05, vertical_variance=0.05)

    def handle_monthly_card(self):
        # MONTHLY CARD FALSE POSITIVE GUARD: 月卡弹窗只会在两个时机出现 —— 登录阶段
        # (logged_in=False) 和每日月卡时间窗口 (should_check_monthly_card()=True)。
        # 任务中途(已登录、非月卡时间)被 is_main 调用时, 全屏低阈值模板会把邮箱奖励
        # 等圆形图标误判成月卡, 点击后 is_main 提前 return 使 back() 不执行、邮箱关不掉,
        # ensure_main 超时抛异常 -> 错误恢复反复重启(死循环)。此时直接跳过检测。
        if getattr(self, 'logged_in', True) and not self.should_check_monthly_card():
            return False
        # 登录阶段的场景误报(角色/场景酷似弹窗模板)会让 is_main 一直 return False
        # 而永远走不到 back()/菜单键, 卡死在 "wait main esc=True"。连续 3 次
        # "检测到月卡却没回到大世界" 就认定误报, 本次运行跳过检测, 让 is_main 继续走 esc。
        if getattr(self, '_monthly_card_claim_failed', 0) >= 3:
            return False
        monthly_card = self.find_monthly_card()
        entered = False
        # self.screenshot('monthly_card1')
        if monthly_card is not None:
            # self.screenshot('monthly_card1')
            self.log_info(self.tr('monthly_card found click'))
            self.click_relative(0.50, 0.89)
            self.sleep(2)
            # self.screenshot('monthly_card2')
            self.click_relative(0.50, 0.89)
            self.sleep(2)
            entered = self.wait_until(self.in_team_and_world, time_out=10,
                            post_action=lambda: self.click_relative(0.50, 0.89, after_sleep=1))
            # self.screenshot('monthly_card3')
            # 只有确认领完月卡回到大世界才把检查推到明天; 否则视为误判, 保留检查以便真正领取。
            if entered:
                self.set_check_monthly_card(next_day=True)
                self._monthly_card_claim_failed = 0
            else:
                self._monthly_card_claim_failed = getattr(self, '_monthly_card_claim_failed', 0) + 1
                if self._monthly_card_claim_failed >= 3:
                    self.log_info(self.tr('monthly_card detected but claim failed repeatedly, skip this run'))
        # 返回值改为"确实领完回到大世界": 仅检测到模板(可能是误报)不再让 is_main 短路,
        # 这样 is_main 会继续走 esc/back, 不会卡在 wait main。
        return monthly_card is not None and entered

    @property
    def game_lang(self):
        if getattr(self, 'mac_foreground', False):
            return getattr(self.executor, 'verified_game_language', 'unknown_lang')
        if '鸣潮' in self.hwnd_title or self.is_browser():
            return 'zh_CN'
        elif 'Wuthering' in self.hwnd_title:
            return 'en_US'
        elif '鳴潮' in self.hwnd_title:
            return 'zh_TW'
        return 'unknown_lang'

    def redeem_codes_once(self, claim_mail=False):
        """Redeem the hard-coded livestream codes once per account (UID) while they are valid."""
        from src.task.redeem_codes import codes_active
        if not codes_active():
            return False
        from src.task.RedeemCodeTask import RedeemCodeTask
        redeem_task = self.get_task_by_class(RedeemCodeTask)
        return redeem_task.redeem_if_needed(claim_mail) if redeem_task else False

    def claim_mail(self, only_if_new=False):
        self.info_set('current task', 'claim mail')
        if self.is_adb():
            # 手机端邮件入口的位置与 PC 完全不同, 下面两个固定点是 PC 布局;
            # 在投屏画面上点下去会落到别的按钮, 之后 ensure_main 回不来,
            # 整条每日任务报"请在大世界并在队伍中开始"。没有邮件图标模板时
            # 宁可跳过, 也不能盲点破坏后续任务。
            if self.in_team_and_world():
                self.log_info('安卓/投屏端跳过邮件领取: 无可用邮件图标模板, '
                              '避免 PC 固定坐标误点导致每日任务中断')
                return
            self.ensure_main(time_out=10)
            return
        self.back(after_sleep=1.5)
        # The new terminal added a clock in the old mail slot. The envelope
        # has a solid white base, while the clock is hollow.
        for x in (0.573, 0.64):
            base = self.box_of_screen(x - 0.01, 0.962, x + 0.01, 0.972)
            if self.calculate_color_percentage(f_white_color, base) < 0.65:
                continue
            # Claim All remains enabled even with no attachments left.
            badge = self.box_of_screen(x + 0.011, 0.93, x + 0.02, 0.945)
            if only_if_new and self.calculate_color_percentage(NOTIFICATION_RED, badge) < 0.12:
                break
            self.click(x, 0.958, after_sleep=1.2)
            # The adjacent button deletes read mail. Require the exact label
            # and a lit button before claiming any attachments.
            buttons = self.ocr(0.03, 0.87, 0.21, 0.96, log=False, match=re.compile(
                r'^(全部[领領]取|一[键鍵][领領]取|Claim\s*All|Collect\s*All|一括受取|すべて受け取る|'
                r'모두\s*받기|Reclamar todo)$', re.I))
            if len(buttons) == 1 and self.calculate_color_percentage(
                    f_white_color, self.box_of_screen(0.07, 0.91, 0.086, 0.925)) > 0.6:
                self.click(buttons[0], after_sleep=1.5)
            break
        self.ensure_main(time_out=20)

    def open_esc_menu(self):
        if getattr(getattr(self, 'touch', None), 'is_touch', False):
            # 安卓端返回/打开菜单是同一个按钮(KEYCODE_BACK); PC 的 Alt+点击在触屏上无效。
            self.touch.open_menu(after_sleep=0.5)
            return
        self.send_key_down('alt')
        self.sleep(0.05)
        self.click_relative(0.95, 0.04)
        self.send_key_up('alt')
        self.sleep(0.5)

    def find_book_sub_tab(self, name):
        """触屏端在书页面板里按模板定位子分类图标(如「无音区」)。

        PC 端 open_boss_book 点写死的 (0.24, 0.73), 但手机投屏是移动端布局,
        这个点会偏到别处 —— 2026-12-02 实测点完 wuyin 立刻 can't find
        boss_proceed, 每天的无音区体力任务整条中断。项目里本来就有
        book_wuyin 模板却从没接上, 这里补上: 先 NCC, 再用笔画 IoU 兜底
        (PC 模板在移动端 NCC 常常命中空白, 笔画 IoU 对缩放/明暗不敏感)。

        认不出来返回 None, 让调用方回退固定坐标 —— 宁可维持老行为, 不猜位置。
        """
        feature = ANDROID_BOOK_SUB_TAB_FEATURES.get(name)
        if not feature:
            return None
        box = self.box_of_screen(*ANDROID_BOOK_SUB_TAB_BOX)
        hit = self.find_one(feature, box=box,
                            threshold=ANDROID_BOOK_SUB_TAB_THRESHOLD)
        if hit is not None:
            return hit
        # 笔画 IoU 兜底: 复用左列类别图标那套掩码配对, 但范围用子分类面板。
        frame = self.executor.nullable_frame()
        template = self.get_feature_template(feature)
        if frame is None or template is None:
            return None
        try:
            h, w = frame.shape[:2]
            x0 = int(w * ANDROID_BOOK_SUB_TAB_BOX[0])
            y0 = int(h * ANDROID_BOOK_SUB_TAB_BOX[1])
            x1 = int(w * ANDROID_BOOK_SUB_TAB_BOX[2])
            y1 = int(h * ANDROID_BOOK_SUB_TAB_BOX[3])
            screen_bin = android_book.stroke_mask(frame)[y0:y1, x0:x1]
            variants = android_book._template_variants(template)
            best = None
            for tpl in variants:
                found = android_book._best_match(screen_bin, tpl)
                if found and (best is None or found[0] > best[0]):
                    best = found
            if best is None or best[0] < android_book.FALLBACK_IOU:
                return None
            score, loc, th, tw = best
            self.log_debug(f'find_book_sub_tab: {name} 笔画IoU={score:.3f}')
            return Box(x=x0 + loc[0], y=y0 + loc[1], width=tw, height=th,
                       confidence=score, name=feature)
        except Exception as e:
            self.log_debug(f'find_book_sub_tab failed: {e}')
            return None

    def scroll_book_category_into_view(self, labels, rounds=2):
        """移动端索拉指南左列放不下时向上滑动, 直到认出让要点的类别。

        左列从「培养目标」一路排到「梦魇拔除」, 手机横屏一屏只露 7 行,
        最后一项默认在可视区下方(面板底边外面)。不滑动就认不到, 老代码会
        掉到 PC 写死坐标, 在移动端点到相邻的「残象聚落」。
        滑到底之后如果 OCR 还是认不出这行小字(手机上又小又暗), 就把左列
        最下面那一块当目标 —— 滑动到底时它就是最后一格。
        """
        for i in range(rounds):
            if not self.swipe_relative(0.18, 0.88, 0.18, 0.50, 0.4, settle_time=0.8):
                break
            box = self.wait_until(lambda: self.find_book_text(labels),
                                  time_out=2, settle_time=0.4)
            if box is not None:
                self.log_info(self.tr('投屏：左列滑动 {index} 次后认出分类 {labels} {box}').format(
                    index=i + 1, labels=labels, box=box))
                return box
        box = self.find_last_book_category_box()
        if box is not None:
            self.log_info(self.tr('投屏：左列滑到底, 按最后一格 {labels} {box}').format(
                labels=labels, box=box))
        return box

    def find_last_book_category_box(self):
        """返回索拉指南左列最下面那一个文字块(滑到底=最后一格「梦魇拔除」)。"""
        try:
            boxes = self.ocr(*BOOK_LAST_CATEGORY_SEARCH_BOX) or []
        except Exception as e:
            self.log_debug(f'find_last_book_category_box failed: {e}')
            return None
        if not boxes:
            return None
        return max(boxes, key=lambda b: b.y)

    def _touch_click_box(self, box, after_sleep=1.2):
        """按 OCR 框点一下, 并把纵向偏置补回来。

        云窗口抓帧比真实画面高一点(浏览器标题栏), OCR 框换算出的触点整体
        偏低约 0.06 个画面高: 实测 2026-12-27 云鸣潮, 「产出梦魇声骸」框
        算出 CSS y≈497, 而这一行实际在 ≈464; 「直接挑战」框算出 471, 实际
        在 439。直接点框中心只会让那一行高亮/点空, 所以统一上抬一档。
        """
        cx = box.x + box.width / 2.0
        cy = box.y + box.height / 2.0
        try:
            cy -= float(self.height_of_screen(BOOK_TOUCH_Y_BIAS))
        except Exception as e:  # noqa: BLE001
            self.log_debug(f'点 OCR 框取画面高度失败: {e}')
        self.click(cx, cy, after_sleep=after_sleep)
        return cx, cy

    def _click_mengyan_category(self, box, attempts=5):
        """点左列最后一格「梦魇拔除」, 没换页就重新识别、再点。

        手机投屏下两个坑叠在一起:
        1. 抓帧含云窗口标题栏, OCR 框换算出的触点整体偏低(见 _touch_click_box);
        2. 刚滑完左列还有滚动惯性, 第一下点按常常只够"停住列表", 不真的切页。
        所以每轮都重新 OCR 左列最后一格拿最新位置, 再点一次; 以右侧列表
        有没有真的换成「梦魇」为准收敛, 不靠一次标定就点准。
        """
        for attempt in range(attempts):
            if attempt:
                self.log_info(self.tr('投屏：重新识别后再点梦魇分类') + f' ({attempt + 1}/{attempts})')
                latest = self.find_last_book_category_box()
                if latest is not None:
                    box = latest
                self.sleep(0.5)
            self._touch_click_box(box, after_sleep=1.5)
            ready = self.wait_until(
                lambda: self.find_book_text(BOOK_SUB_TAB_TEXTS['mengyan'], box=BOOK_LIST_SEARCH_BOX),
                time_out=5, settle_time=0.5)
            if ready is not None:
                return True
        self.log_warning(self.tr('投屏：梦魔列表没刷出来, 仍继续尝试'))
        return False

    def open_boss_book(self, name, after_sleep=2):
        self.log_info(self.tr('open_boss_book {name}').format(name=name))
        self.sleep(0.4)
        # 触屏(手机投屏/MuMu)先按模板定位子分类图标, 认出来就点图标;
        # 认不出来再走 PC 写死坐标(老行为)。PC/云游戏完全不变。
        if getattr(getattr(self, 'touch', None), 'is_touch', False):
            # 移动端书页分类是文字行, 直接 OCR 认「讨伐强敌 / 无音清剿 / 战歌重奏…」
            labels = BOOK_SUB_TAB_TEXTS.get(name)
            if labels:
                box = self.wait_until(lambda: self.find_book_text(labels),
                                      time_out=3, settle_time=0.5)
                if box is None and name == 'mengyan':
                    # 移动端左列一屏放不下全部类别:「梦魇拔除」排在「残象聚落」
                    # 下面, 不先滑一下根本露不出来(2026-12-27 云鸣潮实测),
                    # 于是 OCR 认不到、旧兜底坐标点到「残象聚落」去了。
                    box = self.scroll_book_category_into_view(labels)
                if box is not None:
                    self.log_info(self.tr('投屏：OCR 点击分类 {name} {box}').format(
                        name=name, box=box))
                    if name == 'mengyan':
                        self._click_mengyan_category(box)
                        return
                    self.click_box(box, after_sleep=after_sleep)
                    return
                self.log_info(self.tr('投屏：OCR 没认出分类 {name}, 继续用模板/V 坐标兜底').format(name=name))
            sub_tab = self.find_book_sub_tab(name)
            if sub_tab is not None:
                self.log_info(self.tr('found book sub tab {name} by template').format(name=name))
                self.click_box(sub_tab, after_sleep=after_sleep)
                return
        x = 0.24
        if name == 'ningsu':
            y = 0.4
        elif name == 'moni':
            y = 0.3
        elif name == 'qiangdi':
            y = 0.49
        elif name == 'wuyin':
            y = 0.73
        elif name == 'zhange':
            y = 0.61
        elif name == 'canxiang':
            y = 0.83
        elif name == 'mengyan':
            self.click_relative(0.356, 0.882, after_sleep=after_sleep)
            y = 0.86
        else:
            raise Exception(self.tr('unknown_lang {name}').format(name=name))
        self.click_relative(x, y, after_sleep=after_sleep, name=name)

    def openF2Book(self, feature="gray_book_all_monsters", *, select_tab=True):
        """打开索拉指南。select_tab=False 时只打开书、不点 boss 页签（官方 v3.8.32 加固）。

        复活回血场景里队伍 HUD / 复活道具弹窗也会命中 gray_book_boss 页签，
        传 select_tab=False 让调用方先确认大世界再自行点页签，避免误点。
        """
        if hasattr(self, 'reset_to_false'):
            self.reset_to_false('opening book')
        self.ensure_main()
        if getattr(getattr(self, 'touch', None), 'is_touch', False):
            # 手机投屏若校准过 F2 触点, 走用户指定的位置; 否则/其它安卓端
            # 一律点右上角"索拉指南"图标(方框书本)。绝不能无条件回落到
            # send_key('f2') —— MuMu 发 F2 什么也不会发生, 只会白等超时。
            self.log_info(self.tr('click guidebook icon (touch) to open the book'))
            if not self.open_touch_book():
                # 别把"书没打开"伪装成"找不到 boss 列表": 这两件事的修法完全不同
                # (前者去校准 F2 触点, 后者是识别问题)。仍然往下走一次, 万一只是
                # 判定太严、画面其实已经开出来了。
                self.log_warning(self.tr('未能确认索拉指南已打开, 仍尝试读取列表'))
        else:
            book_key = self.key_config.get('Guidebook Key', self.key_config.get('索拉指南', 'f2'))
            self.log_info(self.tr('click {book_key} to open the book').format(book_key=book_key))
            if self.in_team_and_world():
                self.send_key(book_key, after_sleep=4)
                self.log_info(self.tr('send {book_key} key to open').format(book_key=book_key))
            if self.in_team_and_world():
                self.log_info(self.tr('send f2 key mouse key to open the book'))
                self.send_key_down('alt')
                self.sleep(0.05)
                self.click_relative(0.77, 0.05)
                self.sleep(0.02)
                self.send_key_up('alt')
                self.sleep(4)
        # 触屏端打开面板比 PC 慢(投屏还多一层编码延迟), 3 秒常常不够:
        # 书已经开了、图标还没画全, 就判成"找不到列表"直接中断整条每日任务。
        gray_book_boss = self.wait_book(
            feature, time_out=6 if getattr(getattr(self, 'touch', None), 'is_touch', False) else 3)
        if not gray_book_boss:
            self.log_error(self.tr("can't find gray_book_boss, make sure f2 is the hotkey for book"), notify=True)
            raise Exception(self.tr("can't find gray_book_boss, make sure f2 is the hotkey for book"))
        self.sleep(2)
        if select_tab:
            self.click_box(gray_book_boss, after_sleep=1.5)
        return gray_book_boss

    def open_touch_book(self, time_out=20):
        """安卓端打开索拉指南: 点右上角图标栏里的方框书本图标(取代 PC 的 F2 键)。

        移动端打开指南书要 1~3 秒, 点完立刻判断常常会误判成"没打开", 于是脚本
        会反复点那个图标(点一下关掉、再点一下打开), 书的状态来回翻, 后面所有
        点击都落在错误的位置。所以这里改成: 先看是不是已经开着, 没开才点;
        点完给几秒钟等它开出来。

        点完会确认左列是否出现竖排类别图标; 没出现就再点一次 ——
        书本来就开着时再点图标反而会把它关掉, 所以必须靠确认决定要不要补点。
        """
        deadline = time.time() + time_out
        # 投屏下 F2 可以校准成任意自定义触点(不同手机/布局位置不一样);
        # 没校准仍是右上角图标。MuMu 不读这张表, 行为完全不变。
        mapped_f2 = self.touch.mapped_key('f2') if hasattr(self, 'touch') else None
        while True:
            if self.touch_book_opened():
                self.log_debug('touch book opened')
                return True
            if mapped_f2:
                self.send_key('f2', after_sleep=1)
            elif not self.phone_ui_icon_click('f2', after_sleep=1):
                # 图形识别不到(画面还没加载完/图标被挡)才退回旧的固定触点。
                self.click_relative(*TOUCH_BOOK_CLICK, after_sleep=1)
            if self.wait_until(self.touch_book_opened, time_out=4, settle_time=0.5,
                               raise_if_not_found=False):
                self.log_debug('touch book opened')
                return True
            if time.time() >= deadline:
                self.log_warning(self.tr('安卓端未能打开索拉指南(右上角图标点击无响应)'))
                return False
            self.sleep(1)

    def touch_book_opened(self):
        """安卓端索拉指南是否已打开(左列是否出现竖排类别图标)。"""
        frame = self.executor.nullable_frame()
        if frame is None:
            return False
        try:
            return android_book.is_book_opened(frame, templates=self.android_book_templates())
        except Exception as e:
            self.log_debug(f'touch_book_opened failed: {e}')
            return False

    def android_book_templates(self):
        """安卓索拉指南左列的类别图标模板(PC 模板, 用于笔画 IoU 配对)。"""
        templates = []
        for feature in ANDROID_BOOK_TAB_FEATURES:
            template = self.get_feature_template(feature)
            if template is not None:
                templates.append(template)
        return templates

    def phone_ui_icon_box(self, label):
        """按形状指纹在画面里找固定 UI 图标, 返回帧像素框 (x, y, w, h)。

        找不到返回 None。手游 HUD 的图标和 PC 是同一套线稿, ``assets/phone_ui/<label>.png``
        存了这些图标; 投屏/触屏端优先用它定位, 不再依赖某个分辨率下的固定比例坐标。
        """
        touch = getattr(self, 'touch', None)
        if not getattr(touch, 'is_phone_mirror', False):
            return None
        try:
            from src import phone_mirror_button_detect as detect
            frame = self.executor.nullable_frame()
            if frame is None:
                return None
            hit = detect.detect_ui_icons(frame).get(label)
            if not hit:
                return None
            height, width = frame.shape[:2]
            self._phone_icon_frame_size = (width, height)
            self.log_debug(f'phone icon {label} -> box {hit.get("box")} score {hit.get("score")}')
            return tuple(hit['box'])
        except Exception as error:
            self.log_debug(f'phone icon {label} failed: {error}')
            return None

    def phone_ui_icon(self, label):
        """返回图标的归一化中心 (x, y); 找不到返回 None。"""
        box = self.phone_ui_icon_box(label)
        if box is None:
            return None
        width, height = getattr(self, '_phone_icon_frame_size', None) or (0, 0)
        if not width or not height:
            return None
        return ((box[0] + box[2] / 2.0) / width, (box[1] + box[3] / 2.0) / height)

    def phone_ui_icon_click(self, label, after_sleep=1.0):
        """点识别到的图标中心; 识别不到返回 False(交给调用方兜底)。

        必须用 ``click(x, y)`` 的帧像素路径, 不能走 ``click_relative``:
        投屏交互层的 click_relative 会再叠加键位表里的校准偏移(offset),
        那个偏移是给"校准出来的固定触点"补偿画面裁切的; 对实时识别出来的
        坐标再叠一次就会整体偏到右边一个图标(实测 battle_pass 点到相邻的
        角色页), 而 click() 走的是 OCR 框同一条换算, 实测分毫不差。
        """
        box = self.phone_ui_icon_box(label)
        if box is None:
            return False
        x = box[0] + box[2] / 2.0
        y = box[1] + box[3] / 2.0
        self.log_info(self.tr('投屏：图标点击 {label}').format(label=label))
        self.click(x, y, after_sleep=after_sleep)
        return True

    def find_book_text(self, texts, log=False, box=BOOK_TEXT_SEARCH_BOX):
        """在指定区域里 OCR 认一组文字, 返回命中的第一个框。"""
        if not texts:
            return None
        try:
            boxes = self.ocr(*box, match=list(texts), log=log) or []
        except Exception as e:
            self.log_debug(f'find_book_text({texts}) failed: {e}')
            return None
        if not boxes:
            return None
        boxes = sorted(boxes, key=lambda b: b.y)
        self.log_debug(f'find_book_text {texts} -> {boxes[0]}')
        return boxes[0]

    def ocr_contains(self, texts, box=TEAM_SCREEN_SEARCH_BOX):
        """OCR 认画面里有没有这几个词之一(投屏端替代模板判断)。"""
        try:
            return bool(self.ocr(*box, match=list(texts)) or [])
        except Exception as e:
            self.log_debug(f'ocr_contains({texts}) failed: {e}')
            return False

    def find_book_proceed_texts(self):
        """OCR 认列表行尾的「直接挑战 / 前往挑战」按钮, 按从上到下排序。"""
        try:
            boxes = self.ocr(*BOOK_PROCEED_SEARCH_BOX, match=list(BOOK_PROCEED_TEXTS),
                             log=self.debug) or []
        except Exception as e:
            self.log_debug(f'find_book_proceed_texts failed: {e}')
            return []
        return sorted(boxes, key=lambda b: b.y)

    def find_android_book_tab(self, feature='gray_book_quest'):
        """在安卓索拉指南左列里定位指定类别图标。

        安卓端的索拉指南是移动端布局, 类别图标与 PC 模板尺寸/位置都不同,
        直接用 PC 模板做 NCC 会命中背景空白(见 src/task/android_book.py),
        因此改用笔画掩码 + 多尺度 IoU 配对。
        """
        frame = self.executor.nullable_frame()
        if frame is None:
            self.log_debug('find_android_book_tab: no frame available')
            return None
        template = self.get_feature_template(feature)
        if template is None:
            self.log_debug(f'find_android_book_tab: template {feature} not found')
            return None
        hit = android_book.find_book_tab(frame, template)
        if hit is None:
            self.log_debug(f'find_android_book_tab: {feature} not matched in the left column')
            return None
        x, y, width, height, score = hit
        # 低置信匹配必须核对纵向位置: 实测 quest(IoU=0.44)曾命中 y=717,
        # 落在 weekly/all_monsters 那几行上, 点进去是错的类别, 之后的领取
        # 坐标全错。正确图标的预期 y 是固定的, 偏出半个行距就当没找到。
        expected = ANDROID_BOOK_TAB_Y_RATIOS.get(feature)
        if expected is not None:
            ratio = y / max(1, frame.shape[0])
            if abs(ratio - expected) > ANDROID_BOOK_TAB_Y_TOLERANCE:
                self.log_debug(
                    f'find_android_book_tab: {feature} rejected @ y={y} '
                    f'(ratio={ratio:.3f}, expected={expected:.3f}, iou={score:.3f})')
                return None
        self.log_debug(f'find_android_book_tab: {feature} @ ({x},{y}) iou={score:.3f}')
        return Box(x=x - width // 2, y=y - height // 2, width=width, height=height,
                   confidence=score, name=feature)

    def get_feature_template(self, feature):
        """取某个模板的原始图片(BGR), 拿不到返回 None。"""
        feature_set = getattr(self.executor, 'feature_set', None)
        if feature_set is None or not feature:
            return None
        try:
            feature_set.ensure_feature(feature)
            item = feature_set.feature_dict.get(feature)
        except Exception as e:
            self.log_debug(f'get_feature_template({feature}) failed: {e}')
            return None
        if item is None:
            return None
        return getattr(item, 'mat', None)

    def open_activity(self, after_sleep=4):
        """打开活动面板(PC 端为 F1 键)。

        安卓触屏端没有 F1, 改为点右上角图标栏里索拉指南图标左边的"活动"图标。
        """
        if self.touch.open_activity(after_sleep=after_sleep):
            self.log_info(self.tr('click activity icon (touch) to open the event panel'))
            return True
        activity_key = self.key_config.get('Activity Key', self.key_config.get('活动', 'f1'))
        self.log_info(self.tr('click {activity_key} to open the event panel').format(activity_key=activity_key))
        self.send_key(activity_key, after_sleep=after_sleep)
        return False

    def click_traval_button(self):
        for feature_name in ['fast_travel_custom', 'gray_teleport', 'remove_custom']:
            if self.find_one(feature_name, threshold=0.7):
                self.sleep(0.5)
                feature = self.find_one(feature_name, threshold=0.7)
                if not feature:
                    continue
                self.click(feature, after_sleep=1)
                if feature.name == 'fast_travel_custom':
                    if confirm := self.wait_feature(
                            ['confirm_btn_hcenter_vcenter', 'confirm_btn_highlight_hcenter_vcenter'],
                            raise_if_not_found=False,
                            threshold=0.6,
                            time_out=2):
                        self.click(0.49, 0.55, after_sleep=0.5)  # 点击不再提醒
                        self.click(confirm, after_sleep=0.5)
                        self.click_confirm()
                if feature.name != 'remove_custom':
                    self.wait_click_skip_dialog_confirm()
                return True

        # 手机投屏下点开残像聚落/首领, 详情面板底部是黑底白字的「前往」按钮,
        # PC 的三个模板一个都匹配不上(实测最高 0.28), 只能靠 OCR 认字。
        # 只在投屏下走这条兜底, PC/云游戏/MuMu 保持官方原逻辑。
        if getattr(getattr(self, 'touch', None), 'is_phone_mirror', False):
            travel = self.find_travel_button_by_ocr()
            if travel:
                # OCR 框可能很宽(整行文字), 直接点框中心在有些分辨率下会偏到
                # 按钮外面的空白; 这里统一换算成归一化比例再点, 日志可复核。
                frame_width = max(1, self.width_of_screen(1))
                frame_height = max(1, self.height_of_screen(1))
                click_x = (travel.x + travel.width / 2.0) / frame_width
                click_y = (travel.y + travel.height / 2.0) / frame_height
                self.log_info(self.tr('投屏：OCR 找到快速旅行按钮 {box} 归一化({x:.3f},{y:.3f})').format(
                    box=travel, x=click_x, y=click_y))
                self.click_relative(click_x, click_y, after_sleep=1)
                self.click_phone_travel_confirm()
                return True

    def click_phone_travel_confirm(self, retries=PHONE_TRAVEL_CONFIRM_RETRIES):
        """手机端点「前往」后会弹「是否快速旅行至附近信标并追踪目标」。

        弹窗里有 取消 / 确认 和「本次登录不再提示」勾选框。不处理它, 后面的
        传送、走路全部卡在这个弹窗上(实机 2026-12-15 抓帧确认)。
        """
        confirm = None
        for _ in range(max(1, retries)):
            confirm = self.find_confirm_button()
            if confirm:
                break
            self.sleep(0.3)
        if not confirm:
            return False
        self.click(*PHONE_TRAVEL_CONFIRM_CHECKBOX, after_sleep=0.3)  # 本次登录不再提示
        self.click(confirm, after_sleep=0.5)
        self.log_info(self.tr('投屏：已确认快速旅行弹窗'))
        return True

    def find_travel_button(self, threshold=0.7):
        """定位「传送」按钮。

        先用 PC 模板(fast_travel_custom / gray_teleport / remove_custom);
        模板匹配不上时(云游戏/移动端的"快速旅行"按钮)退回 OCR 认字。

        :return: Box(名称是模板名或 OCR 文字); 找不到返回 None
        """
        for feature_name in ('fast_travel_custom', 'gray_teleport', 'remove_custom'):
            if box := self.find_one(feature_name, threshold=threshold):
                return box
        return self.find_travel_button_by_ocr()

    def find_travel_button_by_ocr(self):
        """OCR 找「快速旅行」按钮(右侧详情页底部的黑底白字按钮)。

        先搜原右下区域，避免把地图上其它字误认成按钮；投屏 UI 改版把按钮
        上移时再扩大搜索区，最后全画面兜底(手机地图详情页布局和 PC 差很远)。
        实机出现过按钮在 y≈0.5 导致 10s 等待超时。
        """
        for search_box in (TRAVEL_BUTTON_SEARCH_BOX, TRAVEL_BUTTON_SEARCH_BOX_WIDE,
                           TRAVEL_BUTTON_SEARCH_BOX_FULL):
            for box in self.ocr(*search_box, match=list(TRAVEL_BUTTON_TEXTS)):
                self.log_debug(f'travel button by ocr: {box}')
                return box
        return None

    def find_confirm_button(self, threshold=0.6):
        """定位弹窗里的确认按钮: 先用 PC 模板, 再用 OCR 认「确认/确定」。"""
        for feature_name in ('confirm_btn_hcenter_vcenter', 'confirm_btn_highlight_hcenter_vcenter'):
            if box := self.find_one(feature_name, threshold=threshold):
                return box
        return self.find_confirm_button_by_ocr()

    def find_confirm_button_by_ocr(self):
        """OCR 找弹窗里的「确认/确定」按钮。"""
        for box in self.ocr(*CONFIRM_BUTTON_SEARCH_BOX, match=list(CONFIRM_BUTTON_TEXTS)):
            self.log_debug(f'confirm button by ocr: {box}')
            return box
        return None

    def click_confirm(self, timeout=1):
        self.wait_click_feature(
            ['confirm_btn_hcenter_vcenter', 'confirm_btn_highlight_hcenter_vcenter'],
            relative_x=-1, raise_if_not_found=False,
            threshold=0.6,
            time_out=1)

    def click_skip_dialog_confirm(self):
        skip_dialog_confirm = self.find_one(
            ['confirm_btn_hcenter_vcenter', 'confirm_btn_highlight_hcenter_vcenter'],
            horizontal_variance=0.1,
            vertical_variance=0.1,
        )
        if not skip_dialog_confirm:
            return False

        skip_dialog_check = self.find_one(
            'skip_dialog_check',
            horizontal_variance=0.1,
            vertical_variance=0.1,
        )
        if not skip_dialog_check:
            check_feature = self.get_feature_by_name('skip_dialog_check')
            wide_check_template = cv2.resize(
                check_feature.mat,
                (0, 0),
                fx=WIDE_MODE_UI_SCALE,
                fy=WIDE_MODE_UI_SCALE,
                interpolation=cv2.INTER_AREA,
            )
            skip_dialog_check = self.find_one(
                'skip_dialog_check',
                box=self.box_of_screen(0.35, 0.45, 0.55, 0.65),
                template=wide_check_template,
            )
        if not skip_dialog_check:
            return False

        logger.info('confirm dialog exists, click confirm')
        self.sleep(0.5)
        self.click(skip_dialog_check)
        self.sleep(0.5)
        self.click(skip_dialog_confirm)
        self.sleep(0.2)
        return True

    def wait_click_skip_dialog_confirm(self, time_out=3):
        return self.wait_until(
            self.click_skip_dialog_confirm,
            time_out=time_out,
            raise_if_not_found=False,
        )

    def click_team_challenge(self):
        if getattr(getattr(self, 'touch', None), 'is_touch', False):
            # 移动端队伍界面底部是文字按钮「开启挑战」, PC 的 team_start_challenge
            # 模板认不出, OCR 认字直接点。
            box = self.wait_until(
                lambda: self.find_book_text(('开启挑战', '开始挑战'), box=TEAM_SCREEN_SEARCH_BOX),
                time_out=8, settle_time=0.5)
            if box is not None:
                self.log_info(self.tr('投屏：OCR 点击开启挑战 {box}').format(box=box))
                self.click_box(box, after_sleep=1)
                self.wait_click_skip_dialog_confirm()
                return
            self.log_info(self.tr('投屏：未认出「开启挑战」, 回退模板'))
        self.wait_click_feature('team_start_challenge', raise_if_not_found=True, click_after_delay=0.5, after_sleep=1)
        self.wait_click_skip_dialog_confirm()

    def wait_click_travel(self, time_out=10, raise_if_not_found=True):
        """等详情面板出现旅行按钮并点掉。

        投屏下要"点一个图标试一次", 失败必须能继续试下一个, 所以允许
        ``raise_if_not_found=False`` 只返回 False 不抛 WaitFailedException。
        """
        return self.wait_until(self.click_traval_button, raise_if_not_found=raise_if_not_found,
                               time_out=time_out)

    def wait_book(self, feature="gray_book_all_monsters", time_out=3):
        if getattr(getattr(self, 'touch', None), 'is_touch', False):
            # 移动端书页只能靠 OCR: PC 的 gray_book_* 模板和笔画掩码都会因
            # 图标高亮/背景亮度变化而整体失配(实测直接把刷4C 打断)。
            # 认出目标分类文字最好; 只认出任意一行分类文字也算"书已打开"。
            labels = BOOK_TAB_TEXTS.get(feature, ())
            found = self.wait_until(
                lambda: self.find_book_text(labels) or self.find_book_text(BOOK_PAGE_TEXTS),
                time_out=time_out, settle_time=1)
            logger.info(f'found {feature} {found}')
            return found
        gray_book_boss = self.wait_until(
            lambda: self.find_one(feature, box='box_gray_book',
                                  threshold=0.3),
            time_out=time_out, settle_time=1)
        logger.info(f'found gray_book_boss {gray_book_boss}')
        # if self.debug:
        #     self.screenshot(feature)
        return gray_book_boss

    def check_main(self):
        if not self.in_team()[0]:
            self.click_relative(0, 0)
            self.send_key('esc')
            self.sleep(1)
            if not self.in_team()[0]:
                raise Exception(self.tr('must be in game world and in teams'))
        return True

    def _find_book_scroll_top(self):
        box = self.box_of_screen(0.969, 0.191, 0.978, 0.271, name="bar")
        self.draw_boxes(boxes=box, color="blue")
        min_width = self.width_of_screen(5 / 2560)
        min_height = self.height_of_screen(10 / 1440)
        boxes = find_color_rectangles(self.frame, book_bar_color, min_width, min_height, threshold=0.8, box=box)
        if not boxes:
            return 424 / 2160
        bar = boxes[0]
        self.draw_boxes(boxes=bar, color="red")
        return bar.y / self.height

    def _field_boss_target(self, serial_number):
        # F2 4.0.1, normalized to 1080p. Section breaks add ~68px to the
        # usual 153px pitch. A track click aligns the near edge of the thumb.
        headers = sum(serial_number >= row for row in (2, 3, 5, 9, 16, 17))
        row_y = 357 + (serial_number - 1) * 153 + headers * 68

        def locate(frame):
            # None means this layout cannot use thumb-based navigation.
            # A pair of nulls means a recognized but ambiguous target.
            if frame is None:
                return None
            height, width = frame.shape[:2]
            if abs(width / height - 16 / 9) > .02:
                return None
            track = cv2.resize(frame[:, :, :3], (1920, 1080))[214:951, 1867:1871]
            bright = np.flatnonzero(track.min(axis=2).mean(axis=1) > 165)
            if not 120 <= len(bright) <= 129 or bright[-1] - bright[0] > len(bright) + 3:
                return None
            # Moving the thumb ~612px scrolls the list ~3555px.
            expected = row_y - bright[0] * 5.81
            if 240 <= expected <= 950:
                buttons = self.find_feature('boss_proceed', box=self.box_of_screen(.9113, .217, .9613, .881),
                                            threshold=.8, frame=frame)
                matches = [b for b in buttons if abs((b.y + b.height / 2) * 1080 / height - expected) < 53]
                if len(matches) == 1:
                    return matches[0], None
                if len(matches) > 1:
                    return None, None
            edge = bright[-1] if expected > 590 else bright[0]
            return None, float(np.clip(214 + edge + (expected - 590) / 5.81, 216, 950))

        frame = self.frame
        initial = locate(frame)
        if initial is None:
            # The original page is still intact, so normal paging is safe.
            return None
        button, destination = initial
        if destination is not None:
            self.click(BOOK_SCROLL_X, destination / 1080, move=True, after_sleep=.5)
            frame = self.frame
            button, _ = locate(frame) or (None, None)
        if button is not None:
            fresh = self.next_frame()
            confirmed, _ = locate(fresh) or (None, None)
            if confirmed is not None and frame.shape == fresh.shape and abs(button.y - confirmed.y) <= 3:
                return confirmed
        raise Exception(self.tr("can't find boss_proceed after scroll"))

    def _book_proceed_buttons(self, frame=None):
        buttons = self.find_feature('boss_proceed', box=self.box_of_screen(0.9113, 0.229, 0.9613, 0.861),
                                    threshold=0.8, frame=frame)
        return sorted(buttons, key=lambda button: button.y)

    def _first_scroll_target(self, serial_number, scroll_y, item_h):
        # The first scroll can leave row four at the bottom, or expose a row
        # beyond the requested one. Track the last visible title across frames.
        frame = self.frame
        if frame is None:
            return None
        buttons = self._book_proceed_buttons(frame)
        centers = [b.y + b.height // 2 for b in buttons]
        gaps = np.diff(centers)
        if serial_number == BOOK_VISIBLE_ROWS and len(buttons) == BOOK_VISIBLE_ROWS - 1:
            # F2 can show three rows separated by section headers. At 1080p
            # adjacent centers are ~153 or ~220 px apart. Reject missed rows.
            height = frame.shape[0]
            if not (0.31 <= centers[0] / height <= 0.40 and
                    np.all((gaps >= height * 0.13) & (gaps <= height * 0.215))):
                return None
            pitch = height * 0.17
        else:
            if len(buttons) < BOOK_VISIBLE_ROWS:
                return None
            pitch = float(np.median(gaps))
            if pitch < frame.shape[0] * 0.08 or np.any(abs(gaps - pitch) > pitch * 0.2):
                return None
        if serial_number <= len(buttons):
            return buttons[serial_number - 1]

        height, width = frame.shape[:2]
        left, right = int(width * 0.39), int(width * 0.68)
        radius = int(pitch * 0.32)
        anchor = centers[-1]
        title = frame[anchor - radius:anchor + radius, left:right].copy()
        for adjustment in (0, 0.55, 1.1):
            self.click(BOOK_SCROLL_X, min(scroll_y + adjustment * item_h, BOOK_SCROLL_BOTTOM), after_sleep=1)
            frame = self.frame
            if frame is None or frame.shape[:2] != (height, width):
                return None
            top = int(height * 0.19)
            strip = frame[top:anchor + radius, left:right]
            scores = cv2.matchTemplate(strip, title, cv2.TM_CCOEFF_NORMED)[:, 0]
            peak = int(scores.argmax())
            other_rows = np.abs(np.arange(len(scores)) - peak) > pitch / 2
            if scores[peak] < 0.8 or np.any(scores[other_rows] > scores[peak] - 0.05):
                return None
            expected = top + peak + radius + (serial_number - len(buttons)) * pitch
            matches = [b for b in self._book_proceed_buttons(frame)
                       if abs(b.y + b.height // 2 - expected) < pitch * 0.25]
            if len(matches) == 1:
                return matches[0]
        return None

    def swipe_relative(self, x1, y1, x2, y2, duration=0.35, settle_time=0.6):
        """按归一化坐标在触屏上滑动(手机投屏的列表滚动用)。

        优先走 touch.swipe(ADB/MuMu 的触摸注入); TouchMode 本身没有 swipe,
        桌面投屏/云页面下老代码会直接跳过滑动(日志只有一行 debug), 列表就永远
        滚不动。这里补一条兜底: 走 self.swipe 的鼠标拖动路径 —— 投屏交互层的
        swipe 会把拖动转成云触摸桥的 drag 事件, 效果和触摸一致。
        """
        swipe = getattr(self.touch, 'swipe', None)
        x1, y1 = int(self.width_of_screen(x1)), int(self.height_of_screen(y1))
        x2, y2 = int(self.width_of_screen(x2)), int(self.height_of_screen(y2))
        try:
            if swipe is not None:
                swipe(x1, y1, x2, y2, duration, settle_time=settle_time)
            else:
                self.swipe(x1, y1, x2, y2, duration, settle_time=settle_time)
            return True
        except Exception as e:
            self.log_debug(f'swipe_relative failed: {e}')
            return False

    def click_book_target_by_ocr(self, serial_number: int = 1, total_number: int = 1):
        """触屏端: OCR 认「直接挑战」按钮, 点第 N 个, 需要时先上下滑动列表。

        列表能滚动(用户实机确认), 一屏大约露 3~4 行, 目标行不在屏幕上时就在
        列表中间纵向滑动再重新识别。全部靠 OCR 文字定位, 不用比例/固定坐标。
        """
        boxes = self.find_book_proceed_texts()
        if not boxes:
            # 有时候刚点完分类页还没渲染完, 等一下再认一次
            self.sleep(1)
            boxes = self.find_book_proceed_texts()
        rounds = 0
        while boxes and serial_number > len(boxes) and rounds < 6:
            rounds += 1
            self.swipe_relative(0.5, 0.78, 0.5, 0.40, 0.35, settle_time=0.8)
            boxes = self.find_book_proceed_texts()
            self.log_debug(f'scroll book list round {rounds}: {len(boxes)} buttons')
        if not boxes:
            return None
        index = serial_number - 1
        if index < 0 or index >= len(boxes):
            index = len(boxes) - 1
        # 目标行贴着列表底边时按钮只露半截, 点了常常没反应(2026-12-27 实测),
        # 所以点完要复核: 没进队伍界面/详情页就把列表再带一点上来重试。
        for attempt in range(3):
            target = boxes[index]
            self.log_info(self.tr('投屏：OCR 点第 {index} 个直接挑战 {box}').format(
                index=index + 1, box=target))
            self._touch_click_box(target, after_sleep=1.2)
            if self.ocr_contains(TEAM_SCREEN_TEXTS) or self.find_book_text(
                    BOOK_SINGLE_CHALLENGE_TEXTS, box=BOOK_SINGLE_SEARCH_BOX) is not None:
                return target
            if attempt >= 2:
                break
            self.log_info(self.tr('投屏：点了直接挑战没进队伍界面, 列表上移后重试 {attempt}').format(
                attempt=attempt + 1))
            self.swipe_relative(0.5, 0.70, 0.5, 0.46, 0.35, settle_time=0.8)
            boxes = self.find_book_proceed_texts()
            if not boxes:
                return None
            index = min(index, len(boxes) - 1)
        return target

    def book_level_boxes(self):
        """OCR 读详情页左列的「推荐等级NN」/独立等级数字, 返回 [(等级, box)] 按等级升序。"""
        touch = getattr(self, 'touch', None)
        regions = [BOOK_LEVEL_SEARCH_BOX]
        if getattr(touch, 'is_touch', False) or getattr(touch, 'is_phone_mirror', False):
            # 手机端画面比例/布局有偏移，左列区域没读到时放宽到左半屏再试一次。
            regions.append((0.0, 0.06, 0.55, 0.85))
        for region in regions:
            try:
                boxes = self.ocr(*region, log=self.debug) or []
            except Exception as e:
                self.log_debug(f'book_level_boxes failed: {e}')
                boxes = []
            levels = []
            for item in boxes:
                text = str(getattr(item, 'name', '') or '')
                found = re.search(r'(?:推荐)?等级\s*(\d{1,3})|Lv\.?\s*(\d{1,3})', text, re.I)
                if not found:
                    found = re.match(r'^\s*(\d{1,3})\s*(?:级|級)?\s*$', text)
                if found:
                    value = int(found.group(1) or found.group(2))
                    if 10 <= value <= 200:
                        levels.append((value, item))
            if levels:
                levels.sort(key=lambda pair: pair[0])
                return levels
        return []

    def select_book_challenge_level(self, time_out=12):
        """详情页: 点配置/最高推荐等级, 再点「单人挑战」/「开始挑战」。

        Returns:
            bool: True 表示走到了详情页并处理完; False 表示该模式点完直接挑战
            就直进队伍界面(没有详情页)。
        """
        self._book_challenge_level_selected = False
        start = time.time()
        levels = []
        while time.time() - start < time_out:
            levels = self.book_level_boxes()
            if levels:
                break
            if self.ocr_contains(TEAM_SCREEN_TEXTS):
                # 已经是队伍页(没有推荐等级详情页), 标记后续不再补点等级/单人挑战。
                self._book_challenge_level_selected = True
                return False
            self.sleep(0.5)
        if levels:
            # 手机投屏：刷 4C 这类任务按配置里的 Boss Level 选，不能一律选最高。
            # 云鸣潮/本地保持上游的“选最高等级”行为。
            phone_mirror = getattr(getattr(self, 'touch', None), 'is_phone_mirror', False) is True
            configured = (str(self.config.get('Boss Level', '') or '')
                          if phone_mirror and hasattr(self, 'config') else '')
            picked = [item for item in levels if str(item[0]) == str(configured).strip()] if configured else []
            level, target = picked[0] if picked else levels[-1]
            if phone_mirror:
                self.log_info(self.tr('投屏：OCR 选推荐等级 {level}').format(level=level))
            else:
                self.log_info(f'详情页: OCR 选推荐等级 {level}')
            self.click(target, after_sleep=1)
            self._book_challenge_level_selected = True
        start = time.time()
        while time.time() - start < time_out:
            found = self.find_book_text(BOOK_SINGLE_CHALLENGE_TEXTS, log=True,
                                        box=BOOK_SINGLE_SEARCH_BOX)
            if found is not None:
                self.log_info(self.tr('投屏：OCR 点 {name}').format(
                    name=getattr(found, 'name', '')))
                self.click(found, after_sleep=1.2)
                self._book_challenge_level_selected = True
                self.wait_click_skip_dialog_confirm(time_out=1)
                return True
            if self.ocr_contains(TEAM_SCREEN_TEXTS):
                self._book_challenge_level_selected = True
                return True
            self.sleep(0.5)
        return bool(levels)

    def click_on_book_target(self, serial_number: int, total_number: int, structure: list[int] = None):
        def get_cross_count(structure, sn):
            current_sum = 0
            cross_count = 0
            for s in structure:
                current_sum += s
                if sn > current_sum:
                    cross_count += 1
                else:
                    break
            return cross_count

        self.sleep(0.5)
        if not 1 <= serial_number <= total_number:
            raise IndexError(self.tr('Index out of range, max is {total_number}').format(total_number=total_number))
        if getattr(getattr(self, 'touch', None), 'is_touch', False):
            # 移动端: 点「直接挑战」后直接进队伍界面(底部「快速编队/开启挑战」),
            # 没有 PC 的快速旅行弹窗。所以先按文字判队伍界面, 判到就算 is_team。
            if self.click_book_target_by_ocr(serial_number, total_number) is None:
                raise Exception(self.tr("can't find boss_proceed"))
            # 详情页: 先按 OCR 点推荐等级, 再点「单人挑战」, 才会进队伍界面。
            # 特殊梦魇(大世界 4C)没有详情页/等级可选, 点「直接挑战」就直进队伍
            # 界面, 这里跳过等级选择, 免得白等 12 秒。
            if not getattr(self, '_skip_book_level_select', False) and self.select_book_challenge_level():
                self.log_info(self.tr('投屏：详情页已选等级并点单人挑战'))
            if not self.wait_until(
                    lambda: self.ocr_contains(TEAM_SCREEN_TEXTS) or team_page_visible(self),
                    time_out=15, settle_time=0.5):
                # 详情页点完「单人挑战」还停在原地（周本高发）：再补点一次。
                # 不补点就会被当成“没进队伍”，一路走到 wait_click_travel 再重启
                # 浏览器，回到同一个详情页 —— 表现为“一直卡在单人挑战”。
                if ensure_team_page(self, time_out=8, retries=1, label=self.tr('挑战入口')):
                    self.log_info(self.tr('投屏：补点「单人挑战」后已进入队伍界面'))
            if team_page_visible(self):
                self.log_info(self.tr('投屏：已进入队伍界面'))
                return True
            confirm = self.wait_feature(['fast_travel_custom', 'gray_teleport', 'remove_custom'],
                                        time_out=6, raise_if_not_found=False)
            if confirm is not None:
                self.click(confirm, after_sleep=1)
            screen = self.wait_feature(list(TEAM_SCREEN_FEATURES), time_out=20,
                                       settle_time=0.5, raise_if_not_found=False)
            return screen is not None
        header_h = 0.028  # calibrated header height (~40px @1440), replaces separator=0.01
        bar_top = self._find_book_scroll_top()
        cross = get_cross_count(structure, serial_number) if structure else 0
        headers = len(structure) - 1 if structure else 0
        item_h = (BOOK_SCROLL_BOTTOM - bar_top - headers * header_h) / total_number
        scroll_y = min(bar_top + item_h * serial_number + cross * header_h, BOOK_SCROLL_BOTTOM)
        target = None
        if structure is None and total_number == FIELD_BOSS_COUNT:
            target = self._field_boss_target(serial_number)
        if target is None and serial_number <= BOOK_VISIBLE_ROWS:
            buttons = self._book_proceed_buttons()
            if serial_number <= len(buttons):
                target = buttons[serial_number - 1]
        # If row four is below the fold, the last button after scrolling
        # can already belong to row five. Track the previous title instead.
        fourth_below_fold = serial_number == BOOK_VISIBLE_ROWS and not structure and target is None
        if target is None and (fourth_below_fold or (BOOK_VISIBLE_ROWS < serial_number <= BOOK_VISIBLE_ROWS + 2 and not cross)):
            target = self._first_scroll_target(serial_number, scroll_y, item_h)
            if target is None:
                raise Exception(self.tr("can't find boss_proceed after scroll"))
        if target is None:
            self.click(BOOK_SCROLL_X, scroll_y, after_sleep=1)
            buttons = self._book_proceed_buttons()
            if (serial_number > BOOK_VISIBLE_ROWS and structure and len(buttons) in (3, 4)
                    and buttons[-1].y / self.height < 0.73):
                self.click(BOOK_SCROLL_X, min(scroll_y + item_h * 0.55, BOOK_SCROLL_BOTTOM), after_sleep=1)
                buttons = self._book_proceed_buttons()
            if not buttons:
                raise Exception(self.tr("can't find boss_proceed"))
            target = buttons[-1]
        self.draw_boxes(boxes=target, color="red")
        self.click(target, after_sleep=1)
        return self._wait_book_destination(serial_number, structure)

    def _wait_book_destination(self, serial_number, structure):
        feature = self.wait_feature(['fast_travel_custom', 'gray_teleport', 'remove_custom', *TEAM_SCREEN_FEATURES],
                                    time_out=10, settle_time=0.5, raise_if_not_found=True)
        return feature.name in TEAM_SCREEN_FEATURES

    def change_time_to_night(self):
        logger.info('change time to night')
        self.send_key("esc")
        self.sleep(1)
        self.click_relative(0.71, 0.96)
        self.sleep(2)
        self.click_relative(0.19, 0.14)
        self.sleep(1)

        # 调整时间到晚上
        for _ in range(3):
            self.click_relative(0.82, 0.53)
            self.sleep(1)

        self.click_relative(0.52, 0.90)
        self.sleep(6)
        self.send_key("esc")
        self.sleep(1)
        self.send_key("esc")
        self.sleep(1)

    def jump(self, after_sleep=0.01):
        self.send_key(self.key_config.get('Jump Key'), after_sleep=after_sleep)


book_bar_color = {
    "r": (190, 255),
    "g": (190, 255),
    "b": (190, 255),
}

echo_color = {
    'r': (200, 255),  # Red range
    'g': (150, 220),  # Green range
    'b': (130, 170)  # Blue range
}


def calculate_angle_clockwise(box1, box2):
    """
    Calculates angle (radians) from horizontal right to line (x1,y1)->(x2,y2).
    Positive clockwise, negative counter-clockwise.
    """
    x1, y1 = box1.center()
    x2, y2 = box2.center()
    dx = x2 - x1
    dy = y2 - y1
    # math.atan2(dy, dx) gives angle from positive x-axis, positive CCW.
    # Negate for positive CW convention.

    degree = math.degrees(math.atan2(dy, dx))
    if degree < 0:
        degree += 360
    return degree


lower_white = np.array([244, 244, 244], dtype=np.uint8)
lower_white_none_inclusive = np.array([240, 240, 240], dtype=np.uint8)
# 技能图标冷却时整体压暗, CD 数字从纯白降到约 137 灰度(半透明白)。
# 近白阈值(240)会把它们和背景一起抹掉, 于是 CD 读成 0、技能被误判为可用而空按。
lower_dim_text = np.array([120, 120, 120], dtype=np.uint8)
upper_white = np.array([255, 255, 255], dtype=np.uint8)
black = np.array([0, 0, 0], dtype=np.uint8)


def isolate_white_text_to_black(cv_image):
    """
    Converts pixels in the near-white range (244-255) to black,
    and all others to white.
    Args:
        cv_image: Input image (NumPy array, BGR).
    Returns:
        Black and white image (NumPy array), where matches are black.
    """
    match_mask = cv2.inRange(cv_image, black, lower_white_none_inclusive)
    output_image = cv2.cvtColor(match_mask, cv2.COLOR_GRAY2BGR)

    return output_image


def isolate_dim_text_to_black(cv_image):
    """CD 数字被冷却压暗后的低阈值二值化(>120 视为文字)。

    只在近白阈值一个数字都读不到时使用, 避免把普通暗背景误判成文字。
    """
    match_mask = cv2.inRange(cv_image, black, lower_dim_text)
    output_image = cv2.cvtColor(match_mask, cv2.COLOR_GRAY2BGR)
    return output_image


def convert_bw(cv_image):
    match_mask = cv2.inRange(cv_image, lower_white, upper_white)
    output_image = cv2.cvtColor(match_mask, cv2.COLOR_GRAY2BGR)
    return output_image


lower_icon_white = np.array([210, 210, 210], dtype=np.uint8)
upper_icon_white = np.array([255, 255, 255], dtype=np.uint8)


def convert_dialog_icon(cv_image):
    match_mask = cv2.inRange(cv_image, lower_icon_white, upper_icon_white)
    output_image = cv2.cvtColor(match_mask, cv2.COLOR_GRAY2BGR)
    return output_image


def isolate_gua_strokes(image):
    """
    Keeps the white strokes of Buling's hexagram glyphs (卦象 艮/震) and drops the colored halo behind them.

    A pixel's minimum channel is only high when the pixel is close to white, and the top-hat keeps thin
    bright strokes while removing the smooth glow, so plain and highlighted glyphs look the same.

    Args:
        image (np.array): The input BGR image from OpenCV.

    Returns:
        np.array: Single channel 8-bit stroke map.
    """
    gray = image.min(axis=2) if image.ndim == 3 else image
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
    return cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, kernel)


def binarize_for_matching(image, threshold=244):
    """
    Converts a colored image to a binary image based on a brightness threshold.

    The rule is: pixels with a value of 240-255 become pure white (255),
    and all other pixels become pure black (0).

    Args:
        image (np.array): The input BGR image from OpenCV.

    Returns:
        np.array: The resulting binary image (single channel, 8-bit).
    """
    # Convert the image to grayscale for a single brightness value per pixel.
    # This is more robust than checking individual R, G, B channels.

    gray_image = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)

    # Apply the binary threshold.
    # Pixels > 239 will be set to 255 (white).
    # Pixels <= 239 will be set to 0 (black).
    # cv2.THRESH_BINARY is the type of thresholding we want.
    _, binary_image = cv2.threshold(gray_image, threshold, 255, cv2.THRESH_BINARY)
    return binary_image

