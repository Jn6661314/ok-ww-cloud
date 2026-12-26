"""发版前检查对外分享链接是否还能打开。

2026-12-26 的事故：v1.10.7~v1.10.23 的 release 正文里百度分享标识被截断成 15 位
（正常 23 位），用户点「百度网盘」直接 404。这个脚本把「链接能打开」变成发版前的
一道硬检查，而不是等用户报障。

用法::

    <python> tools/check_download_links.py            # 检查 releases/*.md 与内置兜底链接
    <python> tools/check_download_links.py --repo .   # 指定仓库根

退出码 0 = 全部可达；1 = 有打不开/形状不对的链接；2 = 网络不可用（无法判定）。
"""

from __future__ import annotations

import argparse
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

USER_AGENT = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/131.0 Safari/537.36')
URL_RE = re.compile(r'https?://pan\.(?:baidu\.com|quark\.cn)/[^\s<>"\'）)，。；]+')
# 与 src/update_check.py 保持一致：标识长度下限（百度 23 位，夸克 12 位十六进制）。
MIN_SHARE_ID = {'baidu': 20, 'quark': 8}


def kind_of(url):
    return 'baidu' if 'pan.baidu.com' in url else 'quark'


def share_id(url):
    return url.split('?', 1)[0].rstrip('/').rsplit('/', 1)[-1]


def shape_ok(url):
    """标识长度是否像真的（截断的地址不上网络也能判死）。"""
    return len(share_id(url)) >= MIN_SHARE_ID[kind_of(url)]


def classify(kind, status, text):
    """纯函数：按状态码与页面关键词给判定。

    * 404/410 → ``dead``
    * 200 且页面里有「提取码 / 分享的文件 / 保存到网盘」→ ``ok``
    * 200 但像是错误页 → ``dead``
    * 其它 → ``unknown``（不判死，但要人工看一眼）
    """
    if status in (404, 410):
        return 'dead'
    if status != 200:
        return 'unknown'
    body = text or ''
    if '你访问的页面不存在' in body or '链接错误' in body or '分享的文件已经被取消' in body:
        return 'dead'
    if kind == 'baidu' and ('提取码' in body or '请输入提取码' in body):
        return 'ok'
    if kind == 'quark' and ('保存到网盘' in body or '夸克网盘' in body or '文件' in body):
        return 'ok'
    return 'unknown'


def check_url(url, timeout=20):
    """实测一个链接；返回 (判定, 说明)。网络异常返回 unknown 而不是 dead。"""
    if not shape_ok(url):
        return 'dead', f'标识只有 {len(share_id(url))} 位，疑似截断'
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = response.getcode()
            text = response.read(200000).decode('utf-8', 'ignore')
    except urllib.error.HTTPError as error:
        return classify(kind_of(url), error.code, ''), f'HTTP {error.code}'
    except Exception as error:  # noqa: BLE001 - 网络问题不能判死
        return 'unknown', f'请求失败：{type(error).__name__}: {error}'
    return classify(kind_of(url), status, text), f'HTTP {status}'


def collect_links(repo):
    """收集 releases/*.md 里的分享链接（去重保序）。"""
    seen = []
    for path in sorted((Path(repo) / 'releases').glob('*.md')):
        for match in URL_RE.findall(path.read_text(encoding='utf-8', errors='ignore')):
            url = match.rstrip('.,;)')
            if url not in seen:
                seen.append(url)
    return seen


def version_tuple(name):
    """``v1.10.23.md`` → ``(1, 10, 23)``，用于挑最新一版。"""
    numbers = re.findall(r'\d+', Path(name).stem)
    return tuple(int(value) for value in numbers)


def latest_release_links(repo):
    """最新一版 release 说明里的链接：这些是用户真正会点到的，必须可达。"""
    folder = Path(repo) / 'releases'
    files = sorted(folder.glob('*.md'), key=version_tuple)
    if not files:
        return []
    text = files[-1].read_text(encoding='utf-8', errors='ignore')
    return [url.rstrip('.,;)') for url in URL_RE.findall(text)]


def builtin_links(repo):
    """从 src/update_check.py 里读内置兜底链接（存在时）。"""
    path = Path(repo) / 'src' / 'update_check.py'
    if not path.is_file():
        return []
    text = path.read_text(encoding='utf-8', errors='ignore')
    out = []
    for name in ('FALLBACK_QUARK_URL', 'FALLBACK_BAIDU_URL'):
        match = re.search(name + r"\s*=\s*'([^']+)'", text)
        if match:
            out.append(match.group(1))
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description='检查对外分享链接是否可打开')
    parser.add_argument('--repo', default='.', help='仓库根目录')
    parser.add_argument('--timeout', type=int, default=20)
    parser.add_argument('--strict-all', action='store_true',
                        help='历史版本里的旧链接失效也算失败（默认只看最新一版与内置兜底）')
    args = parser.parse_args(argv)

    must = []
    for url in latest_release_links(args.repo) + builtin_links(args.repo):
        if url not in must:
            must.append(url)
    all_links = []
    for url in collect_links(args.repo) + builtin_links(args.repo):
        if url not in all_links:
            all_links.append(url)
    if not all_links:
        print('没有找到任何分享链接')
        return 1

    dead_must = []
    dead_history = []
    unknown = []
    for url in all_links:
        verdict, detail = check_url(url, timeout=args.timeout)
        critical = url in must
        tag = '必须' if critical else '历史'
        print(f'[{verdict:7}][{tag}] {url}  ({detail})')
        if verdict == 'dead':
            (dead_must if critical else dead_history).append((url, detail))
        elif verdict == 'unknown':
            unknown.append((url, detail))

    print()
    print(f'共 {len(all_links)} 条（其中必须可达 {len(must)} 条）：'
          f'dead {len(dead_must) + len(dead_history)}，unknown {len(unknown)}')
    for label, rows in (('必须可达但打不开', dead_must), ('历史链接已失效（不影响当前版本）', dead_history)):
        if rows:
            print(f'{label}：')
            for url, detail in rows:
                print(f'  - {url}  {detail}')
    if dead_must:
        return 1
    if dead_history and args.strict_all:
        return 1
    if unknown and len(unknown) == len(all_links):
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
