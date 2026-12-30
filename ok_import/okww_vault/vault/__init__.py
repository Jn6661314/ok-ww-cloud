"""okww-vault: 可选安装的独立空间运行模式（随 okww_vault 插件分发）。

支持两种后端：
- container（默认）：OS 级隔离容器，无 Hyper-V / VMware / Windows Sandbox 依赖；
- vm：虚拟机模式，调用本机已有的 Hyper-V / VMware / VirtualBox / QEMU 或自定义命令
  启动 Windows 虚拟机，在 VM 内运行 okww 并连接宿主屏幕桥。

游戏本体留在真机主会话，两端只通过宿主屏幕桥传递画面与输入。
两种模式都不承诺绕过 ACE 检测或防封。
"""
from __future__ import annotations

__all__ = ['vault_config', 'win_vault', 'private_runtime', 'vm_provider', 'vault_launcher']
