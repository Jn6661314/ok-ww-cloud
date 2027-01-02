#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把 releases/ 目录下的版本说明发布成 GitHub Release（自动打 tag）。

用法:
    python tools/publish_release.py            # 发布所有尚未发布的版本
    python tools/publish_release.py v1.5.0     # 只发布指定版本
    python tools/publish_release.py --dry-run  # 只打印将要执行的动作

设计要点:
  * 凭据优先从环境变量 GITHUB_TOKEN 读取; 没有时回落到 git credential manager
    (与 git push 同一份凭据), 因此本地已能 push 的机器无需额外配置。
  * 双语正文直接放在 releases/<tag>.md, 中英文同文件, 发布时原样作为 release body。
  * 幂等: 已存在的 release 会被更新 (改标题/正文), 不会重复创建。
  * 每次发布都会自动生成「相对上一版」的增量包 zip 挂到 Release 附件,
    并在正文补一段「增量更新」说明(可直接增量的底包版本 + 手动包用法)。
    重跑时加 --keep-existing-assets 可跳过已上传的大附件, --no-incremental 可关掉增量包。
"""
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.error
import urllib.request

try:
    import make_incremental_package as mip
except ImportError:  # 被当包导入时
    from . import make_incremental_package as mip  # type: ignore

REPO = 'Jn6661314/ok-ww-cloud'
API = f'https://api.github.com/repos/{REPO}'
RELEASES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'releases')

# git tag -> (release 标题, 目标 commit)
PLAN = [
    ('v1.10.51', 'v1.10.51 · 命运博弈新增「指定寻路对象」——只自动寻路到对象身边，不对话、不进挑战详情、不发起挑战（附 v1.10.50→v1.10.51 手动增量包） / Cube Duel adds a "designated pathfinding target" option that only auto-walks to the chosen opponent without talking, opening challenge details or starting a challenge (manual v1.10.50→v1.10.51 delta zip)', 'HEAD'),
    ('v1.10.50', 'v1.10.50 · 方块对决与飞镖自动开放本地 PC 客户端 + 方块对决云鸣潮出错自动重启 + 修复云鸣潮 900p 串流下隧铠寻路认不出隧铠 + 修复「梦路的异常物件」说明弹窗卡死与云鸣潮自动登录失效（附 v1.10.49→v1.10.50 手动增量包） / Open Cube Duel and Darts auto-play to the local PC client, auto-restart the cloud browser on errors in Cube Duel, fix tunnel-suit detection on 900p cloud streams and real-machine fixes for the tutorial popup hang and cloud auto-login (manual v1.10.49→v1.10.50 delta zip)', 'HEAD'),
    ('v1.10.49', 'v1.10.49 · 命运博弈换成全自动跑图任务并新增「隧铠寻路」（默认 ≥40 米先飞再降落）+ 合入官方 ok-ww v4.0.6（自动主线任务等）+ 云鸣潮排队识别 + 随包收录《飞镖自动对局》插件 + 修复自动主线任务中文显示英文 + 光标改用真实鼠标锁 + 减特征设置去掉整软件自动重启（附 v1.10.48→v1.10.49 手动增量包） / Replace Cube Duel with a full-auto task including a tunnel-suit pathfinding option (mount and fly at ≥40 m), merge upstream ok-ww v4.0.6 (Auto Main Quest and more), recognize cloud queue estimates, bundle the Darts auto-play plugin, fix English Auto Main Quest in a Chinese UI, switch cursor hiding to native pointer lock, and drop whole-app auto restart from stealth settings (manual v1.10.48→v1.10.49 delta zip)', 'HEAD'),
    ('v1.10.48', 'v1.10.48 · 修复独立空间启动链路（旧容器接管 + Job 命名/ready 握手 + 私有桌面回退 + 受限令牌 API 补齐 + 伪装运行时 pywin32 依赖路径）+ 私有运行时镜像加速（附 v1.10.47→v1.10.48 手动增量包） / Fix Isolated Space (Vault) startup chain: stale container takeover, named Job + ready handshake, private desktop fallback, restricted-token APIs, disguised-runtime pywin32 paths, and fast private-runtime mirroring (manual v1.10.47→v1.10.48 delta zip)', 'HEAD'),
    ('v1.10.47', 'v1.10.47 · 独立空间整体打包为可启用/停用的 ok_import 插件 + 新增虚拟机模式启动（VMware/VirtualBox/Hyper-V/QEMU/自定义命令，宿主桥与 dualpc.json 自动适配 VM 网络）+ 修复点安装报 AttributeError + PC 端云鸣潮打开地址自定义（附 v1.10.46→v1.10.47 手动增量包） / Package okww-vault as an enable/disable plugin under ok_import, add a VM launch backend, fix the Install button AttributeError, and allow customizing the PC cloud Wuthering Waves URL (manual v1.10.46→v1.10.47 delta zip)', '91c67245aced66f230680d369046a3d58473b613'),
    ('v1.10.46', 'v1.10.46 · 修复隐藏系统光标无法热生效（设置页切换立即作用到云游戏页面，含刷新/导航保持与真实指针锁降级）+ 独立空间设置页宽高自适应（流式折行、分段说明留空行、输出区随窗口伸缩，不再裁切）（附 v1.10.45→v1.10.46 手动增量包） / Fix cloud system cursor hide hot-reload (applies immediately to the active cloud page, persists across navigation, syncs real pointer lock degradation) and make the Vault settings tab responsive with auto-wrapping flow layout, spaced paragraphs and a stretchable output pane (manual v1.10.45→v1.10.46 delta zip)', 'HEAD'),
    ('v1.10.45', 'v1.10.45 · 新增可选「独立空间」OS 级隔离容器（软件本体自带独立空间启动 okww，游戏留在真机主会话，仅通过本地回环屏幕桥传画面/输入；默认不安装、不改原启动方式；无 Hyper-V/VMware 依赖）+ 合入官方 Cloud Android-UA 浏览器自动启动与内置触控桥（附 v1.10.44→v1.10.45 手动增量包） / Add optional OS-level "Vault" container that runs okww itself in an isolated space while the game stays in the main desktop session, connected only via a loopback screen bridge (opt-in install, no Hyper-V/VMware dependency), plus upstream Cloud Android-UA browser auto-start with built-in touch bridge (manual v1.10.44→v1.10.45 delta zip)', 'HEAD'),
    ('v1.10.44', 'v1.10.44 · 修复《命运博弈》在终焉矩阵等界面误点「重新挑战/开始挑战」+ 自动任务期间真实指针锁临时降为绝对坐标（修矩阵镜头乱转回不正）+ 云页面探活超时/退避加固（附 v1.10.43→v1.10.44 手动增量包） / Fix Cube Duel plugin mis-clicking retry/start buttons outside its battle, temporarily use absolute cursor during one-time cloud tasks to stop pointer-lock camera spin, and harden pointer-lock watcher timeouts/backoff (manual v1.10.43→v1.10.44 delta zip)', 'HEAD'),
    ('v1.10.43', 'v1.10.43 · 修复启动创建快捷方式失效（定制版禁用 pyappify 时被一并跳过）+ 修复启动/停止任务时云鸣潮登录页弹出「返回/刷新/另存为」右键菜单（收尾不再无条件抬起右键 + 页面拦截 contextmenu）（附 v1.10.42→v1.10.43 手动增量包） / Fix startup shortcut creation being skipped in the custom build and the browser right-click menu popping up on the cloud login screen at startup/stop (only release pressed buttons + suppress contextmenu; manual v1.10.42→v1.10.43 delta zip)', 'HEAD'),
    ('v1.10.42', 'v1.10.42 · 手机投屏新增「战斗排轴」开启提示 + 云鸣潮安卓UA改用独立云端设备/窗口（不再误占 NectarLink 手机投屏）+ 修复云鸣潮/投屏刷 4C 战歌重奏选头像目标（如达妮娅）卡在推荐等级页（附 v1.10.41→v1.10.42 手动增量包） / Phone-mirror axis-combat hint, dedicated Cloud Android-UA device/window instead of NectarLink mirror placeholder, and fix 4C weekly avatar targets stuck on the recommended-level page (manual v1.10.41→v1.10.42 delta zip)', 'HEAD'),
    ('v1.10.41', 'v1.10.41 · 全面核查第三方代码使用情况，补齐 Ryshcyn 两个随包 MIT 插件（命运博弈 / 云鸣潮视角锁）的贡献者署名、源码版权头与完整 MIT 许可声明，并补 stealthfw 上游 AGPL 来源声明（附 v1.10.40→v1.10.41 手动增量包） / Audit third-party code usage, restore contributor attribution, source copyright headers and full MIT license texts for the bundled Ryshcyn plugins (Cube Duel / Cloud Pointer Lock), plus stealthfw AGPL upstream notice (manual v1.10.40→v1.10.41 delta zip)', 'HEAD'),
    ('v1.10.40', 'v1.10.40 · 独立被控端支持 UU远程 / Moonlight / ToDesk 三档伪装（进程映像/PE 版本资源与图标/窗口托盘/HTTP 指纹/令牌与日志落点，双机模式页签可选档位；附 v1.10.39→v1.10.40 手动增量包） / Disguise standalone controlled-side host bridge as UU Remote / Moonlight / ToDesk (process image, PE version resource and icon, window/tray, HTTP fingerprint, token/log paths; selectable in Dual-PC tab; manual v1.10.39→v1.10.40 delta zip)', 'HEAD'),
    ('v1.10.39', 'v1.10.39 · 被控端（宿主屏幕桥）拆成独立进程 + 安全加固（不再跑在 ok-ww 进程里，关闭 ok-ww 不中断；附 v1.10.38→v1.10.39 手动增量包） / Standalone controlled-side host bridge process + security hardening (no longer running inside ok-ww; survives ok-ww exit; manual v1.10.38→v1.10.39 delta zip)', 'HEAD'),
    ('v1.10.38', 'v1.10.38 · 单电脑双机完整 UI 与操作全流程教程 + 修复工坊离线代码包缺失（桌面「双机模式」页签 + Web 控制台内嵌设置/预览/教程；附 v1.10.37→v1.10.38 手动增量包） / Full UI and guided workflow for single-PC dual-machine mode + restore missing offline workshop archives (desktop tab + Web console settings/preview/tutorial, manual v1.10.37→v1.10.38 delta zip)', 'HEAD'),
    ('v1.10.37', 'v1.10.37 · 修复单电脑双机宿主屏幕桥损坏（v1.10.32–v1.10.36 成品包里的 host_screen_bridge.py 被 p→y 破坏）+ 宿主本机 ok web / 屏幕桥端到端验证（附 v1.10.36→v1.10.37 手动增量包） / Fix the corrupted single-PC dual-machine host screen bridge in v1.10.32–v1.10.36 packages and verify ok web + screen bridge end to end (manual v1.10.36→v1.10.37 delta zip)', 'HEAD'),
    ('v1.10.36', 'v1.10.36 · 增量更新跨盘 WinError 17 修复 + 重启降级（WinError 5）+ 4C 结束文字强制脱战、拾取白线裁剪 OCR、拾取后强制 ESC→重新挑战（附 v1.10.35→v1.10.36 手动增量包） / Fix cross-drive incremental updates (WinError 17/5), exit 4C combat on end-of-challenge text, crop-OCR pickup after two white lines, and always ESC→rechallenge after pickup (manual v1.10.35→v1.10.36 delta zip)', 'HEAD'),
    ('v1.10.35', 'v1.10.35 · 拾取 OCR 反色兜底 + 移动画面稳定等待（云鸣潮 OCR 优化；附 v1.10.34→v1.10.35 手动增量包） / Inverted-OCR fallback for pickup text and stable-frame wait before phone-mirror OCR; ship v1.10.34→v1.10.35 manual delta zip', 'HEAD'),
('v1.10.34', 'v1.10.34 · 修复 v1.10.31–v1.10.33 整包解压后启动闪退（成品 python 补齐 opencc 等运行库 + CultivationTask 对 opencc 做可选依赖兜底；附 v1.10.33→v1.10.34 手动增量包） / Fix silent startup crash of the v1.10.31–v1.10.33 full packages (install missing opencc/babel/polib runtime packages into the bundled Python, make opencc optional in CultivationTask, ship manual delta zip)', 'HEAD'),
    ('v1.10.33', 'v1.10.33 · 命运博弈失败自动重开修复（变基上游 1.2.5；整条底栏搜「再次挑战」+ 原始 OCR 包含匹配 + 底栏文案判 DEFEAT + 进战清待办；插件页「更新插件」不再覆盖定制增量） / Cube Duel auto-retry after defeat fixed on upstream v1.2.5 (full-width retry search, raw-OCR fallback, defeat detection from retry button, pending cleared on battle entry; plugin updater no longer overwrites the custom build)', 'HEAD'),
    ('v1.10.32', 'v1.10.32 · 投屏自动战斗不再站桩/乱打（切人熔断、队伍栏认不出不盲切、复苏弹窗接住、残血短血条补回、卡提希娅 E 限一次）+ Boss 名字 OCR 反色兜底 + #1992 快速进战与 ESC/重新挑战失误判断 + 单电脑双机（实验性：宿主主屏桥 + ok web 无界面 core） / Projection combat stops standing idle or swinging at the wrong character (switch fuse, no blind switches when the team bar is unreadable, revive popup handled, partial HP bars recovered, Cartethyia E throttled), inverted-OCR fallback for the boss name, fast enter-combat plus ESC / rechallenge mis-input detection (#1992), and an experimental single-PC dual-machine mode (host screen bridge + headless ok web core)', 'HEAD'),
    ('v1.10.31', 'v1.10.31 · 合入官方 v4.0.2+（4C 按头像选 Boss、聚落多选、声骸融合连续确认，含我们被采纳的 #1958/#1967）+ 刷 4C 不吸声骸开关 + 修回被合并盖掉的战斗排轴 / Rebase onto official v4.0.2+ (avatar boss picker, multi-select targets, echo fusion, including our merged #1958/#1967), add a "skip echo absorb" switch, and restore the axis combat loop the merge had overwritten', 'HEAD'),
    ('v1.10.30', 'v1.10.30 · 增量更新在国内真正跑通：被墙也能升，实测 v1.10.26→v1.10.29 只需 29 文件 / 0.95MB，换文件前复核 SHA256 / Incremental updates verified end to end from mainland China: works with GitHub blocked, v1.10.26→v1.10.29 needs just 29 files / 0.95 MB, and staged files are re-verified before applying', 'HEAD'),
    ('v1.10.29', 'v1.10.29 · 周本不再卡「单人挑战」反复重启 + 「聚落重锁」参数对刷 4C 也生效 + 暗场不再把 R 判成冷却 + 投屏副本阵亡改为退本回信标再传送 / Weekly bosses no longer restart the browser forever on the Solo Challenge page, the nest re-lock settings now apply to 4C farming, R is no longer read as cooling down in dark scenes, and a death in a projected domain now exits to the beacon before re-teleporting', 'HEAD'),
    ('v1.10.28', 'v1.10.28 · 关掉任务后不再残留按键（修「自动战斗关了还在乱动」）+ 切人键重合拒发（修「角色代码不匹配、人物乱打」）+ 登录页光标可见（指针锁默认改伪锁定）/ Release stuck inputs when a task stops, refuse overlapping character-switch keys (fixes wrong-character combos) and keep the cursor visible on login pages (default pointer lock is now fake)', 'HEAD'),
    ('v1.10.27', 'v1.10.27 · 修复手机投屏战斗中一切人就崩（android_confirm_switch 缺失导致 AttributeError，已实机复验切人轮转）+ 云·鸣潮安卓UA 通道接入 / Fix the projection combat crash on every character switch (missing android_confirm_switch raised AttributeError; live-verified switch rotation) and land the Cloud WuWa Android-UA channel', 'HEAD'),
    ('v1.10.25', 'v1.10.25 · 战斗加「顶部 Boss 名字条」兜底（开关，默认关，已实机验证）+ 补上 v1.10.24 漏进包的投屏模块 + 《命运博弈》插件失败自动重开 / Opt-in boss-banner fallback to stop premature combat exits (verified on a real cloud session), restore the two projection modules v1.10.24 missed, and auto-retry after a loss in the bundled Cube Duel plugin', 'HEAD'),
    ('v1.10.24', 'v1.10.24 · 战斗期间浏览器按键可配置连发（修「按键掉包」）+ 修好网盘分享链接被截断导致的 404（客户端拦截断地址、发版前实网检查）/ Repeat browser key presses during combat to fix dropped inputs, and fix the 404 from truncated cloud-drive share links (client-side guard + pre-release live link check)', 'HEAD'),
    ('v1.10.23', 'v1.10.23 · 插件合并版：随包收录社区插件《命运博弈》(方块对决自动对局) + 《云鸣潮视角锁》并入本体三档指针锁并支持运行中切档（鸣谢 Ryshcyn）/ Plugin merge: bundle the community "Cube Duel auto-play" plugin and fold the Cloud pointer-lock plugin into the built-in three-tier lock with live switching (credits: Ryshcyn)', 'HEAD'),
    ('v1.10.22', 'v1.10.22 · 培养页真正翻到底（拖动幅度 76%、9 轮预算、页面不再变化才判定到底）/ Make the cultivation page scroll all the way down: 76% drag distance, 9 scroll rounds, stop only when the page stops changing', 'HEAD'),
    ('v1.10.21', 'v1.10.21 · 修复刷共鸣者材料列表翻不动（云游戏滚轮按格拆分 + 拖动兜底），同时带上云鸣潮自动重启卡死修复 / Fix the cultivation material list not scrolling on cloud play (per-notch wheel dispatch + drag fallback), together with the cloud auto-restart hang fix', 'HEAD'),
    ('v1.10.20', 'v1.10.20 · 修复云鸣潮自动重启卡死（关闭/启动/恢复全链路硬上限 + 强杀僵死浏览器）/ Fix the cloud auto-restart hang: hard timeouts on close/launch/recovery and force-kill of stuck browsers', 'HEAD'),
    ('v1.10.19', 'v1.10.19 · 修复「关闭隐藏系统鼠标光标仍然隐藏」（真实锁定与隐藏开关联动，关闭则降级绝对坐标）+ 刷 4C 云鸣潮异常自动重启（传送模式）+ 上游 PR 状态 / Fix the hide-cursor switch being ignored under real pointer lock (real lock now degrades to absolute coordinates when hidden is off), auto-restart the cloud browser when 4C farming fails in teleport mode, upstream PR status', 'HEAD'),
    ('v1.10.18', 'v1.10.18 · 合入官方 ok-ww v4.0.1（ok-script 3.0.34）+ 移除已结束的 3.8 活动任务（GalGame/拉海洛方块）+ 修复日常与养成三处缺陷 / Sync official ok-ww v4.0.1 (ok-script 3.0.34), drop expired 3.8 events (GalGame / Rahai Blocks), fix daily-task and cultivation bugs', 'HEAD'),
    ('v1.10.17', 'v1.10.17 · 锁定鼠标模式默认改为「真实锁定」，云鸣潮游戏内光标消失（三档可选：真实锁定/绝对坐标/伪锁定） / Default pointer lock mode to real lock: the cloud WuWa in-game cursor is gone; three selectable modes', 'HEAD'),
    ('v1.10.16', 'v1.10.16 · 修复定制版启动后主界面空白（主窗保持可合成/可采集，不再被排除出捕获）/ Fix blank main UI after launch (main window kept compositable and not capture-excluded)', 'HEAD'),
    ('v1.10.15', 'v1.10.15 · 修复整包工坊离线代码包缺失导致导入队伍报错（种子铺入运行目录 + repo 只读副本回退）/ Fix missing offline workshop archives in the full build causing team import failure (seed laid into runtime + repo read-only fallback)', 'HEAD'),
    ('v1.10.14', 'v1.10.14 · 修复防封版主窗口掉出任务栏/只能从托盘找回 + 增量索引迁移到独立更新仓 / Fix stealth main window dropping off the taskbar (keep-taskbar registration); move incremental index to the dedicated updates repo', 'HEAD'),
    ('v1.10.13', 'v1.10.13 · 云游戏光标隐藏默认关闭 + 上游三 PR 审阅回填（光标还原健壮性 / 唯一临时文件 / Win10 设备发现）+ 深塔放行云游戏 / Cloud cursor hide off by default, backport three upstream PR review fixes (revert robustness, unique temp files, Win10 device discovery), allow cloud browser in deep tower', 'HEAD'),
    ('v1.10.12', 'v1.10.12 · 真正落实云游戏光标隐藏（页面层注入修复）+ ok 主窗口光标恢复 + 配队计算修复 + COCO 战斗默认关闭 / Actually hide cloud-game cursor (fixed page-level injection), restore main-window cursor, fix endgame team calculation, default-off COCO Battle', 'HEAD'),
    ('v1.10.11', 'v1.10.11 · 修复云游戏画面系统鼠标箭头隐藏不了（页面层 cursor:none 注入） / Fix cloud-game system cursor not hiding (page-level cursor:none injection)', 'HEAD'),
    ('v1.10.10', 'v1.10.10 · 云游戏中键停止/光标恢复 + 配置导入原子写 + Win10 云游戏启动 / Harden middle-click stop & cursor restore, atomic config restore, Win10 cloud startup', 'HEAD'),
    ('v1.10.9', 'v1.10.9 · 导入导出加固 + Win10 云游戏设备显示 + 深度融合官方加固 / Harden config import/export, show cloud device on Win10, deep-merge upstream fixes', 'HEAD'),
    ('v1.10.8', 'v1.10.8 · 修复设置页空白 + 去重备份页签 + 深度融合官方 v3.8.32-35 加固 / Fix blank Settings page, dedupe backup tab, deep-merge official v3.8.32-35 hardening', 'HEAD'),
    ('v1.10.7', 'v1.10.7 · 云鸣潮光标/转向设置 + 聚落耐心 + 配置备份进设置 + 官方 v3.8.35 增量 / Cloud cursor & camera settings, nest patience, config backup in settings, official v3.8.35 merge', 'HEAD'),
    ('v1.10.6', 'v1.10.6 · 修复「配置备份/迁移」导出空包（working 目录定位错误） / Fix empty config export (wrong working dir)', 'HEAD'),
    ('v1.10.5', 'v1.10.5 · 设置页一键导出/导入账号配置（含浏览器登录态）+ 修复云游戏防封半装状态 / One-click config export/import (incl. browser login state) + fix cloud-play half-disabled stealth state', 'HEAD'),
    ('v1.10.4', 'v1.10.4 · 基础防封默认开启（stealthfw 防封层 + 影子运行时，支持热切换与一键重启） / Basic stealth enabled by default (stealthfw + shadow runtime, with hot-switch and one-click restart)', 'HEAD'),
    ('v1.10.3', 'v1.10.3 · 修复投屏锁定模板导致所有任务崩溃的 bug（模板移出 feature 目录） / Fix all-tasks crash caused by phone-mirror template in the feature folder', 'HEAD'),
    ('v1.10.2', 'v1.10.2 · 新增 COCO 战斗开关（插件式启停，关闭后回退原版战斗逻辑） / Add COCO Battle switch (plugin-style on/off; off restores original combat)', 'HEAD'),
    ('v1.10.1', 'v1.10.1 · 手机投屏增量修复补丁版：角色专属战斗、校准与大招/索敌/吸收修复；同版本号不提示更新的修正 / Phone-mirror incremental fixes: role-specific combat, calibration, liberation/target/pickup fixes; fixes same-version update not prompting', 'HEAD'),
    ('v1.10.0', 'v1.10.0 · 手机投屏刷4C全链路（书页OCR/等级+单人挑战/编队自学习/大招盲点/吸收循环）与画面区定位假成功修复（部分实机验证） / Phone-mirror 4C farming end to end (book OCR, level+solo, team self-learning, burst taps, echo absorb, looping) and failed-locator retry fix (partially in-game verified)', 'HEAD'),
    ('v1.9.9', 'v1.9.9 · 手机投屏集中修复：设备在线状态、刷4C兼容、编队识别/写回、先截全屏再定位画面区（大部分未实机验证） / Phone mirroring fixes: device online status, 4C echo farming, team detect/write-back, full-screen-first picture-area locator (mostly no in-game test)', 'HEAD'),
    ('v1.9.8', 'v1.9.8 · 云游戏宏收手复检当帧确认脱战，修复无敌人仍空挥（未实机验证） / Fix cloud combat attacking after enemies are gone with same-frame re-check on macro release (no in-game test)', 'HEAD'),
    ('v1.9.7', 'v1.9.7 · 修复工坊持宏轴无敌人仍继续攻击（框架层宏收手后强制战斗复检，未实机验证） / Fix workshop macro teams attacking after enemies are gone (framework-level forced combat re-check, no in-game test)', 'HEAD'),
    ('v1.9.6', 'v1.9.6 · 在线增量更新上线（manifest 清单 + GitHub/国内中转双源，未实机验证） / Online incremental updates (manifest + GitHub/domestic mirror sources, no live verification)', 'HEAD'),
    ('v1.9.5', 'v1.9.5 · 接入 coco 终焉矩阵/冥歌海墟自动打本执行层（三大玩法执行层齐备，未实机验证） / Integrate coco endgame executors for Matrix and Wastes (all three modes now have executors, no in-game test)', 'HEAD'),
    ('v1.9.4', 'v1.9.4 · 合入官方 v3.8.25-v3.8.28 + ok-script 3.0.27b1 CDP 抓帧 + 兑换码节流 + 程序内检查更新改为本仓库 Releases（未实机验证） / Upstream v3.8.25-v3.8.28, ok-script 3.0.27b1 with CDP capture, redemption cooldown and in-app update check from our own Releases (no in-game test)', 'HEAD'),
    ('v1.9.3', 'v1.9.3 · 深塔执行层垂直切片 + 减特征四层开关搬进 UI + 云游戏设置并入设置菜单并可搜索（未实机验证） / Deep-tower executor slice, UI switches for feature-reduction layers and searchable cloud settings (no in-game test)', 'HEAD'),
    ('v1.9.2', 'v1.9.2 · 云游戏兼容模式 + 自动打本配队规划 + coco 工坊 31 队（未注册打本任务、未实机验证） / Cloud compat mode, endgame team planning and coco workshop seed (no dungeon tasks, no in-game test)', 'HEAD'),
    ('v1.9.1', 'v1.9.1 · 合入官方 v3.8.24 + 工坊离线快照扩到 57 队/94 配置（手机投屏仍未完成） / Rebase onto v3.8.24 and expand offline workshop to 57 teams/94 codes (phone mirroring still incomplete)', 'HEAD'),
    ('v1.9.0', 'v1.9.0 · 合入官方 v3.8.21 + 默认关闭的低侵入减特征层（手机投屏仍未完成） / Rebase onto v3.8.21 and add an opt-in low-intrusion feature-reduction layer (phone mirroring still incomplete)', 'HEAD'),
    ('v1.8.39', 'v1.8.39 · 手机投屏在线刷新修复 + 战斗划屏/无音区点击修正（手机投屏仍未完成） / Fix mirror online refresh, combat swipes and Tacet clicks (phone mirroring still incomplete)', 'HEAD'),
    ('v1.8.38', 'v1.8.38 · 投屏菜单合并与低清战斗识别适配（手机投屏仍未完成） / Merged mirror menu and low-res combat recognition (phone mirroring still incomplete)', 'HEAD'),
    ('v1.8.37', 'v1.8.37 · 修云游戏切换与无音区卡死 / Fix cloud switching and Tacet realm stalls', 'HEAD'),
    ('v1.8.36', 'v1.8.36 · 合入官方 v3.8.19 基线 / Rebase onto upstream v3.8.19', 'HEAD'),
    ('v1.8.35', 'v1.8.35 · 云鸣潮任务栏 OCR 防日常卡死 + 手机投屏输入/设备一致性 / Cloud quest progress OCR, unified mirror input and desktop device', 'HEAD'),
    ('v1.8.34', 'v1.8.34 · 修复云鸣潮「任务标记还在、自动战斗却停了」 / Fix cloud combat stopping while the quest marker is still there', 'HEAD'),
    ('v1.8.33', 'v1.8.33 · 手机投屏用上手动编队 + 内置端跟手度优化 + 设备列表秒出 / Manual team setup for mirroring, lower built-in latency, instant device list', 'HEAD'),
    ('v1.8.32', 'v1.8.32 · 修投屏触点偏移 + 偏移校准/持久化 + 桌面端校准画面 + 工坊离线包 + 每日任务三处崩溃 / Mirror touch offset, calibration and persistence, desktop preview, offline workshop archives, three Daily Task crashes fixed', 'HEAD'),
    ('v1.8.31', 'v1.8.31 · 修好 NectarLink 桌面投屏窗口被当成 PC（按键走手机键位表变投屏点击）/ Fix the NectarLink desktop mirror being treated as a PC', 'HEAD'),
    ('v1.8.30', 'v1.8.30 · 手机投屏：修好「点开始没反应」和画面越来越卡，补齐斩杀/索拉指南/先约电台触点 / Phone mirroring: fix "won\'t start" and growing lag, add break / guidebook / battle-pass touch points', 'HEAD'),
    ('v1.8.29', 'v1.8.29 · 关掉 ok-ww 后投屏内核不再残留 + 手动关闭按钮 / Mirroring engine no longer lingers after ok-ww exits', 'HEAD'),
    ('v1.8.28', 'v1.8.28 · 修好配对没二维码 / 任务启动报错 / Win10 云游戏闪退 + 新成品包 / Fix pairing, startup crash and Win10 cloud crash, new ready-to-run build', 'HEAD'),
    ('v1.8.27', 'v1.8.27 · 基线升到官方 v3.8.18 + 修掉上游评审的 7 个问题 + 解压即用的成品包 / Rebase onto v3.8.18, fix the 7 review findings, ship a ready-to-run build', 'HEAD'),
    ('v1.8.26', 'v1.8.26 · 手机投屏：按键变触点（键位校准）+ 电脑上能看手机画面 / Keys become touches (calibratable) and a preview window', 'HEAD'),
    ('v1.8.25', 'v1.8.25 · 手机投屏能连上但启动不了（抓屏通道异步连，框架问得太早）/ Fix "connected but cannot start": the capture channel connected a few ms too late', 'HEAD'),
    ('v1.8.24', 'v1.8.24 · 手机投屏连不上：手机端把「这台设备的自动重连」关掉了 / The phone turned reconnecting off for this device', 'HEAD'),
    ('v1.8.23', 'v1.8.23 · 修好手机投屏启动不了（内核等手机上线，不再秒退）/ Fix the mirroring engine quitting right after start', 'HEAD'),
    ('v1.8.22', 'v1.8.22 · 修好配对二维码（之前根本没码）/ Fix the pairing QR code', 'HEAD'),
    ('v1.8.21', 'v1.8.21 · 两个手机投屏菜单合成一个（内置引擎/桌面端）/ One phone-mirroring menu, engine or desktop', 'HEAD'),
    ('v1.8.20', 'v1.8.20 · 内置投屏引擎（不再需要 NectarLink 桌面端）/ Built-in mirroring engine, no NectarLink desktop app', 'HEAD'),
    ('v1.8.19', 'v1.8.19 · 手机投屏(NectarLink)驱动真机玩鸣潮（取代 MuMu）/ Drive a real phone via NectarLink mirroring', 'HEAD'),
    ('v1.8.18', 'v1.8.18 · 修复 MuMu 战斗切人永远只切 1 号位（编队识别抖动）/ Fix MuMu switching stuck on slot 1', 'HEAD'),
    ('v1.8.17', 'v1.8.17 · 修复开了远控窗口模式但设备下拉还是 PC 客户端 / Fix stream-window device dropdown', 'HEAD'),
    ('v1.8.16', 'v1.8.16 · MuMu 方块改用落点预览视觉闭环（不再猜触控坐标）/ Blocks drag via visual servo', 'HEAD'),
    ('v1.8.15', 'v1.8.15 · MuMu 方块拖拽改用 IPC 触控（修复 x/y 落点大幅偏移）/ Blocks drag via MuMu IPC touch', 'HEAD'),
    ('v1.8.14', 'v1.8.14 · MuMu 方块拖拽改用 input motionevent（修复落点错位）/ Blocks drag via input motionevent', 'HEAD'),
    ('v1.8.13', 'v1.8.13 · MuMu 方块旋转改走可配置键位映射键 / MuMu Blocks rotation via configurable keymap key', 'HEAD'),
    ('v1.8.12', 'v1.8.12 · MuMu 拉海洛方块真双指触控(一指旋转+一指拖方块) / MuMu Rahai Blocks two-finger touch', 'HEAD'),
    ('v1.8.11', 'v1.8.11 · 修复鸣潮已启动但 MuMu 报"未连接" / Fix MuMu "not connected" while game is running', 'HEAD'),
    ('v1.8.10', 'v1.8.10 · 修复首次进配置页不显示账号按钮 + MuMu 设备列表加载慢 / Fix account buttons on first config open + slow MuMu device list', 'HEAD'),
    ('v1.8.9', 'v1.8.9 · 修复云鸣潮战斗中误判脱战、敌人没打完就停 / Fix cloud combat stopping mid-fight', 'HEAD'),
    ('v1.8.8', 'v1.8.8 · 云鸣潮战斗奖励副本出错后现场续打、不重进 / Resume the reward dungeon in place after a cloud error', 'HEAD'),
    ('v1.8.7', 'v1.8.7 · 聚落锁敌兜底 + Moonlight 远控预设 / Settlement lock-on fallback and Moonlight preset', 'HEAD'),
    ('v1.8.6', 'v1.8.6 · 修复重启任务偶尔丢账号登录态 / Fix cloud login lost after task restart', 'HEAD'),
    ('v1.8.5', 'v1.8.5 · 两套 Agent 安装提示词：云鸣潮定制 / 真双机版 / Two install prompts: cloud-custom and true dual-PC', 'HEAD'),
    ('v1.8.4', 'v1.8.4 · 修复启动即崩(MuMu 配置改名漏改引用) / Fix startup crash from stale MuMu config name', 'HEAD'),
    ('v1.8.3', 'v1.8.3 · 钉住版本 tag，挡住启动器 checkout -f 还原定制 / Pin the version tag so the launcher cannot revert the customizations', 'HEAD'),
    ('v1.8.2', 'v1.8.2 · 修掉启动器版本号不同步(显示 3.8.14) / Sync launcher version to config.py', 'HEAD'),
    ('v1.8.1', 'v1.8.1 · 修正远控/串流窗口入口位置 + 配置名含斜杠 / Fix remote-window page entry & slash in config names', 'HEAD'),
    ('v1.8.0', 'v1.8.0 · 试验性：把远控/串流软件窗口当作 PC 设备 / Experimental: remote-control & streaming windows as a PC device', 'HEAD'),
    ('v1.7.0', 'v1.7.0 · MuMu / 安卓模拟器支持合并回官方 v3.8.15 基线 / Merge MuMu support into official v3.8.15', 'HEAD'),
    ('v1.6.0', 'v1.6.0 · 以官方 v3.8.15 为基线重建 + 无尽模式 / Rebase onto official v3.8.15 with Endless Mode', 'HEAD'),
    ('v1.0.0', 'v1.0.0 · 云鸣潮定制补丁集首次发布 / First release of the Wuthering Waves cloud patch set', '848e78c'),
    ('v1.0.1', 'v1.0.1 · Agent 一键安装提示词 / Agent-Assisted Install Prompt', '1c9ecb1'),
    ('v1.1.0', 'v1.1.0 · 故障方块机制 / 云 UID 遮罩 / 通关后卡住修复 / ADB 设备入口', '4e2cb3b'),
    ('v1.2.0', 'v1.2.0 · 云战斗工坊修复 / 无怪物自动退出 / Win10 云鸣潮 / 触屏键位补全', 'cfdb185'),
    ('v1.3.0', 'v1.3.0 · 同步上游 v3.8.14（WebRTC）/ 安卓触屏模式层 / MCP 端口自适应', '5c91687'),
    ('v1.4.0', 'v1.4.0 · 安卓独立每日任务 / 大世界判定 / 黑帧与断线弹窗处理 / 索拉指南定位', 'ade8d15'),
    ('v1.5.0', 'v1.5.0 · 梦魇聚落传送按钮 OCR / 登录黑屏冗余等待 / 安卓启动拉起鸣潮', '8ccfedf'),
    ('v1.5.1', 'v1.5.1 · 修复全新安装装不全导致的启动失败 / Fix fresh install missing most files', 'HEAD'),
    ('v1.5.2', 'v1.5.2 · 修复 MuMu/安卓端无法自动战斗 / Fix MuMu Android auto-combat crash', '2463fd3'),
    ('v1.5.3', 'v1.5.3 · 修复 MuMu 手动锁定后仍不战斗 / Fix MuMu still not fighting after target lock', 'dd2ba22'),
    ('v1.5.4', 'v1.5.4 · 修复 MuMu 切人卡死导致打着打着停 / Fix MuMu combat stalling on character switch', 'c986d31'),
    ('v1.5.5', 'v1.5.5 · 修复 MuMu 掉线弹窗卡住不动 / Fix MuMu freeze on disconnect dialog', 'a3849be'),
    ('v1.5.6', 'v1.5.6 · 修复 MuMu 重击长按 mouse_down 崩溃 / Fix MuMu crash on heavy attack', '0fafa52'),
    ('v1.5.7', 'v1.5.7 · 修复 MuMu 手游端锁敌也不打 / Fix MuMu mobile combat doing nothing', 'cb44f95'),
    ('v1.5.8', 'v1.5.8 · 修复 MuMu 打着打着停 / 按编队识别队伍 / AutoCombatTask 兼容', 'HEAD'),
    ('v1.5.9', 'v1.5.9 · 修复 MuMu 无法谐振破坏（识别提示图标并点击）/ Fix MuMu Resonance Break (detect and tap the prompt)', 'HEAD'),
    ('v1.5.10', 'v1.5.10 · 修复 MuMu 打着打着不打了（重锁定耐心/重试/黑帧保护）/ Fix MuMu combat stopping unexpectedly (patient retarget, retry, black-frame guard)', 'HEAD'),
    ('v1.5.11', 'v1.5.11 · 修复 MuMu 切人（只用 1/2 键 / 动态映射 / 发键后核实）/ Fix MuMu character switching (keys 1/2 only, dynamic mapping, post-press verification)', 'HEAD'),
    ('v1.5.12', 'v1.5.12 · 修复声骸副本炸每日任务 + 队伍识别以编队为准 / Fix Tacet crash killing daily task + formation-based team identification', 'HEAD'),
    ('v1.5.21', 'v1.5.21 · 云游戏 UID 遮罩兼容 WebRTC 捕获 / Cloud UID cover: WebRTC capture compatibility', 'HEAD'),
    ('v1.5.20', 'v1.5.20 · 拉海洛方块走棋搜索组合爆炸修复(无尽4块托盘卡死) / Rahai Blocks: fix move-search explosion (endless 4-tile tray freeze)', 'v1.5.21^'),
    ('v1.5.19', 'v1.5.19 · 无尽模式直启兜底 + 云游戏卡死修复 / Endless direct-start fallback + cloud game hang fix', 'v1.5.20^'),
    ('v1.5.18', 'v1.5.18 · 拉海洛方块直接支持无尽模式 / Rahai Blocks: full Endless Mode support', 'v1.5.19^'),
    ('v1.5.17', 'v1.5.17 · MuMu 三项修复: 活跃行迹/拉海洛方块/自动战斗与掉线 / MuMu fixes: activity trace, Rahai Blocks, auto combat & disconnect', 'v1.5.18^'),
    ('v1.5.16', 'v1.5.16 · 拉海洛方块支持关卡详情页直接开始 / Rahai Blocks: start directly from stage details page', 'HEAD'),
    ('v1.5.15', 'v1.5.15 · 爱弥斯轮转修复: 变奏入场必出招 / Aemeath rotation fix: always perform on intro', 'HEAD'),
    ('v1.5.14', 'v1.5.14 · 修复 v1.5.13 识别环节 AttributeError 错误风暴 / Fix AttributeError error storm in v1.5.13 team detection', 'HEAD'),
    ('v1.5.13', 'v1.5.13 · 安卓编队锁定 + 协奏环（延奏）识别修复 / Android formation lock + concerto ring (outro) fix', 'HEAD'),
]


# tag -> [(本地文件, 附件显示名)]; 只在发布时上传, 同名附件已存在会先删后传(幂等)。
# 路径相对仓库根目录, 允许 ../ 指到仓库外(成品包不放进 git)。
ASSETS = {
    'v1.10.51': [
        ('F:/WorkBuddy/2026-11-22-11-14-04/_pkg/ok-ww-custom-v1.10.51-full.7z',
         'ok-ww-custom-v1.10.51-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.50': [
        ('F:/WorkBuddy/2026-11-22-11-14-04/_pkg/ok-ww-custom-v1.10.50-full.7z',
         'ok-ww-custom-v1.10.50-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.49': [
        ('F:/WorkBuddy/2026-11-22-11-14-04/_pkg/ok-ww-custom-v1.10.49-full.7z',
         'ok-ww-custom-v1.10.49-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.48': [
        ('../_pkg/ok-ww-custom-v1.10.48-full.7z', 'ok-ww-custom-v1.10.48-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.47': [
        ('../_pkg/ok-ww-custom-v1.10.47-full.7z', 'ok-ww-custom-v1.10.47-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.46': [
        ('../_pkg/ok-ww-custom-v1.10.46-full.7z', 'ok-ww-custom-v1.10.46-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.45': [
        ('../_pkg/ok-ww-custom-v1.10.45-full.7z', 'ok-ww-custom-v1.10.45-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.44': [
        ('../_pkg/ok-ww-custom-v1.10.44-full.7z', 'ok-ww-custom-v1.10.44-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.43': [
        ('../_pkg/ok-ww-custom-v1.10.43-full.7z', 'ok-ww-custom-v1.10.43-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.42': [
        ('../_pkg/ok-ww-custom-v1.10.42-full.7z', 'ok-ww-custom-v1.10.42-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.41': [
        ('../_pkg/ok-ww-custom-v1.10.41-full.7z', 'ok-ww-custom-v1.10.41-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.40': [
        ('../_pkg/ok-ww-custom-v1.10.40-full.7z', 'ok-ww-custom-v1.10.40-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.39': [
        ('../_pkg/ok-ww-custom-v1.10.39-full.7z', 'ok-ww-custom-v1.10.39-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.38': [
        ('../_pkg/ok-ww-custom-v1.10.38-full.7z', 'ok-ww-custom-v1.10.38-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.37': [
        ('../_pkg/ok-ww-custom-v1.10.37-full.7z', 'ok-ww-custom-v1.10.37-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.36': [
        ('../_pkg/ok-ww-custom-v1.10.36-full.7z', 'ok-ww-custom-v1.10.36-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.35': [
        ('../_pkg/ok-ww-custom-v1.10.35-full.7z', 'ok-ww-custom-v1.10.35-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.34': [
        ('../_pkg/ok-ww-custom-v1.10.34-full.7z', 'ok-ww-custom-v1.10.34-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.33': [
        ('../_pkg/ok-ww-custom-v1.10.33-full.7z', 'ok-ww-custom-v1.10.33-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.32': [
        ('../_pkg/ok-ww-custom-v1.10.32-full.7z', 'ok-ww-custom-v1.10.32-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.31': [
        ('../_pkg/ok-ww-custom-v1.10.31-full.7z', 'ok-ww-custom-v1.10.31-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.30': [
        ('../_pkg/ok-ww-custom-v1.10.30-full.7z', 'ok-ww-custom-v1.10.30-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.29': [
        ('../_pkg/ok-ww-custom-v1.10.29-full.7z', 'ok-ww-custom-v1.10.29-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.28': [
        ('../_pkg/ok-ww-custom-v1.10.28-full.7z', 'ok-ww-custom-v1.10.28-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.25': [
        ('../_pkg/ok-ww-custom-v1.10.25-full.7z', 'ok-ww-custom-v1.10.25-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.24': [
        ('../_pkg/ok-ww-custom-v1.10.24-full.7z', 'ok-ww-custom-v1.10.24-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.23': [
        ('../_pkg/ok-ww-custom-v1.10.23-full.7z', 'ok-ww-custom-v1.10.23-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.22': [
        ('../_pkg/ok-ww-custom-v1.10.22-full.7z', 'ok-ww-custom-v1.10.22-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.21': [
        ('../_pkg/ok-ww-custom-v1.10.21-full.7z', 'ok-ww-custom-v1.10.21-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.20': [
        ('../_pkg/ok-ww-custom-v1.10.20-full.7z', 'ok-ww-custom-v1.10.20-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.19': [
        ('../_pkg/ok-ww-custom-v1.10.19-full.7z', 'ok-ww-custom-v1.10.19-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.18': [
        ('../_pkg/ok-ww-custom-v1.10.18-full.7z', 'ok-ww-custom-v1.10.18-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.17': [
        ('../_pkg/ok-ww-custom-v1.10.17-full.7z', 'ok-ww-custom-v1.10.17-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.16': [
        ('../_pkg/ok-ww-custom-v1.10.16-full.7z', 'ok-ww-custom-v1.10.16-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.15': [
        ('../_pkg/ok-ww-custom-v1.10.15-full.7z', 'ok-ww-custom-v1.10.15-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.14': [
        ('../_pkg/ok-ww-custom-v1.10.14-full.7z', 'ok-ww-custom-v1.10.14-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.13': [
        ('../_pkg/ok-ww-custom-v1.10.13-full.7z', 'ok-ww-custom-v1.10.13-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.12': [
        ('../_pkg/ok-ww-custom-v1.10.12-full.7z', 'ok-ww-custom-v1.10.12-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.11': [
        ('../_pkg/ok-ww-custom-v1.10.11-full.7z', 'ok-ww-custom-v1.10.11-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.10': [
        ('../_pkg/ok-ww-custom-v1.10.10-full.7z', 'ok-ww-custom-v1.10.10-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.9': [
        ('../_pkg/ok-ww-custom-v1.10.9-full.7z', 'ok-ww-custom-v1.10.9-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.8': [
        ('../_pkg/ok-ww-custom-v1.10.8-full.7z', 'ok-ww-custom-v1.10.8-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.7': [
        ('../_pkg/ok-ww-custom-v1.10.7-full.7z', 'ok-ww-custom-v1.10.7-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.6': [
        ('../_pkg/ok-ww-custom-v1.10.6-full.7z', 'ok-ww-custom-v1.10.6-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.5': [
        ('../_pkg/ok-ww-custom-v1.10.5-full.7z', 'ok-ww-custom-v1.10.5-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.4': [
        ('../_pkg/ok-ww-custom-v1.10.4-full.7z', 'ok-ww-custom-v1.10.4-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.3': [
        ('../_pkg/ok-ww-custom-v1.10.3-full.7z', 'ok-ww-custom-v1.10.3-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.2': [
        ('../_pkg/ok-ww-custom-v1.10.2-full.7z', 'ok-ww-custom-v1.10.2-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.1': [
        ('../_pkg/ok-ww-custom-v1.10.1-full.7z', 'ok-ww-custom-v1.10.1-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.10.0': [
        ('../_pkg/ok-ww-custom-v1.10.0-full.7z', 'ok-ww-custom-v1.10.0-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.9.9': [
        ('../_pkg/ok-ww-custom-v1.9.9-full.7z', 'ok-ww-custom-v1.9.9-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.9.8': [
        ('../_pkg/ok-ww-custom-v1.9.8-full.7z', 'ok-ww-custom-v1.9.8-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.9.7': [
        ('../_pkg/ok-ww-custom-v1.9.7-full.7z', 'ok-ww-custom-v1.9.7-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.9.6': [
        ('../_pkg/ok-ww-custom-v1.9.6-full.7z', 'ok-ww-custom-v1.9.6-full.7z'),
        ('dist/update-manifest.json', 'update-manifest.json'),
    ],
    'v1.9.5': [
        ('../_pkg/ok-ww-custom-v1.9.5-full.7z', 'ok-ww-custom-v1.9.5-full.7z'),
    ],
    'v1.9.4': [
        ('../_pkg/ok-ww-custom-v1.9.4-full.7z', 'ok-ww-custom-v1.9.4-full.7z'),
    ],
    'v1.9.3': [
        ('../_pkg/ok-ww-custom-v1.9.3-full.7z', 'ok-ww-custom-v1.9.3-full.7z'),
    ],
    'v1.9.2': [
        ('../_pkg/ok-ww-custom-v1.9.2-full.7z', 'ok-ww-custom-v1.9.2-full.7z'),
    ],
    'v1.9.1': [
        ('../_pkg/ok-ww-custom-v1.9.1-full.7z', 'ok-ww-custom-v1.9.1-full.7z'),
    ],
    'v1.9.0': [
        ('../_pkg/ok-ww-custom-v1.9.0-full.7z', 'ok-ww-custom-v1.9.0-full.7z'),
    ],
    'v1.8.39': [
        ('../_pkg/ok-ww-custom-v1.8.39-full.7z', 'ok-ww-custom-v1.8.39-full.7z'),
    ],
    'v1.8.38': [
        ('../_pkg/ok-ww-custom-v1.8.38-full.7z', 'ok-ww-custom-v1.8.38-full.7z'),
    ],
    'v1.8.37': [
        ('../_pkg/ok-ww-custom-v1.8.37-full.7z', 'ok-ww-custom-v1.8.37-full.7z'),
    ],
    'v1.8.36': [
        ('../_pkg/ok-ww-custom-v1.8.36-full.7z', 'ok-ww-custom-v1.8.36-full.7z'),
    ],
    'v1.8.35': [
        ('../_pkg/ok-ww-custom-v1.8.35-full.7z', 'ok-ww-custom-v1.8.35-full.7z'),
    ],
    'v1.8.34': [
        ('../_pkg/ok-ww-custom-v1.8.34-full.7z', 'ok-ww-custom-v1.8.34-full.7z'),
    ],
    'v1.8.33': [
        ('../_pkg/ok-ww-custom-v1.8.33-full.7z', 'ok-ww-custom-v1.8.33-full.7z'),
    ],
    'v1.8.32': [
        ('../_pkg/ok-ww-custom-v1.8.32-full.7z', 'ok-ww-custom-v1.8.32-full.7z'),
    ],
    'v1.8.31': [
        ('../_pkg/ok-ww-custom-v1.8.31-full.7z', 'ok-ww-custom-v1.8.31-full.7z'),
    ],
    'v1.8.30': [
        ('../_pkg/ok-ww-custom-v1.8.30-full.7z', 'ok-ww-custom-v1.8.30-full.7z'),
    ],
    'v1.8.29': [
        ('../_pkg/ok-ww-custom-v1.8.29-full.7z', 'ok-ww-custom-v1.8.29-full.7z'),
    ],
    'v1.8.28': [
        ('../_pkg/ok-ww-custom-v1.8.28-full.7z', 'ok-ww-custom-v1.8.28-full.7z'),
    ],
    'v1.8.27': [
        ('../_pkg/ok-ww-custom-v1.8.27-full.7z', 'ok-ww-custom-v1.8.27-full.7z'),
    ],
}

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UPLOAD_TIMEOUT = 1800  # 几百 MB 的附件, 别用默认 60 秒


def upload_asset(release_id, token, local_path, asset_name):
    """流式上传一个附件; 同名已存在时先删再传, 保证可重复执行。"""
    status, existing = api('GET', f'/releases/{release_id}/assets?per_page=100', token)
    if status == 200 and isinstance(existing, list):
        for item in existing:
            if item.get('name') == asset_name:
                st, _ = api('DELETE', f"/releases/assets/{item['id']}", token)
                print(f'[asset] 删除同名旧附件 {asset_name}: {st}')

    size = os.path.getsize(local_path)
    url = (f'https://uploads.github.com/repos/{REPO}/releases/{release_id}'
           f'/assets?name={urllib.parse.quote(asset_name)}')
    started = time.time()
    with open(local_path, 'rb') as fh:
        req = urllib.request.Request(url, data=fh, method='POST')
        req.add_header('Authorization', f'Bearer {token}')
        req.add_header('Accept', 'application/vnd.github+json')
        req.add_header('X-GitHub-Api-Version', '2022-11-28')
        req.add_header('User-Agent', 'ok-ww-cloud-release-tool')
        req.add_header('Content-Type', 'application/octet-stream')
        req.add_header('Content-Length', str(size))
        try:
            with urllib.request.urlopen(req, timeout=UPLOAD_TIMEOUT) as resp:
                code = resp.status
                body = resp.read().decode('utf-8', 'replace')
        except urllib.error.HTTPError as e:
            code = e.code
            body = e.read().decode('utf-8', 'replace')
        except Exception as e:  # noqa: BLE001
            return False, str(e)
    took = time.time() - started
    if code in (200, 201):
        try:
            info = json.loads(body)
            extra = info.get('browser_download_url', '')
        except ValueError:
            extra = ''
        return True, f'{size / 1048576:.0f}MB, {took:.0f}s, {extra}'
    return False, f'{code} {body[:400]}'


def upload_assets(tag, release_id, token, extras=None, skip_existing=False):
    items = list(ASSETS.get(tag) or []) + list(extras or [])
    if not items:
        return
    if not release_id:
        print(f'[warn] {tag}: 拿不到 release id, 跳过附件')
        return
    existing = set()
    if skip_existing:
        status, assets = api('GET', f'/releases/{release_id}/assets?per_page=100', token)
        if status == 200 and isinstance(assets, list):
            existing = {a.get('name') for a in assets}
    for local, name in items:
        if skip_existing and name in existing:
            print(f'[asset] {name} 已存在，跳过（--keep-existing-assets）')
            continue
        path = local if os.path.isabs(local) else os.path.join(REPO_ROOT, local)
        path = os.path.normpath(path)
        if not os.path.exists(path):
            print(f'[warn] {tag}: 找不到附件 {path}, 跳过')
            continue
        print(f'[asset] 上传 {name} ({os.path.getsize(path) / 1048576:.0f}MB) ...')
        ok, detail = False, ''
        for attempt in range(1, 4):
            ok, detail = upload_asset(release_id, token, path, name)
            if ok:
                break
            print(f'[warn] 第 {attempt} 次上传失败: {detail}')
        print(f"[{'ok' if ok else 'error'}] 附件 {name}: {detail}")


# ---- 增量包（每次发版都要挂在 Release 上） ----
INCREMENTAL_MARKER = '<!-- incremental-section -->'
INDEX_WORKDIR = os.path.normpath(
    os.path.join(os.path.dirname(RELEASES_DIR), '..', '_update-index.git'))


def previous_tag(tag, by_tag):
    """上一版: PLAN 里紧邻的更旧版本, 且线上有 Release 或本地有清单。"""
    order = [item[0] for item in PLAN]
    if tag not in order:
        return None
    for cand in order[order.index(tag) + 1:]:
        if cand in by_tag:
            return cand
        if os.path.exists(os.path.join(INDEX_WORKDIR, 'manifests', f'{cand}.json')):
            return cand
    return None


def build_incremental_asset(tag, prev_tag):
    """生成 tag 相对 prev_tag 的增量 zip, 返回 (绝对路径, 附件名) 或 None。"""
    new_path = os.path.join(os.path.dirname(RELEASES_DIR), 'dist', 'update-manifest.json')
    old_path = os.path.join(INDEX_WORKDIR, 'manifests', f'{prev_tag}.json')
    if not os.path.exists(new_path) or not os.path.exists(old_path):
        print(f'[warn] {tag}: 缺清单（新={os.path.exists(new_path)}, '
              f'旧 {prev_tag}={os.path.exists(old_path)}），跳过增量包')
        return None
    out_path = os.path.join(str(mip.DEFAULT_OUT_DIR),
                            f'ok-ww-custom-{tag}-update-from-{prev_tag}.zip')
    code = mip.main(['--tag', tag, '--manifest', new_path,
                     '--from-manifest', old_path, '--out', out_path])
    if code != 0 or not os.path.exists(out_path):
        print(f'[warn] {tag}: 增量包生成失败（exit={code}），继续发版但不带增量包')
        return None
    return out_path, os.path.basename(out_path)


def incremental_section(tag, prev_tag, asset_name):
    return f'''
{INCREMENTAL_MARKER}
## 增量更新 / Incremental update

- **可直接在线增量的底包 / Base versions**:
  - **v1.10.38 及以上**：可直接在线增量到本版（v1.10.39 起被控端为独立进程、关闭 ok-ww 不再停止；v1.10.40 新增可选伪装档位，默认 `none` 保持原行为；v1.10.41 补齐随包 MIT 插件的贡献者署名与完整许可声明；v1.10.42 新增手机投屏战斗排轴提示、云鸣潮安卓UA 独立云端设备/窗口与 4C 周本详情页修复；v1.10.43 修复启动创建快捷方式与误弹右键菜单；v1.10.44 修复命运博弈误点并让自动任务期间临时使用绝对坐标避免镜头乱转；v1.10.45 新增可选「独立空间」OS 级隔离容器与官方 Cloud Android-UA 浏览器自动启动；v1.10.46 修复隐藏系统光标热生效与独立空间设置页宽高自适应；v1.10.47 独立空间打包为可启停插件、新增虚拟机模式启动、修复安装按钮报错并支持 PC 端云鸣潮打开地址自定义；v1.10.48 修复独立空间启动链路并加速私有运行时镜像；v1.10.49 命运博弈新增「隧铠寻路」、随包收录飞镖自动对局插件、修复自动主线任务中文显示与减特征设置整软件重启；v1.10.50 方块对决与飞镖自动开放本地 PC 客户端、方块对决云鸣潮出错自动重启、修复云鸣潮 900p 串流下隧铠寻路认不出隧铠、说明弹窗卡死与云鸣潮自动登录失效；v1.10.51 命运博弈新增「指定寻路对象」只寻路不对话不发起挑战；换文件同盘原子替换，跨盘走复制+原子替换）。
  - **v1.10.37**：请先在线升到 v1.10.38，或用本版完整包更新一次；不要直接套用手动增量包（只相对上一版）。
  - **v1.10.24–v1.10.36**：只有安装目录与 `%APPDATA%` 在**同一个盘**时旧更新器才能在线升到 v1.10.37+，
    再升到 v1.10.38 / 本版；跨盘旧更新器换文件会报 **WinError 17** 并回滚，请用本版完整包（或先到 v1.10.38）
    更新一次，之后在线增量就正常了。
  - **v1.10.31–v1.10.33** 整包缺少运行库（opencc）会启动闪退，请直接下载 v1.10.39 完整包
    （v1.10.34 起已补齐 opencc 并做启动冒烟）；**v1.10.32–v1.10.36** 成品包里的屏幕桥损坏，
    也请直接升到 v1.10.38 或本版完整包。
  - **低于 v1.10.24**：先用完整包更新到 v1.10.24 或更高一次，之后每版都能走增量。
  - 程序会自己挑镜像、逐个文件校验 SHA256，失败会整批回滚；v1.10.36 起换完文件还会再复核落盘哈希，
    重启被作业对象拒绝时自动去掉 BREAKAWAY 标志重试。
- **手动增量包 / Manual delta**: 附件 `{asset_name}` 是相对 **{prev_tag}** 的差异包，
  保持安装目录结构，解压覆盖到 `data\\apps\\ok-ww\\working\\` 即可（zip 内附
  「增量更新说明.txt」与 `removed-files.txt`）。只适用于 {prev_tag} → {tag} 这一跳，
  更早版本（且不能在线增量）请用完整包。
'''


def with_incremental_section(body, tag, prev_tag, asset_name):
    if INCREMENTAL_MARKER in body:
        return body
    return body.rstrip() + '\n' + incremental_section(tag, prev_tag, asset_name)


def get_token():
    token = os.environ.get('GITHUB_TOKEN') or os.environ.get('GH_TOKEN')
    if token:
        return token.strip()
    # 回落到 git credential manager (与 git push 同一份凭据)
    try:
        out = subprocess.run(
            ['git', 'credential', 'fill'],
            input='protocol=https\nhost=github.com\n\n',
            capture_output=True, text=True, timeout=30,
        ).stdout
        for line in out.splitlines():
            if line.startswith('password='):
                return line.split('=', 1)[1].strip()
    except Exception as e:  # noqa: BLE001
        print(f'[warn] 读取 git 凭据失败: {e}', file=sys.stderr)
    return None


def api(method, path, token, payload=None):
    url = path if path.startswith('http') else API + path
    data = json.dumps(payload).encode('utf-8') if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header('Authorization', f'Bearer {token}')
    req.add_header('Accept', 'application/vnd.github+json')
    req.add_header('X-GitHub-Api-Version', '2022-11-28')
    req.add_header('User-Agent', 'ok-ww-cloud-release-tool')
    if data:
        req.add_header('Content-Type', 'application/json')
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = resp.read().decode('utf-8')
            return resp.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        body = e.read().decode('utf-8', errors='replace')
        return e.code, body
    except Exception as e:  # noqa: BLE001
        return 0, str(e)


def git(*args):
    # 必须从仓库目录执行：发布脚本常被从任意工作目录调用，
    # 不指定 cwd 时 `git tag -f` 会报 “not a git repository”。
    # 凭据固定用 wincred：系统级 gitconfig 里的 helper-selector 会弹 GUI 选择框，
    # 不点就一直挂到超时；wincred 读 Windows 凭据库，静默返回。
    # 强制 HTTP/1.1，避免 HTTP/2 被间歇重置。
    return subprocess.run(['git', '-c', 'credential.helper=wincred',
                           '-c', 'http.version=HTTP/1.1', *args],
                          cwd=REPO_ROOT, capture_output=True, text=True, timeout=60)


def main():
    dry_run = '--dry-run' in sys.argv
    wanted = [a for a in sys.argv[1:] if not a.startswith('--')]

    if not wanted and '--all' not in sys.argv:
        # 历史上不带参数跑过一次: 它会把每个版本的 tag 强移到 HEAD, 并把所有附件
        # 先删后传(每个几百 MB), 一次跑掉几十 GB 流量。必须显式指定版本才执行。
        print('[error] 请显式指定要发布的版本, 例如: python tools/publish_release.py v1.10.20\n'
              '        确实要重发全部历史版本时加 --all。', file=sys.stderr)
        return 1

    token = get_token()
    if not token:
        print('[error] 找不到 GitHub 凭据。请设置 GITHUB_TOKEN 环境变量，'
              '或先在本地完成一次 git push 以写入凭据管理器。', file=sys.stderr)
        return 1

    status, existing = api('GET', '/releases?per_page=100', token)
    if status != 200:
        print(f'[error] 无法读取现有 Release: {status} {existing}', file=sys.stderr)
        return 1
    by_tag = {r['tag_name']: r for r in existing}

    for tag, title, commit in PLAN:
        if wanted and tag not in wanted:
            continue

        md_path = os.path.join(RELEASES_DIR, f'{tag}.md')
        if not os.path.exists(md_path):
            print(f'[skip] {tag}: 找不到 {md_path}')
            continue
        with open(md_path, encoding='utf-8') as f:
            body = f.read()

        # 0) 增量包 + 底包说明（每次发版都要有）
        prev_tag = None if '--no-incremental' in sys.argv else previous_tag(tag, by_tag)
        inc_asset = None
        if prev_tag:
            inc_asset = build_incremental_asset(tag, prev_tag)
        if inc_asset:
            asset_path, asset_name = inc_asset
            body = with_incremental_section(body, tag, prev_tag, asset_name)
        extras = [inc_asset] if inc_asset else []

        # 1) 确保 tag 存在并指向目标 commit
        tag_sha = git('rev-list', '-n', '1', tag).stdout.strip()
        if tag_sha != commit:
            r = git('tag', '-f', tag, commit)
            if r.returncode != 0:
                print(f'[error] {tag}: 打 tag 失败: {r.stderr.strip()}')
                continue
            print(f'[tag] {tag} -> {commit} (本地)')

        if dry_run:
            # 以前 dry-run 在 push tag 之后才判断, 会把 tag 指到旧提交;
            # 现在 dry-run 只打印动作, 不碰本地/远端 tag。
            print(f'[dry-run] 将发布 {tag} ({len(body)} 字符正文)')
            continue

        # 2) 推送 tag
        r = git('push', 'origin', tag)
        if r.returncode != 0 and 'already exists' not in r.stderr:
            print(f'[warn] {tag}: push tag 失败: {r.stderr.strip()}')

        payload = {
            'tag_name': tag,
            'name': title,
            'body': body,
            'draft': False,
            'prerelease': False,
        }
        if tag in by_tag:
            # 更新已有 release: 不允许再改 tag / target
            status, resp = api('PATCH', f"/releases/{by_tag[tag]['id']}", token, payload)
            action = '更新'
        else:
            # 新建 release: tag 已推上远端, GitHub 会直接复用它;
            # target_commitish 只接受完整 SHA, 用缩写会返回 422。
            full_sha = git('rev-parse', commit).stdout.strip()
            if full_sha:
                payload['target_commitish'] = full_sha
            status, resp = api('POST', '/releases', token, payload)
            action = '创建'

        if status in (200, 201):
            url = resp.get('html_url', '') if isinstance(resp, dict) else ''
            print(f'[ok] {action} Release {tag} -> {url}')
            upload_assets(tag, resp.get('id') if isinstance(resp, dict) else None, token,
                          extras=extras,
                          skip_existing='--keep-existing-assets' in sys.argv)
        else:
            print(f'[error] {action} Release {tag} 失败: {status} {resp}')

    return 0


if __name__ == '__main__':
    sys.exit(main())
