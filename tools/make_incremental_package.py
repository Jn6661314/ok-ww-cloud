#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把两个版本清单的差异打成一个「增量更新包」zip，挂在 Release 附件里。

为什么要有它: 在线增量走 raw / gh-proxy 等镜像，网络抖动或镜像被封时，
用户可以下这个 zip，解压覆盖到安装目录的 ``working`` 目录即可，
不用下 500MB 整包。

用法::

    python tools/make_incremental_package.py \\
        --tag v1.10.30 \\
        --manifest dist/update-manifest.json \\
        --from-manifest ../_update-index.git/manifests/v1.10.29.json \\
        --commit 96a943d8

产物（默认写到 ../_pkg/incremental/）::

    ok-ww-custom-v1.10.30-update-from-v1.10.29.zip
    ok-ww-custom-v1.10.30-update-from-v1.10.29.zip.sha256

zip 内结构: 变更文件按安装目录的相对路径摆放（``src/...``、``bin/...``），
另附 ``update-manifest.json``（给在线更新器对账用）和 ``增量更新说明.txt``。

内容取自 git 对象（与在线更新下载的字节完全一致），不读工作区，
免得 CRLF/本地改动把哈希搞歪。
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT_DIR = ROOT.parent / '_pkg' / 'incremental'

# 客户端从 v1.10.24 起才带国内镜像入口（索引/清单/文件三类 URL 都在包里）。
MIRROR_SINCE = 'v1.10.24'

README_NAME = '增量更新说明.txt'


def git_blob(repo, commit, rel):
    out = subprocess.run(['git', '-C', repo, 'cat-file', 'blob', f'{commit}:{rel}'],
                         check=False, capture_output=True)
    if out.returncode != 0:
        raise RuntimeError(f'git cat-file 失败: {commit}:{rel} -> '
                           f'{out.stderr.decode("utf-8", "replace")[:200]}')
    return out.stdout


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def load_manifest(path):
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    if not isinstance(data.get('files'), dict):
        raise ValueError(f'{path} 不是 update-manifest.json（缺 files）')
    return data


def diff_manifests(old, new):
    """返回 (changed, removed)。changed 是新增或内容变了的文件。"""
    old_files = old.get('files') or {}
    new_files = new.get('files') or {}
    changed = [rel for rel, meta in new_files.items()
               if rel not in old_files or old_files[rel].get('sha256') != meta.get('sha256')]
    removed = [rel for rel in old_files if rel not in new_files]
    return sorted(changed), sorted(removed)


def build_readme(tag, from_tag, changed, removed, new_manifest):
    total = sum(int((new_manifest['files'][rel].get('size') or 0)) for rel in changed)
    lines = [
        f'增量更新包: {tag}',
        '',
        '【底包说明】',
        f'1. 这个 zip 只适用于「已经从 {from_tag} 升到 {tag}」这一跳；',
        f'   其它底包请用在线增量（客户端会自动按你自己的版本算差异），',
        '   或者下同版本的整包 7z。',
        f'2. 客户端 {MIRROR_SINCE} 及以上自带国内镜像入口，直接在客户端里点更新即可；',
        f'   {MIRROR_SINCE} 之前的版本镜像是缺的，请先用整包更新到 {MIRROR_SINCE} 或更高，',
        '   之后每次都能走增量（几十 MB 甚至几 MB 就够）。',
        f'3. 在线更新时不需要这个 zip，程序会自己挑镜像、逐个文件校验 SHA256。',
        '',
        '【手工用法】',
        '1. 完全退出 ok-ww（托盘也要退）。',
        '2. 解压本 zip，把里面的 src/ bin/ i18n/ 等目录覆盖到安装目录的',
        '   data\\apps\\ok-ww\\working\\ 下（保持相对路径，直接合并覆盖）。',
        '3. 如 zip 里带 removed-files.txt，里面列的文件是这一版删掉的，',
        '   按行删除对应文件（不删一般不影响启动）。',
        '4. 重新启动 ok-ww，设置页能看到版本号是 ' + tag + ' 即成功。',
        '',
        '【本包内容】',
        f'变更/新增文件: {len(changed)} 个，解压后约 {total / 1048576:.2f}MB',
        f'删除文件: {len(removed)} 个（见 removed-files.txt）',
        '',
        '变更清单:',
    ]
    for rel in changed:
        lines.append(f'  {rel}')
    if removed:
        lines.append('')
        lines.append('删除清单:')
        for rel in removed:
            lines.append(f'  {rel}')
    return '\n'.join(lines) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--tag', required=True, help='目标版本, 如 v1.10.30')
    parser.add_argument('--manifest', required=True, help='目标版本 update-manifest.json')
    parser.add_argument('--from-manifest', required=True, help='底包版本 update-manifest.json')
    parser.add_argument('--from-tag', help='底包版本号, 默认从清单里读')
    parser.add_argument('--commit', help='取文件用的提交号, 默认用清单里的 commit')
    parser.add_argument('--repo', default=str(ROOT))
    parser.add_argument('--out', help='输出 zip 路径')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args(argv)

    new = load_manifest(args.manifest)
    old = load_manifest(args.from_manifest)
    tag = args.tag
    from_tag = args.from_tag or old.get('version') or 'unknown'
    commit = args.commit or new.get('commit') or ''
    if not commit:
        raise SystemExit('[error] 清单里没有 commit, 请用 --commit 指定')

    changed, removed = diff_manifests(old, new)
    if not changed and not removed:
        print(f'[info] {from_tag} 与 {tag} 清单内容一样, 不用出增量包')
        return 0

    out = Path(args.out) if args.out else (
        DEFAULT_OUT_DIR / f'ok-ww-custom-{tag}-update-from-{from_tag}.zip')
    out.parent.mkdir(parents=True, exist_ok=True)

    total_bytes = sum(int((new['files'][rel].get('size') or 0)) for rel in changed)
    print(f'[diff] {from_tag} -> {tag}: 变化 {len(changed)} 个文件 '
          f'({total_bytes / 1048576:.2f}MB), 删除 {len(removed)} 个')

    if args.dry_run:
        for rel in changed:
            print(f'  + {rel}')
        for rel in removed:
            print(f'  - {rel}')
        print(f'[dry-run] 将写 {out}')
        return 0

    bad = []
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for rel in changed:
            data = git_blob(args.repo, commit, rel)
            expect = new['files'][rel].get('sha256')
            got = sha256_bytes(data)
            if expect and got != expect:
                bad.append(rel)
                print(f'[warn] {rel}: git 内容哈希与清单不一致 ({got[:12]} != {expect[:12]})')
            zf.writestr(rel.replace('\\', '/'), data)
        zf.writestr(README_NAME, build_readme(tag, from_tag, changed, removed, new))
        zf.writestr('update-manifest.json',
                    json.dumps(new, ensure_ascii=False, indent=2))
        if removed:
            zf.writestr('removed-files.txt', '\n'.join(removed) + '\n')

    if bad:
        print(f'[error] {len(bad)} 个文件哈希对不上清单, 增量包不可信')
        return 1

    digest = sha256_file(out)
    (out.parent / (out.name + '.sha256')).write_text(
        f'{digest}  {out.name}\n', encoding='ascii')

    size = out.stat().st_size
    print(f'[ok] 写出 {out}')
    print(f'[ok] zip {size / 1048576:.2f}MB, sha256={digest[:16]}…, 文件 {len(changed)} 个')
    return 0


if __name__ == '__main__':
    sys.exit(main())
