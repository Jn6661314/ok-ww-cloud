# ok_coco_battle — COCO 战斗引擎桥接插件

把 coco-ww 的战斗引擎与打本体系以**插件**形式接入 OKWW-GB：
深塔 / 矩阵 / 海墟自动打本走 coco 战斗引擎，其余任务与宿主文件零改动。

**准则：不动原版 ok-ww 任何文件。** 插件代码全部走 `coco_src.*` 私有命名空间
（自带镜像优先、宿主原版兜底），宿主对插件的启停通过插件管理页控制，
删除本插件目录即完全还原 ok 原版。

## 项目来源与维护

- 本项目接替群友 [xiancil/ok_coco_battle](https://github.com/xiancil/ok_coco_battle)
  （v1.1.0）继续维护更新；2.0.0 起适配 OKWW-GB v3.8.30.21+ 宿主架构，
  上游 1.1.0 的 settings.json 开关设计已废弃；
- 插件化改造方法（纯插件架构、命名空间隔离、用户数据与代码分离、
  合规打包与发布）参考 [okwwgb-plugin-guide 插件开发手册](https://github.com/Moore-king/okwwgb-plugin-guide)。

## 结构

```
ok_coco_battle/
├── manifest.json          # 插件清单（3 个打本任务 + 4 个页签，任务指向 coco_src.task.*）
├── coco_src/__init__.py   # 私有命名空间入口（别名包 finder：镜像优先 + 宿主兜底）
├── src_mirror/src/        # coco 战斗引擎镜像（106 文件）
├── HomeTab.py             # 首页
├── DashboardTab.py        # 详细面板
├── EndgameTab.py          # 自动打本（深塔/矩阵/海墟）
├── AxisRecorderTab.py     # 跑轴复盘入口
├── coco_finder.py         # （遗留存档，2.0 起停用，保留仅供参考）
└── README.md
```

## 安装

1. 把 Release 附件 `ok_coco_battle-<版本>.zip` 解压出的 `ok_coco_battle` 文件夹
   放进 `OKWW-GB\ok-ww\data\apps\ok-ww\working\ok_import\`；
2. 装数据包 `coco_data_1.0.0.zip`
   （[OKWW-GB v3.8.30.20 Release](https://github.com/Moore-king/OKWW-GB/releases/tag/v3.8.30.20)
   附件）：解压后把 `configs\` 与 `assets\` 按同样结构复制进
   `OKWW-GB\ok-ww\data\apps\ok-ww\working\`（configs = 队伍数据，
   assets = 角色头像；两处都是用户数据区，软件内更新不会删除它们）；
3. 重启 OKWW-GB，侧栏出现「COCO 战斗与打本」相关页签即成功。

## 启停

2.0 起不再有 settings.json 开关。插件在 OKWW-GB 的
「插件管理」页统一启停：每张插件卡片带「启用/停用」按钮，
即时生效、无需重启、不删文件。

## 队伍数据

队伍代码与角色头像属于数据（非代码），安装时放入
`working\configs\custom_teams*` 与 `working\assets\char_heads\`
（用户数据区，软件内更新不会删除）。

## 依赖说明

页签内的打本编排（`src/endgame/*`）、跑轴复盘（`src/recorder/*`）等模块
以插件镜像形式提供；角色层（`src/char/*`）镜像缺失的子模块由 coco_src
finder 回落宿主原版（宿主文件始终保留在磁盘上）。
