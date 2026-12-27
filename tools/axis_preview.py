# -*- coding: utf-8 -*-
"""战斗排轴离线预演：不连游戏，把一段时间轴上要发的动作按顺序打出来。

用法（在运行副本目录下）：
    python tools/axis_preview.py                      # 用 configs/combat_axis.json，4C 轴预演 60 秒
    python tools/axis_preview.py --mode daily --seconds 45
    python tools/axis_preview.py --file D:\\okww\\configs\\combat_axis.json --mode tower
    python tools/axis_preview.py --write-default       # 只把默认轴写到 config 目录，便于手动改
"""
import argparse
import json
import os
import sys

WORK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if WORK not in sys.path:
    sys.path.insert(0, WORK)

from src.task import CombatAxis as axis  # noqa: E402


def config_dir():
    base = os.environ.get('OKWW_CONFIG_DIR')
    if base:
        return base
    try:
        from ok.util.config import Config
        from ok.util.file import get_relative_path
        return get_relative_path(Config.config_folder)
    except Exception:
        return os.path.join(WORK, 'configs')


def load(path):
    if not os.path.exists(path):
        raise SystemExit(f'没有这个文件：{path}')
    with open(path, 'r', encoding='utf-8') as handle:
        return axis.validate_store(json.load(handle))


def main():
    parser = argparse.ArgumentParser(description='排轴离线预演')
    parser.add_argument('--file', default=os.path.join(config_dir(), 'combat_axis.json'))
    parser.add_argument('--mode', default='combat_4c', choices=list(axis.COMBAT_MODES))
    parser.add_argument('--seconds', type=float, default=60.0)
    parser.add_argument('--write-default', action='store_true', help='只写一份默认轴到 config 目录')
    args = parser.parse_args()

    if args.write_default:
        path = os.path.join(config_dir(), 'combat_axis.json')
        axis.save_store(path, axis.default_store())
        print(f'默认轴已写入 {path}')
        return

    store = load(args.file)
    preset = axis.active_modules(store, args.mode)
    print(f'轴线：{args.file}')
    print(f'模式：{args.mode}（{axis.COMBAT_MODES[args.mode]}）  模块 {len(preset)} 个  '
          f'驻场 {axis.active_slot_times(store, args.mode)}  顺序 {axis.active_slot_order(store, args.mode)}')
    for line in axis.axis_preview(store, args.mode, args.seconds):
        print(line)


if __name__ == '__main__':
    main()
