# 定制环境引导：本仓库是 overlay，只有 working 里有完整的 src/ 与 ok/ 包。
import os
import sys

_WORK = os.environ.get('OKWW_WORK',
                       r'C:/Users/Jn/AppData/Local/ok-ww/data/apps/ok-ww/working')
if _WORK not in sys.path:
    sys.path.insert(0, _WORK)
os.chdir(_WORK)


"""src.update_check 单元测试：版本比较、release 解析、网盘白名单、缓存、失败降级。

网络一律用注入的 urlopen mock，不实际访问 GitHub。
"""
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src import update_check as u


def fake_release(tag='v1.9.4', body=None, draft=False, prerelease=False):
    return {
        'tag_name': tag,
        'name': f'{tag} 测试版本',
        'body': body if body is not None else '更新说明',
        'html_url': f'https://github.com/Jn6661314/ok-ww-cloud/releases/tag/{tag}',
        'published_at': '2026-12-13T00:00:00Z',
        'draft': draft,
        'prerelease': prerelease,
    }


class FakeResponse:
    def __init__(self, payload):
        self._payload = json.dumps(payload).encode('utf-8')

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def make_opener(payload):
    calls = []

    def opener(request, timeout=None):
        calls.append((request.full_url, timeout))
        return FakeResponse(payload)

    return opener, calls


class VersionCompareTest(unittest.TestCase):
    def test_version_key(self):
        self.assertEqual(u.version_key('v1.9.3'), (1, 9, 3))
        self.assertEqual(u.version_key('1.10.0'), (1, 10, 0))
        self.assertEqual(u.version_key('v2'), (2,))
        self.assertIsNone(u.version_key('dev'))
        self.assertIsNone(u.version_key(''))

    def test_is_newer_numeric_segments(self):
        self.assertTrue(u.is_newer('v1.9.10', 'v1.9.3'))
        self.assertTrue(u.is_newer('v1.10.0', 'v1.9.3'))
        self.assertTrue(u.is_newer('v1.10.1', 'v1.10.0'))
        self.assertFalse(u.is_newer('v1.9.3', 'v1.9.3'))
        self.assertFalse(u.is_newer('v1.8.39', 'v1.9.3'))
        self.assertFalse(u.is_newer('v1.9', 'v1.9.0'))
        self.assertFalse(u.is_newer('dev', 'v1.9.3'))
        self.assertFalse(u.is_newer(None, 'v1.9.3'))

    def test_default_current_version_is_valid(self):
        self.assertIsNotNone(u.version_key(u.CURRENT_VERSION))
        self.assertRegex(u.CURRENT_VERSION, r'^v\d+\.\d+\.\d+$')

    def test_current_version_matches_latest_release_file(self):
        """发版加了 releases/<tag>.md 后必须同步 CURRENT_VERSION，否则会误报旧版本。"""
        releases = Path(__file__).resolve().parent.parent / 'releases'
        tags = []
        for path in releases.glob('v*.md'):
            key = u.version_key(path.stem)
            if key:
                tags.append((key, path.stem))
        if not tags:
            self.skipTest('没有 release 说明文件')
        latest = max(tags)[1]
        self.assertEqual(u.CURRENT_VERSION, latest,
                         f'发版 {latest} 后请同步 src/update_check.py 的 CURRENT_VERSION')


class DownloadUrlTest(unittest.TestCase):
    def test_extracts_whitelisted_hosts_only(self):
        body = ('下载：https://pan.quark.cn/s/655d16c907b6 '
                '备用 https://pan.baidu.com/s/1faot6HdV_PhcGAKEdNrohQ?pwd=9r4l\n'
                '恶意站点 https://evil.example.com/x 不该被采用')
        quark, baidu = u.extract_download_urls(body)
        self.assertEqual(quark, 'https://pan.quark.cn/s/655d16c907b6')
        self.assertEqual(baidu, 'https://pan.baidu.com/s/1faot6HdV_PhcGAKEdNrohQ?pwd=9r4l')

    def test_trailing_punctuation_stripped(self):
        body = ('夸克: https://pan.quark.cn/s/655d16c907b6。  '
                '百度: https://pan.baidu.com/s/1faot6HdV_PhcGAKEdNrohQ；')
        quark, baidu = u.extract_download_urls(body)
        self.assertEqual(quark, 'https://pan.quark.cn/s/655d16c907b6')
        self.assertEqual(baidu, 'https://pan.baidu.com/s/1faot6HdV_PhcGAKEdNrohQ')

    def test_missing_urls_fall_back(self):
        quark, baidu = u.extract_download_urls('没有任何链接')
        self.assertEqual(quark, u.FALLBACK_QUARK_URL)
        self.assertEqual(baidu, u.FALLBACK_BAIDU_URL)

    def test_empty_body_falls_back(self):
        self.assertEqual(u.extract_download_urls(None)[0], u.FALLBACK_QUARK_URL)


class ShareIdGuardTest(unittest.TestCase):
    """截断的分享地址不能进卡片：百度 15 位的链接实测 404。"""

    def test_share_id_parsing(self):
        self.assertEqual(u.share_id('https://pan.baidu.com/s/1faot6HdV_PhcGAKEdNrohQ?pwd=9r4l'),
                         '1faot6HdV_PhcGAKEdNrohQ')
        self.assertEqual(u.share_id('https://pan.quark.cn/s/655d16c907b6'), '655d16c907b6')
        self.assertEqual(u.share_id('https://pan.baidu.com'), '')

    def test_truncated_baidu_link_falls_back(self):
        # v1.10.7~v1.10.23 正文里就是这一条，点开 404
        body = '百度网盘：https://pan.baidu.com/s/1hdb_xhYkJqwOLQ （提取码 `khfh`）'
        self.assertNotEqual(u.extract_download_urls(body)[1], 'https://pan.baidu.com/s/1hdb_xhYkJqwOLQ')
        self.assertEqual(u.extract_download_urls(body)[1], u.FALLBACK_BAIDU_URL)

    def test_too_short_quark_link_falls_back(self):
        body = '夸克：https://pan.quark.cn/s/abc'
        self.assertEqual(u.extract_download_urls(body)[0], u.FALLBACK_QUARK_URL)

    def test_valid_links_pass(self):
        self.assertTrue(u.share_url_ok('baidu', 'https://pan.baidu.com/s/1faot6HdV_PhcGAKEdNrohQ?pwd=9r4l'))
        self.assertTrue(u.share_url_ok('quark', 'https://pan.quark.cn/s/655d16c907b6'))
        self.assertFalse(u.share_url_ok('baidu', 'https://pan.baidu.com/s/1hdb_xhYkJqwOLQ'))

    def test_fallback_links_themselves_are_valid(self):
        # 兜底链接必须自洽，否则回落之后仍然是坏链接
        self.assertTrue(u.share_url_ok('baidu', u.FALLBACK_BAIDU_URL))
        self.assertTrue(u.share_url_ok('quark', u.FALLBACK_QUARK_URL))


class ParseReleaseTest(unittest.TestCase):
    def test_parses_release(self):
        info = u.parse_release(fake_release())
        self.assertEqual(info.version, 'v1.9.4')
        self.assertEqual(info.title, 'v1.9.4 测试版本')
        self.assertIn('github.com', info.url)
        self.assertEqual(info.quark_url, u.FALLBACK_QUARK_URL)

    def test_urls_from_body(self):
        body = 'https://pan.quark.cn/s/655d16c907b6  https://pan.baidu.com/s/11Kq2mNnPpQqRrSsTtUuVv?pwd=1234'
        info = u.parse_release(fake_release(body=body))
        self.assertEqual(info.quark_url, 'https://pan.quark.cn/s/655d16c907b6')
        self.assertEqual(info.baidu_url, 'https://pan.baidu.com/s/11Kq2mNnPpQqRrSsTtUuVv?pwd=1234')

    def test_rejects_draft_and_prerelease(self):
        with self.assertRaises(u.UpdateCheckError):
            u.parse_release(fake_release(draft=True))
        with self.assertRaises(u.UpdateCheckError):
            u.parse_release(fake_release(prerelease=True))

    def test_rejects_bad_version(self):
        with self.assertRaises(u.UpdateCheckError):
            u.parse_release(fake_release(tag='nightly'))

    def test_rejects_non_dict(self):
        with self.assertRaises(u.UpdateCheckError):
            u.parse_release('oops')

    def test_roundtrip_dict(self):
        info = u.parse_release(fake_release())
        restored = u.ReleaseInfo.from_dict(info.to_dict())
        self.assertEqual(restored.version, info.version)
        self.assertEqual(restored.quark_url, info.quark_url)


class FetchAndCacheTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.cache = str(Path(self.temp.name) / 'update_check.json')

    def tearDown(self):
        self.temp.cleanup()

    def test_fetch_uses_expected_api_and_headers(self):
        opener, calls = make_opener(fake_release())
        info = u.fetch_latest(urlopen=opener)
        self.assertEqual(info.version, 'v1.9.4')
        self.assertEqual(calls[0][0], u.API_URL)
        self.assertGreater(calls[0][1], 0)

    def test_check_then_cache_then_force(self):
        opener, calls = make_opener(fake_release())
        release, error, from_cache = u.check(force=True, urlopen=opener, path=self.cache, now=1000)
        self.assertFalse(from_cache)
        self.assertIsNone(error)
        self.assertEqual(release.version, 'v1.9.4')

        release2, error2, from_cache2 = u.check(urlopen=opener, path=self.cache, now=1100)
        self.assertTrue(from_cache2)
        self.assertEqual(len(calls), 1)  # 命中缓存，没有再次请求

        release3, _, from_cache3 = u.check(force=True, urlopen=opener, path=self.cache, now=1200)
        self.assertFalse(from_cache3)
        self.assertEqual(len(calls), 2)

    def test_expired_cache_refetches(self):
        opener, calls = make_opener(fake_release())
        u.check(force=True, urlopen=opener, path=self.cache, now=1000)
        u.check(urlopen=opener, path=self.cache, now=1000 + u.CACHE_TTL_SECONDS + 1)
        self.assertEqual(len(calls), 2)

    def test_corrupt_cache_is_ignored(self):
        Path(self.cache).write_text('{bad json', encoding='utf-8')
        opener, _ = make_opener(fake_release())
        release, _, from_cache = u.check(urlopen=opener, path=self.cache, now=1000)
        self.assertFalse(from_cache)
        self.assertEqual(release.version, 'v1.9.4')

    def test_network_error_no_cache(self):
        def failing(request, timeout=None):
            raise OSError('no network')

        release, error, from_cache = u.check(urlopen=failing, path=self.cache, now=1000)
        self.assertIsNone(release)
        self.assertFalse(from_cache)
        self.assertIn('无法连接', error)

    def test_network_error_with_cache_returns_stale(self):
        opener, _ = make_opener(fake_release('v1.9.2'))
        u.check(force=True, urlopen=opener, path=self.cache, now=1000)

        def failing(request, timeout=None):
            raise OSError('offline')

        release, error, from_cache = u.check(force=True, urlopen=failing, path=self.cache, now=1000)
        self.assertIsNotNone(release)
        self.assertEqual(release.version, 'v1.9.2')
        self.assertTrue(from_cache)
        self.assertIn('无法连接', error)

    def test_http_error_message(self):
        import urllib.error

        def http_404(request, timeout=None):
            raise urllib.error.HTTPError(request.full_url, 404, 'Not Found', {}, None)

        release, error, _ = u.check(urlopen=http_404, path=self.cache, now=1000)
        self.assertIsNone(release)
        self.assertIn('HTTP 404', error)

    def test_has_update(self):
        opener, _ = make_opener(fake_release('v1.9.4'))
        release, _, _ = u.check(force=True, urlopen=opener, path=self.cache, now=1000)
        self.assertTrue(u.has_update(release, 'v1.9.3'))
        self.assertFalse(u.has_update(release, 'v1.9.4'))
        self.assertFalse(u.has_update(None, 'v1.9.3'))


class MirrorFallbackTest(unittest.TestCase):
    """国内镜像：API 被墙时走中转，全挂再退回更新索引仓。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.cache = str(Path(self.temp.name) / 'update_check.json')
        from src import update_sources as us
        self.us = us
        us._failed_hosts.clear()
        us._source_latency.clear()

    def tearDown(self):
        self.temp.cleanup()

    def test_api_sources_start_with_official_and_include_mirrors(self):
        self.assertEqual(u.API_SOURCES[0], u.API_URL)
        self.assertGreaterEqual(len(u.API_SOURCES), 3)
        for url in u.API_SOURCES[1:]:
            self.assertIn('https://api.github.com/repos/', url)
            self.assertTrue(url.startswith('https://'))

    def test_fetch_latest_falls_back_to_mirror(self):
        seen = []

        def opener(request, timeout=None):
            seen.append(request.full_url)
            if request.full_url == u.API_URL:
                raise OSError('blocked')
            return FakeResponse(fake_release('v1.9.9'))

        info = u.fetch_latest(urlopen=opener)
        self.assertEqual(info.version, 'v1.9.9')
        self.assertEqual(seen[0], u.API_URL)
        self.assertEqual(seen[1], u.API_SOURCES[1])

    def test_fetch_latest_skips_unparsable_mirror(self):
        def opener(request, timeout=None):
            if request.full_url == u.API_URL:
                return FakeResponse('<html>502</html>')
            return FakeResponse(fake_release('v1.9.8'))

        self.assertEqual(u.fetch_latest(urlopen=opener).version, 'v1.9.8')

    def test_all_api_fail_reports_every_entry(self):
        def opener(request, timeout=None):
            raise OSError('blocked')

        with self.assertRaises(u.UpdateCheckError) as ctx:
            u.fetch_latest(urlopen=opener)
        self.assertIn('无法连接', str(ctx.exception))
        self.assertEqual(str(ctx.exception).count('blocked'), len(u.API_SOURCES))

    def test_check_falls_back_to_update_index(self):
        def opener(request, timeout=None):
            raise OSError('github blocked')

        index = {'format': 1, 'releases': [
            {'version': 'v1.9.3', 'body': '旧'},
            {'version': 'v1.9.7', 'body': '新 https://pan.quark.cn/s/655d16c907b6 https://pan.baidu.com/s/11Kq2mNnPpQqRrSsTtUuVv'},
        ]}
        with patch.object(self.us, 'fetch_index', return_value=(index, 'https://cdn.jsdmirror.com/x')):
            release, error, from_cache = u.check(force=True, urlopen=opener,
                                                 path=self.cache, now=1000)
        self.assertIsNone(error)
        self.assertFalse(from_cache)
        self.assertEqual(release.version, 'v1.9.7')
        self.assertEqual(release.quark_url, 'https://pan.quark.cn/s/655d16c907b6')
        self.assertEqual(release.baidu_url, 'https://pan.baidu.com/s/11Kq2mNnPpQqRrSsTtUuVv')
        self.assertIn('v1.9.7', release.url)
        # 走索引拿到结果也写缓存
        self.assertTrue(Path(self.cache).is_file())

    def test_check_reports_both_api_and_index_failure(self):
        def opener(request, timeout=None):
            raise OSError('github blocked')

        def broken_index(urlopen=None):
            raise self.us.UpdateSourceError('所有索引镜像都失败')

        with patch.object(self.us, 'fetch_index', side_effect=broken_index):
            release, error, from_cache = u.check(force=True, urlopen=opener,
                                                 path=self.cache, now=1000)
        self.assertIsNone(release)
        self.assertFalse(from_cache)
        self.assertIn('无法连接', error)
        self.assertIn('更新索引不可用', error)

    def test_release_from_index_picks_newest_non_prerelease(self):
        info = u.release_from_index({'format': 1, 'releases': [
            {'version': 'v1.10.2', 'body': '稳定版'},
            {'version': 'v1.10.10', 'body': '更新的稳定版'},
            {'version': 'v1.11.0', 'body': '预览', 'prerelease': True},
        ]})
        self.assertEqual(info.version, 'v1.10.10')
        self.assertEqual(info.title, 'v1.10.10')
        self.assertEqual(info.notes, '更新的稳定版')

    def test_release_from_index_rejects_empty(self):
        with self.assertRaises(u.UpdateCheckError):
            u.release_from_index({'format': 1, 'releases': []})
        with self.assertRaises(u.UpdateCheckError):
            u.release_from_index('oops')


if __name__ == '__main__':
    unittest.main()
