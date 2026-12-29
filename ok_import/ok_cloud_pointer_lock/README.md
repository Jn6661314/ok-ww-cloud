# ok_cloud_pointer_lock（云鸣潮视角锁 · 定制版适配）

原仓库：[Ryshcyn/ok-cloud-pointer-lock](https://github.com/Ryshcyn/ok-cloud-pointer-lock)（MIT）。
版权所有：Copyright (c) 2026 Ryshcyn；完整 MIT 许可声明见本目录 [`LICENSE`](LICENSE)。

## 这个副本和原版的区别

原版在自己的 `CloudPointerLockTask` 里替换 `ok.device.capture_methods.browser` 的
`FAKE_POINTER_LOCK_JS`，只支持 **真实锁定 / 伪锁定** 两档。定制版这边已经是
**三档（真实锁定 / 绝对坐标 / 伪锁定）+ 内置可逆桥接**，两套 JS 抢同一份 DOM 状态会
互相覆盖：伪锁定的 prototype 一旦被原版刷新，「绝对坐标」档就回不去，而且必须重启才生效。

所以本副本：

- **不再注入任何 JS**，只把插件开关映射到定制版 `BrowserCaptureMethod` 的两个方法：
  - `set_pointer_lock_mode('real' | 'off' | 'fake')` —— 运行中切档，不重载页面
  - `apply_hide_cursor(True | False)` —— 运行中开关「隐藏系统鼠标光标」
- **删掉了 `plugin_updater.py`**：它的「一键更新」会把上游两档版本拉回来覆盖适配层，
  一升级就坏。定制版的更新走包本体。
- 开关语义：**开启 = 真实锁定**（大世界可 360° 手动转视角，浏览器会收掉系统光标）；
  **关闭 = 绝对坐标**（不锁鼠标，适合后台挂机）。伪锁定档只保留内置配置里的复现入口。

## 装法与启停

随定制版进 `working\ok_import\ok_cloud_pointer_lock\`，任务名「云鸣潮真实鼠标锁」，
在插件管理页启用/停用。启停即时生效，不用重启。

## 已知边界

- 真实锁定需要窗口在前台：后台窗口拿不到 OS 级指针锁，Chromium 会拒绝，此时表现是
  退回绝对坐标（和原版一致）。
- 切到真实锁定后按 Alt/Esc 呼出菜单时鼠标仍被窗口捕获，这是浏览器行为，不是插件缺陷。
