"""命令行入口：``python -m stealthfw <命令>``。

命令
----
``prepare``    构建/修复影子运行时（``--force`` 重建链接）
``repair``     只核对/修复影子链接，不重新安装各层（启动器每次启动用这个）
``status``     打印配置、影子布局、自检摘要
``selfcheck``  逐项检测面自检（``--json``、``--out 文件``）
``verify``     预检门禁：有暴露项时退出码非 0（启动器用它做闸门）

设计意图：应用目录里只留 ``stealth_main.py`` 一个入口文件，其余逻辑都在包里，
方便整包删除或替换。
"""

from __future__ import annotations

import json
import os
import sys


def _app_root() -> str:
    from stealthfw import app_dir
    return app_dir()


def cmd_prepare(argv: list[str]) -> int:
    from stealthfw import install, shadow

    root = _app_root()
    install(root)
    try:
        report = shadow.build(root, force="--force" in argv)
    except Exception as error:  # noqa: BLE001
        print(f"shadow build failed: {error}", file=sys.stderr)
        return 2
    print(json.dumps({"report": report, **shadow.paths(root)}, indent=2))
    return 0


def cmd_repair(argv: list[str]) -> int:
    """只核对/修复影子链接，不重新安装各层。

    启动器每次启动都会跑它：链接都对时什么都不做（不复制、不重建），
    整包改名/搬家后链接指错时当场改指。不调 ``install()`` 是为了避免
    在启动器进程里把日志脱敏、痕迹清理这些副作用重复执行一遍。
    """
    from stealthfw import app_dir, load_settings, naming, shadow

    root = app_dir()
    settings = load_settings(root)
    naming.install(settings.get("seed"))
    try:
        report = shadow.build(root, force="--force" in argv)
    except Exception as error:  # noqa: BLE001
        print(f"shadow build failed: {error}", file=sys.stderr)
        return 2
    ready = shadow.is_ready(root)
    layout = shadow.paths(root)
    # 每次启动都清掉“除当前外、本项目”的旧影子，旧包还在也清；旧包下次启动会重建。
    # skipped = 正在运行的；failed = 删不掉的。两者都不算成功，必须让用户看见。
    skipped: list[str] = []
    failed: list[str] = []
    orphans = shadow.cleanup_others(layout["root"], current_app=root,
                                    skipped=skipped, failed=failed)
    print(json.dumps({"report": report, "ready": ready, "orphans_removed": orphans,
                      "cleanup_skipped_running": skipped, "cleanup_failed": failed,
                      **layout}, indent=2, ensure_ascii=False))
    return 0 if ready else 1


def cmd_cleanup(argv: list[str]) -> int:
    """手动清理旧影子。

    默认删两类：指向的安装已不存在的**孤儿**、指向当前安装的**旧替身**；
    `--force-orphans` 连认不出归属的孤儿也删；`--purge-others` 删本项目除当前外全部。
    `--dry-run` 只列出不删除。
    """
    from stealthfw import app_dir, load_settings, naming, shadow

    root = app_dir()
    settings = load_settings(root)
    naming.install(settings.get("seed"))
    layout = shadow.paths(root)
    dry_run = "--dry-run" in argv
    skipped: list[str] = []
    failed: list[str] = []
    if "--purge-others" in argv:
        removed = shadow.cleanup_others(layout["root"], current_app=root, dry_run=dry_run,
                                        skipped=skipped, failed=failed)
    else:
        force = "--force-orphans" in argv
        removed = shadow.cleanup_orphans(layout["root"], current_app=root,
                                         dry_run=dry_run, force=force)
    print(json.dumps({"dry_run": dry_run, "removed": removed,
                      "skipped_running": skipped, "failed": failed},
                     indent=2, ensure_ascii=False))
    return 0


def cmd_status(argv: list[str]) -> int:
    from stealthfw import app_dir, install, load_settings, shadow, state

    root = app_dir()
    settings = load_settings(root)
    install(root)
    payload = {
        "version": state().results and None,
        "settings_file": os.path.join(root, "stealth.json"),
        "seed": settings.get("seed"),
        "shadow": shadow.paths(root),
        "shadow_ready": shadow.is_ready(root),
        "layers": [{"step": name, "ok": ok, "detail": detail}
                   for name, ok, detail in state().results],
    }
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


def cmd_selfcheck(argv: list[str]) -> int:
    from stealthfw import selfcheck
    return selfcheck.main(argv)


def cmd_verify(argv: list[str]) -> int:
    """启动器闸门：返回 0 表示无暴露面。"""
    from stealthfw import selfcheck
    args = [item for item in argv if item not in ("--json",)]
    data = selfcheck.collect()
    out = selfcheck.write_report(data, selfcheck.out_path(args), "--json" in argv)
    failures = data.get("failures") or []
    print(out)
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    command, rest = argv[0], argv[1:]
    table = {
        "prepare": cmd_prepare,
        "repair": cmd_repair,
        "cleanup": cmd_cleanup,
        "status": cmd_status,
        "selfcheck": cmd_selfcheck,
        "verify": cmd_verify,
    }
    handler = table.get(command)
    if handler is None:
        print(f"unknown command: {command}\n", file=sys.stderr)
        print(__doc__, file=sys.stderr)
        return 2
    return handler(rest)
