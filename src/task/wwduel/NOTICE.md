# 来源与许可

本目录（`src/task/wwduel`）及同级的 `src/task/BlockDuelTask.py` 整合自：

- **掷个大的！ / WuwaSquareUp-Assistant** — 作者：零酱Reisaku（B 站） / Reisaku0
  - 仓库：<https://github.com/Reisaku0/WuwaSquareUp-Assistant>
  - 整合基线：commit `0567588a0166acac5da10b0b82d20dd35abf72fe`
  - 许可：AGPL-3.0（与 ok-ww-cloud 相同）

上游同时致谢并包含以下二次开发成果：

- **OK-WW**（<https://github.com/ok-oldking/ok-wuthering-waves>，AGPL-3.0）：云游戏操作、画面识别与任务框架。
- **ok-script**（<https://ok-script.com>，Apache-2.0 + Commons Clause）：自动化框架。
- **方块对决任务 / PR #1977**（作者 KZHIWEI，AGPL-3.0）：自动配装思路与配装界面操作，见 `wardrobe/__init__.py`。
- **ok-cube-duel v1.2.5**（作者 Ryshcyn，MIT）：计分、选骰、骰子/数字识别；许可原文见 `cube/LICENSE`。

本项目仅用于个人学习与交流，请勿售卖、代跑收费或用于其他营利。与库洛游戏、OK-WW 及上述作者均无隶属关系；游戏素材与角色形象的权利归库洛游戏等权利人所有。

本整合版为适配 ok-ww-cloud 所做的修改：包路径改为 `src.task.wwduel`、接入本仓库 `BaseWWTask` 的云鸣潮登录/排队流程、保持 PC 云鸣潮 `BaseTask.click` 点击语义。

离线数值决策子进程 `numeric/policy/DuelPolicy.exe` 由上游 `desktop/policy/Program.cs` 与 `numeric/*.cs` 编译为 .NET 8 win-x64 单文件自包含程序（上游目标为 .NET 10；对应源码与构建说明见 `numeric/policy_src/`）。随附的 `LICENSE.TXT`、`THIRD-PARTY-NOTICES.TXT` 为 .NET 运行时许可与第三方声明。
