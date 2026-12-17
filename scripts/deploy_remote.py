"""Deploy using this computer's Git-ignored SSH target configuration."""
import ipaddress
import argparse
import base64
import json
from pathlib import Path, PurePosixPath
import re
import shlex
import subprocess
import tempfile
import urllib.parse

from deploy_artifact import load_ci_image
from deploy_web import CLIENT_HTTPS_CHECK, probe_https

ROOT = Path(__file__).resolve().parents[1]
SPEACHES_IMAGE = 'ghcr.io/speaches-ai/speaches@sha256:21e3df06d842fb7802ab470dd77c25f0e8c0d22950e8d8c6ae886e851af53ef8'


def load_config(path=None):
    if path is None:
        path = ROOT / '.deploy.local.json'
        if not path.exists():
            first = subprocess.check_output(
                ['git', 'worktree', 'list', '--porcelain', '-z'], cwd=ROOT, text=True).split('\0', 1)[0]
            path = Path(first.removeprefix('worktree ')) / '.deploy.local.json'
    config = json.loads(path.read_text())
    if ipaddress.ip_address(config['host']).version != 4:
        raise ValueError('Deployment requires an IPv4 address')
    if not re.fullmatch(r'[a-z_][a-z0-9_-]*', config['user']):
        raise ValueError('Invalid SSH user')
    folder = PurePosixPath(config['remote_dir'])
    if not folder.is_absolute() or str(folder) == '/' or '..' in folder.parts or not re.fullmatch(r'[A-Za-z0-9_./-]+', config['remote_dir']):
        raise ValueError('Invalid remote directory')
    if type(config['port']) is not int or not 1024 <= config['port'] <= 65535:
        raise ValueError('Invalid service port')
    if 'https_origin' in config or 'https_proxy_port' in config:
        origin = config.get('https_origin')
        proxy_port = config.get('https_proxy_port')
        if (not isinstance(origin, str)
                or not re.fullmatch(r'https://[a-z0-9.-]+(?::[0-9]{1,5})?', origin)
                or not urllib.parse.urlsplit(origin).hostname
                or urllib.parse.urlsplit(origin).port == 0):
            raise ValueError('Invalid HTTPS origin')
        if type(proxy_port) is not int or not 1024 <= proxy_port <= 65535 or proxy_port == config['port']:
            raise ValueError('Invalid loopback HTTPS proxy port')
    if 'staging_host_dir' in config:
        staging = config['staging_host_dir']
        if not isinstance(staging, str) or not staging.startswith('/') or staging == '/' or '..' in PurePosixPath(staging).parts or not re.fullmatch(r'[A-Za-z0-9_./-]+', staging):
            raise ValueError('Invalid staging host directory')
    return config


STORAGE_PROBE = r'''
import errno, os, sys
from uav_downloader.core import config
from uav_downloader.core.storage import probe_destination
from uav_downloader.daemon import nas
stage = 'Storage settings'
checks = {'staging': 'skipped', 'nas': 'skipped', 'destination': 'skipped', 'nas_batch': 'skipped', 'nas_mp4': 'skipped'}
try:
    prefs = config._load_prefs()
    staging = prefs.get('staging_dir', '').strip()
    if staging:
        stage = 'Staging write/cleanup'
        probe_destination(staging, sample_bytes=4096)
        checks['staging'] = 'passed'
        print(stage + ': OK', flush=True)
    else:
        print('Staging: SKIPPED (disabled)', flush=True)
    stage = 'NAS settings'
    settings = nas.load_settings()
    if not settings['enabled']:
        print('NAS: SKIPPED (disabled)', flush=True)
        stage = 'Destination write/cleanup'
        probe_destination(prefs.get('download_dir') or os.environ.get('DOWNLOAD_DIR') or os.path.abspath('download'))
    elif settings['mode'] == 'direct':
        stage = 'NAS mount'
        destination = nas.direct_destination(settings)
        print(stage + ': OK', flush=True)
        stage = 'NAS destination write/cleanup'
        probe_destination(destination)
    else:
        settings = nas.load_settings(secret=True)
        stage = 'NAS connection'
        with nas._connection(settings, create_directory=False) as (smb, root, options):
            smb.stat(root, **options)
        print(stage + ': OK', flush=True)
        stage = 'NAS destination write/cleanup'
        destination = nas.smb_destination()
        with nas.open_smb_storage(settings, destination):
            probe_destination(destination)
    checks['nas' if settings['enabled'] else 'destination'] = 'passed'
    print(stage + ': OK', flush=True)
    if settings['enabled'] and settings['mode'] == 'smb':
        stage = 'NAS concurrent batch write/read/cleanup'
        from uav_downloader.daemon.storage_smoke import check_batch_smb
        if not check_batch_smb(settings):
            raise RuntimeError('SMB batch check did not run')
        checks['nas_batch'] = 'passed'
        print(stage + ': OK', flush=True)
        stage = 'NAS MP4 Unicode remux/faststart/seek/cleanup'
        from uav_downloader.daemon.storage_smoke import check_mp4_smb
        if not check_mp4_smb(settings):
            raise RuntimeError('SMB MP4 check did not run')
        checks['nas_mp4'] = 'passed'
        print(stage + ': OK', flush=True)
    if settings['enabled'] and settings['mode'] == 'upload':
        stage = 'Destination write/cleanup'
        probe_destination(prefs.get('download_dir') or os.environ.get('DOWNLOAD_DIR') or os.path.abspath('download'))
        checks['destination'] = 'passed'
        print(stage + ': OK', flush=True)
    import json
    print('STORAGE_RESULT: ' + json.dumps(checks, sort_keys=True), flush=True)
except Exception as exc:
    reason = {errno.EROFS: 'read-only filesystem', errno.EACCES: 'permission denied',
              errno.EPERM: 'operation not permitted', errno.ENOSPC: 'no space left',
              errno.ENOENT: 'directory missing'}.get(getattr(exc, 'errno', None), 'check configuration, connection and storage permissions')
    print(stage + ': FAILED (' + reason + ')', flush=True)
    sys.exit(1)
'''

REMOTE_WEB = (ROOT / 'scripts/deploy_web.py').read_text()

REMOTE_INSTALL = r'''
import base64, json, os, pathlib, re, secrets, subprocess, sys, tempfile, time, urllib.request
root, image, host, port, bundle = sys.argv[1:6]
assets = json.loads(sys.argv[8]) if len(sys.argv) > 8 else {}
install_firecrawl = len(sys.argv) < 7 or sys.argv[6] == '1'
staging_dir = sys.argv[7] if len(sys.argv) > 7 else ''
root = pathlib.Path(root)
name = 'uav-downloader'
if https:
    host = '127.0.0.1'
recycle_envs = []
for content in read_recycle_env(root, required=bool(https)).values():
    env_file = tempfile.TemporaryFile()
    env_file.write(content)
    env_file.flush()
    env_file.seek(0)
    recycle_envs.append(env_file)
def docker(*args, **kwargs):
    return subprocess.run(['docker', *args], check=True, **kwargs)
mount_args = []
if staging_dir:
    if not pathlib.Path(staging_dir).is_dir():
        raise ValueError('Staging host directory does not exist')
    mount_args = ['--mount', f'type=bind,source={staging_dir},target={staging_dir}']
for folder in ('config', 'downloads', 'appdata'):
    (root / folder).mkdir(parents=True, exist_ok=True, mode=0o700)
stack = root / 'firecrawl'
if bundle:
    stack.mkdir(parents=True, exist_ok=True, mode=0o700)
    for filename, content in json.loads(base64.b64decode(bundle)).items():
        if filename != 'docker-compose.yml':
            raise ValueError('Invalid bundled compose file')
        (stack / filename).write_text(content)
    env_file = stack / '.env'
    if not env_file.exists():
        with open(env_file, 'x', opener=lambda path, flags: __import__('os').open(path, flags, 0o600)) as output:
            output.write('FIRECRAWL_POSTGRES_PASSWORD=' + secrets.token_urlsafe(40) + '\n')
    docker('compose', '-p', 'uav-firecrawl', '--env-file', str(env_file),
           '-f', str(stack / 'docker-compose.yml'),
           'up', '-d', '--no-build', '--wait', '--wait-timeout', '180',
           'uav-speaches', *(['uav-firecrawl-api'] if install_firecrawl else []))
    for obsolete in ('docker-compose.web.yml', 'docker-compose.firecrawl.yml'):
        (stack / obsolete).unlink(missing_ok=True)
network_args = []
if (stack / '.env').exists() and subprocess.run(
        ['docker', 'network', 'inspect', 'uav-firecrawl'], stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL).returncode == 0:
    network_args = ['--network', 'uav-firecrawl', '-e', 'UAV_FIRECRAWL_URL=http://uav-firecrawl-api:3002']
existing = subprocess.check_output(['docker', 'ps', '-a', '--format', '{{.Names}}'], text=True).splitlines()
if name + '-previous' in existing:
    docker('rm', name + '-previous')
old = name in existing
renamed = False
replacement_attempted = False
try:
    if old:
        docker('stop', name)
        docker('rename', name, name + '-previous')
        renamed = True
    replacement_attempted = True
    with tempfile.NamedTemporaryFile(mode='w') as profile:
        profile.write(CHROME_PROFILE_CONTENT)
        profile.flush()
        docker('run', '-d', '--name', name, '--restart', 'unless-stopped',
               '--init', '--security-opt', 'seccomp=' + profile.name,
               '-p', f'{host}:{port}:8080', '-e', 'TZ=Asia/Taipei',
               '-e', 'APPDATA=/appdata',
               '-v', f'{root}/config:/config', '-v', f'{root}/downloads:/downloads',
               '-v', f'{root}/appdata:/appdata', *mount_args, *network_args,
               *[arg for file in recycle_envs for arg in ('--env-file', f'/proc/self/fd/{file.fileno()}')], image,
               **({'pass_fds': tuple(file.fileno() for file in recycle_envs)} if recycle_envs else {}))
    for file in recycle_envs:
        file.close()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(60):
        try:
            with opener.open(f'http://{host}:{port}/api/status', timeout=2) as response:
                if json.load(response).get('status') == 'ok':
                    break
        except Exception:
            pass
        time.sleep(1)
    else:
        raise RuntimeError('New deployment failed health check')
    if https:
        probe_https('http://127.0.0.1:' + str(https['https_proxy_port']), https['https_origin'])
        print('Trusted HTTPS proxy and NAS login validation: OK', flush=True)
    if assets:
        import hashlib
        info = json.loads(subprocess.check_output(['docker', 'inspect', name], text=True))[0]
        if (not info['State']['Running'] or info['Config']['Image'] != image
                or (len(sys.argv) > 10 and info['Image'] != sys.argv[10])):
            raise RuntimeError('Deployed revision mismatch')
        for path, digest in assets.items():
            with opener.open(f'http://{host}:{port}' + path, timeout=20) as response:
                if hashlib.sha256(response.read()).hexdigest() != digest:
                    raise RuntimeError('Deployed frontend asset mismatch')
        print('Deployed revision and frontend assets: OK', flush=True)
    print('Service startup: OK', flush=True)
    try:
        storage_run = docker('exec', name, 'sh', '-c',
           'if [ "$PUID" -ne 0 ]; then exec gosu "$PUID:$PGID" python -c "$1"; else exec python -c "$1"; fi',
               'storage-probe', STORAGE_PROBE, stdout=subprocess.PIPE, text=True)
    except subprocess.CalledProcessError as exc:
        print(exc.stdout or '', end='', flush=True)
        raise
    storage_output = getattr(storage_run, 'stdout', '') or ''
    print(storage_output, end='', flush=True)
    storage_lines = [line.removeprefix('STORAGE_RESULT: ') for line in storage_output.splitlines() if line.startswith('STORAGE_RESULT: ')]
    try:
        storage_result = json.loads(storage_lines[-1]) if storage_lines else None
    except ValueError:
        storage_result = None
    if https:
        import select
        print(CLIENT_HTTPS_CHECK, flush=True)
        if not select.select([sys.stdin], [], [], 35)[0] or sys.stdin.readline().strip() != 'pass':
            raise RuntimeError('Client HTTPS verification failed; restoring previous deployment')
except Exception:
    if replacement_attempted:
        subprocess.run(['docker', 'rm', '-f', name])
    if renamed:
        docker('rename', name + '-previous', name)
    if old:
        docker('start', name)
    raise
print('Deployed and healthy')
if bundle and install_firecrawl:
    smoke = subprocess.run(['docker', 'exec', name, 'python', '-c',
        "from uav_downloader.core.firecrawl import scrape; scrape('https://example.com/')"])
    print('Private Firecrawl functional scrape: ' + ('OK; test each target site in settings' if smoke.returncode == 0 else 'FAILED; keep disabled and inspect the stack'))
'''
# Chrome sandbox seccomp profile derived from Moby default profile (commit 8c7b0d245fcc96dcb12ded02e1c2a976933cda90) with clone/unshare allowance. The 0x0e020000 mask preserves mount, cgroup, IPC, and UTS namespace restrictions.
REMOTE_INSTALL = REMOTE_INSTALL.replace('CHROME_PROFILE_CONTENT', repr((ROOT / 'scripts/chrome-seccomp.json').read_text()))
REMOTE_INSTALL = REMOTE_INSTALL.replace('STORAGE_PROBE, stdout=', repr(STORAGE_PROBE) + ', stdout=')
QUEUE_SOURCE = (ROOT / 'scripts/deploy_queue.py').read_text()
REMOTE_INSTALL = QUEUE_SOURCE + REMOTE_WEB + """
import sys, subprocess
https = json.loads(sys.argv[13]) if len(sys.argv) > 13 else {}
queue = DeploymentQueue(sys.argv[1], 'http://' + sys.argv[3] + ':' + sys.argv[4])
queue.lock()
if queue.path.exists():
    raise RuntimeError('Queue recovery required: run --recover-queue before deploying')
existing = subprocess.check_output(['docker', 'ps', '-a', '--format', '{{.Names}}'], text=True).splitlines()
if len(sys.argv) > 9:
    expected = sys.argv[9]
    current = (subprocess.check_output(['docker', 'inspect', 'uav-downloader', '--format', '{{.Config.Image}}'], text=True).strip()
               if 'uav-downloader' in existing else '-')
    if current != expected:
        raise RuntimeError('Running deployment changed after revision check; retry deployment')
if len(sys.argv) > 14:
    ancestors = set(ANCESTORS_SOURCE)
    candidate = sys.argv[2]
    if ancestors:
        exec(CLEANUP_SOURCE)
    remaining = int(sys.argv[14])
    process = subprocess.Popen(['docker', 'load'], stdin=subprocess.PIPE, stdout=sys.stderr)
    try:
        while remaining:
            chunk = sys.stdin.buffer.read(min(1024 * 1024, remaining))
            if not chunk:
                raise RuntimeError('CI image archive stream ended early')
            process.stdin.write(chunk)
            remaining -= len(chunk)
    finally:
        try:
            process.stdin.close()
        finally:
            status = process.wait()
    if status:
        raise RuntimeError('Docker image load failed; service remains unchanged')
if len(sys.argv) > 10:
    loaded = subprocess.check_output(['docker', 'image', 'inspect', sys.argv[2], '--format', '{{.Id}}'], text=True).strip()
    if loaded != sys.argv[10]:
        raise RuntimeError('Loaded CI image ID mismatch; service remains unchanged')
try:
    if https:
        read_recycle_env(sys.argv[1], required=True)
    if 'uav-downloader' in existing:
        queue.url = current_web_url(sys.argv[3], sys.argv[4], https)
        queue.pause()
    exec(INSTALL_SOURCE)
    if https:
        queue.url = 'http://127.0.0.1:' + port
finally:
    queue_result = queue.resume()
if len(sys.argv) > 11:
    try:
        if storage_result is None:
            raise ValueError('storage probe result missing')
        receipt = {'revision': sys.argv[2].split(':', 1)[-1], 'ci': {'run_id': sys.argv[11], 'url': sys.argv[12] or None},
                   'health': 'passed', 'revision_and_assets': 'passed' if assets else 'skipped',
                   'storage': storage_result, 'queue': queue_result or {'identity_verified': False, 'status': 'skipped', 'recovery_pending': False}}
        print('Deployment receipt: ' + json.dumps(receipt, sort_keys=True, separators=(',', ':')), flush=True)
    except Exception as exc:
        print('Deployment receipt unavailable: ' + type(exc).__name__, flush=True)
""".replace('INSTALL_SOURCE', repr(REMOTE_INSTALL))


REMOTE_IMAGE_CLEANUP = r'''
try:
    containers = subprocess.check_output(['docker', 'ps', '-aq', '--no-trunc'], text=True).splitlines()
    used = set()
    if containers:
        for container in json.loads(subprocess.check_output(['docker', 'inspect', *containers], text=True)):
            used.update((container['Image'], container['Config']['Image']))
    lines = subprocess.check_output(['docker', 'image', 'ls', '--no-trunc', '--format', '{{json .}}'], text=True).splitlines()
    images = [json.loads(line) for line in lines]
    protected = {candidate, current} | used
    protected_ids = used | {item['ID'] for item in images
                            if item['Repository'] + ':' + item['Tag'] in protected}
    removed = failed = 0
    for item in images:
        tag = item['Repository'] + ':' + item['Tag']
        match = re.fullmatch(r'uav-downloader:([0-9a-f]{40})', tag)
        if match and match.group(1) in ancestors and tag not in protected and item['ID'] not in protected_ids:
            if subprocess.run(['docker', 'image', 'rm', '--no-prune', tag], stdout=subprocess.DEVNULL, check=False).returncode:
                failed += 1
            else:
                removed += 1
    print(f'Old image cleanup: {removed} tags removed, {failed} failed', flush=True)
except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
    print('Old image cleanup skipped: ' + type(exc).__name__, flush=True)
'''


def image_ancestors(deployed_image):
    if deployed_image == '-':
        return []
    try:
        revisions = subprocess.check_output(['git', 'rev-list', deployed_image.split(':', 1)[1]], cwd=ROOT, text=True).splitlines()
    except (OSError, subprocess.SubprocessError):
        print('Old image cleanup skipped: Git history unavailable', flush=True)
        return []
    return [revision for revision in revisions[1:] if re.fullmatch(r'[0-9a-f]{40}', revision)]


def check_ci(commit, run_id=None):
    if run_id is None:
        runs = json.loads(subprocess.check_output(['gh', 'run', 'list', '--workflow', 'web-check.yml',
            '--commit', commit, '--limit', '20', '--json', 'databaseId,event,status,conclusion'], cwd=ROOT, text=True))
        runs = [run for run in runs if run.get('event') in ('push', 'workflow_dispatch')
                and run.get('status') == 'completed' and run.get('conclusion') == 'success']
        if not runs:
            raise RuntimeError('No successful exact-head deployment CI; dispatch web-check.yml for this branch')
        run_id = str(runs[0]['databaseId'])
    if not str(run_id).isdecimal():
        raise ValueError('Invalid CI run ID')
    run = json.loads(subprocess.check_output(['gh', 'api', 'repos/{owner}/{repo}/actions/runs/' + str(run_id)], cwd=ROOT, text=True))
    if (run.get('head_sha') != commit or run.get('status') != 'completed'
            or run.get('conclusion') != 'success' or run.get('path') != '.github/workflows/web-check.yml'):
        raise RuntimeError('Deployment requires successful same-HEAD web-check.yml CI')
    jobs = json.loads(subprocess.check_output(['gh', 'api', 'repos/{owner}/{repo}/actions/runs/' + str(run_id) + '/jobs?per_page=100'], cwd=ROOT, text=True))
    if not any(job.get('name') == 'Web / UI compatibility' and job.get('conclusion') == 'success'
               and any(step.get('name') == '驗證部署提交' and step.get('conclusion') == 'success'
                       for step in job.get('steps', [])) for job in jobs.get('jobs', [])):
        raise RuntimeError('CI lacks successful checked-out deployment revision proof')
    print('Exact-revision GitHub CI: OK', flush=True)
    return str(run_id)


REMOTE_PREFLIGHT = REMOTE_WEB + r'''
import collections, json, os, pathlib, subprocess, sys, urllib.request
root, host, port, planned = sys.argv[1:5]
https = json.loads(sys.argv[5]) if len(sys.argv) > 5 else {}
journal = pathlib.Path(root) / '.deployment-queue.json'
result = {'image': '-', 'journal': journal.exists(), 'recovery_pending': None,
          'configured_staging': None, 'planned_staging': planned or None, 'source': 'disabled',
          'mount': 'first deployment', 'available_bytes': None, 'queue': None}
if result['journal']:
    try:
        result['recovery_pending'] = len(json.loads(journal.read_text())['resume_ids'])
    except Exception:
        result['recovery_pending'] = 'unreadable'
try:
    prefs = json.loads((pathlib.Path(root) / 'config' / 'ui_prefs.json').read_text())
    result['configured_staging'] = prefs.get('staging_dir') or None
except FileNotFoundError:
    pass
except Exception:
    result['configured_staging'] = 'unreadable'
names = subprocess.check_output(['docker', 'ps', '-a', '--format', '{{.Names}}'], text=True).splitlines()
source = planned or result['configured_staging']
result['mounted_source'] = None
if 'uav-downloader' in names:
    info = json.loads(subprocess.check_output(['docker', 'inspect', 'uav-downloader'], text=True))[0]
    result['image'] = info['Config']['Image']
    staging = result['configured_staging']
    if not staging:
        result['mount'] = 'disabled' if not planned else 'planned change'
    elif staging == 'unreadable':
        result['mount'] = 'unknown (settings unreadable)'
    else:
        matches = []
        for mount in info.get('Mounts', []):
            try:
                relative = pathlib.PurePosixPath(staging).relative_to(mount['Destination'])
                matches.append((len(pathlib.PurePosixPath(mount['Destination']).parts), mount, relative))
            except (KeyError, ValueError):
                continue
        if matches:
            _, mount, relative = max(matches, key=lambda item: item[0])
            result['mounted_source'] = str(pathlib.PurePosixPath(mount['Source']) / relative)
            result['mount'] = 'mounted' if mount.get('RW', False) else 'mounted read-only'
            if not planned:
                source = result['mounted_source']
        else:
            result['mount'] = 'missing current mount'
        if planned and (planned != staging or result['mounted_source'] != planned):
            result['mount'] += '; planned change'
    try:
        current_host = deployed_web_host(info, host, port) if https else host
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open('http://' + current_host + ':' + port + '/api/download/tasks', timeout=8) as response:
            tasks = json.load(response)['tasks']
        known = {'pending', 'preparing', 'downloading', 'completed', 'skipped', 'cancelled', 'failed', 'paused', 'merging', 'uploading', 'publishing', 'subtitles', 'pausing', 'cancelling'}
        counts = collections.Counter(t.get('status') if t.get('status') in known else 'unknown' for t in tasks)
        result['queue'] = dict(sorted(counts.items()))
    except Exception:
        result['queue'] = 'unavailable'
if source and source != 'unreadable':
    try:
        if pathlib.Path(source).is_dir():
            result['source'] = 'present'
            volume_stat = os.statvfs(source)
            result['available_bytes'] = volume_stat.f_bavail * volume_stat.f_frsize
        else:
            result['source'] = 'missing'
    except OSError:
        result['source'] = 'unavailable'
if https:
    try:
        read_recycle_env(root, required=True)
        if result['image'] != '-':
            probe_https('http://127.0.0.1:' + str(https['https_proxy_port']), https['https_origin'])
        result['https'] = 'passed' if result['image'] != '-' else 'configuration verified'
    except (OSError, ValueError, RuntimeError):
        result['https'] = 'unavailable'
print(json.dumps(result))
'''


def remote_preflight(ssh, config):
    args = [config['remote_dir'], config['host'], str(config['port']), config.get('staging_host_dir', '')]
    if 'https_origin' in config:
        args.append(json.dumps({key: config[key] for key in ('https_origin', 'https_proxy_port')}))
    try:
        output = subprocess.check_output([*ssh, 'python3 - ' + ' '.join(map(shlex.quote, args))],
                                         input=REMOTE_PREFLIGHT, text=True, stderr=subprocess.DEVNULL)
        result = json.loads(output)
    except (subprocess.SubprocessError, ValueError):
        raise RuntimeError('Remote preflight unavailable; check SSH and Docker') from None
    image = result['image']
    if image != '-' and not re.fullmatch(r'uav-downloader:[0-9a-f]{40}', image):
        result['image'] = 'unknown'
    print('Deployment preflight: ' + json.dumps(result, ensure_ascii=False, sort_keys=True), flush=True)
    if 'https_origin' in config:
        if result['https'] == 'unavailable' or result['queue'] == 'unavailable':
            raise RuntimeError('Check private HTTPS settings, reverse proxy and Web port binding before deploying')
        if image != '-':
            probe_https(config['https_origin'], config['https_origin'])
            print('Client HTTPS and NAS login validation: OK', flush=True)
    return image


def install_remote(ssh, args, origin, archive=None, ancestors=()):
    source = REMOTE_INSTALL.replace('CLEANUP_SOURCE', repr(REMOTE_IMAGE_CLEANUP)).replace('ANCESTORS_SOURCE', repr(list(ancestors))).encode()
    bootstrap = f'import sys; exec(sys.stdin.buffer.read({len(source)}))'
    remaining = archive.stat().st_size if archive is not None else 0
    if archive is not None:
        args = [*args, str(remaining)]
    command = 'python3 -c ' + shlex.quote(bootstrap) + ' ' + shlex.join(args)
    verified = False
    client_error = None
    with subprocess.Popen([*ssh, command], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
        process.stdin.write(source)
        process.stdin.flush()
        if archive is not None:
            with archive.open('rb') as image_file:
                while remaining:
                    chunk = image_file.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise RuntimeError('CI image archive changed during upload')
                    process.stdin.write(chunk)
                    remaining -= len(chunk)
            process.stdin.flush()
        for raw in process.stdout:
            line = raw.decode(errors='replace').rstrip('\n')
            if line != CLIENT_HTTPS_CHECK:
                print(line, flush=True)
                continue
            try:
                probe_https(origin, origin)
                verified = True
                process.stdin.write(b'pass\n')
                process.stdin.flush()
                print('Client HTTPS and NAS login validation: OK', flush=True)
            except (OSError, ValueError, RuntimeError) as error:
                client_error = error
            finally:
                process.stdin.close()
        if client_error:
            raise RuntimeError('Client HTTPS and NAS login validation failed') from client_error
        if process.wait() or (origin and not verified):
            raise RuntimeError('Remote deployment did not complete')


def repository_preflight(image):
    result = {'deployed': None, 'origin_master': None, 'local_head': None,
              'deployed_on_master': None, 'deployed_on_head': None, 'master_on_head': None, 'open_prs': 'not_needed'}
    try:
        result['local_head'] = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
        subprocess.run(['git', 'fetch', '--no-tags', 'origin', 'master'], cwd=ROOT, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        result['origin_master'] = subprocess.check_output(['git', 'rev-parse', 'FETCH_HEAD'], cwd=ROOT, text=True).strip()
    except (OSError, subprocess.SubprocessError):
        result['open_prs'] = 'unavailable'
        return result
    def contains(ancestor, descendant):
        check = subprocess.run(['git', 'merge-base', '--is-ancestor', ancestor, descendant], cwd=ROOT,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True if check.returncode == 0 else False if check.returncode == 1 else None
    result['master_on_head'] = contains(result['origin_master'], result['local_head'])
    match = re.fullmatch(r'uav-downloader:([0-9a-f]{40})', image or '')
    if not match:
        result['open_prs'] = 'unavailable' if image != '-' else 'not_needed'
        return result
    revision = match.group(1)
    result['deployed'] = revision
    result['deployed_on_master'] = contains(revision, result['origin_master'])
    result['deployed_on_head'] = contains(revision, result['local_head'])
    if result['deployed_on_master'] is True:
        return result
    try:
        prs = json.loads(subprocess.check_output(['gh', 'pr', 'list', '--state', 'open', '--limit', '1000',
            '--json', 'number,headRefName,baseRefName,headRefOid'], cwd=ROOT, text=True))
        relevant = []
        for pr in prs:
            head = pr['headRefOid']
            forward = contains(revision, head)
            backward = contains(head, revision)
            on_master = contains(head, result['origin_master'])
            if forward is None or backward is None:
                try:
                    comparison = json.loads(subprocess.check_output(['gh', 'api',
                        'repos/{owner}/{repo}/compare/' + revision + '...' + head], cwd=ROOT, text=True,
                        stderr=subprocess.DEVNULL))
                    status = comparison.get('status')
                    if status in ('ahead', 'identical', 'behind', 'diverged'):
                        forward = status in ('ahead', 'identical')
                        backward = status in ('behind', 'identical')
                except (OSError, subprocess.SubprocessError, ValueError):
                    pass
            if forward is True or (backward is True and on_master is not True) or forward is None or backward is None:
                relevant.append({'number': pr['number'], 'head': pr['headRefName'], 'base': pr['baseRefName'],
                                 'head_sha': head, 'contains_deployed': forward,
                                 'ancestor_of_deployed': backward, 'on_master': on_master})
        for pr in relevant:
            pr['ancestor_prs'] = [other['number'] for other in relevant
                                  if other is not pr and other['head_sha'] != pr['head_sha']
                                  and contains(other['head_sha'], pr['head_sha']) is True]
            pr['ancestry_complete'] = all(contains(other['head_sha'], pr['head_sha']) is not None
                                          for other in relevant if other is not pr)
        result['open_prs'] = relevant
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        result['open_prs'] = 'unavailable'
    return result


def check_deployment_revision(image, commit, *, allow_rollback=False):
    if image == '-':
        return
    match = re.fullmatch(r'uav-downloader:([0-9a-f]{40})', image)
    if not match:
        raise RuntimeError('Running deployment revision is unknown; inspect it before deploying')
    revision = match.group(1)
    known = subprocess.run(['git', 'cat-file', '-e', revision + '^{commit}'], cwd=ROOT,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    if not known:
        raise RuntimeError('Running deployment revision is unknown locally; fetch it before deploying')
    ancestor = subprocess.run(['git', 'merge-base', '--is-ancestor', revision, commit], cwd=ROOT).returncode == 0
    if not ancestor and not allow_rollback:
        raise RuntimeError('Running deployment is not an ancestor of the candidate; use --allow-rollback only for an intentional rollback')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--update-services', action='store_true', help='Explicitly update Speaches and the private Firecrawl stack')
    parser.add_argument('--with-firecrawl', action='store_true', dest='update_services', help='Alias for --update-services')
    parser.add_argument('--without-firecrawl', action='store_false', dest='with_firecrawl', default=True, help='Explicitly update Speaches without installing Firecrawl')
    parser.add_argument('--ci-run', help='Successful web-check.yml run ID (default: newest run for HEAD)')
    parser.add_argument('--artifact-zip', type=Path, help='Reuse the downloaded GitHub Actions artifact ZIP')
    parser.add_argument('--preflight', action='store_true', help='Observe remote deployment without changing it')
    parser.add_argument('--recover-queue', action='store_true', help='Resume only deployment-paused tasks from the remote journal')
    parser.add_argument('--allow-rollback', action='store_true', help='Allow an intentional deployment that does not contain the running revision')
    options = parser.parse_args()
    if options.preflight and options.recover_queue:
        parser.error('--preflight cannot be combined with --recover-queue')
    if options.artifact_zip and (options.preflight or options.recover_queue):
        parser.error('--artifact-zip requires a deployment')
    config = load_config()
    if options.preflight:
        ssh = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', config['user'] + '@' + config['host']]
        image = remote_preflight(ssh, config)
        print('Repository preflight: ' + json.dumps(repository_preflight(image), sort_keys=True), flush=True)
        return
    if options.recover_queue:
        ssh = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', config['user'] + '@' + config['host']]
        code = QUEUE_SOURCE + REMOTE_WEB + f'''
queue = DeploymentQueue({config['remote_dir']!r}, '')
queue.lock()
queue.restore_service()
if queue.path.exists():
    queue.url = current_web_url({config['host']!r}, {str(config['port'])!r}, {'https_origin' in config})
    queue.resume()
'''
        subprocess.run([*ssh, 'python3 -'], input=code, text=True, check=True)
        print('Deployment queue recovery: OK', flush=True)
        return
    if subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT, text=True).strip():
        raise RuntimeError('Commit source changes before deploying; local target settings remain ignored')
    target = config['user'] + '@' + config['host']
    ssh = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', target]
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    deployed_image = remote_preflight(ssh, config)
    check_deployment_revision(deployed_image, commit, allow_rollback=options.allow_rollback)
    run_id = check_ci(commit, options.ci_run)
    with tempfile.TemporaryDirectory(prefix='uav-deploy-') as temporary:
        if options.artifact_zip:
            artifact = load_ci_image(commit, run_id, Path(temporary) / 'artifact', artifact_zip=options.artifact_zip)
        else:
            artifact = load_ci_image(commit, run_id, Path(temporary) / 'artifact')
        image = artifact['image']
        if deployed_image != '-':
            subprocess.run(['git', 'fetch', 'origin', 'master'], cwd=ROOT, check=True)
            if subprocess.run(['git', 'merge-base', '--is-ancestor', deployed_image.split(':', 1)[1], 'FETCH_HEAD'], cwd=ROOT).returncode:
                print('Warning: deployed revision is not included in origin/master; retain and merge its PR', flush=True)
        subprocess.run([*ssh, 'docker info >/dev/null'], check=True)
        ancestors = image_ancestors(deployed_image)
        bundle = ''
        if options.update_services or not options.with_firecrawl:
            bundle = base64.b64encode(json.dumps({
                'docker-compose.yml': (ROOT / 'docker-compose.yml').read_text(),
            }).encode()).decode()
            images = [SPEACHES_IMAGE]
            subprocess.run(['docker', 'pull', SPEACHES_IMAGE], check=True)
            if options.with_firecrawl:
                subprocess.run(['docker', 'buildx', 'version'], check=True)
                for component, folder in [('api', 'api'), ('browser', 'playwright-service-ts'), ('postgres', 'nuq-postgres')]:
                    builder = ['docker', 'buildx', 'build', '--load'] if component == 'api' else ['docker', 'build']
                    subprocess.run([*builder, '-t', f'uav-firecrawl-{component}:2.11.162',
                                    f'https://github.com/firecrawl/firecrawl.git#v2.11.162:apps/{folder}'], check=True)
                for dependency in ('redis:7.4-alpine', 'rabbitmq:3.13-management'):
                    subprocess.run(['docker', 'pull', dependency], check=True)
                images += ['uav-firecrawl-api:2.11.162', 'uav-firecrawl-browser:2.11.162',
                           'uav-firecrawl-postgres:2.11.162', 'redis:7.4-alpine', 'rabbitmq:3.13-management']
            dependencies = Path(temporary) / 'services.tar'
            subprocess.run(['docker', 'save', '-o', str(dependencies), *images], check=True)
            with dependencies.open('rb') as source:
                subprocess.run([*ssh, 'docker load'], stdin=source, check=True)
        args = [config['remote_dir'], image, config['host'], str(config['port']), bundle, '1' if options.with_firecrawl else '0']
        args.extend([config.get('staging_host_dir', ''), json.dumps(artifact['assets']), deployed_image, artifact['image_id'], run_id, 'https://github.com/CloudWorkTools/UAV-Downloader/actions/runs/' + run_id])
        https = {key: config[key] for key in ('https_origin', 'https_proxy_port')} if 'https_origin' in config else {}
        args.append(json.dumps(https))
        install_remote(ssh, args, config.get('https_origin'), artifact['archive'], ancestors)



if __name__ == '__main__':
    main()
