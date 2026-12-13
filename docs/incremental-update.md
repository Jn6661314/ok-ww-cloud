# 在线增量更新（manifest + 多源）

参照 Moore-king 的 OKWW-GB / coco-ww-GB / WuWa-Auto-Redeem 的自动更新机制实现：
为版本源码树生成**逐文件 SHA256 + 大小清单**，客户端只下载变化的文件、逐个校验，
由独立助手进程在主程序退出后替换文件并重启。GitHub 连不上时自动回退国内镜像。

## 与旧「检查更新」的关系

「关于 → 检查更新」现在有两条路：

1. **增量更新（优先）**：能取到该版本的增量清单时，按钮显示「增量更新」。
   只下变化文件、自动校验、自动重启。
2. **网盘下载（回退）**：增量清单取不到或下载失败时，仍弹窗让用户选夸克/百度自下载整包。

对外接口（`check_for_updates` / `update_to_version` / 两个信号）保持不变，AboutTab 无需改动。

## 文件与职责

| 文件 | 职责 |
| --- | --- |
| `src/incremental_update.py` | 生成/校验清单、比对本地文件得出下载/删除计划、路径安全、用户数据保护 |
| `src/update_sources.py` | 多源下载（raw → jsDelivr → fastly → gh-proxy → ghproxy.net）、失败源降权、SHA256 校验、写 plan.json、启动助手 |
| `src/apply_update_helper.py` | 独立进程：等主程序退出 → 换文件 → 失败回滚 → 按原命令重启 |
| `src/gui/CustomUpdateCard.py` | UI：探测增量可用性、下载、提示重启、失败回退网盘 |
| `tools/release_manifest.py` | 发版时对一个 commit 生成 update-manifest.json |
| `tools/sync_update_index.py` | 构建并推送 update-index 分支（releases.json + manifests/） |

## 清单格式

与 Moore-king 对齐（`format: 1`）：

```json
{
  "format": 1,
  "version": "v1.9.6",
  "commit": "<40 位提交号>",
  "files": {
    "src/task/DailyTask.py": {"sha256": "<64 位>", "size": 12345},
    "ok/util/foo.py": {"sha256": "...", "size": 678}
  }
}
```

版本索引 `releases.json`（update-index 分支根）：

```json
{
  "format": 1,
  "repo": "Jn6661314/ok-ww-cloud",
  "releases": [{
    "version": "v1.9.6", "manifest": "manifests/v1.9.6.json",
    "manifest_ref": "<提交号，用于按 commit 取清单绕开 CDN 缓存>",
    "manifest_url": "<Release 附件，最后才试>",
    "body": "...", "published_at": "...", "prerelease": false
  }]
}
```

## 更新边界（哪些文件会被更新）

- 落点：`working/`（绿色包运行时目录），清单路径相对它。
- **纳入**：`src/`、`ok/`、`config.py`、`bin/` 等运行时文件（当前 181 个）。
- **排除**：`configs/ data/ cache/ logs/ screenshots/`（用户数据/账号/日志）、
  `python/`（内置运行环境）、`repo/`、一切 `__pycache__`/`.pyc`、
  以及 `tests/ tools/ docs/ releases/` 和 `restore.py` 等开发期文件。
- 用户数据即使出现在旧清单里也**永不删除**（`plan_update` 只删本地哈希与旧清单一致的文件）。
- `requirements.txt` 等运行环境变量了 → 拒绝增量，提示下载完整包（在线更新补不了依赖）。

## 多源与国内镜像

全部指向**同一个 GitHub 仓库** `Jn6661314/ok-ww-cloud`，只是入口不同。
按顺序试，逐文件按 SHA256 校验，内容不对就换下一个源：

```
https://raw.githubusercontent.com/Jn6661314/ok-ww-cloud/<commit>/<path>          # 官方源
https://cdn.jsdelivr.net/gh/Jn6661314/ok-ww-cloud@<commit>/<path>               # jsDelivr CDN
https://fastly.jsdelivr.net/gh/Jn6661314/ok-ww-cloud@<commit>/<path>            # jsDelivr 备用节点
https://gh-proxy.com/https://raw.githubusercontent.com/Jn6661314/ok-ww-cloud/<commit>/<path>    # 国内中转
https://ghproxy.net/https://raw.githubusercontent.com/Jn6661314/ok-ww-cloud/<commit>/<path>     # 国内中转备用
```

前两个是官方源 / 正规 CDN；后两个是国内 GitHub 中转镜像，**免登录、免令牌**，
代理的就是上面这个仓库。因此维护者只需推 GitHub，镜像会自动同步。
连不上的域名 10 分钟内排到最后（`SOURCE_PENALTY`），避免每个文件都先等它超时。
中转镜像只影响下载速度与可用性，内容一律按 manifest 的 SHA256 校验，返回错误内容会被丢弃。

## 发版流程（维护者）

```bash
# 1) 生成当版清单（version 可从 tag 自动取，也可 --version 指定）
python tools/release_manifest.py dist --commit HEAD --version v1.9.6

# 2) 构建 update-index（先本地看，确认版本列表和 manifest_ref）
python tools/sync_update_index.py --build-only --manifest dist/update-manifest.json

# 3) 推送 update-index 到 GitHub（凭据见下；国内中转镜像无需推送）
python tools/sync_update_index.py --manifest dist/update-manifest.json

# 4) 照常打包整包、发 GitHub Release（把 update-manifest.json 作为附件）
```

凭据：

- GitHub：`GITHUB_TOKEN` / `GH_TOKEN` 环境变量，或本机 `git credential manager`（push 过一次即有）。
  脚本不打印令牌。
- 国内中转（gh-proxy / ghproxy.net）：无需注册、无需令牌、无需单独推送——它们代理的
  就是上面的 GitHub 仓库，推完 GitHub 即可从这些入口拉到同一份内容。

`sync_update_index.py` 只推 GitHub 的 `update-index` 分支，不动源码主分支；主分支照常用 `git push`。

## 安全边界

- 远端 release 正文、清单、索引里的一切文本只当作数据显示，绝不执行。
- 清单里的路径经过 `check_path` 校验：拒绝绝对路径、`..`、盘符、反斜杠、运行时/构建目录。
- 只删「旧清单里有、新清单里没了、且本地哈希仍等于旧清单」的文件（用户改过的不删）。
- `configs/ data/ cache/ logs/ screenshots/ config.py` 永不下载、永不删除。
- `requirements.txt` 等运行环境变量了 → 拒绝增量，提示下载整包。
- 助手进程失败时按 journal 回滚，程序还是原来那一版。

## 测试与验证口径

- 单元/离线测试：`TestIncrementalUpdate`、`TestUpdateSources`、`TestApplyUpdateHelper`、`TestReleaseTools`。
- 下载器用注入的 `urlopen` 模拟多源，不实际联网；助手换文件/回滚用临时目录测试。
- 按用户约定：**不做实机网络点击验证**，实际更新由用户确认。
