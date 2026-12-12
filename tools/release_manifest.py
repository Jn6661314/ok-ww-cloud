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
    """用 git archive 取 commit 快照，逐文件算 sha256/size，生成清单。"""
    import hashlib
    import io
    import tarfile

    tar_bytes = git('archive', '--format=tar', commit, binary=True)
    files = {}
    with tarfile.open(fileobj=io.BytesIO(tar_bytes)) as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            rel = member.name
            if not _keep(rel):
                continue
            data = tf.extractfile(member).read()
            files[rel] = {'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data)}
    return {'format': iu.MANIFEST_FORMAT, 'version': version, 'commit': commit, 'files': files}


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
    print(f'wrote={target}', file=sys.stderr)


if __name__ == '__main__':
    main()
