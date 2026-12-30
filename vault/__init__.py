"""okww-vault: 可选安装的独立虚拟空间（OS 级容器）运行模式。

让 ok-ww 本体运行在独立隔离空间里，游戏本体仍留在真机主会话：
两者之间只通过本地回环的视频/输入桥通信，不共享桌面、不打开游戏进程句柄。
不依赖 Hyper-V / VMware / Windows Sandbox，因此不引入 ACE 的虚拟机执行环境特征。
"""
from __future__ import annotations

__all__ = ['vault_config', 'win_vault', 'private_runtime', 'vault_launcher']
