import threading
from unittest.mock import patch

from uav_downloader.daemon.duplicate_http import DuplicateService
from uav_downloader.daemon.duplicate_index import DuplicateIndex


def test_scan_selected_scope_and_reject_escape(tmp_path):
    root = tmp_path / 'videos'
    (root / 'selected').mkdir(parents=True)
    (root / 'selected' / 'ABP-123.mp4').write_bytes(b'one')
    (root / 'other').mkdir()
    (root / 'other' / 'ABP-123.mp4').write_bytes(b'two')
    service = DuplicateService(DuplicateIndex(tmp_path / 'db.sqlite'), None)
    with patch.object(service, 'roots', return_value=[{'id': 'download', 'label': str(root)}]):
        service.start('scan', 'download', scopes=['selected'])
        for thread in threading.enumerate():
            if thread is not threading.current_thread() and thread.daemon:
                thread.join(timeout=5)
        assert service.status['state'] == 'completed'
        assert len(service.index.lookup('ABP-123')) == 1
        try:
            service.start('scan', 'download', scopes=['../outside'])
            assert False, 'path escape was accepted'
        except ValueError:
            pass


def test_start_does_not_take_service_lock_while_waiting_for_nas(tmp_path, monkeypatch):
    from uav_downloader.daemon import nas
    service = DuplicateService(DuplicateIndex(tmp_path / 'db.sqlite'), None)
    original_lock = nas._lock
    attempting = threading.Event()
    class ObservedLock:
        def __enter__(self):
            if threading.current_thread() is not threading.main_thread():
                attempting.set()
            original_lock.acquire()
        def __exit__(self, *args):
            original_lock.release()
    monkeypatch.setattr(nas, '_lock', ObservedLock())
    def roots():
        with nas._lock:
            return [{'id': 'download', 'label': str(tmp_path)}]
    monkeypatch.setattr(service, 'roots', roots)
    monkeypatch.setattr(service, '_run', lambda *args: None)
    started = threading.Event()
    def scan():
        started.set()
        service.start('scan', 'download')
    with nas._lock:
        worker = threading.Thread(target=scan, daemon=True)
        worker.start()
        assert started.wait(1) and attempting.wait(1)
        assert service.lock.acquire(timeout=1)
        service.lock.release()
    worker.join(2)
    assert not worker.is_alive()


def test_recycle_requires_nas_session(tmp_path, monkeypatch):
    from unittest.mock import Mock
    import pytest
    from uav_downloader.daemon import nas

    root = tmp_path / 'videos'
    root.mkdir()
    video = root / 'ABP-123.mp4'
    video.write_bytes(b'video')
    index = DuplicateIndex(tmp_path / 'db.sqlite')
    index.record(str(video), str(root))
    row = index.lookup('ABP-123')[0]
    service = DuplicateService(index, None)
    monkeypatch.setattr(service, 'roots', lambda: [{'id': 'nas', 'label': str(root)}])
    monkeypatch.setattr(nas, 'load_settings', lambda **kw: {'mode': 'smb', 'host': 'fixed', 'share': 'share', 'directory': ''})
    with pytest.raises(PermissionError):
        service.route('POST', '/api/duplicates/recycle', {'id': row['id'], 'admin_token': 'old'})
    import time
    service.sessions['valid'] = (time.monotonic() + 60, ('smb', 'fixed', 'share', ''), {'username': 'user', 'password': 'private'})
    operation = Mock(return_value={'operation_id': 'test'})
    monkeypatch.setattr('uav_downloader.daemon.duplicate_recycle.recycle', operation)
    result = service.route('POST', '/api/duplicates/recycle', {'id': row['id'], 'token': ['identity'], 'session': 'valid'})
    assert result['operation_id'] == 'test'
    assert operation.call_args.kwargs['location'] == str(root)
    service.route('POST', '/api/duplicates/logout', {'session': 'valid'})
    with pytest.raises(PermissionError):
        service.route('POST', '/api/duplicates/recycle', {'id': row['id'], 'session': 'valid'})


def test_play_registers_existing_preview_source(tmp_path, monkeypatch):
    from uav_downloader.daemon.subtitle_files import SubtitleFileManager

    root = tmp_path / 'videos'
    root.mkdir()
    video = root / 'ABP-123.mp4'
    video.write_bytes(b'video data')
    index = DuplicateIndex(tmp_path / 'db.sqlite')
    index.record(str(video), str(root))
    files = SubtitleFileManager(state_path=tmp_path / 'sources.json')
    monkeypatch.setattr(files, '_configured_roots', lambda: [str(root)])
    service = DuplicateService(index, files)
    monkeypatch.setattr(service, 'roots', lambda: [{'id': 'download', 'label': str(root)}])
    result = service.route('POST', '/api/duplicates/play', {'id': index.lookup('ABP-123')[0]['id']})
    with files.preview_video(result['video_id']) as (path, stream):
        assert path == str(video)
        stream.seek(0)
        assert stream.read() == b'video data'


def test_lookup_keeps_existing_index_and_history_unchanged(tmp_path, monkeypatch):
    from uav_downloader.core.history import DownloadHistoryManager

    root = tmp_path / 'videos'
    root.mkdir()
    video = root / 'ABP-123.mp4'
    video.write_bytes(b'video data')
    index = DuplicateIndex(tmp_path / 'db.sqlite')
    index.record(str(video), str(root))
    mount = tmp_path / 'nas-mount'
    mount.mkdir()
    nas_copy = mount / video.name
    nas_copy.write_bytes(b'NAS copy')
    index.record(str(nas_copy), str(mount))
    history_path = tmp_path / 'history.json'
    history_path.write_text('{"entries": {}}')
    history = DownloadHistoryManager(history_path)
    service = DuplicateService(index, None)
    monkeypatch.setattr(service, 'roots', lambda: [
        {'id': 'download', 'label': str(root)}, {'id': 'nas', 'label': str(mount)},
    ])
    monkeypatch.setattr('uav_downloader.daemon.duplicate_http.get_history_manager', lambda: history)
    before = (video.read_bytes(), (tmp_path / 'db.sqlite').read_bytes(), history_path.read_bytes())
    url = 'https://example.invalid/ABP-123'
    result = service.route('POST', '/api/duplicates/lookup', {'urls': [url]})
    copies = result['matches'][url]['matches']
    assert all(copy['confirmed'] for copy in copies)
    assert {copy['root_id']: copy['location'] for copy in copies} == {'download': str(root), 'nas': str(mount)}
    assert (video.read_bytes(), (tmp_path / 'db.sqlite').read_bytes(), history_path.read_bytes()) == before


def test_lookup_without_copies_survives_missing_direct_mount(tmp_path, monkeypatch):
    from uav_downloader.daemon import nas

    service = DuplicateService(DuplicateIndex(tmp_path / 'db.sqlite'), None)
    monkeypatch.setattr(nas, 'load_settings', lambda: {
        'enabled': True, 'mode': 'direct', 'direct_path': str(tmp_path / 'missing'),
    })
    url = 'https://example.invalid/ABP-123'
    result = service.route('POST', '/api/duplicates/lookup', {'urls': [url]})
    assert result['matches'][url]['matches'] == []
    assert result['matches'][url]['skip'] is False


def test_login_uses_configured_share_and_expires_on_change(tmp_path, monkeypatch):
    import pytest
    from contextlib import contextmanager
    from types import SimpleNamespace
    from uav_downloader.daemon import nas
    service = DuplicateService(DuplicateIndex(tmp_path / 'db.sqlite'), None)
    settings = {'enabled': True, 'mode': 'smb', 'host': 'configured', 'share': 'fixed', 'directory': ''}
    seen = []
    monkeypatch.setattr(nas, 'load_settings', lambda **kwargs: dict(settings))
    monkeypatch.setattr(service, 'roots', lambda: [{'id': 'nas', 'label': 'smb://configured/fixed'}])
    @contextmanager
    def storage(config, root, **kwargs):
        seen.append(dict(config))
        yield
    monkeypatch.setattr(nas, 'open_smb_storage', storage)
    monkeypatch.setattr('uav_downloader.daemon.duplicate_http.storage_fs', lambda root: SimpleNamespace(listdir=lambda root: []))
    token = service.login({'username': 'readonly', 'password': 'synthetic'})['session']
    assert seen[0]['host'] == 'configured' and seen[0]['share'] == 'fixed'
    assert service.session_credentials(token)['username'] == 'readonly'
    with pytest.raises(ValueError):
        service.login({'username': 'readonly', 'password': 'synthetic', 'host': 'other'})
    settings['host'] = 'changed'
    with pytest.raises(PermissionError):
        service.session_credentials(token)


def test_readonly_nas_can_login_but_cannot_purge(tmp_path, monkeypatch):
    import os
    import pytest
    from uav_downloader.daemon import nas, duplicate_recycle
    host = os.environ.get('UAV_TEST_SMB_HOST')
    if not host:
        pytest.skip('requires disposable SMB test server')
    writable = {'enabled': True, 'mode': 'smb', 'host': host, 'share': 'check', 'directory': '',
                'username': 'smbtest', 'password': 'smb-ci-only'}
    readonly = dict(writable, share='read', username='smbreadonly', password='test-only-password')
    location = nas.public_destination(readonly)
    index = DuplicateIndex(tmp_path / 'db.sqlite')
    root = nas.smb_destination()
    monkeypatch.setattr(nas, '_directory', lambda: tmp_path)
    with nas.open_smb_storage(writable, root) as fs:
        video = os.path.join(root, 'ABP-998.mp4')
        with fs.open(video, 'wb') as stream:
            stream.write(b'disposable')
        index.record(video, root, location=location)
        row = index.lookup('ABP-998')[0]
        token = duplicate_recycle.preview(index, row['id'], root, location=location)['token']
        operation = duplicate_recycle.recycle(index, row['id'], token, root, location=location)
    monkeypatch.setattr(nas, 'load_settings', lambda **kwargs: dict(readonly))
    service = DuplicateService(index, None)
    session = service.login({'username': 'smbreadonly', 'password': 'test-only-password'})['session']
    with pytest.raises(OSError):
        service.route('POST', '/api/duplicates/purge', {'root': 'nas', 'operation_id': operation['operation_id'], 'session': session})
    with nas.open_smb_storage(writable, nas.smb_destination()) as fs:
        assert fs.exists(os.path.join(fs.virtual_root, '.uav-trash', operation['operation_id'], 'video'))


def test_task_delete_validates_ownership_and_removes_only_after_smb_delete(tmp_path, monkeypatch):
    import os
    import pytest
    from uav_downloader.daemon import nas, duplicate_recycle
    from uav_downloader.daemon.download_files import DownloadFiles
    from uav_downloader.daemon.task_manager import DownloadTask, TaskManager

    host = os.environ.get('UAV_TEST_SMB_HOST')
    if not host:
        pytest.skip('requires disposable SMB test server')
    settings = {'enabled': True, 'mode': 'smb', 'host': host, 'share': 'check', 'directory': 'task-delete-fixture',
                'username': 'smbtest', 'password': 'smb-ci-only'}
    monkeypatch.setattr(nas, 'load_settings', lambda **kwargs: dict(settings))
    manager = TaskManager(state_path=tmp_path / 'tasks.json')
    service = DuplicateService(manager.duplicate_index, None, manager)
    task = DownloadTask('task_owner', 'https://example.invalid/ABP-987', nas.smb_destination(),
                        name='ÄBP-987', status='completed', nas_settings=settings)
    manager._tasks[task.task_id] = task
    path = os.path.join(task.dest, 'ÄBP-987.mp4')
    sidecar = os.path.join(task.dest, 'ÄBP-987.zh.srt')
    manifest = os.path.join(task.dest, 'ÄBP-987.uav-subtitles.json')
    translated = os.path.join(task.dest, 'ÄBP-987.zh.uav-test-2.srt')
    unrelated = os.path.join(task.dest, 'ABP-988.mp4')
    with nas.open_smb_storage(settings, task.dest) as fs:
        task.files = DownloadFiles(task.dest, task.task_id)
        for name in (path, sidecar, unrelated, manifest, translated):
            with fs.open(name, 'wb') as stream:
                stream.write(b'disposable')
        task.files.published.append(path)
        task.set_phase('完成')
        manager._save_tasks()
        location = nas.public_destination(settings)
        manager.duplicate_index.record(path, task.dest, task.url, location=location)
        body = {'task_id': task.task_id}
        preview_route = '/api/duplicates/task-delete/preview'
        delete_route = '/api/duplicates/task-delete'
        preview = service.route('POST', preview_route, body)
        assert preview['sidecars'] == ['ÄBP-987.uav-subtitles.json', 'ÄBP-987.zh.srt', 'ÄBP-987.zh.uav-test-2.srt']
        other = DownloadTask('task_other', task.url, nas.smb_destination(),
                             name='äbp-987', status='completed', nas_settings=settings)
        manager._tasks[other.task_id] = other
        with pytest.raises(ValueError, match='另有任務'):
            service.route('POST', preview_route, body)
        del manager._tasks[other.task_id]

        manager.duplicate_index.record(path, task.dest, task.url, location=location, task_id='task_other')
        with pytest.raises(ValueError, match='由此任務建立'):
            service.route('POST', preview_route, body)
        manager.duplicate_index.record(path, task.dest, task.url, location=location, task_id=task.task_id)
        manager.duplicate_index.record(path, task.dest, location=location)
        task.subtitles_only = True
        task.files = None
        assert manager.list_tasks()[0]['can_delete_output'] is True
        preview = service.route('POST', preview_route, body)
        body.update(id=preview['id'], token=preview['token'])
        with pytest.raises(PermissionError):
            service.route('POST', delete_route, body)
        body['session'] = service.login({'username': 'smbtest', 'password': 'smb-ci-only'})['session']
        manager._persistence_stopped = True
        with pytest.raises(ValueError, match='無法儲存'):
            service.route('POST', delete_route, body)
        manager._persistence_stopped = False
        with pytest.raises(ValueError, match='使用中'):
            duplicate_recycle.media_use(service.route)('POST', delete_route, body)
        assert task.task_id in manager._tasks and fs.isfile(path)

        with fs.open(sidecar, 'ab') as stream:
            stream.write(b'changed')
        with pytest.raises(ValueError, match='已變更'):
            service.route('POST', delete_route, body)
        assert task.task_id in manager._tasks and fs.isfile(path)
        body['token'] = service.route('POST', preview_route, body)['token']
        assert service.route('POST', delete_route, body) == {'success': True}
        assert all(not fs.exists(name) for name in (path, sidecar, manifest, translated))
        assert fs.isfile(unrelated)
    assert not TaskManager(state_path=tmp_path / 'tasks.json')._tasks


def test_cleanup_skips_missing_or_non_smb_nas(tmp_path, monkeypatch):
    from uav_downloader.daemon import nas
    service = DuplicateService(DuplicateIndex(tmp_path / 'db.sqlite'), None)
    monkeypatch.setattr(nas, '_directory', lambda: tmp_path)
    monkeypatch.setattr(nas, 'load_settings', lambda **kwargs: {'enabled': False, 'mode': 'smb'})
    service.cleanup_expired()
    monkeypatch.setattr(nas, 'load_settings', lambda **kwargs: {'enabled': True, 'mode': 'direct'})
    service.cleanup_expired()


def test_cleanup_stops_when_nas_settings_change_between_records(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from uav_downloader.daemon import nas, duplicate_recycle, duplicate_http

    service = DuplicateService(DuplicateIndex(tmp_path / 'db.sqlite'), None)
    settings = {'enabled': True, 'mode': 'smb', 'host': 'old', 'password': 'old-secret'}
    monkeypatch.setattr(nas, 'load_settings', lambda **kwargs: dict(settings))
    monkeypatch.setattr(duplicate_recycle, 'retention_days', lambda: 7)
    monkeypatch.setattr(duplicate_http, 'storage_fs', lambda root: SimpleNamespace(remote=True))

    @contextmanager
    def root(_root):
        yield '/synthetic', 'smb://old/share'

    def records(*args, **kwargs):
        yield {'operation_id': 'first'}
        with nas._lock:
            settings['host'] = 'new'
        yield {'operation_id': 'second'}

    deleted = []
    monkeypatch.setattr(service, 'root', root)
    monkeypatch.setattr(duplicate_recycle, 'recovery_records', records)
    monkeypatch.setattr(duplicate_recycle, 'delete_recycled', lambda root, operation, **kwargs: deleted.append(operation))
    service.cleanup_expired()
    assert deleted == ['first']


def test_cleanup_serializes_each_deletion_with_real_settings_save(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from uav_downloader.daemon import nas, duplicate_recycle, duplicate_http

    monkeypatch.setenv('CONFIG_DIR', str(tmp_path / 'config'))
    profile = dict(enabled=True, mode='smb', host='nas.test', share='video', directory='',
                   username='user', password='synthetic-secret')
    nas.save_settings(profile)
    assert nas.load_settings(secret=True) == nas.load_settings(secret=True)
    service = DuplicateService(DuplicateIndex(tmp_path / 'db.sqlite'), None)
    monkeypatch.setattr(duplicate_recycle, 'retention_days', lambda: 7)
    monkeypatch.setattr(duplicate_http, 'storage_fs', lambda root: SimpleNamespace(remote=True))

    @contextmanager
    def root(_root):
        yield '/synthetic', 'smb://nas.test/video'

    entered, release, saved = threading.Event(), threading.Event(), threading.Event()
    def delete(*args, **kwargs):
        entered.set()
        assert release.wait(3)

    monkeypatch.setattr(service, 'root', root)
    monkeypatch.setattr(duplicate_recycle, 'recovery_records', lambda *args, **kwargs: [{'operation_id': 'first'}])
    monkeypatch.setattr(duplicate_recycle, 'delete_recycled', delete)
    cleanup = threading.Thread(target=service.cleanup_expired)
    cleanup.start()
    assert entered.wait(3)
    def save():
        nas.save_settings({**profile, 'host': 'new.test'})
        saved.set()
    writer = threading.Thread(target=save)
    writer.start()
    assert not saved.wait(.1)
    release.set()
    cleanup.join(3)
    writer.join(3)
    assert not cleanup.is_alive() and not writer.is_alive() and saved.is_set()
    assert nas.load_settings(secret=True)['host'] == 'new.test'


def test_cleanup_worker_survives_unexpected_errors(tmp_path, monkeypatch):
    service = DuplicateService(DuplicateIndex(tmp_path / 'db.sqlite'), None)
    class TwoCycles:
        count = 0
        def is_set(self):
            return self.count >= 2
        def wait(self, _seconds):
            self.count += 1
        def set(self):
            self.count = 2
    service.cleanup_stop = TwoCycles()
    attempts = []
    def fail_once():
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError('synthetic failure')
    monkeypatch.setattr(service, 'cleanup_expired', fail_once)
    clock = iter((0, 3600))
    from types import SimpleNamespace
    from uav_downloader.daemon import duplicate_http
    monkeypatch.setattr(duplicate_http, 'time', SimpleNamespace(monotonic=lambda: next(clock)))
    service.start_cleanup()
    service.cleanup_thread.join(timeout=2)
    assert len(attempts) == 2
