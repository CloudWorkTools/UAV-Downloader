"""Search benchmark: offline (default) and live (--live)."""
import argparse, hashlib, time, threading
from contextlib import ExitStack
from functools import lru_cache
from unittest.mock import patch
from uav_downloader.daemon.browse_service import BrowseService as B


def fake(site, url, page):
    if page > 2:
        return {"videos": []}
    n = (page - 1) * 24 + 1
    vids = [dict(title=f"t{i}", url=f"https://example.com/v/{n+i-1}") for i in range(24)]
    return {"videos": vids}

def fake_tags(site, bucket):
    return (("絲襪", "https://supjav.com/zh/tag/test"),)

def page(site, query, page_num, cursor):
    t0 = time.monotonic()
    while True:
        result = B.search_videos(site, query, page_num, search_id=cursor, request_id="bench")
        if result.get("blocked") or result.get("error"):
            raise RuntimeError(f"{site} p{page_num}: search failed")
        cursor = result.get("search_id")
        urls = [v["url"] for v in result.get("videos", [])]
        if not result.get("pending"):
            break
        t1 = time.monotonic()
        if t1 - t0 > 120:
            raise TimeoutError(f"{site} p{page_num}: polling exceeded 120s")
        time.sleep(0.2)
    elapsed = time.monotonic() - t0
    unique = set(urls)
    if len(urls) != 24 or len(unique) != 24:
        raise ValueError(f"{site} p{page_num}: expected 24 unique urls, got {len(urls)} total, {len(unique)} unique")
    h = hashlib.sha256("\n".join(urls).encode()).hexdigest()[:12]
    print(f"  {site} p{page_num}: {len(urls)} videos in {elapsed:.2f}s hash={h}")
    return urls, cursor

def wait():
    if not B._preload_lock.acquire(timeout=60):
        raise TimeoutError("preload lock timeout")
    B._preload_lock.release()

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", action="store_true")
    args = ap.parse_args()

    with ExitStack() as stack:
        if not args.live:
            stack.enter_context(patch.object(B, "fetch_videos", staticmethod(fake)))
            stack.enter_context(patch.object(B, "_search_tags", staticmethod(lru_cache(maxsize=None)(fake_tags))))

        from uav_downloader.core import firecrawl, chrome

        def timed(fn):
            def wrapped(*args, **kwargs):
                t0 = time.monotonic()
                try:
                    return fn(*args, **kwargs)
                finally:
                    elapsed = time.monotonic() - t0
                    print(f"  {fn.__name__}: {elapsed:.2f}s")
            return wrapped

        stack.enter_context(patch.object(firecrawl, 'scrape', timed(firecrawl.scrape)))
        stack.enter_context(patch.object(chrome, 'read_listing', timed(chrome.read_listing)))

        orig_load_tags = B._load_supjav_tags

        def load_tags_with_error(bucket):
            try:
                return orig_load_tags(bucket)
            except Exception as e:
                print("tag failure", type(e).__name__, "background", threading.current_thread() is not threading.main_thread())
                raise

        stack.enter_context(patch.object(B, '_load_supjav_tags', staticmethod(load_tags_with_error)))

        rounds = []
        for delay in (False, True):
            B.clear_search_cache()
            B._search_tags.cache_clear()

            a, c = page('SupJav', '絲襪', 1, None)

            if delay:
                if args.live:
                    time.sleep(15)
                else:
                    wait()

            b, _ = page('SupJav', '絲襪', 2, c)
            wait()

            info = B._search_tags.cache_info()
            retries = max(0, info.misses - 1)
            print(f"  cache: hits={info.hits} misses={info.misses} retries={retries}")

            if set(a) & set(b):
                raise ValueError("Cross-page duplicate detected between page 1 and page 2")

            if not info.hits and retries == 0:
                raise ValueError("No cache hits and no retries when expected")

            rounds.append(a + b)

        if len(rounds) != 2 or rounds[0] != rounds[1]:
            raise ValueError("Round results are not consistent")

        # Final single query for MissAV
        page('MissAV', '人妻 熟女', 1, None)

if __name__ == "__main__":
    main()
