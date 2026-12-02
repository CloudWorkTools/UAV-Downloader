"""Export and consume the exact application image verified by trusted CI."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = 'CloudWorkTools/UAV-Downloader'
EXPORT_STEP = '匯出並驗證部署映像'


def run(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout.strip()


def stream_digest(stream):
    checksum = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b''):
        checksum.update(chunk)
    return checksum.hexdigest()


def digest(path):
    with path.open('rb') as stream:
        return stream_digest(stream)


def validate(metadata, commit, run_id, attempt, directory):
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('Invalid deployment commit')
    expected = {'version': 1, 'commit': commit, 'run_id': str(run_id),
                'run_attempt': str(attempt), 'image': f'uav-downloader:{commit}'}
    if any(metadata.get(key) != value for key, value in expected.items()):
        raise ValueError('Deployment artifact provenance mismatch')
    if not re.fullmatch(r'sha256:[0-9a-f]{64}', metadata.get('image_id', '')):
        raise ValueError('Invalid image identity')
    assets = metadata.get('assets')
    if not isinstance(assets, dict) or '/' not in assets:
        raise ValueError('Missing frontend identities')
    for path, value in assets.items():
        if (not re.fullmatch(r'/[A-Za-z0-9_./-]*', path)
                or any(part in ('.', '..') for part in path.split('/'))
                or '//' in path or not re.fullmatch(r'[0-9a-f]{64}', value)):
            raise ValueError('Invalid frontend identity')
    archive = directory / 'image.tar'
    if (not re.fullmatch(r'[0-9a-f]{64}', metadata.get('archive_sha256', ''))
            or digest(archive) != metadata['archive_sha256']):
        raise ValueError('Deployment archive checksum mismatch')
    return dict(metadata, archive=archive)


def verify_oci_index(archive, files):
    with archive.extractfile('index.json') as content:
        pending = json.load(content)['manifests']
    checked = set()
    while pending:
        descriptor = pending.pop()
        digest = descriptor['digest']
        if not re.fullmatch(r'sha256:[0-9a-f]{64}', digest):
            raise ValueError(f'Unsupported image archive digest: {digest}')
        path = 'blobs/' + digest.replace(':', '/')
        if path not in files:
            raise ValueError(f'Image archive missing file: {path}')
        kind = descriptor.get('mediaType')
        if (path, kind) in checked:
            continue
        checked.add((path, kind))
        if kind in ('application/vnd.oci.image.index.v1+json',
                    'application/vnd.docker.distribution.manifest.list.v2+json'):
            with archive.extractfile(path) as content:
                pending.extend(json.load(content)['manifests'])
        elif kind in ('application/vnd.oci.image.manifest.v1+json',
                      'application/vnd.docker.distribution.manifest.v2+json'):
            with archive.extractfile(path) as content:
                manifest = json.load(content)
            pending.extend([manifest['config'], *manifest['layers']])


def verify_image_tar(path):
    with tarfile.open(path, 'r:') as archive:
        files = {entry.name for entry in archive if entry.isfile()}
        if 'manifest.json' not in files:
            raise ValueError('Image archive missing Docker manifest')
        with archive.extractfile('manifest.json') as content:
            manifest = json.load(content)
        if not manifest:
            raise ValueError('Image archive missing Docker manifest')
        required = {path for image in manifest for path in (image['Config'], *image['Layers'])}
        if missing := required - files:
            raise ValueError(f'Image archive missing file: {", ".join(sorted(missing))}')
        if 'index.json' in files:
            verify_oci_index(archive, files)
        for entry in archive:
            if entry.isfile() and entry.name.startswith('blobs/sha256/'):
                with archive.extractfile(entry) as blob:
                    if stream_digest(blob) != entry.name.rsplit('/', 1)[-1]:
                        raise ValueError(f'Image archive blob checksum mismatch: {entry.name}')


def verify_archive(commit, run_id, attempt, directory):
    directory = Path(directory)
    metadata = validate(json.loads((directory / 'metadata.json').read_text()),
                        commit, run_id, attempt, directory)
    verify_image_tar(metadata['archive'])
    loaded = run('docker', 'load', '--input', str(metadata['archive']))
    if f"Loaded image: {metadata['image']}" not in loaded.splitlines():
        raise ValueError('Archive did not load the expected image tag')
    if run('docker', 'image', 'inspect', '--format', '{{.Id}}', metadata['image']) != metadata['image_id']:
        raise ValueError('Loaded image identity mismatch')
    container = run('docker', 'create', '--network', 'none', '--entrypoint',
                    '/bin/true', metadata['image_id'])
    run('docker', 'rm', '-v', container)
    return metadata


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def download_ranges(item, snapshot, directory):
    size = item.get('size_in_bytes')
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        raise ValueError('Invalid CI artifact size')
    token = run('gh', 'auth', 'token', '--hostname', 'github.com')
    request = Request(f"https://api.github.com/repos/{REPOSITORY}/actions/artifacts/{item['id']}/zip",
                      headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json'})
    try:
        with build_opener(NoRedirect).open(request, timeout=30):
            raise ValueError('Expected CI artifact redirect')
    except HTTPError as error:
        if error.code not in (301, 302, 303, 307, 308):
            raise ValueError('CI artifact redirect failed') from None
        location = error.headers.get('Location', '')
        error.close()
    parsed = urlsplit(location)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('Invalid CI artifact redirect')

    with tempfile.TemporaryDirectory(dir=directory) as folder:
        chunk_size = 24 * 1024 * 1024
        parts = [(start, min(start + chunk_size, size), Path(folder) / str(start))
                 for start in range(0, size, chunk_size)]

        def fetch(part):
            start, end, path = part
            for _ in range(3):
                try:
                    request = Request(location, headers={'Range': f'bytes={start}-{end - 1}'})
                    with urlopen(request, timeout=50) as response, path.open('wb') as output:
                        if (response.status != 206 or response.headers.get('Content-Range')
                                != f'bytes {start}-{end - 1}/{size}'):
                            raise ValueError('Invalid CI artifact range response')
                        received = 0
                        for chunk in iter(lambda: response.read(1024 * 1024), b''):
                            received += len(chunk)
                            if received > end - start:
                                raise ValueError('CI artifact range is too long')
                            output.write(chunk)
                            if received % (8 * 1024 * 1024) == 0:
                                print(f'CI artifact range {start}: {received} bytes', file=sys.stderr, flush=True)
                    if path.stat().st_size != end - start:
                        raise ValueError('Incomplete CI artifact range')
                    print(f'CI artifact range completed: {end - start} bytes', file=sys.stderr, flush=True)
                    return path
                except (OSError, ValueError, HTTPException):
                    pass
            raise ValueError('CI artifact range download failed')

        print(f'Downloading CI artifact: {size} bytes in {len(parts)} ranges', file=sys.stderr, flush=True)
        pool = ThreadPoolExecutor(max_workers=8)
        try:
            for path in pool.map(fetch, parts):
                with path.open('rb') as source:
                    shutil.copyfileobj(source, snapshot, 1024 * 1024)
                path.unlink()
        finally:
            pool.shutdown(cancel_futures=True)


def download_stream(item, snapshot):
    for attempt_number in range(1, 4):
        snapshot.seek(0)
        snapshot.truncate()
        print(f'Downloading CI artifact (attempt {attempt_number}/3)...', file=sys.stderr, flush=True)
        process = subprocess.Popen(
            ['gh', 'api', f"repos/{REPOSITORY}/actions/artifacts/{item['id']}/zip"],
            stdout=snapshot, stderr=subprocess.DEVNULL)
        try:
            previous_size = 0
            stalled = 0
            while True:
                try:
                    result = process.wait(timeout=10)
                    break
                except subprocess.TimeoutExpired:
                    size = os.fstat(snapshot.fileno()).st_size
                    print(f'CI artifact downloaded: {size} bytes', file=sys.stderr, flush=True)
                    stalled = stalled + 1 if size == previous_size else 0
                    previous_size = size
                    if stalled >= 6:
                        process.kill()
                        process.wait()
                        result = 1
                        break
            if result == 0:
                print(f'CI artifact downloaded: {os.fstat(snapshot.fileno()).st_size} bytes', file=sys.stderr, flush=True)
                return
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
    raise ValueError('CI artifact download failed after 3 attempts')


def load_ci_image(commit, run_id, directory, artifact_zip=None):
    if not str(run_id).isdecimal() or not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('Invalid CI deployment identity')
    workflow = json.loads(run('gh', 'api', f'repos/{REPOSITORY}/actions/runs/{run_id}'))
    if (workflow.get('head_sha') != commit or workflow.get('status') != 'completed'
            or workflow.get('conclusion') != 'success'
            or workflow.get('path') != '.github/workflows/web-check.yml'
            or workflow.get('event') not in ('push', 'workflow_dispatch')
            or workflow.get('repository', {}).get('full_name') != REPOSITORY
            or workflow.get('head_repository', {}).get('full_name') != REPOSITORY):
        raise ValueError('Untrusted deployment workflow run')
    attempt = workflow['run_attempt']
    jobs = json.loads(run('gh', 'api', f'repos/{REPOSITORY}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100'))
    matching = [job for job in jobs['jobs'] if job['name'] == 'Web / UI compatibility']
    steps = {step['name']: step.get('conclusion') for job in matching for step in job.get('steps', [])}
    if (len(matching) != 1 or matching[0].get('conclusion') != 'success'
            or steps.get('將上游候選版本與主分支合併測試') != 'skipped'
            or steps.get('驗證部署提交') != 'success' or steps.get(EXPORT_STEP) != 'success'):
        raise ValueError('CI did not verify an exact deployment commit')
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    if any(directory.iterdir()):
        raise ValueError('Artifact download directory must be empty')
    name = f'deployment-image-{commit}-{attempt}'
    pages = json.loads(run('gh', 'api', '--paginate', '--slurp',
                           f'repos/{REPOSITORY}/actions/runs/{run_id}/artifacts?per_page=100'))
    matches = [item for page in pages for item in page['artifacts']
               if item['name'] == name and item.get('expired') is False]
    if len(matches) != 1 or not re.fullmatch(r'sha256:[0-9a-f]{64}', matches[0].get('digest') or ''):
        raise ValueError('Expected one unexpired CI artifact with a SHA-256 digest')
    with tempfile.TemporaryFile(dir=directory) as snapshot:
        if artifact_zip is not None:
            with Path(artifact_zip).open('rb') as source:
                shutil.copyfileobj(source, snapshot, 1024 * 1024)
        else:
            artifact_id = matches[0].get('id')
            if not isinstance(artifact_id, int) or isinstance(artifact_id, bool) or artifact_id <= 0:
                raise ValueError('Invalid CI artifact ID')
            try:
                download_ranges(matches[0], snapshot, directory)
            except (OSError, ValueError, subprocess.SubprocessError):
                print('CI artifact range download unavailable; retrying as a stream', file=sys.stderr, flush=True)
                download_stream(matches[0], snapshot)
        snapshot.seek(0)
        expected = matches[0]['digest'].removeprefix('sha256:')
        if stream_digest(snapshot) != expected:
            raise ValueError('CI artifact ZIP checksum mismatch')
        snapshot.seek(0)
        with zipfile.ZipFile(snapshot) as archive:
            entries = archive.infolist()
            if (len(entries) != 2 or {item.filename for item in entries} != {'metadata.json', 'image.tar'}
                    or any(item.is_dir() or stat.S_ISLNK(item.external_attr >> 16) for item in entries)):
                raise ValueError('CI artifact ZIP must contain only metadata.json and image.tar')
            for item in entries:
                with archive.open(item) as content, (directory / item.filename).open('xb') as target:
                    shutil.copyfileobj(content, target, 1024 * 1024)
    return verify_archive(commit, run_id, attempt, directory)


def export_image(image, commit, run_id, attempt, directory):
    if not re.fullmatch(r'[0-9a-f]{40}', commit) or not str(run_id).isdecimal() or not str(attempt).isdecimal():
        raise ValueError('Invalid CI identity')
    if run('git', '-C', str(ROOT), 'rev-parse', 'HEAD') != commit or run('git', '-C', str(ROOT), 'status', '--porcelain', '--untracked-files=normal'):
        raise ValueError('Image export requires a clean exact checkout')
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    frontend = ROOT / 'uav-web/frontend'
    assets = {'/' if p.name == 'index.html' and p.parent == frontend else '/' + p.relative_to(frontend).as_posix(): digest(p)
              for p in frontend.rglob('*') if p.is_file()}
    # Check the embedded UI actually served by the exported binary.
    check = '''import hashlib,json,subprocess,time,urllib.request,sys
p=subprocess.Popen(['uav-web','--no-supervisor'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
try:
 for attempt in range(60):
  try:
   urllib.request.urlopen('http://127.0.0.1:8080/',timeout=1); break
  except OSError: time.sleep(.5)
 for path,expected in json.loads(sys.argv[1]).items():
  actual=urllib.request.urlopen('http://127.0.0.1:8080'+path,timeout=5).read()
  assert hashlib.sha256(actual).hexdigest()==expected,path
finally: p.terminate(); p.wait()
'''
    run('docker', 'run', '--rm', '--network', 'none', '--entrypoint', 'python', image, '-c', check, json.dumps(assets))
    tag = f'uav-downloader:{commit}'
    image_id = run('docker', 'image', 'inspect', '--format', '{{.Id}}', image)
    run('docker', 'tag', image, tag)
    archive = directory / 'image.tar'
    run('docker', 'save', '--output', str(archive), tag)
    metadata = dict(version=1, commit=commit, run_id=str(run_id), run_attempt=str(attempt),
                    image=tag, image_id=image_id, archive_sha256=digest(archive), assets=assets)
    (directory / 'metadata.json').write_text(json.dumps(metadata, indent=2) + '\n')
    verify_archive(commit, run_id, attempt, directory)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    export = sub.add_parser('export')
    for name in ('image', 'commit', 'run-id', 'run-attempt', 'directory'):
        export.add_argument('--' + name, required=True)
    args = parser.parse_args()
    export_image(args.image, args.commit, args.run_id, args.run_attempt, args.directory)
