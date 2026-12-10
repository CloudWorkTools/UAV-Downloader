"""Queue identity and cancellation must cover the real worker lifecycle."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from uav_downloader.core.history import DownloadHistoryManager
from uav_downloader.daemon import task_manager as tm


@pytest.fixture
def manager(monkeypatch, tmp_path):
    history = DownloadHistoryManager(tmp_path / 'history.json')
    monkeypatch.setattr(tm, 'get_history_manager', lambda: history)
    monkeypatch.setattr(tm.nas, 'load_settings', lambda **kw: {'enabled': False})
    monkeypatch.setattr(tm.TaskManager, 'start_dispatcher', lambda self: None)
    monkeypatch.setenv('DOWNLOAD_DIR', str(tmp_path / 'videos'))
    return tm.TaskManager()


def job_at(destination, action, name='MIMK-290'):
    job = SimpleNamespace(_dest_folder=destination, _temp_folder=str(Path(destination) / 'segments'),
                          _cancel_job=False)
    job.dest_folder = lambda: job._dest_folder
    job.target_name = lambda: name
    job.is_url_vaildate = lambda: True
    job.cancel_download = lambda cleanup=True: setattr(job, '_cancel_job', True)
    job.start_download = lambda: action(job)
    return job


def test_remux_failure_persists_reason_and_logs_task_and_phase(manager, monkeypatch, caplog, tmp_path):
    from uav_downloader.core.media_errors import MediaRemuxError
    manager._state_path = tmp_path / 'tasks.json'
    task = manager.add_task('https://missav.ai/mimk-290')
    def download(job):
        task.set_phase('重新封裝 MP4')
        raise MediaRemuxError('MP4 重新封裝失敗（FFmpeg 22）：non monotonically increasing dts')
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    manager._run_task(task)

    assert task.status == 'failed'
    assert 'non monotonically increasing dts' in task.error
    assert manager.get_task(task.task_id).to_dict()['error'] == task.error
    restored = tm.TaskManager(state_path=manager._state_path).get_task(task.task_id)
    assert restored.error == task.error
    assert restored.phase == '重新封裝 MP4'
    assert any(task.task_id in record.getMessage() and '重新封裝 MP4' in record.getMessage()
               and 'non monotonically increasing dts' in record.getMessage() for record in caplog.records)
    assert task.url not in caplog.text


def test_same_code_is_skipped_across_sites_and_versions(manager):
    first = manager.add_task('https://missav.ai/mimk-290')
    duplicate = manager.add_task('https://jable.tv/videos/MIMK-290-chinese-subtitle/')
    assert duplicate.status == 'skipped'
    assert manager._queue == [first.task_id]
    assert manager.add_task('https://missav.ai/mimk-291').status == 'pending'


def test_history_skips_same_code_without_fuzzy_near_number_match(manager):
    tm.get_history_manager().record_download('https://missav.ai/mimk-290', title='MIMK-290')
    assert manager.add_task('https://jable.tv/videos/mimk-290/').status == 'skipped'
    assert manager.add_task('https://missav.ai/mimk-291').status == 'pending'


def test_existing_code_filename_skips_before_network_parse(manager, monkeypatch, tmp_path):
    folder = tmp_path / 'videos'
    folder.mkdir()
    (folder / 'MIMK-290 中文字幕.mp4').write_bytes(b'original')
    create = MagicMock(side_effect=AssertionError('must skip before parsing'))
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', create)
    task = manager.add_task('https://missav.ai/mimk-290-uncensored-leak')
    manager._run_task(task)
    assert task.status == 'skipped'
    create.assert_not_called()
    assert (folder / 'MIMK-290 中文字幕.mp4').read_bytes() == b'original'


def test_cancel_waits_for_worker_then_removes_only_its_files(manager, monkeypatch, tmp_path):
    task = manager.add_task('https://missav.ai/mimk-290')
    folder = Path(task.dest)
    folder.mkdir()
    (folder / 'other.mp4').write_bytes(b'keep')
    def download(job):
        work = Path(job.dest_folder())
        work.mkdir(parents=True, exist_ok=True)
        Path(job._temp_folder).mkdir(parents=True, exist_ok=True)
        (Path(job._temp_folder) / '000001.ts').write_bytes(b'segment')
        (work / 'MIMK-290.jpg').write_bytes(b'cover')
        (work / 'MIMK-290.mp4.part').write_bytes(b'partial')
        assert manager.cancel_task(task.task_id)
        assert task.status == 'cancelling'
        assert task.task_id in manager._active, 'Do not free a slot while the worker is still writing'
        (work / 'last-write.part').write_bytes(b'late write')
        return False
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    manager._run_task(task)
    assert task.status == 'cancelled'
    assert manager.get_task(task.task_id).status == 'cancelled'
    assert sorted(p.name for p in folder.iterdir()) == ['other.mp4']
    assert task.task_id not in manager._active
    assert tm.get_history_manager().find_downloaded(task.url) is None


def test_subtitle_cancellation_does_not_complete_or_upload(manager, monkeypatch):
    task = manager.add_task('https://missav.ai/mimk-290', enable_subtitles=True, subtitle_mode='ja')
    def download(job):
        Path(job.dest_folder()).mkdir(parents=True, exist_ok=True)
        (Path(job.dest_folder()) / 'MIMK-290.mp4').write_bytes(b'video')
        return True
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    def subtitles(task, job):
        (Path(job.dest_folder()) / 'MIMK-290.ja.srt').write_text('subtitle')
        manager.cancel_task(task.task_id)
    monkeypatch.setattr(manager, '_run_subtitles', subtitles)
    manager._run_task(task)
    assert task.status == 'cancelled'
    assert manager.get_task(task.task_id).status == 'cancelled'
    assert not list(Path(task.dest).iterdir())
    assert tm.get_history_manager().find_downloaded(task.url) is None


def test_completed_tasks_are_not_cancelled_or_deleted(manager, tmp_path):
    task = manager.add_task('https://missav.ai/mimk-290')
    task.status = 'completed'
    assert manager.cancel_task(task.task_id) is False
    manager.cancel_all()
    assert task.status == 'completed'
    assert not task.cancelled_event.is_set()


def test_resolved_title_code_deduplicates_numeric_site_urls(manager, monkeypatch):
    def download(job):
        (Path(job.dest_folder()) / 'MIMK-290.mp4').write_bytes(b'video')
        return True
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    first = manager.add_task('https://supjav.com/111111.html')
    manager._run_task(first)
    assert first.status == 'completed', first.error
    second = manager.add_task('https://supjav.com/222222.html')
    manager._run_task(second)
    assert second.status == 'skipped'
    assert (Path(first.dest) / 'MIMK-290.mp4').read_bytes() == b'video'
    assert not list(Path(first.dest).glob('.uav-*'))


def test_failed_download_can_be_cancelled_and_cleaned(manager, monkeypatch):
    def download(job):
        (Path(job.dest_folder()) / 'partial.part').write_bytes(b'data')
        raise ConnectionError('network lost')
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    task = manager.add_task('https://missav.ai/mimk-290')
    manager._run_task(task)
    assert task.status == 'failed'
    assert Path(task.files.workdir).exists()
    assert manager.cancel_task(task.task_id)
    assert task.status == 'cancelled'
    assert manager.get_task(task.task_id).status == 'cancelled'
    assert not list(Path(task.dest).iterdir())


def test_cleanup_failure_remains_visible_and_retryable(manager, monkeypatch):
    task = manager.add_task('https://missav.ai/mimk-290')
    task.status = 'failed'
    task.files = SimpleNamespace(cleanup=MagicMock(side_effect=OSError('offline')))
    assert manager.cancel_task(task.task_id)
    assert task.status == 'failed'
    assert '清除失敗' in task.error
    assert 'offline' in manager.list_tasks()[0]['error']
    task.files.cleanup.side_effect = None
    assert manager.cancel_task(task.task_id)
    assert task.status == 'cancelled'
    assert manager.get_task(task.task_id).status == 'cancelled'


def test_pending_cancel_never_starts_download(manager):
    task = manager.add_task('https://missav.ai/mimk-290')
    assert manager.cancel_task(task.task_id)
    assert task.status == 'cancelled'
    assert manager.get_task(task.task_id).status == 'cancelled'
    assert task.task_id not in manager._queue
    assert not Path(task.dest).exists()


@pytest.mark.parametrize('status', ['pending', 'preparing', 'downloading', 'subtitles', 'uploading', 'cancelling'])
def test_restart_keeps_unfinished_tasks(manager, tmp_path, status):
    path = tmp_path / 'tasks.json'
    manager._state_path = path
    task = manager.add_task('https://missav.ai/mimk-290', resolution='720', max_workers=3,
                            download_cover=False, enable_subtitles=True, subtitle_mode='zh')
    task.status = status
    task.name = 'MIMK-290'
    task.progress = 42
    task.downloaded_segments = 21
    task.total_segments = 50
    task.nas_settings = {'password': 'must-not-persist'}
    manager._save_tasks()
    restored = tm.TaskManager(state_path=path)
    record = restored.list_tasks()[0]
    assert record['task_id'] == task.task_id
    assert record['status'] == 'failed'
    assert '服務重啟中斷' in record['error']
    assert record['progress'] == 42
    assert record['downloaded_segments'] == 21
    assert record['name'] == 'MIMK-290'
    assert record['url'] == task.url
    assert not restored._queue
    assert 'must-not-persist' not in path.read_text()
    resumed = restored.get_task(task.task_id)
    assert resumed.dest == task.dest
    assert (resumed.resolution, resumed.max_workers, resumed.download_cover) == ('720', 3, False)
    assert resumed.enable_subtitles and resumed.subtitle_mode == 'zh'
    assert restored.restart_task(task.task_id)
    assert restored.list_tasks()[0]['status'] == 'pending'
    assert restored.restart_task(task.task_id) is False


def test_shutdown_preserves_unfinished_snapshot(manager, tmp_path):
    path = tmp_path / 'tasks.json'
    manager._state_path = path
    task = manager.add_task('https://missav.ai/mimk-290')
    manager.stop_dispatcher()
    manager._save_tasks()
    restored = tm.TaskManager(state_path=path)
    assert restored.get_task(task.task_id).status == 'failed'
    assert '服務重啟中斷' in restored.get_task(task.task_id).error


@pytest.mark.parametrize('status', ['completed', 'skipped', 'cancelled', 'failed'])
def test_restart_preserves_terminal_status(manager, tmp_path, status):
    path = tmp_path / 'tasks.json'
    manager._state_path = path
    task = manager.add_task('https://missav.ai/mimk-290')
    manager._finish_task(task, status)
    restored = tm.TaskManager(state_path=path).get_task(task.task_id)
    assert restored.status == status


def test_corrupt_task_file_is_not_silently_overwritten(tmp_path):
    path = tmp_path / 'tasks.json'
    path.write_text('broken')
    with pytest.raises(ValueError):
        tm.TaskManager(state_path=path)
    assert path.read_text() == 'broken'


def test_daemon_uses_persistent_config_directory(manager, monkeypatch, tmp_path):
    from uav_downloader.daemon.server import DaemonServer

    monkeypatch.setenv('CONFIG_DIR', str(tmp_path / 'config'))
    first = DaemonServer()
    task = first.task_manager.add_task('https://missav.ai/mimk-290')
    first.stop()
    second = DaemonServer()
    assert second.task_manager.list_tasks()[0]['task_id'] == task.task_id
    assert second.task_manager.get_task(task.task_id).status == 'failed'
    second.stop()


@pytest.mark.parametrize('cover,mode', [(False, 'ja'), (True, 'all'), (False, 'none')])
def test_worker_applies_cover_and_subtitle_defaults(manager, monkeypatch, cover, mode):
    monkeypatch.setattr(tm.config, 'get_download_cover', lambda: cover)
    monkeypatch.setattr(tm.config, 'get_subtitle_pref', lambda: mode)
    task = manager.add_task('https://missav.ai/mimk-290')
    def download(job):
        assert job.download_cover is cover
        (Path(job.dest_folder()) / 'MIMK-290.mp4').write_bytes(b'video')
        return True
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    subtitles = MagicMock()
    monkeypatch.setattr(manager, '_run_subtitles', subtitles)
    manager._run_task(task)
    assert task.status == 'completed'
    assert subtitles.call_count == int(mode != 'none')
    assert task.subtitle_mode == mode


def test_successful_cancellation_is_retained_for_restart(manager, tmp_path):
    path = tmp_path / 'tasks.json'
    manager._state_path = path
    task = manager.add_task('https://missav.ai/mimk-290')
    assert manager.cancel_task(task.task_id)
    assert manager.list_tasks()[0]['status'] == 'cancelled'
    assert tm.TaskManager(state_path=path).list_tasks()[0]['status'] == 'cancelled'


def test_cleanup_failure_survives_restart_without_claiming_files_removed(manager, tmp_path):
    path = tmp_path / 'tasks.json'
    manager._state_path = path
    task = manager.add_task('https://missav.ai/mimk-290')
    task.files = SimpleNamespace(cleanup=MagicMock(side_effect=PermissionError('permission denied')))
    assert manager.cancel_task(task.task_id)
    assert 'permission denied' in manager.list_tasks()[0]['error']
    restored = tm.TaskManager(state_path=path)
    assert 'permission denied' in restored.list_tasks()[0]['error']
    assert restored.cancel_task(task.task_id)
    assert restored.list_tasks()[0]['status'] == 'cancelled'
    assert '檔案已保留' in restored.list_tasks()[0]['error']


def test_cancelled_task_with_storage_close_failure_stays_visible(manager, monkeypatch):
    from contextlib import ExitStack
    stack = ExitStack()
    def fail_close():
        raise PermissionError('lock permission denied')
    stack.callback(fail_close)
    monkeypatch.setattr(tm, 'ExitStack', lambda: stack)
    task = manager.add_task('https://missav.ai/mimk-290')
    def download(job):
        (Path(job.dest_folder()) / 'partial.part').write_bytes(b'partial')
        manager.cancel_task(task.task_id)
        return False
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    manager._run_task(task)
    assert task.status == 'failed'
    assert 'lock permission denied' in manager.list_tasks()[0]['error']


def test_paused_failed_attempt_with_storage_close_failure_does_not_retry(manager, monkeypatch):
    from contextlib import ExitStack
    attempts = []

    class FailingCloseStack(ExitStack):
        def close(self):
            super().close()
            raise PermissionError('lock permission denied')

    monkeypatch.setattr(tm, 'ExitStack', FailingCloseStack)
    monkeypatch.setattr(tm, '_DOWNLOAD_RETRY_DELAY', 0)
    task = manager.add_task('https://missav.ai/mimk-290')

    def create_site(url, savepath, **kw):
        attempts.append(savepath)

        def download(job):
            (Path(job.dest_folder()) / 'partial.part').write_bytes(b'keep')
            assert manager.pause_task(task.task_id)
            raise ConnectionError('network lost')

        return job_at(savepath, download)

    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', create_site)
    manager._run_task_with_retries(task)

    assert len(attempts) == 1
    assert task.status == 'failed'
    assert 'network lost' in task.error
    assert 'lock permission denied' in task.error
    assert (Path(task.files.workdir) / 'partial.part').read_bytes() == b'keep'


def test_failed_attempt_with_storage_close_failure_finishes_as_failed(manager, monkeypatch):
    from contextlib import ExitStack

    class FailingCloseStack(ExitStack):
        def close(self):
            super().close()
            raise PermissionError('lock permission denied')

    monkeypatch.setattr(tm, 'ExitStack', FailingCloseStack)
    monkeypatch.setattr(tm, '_DOWNLOAD_RETRY_DELAY', 0)
    task = manager.add_task('https://missav.ai/mimk-290')

    def download(job):
        (Path(job.dest_folder()) / 'partial.part').write_bytes(b'keep')
        raise ConnectionError('network lost')

    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    manager._run_task_with_retries(task)

    assert task.status == 'failed'
    assert 'network lost' in task.error
    assert 'lock permission denied' in task.error
    assert (Path(task.files.workdir) / 'partial.part').read_bytes() == b'keep'


def test_cancel_cleanup_and_close_failures_remain_visible_and_preserve_files(manager, monkeypatch):
    from contextlib import ExitStack
    original_cleanup = tm.DownloadFiles.cleanup
    cleanup_calls = []

    class FailingCloseStack(ExitStack):
        def close(self):
            super().close()
            raise PermissionError('lock permission denied')

    def fail_first_cleanup(files, *, cancelled=False):
        cleanup_calls.append(files.workdir)
        if len(cleanup_calls) == 1:
            raise OSError('disk offline')
        return original_cleanup(files, cancelled=cancelled)

    monkeypatch.setattr(tm, 'ExitStack', FailingCloseStack)
    monkeypatch.setattr(tm.DownloadFiles, 'cleanup', fail_first_cleanup)
    task = manager.add_task('https://missav.ai/mimk-290')
    folder = Path(task.dest)
    folder.mkdir()
    (folder / 'unknown.mp4').write_bytes(b'keep')

    def download(job):
        partial = Path(job.dest_folder()) / 'partial.part'
        partial.write_bytes(b'keep')
        manager.cancel_tasks([task.task_id], remove_records=True)
        return False

    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    manager._run_task_with_retries(task)

    assert cleanup_calls == [task.files.workdir]
    assert task.status == 'failed'
    assert 'disk offline' in task.error
    assert 'lock permission denied' in task.error
    assert (Path(task.files.workdir) / 'partial.part').read_bytes() == b'keep'
    assert (folder / 'unknown.mp4').read_bytes() == b'keep'
    assert manager.get_task(task.task_id).status == 'failed'


def test_pause_resume_keeps_segments_and_settings(manager, monkeypatch, tmp_path):
    task = manager.add_task('https://missav.ai/mimk-290', resolution='720', max_workers=3, download_cover=False)
    workdirs = []
    def download(job):
        work = Path(job.dest_folder())
        workdirs.append(work)
        if len(workdirs) == 1:
            job._stage_callback('合併影片片段', 3, 8)
            assert task.to_dict()['phase'] == '合併影片片段'
            assert (task.phase_done, task.phase_total) == (3, 8)
            (work / 'segment.ts').write_bytes(b'keep')
            assert manager.pause_task(task.task_id)
            assert task.status == 'pausing'
            assert not manager.restart_task(task.task_id), 'Wait for the worker before resuming'
            (work / 'last-write.part').write_bytes(b'late write')
            return False
        assert (work / 'segment.ts').read_bytes() == b'keep'
        (work / 'MIMK-290.mp4').write_bytes(b'video')
        return True
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    manager._state_path = tmp_path / 'tasks.json'
    manager._run_task(task)
    assert task.status == 'paused' and task.task_id not in manager._active
    restored = tm.TaskManager(state_path=manager._state_path)
    resumed = restored.get_task(task.task_id)
    assert resumed.status == 'paused'
    assert (resumed.resolution, resumed.max_workers, resumed.download_cover) == ('720', 3, False)
    assert restored.restart_task(task.task_id)
    assert not restored.restart_task(task.task_id), 'Double-click must not enqueue twice'
    restored._run_task(resumed)
    assert resumed.status == 'completed', resumed.error
    assert workdirs[0] == workdirs[1]
    assert (Path(task.dest) / 'MIMK-290.mp4').read_bytes() == b'video'


def test_failed_retry_reuses_task_and_private_workspace(manager, monkeypatch):
    task = manager.add_task('https://missav.ai/mimk-290')
    def fail(job):
        (Path(job.dest_folder()) / 'segment.ts').write_bytes(b'resume')
        raise ConnectionError('network lost')
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, fail))
    manager._queue.remove(task.task_id)
    manager._run_task(task)
    workdir = task.files.workdir
    assert manager.restart_task(task.task_id)
    assert task.status == 'pending' and task.error is None
    assert task.files.workdir == workdir
    assert Path(workdir, 'segment.ts').exists()
    assert manager._queue == [task.task_id]
    assert not manager.restart_task(task.task_id)


@pytest.mark.parametrize('status,action,accepted,expected_status', [
    ('pending', 'pause_task', True, 'paused'),
    ('downloading', 'pause_task', True, 'pausing'),
    ('paused', 'pause_task', False, 'paused'),
    ('failed', 'pause_task', False, 'failed'),
    ('cancelled', 'pause_task', False, 'cancelled'),
    ('completed', 'pause_task', False, 'completed'),
    ('pending', 'restart_task', False, 'pending'),
    ('downloading', 'restart_task', False, 'downloading'),
    ('paused', 'restart_task', True, 'pending'),
    ('failed', 'restart_task', True, 'pending'),
    ('cancelled', 'restart_task', True, 'pending'),
    ('completed', 'restart_task', False, 'completed'),
    ('pending', 'cancel_task', True, 'cancelled'),
    ('downloading', 'cancel_task', True, 'cancelling'),
    ('paused', 'cancel_task', True, 'cancelled'),
    ('failed', 'cancel_task', True, 'cancelled'),
    ('cancelled', 'cancel_task', False, 'cancelled'),
    ('completed', 'cancel_task', False, 'completed'),
])
def test_task_operation_state_matrix(manager, status, action, accepted, expected_status):
    task = manager.add_task('https://missav.ai/mimk-290')
    task.status = status
    if status == 'downloading':
        manager._active[task.task_id] = task
    assert getattr(manager, action)(task.task_id) is accepted
    assert manager.list_tasks()[0]['status'] == expected_status
    if action == 'restart_task' and accepted:
        assert manager.restart_task(task.task_id) is False
        assert manager.list_tasks()[0]['status'] == 'pending'


def test_pending_pause_cancel_restart_and_remove(manager, tmp_path):
    task = manager.add_task('https://missav.ai/mimk-290')
    assert manager.pause_task(task.task_id)
    assert task.status == 'paused' and not manager._queue
    assert manager.cancel_task(task.task_id)
    assert manager.restart_task(task.task_id)
    assert manager._queue == [task.task_id]
    assert not manager.remove_task(task.task_id)
    task.status = 'completed'
    output = tmp_path / 'completed.mp4'
    output.write_bytes(b'keep')
    assert manager.remove_task(task.task_id)
    assert manager.get_task(task.task_id) is None
    assert output.read_bytes() == b'keep'


def test_retry_rejects_another_live_task_with_same_code(manager):
    old = manager.add_task('https://missav.ai/mimk-290')
    old.status = 'failed'
    manager.add_task('https://jable.tv/videos/mimk-290/')
    with pytest.raises(ValueError, match='相同番號'):
        manager.restart_task(old.task_id)
    assert old.status == 'failed'


def test_restored_workspace_cannot_escape_destination(manager, tmp_path):
    path = tmp_path / 'tasks.json'
    manager._state_path = path
    task = manager.add_task('https://missav.ai/mimk-290')
    task.files = tm.DownloadFiles(task.dest, task.task_id)
    manager._save_tasks()
    import json
    records = json.loads(path.read_text())
    records[0]['files']['workdir'] = str(tmp_path / 'unowned')
    path.write_text(json.dumps(records))
    with pytest.raises(ValueError, match='不屬於此任務'):
        tm.TaskManager(state_path=path)


def test_retry_recovers_legacy_owned_segments(manager, monkeypatch):
    task = manager.add_task('https://missav.ai/mimk-290')
    files = tm.DownloadFiles(task.dest, task.task_id)
    Path(files.workdir, 'segment.ts').write_bytes(b'old-segment')
    task.cleanup_unverified = True
    task.status = 'failed'
    assert manager.restart_task(task.task_id)
    def download(job):
        assert job.dest_folder() == files.workdir
        assert Path(job.dest_folder(), 'segment.ts').read_bytes() == b'old-segment'
        manager.pause_task(task.task_id)
        return False
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    manager._run_task(task)
    assert task.status == 'paused'
    assert not task.cleanup_unverified


def test_destination_probe_preserves_existing_files(manager, tmp_path):
    folder = tmp_path / 'videos'
    folder.mkdir()
    (folder / 'keep.mp4').write_bytes(b'original')
    assert manager.check_destination()['success']
    assert [p.name for p in folder.iterdir()] == ['keep.mp4']


def test_legacy_smb_task_restores_current_matching_account(manager, monkeypatch, tmp_path):
    import json
    settings = dict(enabled=True, mode='smb', host='nas', share='share', directory='videos', username='user')
    task = manager.add_task('https://missav.ai/mimk-290')
    task.nas_settings = dict(settings, password='never-save')
    task.status = 'failed'
    path = tmp_path / 'legacy.json'
    record = task.to_dict()
    record.pop('speed_formatted')
    record.pop('final_dest')
    path.write_text(json.dumps([record]))
    monkeypatch.setattr(tm.nas, 'load_settings', lambda secret=False: dict(settings, **({'password':'from-encrypted-config'} if secret else {})))
    restored = tm.TaskManager(state_path=path)
    resumed = restored.get_task(task.task_id)
    assert resumed.dest.startswith(tm.nas.SMB_PATH_ROOT)
    assert resumed.nas_settings['_smb_path'] == resumed.dest
    assert restored.restart_task(task.task_id)
    assert resumed.nas_settings['password'] == 'from-encrypted-config'
    assert 'from-encrypted-config' not in path.read_text()
    assert 'never-save' not in path.read_text()


def test_restored_cancel_removes_only_owned_workspace(manager, tmp_path):
    path = tmp_path / 'tasks.json'
    manager._state_path = path
    task = manager.add_task('https://missav.ai/mimk-290')
    task.files = tm.DownloadFiles(task.dest, task.task_id)
    Path(task.files.workdir, 'segment.ts').write_bytes(b'owned')
    unrelated = Path(task.dest, 'keep.mp4')
    unrelated.write_bytes(b'original')
    task.status = 'paused'
    manager._save_tasks()
    restored = tm.TaskManager(state_path=path)
    assert restored.cancel_task(task.task_id)
    assert not Path(task.files.workdir).exists()
    assert unrelated.read_bytes() == b'original'


def test_clear_completed_keeps_files_history_and_other_states(manager, tmp_path):
    manager._state_path = tmp_path / 'tasks.json'
    folder = tmp_path / 'videos'
    folder.mkdir()
    statuses = ['completed', 'completed', 'failed', 'downloading', 'paused', 'pending', 'cancelled', 'skipped']
    tasks = []
    for i, status in enumerate(statuses):
        task = manager.add_task(f'https://missav.ai/mimk-{300+i}')
        task.status = status
        tasks.append(task)
    manager._active[tasks[1].task_id] = tasks[1]
    video = folder / 'MIMK-300.mp4'
    cover = folder / 'MIMK-300.jpg'
    subtitles = folder / 'MIMK-300.srt'
    for path in (video, cover, subtitles):
        path.write_bytes(b'keep unchanged')
    tm.get_history_manager().record_download(tasks[0].url, title='MIMK-300', dest_dir=str(folder), file_path=str(video))
    tasks[0].files = SimpleNamespace(cleanup=MagicMock(side_effect=AssertionError('Never clean files')))
    assert manager.clear_completed() == 1
    assert manager.get_task(tasks[0].task_id) is None
    assert all(manager.get_task(task.task_id) is task for task in tasks[1:])
    assert tm.get_history_manager().find_downloaded(tasks[0].url) is not None
    for path in (video, cover, subtitles):
        assert path.read_bytes() == b'keep unchanged'
    restored = tm.TaskManager(state_path=manager._state_path)
    assert restored.get_task(tasks[0].task_id) is None
    assert len(restored.list_tasks()) == len(tasks) - 1
    assert manager.clear_completed() == 0


def test_retry_keeps_original_directory_when_same_nas_account_changes_folder(manager, monkeypatch):
    settings = dict(enabled=True, mode='smb', host='nas', share='share', directory='original', username='user')
    task = manager.add_task('https://missav.ai/mimk-290')
    task.nas_settings = settings.copy()
    task.status = 'failed'
    monkeypatch.setattr(tm.nas, 'load_settings', lambda **kw: dict(settings, directory='new-folder', password='saved-secret'))
    assert manager.restart_task(task.task_id)
    assert task.nas_settings['directory'] == 'original'
    assert task.nas_settings['password'] == 'saved-secret'


@pytest.mark.parametrize('field,value', [('host', 'other-nas'), ('share', 'other-share'), ('username', 'other-user')])
def test_retry_never_borrows_credentials_for_changed_nas_account(manager, monkeypatch, field, value):
    settings = dict(enabled=True, mode='smb', host='nas', share='share', directory='original', username='user')
    task = manager.add_task('https://missav.ai/mimk-290')
    task.nas_settings = settings.copy()
    task.status = 'failed'
    monkeypatch.setattr(tm.nas, 'load_settings', lambda **kw: dict(settings, **{field:value, 'password':'different-account-secret'}))
    with pytest.raises(ValueError, match='NAS 設定已變更'):
        manager.restart_task(task.task_id)
    assert 'password' not in task.nas_settings


def test_task_destination_probe_keeps_original_nas_folder_after_settings_change(manager, monkeypatch):
    from contextlib import nullcontext
    settings = dict(enabled=True, mode='smb', host='nas', share='share', directory='original', username='user')
    task = manager.add_task('https://missav.ai/mimk-290')
    task.nas_settings = settings.copy()
    monkeypatch.setattr(tm.nas, 'load_settings', lambda **kw: dict(settings, directory='new-folder', password='saved-secret'))
    connections = []
    def connect(profile, destination):
        connections.append((profile.copy(), destination))
        return nullcontext()
    monkeypatch.setattr(tm.nas, 'open_smb_storage', connect)
    monkeypatch.setattr(tm, 'probe_destination', lambda destination: None)
    assert manager.check_destination(task.task_id)['success']
    assert connections[0][0]['directory'] == 'original'
    assert connections[0][0]['password'] == 'saved-secret'
    assert connections[0][1] == task.dest


def test_resume_unfinished_requires_no_selection_and_preserves_segments(manager):
    states = ['failed', 'paused', 'pending', 'downloading', 'completed', 'cancelled']
    tasks = [manager.add_task(f'https://missav.ai/mimk-{600+i}') for i in range(len(states))]
    manager._queue.clear()
    for task, state in zip(tasks, states):
        task.status = state
    tasks[0].files = tm.DownloadFiles(tasks[0].dest, tasks[0].task_id)
    fragment = Path(tasks[0].files.workdir, 'keep.ts')
    fragment.write_bytes(b'partial video')
    manager._queue.append(tasks[2].task_id)
    result = manager.resume_unfinished()
    assert result == {'resumed': 2, 'errors': [], 'waiting': 3, 'running': 0}
    assert manager._queue == [tasks[2].task_id, tasks[0].task_id, tasks[1].task_id]
    assert [task.status for task in tasks] == ['pending', 'pending', *states[2:]]
    assert fragment.read_bytes() == b'partial video'
    assert manager.resume_unfinished() == {'resumed': 0, 'errors': [], 'waiting': 3, 'running': 0}


def test_resume_unfinished_reports_one_failure_and_continues_others(manager, monkeypatch):
    bad = manager.add_task('https://missav.ai/mimk-600')
    good = manager.add_task('https://missav.ai/mimk-601')
    manager._queue.clear()
    bad.status = good.status = 'failed'
    restart = manager.restart_task
    def attempt(task_id):
        if task_id == bad.task_id:
            raise ValueError('NAS 帳號已變更')
        return restart(task_id)
    monkeypatch.setattr(manager, 'restart_task', attempt)
    result = manager.resume_unfinished()
    assert result['resumed'] == 1
    assert result['errors'] == [{'task_id': bad.task_id, 'error': 'NAS 帳號已變更'}]
    assert bad.status == 'failed' and good.status == 'pending'


def test_resume_unfinished_repairs_waiting_queue_and_wakes_dispatcher(manager, monkeypatch):
    queued = manager.add_task('https://missav.ai/mimk-700')
    orphan = manager.add_task('https://missav.ai/mimk-701')
    running = manager.add_task('https://missav.ai/mimk-702')
    running.status = 'downloading'
    manager._active[running.task_id] = running
    manager._queue = [queued.task_id]
    start = MagicMock()
    monkeypatch.setattr(manager, 'start_dispatcher', start)
    result = manager.resume_unfinished()
    assert manager._queue == [queued.task_id, orphan.task_id]
    assert result['waiting'] == 2 and result['running'] == 1
    start.assert_called_once()
    manager.resume_unfinished()
    assert manager._queue == [queued.task_id, orphan.task_id]


def test_remove_duplicate_codes_preserves_live_tasks_files_history_and_distinct_codes(manager, tmp_path):
    manager._state_path = tmp_path / 'tasks.json'
    live = manager.add_task('https://missav.ai/mimk-054')
    duplicate = manager.add_task('https://jable.tv/videos/MIMK-054-chinese-subtitle/')
    done = manager.add_task('https://missav.ai/mimk-120')
    done.status = 'completed'
    done_duplicate = manager.add_task('https://jable.tv/videos/mimk-120/')
    done_duplicate.status = 'completed'
    partial = manager.add_task('https://missav.ai/mimk-121')
    partial.status = 'failed'
    partial.files = tm.DownloadFiles(partial.dest, partial.task_id)
    fragment = Path(partial.files.workdir, 'keep.ts')
    fragment.write_bytes(b'resumable')
    partial_duplicate = manager.add_task('https://jable.tv/videos/mimk-121/')
    partial_duplicate.status = 'skipped'
    distinct = manager.add_task('https://missav.ai/mimk-0540')
    manager._queue = [live.task_id, distinct.task_id]
    manager._active[live.task_id] = live
    videos = [Path(done.dest, 'MIMK-120.mp4'), Path(done.dest, 'MIMK-120-copy.mp4')]
    for video in videos:
        video.write_bytes(b'completed video')
    tm.get_history_manager().record_download(done.url, title='MIMK-120')
    before_history = tm.get_history_manager().history_file.read_bytes()
    assert manager.remove_duplicates() == {'removed': 3, 'protected': 0}
    assert set(manager._tasks) == {live.task_id, done.task_id, partial.task_id, distinct.task_id}
    assert manager._queue == [live.task_id, distinct.task_id]
    assert fragment.read_bytes() == b'resumable'
    assert all(video.read_bytes() == b'completed video' for video in videos)
    assert tm.get_history_manager().history_file.read_bytes() == before_history
    assert manager.remove_duplicates() == {'removed': 0, 'protected': 0}
    restored = tm.TaskManager(state_path=manager._state_path)
    assert set(restored._tasks) == set(manager._tasks)


def test_remove_duplicates_keeps_both_tasks_when_each_has_recovery_state(manager):
    first = manager.add_task('https://missav.ai/mimk-200')
    first.status = 'failed'
    first.cleanup_unverified = True
    second = manager.add_task('https://jable.tv/videos/mimk-200/')
    second.status = 'paused'
    manager._queue.clear()
    assert manager.remove_duplicates() == {'removed': 0, 'protected': 1}
    assert set(manager._tasks) == {first.task_id, second.task_id}


def test_remove_duplicates_does_not_merge_unidentified_titles(manager):
    a = manager.add_task('https://example.com/watch?id=1')
    b = manager.add_task('https://example.com/watch?id=2')
    a.name = b.name = 'same title without code'
    a.status = b.status = 'cancelled'
    manager._queue.clear()
    assert manager.remove_duplicates() == {'removed': 0, 'protected': 0}


@pytest.mark.parametrize('source', ['history', 'removed_completed', 'removed_queue'])
def test_remove_duplicates_removes_lone_skipped_record(manager, tmp_path, source):
    manager._state_path = tmp_path / 'tasks.json'
    if source == 'history':
        tm.get_history_manager().record_download('https://missav.ai/mimk-290', title='MIMK-290')
    else:
        original = manager.add_task('https://missav.ai/mimk-290')
        if source == 'removed_completed':
            original.status = 'completed'
    skipped = manager.add_task('https://jable.tv/videos/mimk-290/')
    assert skipped.status == 'skipped'
    if source != 'history':
        manager._queue.clear()
        if source == 'removed_completed':
            manager.clear_completed()
        else:
            original.status = 'cancelled'
            manager.remove_task(original.task_id)
    assert list(manager._tasks) == [skipped.task_id]
    history_before = tm.get_history_manager().history_file.read_bytes() if source == 'history' else None
    assert manager.remove_duplicates() == {'removed': 1, 'protected': 0}
    assert not manager._tasks
    if history_before is not None:
        assert tm.get_history_manager().history_file.read_bytes() == history_before
    assert not tm.TaskManager(state_path=manager._state_path)._tasks


def test_remove_duplicates_clears_all_skips_but_waits_for_live_worker(manager):
    tm.get_history_manager().record_download('https://missav.ai/mimk-290', title='MIMK-290')
    first = manager.add_task('https://missav.ai/mimk-290')
    second = manager.add_task('https://jable.tv/videos/mimk-290/')
    manager._active[first.task_id] = first
    assert manager.remove_duplicates() == {'removed': 1, 'protected': 0}
    assert manager.get_task(first.task_id) is first
    assert manager.get_task(second.task_id) is None
    manager._active.clear()
    assert manager.remove_duplicates() == {'removed': 1, 'protected': 0}
    assert not manager._tasks


def test_staging_finishes_video_and_subtitles_before_publishing(manager, monkeypatch, tmp_path):
    staging = tmp_path / 'staging'
    task = manager.add_task('https://missav.ai/mimk-290', staging_dir=str(staging), enable_subtitles=True, subtitle_mode='zh')
    final = Path(task.dest)
    def download(job):
        assert Path(job.dest_folder()).parent == staging
        assert not (final / 'MIMK-290.mp4').exists()
        (Path(job.dest_folder()) / 'MIMK-290.mp4').write_bytes(b'complete-video')
        return True
    def subtitles(current, job):
        assert not (final / 'MIMK-290.mp4').exists()
        (Path(job.dest_folder()) / 'MIMK-290.zh.srt').write_text('subtitle')
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    monkeypatch.setattr(manager, '_run_subtitles', subtitles)
    manager._run_task(task)
    assert task.status == 'completed', task.error
    assert (final / 'MIMK-290.mp4').read_bytes() == b'complete-video'
    assert (final / 'MIMK-290.zh.srt').read_text() == 'subtitle'
    assert not list(staging.iterdir())


def test_staging_keeps_sources_after_publish_failure_and_retries_owned_outputs(manager, monkeypatch, tmp_path):
    manager._state_path = tmp_path / 'tasks.json'
    staging = str(tmp_path / 'staging')
    task = manager.add_task('https://missav.ai/mimk-290', staging_dir=staging)
    def download(job):
        (Path(job.dest_folder()) / 'MIMK-290.mp4').write_bytes(b'complete-video')
        (Path(job.dest_folder()) / 'MIMK-290.zh.srt').write_bytes(b'subtitle')
        return True
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    fs = tm.storage_fs(task.dest)
    publish = fs.publish
    def fail_subtitle(source, target):
        if target.endswith('.srt'):
            raise OSError('destination disconnected')
        return publish(source, target)
    monkeypatch.setattr(fs, 'publish', fail_subtitle)
    manager._run_task(task)
    assert task.status == 'failed'
    assert (Path(task.files.workdir) / 'MIMK-290.mp4').read_bytes() == b'complete-video'
    assert not list(Path(task.dest).glob('*.part'))
    monkeypatch.setattr(fs, 'publish', publish)
    restored = tm.TaskManager(state_path=manager._state_path)
    task = restored.get_task(task.task_id)
    assert restored.restart_task(task.task_id)
    restored._run_task(task)
    assert task.status == 'completed', task.error
    assert (Path(task.dest) / 'MIMK-290.zh.srt').read_bytes() == b'subtitle'
    assert not list(Path(staging).iterdir())


def test_new_subtitle_request_failure_keeps_download_completed(manager, monkeypatch, tmp_path):
    from uav_downloader.subtitles.profiles import ProfileSnapshot

    request = {
        'video_id': 'downloaded-video',
        'selected_stages': ['vad'],
        'target_languages': [],
        'profile_snapshots': {'vad': ProfileSnapshot(
            '{"capabilities":["vad"],"profile_id":"vad"}', None, 'snapshot')},
        'video_path': '/tmp/untrusted-video.mp4',
        'allow_reasoning': True,
        'api_key': 'must-not-persist',
    }
    task = manager.add_task('https://missav.ai/mimk-290', enable_subtitles=True,
                            subtitle_mode='ja', subtitle_request=request)
    calls = []
    def download(job):
        calls.append('download')
        Path(job.dest_folder()).mkdir(parents=True, exist_ok=True)
        (Path(job.dest_folder()) / 'MIMK-290.mp4').write_bytes(b'completed-video')
        return True
    class FailingSubtitleQueue:
        arguments = None
        def submit(self, *args, **kwargs):
            self.arguments = (args, kwargs)
            raise OSError('subtitle queue unavailable')

    queue = FailingSubtitleQueue()
    manager._subtitle_task_manager = queue
    monkeypatch.setattr(manager, '_run_subtitles', lambda *_: pytest.fail('new request must use the independent queue'))
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    manager._run_task(task)

    assert task.status == 'completed'
    assert task.error == '影片完成，字幕未能加入佇列'
    assert (Path(task.dest) / 'MIMK-290.mp4').read_bytes() == b'completed-video'
    assert calls == ['download']
    assert queue.arguments[1]['video_path'] == str(Path(task.dest) / 'MIMK-290.mp4')
    assert queue.arguments[1]['allow_reasoning'] is True
    assert queue.arguments[0][0].startswith('source-v1:')
    assert queue.arguments[0][0] != 'downloaded-video'
    with manager._subtitle_file_manager.resolve(queue.arguments[0][0]) as registered:
        assert registered.video_path == queue.arguments[1]['video_path']
    assert 'api_key' not in task.subtitle_request
    assert 'video_path' not in task.subtitle_request


@pytest.mark.parametrize('policy,expected', [('merge', 'skipped'), ('overwrite', 'completed'), ('new', 'completed')])
def test_batch_policy_controls_existing_video_and_history(manager, monkeypatch, tmp_path, policy, expected):
    from uav_downloader.daemon import download_batch
    source = 'https://missav.ai/mimk-290'
    tm.get_history_manager().record_download(source, title='MIMK-290')
    folder = tmp_path / 'videos' / 'query'
    folder.mkdir(parents=True)
    (folder / 'MIMK-290.mp4').write_bytes(b'old')
    (folder / 'keep.mp4').write_bytes(b'keep')
    options = dict(name='query', policy=policy, urls=[source], request_id='batch-test')
    preview = download_batch.destination(manager, options)
    result = download_batch.submit(manager, dict(options, expected_destination=preview['destination']))
    task = manager.get_task(result['tasks'][0]['task_id'])
    def download(job):
        Path(job.dest_folder(), 'MIMK-290.mp4').write_bytes(b'new')
        return True
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    manager._run_task(task)
    assert task.status == expected, task.error
    assert (folder / 'keep.mp4').read_bytes() == b'keep'
    assert (folder / 'MIMK-290.mp4').read_bytes() == (b'new' if policy == 'overwrite' else b'old')
    if policy == 'new':
        assert Path(task.dest, 'MIMK-290.mp4').read_bytes() == b'new'


def test_batch_rolls_back_queue_when_persistence_fails(manager, monkeypatch):
    from uav_downloader.daemon import download_batch
    options = dict(name='query', urls=['https://example.com/a','https://example.com/b'], request_id='failed')
    preview = download_batch.destination(manager, options)
    monkeypatch.setattr(manager, '_save_tasks', MagicMock(side_effect=OSError('disk full')))
    with pytest.raises(OSError, match='disk full'):
        download_batch.submit(manager, dict(options, expected_destination=preview['destination']))
    assert not manager._tasks and not manager._queue


@pytest.mark.parametrize('staging', [False, True])
def test_restore_shared_smb_roots_keeps_task_workspaces(manager, tmp_path, staging):
    import json
    import os
    from uav_downloader.core.storage import SMB_PATH_ROOT
    root = os.path.join(SMB_PATH_ROOT, 'shared-batch')
    stage = str(tmp_path / 'staging') if staging else ''
    records = []
    for index in range(2):
        task_id = f'task_{index}'
        task = tm.DownloadTask(task_id, f'https://example.com/{index}', root, status='failed',
                               staging_dir=stage, nas_settings={'enabled': True, 'mode': 'smb', '_smb_path': root,
                                                             'host': 'nas.example', 'share': 'videos', 'directory': ''})
        record = {key: getattr(task, key) for key in ('task_id', 'url', 'dest', 'status', 'staging_dir', 'nas_settings')}
        record['files'] = {'workdir': os.path.join(stage or root, f'.uav-{task_id}-partial'),
                           'published': [os.path.join(root, f'{index}.mp4')]}
        records.append(record)
    state = tmp_path / 'shared-tasks.json'
    state.write_text(json.dumps(records))
    restored = tm.TaskManager(state_path=state)
    first, second = list(restored._tasks.values())
    assert first.dest != second.dest
    for task in (first, second):
        assert task.nas_settings['_smb_path'] == task.dest
        assert task.files.destination == task.dest
        assert os.path.dirname(task.files.workdir) == (stage or task.dest)
        assert os.path.dirname(task.files.published[0]) == task.dest
        assert task.files.workdir.endswith(f'.uav-{task.task_id}-partial')
    restored._save_tasks()
    reloaded = tm.TaskManager(state_path=state)
    assert [task.dest for task in reloaded._tasks.values()] == [first.dest, second.dest]


def test_batch_edit_assigns_independent_smb_roots(manager, monkeypatch):
    first = manager.add_task('https://example.com/first')
    second = manager.add_task('https://example.com/second')
    monkeypatch.setattr(tm.nas, 'load_settings', lambda **kw: {'enabled': True, 'mode': 'smb'})
    monkeypatch.setattr(tm.nas, 'test_connection', lambda *a, **kw: None)
    result = manager.update_tasks([first.task_id, second.task_id], storage='settings')
    assert len(result['updated']) == 2
    assert first.dest != second.dest
    assert first.nas_settings['_smb_path'] == first.dest
    assert second.nas_settings['_smb_path'] == second.dest


def batch_payload(manager, request_id, urls, **options):
    from uav_downloader.daemon import download_batch
    body = dict(name='collection', policy='merge', request_id=request_id, urls=urls, **options)
    return dict(body, expected_destination=download_batch.destination(manager, body)['destination'])


@pytest.mark.parametrize('status', ['pending', 'downloading', 'paused', 'cancelling'])
@pytest.mark.parametrize('storage', ['query', 'settings'])
def test_batch_append_preserves_original_and_skips_duplicates(manager, tmp_path, status, storage):
    manager._state_path = tmp_path / 'tasks.json'
    from uav_downloader.daemon import download_batch
    first_body = batch_payload(manager, 'first', ['https://missav.ai/mimk-290'], storage=storage)
    first = download_batch.submit(manager, first_body)['tasks'][0]
    original = manager.get_task(first['task_id'])
    original.status = status
    snapshot = original.to_dict()
    body = batch_payload(manager, 'second', ['https://jable.tv/videos/mimk-290/', 'https://missav.ai/mimk-291'], storage=storage)
    preview = download_batch.destination(manager, body)
    assert preview['busy'] and not preview['overwrite_busy'] and preview['can_submit']
    result = download_batch.submit(manager, body)
    assert [task['status'] for task in result['tasks']] == ['skipped', 'pending']
    assert manager.get_task(first['task_id']).to_dict() == snapshot
    assert {task['dest'] for task in result['tasks']} == {original.dest}
    assert download_batch.submit(manager, body) == result
    assert len(manager._tasks) == 3
    duplicates = download_batch.submit(manager, dict(body, request_id='all-duplicates'))
    assert all(task['status'] == 'skipped' for task in duplicates['tasks'])
    assert len(manager._queue) == 2
    assert not download_batch.destination(manager, dict(body, policy='overwrite'))['can_submit']
    restored = tm.TaskManager(state_path=manager._state_path)
    assert set(restored._tasks) == set(manager._tasks)
    assert restored.get_task(result['tasks'][1]['task_id']).dest == original.dest


def test_batch_append_rechecks_overwrite_after_preview(manager):
    from uav_downloader.daemon import download_batch
    append = batch_payload(manager, 'append', ['https://missav.ai/mimk-291'])
    overwrite = dict(append, request_id='overwrite', policy='overwrite', urls=['https://missav.ai/mimk-290'])
    download_batch.submit(manager, overwrite)
    before_tasks, before_queue = dict(manager._tasks), list(manager._queue)
    preview = download_batch.destination(manager, append)
    assert preview['busy'] and preview['overwrite_busy'] and not preview['can_submit']
    with pytest.raises(ValueError, match='覆寫任務'):
        download_batch.submit(manager, append)
    assert manager._tasks == before_tasks and manager._queue == before_queue


def test_batch_append_concurrent_retry_and_duplicate_requests(manager):
    from concurrent.futures import ThreadPoolExecutor
    from uav_downloader.daemon import download_batch
    first = batch_payload(manager, 'first', ['https://missav.ai/mimk-290'])
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: download_batch.submit(manager, first), range(16)))
    assert all(result == results[0] for result in results)
    assert len(manager._tasks) == len(manager._queue) == 1
    bodies = [batch_payload(manager, str(i), ['https://missav.ai/mimk-291']) for i in range(8)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda body: download_batch.submit(manager, body), bodies))
    assert sum(result['tasks'][0]['status'] == 'pending' for result in results) == 1
    assert len(manager._queue) == 2


def test_batch_append_save_failure_preserves_original(manager, monkeypatch, tmp_path):
    manager._state_path = tmp_path / 'tasks.json'
    from uav_downloader.daemon import download_batch
    body = batch_payload(manager, 'first', ['https://missav.ai/mimk-290'])
    first = download_batch.submit(manager, body)
    before_tasks, before_queue = dict(manager._tasks), list(manager._queue)
    before_state = Path(manager._state_path).read_bytes()
    monkeypatch.setattr(manager, '_save_tasks', MagicMock(side_effect=OSError('disk full')))
    with pytest.raises(OSError, match='disk full'):
        download_batch.submit(manager, batch_payload(manager, 'second', ['https://missav.ai/mimk-291']))
    assert manager._tasks == before_tasks and manager._queue == before_queue
    assert Path(manager._state_path).read_bytes() == before_state
    assert download_batch.submit(manager, body) == first


def test_batch_append_cancel_preserves_other_batch_files(manager, tmp_path):
    manager._state_path = tmp_path / 'tasks.json'
    from uav_downloader.daemon import download_batch
    from uav_downloader.daemon.download_files import DownloadFiles
    first = download_batch.submit(manager, batch_payload(manager, 'first', ['https://missav.ai/mimk-290']))
    second = download_batch.submit(manager, batch_payload(manager, 'second', ['https://missav.ai/mimk-291']))
    tasks = [manager.get_task(result['tasks'][0]['task_id']) for result in (first, second)]
    for index, task in enumerate(tasks):
        task.files = DownloadFiles(task.dest, task.task_id)
        Path(task.files.workdir, f'{index}.mp4').write_bytes(bytes([index]))
        task.files.publish(task.cancelled_event)
    manager._save_tasks()
    restored = tm.TaskManager(state_path=manager._state_path)
    assert restored.cancel_task(tasks[0].task_id)
    assert not Path(tasks[0].dest, '0.mp4').exists()
    assert Path(tasks[1].dest, '1.mp4').read_bytes() == bytes([1])
    assert Path(tasks[1].files.workdir).is_dir()


@pytest.mark.parametrize('status', ['pending', 'paused', 'failed', 'cancelled'])
def test_start_now_bypasses_limit_once_and_preserves_settings(manager, monkeypatch, status):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    manager.max_concurrent = 1
    occupied = manager.add_task('https://missav.ai/mimk-100')
    task = manager.add_task('https://missav.ai/mimk-101')
    task.status = status
    if status != 'pending':
        manager._queue.remove(task.task_id)
    manager._queue.remove(occupied.task_id)
    manager._active[occupied.task_id] = occupied
    started, release = threading.Event(), threading.Event()
    calls = []
    def worker(current):
        calls.append(current.task_id)
        started.set()
        release.wait(3)
        with manager._lock:
            manager._active.pop(current.task_id, None)
    monkeypatch.setattr(manager, '_run_task_with_retries', worker)
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: manager.start_now(task.task_id), range(16)))
        assert started.wait(1)
        assert results.count(True) == 1
        assert calls == [task.task_id]
        assert manager.max_concurrent == 1 and len(manager._active) == 2
        assert occupied.task_id in manager._active and task.task_id not in manager._queue
    finally:
        release.set()
        if task.thread:
            task.thread.join(2)


def test_start_now_does_not_release_extra_normal_slots(manager, monkeypatch):
    import threading
    manager.max_concurrent = 1
    tasks = [manager.add_task(f'https://missav.ai/mimk-{i}') for i in (100,101,102)]
    occupied, forced, waiting = tasks
    manager._queue.remove(occupied.task_id)
    manager._active[occupied.task_id] = occupied
    forced_started, waiting_started, release = threading.Event(), threading.Event(), threading.Event()
    def worker(task):
        (forced_started if task is forced else waiting_started).set()
        release.wait(3)
        with manager._lock:
            manager._active.pop(task.task_id, None)
    monkeypatch.setattr(manager, '_run_task_with_retries', worker)
    dispatcher = threading.Thread(target=manager._dispatch_loop)
    try:
        assert manager.start_now(forced.task_id)
        assert forced_started.wait(1)
        dispatcher.start()
        assert not waiting_started.wait(.1)
        release.set()
        forced.thread.join(2)
        assert not waiting_started.wait(.1), 'The ordinary limit must still count the occupied task'
        with manager._lock:
            manager._active.pop(occupied.task_id)
        assert waiting_started.wait(2)
    finally:
        manager._running = False
        release.set()
        if dispatcher.ident:
            dispatcher.join(2)
        if waiting.thread:
            waiting.thread.join(2)


def test_start_now_rejects_duplicates_and_finished_tasks(manager, monkeypatch):
    running = manager.add_task('https://missav.ai/mimk-100')
    duplicate = manager.add_task('https://jable.tv/videos/mimk-100/')
    duplicate.status = 'pending'
    with pytest.raises(ValueError, match='相同'):
        manager.start_now(duplicate.task_id)
    for status in ('completed', 'skipped', 'downloading', 'pausing'):
        running.status = status
        assert not manager.start_now(running.task_id)
    assert not manager.start_now('missing')


@pytest.mark.parametrize('failure', ['construct', 'start'])
def test_start_now_thread_failure_preserves_queue(manager, monkeypatch, failure):
    task = manager.add_task('https://missav.ai/mimk-100')
    before = list(manager._queue)
    if failure == 'construct':
        monkeypatch.setattr(tm.threading, 'Thread', MagicMock(side_effect=RuntimeError('no threads')))
    else:
        monkeypatch.setattr(tm.threading.Thread, 'start', MagicMock(side_effect=RuntimeError('no threads')))
    with pytest.raises(RuntimeError, match='no threads'):
        manager.start_now(task.task_id)
    assert manager._queue == before and not manager._active


def test_start_now_preserves_subtitle_only_retry_history_exemption(manager, monkeypatch):
    task = manager.add_task('https://missav.ai/mimk-100', enable_subtitles=True, subtitle_mode='ja')
    task.name, task.status = 'MIMK-100', 'completed'
    tm.get_history_manager().record_download(task.url, title=task.name)
    assert manager.restart_task(task.task_id, subtitles_only=True)
    occupied = manager.add_task('https://missav.ai/mimk-101')
    manager._queue.remove(occupied.task_id)
    manager._active[occupied.task_id] = occupied
    manager.max_concurrent = 1
    thread = MagicMock()
    monkeypatch.setattr(tm.threading, 'Thread', MagicMock(return_value=thread))
    assert manager.start_now(task.task_id)
    thread.start.assert_called_once_with()
    assert task.subtitles_only and len(manager._active) == 2


def test_batch_cancel_stops_entire_selection_before_cleaning(manager, monkeypatch):
    tasks = [manager.add_task(f'https://missav.ai/batch-{i}') for i in range(4)]
    tasks[0].status = 'downloading'
    manager._active[tasks[0].task_id] = object()
    tasks[1].status = 'failed'
    tasks[3].status = 'completed'
    cleaned = []
    original = manager._cleanup_cancelled

    def cleanup(task):
        assert all(t.cancelled_event.is_set() for t in tasks[:3])
        assert not any(t.task_id in manager._queue for t in tasks[:3])
        cleaned.append(task.task_id)
        if task is tasks[1]:
            task.status, task.error = 'failed', 'NAS 離線'
        else:
            original(task)

    monkeypatch.setattr(manager, '_cleanup_cancelled', cleanup)
    ids = [t.task_id for t in tasks]
    result = manager.cancel_tasks(ids + [ids[0], 'missing'])
    assert result == {'accepted': ids[:3], 'skipped': [ids[3], 'missing'], 'errors': []}
    assert cleaned == ids[1:3], 'One cleanup failure must not stop the batch'
    assert [t.status for t in tasks] == ['cancelling', 'failed', 'cancelled', 'completed']
    assert not tasks[3].cancelled_event.is_set()


@pytest.mark.parametrize('ids', [None, [], 'one', ['one', 2], ['']])
def test_batch_cancel_rejects_invalid_selection_before_mutating(manager, ids):
    task = manager.add_task('https://missav.ai/batch-invalid')
    with pytest.raises(ValueError):
        manager.cancel_tasks(ids)
    assert task.status == 'pending'
    assert not task.cancelled_event.is_set()


def test_batch_remove_preserves_completed_and_unverified_files(manager, tmp_path):
    tasks = [manager.add_task(f'https://missav.ai/remove-{i}') for i in range(4)]
    files = tm.DownloadFiles(tasks[0].dest, tasks[0].task_id)
    video = Path(tasks[0].dest) / 'finished.mp4'
    video.write_bytes(b'keep')
    files.published.append(str(video))
    tasks[0].files = files
    tasks[0].status = 'completed'
    tasks[1].status = 'cancelled'
    tasks[2].status = 'failed'
    tasks[2].cleanup_unverified = True
    ids = [t.task_id for t in tasks]
    workspace = Path(tasks[2].dest) / f'.uav-{tasks[2].task_id}-unknown'
    workspace.mkdir()
    unknown = workspace / 'segment.part'
    unknown.write_bytes(b'preserve')
    result = manager.cancel_tasks(ids, remove_records=True)
    assert result['unverified'] == [ids[2]]
    assert all(manager.get_task(tid) is None for tid in ids)
    assert video.read_bytes() == b'keep'
    assert unknown.read_bytes() == b'preserve'


def test_batch_removal_finishes_in_worker_without_browser_polling(manager, monkeypatch, tmp_path):
    manager._state_path = tmp_path / 'tasks.json'
    task = manager.add_task('https://missav.ai/removal-worker')
    def download(job):
        Path(job._temp_folder).mkdir(parents=True, exist_ok=True)
        (Path(job._temp_folder) / '000001.ts').write_bytes(b'segment')
        manager.cancel_tasks([task.task_id], remove_records=True)
        assert manager.get_task(task.task_id) is task
        assert task.status == 'cancelling'
        import json
        saved = json.loads(manager._state_path.read_text())
        assert next(record for record in saved if record['task_id'] == task.task_id)['remove_after_cancel'] is True
        return False
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    manager._run_task(task)
    assert manager.get_task(task.task_id) is None
    assert not Path(task.files.workdir).exists()


def test_retry_after_failed_removal_clears_removal_intent(manager, monkeypatch):
    task = manager.add_task('https://missav.ai/retry-removal')
    task.status = 'failed'
    task.files = tm.DownloadFiles(task.dest, task.task_id)
    def fail_cleanup(**kwargs):
        raise OSError('permission denied')
    monkeypatch.setattr(task.files, 'cleanup', fail_cleanup)
    manager.cancel_tasks([task.task_id], remove_records=True)
    assert task.remove_after_cancel and task.status == 'failed'
    assert 'permission denied' in task.error
    assert manager.restart_task(task.task_id)
    assert task.status == 'pending'
    assert task.remove_after_cancel is False


def test_batch_removal_saves_intent_and_result_once_each(manager, monkeypatch, tmp_path):
    tasks = [manager.add_task(f'https://missav.ai/save-batch-{i}') for i in range(4)]
    manager._state_path = tmp_path / 'tasks.json'
    replace = MagicMock(wraps=tm.os.replace)
    monkeypatch.setattr(tm.os, 'replace', replace)
    manager.cancel_tasks([task.task_id for task in tasks], remove_records=True)
    assert replace.call_count == 2, 'Persist batch intent and final result, not the entire queue per item'


def test_restored_unverified_task_can_be_removed_without_deleting_its_workspace(manager, tmp_path):
    manager._state_path = tmp_path / 'tasks.json'
    task = manager.add_task('https://missav.ai/restored-unknown')
    task.status = 'failed'
    manager._save_tasks()
    workspace = Path(task.dest) / f'.uav-{task.task_id}-old'
    workspace.mkdir(parents=True)
    fragment = workspace / 'fragment.part'
    fragment.write_bytes(b'keep')
    restored = tm.TaskManager(state_path=manager._state_path)
    assert restored.get_task(task.task_id).cleanup_unverified
    result = restored.cancel_tasks([task.task_id], remove_records=True)
    assert result['unverified'] == [task.task_id]
    assert restored.get_task(task.task_id) is None
    assert fragment.read_bytes() == b'keep'
    assert tm.TaskManager(state_path=manager._state_path).get_task(task.task_id) is None


def test_unverified_cancel_then_restart_and_remove_reports_preserved_files(manager, tmp_path):
    manager._state_path = tmp_path / 'tasks.json'
    task = manager.add_task('https://missav.ai/unknown-cancel-first')
    task.status = 'failed'
    manager._save_tasks()
    workspace = Path(task.dest) / f'.uav-{task.task_id}-old'
    workspace.mkdir(parents=True)
    fragment = workspace / 'fragment.part'
    fragment.write_bytes(b'keep')
    first = tm.TaskManager(state_path=manager._state_path)
    assert first.cancel_task(task.task_id)
    assert first.get_task(task.task_id).status == 'cancelled'
    assert '保留' in first.get_task(task.task_id).error
    second = tm.TaskManager(state_path=manager._state_path)
    assert second.get_task(task.task_id).cleanup_unverified
    result = second.cancel_tasks([task.task_id], remove_records=True)
    assert result['unverified'] == [task.task_id]
    assert second.get_task(task.task_id) is None
    assert fragment.read_bytes() == b'keep'


def test_worker_retries_download_five_times_before_failing(manager, monkeypatch):
    calls = []
    task = manager.add_task('https://missav.ai/mimk-290')
    def download(job):
        calls.append(1)
        raise ConnectionError('offline')
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    monkeypatch.setattr(tm, '_DOWNLOAD_RETRY_DELAY', 0, raising=False)
    manager._run_task_with_retries(task)
    assert len(calls) == 6
    assert task.status == 'failed'
    assert 'offline' in task.error
    assert task.task_id not in manager._active


def test_worker_stops_retrying_after_success(manager, monkeypatch):
    calls = []
    task = manager.add_task('https://missav.ai/mimk-290')
    def download(job):
        calls.append(1)
        if len(calls) < 3:
            raise ConnectionError('offline')
        (Path(job.dest_folder()) / 'MIMK-290.mp4').write_bytes(b'video')
        return True
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    monkeypatch.setattr(tm, '_DOWNLOAD_RETRY_DELAY', 0, raising=False)
    manager._run_task_with_retries(task)
    assert len(calls) == 3
    assert task.status == 'completed'
    assert (Path(task.dest) / 'MIMK-290.mp4').read_bytes() == b'video'


def test_cancel_during_retry_wait_stops_and_cleans(manager, monkeypatch):
    calls = []
    task = manager.add_task('https://missav.ai/mimk-290')
    def download(job):
        calls.append(1)
        (Path(job.dest_folder()) / 'partial').write_bytes(b'partial')
        raise ConnectionError('offline')
    def wait(task, seconds):
        assert manager.cancel_task(task.task_id)
        return True
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    monkeypatch.setattr(manager, '_wait_for_download_retry', wait, raising=False)
    manager._run_task_with_retries(task)
    assert len(calls) == 1
    assert task.status == 'cancelled'
    assert not Path(task.files.workdir).exists()


def test_publication_failure_retries_without_redownloading(manager, monkeypatch):
    task = manager.add_task('https://missav.ai/mimk-290')
    attempts = []
    def download(job):
        (Path(job.dest_folder()) / 'MIMK-290.mp4').write_bytes(b'video')
        return True
    publish = tm.DownloadFiles.publish
    def flaky(files, *args, **kwargs):
        attempts.append(1)
        if len(attempts) < 3:
            raise OSError('storage offline')
        return publish(files, *args, **kwargs)
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    monkeypatch.setattr(tm.DownloadFiles, 'publish', flaky)
    monkeypatch.setattr(tm, '_DOWNLOAD_RETRY_DELAY', 0)
    manager._run_task_with_retries(task)
    assert len(attempts) == 3
    assert task.status == 'completed'
    assert (Path(task.dest) / 'MIMK-290.mp4').read_bytes() == b'video'


def test_pause_during_retry_wait_preserves_partials(manager, monkeypatch):
    task = manager.add_task('https://missav.ai/mimk-290')
    calls = []
    def download(job):
        calls.append(1)
        (Path(job.dest_folder()) / 'partial').write_bytes(b'partial')
        raise ConnectionError('offline')
    def wait(task, seconds):
        assert manager.pause_task(task.task_id)
        return True
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    monkeypatch.setattr(manager, '_wait_for_download_retry', wait)
    manager._run_task_with_retries(task)
    assert len(calls) == 1
    assert task.status == 'paused'
    assert (Path(task.files.workdir) / 'partial').read_bytes() == b'partial'


def test_publication_failure_gives_up_after_five_retries(manager, monkeypatch):
    task = manager.add_task('https://missav.ai/mimk-290')
    downloads, publications = [], []
    def download(job):
        downloads.append(1)
        (Path(job.dest_folder()) / 'MIMK-290.mp4').write_bytes(b'video')
        return True
    def fail_publish(*args, **kwargs):
        publications.append(1)
        raise OSError('storage offline')
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    monkeypatch.setattr(tm.DownloadFiles, 'publish', fail_publish)
    monkeypatch.setattr(tm, '_DOWNLOAD_RETRY_DELAY', 0)
    manager._run_task_with_retries(task)
    assert len(downloads) == 1
    assert len(publications) == 6
    assert task.status == 'failed'
    assert (Path(task.files.workdir) / 'MIMK-290.mp4').read_bytes() == b'video'


def test_failed_status_is_visible_only_after_final_attempt(manager, monkeypatch):
    task = manager.add_task('https://missav.ai/mimk-290')
    observed = []
    def download(job):
        observed.append(task.status)
        raise ConnectionError('offline')
    original_save = manager._save_tasks
    def record_save():
        observed.append(task.status)
        original_save()
    monkeypatch.setattr(manager, '_save_tasks', record_save)
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    monkeypatch.setattr(tm, '_DOWNLOAD_RETRY_DELAY', 0)
    manager._run_task_with_retries(task)
    first_failed = observed.index('failed')
    assert 'failed' not in observed[:first_failed]
    assert observed.count('downloading') >= 6
    assert task.status == 'failed'


@pytest.fixture
def hls_segments(tmp_path):
    import shutil
    import subprocess

    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        pytest.skip('需要 FFmpeg 與 ffprobe')
    subprocess.run([
        'ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=64x64:r=10',
        '-t', '4', '-c:v', 'libx264', '-threads', '1', '-g', '10', '-sc_threshold', '0',
        '-f', 'segment', '-segment_time', '1', str(tmp_path / '%06d.ts'),
    ], check=True)
    return [path.read_bytes() for path in sorted(tmp_path.glob('*.ts'))]


def assert_partial_video(path, frames):
    import subprocess

    count = subprocess.check_output([
        'ffprobe', '-v', 'error', '-select_streams', 'v:0', '-count_frames',
        '-show_entries', 'stream=nb_read_frames', '-of', 'csv=p=0', str(path),
    ], text=True)
    assert int(count) == frames


def test_force_merge_restored_task_uses_only_saved_segments(manager, monkeypatch, tmp_path, hls_segments):
    import json

    manager._state_path = tmp_path / 'tasks.json'
    task = manager.add_task('https://missav.ai/mimk-290', folder_policy='overwrite',
                            enable_subtitles=True, subtitle_mode='ja')
    task.files = tm.DownloadFiles(task.dest, task.task_id)
    task.status, task.name = 'failed', '測試影片'
    task.downloaded_segments, task.total_segments = 3, 4
    segments = Path(task.files.workdir) / 'segments'
    segments.mkdir()
    for index in (2, 0, 3):
        (segments / f'{index:06d}.mp4').write_bytes(hls_segments[index])
    (segments / '000001.mp4.part').write_bytes(hls_segments[1])
    original = Path(task.dest) / '測試影片.mp4'
    original.write_bytes(b'existing-full-video')
    manager._save_tasks()
    create_site = MagicMock(side_effect=AssertionError('合併不應連線至原來源'))
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', create_site)
    restored = tm.TaskManager(state_path=manager._state_path)
    payload = restored.force_merge_tasks([task.task_id, 'missing', task.task_id])
    assert payload == {'accepted': [task.task_id], 'skipped': ['missing']}
    task = restored.get_task(task.task_id)
    set_phase = MagicMock(wraps=task.set_phase)
    monkeypatch.setattr(task, 'set_phase', set_phase)
    restored._run_task_with_retries(task)

    assert [phase_call.args for phase_call in set_phase.call_args_list[:6]] == [
        ('強制合併影片片段', 0, 3),
        ('強制合併影片片段', 1, 3),
        ('強制合併影片片段', 2, 3),
        ('強制合併影片片段', 3, 3),
        ('重新封裝不完整影片',),
        ('儲存不完整影片',),
    ]
    assert task.status == 'completed', task.error
    assert task.progress == 100
    assert task.force_merged_file == '【強制合併】測試影片.mp4'
    assert task.force_merged_file in task.phase
    assert_partial_video(Path(task.dest) / task.force_merged_file, 30)
    record, = json.loads(manager._state_path.read_text())
    assert 'force_merged_file' not in record
    assert record['files']['force_merged_file'] == task.force_merged_file
    reloaded = tm.TaskManager(state_path=manager._state_path)
    assert reloaded.list_tasks()[0]['force_merged_file'] == task.force_merged_file
    assert not reloaded.restart_task(task.task_id, subtitles_only=True)
    assert original.read_bytes() == b'existing-full-video'
    assert len(list(segments.iterdir())) == 4
    assert tm.get_history_manager().find_downloaded({'url': task.url, 'title': task.name}) is None
    create_site.assert_not_called()


def test_force_merge_restored_task_with_merged_source(manager, tmp_path, hls_segments):
    manager._state_path = tmp_path / 'tasks.json'
    task = manager.add_task('https://missav.ai/mimk-290')
    task.files = tm.DownloadFiles(task.dest, task.task_id)
    task.status, task.name = 'failed', 'MIMK-290'
    task.downloaded_segments = task.total_segments = 1
    merged = Path(task.files.workdir) / 'segments' / '.uav-remux' / 'merged.ts'
    merged.parent.mkdir(parents=True)
    merged.write_bytes(hls_segments[0])
    manager._save_tasks()

    restored = tm.TaskManager(state_path=manager._state_path)
    assert restored.force_merge_tasks([task.task_id])['accepted'] == [task.task_id]
    task = restored.get_task(task.task_id)
    restored._run_task_with_retries(task)

    assert task.status == 'completed', task.error
    assert_partial_video(Path(task.dest) / task.force_merged_file, 10)
    assert merged.read_bytes() == hls_segments[0]


def test_force_merge_waits_for_inflight_segment_before_export(manager, monkeypatch, hls_segments):
    import threading

    task = manager.add_task('https://missav.ai/mimk-290')
    started, release = threading.Event(), threading.Event()

    def download(job):
        folder = Path(job._temp_folder)
        folder.mkdir()
        (folder / '000000.mp4').write_bytes(hls_segments[0])
        job._progress_callback(1, 4, 0)
        started.set()
        assert release.wait(5)
        (folder / '000002.mp4').write_bytes(hls_segments[2])
        return not job._cancel_job

    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    assert manager.start_now(task.task_id)
    try:
        assert started.wait(5)
        assert manager.force_merge_tasks([task.task_id])['accepted'] == [task.task_id]
        assert manager.force_merge_tasks([task.task_id])['skipped'] == [task.task_id]
        assert not list(Path(task.dest).glob('【強制合併】*.mp4'))
    finally:
        release.set()
        task.thread.join(5)
    assert not task.thread.is_alive()
    manager._run_task_with_retries(task)

    assert task.status == 'completed', task.error
    assert_partial_video(Path(task.dest) / '【強制合併】MIMK-290.mp4', 20)
    assert not tm.existing_video(task.dest, task.url)
    assert manager.add_task(task.url).status == 'pending'
    assert len(list((Path(task.files.workdir) / 'segments').glob('*.mp4'))) == 2


def test_force_merge_failure_keeps_segments_and_can_retry(manager):
    task = manager.add_task('https://missav.ai/mimk-290')
    task.files = tm.DownloadFiles(task.dest, task.task_id)
    task.status, task.name = 'failed', 'MIMK-290'
    task.downloaded_segments, task.total_segments = 1, 2
    segments = Path(task.files.workdir) / 'segments'
    segments.mkdir()
    corrupt = segments / '000001.mp4'
    corrupt.write_bytes(b'corrupt')

    assert manager.force_merge_tasks([task.task_id])['accepted'] == [task.task_id]
    manager._run_task_with_retries(task)

    assert task.status == 'failed'
    assert '封裝失敗' in task.error
    assert not list(Path(task.dest).glob('【強制合併】*.mp4'))
    assert corrupt.read_bytes() == b'corrupt'
    assert manager.list_tasks()[0]['can_force_merge']



def test_force_merge_interrupted_snapshot_restores_paused_and_is_rollback_compatible(manager, tmp_path):
    import json

    manager._state_path = tmp_path / 'tasks.json'
    task = manager.add_task('https://missav.ai/mimk-290')
    task.files = tm.DownloadFiles(task.dest, task.task_id)
    task.status, task.name = 'failed', 'MIMK-290'
    task.downloaded_segments, task.total_segments = 1, 2
    assert manager.force_merge_tasks([task.task_id])['accepted'] == [task.task_id]
    assert 'progress_unit' not in json.loads(manager._state_path.read_text())[0]

    restored = tm.TaskManager(state_path=manager._state_path)
    result = restored.list_tasks()[0]
    assert result['status'] == 'paused'
    assert '中斷強制合併' in result['phase']
    assert result['can_force_merge']



def test_force_merge_keeps_both_exports_for_same_long_name(manager, hls_segments):
    from uav_downloader.daemon.download_files import FORCE_MERGE_PREFIX, _truncate_target_name

    task = manager.add_task('https://missav.ai/mimk-290')
    task.files = tm.DownloadFiles(task.dest, task.task_id)
    task.status, task.name = 'failed', '影' * 96
    task.downloaded_segments, task.total_segments = 1, 2
    segments = Path(task.files.workdir) / 'segments'
    segments.mkdir()
    (segments / '000000.mp4').write_bytes(hls_segments[0])
    longest_folder = str(Path(task.files.workdir) / '.uav-partial-12345678')
    original_stem = _truncate_target_name(task.name, longest_folder, Path(task.files.workdir).name,
                                          marker=FORCE_MERGE_PREFIX)
    original = Path(task.dest) / f'{original_stem}.mp4'
    original.write_bytes(b'existing-partial-video')

    assert manager.force_merge_tasks([task.task_id])['accepted'] == [task.task_id]
    manager._run_task_with_retries(task)
    assert task.status == 'completed', task.error
    assert task.force_merged_file.startswith(FORCE_MERGE_PREFIX)
    assert len(task.force_merged_file.encode()) <= 255
    assert task.force_merged_file != original.name
    assert original.read_bytes() == b'existing-partial-video'
    assert_partial_video(Path(task.dest) / task.force_merged_file, 10)


def test_concurrent_force_merges_keep_both_exports_for_same_name(manager, monkeypatch, hls_segments):
    import threading

    tasks = [manager.add_task(f'https://missav.ai/mimk-{i}') for i in (290, 291)]
    for task in tasks:
        task.files = tm.DownloadFiles(task.dest, task.task_id)
        task.status, task.name = 'failed', '同名影片'
        task.downloaded_segments, task.total_segments = 1, 2
        segments = Path(task.files.workdir) / 'segments'
        segments.mkdir()
        (segments / '000000.mp4').write_bytes(hls_segments[0])

    barrier = threading.Barrier(2, timeout=10)
    real_publish = tm.DownloadFiles.publish

    def concurrent_publish(files, *args, **kwargs):
        if (Path(files.workdir) / '【強制合併】同名影片.mp4').exists():
            barrier.wait()
        return real_publish(files, *args, **kwargs)

    monkeypatch.setattr(tm.DownloadFiles, 'publish', concurrent_publish)
    ids = [task.task_id for task in tasks]
    assert manager.force_merge_tasks(ids)['accepted'] == ids
    workers = [threading.Thread(target=manager._run_task_with_retries, args=(task,)) for task in tasks]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(15)
        assert not worker.is_alive()

    assert all(task.status == 'completed' for task in tasks), [task.error for task in tasks]
    outputs = list(Path(tasks[0].dest).glob('【強制合併】*.mp4'))
    assert len(outputs) == 2
    for output in outputs:
        assert_partial_video(output, 10)



@pytest.mark.parametrize("legacy", [False, True])
def test_force_merge_handles_byte_download_after_restart(manager, monkeypatch, tmp_path, legacy):
    import json
    import threading

    manager._state_path = tmp_path / 'tasks.json'
    task = manager.add_task('https://supjav.com/example.html')
    started, release = threading.Event(), threading.Event()

    def download(job):
        job._progress_unit = 'bytes'
        Path(job._dest_folder, 'fixture.mp4.part').write_bytes(b'direct video bytes')
        job._progress_callback(10, 20, 0)
        started.set()
        assert release.wait(5)
        return False

    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    assert manager.start_now(task.task_id)
    try:
        assert started.wait(5)
        assert manager.pause_task(task.task_id)
    finally:
        release.set()
        task.thread.join(5)
    assert not task.thread.is_alive()
    record = json.loads(manager._state_path.read_text())[0]
    assert 'progress_unit' not in record
    assert record['files']['progress_unit'] == 'bytes'

    if legacy:
        del record['files']['progress_unit']
        manager._state_path.write_text(json.dumps([record]))
    restored = tm.TaskManager(state_path=manager._state_path)
    assert restored.list_tasks()[0]['can_force_merge'] is legacy
    result = restored.force_merge_tasks([task.task_id])
    if legacy:
        assert result['accepted'] == [task.task_id]
        restored._run_task_with_retries(restored.get_task(task.task_id))
        assert '請先續傳' in restored.list_tasks()[0]['phase']
        assert (Path(task.files.workdir) / 'fixture.mp4.part').read_bytes() == b'direct video bytes'
        assert not list(Path(task.dest).glob('【強制合併】*.mp4'))
    else:
        assert result['skipped'] == [task.task_id]
    assert restored.list_tasks()[0]['status'] == 'paused'


def test_force_merge_upload_finishes_before_shutdown_and_smb_close_error(manager, monkeypatch, tmp_path, hls_segments):
    from contextlib import contextmanager

    manager._state_path = tmp_path / 'tasks.json'
    task = manager.add_task('https://missav.ai/mimk-290')
    task.nas_settings = dict(enabled=True, mode='upload', host='nas', share='share',
                             directory='original', password='saved-secret')
    task.files = tm.DownloadFiles(task.dest, task.task_id)
    task.status, task.name = 'failed', 'MIMK-290'
    task.downloaded_segments, task.total_segments = 1, 2
    segments = Path(task.files.workdir) / 'segments'
    segments.mkdir()
    (segments / '000000.mp4').write_bytes(hls_segments[0])
    remote = tmp_path / 'remote'
    remote.mkdir()

    @contextmanager
    def connect(settings, destination):
        assert settings['directory'] == 'original'
        assert destination == str(remote)
        yield
        assert task.status == 'completed'
        assert manager.clear_completed([task.task_id]) == 0
        manager.stop_dispatcher()
        raise OSError('SMB close failed')

    monkeypatch.setattr(tm.nas, 'smb_destination', lambda: str(remote))
    monkeypatch.setattr(tm.nas, 'open_smb_storage', connect)
    assert manager.force_merge_tasks([task.task_id])['accepted'] == [task.task_id]
    manager._run_task_with_retries(task)

    assert task.status == 'completed'
    assert '收尾時發生錯誤' in task.phase
    assert task.force_merged_file == '【強制合併】MIMK-290.mp4'
    assert not list(Path(task.dest).glob('*.mp4'))
    assert_partial_video(remote / task.force_merged_file, 10)
    assert (segments / '000000.mp4').is_file()
    restored = tm.TaskManager(state_path=manager._state_path)
    result, = restored.list_tasks()
    assert result['status'] == 'completed'
    assert result['progress'] == 100
    assert result['force_merged_file'] == task.force_merged_file


@pytest.mark.parametrize('stop_service', [False, True])
def test_force_merge_stopped_before_publish_leaves_no_output(manager, monkeypatch, hls_segments, stop_service):
    task = manager.add_task('https://missav.ai/mimk-290')
    task.files = tm.DownloadFiles(task.dest, task.task_id)
    task.status, task.name = 'failed', 'MIMK-290'
    task.downloaded_segments, task.total_segments = 1, 2
    segments = Path(task.files.workdir) / 'segments'
    segments.mkdir()
    (segments / '000000.mp4').write_bytes(hls_segments[0])

    original_publish = tm.DownloadFiles.publish

    def publish(files, *args, commit, **kwargs):
        def stop_before_commit(*publication):
            if stop_service:
                manager.stop_dispatcher()
            else:
                assert manager.cancel_task(task.task_id)
            return commit(*publication)

        return original_publish(files, *args, commit=stop_before_commit, **kwargs)

    monkeypatch.setattr(tm.DownloadFiles, 'publish', publish)
    assert manager.force_merge_tasks([task.task_id])['accepted'] == [task.task_id]
    manager._run_task_with_retries(task)

    assert task.status == ('paused' if stop_service else 'cancelled')
    assert not task.force_merged_file
    assert not list(Path(task.dest).glob('*.mp4'))
    assert (segments / '000000.mp4').is_file() is stop_service


def test_staging_status_reports_capacity_from_one_snapshot(manager, monkeypatch, tmp_path):
    staging = str(tmp_path / 'staging')
    monkeypatch.setattr(tm.config, '_load_prefs', lambda: {'staging_dir': staging})
    calls = []
    def disk_usage(path):
        calls.append(path)
        return SimpleNamespace(total=100, free=0)
    monkeypatch.setattr(tm.shutil, 'disk_usage', disk_usage)
    status = manager.staging_status()
    assert (status['available_bytes'], status['total_bytes']) == (0, 100)
    assert calls == [staging]

    def unavailable(_path):
        raise OSError('unavailable')
    monkeypatch.setattr(tm.shutil, 'disk_usage', unavailable)
    status = manager.staging_status()
    assert status['available_bytes'] is None and status['total_bytes'] is None


def test_staging_capacity_only_does_not_scan_failed_workspaces(manager, monkeypatch):
    task = tm.DownloadTask('failed-task', 'https://example.com/demo', '/downloads', status='failed')
    manager._tasks[task.task_id] = task
    monkeypatch.setattr(manager, '_staging_workspace', lambda _task: pytest.fail('capacity refresh scanned workspaces'))
    status = manager.staging_status(capacity_only=True)
    assert 'failed' not in status and status['waiting_count'] == 0

def test_staging_wait_allows_other_tasks_and_resumes(manager, monkeypatch, tmp_path):
    import threading
    import time
    staging = tmp_path / 'staging'
    staging.mkdir()
    free = [4_999_999_999]
    monkeypatch.setattr(tm.shutil, 'disk_usage', lambda path: SimpleNamespace(total=12 * 1024**3, free=free[0]))
    waiting = manager.add_task('https://missav.ai/mimk-801', staging_dir=str(staging))
    other = manager.add_task('https://missav.ai/mimk-802', staging_dir='')
    ran = []
    def worker(task):
        ran.append(task.task_id)
        with manager._lock:
            manager._active.pop(task.task_id, None)
    monkeypatch.setattr(manager, '_run_task_with_retries', worker)
    assert manager.start_now(waiting.task_id)
    assert waiting.phase == '等待暫存空間' and waiting.task_id not in manager._active
    thread = threading.Thread(target=manager._dispatch_loop, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 3
        while other.task_id not in ran and time.monotonic() < deadline:
            time.sleep(.02)
        assert ran == [other.task_id]
        updated = waiting.updated_at
        time.sleep(.6)
        assert waiting.updated_at == updated
        free[0] = 5_000_000_000
        deadline = time.monotonic() + 3
        while waiting.task_id not in ran and time.monotonic() < deadline:
            time.sleep(.02)
        assert ran == [other.task_id, waiting.task_id]
    finally:
        manager._running = False
        thread.join(2)


def test_clear_staging_smb_keeps_destination_and_rejects_links(manager, tmp_path):
    staging = tmp_path / 'staging'
    staging.mkdir()
    destination = tmp_path / 'videos'
    destination.mkdir()
    sentinel = destination / 'keep.mp4'
    sentinel.write_bytes(b'keep')
    task = manager.add_task('https://missav.ai/mimk-803', dest=str(destination), staging_dir=str(staging))
    manager._queue.remove(task.task_id)
    task.status = 'failed'
    task.nas_settings = {'enabled': True, 'mode': 'smb'}
    task.files = tm.DownloadFiles(str(destination), task.task_id, str(staging))
    workspace = Path(task.files.workdir)
    (workspace / 'part').write_bytes(b'partial')
    assert manager.staging_status()['failed'][0]['staging_bytes'] == 7
    (workspace / 'link').symlink_to(sentinel)
    assert manager.staging_status()['failed'] == []
    with pytest.raises(ValueError):
        manager.clear_staging(task.task_id)
    (workspace / 'link').unlink()
    manager.clear_staging(task.task_id)
    assert not workspace.exists() and sentinel.read_bytes() == b'keep'
    assert task.files is None and task.status == 'failed'


def test_staging_wait_persists_and_same_disk_shares_slots(manager, monkeypatch, tmp_path):
    staging = tmp_path / 'staging'
    staging.mkdir()
    manager._state_path = tmp_path / 'tasks.json'
    monkeypatch.setattr(tm.shutil, 'disk_usage', lambda path: SimpleNamespace(total=12 * 1024**3, free=5_000_000_000))
    first = manager.add_task('https://missav.ai/mimk-804', staging_dir=str(staging))
    second = manager.add_task('https://missav.ai/mimk-805', staging_dir=str(staging))
    manager._active[first.task_id] = first
    assert manager.start_now(second.task_id)
    assert second.phase == '等待暫存空間'
    restored = tm.TaskManager(state_path=manager._state_path)
    assert restored.get_task(second.task_id).status == 'pending'
    assert second.task_id in restored._queue
    assert restored.get_task(first.task_id).status == 'failed'


def test_dispatch_starts_five_staged_jobs_when_space_is_available(manager, monkeypatch, tmp_path):
    import threading
    import time

    free = [12_570_000_000]
    monkeypatch.setattr(tm.shutil, 'disk_usage',
                        lambda path: SimpleNamespace(total=100_000_000_000, free=free[0]))
    manager.max_concurrent = 5
    manager._state_path = tmp_path / 'tasks.json'
    tasks = [manager.add_task(f'https://missav.ai/mimk-{900 + i}', staging_dir=str(tmp_path))
             for i in range(6)]
    monkeypatch.setattr(manager, '_run_task_with_retries', lambda task: None)
    dispatcher = threading.Thread(target=manager._dispatch_loop, daemon=True)
    dispatcher.start()
    try:
        deadline = time.monotonic() + 3
        while manager.staging_status(capacity_only=True)['waiting_count'] < 5 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(manager._active) == 1
        assert manager.staging_status(capacity_only=True)['waiting_count'] == 5
        free[0] = 75_000_000_000
        deadline = time.monotonic() + 5
        while len(manager._active) < 5 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(manager._active) == 5
        pending = [task for task in tasks if task.task_id not in manager._active]
        assert len(pending) == 1
        waiting = pending[0]
        assert waiting.task_id in manager._queue
        deadline = time.monotonic() + 3
        while waiting.phase != '等待暫存空間' and time.monotonic() < deadline:
            time.sleep(0.01)
        assert waiting.phase == '等待暫存空間'
        assert manager.staging_status(capacity_only=True)['waiting_count'] == 1
        with manager._lock:
            waiting.error = '暫存可用空間不足'
        for available, phase in [(99_590_000_000, '等待下載名額'),
                                 (75_000_000_000, '等待暫存空間'),
                                 (99_590_000_000, '等待下載名額')]:
            free[0] = available
            deadline = time.monotonic() + 3
            while waiting.phase != phase and time.monotonic() < deadline:
                time.sleep(0.01)
            assert waiting.status == 'pending'
            assert waiting.phase == phase
            assert waiting.task_id in manager._queue
            assert manager.staging_status(capacity_only=True)['waiting_count'] == (phase == '等待暫存空間')
        assert waiting.error is None
        assert manager.update_tasks([waiting.task_id], subtitle_mode='zh')['updated'] == [waiting.task_id]
        assert waiting.phase == '等待下載名額'
        manager._save_tasks()
        restored = tm.TaskManager(state_path=manager._state_path)
        restored_task = restored.get_task(waiting.task_id)
        assert restored_task.status == 'pending'
        assert restored_task.phase == '等待下載名額'
        assert restored_task.subtitle_mode == 'zh'
        assert waiting.task_id in restored._queue
        assert manager.staging_status(capacity_only=True)['waiting_count'] == 0
    finally:
        manager._running = False
        dispatcher.join(2)



def test_saturated_dispatch_preserves_merging_and_refreshes_slot_wait(manager, monkeypatch, tmp_path):
    import threading
    import time

    manager.max_concurrent = 1
    active = manager.add_task('https://missav.ai/mimk-910', staging_dir=str(tmp_path))
    waiting = manager.add_task('https://missav.ai/mimk-911', staging_dir=str(tmp_path))
    merging = manager.add_task('https://missav.ai/mimk-912', staging_dir=str(tmp_path))
    manager._queue.remove(active.task_id)
    manager._active[active.task_id] = active
    waiting.set_phase('等待下載名額')
    merging.status = 'merging'
    merging.set_phase('等待暫存空間')
    monkeypatch.setattr(manager, '_staging_admit', lambda task, probe=False: task is merging)
    dispatcher = threading.Thread(target=manager._dispatch_loop, daemon=True)
    dispatcher.start()
    try:
        deadline = time.monotonic() + 3
        while waiting.phase != '等待暫存空間' and time.monotonic() < deadline:
            time.sleep(.01)
        assert waiting.phase == '等待暫存空間'
        assert merging.phase == '等待暫存空間'
    finally:
        manager._running = False
        dispatcher.join(2)


def test_start_now_clears_slot_wait_before_start_and_restores_it_on_failure(manager, monkeypatch, tmp_path):
    task = manager.add_task('https://missav.ai/mimk-913', staging_dir=str(tmp_path))
    task.set_phase('等待下載名額')
    monkeypatch.setattr(manager, '_staging_admit', lambda task: True)
    monkeypatch.setattr(manager, '_staging_preferred_waiting', lambda task: False)
    def fail_start(thread):
        assert task.phase == '等待下載'
        raise RuntimeError('thread failed')
    monkeypatch.setattr(tm.threading.Thread, 'start', fail_start)
    with pytest.raises(RuntimeError, match='thread failed'):
        manager.start_now(task.task_id)
    assert task.phase == '等待下載名額'
    assert task.task_id in manager._queue
    assert task.task_id not in manager._active


def test_staging_probe_keeps_waiting_and_has_no_side_effects(manager, monkeypatch, tmp_path):
    task = manager.add_task('https://missav.ai/mimk-999', staging_dir=str(tmp_path))
    task.set_phase('等待暫存空間')
    task.error = '保留錯誤'
    task._staging_needed = 6_000_000_000
    task._transfer_needed = ('unchanged', True)
    monkeypatch.setattr(tm.shutil, 'disk_usage',
                        lambda path: SimpleNamespace(total=5_000_000_000, free=4_000_000_000))
    monkeypatch.setattr(manager, '_can_transfer_staging', lambda task: pytest.fail('probe attempted transfer'))
    assert not manager._staging_admit(task, probe=True)
    assert (task.status, task.phase, task.error) == ('pending', '等待暫存空間', '保留錯誤')
    assert task._staging_needed == 6_000_000_000
    assert task._transfer_needed == ('unchanged', True)


def test_staging_slots_follow_free_space_on_same_device(manager, monkeypatch, tmp_path):
    first = manager.add_task('https://missav.ai/mimk-810', staging_dir=str(tmp_path / 'one'))
    second = manager.add_task('https://missav.ai/mimk-811', staging_dir=str(tmp_path / 'two'))
    free = [4_999_999_999]
    monkeypatch.setattr(tm.shutil, 'disk_usage', lambda path: SimpleNamespace(total=20_000_000_000, free=free[0]))
    assert not manager._staging_admit(first)
    free[0] = 5_000_000_000
    assert manager._staging_admit(first)
    manager._active[first.task_id] = first
    assert not manager._staging_admit(second)
    free[0] = 12_570_000_000
    assert not manager._staging_admit(second)
    manager._active.pop(first.task_id)
    assert manager._staging_admit(second)


def test_staging_space_exhaustion_preserves_fragments_without_automatic_retry(manager, monkeypatch, tmp_path):
    import errno

    staging = tmp_path / 'staging'
    task = manager.add_task('https://missav.ai/mimk-806', staging_dir=str(staging))
    def download(job):
        fragment = Path(job.dest_folder()) / 'keep-fragment'
        fragment.write_bytes(b'partial')
        raise tm.StorageWriteError(str(fragment), OSError(errno.ENOSPC, 'full'))

    def unexpected_retry(*args):
        pytest.fail('暫存區寫滿後不應自動重試')

    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    monkeypatch.setattr(manager, '_wait_for_download_retry', unexpected_retry)
    manager._run_task_with_retries(task)
    assert task.status == 'failed'
    assert '暫存空間不足' in task.error
    assert (Path(task.files.workdir) / 'keep-fragment').read_bytes() == b'partial'


@pytest.mark.parametrize('during_download', [False, True])
def test_staging_fallback_reuses_segments_and_releases_space_before_resuming(
        manager, monkeypatch, tmp_path, during_download):
    staging = tmp_path / 'staging'
    destination = tmp_path / 'videos'
    manager._state_path = tmp_path / 'tasks.json'
    task = manager.add_task('https://missav.ai/mimk-806', dest=str(destination), staging_dir=str(staging))
    task.files = tm.DownloadFiles(task.dest, task.task_id, task.staging_dir)
    source = Path(task.files.workdir)
    fragment = source / 'segments' / '000000.mp4'
    fragment.parent.mkdir()
    fragment.write_bytes(b'previously downloaded')
    monkeypatch.setattr(manager, '_destination_has_staging_space', lambda task, needed: True)
    seen = []

    def download(job):
        workspace = Path(job.dest_folder())
        seen.append(workspace)
        if workspace == source:
            raise tm._StagingCapacityError(workspace, '空間不足', 10, True)
        assert workspace.parent == destination
        assert (workspace / 'segments' / fragment.name).read_bytes() == b'previously downloaded'
        assert not source.exists()
        restored = tm.TaskManager(state_path=manager._state_path).get_task(task.task_id)
        assert restored.files.workdir == str(workspace)
        assert restored.staging_dir == ''
        assert restored.to_dict()['staging_fallback'] is True
        (workspace / 'MIMK-290.mp4').write_bytes(b'finished video')
        return True

    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    if during_download:
        transfer = manager._transfer_staging

        def transfer_with_duplicate(task, needed):
            assert manager.add_task(task.url, staging_dir='').status == 'skipped'
            return transfer(task, needed)

        monkeypatch.setattr(manager, '_transfer_staging', transfer_with_duplicate)
    else:
        monkeypatch.setattr(tm.shutil, 'disk_usage', lambda path: SimpleNamespace(total=1, free=0))
        assert manager._staging_admit(task)
    manager._run_task_with_retries(task)

    assert len(seen) == (2 if during_download else 1)
    assert task.status == 'completed'
    assert (destination / 'MIMK-290.mp4').read_bytes() == b'finished video'
    assert not list(staging.iterdir())
    assert not list(destination.glob('.uav-*'))


@pytest.mark.parametrize('interruption', ['copy', 'pause', 'cleanup'])
def test_staging_fallback_keeps_a_recoverable_copy(manager, monkeypatch, tmp_path, interruption):
    manager._state_path = tmp_path / 'tasks.json'
    task = manager.add_task('https://missav.ai/mimk-806', staging_dir=str(tmp_path / 'staging'))
    task.files = tm.DownloadFiles(task.dest, task.task_id, task.staging_dir)
    old_workspace = Path(task.files.workdir)
    (old_workspace / 'fragment').write_bytes(b'downloaded')
    monkeypatch.setattr(manager, '_destination_has_staging_space', lambda task, needed: True)
    copy = manager._copy_staging
    rmtree = tm.shutil.rmtree

    def stop_copy(task, source, target):
        assert copy(task, source, target)
        if interruption == 'copy':
            raise OSError('copy interrupted')
        task.paused_event.set()
        return True

    if interruption == 'cleanup':
        def fail_cleanup(path, *args, **kwargs):
            if Path(path) == old_workspace:
                raise OSError('cleanup interrupted')
            return rmtree(path, *args, **kwargs)
        monkeypatch.setattr(tm.shutil, 'rmtree', fail_cleanup)
    else:
        monkeypatch.setattr(manager, '_copy_staging', stop_copy)

    task._transfer_needed = 10, False
    manager._run_task_with_retries(task)

    assert (old_workspace / 'fragment').read_bytes() == b'downloaded'
    restored = tm.TaskManager(state_path=manager._state_path)
    restored_task = restored.get_task(task.task_id)
    if interruption == 'cleanup':
        assert restored_task.status == 'failed'
        assert Path(restored_task.files.workdir, 'fragment').read_bytes() == b'downloaded'
        monkeypatch.setattr(tm.shutil, 'rmtree', rmtree)
        assert restored.cancel_task(task.task_id)
        assert not old_workspace.exists()
    else:
        assert restored_task.status == ('paused' if interruption == 'pause' else 'failed')
        assert restored_task.files.workdir == str(old_workspace)
    assert not list(Path(task.dest).glob('.uav-*'))


def test_staging_fallback_waits_if_both_destinations_are_temporarily_full(manager, monkeypatch, tmp_path):
    task = manager.add_task('https://missav.ai/mimk-806', staging_dir=str(tmp_path))
    task.nas_settings = {'enabled': True, 'mode': 'smb', 'share': 'share'}
    monkeypatch.setattr(tm.shutil, 'disk_usage', lambda path: SimpleNamespace(total=10_000_000_000, free=1))
    monkeypatch.setattr(manager, '_transfer_staging', lambda task, needed: False)
    assert manager._staging_admit(task)
    manager._queue.remove(task.task_id)

    manager._run_task_with_retries(task)

    assert task.status == 'pending'
    assert task.phase == '等待暫存空間'
    assert task.task_id in manager._queue
    assert not manager._staging_admit(task)


def test_staging_fallback_when_staging_fills_before_the_workspace_exists(manager, monkeypatch, tmp_path):
    import errno

    staging = tmp_path / 'staging'
    task = manager.add_task('https://missav.ai/mimk-806', staging_dir=str(staging))
    probe = tm.probe_destination

    def probe_staging(path):
        if path == str(staging):
            raise OSError(errno.ENOSPC, 'staging full')
        return probe(path)

    def download(job):
        assert Path(job.dest_folder()).parent == Path(task.dest)
        Path(job.dest_folder(), 'MIMK-290.mp4').write_bytes(b'finished')
        return True

    monkeypatch.setattr(tm, 'probe_destination', probe_staging)
    monkeypatch.setattr(manager, '_destination_has_staging_space', lambda task, needed: True)
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    manager._run_task_with_retries(task)

    assert task.status == 'completed'
    assert task.staging_fallback
    assert Path(task.dest, 'MIMK-290.mp4').read_bytes() == b'finished'
    assert not staging.exists()


@pytest.mark.parametrize('during_write', [False, True])
def test_staging_fallback_resumes_supjav_direct_video(manager, monkeypatch, tmp_path, during_write):
    from contextlib import contextmanager
    from uav_downloader.core.storage import LocalStorage
    from uav_downloader.sites import supjav

    staging = tmp_path / 'staging'
    payload = b'first-second-third'
    boundary = len(b'first-')
    requests = []
    headers = {'etag': '"same-video"'}
    if during_write:
        headers['content-length'] = str(len(payload))

    def get(url, **kwargs):
        request_headers = kwargs['headers']
        requested = request_headers.get('Range')
        requests.append(requested)
        if requested:
            assert requested == f'bytes={boundary}-'
            assert request_headers['If-Range'] == '"same-video"'
            return SimpleNamespace(status_code=206,
                                   headers={'content-range': f'bytes {boundary}-{len(payload) - 1}/{len(payload)}'},
                                   iter_content=lambda **kwargs: iter([payload[boundary:]]))
        return SimpleNamespace(status_code=200,
                               headers=headers,
                               iter_content=lambda **kwargs: iter([payload[:boundary], payload[boundary:]]))

    def create_site(url, savepath, **kwargs):
        crawler = supjav.SiteSupJav.__new__(supjav.SiteSupJav)
        crawler._cancel_job = False
        crawler._dest_folder = savepath
        crawler._targetName = 'direct' if Path(savepath).parent == staging else 'direct-video'
        crawler._m3u8url = None
        crawler._direct_url = 'https://media.example.com/download'
        crawler._direct_referer = None
        return crawler

    @contextmanager
    def staging_write(guard, incoming, *, rescan=False, **kwargs):
        if not rescan and incoming != boundary:
            raise tm._StagingCapacityError(guard.workspace, '空間用盡', incoming, True)
        yield

    task = manager.add_task('https://supjav.com/12345.html', staging_dir=str(staging),
                            download_cover=False)
    monkeypatch.setattr(supjav, '_get_session', lambda: SimpleNamespace(get=get))
    monkeypatch.setattr(supjav.speed_limiter, 'acquire', lambda size: None)
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', create_site)
    if during_write:
        monkeypatch.setattr(tm._StagingGuard, 'write', staging_write)
    else:
        makedirs = LocalStorage.makedirs

        def mkdir_resume(storage, path, **kwargs):
            if Path(path).name == '.direct-resume' and Path(path).is_relative_to(staging):
                raise OSError(tm.errno.ENOSPC, 'staging full')
            return makedirs(storage, path, **kwargs)

        monkeypatch.setattr(LocalStorage, 'makedirs', mkdir_resume)
    monkeypatch.setattr(manager, '_destination_has_staging_space', lambda task, needed: True)
    manager._run_task_with_retries(task)

    assert task.status == 'completed'
    assert requests == [None, f'bytes={boundary}-' if during_write else None]
    assert (Path(task.dest) / 'direct-video.mp4').read_bytes() == payload
    assert [item.name for item in Path(task.dest).iterdir()] == ['direct-video.mp4']
    assert not list(staging.iterdir())


@pytest.mark.parametrize('restriction', ['upload', 'overwrite', 'published', 'force_merged'])
def test_staging_estimates_segments_even_when_cleanup_forbidden(manager, monkeypatch, tmp_path, restriction):
    staging = tmp_path / 'staging'
    staging.mkdir()
    task = manager.add_task('https://missav.ai/mimk-807', staging_dir=str(staging))
    manager._queue.remove(task.task_id)
    task.status = 'failed'
    task.files = tm.DownloadFiles(task.dest, task.task_id, str(staging))
    segments = Path(task.files.workdir) / 'segments'
    segments.mkdir()
    fragment = segments / '000000.mp4'
    fragment.write_bytes(b'fragment')
    if restriction == 'upload':
        task.nas_settings = {'enabled': True, 'mode': 'upload'}
    elif restriction == 'overwrite':
        task.folder_policy = 'overwrite'
    elif restriction == 'published':
        task.files.published = True
    else:
        task.force_merged_file = 'output.mp4'
    monkeypatch.setattr(tm.shutil, 'disk_usage', lambda path: SimpleNamespace(total=20 * 1024**3, free=5_000_000_000))
    monkeypatch.setattr(manager, '_workspace_bytes',
                        lambda *args, **kwargs: 5_000_000_000 if kwargs.get("segments_only") else 0)
    assert not manager._staging_admit(task)
    with pytest.raises(ValueError):
        manager.clear_staging(task.task_id)
    assert fragment.read_bytes() == b'fragment'


def test_staging_admits_merged_source_with_space_for_one_output(manager, monkeypatch, tmp_path):
    staging = tmp_path / 'staging'
    staging.mkdir()
    task = manager.add_task('https://missav.ai/mimk-807', staging_dir=str(staging))
    task.files = tm.DownloadFiles(task.dest, task.task_id, str(staging))
    task.downloaded_segments = task.total_segments = 1
    merged = Path(task.files.workdir) / 'segments' / '.uav-remux' / 'merged.ts'
    merged.parent.mkdir(parents=True)
    with merged.open('wb') as output:
        output.truncate(1_000_000_000)
    capacity = SimpleNamespace(total=4_000_000_000, free=1_500_000_000)
    monkeypatch.setattr(tm.shutil, 'disk_usage', lambda path: capacity)

    assert manager._staging_complete(task)
    assert manager._staging_admit(task)
    with tm._StagingGuard(task.files.workdir).write(0):
        pass

    capacity.free = 500_000_000
    assert not manager._staging_admit(task)
    with (merged.parent / "out.mp4").open("wb") as output:
        output.truncate(1_000_000_000)
    assert manager._staging_admit(task)
    with pytest.raises(tm._StagingCapacityError):
        with tm._StagingGuard(task.files.workdir).write(0):
            pass


def test_staging_missing_directory_uses_existing_ancestor_without_creating_it(manager, monkeypatch, tmp_path):
    staging = tmp_path / 'missing' / 'staging'
    task = manager.add_task('https://missav.ai/mimk-808', staging_dir=str(staging))
    monkeypatch.setattr(tm.shutil, 'disk_usage', lambda path: SimpleNamespace(total=12 * 1024**3, free=5_000_000_000))
    assert manager._staging_admit(task)
    assert not staging.exists()
    other = manager.add_task('https://missav.ai/mimk-809', staging_dir=str(tmp_path / 'other' / 'staging'))
    manager._active[other.task_id] = other
    assert not manager._staging_admit(task)
    assert not staging.exists()


def test_hls_403_retry_visibility_preserves_fragments_and_releases_slot(manager, monkeypatch):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from uav_downloader.sites import base

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(403 if self.path.startswith('/missing') else 200)
            self.end_headers()
            if not self.path.startswith('/missing'):
                self.wfile.write(b'\x47' + b'\0' * 187)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    task = manager.add_task('https://missav.ai/mimk-290')
    phases = []
    original_set_phase = task.set_phase
    def record_phase(message, *args):
        phases.append(message)
        original_set_phase(message, *args)
    monkeypatch.setattr(task, 'set_phase', record_phase)
    monkeypatch.setattr(tm, '_DOWNLOAD_RETRY_LIMIT', 1)
    monkeypatch.setattr(manager, '_wait_for_download_retry', lambda *args: False)
    monkeypatch.setattr(base, '_is_valid_ts_segment', lambda data: True)
    def download(job):
        crawler = base.M3U8Crawler.__new__(base.M3U8Crawler)
        crawler._cancel_job = False
        crawler._speed_lock = threading.Lock()
        crawler._tsList = [f'http://127.0.0.1:{server.server_port}/ok',
                           f'http://127.0.0.1:{server.server_port}/missing?token=secret']
        crawler._seg_savename = lambda i: str(Path(job.dest_folder()) / f'{i}.ts')
        crawler._m3u8_headers = lambda: {}
        crawler._key_content = None
        crawler._transform_segment = lambda data: data
        crawler._max_workers = 1
        crawler._segment_retry_rounds = 2
        crawler._segment_retry_base_delay = 0
        crawler._segment_retry_max_delay = 0
        crawler._progress_callback = job._progress_callback
        crawler._stage_callback = job._stage_callback
        crawler._prepareCrawl()
        raise base.DownloadIncompleteError(len(crawler._pending_set))
    next_task = manager.add_task('https://missav.ai/mimk-291')
    next_started = threading.Event()
    def create(url, savepath, **kwargs):
        if '291' in url:
            return job_at(savepath, lambda job: next_started.set() or False, 'MIMK-291')
        return job_at(savepath, download)
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', create)
    manager.max_concurrent = 1
    manager._running = True
    dispatcher = threading.Thread(target=manager._dispatch_loop, daemon=True)
    try:
        dispatcher.start()
        assert next_started.wait(10)
        task.thread.join(5)
        next_task.thread.join(5)
        assert task.status == 'failed'
        assert task.phase == '下載片段失敗，剩餘 1 個（HTTP 403）'
        assert task.error == task.phase
        assert '下載片段重試 2/2，剩餘 1 個（HTTP 403）' in phases
        assert any('等待重試 1/1；下載片段失敗，剩餘 1 個（HTTP 403）' in p for p in phases)
        assert all('secret' not in p for p in phases)
        assert (Path(task.files.workdir) / '0.ts').is_file()
        assert task.task_id not in manager._active
        assert next_task.status == 'failed'
        assert next_task.task_id not in manager._active
    finally:
        manager._running = False
        dispatcher.join(5)
        server.shutdown()
        server.server_close()
        thread.join()


def test_staging_guard_reserves_merge_space_and_preserves_existing_segments(monkeypatch, tmp_path):
    import errno
    segments = tmp_path / 'segments'
    segments.mkdir()
    first = segments / '000000.mp4'
    first.write_bytes(b'a' * 4)
    monkeypatch.setattr(tm.shutil, 'disk_usage', lambda path: SimpleNamespace(total=20, free=8))
    guard = tm._StagingGuard(str(tmp_path), margin=1)
    with guard.write(1):
        (segments / '000001.mp4').write_bytes(b'b')
    with pytest.raises(tm.StorageWriteError) as error:
        with guard.write(2):
            pytest.fail('must stop before writing')
    assert error.value.errno == errno.ENOSPC
    assert first.read_bytes() == b'a' * 4
    assert (segments / '000001.mp4').read_bytes() == b'b'


def test_staging_guard_six_gb_fits_and_unknown_large_stops(monkeypatch, tmp_path):
    disk = SimpleNamespace(total=12_570_000_000, free=12_570_000_000)
    monkeypatch.setattr(tm.shutil, 'disk_usage', lambda path: disk)
    guard = tm._StagingGuard(str(tmp_path))
    for _ in range(6):
        with guard.write(1_000_000_000):
            disk.free -= 1_000_000_000
    assert guard.segments == 6_000_000_000
    with pytest.raises(tm.StorageWriteError) as error:
        with guard.write(1_000_000_000):
            pytest.fail('must preserve the completed fragments')
    assert guard.segments == 6_000_000_000
    assert '總容量不足' in error.value.cause.strerror
    assert 'GB' in error.value.cause.strerror


def test_staging_complete_requires_all_numbered_segments(manager, monkeypatch, tmp_path):
    task = manager.add_task('https://missav.ai/mimk-812', staging_dir=str(tmp_path))
    task.files = tm.DownloadFiles(task.dest, task.task_id, str(tmp_path))
    task.progress_unit = 'segments'
    task.total_segments = 2
    task.downloaded_segments = 2
    segments = Path(task.files.workdir) / 'segments'
    segments.mkdir()
    (segments / '000000.mp4').write_bytes(b'one')
    assert not manager._staging_complete(task)
    (segments / '000001.mp4').write_bytes(b'two')
    assert manager._staging_complete(task)
    monkeypatch.setattr(tm.shutil, 'disk_usage',
                        lambda path: SimpleNamespace(total=12_570_000_000, free=3_000_000_000))
    assert manager._staging_admit(task), 'A complete task can release space below the fresh-download floor'


def test_completed_staging_has_priority_over_start_now(manager, monkeypatch, tmp_path):
    monkeypatch.setattr(tm.shutil, 'disk_usage', lambda path: SimpleNamespace(total=12_570_000_000, free=12_570_000_000))
    complete = manager.add_task('https://missav.ai/mimk-813', staging_dir=str(tmp_path))
    complete.files = tm.DownloadFiles(complete.dest, complete.task_id, str(tmp_path))
    complete.progress_unit = 'segments'
    complete.total_segments = 1
    complete.downloaded_segments = 1
    segments = Path(complete.files.workdir) / 'segments'
    segments.mkdir()
    (segments / '000000.mp4').write_bytes(b'fragment')
    fresh = manager.add_task('https://missav.ai/mimk-814', staging_dir=str(tmp_path))
    assert manager.start_now(fresh.task_id)
    assert fresh.task_id not in manager._active
    assert fresh.phase == '等待暫存空間'


def test_insufficient_retained_staging_stops_instead_of_spinning(manager, monkeypatch, tmp_path):
    task = manager.add_task('https://missav.ai/mimk-815', staging_dir=str(tmp_path))
    task.files = tm.DownloadFiles(task.dest, task.task_id, str(tmp_path))
    segments = Path(task.files.workdir) / 'segments'
    segments.mkdir()
    fragment = segments / '000000.mp4'
    fragment.write_bytes(b'keep')
    monkeypatch.setattr(tm.shutil, 'disk_usage', lambda path: SimpleNamespace(total=12_570_000_000, free=4_000_000_000))
    assert manager.start_now(task.task_id)
    assert task.status == 'pending' and task.task_id in manager._queue
    assert task.phase == '等待暫存空間'
    assert '尚缺' in task.error and '自動繼續' in task.error
    assert fragment.read_bytes() == b'keep'


def test_hls_capacity_guard_stops_before_segment_write(manager, monkeypatch, tmp_path):
    from uav_downloader.sites import base
    job = base.M3U8Crawler.__new__(base.M3U8Crawler)
    job._cancel_job = False
    job._storage_error = None
    job._seg_savename = lambda index: str(tmp_path / f'{index:06d}.mp4')
    job._m3u8_headers = lambda: {}
    job._key_content = None
    job._transform_segment = lambda data: data
    job._staging_guard = tm._StagingGuard(str(tmp_path), margin=1)
    existing = tmp_path / '000000.mp4'
    existing.write_bytes(b'1234')
    monkeypatch.setattr(base, '_http_get', lambda *a, **kw: SimpleNamespace(status_code=200, content=b'123'))
    monkeypatch.setattr(base, '_is_valid_ts_segment', lambda data: True)
    monkeypatch.setattr(tm.shutil, 'disk_usage', lambda path: SimpleNamespace(total=20, free=10))
    with pytest.raises(tm.StorageWriteError):
        job._scrape((1, 'https://example.test/segment'))
    assert existing.read_bytes() == b'1234'
    assert not (tmp_path / '000001.mp4').exists()
    assert not (tmp_path / '000001.mp4.part').exists()


def test_force_merge_rechecks_space_and_reports_shortfall(manager, monkeypatch, tmp_path):
    task = manager.add_task('https://missav.ai/mimk-815', staging_dir=str(tmp_path))
    task.files = tm.DownloadFiles(task.dest, task.task_id, str(tmp_path))
    fragment = Path(task.files.workdir) / '000000.mp4'
    with fragment.open('wb') as output:
        output.truncate(1_000_000_000)
    monkeypatch.setattr(tm.shutil, 'disk_usage',
                        lambda path: SimpleNamespace(total=12_570_000_000, free=1_000_000_000))
    manager._run_force_merge(task)
    assert task.status == 'failed'
    assert '尚缺 1.27 GB' in task.error
    assert fragment.stat().st_size == 1_000_000_000
    assert not task.force_merged_file


def test_two_four_gb_jobs_release_staging_before_next_dispatch(manager, monkeypatch, tmp_path):
    import threading

    disk = SimpleNamespace(total=12_570_000_000, free=12_570_000_000)
    monkeypatch.setattr(tm.shutil, 'disk_usage', lambda path: disk)
    first = manager.add_task('https://missav.ai/mimk-816', staging_dir=str(tmp_path))
    second = manager.add_task('https://missav.ai/mimk-817', staging_dir=str(tmp_path))
    first_started = threading.Event()
    allow_first_finish = threading.Event()
    second_finished = threading.Event()
    events = []

    def run(task):
        events.append(('start', task.task_id))
        workspace = tmp_path / task.task_id
        workspace.mkdir()
        guard = tm._StagingGuard(str(workspace))
        for index in range(4):
            with guard.write(1_000_000_000):
                with (workspace / f'{index:06d}.mp4').open('wb') as fragment:
                    fragment.truncate(1_000_000_000)
                disk.free -= 1_000_000_000
        if task is first:
            first_started.set()
            assert allow_first_finish.wait(5)
        with guard.write(0, rescan=True):
            disk.free -= 8_000_000_000
            assert disk.free == 570_000_000
        tm.shutil.rmtree(workspace)
        task.status = 'completed'
        disk.free += 12_000_000_000
        events.append(('completed', task.task_id))
        with manager._lock:
            manager._active.pop(task.task_id)
        if task is second:
            second_finished.set()

    monkeypatch.setattr(manager, '_run_task_with_retries', run)
    dispatcher = threading.Thread(target=manager._dispatch_loop, daemon=True)
    dispatcher.start()
    try:
        assert first_started.wait(5)
        assert second.task_id not in manager._active
        assert first.status != 'completed'
        allow_first_finish.set()
        assert second_finished.wait(5)
        assert events == [('start', first.task_id), ('completed', first.task_id),
                          ('start', second.task_id), ('completed', second.task_id)]
        assert disk.free == 12_570_000_000
    finally:
        allow_first_finish.set()
        manager._running = False
        dispatcher.join(2)


def test_staging_admission_waits_for_existing_fragments_until_space_returns(manager, monkeypatch, tmp_path):
    staging = tmp_path / 'staging'
    staging.mkdir()
    task = manager.add_task('https://missav.ai/mimk-990', staging_dir=str(staging))
    task.files = tm.DownloadFiles(task.dest, task.task_id, str(staging))
    segments = Path(task.files.workdir) / 'segments'
    segments.mkdir()
    fragment = segments / '000000.mp4'
    fragment.write_bytes(b'fragment')
    free = [4_999_999_999]
    monkeypatch.setattr(tm.shutil, 'disk_usage', lambda path: SimpleNamespace(total=20_000_000_000, free=free[0]))
    assert not manager._staging_admit(task)
    assert task.status == 'pending'
    assert task.phase == '等待暫存空間'
    assert fragment.read_bytes() == b'fragment'
    free[0] = 5_000_000_000
    assert manager._staging_admit(task)


def test_guard_capacity_wait_survives_restart_and_requires_exact_space(manager, monkeypatch, tmp_path):
    staging = tmp_path / 'staging'
    manager._state_path = tmp_path / 'tasks.json'
    task = manager.add_task('https://missav.ai/mimk-991', staging_dir=str(staging))
    free = [5_000_000_000]
    monkeypatch.setattr(tm.shutil, 'disk_usage', lambda path: SimpleNamespace(total=30_000_000_000, free=free[0]))
    def download(job):
        fragment = Path(job.dest_folder()) / 'keep-fragment'
        fragment.write_bytes(b'partial')
        raise tm._StagingCapacityError(str(fragment), '空間不足', 3_000_000_000, False)
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    manager._run_task_with_retries(task)
    assert task.status == 'pending'
    assert task.phase == '等待暫存空間'
    assert task.task_id not in manager._active
    assert (Path(task.files.workdir) / 'keep-fragment').read_bytes() == b'partial'
    restored = tm.TaskManager(state_path=manager._state_path)
    task = restored.get_task(task.task_id)
    assert task.task_id in restored._queue
    free[0] = 2_999_999_999
    assert not restored._staging_admit(task)
    free[0] = 3_000_000_000
    assert restored._staging_admit(task)
    assert task._staging_needed == 0


def test_guard_intrinsic_capacity_stays_failed(manager, monkeypatch, tmp_path):
    staging = tmp_path / 'staging'
    task = manager.add_task('https://missav.ai/mimk-992', staging_dir=str(staging))
    def download(job):
        raise tm._StagingCapacityError(job.dest_folder(), '總容量不足', 10, True)
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    manager._queue.remove(task.task_id)
    manager._run_task_with_retries(task)
    assert task.status == 'failed'
    assert task.task_id not in manager._queue


def test_waiting_staging_can_be_cleared_safely(manager, tmp_path):
    staging = tmp_path / 'staging'
    staging.mkdir()
    task = manager.add_task('https://missav.ai/mimk-993', staging_dir=str(staging))
    task.files = tm.DownloadFiles(task.dest, task.task_id, str(staging))
    task.set_phase('等待暫存空間')
    task._staging_needed = 100
    workspace = Path(task.files.workdir)
    assert any(item['task_id'] == task.task_id for item in manager.staging_status()['failed'])
    manager.clear_staging(task.task_id)
    assert not workspace.exists()
    assert task.status == 'paused'
    assert task.task_id not in manager._queue
    assert task._staging_needed == 0


@pytest.mark.parametrize('action', ['pause', 'cancel'])
def test_staging_wait_does_not_resume_after_pause_or_cancel(manager, monkeypatch, tmp_path, action):
    manager._state_path = tmp_path / 'tasks.json'
    task = manager.add_task('https://missav.ai/mimk-994', staging_dir=str(tmp_path / 'staging'))
    def download(job):
        raise tm._StagingCapacityError(job.dest_folder(), '空間不足', 3_000_000_000, False)
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    manager._run_task_with_retries(task)
    assert task.status == 'pending'
    assert getattr(manager, f'{action}_task')(task.task_id)
    assert task.task_id not in manager._queue
    restored = tm.TaskManager(state_path=manager._state_path)
    assert restored.get_task(task.task_id).status == ('paused' if action == 'pause' else 'cancelled')
    assert task.task_id not in restored._queue


def test_dispatcher_starts_capacity_waiter_only_at_required_threshold(manager, monkeypatch, tmp_path):
    import threading
    staging = tmp_path / 'staging'
    staging.mkdir()
    task = manager.add_task('https://missav.ai/mimk-995', staging_dir=str(staging))
    task.files = tm.DownloadFiles(task.dest, task.task_id, str(staging))
    task._staging_needed = 3_000_000_000
    task.set_phase('等待暫存空間')
    free = [2_999_999_999]
    monkeypatch.setattr(tm.shutil, 'disk_usage', lambda path: SimpleNamespace(total=20_000_000_000, free=free[0]))
    started = threading.Event()
    monkeypatch.setattr(manager, '_run_task_with_retries', lambda task: started.set())
    dispatcher = threading.Thread(target=manager._dispatch_loop)
    dispatcher.start()
    try:
        assert not started.wait(0.7)
        free[0] = 3_000_000_000
        assert started.wait(2)
    finally:
        manager._running = False
        dispatcher.join(2)


def test_capacity_wait_does_not_requeue_if_storage_close_fails(manager, monkeypatch, tmp_path):
    task = manager.add_task('https://missav.ai/mimk-996', staging_dir=str(tmp_path / 'staging'))
    manager._queue.remove(task.task_id)
    def download(job):
        raise tm._StagingCapacityError(job.dest_folder(), '空間不足', 3_000_000_000, False)
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    monkeypatch.setattr(tm.ExitStack, 'close', lambda self: (_ for _ in ()).throw(OSError('close failed')))
    manager._run_task_with_retries(task)
    assert task.status == 'failed'
    assert task.task_id not in manager._queue
    assert '釋放失敗' in task.error


def test_capacity_wait_is_persisted_before_worker_cleanup(manager, monkeypatch, tmp_path):
    import json
    task = manager.add_task('https://missav.ai/mimk-997', staging_dir=str(tmp_path / 'staging'))
    manager._state_path = tmp_path / 'tasks.json'
    def download(job):
        raise tm._StagingCapacityError(job.dest_folder(), '空間不足', 3_000_000_000, False)
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    original_close = tm.ExitStack.close
    def check_before_close(stack):
        record = json.loads(manager._state_path.read_text())[0]
        assert (record['status'], record['phase']) == ('pending', '等待暫存空間')
        assert task.task_id in manager._active
        original_close(stack)
    monkeypatch.setattr(tm.ExitStack, 'close', check_before_close)
    manager._run_task_with_retries(task)


def test_restored_waiter_recovers_saved_upload_password(manager, monkeypatch, tmp_path):
    task = manager.add_task('https://missav.ai/mimk-998', staging_dir=str(tmp_path / 'staging'))
    task.nas_settings = {'enabled': True, 'mode': 'upload', 'host': 'host', 'share': 'share',
                         'username': 'user', 'password': 'test-password'}
    task.files = tm.DownloadFiles(task.dest, task.task_id, task.staging_dir)
    task.set_phase('等待暫存空間')
    manager._state_path = tmp_path / 'tasks.json'
    manager._save_tasks()
    monkeypatch.setattr(tm.nas, 'load_settings', lambda **kw: {'enabled': True, 'mode': 'upload',
                        'host': 'host', 'share': 'share', 'username': 'user', 'password': 'test-password'})
    restored = tm.TaskManager(state_path=manager._state_path)
    task = restored.get_task(task.task_id)
    assert 'password' not in task.nas_settings
    def download(job):
        assert task.nas_settings['password'] == 'test-password'
        return False
    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    restored._run_task(task)
    assert task.nas_settings['password'] == 'test-password'


def test_restored_waiter_decrypts_custom_smb_password(manager, monkeypatch, tmp_path):
    task = manager.add_task('https://missav.ai/mimk-999', staging_dir=str(tmp_path / 'staging'))
    task.nas_settings = {'enabled': True, 'mode': 'smb', 'host': 'host', 'share': 'share',
                         'username': 'user', '_task_password_encrypted': 'encrypted-test-value'}
    task.files = tm.DownloadFiles(task.dest, task.task_id, task.staging_dir)
    task.set_phase('等待暫存空間')
    manager._state_path = tmp_path / 'tasks.json'
    manager._save_tasks()
    restored = tm.TaskManager(state_path=manager._state_path)
    task = restored.get_task(task.task_id)
    monkeypatch.setattr(tm.nas, 'decrypt_password', lambda value: 'test-password')
    seen = []
    def connect(settings, dest):
        seen.append(settings.get('password'))
        raise tm.nas.NasError('test stop')
    monkeypatch.setattr(tm.nas, 'open_smb_storage', connect)
    restored._run_task(task)
    assert seen == ['test-password']


def test_batch_index_skip_override_and_quality(manager, tmp_path, monkeypatch):
    from uav_downloader.daemon import download_batch
    from uav_downloader.daemon.duplicate_index import DuplicateIndex
    root = tmp_path / 'videos'
    root.mkdir()
    path = root / 'MIMK-290.mp4'
    path.write_bytes(b'complete')
    url = 'https://missav.ai/mimk-290'
    manager.duplicate_index = DuplicateIndex(tmp_path / 'copies.sqlite')
    manager.duplicate_index.record(path, root, url, resolution='1080')
    with manager.duplicate_index._connect() as db:
        db.execute('UPDATE copies SET height=1080')
    monkeypatch.setattr(tm.config, '_load_prefs', lambda: {'download_dir': str(root)})
    monkeypatch.setattr(tm.config, 'get_resolution_pref', lambda: '1080')
    body = batch_payload(manager, 'indexed', [url])
    assert download_batch.submit(manager, body)['tasks'][0]['status'] == 'skipped'
    forced = batch_payload(manager, 'forced', [url], force_urls=[url])
    assert download_batch.submit(manager, forced)['tasks'][0]['status'] == 'pending'
    manager._tasks.clear()
    manager._queue.clear()
    monkeypatch.setattr(tm.config, 'get_resolution_pref', lambda: '720')
    different = batch_payload(manager, 'quality', [url])
    assert download_batch.submit(manager, different)['tasks'][0]['status'] == 'pending'


def test_completed_download_records_copy_in_index(manager, tmp_path, monkeypatch):
    from uav_downloader.daemon.duplicate_index import DuplicateIndex
    root = tmp_path / 'videos'
    manager.duplicate_index = DuplicateIndex(tmp_path / 'copies.sqlite')
    monkeypatch.setattr(tm.config, '_load_prefs', lambda: {'download_dir': str(root)})
    task = manager.add_task('https://missav.ai/mimk-290', resolution='1080')

    def download(job):
        Path(job.dest_folder(), 'MIMK-290.mp4').write_bytes(b'complete')
        return True

    monkeypatch.setattr(tm.M3U8Sites, 'CreateSite', lambda url, savepath, **kw: job_at(savepath, download))
    manager._run_task(task)
    assert task.status == 'completed'
    row = manager.duplicate_index.lookup('MIMK-290')[0]
    assert row['source'] == task.url and row['resolution'] == '1080'
