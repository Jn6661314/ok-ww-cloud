"""工坊离线种子路径解析。

随包离线种子（角色代码 ``codes/*.zip``、coco 轴 ``coco_codes/*.zip``、索引 JSON）
默认放在运行目录 ``configs/workshop_cache``。历史上绿色包打包时曾把这份种子从
运行目录 ``working/`` 剥除，只在同包只读源码副本 ``repo/configs/workshop_cache``
里保留；而 ``configs/`` 又被增量更新排除，旧用户没法靠在线增量补回种子。

这里按 ``运行目录 → repo 只读副本`` 的顺序找第一个存在的路径；两者都没有时返回
运行目录下的预期路径，保持原有的"缺离线快照"行为（调用方据此给出明确提示）。
"""
from pathlib import Path

CACHE_FOLDER = "workshop_cache"


def _working_root() -> Path:
    from ok.util.config import Config
    return Path(Config.config_folder) / CACHE_FOLDER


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
    """候选种子根目录（运行目录在前，repo 只读副本在后），便于测试与排查。"""
    roots = [_working_root()]
    repo_root = _repo_root()
    if repo_root is not None:
        roots.append(repo_root)
    return roots


def seed_cache_path(*parts) -> Path:
    """返回 ``*parts`` 对应种子文件的第一个存在路径；都不存在时返回运行目录预期路径。"""
    rel = Path(*parts)
    working = _working_root() / rel
    candidates = [working]
    repo_root = _repo_root()
    if repo_root is not None:
        candidates.append(repo_root / rel)
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return working
