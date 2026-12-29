# stealthfw 上游来源与许可声明

本目录为移植自 **OKWW-GB** 的独立运行时隐蔽化框架，按上游 **GNU Affero General Public License v3.0** 分发，完整许可证见仓库根目录 [`LICENSE.txt`](../LICENSE.txt)。

- 上游项目：[Moore-king/OKWW-GB](https://github.com/Moore-king/OKWW-GB)（AGPL-3.0，主要贡献者 Moore-king）；相关实现思路亦参考 [luisy686/OKWW-GB](https://github.com/luisy686/OKWW-GB) 分支的 `stealthfw/native.py`（见 `src/stealth_lite_native.py` 文件头来源说明）。
- 移植范围：`stealthfw/` 17 个模块与配套启动/还原工具（`stealth_main.py`、`stealth.json`、`stealth/`），以及 `src/stealth_lite_native.py` 的精简重写。
- 定制改动：与宿主「减特征设置」协商门（`gate.py`）、按本定制版减特征开关约束启用、默认不启用并允许失败降级；不改动游戏文件与 ok 框架源码。
- 上游版权归各自作者所有；本定制版的增量部分随本仓库同样按 AGPL-3.0 提供。
