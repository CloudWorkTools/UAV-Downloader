import os
import threading

import pytest

from uav_downloader.daemon.duplicate_index import DuplicateIndex


def test_scan_reuses_hashes_and_tracks_moves_and_cancellation(tmp_path, monkeypatch):
    root = tmp_path / 'videos'
    root.mkdir()
    a = root / 'ABP-123.mp4'
    b = root / 'renamed.mp4'
    a.write_bytes(b'video' * 40000)
    b.write_bytes(a.read_bytes())
    index = DuplicateIndex(tmp_path / 'index.sqlite')
    index.scan(root)
    groups = index.groups()
    sample = next(group for group in groups if group['kind'] == 'sample')
    ids = [row['id'] for row in sample['files']]
    assert len(index.hash_group(ids, root)) == 2
    assert any(group['kind'] == 'sha256' for group in index.groups())
    assert len(index.lookup('ABP-123')) == 1
    monkeypatch.setattr(index, '_digest', lambda *args, **kwargs: pytest.fail('unchanged files were read'))
    index.scan(root)
    b.rename(root / 'moved.mp4')
    cancel = threading.Event()
    cancel.set()
    assert index.scan(root, cancel=cancel)['cancelled']
    assert index.get(ids[1])['available']
    monkeypatch.undo()
    index.scan(root)
    assert not index.get(ids[1])['available']
    assert len(index.lookup('ABP-123')) == 1


def test_parts_and_sample_collision_are_not_content_identity(tmp_path):
    root = tmp_path / 'root'
    root.mkdir()
    size = 1024 * 1024
    data = bytearray(b'a' * size)
    (root / 'ABP-123 CD1.mp4').write_bytes(data)
    data[200000] = ord('b')
    (root / 'ABP-123 CD2.mp4').write_bytes(data)
    index = DuplicateIndex(tmp_path / 'db.sqlite')
    index.scan(root)
    assert not any(group['kind'] == 'code' for group in index.groups())
    sample = next(group for group in index.groups() if group['kind'] == 'sample')
    index.hash_group([row['id'] for row in sample['files']], root)
    assert not any(group['kind'] == 'sha256' for group in index.groups())


def test_failed_directory_does_not_mark_files_missing(tmp_path, monkeypatch):
    root = tmp_path / 'root'
    root.mkdir()
    (root / 'ABP-123.mp4').write_bytes(b'a')
    index = DuplicateIndex(tmp_path / 'db.sqlite')
    index.scan(root)
    row = index.lookup('ABP-123')[0]
    fs = __import__('uav_downloader.core.storage', fromlist=['storage_fs']).storage_fs(root)
    monkeypatch.setattr(fs, 'listdir', lambda path: (_ for _ in ()).throw(OSError('offline')))
    with pytest.raises(OSError):
        index.scan(root)
    assert index.get(row['id'])['available']


def test_scan_does_not_mark_concurrent_record_missing(tmp_path, monkeypatch):
    root = tmp_path / 'root'
    root.mkdir()
    old = root / 'ABP-123.mp4'
    old.write_bytes(b'old')
    index = DuplicateIndex(tmp_path / 'db.sqlite')
    index.scan(root)
    fs = __import__('uav_downloader.core.storage', fromlist=['storage_fs']).storage_fs(root)
    original = fs.listdir

    def concurrent(path):
        entries = original(path)
        new = root / 'XYZ-123.mp4'
        new.write_bytes(b'new')
        index.record(new, root)
        return entries

    monkeypatch.setattr(fs, 'listdir', concurrent)
    index.scan(root)
    assert index.lookup('XYZ-123')[0]['available']


def test_scope_only_marks_selected_subtree(tmp_path):
    root = tmp_path / 'root'
    (root / 'one').mkdir(parents=True)
    (root / 'two').mkdir()
    a = root / 'one' / 'ABP-123.mp4'
    b = root / 'two' / 'XYZ-123.mp4'
    a.write_bytes(b'a')
    b.write_bytes(b'b')
    index = DuplicateIndex(tmp_path / 'db.sqlite')
    index.scan(root)
    a.unlink()
    b.unlink()
    index.scan(root, scope='one')
    assert not index.lookup('ABP-123')
    assert index.lookup('XYZ-123')


def test_changed_file_during_hash_is_discarded(tmp_path, monkeypatch):
    root = tmp_path / 'root'
    root.mkdir()
    path = root / 'ABP-123.mp4'
    path.write_bytes(b'a' * 1024)
    index = DuplicateIndex(tmp_path / 'db.sqlite')
    index.scan(root)
    row = index.lookup('ABP-123')[0]
    fs = __import__('uav_downloader.core.storage', fromlist=['storage_fs']).storage_fs(root)
    original = fs.open

    class ChangingFile:
        def __enter__(self):
            self.stream = original(path, 'rb')
            return self

        def read(self, size):
            data = self.stream.read(size)
            if data:
                path.write_bytes(b'changed')
            return data

        def __exit__(self, *args):
            self.stream.close()

    monkeypatch.setattr(fs, 'open', lambda *args, **kwargs: ChangingFile())
    assert index.hash_group([row['id']], root) == [{'id': row['id'], 'sha256': None}]
    assert index.get(row['id'])['sha256'] is None


def test_download_check_confirms_file_and_resolution_without_reading_video(tmp_path, monkeypatch):
    from contextlib import contextmanager
    root = tmp_path / 'root'
    root.mkdir()
    path = root / 'ABP-123.mp4'
    path.write_bytes(b'video')
    url = 'https://jable.tv/videos/abp-123/'
    index = DuplicateIndex(tmp_path / 'db.sqlite')
    index.record(path, root, url, resolution='1080')
    with index._connect() as db:
        db.execute('UPDATE copies SET height=1080')

    @contextmanager
    def open_root(location):
        assert location == str(root)
        yield str(root)

    fs = __import__('uav_downloader.core.storage', fromlist=['storage_fs']).storage_fs(root)
    monkeypatch.setattr(fs, 'open', lambda *args, **kwargs: pytest.fail('video content was read'))
    assert index.classify(url, '1080', open_root)['skip']
    assert not index.classify(url, '720', open_root)['skip']
    path.unlink()
    assert not index.classify(url, '1080', open_root)['skip']


def test_scan_drops_download_claim_when_file_replaced(tmp_path):
    root = tmp_path / 'root'
    root.mkdir()
    path = root / 'ABP-123.mp4'
    path.write_bytes(b'old')
    index = DuplicateIndex(tmp_path / 'db.sqlite')
    index.record(path, root, 'https://jable.tv/videos/abp-123/', resolution='1080')
    path.unlink()
    path.write_bytes(b'replacement')
    index.scan(root)
    row = index.lookup('ABP-123')[0]
    assert not row['source'] and not row['resolution']


def test_unrecognised_url_matches_source_and_missing_rows(tmp_path):
    from contextlib import contextmanager
    root = tmp_path / 'root'
    root.mkdir()
    path = root / 'untitled.mp4'
    path.write_bytes(b'video')
    url = 'https://example.test/movie/unique'
    index = DuplicateIndex(tmp_path / 'db.sqlite')
    index.record(path, root, url, resolution='1080')
    with index._connect() as db:
        db.execute('UPDATE copies SET height=1080')

    @contextmanager
    def open_root(location):
        yield str(root)

    assert index.classify(url, '1080', open_root)['skip']
    path.unlink()
    index.scan(root)
    result = index.classify(url, '1080', open_root)
    assert not result['skip']
    assert len(result['matches']) == 1 and not result['matches'][0]['available']


def test_probe_real_video_and_invalidate_metadata(tmp_path):
    import shutil
    import subprocess
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        pytest.skip('ffmpeg/ffprobe unavailable')
    root = tmp_path / 'root'
    root.mkdir()
    path = root / 'ABP-123.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=size=320x240:rate=2',
                    '-t', '1', '-c:v', 'mpeg4', str(path)], check=True)
    index = DuplicateIndex(tmp_path / 'db.sqlite')
    index.scan(root)
    row = index.lookup('ABP-123')[0]
    metadata = index.probe(row['id'], root)
    assert metadata['width'] == 320 and metadata['height'] == 240
    assert metadata['duration_seconds'] == pytest.approx(1, abs=0.1)
    path.write_bytes(b'new video')
    index.scan(root)
    assert index.get(row['id'])['height'] is None
    assert index.probe(row['id'], root) == {'duration_seconds': None, 'width': None, 'height': None}


def test_uncertain_quality_never_skips(tmp_path):
    from contextlib import contextmanager
    root = tmp_path / 'root'
    root.mkdir()
    path = root / 'ABP-123.mp4'
    path.write_bytes(b'video')
    url = 'https://jable.tv/videos/abp-123/'
    index = DuplicateIndex(tmp_path / 'db.sqlite')
    index.record(path, root, url, resolution='1080')

    @contextmanager
    def open_root(location):
        yield str(root)

    assert not index.classify(url, '1080', open_root)['skip']
    with index._connect() as db:
        db.execute("UPDATE copies SET resolution='highest', height=1080")
    assert not index.classify(url, 'highest', open_root)['skip']


def test_relocation_preserves_original_smb_task_location(tmp_path):
    from uav_downloader.daemon.duplicate_index import DuplicateIndex

    index = DuplicateIndex(tmp_path / 'copies.sqlite')
    root = tmp_path / 'videos'
    root.mkdir()
    original = root / 'MIMK-290.mp4'
    original.write_bytes(b'fixture')
    destination = root / 'batch' / original.name
    destination.parent.mkdir()
    location = 'smb://fixture/share'
    url = 'https://example.invalid/mimk-290'
    index.record(original, root, url, location=location, resolution='1080')
    row = index.published_copy(location, original.name, url)
    original.rename(destination)
    index.relocate(row, str(destination.relative_to(root)))
    assert index.moved_origins() == {(row['path'], url)}
    moved = index.get(row['id'])
    assert moved['relative_path'] == 'batch/MIMK-290.mp4'
    destination.rename(original)
    index.relocate(moved, original.name)
    assert index.moved_origins() == {(moved['path'], url)}
    destination.write_bytes(b'new download')
    index.record(destination, root, url, location=location)
    assert not index.moved_origins()
