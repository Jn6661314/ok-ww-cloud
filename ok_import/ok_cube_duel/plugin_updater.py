# Copyright (c) 2026 Ryshcyn <https://github.com/Ryshcyn/ok-cube-duel>
# Licensed under the MIT License; see LICENSE in this directory.
# ok-ww-cloud 定制增量保留原作者署名，详见 README.md 与 docs/plugins.md。

"""In-app GitHub Release self-updater button for ok_cube_duel.

OK-WW v3.8.4+ hides the built-in Plugins page by default. This module attaches
a native "更新插件" button to this plugin's ImportedTaskTab header so users can
check GitHub Releases, download the latest archive, and stage it through OK-WW's
official ``stage_plugin_update`` API (applied atomically on next launch).
"""
from __future__ import annotations

import functools
import json
import threading
from pathlib import Path

DEFAULT_REPO = "Ryshcyn/ok-cube-duel"
# 定制版增量：本仓库随包插件含「失败自动重开」，不能再用上游压缩包整包覆盖（会冲掉增量）
CUSTOM_BUILD = True
CUSTOM_BUILD_REASON = "这是 ok-ww 定制版内置插件（含失败自动重开），请随 ok-ww 版本更新"
PLUGIN_DIR = Path(__file__).resolve().parent
PLUGIN_NAMESPACE = PLUGIN_DIR.name
_HOOK_MARKER = f"_ok_plugin_updater_{PLUGIN_NAMESPACE}"


def plugin_version(plugin_dir: Path = PLUGIN_DIR) -> str:
    try:
        manifest = json.loads((plugin_dir / "manifest.json").read_text(encoding="utf-8"))
        return str(manifest.get("version") or "").lstrip("v")
    except (OSError, ValueError, TypeError):
        return ""


def check_and_stage_update(
    plugin_dir: Path = PLUGIN_DIR,
    namespace: str = PLUGIN_NAMESPACE,
    default_repo: str = DEFAULT_REPO,
) -> tuple[bool, str]:
    """Check GitHub Releases and stage a newer plugin zip if available.

    Returns ``(staged, message)``. Raises on network/validation errors.
    """
    from ok.core.plugin_staging import pending_plugin_changes, stage_plugin_update
    from ok.core.plugins import (
        download_plugin,
        github_asset_source,
        github_release_assets,
        newer_plugin_version,
        read_plugin_source,
    )

    if CUSTOM_BUILD:
        return False, CUSTOM_BUILD_REASON
    if pending_plugin_changes().get(namespace):
        return False, "已有下载好的更新，重启 OK-WW 生效"

    version = plugin_version(plugin_dir)
    source = read_plugin_source(str(plugin_dir))
    repo = source["repository"] if source else default_repo
    assets = github_release_assets(repo)
    newer = [a for a in assets if not version or newer_plugin_version(a["tag"], version)]
    if not newer:
        return False, f"已是最新版本 v{version}" if version else "已是最新版本"

    asset = newer[0]
    prepared = download_plugin(asset)
    try:
        if prepared.manifest.get("file_name") != namespace:
            raise ValueError(f"下载的压缩包插件标识不匹配: {prepared.manifest.get('file_name')}")
        stage_plugin_update(prepared.path, source=github_asset_source(asset))
    finally:
        prepared.close()
    return True, f"已下载 {asset['tag']}，重启 OK-WW 后生效"


def install_updater_ui() -> None:
    """Hook ImportedTaskTab so this plugin's page shows a native 更新插件 button."""
    try:
        from PySide6.QtCore import QObject, QTimer, Signal
        from PySide6.QtWidgets import QHBoxLayout, QLabel
        from ok import Logger, og
        from ok.ui.qt.kit.buttons import Button
        from ok.ui.qt.kit.feedback import show_toast
        from ok.ui.qt.plugins.imported_tabs import ImportedTaskTab
    except Exception:
        return

    logger = Logger.get_logger(__name__)

    class _UpdateSignals(QObject):
        finished = Signal(bool, str)

    def _toast(parent, message: str, error: bool = False) -> None:
        show_toast(
            parent.window(),
            message,
            title="插件更新",
            tone="danger" if error else "success",
        )

    def _refresh(button, label) -> None:
        from ok.core.plugin_staging import pending_plugin_changes
        try:
            pending = pending_plugin_changes().get(PLUGIN_NAMESPACE) or {}
        except Exception:
            pending = {}
        version = plugin_version()
        staged = str(pending.get("version") or "").lstrip("v")
        if staged:
            button.setEnabled(False)
            button.setText(f"重启 OK-WW 应用 v{staged}")
            label.setText(f"v{version} → v{staged}" if version else f"→ v{staged}")
        else:
            button.setEnabled(True)
            button.setText("更新插件")
            label.setText(f"v{version}（定制版）" if version else "")

    def _start_update(tab, button, label) -> None:
        button.setEnabled(False)
        button.setText("检查更新中…")
        signals = _UpdateSignals(tab)

        def _on_done(is_error: bool, message: str) -> None:
            try:
                _toast(tab, message, error=is_error)
            finally:
                _refresh(button, label)
                signals.deleteLater()

        signals.finished.connect(_on_done)

        def _worker() -> None:
            try:
                _staged, msg = check_and_stage_update()
                signals.finished.emit(False, msg)
            except Exception as error:
                logger.error(f"{PLUGIN_NAMESPACE}: plugin update failed", error)
                signals.finished.emit(True, f"更新失败：{error}")

        threading.Thread(target=_worker, name=f"{PLUGIN_NAMESPACE}_updater", daemon=True).start()

    def _attach(tab) -> None:
        if getattr(tab, "namespace", None) != PLUGIN_NAMESPACE:
            return
        if getattr(tab, "_ok_plugin_update_button", None) is not None:
            return

        button = Button("更新插件", icon="refresh")
        button.setToolTip("从 GitHub 检查新版本，下载后重启 OK-WW 生效")
        label = QLabel("")

        attached = False
        root_layout = tab.layout()
        if root_layout is not None and root_layout.count() > 0:
            top_item = root_layout.itemAt(0)
            top_layout = top_item.layout() if top_item is not None else None
            if isinstance(top_layout, QHBoxLayout):
                top_layout.addWidget(label)
                top_layout.addWidget(button)
                attached = True

        if not attached:
            list_col = getattr(tab, "list_column", None)
            if list_col is not None:
                row = QHBoxLayout()
                row.setContentsMargins(0, 4, 0, 0)
                row.addWidget(button, 1)
                row.addWidget(label)
                list_col.addLayout(row)
                attached = True

        if not attached:
            return

        button.clicked.connect(lambda: _start_update(tab, button, label))
        tab._ok_plugin_update_button = button
        tab._ok_plugin_update_label = label
        _refresh(button, label)

    if not getattr(ImportedTaskTab, _HOOK_MARKER, False):
        original_init = ImportedTaskTab.__init__

        @functools.wraps(original_init)
        def _wrapped_init(self, *args, **kwargs):
            original_init(self, *args, **kwargs)
            try:
                _attach(self)
            except Exception as error:
                logger.error(f"{PLUGIN_NAMESPACE}: update button not installed", error)

        ImportedTaskTab.__init__ = _wrapped_init
        setattr(ImportedTaskTab, _HOOK_MARKER, True)

    def _attach_existing() -> None:
        try:
            mw = getattr(og, "main_window", None)
            tabs = getattr(mw, "imported_tabs", None) if mw is not None else None
            if isinstance(tabs, dict) and PLUGIN_NAMESPACE in tabs:
                _attach(tabs[PLUGIN_NAMESPACE])
        except Exception:
            pass

    try:
        QTimer.singleShot(0, _attach_existing)
    except Exception:
        _attach_existing()
