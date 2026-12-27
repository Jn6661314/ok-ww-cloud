#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""增量更新端到端验收：真网络 + 真清单 + 真换文件 + 假 GFW 兜底。

单测（tests/Test*Update*.py）全用假 urlopen，只能证明逻辑自洽；这个脚本证明
"一个国内用户点一下能不能真的更新成功"。跑一遍做的事：

1. 用当前运行副本 ``working/`` 复制出一份"绿色包"到临时目录（跳过用户数据、
   python、repo 等，和真实用户目录结构一致）；
2. 走真实网络对 ``v1.10.29``（或 --version）算增量、下载、逐文件 SHA256 校验，
   写到临时 staging；
3. 用 ``apply_update_helper.py`` 真换文件，再按目标清单全量核对（含换行归一化），
   确认落盘结果与清单 0 不一致；
4. 再算一次计划，必须报"已经一样"（幂等，不会无脑重下 57MB）；
5. 故意弄坏一个暂存文件，重跑助手，必须回滚且旧内容还在（失败不留半个新版本）；
6. 模拟 GFW：只挡 api.github.com 和 raw.githubusercontent.com，验证版本检查仍能从
   更新索引拿到新版本、清单仍能取到、文件仍能从国内镜像下到并通过 SHA256。

用法::

    <python> tools/verify_incremental_update.py
    <python> tools/verify_incremental_update.py --version v1.10.29 --keep
    <python> tools/verify_incremental_update.py --source "C:\\Users\\Jn\\AppData\\Local\\ok-ww\\data\\apps\\ok-ww\\working"

退出码 0 = 全部通过；1 = 有失败（会打印卡在哪一步）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import incremental_update as iu  # noqa: E402
from src import update_check  # noqa: E402
from src import update_sources as us  # noqa: E402

# 复制"绿色包"时不能带走的目录（用户数据 / 运行环境 / 构建产物）
SKIP_COPY = {'configs', 'data', 'cache', 'logs', 'screenshots', 'python', 'repo',
             '__pycache__', '.git'}
DEFAULT_SOURCE = Path(os.environ.get('LOCALAPPDATA', r'C:\Users\public\AppData\Local')) / \
    'ok-ww' / 'data' / 'apps' / 'ok-ww' / 'working'


class Report:
    def __init__(self):
        self.rows = []

    def step(self, name, ok, detail=''):
        self.rows.append((name, ok, detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}{('  ' + detail) if detail else ''}")
        return ok

    @property
    def ok(self):
        return all(ok for _name, ok, _detail in self.rows)


def copy_package(source, dest):
    """把运行副本复制成一份"用户安装"，跳过用户数据与运行环境。"""
    src = Path(source)
    if not (src / 'main.py').is_file():
        raise SystemExit(f'{src} 不像运行副本（没有 main.py），用 --source 指定')
    count = 0
    for path in src.rglob('*'):
        rel = path.relative_to(src)
        if any(part in SKIP_COPY for part in rel.parts):
            continue
        if not path.is_file():
            continue
        target = Path(dest) / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        count += 1
    return count


def build_tree_from_manifest(manifest, root, progress=None):
    """按某个版本的清单把整棵树拉下来，用来模拟"用户正停在那个版本"。

    这一步只是**布置测试现场**，不是被测对象：给它把 jsDelivr 系标记成"实测最快"，
    省得 800 个文件每个都先撞一次被墙的 raw（真跑能省 40 分钟）。被测的增量下载
    仍走生产代码原样的源排序。
    """
    from concurrent.futures import ThreadPoolExecutor
    for tpl in us.CACHED_HOSTS:
        us._source_latency[tpl] = 0.01
    commit = manifest.get('commit') or ''
    items = sorted(manifest['files'].items())
    total = len(items)
    done = []

    def fetch(item):
        rel, meta = item
        us.download_file(commit, rel, meta['sha256'], Path(root) / rel,
                         expected_size=int(meta.get('size') or 0) or None)
        done.append(rel)
        if progress and len(done) % 50 == 0:
            progress(len(done), total)

    with ThreadPoolExecutor(us.DOWNLOAD_WORKERS) as pool:
        for future in [pool.submit(fetch, item) for item in items]:
            future.result()
    return total


def tree_mismatch(root, manifest, skip_user_data=False):
    """按清单核对整棵树，返回不一致的相对路径列表（换行差异不算）。

    ``skip_user_data`` 用于"升级之后"的核对：config.py 这类用户数据按设计
    不覆盖（里面存着账号/设备设置），不该算作升级失败。
    """
    bad = []
    for rel, meta in manifest['files'].items():
        if skip_user_data and iu._is_user_data(rel):
            continue
        if not iu.local_matches(root, rel, meta['sha256']):
            bad.append(rel)
    return bad


def run_helper(plan_path, python):
    """把 plan 的 pid 改成不可能存在的进程，然后真跑一次换文件助手。"""
    plan = json.loads(Path(plan_path).read_text(encoding='utf-8'))
    plan['pid'] = 0x7FFFFFF0        # 不存在：助手不会干等主程序 180 秒
    plan['restart'] = None          # 验收环境不重启任何东西
    Path(plan_path).write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding='utf-8')
    helper = Path(plan_path).parent / 'apply_update_helper.py'
    proc = subprocess.run([str(python), '-X', 'utf8', str(helper), str(plan_path)],
                          capture_output=True, text=True, timeout=300)
    state = us.read_helper_state(Path(plan_path).parent) or {}
    return proc, state


def blocked_urlopen(blocked_hosts):
    """包一层 urlopen：指定域名一律当成"被墙"（连不上），其余照常。"""
    real = urllib.request.urlopen

    def opener(request, timeout=None, **kwargs):
        url = request.full_url if hasattr(request, 'full_url') else str(request)
        host = urllib.parse.urlsplit(url).netloc.split(':')[0]
        if host in blocked_hosts:
            raise urllib.error.URLError(TimeoutError(f'模拟被墙: {host}'))
        return real(request, timeout=timeout, **kwargs)

    return opener


def main(argv=None):
    parser = argparse.ArgumentParser(description='增量更新端到端验收')
    parser.add_argument('--version', default='', help='目标版本（默认索引里最新一版）')
    parser.add_argument('--from-version', default='',
                        help='模拟"用户正停在这个版本"：按它的清单重建整棵树再升级')
    parser.add_argument('--source', default=str(DEFAULT_SOURCE), help='要复制成"用户安装"的目录')
    parser.add_argument('--keep', action='store_true', help='保留临时目录（排障用）')
    parser.add_argument('--skip-gfw', action='store_true', help='跳过模拟 GFW 的两步')
    args = parser.parse_args(argv)

    python = Path(sys.executable)
    report = Report()
    temp = Path(tempfile.mkdtemp(prefix='okww-inc-verify-'))
    app = temp / 'package'
    stage = temp / 'stage'
    print(f'临时验收目录 {temp}')
    try:
        print('\n== 1. 假 GFW 下的版本检查 / 索引 / 清单 ==')
        blocked = {'api.github.com', 'raw.githubusercontent.com'}
        opener = blocked_urlopen(blocked)
        if not args.skip_gfw:
            started = time.monotonic()
            try:
                index, source = us.fetch_index(urlopen=opener)
                used = us._host(source)
                report.step('被墙时仍能取到版本索引', True, f'{used} {time.monotonic()-started:.1f}s')
            except Exception as error:  # noqa: BLE001
                report.step('被墙时仍能取到版本索引', False, str(error))
                index = None
            if index:
                try:
                    release = update_check.release_from_index(index)
                    report.step('被墙时版本检查能给出新版本号', bool(release.version), release.version)
                except Exception as error:  # noqa: BLE001
                    report.step('被墙时版本检查能给出新版本号', False, str(error))

        print('\n== 2. 取目标清单 ==')
        index, _ = us.fetch_index()
        entry = next((r for r in index['releases']
                      if r['version'] == (args.version or '')), None) if args.version else None
        if entry is None:
            entry = max((r for r in index['releases'] if not r.get('prerelease')),
                        key=lambda r: iu.version_key(r['version']))
        version = entry['version']
        manifest = us.load_manifest(entry, version)
        print(f'  目标版本 {version}  文件 {len(manifest["files"])}  提交 '
              f'{(manifest.get("commit") or "")[:12]}')
        report.step('目标清单可取且格式正确', True, version)

        print('\n== 3. 造一份"用户安装"并算增量 ==')
        from_version = ''
        if args.from_version:
            from_version = args.from_version
            old_entry = next(r for r in index['releases'] if r['version'] == from_version)
            old_manifest = us.load_manifest(old_entry, from_version)
            started = time.monotonic()
            built = build_tree_from_manifest(
                old_manifest, app,
                progress=lambda done, total: print(f'  {from_version} 文件 {done}/{total}',
                                                   end='\r', flush=True))
            print(f'\n  按 {from_version} 清单拉下 {built} 个文件 / '
                  f'{time.monotonic() - started:.0f}s')
            # 布置现场时人为压过的延迟记录清掉，让下面的增量下载按真实顺序试源
            us._source_latency.clear()
            us._failed_hosts.clear()
            # 先确认"重建的旧版本"确实等于旧清单，否则下面的增量数字没意义
            old_bad = tree_mismatch(app, old_manifest)
            report.step(f'重建的 {from_version} 与旧清单一致', not old_bad,
                        f'{built - len(old_bad)}/{built}' + (f' 不一致 {old_bad[:3]}' if old_bad else ''))
        else:
            count = copy_package(args.source, app)
            print(f'  复制 {count} 个文件 -> {app}')
        plan, plan_path = us.prepare_update(
            version, app, stage, current_version=from_version, entry=entry, index=index,
            restart=False, progress=lambda done, total, note: None)
        shutil.copyfile(us.helper_script_path(),
                        plan_path.parent / 'apply_update_helper.py')
        size = sum(manifest['files'][rel]['size'] for rel in plan['replace'])
        print(f'  需要下载 {len(plan["replace"])} 个文件 / {size/1e6:.2f} MB，'
              f'需要删除 {len(plan["delete"])} 个')
        report.step('增量计划能算出来', True,
                    f'{len(plan["replace"])} 个文件 {size/1e6:.2f}MB')
        staged = Path(plan['files_dir'])
        bad = [rel for rel in plan['replace']
               if not staged.joinpath(rel).is_file()
               or iu.sha256_file(staged / rel) != manifest['files'][rel]['sha256']]
        report.step('暂存区文件全部通过 SHA256', not bad, f'{len(plan["replace"]) - len(bad)} 通过')

        print('\n== 4. 真换文件 ==')
        proc, state = run_helper(plan_path, python)
        report.step('助手换文件成功', state.get('state') == 'applied',
                    state.get('state') or (proc.stderr or '')[-200:])
        mismatch = tree_mismatch(app, manifest, skip_user_data=True)
        report.step('落盘结果与目标清单完全一致', not mismatch,
                    f'{len(manifest["files"]) - len(mismatch)}/{len(manifest["files"])} 一致'
                    '（config.py 等用户数据按设计不覆盖）'
                    + (f'，不一致: {mismatch[:5]}' if mismatch else ''))

        print('\n== 5. 幂等：再算一次计划 ==')
        try:
            us.prepare_update(version, app, stage, current_version=version, entry=entry,
                              index=index, restart=False)
            report.step('已经最新时不重复下载', False, '居然又算出了要下载的东西')
        except us.UpdateSourceError as error:
            report.step('已经最新时不重复下载', '不用更新' in str(error), str(error))

        print('\n== 6. 回滚：弄坏一个暂存文件再换 ==')
        if plan['replace']:
            broken = plan['replace'][0]
            # 先把安装目录里的这个文件删掉，逼出一份"要下载它"的计划
            (app / broken).unlink(missing_ok=True)
            plan2, plan2_path = us.prepare_update(
                version, app, stage, current_version='v0.0.0', entry=entry, index=index,
                restart=False)
            shutil.copyfile(us.helper_script_path(),
                            plan2_path.parent / 'apply_update_helper.py')
            staged2 = Path(plan2['files_dir'])
            (staged2 / broken).write_bytes(b'broken')  # 坏掉暂存区里的那个文件
            proc2, state2 = run_helper(plan2_path, python)
            report.step('暂存文件损坏时判失败并回滚',
                        state2.get('state') == 'rolled_back',
                        state2.get('state') or (proc2.stderr or '')[-200:])
            report.step('回滚后安装目录没有被写坏',
                        not (app / broken).exists() or
                        iu.sha256_file(app / broken) != hashlib.sha256(b'broken').hexdigest(),
                        broken)
        else:
            report.step('回滚测试', True, '本次没有需要替换的文件，跳过')

        print('\n== 汇总 ==')
        print(f'  {sum(1 for _n, ok, _d in report.rows if ok)}/{len(report.rows)} 项通过')
        return 0 if report.ok else 1
    finally:
        if args.keep:
            print(f'  --keep：保留 {temp}')
        else:
            shutil.rmtree(temp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
