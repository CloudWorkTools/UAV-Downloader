import subprocess
import sys
from unittest.mock import Mock

import pytest

from uav_downloader.core import chrome


@pytest.mark.parametrize('url', [
    'http://supjav.com/',
    'https://evil.com/',
    'https://supjav.com.evil.com/',
    'https://user:pass@supjav.com/',
    'https://supjav.com/\nredirect',
    'https://supjav.com/\\path',
    '',
    None,
])
def test_invalid_url_does_not_launch(url):
    with pytest.raises(ValueError):
        chrome.read_listing(url)


def test_valid_url_is_accepted(monkeypatch):
    calls = []

    def fake_popen(*args, **kwargs):
        calls.append(args[0])
        return Mock(communicate=Mock(return_value=(b'<html></html>', b'')), returncode=0, pid=12345)

    monkeypatch.setattr(subprocess, 'Popen', fake_popen)
    result = chrome.read_listing('https://supjav.com/')
    assert result.status_code == 200
    assert b'<html></html>' in result.content
    assert len(calls) == 1
    assert calls[0][0] == 'xvfb-run'


def test_url_mismatch_raises(monkeypatch):
    """When clipboard URL differs from requested, no data is returned."""

    def fake_popen(*args, **kwargs):
        # Simulate child that writes HTML but has wrong URL in clipboard.
        return Mock(communicate=Mock(return_value=(b'<html>wrong</html>', b'')), returncode=1, pid=12345)

    monkeypatch.setattr(subprocess, 'Popen', fake_popen)
    with pytest.raises(RuntimeError, match='Chrome 清單讀取失敗'):
        chrome.read_listing('https://supjav.com/')


def test_url_equivalent_ignores_encoding_but_not_query():
    """_url_equivalent must strictly compare query parameters."""
    assert chrome._url_equivalent('https://supjav.com/search?q=test', 'https://supjav.com/search?q=test')
    assert not chrome._url_equivalent('https://supjav.com/search?q=test', 'https://supjav.com/search?q=other')
    # Percent encoding in path should be normalized
    assert chrome._url_equivalent('https://supjav.com/%E6%90%9C%E5%B0%8B', 'https://supjav.com/搜尋')


def test_available_checks_environment(monkeypatch):
    """available() must check for required binaries and direct proxy mode."""
    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setattr('os.geteuid', lambda: 1000, raising=False)

    # Mock shutil.which to return a path for all commands
    monkeypatch.setattr('shutil.which', lambda cmd: f'/usr/bin/{cmd}')

    from uav_downloader.core import config
    monkeypatch.setattr(config, 'get_proxy_mode', lambda: 'direct')

    assert chrome.available() is True

    # Test failure cases
    monkeypatch.setattr(config, 'get_proxy_mode', lambda: 'manual')
    assert chrome.available() is False


def test_fetch_page_uses_chrome_when_available(monkeypatch):
    """SupJavBrowser.fetch_page should use core.chrome.read_listing when available."""
    from uav_downloader.sites.supjav import SupJavBrowser
    from uav_downloader.core import chrome

    monkeypatch.setattr(chrome, 'available', lambda: True)

    fake_html = '''
    <div class="post">
        <a href="https://supjav.com/12345.html" title="Test Video 12345"></a>
    </div>
    '''
    monkeypatch.setattr(chrome, 'read_listing', lambda url: Mock(content=fake_html.encode()))

    videos = SupJavBrowser.fetch_page('https://supjav.com/search?q=test')
    assert len(videos) == 1
    assert videos[0]['url'] == 'https://supjav.com/12345.html'


def test_fetch_page_filters_invalid_urls(monkeypatch):
    """SupJavBrowser.fetch_page must filter out URLs that don't match website_pattern."""
    from uav_downloader.sites.supjav import SupJavBrowser
    from uav_downloader.core import chrome

    monkeypatch.setattr(chrome, 'available', lambda: True)

    fake_html = '''
    <div class="post">
        <a href="https://supjav.com/12345.html" title="Valid"></a>
    </div>
    <div class="post">
        <a href="https://evil.com/12345.html" title="Invalid"></a>
    </div>
    '''
    monkeypatch.setattr(chrome, 'read_listing', lambda url: Mock(content=fake_html.encode()))

    videos = SupJavBrowser.fetch_page('https://supjav.com/search?q=test')
    assert len(videos) == 1
    assert videos[0]['url'] == 'https://supjav.com/12345.html'


def test_fetch_page_raises_on_empty_non_search(monkeypatch):
    """SupJavBrowser.fetch_page should raise MirrorsBlockedError on empty non-search pages."""
    from uav_downloader.sites.supjav import SupJavBrowser
    from uav_downloader.core import chrome
    from uav_downloader.sites.base import MirrorsBlockedError

    monkeypatch.setattr(chrome, 'available', lambda: True)

    fake_html = '<html><body>Access Denied</body></html>'
    monkeypatch.setattr(chrome, 'read_listing', lambda url: Mock(content=fake_html.encode()))

    with pytest.raises(MirrorsBlockedError):
        SupJavBrowser.fetch_page('https://supjav.com/search?q=test')


def test_fetch_page_zero_results_with_dom_nodes(monkeypatch):
    """SupJavBrowser.fetch_page should return [] for search pages with zero results when DOM nodes are present."""
    from uav_downloader.sites.supjav import SupJavBrowser
    from uav_downloader.core import chrome

    monkeypatch.setattr(chrome, 'available', lambda: True)

    fake_html = '''
    <div class="archive-title">搜尋結果</div>
    <div class="posts"></div>
    <div class="pagination"><span>1</span></div>
    '''
    monkeypatch.setattr(chrome, 'read_listing', lambda url: Mock(content=fake_html.encode()))

    videos = SupJavBrowser.fetch_page('https://supjav.com/?s=nonexistent')
    assert videos == []


def test_search_urls_skips_tags_for_supjav_when_available(monkeypatch):
    """BrowseService._search_urls should return only native search URL for SupJav when Chrome is available and term matches pattern."""
    from uav_downloader.daemon.browse_service import BrowseService
    from uav_downloader.core import chrome

    monkeypatch.setattr(chrome, 'available', lambda: True)

    urls = BrowseService._search_urls('SupJav', 'MIMK-054', 12345)
    assert len(urls) == 1
    assert 'supjav.com' in urls[0]
    assert 's=MIMK-054' in urls[0]


def test_search_tags_uses_chrome_when_available(monkeypatch):
    """BrowseService._search_tags should use core.chrome.read_listing for SupJav when available."""
    from uav_downloader.daemon.browse_service import BrowseService
    from uav_downloader.core import chrome

    monkeypatch.setattr(chrome, 'available', lambda: True)

    fake_html = '''
    <a href="https://supjav.com/zh/tag/married-woman">人妻 (1,234)</a>
    <div class="pagination"><a href="/zh/tag/page/2">2</a></div>
    '''
    monkeypatch.setattr(chrome, 'read_listing', lambda url: Mock(content=fake_html.encode()))

    tags = BrowseService._search_tags('SupJav', 1)
    assert ('人妻', 'https://supjav.com/tag/married-woman') in tags
    assert ('married woman', 'https://supjav.com/tag/married-woman') in tags


@pytest.fixture(autouse=True)
def clear_search_tags_cache(monkeypatch, tmp_path):
    monkeypatch.setenv('CONFIG_DIR', str(tmp_path))
    monkeypatch.setenv('UAV_FIRECRAWL_ENABLED', '0')
    from uav_downloader.daemon.browse_service import BrowseService

    BrowseService._search_tags.cache_clear()
    yield
    BrowseService._search_tags.cache_clear()


def test_search_tags_uses_mirrors_when_chrome_unavailable(monkeypatch):
    """BrowseService._search_tags should use fetch_with_mirrors for SupJav when Chrome is not available."""
    from uav_downloader.daemon.browse_service import BrowseService
    from uav_downloader.core import chrome

    monkeypatch.setattr(chrome, 'available', lambda: False)

    from types import SimpleNamespace
    calls = []

    def fetch(scraper, url, site, validate):
        calls.append(url)
        html = '<a href="https://supjav.com/zh/tag/kiss">接吻 (123)</a>'
        response = SimpleNamespace(content=html.encode(), status_code=200)
        assert validate(response)
        return response, 'supjav.com', 'ok'

    monkeypatch.setattr('uav_downloader.daemon.browse_service.fetch_with_mirrors', fetch)

    BrowseService._search_tags.cache_clear()
    tags = BrowseService._search_tags('SupJav', 1)
    assert ('接吻', 'https://supjav.com/tag/kiss') in tags


def _fake_run_env(monkeypatch, url, html_by_call):
    """Patch subprocess.run/xdotool for a _run poll test; return call log."""
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[0] == 'xclip':
            if 'ctrl+l' not in calls[-2]:
                data = html_by_call.pop(0)
                if isinstance(data, Exception):
                    raise data
                return Mock(stdout=data.encode())
            return Mock(stdout=('view-source:' + url if url.endswith('12345.html') else url).encode())
        return Mock(stdout=b'')

    monkeypatch.setattr(subprocess, 'run', fake_run)
    clock = [0.0]
    monkeypatch.setattr(chrome.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(chrome.time, 'sleep', lambda s: clock.__setitem__(0, clock[0] + s))
    return calls, clock


@pytest.mark.parametrize('url,html1,html2,min_time,max_time', [
    ('https://supjav.com/?s=test', '<html>loading</html>', '<div class="posts"><a href="/1.html">x</a></div><div class="pagination">1</div>', 1.0, 8.0),
    ('https://supjav.com/page/2/?s=test', '<html>loading</html>', '<div class="posts"><a href="/1.html">x</a></div><div class="pagination">1</div>', 1.0, 8.0),
    ('https://supjav.com/zh/tag', '<div class="pagination"></div><a href="/tag/kiss">kiss</a>', '', 1.0, 8.0),
    ('https://supjav.com/12345.html', '<html>detail</html>', '', 8.0, 99.0),
    ('https://missav.ai/dm583', '<html>other</html>', '', 8.0, 99.0),
])
def test_listing_polling_behavior(monkeypatch, url, html1, html2, min_time, max_time):
    """Fast paths poll and stop early; slow paths wait >= 8s."""
    monkeypatch.setattr('shutil.which', lambda cmd: f'/usr/bin/{cmd}')

    def fake_popen(*args, **kwargs):
        return Mock(pid=12345)

    monkeypatch.setattr(subprocess, 'Popen', fake_popen)

    htmls = [html1] + ([html2] if html2 else []) + ['']
    calls, clock = _fake_run_env(monkeypatch, url, htmls)
    result = chrome._run('/tmp/profile', url)

    xclip_count = sum(1 for c in calls if c[0] == 'xclip' and '-o' in c)
    assert xclip_count == (3 if html2 else 2)

    assert min_time <= clock[0] < max_time
    assert result == (html2 or html1).encode()
