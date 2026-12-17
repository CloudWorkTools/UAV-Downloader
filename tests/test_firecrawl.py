"""The optional private transport must prove it can retrieve actual site HTML."""
import json
from types import SimpleNamespace

import pytest
import requests

from uav_downloader.core import firecrawl


@pytest.fixture(autouse=True)
def private_settings(monkeypatch, tmp_path):
    monkeypatch.setenv('CONFIG_DIR', str(tmp_path))
    monkeypatch.delenv('UAV_FIRECRAWL_URL', raising=False)
    monkeypatch.delenv('UAV_FIRECRAWL_API_KEY', raising=False)
    firecrawl.save_settings({'enabled': False})


@pytest.fixture(autouse=True)
def disable_chrome(monkeypatch):
    from uav_downloader.core import chrome
    monkeypatch.setattr(chrome, 'available', lambda: False)


def response(data, status=200):
    result = requests.Response()
    result.status_code = status
    result._content = json.dumps(data).encode()
    return result


def success(html='<div class="video-img-box">video</div>', url='https://jable.tv/search/?q=MIMK'):
    return {'success': True, 'data': {'rawHtml': html, 'metadata': {'statusCode': 200, 'url': url}}}


def test_disabled_transport_does_not_contact_service(monkeypatch):
    monkeypatch.setattr(firecrawl.requests, 'post', lambda *a, **kw: pytest.fail('Disabled transport contacted API'))
    assert firecrawl.fallback('https://jable.tv/') is None
    assert firecrawl.probe()['state'] == 'disabled'


def test_enabled_transport_uses_own_service_and_original_html(monkeypatch):
    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return response(success())

    monkeypatch.setattr(firecrawl.requests, 'post', post)
    firecrawl.save_settings({'enabled': True})
    result = firecrawl.fallback('https://jable.tv/search/?q=MIMK')
    assert 'video-img-box' in result.text
    assert result.url.startswith('https://jable.tv/')
    assert calls[0][0] == 'http://uav-firecrawl-api:3002/v2/scrape'
    assert calls[0][1]['json']['formats'] == ['rawHtml']
    assert calls[0][1]['json']['maxAge'] == 0
    assert calls[0][1]['allow_redirects'] is False
    assert firecrawl.probe()['state'] == 'ready'
    firecrawl.save_settings({'enabled': False})
    assert firecrawl.settings()['status']['state'] == 'disabled'


@pytest.mark.parametrize('payload', [
    {'success': False},
    {'success': True, 'data': {'rawHtml': '', 'metadata': {'statusCode': 200}}},
    {'success': True, 'data': {'rawHtml': 'oops', 'metadata': {'statusCode': 403}}},
    success(url='https://outside.example/page'),
])
def test_api_success_alone_does_not_prove_valid_scrape(monkeypatch, payload):
    firecrawl.save_settings({'enabled': True})
    monkeypatch.setattr(firecrawl.requests, 'post', lambda *a, **kw: response(payload))
    assert firecrawl.probe()['state'] == 'unavailable'


def test_challenge_or_wrong_page_is_not_reported_ready(monkeypatch):
    firecrawl.save_settings({'enabled': True})
    monkeypatch.setattr(firecrawl.requests, 'post', lambda *a, **kw: response(success('<html>Just a moment</html>')))
    assert firecrawl.probe()['state'] == 'unavailable'


def test_connection_errors_do_not_disclose_service_address_or_key(monkeypatch):
    firecrawl.save_settings({'enabled': True})

    def post(*args, **kwargs):
        raise requests.ConnectionError('private address and secret token')

    monkeypatch.setattr(firecrawl.requests, 'post', post)
    status = firecrawl.probe()
    assert status['state'] == 'unavailable'
    assert 'secret token' not in status['error']
    assert 'private address' not in status['error']


@pytest.mark.parametrize('url', ['http://jable.tv/', 'https://localhost/', 'https://user:password@jable.tv/'])
def test_scrape_rejects_unsupported_targets(url):
    with pytest.raises(ValueError):
        firecrawl.scrape(url)


def test_mirror_transport_uses_firecrawl_after_direct_failure(monkeypatch):
    from uav_downloader.sites import base
    firecrawl.save_settings({'enabled': True})
    monkeypatch.setattr(base.config, 'MIRRORS', {'jable': ['jable.tv']})
    direct = SimpleNamespace(status_code=403, content=b'Just a moment', headers={}, url='https://jable.tv/')
    monkeypatch.setattr(firecrawl.requests, 'post', lambda *a, **kw: response(success()))
    session = SimpleNamespace(get=lambda *a, **kw: direct)
    result, host, reason = base.fetch_with_mirrors(session, 'https://jable.tv/', 'jable', lambda r: b'video-img-box' in r.content)
    assert reason == 'ok' and host == 'jable.tv'
    assert b'video-img-box' in result.content


def test_hanime_uses_same_optional_transport(monkeypatch):
    from uav_downloader.sites import hanime1
    firecrawl.save_settings({'enabled': True})
    direct = SimpleNamespace(status_code=403, text='Just a moment')
    monkeypatch.setattr(firecrawl.requests, 'post', lambda *a, **kw: response(success(
        '<a href="https://hanime1.me/watch?v=1">Video</a>', 'https://hanime1.me/search')))
    session = SimpleNamespace(get=lambda *a, **kw: direct)
    assert hanime1._request(session, 'https://hanime1.me/search').status_code == 200


def test_supjav_antibot_error_triggers_blocked_fallback_and_probe(monkeypatch):
    from uav_downloader.sites import base
    firecrawl.save_settings({'enabled': True})
    monkeypatch.setattr(firecrawl.requests, 'post', lambda *a, **kw: response({
        'success': False,
        'error': 'Scrape failed (document_antibot)',
        'code': 'SCRAPE_RETRY_LIMIT'
    }, status=500))
    with pytest.raises(base.MirrorsBlockedError):
        firecrawl.fallback('https://supjav.com/')
    assert '站台防護阻擋了 Firecrawl' in firecrawl.probe('SupJav')['error']


def test_other_http_errors_remain_generic(monkeypatch):
    firecrawl.save_settings({'enabled': True})

    def post(*args, **kwargs):
        return response({
            'success': False,
            'error': 'Some other error',
            'code': 'RATE_LIMIT_EXCEEDED'
        }, status=429)

    monkeypatch.setattr(firecrawl.requests, 'post', post)
    with pytest.raises(RuntimeError) as exc_info:
        firecrawl.scrape('https://supjav.com/')
    assert '無法連線或擷取失敗' in str(exc_info.value)


@pytest.mark.parametrize('status', [200, 500])
def test_non_json_error_remains_generic(monkeypatch, status):
    firecrawl.save_settings({'enabled': True})

    def post(*args, **kwargs):
        result = requests.Response()
        result.status_code = status
        result._content = b'Internal Server Error'
        return result

    monkeypatch.setattr(firecrawl.requests, 'post', post)
    with pytest.raises(RuntimeError) as exc_info:
        firecrawl.scrape('https://supjav.com/')
    assert '無法連線或擷取失敗' in str(exc_info.value)


def test_mirror_fallback_to_chrome_reads_valid_listing(monkeypatch):
    from uav_downloader.core import chrome
    from uav_downloader.sites import base
    firecrawl.save_settings({'enabled': True})
    monkeypatch.setitem(firecrawl.config.MIRRORS, 'new', ['new.invalid'])
    monkeypatch.setattr(chrome, 'available', lambda: True)
    direct = SimpleNamespace(status_code=403, content=b'Just a moment', headers={}, url='https://new.invalid/')
    session = SimpleNamespace(get=lambda *a, **kw: direct)
    valid_url = 'https://new.invalid/'
    monkeypatch.setattr(firecrawl.requests, 'post', lambda *a, **kw: response({'success': False}, status=403))
    valid_page = SimpleNamespace(status_code=200, headers={}, url=valid_url, content=b'video-img-box')

    def read_listing(url):
        assert url == valid_url
        return valid_page

    monkeypatch.setattr(chrome, 'read_listing', read_listing)
    result, host, reason = base.fetch_with_mirrors(
        session, valid_url, 'new', lambda r: b'video-img-box' in r.content)
    assert reason == 'ok' and host == 'new.invalid'
    assert result.status_code == 200
    assert result.url == valid_url
    assert b'video-img-box' in result.content


@pytest.mark.parametrize('post', [
    lambda *a, **kw: (_ for _ in ()).throw(requests.ConnectionError('down')),
    lambda *a, **kw: response(success('bad html', 'https://jable.tv/search/?q=MIMK')),
    lambda *a, **kw: response({'success': False}, status=403),
])
def test_fallback_scrape_failure_then_chrome(monkeypatch, post):
    from uav_downloader.core import chrome
    firecrawl.save_settings({'enabled': True})
    monkeypatch.setattr(chrome, 'available', lambda: True)
    valid_url = 'https://jable.tv/search/?q=MIMK'
    page = response(success(html='<div class="video-img-box">video</div>', url=valid_url))
    reads = []

    def read_listing(url):
        reads.append(url)
        return page

    monkeypatch.setattr(chrome, 'read_listing', read_listing)
    monkeypatch.setattr(firecrawl.requests, 'post', post)
    result = firecrawl.fallback(valid_url, lambda r: b'video-img-box' in r.content)
    assert result is page
    assert reads == [valid_url]


def test_fallback_both_sides_useless_raises(monkeypatch):
    from uav_downloader.core import chrome
    firecrawl.save_settings({'enabled': True})
    monkeypatch.setattr(chrome, 'available', lambda: True)
    monkeypatch.setattr(firecrawl.requests, 'post', lambda *a, **kw: response(success('bad html')))
    monkeypatch.setattr(chrome, 'read_listing', lambda url: response(success('still bad html')))
    with pytest.raises(RuntimeError):
        firecrawl.fallback('https://jable.tv/search/?q=MIMK', lambda r: b'video-img-box' in r.content)


def test_fallback_propagates_cancelled(monkeypatch):
    from uav_downloader.core import activity, chrome
    firecrawl.save_settings({'enabled': True})
    monkeypatch.setattr(chrome, 'available', lambda: True)
    monkeypatch.setattr(firecrawl.requests, 'post', lambda *a, **kw: response(success('bad html')))

    def cancelled(*a, **kw):
        raise activity.Cancelled()

    monkeypatch.setattr(activity, 'check_cancelled', cancelled)
    with pytest.raises(activity.Cancelled):
        firecrawl.fallback('https://jable.tv/search/?q=MIMK')


def test_hanime_falls_back_to_chrome_when_firecrawl_html_invalid(monkeypatch):
    from uav_downloader.core import chrome
    from uav_downloader.sites import hanime1
    firecrawl.save_settings({'enabled': True})
    monkeypatch.setattr(chrome, 'available', lambda: True)
    direct = SimpleNamespace(status_code=403, text='Just a moment')
    valid_url = 'https://hanime1.me/search'
    page = SimpleNamespace(status_code=200, url=valid_url, text='<a href="/watch?v=1">Video</a>', content=b'<a href="/watch?v=1">Video</a>')
    reads = []

    def read_listing(url):
        reads.append(url)
        return page

    monkeypatch.setattr(chrome, 'read_listing', read_listing)
    monkeypatch.setattr(firecrawl.requests, 'post', lambda *a, **kw: response(success('<html>empty</html>', valid_url)))
    result = hanime1._request(SimpleNamespace(get=lambda *a, **kw: direct), valid_url)
    assert result is page and reads == [valid_url]


def test_settings_api_persists_switch_and_returns_actual_probe(monkeypatch):
    from urllib.request import Request, urlopen
    from uav_downloader.daemon.server import DaemonServer
    from uav_downloader.daemon.task_manager import TaskManager
    monkeypatch.setattr(TaskManager, 'start_dispatcher', lambda self: None)
    monkeypatch.setattr(firecrawl.requests, 'post', lambda *a, **kw: response(success()))
    server = DaemonServer(port=0)
    server.start()
    try:
        endpoint = f'http://127.0.0.1:{server.server.server_address[1]}/api/settings'
        def send(body=None):
            request = Request(endpoint, data=None if body is None else json.dumps(body).encode(),
                              headers={'Content-Type': 'application/json'})
            with urlopen(request, timeout=5) as result:
                return json.load(result)
        assert send()['firecrawl']['enabled'] is False
        assert send({'firecrawl': {'enabled': True}})['success']
        assert send()['firecrawl']['enabled'] is True
        assert send({'test_firecrawl': True, 'site': 'JableTV'})['state'] == 'ready'
        assert send()['firecrawl']['status']['site'] == 'JableTV'
        assert 'UAV_FIRECRAWL_API_KEY' not in json.dumps(send())
    finally:
        server.stop()


def test_empty_listing_does_not_trigger_firecrawl_or_become_an_error(monkeypatch):
    from uav_downloader.sites import base
    firecrawl.save_settings({'enabled': True})
    monkeypatch.setattr(base.config, 'MIRRORS', {'jable': ['jable.tv']})
    monkeypatch.setattr(firecrawl.requests, 'post', lambda *a, **kw: pytest.fail('A real empty listing is not a challenge'))
    direct = SimpleNamespace(status_code=200, content=b'<html>No results</html>', headers={}, url='https://jable.tv/')
    assert base.fetch_with_mirrors(SimpleNamespace(get=lambda *a, **kw: direct),
                                   'https://jable.tv/', 'jable', lambda r: False)[2] == 'empty'


def test_docker_defaults_enabled_but_explicit_disable_survives(monkeypatch):
    from pathlib import Path
    monkeypatch.setenv('UAV_FIRECRAWL_ENABLED', '1')
    Path(firecrawl.config._ui_prefs_path()).unlink()
    assert firecrawl.settings()['enabled'] is True
    firecrawl.save_settings({'enabled': False})
    assert firecrawl.settings()['enabled'] is False


def test_daemon_checks_enabled_private_service_on_start(monkeypatch):
    import threading
    from uav_downloader.daemon.server import DaemonServer
    from uav_downloader.daemon.task_manager import TaskManager
    checked = threading.Event()
    firecrawl.save_settings({'enabled': True})
    monkeypatch.setattr(firecrawl, 'probe', lambda: checked.set())
    monkeypatch.setattr(TaskManager, 'start_dispatcher', lambda self: None)
    server = DaemonServer(port=0)
    server.start()
    try:
        assert checked.wait(2), 'Enabled Firecrawl was not checked at startup'
    finally:
        server.stop()
