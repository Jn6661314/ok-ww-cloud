# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


# -*- coding: utf-8 -*-
"""update_sources 单元测试：多源回退、失败降权、SHA256 校验、plan 生成。

用注入的 urlopen（离线 fake）模拟多源，不实际联网。
"""
import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from src import incremental_update as iu
from src import update_sources as us


class FakeResponse:
    def __init__(self, body):
        self._body = body if isinstance(body, bytes) else body.encode('utf-8')
        self._pos = 0

    def read(self, size=-1):
        if size is None or size < 0:
            chunk = self._body[self._pos:]
            self._pos = len(self._body)
            return chunk
        chunk = self._body[self._pos:self._pos + size]
        self._pos += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def make_opener(routes):
    """routes: dict url -> bytes 或 Exception。返回可注入的 urlopen。"""
    def opener(request, timeout=None):
        url = request.full_url if hasattr(request, 'full_url') else request
        value = routes.get(url)
        if isinstance(value, Exception):
            raise value
        if value is None:
            raise urllib.error.HTTPError(url, 404, 'not found', None, None)
        return FakeResponse(value)
    return opener


def index_json():
    return json.dumps({
        'format': 1,
        'repo': us.PAYLOAD_REPO,
        'releases': [
            {'version': 'v1.9.6', 'manifest': 'manifests/v1.9.6.json',
             'manifest_ref': 'c' * 40, 'manifest_url': ''},
            {'version': 'v1.9.5', 'manifest': 'manifests/v1.9.5.json',
             'manifest_ref': 'b' * 40, 'manifest_url': ''},
        ],
    }).encode('utf-8')


class SourceTemplatesTest(unittest.TestCase):
    """文件源指向主仓，索引源指向独立更新仓；国内中转只是拉取侧代理。"""

    def test_file_sources_point_to_payload_repo(self):
        self.assertGreaterEqual(len(us.FILE_SOURCES), 4)
        for tpl in us.FILE_SOURCES:
            url = tpl.format(repo=us.PAYLOAD_REPO, commit='a' * 40, path='config.py')
            self.assertIn('ok-ww-cloud', url)
            self.assertNotIn('custom-updates', url)
            self.assertTrue(url.startswith('https://'))

    def test_index_sources_point_to_updates_repo(self):
        self.assertGreaterEqual(len(us.INDEX_SOURCES), 4)
        for tpl in us.INDEX_SOURCES:
            url = tpl.format(repo=us.INDEX_REPO, ref='main', path='releases.json')
            self.assertIn('ok-ww-custom-updates', url)
            self.assertTrue(url.startswith('https://'))

    def test_cn_mirrors_proxy_same_raw_repo(self):
        # 国内中转都代理 raw.githubusercontent.com 的同一仓库，不是独立源。
        cn = [t for t in us.FILE_SOURCES if 'gh-proxy.com' in t or 'ghproxy.net' in t]
        self.assertGreaterEqual(len(cn), 3)
        for tpl in cn:
            self.assertIn('raw.githubusercontent.com/{repo}', tpl)

    def test_cn_mirror_coverage(self):
        """国内可达入口要覆盖三类：jsDelivr 多节点 / jsdmirror / gh-proxy 多节点。"""
        joined = '\n'.join(us.FILE_SOURCES + us.INDEX_SOURCES)
        for host in ('cdn.jsdelivr.net', 'fastly.jsdelivr.net', 'gcore.jsdelivr.net',
                     'testingcf.jsdelivr.net', 'cdn.jsdmirror.com', 'gh-proxy.com',
                     'hk.gh-proxy.com', 'edgeone.gh-proxy.com', 'ghproxy.net'):
            self.assertIn(host, joined)
        # 文件和索引的入口数必须一致，否则某一类内容在国内会少几条路。
        self.assertEqual(len(us.FILE_SOURCES), len(us.INDEX_SOURCES))

    def test_every_source_has_unique_host(self):
        """同域名只留一条：重复源只会让首次尝试变慢，不会多一条活路。"""
        for templates in (us.FILE_SOURCES, us.INDEX_SOURCES):
            hosts = [us._host(t.format(repo='a/b', commit='c' * 40, ref='main', path='x'))
                     for t in templates]
            self.assertEqual(len(hosts), len(set(hosts)), hosts)

    def test_no_legacy_cnb_or_atomgit(self):
        for templates in (us.FILE_SOURCES, us.INDEX_SOURCES):
            for tpl in templates:
                self.assertNotIn('cnb.cool', tpl)
                self.assertNotIn('atomgit', tpl)


class FetchIndexTest(unittest.TestCase):
    def setUp(self):
        us._failed_hosts.clear()
        us._source_latency.clear()

    def test_fetch_index_from_first_source(self):
        url = us.INDEX_SOURCES[0].format(repo=us.INDEX_REPO, ref=us.INDEX_BRANCH, path=us.INDEX_FILE)
        opener = make_opener({url: json.dumps({'format': 1, 'releases': []})})
        data, used = us.fetch_index(urlopen=opener)
        self.assertEqual(data['format'], 1)
        self.assertEqual(used, url)

    def test_fetch_index_falls_back_on_network_error(self):
        bad = urllib.error.URLError('no route')
        url0 = us.INDEX_SOURCES[0].format(repo=us.INDEX_REPO, ref=us.INDEX_BRANCH, path=us.INDEX_FILE)
        url1 = us.INDEX_SOURCES[1].format(repo=us.INDEX_REPO, ref=us.INDEX_BRANCH, path=us.INDEX_FILE)
        routes = {url0: bad, url1: json.dumps({'format': 1, 'releases': []})}
        data, used = us.fetch_index(urlopen=make_opener(routes))
        self.assertEqual(used, url1)

    def test_all_sources_fail(self):
        def always_fail(request, timeout):
            raise urllib.error.URLError('offline')
        with self.assertRaises(us.UpdateSourceError):
            us.fetch_index(urlopen=always_fail_opener)


def always_fail_opener(request, timeout):
    raise urllib.error.URLError('offline')


def always_open(fn):
    def opener(request, timeout):
        return fn(request, timeout)
    return opener


class DownloadFileTest(unittest.TestCase):
    def setUp(self):
        us._failed_hosts.clear()
        us._source_latency.clear()

    def test_download_verifies_sha256(self):
        data = b'hello content'
        sha = iu.sha256_bytes(data)
        url = us.FILE_SOURCES[0].format(repo=us.PAYLOAD_REPO, commit='a' * 40, path='src/x.py')
        opener = make_opener({url: data})
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'sub' / 'x.py'
            us.download_file('a' * 40, 'src/x.py', sha, dest, urlopen=opener)
            self.assertEqual(dest.read_bytes(), data)
            # 已存在且正确 → 不再请求（opener 里没有该 url 也能过）
            us.download_file('a' * 40, 'src/x.py', sha, dest, urlopen=opener)

    def test_download_reports_byte_progress(self):
        data = b'x' * (130 * 1024)
        sha = iu.sha256_bytes(data)
        url = us.FILE_SOURCES[0].format(repo=us.PAYLOAD_REPO, commit='a' * 40, path='src/big.py')
        seen = []
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'big.py'
            us.download_file('a' * 40, 'src/big.py', sha, dest, urlopen=make_opener({url: data}),
                             expected_size=len(data), progress=lambda *args: seen.append(args))
            self.assertEqual(dest.stat().st_size, len(data))
        self.assertTrue(seen)
        self.assertEqual(seen[-1][0], len(data))
        self.assertEqual(seen[-1][1], len(data))

    def test_measured_latency_reorders_sources(self):
        urls = [t.format(repo=us.PAYLOAD_REPO, commit='a' * 40, path='src/x.py')
                for t in us.FILE_SOURCES]
        us._source_latency[us._host(urls[2])] = 0.01
        us._source_latency[us._host(urls[0])] = 9.0
        self.assertEqual(us._ordered(urls)[0], urls[2])

    def test_index_order_puts_uncached_mirrors_first(self):
        """releases.json 按分支取，会缓存 12 小时：CDN 入口必须排在不缓存的中转后面。"""
        urls = [t.format(repo=us.INDEX_REPO, ref='main', path='releases.json')
                for t in us.INDEX_SOURCES]
        # 即使 CDN 实测最快，也不能排在第一位（否则新版本会被缓存挡住）
        for tpl in us.CACHED_HOSTS:
            for url in urls:
                if us._host(url) == tpl:
                    us._source_latency[tpl] = 0.001
        ordered = us._ordered(urls, fresh_first=True)
        self.assertNotIn(us._host(ordered[0]), us.CACHED_HOSTS)
        # 不要求 freshness 时（按 commit 取不可变文件），仍按延迟优先
        self.assertIn(us._host(us._ordered(urls)[0]), us.CACHED_HOSTS)

    def test_fetch_index_uses_fresh_order(self):
        slow_cdn = 'https://cdn.jsdelivr.net/gh/{}/main/releases.json'.format(us.INDEX_REPO)
        live = 'https://gh-proxy.com/https://raw.githubusercontent.com/{}/main/releases.json'.format(us.INDEX_REPO)
        # CDN 先被记成又快又通，只要它进了缓存型名单就不该被优先取
        us._source_latency[us._host(slow_cdn)] = 0.001
        routes = {live: json.dumps({'format': 1, 'releases': []})}
        data, used = us.fetch_index(urlopen=make_opener(routes))
        self.assertEqual(used, live)

    def test_bad_content_rejected_then_other_source(self):
        good = b'correct'
        good_sha = iu.sha256_bytes(good)
        # 第一个源返回错误内容，第二个源返回正确内容
        u0 = us.FILE_SOURCES[0].format(repo=us.PAYLOAD_REPO, commit='a' * 40, path='src/x.py')
        u1 = us.FILE_SOURCES[1].format(repo=us.PAYLOAD_REPO, commit='a' * 40, path='src/x.py')
        routes = {u0: b'wrong', u1: good}
        opener = make_opener(routes)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'x.py'
            us.download_file('a' * 40, 'src/x.py', good_sha, dest, urlopen=opener)
            self.assertEqual(dest.read_bytes(), b'correct')


class PrepareUpdateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        us._failed_hosts.clear()
        us._source_latency.clear()

    def tearDown(self):
        self.tmp.cleanup()

    def test_prepare_writes_plan(self):
        app = self.root / 'app'
        app.mkdir()
        (app / 'src').mkdir()
        (app / 'src' / 'same.py').write_bytes(b'old')
        (app / 'src' / 'new.py').unlink(missing_ok=True)

        commit = 'a' * 40
        manifest = {'format': 1, 'version': 'v1.9.6', 'commit': commit, 'files': {
            'src/same.py': {'sha256': iu.sha256_bytes(b'new'), 'size': 3},
            'src/new.py': {'sha256': iu.sha256_bytes(b'added'), 'size': 5},
        }}
        index = {'format': 1, 'repo': us.PAYLOAD_REPO, 'releases': [
            {'version': 'v1.9.6', 'manifest': 'manifests/v1.9.6.json', 'manifest_ref': commit},
        ]}
        # 文件路径按 FILE_SOURCES[0] 模板从主仓取，commit=a*40
        file_url = 'https://raw.githubusercontent.com/{}/{}/src/same.py'.format(us.PAYLOAD_REPO, commit)
        new_url = 'https://raw.githubusercontent.com/{}/{}/src/new.py'.format(us.PAYLOAD_REPO, commit)
        routes = {file_url: b'new', new_url: b'added'}

        manifest_url = 'https://raw.githubusercontent.com/{}/{}/manifests/v1.9.6.json'.format(us.INDEX_REPO, commit)
        routes[manifest_url] = json.dumps(manifest).encode('utf-8')

        def opener(request, timeout=None):
            url = request.full_url
            if url in routes:
                return FakeResponse(routes[url])
            return FakeResponse(b'')

        plan, plan_path = us.prepare_update(
            'v1.9.6', app, self.root / 'stage', current_version='v1.9.5',
            urlopen=opener, entry=index['releases'][0], index=index,
            commit=commit, restart=False)
        self.assertEqual(plan['replace'], ['src/new.py', 'src/same.py'])
        self.assertTrue(plan_path.is_file())
        stored = json.loads(plan_path.read_text(encoding='utf-8'))
        self.assertEqual(stored['to'], 'v1.9.6')
        self.assertIsNone(stored['restart'])
        # 助手换文件前要拿这份哈希复核暂存区，免得杀毒软件改过的文件被换进去
        self.assertEqual(stored['hashes']['src/same.py'], iu.sha256_bytes(b'new'))
        assert (self.root / 'stage' / 'v1.9.6' / 'files' / 'src' / 'same.py').read_bytes() == b'new'


class LargeFileSourceTest(unittest.TestCase):
    """jsDelivr 单文件 20MB 上限：超了必返 403，别把请求浪费在它身上。"""

    def test_big_file_skips_jsdelivr(self):
        urls = us._file_urls('a' * 40, 'bin/sidecar.exe', expected_size=25 * 1024 * 1024)
        hosts = {us._host(url) for url in urls}
        self.assertFalse(hosts & us.CACHED_HOSTS)
        self.assertIn('gh-proxy.com', hosts)
        self.assertIn('raw.githubusercontent.com', hosts)

    def test_small_file_keeps_jsdelivr(self):
        urls = us._file_urls('a' * 40, 'src/x.py', expected_size=4096)
        hosts = {us._host(url) for url in urls}
        self.assertTrue(hosts & us.CACHED_HOSTS)

    def test_unknown_size_keeps_every_source(self):
        self.assertEqual(len(us._file_urls('a' * 40, 'src/x.py')),
                         len(us.FILE_SOURCES))

    def test_download_big_file_survives_without_jsdelivr(self):
        data = b'z' * 1024
        sha = iu.sha256_bytes(data)
        url = us.FILE_SOURCES[0].format(repo=us.PAYLOAD_REPO, commit='a' * 40, path='bin/big.exe')
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'big.exe'
            us.download_file('a' * 40, 'bin/big.exe', sha, dest, urlopen=make_opener({url: data}),
                             expected_size=25 * 1024 * 1024)
            self.assertEqual(dest.read_bytes(), data)


if __name__ == '__main__':
    unittest.main()
