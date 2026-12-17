# ok-ww stealthfw 文件包（v2 · 完全独立框架）

> **本项目（OKWW-GB）补充说明 — 先看这一段**
>
> 下面这份是 stealth 原包自带的说明，仍然适用，但有几处和本整合包不同：
>
> 1. **入口不是 `Run-OkWW.cmd`**，而是包根目录的 `OKWW-GB 启动.cmd`（自提权，参数相同）。
>    `stealth\Run-OkWW.cmd` 保留兼容，一般不点它。
> 2. **影子运行时的位置和名字不固定**：目录名、父目录（`Programs` / `Cache` / `Packages` /
>    `Components` / `Binaries`）、宿主进程名、窗口标题全部由 `stealth.json` 的 seed 派生，
>    每台机器都不一样。看具体路径请读
>    `ok-ww\data\apps\ok-ww\working\stealth_shadow.txt`（三行：宿主 / 加载器 / app 目录）。
> 3. **不要手工删影子目录**（下文「清影子目录」那一行是原包的做法）。整包改名/搬家之后
>    影子里的目录联接会变成断链或指错路径，启动器每次启动都会自己核对并改指；
>    手工 rmdir 五个联接再删目录属于"知道自己在干什么"时才做的事。
> 4. 本整合包的预检是 **12 项**（下文写 11 项是旧版数字，v3.8.26.1 起统一改正）。
> 5. 示例里的 `SessionHost.exe` / `Control Panel` 只是其中一种随机组合，你机器上不是这两个。

**框架零侵入**：`ok` 包、`config.py`、`main.py`、`ok-ww.cmd` 一个字节都没有被修改。
所有隐蔽化能力都在新增的 `stealthfw` 包里，通过"运行时属性替换 + 配置注入"生效。

- 本包共 **37 个文件**：`files\` 18 个（新增，部署用）+ `restore\` 14 个（原版备份，还原用）
  + 包根 5 个（`README.md` / `STEALTH.md` / `Run-OkWW.cmd` / `apply.ps1` / `run.ps1`）
- 任务逻辑（日常 / 自动战斗 / 刷本 / 合成）**一行未改**
- 删掉 `working\stealthfw\`、`working\stealth_main.py`、`working\stealth*.cmd/json` 就完全回到原版

---

## 一、直接运行

**双击 [`Run-OkWW.cmd`](Run-OkWW.cmd)**

它会依次：自动提权 → 定位安装目录 → （首次）把 `files\` 复制进去 → 构建影子运行时
→ 跑一遍检测面预检（12 项）→ 从影子宿主进程启动 ok-ww。

| 命令 | 用途 |
|---|---|
| `Run-OkWW.cmd` | 正常启动（带预检） |
| `Run-OkWW.cmd -Yes` | 有暴露项也照常启动 |
| `Run-OkWW.cmd -SkipCheck` | 跳过预检，快 5~8 秒 |
| `Run-OkWW.cmd -NoLaunch` | 只部署 + 预检（体检模式） |
| `Run-OkWW.cmd -Target "D:\ok-ww"` | 指定安装目录（或写 `install.txt`） |
| `Run-OkWW.cmd -Restore` | 把框架还原成原版（卸掉本框架） |

实测（本机，ACE 正在运行）：

```
== 检测面预检 ==
   [ok]   image_path           ...\Packages\<影子目录>\SessionHost.exe
   [ok]   command_line         "...\SessionHost.exe" -m stealthfw selfcheck ...
   [ok]   working_directory    ...\Packages\<影子目录>\app\
   [ok]   environment          clean
   [ok]   module_list          90 modules
   [ok]   anti_cheat_present   ACE-Tray.exe
   [ok]   全部检测面已收敛：没有稳定特征暴露
```

启动后进程名是 `SessionHost.exe`（影子宿主），窗口标题是 `Control Panel`，
输入后端是 `StealthPostMessage`（日志里能看到 `stealth backend ready direct_syscall=True`）。

---

## 二、目录结构

```
stealth 目录\
├── Run-OkWW.cmd        双击启动（提权 + 预检 + 启动）
├── run.ps1             启动器主体
├── apply.ps1           部署 / 还原（-RestoreOnly、-Purge）
├── README.md           本文件
├── STEALTH.md          技术说明：原理、检测面对照、参数、限制
├── files\              ★ 只含新增文件，复制到安装根目录即可
│   └── data\apps\ok-ww\working\
│       ├── stealth_main.py          新入口（唯一新增的入口文件）
│       ├── stealth.json             框架配置
│       └── stealthfw\               独立框架（15 个模块）
│           ├── __init__.py          编排 + 配置注入
│           ├── adapters.py          ★ 与 ok/pyappify 的全部对接点
│           ├── backends.py          Stealth 输入后端
│           ├── native.py            PEB / syscall 存根 / PE 解析
│           ├── identity.py          命令行 / 环境块 / 模块链表
│           ├── naming.py            伪装名
│           ├── win_guard.py         自身窗口加固
│           ├── input_guard.py       输入 syscall 与抖动
│           ├── capture_guard.py     采集顺序与节拍
│           ├── proc_guard.py        句柄权限 / ACE 探测
│           ├── artifact_guard.py    日志脱敏 / 遥测 / 历史
│           ├── shadow.py            影子运行时
│           ├── selfcheck.py         检测面自检
│           ├── cli.py               python -m stealthfw ...
│           └── __main__.py
└── restore\            ★ 原版文件备份（还原用，不要覆盖到别处）
    ├── ok-ww.cmd
    └── data\apps\ok-ww\working\     13 个原版 .py
```

---

## 三、零侵入是怎么做到的

`ok` 框架里所有需要改的地方，都改成"运行时替换属性"，集中在 `stealthfw\adapters.py`：

| 目标 | 手段 | 解决什么 |
|---|---|---|
| `win32gui.PostMessage` | 换成 syscall 直发 | 输入注入走私有 `syscall` 存根，绕开 user32/win32u 导出表钩子 |
| `ok.util.window.get_exe_by_hwnd` | 换成低权限查询 | 对游戏进程不再申请 `PROCESS_VM_READ` |
| `ok.util.logger.config_logger` | 注入中性文件名 | 日志文件不再叫 `ok-script.log` |
| `ok.util.process._read_owner_*` / `_retain_mutex` | 统一改名 | `%TEMP%\ok-script-*.pid` 消失 |
| `pyappify.create_shortcut` | 注入 name/target/icon | 桌面快捷方式变成中性名 + 指向影子宿主 |
| `win32_gdi._window_class_name` | 改值 | 覆盖层窗口类名不可枚举出 `ok-script.*` |
| `ok.util.Analytics.Analytics.__init__` | 置空 | 遥测不上报 |
| `user32.BlockInput` / `genshin.SendInput` | 替换 | 旧后端的 `BlockInput` 特征消失 |
| `BaseCaptureMethod.get_frame` | 包一层计数 | 采集节拍加抖动 |
| 自身窗口 | 后台线程周期巡检 | 标题 / 不进任务栏 / 排除截屏（替代改 `ok/__init__.py`） |

外加一条**配置注入**（`stealthfw.configure(config)`，在构造 `OK` 之前）：
输入后端换成 `StealthPostMessage`（继承 ok 的 `PostMessageInteraction`，所以任务里的
`isinstance` 判断照旧成立）、窗口标题换成伪装名、采集后端按 WGC 优先重排、关闭遥测。

> 每一项都带 `_sfw` 标记，重复安装自动跳过；任何一项失败只记录，不影响应用启动。

---

## 四、自检与命令

```powershell
cd "...\data\apps\ok-ww\working"
$py = "...\data\apps\ok-ww\python\python.exe"
& $py -m stealthfw status                  # 配置 / 影子布局 / 各层结果
& $py -m stealthfw prepare --force         # 重建影子运行时
& $py -m stealthfw selfcheck --json --out r.json
# 在影子运行时里自检（看到的就是 ACE 能看到的东西）
& "$env:LOCALAPPDATA\Packages\<影子目录>\SessionHost.exe" -m stealthfw selfcheck
```

---

## 五、还原（两种粒度）

| 目标 | 操作 |
|---|---|
| 只还原框架代码 | `apply.ps1 -RestoreOnly`（用 `restore\` 覆盖回原版） |
| 还原 + 删掉本框架 | `apply.ps1 -RestoreOnly -Purge` |
| 只关掉伪装 | `working\stealth.json` → `"enabled": false` |
| 清影子目录 | 先 `cmd /c rmdir` 掉 `app`/`Lib`/`DLLs`/`Scripts`/`tcl` 五个 junction，再删目录 |

还原后直接用原版 `ok-ww.cmd` 启动即可（它已恢复原状）。

> `working\stealth_launch.cmd`、`working\stealth_shadow.txt` 是 `prepare` 生成的机器相关产物，
> 故意没打包，部署后自动重建。

---

## 六、说明

- `Run-OkWW.cmd` / `run.ps1` / `apply.ps1` 必须保持 **UTF-8 with BOM**（PowerShell 5.1 无 BOM
  会按 ANSI 解析，中文注释会吞掉换行导致语法错误）。
- 这套东西去掉的是**黑名单式命中**（进程名/路径/命令行/环境/模块链表/窗口标题/日志/快捷方式/互斥体）。
- **内核镜像加载回调、内存字符串、行为统计**三层客户端伪装覆盖不到 —— 是"降低被发现概率"，
  不是"保证不封号"。技术边界见 [STEALTH.md](STEALTH.md) 第五节。