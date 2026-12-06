import os
import threading

import pytest

from uav_downloader.daemon.duplicate_index import DuplicateIndex
from uav_downloader.daemon import duplicate_recycle as recycle


def test_recycle_rejects_replacement_and_restores_without_overwriting(tmp_path):
    root = tmp_path / 'videos'
    root.mkdir()
    path = root / 'ABP-123.mp4'
    path.write_bytes(b'original')
    index = DuplicateIndex(tmp_path / 'index.sqlite')
    index.record(str(path), str(root))
    row = index.lookup('ABP-123')[0]
    view = recycle.preview(index, row['id'], str(root))
    path.unlink()
    path.write_bytes(b'replaced')
    with pytest.raises(ValueError, match='變更'):
        recycle.recycle(index, row['id'], view['token'], str(root))
    index.record(str(path), str(root))
    view = recycle.preview(index, row['id'], str(root))
    with pytest.raises(ValueError, match='本機儲存'):
        recycle.recycle(index, row['id'], view['token'], str(root))
    assert path.read_bytes() == b'replaced'


def test_running_media_work_blocks_recycling(tmp_path):
    root = tmp_path / 'videos'
    root.mkdir()
    path = root / 'ABP-123.mp4'
    path.write_bytes(b'video')
    index = DuplicateIndex(tmp_path / 'index.sqlite')
    index.record(str(path), str(root))
    row = index.lookup('ABP-123')[0]
    view = recycle.preview(index, row['id'], str(root))
    entered, leave = threading.Event(), threading.Event()

    @recycle.media_use
    def work():
        entered.set()
        leave.wait()

    worker = threading.Thread(target=work)
    worker.start()
    try:
        assert entered.wait(2)
        with pytest.raises(ValueError, match='使用中'):
            recycle.recycle(index, row['id'], view['token'], str(root))
        assert path.exists()
    finally:
        leave.set()
        worker.join()


def test_smb_recycle_reconnect_restore_and_busy_handle(tmp_path):
    host = os.environ.get('UAV_TEST_SMB_HOST')
    if not host:
        pytest.skip('requires disposable SMB test server')
    from uav_downloader.daemon import nas
    settings = {'host': host, 'share': 'check', 'directory': '',
                'username': 'smbtest', 'password': 'smb-ci-only'}
    index = DuplicateIndex(tmp_path / 'index.sqlite')
    location = 'smb://test/check'
    root = nas.smb_destination()
    with nas.open_smb_storage(settings, root) as fs:
        path = os.path.join(root, 'ABP-321.mp4')
        with fs.open(path, 'wb') as output:
            output.write(b'disposable video')
        with fs.open(os.path.join(root, 'ABP-321.zh-TW.srt'), 'wb') as output:
            output.write(b'subtitles')
        index.record(path, root, location=location)
        row = index.lookup('ABP-321')[0]
        view = recycle.preview(index, row['id'], root, location=location)
        with fs.open(path, 'rb', share_access='r'):
            with pytest.raises(OSError):
                recycle.recycle(index, row['id'], view['token'], root, location=location)
        result = recycle.recycle(index, row['id'], view['token'], root, location=location)
        assert not fs.exists(path)
        assert not fs.exists(os.path.join(root, 'ABP-321.zh-TW.srt'))
    root = nas.smb_destination()
    with nas.open_smb_storage(settings, root) as fs:
        assert recycle.recovery_records(root, location=location)
        path = os.path.join(root, 'ABP-321.mp4')
        with fs.open(path, 'wb') as output:
            output.write(b'new file')
        restored = recycle.restore(index, result['operation_id'], root, location=location)
        with fs.open(path, 'rb') as source:
            assert source.read() == b'new file'
        with fs.open(restored['path'], 'rb') as source:
            assert source.read() == b'disposable video'
        with fs.open(os.path.join(root, 'ABP-321 (1).zh-TW.srt'), 'rb') as source:
            assert source.read() == b'subtitles'


def test_smb_rechecks_same_handle_after_replacement(tmp_path, monkeypatch):
    host = os.environ.get('UAV_TEST_SMB_HOST')
    if not host:
        pytest.skip('requires disposable SMB test server')
    from uav_downloader.daemon import nas
    settings = {'host': host, 'share': 'check', 'directory': '',
                'username': 'smbtest', 'password': 'smb-ci-only'}
    root = nas.smb_destination()
    with nas.open_smb_storage(settings, root) as fs:
        path = os.path.join(root, 'ABP-322.mp4')
        with fs.open(path, 'wb') as output:
            output.write(b'original')
        index = DuplicateIndex(tmp_path / 'index.sqlite')
        index.record(path, root, location='test')
        row = index.lookup('ABP-322')[0]
        view = recycle.preview(index, row['id'], root, location='test')
        checked = fs.rename_checked

        def replace_before_handle(source, target, identity):
            fs.publish(source, source + '.old')
            with fs.open(source, 'wb') as output:
                output.write(b'replaced')
            return checked(source, target, identity)

        monkeypatch.setattr(fs, 'rename_checked', replace_before_handle)
        with pytest.raises(ValueError, match='變更'):
            recycle.recycle(index, row['id'], view['token'], root, location='test')
        with fs.open(path, 'rb') as source:
            assert source.read() == b'replaced'


def test_smb_partial_recycle_is_recoverable(tmp_path):
    host = os.environ.get('UAV_TEST_SMB_HOST')
    if not host:
        pytest.skip('requires disposable SMB test server')
    from uav_downloader.daemon import nas
    settings = {'host': host, 'share': 'check', 'directory': '',
                'username': 'smbtest', 'password': 'smb-ci-only'}
    root = nas.smb_destination()
    with nas.open_smb_storage(settings, root) as fs:
        path = os.path.join(root, 'ABP-323.mp4')
        subtitle = os.path.join(root, 'ABP-323.zh-TW.srt')
        for item, value in ((path, b'video'), (subtitle, b'subtitle')):
            with fs.open(item, 'wb') as output:
                output.write(value)
        index = DuplicateIndex(tmp_path / 'index.sqlite')
        index.record(path, root, location='test')
        row = index.lookup('ABP-323')[0]
        view = recycle.preview(index, row['id'], root, location='test')
        with fs.open(subtitle, 'rb', share_access='r'):
            with pytest.raises(ValueError, match='附檔回收未完成'):
                recycle.recycle(index, row['id'], view['token'], root, location='test')
        record = next(item for item in recycle.recovery_records(root, location='test')
                      if item['relative_path'] == 'ABP-323.mp4')
        recycle.restore(index, record['operation_id'], root, location='test')
        with fs.open(path, 'rb') as stream:
            assert stream.read() == b'video'
        with fs.open(subtitle, 'rb') as stream:
            assert stream.read() == b'subtitle'


def test_smb_rejects_unsafe_recovery_record_before_writes(tmp_path):
    host = os.environ.get('UAV_TEST_SMB_HOST')
    if not host:
        pytest.skip('requires disposable SMB test server')
    import json
    from uav_downloader.daemon import nas
    settings = {'host': host, 'share': 'check', 'directory': '',
                'username': 'smbtest', 'password': 'smb-ci-only'}
    root = nas.smb_destination()
    with nas.open_smb_storage(settings, root) as fs:
        folder = os.path.join(root, '.uav-trash', 'b' * 32)
        fs.makedirs(folder, exist_ok=True)
        record = {'location': 'test', 'relative_path': 'safe.mp4', 'identity': ['1', '1', '1', '1'],
                  'sidecars': [['safe.srt\\escape', ['1', '1', '1', '1']]]}
        with fs.open(os.path.join(folder, 'record.json'), 'w', encoding='utf-8') as output:
            json.dump(record, output)
        index = DuplicateIndex(tmp_path / 'index.sqlite')
        with pytest.raises(ValueError):
            recycle.restore(index, 'b' * 32, root, location='test')
        assert fs.listdir(folder) == ['record.json']


def test_sidecars_only_match_unambiguous_names(tmp_path):
    from uav_downloader.core.storage import storage_fs
    video = tmp_path / 'X.mp4'
    for name in ('X.mp4', 'X.1080p.mp4', 'X.1080p.zh.srt', 'X.zh.srt', 'X.jpg'):
        (tmp_path / name).write_bytes(b'x')
    assert recycle._sidecars(storage_fs(video), str(video)) == ['X.zh.srt']


def test_preview_counts_only_confirmed_matching_copies(tmp_path):
    root = tmp_path / 'videos'
    root.mkdir()
    (root / 'one').mkdir()
    (root / 'two').mkdir()
    first = root / 'one' / 'ABP-123.mp4'
    second = root / 'two' / 'ABP-123.mp4'
    for path in (first, second):
        path.write_bytes(b'video')
    index = DuplicateIndex(tmp_path / 'index.sqlite')
    for path in (first, second):
        index.record(str(path), str(root))
    row = next(item for item in index.lookup('ABP-123') if item['relative_path'] == 'one/ABP-123.mp4')
    assert recycle.preview(index, row['id'], str(root))['other_copies'] == 1
    second.unlink()
    assert recycle.preview(index, row['id'], str(root))['other_copies'] is None


def test_preview_counts_identical_hash_without_code(tmp_path):
    root = tmp_path / 'videos'
    root.mkdir()
    paths = [root / 'clip-one.mp4', root / 'clip-two.mp4']
    index = DuplicateIndex(tmp_path / 'index.sqlite')
    for path in paths:
        path.write_bytes(b'same video')
        index.record(str(path), str(root))
    rows = index._rows('SELECT * FROM copies')
    index.hash_group([row['id'] for row in rows], str(root))
    assert recycle.preview(index, rows[0]['id'], str(root))['other_copies'] == 1


def test_smb_restore_retries_when_reserved_name_is_taken(tmp_path, monkeypatch):
    host = os.environ.get('UAV_TEST_SMB_HOST')
    if not host:
        pytest.skip('requires disposable SMB test server')
    from uav_downloader.daemon import nas
    settings = {'host': host, 'share': 'check', 'directory': '',
                'username': 'smbtest', 'password': 'smb-ci-only'}
    root = nas.smb_destination()
    with nas.open_smb_storage(settings, root) as fs:
        path = os.path.join(root, 'ABP-324.mp4')
        with fs.open(path, 'wb') as output:
            output.write(b'original')
        index = DuplicateIndex(tmp_path / 'index.sqlite')
        index.record(path, root, location='test')
        row = index.lookup('ABP-324')[0]
        view = recycle.preview(index, row['id'], root, location='test')
        result = recycle.recycle(index, row['id'], view['token'], root, location='test')
        rename = fs.rename_checked
        def collision(source, target, identity):
            with fs.open(target, 'wb') as output:
                output.write(b'new')
            return rename(source, target, identity)
        monkeypatch.setattr(fs, 'rename_checked', collision)
        with pytest.raises(OSError):
            recycle.restore(index, result['operation_id'], root, location='test')
        monkeypatch.setattr(fs, 'rename_checked', rename)
        restored = recycle.restore(index, result['operation_id'], root, location='test')
        with fs.open(path, 'rb') as stream:
            assert stream.read() == b'new'
        with fs.open(restored['path'], 'rb') as stream:
            assert stream.read() == b'original'


def test_retention_only_deletes_completed_expired_records(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timedelta, timezone
    from uav_downloader.core.storage import LocalStorage
    from uav_downloader.daemon import nas

    class DisposableStorage(LocalStorage):
        remote = True
        def delete_checked(self, path, expected):
            if recycle._identity(os.stat(path)) != expected:
                raise ValueError('changed')
            os.unlink(path)

    fs = DisposableStorage()
    monkeypatch.setattr(recycle, 'storage_fs', lambda path: fs)
    monkeypatch.setattr(nas, '_directory', lambda: tmp_path)
    root = tmp_path / 'share'
    root.mkdir()
    now = datetime(2026, 12, 4, tzinfo=timezone.utc)
    def record(number, created, complete=True):
        folder = root / '.uav-trash' / (str(number) * 32)
        folder.mkdir(parents=True)
        video = folder / 'video'
        video.write_bytes(b'example')
        data = {'id': number, 'location': 'nas', 'relative_path': 'example.mp4',
                'identity': recycle._identity(video.stat()), 'sidecars': []}
        if created is not None:
            data.update(created_at=created.isoformat(), complete=complete, auto_cleanup=True)
        (folder / 'record.json').write_text(json.dumps(data))
        return video
    old = record(1, now - timedelta(days=7))
    partial = record(2, now - timedelta(days=8), False)
    legacy = record(3, None)
    young = record(4, now - timedelta(days=7) + timedelta(seconds=1))
    (tmp_path / 'recycle-retention.json').write_text('{"mode":"manual"}')
    assert not recycle.delete_recycled(str(root), '1' * 32, location='nas', expired_only=True, now=now)
    assert old.exists()
    (tmp_path / 'recycle-retention.json').write_text('{"mode":"7"}')
    assert recycle.delete_recycled(str(root), '1' * 32, location='nas', expired_only=True, now=now)
    for number, file in ((2, partial), (3, legacy), (4, young)):
        assert not recycle.delete_recycled(str(root), str(number) * 32, location='nas', expired_only=True, now=now)
        assert file.exists()
    assert not old.exists()


def test_smb_delete_checks_identity_and_readonly_acl(tmp_path):
    host = os.environ.get('UAV_TEST_SMB_HOST')
    if not host:
        pytest.skip('requires disposable SMB test server')
    from uav_downloader.daemon import nas
    settings = {'host': host, 'share': 'check', 'directory': '',
                'username': 'smbtest', 'password': 'smb-ci-only'}
    root = nas.smb_destination()
    with nas.open_smb_storage(settings, root) as writable:
        path = os.path.join(root, 'ABP-996.mp4')
        with writable.open(path, 'wb') as output:
            output.write(b'original')
        expected = recycle._identity(writable.stat(path))
        other_root = nas.smb_destination()
        readonly = dict(settings, share='read', username='smbreadonly', password='test-only-password')
        with nas.open_smb_storage(readonly, other_root) as limited:
            limited_path = os.path.join(other_root, 'ABP-996.mp4')
            assert limited.listdir(other_root)
            with pytest.raises(OSError):
                limited.delete_checked(limited_path, recycle._identity(limited.stat(limited_path)))
            assert limited.exists(limited_path)
        writable.publish(path, path + '.old')
        with writable.open(path, 'wb') as output:
            output.write(b'replaced')
        with pytest.raises(ValueError):
            writable.delete_checked(path, expected)
        writable.delete_checked(path, recycle._identity(writable.stat(path)))
        assert not writable.exists(path)


def test_direct_delete_failure_never_enables_automatic_cleanup(tmp_path, monkeypatch):
    host = os.environ.get('UAV_TEST_SMB_HOST')
    if not host:
        pytest.skip('requires disposable SMB test server')
    from datetime import datetime, timedelta, timezone
    from uav_downloader.daemon import nas
    monkeypatch.setattr(nas, '_directory', lambda: tmp_path)
    settings = {'host': host, 'share': 'check', 'directory': '',
                'username': 'smbtest', 'password': 'smb-ci-only'}
    root = nas.smb_destination()
    with nas.open_smb_storage(settings, root) as fs:
        path = os.path.join(root, 'ABP-997.mp4')
        subtitle = os.path.join(root, 'ABP-997.zh.srt')
        for name in (path, subtitle):
            with fs.open(name, 'wb') as output:
                output.write(b'disposable')
        index = DuplicateIndex(tmp_path / 'index.sqlite')
        index.record(path, root, location='test')
        row = index.lookup('ABP-997')[0]
        token = recycle.preview(index, row['id'], root, location='test')['token']
        delete = fs.delete_checked
        def fail_sidecar(target, identity):
            if os.path.basename(target).startswith('sidecar-'):
                raise OSError('synthetic failure')
            return delete(target, identity)
        monkeypatch.setattr(fs, 'delete_checked', fail_sidecar)
        with pytest.raises(ValueError, match='永久刪除未完成'):
            recycle.delete_copy(index, row['id'], token, root, location='test')
        monkeypatch.setattr(fs, 'delete_checked', delete)
        record = next(item for item in recycle.recovery_records(root, location='test')
                      if item['relative_path'] == 'ABP-997.mp4')
        future = datetime.now(timezone.utc) + timedelta(days=8)
        assert not recycle.delete_recycled(root, record['operation_id'], location='test', expired_only=True, now=future)
        assert recycle.recovery_records(root, location='test')


def test_expired_cleanup_waits_for_active_media_work(tmp_path, monkeypatch):
    from uav_downloader.core.storage import LocalStorage
    class DisposableStorage(LocalStorage):
        remote = True
    monkeypatch.setattr(recycle, 'storage_fs', lambda path: DisposableStorage())
    entered, leave = threading.Event(), threading.Event()
    @recycle.media_use
    def active():
        entered.set()
        leave.wait()
    thread = threading.Thread(target=active)
    thread.start()
    try:
        assert entered.wait(2)
        with pytest.raises(ValueError, match='使用中'):
            recycle.delete_recycled(str(tmp_path), 'a' * 32, location='nas', expired_only=True)
    finally:
        leave.set()
        thread.join()


def test_smb_expired_complete_record_is_removed(tmp_path, monkeypatch):
    host = os.environ.get('UAV_TEST_SMB_HOST')
    if not host:
        pytest.skip('requires disposable SMB test server')
    import json
    from datetime import datetime, timedelta, timezone
    from uav_downloader.daemon import nas
    monkeypatch.setattr(nas, '_directory', lambda: tmp_path)
    settings = {'host': host, 'share': 'check', 'directory': '',
                'username': 'smbtest', 'password': 'smb-ci-only'}
    root = nas.smb_destination()
    with nas.open_smb_storage(settings, root) as fs:
        path = os.path.join(root, 'ABP-999.mp4')
        with fs.open(path, 'wb') as stream:
            stream.write(b'disposable')
        index = DuplicateIndex(tmp_path / 'index.sqlite')
        index.record(path, root, location='test')
        row = index.lookup('ABP-999')[0]
        view = recycle.preview(index, row['id'], root, location='test')
        operation = recycle.recycle(index, row['id'], view['token'], root, location='test')['operation_id']
        folder = os.path.join(root, '.uav-trash', operation)
        record_path = os.path.join(folder, 'record.json')
        with fs.open(record_path, 'r', encoding='utf-8') as stream:
            record = json.load(stream)
        record['created_at'] = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
        with fs.open(record_path, 'w', encoding='utf-8') as stream:
            json.dump(record, stream)
        assert recycle.delete_recycled(root, operation, location='test', expired_only=True)
        assert not fs.exists(os.path.join(folder, 'video'))


def test_invalid_retention_preserves_recovery_list(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timezone
    from uav_downloader.core.storage import LocalStorage
    from uav_downloader.daemon import nas
    class DisposableStorage(LocalStorage):
        remote = True
    monkeypatch.setattr(recycle, 'storage_fs', lambda path: DisposableStorage())
    monkeypatch.setattr(nas, '_directory', lambda: tmp_path)
    root = tmp_path / 'share'
    folder = root / '.uav-trash' / ('a' * 32)
    folder.mkdir(parents=True)
    video = folder / 'video'
    video.write_bytes(b'video')
    record = {'id': 1, 'location': 'nas', 'relative_path': 'test.mp4',
              'identity': recycle._identity(video.stat()), 'sidecars': [],
              'created_at': datetime.now(timezone.utc).isoformat(), 'complete': True, 'auto_cleanup': True}
    (folder / 'record.json').write_text(json.dumps(record))
    (tmp_path / 'recycle-retention.json').write_text('{broken')
    records = recycle.recovery_records(str(root), location='nas')
    assert len(records) == 1 and records[0]['retention_unknown'] and records[0]['expires_at'] is None
    with pytest.raises(ValueError):
        recycle.delete_recycled(str(root), 'a' * 32, location='nas', expired_only=True)
    assert video.exists()


def test_partial_restore_disables_later_auto_cleanup(tmp_path, monkeypatch):
    host = os.environ.get('UAV_TEST_SMB_HOST')
    if not host:
        pytest.skip('requires disposable SMB test server')
    import json
    from datetime import datetime, timedelta, timezone
    from uav_downloader.daemon import nas
    monkeypatch.setattr(nas, '_directory', lambda: tmp_path)
    settings = {'host': host, 'share': 'check', 'directory': '', 'username': 'smbtest', 'password': 'smb-ci-only'}
    root = nas.smb_destination()
    with nas.open_smb_storage(settings, root) as fs:
        path = os.path.join(root, 'ABP-994.mp4')
        for name in (path, os.path.join(root, 'ABP-994.zh.srt')):
            with fs.open(name, 'wb') as stream:
                stream.write(b'disposable')
        index = DuplicateIndex(tmp_path / 'index.sqlite')
        index.record(path, root, location='test')
        row = index.lookup('ABP-994')[0]
        view = recycle.preview(index, row['id'], root, location='test')
        operation = recycle.recycle(index, row['id'], view['token'], root, location='test')['operation_id']
        folder = os.path.join(root, '.uav-trash', operation)
        rename = fs.rename_checked
        def fail_sidecar(source, target, expected):
            if os.path.basename(source).startswith('sidecar-'):
                raise OSError('synthetic')
            return rename(source, target, expected)
        monkeypatch.setattr(fs, 'rename_checked', fail_sidecar)
        with pytest.raises(OSError):
            recycle.restore(index, operation, root, location='test')
        monkeypatch.setattr(fs, 'rename_checked', rename)
        with fs.open(os.path.join(folder, 'record.json'), 'r', encoding='utf-8') as stream:
            assert json.load(stream)['auto_cleanup'] is False
        assert not recycle.delete_recycled(root, operation, location='test', expired_only=True,
                                           now=datetime.now(timezone.utc) + timedelta(days=8))
        assert fs.exists(os.path.join(folder, 'sidecar-0'))
        recycle.restore(index, operation, root, location='test')
