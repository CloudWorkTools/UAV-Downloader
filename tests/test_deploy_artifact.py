import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
from unittest.mock import patch

import pytest

spec = importlib.util.spec_from_file_location('deploy_artifact', Path(__file__).parents[1] / 'scripts/deploy_artifact.py')
artifact = importlib.util.module_from_spec(spec)
spec.loader.exec_module(artifact)
SHA = 'a' * 40
IMAGE_ID = 'sha256:' + 'b' * 64


def write_image_tar(path, contents=b'tested layer', *, changed=False, missing=None):
    config = b'{}'
    config_path = 'blobs/sha256/' + hashlib.sha256(config).hexdigest()
    layer_path = 'blobs/sha256/' + hashlib.sha256(contents).hexdigest()
    manifest = json.dumps([{'Config': config_path, 'Layers': [layer_path]}]).encode()
    media_type = 'application/vnd.oci.image.manifest.v1+json'
    oci_manifest = json.dumps({
        'config': {'digest': config_path.removeprefix('blobs/').replace('/', ':')},
        'layers': [{'digest': layer_path.removeprefix('blobs/').replace('/', ':')}],
    }).encode()
    oci_digest = hashlib.sha256(oci_manifest).hexdigest()
    index = json.dumps({'manifests': [{'mediaType': media_type, 'digest': 'sha256:' + oci_digest}]}).encode()
    with tarfile.open(path, 'w') as archive:
        for label, name, data in (
            ('manifest', 'manifest.json', manifest), ('config', config_path, config),
            ('layer', layer_path, contents + b' damaged' if changed else contents),
            ('index', 'index.json', index),
            ('oci-manifest', 'blobs/sha256/' + oci_digest, oci_manifest),
        ):
            if missing == label:
                continue
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            archive.addfile(entry, io.BytesIO(data))


def write_artifact(directory, *, changed_layer=False, missing=None):
    write_image_tar(directory / 'image.tar', changed=changed_layer, missing=missing)
    data = dict(version=1, commit=SHA, run_id='123', run_attempt='2', image=f'uav-downloader:{SHA}',
                image_id=IMAGE_ID, archive_sha256=artifact.digest(directory / 'image.tar'), assets={'/': 'c' * 64})
    (directory / 'metadata.json').write_text(json.dumps(data))
    return data


@pytest.mark.parametrize('field,value', [('commit', 'd' * 40), ('run_id', '456'), ('run_attempt', '1'),
    ('image', 'wrong:tag'), ('archive_sha256', '0' * 64), ('image_id', 'wrong'),
    ('assets', {'/../secret': 'c' * 64, '/': 'c' * 64})])
def test_invalid_metadata_never_loads(tmp_path, field, value):
    data = write_artifact(tmp_path)
    data[field] = value
    (tmp_path / 'metadata.json').write_text(json.dumps(data))
    with patch.object(artifact, 'run') as run, pytest.raises(ValueError):
        artifact.verify_archive(SHA, '123', 2, tmp_path)
    run.assert_not_called()


def test_missing_metadata_never_loads(tmp_path):
    with patch.object(artifact, 'run') as run, pytest.raises(FileNotFoundError):
        artifact.verify_archive(SHA, '123', 2, tmp_path)
    run.assert_not_called()


def test_corrupt_archive_never_loads(tmp_path):
    write_artifact(tmp_path)
    (tmp_path / 'image.tar').write_bytes(b'tampered')
    with patch.object(artifact, 'run') as run, pytest.raises(ValueError):
        artifact.verify_archive(SHA, '123', 2, tmp_path)
    run.assert_not_called()


def test_corrupt_layer_with_valid_archive_digest_never_loads(tmp_path):
    write_artifact(tmp_path, changed_layer=True)
    with patch.object(artifact, 'run', side_effect=[f'Loaded image: uav-downloader:{SHA}', IMAGE_ID]) as run:
        with pytest.raises(ValueError, match='Image archive blob checksum mismatch'):
            artifact.verify_archive(SHA, '123', 2, tmp_path)
    run.assert_not_called()


@pytest.mark.parametrize('missing', ['config', 'layer', 'oci-manifest'])
def test_missing_archive_member_never_uses_cached_image(tmp_path, missing):
    write_artifact(tmp_path, missing=missing)
    with patch.object(artifact, 'run', side_effect=[
        f'Loaded image: uav-downloader:{SHA}', IMAGE_ID, 'temporary-container', '',
    ]) as run, pytest.raises(ValueError, match='Image archive missing file:'):
        artifact.verify_archive(SHA, '123', 2, tmp_path)
    run.assert_not_called()


def test_loaded_image_identity(tmp_path):
    write_artifact(tmp_path)
    with patch.object(artifact, 'run', side_effect=[f'Loaded image: uav-downloader:{SHA}', 'sha256:' + 'd' * 64]), pytest.raises(ValueError):
        artifact.verify_archive(SHA, '123', 2, tmp_path)


def test_loaded_image_must_allow_container_creation(tmp_path):
    import subprocess

    write_artifact(tmp_path)
    with patch.object(artifact, 'run', side_effect=[
        f'Loaded image: uav-downloader:{SHA}', IMAGE_ID,
        subprocess.CalledProcessError(1, 'docker create'),
    ]), pytest.raises(subprocess.CalledProcessError):
        artifact.verify_archive(SHA, '123', 2, tmp_path)


def trusted_run():
    return dict(head_sha=SHA, status='completed', conclusion='success', path='.github/workflows/web-check.yml',
                event='workflow_dispatch', run_attempt=2, repository={'full_name': artifact.REPOSITORY},
                head_repository={'full_name': artifact.REPOSITORY})


def trusted_jobs():
    return {'jobs': [dict(name='Web / UI compatibility', conclusion='success', steps=[
        dict(name='將上游候選版本與主分支合併測試', conclusion='skipped'),
        dict(name='驗證部署提交', conclusion='success'), dict(name=artifact.EXPORT_STEP, conclusion='success')])]}


def test_download_and_load_trusted_artifact(tmp_path):
    calls = []
    def run(*args):
        calls.append(args)
        if args[:2] == ('gh', 'api'):
            return json.dumps(trusted_jobs() if '/jobs?' in args[2] else trusted_run())
        if args[:3] == ('gh', 'run', 'download'):
            write_artifact(tmp_path)
            return ''
        return IMAGE_ID if args[:3] == ('docker', 'image', 'inspect') else f'Loaded image: uav-downloader:{SHA}'
    with patch.object(artifact, 'run', side_effect=run):
        result = artifact.load_ci_image(SHA, '123', tmp_path)
    assert result['archive'] == tmp_path / 'image.tar'
    assert any('deployment-image-' + SHA + '-2' in call for call in calls)
    assert ('docker', 'load', '--input', str(tmp_path / 'image.tar')) in calls
    assert ('docker', 'create', '--network', 'none', '--entrypoint', '/bin/true', IMAGE_ID) in calls


@pytest.mark.parametrize('field,value', [('event', 'pull_request'), ('head_sha', 'd' * 40),
    ('conclusion', 'failure'), ('path', 'other.yml'), ('head_repository', {'full_name': 'fork/repo'})])
def test_untrusted_run_never_downloads(tmp_path, field, value):
    data = trusted_run()
    data[field] = value
    with patch.object(artifact, 'run', return_value=json.dumps(data)) as run, pytest.raises(ValueError):
        artifact.load_ci_image(SHA, '123', tmp_path)
    assert run.call_count == 1


def test_upstream_candidate_never_downloads(tmp_path):
    jobs = trusted_jobs()
    jobs['jobs'][0]['steps'][0]['conclusion'] = 'success'
    with patch.object(artifact, 'run', side_effect=[json.dumps(trusted_run()), json.dumps(jobs)]) as run, pytest.raises(ValueError):
        artifact.load_ci_image(SHA, '123', tmp_path)
    assert run.call_count == 2


def test_export_roundtrip(tmp_path):
    frontend = tmp_path / 'uav-web/frontend'
    frontend.mkdir(parents=True)
    (frontend / 'index.html').write_text('UI')
    output = tmp_path / 'artifact'
    calls = []
    def run(*args):
        calls.append(args)
        if args[0] == 'git':
            return SHA if args[-1] == 'HEAD' else ''
        if args[:2] == ('docker', 'save'):
            write_image_tar(Path(args[3]))
        return IMAGE_ID if args[:3] == ('docker', 'image', 'inspect') else f'Loaded image: uav-downloader:{SHA}'
    with patch.object(artifact, 'ROOT', tmp_path), patch.object(artifact, 'run', side_effect=run):
        artifact.export_image('tested:image', SHA, '123', '2', output)
    metadata = json.loads((output / 'metadata.json').read_text())
    assert metadata['assets']['/'] == artifact.digest(frontend / 'index.html')
    assert metadata['archive_sha256'] == artifact.digest(output / 'image.tar')
    assert ('docker', 'load', '--input', str(output / 'image.tar')) in calls


def test_archive_without_expected_tag_is_rejected(tmp_path):
    write_artifact(tmp_path)
    with patch.object(artifact, 'run', return_value='Loaded image: other:tag') as run, pytest.raises(ValueError):
        artifact.verify_archive(SHA, '123', 2, tmp_path)
    assert run.call_count == 1


@pytest.mark.parametrize('head,dirty', [(SHA, ' M Dockerfile.web'), ('d' * 40, '')])
def test_export_requires_clean_exact_checkout(tmp_path, head, dirty):
    with patch.object(artifact, 'run', side_effect=[head, dirty]) as run, pytest.raises(ValueError):
        artifact.export_image('tested:image', SHA, '123', '2', tmp_path / 'artifact')
    assert all(call.args[0] == 'git' for call in run.call_args_list)


def test_expired_artifact_does_not_build(tmp_path):
    import subprocess
    with patch.object(artifact, 'run', side_effect=[json.dumps(trusted_run()), json.dumps(trusted_jobs()),
            subprocess.CalledProcessError(1, 'gh run download')]) as run, pytest.raises(subprocess.CalledProcessError):
        artifact.load_ci_image(SHA, '123', tmp_path)
    assert all(call.args[0] == 'gh' for call in run.call_args_list)


def test_export_rejects_commit_tag_changed_by_concurrent_run(tmp_path):
    frontend = tmp_path / 'uav-web/frontend'
    frontend.mkdir(parents=True)
    (frontend / 'index.html').write_text('UI')
    calls = []
    def run(*args):
        calls.append(args)
        if args[0] == 'git':
            return SHA if args[-1] == 'HEAD' else ''
        if args[:2] == ('docker', 'save'):
            write_image_tar(Path(args[3]), b'archive from raced commit tag')
        if args[:3] == ('docker', 'image', 'inspect'):
            return IMAGE_ID if args[-1] == 'tested:unique-run' else 'sha256:' + 'd' * 64
        return f'Loaded image: uav-downloader:{SHA}'
    with patch.object(artifact, 'ROOT', tmp_path), patch.object(artifact, 'run', side_effect=run), pytest.raises(ValueError, match='identity mismatch'):
        artifact.export_image('tested:unique-run', SHA, '123', '2', tmp_path / 'artifact')
    inspected = ('docker', 'image', 'inspect', '--format', '{{.Id}}', 'tested:unique-run')
    assert calls.index(inspected) < calls.index(('docker', 'tag', 'tested:unique-run', f'uav-downloader:{SHA}'))
    metadata = json.loads((tmp_path / 'artifact/metadata.json').read_text())
    assert metadata['image_id'] == IMAGE_ID


def test_reuse_zip_verifies_github_digest_and_loads(tmp_path):
    import zipfile

    source = tmp_path / 'source'
    source.mkdir()
    write_artifact(source)
    zipped = tmp_path / 'artifact.zip'
    with zipfile.ZipFile(zipped, 'w') as archive:
        archive.write(source / 'metadata.json', 'metadata.json')
        archive.write(source / 'image.tar', 'image.tar')
    expected = 'sha256:' + artifact.digest(zipped)
    listing = [{'artifacts': [{'name': f'deployment-image-{SHA}-2', 'expired': False, 'digest': expected}]}]
    calls = []
    def run(*args):
        calls.append(args)
        if args[:2] == ('gh', 'api'):
            return json.dumps(listing if '/artifacts?' in args[-1] else trusted_jobs() if '/jobs?' in args[-1] else trusted_run())
        if args[:3] == ('docker', 'image', 'inspect'):
            return IMAGE_ID
        return f'Loaded image: uav-downloader:{SHA}'
    output = tmp_path / 'extracted'
    with patch.object(artifact, 'run', side_effect=run):
        result = artifact.load_ci_image(SHA, '123', output, artifact_zip=zipped)
    assert result['archive'] == output / 'image.tar'
    assert not any(call[:3] == ('gh', 'run', 'download') for call in calls)
    assert ('docker', 'load', '--input', str(output / 'image.tar')) in calls


@pytest.mark.parametrize('failure', ['digest', 'expired', 'wrong_name', 'missing_digest', 'null_digest', 'extra', 'traversal', 'duplicate'])
def test_reuse_zip_rejects_invalid_artifact_before_load(tmp_path, failure):
    import zipfile

    zipped = tmp_path / 'artifact.zip'
    with zipfile.ZipFile(zipped, 'w') as archive:
        archive.writestr('metadata.json', '{}')
        archive.writestr('image.tar', b'image')
        if failure == 'extra':
            archive.writestr('extra', b'')
        if failure == 'traversal':
            archive.writestr('../escape', b'')
        if failure == 'duplicate':
            with pytest.warns(UserWarning, match='Duplicate name'):
                archive.writestr('metadata.json', '{}')
    item = {'name': f'deployment-image-{SHA}-2', 'expired': False, 'digest': 'sha256:' + artifact.digest(zipped)}
    if failure == 'digest':
        item['digest'] = 'sha256:' + '0' * 64
    if failure == 'expired':
        item['expired'] = True
    if failure == 'wrong_name':
        item['name'] = f'deployment-image-{SHA}-1'
    if failure == 'missing_digest':
        item.pop('digest')
    if failure == 'null_digest':
        item['digest'] = None
    responses = [json.dumps(trusted_run()), json.dumps(trusted_jobs()), json.dumps([{'artifacts': [item]}])]
    with patch.object(artifact, 'run', side_effect=responses) as run, pytest.raises(ValueError):
        artifact.load_ci_image(SHA, '123', tmp_path / 'output', artifact_zip=zipped)
    assert all(call.args[0] == 'gh' for call in run.call_args_list)
    assert not (tmp_path / 'escape').exists()


def test_download_reports_elapsed_time_while_waiting(tmp_path, capsys):
    import threading
    from types import SimpleNamespace

    heartbeat_written = threading.Event()

    class FastEvent(threading.Event):
        first_wait = True

        def wait(self, timeout=None):
            if self.first_wait:
                self.first_wait = False
                return False
            heartbeat_written.set()
            return super().wait(timeout)

    def run(*args):
        if args[:2] == ('gh', 'api'):
            return json.dumps(trusted_jobs() if '/jobs?' in args[2] else trusted_run())
        if args[:3] == ('gh', 'run', 'download'):
            assert heartbeat_written.wait(5)
            return ''
        raise AssertionError(args)

    fake_threading = SimpleNamespace(Event=FastEvent, Thread=threading.Thread)
    with patch.object(artifact, 'threading', fake_threading), \
            patch.object(artifact, 'run', side_effect=run), \
            patch.object(artifact, 'verify_archive', return_value={'ok': True}):
        assert artifact.load_ci_image(SHA, '123', tmp_path) == {'ok': True}
    assert 'CI artifact download in progress:' in capsys.readouterr().err
