# 单电脑双机（Single-PC Dual Machine）

> 状态：**实验性**。宿主端 → 测试副本的 HTTP 链路与「ok web」控制台已在宿主本机做过端到端冒烟；
> 虚拟机（VMware Win11）里的无人值守安装流程尚未跑通，**虚拟机内未验证**。

## 是什么

同一台电脑上开两台「机器」：

- **宿主**：真正开鸣潮 / 云·鸣潮浏览器窗口的那一侧（主屏 2560x1600 等）。
  跑一个轻量 HTTP 服务 `ok/dualpc/host_screen_bridge.py`，对外提供「宿主主屏截图」与「宿主键鼠注入」。
- **虚拟机（客机）**：一个小的 Windows 虚拟机，里面只跑本程序的 **core（无 GUI）+ Web 控制台**。
  通过宿主屏幕桥远程抓宿主主屏、向宿主注入键鼠，从而自动操作宿主上的游戏窗口。

```
宿主 (游戏/云鸣潮窗口)                        虚拟机 (ok-ww core)
  ok/dualpc/host_screen_bridge.py  <--HTTP-->  ok_cli_entry.py web   (RemoteDesktop 采集/操作)
        :8766    /info /screenshot /input              :8800  Web 控制台
```

## 怎么用

### 1. 宿主：启动屏幕桥

用 ok-ww 自带的 python（或任意带 Pillow 的 Python 3.9+）在 ok-ww 的 `working/` 目录执行：

```bat
python ok\dualpc\host_screen_bridge.py --port 8766 --token 换成你的口令
```

- 默认只监听本机回环；虚拟机经 NAT / 桥接访问时加 `--bind 0.0.0.0`。
- 端点：`GET /health`、`GET /info`（主屏尺寸/DPI/显示器/窗口列表）、`GET /screenshot?format=jpg&quality=85`、
  `POST /input`（鼠标移动/点击/按下/抬起/滚轮/拖拽、键盘、输入文字）、`POST /activate`（按 hwnd 或标题切前台）。
- 不设 `--token` 时仅限局域网/虚拟机网卡内使用。

### 2. 虚拟机：打开双机模式

在虚拟机的 `working/configs/dualpc.json` 写：

```json
{
  "enabled": true,
  "url": "http://192.168.61.1:8766",
  "token": "换成你的口令",
  "monitor": 0,
  "timeout": 5.0,
  "jpeg_quality": 85
}
```

也可以临时用环境变量 `OKWW_REMOTE_DESKTOP=http://<宿主IP>:8766` 强开（优先于文件，令牌仍需写文件）。
`OKWW_DUALPC_CONFIG=<文件路径>` 可指定别的配置文件。

启用后：

- 设备管理自动认定设备 `pc_remote_desktop`（昵称「双机远程主屏」），
  采集方式 = `RemoteDesktop`、操作方式 = `RemoteDesktopInteraction`；
- `windows.start_exe` 被强制设为 `False`（游戏在宿主跑，虚拟机不拉起客户端）；
- 不再扫描模拟器/手机，也不走窗口匹配。

没有这个文件或 `enabled=false` 时，对原有功能**零影响**。

### 3. 虚拟机：启动 core + Web 控制台

```bat
python ok_cli_entry.py web --host 0.0.0.0 --port 8800 --token 换成你的口令
```

或 `python -m ok web ...`。启动后浏览器打开 `http://<虚拟机IP>:8800/?token=...`：

- `GET /` Web 控制台页面
- `GET /api/state` 当前设备 / 采集 / 操作 / 运行状态
- `GET /api/screenshot.jpg?q=85` 当前采集帧（即宿主主屏）
- `GET /api/logs?lines=200` 最近日志
- `POST /api/start`、`POST /api/stop`、`POST /api/pause` 任务控制

鉴权：配置了 token 时请求要带 `?token=...` 或 `X-Web-Token` 头。
core 模式下 MCP 服务默认不启动（避免端口冲突），需要时在配置里显式打开 `web.mcp=true`。

## 已知限制

- 桥的 `/input` 是模拟键鼠事件（SendInput），宿主窗口需在前台；UIPI 提权窗口可能收不到。
- 屏幕桥只采宿主主屏（可用 `monitor` 选显示器），不做窗口内容裁剪——窗口放哪就是哪，OK-WW 的坐标都按主屏比例换算。
- 虚拟机端的 Windows 无人值守安装（ISO 引导 / 自动登录 / 自启）尚未跑通，需要手动装系统后再按上面三步配置。