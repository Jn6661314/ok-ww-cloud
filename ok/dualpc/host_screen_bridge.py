"""兼容入口：旧代码里的 ok.dualpc.host_screen_bridge 仍然可用。

真正的独立被控端脚本在仓库根目录 host_bridge/okww_host_bridge.py；
在 ok-ww 运行时请通过 BridgeRuntime 启动独立子进程，不要在本进程内 serve_forever。
"""
import importlib.util
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[2] / "host_bridge" / "okww_host_bridge.py"
_spec = importlib.util.spec_from_file_location("okww_host_bridge_impl", str(_SCRIPT))
_impl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_impl)

for _k, _v in vars(_impl).items():
    if not _k.startswith("__"):
        globals()[_k] = _v


def main(argv=None):
    return _impl.main(argv)


if __name__ == "__main__":
    main()