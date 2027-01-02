# ok-darts — 鸣潮4.0「飞镖台」自动对局插件

面向 OK-WW 的鸣潮飞镖小游戏全自动接管插件，支持 **301 / 501 / 701** 全部模式，兼容 **云鸣潮** 与 **本地 PC 端**，支持任意 16:9 / 21:9 分辨率（720p / 1080p / 2K / 4K）。

> **重要说明**：请务必使用 **金色稳定性最高飞镖**，其他飞镖未经过测试，可能影响瞄准收敛速度与命中精度。

![飞镖自动对局配置界面](docs/images/ui-preview.png)

## 核心功能

- **最优收尾路径（Straight-Out 规则）**：高分阶段稳定打 `T20 (60)` 刷帽子戏法，残分阶段自动规划最少镖数归零路径；同镖数下优先留出面积最大的外单倍区 (`S1~S20`) 收尾，杜绝爆镖。
- **自适应闭环准星伺服**：无需手动校准游戏灵敏度或 DPI，通过外白环亚像素定位（抗黄色高亮干扰）+ 在线增益估计，2–4 步将准星收敛到目标中心 ±2–4px。
- **动态指针追踪与提前量补偿**：动态检测左侧圆弧黄色「完美时机!」区间与移动白针，支持慢速 / 快速双挡位，按速度外推延迟补偿，稳定触发 `完美时机!`。
- **云鸣潮 & 本地 PC 双模式**：云鸣潮默认走 CDP 后台相对移动（假指针锁后台可用）；若检测到开启了 `ok-cloud-pointer-lock` 真实鼠标锁或本地 PC 端，自动切换为 `SendInput` 相对移动。

## 配置项

| 配置项 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `提前量补偿(ms)` | `25` | 补偿截屏与输入延迟（本地 PC 与低延迟云鸣潮推荐 `25`，高延迟网络可调至 `45~90`） |
| `结算自动退出` | `True` | 出现「比赛结束」自动点击「退出」 |
| `云端后台优先` | `True` | 云鸣潮关闭「真实鼠标锁」时走纯后台 CDP 相对移动，绝不抢占实体鼠标 |
| `超时保存现场` | `True` | 异常超时时保存截图与诊断 JSON 到 `logs/ok_darts/` |

## 安装方式

### 懒人方式：AI Agent 一键安装（Antigravity / Claude Code / Cursor / Codex 等）

如果你正在使用任意桌面/终端 AI Agent，直接把下面这段提示词复制发给它，即可自动找目录、拉取最新 Release 并完成解压校验：

```text
请帮我安装 OK-WW「飞镖自动对局」插件（https://github.com/Ryshcyn/ok-darts）：
1. 查找我电脑上的 OK-WW 安装目录（包含 data\apps\ok-ww\working 的路径），若未找到请先向我确认路径；
2. 检查 OK-WW 是否正在运行，若在运行先提醒我退出（含系统托盘）；
3. 从 https://github.com/Ryshcyn/ok-darts/releases/latest 下载最新的 ok-darts-*.zip；
4. 解压并覆盖安装到 <OK-WW目录>\data\apps\ok-ww\working\ok_import\ok_darts\（目录名必须是下划线 ok_darts，确保 manifest.json 与 DartsBattleTask.py 位于同一层）；
5. 校验 manifest.json 完整后，提醒我重新启动 OK-WW 生效，并提醒游戏内需装备「金色稳定性最高飞镖」（其他飞镖未测试）。
```

### 常规安装

- **方式一（推荐）**：通过 [OK-WW 插件工坊 (`ok-plugin-workshop`)](https://github.com/Ryshcyn/ok-plugin-workshop) 在「插件商店」中一键下载安装与更新。
- **方式二（手动安装）**：从 [Releases](https://github.com/Ryshcyn/ok-darts/releases) 下载 `ok-darts-<版本>.zip`，解压到 `OK-WW\data\apps\ok-ww\working\ok_import\ok_darts\`，重启 OK-WW 即可。

## 构建与本地安装

```bash
python scripts/build_plugin.py --install
```
