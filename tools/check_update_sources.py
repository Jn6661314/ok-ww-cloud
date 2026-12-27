#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""增量更新源体检: 逐个实测"版本索引 / 清单 / 单文件"在每个入口上到底能不能用。

为什么要这个脚本
----------------
``src/update_sources.py`` 里列了一串官方源与国内中转镜像（raw、jsDelivr 各节点、
jsdmirror、gh-proxy 系、ghproxy.net）。这些第三方镜像的可用性会变：某个节点
某天开始 502、开始挂 Cloudflare 验证、或者干脆 DNS 挂了。单测只用假 urlopen，
永远发现不了；用户的更新失败却是真实发生的。

这个脚本按真实网络逐个入口打一遍，给出:

* 版本索引 releases.json —— 每个入口 HTTP 状态 / 耗时 / 能否解析；
* 某版 update-manifest.json —— 同样逐个入口；
* 单文件（按清单取几个最小的文本 + 一个二进制）—— 每个入口下载后按 SHA256 校验。

退出码 0 = 关键路径（至少一个索引入口 + 一个清单入口 + 一个文件入口）全部可用；
1 = 有入口失效但还能靠别的兜底（打印建议）；2 = 关键路径不可用。

用法::

    <python> tools/check_update_sources.py
    <python> tools/check_update_sources.py --samples 5 --timeout 12
    <python> tools/check_update_sources.py --json out.json --version v1.10.29
"""
from __future__ import annotations

import argparse
import hashlib
import json
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src import update_sources as us  # noqa: E402

UA = 'ok-ww-cloud-source-check/1'
CTX = ssl._create_unverified_context()


def host(url):
    return urllib.parse.urlsplit(url).netloc


def timed_get(url, timeout):
    """GET 一次，返回 (状态码, 字节, 耗时秒, 错误文本)。状态码 0 表示网络层失败。"""
    started = time.monotonic()
    request = urllib.request.Request(url, headers={'User-Agent': UA})
    try:
        with urllib.request.urlopen(request, timeout=timeout, context=CTX) as response:
            data = response.read()
            return response.getcode(), data, time.monotonic() - started, ''
    except urllib.error.HTTPError as error:
        error.close()
        return error.code, b'', time.monotonic() - started, f'HTTP {error.code}'
    except Exception as error:  # noqa: BLE001 - 网络层什么都可能发生
        return 0, b'', time.monotonic() - started, f'{type(error).__name__}: {error}'


def pick_latest(index):
    releases = [r for r in index.get('releases') or [] if not r.get('prerelease')]
    if not releases:
        return None
    return max(releases, key=lambda r: tuple(int(x) for x in r['version'].lstrip('v').split('.')
                                             if x.isdigit()) if r.get('version') else ())


def pick_samples(manifest, count=3):
    """挑几个最小的文本文件 + 一个最大的二进制文件，覆盖"小文本"和"大文件"两条路。"""
    files = manifest.get('files') or {}
    # 空文件（很多 __init__.py 就是 0 字节）也能校验，但采样要挑有内容的，
    # 否则测不出"内容对不对"这件事。
    text = [(rel, meta) for rel, meta in files.items()
            if 0 < meta.get('size', 0) < 300_000 and rel.endswith(('.py', '.json', '.txt', '.md'))]
    text.sort(key=lambda item: item[1]['size'])
    binary = [(rel, meta) for rel, meta in files.items()
              if not rel.endswith(('.py', '.json', '.txt', '.md'))]
    binary.sort(key=lambda item: -item[1]['size'])
    samples = text[:max(1, count)]
    if binary:
        samples.append(binary[0])
    return samples


def check_index_sources(repo, timeout):
    rows = []
    urls = [t.format(repo=repo, ref=us.INDEX_BRANCH, path=us.INDEX_FILE) for t in us.INDEX_SOURCES]
    good = None
    for url in urls:
        status, data, cost, error = timed_get(url, timeout)
        versions = 0
        note = error
        if status == 200 and data:
            try:
                parsed = json.loads(data.decode('utf-8'))
                versions = len(parsed.get('releases') or [])
                if parsed.get('format') != us.INDEX_FORMAT:
                    note = '格式不对'
                elif good is None:
                    good = parsed
            except ValueError:
                note = '不是 JSON'
        rows.append({'kind': 'index', 'url': url, 'host': host(url), 'status': status,
                     'ok': status == 200 and versions > 0 and not note, 'ms': int(cost * 1000),
                     'versions': versions, 'note': note})
    return rows, good


def check_manifest_sources(entry, timeout):
    rows = []
    manifest = None
    for url in us.manifest_urls(entry):
        status, data, cost, error = timed_get(url, timeout)
        note = error
        size = 0
        if status == 200 and data:
            try:
                parsed = json.loads(data.decode('utf-8'))
                size = len(parsed.get('files') or {})
                if parsed.get('version') != entry.get('version'):
                    note = f"版本不符 {parsed.get('version')!r}"
                elif size == 0:
                    note = '清单是空的'
                elif manifest is None:
                    manifest = parsed
            except ValueError:
                note = '不是 JSON'
        rows.append({'kind': 'manifest', 'url': url, 'host': host(url), 'status': status,
                     'ok': status == 200 and size > 0 and not note, 'ms': int(cost * 1000),
                     'files': size, 'note': note})
    return rows, manifest


def check_file_sources(repo, commit, samples, timeout):
    rows = []
    ok_hosts = []
    for rel, meta in samples:
        path = urllib.parse.quote(rel, safe='/')
        for template in us.FILE_SOURCES:
            url = template.format(repo=repo, commit=commit, path=path)
            status, data, cost, error = timed_get(url, timeout)
            digest = hashlib.sha256(data).hexdigest() if status == 200 else ''
            ok = status == 200 and digest == meta['sha256']
            note = error or ('' if ok else ('校验不过' if status == 200 else ''))
            rows.append({'kind': 'file', 'url': url, 'host': host(url), 'rel': rel,
                         'status': status, 'ok': ok, 'ms': int(cost * 1000), 'note': note})
            if ok and host(url) not in ok_hosts:
                ok_hosts.append(host(url))
    return rows, ok_hosts


def report(rows, title):
    print(f'\n== {title} ==')
    width = max((len(r['host']) for r in rows), default=10)
    for row in rows:
        flag = 'OK  ' if row['ok'] else 'FAIL'
        extra = row.get('versions') or row.get('files') or ''
        print(f'  [{flag}] {row["host"]:<{width}} {row["status"]:>3} {row["ms"]:>6}ms  '
              f'{extra}  {row.get("note") or ""}')
        if not row['ok']:
            print(f'         {row["url"]}')


def main(argv=None):
    parser = argparse.ArgumentParser(description='实测增量更新各入口可用性')
    parser.add_argument('--version', default='', help='指定版本（默认索引里最新一版）')
    parser.add_argument('--samples', type=int, default=3, help='每类采样文件数')
    parser.add_argument('--timeout', type=int, default=15)
    parser.add_argument('--json', default='', help='把结果写到这个文件')
    args = parser.parse_args(argv)

    print(f'索引仓 {us.INDEX_REPO}@{us.INDEX_BRANCH}  文件仓 {us.PAYLOAD_REPO}')
    index_rows, index = check_index_sources(us.INDEX_REPO, args.timeout)
    report(index_rows, '版本索引 releases.json')

    if index is None:
        print('\n[FAIL] 没有任何入口能取到版本索引，增量更新对国内用户完全不可用')
        return 2

    entry = None
    if args.version:
        entry = next((r for r in index['releases'] if r['version'] == args.version), None)
    if entry is None:
        entry = pick_latest(index)
    if entry is None:
        print('\n[FAIL] 索引里没有可用版本')
        return 2
    print(f'\n目标版本 {entry["version"]}  manifest_ref={str(entry.get("manifest_ref"))[:12]}')

    manifest_rows, manifest = check_manifest_sources(entry, args.timeout)
    report(manifest_rows, '版本清单 update-manifest.json')
    if manifest is None:
        print('\n[FAIL] 没有任何入口能取到该版本清单')
        return 2

    commit = str(manifest.get('commit') or entry.get('manifest_ref') or '')
    samples = pick_samples(manifest, args.samples)
    print('\n采样文件: ' + ', '.join(rel for rel, _meta in samples))
    file_rows, ok_hosts = check_file_sources(us.PAYLOAD_REPO, commit, samples, args.timeout)
    report(file_rows, '单文件（按清单 SHA256 校验）')

    index_ok = [r for r in index_rows if r['ok']]
    manifest_ok = [r for r in manifest_rows if r['ok']]
    file_ok = [r for r in file_rows if r['ok']]
    print('\n== 汇总 ==')
    print(f'  索引可用入口 {len(index_ok)}/{len(index_rows)}')
    print(f'  清单可用入口 {len(manifest_ok)}/{len(manifest_rows)}')
    print(f'  文件可用入口 {len(ok_hosts)}/{len(us.FILE_SOURCES)}  '
          f'（{len(file_ok)}/{len(file_rows)} 次采样通过）')
    if ok_hosts:
        print('  文件可达的入口: ' + ', '.join(ok_hosts))
    dead = sorted({r['host'] for r in index_rows + manifest_rows + file_rows if not r['ok']})
    if dead:
        print('  有失败记录的入口: ' + ', '.join(dead) + '  （已失效的应从源列表里去掉或降权）')

    if args.json:
        Path(args.json).write_text(json.dumps({
            'index': index_rows, 'manifest': manifest_rows, 'file': file_rows,
            'version': entry['version'], 'commit': commit,
        }, ensure_ascii=False, indent=1), encoding='utf-8')
        print(f'  明细已写入 {args.json}')

    critical = bool(index_ok) and bool(manifest_ok) and bool(file_ok)
    if not critical:
        return 2
    # 有入口失效但整体可用: 提醒清理，不算失败
    return 1 if dead else 0


if __name__ == '__main__':
    sys.exit(main())
