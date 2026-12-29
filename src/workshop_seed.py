"""工坊离线种子路径解析。

随包离线种子（角色代码 ``codes/*.zip``、coco 轴 ``coco_codes/*.zip``、索引 JSON）
默认放在运行目录 ``configs/workshop_cache``。绿色包打包时 ``configs/`` 会被剥除，
而且 ``configs/`` 又被增量更新排除；因此同包顶层 ``working/workshop_cache`` 也作为
一份随包种子（它会被增量更新清单同步），另有同包只读源码副本
``repo/configs/workshop_cache`` 兜底。

这里按 ``运行目录 configs → 运行目录顶层 → repo 只读副本`` 的顺序找第一个存在的
路径；三者都没有时返回运行目录下的预期路径，保持原有的"缺离线快照"行为。
"""
from pathlib import Path

CACHE_FOLDER = "workshop_cache"


def _working_root() -> Path:
    from ok.util.config import Config
    return Path(Config.config_folder) / CACHE_FOLDER


def _bundled_root() -> Path | None:
    """运行目录顶层的随包种子；它不在 configs/ 下，能跟着增量更新同步。"""
    try:
        from src.update_sources import app_root
        root = app_root() / CACHE_FOLDER
        if root.is_dir():
            return root
    except Exception:  # noqa: BLE001 单测/未初始化环境下没有 app_root，静默回退
        pass
    return None


def _repo_root() -> Path | None:
    """同包只读源码副本里的种子根；布局不符或读不到时返回 ``None``。"""
    try:
        from src.update_sources import app_root
        working_root = app_root()
        repo_root = working_root.parent / "repo" / "configs" / CACHE_FOLDER
        if repo_root.is_dir():
            return repo_root
    except Exception:  # noqa: BLE001 单测/未初始化环境下没有 app_root，静默回退
        pass
    return None


def seed_cache_roots() -> list[Path]:
    """候选种子根目录（运行目录 → 顶层随包副本 → repo 只读副本），便于排查。"""
    roots = [_working_root()]
    for extra in (_bundled_root(), _repo_root()):
        if extra is not None and extra not in roots:
            roots.append(extra)
    return roots


def seed_cache_path(*parts) -> Path:
    """返回 ``*parts`` 对应种子文件的第一个存在路径；都不存在时返回运行目录预期路径。"""
    rel = Path(*parts)
    working = _working_root() / rel
    candidates = [working]
    for root in (_bundled_root(), _repo_root()):
        if root is not None:
            candidates.append(root / rel)
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return working
