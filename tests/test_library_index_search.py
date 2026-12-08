from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from uav_downloader.daemon.duplicate_index import DuplicateIndex
from uav_downloader.daemon.subtitle_files import SubtitleFileManager


def test_index_search_checks_candidates_and_filters_subtitle_status(tmp_path, monkeypatch):
    root = tmp_path / 'nas'
    (root / 'a').mkdir(parents=True)
    (root / 'b').mkdir()
    first = root / 'a' / 'ABC-123.mp4'
    second = root / 'b' / 'ＡＢＣ-124.mp4'
    first.write_bytes(b'first')
    second.write_bytes(b'second')
    (root / 'b' / 'ＡＢＣ-124.zh-TW.srt').write_text('subtitle')
    index = DuplicateIndex(tmp_path / 'index.sqlite')
    index.sync_metadata(root, str(root))
    settings = {'enabled': True, 'mode': 'direct', 'direct_path': str(root)}
    monkeypatch.setattr('uav_downloader.daemon.subtitle_files.nas.load_settings', lambda **_: settings)
    monkeypatch.setattr('uav_downloader.daemon.subtitle_files.nas._is_network_path', lambda _: True)
    monkeypatch.setattr('uav_downloader.subtitles.results.list_results', lambda _: ())

    @contextmanager
    def open_root(_):
        yield str(root), str(root)

    service = SimpleNamespace(index=index, root=open_root, _nas_location=lambda _: str(root))
    files = SubtitleFileManager(tmp_path / 'sources.json')
    found = files.search_index(service, 'ABC', 'missing')
    assert [item['name'] for item in found['videos']] == ['ABC-123.mp4']
    assert found['last_success_at'] == index.last_sync(str(root))
    assert files.register_history(found['videos'][0]['video_id']).video_path == str(first)
    first.write_bytes(b'changed')
    found = files.search_index(service, 'ABC-123', 'all')
    assert not found['videos'] and found['errors']
    monkeypatch.setattr('uav_downloader.subtitles.results.list_results', lambda _: (SimpleNamespace(stale=True, adopted=True),))
    found = files.search_index(service, 'ABC-124', 'stale')
    assert [item['name'] for item in found['videos']] == ['ＡＢＣ-124.mp4']
    settings['enabled'] = False
    files.list_videos()
    with pytest.raises(ValueError, match='NAS 設定已變更'):
        files.register_history(found['videos'][0]['video_id'])


def test_video_redo_registers_indexed_source_before_submitting(monkeypatch):
    from uav_downloader.daemon import subtitle_http

    calls = []
    files = SimpleNamespace(register_history=lambda video_id: calls.append(('register', video_id)))
    tasks = SimpleNamespace(redo=lambda video_id, stage, snapshot, language, **kwargs:
                            calls.append(('redo', video_id, stage, kwargs['input_result_id'])) or {'task_id': 'one'})
    server = SimpleNamespace(subtitle_file_manager=files, subtitle_task_manager=tasks)
    monkeypatch.setattr(subtitle_http, '_snapshot_selection', lambda stages, selected: {stages[0]: 'snapshot'})
    monkeypatch.setattr(subtitle_http, '_task_view', lambda task: task)
    status, _ = subtitle_http.route(SimpleNamespace(server=server), 'POST',
        '/api/subtitles/videos/source-v1:abc/redo',
        {'stage': 'translation', 'profile_id': 'profile'})
    assert status == 400 and calls == []
    status, value = subtitle_http.route(SimpleNamespace(server=server), 'POST',
        '/api/subtitles/videos/source-v1:abc/redo',
        {'stage': 'translation', 'profile_id': 'profile', 'input_result_id': 'result1'})
    assert status == 202 and value['task']['task_id'] == 'one'
    assert calls == [('register', 'source-v1:abc'), ('redo', 'source-v1:abc', 'translation', 'result1')]
