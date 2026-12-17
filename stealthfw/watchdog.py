"""工坊护栏：在插件加载完成后，给它挂上两个运行时保护。

不碰插件文件，只在进程内替换两个函数：

1. ``delete_custom_team``：删队伍原来是 GUI 线程里直接 ``shutil.rmtree``，目录被占用
   或权限异常时整个界面卡死。改成同盘 ``os.replace`` 秒移到 ``.trash``，真正删除交给
   后台线程。
2. ``_reload_live_team_code``：任务运行中把已实例化的角色对象换成新类，等于在战斗
   线程脚下换地板。运行中跳过，下次开始任务自然生效。

先前还带过一个“卡死取证”（IsHungAppWindow + faulthandler）的线程，实测窗口卡死时
连该线程一起停住，从未抓到过现场，已移除。
"""

from __future__ import annotations

import logging
import os
import sys
import shutil
import threading
import time

logger = logging.getLogger("stealthfw.watchdog")

_started = False


# --------------------------------------------------------------------------
# 工坊护栏
# --------------------------------------------------------------------------
def _patch_reload(cls) -> None:
    current = getattr(cls, "_reload_live_team_code", None)
    if current is None or getattr(current, "_sfw", False):
        return

    def _reload_live_team_code(self, team, _original=current):
        executor = getattr(self, "executor", None)
        if executor is not None and getattr(executor, "current_task", None) is not None:
            logger.info("workshop reload skipped: a task is running, "
                        "imported code takes effect on the next start")
            return 0
        return _original(self, team)

    _reload_live_team_code._sfw = True
    _reload_live_team_code._sfw_original = current
    cls._reload_live_team_code = _reload_live_team_code
    logger.info("workshop reload guard installed")


def _patch_delete(module) -> None:
    """把“删队伍”从 GUI 线程里挪开。

    插件原来的做法是在按钮回调里直接 ``shutil.rmtree``，目录带异常 ACL、被占用
    或指向慢设备时整个界面就一起卡死。这里改成同盘 ``os.replace`` 秒移到
    ``configs/custom_teams/.trash``（只改父目录项，不碰子项 ACL），真正删除丢给
    后台线程；移不动就退化成后台删除，界面立刻返回。
    """
    current = getattr(module, "delete_custom_team", None)
    if current is None or getattr(current, "_sfw", False):
        return

    def delete_custom_team(team, _original=current):
        loader = sys.modules.get("src.char.CustomCharLoader")
        if loader is None:
            try:
                from src.char import CustomCharLoader as loader
            except Exception:  # noqa: BLE001
                return _original(team)

        folder = None
        try:
            folder = loader.get_custom_team_folder(team)
            trash = loader.get_custom_team_root() / ".trash"
            trash.mkdir(parents=True, exist_ok=True)
            target = trash / f"{folder.name}-{int(time.time() * 1000)}"
            os.replace(str(folder), str(target))
            threading.Thread(target=shutil.rmtree, args=(str(target),),
                             kwargs={"ignore_errors": True}, name="team-trash", daemon=True).start()
            logger.info(f"custom team moved to trash: {target.name}")
        except Exception as error:  # noqa: BLE001
            logger.warning(f"safe team delete fell back to background remove: {error}")
            if folder is not None:
                threading.Thread(target=shutil.rmtree, args=(str(folder),),
                                 kwargs={"ignore_errors": True}, name="team-trash", daemon=True).start()
        try:
            loader.clear_team_char_cache(loader.normalize_team(team))
        except Exception:  # noqa: BLE001
            logger.debug("clear team cache failed", exc_info=True)
        return folder

    delete_custom_team._sfw = True
    delete_custom_team._sfw_original = current
    module.delete_custom_team = delete_custom_team
    logger.info("workshop safe delete installed")


def patch_workshop() -> bool:
    """给已加载的工坊模块挂上护栏（可重复调用，直到插件加载出来为止）。"""
    from stealthfw import enabled

    found = False
    for module in list(sys.modules.values()):
        cls = getattr(module, "WorkshopTab", None)
        if not isinstance(cls, type):
            continue
        found = True
        if enabled("integrate.guard_workshop_reload", True):
            _patch_reload(cls)
        if enabled("integrate.safe_team_delete", True):
            _patch_delete(module)
    return found


# --------------------------------------------------------------------------
def _loop(interval: float, attempts: int) -> None:
    for _ in range(attempts):
        time.sleep(interval)
        try:
            if patch_workshop():
                logger.info("workshop guard installed, watchdog thread exits")
                return
        except Exception:  # noqa: BLE001
            logger.debug("workshop guard failed", exc_info=True)
    logger.info("workshop plugin never loaded, guard thread gives up")


def start(interval: float = 2.0, attempts: int = 60) -> str:
    global _started
    if _started:
        return "already"
    _started = True
    thread = threading.Thread(target=_loop, args=(interval, attempts),
                              name="workshop-guard", daemon=True)
    thread.start()
    return f"every {interval}s, max {attempts} tries"
