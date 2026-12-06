"""HTTPS and Docker port checks shared by the local and SSH deployment steps."""
import json
import os
import pathlib
import re
import stat
import subprocess
import urllib.error
import urllib.parse
import urllib.request

CLIENT_HTTPS_CHECK = 'Awaiting deployment client HTTPS verification'


def read_recycle_env(root, required):
    files = {}
    for filename, key, minimum in (('recycle-admin.env', 'UAV_RECYCLE_ADMIN_TOKEN', 1),
                                   ('recycle-proxy.env', 'UAV_RECYCLE_HTTPS_PROXY_KEY', 32),
                                   ('recycle-daemon.env', 'UAV_DAEMON_TOKEN', 32)):
        try:
            descriptor = os.open(pathlib.Path(root) / filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            if required and minimum == 32:
                raise ValueError('Missing private HTTPS configuration: ' + filename) from None
            continue
        with os.fdopen(descriptor, 'rb') as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise ValueError('Invalid recycle env file ownership or permissions')
            content = source.read(4097)
            pattern = re.escape(key.encode()) + rb'=[A-Za-z0-9_-]{' + str(minimum).encode() + rb',512}\n?'
            if not re.fullmatch(pattern, content):
                raise ValueError('Invalid recycle env file contents')
            files[filename] = content
    return files


def deployed_web_host(info, host, port):
    bindings = (info['HostConfig']['PortBindings'] or {}).get('8080/tcp') or []
    if (len(bindings) != 1 or bindings[0]['HostPort'] != port
            or bindings[0]['HostIp'] not in (host, '127.0.0.1')):
        raise RuntimeError('Unexpected deployed Web port binding')
    return bindings[0]['HostIp']


def current_web_url(host, port, private):
    if private:
        raw = subprocess.check_output(['docker', 'inspect', 'uav-downloader'], text=True)
        host = deployed_web_host(json.loads(raw)[0], host, port)
    return f'http://{host}:{port}'


def probe_https(base, origin):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    status_url = base + '/api/status'
    with opener.open(status_url, timeout=10) as response:
        if response.geturl() != status_url or json.load(response).get('status') != 'ok':
            raise RuntimeError('HTTPS proxy health check failed')
    login_url = base + '/api/duplicates/login'
    request = urllib.request.Request(login_url, data=b'{}', headers={
        'Content-Type': 'application/json', 'Host': urllib.parse.urlsplit(origin).netloc, 'Origin': origin})
    try:
        with opener.open(request, timeout=10):
            pass
    except urllib.error.HTTPError as error:
        with error:
            if (error.geturl() == login_url and error.code == 400
                    and json.load(error).get('error') == '請輸入 NAS 帳號及密碼'):
                return
    raise RuntimeError('Trusted proxy did not reach NAS login validation')
