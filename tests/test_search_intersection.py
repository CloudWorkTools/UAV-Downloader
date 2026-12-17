"""Search intersects source result sets across pages, never just title text."""
from urllib.parse import parse_qs, unquote, urlsplit

import pytest

from uav_downloader.daemon.browse_service import BrowseService


@pytest.fixture(autouse=True)
def clear_search_cache(monkeypatch):
    BrowseService.clear_search_cache()
    BrowseService._search_tags.cache_clear()
    monkeypatch.setattr(BrowseService, '_search_tags', classmethod(lambda cls, site, bucket: ()))
    original = BrowseService._preload_supjav_tags
    monkeypatch.setattr(BrowseService, '_preload_supjav_tags', staticmethod(lambda bucket: None))
    yield original
    BrowseService.clear_search_cache()


def test_preload(monkeypatch, clear_search_cache):
    import threading
    from functools import lru_cache

    monkeypatch.setattr(BrowseService, '_preload_supjav_tags', staticmethod(clear_search_cache))

    started = threading.Event()
    release = threading.Event()
    calls = []

    @lru_cache(maxsize=16)
    def fake_tags(site, bucket):
        calls.append(bucket)
        started.set()
        release.wait(5)
        return ()

    monkeypatch.setattr(BrowseService, '_search_tags', staticmethod(fake_tags))
    mock_pages(monkeypatch, {('丝袜', 1): [video(str(i)) for i in range(24)], ('丝袜', 2): [video('next')]})

    try:
        result = BrowseService.search_videos('SupJav', '絲襪')
        assert started.wait(2)
        assert len(result['videos']) == 24
        bucket = int(result['search_id'])
        BrowseService._preload_supjav_tags(bucket)
    finally:
        release.set()
        assert BrowseService._preload_lock.acquire(timeout=5)
        BrowseService._preload_lock.release()

    page2 = BrowseService.search_videos('SupJav', '絲襪', 2, result['search_id'])
    assert page2['videos'] == [video('next')]
    assert calls == [bucket]


def resolved_page(site, query, page=1, search_id=None):
    for _ in range(100):
        result = BrowseService.search_videos(site, query, page, search_id=search_id)
        search_id = result.get('search_id')
        if not result.get('pending'):
            return result
    raise AssertionError('Search did not settle within its source pages')


def all_results(site, query):
    videos = []
    search_id = None
    for page in range(1, 200):
        result = resolved_page(site, query, page, search_id)
        search_id = result.get('search_id')
        videos.extend(result['videos'])
        if not result['has_more']:
            return videos, result
    raise AssertionError('Search did not finish')


def mock_pages(monkeypatch, pages):
    calls = []

    def fetch(site, url, page=1):
        params = parse_qs(urlsplit(url).query)
        term = (params.get('q') or params['s'])[0]
        calls.append((term, page))
        return {'videos': pages.get((term, page), []), 'blocked': False}

    monkeypatch.setattr(BrowseService, 'fetch_videos', staticmethod(fetch))
    return calls


def video(name, host='jable.tv', suffix='/'):
    return {'url': f'https://{host}/videos/{name}{suffix}', 'title': 'No keywords in title'}


def test_three_terms_intersect_across_source_pages_and_mirrors(monkeypatch):
    a, b, c = video('a'), video('b'), video('c')
    calls = mock_pages(monkeypatch, {
        ('first', 1): [a, b], ('first', 2): [c, a],
        ('second', 1): [c], ('second', 2): [video('b', 'fs1.app', '')],
        ('third', 1): [b, a],
    })
    result = BrowseService.search_videos('SupJav', 'first second third')
    assert result['videos'] == [b]
    assert result['total'] is None
    assert result['has_more']
    finished = resolved_page('SupJav', 'first second third', 2, result['search_id'])
    assert finished['total'] == 1 and finished['complete']
    assert ('second', 2) in calls


def test_phrases_repeated_terms_and_whitespace(monkeypatch):
    calls = mock_pages(monkeypatch, {
        ('actor name', 1): [video('a')], ('字幕', 1): [video('a')],
    })
    result = BrowseService.search_videos('SupJav', '  "actor name"  字幕\t字幕  ')
    assert result['keywords'] == ['actor name', '字幕']
    assert len(result['videos']) == 1
    assert calls.count(('字幕', 1)) == 1


def test_single_keyword_preserves_upstream_pagination(monkeypatch):
    calls = mock_pages(monkeypatch, {('actor name', 3): [video('a')]})
    result = BrowseService.search_videos('SupJav', '"actor name"', page=3)
    assert result['videos'] == [video('a')]
    assert calls == [('actor name', 3)]


def test_intersection_paginates_after_filtering_and_reuses_cache(monkeypatch):
    items = [video(str(i)) for i in range(30)]
    calls = mock_pages(monkeypatch, {('a', 1): items, ('b', 1): list(reversed(items))})
    monkeypatch.setattr('uav_downloader.daemon.browse_service.time.monotonic', lambda: 100)
    first = BrowseService.search_videos('SupJav', 'a b')
    assert first['videos'] == items[:24]
    assert first['has_more']
    count = len(calls)
    second = BrowseService.search_videos('SupJav', 'a b', 2)
    assert second['videos'] == items[24:]
    assert not second['has_more'] and second['complete']
    assert len(calls) > count
    assert BrowseService.search_videos('SupJav', 'a b', 3)['videos'] == []
    assert not BrowseService.search_videos('SupJav', 'a b', 2)['has_more']


def test_hanime_query_ids_remain_distinct(monkeypatch):
    a = {'url': 'https://hanime1.me/watch?v=1'}
    b = {'url': 'https://hanime1.me/watch?v=2'}
    mock_pages(monkeypatch, {('a', 1): [a], ('b', 1): [b]})
    assert BrowseService.search_videos('SupJav', 'a b')['videos'] == []


@pytest.mark.parametrize('blocked', [False, True])
def test_source_failures_are_not_presented_as_empty_intersections(monkeypatch, blocked):
    def fetch(site, url, page):
        return {'videos': [], 'blocked': blocked, 'error': 'upstream unavailable'}
    monkeypatch.setattr(BrowseService, 'fetch_videos', staticmethod(fetch))
    with pytest.raises(RuntimeError, match='查詢失敗'):
        BrowseService.search_videos('SupJav', 'a b')
    mock_pages(monkeypatch, {('a', 1): [video('recovered')], ('b', 1): [video('recovered')]})
    assert BrowseService.search_videos('SupJav', 'a b')['videos'] == [video('recovered')]


def test_repeated_source_page_reports_incomplete_scan(monkeypatch):
    calls = mock_pages(monkeypatch, {
        (term, page): [video('a')] for term in ('a', 'b') for page in range(1, 5)
    })
    assert BrowseService.search_videos('SupJav', 'a b')['videos'] == [video('a')]
    result = resolved_page('SupJav', 'a b')
    assert result['videos'] == [video('a')]
    assert not result['complete'] and result['total'] is None
    assert not result['pending'] and not result['has_more']
    assert '重複分頁' in result['warning'] and '保留' in result['warning']
    assert max(page for _, page in calls) == 2


def test_intersection_scans_beyond_twenty_pages(monkeypatch):
    calls = mock_pages(monkeypatch, {
        (term, page): [video(str(page))] for term in ('a', 'b') for page in range(1, 26)
    })
    videos, result = all_results('SupJav', 'a b')
    assert len(videos) == 25
    assert result['total'] == 25
    assert result['complete']
    assert not result['warning']
    assert ('a', 25) in calls and ('b', 25) in calls


@pytest.mark.parametrize('query,page', [('"broken', 1), ('   ', 1), ('""', 1), ('a b', 0), ('a b c d e f g h i', 1)])
def test_invalid_search_is_rejected(query, page):
    with pytest.raises(ValueError):
        BrowseService.search_videos('SupJav', query, page)


@pytest.mark.parametrize('query,expected', [('a b', 200), ('"broken', 400)])
def test_search_http_endpoint(monkeypatch, tmp_path, query, expected):
    import json
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen
    from uav_downloader.daemon.server import DaemonServer

    monkeypatch.setenv('CONFIG_DIR', str(tmp_path))
    mock_pages(monkeypatch, {('a', 1): [video('shared')], ('b', 2): [video('shared')],
                             ('b', 1): [video('other')]})
    server = DaemonServer(port=0)
    server.start()
    try:
        port = server.server.server_address[1]
        request = Request(f'http://127.0.0.1:{port}/api/search',
                          data=json.dumps({'site': 'SupJav', 'query': query}).encode(),
                          headers={'Content-Type': 'application/json'})
        try:
            response = urlopen(request, timeout=5)
        except HTTPError as exc:
            response = exc
        with response:
            assert response.status == expected
            body = json.load(response)
        if expected == 200:
            assert body['videos'] == [video('shared')]
        else:
            assert '雙引號' in body['error']
    finally:
        server.stop()


def test_apostrophes_and_full_width_spaces(monkeypatch):
    mock_pages(monkeypatch, {("actor's", 1): [video('a')], ('字幕', 1): [video('a')]})
    result = BrowseService.search_videos('SupJav', "actor's\u3000字幕")
    assert result['keywords'] == ["actor's", '字幕']
    assert result['videos'] == [video('a')]


@pytest.mark.parametrize('site,tag_url', [
    ('MissAV', 'https://missav.ai/genres/%E4%BA%BA%E5%A6%BB'),
    ('SupJav', 'https://supjav.com/tag/married-woman'),
    ('Hanime1', 'https://hanime1.me/search?tags%5B%5D=%E4%BA%BA%E5%A6%BB'),
])
def test_tag_only_matches_participate_in_intersection(monkeypatch, site, tag_url):
    shared = video('shared')
    monkeypatch.setattr(BrowseService, '_search_tags', classmethod(
        lambda cls, site, bucket: (('人妻', tag_url),)))
    calls = []

    def fetch(site_name, url, page):
        calls.append((url, page))
        items = [shared] if page == 1 and url in (
            tag_url, BrowseService.get_search_url(site, 'actor')) else []
        return {'videos': items}

    monkeypatch.setattr(BrowseService, 'fetch_videos', staticmethod(fetch))
    result = BrowseService.search_videos(site, '人妻 actor')
    assert result['videos'] == [shared]
    assert (tag_url, 1) in calls


def test_tag_scan_continues_after_page_already_in_keyword_results(monkeypatch):
    a, b = video('a'), video('b')
    tag_url = 'https://jable.tv/tags/wife/'
    monkeypatch.setattr(BrowseService, '_search_tags', classmethod(
        lambda cls, site, bucket: (('人妻', tag_url),)))

    def fetch(site, url, page):
        pages = {tag_url: {1: [a], 2: [b]},
                 BrowseService.get_search_url(site, '人妻'): {1: [a]}}
        return {'videos': pages.get(url, {}).get(page, [])}

    monkeypatch.setattr(BrowseService, 'fetch_videos', staticmethod(fetch))
    assert all_results('SupJav', '人妻')[0] == [a, b]


def test_tag_source_failure_does_not_silently_drop_tag_matches(monkeypatch):
    tag_url = 'https://jable.tv/tags/wife/'
    monkeypatch.setattr(BrowseService, '_search_tags', classmethod(
        lambda cls, site, bucket: (('人妻', tag_url),)))
    monkeypatch.setattr(BrowseService, 'fetch_videos', staticmethod(
        lambda site, url, page: {'videos': [video('actor')] if '/?s=actor' in url and page==1 else [], 'blocked': url == tag_url}))
    with pytest.raises(RuntimeError, match='查詢失敗'):
        BrowseService.search_videos('SupJav', '人妻 actor')


def test_live_catalog_parsing_and_pagination(monkeypatch):
    from types import SimpleNamespace
    from uav_downloader.daemon import browse_service
    monkeypatch.undo()  # Exercise the real catalog loader, replacing only HTTP.
    from uav_downloader.core import chrome
    monkeypatch.setattr(chrome, 'available', lambda: False)
    monkeypatch.setattr(browse_service.SupJavBrowser, '_get_scraper', lambda: None)
    calls = []

    def fetch(scraper, url, site, validate):
        calls.append(url)
        html = ('<a href="https://supjav.com/zh/tag/married-woman">人妻 (1,234)</a>'
                '<div class="pagination"><a href="/zh/tag/page/2">2</a></div>')
        if url.endswith('/2'):
            html = ('<a href="https://supjav.com/zh/tag/kiss">接吻 (123)</a>'
                    '<div class="pagination"><a href="/zh/tag">1</a></div>')
        response = SimpleNamespace(content=html.encode(), status_code=200)
        assert validate(response)
        return response, 'supjav.com', 'ok'

    monkeypatch.setattr(browse_service, 'fetch_with_mirrors', fetch)
    tags = BrowseService._search_tags('SupJav', 1)
    assert ('人妻', 'https://supjav.com/tag/married-woman') in tags
    assert ('married woman', 'https://supjav.com/tag/married-woman') in tags
    assert ('接吻', 'https://supjav.com/tag/kiss') in tags
    assert all('/page/' not in url for _, url in tags)
    assert len(calls) == 2
    BrowseService._search_tags('SupJav', 1)
    assert len(calls) == 2
    BrowseService._search_tags.cache_clear()


def test_hanime_catalog_builds_tag_filters(monkeypatch):
    from uav_downloader.daemon import browse_service
    monkeypatch.undo()
    monkeypatch.setattr(browse_service.Hanime1Browser, 'fetch_filter_catalog',
                        lambda: {'tags': ('人妻', '中文字幕')})
    tags = BrowseService._search_tags('Hanime1', 1)
    assert parse_qs(urlsplit(tags[0][1]).query) == {'tags[]': ['人妻']}
    BrowseService._search_tags.cache_clear()


def test_jable_catalog_uses_names_and_encoded_slugs(monkeypatch):
    from types import SimpleNamespace
    from uav_downloader.daemon import browse_service
    monkeypatch.undo()
    monkeypatch.setattr(browse_service.JableTVBrowser, '_get_scraper', lambda: None)
    response = SimpleNamespace(status_code=200, content=b'''
        <a href="https://fs1.app/tags/black-pantyhose/">Black Pantyhose</a>
        <a href="https://outside.example/other/">unrelated</a>
    ''')
    monkeypatch.setattr(browse_service, 'fetch_with_mirrors',
                        lambda *args: (response, 'fs1.app', 'ok'))
    urls = BrowseService._search_urls('JableTV', 'black pantyhose', 1)
    assert urls == (BrowseService.get_search_url('JableTV', 'black pantyhose'),
                    'https://jable.tv/tags/black-pantyhose/')
    BrowseService._search_tags.cache_clear()


def test_catalog_failure_is_not_cached(monkeypatch):
    from uav_downloader.daemon import browse_service
    monkeypatch.undo()
    from uav_downloader.core import chrome
    monkeypatch.setattr(chrome, 'available', lambda: False)
    monkeypatch.setattr(browse_service.JableTVBrowser, '_get_scraper', lambda: None)
    monkeypatch.setattr(browse_service, 'fetch_with_mirrors',
                        lambda *args: (None, None, 'blocked'))
    with pytest.raises(RuntimeError, match='標籤目錄查詢失敗'):
        BrowseService._search_tags('SupJav', 1)
    assert BrowseService._search_tags.cache_info().currsize == 0


def test_missav_genre_route_encodes_keyword_without_directory_scan():
    urls = BrowseService._search_urls('MissAV', '人妻', 1)
    assert urls == ('https://missav.ai/search/%E4%BA%BA%E5%A6%BB',
                    'https://missav.ai/genres/%E4%BA%BA%E5%A6%BB')




@pytest.mark.parametrize('query', ['MIMK 吊帶襪', '吊帶襪 MIMK'])
def test_jable_delegates_full_and_query_without_scanning_tags(monkeypatch, query):
    calls = []
    target = video('mimk-054', 'fs1.app')

    def fetch(site, url, page=1):
        calls.append((site, url, page))
        return {'videos': [target], 'blocked': False}

    monkeypatch.setattr(BrowseService, 'fetch_videos', staticmethod(fetch))
    monkeypatch.setattr(BrowseService, '_search_tags', lambda *a: pytest.fail('Native AND must not enumerate tags'))
    assert BrowseService.search_videos('JableTV', query)['videos'] == [target]
    assert len(calls) == 1
    assert parse_qs(urlsplit(calls[0][1]).query)['q'] == [query]
    BrowseService.search_videos('JableTV', query, page=121)
    assert calls[-1][2] == 121


def test_generic_intersection_stops_broad_search_when_candidates_are_proven(monkeypatch):
    target = video('a')
    calls = mock_pages(monkeypatch, {
        ('rare', 1): [target],
        **{('broad', page): [target, video(str(page))] for page in range(1, 122)},
    })
    result = BrowseService.search_videos('SupJav', 'rare broad')
    assert result['videos'] == [target]
    assert resolved_page('SupJav', 'rare broad', 2, result['search_id'])['complete']
    assert max(page for term, page in calls if term == 'broad') <= 2


def test_generic_intersection_finds_matches_after_page_120(monkeypatch):
    target = video('old')
    calls = mock_pages(monkeypatch, {
        ('rare', 1): [target],
        **{('broad', page): [video(str(page))] for page in range(1, 121)},
        ('broad', 121): [target],
    })
    result = resolved_page('SupJav', 'rare broad')
    assert result['videos'] == [target]
    assert result['complete']
    assert ('broad', 121) in calls


def test_first_page_returns_without_exhausting_sources(monkeypatch):
    items = [video(str(i)) for i in range(24)]
    calls = []
    def fetch(site, url, page):
        calls.append(page)
        assert page == 1, 'First page must not scan later source pages'
        return {'videos': items}
    monkeypatch.setattr(BrowseService, 'fetch_videos', staticmethod(fetch))
    result = BrowseService.search_videos('SupJav', 'a b')
    assert result['videos'] == items
    assert result['has_more'] and not result['complete']
    assert calls == [1, 1]


def test_sparse_source_pages_fill_result_pages_and_preserve_progress(monkeypatch):
    items = [video(str(i)) for i in range(53)]
    chunks = [items[:4], items[4:6], items[6:18], items[18:30], items[30:45], items[45:]]
    calls = mock_pages(monkeypatch, {(term, page): chunk for term in ('a', 'b')
                                     for page, chunk in enumerate(chunks, 1)})
    preview = BrowseService.search_videos('SupJav', 'a b')
    assert preview['videos'] == items[:4] and preview['pending']
    assert sorted(calls) == [('a', 1), ('b', 1)]
    first = resolved_page('SupJav', 'a b', search_id=preview['search_id'])
    assert first['videos'] == items[:24] and not first['pending']
    assert max(page for _, page in calls) == 4
    second = resolved_page('SupJav', 'a b', 2, first['search_id'])
    assert second['videos'] == items[24:48] and not second['pending']
    last = resolved_page('SupJav', 'a b', 3, first['search_id'])
    assert last['videos'] == items[48:] and last['complete'] and not last['has_more']
    count = len(calls)
    assert BrowseService.search_videos('SupJav', 'a b', 1, first['search_id'])['videos'] == items[:24]
    assert len(calls) == count
    assert len(calls) == len(set(calls)), 'Do not refetch previously scanned source pages'


def test_pending_response_is_not_a_false_empty_result(monkeypatch):
    target = video('late')
    calls = mock_pages(monkeypatch, {('rare',1):[target], **{('broad',n):[video(str(n))] for n in range(1,10)}, ('broad',10):[target]})
    first = BrowseService.search_videos('SupJav','rare broad')
    assert first['pending'] and first['has_more'] and first['total'] is None
    assert max(page for term,page in calls if term=='broad') <= 4
    assert resolved_page('SupJav','rare broad',search_id=first['search_id'])['videos'] == [target]


def test_cursor_survives_time_bucket_change(monkeypatch):
    clock = [299]
    monkeypatch.setattr('uav_downloader.daemon.browse_service.time.monotonic', lambda: clock[0])
    a,b = [video(str(i)) for i in range(24)], [video('next')]
    calls = mock_pages(monkeypatch, {(term,page):items for term in ('a','b') for page,items in [(1,a),(2,b)]})
    first=BrowseService.search_videos('SupJav','a b')
    clock[0]=601
    assert resolved_page('SupJav','a b',2,first['search_id'])['videos'] == b
    assert calls.count(('a',1)) == calls.count(('b',1)) == 1


def test_keyword_and_tag_sources_are_interleaved(monkeypatch):
    url='https://supjav.com/tag/wife'
    monkeypatch.setattr(BrowseService,'_search_tags', classmethod(lambda cls,site,bucket:(('wife',url),)))
    calls=[]
    def fetch(site, source, page):
        calls.append((source,page))
        return {'videos':[video('from-tag' if source==url else str(page))] if page<10 else []}
    monkeypatch.setattr(BrowseService,'fetch_videos',staticmethod(fetch))
    first=BrowseService.search_videos('SupJav','wife')
    second=BrowseService.search_videos('SupJav','wife',1,first['search_id'])
    assert second['pending']
    assert second['videos'] == [video('1'),video('from-tag')]
    assert calls == [(BrowseService.get_search_url('SupJav','wife'),1),(url,1)]


def test_next_page_failure_keeps_previously_shown_page(monkeypatch):
    first = [video(str(i)) for i in range(24)]
    failing = [False]
    def fetch(site,url,page):
        if page==1:
            return {'videos':first}
        if failing[0]:
            return {'videos':[], 'error':'temporary error'}
        return {'videos':[video('second')]} if page==2 else {'videos':[]}
    monkeypatch.setattr(BrowseService,'fetch_videos',staticmethod(fetch))
    result=BrowseService.search_videos('SupJav','a b')
    failing[0]=True
    with pytest.raises(RuntimeError):
        BrowseService.search_videos('SupJav','a b',2,result['search_id'])
    failing[0]=False
    assert BrowseService.search_videos('SupJav','a b',1,result['search_id'])['videos']==first
    assert resolved_page('SupJav','a b',2,result['search_id'])['videos']==[video('second')]


def test_first_matches_do_not_wait_for_tag_directory(monkeypatch):
    target=video('fast')
    monkeypatch.setattr(BrowseService,'_search_tags',classmethod(lambda *a: pytest.fail('Do not load a full catalog before first results')))
    monkeypatch.setattr(BrowseService,'fetch_videos',staticmethod(lambda site,url,page:{'videos':[target]}))
    assert BrowseService.search_videos('SupJav','a b')['videos']==[target]


def test_supjav_single_term_full_first_page_skips_catalog(monkeypatch):
    items=[video(str(i),'supjav.com') for i in range(24)]
    native=BrowseService.get_search_url('SupJav','絲襪')
    calls=[]
    def fetch(site,url,page=1):
        calls.append((url,page))
        if url==native and page==1:
            return {'videos':items}
        if '/tag/wife' in url and page==1:
            return {'videos':[video('hit','supjav.com')]}
        return {'videos':[]}
    monkeypatch.setattr(BrowseService,'fetch_videos',staticmethod(fetch))
    monkeypatch.setattr(BrowseService,'_search_tags',classmethod(lambda *a: pytest.fail('no catalog on full first page')))
    result=BrowseService.search_videos('SupJav','絲襪')
    assert result['videos']==items and calls==[(native,1)]
    monkeypatch.setattr(BrowseService,'_search_tags',classmethod(lambda *a: (('丝袜','https://supjav.com/tag/wife'),)))
    second=resolved_page('SupJav','絲襪',2,result['search_id'])
    assert video('hit','supjav.com') in second['videos']
    assert calls.count((native,1))==1


def test_supjav_short_first_page_fetches_native_once(monkeypatch):
    calls=[]
    def fetch(site,source,page=1):
        calls.append((source,page))
        return {'videos':[video('hit')] if page==1 else []}
    monkeypatch.setattr(BrowseService,'fetch_videos',staticmethod(fetch))
    first=BrowseService.search_videos('SupJav','絲襪')
    assert first['videos']==[video('hit')]
    native=BrowseService.get_search_url('SupJav','絲襪')
    assert calls==[(native,1)]


def test_simultaneous_first_page_requests_share_source_progress(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    items=[video(str(i)) for i in range(24)]
    calls=mock_pages(monkeypatch,{('a',1):items,('b',1):items})
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:BrowseService.search_videos('SupJav','a b'),range(2)))
    assert all(result['videos']==items for result in results)
    assert sorted(calls)==[('a',1),('b',1)]


@pytest.mark.parametrize('cursor',['bad',[], True, '1'*17])
def test_invalid_search_cursor_is_rejected(cursor):
    with pytest.raises(ValueError,match='識別碼'):
        BrowseService.search_videos('SupJav','a b',search_id=cursor)


def test_empty_condition_stops_other_sources_without_exhausting_them(monkeypatch):
    calls = []
    def pages(cls, site, term, bucket):
        calls.append(term)
        if term == 'empty':
            return
        yield {'one': video('one')}
        pytest.fail('An empty condition proves there is no intersection')
    monkeypatch.setattr(BrowseService, '_search_pages', classmethod(pages))
    result = BrowseService.search_videos('SupJav', 'broad empty')
    assert result['complete'] and not result['pending'] and not result['has_more']
    assert result['videos'] == [] and result['total'] == 0


def test_cancel_removes_only_its_query_session(monkeypatch):
    from uav_downloader.core import activity
    items = [video(str(i)) for i in range(24)]
    mock_pages(monkeypatch, {('a', 1): items, ('b', 1): items})
    for job in ('cancel-session', 'keep-session'):
        with activity.track('搜尋影片', job_id=job):
            BrowseService.search_videos('SupJav', 'a b', request_id=job)
    BrowseService.cancel_search('cancel-session')
    assert all(key[-1] != 'cancel-session' for key in BrowseService._sessions)
    assert any(key[-1] == 'keep-session' for key in BrowseService._sessions)
    assert all(item.get('job_id') != 'cancel-session' for item in activity.snapshot())
    with pytest.raises(activity.Cancelled):
        with activity.track('搜尋影片', job_id='cancel-session'):
            BrowseService.search_videos('SupJav', 'a b', request_id='cancel-session')


def test_empty_condition_interrupts_other_worker_wait(monkeypatch):
    import threading
    from uav_downloader.core import activity
    started = threading.Event()
    interrupted = threading.Event()
    def pages(cls, site, term, bucket):
        if term == 'empty':
            assert started.wait(2)
            return
        started.set()
        try:
            activity.wait(5)
        except activity.Cancelled:
            interrupted.set()
            raise
        yield {'one': video('one')}
    monkeypatch.setattr(BrowseService, '_search_pages', classmethod(pages))
    result = BrowseService.search_videos('SupJav', 'broad empty')
    assert result['complete'] and result['total'] == 0
    assert interrupted.is_set(), 'Do not wait out other keyword workers after zero results are proven'


def test_repeated_native_source_keeps_scanning_valid_tag_source(monkeypatch):
    monkeypatch.setattr(BrowseService, '_search_tags', classmethod(lambda cls,site,bucket: (
        ('a', 'https://supjav.com/tag/a'), ('b', 'https://supjav.com/tag/b'))))
    calls = []
    def fetch(site, url, page):
        calls.append((url, page))
        if '/tag/' in url:
            return {'videos': [video('tag-' + str(page))] if page <= 2 else []}
        return {'videos': [video('native')]}
    monkeypatch.setattr(BrowseService, 'fetch_videos', staticmethod(fetch))
    items, result = all_results('SupJav', 'a b')
    assert items == [video('native'), video('tag-1'), video('tag-2')]
    assert '重複分頁' in result['warning']
    assert result['total'] is None and not result['complete'] and not result['has_more']
    assert max(page for url, page in calls if '/tag/' not in url) == 2
    assert any('/tag/' in url and page == 3 for url, page in calls)


def test_invalid_source_data_is_not_a_verified_empty_intersection(monkeypatch):
    mock_pages(monkeypatch, {('a', 1): [{'url': ''}], ('b', 1): [video('valid')]})
    result = resolved_page('SupJav', 'a b')
    assert result['videos'] == [] and result['total'] is None and not result['complete']
    assert '無效影片資料' in result['warning'] and not result['has_more']


@pytest.mark.parametrize('term,expected', [
    ('絲襪', '丝袜'),
    ('黒い絲襪', '黒い絲襪'),
    ('MIMK-054', 'MIMK-054'),
    ('網袜', '网袜'),
])
def test_supjav_search_url_converts_traditional(term, expected):
    url = BrowseService.get_search_url('SupJav', term)
    assert parse_qs(urlsplit(url).query)['s'] == [expected]


@pytest.mark.parametrize('tag_term,query', [
    ('丝袜', '絲襪'),
    ('網袜', '網袜'),
])
def test_supjav_tag_match_accepts_converted(monkeypatch, tag_term, query):
    url = f'https://supjav.com/tag/{tag_term}'
    monkeypatch.setattr(BrowseService, '_search_tags', classmethod(
        lambda cls, site, bucket: ((tag_term, url),)))

    def fetch(site, target, page=1):
        return {'videos': [video('hit')] if target == url else [], 'blocked': False}

    monkeypatch.setattr(BrowseService, 'fetch_videos', staticmethod(fetch))
    result = BrowseService.search_videos('SupJav', query)
    assert result['videos'] == [video('hit')]


@pytest.mark.parametrize('videos,warned', [(True, True), (False, False)])
def test_supjav_catalog_failure_fallback(monkeypatch, videos, warned):
    def fail(cls, site, bucket):
        raise RuntimeError('目錄失敗')

    monkeypatch.setattr(BrowseService, '_search_tags', classmethod(fail))
    mock_pages(monkeypatch, {('丝袜', 1): [video('v')] if videos else []})
    if warned:
        result = BrowseService.search_videos('SupJav', '絲襪')
        assert result['videos'] == [video('v')] and '目錄' in result['warning']
    else:
        with pytest.raises(RuntimeError, match='目錄失敗'):
            BrowseService.search_videos('SupJav', '絲襪')


def test_other_site_catalog_failure_raises(monkeypatch):
    def fail(cls, site, bucket):
        raise RuntimeError('目錄失敗')

    monkeypatch.setattr(BrowseService, '_search_tags', classmethod(fail))
    with pytest.raises(RuntimeError, match='目錄失敗'):
        BrowseService.search_videos('Hanime1', 'test')


def test_missav_multi_term_fetches_genre_page_concurrently(monkeypatch):
    import threading

    barriers = {'alpha': threading.Barrier(2), 'beta': threading.Barrier(2)}

    def fetch(site, url, page=1):
        term = unquote(urlsplit(url).path.rsplit('/', 1)[-1])
        if page == 1:
            barriers[term].wait(5)
        elif page > 1:
            return {'videos': [], 'blocked': False}
        return {'videos': [video('native' if '/search/' in url else 'genre', host='missav.ai')],
                'blocked': False}

    monkeypatch.setattr(BrowseService, 'fetch_videos', staticmethod(fetch))
    items, result = all_results('MissAV', 'alpha beta')
    assert items == [video('native', host='missav.ai'), video('genre', host='missav.ai')]
    assert not result['has_more']


def test_supjav_catalog_parallel(monkeypatch):
    import threading
    from types import SimpleNamespace
    from uav_downloader.daemon import browse_service
    monkeypatch.undo()
    from uav_downloader.core import chrome
    monkeypatch.setattr(chrome, 'available', lambda: True)
    monkeypatch.setattr(browse_service, 'firecrawl_settings', lambda: {'enabled': False})

    barrier = threading.Barrier(2, timeout=3)

    def read_listing(url):
        if url.endswith('/page/2'):
            html = '<a href="/zh/tag/kiss">接吻 (123)</a>'
            barrier.wait()
        elif url.endswith('/page/3'):
            html = '<a href="/zh/tag/wife">人妻 (456)</a>'
            barrier.wait()
        else:
            html = ('<a href="/zh/tag/married-woman">人妻 (1,234)</a>'
                    '<div class="pagination">'
                    '<a href="/zh/tag/page/2">2</a>'
                    '<a href="/zh/tag/page/2">2</a>'
                    '<a href="/zh/tag/page/3">3</a>'
                    '</div>')
        return SimpleNamespace(content=html.encode())

    monkeypatch.setattr(chrome, 'read_listing', read_listing)
    tags = BrowseService._search_tags('SupJav', 1337)
    assert ('married woman', 'https://supjav.com/tag/married-woman') in tags
    assert ('kiss', 'https://supjav.com/tag/kiss') in tags
    assert ('wife', 'https://supjav.com/tag/wife') in tags
    BrowseService._search_tags.cache_clear()
