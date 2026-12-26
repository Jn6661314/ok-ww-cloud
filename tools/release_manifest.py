#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""生成在线增量更新的 update-manifest.json（对某个 commit 的源码树）。

清单格式与 Moore-king (OKWW-GB/coco-ww-GB) 对齐：
  {"format":1, "version":"vX.Y.Z", "commit":"<40hex>", "files":{rel:{sha256,size}}}

只收录运行时文件（用 src.incremental_update 的排除规则），排除用户数据目录、
python 环境、构建产物、tests/releases/docs/tools 等开发期文件。版本号取 git tag
（优先）或 --version 显式指定。

用法:
  python tools/release_manifest.py <输出目录> [--commit HEAD] [--version vX.Y.Z]
输出:
  <输出目录>/update-manifest.json，stdout 打印 version= / files=（给发版脚本读）。
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src import incremental_update as iu  # noqa: E402

# 发版清单额外排除的开发期目录（不进 working/，不该被在线更新）
DEV_TOP = frozenset({'tests', 'tools', 'docs', 'releases', 'nectarlink-sidecar-src',
                     '_updater_study', '.github'})
DEV_FILES = frozenset({
    'restore.py', 'AGENT_INSTALL_PROMPT.md', 'AGENT_INSTALL_DUALPC.md', '一键恢复.bat',
    '.gitignore', 'README.md', 'CHANGES.md', 'LICENSE.txt',  # 文档不进 working/，且每次发版都变
})


def git(*args, binary=False):
    out = subprocess.run(['git', '-C', str(ROOT), *args], check=True, capture_output=True)
    return out.stdout if binary else out.stdout.decode('utf-8').strip()


def _keep(rel):
    if iu._is_excluded(rel):
        return False
    parts = rel.split('/')
    if parts[0] in DEV_TOP:
        return False
    if rel in DEV_FILES:
        return False
    return True


def build_manifest(commit, version):
    """按 commit 的**原始 blob** 逐文件算 sha256/size，生成清单。

    不能用 ``git archive`` / 工作区文件：Windows 上 ``core.autocrlf=true`` 时
    archive 会把文本转成 CRLF（实测 v1.10.23 清单 622/797 个文件与 GitHub 上的
    内容不一致，增量更新每个文本文件都过不了 SHA256 校验）。GitHub raw / jsDelivr /
    中转镜像给的都是仓库里的原始 blob（LF），所以这里也必须按 blob 取。
    """
    import hashlib

    entries = [(rel, oid) for rel, oid in _tree_blobs(commit) if _keep(rel)]
    files = {}
    for rel, oid, data in _iter_blobs(entries):
        files[rel] = {'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data)}
    return {'format': iu.MANIFEST_FORMAT, 'version': version, 'commit': commit, 'files': files}


def _tree_blobs(commit):
    """列出 commit 里的全部 blob：[(相对路径, 对象号)]。"""
    out = subprocess.run(['git', '-C', str(ROOT), 'ls-tree', '-r', '-z', '--full-tree', commit],
                         check=True, capture_output=True).stdout
    for chunk in out.split(b'\0'):
        if not chunk:
            continue
        meta, _, rel = chunk.partition(b'\t')
        parts = meta.split()
        if len(parts) < 3 or parts[1] != b'blob':
            continue
        yield rel.decode('utf-8'), parts[2].decode('ascii')


def _iter_blobs(entries):
    """一次 git cat-file --batch 取回所有 blob 原始内容（不经过换行符转换）。"""
    if not entries:
        return
    request = '\n'.join(oid for _rel, oid in entries) + '\n'
    out = subprocess.run(['git', '-C', str(ROOT), 'cat-file', '--batch'],
                         input=request.encode('ascii'), check=True, capture_output=True).stdout
    pos = 0
    for rel, _oid in entries:
        newline = out.index(b'\n', pos)
        header = out[pos:newline].split()
        if len(header) < 3 or header[1] != b'blob':
            raise RuntimeError(f'取不到 {rel} 的内容：{out[pos:newline]!r}')
        size = int(header[2])
        body = out[newline + 1:newline + 1 + size]
        pos = newline + 1 + size + 1  # 尾部还有一个 \n
        yield rel, _oid, body


def worktree_diff_count(manifest):
    """清单与当前工作区**内容**不一致的文件数（换行符差异不算）。

    只是提示：工作区有未提交改动时，清单按提交内容发，用户拿到的是提交版；
    但打包整包的人容易把未提交改动一起打进去，两者就对不上了。
    """
    import hashlib
    differ = 0
    for rel, meta in manifest['files'].items():
        path = ROOT / rel
        try:
            data = path.read_bytes()
        except OSError:
            differ += 1
            continue
        if (hashlib.sha256(data).hexdigest() == meta['sha256']
                or hashlib.sha256(data.replace(b'\r\n', b'\n')).hexdigest() == meta['sha256']):
            continue
        differ += 1
    return differ


def resolve_commit(ref):
    return git('rev-parse', ref)


def resolve_version(ref, explicit=None):
    if explicit:
        return explicit
    # 优先用指向该 commit 的 tag（取版本最大的一个）
    tags = git('tag', '--points-at', ref).splitlines()
    versions = [t for t in tags if iu._SAFE_TAG_RE.fullmatch(t)]
    if versions:
        return sorted(versions, key=lambda v: (iu.version_key(v) or ()))[-1]
    # 回退：从 releases/ 目录里最新的 md 文件名
    release_dir = ROOT / 'releases'
    candidates = [p.stem for p in release_dir.glob('v*.md')
                  if iu._SAFE_TAG_RE.fullmatch(p.stem)]
    if candidates:
        return sorted(candidates, key=lambda v: (iu.version_key(v) or ()))[-1]
    sys.exit('无法解析版本号，请用 --version 指定')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('out_dir')
    parser.add_argument('--commit', default='HEAD')
    parser.add_argument('--version', default='')
    args = parser.parse_args()

    commit = resolve_commit(args.commit)
    version = resolve_version(args.commit, args.version or None)
    manifest = build_manifest(commit, version)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    target = out / 'update-manifest.json'
    target.write_text(json.dumps(manifest, ensure_ascii=False, indent=0, sort_keys=True) + '\n',
                      encoding='utf-8', newline='\n')
    print(f'version={version}')
    print(f'files={len(manifest["files"])}', file=sys.stderr)
    print(f'commit={commit[:12]}', file=sys.stderr)
    differ = worktree_diff_count(manifest)
    if differ:
        print(f'[warn] 清单有 {differ} 个文件与当前工作区不一致（工作区有未提交改动，'
              f'在线更新按清单内容为准，不受影响）', file=sys.stderr)
    print(f'wrote={target}', file=sys.stderr)


if __name__ == '__main__':
    main()
