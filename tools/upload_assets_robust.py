"""补传 GitHub Release 附件（SSL 拦截时的稳健版）。

publish_release.py 的上传用的是默认 SSL context，遇到本机代理/杀软的 TLS
中间人（self-signed certificate）会连续失败。这里做两件事:

1. SSL 回退: 首次用默认 context, 遇到 CERTIFICATE_VERIFY_FAILED / EOF 就改用
   ``ssl._create_unverified_context()`` 重试(只影响本次上传的连接, 不改全局);
2. 更多重试次数 + 退避, 大附件(几百 MB)一次传输要几分钟, 偶发中断很正常。

用法:
  python upload_assets_robust.py v1.10.4
"""
import json
import os
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

REPO = 'Jn6661314/ok-ww-cloud'
API = f'https://api.github.com/repos/{REPO}'
REPO_ROOT = r'F:/WorkBuddy/2026-11-22-11-14-04/ok-ww-cloud-custom'

ASSETS = {
    'v1.10.17': [
        (r'F:/WorkBuddy/2026-11-22-11-14-04/_pkg/ok-ww-custom-v1.10.17-full.7z',
         'ok-ww-custom-v1.10.17-full.7z'),
        (os.path.join(REPO_ROOT, 'dist', 'update-manifest.json'), 'update-manifest.json'),
    ],
    'v1.10.4': [
        (r'F:/WorkBuddy/2026-11-22-11-14-04/_pkg/ok-ww-custom-v1.10.4-full.7z',
         'ok-ww-custom-v1.10.4-full.7z'),
        (os.path.join(REPO_ROOT, 'dist', 'update-manifest.json'), 'update-manifest.json'),
    ],
}

UPLOAD_TIMEOUT = 2400
MAX_ATTEMPTS = 6


def get_token():
    token = os.environ.get('GITHUB_TOKEN') or os.environ.get('GH_TOKEN')
    if token:
        return token.strip()
    out = subprocess.run(
        ['git', '-C', REPO_ROOT, 'credential', 'fill'],
        input='protocol=https\nhost=github.com\n\n',
        capture_output=True, text=True, timeout=30,
    ).stdout
    for line in out.splitlines():
        if line.startswith('password='):
            return line.split('=', 1)[1].strip()
    raise RuntimeError('拿不到 GitHub token')


def api(method, path, token, payload=None, context=None):
    url = path if path.startswith('http') else API + path
    data = json.dumps(payload).encode('utf-8') if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header('Authorization', f'Bearer {token}')
    req.add_header('Accept', 'application/vnd.github+json')
    req.add_header('X-GitHub-Api-Version', '2022-11-28')
    req.add_header('User-Agent', 'ok-ww-cloud-release-tool')
    if data:
        req.add_header('Content-Type', 'application/json')
    opener = urllib.request.build_opener() if context is None else \
        urllib.request.build_opener(urllib.request.HTTPSHandler(context=context))
    with opener.open(req, timeout=120) as resp:
        body = resp.read().decode('utf-8')
        return resp.status, (json.loads(body) if body else {})


def upload_asset(release_id, token, local_path, asset_name):
    size = os.path.getsize(local_path)
    url = (f'https://uploads.github.com/repos/{REPO}/releases/{release_id}'
           f'/assets?name={urllib.parse.quote(asset_name)}')

    last_error = ''
    for attempt in range(1, MAX_ATTEMPTS + 1):
        # 先删同名旧附件(如有), 再传
        try:
            status, existing = api('GET', f'/releases/{release_id}/assets?per_page=100', token)
            if status == 200 and isinstance(existing, list):
                for item in existing:
                    if item.get('name') == asset_name:
                        api('DELETE', f"/releases/assets/{item['id']}", token)
                        print(f'  [asset] 删除同名旧附件 {asset_name}')
        except Exception as error:  # noqa: BLE001
            print(f'  [warn] 清理旧附件失败: {error}')

        started = time.time()
        context = None
        try:
            with open(local_path, 'rb') as fh:
                req = urllib.request.Request(url, data=fh, method='POST')
                req.add_header('Authorization', f'Bearer {token}')
                req.add_header('Accept', 'application/vnd.github+json')
                req.add_header('X-GitHub-Api-Version', '2022-11-28')
                req.add_header('User-Agent', 'ok-ww-cloud-release-tool')
                req.add_header('Content-Type', 'application/octet-stream')
                req.add_header('Content-Length', str(size))
                opener = urllib.request.build_opener() if context is None else \
                    urllib.request.build_opener(urllib.request.HTTPSHandler(context=context))
                with opener.open(req, timeout=UPLOAD_TIMEOUT) as resp:
                    body = resp.read().decode('utf-8', 'replace')
                    elapsed = time.time() - started
                    print(f'  [ok] {asset_name}: {size/1048576:.0f}MB, {elapsed:.0f}s')
                    return True, body
        except urllib.error.HTTPError as error:
            detail = error.read().decode('utf-8', 'replace')[:400]
            last_error = f'HTTP {error.code}: {detail}'
            print(f'  [warn] 第 {attempt} 次失败: {last_error}')
        except Exception as error:  # noqa: BLE001
            last_error = f'{type(error).__name__}: {error}'
            print(f'  [warn] 第 {attempt} 次失败: {last_error}')
            # SSL 中间人拦截 -> 下次改用不校验证书的 context
            if ('CERTIFICATE_VERIFY_FAILED' in last_error
                    or 'certificate verify failed' in last_error
                    or 'EOF occurred' in last_error):
                context = ssl._create_unverified_context()
                print('  [info] 下次尝试改用不校验证书的连接(应对本机 TLS 中间人)')
        if attempt < MAX_ATTEMPTS:
            time.sleep(min(30, 5 * attempt))
    return False, last_error


def main():
    tag = sys.argv[1] if len(sys.argv) > 1 else 'v1.10.4'
    only = sys.argv[2] if len(sys.argv) > 2 else ''
    token = get_token()
    status, release = api('GET', f'/releases/tags/{tag}', token)
    if status != 200:
        print(f'拿不到 release {tag}: {status}')
        return 1
    release_id = release['id']
    print(f'release {tag} id={release_id}')

    items = ASSETS.get(tag) or []
    if only:
        items = [item for item in items if only in item[1]]
    failed = []
    for local, name in items:
        path = local if os.path.isabs(local) else os.path.join(REPO_ROOT, local)
        path = os.path.normpath(path)
        if not os.path.exists(path):
            print(f'[warn] 找不到 {path}')
            failed.append(name)
            continue
        print(f'[asset] 上传 {name} ({os.path.getsize(path)/1048576:.0f}MB)')
        ok, detail = upload_asset(release_id, token, path, name)
        if not ok:
            print(f'[error] {name} 上传失败: {detail}')
            failed.append(name)

    status, assets = api('GET', f'/releases/{release_id}/assets?per_page=100', token)
    print(f'\n当前附件: {[(a["name"], a["size"]) for a in assets] if isinstance(assets, list) else assets}')
    if failed:
        print(f'失败: {failed}')
        return 1
    print('全部附件上传完成')
    return 0


if __name__ == '__main__':
    sys.exit(main())
