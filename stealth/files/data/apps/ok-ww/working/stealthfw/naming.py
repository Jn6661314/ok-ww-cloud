"""Stable, per-install disguise names.

Everything the process exposes as a *string* (window class, window title,
mutex name, temp file, log file, shadow runtime path and file name) is derived
from one seed so a single install always looks consistent instead of changing
names every launch - changing names each run is itself a fingerprint.

The seed lives in ``stealth.json`` next to ``main.py``.  Delete that key to
rotate every name on the next start.
"""

from __future__ import annotations

import hashlib
import os
import random

_POOLS = {
    "exe": ["RuntimeHost", "SessionHost", "ConsoleHost", "AppService",
            "ShellHost", "ClientHost", "WorkstationHost"],
    "loader": ["boot", "entry", "session", "launch", "startup", "host"],
    "overlay": ["CanvasHost", "FrameSinkHost", "DesktopLayer", "GlassSurface",
                "CompositorHost", "LayerHost"],
    "log": ["runtime", "session", "service", "activity", "console"],
    # 108 个通用工具风窗口名：像正常软件，不指名任何大厂/系统应用
    # （不用 Notepad/资源管理器/任务管理器这类系统名，不碰 QQ/微信等品牌）。
    "title": [
        "Notes", "Recorder", "Studio Console", "Workbench", "Kiosk Panel",
        "MediaBar", "Control Panel", "Desk Assistant",
        "Task List", "Quick Memo", "Memo Pad", "Daily Log", "Work Log",
        "Time Sheet", "Time Tracker", "Task Tracker", "Habit Tracker",
        "Goal Tracker", "Focus Timer", "Study Timer", "Pomodoro Timer",
        "Countdown Timer", "World Clock", "Alarm Panel", "Stopwatch",
        "Calendar View", "Agenda Panel", "Planner Board", "Kanban Desk",
        "Sprint Board", "Ticket Desk", "Issue Tracker", "Bug Tracker",
        "Code Notes", "Snippet Box", "Markdown View", "Text Tools",
        "File Tools", "Batch Rename", "Hash Check", "Hex Peek",
        "Log Viewer", "Diff Panel", "Compare Tool", "Merge Panel",
        "Font Preview", "Color Picker", "Palette Board", "Gradient Lab",
        "Image View", "Photo Peek", "Screenshot Tool", "Screen Snip",
        "Crop Tool", "Resize Tool", "Format Convert", "Audio Peek",
        "Voice Memo", "Sound Level", "Tuner Panel", "Metronome",
        "Radio Log", "Podcast Box", "Video Peek", "Frame Viewer",
        "Subtitle Tool", "Media Tag", "Playlist Panel", "Library View",
        "Book Shelf", "Reading List", "Flash Cards", "Vocab Box",
        "Quiz Panel", "Grade Book", "Lesson Plan", "Whiteboard",
        "Sketch Pad", "Draw Board", "Mind Map", "Flow Chart",
        "Diagram Tool", "Sticky Wall", "Idea Box", "Project Hub",
        "Task Queue", "Job Runner", "Cron Panel", "Service Log",
        "Event Stream", "Sensor Read", "Device Panel", "Network Log",
        "Ping Panel", "Speed Test", "Bandwidth Log", "Data Sync",
        "Backup Panel", "Clone Tool", "Disk Peek",
        "Clean Panel", "Cache View", "Style Guide",
        "Theme Studio", "Icon Tray", "Widget Bar",
        "Side Panel", "Quick Launch",
    ],
    # 影子目录位置池：(环境变量, 子目录名)。全部是用户级正常位置——
    # 禁 TEMP（会被清理）、禁 ProgramData（机器级共享可见性高）、
    # 禁盘根/怪路径（反而像恶意软件）。前 7 个子目录名与历史版本
    # 的 LOCALAPPDATA 池重合，保证旧影子扫描/迁移无遗漏。
    "location": [
        ("LOCALAPPDATA", "Programs"), ("LOCALAPPDATA", "Apps"),
        ("LOCALAPPDATA", "AppData"), ("LOCALAPPDATA", "Binaries"),
        ("LOCALAPPDATA", "Components"), ("LOCALAPPDATA", "Cache"),
        ("LOCALAPPDATA", "Packages"),
        ("APPDATA", "Programs"), ("APPDATA", "Apps"),
        ("APPDATA", "Components"), ("APPDATA", "Cache"),
        ("APPDATA", "Tools"),
    ],
    "thread": ["Worker", "Pool", "Dispatcher", "Timer", "Queue"],
}

_state: dict = {}
_seed: str = ""


def _hex(rng: random.Random, digits: int) -> str:
    return "".join(rng.choice("0123456789abcdef") for _ in range(digits))


def install(seed: str | None = None) -> dict:
    """(Re)initialise the name table.  ``seed`` may come from ``stealth.json``."""
    global _seed
    if not seed:
        seed = hashlib.sha256(os.urandom(32)).hexdigest()[:32]
    _seed = seed
    rng = random.Random(seed)
    base_env, folder = rng.choice(_POOLS["location"])
    base = os.environ.get(base_env, os.path.expanduser("~"))
    programs = os.path.join(base, folder)
    exe = rng.choice(_POOLS["exe"])
    loader = rng.choice(_POOLS["loader"])
    _state.clear()
    _state.update({
        "seed": seed,
        "shadow_parent": programs,
        "shadow_dir": os.path.join(programs, _hex(rng, 8)),
        "exe_name": f"{exe}.exe",
        "loader_name": f"{loader}.py",
        "overlay_class": f"{rng.choice(_POOLS['overlay'])}_{_hex(rng, 4)}",
        "gui_title": f"{rng.choice(_POOLS['title'])}",
        "mutex": f"{_hex(rng, 8)}-{_hex(rng, 4)}-{_hex(rng, 4)}-"
                 f"{_hex(rng, 4)}-{_hex(rng, 12)}",
        "temp_prefix": _hex(rng, 6),
        "log_basename": f"{rng.choice(_POOLS['log'])}-{_hex(rng, 4)}",
        "thread_prefix": rng.choice(_POOLS["thread"]),
        "clipboard_class": f"ClipboardHost_{_hex(rng, 4)}",
        "tray_class": f"TrayHost_{_hex(rng, 4)}",
    })
    return dict(_state)


def shadow_parents() -> list[str]:
    """可能存放影子运行时的父目录（历史 seed 可能落在不同池/不同基目录里）。

    覆盖位置池全部 (基目录, 子目录) 组合——旧影子清理扫描整个池，
    位置迁移后旧影子才会被找到并清掉。
    """
    seen: list[str] = []
    for base_env, folder in _POOLS["location"]:
        base = os.environ.get(base_env, os.path.expanduser("~"))
        path = os.path.join(base, folder)
        if path not in seen:
            seen.append(path)
    return seen


def get(key: str, default=None):
    return _state.get(key, default)


def all_names() -> dict:
    return dict(_state)


def thread_name(original: str) -> str:
    """Map a descriptive thread name onto a neutral one.

    Python sets the native thread description from ``threading.Thread.name``
    (3.10+), so names like ``ok-script`` / ``ExitWatchdog`` end up visible to
    anything that enumerates threads of the process.
    """
    prefix = _state.get("thread_prefix", "Worker")
    if not original:
        return f"{prefix}-000"
    suffix = hashlib.sha1(original.encode("utf-8")).hexdigest()[:3]
    return f"{prefix}-{suffix}"


def sanitize_text(text: str, replacements: dict | None = None) -> str:
    """Scrub paths and product names out of a log line."""
    if not isinstance(text, str):
        return text
    table = replacements or {}
    scrubbed = text
    for needle, logo in table.items():
        if needle and needle in scrubbed:
            scrubbed = scrubbed.replace(needle, logo)
    return scrubbed
