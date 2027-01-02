"""一键恢复 ok-ww 云鸣潮定制修改。

当 ok-ww 自动更新覆盖了我们修改的文件后，运行本脚本即可把所有定制代码
恢复到运行目录（working）和源码目录（repo）两处。

恢复前会自动把当前文件备份到一个带时间戳的目录，可随时回退。

只覆盖下面 RELATIVE_FILES 列出的**代码文件**。账号 Cookie（cloud_profiles）、
多账号配置与任务配置（configs）既不会被读取/上传，也不会被删除；部署前后会
核对这些文件仍然在，少一个就立刻报错。

用法::

    python restore.py                      # 恢复默认安装位置的 working + repo
    python restore.py "D:/some/working"    # 恢复自定义 working 目录
    python restore.py --no-backup          # 不备份当前文件（谨慎）
    python restore.py --working-only       # 只恢复 working，不碰 repo
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FILES = HERE  # 本仓库根目录即"最终生效文件"目录

# Windows 上正在运行的 exe 是锁着的, 覆盖会报 [WinError 32]。但**改名是允许的**
# (改的是目录项, 不是文件内容), 所以先把旧文件挪走, 再把新的放上去。
# 挪走的旧文件等那个进程自己退出后就没用了, 留着也不碍事。
BUSY_SUFFIX = '.old'

# 用户数据目录: 只记录路径做存在性校验, 绝不读文件内容(里面是登录态/Cookie)。
USER_DATA_DIRS = ('configs', 'cloud_profiles')


def snapshot_user_data(working: Path):
    """记下部署前存在的用户数据文件和目录(只记路径, 不读内容)。"""
    files, dirs = set(), set()
    for name in USER_DATA_DIRS:
        folder = working / name
        if not folder.is_dir():
            continue
        dirs.add(name)
        for path in folder.rglob('*'):
            if not path.is_file():
                continue
            relative = path.relative_to(working)
            # workshop_cache 是随脚本部署的离线工坊数据, 不算用户数据。
            if 'workshop_cache' in relative.parts:
                continue
            files.add(relative.as_posix())
    return files, dirs


def verify_user_data(working: Path, before) -> int:
    """部署后核对用户数据没被删掉; 只比存在性, 不比 mtime(ok-ww 运行中会改)。"""
    files, dirs = before
    missing_dirs = sorted(name for name in dirs if not (working / name).is_dir())
    missing_files = sorted(name for name in files if not (working / name).is_file())
    if missing_dirs or missing_files:
        print('[用户数据] 部署后以下文件/目录不见了:')
        for name in missing_dirs + missing_files:
            print(f'  - {name}')
        print('请立刻去 custom-backup-before-restore-* 目录找回, 不要重跑本脚本。')
        return 1
    print(f'[用户数据] configs/ 与 cloud_profiles/ 的 {len(files)} 个文件、'
          f'{len(dirs)} 个目录在部署前后都存在(未读取内容、未上传)')
    return 0


def copy_over(source: Path, target: Path, stamp: str) -> None:
    """把 source 复制到 target; 目标被占用时先给旧文件改名再复制。

    投屏内核这种 exe 常常还带着上一次运行的进程, 管理员权限下还可能杀不掉,
    直接覆盖就会失败 —— 改名这一步能绕过去, 不至于整个部署卡住。
    """
    try:
        shutil.copy2(source, target)
        return
    except PermissionError:
        if not target.exists():
            raise
    # 被占用了: 改名腾位置
    away = target.with_name(target.name + BUSY_SUFFIX + '-' + stamp)
    try:
        target.replace(away)
    except OSError:
        # 改不了名 (比如只读目录), 那就老实报错
        shutil.copy2(source, target)
        return
    try:
        shutil.copy2(source, target)
    except OSError:
        # 复制失败就把旧文件放回去
        try:
            away.replace(target)
        except OSError:
            pass
        raise
    print(f'[提示] {target.name} 正被某个进程占用, 已把旧文件挪到 {away.name}')

DEFAULT_BASE = (Path.home() / 'AppData' / 'Local' / 'ok-ww'
                / 'data' / 'apps' / 'ok-ww')

# 我们改动/新增的全部文件（相对 working / repo 根目录）
# 基线：官方 ok-ww v3.8.19。包含云端（云鸣潮）与
# MuMu/安卓模拟器两套定制；纯云端、可直接向上游提 PR 的版本在 official-cloud 分支。
RELATIVE_FILES = [
    'config.py',
    # 整个 ok/ 框架目录全量纳入（ok-script 3.0.34 + 我们的定制补丁），
    # 含 __init__.py / cli.py / 设备与抓屏实现：官方下次升级时框架层
    # 的差异也在这里逐文件对照，不再依赖 working 里的未入库补丁。
    'ok/',
    # ---- 官方 v4.0.1 的框架改动（ok-script 3.0.29 → 3.0.34）----
    # 其中 browser.py / DeviceManager.py 下面另有定制说明，冲突处已保留定制实现；
    # __init__ / cli / browser_cdp / roapi / task / TaskExecutor 取官方新版。
    # 框架最小补丁：CDP 调用超时（防云游戏假死卡住任务）+ 后台输入。
    # 真实锁定(实验)档的配套：云游戏 SDK 会把单次 mousemove 位移钳到 ±127px,
    # 大跨度点击必须拆成 ≤100px 的小步, 否则累计位移不足会点偏。
    # 框架 MuMu/ADB 补丁（本地模拟器支持），官方合入后即可删除：
    # - DeviceManager: adb 拉起游戏 / MuMu 网桥 arp 回退 / 窗口抓屏下的交互覆盖
    # - nemu_ipc: MuMu IPC 抓屏的全黑帧检测与连接自恢复
    # - keys: ADB 键位映射（esc->返回、F1-F12、A-Z、0-9、反引号）
    # - window / windows_graphics: WGC 在 Win10 2004+ 可用、去黄色边框
    # 设备下拉用 imei 绑定选项: 后台刷新重排列表后点「云游戏」不会再按旧下标
    # 误选成投屏窗口, 导致云游戏刚启动就被切回手机投屏。
    # 三合一菜单：ConfigOption 的显示名与内部配置名分离（内部名仍是文件名）
    # 插件管理：宿主级启停开关、按开关加载/卸载插件、插件卡片启用/停用按钮。
    # About 页「检查更新」替换：官方走 pyappify/MirrorChyan 自动更新,
    # 定制改为解析本仓库 GitHub Releases + 弹窗选夸克/百度网盘自行下载。
    # 设置菜单搜索栏：按分区名/说明/键名过滤；云游戏设置并回本菜单后可被搜到
    # 全局事件过滤器在页签销毁时一并摘除, 避免残留 guard 打断后续控件操作
    # 编队下拉支持中文/英文 Contains 搜索
    # 截图一律不落盘：保留实时预览/画框，但不往 screenshots/ 写文件
    # 云鸣潮：每个账号一个浏览器 profile（纯 okww 侧目录切换，不改框架）
    'src/cloud_browser.py',
    # 云鸣潮网页排队界面识别（预计等待时间/前方人数，按排队时间放宽等待预算）
    'src/cloud_queue.py',
    'src/cloud_recovery.py',
    # 云游戏兼容模式(opt-in, 默认关闭): ESC 刹车 + 不自动按 ESC + 放宽 16:9;
    # 并提供云游戏分辨率选择(写回 browser.resolution)。
    'src/cloud_compat.py',
    # 云鸣潮战斗奖励副本出错后的现场续打（无音区等，不再从 F2 重进）
    'src/reward_dungeon_recovery.py',
    # 远控/串流窗口(试验性)：UU远程/ToDesk/向日葵/Parsec 的窗口当 PC 设备，
    # 启动时按「远控/串流窗口」配置切换（globals 里挂载）
    'src/stream_window.py',
    'src/globals.py',
    # 低侵入「减特征」层(四层独立开关, 全部默认关闭): 影子运行时/进程内hook/
    # 痕迹清理/仅PC端。只按本地 stealth_lite.json 开关启用, 不碰投屏窗口。
    # stealth_lite_native 是 PEB/syscall 底层原语(AGPL 署名), 默认不调用。
    'src/stealth_lite.py',
    'src/stealth_lite_native.py',
    # 手机投屏(NectarLink)：用真机投屏代替 MuMu 模拟器（下载入口 + 窗口识别）
    'src/phone_mirror.py',
    # 手机投屏配置迁移：两个旧菜单(手机投屏(NectarLink) / 手机投屏(内置引擎))
    # 合成一个「手机投屏」，迁移时把用户已有的设置并过去，免得改名后丢配置
    'src/phone_mirror_config.py',
    # 手机投屏/远控串流三合一：启动时把两个旧菜单的配置并进 MuMu 安卓 Config
    'src/mirror_stream_config.py',
    # 配置页「识别当前编队」按钮：在 executor 线程复用 task 跑一次手机版头像确认
    'src/android_team_detect.py',
    'src/android_avatar_calibration_ui.py',
    # v1.10.24 漏登记: 投屏战斗里「大招按钮亮/暗」判定与投屏采集依赖这两个模块,
    # 缺了会被 try 吞成 ImportError 退化成盲点大招, 所以必须进包。
    'src/android_skill_state.py',
    'src/android_avatar_harvest.py',
    # 手机投屏队伍栏识别：血条定位槽位 + 手机头像模板(多变体)认角色
    'src/android_team_avatars.py',
    # 手机投屏队伍栏认角色的**官方头像库**(ORB 定身份): 从手机版客户端资源里解出
    # 的同一份立绘, 同角色 34~77 内点 / 不同角色 <=4, 换手机换投屏比例都稳
    'src/android_official_avatars.py',
    'assets/phone_ui/official_avatars/names.json',
    'assets/phone_ui/official_avatars/',
    # 手机投屏抓屏适配层：裁掉 NectarLink 工具条/黑边 + 归一化分辨率 + 坐标换算
    # 手机投屏(内置引擎)：自带投屏内核，不用再装 NectarLink 桌面端
    # - phone_mirror_engine：投屏内核的进程管理（拉起/复用/状态）
    # - phone_mirror_pairing：配对二维码与配对窗口
    # - phone_mirror_socket：从本机 socket 收画面 + 回传触控
    # - interaction_methods/phone_mirror：点击/滑动/按键变成手机触点
    'src/phone_mirror_engine.py',
    'src/phone_mirror_pairing.py',
    # 投屏的键位映射(手游只认触点) + 校准窗口 + 画面预览窗口
    # phone_mirror_frames: 校准窗口的取帧入口, 内置引擎走 socket, 桌面端抓
    # NectarLink 投屏窗口(以前只连 socket, 桌面端模式下永远看不到画面)
    'src/phone_mirror_keymap.py',
    # 自动定位右下角普攻/技能/大招按钮的图像识别(纯 cv2, 不依赖 Qt)
    'src/phone_mirror_button_detect.py',
    # 与角色无关的固定 UI 图标(跳跃/闪避/锁敌/索拉指南/先约电台), 自动定位用
    'assets/phone_ui/space.png',
    'assets/phone_ui/dodge.png',
    'assets/phone_ui/y.png',
    'assets/phone_ui/f2.png',
    'assets/phone_ui/battle_pass.png',
    # 手游顶栏「先约电台」方形唱片图标(PC 那个罗盘模板对不上)
    'assets/phone_ui/battle_pass_phone.png',
    # 手游指南书左侧「活跃行迹」图标，每日任务按图形识别页签用
    'assets/phone_ui/activity_trace.png',
    'src/phone_mirror_frames.py',
    'src/phone_mirror_keymap_ui.py',
    'src/phone_mirror_preview.py',
    # NectarLink 桌面端投屏窗口: 按键 -> 键位表 -> 窗口里的鼠标点击,
    # 否则桌面端会被当成 PC(esc/F2), 手机上的鸣潮不会响应
    # 内置投屏内核(无界面): 自己跟手机配对、拉流并用 Windows 自带解码器解码,
    # 画面经本机 socket 推给 ok-ww。源码在 nectarlink 仓库的 core/nectarlink-sidecar
    # (MPL-2.0, 用 cargo build -p nectarlink-sidecar --release 构建), 这里放成品。
    'bin/nectarlink-sidecar.exe',
    # 多账号：云游戏分支 + 「保存登录状态/切换账号」按钮（仅云设备显示）
    'src/task/MultiAccountDailyTask.py',
    # 官方 v3.8.29+ 新增: MultiAccountConfigTab 依赖的任务实现与运行时配置(之前漏合, 页签 import 会失败)
    'src/task/MultiAccountConfigTask.py',
    'src/task/account/MultiAccountConfigStore.py',
    'src/task/account/RuntimeTaskConfig.py',
    'src/gui/MultiAccountConfigTab.py',
    'src/gui/MultiAccountConfigDialog.py',
    # 云鸣潮/MuMu 适配：活跃度读不到时不按 0 处理；先约电台在浏览器下不吞 Alt；
    # 安卓端改用"活跃行迹"宽域 OCR 读活跃度
    'src/task/DailyTask.py',
    # MuMu/安卓：触屏键位、大世界判定、索拉指南定位、独立每日任务入口
    'src/task/touch_mode.py',
    'src/task/android_world.py',
    'src/task/android_book.py',
    'src/task/AndroidDailyTask.py',
    # MuMu/安卓：BaseWWTask 的触屏语义层 + BaseCombatTask 的编队锁定/切人键位
    # + CombatCheck 的锁敌/谐振破坏 + 触发任务与鼠标复位的健壮性修复
    'src/task/BaseWWTask.py',
    'src/task/BaseCombatTask.py',
    'src/combat/CombatCheck.py',
    # coco 工坊 31 队离线种子：21 队持宏轴硬依赖的基类与监视线程（AGPL-3.0，仅新增文件）
    'src/combat/MacroKit.py',
    'src/combat/AxisWatch.py',
    # 投屏低清的协奏环/回路/技能图标自适应 + 大招送达判定 (框架 BaseChar 覆盖)
    'src/char/BaseChar.py',
    'src/char/base_char_color_helper.py',
    'src/task/AutoCombatTask.py',
    # 手机投屏自动吸收：投屏无 PC 的 F 图标，改走「吸收」OCR 触屏点击
    'src/task/AutoPickTask.py',
    # 手机投屏锁定标记模板（已锁定不再反复按索敌，且算作战斗中）
    # 放在 phone_ui 而非 templates: templates 是 feature 目录, 会被强制校验文件名格式,
    # 这个文件是 cv2 单独读取的素材, 放进 templates 会让整个 feature 加载失败。
    'assets/phone_ui/phone_target_lock.png',
    'src/task/MouseResetTask.py',
    # 刷 4C 声骸：官方 FarmEchoTask 的手机投屏兼容层（传送/进本/选等级的
    # PC 硬编码坐标改走模板/触屏路径；战斗/捡声骸沿用 BaseWWTask 的通用兼容）
    'src/task/FarmEchoTask.py',
    'src/task/GardenTask.py',
    # 残象聚落：锁不到敌人(双极飞出范围)时原地重锁, 仍失败就跳过当前聚落
    'src/task/NightmareNestTask.py',
    # 爱弥斯：变奏入场就输出（上游要求双队友满协奏退场, 实战几乎不成立）
    'src/char/Aemeath.py',
    'src/char/Verina.py',
    'src/char/Chisa.py',
    'src/char/Cartethyia.py',
    # 自定义轴（队伍代码/工坊）
    'src/workshop_seed.py',
    'src/gui/CharacterCodeTab.py',
    # 自动打本配队（第一阶段）：coco-ww v2.0.0 的规划层 + 手动配队页，
    # 只做配队计算与存盘，不含打本任务；不改 BaseWWTask/BaseCombatTask/BaseChar。
    'src/endgame/__init__.py',
    'src/endgame/axis_catalog.py',
    'src/endgame/axis_overrides.json',
    'src/endgame/characters.py',
    'src/endgame/last_runs.py',
    'src/endgame/planner.py',
    'src/endgame/roster.py',
    'src/endgame/settings.py',
    'src/endgame/wastes_tokens.py',
    # COCO 战斗总开关（设置页开关式启停，关闭时回退原版战斗逻辑）
    'src/coco_battle.py',
    # COCO 战斗插件：ok_import 目录整目录同步；任务与页签由 manifest 注册，
    # 启停状态在 configs/plugin_switches.json（用户数据区，不随包覆盖）。
    'ok_import/ok_coco_battle/',
    # 第三方插件随包: 「命运博弈」(方块对决自动对局, 原样收录) 与 「云鸣潮视角锁」
    # (适配版: 不注入 JS, 只驱动定制版三档指针锁的运行中切档)。零侵入本体源码,
    # 启停走插件管理页(configs/plugin_switches.json)。
    'ok_import/ok_cube_duel/',
    'ok_import/ok_cloud_pointer_lock/',
    # 第三方插件随包: 「飞镖自动对局」(飞镖台·旧伊甸 自动瞄准投掷, Ryshcyn/ok-darts v1.0.3 + 本地 PC 窗口句柄兜底/文案小补丁)。
    # 零侵入本体源码, 启停走插件管理页(configs/plugin_switches.json)。
    'ok_import/ok_darts/',
    'src/gui/EndgamePlanTab.py',
    # 减特征设置页：界面勾选框（四层开关默认全关，改完手动重启生效）
    'src/gui/StealthLiteTab.py',
    # 独立空间插件（可选安装、可在插件管理页启用/停用）：OS 级隔离容器 + 虚拟机模式
    'ok_import/okww_vault/',
    # 配置备份/迁移页：一键导出/导入账号登录态与多账号配置
    'src/gui/UserDataTab.py',
    'src/user_data_transfer.py',
    'src/cloud_input.py',
    # PC 端云鸣潮打开地址自定义（设置页「云鸣潮打开地址」→ browser.url）
    'src/cloud_url.py',
    # 战斗期间浏览器按键连发（修 CDP 按键被吞/掉包）：次数与间隔走「云游戏」配置，
    # 只在 BaseCombatTask / AutoCombatTask / WastesTask 的战斗循环内生效。
    'src/browser_key_repeat.py',
    'src/char/CustomCharLoader.py',
    'src/char/CharFactory.py',
    # ---- 官方 v4.0.1 合入（基线 v3.8.35 → v4.0.1）----
    # Anna 角色识别（角色类 + 识别模板 + ok_templates 图）、云浏览器窗口自适应、
    # 登录等待游戏更新用的启动器、ChangeEchoTask 新版外观、Labels 新增项。
    # 同批合入的 src/cloud_input.py 仍用定制实现（中文配置键 + 三档锁定鼠标），
    # src/user_data_transfer.py 也保持定制版（它被 src/gui/UserDataTab.py 调用）。
    'src/Labels.py',
    'src/char/Anna.py',
    'src/cloud_window.py',
    'src/game_launcher.py',
    'src/task/ChangeEchoTask.py',
    # v4.0.1 随包更新的两个任务：养成挑战（详情页 OCR 定位/奖励库存校验）
    # 与声骸强化。之前漏在清单外，working 一直跑的是 v3.8.35 的旧实现。
    'src/task/CultivationTask.py',
    'src/task/EnhanceEchoTask.py',
    'ok_templates/coco_annotations.json',
    'ok_templates/anna-eclipse.png',
    'ok_templates/anna-phantom.png',
    'ok_templates/anna-pyre.png',
    'ok_templates/anna-start.png',
    'ok_templates/anna-validation.png',
    'assets/templates/anna_eclipse_1920x1080_1601_942.png',
    'assets/templates/anna_phantom_1920x1080_928_964.png',
    'assets/templates/anna_pyre_1920x1080_1602_939.png',
    'assets/templates/char_anna_1920x1080_1773_236.png',
    # 自动打本执行层（深塔垂直切片）：coco-ww v2.0.0 AGPL-3.0, 同步自 MaaWuwa-WSL2 v0.2.0。
    # 融入现有底座而非覆盖: TeamChangedException/代码覆盖表已并入 BaseCombatTask/CharFactory,
    # 无 MaaFramework/WSL 依赖; 只从随包 coco 工坊种子离线解轴, 不联网。默认不进每日任务链。
    'src/endgame/team_code.py',
    'src/endgame/tower_run.py',
    'src/endgame/formation.py',
    'src/task/TowerTask.py',
    # 终焉矩阵 / 冥歌海墟执行层（coco-ww v2.0.0 AGPL-3.0，与深塔同范式）。
    # 复用已并入底座的 TeamChangedException/代码覆盖表/离线解轴，无 Maa/WSL 依赖。
    'src/endgame/matrix_run.py',
    'src/endgame/matrix_buffs.py',
    'src/endgame/wastes_run.py',
    'src/task/MatrixTask.py',
    'src/task/WastesTask.py',
    # 官方 v3.8.28 的 4.0 前瞻兑换码任务 + 定制的码间冷却修复（服务端限流,
    # 三个码连着换只会成功第一个）。redeem_codes 同时被 config.py 导入做注册判断。
    'src/task/RedeemCodeTask.py',
    'src/task/redeem_codes.py',
    # 定制自动更新检查：GitHub Releases 解析/版本比较/网盘链接 + About 页卡片。
    'src/update_check.py',
    'src/gui/CustomUpdateCard.py',
    # 增量更新（manifest 清单 + 多源下载 + 换文件助手 + 发版工具链）。
    # 在线更新能覆盖 src/ok/config.py 等运行时文件，但不碰用户数据目录。
    'src/incremental_update.py',
    'src/update_sources.py',
    'src/apply_update_helper.py',
    # 防封 stealthfw（移植自 OKWW-GB v3.8.31.03）：运行时属性替换，不改 ok 框架。
    # stealth.json 不入清单: 它含首次 prepare 生成的 seed, 由 working 持久化, 避免每次 restore 换身份。
    'stealthfw/',
    'stealth_main.py',
    # ---- 官方 v4.0.6 合入（基线 v4.0.2 → v4.0.6 / master 2916e79d）----
    # 主线自动任务（MainQuestTask + quest_*）以及官方这一批修过的公共任务模块
    # （登录、冥歌海墟、Boss 选择、引导目标）。
    'src/task/AutoLoginTask.py',
    'src/task/TacetTask.py',
    'src/task/boss_picker.py',
    'src/task/guide_targets.py',
    'src/task/MainQuestTask.py',
    'src/task/quest_bright_skip.py',
    'src/task/quest_clearance.py',
    'src/task/quest_combat.py',
    'src/task/quest_corridor.py',
    'src/task/quest_dialogue.py',
    'src/task/quest_diary.py',
    'src/task/quest_documents.py',
    'src/task/quest_enemy.py',
    'src/task/quest_escort.py',
    'src/task/quest_exploration.py',
    'src/task/quest_follow.py',
    'src/task/quest_form.py',
    'src/task/quest_handover.py',
    'src/task/quest_hud.py',
    'src/task/quest_minimap.py',
    'src/task/quest_navigation.py',
    'src/task/quest_obstacle.py',
    'src/task/quest_playback.py',
    'src/task/quest_stars.py',
    'src/task/quest_story.py',
    'src/task/quest_targets.py',
    'src/task/quest_trial.py',
    # 方块对决·命运博弈全自动任务（整合自 Reisaku0/WuwaSquareUp-Assistant，AGPL-3.0）
    'src/task/BlockDuelTask.py',
    'src/task/wwduel/',
    # 多语言翻译包（各语言 ok.po/ok.mo）。任务名、描述、配置项文案都靠 gettext
    # 从这里翻译；此前清单漏了 i18n/，部署后 working 里仍是旧版语言包，
    # 官方 v4.0.6 新增的「Auto Main Quest」等任务在中文界面下会显示成英文。
    'i18n/',
]


def restore_to(dest: Path, stamp: str, do_backup: bool, label: str) -> int:
    if not dest.is_dir():
        print(f'[跳过] {label} 目录不存在: {dest}')
        return 0

    restored = 0
    backed_up = 0
    backup_root = dest.parent / f'custom-backup-before-restore-{stamp}' / label

    for rel in RELATIVE_FILES:
        source = FILES / rel
        target = dest / rel
        if rel.endswith('/'):
            # 目录条目(角色头像库这类"一堆图片"固定的素材): 整目录同步过去。
            # 只增不删: 用户在 working 里新增的东西不动, 免得误删现场数据。
            if not source.is_dir():
                print(f'[警告] 备份中缺少目录: {source}')
                continue
            try:
                if do_backup and target.is_dir():
                    keeper = backup_root / rel
                    keeper.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copytree(target, keeper, dirs_exist_ok=True)
                    backed_up += 1
                target.mkdir(parents=True, exist_ok=True)
                shutil.copytree(source, target, dirs_exist_ok=True)
                restored += sum(1 for p in source.rglob('*') if p.is_file())
            except OSError as error:
                print(f'[失败] {target}: {error}')
                print('        请先关闭 ok-ww 再重试。')
                return 1
            continue
        if not source.is_file():
            print(f'[警告] 备份中缺少文件: {source}')
            continue
        try:
            if do_backup and target.is_file():
                keeper = backup_root / rel
                keeper.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, keeper)
                backed_up += 1
            target.parent.mkdir(parents=True, exist_ok=True)
            copy_over(source, target, stamp)
            restored += 1
        except OSError as error:
            print(f'[失败] {target}: {error}')
            print('        请先关闭 ok-ww 再重试。')
            return 1

    print(f'[{label}] 恢复 {restored} 个文件' +
          (f'，当前文件已备份到 {backup_root}' if backed_up else '，无需备份当前文件'))
    return 0


def restore_workshop_cache(working: Path, stamp: str, do_backup: bool) -> int:
    """Restore the offline workshop snapshot into working/configs/workshop_cache."""
    source = HERE / 'workshop_cache'
    if not source.is_dir():
        print('[跳过] 备份中没有工坊离线快照')
        return 0
    target = working / 'configs' / 'workshop_cache'
    try:
        if do_backup and target.is_dir():
            keeper = working.parent / f'custom-backup-before-restore-{stamp}' / 'working' / 'configs' / 'workshop_cache'
            keeper.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(target, keeper, dirs_exist_ok=True)
        target.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, target, dirs_exist_ok=True)
    except OSError as error:
        print(f'[失败] 工坊离线快照 {target}: {error}')
        return 1
    print(f'[working] 已恢复工坊离线快照 -> {target}')
    return 0


def read_source_version():
    """从仓库 config.py 读取 ``version`` 常量。"""
    try:
        text = (FILES / 'config.py').read_text(encoding='utf-8')
    except OSError:
        return None
    match = re.search(r"""^version\s*=\s*['"]([^'"]+)['"]""", text, re.MULTILINE)
    return match.group(1) if match else None


def sync_app_version(working: Path, stamp: str, do_backup: bool) -> int:
    """让启动器显示的版本号与 config.py 的 version 保持一致。

    ``data/apps/ok-ww/app.json`` 的 ``current_version`` 是 pyappify 记录"已安装版本"
    的地方：启动器（ok-ww.exe）用它显示版本号，也用它判断"有没有新版本可更新"。

    我们的代码基线上移后如果这里不动，启动器会一直显示旧版本号，并且认为还能更新到
    基线的那个版本 —— 用户一点更新，官方代码就会覆盖 working/repo，整套定制全部丢失。
    """
    version = read_source_version()
    if not version:
        print('[app.json] 读不到 config.py 的 version，跳过版本同步')
        return 0
    app_json = working.parent / 'app.json'
    if not app_json.is_file():
        print(f'[app.json] 未找到 {app_json}，跳过版本同步')
        return 0
    try:
        data = json.loads(app_json.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        print(f'[app.json] 读取失败（{error}），跳过版本同步')
        return 0
    if not isinstance(data, dict):
        print('[app.json] 内容不是 JSON 对象，跳过版本同步')
        return 0
    current = data.get('current_version')
    if current == version:
        print(f'[app.json] 启动器版本已是 {version}，无需同步')
        return 0
    if do_backup:
        try:
            shutil.copy2(app_json, app_json.with_name(f'app.json.{stamp}.bak'))
        except OSError as error:
            print(f'[app.json] 备份失败（{error}），跳过版本同步')
            return 0
    data['current_version'] = version
    try:
        app_json.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n',
                            encoding='utf-8')
    except OSError as error:
        print(f'[app.json] 写入失败（{error}）')
        return 0
    print(f'[app.json] 启动器版本 {current} -> {version}'
          '（避免启动器误以为还能更新到该版本而覆盖定制）')
    return 0


GIT_AUTHOR = ('ok-ww-custom', 'custom@local')
# 本地基线的保护标签：即使 HEAD 被切走，这个提交也不会变成孤立对象。
GIT_TAG = 'local-custom-baseline'


def _run_git(repo: Path, *args: str):
    """在 ``repo`` 里跑一条 git 命令，返回 (returncode, 合并输出)。"""
    git = shutil.which('git')
    if not git:
        return None, '系统里找不到 git'
    try:
        done = subprocess.run([git, *args], cwd=str(repo), capture_output=True,
                              text=True, encoding='utf-8', errors='replace')
    except OSError as error:  # pragma: no cover - 取决于本机环境
        return None, str(error)
    return done.returncode, ((done.stdout or '') + (done.stderr or '')).strip()


def sync_repo_git(repo: Path) -> int:
    """把刚部署的定制文件提交进 ``repo`` 的 git，让启动器的"完整性修复"还原成定制版。

    pyappify 的 shared-checkout 布局是"git 数据在 repo、应用文件在 working"。
    启动器发现 working 里的被跟踪文件与 git 不一致时，会从 git 把文件还原回去 ——
    如果定制只以**未提交改动**的形式存在，启动一次就会被整套刷回官方版本
    （v1.8.2 就是这样丢了 22 个文件，界面上的 MuMu/远控/多账号定制全部消失）。

    把定制提交成 git 里的一个本地提交后，同一次"修复"恢复出来的就是定制内容，
    启动器再怎么校验也只会校验到我们自己的版本。
    """
    if not (repo / '.git').exists():
        print(f'[git] {repo} 不是 git 仓库，跳过定制提交')
        return 0

    files = [rel for rel in RELATIVE_FILES
             if (repo / rel).is_file() or (rel.endswith('/') and (repo / rel).is_dir())]
    if not files:
        print('[git] repo 里找不到定制文件，跳过定制提交')
        return 0

    rc, out = _run_git(repo, 'add', '--', *files)
    if rc is None:
        print(f'[git] 跳过定制提交：{out}')
        return 0
    if rc != 0:
        print(f'[git] git add 失败：{out[:200]}')
        return 0

    # 没有暂存内容 = 上次已经提交过，不必产生空提交。
    rc, out = _run_git(repo, 'diff', '--cached', '--quiet')
    if rc == 0:
        print('[git] 定制内容与 git 中的一致，无需提交')
        _ensure_custom_tag(repo, files)
        return 0

    name, email = GIT_AUTHOR
    rc, out = _run_git(repo, '-c', f'user.name={name}', '-c', f'user.email={email}',
                       'commit', '-q', '-m',
                       'local custom baseline: cloud + mumu/android + rahai endless + stream window')
    if rc:
        print(f'[git] git commit 失败：{out[:200]}')
        return 0

    rc, out = _run_git(repo, 'rev-parse', '--short', 'HEAD')
    head = out if rc == 0 else '?'
    print(f'[git] 定制已提交到 repo 的 git（{head}），启动器校验时不会再把它们还原成官方版')
    _ensure_custom_tag(repo, files)
    return 0


def _ensure_custom_tag(repo: Path, files) -> None:
    """给当前 HEAD 打一个本地标签，避免切换版本后定制提交变成孤立对象。"""
    rc, _ = _run_git(repo, 'tag', '-f', GIT_TAG)
    if rc == 0:
        print(f'[git] 已标记 {GIT_TAG}，切版本后仍可用 git checkout {GIT_TAG} 找回定制')


# 官方版本 tag 的备份前缀（例如官方 v3.8.15 被备份成 official-v3.8.15）
OFFICIAL_TAG_PREFIX = 'official-'


def pin_version_tag_to_head(repo: Path) -> int:
    """让"版本号 tag"指向定制提交，挡住启动器的强制 checkout。

    启动器（pyappify）启动/自修复时，会拿 ``app.json`` 的 ``current_version``
    （例如 ``v3.8.15``）去找**同名 git tag**，然后 ``git checkout -f`` 过去。
    ``-f`` 会丢弃工作区里所有"未提交的定制"，所以只把定制提交进 git 仍然不够：
    定制提交只是 HEAD，启动器照样把 HEAD 切到官方 tag，下一次写文件就全成了官方版
    （v1.8.2 之后在 23:30 又原样丢了一次，22 个文件、界面里 MuMu/远控/多账号全没了）。

    把版本 tag 本身指到定制提交后，同一次 checkout 切出来的就是定制内容，
    启动器再怎么校验也只是在校验我们自己的版本。原官方指向会备份成
    ``official-<版本号>``，需要回到官方基线时 ``git checkout official-v3.8.15`` 即可。
    """
    if not (repo / '.git').exists():
        return 0

    version = read_source_version()
    if not version:
        print('[git] 读不到 config.py 的 version，跳过版本 tag 处理')
        return 0

    rc, current = _run_git(repo, 'rev-parse', f'{version}^{{commit}}')
    rc_head, head = _run_git(repo, 'rev-parse', 'HEAD')
    if rc == 0 and rc_head == 0 and current == head:
        print(f'[git] 版本 tag {version} 已指向定制提交，无需改动')
        return 0

    if rc == 0:
        backup = OFFICIAL_TAG_PREFIX + version
        rc_backup, _ = _run_git(repo, 'rev-parse', '--verify', '--quiet',
                                f'refs/tags/{backup}')
        if rc_backup != 0:
            # 只在第一次改 tag 时备份，避免把定制提交又备份成"官方指向"。
            _run_git(repo, 'tag', backup, current)

    name, email = GIT_AUTHOR
    rc, out = _run_git(repo, '-c', f'user.name={name}', '-c', f'user.email={email}',
                       'tag', '-f', '-a', version, '-m',
                       f'ok-ww {version} (local custom baseline)', 'HEAD')
    if rc:
        print(f'[git] 版本 tag {version} 更新失败：{out[:200]}')
        return 0

    print(f'[git] 版本 tag {version} -> 定制提交：启动器按版本号 checkout 时切出的是'
          f'定制版（原官方指向已备份为 {OFFICIAL_TAG_PREFIX}{version}）')
    return 0


def verify_deploy(working: Path, repo: Path) -> int:
    """部署后自检：确认 working / repo 里的定制文件与仓库内容逐字节一致。"""
    problems = []
    for rel in RELATIVE_FILES:
        source = FILES / rel
        if rel.endswith('/'):
            if not source.is_dir():
                continue
            for item in sorted(p for p in source.rglob('*') if p.is_file()):
                sub = item.relative_to(source)
                want = item.read_bytes()
                for label, root in (('working', working), ('repo', repo)):
                    target = root / rel / sub
                    if not target.is_file():
                        problems.append(f'{label}/{rel}{sub.as_posix()} 缺失')
                    elif target.read_bytes() != want:
                        problems.append(f'{label}/{rel}{sub.as_posix()} 与仓库内容不一致')
            continue
        if not source.is_file():
            continue
        want = source.read_bytes()
        for label, root in (('working', working), ('repo', repo)):
            target = root / rel
            if not target.is_file():
                problems.append(f'{label}/{rel} 缺失')
                continue
            if target.read_bytes() != want:
                problems.append(f'{label}/{rel} 与仓库内容不一致')
    if not problems:
        print(f'[自检] {len(RELATIVE_FILES)} 个文件在 working / repo 两处均与仓库一致')
        return 0
    print('[自检] 发现以下问题（启动器可能已经还原过官方版本）：')
    for item in problems[:12]:
        print(f'  - {item}')
    if len(problems) > 12:
        print(f'  ... 共 {len(problems)} 项')
    return 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('working', nargs='?', type=Path,
                        default=DEFAULT_BASE / 'working',
                        help='working 目录（默认自动检测）')
    parser.add_argument('--repo', type=Path, default=DEFAULT_BASE / 'repo',
                        help='repo 目录（默认自动检测）')
    parser.add_argument('--no-backup', action='store_true',
                        help='恢复前不备份当前文件')
    parser.add_argument('--working-only', action='store_true',
                        help='只恢复 working，不恢复 repo')
    args = parser.parse_args(argv)

    if not FILES.is_dir():
        print(f'[错误] 找不到备份文件目录: {FILES}')
        return 1

    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
    user_data_before = snapshot_user_data(args.working)
    print(f'恢复时间戳: {stamp}')
    print(f'备份来源:   {FILES}')
    print('')

    if restore_to(args.working, stamp, not args.no_backup, 'working'):
        return 1
    if restore_workshop_cache(args.working, stamp, not args.no_backup):
        return 1
    sync_app_version(args.working, stamp, not args.no_backup)
    if not args.working_only:
        if restore_to(args.repo, stamp, not args.no_backup, 'repo'):
            return 1
        # 必须在 repo 落盘之后再提交，否则提交进去的是旧内容。
        sync_repo_git(args.repo)
        # 提交之后再把版本 tag 指过来，启动器 checkout 版本号时才会切出定制版。
        pin_version_tag_to_head(args.repo)

    verify_deploy(args.working, args.repo)
    if verify_user_data(args.working, user_data_before):
        return 1

    print('')
    print('恢复完成。启动 ok-ww 后按设备照常运行同一个「每日任务」即可：')
    print('  - 云游戏：多账号任务设置页会多出「保存登录状态」「切换账号」两个按钮')
    print('  - MuMu/安卓：设备下拉里会出现模拟器，抓屏默认 MuMu IPC，键位由模拟器映射转发')
    print('  - PC 客户端：行为与官方一致')
    print('账号 Cookie（cloud_profiles）、多账号配置和任务配置（configs）未改动，无需重新配置。')
    print('启动器（ok-ww.exe）显示的版本号已同步为 config.py 的 version，'
          '不会再提示更新到同一版本而覆盖定制。')
    if not args.working_only:
        print(f'定制已同时提交进 repo 的 git（标签 {GIT_TAG}），并把版本 tag 指向了这个'
              '提交：启动器按版本号 checkout / 校验时切出来的是定制版，'
              '不会再被刷回官方代码。')
    print('注意：不要在启动器的更新卡片里手动"安装"官方版本，那会把 working 覆盖成官方代码；'
          '真的更新了，重跑一次本脚本即可。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
