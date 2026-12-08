import threading
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from uav_downloader.daemon.duplicate_http import DuplicateService
from uav_downloader.daemon.duplicate_index import DuplicateIndex


def test_sync_is_atomic_and_keeps_concurrent_registration(tmp_path):
    root = tmp_path / 'videos'
    root.mkdir()
    old = root / 'ABC-123.mp4'
    old.write_bytes(b'old')
    index = DuplicateIndex(tmp_path / 'index.db')
    index.record(old, root, 'source', resolution='1080')
    old.unlink()
    new = root / 'XYZ-456.mp4'
    new.write_bytes(b'new')
    cancel = threading.Event()
    result = index.sync_metadata(root, str(root), cancel=cancel, progress=lambda _: cancel.set())
    assert result['cancelled']
    assert index.lookup('ABC-123')[0]['source'] == 'source'
    assert not index.lookup('XYZ-456')
    assert index.last_sync(str(root)) is None

    def register(_):
        added = root / 'DEF-789.mp4'
        added.write_bytes(b'added')
        index.record(added, root, 'concurrent', resolution='720')

    result = index.sync_metadata(root, str(root), progress=register)
    assert not result['cancelled']
    assert index.last_sync(str(root)) == result['last_success_at']
    assert not index.lookup('ABC-123')
    assert index.lookup('DEF-789')[0]['source'] == 'concurrent'
    assert index.lookup('XYZ-456')


def test_sync_keeps_a_copy_unavailable_if_recycled_after_reading_it(tmp_path):
    video = tmp_path / 'ABC-123.mp4'
    video.write_bytes(b'video')
    index = DuplicateIndex(tmp_path / 'index.db')
    index.record(video, tmp_path)
    copy_id = index.lookup('ABC-123')[0]['id']

    def recycle(_):
        video.unlink()
        index.mark_missing(copy_id)

    assert not index.sync_metadata(tmp_path, str(tmp_path), progress=recycle)['cancelled']
    assert not index.lookup('ABC-123')


def test_sync_preserves_metadata_and_refuses_changed_settings(tmp_path):
    root = tmp_path / 'videos'
    root.mkdir()
    video = root / 'ABC-123.mp4'
    video.write_bytes(b'video')
    index = DuplicateIndex(tmp_path / 'index.db')
    index.record(video, root, 'source', resolution='1080')
    index.sync_metadata(root, str(root))
    assert index.lookup('ABC-123')[0]['source'] == 'source'
    last = index.last_sync(str(root))
    video.unlink()
    assert index.sync_metadata(root, str(root), validate=lambda: False)['cancelled']
    assert index.lookup('ABC-123')
    assert index.last_sync(str(root)) == last


def test_background_defers_and_manual_sync_shares_lock(tmp_path):
    root = tmp_path / 'videos'
    root.mkdir()
    settings = {'enabled': True, 'mode': 'smb', 'host': 'host', 'share': 'share', 'directory': '', 'index_sync_hours': 0}
    task = SimpleNamespace(nas_settings={'enabled': True})
    manager = SimpleNamespace(_lock=threading.RLock(), _active={'one': task})
    service = DuplicateService(DuplicateIndex(tmp_path / 'index.db'), None, manager)
    started, release = threading.Event(), threading.Event()

    @contextmanager
    def root_context(_):
        started.set()
        release.wait(2)
        yield str(root), 'smb://host/share'

    with patch('uav_downloader.daemon.duplicate_http.nas.load_settings', return_value=settings), patch.object(service, 'root', root_context):
        assert service.sync_now(background=True)['state'] == 'deferred'
        assert service.sync_now()['state'] == 'running'
        assert started.wait(2)
        assert service.sync_now()['state'] == 'running'
        with pytest.raises(ValueError, match='NAS 影片索引正在同步'):
            service.start('scan', 'nas')
        release.set()
        for _ in range(100):
            if service.sync_status()['state'] != 'running':
                break
            threading.Event().wait(.01)
        assert service.sync_status()['state'] == 'completed'


def test_sync_failure_does_not_change_other_roots_or_last_success(tmp_path):
    root = tmp_path / 'videos'
    root.mkdir()
    video = root / 'ABC-123.mp4'
    video.write_bytes(b'video')
    index = DuplicateIndex(tmp_path / 'index.db')
    index.record(video, root, location='first')
    index.record(video, root, location='second')
    index.sync_metadata(root, 'first')
    last = index.last_sync('first')
    with patch('uav_downloader.daemon.nas_browser._mounted_directory', side_effect=OSError('offline')):
        with pytest.raises(OSError):
            index.sync_metadata(root, 'first')
    assert index.last_sync('first') == last
    video.unlink()
    index.sync_metadata(root, 'first')
    assert [row['location'] for row in index.lookup('ABC-123')] == ['second']
