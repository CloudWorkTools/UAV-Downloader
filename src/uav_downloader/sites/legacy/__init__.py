"""Best-effort URL-only adapters outside the featured support matrix."""

import cloudscraper
from urllib.parse import urlparse

from uav_downloader.core import activity, config, firecrawl


def fetch_html(url, markers):
    """Fetch *url* directly; fall back to Firecrawl only on failure or missing markers.

    Raises ``activity.Cancelled`` explicitly and never masks fallback errors.
    """
    def validate(response):
        if urlparse(url).netloc != urlparse(response.url).netloc:
            return False
        if response.status_code != 200:
            return False
        return all(m in response.text for m in markers)

    try:
        from uav_downloader.sites.base import request_headers
        resp = cloudscraper.create_scraper(browser=request_headers, delay=10).get(
            url, timeout=30, **config.proxy_request_kwargs())
        if validate(resp):
            return resp
    except activity.Cancelled:
        raise
    except Exception:
        if not firecrawl.settings()['enabled']:
            raise

    result = firecrawl.fallback(url, validate)
    if result is None:
        raise RuntimeError('未取得有效的站台頁面')
    return result
