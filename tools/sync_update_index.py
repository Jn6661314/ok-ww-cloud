#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""构建并推送 update-index 分支（在线增量更新的版本清单源）。

update-index 分支内容：
  releases.json              —— 版本列表 + 每个版本的 manifest 引用
  manifests/<版本>.json      —— 每个版本的 update-manifest.json

客户端按 raw → jsDelivr → fastly → CNB → AtomGit 顺序读这些文件；清单按提交号
引用，绕开 jsDelivr 对分支内容的 12 小时缓存。

用法:
  python tools/sync_update_index.py --build-only --manifest dist/update-manifest.json
  python tools/sync_update_index.py --dry-run --manifest dist/update-manifest.json
  python tools/sync_update_index.py --manifest dist/update-manifest.json   # 构建并推送

凭据：GitHub 用 git credential manager 或 GITHUB_TOKEN；CNB/AtomGit 从
``.tokens/令牌填这里.txt`` 读取（不入库、不打印）。没配的源跳过，不影响其它源。

本脚本只推 update-index 分支，不动源码主分支（主分支照常用 git push）。
"""
import argparse
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from src import incremental_update as iu  # noqa: E402

REPO = 'Jn6661314/ok-ww-cloud'
REPO_NAME = 'ok-ww-cloud'
INDEX_BRANCH = 'update-index'
INDEX_FILE = 'releases.json'
MANIFEST_ASSET = 'update-manifest.json'
INDEX_FORMAT = 1
COMMIT_RE = re.compile(r'^[0-9a-f]{40}$')
SAFE_TAG_RE = iu._SAFE_TAG_RE

TOKEN_FILE = ROOT.parent / '.tokens' / '令牌填这里.txt'
CTX = ssl._create_unverified_context()


def git(*args, cwd=None, check=True):
    return subprocess.run(['git', *args], cwd=str(cwd or ROOT), check=check,
                          capture_output=True, text=True)


def github_token():
    value = os.environ.get('GITHUB_TOKEN') or os.environ.get('GH_TOKEN')
    if value:
        return value.strip()
    proc = subprocess.run(['git', 'credential', 'fill'],
                          input='protocol=https\nhost=github.com\n\n',
                          capture_output=True, text=True, cwd=str(ROOT),
                          env={**os.environ, 'GCM_INTERACTIVE': 'never', 'GIT_TERMINAL_PROMPT': '0'})
    for line in (proc.stdout or '').splitlines():
        if line.startswith('password='):
            return line.split('=', 1)[1].strip()
    return ''  # 没有 token 时仍可用普通 git push（凭据管理器）


def read_tokens():
    tokens = {}
    if TOKEN_FILE.is_file():
        for line in TOKEN_FILE.read_text(encoding='utf-8').splitlines():
            m = re.match(r'^(CNB_TOKEN|CNB_USER|ATOMGIT_TOKEN|ATOMGIT_USER|ATOMGIT_NS)=(\S+)',
                         line.strip())
            if m:
                tokens[m.group(1)] = m.group(2)
    return tokens


def api_json(url, token=''):
    headers = {'User-Agent': 'ok-ww-cloud-index-builder',
               'Accept': 'application/vnd.github+json'}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60, context=CTX) as resp:
        return json.loads(resp.read())


def load_local_manifest(path):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    iu.check_manifest(data)
    return data


def fetch_releases(token=''):
    """从 GitHub API 拉 release 列表。网络失败时允许用 --releases-json 离线文件。"""
    return api_json(f'https://api.github.com/repos/{REPO}/releases?per_page=100', token)


def published_with_manifest(releases):
    result = []
    for rel in releases:
        tag = rel.get('tag_name')
        if rel.get('draft') or not isinstance(tag, str) or not SAFE_TAG_RE.fullmatch(tag):
            continue
        result.append(rel)
    return result


def build_index(releases, manifest_versions, manifest_ref):
    """releases.json 内容：只列 update-index 分支里确实有清单的版本。"""
    if not COMMIT_RE.fullmatch(manifest_ref or ''):
        raise ValueError(f'manifest_ref 不是提交号: {manifest_ref!r}')
    items = []
    for rel in published_with_manifest(releases):
        tag = rel['tag_name']
        if tag not in manifest_versions:
            continue
        asset = next((a for a in (rel.get('assets') or [])
                      if a.get('name') == MANIFEST_ASSET), None)
        items.append({
            'version': tag,
            'prerelease': bool(rel.get('prerelease')),
            'published_at': rel.get('published_at'),
            'body': rel.get('body') or '',
            'manifest': f'manifests/{tag}.json',
            'manifest_ref': manifest_ref,
            'manifest_url': asset.get('browser_download_url') if asset else '',
        })
    items.sort(key=lambda r: iu.version_key(r['version']))
    return {'format': INDEX_FORMAT, 'repo': REPO, 'releases': items}


def write_branch_files(work_dir, manifests_by_version, index):
    """把清单与索引写进 update-index 工作副本。"""
    work = Path(work_dir)
    (work / 'manifests').mkdir(parents=True, exist_ok=True)
    for version, data in manifests_by_version.items():
        (work / 'manifests' / f'{version}.json').write_text(
            json.dumps(data, ensure_ascii=False, indent=0, sort_keys=True) + '\n',
            encoding='utf-8', newline='\n')
    (work / INDEX_FILE).write_text(
        json.dumps(index, ensure_ascii=False, indent=1, sort_keys=True) + '\n',
        encoding='utf-8', newline='\n')


def init_or_fetch_branch(git_dir, origin_url):
    git_dir = Path(git_dir)
    if not git_dir.is_dir():
        git('init', '-b', INDEX_BRANCH, str(git_dir))
        git('remote', 'add', 'origin', origin_url, cwd=git_dir)
        fetch = git('fetch', 'origin', INDEX_BRANCH, cwd=git_dir, check=False)
        if fetch.returncode == 0:
            git('checkout', '-B', INDEX_BRANCH, f'origin/{INDEX_BRANCH}', cwd=git_dir)
    return git_dir


def commit_all(git_dir, message):
    git('add', '-A', cwd=git_dir)
    staged = git('diff', '--cached', '--name-only', cwd=git_dir).stdout.strip()
    if not staged:
        return False
    git('-c', 'user.name=ok-ww-cloud-release', '-c', 'user.email=release@ok-ww.invalid',
        'commit', '-m', message, cwd=git_dir)
    return True


def push_targets(git_dir, token, tokens):
    """推 update-index 到各源；返回 {源: 是否成功}。没配的源跳过。"""
    results = {}
    # GitHub：用带 token 的 URL（有则快），否则用已配置的 origin
    gh_url = f'https://{token}@github.com/{REPO}.git' if token else \
        f'https://github.com/{REPO}.git'
    results['GitHub'] = git('push', gh_url, f'+HEAD:refs/heads/{INDEX_BRANCH}',
                            cwd=git_dir, check=False).returncode == 0
    if tokens.get('CNB_TOKEN'):
        url = f"https://cnb:{tokens['CNB_TOKEN']}@cnb.cool/{REPO}.git"
        results['CNB'] = git('push', url, f'+HEAD:refs/heads/{INDEX_BRANCH}',
                             cwd=git_dir, check=False).returncode == 0
    if tokens.get('ATOMGIT_TOKEN') and tokens.get('ATOMGIT_USER') and tokens.get('ATOMGIT_NS'):
        url = (f"https://{tokens['ATOMGIT_USER']}:{tokens['ATOMGIT_TOKEN']}"
               f"@atomgit.com/{tokens['ATOMGIT_NS']}/{REPO_NAME}.git")
        results['AtomGit'] = git('push', url, f'+HEAD:refs/heads/{INDEX_BRANCH}',
                                 cwd=git_dir, check=False).returncode == 0
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--manifest', help='当版 update-manifest.json 路径')
    parser.add_argument('--releases-json', help='离线 release 列表（默认走 GitHub API）')
    parser.add_argument('--work-dir', default=str(ROOT.parent / '_update-index.git'))
    parser.add_argument('--build-only', action='store_true', help='只构建不推送')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()

    token = github_token()
    tokens = read_tokens()

    # 当版清单
    local = load_local_manifest(args.manifest) if args.manifest else None
    releases = (json.loads(Path(args.releases_json).read_text(encoding='utf-8'))
                if args.releases_json else fetch_releases(token))
    published = published_with_manifest(releases)

    # 收集所有版本的清单：当版用本地文件，其余从 Release 附件下载
    manifests_by_version = {}
    if local:
        manifests_by_version[local['version']] = local
    for rel in published:
        tag = rel['tag_name']
        if tag in manifests_by_version:
            continue
        asset = next((a for a in (rel.get('assets') or [])
                      if a.get('name') == MANIFEST_ASSET), None)
        if not asset:
            continue
        url = asset.get('url')
        try:
            req = urllib.request.Request(url, headers={
                'User-Agent': 'ok-ww-cloud-index-builder',
                'Accept': 'application/octet-stream',
                **({'Authorization': f'Bearer {token}'} if token else {}),
            })
            with urllib.request.urlopen(req, timeout=120, context=CTX) as resp:
                data = json.loads(resp.read())
            iu.check_manifest(data, expected_version=tag)
            manifests_by_version[tag] = data
        except Exception as error:
            print(f'  [skip] {tag} 清单下载失败: {error}', file=sys.stderr)

    work = Path(args.work_dir)
    git_dir = init_or_fetch_branch(work, f'https://github.com/{REPO}.git')
    head = git('rev-parse', '--verify', 'HEAD', cwd=git_dir, check=False)
    manifest_ref = head.stdout.strip() if head.returncode == 0 else ''

    # 先提交 manifests 拿到稳定的 commit 号，再用它写 releases.json（绕开 CDN 缓存）
    (git_dir / 'manifests').mkdir(parents=True, exist_ok=True)
    for version, data in manifests_by_version.items():
        (git_dir / 'manifests' / f'{version}.json').write_text(
            json.dumps(data, ensure_ascii=False, indent=0, sort_keys=True) + '\n',
            encoding='utf-8', newline='\n')
    if commit_all(git_dir, 'update manifests'):
        manifest_ref = git('rev-parse', 'HEAD', cwd=git_dir).stdout.strip()

    if not COMMIT_RE.fullmatch(manifest_ref):
        raise SystemExit('拿不到清单提交号（manifests 未变化且分支无提交），无法构建索引')

    index = build_index(releases, set(manifests_by_version), manifest_ref)
    (git_dir / INDEX_FILE).write_text(
        json.dumps(index, ensure_ascii=False, indent=1, sort_keys=True) + '\n',
        encoding='utf-8', newline='\n')
    commit_all(git_dir, 'update index')

    versions = [r['version'] for r in index['releases']]
    print(f'versions={len(versions)}: {versions}')
    print(f'manifest_ref={manifest_ref[:12]}')

    if args.dry_run or args.build_only:
        print('--dry-run/--build-only：未推送')
        return
    results = push_targets(git_dir, token, tokens)
    for source, ok in results.items():
        print(f"  [{'OK' if ok else 'FAIL'}] push {source} {INDEX_BRANCH}")
    if not all(results.values()):
        sys.exit(1)


if __name__ == '__main__':
    main()
