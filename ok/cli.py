import argparse
import importlib
import os
import sys


DEFAULT_CONFIG_TARGETS = ("src.config:config", "config:config")


def _split_target(target):
    if ":" in target:
        module_name, attr_name = target.split(":", 1)
    else:
        module_name, attr_name = target, "config"
    if not module_name or not attr_name:
        raise ValueError(f"Invalid config target: {target}")
    return module_name, attr_name


def load_config(target=None):
    cwd = os.getcwd()
    if cwd not in sys.path:
        sys.path.insert(0, cwd)

    targets = (target,) if target else DEFAULT_CONFIG_TARGETS
    errors = []
    for item in targets:
        module_name, attr_name = _split_target(item)
        try:
            module = importlib.import_module(module_name)
            return getattr(module, attr_name)
        except Exception as e:
            errors.append(f"{item}: {e}")

    details = "\n".join(errors)
    raise RuntimeError(
        "Could not load config. Tried:\n"
        f"{details}\n"
        "Use --config module:attribute to point to your project config."
    )


def run_task_command(args):
    task = args.task_name or args.task
    if not task:
        raise ValueError("Task name is required. Use: ok run_task TaskName")

    from ok import run_task

    config = load_config(args.config)
    result = run_task(config, task=task, debug=args.debug, exit_after=args.exit_after)
    return 1 if result is False else 0


def run_gui_command(args):
    from ok import OK

    config = dict(load_config(args.config))
    config["gui"] = {"type": "qt"}
    if args.mcp:
        config["mcp"] = {**(config.get("mcp") or {}), "enabled": True}
        if args.mcp_port is not None:
            config["mcp"]["port"] = args.mcp_port
    OK(config).start()
    return 0


def run_mcp_command(args):
    from ok import OK

    config = dict(load_config(args.config))
    config['gui'] = None
    config['mcp'] = {**(config.get('mcp') or {}), 'enabled': True}
    if args.port is not None:
        config['mcp']['port'] = args.port
    runtime = OK(config)
    try:
        runtime.start_mcp_server()
        runtime.start()
    finally:
        runtime.quit()
        if runtime._mcp_server is not None:
            runtime._mcp_server.join()
    return 0


def run_web_command(args):
    """单电脑双机 core 模式: 无界面 + HTTP Web 控制台 (浏览器远程看画面/跑任务)。"""
    from ok import OK

    config = dict(load_config(args.config))
    config["gui"] = None
    web = dict(config.get("web") or {})
    web["enabled"] = True
    # 单电脑双机: 未显式传 --port / --token 时，沿用 dualpc.json 里 UI 保存的 Web 控制台设置。
    if getattr(args, "port", None) is None or getattr(args, "token", None) is None:
        try:
            from ok.dualpc.dualpc_config import load_settings
            dualpc = load_settings()
            if getattr(args, "port", None) is None:
                web.setdefault("port", dualpc.get("web_port") or 8800)
            if getattr(args, "token", None) is None:
                web.setdefault("token", dualpc.get("web_token") or "")
        except Exception:
            pass
    if getattr(args, "host", None):
        web["host"] = args.host
    if getattr(args, "port", None) is not None:
        web["port"] = args.port
    if getattr(args, "token", None) is not None:
        web["token"] = args.token
    config["web"] = web
    runtime = OK(config)
    try:
        runtime.start_web_server()
        runtime.start()
    finally:
        runtime.quit()
    return 0


def _add_resize_argument(parser):
    # The runtime reads --resize from sys.argv (ok.util.process.parse_arguments_to_map);
    # declaring it here validates it and lists it in --help.
    from ok.util.process import parse_resize_size
    parser.add_argument(
        "-r",
        "--resize",
        type=parse_resize_size,
        metavar="WIDTHxHEIGHT",
        help="Resize the game window's client area to this size after the game starts, e.g. 1920x1080",
    )


def build_parser():
    parser = argparse.ArgumentParser(prog="ok")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_task_parser = subparsers.add_parser("run_task", help="Run a task without starting the UI")
    run_task_parser.add_argument("task_name", nargs="?", help="Task name or class name to match")
    run_task_parser.add_argument("-t", "--task", help="Task name or class name to match")
    run_task_parser.add_argument("-d", "--debug", action="store_true", help="Run with debug mode enabled")
    run_task_parser.add_argument(
        "-e",
        "--exit",
        "--exit-after",
        "--exit_after",
        dest="exit_after",
        action="store_true",
        help="Exit the game and app after the task completes",
    )
    run_task_parser.add_argument(
        "-c",
        "--config",
        help="Config import target, for example src.config:config or config:config",
    )
    _add_resize_argument(run_task_parser)
    run_task_parser.set_defaults(func=run_task_command)

    gui_parser = subparsers.add_parser("gui", help="Run the Qt desktop UI")
    gui_parser.add_argument("-c", "--config", help="Config import target")
    _add_resize_argument(gui_parser)
    gui_parser.add_argument("--mcp", action="store_true", help="Enable localhost MCP task development")
    gui_parser.add_argument("--mcp-port", type=int, help="Local MCP port (default: project config or 8765)")
    gui_parser.set_defaults(func=run_gui_command)

    mcp_parser = subparsers.add_parser("mcp", help="Serve task files over localhost MCP without the UI")
    mcp_parser.add_argument("-c", "--config", help="Config import target")
    mcp_parser.add_argument("--port", type=int, help="Local MCP port (default: project config or 8765)")
    mcp_parser.set_defaults(func=run_mcp_command)

    web_parser = subparsers.add_parser("web", help="Run headless core service with a web console (单电脑双机)")
    web_parser.add_argument("-c", "--config", help="Config import target")
    web_parser.add_argument("--host", default=None, help="Bind address (default: project config web.host or 0.0.0.0)")
    web_parser.add_argument("--port", type=int, default=None, help="HTTP port (default: project config web.port or 8800)")
    web_parser.add_argument("--token", default=None, help="Optional access token (?token=... or X-Web-Token)")
    web_parser.set_defaults(func=run_web_command)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Exception as e:
        parser.exit(1, f"ok: error: {e}\n")


if __name__ == "__main__":
    raise SystemExit(main())
