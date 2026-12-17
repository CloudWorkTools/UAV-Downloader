import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts'))

spec = importlib.util.spec_from_file_location('deploy_remote', Path(__file__).parents[1] / 'scripts/deploy_remote.py')
deploy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deploy)


def test_target_validation(tmp_path):
    path = tmp_path / 'config.json'
    config = dict(host='192.0.2.10', user='operator', port=8080, remote_dir='/home/operator/service')
    path.write_text(json.dumps(config))
    assert deploy.load_config(path) == config
    for field, value in [('host', 'host;command'), ('user', '-root'), ('port', True), ('remote_dir', '/'), ('remote_dir', '/home/../etc')]:
        path.write_text(json.dumps(dict(config, **{field: value})))
        with pytest.raises(ValueError):
            deploy.load_config(path)


@pytest.fixture
def deployment_worktree(tmp_path, monkeypatch):
    main, linked = tmp_path / 'main repo', tmp_path / 'linked worktree'
    main.mkdir()
    subprocess.run(['git', 'init', str(main)], check=True, capture_output=True)
    (main / '.gitignore').write_text('.deploy.local.json\n')
    subprocess.run(['git', '-C', str(main), 'add', '.gitignore'], check=True)
    subprocess.run(['git', '-C', str(main), '-c', 'user.name=Test', '-c',
                    'user.email=test@example.invalid', 'commit', '-m', 'initial'],
                   check=True, capture_output=True)
    subprocess.run(['git', '-C', str(main), 'worktree', 'add', '--detach', str(linked)],
                   check=True, capture_output=True)
    monkeypatch.setattr(deploy, 'ROOT', linked)
    return main, linked


@pytest.mark.parametrize('override', [False, True])
def test_worktree_loads_existing_config_without_copying(deployment_worktree, override):
    main, linked = deployment_worktree
    config = dict(host='192.0.2.10', user='operator', port=8080, remote_dir='/home/operator/service')
    (main / '.deploy.local.json').write_text(json.dumps(config))
    expected = dict(config, port=8081) if override else config
    if override:
        (linked / '.deploy.local.json').write_text(json.dumps(expected))
    assert deploy.load_config() == expected
    assert (linked / '.deploy.local.json').exists() is override


def test_worktree_never_replaces_invalid_or_explicit_missing_config(deployment_worktree):
    main, linked = deployment_worktree
    config = dict(host='192.0.2.10', user='operator', port=8080, remote_dir='/home/operator/service')
    (main / '.deploy.local.json').write_text(json.dumps(config))
    (linked / '.deploy.local.json').write_text('{invalid')
    with pytest.raises(json.JSONDecodeError):
        deploy.load_config()
    with pytest.raises(FileNotFoundError):
        deploy.load_config(linked / 'missing.json')


def test_worktree_reports_missing_config(deployment_worktree):
    with pytest.raises(FileNotFoundError):
        deploy.load_config()


def test_remote_installer_compiles():
    compile(deploy.REMOTE_INSTALL, '<remote installer>', 'exec')


@pytest.mark.parametrize('mount_staging', [False, True])
def test_remote_private_stack_keeps_its_own_secrets_and_network(monkeypatch, tmp_path, mount_staging):
    import base64
    import io
    import sys
    from types import SimpleNamespace
    import urllib.request

    (tmp_path / 'firecrawl').mkdir()
    for obsolete in ('docker-compose.web.yml', 'docker-compose.firecrawl.yml'):
        (tmp_path / 'firecrawl' / obsolete).write_text('old config')
    calls = []
    monkeypatch.setattr(deploy.subprocess, 'run', lambda args, **kw: calls.append(args) or SimpleNamespace(returncode=0))
    monkeypatch.setattr(deploy.subprocess, 'check_output', lambda *a, **kw: '')
    monkeypatch.setattr(urllib.request, 'build_opener', lambda *a: SimpleNamespace(
        open=lambda *a, **kw: io.BytesIO(b'{"status":"ok"}')))
    bundle = base64.b64encode(json.dumps({'docker-compose.yml': 'services: {}'}).encode()).decode()
    staging = tmp_path / 'staging'
    staging.mkdir()
    args = ['installer', str(tmp_path), 'app:test', '192.0.2.10', '8080', bundle]
    if mount_staging:
        args.extend(['1', str(staging)])
    monkeypatch.setattr(sys, 'argv', args)
    exec(deploy.REMOTE_INSTALL, {})
    secret = tmp_path / 'firecrawl' / '.env'
    assert secret.stat().st_mode & 0o777 == 0o600
    assert len(secret.read_text().split('=', 1)[1].strip()) >= 32
    compose = next(args for args in calls if args[:2] == ['docker', 'compose'])
    assert '--no-build' in compose and '--wait' in compose
    assert 'uav-speaches' in compose
    assert compose.count('-f') == 1 and '--profile' not in compose
    assert Path(compose[compose.index('-f') + 1]).name == 'docker-compose.yml'
    assert sorted(p.name for p in secret.parent.iterdir()) == ['.env', 'docker-compose.yml']
    run = next(args for args in calls if args[:2] == ['docker', 'run'])
    assert '--init' in run
    seccomp_idx = run.index('--security-opt') + 1
    assert run[seccomp_idx].startswith('seccomp=')
    profile_path = Path(run[seccomp_idx][len('seccomp='):])
    assert not profile_path.exists()
    seccomp_profile = json.loads((deploy.ROOT / 'scripts/chrome-seccomp.json').read_text())
    assert seccomp_profile['syscalls'][-1]['names'] == ['clone', 'unshare']
    assert '--env-file' not in run
    assert run[run.index('--network') + 1] == 'uav-firecrawl'
    assert 'UAV_FIRECRAWL_URL=http://uav-firecrawl-api:3002' in run
    assert ('--mount' in run) is mount_staging
    if mount_staging:
        assert f'type=bind,source={staging},target={staging}' in run


@pytest.mark.parametrize('value', ['/', '../staging', '/tmp/../etc', '/tmp/staging,readonly', 123])
def test_invalid_staging_mount_is_rejected(tmp_path, value):
    path = tmp_path / 'config.json'
    path.write_text(json.dumps(dict(host='192.0.2.10', user='operator', port=8080,
                                   remote_dir='/home/operator/service', staging_host_dir=value)))
    with pytest.raises(ValueError):
        deploy.load_config(path)


@pytest.mark.parametrize('arguments,update,firecrawl', [([], False, True), (['--update-services'], True, True),
    (['--with-firecrawl'], True, True), (['--without-firecrawl'], True, False)])
def test_deployment_promotes_tested_app_and_only_updates_services_explicitly(monkeypatch, tmp_path, arguments, update, firecrawl):
    from types import SimpleNamespace
    calls = []
    monkeypatch.setattr(sys, 'argv', ['deploy_remote.py', *arguments])
    monkeypatch.setattr(deploy, 'load_config', lambda: dict(host='192.0.2.10', user='operator',
                                                          port=8080, remote_dir='/home/operator/service'))
    monkeypatch.setattr(deploy.subprocess, 'check_output', lambda args, **kw: '' if 'status' in args else 'abc123')
    def load(commit, run_id, directory):
        Path(directory).mkdir(parents=True, exist_ok=True)
        archive = Path(directory) / 'image.tar'
        archive.write_bytes(b'tested image')
        return dict(image='uav-downloader:abc123', image_id='sha256:'+'a'*64, archive=archive, assets={'/':'b'*64})
    monkeypatch.setattr(deploy, 'load_ci_image', load, raising=False)
    def run(args, **kwargs):
        calls.append(args)
        if args[:2] == ['docker', 'save']:
            Path(args[3]).write_bytes(b'dependency archive')
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(deploy.subprocess, 'run', run)
    monkeypatch.setattr(deploy, 'check_ci', lambda *a: '123')
    monkeypatch.setattr(deploy, 'remote_preflight', lambda ssh, config: '-')
    monkeypatch.setattr(deploy, 'install_remote', lambda ssh, args, origin, archive, ancestors: calls.append([*ssh, 'python3 - ' + __import__('shlex').join(args)]))
    deploy.main()
    assert not any('Dockerfile.web' in args or 'Dockerfile.web-tests' in args for args in calls)
    assert not any(args[:2] == ['bash', 'scripts/check_web_container.sh'] for args in calls)
    assert any('uav-firecrawl-api:2.11.162' in args for args in calls) is (update and firecrawl)
    saves = [args for args in calls if args[:2] == ['docker', 'save']]
    assert bool(saves) is update
    assert all('uav-downloader:abc123' not in args for args in saves)
    assert any(deploy.SPEACHES_IMAGE in args for args in saves) is update
    remote = calls[-1][-1]
    import base64, shlex
    encoded = shlex.split(remote)[6]
    assert bool(encoded) is update
    if update:
        assert set(json.loads(base64.b64decode(encoded))) == {'docker-compose.yml'}
    assert 'sha256:'+'a'*64 in remote
    assert '"/": "'+'b'*64+'"' in remote
    ssh_calls = [args for args in calls if args and args[0] == 'ssh']
    assert all(args[:5] == ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8'] for args in ssh_calls)
    assert all('-p' not in args for args in ssh_calls)


def test_deploy_passes_artifact_zip_to_image_verification(monkeypatch, tmp_path):
    calls = []
    zipped = tmp_path / 'artifact.zip'
    monkeypatch.setattr(sys, 'argv', ['deploy_remote.py', '--ci-run', '123', '--artifact-zip', str(zipped)])
    monkeypatch.setattr(deploy, 'load_config', lambda: dict(host='192.0.2.10', user='operator', port=8080, remote_dir='/service'))
    monkeypatch.setattr(deploy.subprocess, 'check_output', lambda args, **kw: '' if 'status' in args else 'abc123')
    monkeypatch.setattr(deploy, 'check_ci', lambda *args: '123')
    monkeypatch.setattr(deploy, 'remote_preflight', lambda *args: '-')
    def reject(commit, run_id, directory, *, artifact_zip):
        calls.append((commit, run_id, artifact_zip))
        raise ValueError('ZIP verification failed')
    monkeypatch.setattr(deploy, 'load_ci_image', reject)
    with pytest.raises(ValueError, match='ZIP verification failed'):
        deploy.main()
    assert calls == [('abc123', '123', zipped)]


def test_invalid_ci_image_blocks_all_remote_operations(monkeypatch):
    from types import SimpleNamespace
    calls = []
    monkeypatch.setattr(sys, 'argv', ['deploy_remote.py', '--ci-run', '123'])
    monkeypatch.setattr(deploy, 'load_config', lambda: dict(host='192.0.2.10', user='operator', port=8080, remote_dir='/service'))
    monkeypatch.setattr(deploy.subprocess, 'check_output', lambda args, **kw: '' if 'status' in args else 'abc123')
    monkeypatch.setattr(deploy, 'check_ci', lambda *a: '123')
    def invalid(*args):
        raise RuntimeError('image archive checksum mismatch')
    monkeypatch.setattr(deploy, 'load_ci_image', invalid, raising=False)
    monkeypatch.setattr(deploy, 'remote_preflight', lambda ssh, config: '-')
    monkeypatch.setattr(deploy.subprocess, 'run', lambda args, **kw: calls.append(args) or SimpleNamespace(returncode=0))
    with pytest.raises(RuntimeError, match='checksum'):
        deploy.main()
    assert not calls


def test_storage_probe_uses_small_staging_sample_and_full_destination_sample(monkeypatch, tmp_path):
    from uav_downloader.core import storage
    monkeypatch.setenv('CONFIG_DIR', str(tmp_path))
    staging, destination = tmp_path / 'staging', tmp_path / 'videos'
    (tmp_path / 'ui_prefs.json').write_text(json.dumps({
        'staging_dir': str(staging), 'download_dir': str(destination)}))
    writes = []
    original_write = storage._StorageFile.write

    def record_write(stream, data):
        writes.append((Path(stream.path).parent.parent, len(data)))
        return original_write(stream, data)

    monkeypatch.setattr(storage._StorageFile, 'write', record_write)
    exec(deploy.STORAGE_PROBE, {})
    assert writes == [(staging, 4096), (destination, len(b'video-storage-probe\0') * 4096)]


def test_container_storage_probe_uses_effective_settings_and_cleans_files(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv('CONFIG_DIR', str(tmp_path))
    staging, destination = tmp_path / 'staging', tmp_path / 'videos'
    staging.mkdir()
    destination.mkdir()
    video = destination / 'existing.mp4'
    video.write_bytes(b'keep')
    (tmp_path / 'ui_prefs.json').write_text(json.dumps({'staging_dir': str(staging), 'download_dir': str(destination)}))
    exec(deploy.STORAGE_PROBE, {})
    assert 'Staging write/cleanup: OK' in capsys.readouterr().out
    assert list(staging.iterdir()) == []
    assert list(destination.iterdir()) == [video]
    assert video.read_bytes() == b'keep'


@pytest.mark.parametrize('failure,reason', [(30, 'read-only filesystem'), (13, 'permission denied')])
def test_storage_probe_reports_write_failure_without_sensitive_details(monkeypatch, tmp_path, capsys, failure, reason):
    import os
    monkeypatch.setenv('CONFIG_DIR', str(tmp_path))
    (tmp_path / 'ui_prefs.json').write_text(json.dumps({'staging_dir': str(tmp_path)}))
    mkdir = os.mkdir

    def fail_probe(path, *args, **kwargs):
        if '.uav-write-test-' in str(path):
            raise OSError(failure, 'private-password')
        return mkdir(path, *args, **kwargs)

    monkeypatch.setattr(os, 'mkdir', fail_probe)
    with pytest.raises(SystemExit) as failed:
        exec(deploy.STORAGE_PROBE, {})
    assert failed.value.code == 1
    output = capsys.readouterr().out
    assert f'Staging write/cleanup: FAILED ({reason})' in output
    assert 'private-password' not in output


def test_storage_probe_reports_cleanup_failure(monkeypatch, tmp_path, capsys):
    import shutil
    monkeypatch.setenv('CONFIG_DIR', str(tmp_path))
    monkeypatch.setenv('DOWNLOAD_DIR', str(tmp_path))

    def fail_cleanup(*args, **kwargs):
        raise PermissionError(13, 'private-password')

    monkeypatch.setattr(shutil, 'rmtree', fail_cleanup)
    with pytest.raises(SystemExit):
        exec(deploy.STORAGE_PROBE, {})
    output = capsys.readouterr().out
    assert 'Staging: SKIPPED (disabled)' in output
    assert 'Destination write/cleanup: FAILED (permission denied)' in output
    assert 'private-password' not in output


@pytest.mark.parametrize('failure_stage', ['connection', 'write'])
def test_storage_probe_distinguishes_nas_connection_from_write_failure(monkeypatch, tmp_path, capsys, failure_stage):
    import os
    import stat
    import smbclient
    from uav_downloader.daemon import nas
    monkeypatch.setenv('CONFIG_DIR', str(tmp_path))
    nas.save_settings(dict(enabled=True, mode='smb', host='nas.example', share='videos',
                           directory='', username='operator', password='private-password'))
    before = (tmp_path / 'nas.json').read_bytes()

    def fail(*args, **kwargs):
        raise PermissionError(13, 'private-password')

    monkeypatch.setattr(smbclient, 'register_session', fail if failure_stage == 'connection' else lambda *a, **kw: None)
    monkeypatch.setattr(smbclient, 'reset_connection_cache', lambda **kw: None)
    monkeypatch.setattr(smbclient, 'stat', lambda *a, **kw: os.stat_result((stat.S_IFDIR | 0o700, 0, 0, 0, 0, 0, 0, 0, 0, 0)))
    monkeypatch.setattr(smbclient, 'mkdir', fail)
    with pytest.raises(SystemExit):
        exec(deploy.STORAGE_PROBE, {})
    output = capsys.readouterr().out
    expected = 'NAS connection: FAILED' if failure_stage == 'connection' else 'NAS destination write/cleanup: FAILED'
    assert expected in output
    assert ('NAS connection: OK' in output) is (failure_stage == 'write')
    assert 'private-password' not in output
    assert (tmp_path / 'nas.json').read_bytes() == before


@pytest.mark.parametrize('failure_stage', ['storage', 'mp4'])
def test_failed_container_storage_check_rolls_back_healthy_service(monkeypatch, tmp_path, capsys, failure_stage):
    import io
    import subprocess
    import sys
    from types import SimpleNamespace
    import urllib.request
    calls = []
    if failure_stage == 'mp4':
        from contextlib import nullcontext
        from uav_downloader.daemon import nas, storage_smoke
        monkeypatch.setenv('CONFIG_DIR', str(tmp_path / 'probe-config'))
        monkeypatch.setattr(nas, 'load_settings', lambda **kw: {'enabled': True, 'mode': 'smb'})
        monkeypatch.setattr(nas, '_connection', lambda *a, **kw: nullcontext((SimpleNamespace(stat=lambda *a, **kw: None), 'test', {})))
        monkeypatch.setattr(nas, 'open_smb_storage', lambda *a: nullcontext())
        monkeypatch.setattr('uav_downloader.core.storage.probe_destination', lambda *a: None)
        monkeypatch.setattr(storage_smoke, 'check_batch_smb', lambda settings: True)
        def fail_mp4(settings):
            raise ValueError('private-path-and-password')
        monkeypatch.setattr(storage_smoke, 'check_mp4_smb', fail_mp4)

    def run(args, **kwargs):
        calls.append(args)
        if args[:2] == ['docker', 'exec']:
            assert args[2:5] == ['uav-downloader', 'sh', '-c']
            assert 'gosu "$PUID:$PGID"' in args[5]
            assert '"$PUID" -ne 0' in args[5]
            assert args[-1] == deploy.STORAGE_PROBE
            if failure_stage == 'mp4':
                with pytest.raises(SystemExit) as error:
                    exec(args[-1], {})
                assert error.value.code == 1
            raise subprocess.CalledProcessError(1, args, output='Storage probe: FAILED\n')
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(deploy.subprocess, 'run', run)
    monkeypatch.setattr(deploy.subprocess, 'check_output', lambda *a, **kw: 'uav-downloader\n')
    monkeypatch.setattr(deploy, 'REMOTE_INSTALL', deploy.REMOTE_INSTALL.replace('        queue.pause()', '        pass'))
    monkeypatch.setattr(urllib.request, 'build_opener', lambda *a: SimpleNamespace(
        open=lambda *a, **kw: io.BytesIO(b'{"status":"ok"}')))
    monkeypatch.setattr(sys, 'argv', ['installer', str(tmp_path), 'app:test', '192.0.2.10', '8080', ''])
    with pytest.raises(subprocess.CalledProcessError):
        exec(deploy.REMOTE_INSTALL, {})
    assert calls[-3:] == [['docker', 'rm', '-f', 'uav-downloader'],
                          ['docker', 'rename', 'uav-downloader-previous', 'uav-downloader'],
                          ['docker', 'start', 'uav-downloader']]
    output = capsys.readouterr().out
    assert 'Storage probe: FAILED' in output
    assert 'Service startup: OK' in output
    if failure_stage == 'mp4':
        assert 'NAS MP4 Unicode remux/faststart/seek/cleanup: FAILED' in output
        assert 'private-path-and-password' not in output


def test_disabled_nas_does_not_require_saved_credentials(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv('CONFIG_DIR', str(tmp_path))
    monkeypatch.setenv('DOWNLOAD_DIR', str(tmp_path))
    (tmp_path / 'nas.json').write_text(json.dumps({'enabled': False, 'password_encrypted': 'invalid'}))
    exec(deploy.STORAGE_PROBE, {})
    assert 'NAS: SKIPPED (disabled)' in capsys.readouterr().out


@pytest.mark.parametrize('staging_enabled', [False, True])
def test_upload_nas_still_requires_writable_local_destination(monkeypatch, tmp_path, capsys, staging_enabled):
    import errno
    import ntpath
    import os
    import shutil
    import smbclient
    import smbclient.shutil
    from uav_downloader.daemon import nas
    monkeypatch.setenv('CONFIG_DIR', str(tmp_path))
    local, remote, staging = [tmp_path / name for name in ('local', 'remote', 'staging')]
    for folder in (local, remote, staging):
        folder.mkdir()
    (tmp_path / 'ui_prefs.json').write_text(json.dumps({
        'download_dir': str(local), 'staging_dir': str(staging) if staging_enabled else ''}))
    nas.save_settings(dict(enabled=True, mode='upload', host='nas.example', share='videos',
                           directory='', username='operator', password='private-password'))

    def mapped(path):
        return remote.joinpath(*ntpath.relpath(path, r'\\nas.example\videos').split('\\'))

    monkeypatch.setattr(smbclient, 'register_session', lambda *a, **kw: None)
    monkeypatch.setattr(smbclient, 'reset_connection_cache', lambda **kw: None)
    monkeypatch.setattr(smbclient, 'stat', lambda path, **kw: mapped(path).stat())
    monkeypatch.setattr(smbclient, 'makedirs', lambda path, **kw: mapped(path).mkdir(exist_ok=kw['exist_ok']))
    monkeypatch.setattr(smbclient, 'mkdir', lambda path, **kw: mapped(path).mkdir())
    monkeypatch.setattr(smbclient, 'open_file', lambda path, **kw: mapped(path).open(kw['mode']))
    monkeypatch.setattr(smbclient, 'rename', lambda source, target, **kw: mapped(source).rename(mapped(target)))
    monkeypatch.setattr(smbclient, 'remove', lambda path, **kw: mapped(path).unlink())
    monkeypatch.setattr(smbclient.shutil, 'rmtree', lambda path, **kw: shutil.rmtree(mapped(path)))
    mkdir = os.mkdir

    def deny_local_probe(path, *args, **kwargs):
        if Path(path).parent == local and Path(path).name.startswith('.uav-write-test-'):
            raise PermissionError(errno.EACCES, 'private-password')
        return mkdir(path, *args, **kwargs)

    monkeypatch.setattr(os, 'mkdir', deny_local_probe)
    with pytest.raises(SystemExit) as failed:
        exec(deploy.STORAGE_PROBE, {})
    assert failed.value.code == 1
    output = capsys.readouterr().out
    assert 'NAS destination write/cleanup: OK' in output
    assert 'Destination write/cleanup: FAILED (permission denied)' in output
    assert 'private-password' not in output
    assert list(remote.iterdir()) == []
    assert list(staging.iterdir()) == []


@pytest.mark.parametrize('fails', [False, True])
def test_production_smb_batch_gate_runs_after_basic_write_probe(monkeypatch, tmp_path, capsys, fails):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from uav_downloader.daemon import nas, storage_smoke
    monkeypatch.setenv('CONFIG_DIR', str(tmp_path))
    monkeypatch.setattr(nas, 'load_settings', lambda **kw: {'enabled': True, 'mode': 'smb'})
    monkeypatch.setattr(nas, '_connection', lambda *a, **kw: nullcontext((SimpleNamespace(stat=lambda *a, **kw: None), 'test', {})))
    monkeypatch.setattr(nas, 'open_smb_storage', lambda *a: nullcontext())
    monkeypatch.setattr('uav_downloader.core.storage.probe_destination', lambda *a: None)
    calls = []
    def check(settings):
        calls.append(settings['mode'])
        if fails:
            raise OSError('test failure')
        return True
    monkeypatch.setattr(storage_smoke, 'check_batch_smb', check)
    monkeypatch.setattr(storage_smoke, 'check_mp4_smb', lambda settings: True)
    if fails:
        with pytest.raises(SystemExit):
            exec(deploy.STORAGE_PROBE, {})
    else:
        exec(deploy.STORAGE_PROBE, {})
    assert calls == ['smb']
    output = capsys.readouterr().out
    assert 'NAS destination write/cleanup: OK' in output
    assert 'NAS concurrent batch write/read/cleanup: ' + ('FAILED' if fails else 'OK') in output


@pytest.mark.parametrize('fails', [False, True])
def test_production_mp4_failure_fails_storage_probe_without_leaking_details(monkeypatch, tmp_path, capsys, fails):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from uav_downloader.daemon import nas, storage_smoke
    monkeypatch.setenv('CONFIG_DIR', str(tmp_path))
    monkeypatch.setattr(nas, 'load_settings', lambda **kw: {'enabled': True, 'mode': 'smb'})
    monkeypatch.setattr(nas, '_connection', lambda *a, **kw: nullcontext((SimpleNamespace(stat=lambda *a, **kw: None), 'test', {})))
    monkeypatch.setattr(nas, 'open_smb_storage', lambda *a: nullcontext())
    monkeypatch.setattr('uav_downloader.core.storage.probe_destination', lambda *a: None)
    monkeypatch.setattr(storage_smoke, 'check_batch_smb', lambda settings: True)
    def check(settings):
        if fails:
            raise ValueError('private-path-and-password')
        return True
    monkeypatch.setattr(storage_smoke, 'check_mp4_smb', check)
    if fails:
        with pytest.raises(SystemExit) as error:
            exec(deploy.STORAGE_PROBE, {})
        assert error.value.code == 1
    else:
        exec(deploy.STORAGE_PROBE, {})
    output = capsys.readouterr().out
    assert 'NAS MP4 Unicode remux/faststart/seek/cleanup: ' + ('FAILED' if fails else 'OK') in output
    assert 'private-path-and-password' not in output

@pytest.mark.parametrize('changes', [dict(head_sha='other'), dict(status='in_progress'), dict(conclusion='failure'), dict(path='.github/workflows/other.yml')])
def test_ci_requires_successful_exact_revision_web_workflow(monkeypatch, changes):
    result = dict(head_sha='abc123', status='completed', conclusion='success', path='.github/workflows/web-check.yml')
    result.update(changes)
    monkeypatch.setattr(deploy.subprocess, 'check_output', lambda *a, **kw: json.dumps(result))
    with pytest.raises(RuntimeError):
        deploy.check_ci('abc123', '123')


def test_ci_accepts_exact_revision(monkeypatch):
    def output(args, **kwargs):
        return successful_ci_jobs() if '/jobs?' in args[-1] else json.dumps(dict(
            head_sha='abc123', status='completed', conclusion='success', path='.github/workflows/web-check.yml'))
    monkeypatch.setattr(deploy.subprocess, 'check_output', output)
    deploy.check_ci('abc123', '123')

@pytest.fixture
def queue(tmp_path):
    namespace = {}
    exec(deploy.QUEUE_SOURCE, namespace)
    return namespace['DeploymentQueue'](tmp_path, 'http://example.invalid')


def test_queue_journal_preserves_identity_and_only_resumes_owned_tasks(queue, monkeypatch):
    tasks = {'active': dict(task_id='active', status='downloading', url='private-url', final_dest='private-dest'),
             'external': dict(task_id='external', status='paused', url='other')}
    monkeypatch.setattr(queue, 'tasks', lambda: tasks)
    actions = []
    def call(path, body):
        actions.append(body)
        saved = json.loads(queue.path.read_text())
        assert saved['resume_ids'] == ['active']
        assert queue.path.stat().st_mode & 0o777 == 0o600
        tasks[body['task_id']]['status'] = 'paused' if body['action'] == 'pause' else 'pending'
        return {'success': True}
    monkeypatch.setattr(queue, 'call', call)
    monkeypatch.setattr(__import__('time'), 'sleep', lambda _: None)
    queue.pause()
    assert json.loads(queue.path.read_text())['identities']['active']['final_dest'] == 'private-dest'
    with pytest.raises(RuntimeError, match='recovery required'):
        queue.pause()
    queue.resume()
    assert [action['task_id'] for action in actions] == ['active', 'active']
    assert not queue.path.exists()
    assert tasks['external']['status'] == 'paused'


def test_queue_receipt_counts_only_resume_requests_sent(queue, monkeypatch):
    queue.save({'identities': {'paused': {}, 'completed': {}},
                'resume_ids': ['paused', 'completed']})
    monkeypatch.setattr(queue, 'tasks', lambda: {
        'paused': {'status': 'paused'}, 'completed': {'status': 'completed'},
    })
    requests = []
    monkeypatch.setattr(queue, 'call', lambda path, body: requests.append(body) or {'success': True})

    receipt = queue.resume()

    assert requests == [{'action': 'resume', 'task_id': 'paused'}]
    assert receipt['resume_requested'] == 1
    assert not queue.path.exists()


def test_queue_partial_resume_retains_retry_journal(queue, monkeypatch):
    queue.save({'identities': {'a': {'url': 'url'}, 'b': {'url': 'url'}}, 'resume_ids': ['a', 'b']})
    monkeypatch.setattr(queue, 'tasks', lambda: {tid: dict(status='paused', url='url') for tid in ('a', 'b')})
    monkeypatch.setattr(queue, 'call', lambda path, body: {'success': body['task_id'] == 'a'})
    with pytest.raises(RuntimeError, match='retained'):
        queue.resume()
    assert json.loads(queue.path.read_text())['resume_ids'] == ['b']
    monkeypatch.setattr(queue, 'call', lambda *a: {'success': True})
    queue.resume()
    assert not queue.path.exists()


def test_queue_interrupted_pause_retains_intent_and_can_recover(queue, monkeypatch):
    tasks = {'a': dict(task_id='a', status='pending', url='url', final_dest='destination')}
    monkeypatch.setattr(queue, 'tasks', lambda: tasks)
    def interrupted(path, body):
        tasks['a']['status'] = 'paused'
        raise KeyboardInterrupt()
    monkeypatch.setattr(queue, 'call', interrupted)
    with pytest.raises(KeyboardInterrupt):
        queue.pause()
    assert json.loads(queue.path.read_text())['resume_ids'] == ['a']
    monkeypatch.setattr(queue, 'call', lambda *a: {'success': True})
    queue.resume()
    assert not queue.path.exists()


def test_queue_identity_mismatch_retains_journal(queue, monkeypatch):
    queue.save({'identities': {'a': {'url': 'original', 'final_dest': 'original'}}, 'resume_ids': ['a']})
    monkeypatch.setattr(queue, 'tasks', lambda: {'a': dict(status='paused', url='changed', final_dest='original')})
    with pytest.raises(RuntimeError, match='identity changed'):
        queue.resume()
    assert queue.path.exists()


def test_asset_mismatch_rolls_back_old_service(monkeypatch, tmp_path):
    import io
    import sys
    import urllib.request
    from types import SimpleNamespace
    calls = []
    def output(args, **kw):
        return json.dumps([{'State': {'Running': True}, 'Config': {'Image': 'app:test'}}]) if 'inspect' in args else 'uav-downloader\n'
    monkeypatch.setattr(deploy.subprocess, 'check_output', output)
    monkeypatch.setattr(deploy.subprocess, 'run', lambda args, **kw: calls.append(args) or SimpleNamespace(returncode=0))
    monkeypatch.setattr(urllib.request, 'build_opener', lambda *a: SimpleNamespace(open=lambda url, **kw:
        io.BytesIO(b'{"status":"ok"}' if url.endswith('/api/status') else b'wrong asset')))
    monkeypatch.setattr(sys, 'argv', ['installer', str(tmp_path), 'app:test', '192.0.2.10', '8080', '', '0', '', '{"/":"expected"}'])
    code = deploy.REMOTE_INSTALL.replace('        queue.pause()', '        pass')
    with pytest.raises(RuntimeError, match='asset mismatch'):
        exec(code, {})
    assert calls[-3:] == [['docker', 'rm', '-f', 'uav-downloader'],
                          ['docker', 'rename', 'uav-downloader-previous', 'uav-downloader'],
                          ['docker', 'start', 'uav-downloader']]


def test_queue_pause_failure_keeps_private_intent(queue, monkeypatch):
    monkeypatch.setattr(queue, 'tasks', lambda: {'a': dict(task_id='a', status='pending')})
    monkeypatch.setattr(queue, 'call', lambda *a: {'success': False})
    with pytest.raises(RuntimeError, match='pause failed'):
        queue.pause()
    assert json.loads(queue.path.read_text())['resume_ids'] == ['a']
    assert queue.path.stat().st_mode & 0o777 == 0o600


def test_failed_task_does_not_silently_discard_recovery(queue, monkeypatch):
    queue.save({'identities': {'a': {'url': 'url'}}, 'resume_ids': ['a']})
    monkeypatch.setattr(queue, 'tasks', lambda: {'a': dict(status='failed', url='url')})
    with pytest.raises(RuntimeError, match='retained'):
        queue.resume()
    assert queue.path.exists()


def test_remote_queue_lock_excludes_concurrent_deployment(queue):
    queue.lock()
    other = type(queue)(queue.path.parent, queue.url)
    with pytest.raises(BlockingIOError):
        other.lock()
    queue.lock_file.close()
    other.lock_file.close()


def test_auto_ci_discovery_selects_exact_head_web_workflow(monkeypatch):
    calls = []
    def output(args, **kwargs):
        calls.append(args)
        if '/jobs?' in args[-1]:
            return successful_ci_jobs()
        return json.dumps([{'databaseId': 123, 'event': 'workflow_dispatch', 'status': 'completed', 'conclusion': 'success'}]) if args[1:3] == ['run', 'list'] else json.dumps(dict(
            head_sha='abc123', status='completed', conclusion='success', path='.github/workflows/web-check.yml'))
    monkeypatch.setattr(deploy.subprocess, 'check_output', output)
    deploy.check_ci('abc123')
    assert calls[0][calls[0].index('--commit') + 1] == 'abc123'
    assert calls[0][calls[0].index('--workflow') + 1] == 'web-check.yml'


def test_queue_captures_identity_of_tasks_arriving_during_pause(queue, monkeypatch):
    new = dict(task_id='new', status='pending', url='new-url', final_dest='new-destination', folder_policy='preserve')
    snapshots = iter([{}, {'new': new}, {}])
    monkeypatch.setattr(queue, 'tasks', lambda: next(snapshots))
    monkeypatch.setattr(queue, 'call', lambda *a: {'success': True})
    monkeypatch.setattr(__import__('time'), 'sleep', lambda _: None)
    queue.pause()
    saved = json.loads(queue.path.read_text())
    assert saved['identities']['new'] == {key: new[key] for key in ('url', 'final_dest', 'folder_policy')}
    assert saved['resume_ids'] == ['new']


def test_ci_rejection_precedes_all_remote_or_build_operations(monkeypatch):
    import sys
    calls = []
    monkeypatch.setattr(sys, 'argv', ['deploy_remote.py', '--ci-run', '123'])
    monkeypatch.setattr(deploy, 'load_config', lambda: dict(host='192.0.2.10', user='operator', port=8080, remote_dir='/service'))
    def output(args, **kwargs):
        if args[0] == 'git':
            return '' if 'status' in args else 'abc123'
        return json.dumps(dict(head_sha='other', status='completed', conclusion='success', path='.github/workflows/web-check.yml'))
    monkeypatch.setattr(deploy.subprocess, 'check_output', output)
    monkeypatch.setattr(deploy.subprocess, 'run', lambda args, **kw: calls.append(args))
    monkeypatch.setattr(deploy, 'remote_preflight', lambda ssh, config: '-')
    with pytest.raises(RuntimeError, match='same-HEAD'):
        deploy.main()
    assert calls == []


@pytest.mark.parametrize('stage', ['stop', 'rename'])
def test_service_transition_failure_restarts_original_without_removing_it(monkeypatch, tmp_path, stage):
    import sys
    import io
    import urllib.request
    from types import SimpleNamespace
    calls = []
    def run(args, **kwargs):
        calls.append(args)
        if args[:2] == ['docker', stage] and (stage != 'rename' or args[2] == 'uav-downloader'):
            raise subprocess.CalledProcessError(1, args)
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(deploy.subprocess, 'run', run)
    monkeypatch.setattr(deploy.subprocess, 'check_output', lambda *a, **kw: 'uav-downloader\n')
    monkeypatch.setattr(sys, 'argv', ['installer', str(tmp_path), 'app:test', '192.0.2.10', '8080', ''])
    monkeypatch.setattr(urllib.request, 'build_opener', lambda *a: SimpleNamespace(
        open=lambda *a, **kw: io.BytesIO(b'{"tasks":[]}')))
    code = deploy.REMOTE_INSTALL
    with pytest.raises(subprocess.CalledProcessError):
        exec(code, {})
    assert calls[-1] == ['docker', 'start', 'uav-downloader']
    assert not any(args[:2] == ['docker', 'rm'] for args in calls)
    assert not (tmp_path / '.deployment-queue.json').exists()


@pytest.mark.parametrize('names,expected', [
    ('uav-downloader\n', [['docker', 'start', 'uav-downloader']]),
    ('uav-downloader-previous\n', [['docker', 'rename', 'uav-downloader-previous', 'uav-downloader'], ['docker', 'start', 'uav-downloader']]),
    ('', []),
])
def test_queue_recovery_restores_existing_container_only(queue, monkeypatch, names, expected):
    queue.save({'identities': {}, 'resume_ids': []})
    calls = []
    monkeypatch.setattr(deploy.subprocess, 'check_output', lambda *a, **kw: names)
    monkeypatch.setattr(deploy.subprocess, 'run', lambda args, **kw: calls.append(args))
    queue.restore_service()
    assert calls == expected
    assert queue.path.exists()


@pytest.mark.parametrize('jobs', [[], [{'name': 'Web / UI compatibility', 'conclusion': 'success', 'steps': []}],
    [{'name': 'Web / UI compatibility', 'conclusion': 'success', 'steps': [{'name': '驗證部署提交', 'conclusion': 'skipped'}]}],
    [{'name': 'Web / UI compatibility', 'conclusion': 'success', 'steps': [{'name': '驗證部署提交', 'conclusion': 'failure'}]}]])
def test_ci_requires_successful_checked_out_revision_proof(monkeypatch, jobs):
    def output(args, **kwargs):
        return json.dumps({'jobs': jobs}) if '/jobs?' in args[-1] else json.dumps(dict(
            head_sha='abc123', status='completed', conclusion='success', path='.github/workflows/web-check.yml'))
    monkeypatch.setattr(deploy.subprocess, 'check_output', output)
    with pytest.raises(RuntimeError, match='checked-out'):
        deploy.check_ci('abc123', '123')


def successful_ci_jobs():
    return json.dumps({'jobs': [{'name': 'Web / UI compatibility', 'conclusion': 'success',
        'steps': [{'name': '驗證部署提交', 'conclusion': 'success'}]}]})


def test_revision_guard_accepts_descendant_and_rejects_older_or_unknown(deployment_worktree):
    main, linked = deployment_worktree
    old = subprocess.check_output(['git', '-C', str(linked), 'rev-parse', 'HEAD'], text=True).strip()
    (linked / 'new').write_text('new')
    subprocess.run(['git', '-C', str(linked), 'add', 'new'], check=True)
    subprocess.run(['git', '-C', str(linked), '-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                    'commit', '-m', 'new'], check=True, capture_output=True)
    new = subprocess.check_output(['git', '-C', str(linked), 'rev-parse', 'HEAD'], text=True).strip()
    deploy.check_deployment_revision('uav-downloader:' + old, new)
    with pytest.raises(RuntimeError, match='ancestor'):
        deploy.check_deployment_revision('uav-downloader:' + new, old)
    with pytest.raises(RuntimeError, match='unknown'):
        deploy.check_deployment_revision('unknown:latest', new)
    deploy.check_deployment_revision('uav-downloader:' + new, old, allow_rollback=True)


def test_locked_installer_refuses_changed_running_image(monkeypatch, tmp_path):
    import sys
    calls = []
    def output(args, **kw):
        if args[:3] == ['docker', 'ps', '-a']:
            return 'uav-downloader\n'
        if args[:2] == ['docker', 'inspect']:
            return 'uav-downloader:' + 'b' * 40
        raise AssertionError(args)
    monkeypatch.setattr(deploy.subprocess, 'check_output', output)
    monkeypatch.setattr(deploy.subprocess, 'run', lambda args, **kw: calls.append(args))
    monkeypatch.setattr(sys, 'argv', ['installer', str(tmp_path), 'uav-downloader:' + 'c' * 40,
                                     '192.0.2.10', '8080', '', '0', '', '{}',
                                     'uav-downloader:' + 'a' * 40])
    with pytest.raises(RuntimeError, match='changed'):
        exec(deploy.REMOTE_INSTALL, {})
    assert not calls
    assert not (tmp_path / '.deployment-queue.json').exists()


def test_locked_installer_checks_ci_image_before_queue_pause(monkeypatch, tmp_path):
    calls = []
    old = 'uav-downloader:' + 'a' * 40
    def output(args, **kw):
        if args[:3] == ['docker', 'ps', '-a']:
            return 'uav-downloader\n'
        if args[:3] == ['docker', 'image', 'inspect']:
            return 'sha256:' + 'c' * 64
        if args[:2] == ['docker', 'inspect']:
            return old
        raise AssertionError(args)
    monkeypatch.setattr(deploy.subprocess, 'check_output', output)
    monkeypatch.setattr(deploy.subprocess, 'run', lambda args, **kw: calls.append(args))
    monkeypatch.setattr(sys, 'argv', ['installer', str(tmp_path), 'uav-downloader:'+'b'*40,
        '192.0.2.10', '8080', '', '1', '', '{}', old, 'sha256:'+'d'*64])
    with pytest.raises(RuntimeError, match='image ID mismatch'):
        exec(deploy.REMOTE_INSTALL, {})
    assert not calls
    assert not (tmp_path / '.deployment-queue.json').exists()


def test_running_container_image_identity_mismatch_rolls_back(monkeypatch, tmp_path):
    import io
    import urllib.request
    from types import SimpleNamespace
    calls = []
    expected = 'sha256:' + 'a' * 64
    def output(args, **kw):
        if args[:3] == ['docker', 'ps', '-a']:
            return 'uav-downloader\n'
        if args[:3] == ['docker', 'image', 'inspect']:
            return expected
        if '--format' in args:
            return 'app:old'
        return json.dumps([{'State': {'Running': True}, 'Config': {'Image': 'app:new'}, 'Image': 'sha256:'+'b'*64}])
    monkeypatch.setattr(deploy.subprocess, 'check_output', output)
    monkeypatch.setattr(deploy.subprocess, 'run', lambda args, **kw: calls.append(args) or SimpleNamespace(returncode=0))
    monkeypatch.setattr(urllib.request, 'build_opener', lambda *a: SimpleNamespace(open=lambda *a, **kw: io.BytesIO(b'{"status":"ok"}')))
    monkeypatch.setattr(sys, 'argv', ['installer', str(tmp_path), 'app:new', '192.0.2.10', '8080', '', '1', '', '{"/":"expected"}', 'app:old', expected])
    with pytest.raises(RuntimeError, match='revision mismatch'):
        exec(deploy.REMOTE_INSTALL.replace('        queue.pause()', '        pass'), {})
    assert calls[-3:] == [['docker', 'rm', '-f', 'uav-downloader'],
                          ['docker', 'rename', 'uav-downloader-previous', 'uav-downloader'],
                          ['docker', 'start', 'uav-downloader']]


@pytest.mark.parametrize('private_https', [False, True])
def test_preflight_observes_without_writing_and_aggregates_unknown_status(monkeypatch, tmp_path, capsys, private_https):
    import io
    import urllib.error
    import urllib.request
    from types import SimpleNamespace
    staging = tmp_path / 'staging'
    staging.mkdir()
    (tmp_path / 'config').mkdir()
    (tmp_path / 'config' / 'ui_prefs.json').write_text(json.dumps({'staging_dir': str(staging)}))
    (tmp_path / '.deployment-queue.json').write_text(json.dumps({'resume_ids': ['secret']}))
    info = [{'Config': {'Image': 'uav-downloader:' + 'a' * 40},
             'HostConfig': {'PortBindings': {'8080/tcp': [{'HostIp': '127.0.0.1', 'HostPort': '8080'}]}},
             'Mounts': [
        {'Source': str(staging), 'Destination': str(staging), 'RW': True}]}]
    monkeypatch.setattr(deploy.subprocess, 'check_output', lambda args, **kw:
        json.dumps(info) if 'inspect' in args else 'uav-downloader\n')
    def open_url(request, **kwargs):
        url = request.full_url if isinstance(request, urllib.request.Request) else request
        if url.endswith('/api/duplicates/login'):
            body = json.dumps({'error': '請輸入 NAS 帳號及密碼'}).encode()
            raise urllib.error.HTTPError(url, 400, '', {}, io.BytesIO(body))
        response = io.BytesIO(b'{"status":"ok"}' if url.endswith('/api/status')
                              else b'{"tasks":[{"status":"pending","url":"secret"},{"status":"private"}]}')
        response.geturl = lambda: url
        return response
    monkeypatch.setattr(urllib.request, 'build_opener', lambda *a: SimpleNamespace(open=open_url))
    argv = ['preflight', str(tmp_path), '127.0.0.1', '8080', str(staging)]
    if private_https:
        for name, key in [('recycle-proxy.env', 'UAV_RECYCLE_HTTPS_PROXY_KEY'),
                          ('recycle-daemon.env', 'UAV_DAEMON_TOKEN')]:
            path = tmp_path / name
            path.write_text(key + '=' + 'x' * 32)
            path.chmod(0o600)
        argv.append(json.dumps({'https_origin': 'https://app.example.com', 'https_proxy_port': 18081}))
    monkeypatch.setattr(sys, 'argv', argv)
    before = sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob('*'))
    exec(deploy.REMOTE_PREFLIGHT, {})
    result = json.loads(capsys.readouterr().out)
    assert result['queue'] == {'pending': 1, 'unknown': 1}
    assert result['recovery_pending'] == 1 and result['journal'] and result['mount'] == 'mounted' and result['source'] == 'present'
    assert result['available_bytes'] > 0
    if private_https:
        assert result['https'] == 'passed'
    assert sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob('*')) == before


def test_preflight_command_needs_no_git_or_ci(monkeypatch):
    monkeypatch.setattr(sys, 'argv', ['deploy_remote.py', '--preflight'])
    monkeypatch.setattr(deploy, 'load_config', lambda: dict(host='192.0.2.10', user='operator', port=8080, remote_dir='/service'))
    calls = []
    monkeypatch.setattr(deploy, 'remote_preflight', lambda ssh, config: calls.append((ssh, config)))
    monkeypatch.setattr(deploy, 'repository_preflight', lambda image: {'open_prs': 'not_needed'})
    deploy.main()
    assert len(calls) == 1


@pytest.mark.parametrize('existing,planned,expected', [
    (False, True, 'first deployment'),
    (True, False, 'missing current mount'),
    (True, True, 'missing current mount; planned change'),
])
def test_preflight_distinguishes_first_deployment_and_mount_changes(monkeypatch, tmp_path, capsys, existing, planned, expected):
    import urllib.request
    from types import SimpleNamespace
    (tmp_path / 'config').mkdir()
    (tmp_path / 'config' / 'ui_prefs.json').write_text(json.dumps({'staging_dir': '/missing/current'}))
    info = [{'Config': {'Image': 'app:test'}, 'Mounts': []}]
    monkeypatch.setattr(deploy.subprocess, 'check_output', lambda args, **kw:
        json.dumps(info) if 'inspect' in args else ('uav-downloader\n' if existing else ''))
    def unavailable(*args, **kwargs):
        raise OSError('private URL')
    monkeypatch.setattr(urllib.request, 'build_opener', lambda *a: SimpleNamespace(open=unavailable))
    monkeypatch.setattr(sys, 'argv', ['preflight', str(tmp_path), '127.0.0.1', '8080', '/missing/new' if planned else ''])
    exec(deploy.REMOTE_PREFLIGHT, {})
    output = capsys.readouterr().out
    result = json.loads(output)
    assert result['mount'] == expected and result['source'] == 'missing'
    assert result['queue'] == ('unavailable' if existing else None)
    assert 'private URL' not in output


@pytest.mark.parametrize('planned,read_only', [(False, False), (True, False), (False, True)])
def test_preflight_resolves_deepest_covering_mount_and_statuses(monkeypatch, tmp_path, capsys, planned, read_only):
    import io
    import urllib.request
    from types import SimpleNamespace
    (tmp_path / 'config').mkdir()
    mount_target = tmp_path / 'target'
    configured = str(mount_target / 'staging')
    (tmp_path / 'config' / 'ui_prefs.json').write_text(json.dumps({'staging_dir': configured}))
    source = tmp_path / 'actual'
    (source / 'staging').mkdir(parents=True)
    info = [{'Config': {'Image': 'app:test'}, 'Mounts': [
        {'Source': '/wrong', 'Destination': '/', 'RW': True},
        {'Source': str(source), 'Destination': str(mount_target), 'RW': not read_only}]}]
    monkeypatch.setattr(deploy.subprocess, 'check_output', lambda args, **kw:
        json.dumps(info) if 'inspect' in args else 'uav-downloader\n')
    statuses = ['publishing', 'subtitles', 'pausing', 'cancelling']
    payload = json.dumps({'tasks': [{'status': value} for value in statuses]}).encode()
    monkeypatch.setattr(urllib.request, 'build_opener', lambda *a: SimpleNamespace(open=lambda *a, **kw: io.BytesIO(payload)))
    monkeypatch.setattr(sys, 'argv', ['preflight', str(tmp_path), '127.0.0.1', '8080', configured if planned else ''])
    exec(deploy.REMOTE_PREFLIGHT, {})
    result = json.loads(capsys.readouterr().out)
    assert result['mounted_source'] == str(source / 'staging')
    if planned:
        assert result['source'] == 'missing' and result['available_bytes'] is None
    else:
        assert result['source'] == 'present' and result['available_bytes'] > 0
    assert result['mount'] == ('mounted read-only' if read_only else 'mounted') + ('; planned change' if planned else '')
    assert result['queue'] == {status: 1 for status in statuses}


def test_preflight_reports_exact_read_only_mount(monkeypatch, tmp_path, capsys):
    import urllib.request
    from types import SimpleNamespace
    (tmp_path / 'config').mkdir()
    (tmp_path / 'config' / 'ui_prefs.json').write_text(json.dumps({'staging_dir': str(tmp_path)}))
    info = [{'Config': {'Image': 'app:test'}, 'Mounts': [
        {'Source': str(tmp_path), 'Destination': str(tmp_path), 'RW': False}]}]
    monkeypatch.setattr(deploy.subprocess, 'check_output', lambda args, **kw:
        json.dumps(info) if 'inspect' in args else 'uav-downloader\n')
    monkeypatch.setattr(urllib.request, 'build_opener', lambda *a: SimpleNamespace(open=lambda *a, **kw: (_ for _ in ()).throw(OSError())))
    monkeypatch.setattr(sys, 'argv', ['preflight', str(tmp_path), '127.0.0.1', '8080', str(tmp_path)])
    exec(deploy.REMOTE_PREFLIGHT, {})
    assert json.loads(capsys.readouterr().out)['mount'] == 'mounted read-only'


def test_repository_preflight_finds_descendants_excludes_predecessor(monkeypatch, tmp_path):
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=tmp_path, text=True).strip()
    subprocess.run(['git', 'init', '-b', 'master', str(tmp_path)], check=True, capture_output=True)
    git('config', 'user.name', 'Test')
    git('config', 'user.email', 'test@example.invalid')
    def commit(name):
        (tmp_path / name).write_text(name)
        git('add', name)
        git('commit', '-m', name)
        return git('rev-parse', 'HEAD')
    predecessor = commit('base')
    git('branch', 'old')
    git('checkout', '-b', 'deployed')
    ancestor1 = commit('ancestor1')
    ancestor2 = commit('ancestor2')
    deployed = commit('deployed')
    successor = commit('successor')
    git('checkout', '-b', 'unrelated', predecessor)
    unrelated = commit('unrelated')
    unrelated_child = commit('unrelated_child')
    git('checkout', 'master')
    master = commit('master')
    git('remote', 'add', 'origin', str(tmp_path))
    monkeypatch.setattr(deploy, 'ROOT', tmp_path)
    original = subprocess.check_output
    def output(args, **kwargs):
        if args[:3] == ['gh', 'pr', 'list']:
            return json.dumps([{'number': 1, 'headRefName': 'old', 'baseRefName': 'master', 'headRefOid': predecessor},
                               {'number': 4, 'headRefName': 'ancestor1', 'baseRefName': 'master', 'headRefOid': ancestor1},
                               {'number': 5, 'headRefName': 'ancestor2', 'baseRefName': 'ancestor1', 'headRefOid': ancestor2},
                               {'number': 6, 'headRefName': 'unrelated', 'baseRefName': 'master', 'headRefOid': unrelated},
                               {'number': 7, 'headRefName': 'unrelated_child', 'baseRefName': 'unrelated', 'headRefOid': unrelated_child},
                               {'number': 2, 'headRefName': 'deployed', 'baseRefName': 'master', 'headRefOid': deployed},
                               {'number': 3, 'headRefName': 'successor', 'baseRefName': 'deployed', 'headRefOid': successor}])
        return original(args, **kwargs)
    monkeypatch.setattr(deploy.subprocess, 'check_output', output)
    result = deploy.repository_preflight('uav-downloader:' + deployed)
    assert result['origin_master'] == result['local_head'] == master
    assert result['deployed_on_master'] is False and result['deployed_on_head'] is False
    assert [pr['number'] for pr in result['open_prs']] == [4, 5, 2, 3]
    assert result['master_on_head'] is True
    assert result['open_prs'][-1]['ancestor_prs'] == [4, 5, 2]
    assert deploy.repository_preflight('uav-downloader:' + predecessor)['open_prs'] == 'not_needed'


def test_success_receipt_uses_verified_queue_and_probe(monkeypatch, tmp_path, capsys):
    import io
    from types import SimpleNamespace
    import urllib.request
    storage = {'staging': 'skipped', 'nas': 'passed', 'nas_mp4': 'passed'}
    def run(args, **kwargs):
        if args[:2] == ['docker', 'exec'] and args[2] == 'uav-downloader':
            return SimpleNamespace(returncode=0, stdout='STORAGE_RESULT: ' + json.dumps(storage) + '\n')
        return SimpleNamespace(returncode=0)
    def output(args, **kwargs):
        if args[:3] == ['docker', 'ps', '-a']:
            return 'uav-downloader\n'
        if args[:3] == ['docker', 'inspect', 'uav-downloader']:
            return 'old-image'
        if args[:3] == ['docker', 'image', 'inspect']:
            return 'sha256:test'
        return ''
    def open_url(request, **kwargs):
        url = request.full_url if hasattr(request, 'full_url') else request
        return io.BytesIO(b'{"tasks":[]}' if url.endswith('/api/download/tasks') else b'{"status":"ok"}')
    monkeypatch.setattr(deploy.subprocess, 'run', run)
    monkeypatch.setattr(deploy.subprocess, 'check_output', output)
    monkeypatch.setattr(urllib.request, 'build_opener', lambda *a: SimpleNamespace(open=open_url))
    monkeypatch.setattr(sys, 'argv', ['installer', str(tmp_path), 'uav-downloader:' + 'a' * 40,
        '192.0.2.10', '8080', '', '1', '', '{}', 'old-image', 'sha256:test', '123',
        'https://github.com/example/repo/actions/runs/123'])
    exec(deploy.REMOTE_INSTALL, {})
    lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith('Deployment receipt: ')]
    assert len(lines) == 1
    receipt = json.loads(lines[0].split(': ', 1)[1])
    assert receipt['revision'] == 'a' * 40 and receipt['storage'] == storage
    assert receipt['queue'] == {'identity_verified': True, 'counts_before_resume': {}, 'resume_requested': 0, 'recovery_pending': False}
    assert receipt['ci']['run_id'] == '123' and receipt['health'] == 'passed'


@pytest.mark.parametrize('mode', ['--preflight', '--recover-queue'])
def test_artifact_zip_rejected_for_non_deployment_modes(monkeypatch, mode, tmp_path):
    monkeypatch.setattr(sys, 'argv', ['deploy_remote.py', mode, '--artifact-zip', str(tmp_path / 'artifact.zip')])
    with pytest.raises(SystemExit) as exc:
        deploy.main()
    assert exc.value.code == 2


def test_recycle_env_snapshot_is_used_without_exposing_token(monkeypatch, tmp_path, capsys):
    import io
    import os
    from types import SimpleNamespace
    import urllib.request

    env = tmp_path / 'recycle-admin.env'
    env.write_text('UAV_RECYCLE_ADMIN_TOKEN=test_private_token\n')
    env.chmod(0o600)
    calls = []
    def run(args, **kwargs):
        if args[:2] == ['docker', 'run']:
            env.write_text('UAV_RECYCLE_ADMIN_TOKEN=replaced_after_validation\n')
            descriptor = kwargs['pass_fds'][0]
            assert args[args.index('--env-file') + 1] == f'/proc/self/fd/{descriptor}'
            assert os.pread(descriptor, 4096, 0) == b'UAV_RECYCLE_ADMIN_TOKEN=test_private_token\n'
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout='')
    monkeypatch.setattr(deploy.subprocess, 'run', run)
    monkeypatch.setattr(deploy.subprocess, 'check_output', lambda *a, **kw: '')
    monkeypatch.setattr(urllib.request, 'build_opener', lambda *a: SimpleNamespace(
        open=lambda *a, **kw: io.BytesIO(b'{"status":"ok"}')))
    monkeypatch.setattr(sys, 'argv', ['installer', str(tmp_path), 'app:test', '192.0.2.10', '8080', ''])
    exec(deploy.REMOTE_INSTALL, {})
    assert any(args[:2] == ['docker', 'run'] for args in calls)
    assert all('test_private_token' not in str(args) for args in calls)
    assert 'test_private_token' not in capsys.readouterr().out


@pytest.mark.parametrize('kind', ['symlink', 'permissions', 'owner', 'directory', 'fifo', 'empty', 'extra', 'duplicate', 'invalid'])
def test_recycle_env_invalid_stops_before_service_changes(monkeypatch, tmp_path, kind, capsys):
    import os
    from types import SimpleNamespace

    env = tmp_path / 'recycle-admin.env'
    if kind == 'directory':
        env.mkdir()
    elif kind == 'fifo':
        os.mkfifo(env, 0o600)
    elif kind == 'symlink':
        target = tmp_path / 'target'
        target.write_text('UAV_RECYCLE_ADMIN_TOKEN=test_private_token\n')
        target.chmod(0o600)
        env.symlink_to(target)
    else:
        values = {'permissions': 'UAV_RECYCLE_ADMIN_TOKEN=test_private_token\n',
                  'owner': 'UAV_RECYCLE_ADMIN_TOKEN=test_private_token\n',
                  'empty': 'UAV_RECYCLE_ADMIN_TOKEN=\n',
                  'extra': 'UAV_RECYCLE_ADMIN_TOKEN=test_private_token\nEXTRA=value\n',
                  'duplicate': 'UAV_RECYCLE_ADMIN_TOKEN=test_private_token\nUAV_RECYCLE_ADMIN_TOKEN=other\n',
                  'invalid': 'UAV_RECYCLE_ADMIN_TOKEN=invalid value\n'}
        env.write_text(values[kind])
        env.chmod(0o644 if kind == 'permissions' else 0o600)
    if kind == 'owner':
        monkeypatch.setattr(os, 'geteuid', lambda: -1)
    calls = []
    monkeypatch.setattr(deploy.subprocess, 'run', lambda args, **kwargs: calls.append(args) or SimpleNamespace(returncode=0))
    monkeypatch.setattr(deploy.subprocess, 'check_output', lambda *args, **kwargs: '')
    monkeypatch.setattr(sys, 'argv', ['installer', str(tmp_path), 'app:test', '192.0.2.10', '8080', ''])
    with pytest.raises((ValueError, OSError)):
        exec(deploy.REMOTE_INSTALL, {})
    assert not any(args[:2] in (['docker', 'run'], ['docker', 'stop'], ['docker', 'rename']) for args in calls)
    assert 'test_private_token' not in capsys.readouterr().out


def test_proxy_and_daemon_keys_are_loaded_from_separate_private_files(monkeypatch, tmp_path):
    import io
    import os
    import urllib.request
    from types import SimpleNamespace
    for name, value in [('recycle-proxy.env', 'UAV_RECYCLE_HTTPS_PROXY_KEY=' + 'p' * 32),
                        ('recycle-daemon.env', 'UAV_DAEMON_TOKEN=' + 'd' * 32)]:
        path = tmp_path / name
        path.write_text(value + '\n')
        path.chmod(0o600)
    captured = []
    def run(args, **kwargs):
        if args[:2] == ['docker', 'run']:
            captured.extend(os.pread(fd, 1024, 0) for fd in kwargs['pass_fds'])
            assert args.count('--env-file') == 2
        return SimpleNamespace(returncode=0, stdout='')
    monkeypatch.setattr(deploy.subprocess, 'run', run)
    monkeypatch.setattr(deploy.subprocess, 'check_output', lambda *args, **kwargs: '')
    monkeypatch.setattr(urllib.request, 'build_opener', lambda *args: SimpleNamespace(
        open=lambda *args, **kwargs: io.BytesIO(b'{"status":"ok"}')))
    monkeypatch.setattr(sys, 'argv', ['installer', str(tmp_path), 'app:test', '192.0.2.10', '8080', ''])
    exec(deploy.REMOTE_INSTALL, {})
    assert captured == [b'UAV_RECYCLE_HTTPS_PROXY_KEY=' + b'p' * 32 + b'\n',
                        b'UAV_DAEMON_TOKEN=' + b'd' * 32 + b'\n']


@pytest.mark.parametrize('case', ['success', 'broken_proxy', 'missing_daemon', 'client_disconnect'])
def test_https_migration_restores_queue_at_the_serving_address(monkeypatch, tmp_path, case):
    import io
    from types import SimpleNamespace
    import urllib.error
    import urllib.request

    for name, key in [('recycle-proxy.env', 'UAV_RECYCLE_HTTPS_PROXY_KEY'),
                      ('recycle-daemon.env', 'UAV_DAEMON_TOKEN')]:
        if case == 'missing_daemon' and name == 'recycle-daemon.env':
            continue
        path = tmp_path / name
        path.write_text(key + '=' + 'm' * 32)
        path.chmod(0o600)
    docker_calls, urls = [], []
    old_address = 'http://192.0.2.10:8080'
    new_address = 'http://127.0.0.1:8080'
    origin = 'https://app.example.com'
    storage = {'nas': 'passed'}

    def output(args, **kwargs):
        if args[:3] == ['docker', 'ps', '-a']:
            return 'uav-downloader\n'
        if args[:3] == ['docker', 'image', 'inspect']:
            return 'sha256:test'
        if '--format' in args:
            return 'app:old'
        return json.dumps([{'HostConfig': {'PortBindings': {
            '8080/tcp': [{'HostIp': '192.0.2.10', 'HostPort': '8080'}]}}}])

    def open_url(request, **kwargs):
        url = request.full_url if isinstance(request, urllib.request.Request) else request
        urls.append(url)
        if url.endswith('/api/duplicates/login'):
            assert request.get_header('Origin') == origin
            assert request.get_header('Host') == 'app.example.com'
            status = 403 if case == 'broken_proxy' else 400
            body = json.dumps({'error': '請輸入 NAS 帳號及密碼'}).encode()
            raise urllib.error.HTTPError(url, status, '', {}, io.BytesIO(body))
        body = b'{"tasks":[]}' if url.endswith('/api/download/tasks') else b'{"status":"ok"}'
        response = io.BytesIO(body)
        response.geturl = lambda: url
        return response

    def run(args, **kwargs):
        docker_calls.append(args)
        return SimpleNamespace(returncode=0, stdout='STORAGE_RESULT: ' + json.dumps(storage) + '\n')

    monkeypatch.setattr(deploy.subprocess, 'check_output', output)
    monkeypatch.setattr(deploy.subprocess, 'run', run)
    monkeypatch.setattr(urllib.request, 'build_opener', lambda *args: SimpleNamespace(open=open_url))
    options = json.dumps({'https_origin': origin, 'https_proxy_port': 18081})
    monkeypatch.setattr(sys, 'argv', ['installer', str(tmp_path), 'app:new', '192.0.2.10', '8080',
                                     '', '1', '', '{}', 'app:old', 'sha256:test', '123', '', options])
    if case == 'missing_daemon':
        with pytest.raises(ValueError, match='Missing private HTTPS configuration'):
            exec(deploy.REMOTE_INSTALL, {})
        assert not urls and not docker_calls
        return
    reader, writer = os.pipe()
    if case == 'success':
        os.write(writer, b'pass\n')
    os.close(writer)
    with os.fdopen(reader) as client:
        monkeypatch.setattr(sys, 'stdin', client)
        if case in ('broken_proxy', 'client_disconnect'):
            detail = 'Trusted proxy' if case == 'broken_proxy' else 'Client HTTPS verification failed'
            with pytest.raises(RuntimeError, match=detail):
                exec(deploy.REMOTE_INSTALL, {})
        else:
            exec(deploy.REMOTE_INSTALL, {})
    if case != 'success':
        assert docker_calls[-1] == ['docker', 'start', 'uav-downloader']
    run_call = next(args for args in docker_calls if args[:2] == ['docker', 'run'])
    assert run_call[run_call.index('-p') + 1] == '127.0.0.1:8080:8080'
    assert urls[0] == old_address + '/api/download/tasks'
    assert urls[-1] == (new_address if case == 'success' else old_address) + '/api/download/tasks'
    assert not (tmp_path / '.deployment-queue.json').exists()


@pytest.mark.parametrize('client_ok', [True, False])
def test_https_client_holds_ssh_open_until_verification(monkeypatch, tmp_path, capsys, client_ok):
    ssh = tmp_path / 'ssh'
    ssh.write_text('#!/bin/sh\nexec sh -c "$1"\n')
    ssh.chmod(0o755)
    remote = f'''import sys
print({deploy.CLIENT_HTTPS_CHECK!r}, flush=True)
if sys.stdin.readline().strip() != 'pass':
    print('Rollback from client failure')
    sys.exit(1)
print('Candidate accepted')
'''
    monkeypatch.setattr(deploy, 'REMOTE_INSTALL', remote)
    def verify(url, origin):
        assert url == origin == 'https://app.example.com'
        if not client_ok:
            raise OSError('TLS unavailable')
    monkeypatch.setattr(deploy, 'probe_https', verify)
    if client_ok:
        deploy.install_remote([str(ssh)], [], 'https://app.example.com')
        assert 'Candidate accepted' in capsys.readouterr().out
    else:
        with pytest.raises(RuntimeError, match='Client HTTPS and NAS login validation failed'):
            deploy.install_remote([str(ssh)], [], 'https://app.example.com')
        assert 'Rollback from client failure' in capsys.readouterr().out


def test_old_image_cleanup_protects_containers_and_other_tags(monkeypatch):
    from types import SimpleNamespace
    old, used, shared, current, candidate = (char * 40 for char in 'abcde')
    tag = lambda revision: 'uav-downloader:' + revision
    entries = [
        {'Repository': 'uav-downloader', 'Tag': rev, 'ID': image_id}
        for rev, image_id in [(old, 'id-old'), (used, 'id-used'), (shared, 'id-current'),
                              (current, 'id-current'), (candidate, 'id-candidate')]
    ] + [{'Repository': 'other', 'Tag': old, 'ID': 'other'},
         {'Repository': 'uav-downloader', 'Tag': 'latest', 'ID': 'latest'}]
    calls = []
    def output(args, **kwargs):
        if args[1:4] == ['ps', '-a', '--format']:
            return 'uav-downloader\nuav-downloader-previous\n'
        if args[1:3] == ['inspect', 'uav-downloader']:
            return tag(current)
        if args[1:3] == ['ps', '-aq']:
            return 'container-id\n'
        if args[1] == 'inspect':
            return json.dumps([{'Image': 'id-used', 'Config': {'Image': tag(used)}}])
        if args[1:3] == ['image', 'ls']:
            return '\n'.join(map(json.dumps, entries))
        raise AssertionError(args)
    monkeypatch.setattr(subprocess, 'check_output', output)
    monkeypatch.setattr(subprocess, 'run', lambda args, **kwargs: calls.append(args) or SimpleNamespace(returncode=0))
    exec(deploy.REMOTE_IMAGE_CLEANUP, {'subprocess': subprocess, 'json': json, 're': __import__('re'), 'ancestors': {old, used, shared, candidate}, 'candidate': tag(candidate), 'current': tag(current)})
    assert calls == [['docker', 'image', 'rm', '--no-prune', tag(old)]]


def test_archive_load_occurs_inside_deployment_lock():
    code = deploy.REMOTE_INSTALL
    assert code.index('queue.lock()') < code.index('exec(CLEANUP_SOURCE)') < code.index("subprocess.Popen(['docker', 'load']")
    assert code.index("subprocess.Popen(['docker', 'load']") < code.index("queue.pause()")
    assert code.index("Loaded CI image ID mismatch") < code.index("queue.pause()")


def test_incomplete_archive_stops_before_queue_pause(monkeypatch, tmp_path):
    import io
    from types import SimpleNamespace
    monkeypatch.setattr(sys, 'argv', ['installer', str(tmp_path), 'candidate', 'host', '8080', '', '1', '', '{}', '-', 'id', '123', '', '{}', '10'])
    monkeypatch.setattr(sys, 'stdin', io.TextIOWrapper(io.BytesIO(b'short')))
    monkeypatch.setattr(subprocess, 'check_output', lambda *args, **kwargs: '')
    process = SimpleNamespace(stdin=io.BytesIO(), wait=lambda: 0)
    monkeypatch.setattr(subprocess, 'Popen', lambda *args, **kwargs: process)
    with pytest.raises(RuntimeError, match='archive stream ended early'):
        exec(deploy.REMOTE_INSTALL.replace('ANCESTORS_SOURCE', '[]'), {})


@pytest.mark.parametrize('private', [False, True])
def test_archive_stream_keeps_https_ack_separate(monkeypatch, tmp_path, private, capsys):
    ssh = tmp_path / 'ssh'
    ssh.write_text('#!/bin/sh\nexec sh -c "$1"\n')
    ssh.chmod(0o755)
    archive = tmp_path / 'image.tar'
    archive.write_bytes(b'archive\nbytes')
    monkeypatch.setattr(deploy, 'REMOTE_INSTALL', f'''import sys
assert sys.stdin.buffer.read(int(sys.argv[-1])) == b'archive\\nbytes'
if {private!r}:
    print({deploy.CLIENT_HTTPS_CHECK!r}, flush=True)
    assert sys.stdin.readline().strip() == 'pass'
print('stream accepted', flush=True)
''')
    monkeypatch.setattr(deploy, 'probe_https', lambda *args: None)
    deploy.install_remote([str(ssh)], [], 'https://app.example.com' if private else None, archive)
    assert 'stream accepted' in capsys.readouterr().out


def test_failed_docker_load_stops_before_queue_pause(monkeypatch, tmp_path):
    import io
    from types import SimpleNamespace
    monkeypatch.setattr(sys, 'argv', ['installer', str(tmp_path), 'candidate', 'host', '8080', '', '1', '', '{}', '-', 'id', '123', '', '{}', '5'])
    monkeypatch.setattr(sys, 'stdin', io.TextIOWrapper(io.BytesIO(b'bytes')))
    monkeypatch.setattr(subprocess, 'check_output', lambda *args, **kwargs: '')
    monkeypatch.setattr(subprocess, 'Popen', lambda *args, **kwargs: SimpleNamespace(stdin=io.BytesIO(), wait=lambda: 1))
    with pytest.raises(RuntimeError, match='Docker image load failed'):
        exec(deploy.REMOTE_INSTALL.replace('ANCESTORS_SOURCE', '[]'), {})


def test_short_local_archive_closes_ssh_input(monkeypatch, tmp_path):
    from types import SimpleNamespace
    ssh = tmp_path / 'ssh'
    ssh.write_text('#!/bin/sh\nexec timeout 5s sh -c "$1"\n')
    ssh.chmod(0o755)
    archive = tmp_path / 'image.tar'
    archive.write_bytes(b'short')
    changed = SimpleNamespace(stat=lambda: SimpleNamespace(st_size=10), open=archive.open)
    acknowledged = tmp_path / 'received-eof'
    monkeypatch.setattr(deploy, 'REMOTE_INSTALL', f'''import pathlib, sys
data = sys.stdin.buffer.read(int(sys.argv[-1]))
pathlib.Path({str(acknowledged)!r}).write_bytes(data)
''')
    with pytest.raises(RuntimeError, match='archive changed during upload'):
        deploy.install_remote([str(ssh)], [], 'https://app.example.com', changed)
    assert acknowledged.read_bytes() == b'short'


def test_preview_requires_confirmed_live_ancestor():
    from preview_web import preview_revisions

    record = {'deployed': 'a' * 40, 'local_head': 'b' * 40, 'deployed_on_head': True}
    line = lambda value: 'Repository preflight: ' + json.dumps(value)
    assert preview_revisions(line(record)) == ('a' * 40, 'b' * 40)
    for state in (False, None):
        with pytest.raises(ValueError, match='未確認包含線上版'):
            preview_revisions(line(dict(record, deployed_on_head=state)))
    with pytest.raises(ValueError, match='無法確認線上版本'):
        preview_revisions('')
