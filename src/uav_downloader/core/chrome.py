"""Fetch public listing HTML via a one-shot, isolated Chrome."""

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit, unquote

import requests

from uav_downloader.core import config

_TIMEOUT_SECONDS = 25


def allowed_hosts():
    """Hosts Firecrawl supports; Chrome must never cover the test-only host."""
    hosts = {host for group in config.MIRRORS.values() for host in group}
    hosts.update({'hanime1.me', 'www.hanime1.me'})
    return frozenset(hosts)


def validate_url(url):
    """Return the URL only when it is a plain https listing on an allowed host."""
    if not isinstance(url, str) or '\\' in url:
        raise ValueError('僅允許支援站台的 HTTPS 清單網址')
    if any(ord(c) < 32 or ord(c) == 127 for c in url):
        raise ValueError('網址不得包含控制字元')
    parts = urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        raise ValueError('僅允許支援站台的 HTTPS 清單網址') from None
    from uav_downloader.sites import LEGACY_URL_ONLY_SITE_CLASSES
    if (parts.scheme != 'https' or (parts.netloc not in allowed_hosts() and not any(re.fullmatch(c.website_pattern, url) for c in LEGACY_URL_ONLY_SITE_CLASSES))
            or parts.username is not None or parts.password is not None
            or port is not None):
        raise ValueError('僅允許支援站台的 HTTPS 清單網址')
    return url


def _url_equivalent(a, b):
    """True when two URLs match ignoring trailing slash and percent-encoding."""
    def normalize(u):
        p = urlsplit(u)
        path = unquote(p.path)
        if not path.endswith('/'):
            path += '/'
        return (p.scheme, p.netloc, path, p.query, p.fragment)
    return normalize(a) == normalize(b)


def available():
    """True when isolated Chrome listing is supported on this host."""
    if sys.platform != 'linux' or os.geteuid() == 0:
        return False
    for cmd in ('google-chrome', 'Xvfb', 'xvfb-run', 'xauth', 'xdotool', 'xclip'):
        if not shutil.which(cmd):
            return False
    return config.get_proxy_mode() == 'direct'


def read_listing(url):
    """Return the rendered public listing HTML for *url* as a response."""
    validate_url(url)

    with tempfile.TemporaryDirectory(prefix='uav-chrome-') as profile_dir:
        env = os.environ.copy()
        env.pop('WAYLAND_DISPLAY', None)
        env.pop('DBUS_SESSION_BUS_ADDRESS', None)

        # Run the child process inside xvfb-run which manages its own Xvfb.
        proc = subprocess.Popen(
            ['xvfb-run', '-a', sys.executable, '-c',
             'import sys; from uav_downloader.core.chrome import _run; sys.stdout.buffer.write(_run(sys.argv[1], sys.argv[2]))',
             profile_dir, url],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            start_new_session=True, env=env)

        try:
            stdout, _ = proc.communicate(timeout=_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.communicate()
            raise RuntimeError('Chrome 清單讀取逾時')

        if proc.returncode != 0:
            raise RuntimeError(
                f'Chrome 清單讀取失敗（結束代碼 {proc.returncode}）')
        response = requests.Response()
        response.status_code = 200
        response.url = url
        response.encoding = 'utf-8'
        response._content = stdout
        response.headers['Content-Type'] = 'text/html; charset=utf-8'
        return response


def _run(profile_dir, url):
    """Child entry point executed inside the private Xvfb display."""
    chrome = shutil.which('google-chrome')
    if not chrome:
        raise RuntimeError('找不到 google-chrome')

    proc = subprocess.Popen(
        [chrome, '--ozone-platform=x11', f'--user-data-dir={profile_dir}',
         '--no-first-run', '--no-default-browser-check', url],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _xdotool(*args):
        subprocess.run(['xdotool'] + list(args), check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _copy_selection():
        # Select all page content and copy as HTML to clipboard.
        _xdotool('key', 'ctrl+a', 'ctrl+c')
        time.sleep(0.5)
        return subprocess.run(['xclip', '-selection', 'clipboard'] + ([] if source else ['-t', 'text/html']) + ['-o'], capture_output=True, check=True).stdout

    try:
        from uav_downloader.sites import validate_url as detail_site
        source = bool(detail_site(url))
        parts = urlsplit(url)
        catalog = bool(re.fullmatch(r'/zh/tag(?:/page/\d+)?/?', parts.path))
        fast = (parts.netloc == 'supjav.com' and not source
                and (catalog or (parts.query.startswith('s=') and re.fullmatch(r'/(?:page/\d+/)?', parts.path))
                     or parts.path.startswith('/tag/')))

        deadline = time.monotonic() + 9
        time.sleep(1 if fast else 8)

        while True:
            try:
                # Focus the Chrome window by class (no window manager available).
                _xdotool('search', '--onlyvisible', '--class', 'google-chrome',
                         'windowfocus')
                time.sleep(0.2 if fast else 0.5)
                if source:
                    _xdotool('key', 'ctrl+u')
                    time.sleep(3)
                html = _copy_selection()
            except subprocess.CalledProcessError:
                if not fast or time.monotonic() >= deadline:
                    raise
                time.sleep(0.4)
                continue

            if not fast or time.monotonic() >= deadline:
                break
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(html, 'html.parser')
            selector = 'a[href*="/tag/"]' if catalog else 'div.posts'
            if soup.select_one('.pagination') and soup.select_one(selector):
                break
            time.sleep(0.4)

        # Now read the address bar URL to verify we are on the right page.
        _xdotool('key', 'ctrl+l', 'ctrl+c')
        time.sleep(0.5)

        url_clip = subprocess.run(['xclip', '-selection', 'clipboard', '-o'],
                                  capture_output=True, check=True).stdout.decode().strip()

        if not _url_equivalent(url_clip, ('view-source:' if source else '') + url):
            raise RuntimeError('Chrome 未停留在要求的頁面')

        return html
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
