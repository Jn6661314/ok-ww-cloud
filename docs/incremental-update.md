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
| `src/update_sources.py` | 多源下载（raw → jsDelivr 四节点 + jsdmirror → gh-proxy 三节点 → ghproxy.net）、失败源降权、按延迟换源、SHA256 校验、写 plan.json、启动助手 |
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
按顺序试，逐文件按 SHA256 校验，内容不对就换下一个源（2026-12-26 实测全部可用）：

```
raw.githubusercontent.com/<commit>/<path>                 # 官方源
cdn.jsdelivr.net / fastly.jsdelivr.net                    # jsDelivr CDN（国际节点）
gcore.jsdelivr.net / testingcf.jsdelivr.net               # jsDelivr 备用节点
cdn.jsdmirror.com                                         # jsDelivr 国内镜像（字节一致）
gh-proxy.com / hk.gh-proxy.com / edgeone.gh-proxy.com      # 国内 GitHub 中转（三节点）
ghproxy.net                                               # 国内 GitHub 中转备用
```

- 中转镜像**免登录、免令牌**，代理的就是同一个仓库；维护者只需推 GitHub，镜像自动同步。
- 连不上的域名 10 分钟内排到最后（`SOURCE_PENALTY`），并按实测延迟自动换快的入口。
- 中转不改内容：每个文件都按 manifest 的 SHA256 校验，返回错误内容直接丢弃换源。
- 未收录：statically / githack / gitmirror / kkgithub / ghfast.top / ghproxy.cc / ghp.ci /
  moeyy / gh.llkk.cc —— 实测 DNS 失败或超时，留着只会拖慢每个文件的首次尝试。

### 版本索引的缓存

`releases.json` 是唯一"按分支取"的可变文件。jsDelivr 系对分支内容有 12 小时缓存
（实测新版本推送后 CDN 上的索引少一条），所以：

- 客户端取索引时把**带缓存的 CDN 排到不缓存的中转后面**（`fresh_first`），按 commit 取的
  manifest / 文件不受影响，仍可优先用 CDN；
- `tools/sync_update_index.py` 推完索引会顺带调 jsDelivr 的 purge，让 CDN 立刻刷新。

### 「检查更新」也走镜像

`src/update_check.py` 里 `API_SOURCES = 官方 api.github.com → gh-proxy 三节点`；
全部挂了再退回**更新索引仓**（`releases.json` 本身有国内镜像），用索引里的版本号 + 正文兜底。
所以连不上 GitHub 的用户既能收到新版本提示，也能点增量更新。

### 换行符：清单必须等于仓库内容

绿色包在 Windows 上解出来的文本是 CRLF，而 GitHub / CDN / 中转给的都是仓库原始 blob（LF）。
两边都做了处理：

- **发版**：`tools/release_manifest.py` 直接按 commit 的原始 blob 算哈希（不再用
  `git archive`——`core.autocrlf=true` 时 archive 会转成 CRLF，实测 v1.10.23 老清单
  622/797 个文件与仓库内容不一致，导致增量更新每个文本文件都过不了校验）；
- **更新时**：`plan_update` 的本地比对容忍 CRLF（原哈希不中再比一次 LF 归一化哈希），
  这样 Windows 用户不会把自己没改过的文件全重下一遍。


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

## 对外分享链接：发版前必须实测

2026-12-26 的事故：v1.10.17~v1.10.23 的 release 正文把百度分享标识写成 15 位
（真实是 23 位，丢了 `10rw0BFU` 前缀），用户点「百度网盘」直接 404，持续了 7 个版本。

两道防线：

1. **运行期**：`src/update_check.extract_download_urls` 用 `share_url_ok` 卡标识长度
   （百度 <20 位、夸克 <8 位一律不采用），回落内置永久链接——截断地址不会进更新卡片。
2. **发版期**：`tools/check_download_links.py` 实测 `releases/*.md` 与内置兜底的全部链接。
   最新一版正文里的链接与内置兜底属于「必须可达」，挂了就退出码 1；历史版本失效只提示
   （旧分享确实会过期）。`--strict-all` 可要求历史也必须活。

```bash
<python> tools/check_download_links.py            # 发版前跑一次
```

判定依赖真实响应：404/410 判死，200 且页面里有「提取码」或「保存到网盘」判活，
网络异常一律 `unknown`（不判死，避免误报）。

