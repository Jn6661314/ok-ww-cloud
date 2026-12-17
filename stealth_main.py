"""stealthfw 的启动入口（应用目录里唯一的自有入口文件）。

职责只有三件事，全部在 ok 之外完成：

1. ``stealthfw.install()`` —— 进程身份、窗口、输入、日志、遥测等层就位；
2. ``from config import config`` + ``stealthfw.configure(config)`` —— 用配置注入
   换上 Stealth 输入后端、伪装标题、采集顺序，**不改 config.py 一行**；
3. ``OK(config).start()`` —— 交给原版框架跑，任务逻辑原封不动。

想让 ok-ww 回到原版：删掉本文件和 ``stealthfw`` 目录，用原来的 ``ok-ww.cmd``
（或 ``main.py``）启动即可。
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def main() -> None:
    if HERE not in sys.path:
        sys.path.insert(0, HERE)

    from stealthfw import configure, install

    install(HERE)

    from config import config as app_config

    configure(app_config)

    from ok import OK

    OK(app_config).start()


if __name__ == "__main__":
    main()
