ok-ww 独立被控端（宿主屏幕桥）/ Standalone host screen bridge
================================================================

用途：在真正开游戏的被控机 / 宿主机上单独运行，让虚拟机或另一台电脑上的 ok-ww
（双机远程主屏）通过 HTTP 抓取主屏、注入键鼠。它不导入 ok-ww 代码，也不依赖
ok-ww 进程存活。

一、在 ok-ww 里使用
1. 打开 ok-ww 桌面端「双机模式」页签，填监听地址（给虚拟机访问选 0.0.0.0）和访问令牌。
2. 点「启动被控端」：ok-ww 会启动独立的 host_bridge\okww_host_bridge.py 子进程，
   并显示独立 PID；关闭 ok-ww 不会停止被控端。
3. 需要停止时回到该页签点「停止被控端」；也可以在启动框里查看日志
   logs\host_bridge.log。

二、完全脱离 ok-ww 独立运行
1. 把整个 host_bridge 文件夹拷到被控机（任意目录）。
2. 被控机需要 Python 3.9+ 和 Pillow（pip install pillow）。
3. 双击「启动-宿主屏幕桥.cmd」（默认 --bind 0.0.0.0 --port 8766），
   或者命令行：
       python okww_host_bridge.py --bind 0.0.0.0 --port 8766
   非回环地址必须带令牌：脚本会自动生成并把令牌保存到 bridge_token.txt，
   同时打印在控制台。也可以自己指定：
       set OKWW_BRIDGE_TOKEN=你的令牌
       python okww_host_bridge.py --bind 0.0.0.0 --port 8766
4. 虚拟机里的 ok-ww 填 宿主IP:8766 和同一个令牌即可。

三、停止
* 在 ok-ww 双机页签点「停止被控端」；
* 或双击「停止-宿主屏幕桥.cmd」（适用于用 cmd 启动且令牌在 bridge_token.txt 的情况）；
* 或在本机运行：
       python okww_host_bridge.py --stop --bind 0.0.0.0 --port 8766 --token 你的令牌
* 直接关闭被控端控制台窗口也可以，但要确认 Ctrl+C 或进程结束。

四、安全说明
* 非回环监听强制要求访问令牌，所有接口（含 /health）鉴权失败返回 403；
* 令牌比较用 hmac.compare_digest；URL 查询参数不会写入日志；
* 请求体限制 256 KiB；
* POST /shutdown 需要同一访问令牌；
* bridge_token.txt 含访问令牌，不要发给无关人员。

五、伪装启动（UU远程 / Moonlight / ToDesk）
在 ok-ww「双机模式」页签的「被控端伪装」下拉框选档位后点「启动被控端」即可；
完全脱离 ok-ww 独立部署时，在被控机运行：

    python disguise_launcher.py --profile todesk --bind 0.0.0.0 --port 8766
    python disguise_launcher.py --profile uu --bind 0.0.0.0 --port 8766
    python disguise_launcher.py --profile moonlight --bind 0.0.0.0 --port 8766
    python disguise_launcher.py --profile todesk --stop --bind 0.0.0.0 --port 8766

可选参数：--tray 显示托盘图标，--install-only 只生成伪装 exe 不启动，
--token 指定访问令牌（不传且对外监听时自动生成到对应软件的数据目录）。

伪装层次：
  1. 进程映像：在 %LOCALAPPDATA%\<对应软件目录> 生成 ToDeskService.exe /
     UURemoteSvc.exe / MoonlightStreamer.exe 副本，写入文件说明、产品名、公司名、
     版本信息和图标；运行时 DLL 用硬链接共用，不复制大体积标准库；
  2. 命令行：入口脚本为 svc_core.py，参数不含 python / ok-ww / 令牌；
  3. 窗口与托盘：隐藏窗口类名、标题、托盘提示与控制台标题按档位设置；
  4. HTTP 指纹：Server 头、扩展头、健康/错误响应格式与路径别名按档位变化；
  5. 令牌落点：写入对应软件的数据目录（如 device.secret / pairing.key / device.auth）。

协议与鉴权完全不变，虚拟机里仍填同样的地址和 X-Bridge-Token；--disguise none
（默认）保持 v1.10.39 原始行为。若目标目录只读或资源更新失败，自动降级为纯软件层伪装。