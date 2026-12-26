# 战斗按键连发（修「浏览器按键掉包」）

## 问题
云鸣潮是浏览器云游戏，按键走 CDP `Input.dispatchKeyEvent`。网络/页面卡顿时偶尔吞掉
一次 keyDown 或 keyUp：日志写"已按 e"，游戏里没放技能、没切人，或者长按没松开。
用户侧描述就是"浏览器按键响应容易掉包"。

## 做法
战斗期间把每个发给浏览器的按键连发 N 次，间隔几十毫秒。一次被吞后面几次补上。

- 策略模块：`src/browser_key_repeat.py`
  - `settings(config)`：读配置 + 夹范围（次数 1~5，间隔 5~200 ms），脏值回落默认
  - `combat_scope()` / `combat_scoped` / `enter_combat` / `exit_combat`：战斗作用域（可嵌套）
  - `plan()`：战斗外或次数=1 时给 `(1, 0.0)`，否则给 `(N, 间隔秒)`
- 发送层：`ok/device/interaction_methods/browser.py::BrowserInteraction.send_key`
  按 `plan()` 循环 `keyboard.press`，两次之间 `asyncio.sleep(gap)`。
  （连发之间必须留缝：两条同键事件连着发，页面事件循环可能合并成一次。）
<!-- -->
- 战斗作用域挂在哪（只有这三处，都是纯战斗循环）：
  - `src/task/BaseCombatTask.combat_once` → `_combat_loop`（每日任务/刷本/聚落通用）
  - `src/task/AutoCombatTask._auto_combat_loop`（自动战斗触发任务）
  - `src/task/WastesTask.combat_loop`（海墟/深塔）

## 为什么只在战斗里
- 战斗是唯一"掉一次就亏一轮"的场景。
- 大世界连发会放大位移（走位键发两次 = 多走一格），菜单里会翻页，切人键连发可能连切两人。
  所以等待/收尾/切奶这些步骤故意留在作用域外，仍单发。

## 配置（设置 → 云游戏 → 输入与视角）
| 项 | 默认 | 说明 |
|---|---|---|
| 战斗按键重复次数 | 1（关闭） | 2~3 有效；1 = 与旧版完全一致 |
| 战斗按键重复间隔(毫秒) | 30 | 太小会被合并，太大手感变钝；30~50 合适 |

默认关闭是为了不改变所有人手感；遇到掉包的人开到 2 即可。

## 测试
`tests/TestBrowserKeyRepeat.py`（17 项）：配置夹范围与脏值、作用域嵌套/异常出栈、
`plan()` 战内外分支、`send_key` 在战斗内发 N 次且在战斗外只发 1 次、连发之间有 sleep、
策略层抛异常时退回单发、三条战斗循环的接线（源码断言）。
