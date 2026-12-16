# NOTICE

本插件（ok_coco_battle）是 coco-ww 战斗引擎的插件化封装，不改动宿主任何文件。

## 上游与依赖

- coco-ww — https://github.com/wk321425/coco-ww （AGPL-3.0，战斗引擎与打本逻辑来源）
- ok-wuthering-waves — https://github.com/ok-oldking/ok-wuthering-waves （AGPL-3.0，宿主程序与插件挂载机制）
- ok-script — https://github.com/ok-oldking/ok-script （Apache-2.0 + Commons Clause，底层框架）
- coco-ww-char-code — https://github.com/wk321425/coco-ww-char-code （队伍代码工坊）
- okww-axis — https://github.com/wk321425/okww-axis （做轴手册）

`src_mirror/src/` 是 coco-ww 对应模块的镜像，只做命名空间隔离与运行时加载，未改动战斗逻辑。

角色头像、识图模板等游戏素材版权归库洛游戏所有。本插件不修改游戏文件，仅模拟键鼠操作。
