import pytest
# coding: utf-8
"""MissAV parsing tests: video-vs-category URL validation, the ReDoS-hardened code regex
(bounded time on a pathological input), the packer-unpacker guards, and pagination."""
import re
import sys
import time
import types
from types import SimpleNamespace


def _stub(name, factory=None):
    try:
        __import__(name)
    except ImportError:
        sys.modules[name] = factory() if factory else types.ModuleType(name)


_stub('cloudscraper')
_stub('customtkinter')

from uav_downloader.sites.missav import SiteMissAV, MissAVBrowser, _unpack_js_eval


def test_validate_accepts_video_pages():
    assert SiteMissAV.validate_url('https://missav.ai/sone-543')
    assert SiteMissAV.validate_url('https://missav.ai/cn/sone-543-chinese-subtitle')
    assert SiteMissAV.validate_url('https://missav.ai/dm1151/092014_887')
    assert SiteMissAV.validate_url('https://missav.ai/dm464/081012-097')


def test_validate_rejects_category_and_foreign_pages():
    assert not SiteMissAV.validate_url('https://missav.ai/dm278/chinese-subtitle')
    assert not SiteMissAV.validate_url('https://missav.ai/dm539/new')
    assert not SiteMissAV.validate_url('https://jable.tv/videos/x/')


def test_code_regex_is_not_redos():
    # A ~40k-char string that reaches the code group but never satisfies the trailing
    # [-_]\d ran QUADRATICALLY under the old pattern (measured ~8s) — a GUI freeze via the
    # 800ms clipboard poller. The linear rewrite handles it instantly; a regression to the
    # old nested-quantifier pattern would blow this time budget.
    evil = 'https://missav.ai/a' + '_a' * 20000 + '!'
    t0 = time.time()
    re.match(SiteMissAV.website_dirname_pattern, evil, flags=re.I)
    assert time.time() - t0 < 0.5


def test_unpack_guards_bad_base():
    # base<=1 would make to_base loop forever; must return None instead.
    packed = "eval(function(p,a,c,k,e,d){}('x',1,1,'a'.split('|')"
    assert _unpack_js_eval(packed) is None


def test_unpack_guards_absurd_count():
    # a huge `c` would allocate an unbounded lookup dict; must bail fast.
    packed = "eval(function(p,a,c,k,e,d){}('x',36,999999999,'a'.split('|')"
    t0 = time.time()
    assert _unpack_js_eval(packed) is None
    assert time.time() - t0 < 0.5


def test_unpack_returns_none_on_non_packer():
    assert _unpack_js_eval('just some normal <script> here') is None


def test_page_url_pagination():
    assert MissAVBrowser.page_url('https://missav.ai/dm539/new', 1) == 'https://missav.ai/dm539/new'
    assert MissAVBrowser.page_url('https://missav.ai/dm539/new', 3) == 'https://missav.ai/dm539/new?page=3'
    assert MissAVBrowser.page_url('https://missav.ai/x?a=1', 2) == 'https://missav.ai/x?a=1&page=2'


def test_listing_fetch_rejects_404_grid_page(monkeypatch):
    response = SimpleNamespace(
        status_code=404,
        content=b'<div class="grid"><div><a href="/ad-123">ad</a></div></div>',
        url='https://missav.ai/genres/not-found',
    )

    def fake_fetch(_scraper, _url, _site, validator, **_kwargs):
        assert validator(response) is False
        return response, 'missav.ai', 'failed'

    monkeypatch.setattr(MissAVBrowser, '_get_scraper',
                        classmethod(lambda cls: object()))
    monkeypatch.setattr(
        'uav_downloader.sites.missav.fetch_with_mirrors', fake_fetch)

    with pytest.raises(RuntimeError):
        MissAVBrowser.fetch_page(response.url)


def _install_missav_mirror_env(monkeypatch, mirrors, handler):
    from uav_downloader.core import config
    from uav_downloader.sites import base

    monkeypatch.setattr(config, 'MIRRORS', {'missav': list(mirrors)})
    monkeypatch.setattr(config, 'RATE_LIMIT_WAITS', {})
    monkeypatch.setattr(config, 'get_cf_override', lambda _host: None)
    monkeypatch.setattr(config, 'proxy_request_kwargs', lambda: {})
    monkeypatch.setattr(base, '_active_host', {})
    monkeypatch.setattr(
        MissAVBrowser,
        '_get_scraper',
        classmethod(lambda cls: SimpleNamespace(get=handler)),
    )


@pytest.mark.parametrize('genre_status', [404, 200])
def test_web_search_only_ignores_confirmed_missing_supplementary_genre(monkeypatch, genre_status):
    from uav_downloader.daemon.browse_service import BrowseService

    empty = b'<html><section class="no-results">No videos found</section></html>'
    error = b'<html><h1>Service unavailable</h1></html>'

    def get(url, **_kwargs):
        is_genre = '/genres/' in url
        return SimpleNamespace(status_code=genre_status if is_genre else 200,
                               content=error if is_genre else empty, headers={}, url=url)

    _install_missav_mirror_env(monkeypatch, ['missav.ai'], get)
    if genre_status == 404:
        result = BrowseService.search_videos('MissAV', 'missing-genre', request_id='fixture-404')
        assert result['videos'] == [] and result['complete']
    else:
        with pytest.raises(RuntimeError, match='MissAV'):
            BrowseService.search_videos('MissAV', 'missing-genre', request_id='fixture-200')


def test_listing_fetch_parses_valid_card_and_ignores_non_video_links(monkeypatch):
    valid_html = (
        b'<html><body>'
        b'<div class="thumbnail">'
        b'<a href="/en/sone-543-uncensored-leak?recommend_id=42">'
        b'<img alt="SONE-543 Sample" data-src="https://img.example/sone-543.jpg"/></a>'
        b'<span class="absolute bottom-1 right-1">1:45:00</span>'
        b'<div class="my-2"><a href="/en/sone-543-uncensored-leak">SONE-543 Sample</a></div>'
        b'</div>'
        b'<div class="thumbnail"><a href="https://evil.example/en/sone-999">Ad</a></div>'
        b'<div class="thumbnail"><a href="http://missav.ai/en/sone-998">Insecure</a></div>'
        b'<div class="thumbnail"><a href="https://missav.ai/dm539/new">Category</a></div>'
        b'</body></html>'
    )
    _install_missav_mirror_env(
        monkeypatch,
        ['missav.ai'],
        lambda req_url, **_kw: SimpleNamespace(
            status_code=200, content=valid_html, headers={}, url=req_url
        ),
    )

    videos = MissAVBrowser.fetch_page('https://missav.ai/en/search/sone-543')
    assert videos == [{
        'url': 'https://missav.ai/en/sone-543-uncensored-leak',
        'title': 'SONE-543 Sample',
        'thumbnail': 'https://img.example/sone-543.jpg',
        'duration': '1:45:00',
    }]


def test_listing_rejects_untrusted_host_without_rewriting():
    from bs4 import BeautifulSoup

    untrusted_html = (
        b'<html><body><div class="thumbnail">'
        b'<a href="/en/sone-543"><img alt="SONE-543" data-src="https://img.example/x.jpg"/></a>'
        b'</div></body></html>'
    )
    soup = BeautifulSoup(untrusted_html, 'html.parser')
    assert MissAVBrowser._has_listing_cards(soup, 'https://evil.example/en/search/sone-543') is False
    assert MissAVBrowser._parse_videos(soup, 'https://evil.example/en/search/sone-543') == []
    assert MissAVBrowser._has_listing_cards(soup, 'http://missav.ai/en/search/sone-543') is False
    assert MissAVBrowser._has_listing_cards(soup, '') is False

    bad_port_html = (
        b'<html><body><div class="thumbnail">'
        b'<a href="https://missav.ai:badport/en/sone-543">Bad port</a>'
        b'<a href="https://missav.ai:8443/en/sone-543">Custom port</a>'
        b'</div></body></html>'
    )
    assert MissAVBrowser._parse_videos(
        BeautifulSoup(bad_port_html, 'html.parser'), 'https://missav.ai/en/search/sone-543'
    ) == []


@pytest.mark.parametrize(('url', 'html'), [
    (
        'https://missav.ai/en/search/nonexistent',
        (
            b'<html><body>'
            b'<header>MissAV</header>'
            b'<h1>Search result of nonexistent</h1>'
            b'<a href="https://missav.ai/en/search/nonexistent?filters=individual">Single actress</a>'
            b'<div x-init="$nextTick(() => { window.recombeeClient.send('
            b'new recombee.SearchItems(window.user_uuid, window.searchQuery, perPage)) })">'
            b'<div class="grid">'
            b'<div class="thumbnail group" x-show="! recommendItems.length"><a href="#">&nbsp;</a></div>'
            b'<template x-for="item in recommendItems">'
            b'<div class="thumbnail group"><a href="#">x</a></div>'
            b'</template>'
            b'</div></div>'
            b'<footer>MissAV</footer>'
            b'</body></html>'
        ),
    ),
    (
        'https://missav.ai/en/search/nonexistent',
        b'<html><body><section class="no-results"><p>No videos found</p></section></body></html>',
    ),
    (
        'https://missav.ai/dm36/en/siro?filters=english-subtitle&page=999',
        b'<html><body><div class="text-center text-xl text-nord13 font-light">No records</div></body></html>',
    ),
])
def test_empty_or_dynamic_listing_stops_after_one_response(monkeypatch, tmp_path, url, html):
    monkeypatch.setenv('CONFIG_DIR', str(tmp_path))
    monkeypatch.setenv('UAV_FIRECRAWL_ENABLED', '0')
    response = SimpleNamespace(status_code=200, content=html, headers={}, url=url)
    calls = []

    def get(req_url, **_kwargs):
        calls.append(req_url)
        if 'backup.invalid' in req_url:
            raise AssertionError('confirmed empty listing should not fail over to backup mirror')
        return response

    _install_missav_mirror_env(monkeypatch, ['missav.ai', 'backup.invalid'], get)
    if b'recombee.SearchItems' in html:
        with pytest.raises(RuntimeError, match='JavaScript'):
            MissAVBrowser.fetch_page(url)
    else:
        assert MissAVBrowser.fetch_page(url) == []
    assert calls == [url]


def test_listing_links_are_checked_before_urljoin_and_cards_parsed_once(monkeypatch):
    count = []
    original = MissAVBrowser._parse_videos
    def observed(cls, soup, url):
        count.append(url)
        return original(soup, url)
    monkeypatch.setattr(MissAVBrowser, '_parse_videos', classmethod(observed))
    url = 'https://missav.ai/en/search/example'
    html = (b'<div class="thumbnail"><a href="/en/test-&#9;123">Bad</a></div>'
            b'<div class="thumbnail"><a href="/en/sample-321">Good</a></div>')
    _install_missav_mirror_env(monkeypatch, ['missav.ai'], lambda req_url, **kw:
        SimpleNamespace(status_code=200, url=req_url, headers={}, content=html))
    assert [v['url'] for v in MissAVBrowser.fetch_page(url)] == ['https://missav.ai/en/sample-321']
    assert count == [url]


@pytest.mark.parametrize('hidden', [
    '<template><section class="no-results">No results</section></template>',
    '<div hidden><div class="text-nord13">No records</div></div>',
    '<div class="no-results" x-show="noResults">No results</div>',
])
def test_inactive_empty_markers_do_not_confirm_an_empty_listing(hidden):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup('<h1>Service unavailable</h1>' + hidden, 'html.parser')
    assert not MissAVBrowser._is_empty_search(soup, 'https://missav.ai/en/search/example')


def test_search_error_page_with_chrome_fails_over_to_working_mirror(monkeypatch):
    error_html = (
        b'<html><header>MissAV</header><nav>Menu</nav>'
        b'<main><h1>502 Bad Gateway</h1><p>Upstream error</p></main>'
        b'<footer>MissAV</footer></html>'
    )
    valid_html = (
        b'<html><body><div class="thumbnail">'
        b'<a href="https://missav.ws/en/sone-543">'
        b'<img alt="SONE-543 Sample" data-src="https://img.example/sone-543.jpg"/></a>'
        b'<div class="my-2"><a href="https://missav.ws/en/sone-543">SONE-543 Sample</a></div>'
        b'</div></body></html>'
    )
    seen_urls = []

    def get(url, **_kwargs):
        seen_urls.append(url)
        if 'missav.ai' in url:
            return SimpleNamespace(status_code=200, content=error_html, headers={}, url=url)
        return SimpleNamespace(status_code=200, content=valid_html, headers={}, url=url)

    _install_missav_mirror_env(monkeypatch, ['missav.ai', 'missav.ws'], get)
    videos = MissAVBrowser.fetch_page('https://missav.ai/en/search/sone-543')
    assert len(seen_urls) == 2
    assert videos == [{
        'url': 'https://missav.ws/en/sone-543',
        'title': 'SONE-543 Sample',
        'thumbnail': 'https://img.example/sone-543.jpg',
        'duration': '',
    }]




def test_web_listing_and_exact_search_report_invalid_page(monkeypatch):
    from uav_downloader.daemon.browse_service import BrowseService

    html = b'<main><h1>Service unavailable</h1><div class="grid"><div>Try later</div></div></main>'
    _install_missav_mirror_env(monkeypatch, ['missav.ai'], lambda url, **kw:
        SimpleNamespace(status_code=200, content=html, headers={}, url=url))
    result = BrowseService.fetch_videos('MissAV', 'https://missav.ai/en/search/example')
    assert result['videos'] == [] and 'MissAV' in result['error']
    with pytest.raises(RuntimeError, match='MissAV'):
        next(BrowseService._search_pages('MissAV', 'example', 0))


def test_firecrawl_invalid_response_is_an_error(monkeypatch):
    from uav_downloader.core import firecrawl

    url = 'https://missav.ai/en/search/example'
    _install_missav_mirror_env(monkeypatch, ['missav.ai'], lambda url, **kw:
        SimpleNamespace(status_code=403, content=b'blocked', headers={}, url=url))
    monkeypatch.setattr(firecrawl, 'fallback', lambda url, validate=None:
        SimpleNamespace(status_code=200, content=b'<div class="grid"><div>error</div></div>', headers={}, url=url))
    with pytest.raises(RuntimeError):
        MissAVBrowser.fetch_page(url)


def test_watcher_does_not_turn_listing_failure_into_empty_result(monkeypatch):
    from uav_downloader.apps.watch import SmallToolWorker

    monkeypatch.setattr(MissAVBrowser, 'fetch_page', classmethod(
        lambda cls, url: (_ for _ in ()).throw(RuntimeError('MissAV failed'))))
    worker = SimpleNamespace(_log=lambda message: None)
    with pytest.raises(RuntimeError, match='MissAV failed'):
        SmallToolWorker._fetch_page_for_site(worker, 'MissAV', 'https://missav.ai/search/example')
