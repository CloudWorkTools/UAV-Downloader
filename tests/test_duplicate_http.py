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


def test_recycle_requires_configured_admin_token(tmp_path, monkeypatch):
    from unittest.mock import Mock
    import pytest

    root = tmp_path / 'videos'
    root.mkdir()
    video = root / 'ABP-123.mp4'
    video.write_bytes(b'video')
    index = DuplicateIndex(tmp_path / 'db.sqlite')
    index.record(str(video), str(root))
    row = index.lookup('ABP-123')[0]
    service = DuplicateService(index, None)
    monkeypatch.setattr(service, 'roots', lambda: [{'id': 'nas', 'label': str(root)}])
    monkeypatch.delenv('UAV_RECYCLE_ADMIN_TOKEN', raising=False)
    with pytest.raises(PermissionError):
        service.route('POST', '/api/duplicates/recycle', {'id': row['id'], 'admin_token': ''})
    monkeypatch.setenv('UAV_RECYCLE_ADMIN_TOKEN', 'secret')
    with pytest.raises(PermissionError):
        service.route('POST', '/api/duplicates/recycle', {'id': row['id'], 'admin_token': 'wrong'})
    operation = Mock(return_value={'operation_id': 'test'})
    monkeypatch.setattr('uav_downloader.daemon.duplicate_recycle.recycle', operation)
    result = service.route('POST', '/api/duplicates/recycle', {'id': row['id'], 'token': ['identity'], 'admin_token': 'secret'})
    assert result['operation_id'] == 'test'
    assert operation.call_args.kwargs['location'] == str(root)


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
    history_path = tmp_path / 'history.json'
    history_path.write_text('{"entries": {}}')
    history = DownloadHistoryManager(history_path)
    service = DuplicateService(index, None)
    monkeypatch.setattr(service, 'roots', lambda: [{'id': 'download', 'label': str(root)}])
    monkeypatch.setattr('uav_downloader.daemon.duplicate_http.get_history_manager', lambda: history)
    before = (video.read_bytes(), (tmp_path / 'db.sqlite').read_bytes(), history_path.read_bytes())
    url = 'https://example.invalid/ABP-123'
    result = service.route('POST', '/api/duplicates/lookup', {'urls': [url]})
    assert result['matches'][url]['matches'][0]['confirmed']
    assert (video.read_bytes(), (tmp_path / 'db.sqlite').read_bytes(), history_path.read_bytes()) == before
