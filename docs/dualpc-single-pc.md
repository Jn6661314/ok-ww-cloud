# 单电脑双机（Single-PC Dual Machine）

> 状态：**实验性**。宿主独立被控端（屏幕桥）+ 虚拟机无界面 core + Web 控制台链路已做好；桌面端提供完整的
> 「双机模式」页签，Web 控制台内嵌配置向导与全流程教程。虚拟机（VMware Win11）里的无人值守安装流程
> 尚未跑通，**虚拟机内一键部署未验证**。

## 是什么

同一台电脑上开两台「机器」：

- **宿主（真机）**：真正开鸣潮 / 云·鸣潮浏览器窗口的那一侧（主屏 2560x1600 等）。
  运行**独立被控端** `host_bridge/okww_host_bridge.py`，对外提供「宿主主屏截图」与「宿主键鼠注入」。
  它不在 ok-ww 进程内运行，也不随 ok-ww 退出而停止。
- **虚拟机（客机）**：一个小的 Windows 虚拟机，里面只跑本程序的 **core（无 GUI）+ Web 控制台**。
  通过宿主被控端远程抓宿主主屏、向宿主注入键鼠，从而自动操作宿主上的游戏窗口。

```
宿主 (游戏/云鸣潮窗口)                             虚拟机 (ok-ww core)
  独立进程 host_bridge/okww_host_bridge.py <--HTTP-->  ok_cli_entry.py web   (RemoteDesktop 采集/操作)
        :8766    /info /screenshot /input                  :8800  Web 控制台
  （关闭 ok-ww 不影响被控端）
```

## 完整 UI 操作流程（推荐）

把定制版装到宿主机和虚拟机（两边都用同一份安装包即可）。打开 ok-ww，左侧「游戏」分组里会多出
**「双机模式」**页签，从上到下按 4 步做：

### 第 1 步：宿主机启动独立被控端（屏幕桥）

1. 在宿主机打开 ok-ww，进入「双机模式」页签。
2. 「第 1 步 · 启动独立被控端（屏幕桥）」里确认：
   - 监听地址：`0.0.0.0`（让虚拟机可以访问；只本机测试才用 `127.0.0.1`）；
   - 被控端端口：默认 `8766`；
   - 访问令牌：点「生成」生成一个，或自己填。**监听 `0.0.0.0` 或局域网地址时必填**，留空只能监听 `127.0.0.1`；留空点启动时会自动生成。
3. 点 **「启动被控端」**。ok-ww 会启动独立的 `host_bridge\okww_host_bridge.py` 子进程（界面显示单独 PID），
   状态变成「运行中」，并显示虚拟机可用的地址，例如 `http://192.168.61.1:8766`。
   首次启动 Windows 防火墙弹窗要选「允许访问」。
4. 点 **「复制连接信息」**，把地址和令牌发到虚拟机（或自己记下）。
5. 说明：
   - 被控端是**独立进程**，不在 ok-ww 进程里运行；当前关闭 ok-ww 不会停止它，要停止请在页签点「停止被控端」。
   - 也可以点「复制独立启动命令」，到宿主机 `working` 目录的 cmd 里运行：
     `set "OKWW_BRIDGE_TOKEN=你的口令" && python host_bridge\okww_host_bridge.py --bind 0.0.0.0 --port 8766`
   - 完全脱离 ok-ww：把 `working\host_bridge` 整个目录拷到被控机（需要 Python 3.9+ 与 Pillow），
     双击 `启动-宿主屏幕桥.cmd`。非回环地址未指定令牌时，脚本会自动生成并保存到 `host_bridge\bridge_token.txt`，
     同时打印在控制台。停止可双击 `停止-宿主屏幕桥.cmd`，或运行
     `python okww_host_bridge.py --stop --bind 0.0.0.0 --port 8766 --token 你的口令`。
   - 被控端日志：`working\logs\host_bridge.log`。
   - 宿主机游戏窗口必须保持在最前台，运行期间不要动宿主机键鼠。

### 第 2 步：虚拟机配置并测试远程主屏

1. 启动虚拟机，打开虚拟机里的 ok-ww，进入「双机模式」页签。
2. 在「第 2 步 · 在虚拟机配置远程主屏」里：
   - 打开 **「启用双机远程主屏」**；
   - 宿主桥地址：填宿主机「复制连接信息」里的局域网地址（VMware NAT 下宿主地址通常是
     `ipconfig` 里 VMnet8 网卡的 IPv4）；
   - 访问令牌：与宿主机屏幕桥完全一致；
   - 显示器编号：`0` = 宿主主屏；多显示器填 `1`、`2`…；
   - 请求超时、截图质量按需保持默认。
3. 点 **「测试连接并预览」**：下方会显示「连接成功 · 主屏 W×H · 前台窗口：…」和一张宿主主屏预览图。
4. 点 **「保存配置」**，写入 `working/configs/dualpc.json`。
5. **重启 ok-ww / Web 控制台后生效**（配置文件只在启动时读取）。启用后设备会变成
   `pc_remote_desktop`（「双机远程主屏」），采集方式 `RemoteDesktop`、操作方式 `RemoteDesktopInteraction`，
   且自动把 `windows.start_exe` 设为 `False`（虚拟机不再自己拉起游戏客户端）。

> 也可以在虚拟机里直接启动 `ok web` 后，在浏览器控制台的「单电脑双机设置」里填同一份配置并保存。

### 第 3 步：虚拟机启动 Web 控制台

1. 在「双机模式」页签「第 3 步 · 在虚拟机启动 Web 控制台」里：
   - Web 控制台端口：默认 `8800`；
   - Web 访问令牌：建议点「生成」；
   - 点 **「保存并启动 Web 控制台」**：会在 `working` 目录生成 `启动-双机Web控制台.cmd` 并打开独立
     命令行窗口，等待 10~20 秒启动完成。
2. 点 **「打开控制台」**，或在虚拟机浏览器打开 `http://127.0.0.1:8800/?token=…`（界面会显示带令牌的完整地址）。
3. 之后也可以关闭虚拟机里的 ok-ww 桌面窗口，只保留 Web 控制台命令行窗口；下次在 `working` 目录双击
   `启动-双机Web控制台.cmd` 即可。
4. 手动等价命令（working 目录）：

```bat
python ok_cli_entry.py web --host 0.0.0.0 --port 8800 --token 你的Web口令
```

不传 `--port` / `--token` 时，会自动读取 `configs/dualpc.json` 里界面保存的 `web_port` / `web_token`。
core 模式下 MCP 服务默认不启动（避免端口冲突），需要时在配置里显式打开 `web.mcp=true`。

### 第 4 步：浏览器里运行任务

Web 控制台包含：

- 顶部状态条：版本、设备连接、画面尺寸、当前任务、开始/停止/暂停；
- 左侧「宿主主屏（远程采集）」实时画面（`/api/screenshot.jpg`）；
- 右侧任务列表与日志；
- 下方 **「单电脑双机设置」**：地址/令牌/显示器/超时/质量/Web 端口与令牌表单，支持「测试连接并预览」、
  「保存配置」，修改后提示重启；
- 再往下 **「完整操作流程」** 与常见问题排查。

运行任务：

1. 先确认当前进程已启用双机（页面顶部横幅显示「双机远程主屏已启用」，画面实时刷新）。
2. 在任务列表点选任务，再点「开始任务」。第一次建议先用简单任务确认画面、点击、键盘输入都正常。
3. 宿主机保持游戏窗口在最前台，不要锁屏、休眠、最小化或切换窗口，不要动宿主机键鼠。
4. 控制台「暂停」暂停/继续任务循环；「停止」立即停止当前任务。
5. 之后要恢复本机普通模式：在「双机设置」取消勾选「启用双机远程主屏」并保存，重启 ok-ww / Web 控制台。

## 手动配置 / 命令行（等价写法）

`working/configs/dualpc.json`：

```json
{
  "enabled": true,
  "url": "http://192.168.61.1:8766",
  "token": "换成你的口令",
  "monitor": 0,
  "timeout": 5.0,
  "jpeg_quality": 85,
  "web_port": 8800,
  "web_token": "换成你的Web口令"
}
```

- 环境变量 `OKWW_REMOTE_DESKTOP=http://<宿主IP>:8766` 可临时强开（优先于文件，令牌仍从文件读取）。
- 环境变量 `OKWW_DUALPC_CONFIG=<文件路径>` 可指定别的配置文件。
- 没有该文件或 `enabled=false` 时，对原有功能**零影响**。

## 常见问题排查

| 现象 | 处理 |
| --- | --- |
| 测试连接返回 403 / 令牌不匹配 | 确认两边访问令牌完全一致（注意空格）；监听对外地址时必须设置令牌，有令牌时连 `/health` 也要求 `X-Bridge-Token` 或 `?token=`。 |
| 连接超时 / 无法连接 | 确认被控端已启动并监听 `0.0.0.0`、Windows 防火墙放行 8766、虚拟机网络为 NAT/桥接；VMware NAT 下宿主地址通常是 VMnet8 的 IPv4（宿主机 `ipconfig` 查看）。 |
| 有画面但点击没反应 | 宿主游戏窗口必须最前台；若游戏以管理员权限运行，被控端也要用管理员权限启动。SendInput 无法操作更高权限（UIPI）的窗口。 |
| 画面黑屏 / 锁屏 | 被控端抓的是宿主整块主屏；宿主不要锁屏、睡眠、关闭显示器，游戏窗口不要最小化。 |
| 改了配置没生效 | `dualpc.json` 只在启动时读取：保存后重启 ok-ww / Web 控制台。 |
| 画面尺寸 / 坐标不对 | 「显示器编号」选对屏幕（0=主屏，1/2=扩展屏）；避免游戏窗口横跨多块屏幕或高 DPI 缩放导致坐标偏差。 |
| 关闭 ok-ww 后还能用吗 | 能。被控端是独立进程，不随 ok-ww 退出；在双机页签点「停止被控端」或运行 `okww_host_bridge.py --stop` 停止。 |
| 启动被控端失败 | 确认版本为 v1.10.39 及以上且 `working\host_bridge\okww_host_bridge.py` 存在；查看 `working\logs\host_bridge.log`；端口被占用时换端口。 |
| 开了伪装后怎么停止 | 桌面端点「停止被控端」，或运行 `python host_bridge\disguise_launcher.py --profile <档位> --stop --bind 0.0.0.0 --port <端口>`；伪装只改外观，鉴权令牌与 `/shutdown` 逻辑不变。 |

## 被控端伪装（可选）

宿主被控端支持把自身外观伪装成 **UU远程 / Moonlight / ToDesk** 等常见远控软件，
仅改变身份特征与 HTTP 指纹，不改变截图与键鼠注入协议，也不改变 `X-Bridge-Token` 鉴权。

- 桌面端「双机模式」页签第 1 步新增「被控端伪装」下拉框，选档位后点「启动被控端」即可；
  配置保存在 `configs/dualpc.json` 的 `disguise` 字段（`none` / `uu` / `moonlight` / `todesk`）。
- 完全脱离 ok-ww 独立部署时，在被控机运行
  `python host_bridge\disguise_launcher.py --profile todesk --bind 0.0.0.0 --port 8766`
  （可选 `--tray` 显示托盘、`--install-only` 只生成 exe、`--stop` 停止）。
- 伪装覆盖五层：进程映像名与 PE 版本/图标、命令行与入口脚本名、隐藏窗口/托盘/控制台标题、
  HTTP `Server` 头/扩展头/错误响应/路径别名、令牌文件落点（对应软件的数据目录）。
- 伪装 exe 放在 `%LOCALAPPDATA%\<对应软件目录>`，通过硬链接共用 Python 运行时 DLL；
  不会修改 `python.exe` 本体，也不复制大体积标准库。目标目录不可写时自动降级为软件层伪装。
- `disguise = none`（默认）保持原样，老配置与老测试完全兼容。

## 接口与安全

- 独立被控端（`host_bridge/okww_host_bridge.py`）：`GET /health`（返回 pid/version/standalone）、
  `GET /info`（主屏尺寸/DPI/显示器/窗口列表）、`GET /screenshot?format=jpg&quality=85&monitor=0`、
  `POST /input`、`POST /activate`、`POST /shutdown`（鉴权后停止自身）。
- Web 控制台：`GET /`、`GET /api/state`、`GET /api/dualpc`、`GET /api/screenshot.jpg?q=85`、
  `GET /api/logs?lines=200`、`POST /api/start`、`POST /api/stop`、`POST /api/pause`、
  `POST /api/dualpc/config`、`POST /api/dualpc/probe`。
- 鉴权：Web 控制台配置 token 后请求要带 `?token=...` 或 `X-Web-Token` 头。
- 被控端安全约定（v1.10.39+）：
  - 监听非回环地址（`0.0.0.0` / 局域网 IP）**必须有访问令牌**；未提供时脚本自动生成并写入 `bridge_token.txt`，ok-ww 界面启动时则要求填写或自动生成；
  - 设置令牌后所有接口（包括 `/health` 和 `/shutdown`）都校验 `X-Bridge-Token` 或 `?token=`，比较使用 `hmac.compare_digest`；
  - 请求体上限 256 KiB；访问日志只记录路径，不记录 URL 查询参数（避免令牌进日志）；
  - 旧兼容入口 `ok/dualpc/host_screen_bridge.py` 仅转发到独立脚本；ok-ww 的 `BridgeRuntime` 只通过子进程启动和 HTTP 探测/停止，不在 ok-ww 进程内导入或运行屏幕桥服务。
- 该方案只建议在可信局域网/本机虚拟机网络中使用，不要把 8766 / 8800 暴露到公网。

## 已知限制

- 桥的 `/input` 是模拟键鼠事件（SendInput），宿主窗口需在前台；UIPI 提权窗口可能收不到。
- 屏幕桥只采宿主主屏（可用 `monitor` 选显示器），不做窗口内容裁剪——窗口放哪就是哪，OK-WW 的坐标都按主屏比例换算。
- 虚拟机端的 Windows 无人值守安装（ISO 引导 / 自动登录 / 自启）尚未跑通，需要手动装系统后再按上面步骤配置。