"""Task manager for background download queues and lifecycle management."""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import re
import shutil
from pathlib import Path
import threading
import time
import uuid
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import unquote

from uav_downloader import sites as M3U8Sites
from uav_downloader.core import config
from uav_downloader.daemon import nas
from uav_downloader.daemon.download_files import DownloadFiles, existing_video, video_key
from uav_downloader.daemon.duplicate_recycle import media_use
from uav_downloader.core.history import get_history_manager
from uav_downloader.core.media_errors import MediaRemuxError, safe_media_message
from uav_downloader.core.storage import SMB_PATH_ROOT, StorageWriteError, storage_fs, probe_destination
from uav_downloader.core.video_identity import site_from_url
from uav_downloader.sites.base import HLS_MERGED_SOURCE, DownloadIncompleteError, MirrorsBlockedError

_DOWNLOAD_RETRY_LIMIT = 5
_DOWNLOAD_RETRY_DELAY = 2.0
_STAGING_MERGE_MARGIN = 256 * 1024 ** 2
_STAGING_BYTES_PER_SLOT = 5_000_000_000
_STAGING_WAIT = "等待暫存空間"
_SLOT_WAIT = "等待下載名額"
_STAGING_TRANSFER = "轉移暫存檔至最終儲存位置"


class _StagingCapacityError(StorageWriteError):
    def __init__(self, path, detail, needed, intrinsic):
        super().__init__(path, OSError(errno.ENOSPC, detail))
        self.needed = needed
        self.intrinsic = intrinsic


@contextmanager
def _staging_setup(directory):
    try:
        yield
    except StorageWriteError:
        raise
    except OSError as exc:
        if not directory or exc.errno != errno.ENOSPC:
            raise
        raise StorageWriteError(directory, exc) from exc


class _StagingGuard:
    def __init__(self, workspace, margin=_STAGING_MERGE_MARGIN):
        self.workspace = workspace
        self.margin = margin
        self.lock = threading.Lock()
        self.segments = None
        self.merged = 0

    @contextmanager
    def write(self, incoming, *, rescan=False, keep_segments=False, reserve_remux=True):
        with self.lock:
            if self.segments is None or rescan:
                self.segments = TaskManager._workspace_bytes(self.workspace, segments_only=True)
                self.merged = TaskManager._workspace_bytes(self.workspace, merged_only=True)
            usage = shutil.disk_usage(self.workspace)
            projected = self.segments + incoming
            remux_space = (self.merged or (2 if keep_segments else 1) * projected) if reserve_remux else 0
            needed = incoming + remux_space + self.margin
            if usage.free < needed:
                intrinsic = usage.total < needed + self.merged + self.segments
                reason = '暫存磁碟總容量不足' if intrinsic else '暫存可用空間不足'
                detail = (f'{reason}，可用 {usage.free / 1e9:.2f} GB，需要 {needed / 1e9:.2f} GB，'
                          f'尚缺 {(needed - usage.free) / 1e9:.2f} GB（{self.workspace}）')
                raise _StagingCapacityError(self.workspace, detail, needed, intrinsic)
            yield
            self.segments += incoming


@dataclass
class DownloadTask:
    task_id: str
    url: str
    dest: str
    resolution: Optional[str] = None
    max_workers: Optional[int] = None
    download_cover: bool = True
    enable_subtitles: bool = False
    subtitle_mode: str = "none"
    subtitles_only: bool = False
    nas_settings: dict = field(default_factory=dict, repr=False)
    files: Any = field(default=None, repr=False)
    remote_files: list = field(default_factory=list, repr=False)
    cleanup_unverified: bool = field(default=False, repr=False)
    remove_after_cancel: bool = field(default=False, repr=False)
    name: str = ""
    status: str = "pending"
    progress: float = 0.0
    downloaded_segments: int = 0
    total_segments: int = 0
    progress_unit: str = "segments"
    speed_bps: float = 0.0
    error: Optional[str] = None
    phase: str = ''
    phase_done: int = 0
    phase_total: int = 0
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    job: Any = None
    thread: Optional[threading.Thread] = None
    cancelled_event: threading.Event = field(default_factory=threading.Event)
    paused_event: threading.Event = field(default_factory=threading.Event)
    staging_dir: str = ''
    staging_fallback: bool = False
    folder_policy: str = ''
    subtitle_request: Optional[dict] = field(default=None, repr=False)
    force_merged_file: str = ""
    _force_merge_requested: bool = field(default=False, repr=False)
    _staging_needed: int = field(default=0, repr=False)
    _transfer_needed: Optional[tuple[int, bool]] = field(default=None, repr=False)
    _transfer_check_at: float = field(default=0, repr=False)
    _transferred_staging: str = field(default='', repr=False)

    def set_phase(self, message, done=0, total=0):
        self.phase, self.phase_done, self.phase_total = message, done, total
        self.updated_at = datetime.now(timezone.utc).isoformat()

    def can_force_merge(self):
        return (not self._force_merge_requested and not self.subtitles_only
                and self.phase != _STAGING_TRANSFER
                and self.status in ('pending', 'preparing', 'downloading', 'pausing', 'paused', 'failed')
                and isinstance(self.files, DownloadFiles) and bool(self.name)
                and self.progress_unit == 'segments' and self.downloaded_segments > 0
                and getattr(self.job, '_progress_unit', None) not in ('bytes', 'postprocess'))

    def can_delete_output(self, indexed=False):
        return bool(self.status == 'completed' and not self.force_merged_file
                and self.nas_settings.get('enabled') and self.nas_settings.get('mode') == 'smb'
                and not self.nas_settings.get('_staging_upload')
                and (indexed or not self.subtitles_only and isinstance(self.files, DownloadFiles))
                and self.name and '/' not in self.name and '\\' not in self.name)

    def to_dict(self) -> Dict[str, Any]:
        destination = self.dest
        if self.nas_settings.get("enabled") and self.nas_settings.get("mode") == "smb":
            destination = nas.public_destination(self.nas_settings)
        return {
            "task_id": self.task_id,
            "url": self.url,
            "dest": destination,
            "staging_dir": self.staging_dir,
            "staging_fallback": self.staging_fallback,
            "folder_policy": self.folder_policy,
            "final_dest": nas.public_destination(self.nas_settings) if self.nas_settings.get('enabled') and self.nas_settings.get('mode') == 'upload' else destination,
            "name": self.name,
            "status": self.status,
            "progress": round(self.progress, 1),
            "downloaded_segments": self.downloaded_segments,
            "total_segments": self.total_segments,
            "speed_bps": round(self.speed_bps, 1),
            "speed_formatted": self._format_speed(),
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "enable_subtitles": self.enable_subtitles,
            "subtitle_mode": self.subtitle_mode,
            "subtitles_only": self.subtitles_only,
            "download_cover": self.download_cover,
            "resolution": self.resolution,
            "max_workers": self.max_workers,
            "phase": self.phase,
            "phase_done": self.phase_done,
            "phase_total": self.phase_total,
        }

    def _format_speed(self) -> str:
        if self.speed_bps <= 0:
            return "0 B/s"
        bps = self.speed_bps
        if bps < 1024:
            return f"{bps:.0f} B/s"
        elif bps < 1024 * 1024:
            return f"{bps / 1024:.1f} KB/s"
        else:
            return f"{bps / (1024 * 1024):.2f} MB/s"


class TaskManager:
    """Manages queue, concurrency, and execution of video downloads."""

    def __init__(self, max_concurrent: int = 2, state_path=None, subtitle_task_manager=None):
        self._lock = threading.RLock()
        self._state_path = Path(state_path) if state_path is not None else None
        from uav_downloader.daemon.duplicate_index import DuplicateIndex
        self.duplicate_index = DuplicateIndex(self._state_path.parent / 'video-copies.sqlite3') if self._state_path else None
        self._last_snapshot = None
        self._persistence_stopped = False
        self.max_concurrent = max_concurrent
        self._tasks: Dict[str, DownloadTask] = {}
        self._queue: List[str] = []  # task_ids waiting
        self._active: Dict[str, DownloadTask] = {}  # task_id -> task
        self._worker_thread: Optional[threading.Thread] = None
        self._running = True
        self._subtitle_task_manager = subtitle_task_manager
        if self._state_path is not None and self._state_path.exists():
            with self._state_path.open(encoding="utf-8") as source:
                records = json.load(source)
            smb_destinations = set()
            for record in records:
                files = record.pop('files', None)
                task = DownloadTask(**record)
                task.staging_fallback = task.nas_settings.pop('_staging_fallback', False)
                task._transferred_staging = task.nas_settings.pop('_transferred_staging', '')
                if task.remove_after_cancel and task.status in ('completed', 'skipped', 'cancelled'):
                    continue
                if task.dest.startswith('smb://') and not task.nas_settings:
                    current = nas.load_settings()
                    if current.get('enabled') and current.get('mode') == 'smb' and nas.public_destination(current) == task.dest:
                        task.dest = nas.smb_destination()
                        task.nas_settings = dict(current, _smb_path=task.dest)
                if (task.nas_settings.get('enabled') and task.nas_settings.get('mode') == 'smb'
                        and task.dest.startswith(SMB_PATH_ROOT + os.sep)):
                    if task.dest in smb_destinations:
                        old_dest, task.dest = task.dest, nas.smb_destination()
                        if files:
                            def relocate(path):
                                return task.dest + path[len(old_dest):] if path == old_dest or path.startswith(old_dest + os.sep) else path
                            files['workdir'] = relocate(files['workdir'])
                            files['published'] = [relocate(path) for path in files.get('published', [])]
                        task.nas_settings['_smb_path'] = task.dest
                    smb_destinations.add(task.dest)
                if files:
                    task.files = DownloadFiles.restore(task.dest, task.task_id, files, task.staging_dir)
                    needed = files.get('staging_needed', 0)
                    task._staging_needed = needed if type(needed) is int and needed >= 0 else 0
                    task.force_merged_file = files.get('force_merged_file', '')
                    if files.get('progress_unit') == 'bytes':
                        task.progress_unit = 'bytes'
                # Old snapshots have no file ownership manifest; never assume their files were removed.
                task.cleanup_unverified = task.cleanup_unverified or (not task.subtitles_only and not files and task.status not in ("pending", "completed", "skipped", "cancelled", "paused"))
                if task.status == 'merging':
                    task.status = 'paused'
                    task.set_phase('服務重啟中斷強制合併，已保留原片段')
                if task.status == 'pausing':
                    task.status = 'paused'
                if task.status == "pending" and task.phase in (_STAGING_WAIT, _SLOT_WAIT):
                    self._queue.append(task.task_id)
                elif task.status not in ("completed", "skipped", "cancelled", "failed", "paused"):
                    task.status = "failed"
                    task.error = "服務重啟中斷，未完成；請重新下載"
                    task.updated_at = datetime.now(timezone.utc).isoformat()
                task.speed_bps = 0
                self._tasks[task.task_id] = task

    def _save_tasks(self):
        if self._state_path is None:
            return
        with self._lock:
            if self._persistence_stopped:
                return
            records = []
            for task in self._tasks.values():
                record = {key: value for key, value in task.to_dict().items()
                          if key not in ('speed_formatted', 'final_dest', 'staging_fallback')}
                if task.remove_after_cancel:
                    record['remove_after_cancel'] = True
                if task.cleanup_unverified:
                    record['cleanup_unverified'] = True
                record['dest'] = task.dest
                record['nas_settings'] = {key: value for key, value in task.nas_settings.items()
                                          if key not in ('password', 'password_encrypted', 'password_saved')}
                if task.staging_fallback:
                    record['nas_settings']['_staging_fallback'] = True
                if task._transferred_staging:
                    record['nas_settings']['_transferred_staging'] = task._transferred_staging
                record['subtitle_request'] = task.subtitle_request
                if isinstance(task.files, DownloadFiles):
                    record['files'] = task.files.snapshot()
                    if task._staging_needed:
                        record['files']['staging_needed'] = task._staging_needed
                    if task.force_merged_file:
                        record['files']['force_merged_file'] = task.force_merged_file
                    if task.progress_unit == 'bytes':
                        record['files']['progress_unit'] = 'bytes'
                records.append(record)
            snapshot = json.dumps(records, ensure_ascii=False)
            if snapshot == self._last_snapshot:
                return
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._state_path.with_suffix(".tmp")
            with temporary.open("w", encoding="utf-8") as target:
                target.write(snapshot)
                target.flush()
                os.fsync(target.fileno())
            os.replace(temporary, self._state_path)
            self._last_snapshot = snapshot

    def start_dispatcher(self) -> None:
        """Start the background dispatcher thread."""
        with self._lock:
            if self._worker_thread is None or not self._worker_thread.is_alive():
                self._running = True
                self._worker_thread = threading.Thread(
                    target=self._dispatch_loop, daemon=True, name="uav-task-dispatcher"
                )
                self._worker_thread.start()

    def set_subtitle_task_manager(self, manager) -> None:
        """Attach the daemon's shared subtitle queue manager."""
        self._subtitle_task_manager = manager

    def stop_dispatcher(self) -> None:
        """Preserve partial downloads when the service stops."""
        with self._lock:
            self._running = False
            self._save_tasks()
            self._persistence_stopped = True
            for task in self._active.values():
                task.paused_event.set()
                if task.job is not None:
                    task.job.cancel_download(cleanup=False)

    def add_task(
        self,
        url: str,
        dest: Optional[str] = None,
        resolution: Optional[str] = None,
        max_workers: Optional[int] = None,
        enable_subtitles: Optional[bool] = None,
        subtitle_mode: Optional[str] = None,
        download_cover: Optional[bool] = None,
        staging_dir: Optional[str] = None,
        batch_destination=None,
        folder_policy="",
        defer_start=False,
        subtitle_request=None,
        duplicate_skip_reason='',
    ) -> DownloadTask:
        subtitle_mode = config.get_subtitle_pref() if subtitle_mode is None else subtitle_mode
        if subtitle_mode not in config.VALID_SUBTITLE_PREFS:
            raise ValueError("不支援的字幕模式")
        if enable_subtitles is not None and not isinstance(enable_subtitles, bool):
            raise ValueError("字幕開關必須為開啟或關閉")
        if download_cover is not None and not isinstance(download_cover, bool):
            raise ValueError("下載封面必須為開啟或關閉")
        if subtitle_request is not None:
            if not isinstance(subtitle_request, dict):
                raise ValueError('字幕工作要求格式無效')
            from uav_downloader.subtitles.profiles import ProfileSnapshot
            snapshots = subtitle_request.get('profile_snapshots')
            stages = subtitle_request.get('selected_stages')
            if (('video_id' in subtitle_request and subtitle_request['video_id'] is not None
                 and (not isinstance(subtitle_request['video_id'], str) or not subtitle_request['video_id']))
                    or not isinstance(stages, (list, tuple)) or not stages
                    or any(stage not in ('vad', 'asr', 'correction', 'translation') for stage in stages)
                    or not isinstance(snapshots, dict)):
                raise ValueError('字幕工作要求缺少設定快照')
            subtitle_request = dict(subtitle_request)
            if not isinstance(subtitle_request.get('allow_reasoning', False), bool):
                raise ValueError('推理模式選項無效')
            subtitle_request['profile_snapshots'] = {
                key: ({'profile_json': value.profile_json,
                       'credential_ref': value.credential_ref,
                       'snapshot_id': value.snapshot_id}
                      if isinstance(value, ProfileSnapshot) else value)
                for key, value in snapshots.items()
            }
            subtitle_request = {key: subtitle_request[key] for key in (
                'video_id', 'selected_stages', 'target_languages', 'output_languages',
                'profile_snapshots', 'input_result_id', 'allow_reasoning') if key in subtitle_request}
            try:
                subtitle_request = json.loads(json.dumps(
                    subtitle_request, ensure_ascii=False, allow_nan=False))
            except (TypeError, ValueError):
                raise ValueError('字幕工作要求格式無效') from None
        enable_subtitles = subtitle_mode != "none" if enable_subtitles is None else enable_subtitles
        download_cover = config.get_download_cover() if download_cover is None else download_cover
        staging_dir = self._staging_directory(config._load_prefs().get('staging_dir', '') if staging_dir is None else staging_dir)
        target_dest = dest or config._load_prefs().get("download_dir") or os.environ.get("DOWNLOAD_DIR")
        if not target_dest:
            target_dest = os.path.join(os.getcwd(), "download")

        nas_settings = nas.load_settings()
        if batch_destination is not None:
            target_dest, nas_settings = batch_destination
            nas_settings = dict(nas_settings)
            if nas_settings.get('enabled') and nas_settings.get('mode') == 'smb':
                target_dest = nas.smb_destination()
                nas_settings['_smb_path'] = target_dest
        elif nas_settings.get("enabled"):
            if nas_settings.get("mode") == "direct":
                target_dest = nas.direct_destination(nas_settings, probe=True)
                if dest and os.path.abspath(dest) != target_dest:
                    raise nas.NasError("直接 NAS 模式不接受其他下載目錄，請先修改 NAS 儲存設定")
            else:
                nas_settings = nas.load_settings(secret=True)
                if nas_settings.get("mode") == "smb":
                    if dest:
                        raise nas.NasError("直接 SMB 模式不接受本機下載目錄，請修改 NAS 連線設定")
                    nas.test_connection(nas_settings)
                    target_dest = nas.smb_destination()
                    nas_settings['_smb_path'] = target_dest

        if folder_policy == "overwrite":
            nas_settings["_overwrite"] = True

        task_id = f"task_{uuid.uuid4().hex[:10]}"
        task = DownloadTask(
            nas_settings=nas_settings,
            folder_policy=folder_policy,
            task_id=task_id,
            url=url.strip(),
            dest=os.path.abspath(target_dest),
            staging_dir=staging_dir,
            resolution=config.get_resolution_pref() if resolution is None else resolution,
            max_workers=config.get_max_workers_per_video() if max_workers is None else max_workers,
            enable_subtitles=enable_subtitles,
            download_cover=download_cover,
            subtitle_mode=subtitle_mode if enable_subtitles else "none",
            subtitle_request=subtitle_request,
        )

        with self._lock:
            self._tasks[task_id] = task
            reason = self._duplicate_reason(task) or duplicate_skip_reason
            if reason:
                task.status, task.error = "skipped", reason
            else:
                self._queue.append(task_id)

        if not defer_start:
            self._save_tasks()
            self.start_dispatcher()
        return task

    def get_task(self, task_id: str) -> Optional[DownloadTask]:
        with self._lock:
            return self._tasks.get(task_id)

    @staticmethod
    def _staging_directory(value):
        if not isinstance(value, str) or len(value) > 4096 or any(ord(c) < 32 for c in value) or value.strip().lower().startswith('smb:'):
            raise ValueError('暫存區必須是有效的本機目錄')
        path = os.path.abspath(value.strip()) if value.strip() else ''
        if path == SMB_PATH_ROOT or path.startswith(SMB_PATH_ROOT + os.path.sep):
            raise ValueError('暫存區必須是有效的本機目錄')
        return path

    def update_tasks(self, task_ids, *, storage=None, dest=None, subtitle_mode=None, nas_settings=None, staging_dir=None):
        if not isinstance(task_ids, list) or not task_ids or any(not isinstance(tid, str) or not tid for tid in task_ids):
            raise ValueError('請提供要修改的任務')
        if storage not in (None, 'local', 'settings', 'custom'):
            raise ValueError('不支援的儲存方式')
        if subtitle_mode is not None and (not isinstance(subtitle_mode, str) or subtitle_mode not in config.VALID_SUBTITLE_PREFS):
            raise ValueError('不支援的字幕模式')
        if storage is None and subtitle_mode is None and staging_dir is None:
            raise ValueError('請至少選擇一項修改')
        if staging_dir is not None:
            staging_dir = self._staging_directory(staging_dir)
            if staging_dir:
                probe_destination(staging_dir)
        target = None
        settings = {}
        if storage is not None:
            if storage == 'custom':
                reuse_password = isinstance(nas_settings, dict) and nas_settings.get('use_saved_password') is True
                settings = nas.prepare_settings(nas_settings, use_saved_password=reuse_password)
                if not settings['enabled']:
                    raise ValueError('請選擇 NAS 儲存模式')
                if settings['mode'] in ('smb', 'direct'):
                    dest = os.path.abspath('download')
            if storage == 'settings':
                settings = nas.load_settings(secret=True)
                dest = config._load_prefs().get('download_dir') or os.environ.get('DOWNLOAD_DIR') or os.path.abspath('download')
            if not isinstance(dest, str) or not dest.strip() or len(dest) > 4096 or any(ord(c) < 32 for c in dest) or dest.strip().lower().startswith('smb:'):
                raise ValueError('請提供有效的本機或已掛載下載路徑；SMB 請使用系統儲存設定')
            target = os.path.abspath(dest.strip())
            if settings.get('enabled'):
                if settings.get('mode') == 'direct':
                    target = nas.direct_destination(settings, probe=True)
                else:
                    if storage == 'custom':
                        nas.test_connection(settings, use_saved_password=False)
                    else:
                        nas.test_connection(settings)
                    if settings.get('mode') == 'smb':
                        target = nas.smb_destination()
                        settings['_smb_path'] = target
            if not (settings.get('enabled') and settings.get('mode') == 'smb'):
                probe_destination(target)
            if storage == 'custom' and settings.get('password'):
                settings['_task_password_encrypted'] = nas.encrypt_password(settings['password'])
        updated, skipped = [], []
        with self._lock:
            for tid in dict.fromkeys(task_ids):
                task = self._tasks.get(tid)
                if not task or tid in self._active or task.status not in ('pending', 'paused', 'failed', 'cancelled') or task.subtitles_only:
                    skipped.append(tid)
                    continue
                if target is not None:
                    changed = target != task.dest or any(settings.get(k) != task.nas_settings.get(k) for k in ('enabled', 'mode', 'host', 'share', 'directory', 'username', 'direct_path'))
                    if changed:
                        # Keep old files untouched; a changed destination starts a fresh download.
                        task.files, task.remote_files, task.job = None, [], None
                        task._staging_needed = 0
                        task.staging_fallback = False
                        task.cleanup_unverified = False
                        task.name, task.progress = '', 0.0
                        task.downloaded_segments = task.total_segments = 0
                    task.dest, task.nas_settings = target, dict(settings)
                    if settings.get('enabled') and settings.get('mode') == 'smb':
                        task.dest = nas.smb_destination()
                        task.nas_settings['_smb_path'] = task.dest
                    task.folder_policy = ''
                if staging_dir is not None and staging_dir != task.staging_dir:
                    task.staging_dir = staging_dir
                    task._staging_needed = 0
                    task.staging_fallback = False
                    task.files, task.remote_files, task.job = None, [], None
                    task.cleanup_unverified = False
                    task.name, task.progress = '', 0.0
                    task.downloaded_segments = task.total_segments = 0
                if subtitle_mode is not None:
                    task.subtitle_mode = subtitle_mode
                    task.enable_subtitles = subtitle_mode != 'none'
                task.error = None
                if task.status != 'pending' or task.phase not in (_STAGING_WAIT, _SLOT_WAIT):
                    task.set_phase('設定已修改；等待下載' if task.status == 'pending' else '設定已修改；請按繼續或重試')
                updated.append(tid)
            self._save_tasks()
        return {'updated': updated, 'skipped': skipped}

    def list_tasks(self) -> List[Dict[str, Any]]:
        with self._lock:
            indexed = (self.duplicate_index.task_output_ids() if self.duplicate_index
                       and any(task.can_delete_output(indexed=True) and not task.can_delete_output()
                               for task in self._tasks.values()) else set())
            moved_origins = self.duplicate_index.moved_origins() if self.duplicate_index else set()
            # Return ordered list, newest first
            return [dict(task.to_dict(), can_force_merge=task.can_force_merge(),
                         can_delete_output=task.task_id not in self._active
                         and task.can_delete_output(indexed=task.task_id in indexed)
                         and (nas.public_destination(task.nas_settings, task.name + '.mp4'), task.url)
                         not in moved_origins,
                         force_merged_file=task.force_merged_file)
                    for task in reversed(list(self._tasks.values()))]

    def pause_task(self, task_id: str) -> bool:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task or task.status not in ('pending', 'preparing', 'downloading'):
                return False
            task.paused_event.set()
            task.status = 'pausing' if task_id in self._active else 'paused'
            task.speed_bps = 0
            task.updated_at = datetime.now(timezone.utc).isoformat()
            if task_id in self._queue:
                self._queue.remove(task_id)
            if task.job is not None:
                task.job.cancel_download(cleanup=False)
            self._save_tasks()
            return True

    def _restore_task_password(self, settings):
        if settings.get('_task_password_encrypted') and not settings.get('password'):
            settings['password'] = nas.decrypt_password(settings['_task_password_encrypted'])
        if settings.get('enabled') and settings.get('mode') in ('smb', 'upload') and not settings.get('password'):
            current = nas.load_settings(secret=True)
            original_mode = 'upload' if settings.get('_staging_upload') else settings['mode']
            if (not current.get('enabled') or current.get('mode') != original_mode
                    or any(current.get(k) != settings.get(k) for k in ('host', 'share', 'username'))):
                raise nas.NasError('NAS 設定已變更，請恢復原任務的 NAS 連線設定後重試')
            settings['password'] = current['password']

    def restart_task(self, task_id: str, *, subtitles_only=False) -> bool:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task or task_id in self._active or task.status not in (('completed', 'paused', 'failed', 'cancelled') if subtitles_only else ('paused', 'failed', 'cancelled')):
                return False
            if subtitles_only and (task.force_merged_file or not task.name or not task.enable_subtitles
                                   or task.subtitle_mode == 'none'):
                return False
            self._restore_task_password(task.nas_settings)
            if task.dest.startswith('smb:') and not task.nas_settings.get('enabled'):
                raise ValueError('舊任務缺少 NAS 設定，請使用目前儲存設定重新加入網址')
            if not (subtitles_only or task.subtitles_only):
                reason = self._duplicate_reason(task)
                if reason:
                    raise ValueError(reason)
            if subtitles_only:
                task.subtitles_only = True
                # Retrying subtitles must never own or delete the completed MP4.
                task.files = None
                task.remote_files = []
                task.cleanup_unverified = False
            task.cancelled_event.clear()
            task.remove_after_cancel = False
            task.paused_event.clear()
            task.job = None
            task.error = None
            task.status = 'pending'
            task.set_phase('等待字幕處理' if task.subtitles_only else '等待下載')
            task.speed_bps = 0
            task.updated_at = datetime.now(timezone.utc).isoformat()
            self._queue.append(task_id)
            self._save_tasks()
        self.start_dispatcher()
        return True

    def _staging_workspace(self, task):
        if (not isinstance(task.files, DownloadFiles) or task.cleanup_unverified
                or task.files.published or task.remote_files
                or task.folder_policy == 'overwrite' or task.force_merged_file
                or (task.nas_settings.get('enabled') and task.nas_settings.get('mode', 'upload') == 'upload')):
            return None
        return self._staging_workspace_identity(task)

    def _staging_workspace_identity(self, task):
        if not task.staging_dir or not isinstance(task.files, DownloadFiles):
            return None
        root = os.path.abspath(task.staging_dir)
        path = os.path.abspath(task.files.workdir)
        if os.path.dirname(path) != root or not self._owned_staging_path(task, path):
            return None
        return path

    @staticmethod
    def _owned_staging_path(task, path):
        return (os.path.basename(path).startswith(f'.uav-{task.task_id}-')
                and os.path.isdir(path) and not os.path.islink(path)
                and os.path.realpath(path) == path and not os.path.ismount(path))

    def _discard_transferred_staging(self, task):
        path = task._transferred_staging
        if path:
            try:
                os.lstat(path)
            except FileNotFoundError:
                task._transferred_staging = ''
                return
            if not self._owned_staging_path(task, path):
                raise OSError('無法確認原暫存目錄歸屬')
            self._workspace_bytes(path)
            shutil.rmtree(path)
        task._transferred_staging = ''

    @staticmethod
    def _can_transfer_staging(task):
        return (not task._force_merge_requested and not task.cleanup_unverified
                and not task.remote_files and not (task.files and task.files.published))

    def _destination_has_staging_space(self, task, needed):
        source = self._staging_existing_path(task.staging_dir)
        target = self._staging_existing_path(task.dest)
        return os.stat(source).st_dev != os.stat(target).st_dev and shutil.disk_usage(target).free >= needed

    def _transfer_staging(self, task, needed):
        if not self._can_transfer_staging(task):
            return False
        source = self._staging_workspace_identity(task)
        if task.files and not source:
            raise ValueError('無法確認原暫存目錄歸屬')
        size = self._workspace_bytes(source) if source else 0
        destination = task.dest
        settings = task.nas_settings
        mode = settings.get('mode', 'upload') if settings.get('enabled') else None
        with ExitStack() as storage:
            self._restore_task_password(settings)
            if mode in ('smb', 'upload'):
                if mode == 'upload':
                    destination = nas.smb_destination()
                    settings = dict(settings, mode='smb', _smb_path=destination, _staging_upload=True)
                storage.enter_context(nas.open_smb_storage(settings, destination))
                space = nas.storage_space(settings).get('space')
                if space and space['available_bytes'] < size + needed:
                    return False
            else:
                if mode == 'direct':
                    nas.direct_destination(settings)
                if not self._destination_has_staging_space(task, size + needed):
                    return False

            if task.cancelled_event.is_set() or task.paused_event.is_set():
                return False
            task.status = 'preparing'
            task.error = None
            task.set_phase(_STAGING_TRANSFER)
            probe_destination(destination)
            target = None
            if source:
                filesystem = storage_fs(destination)
                workdir = os.path.join(destination, os.path.basename(source) + '-transfer')
                if filesystem.islink(workdir):
                    raise ValueError('轉移目錄不可使用符號連結')
                if filesystem.isdir(workdir):
                    if not filesystem.remote:
                        if not self._owned_staging_path(task, workdir):
                            raise ValueError('無法確認轉移目錄歸屬')
                        self._workspace_bytes(workdir)
                    filesystem.rmtree(workdir)
                filesystem.makedirs(workdir, exist_ok=False)
                target = DownloadFiles.restore(destination, task.task_id, {'workdir': workdir})
                target.filesystem = filesystem
            committed = False
            try:
                if target and not self._copy_staging(task, Path(source), target):
                    return False
                with self._lock:
                    if task.cancelled_event.is_set() or task.paused_event.is_set() or self._persistence_stopped:
                        return False
                    previous = task.dest, task.nas_settings, task.files, task.staging_dir, task._staging_needed
                    task.dest, task.nas_settings, task.files, task.staging_dir, task._staging_needed = (
                        destination, settings, target, '', 0)
                    task.staging_fallback = True
                    task._transferred_staging = source or ''
                    try:
                        self._save_tasks()
                    except OSError:
                        task.dest, task.nas_settings, task.files, task.staging_dir, task._staging_needed = previous
                        task.staging_fallback = False
                        task._transferred_staging = ''
                        raise
                    committed = True
                self._discard_transferred_staging(task)
                self._save_tasks()
            finally:
                if target and not committed:
                    target.cleanup()
        task.job = None
        task.error = None
        return True

    @staticmethod
    def _copy_staging(task, source, target):
        def stopped():
            return task.cancelled_event.is_set() or task.paused_event.is_set()

        def copy_file(entry, destination):
            digest = hashlib.sha256()
            with entry.open('rb') as stream, filesystem.open(destination, 'xb') as output:
                while chunk := stream.read(1024 * 1024):
                    if stopped():
                        return False
                    if output.write(chunk) != len(chunk):
                        raise OSError('暫存檔轉移寫入不完整')
                    if filesystem.remote:
                        digest.update(chunk)
                output.flush()
                if not filesystem.remote:
                    os.fsync(output.fileno())
            if filesystem.getsize(destination) != entry.stat().st_size:
                raise OSError('暫存檔轉移後大小不符')
            if filesystem.remote:
                verified = hashlib.sha256()
                with filesystem.open(destination, 'rb') as stream:
                    while chunk := stream.read(1024 * 1024):
                        if stopped():
                            return False
                        verified.update(chunk)
                if digest.digest() != verified.digest():
                    raise OSError('暫存檔轉移後內容不符')
            return True

        def copy_directory(directory, destination):
            for entry in directory.iterdir():
                if stopped():
                    return False
                child = os.path.join(destination, entry.name)
                if entry.is_symlink():
                    raise ValueError('暫存目錄不可包含符號連結')
                if entry.is_dir():
                    filesystem.makedirs(child, exist_ok=False)
                    if not copy_directory(entry, child):
                        return False
                elif not entry.is_file():
                    raise ValueError('暫存目錄包含非一般檔案')
                elif not copy_file(entry, child):
                    return False
            return True

        filesystem = target.filesystem
        return copy_directory(source, target.workdir)

    @staticmethod
    def _workspace_bytes(path, segments_only=False, *, merged_only=False, remux_leftovers=False,
                         output_part=None, staging_task=None):
        def unreadable(error):
            raise error

        segment_dir = ''
        if staging_task is not None:
            site = M3U8Sites.validate_url(staging_task.url)
            if site:
                segment_dir = site.validate_url(staging_task.url)[:80]
        total = 0
        device = os.stat(path, follow_symlinks=False).st_dev
        for root, dirs, files in os.walk(path, followlinks=False, onerror=unreadable if staging_task is not None else None):
            if any(os.path.islink(os.path.join(root, name))
                   or os.stat(os.path.join(root, name), follow_symlinks=False).st_dev != device
                   for name in dirs + files):
                raise ValueError('暫存目錄包含符號連結或其他磁碟，無法安全處理')
            for name in files:
                if staging_task is not None:
                    full_path = os.path.join(root, name)
                    file = Path(os.path.relpath(full_path, path))
                    if not TaskManager._known_staging_file(file, staging_task.name, segment_dir) or not os.path.isfile(full_path):
                        raise ValueError('暫存目錄包含無法確認歸屬的檔案')
                if remux_leftovers:
                    in_remux = (os.path.basename(root) == os.path.dirname(HLS_MERGED_SOURCE)
                                and name in ('merged.ts.part', 'out.mp4', 'ffmpeg.log'))
                    if not in_remux and not (root == path and name == output_part):
                        continue
                elif merged_only:
                    if os.path.join(os.path.basename(root), name) != HLS_MERGED_SOURCE:
                        continue
                elif segments_only and not re.fullmatch(r'[0-9]{6,}\.mp4', name):
                    continue
                total += os.stat(os.path.join(root, name), follow_symlinks=False).st_size
        return total

    @staticmethod
    def _known_staging_file(file, name, segment_dir):
        parts = file.parts
        if len(parts) == 1:
            # A final MP4 can be another task's published output even when the title matches.
            return bool(name) and file.name in (name + '.mp4.part', name + '.jpg')
        if len(parts) == 2:
            if parts[0] == '.direct-resume':
                return file.name in ('source.json', 'video.part')
            return parts[0] == segment_dir and bool(re.fullmatch(r'[0-9]{6,}\.mp4(?:\.part)?', file.name))
        return (len(parts) == 3 and parts[0] == segment_dir and parts[1] == os.path.dirname(HLS_MERGED_SOURCE)
                and file.name in ('merged.ts', 'merged.ts.part', 'out.mp4', 'ffmpeg.log'))

    @staticmethod
    def _staging_existing_path(path):
        path = os.path.abspath(path)
        while True:
            try:
                os.stat(path)
                return path
            except FileNotFoundError:
                parent = os.path.dirname(path)
                if parent == path:
                    raise
                path = parent

    def _staging_complete(self, task):
        try:
            workspace = self._staging_workspace_identity(task)
            if not workspace:
                return False
            if self._workspace_bytes(workspace, merged_only=True):
                return True
            if (task.progress_unit != 'segments' or not task.total_segments
                    or task.downloaded_segments < task.total_segments):
                return False
            segments = {int(name[:-4]) for root, _, files in os.walk(workspace)
                        for name in files if re.fullmatch(r'[0-9]{6,}\.mp4', name)}
            return len(segments) == task.total_segments and min(segments) == 0 and max(segments) == task.total_segments - 1
        except (OSError, ValueError):
            return False

    def _staging_preferred_waiting(self, task):
        if not task.staging_dir or self._staging_complete(task):
            return False
        try:
            device = os.stat(self._staging_existing_path(task.staging_dir)).st_dev
            for tid in self._queue:
                other = self._tasks.get(tid)
                if not other or other is task or not self._staging_complete(other):
                    continue
                path = self._staging_existing_path(other.staging_dir)
                workspace = self._staging_workspace_identity(other)
                if not workspace:
                    continue
                merged = self._workspace_bytes(workspace, merged_only=True)
                copies = 2 if other._force_merge_requested else 1
                needed = _STAGING_MERGE_MARGIN + (merged or copies * self._workspace_bytes(workspace, segments_only=True))
                free = shutil.disk_usage(path).free
                if not other._force_merge_requested:
                    free += self._workspace_bytes(
                        workspace, remux_leftovers=True, output_part=f"{other.name}.mp4.part")
                    if merged:
                        free += self._workspace_bytes(workspace, segments_only=True)
                if os.stat(path).st_dev == device and free >= needed:
                    return True
        except (OSError, ValueError):
            return False
        return False

    def _staging_admit(self, task, *, probe=False):
        if not probe:
            task._transfer_needed = None
        if not task.staging_dir or task.subtitles_only:
            return True
        try:
            path = self._staging_existing_path(task.staging_dir)
            usage = shutil.disk_usage(path)
            device = os.stat(path).st_dev
            needed = _STAGING_BYTES_PER_SLOT
            workspace = self._staging_workspace_identity(task)
            segments = self._workspace_bytes(workspace, segments_only=True) if workspace else 0
            merged = self._workspace_bytes(workspace, merged_only=True) if workspace else 0
            copies = 2 if task._force_merge_requested else 1
            merge_space = _STAGING_MERGE_MARGIN + (merged or copies * segments)
            if merged:
                needed = merge_space
            elif segments:
                if task._force_merge_requested or self._staging_complete(task):
                    needed = merge_space
                else:
                    needed = max(needed, merge_space)
            if task._staging_needed and not merged:
                needed = max(merge_space, task._staging_needed)
            occupied = segments + merged
            available = usage.free
            if workspace and not task._force_merge_requested:
                available += self._workspace_bytes(
                    workspace, remux_leftovers=True, output_part=f"{task.name}.mp4.part")
                if merged:
                    available += segments
                    occupied = merged
            active = 0
            for other in self._active.values():
                if other.staging_dir and not other.subtitles_only:
                    try:
                        active += os.stat(self._staging_existing_path(other.staging_dir)).st_dev == device
                    except OSError:
                        continue
            enough = available >= needed + active * 3 * _STAGING_BYTES_PER_SLOT
            if probe:
                return enough
            if enough:
                task._staging_needed = 0
                task.error = None
                return True
            if (not active and available < needed and self._can_transfer_staging(task)
                    and time.monotonic() >= task._transfer_check_at
                    and (not task.files or workspace)):
                remote = task.nas_settings.get('enabled') and task.nas_settings.get('mode', 'upload') in ('smb', 'upload')
                if (remote and task.nas_settings.get('share') or not remote and self._destination_has_staging_space(
                        task, needed + (self._workspace_bytes(workspace) if workspace else 0))):
                    task._transfer_needed = needed, usage.total >= needed + occupied
                    return True
            if not active and available < needed and (occupied or usage.total < needed):
                reason = '暫存磁碟總容量不足' if usage.total < needed + occupied else '暫存可用空間不足'
                task.error = (f'{reason}：{task.staging_dir}，可用 {available / 1e9:.2f} GB，'
                              f'需要 {needed / 1e9:.2f} GB，尚缺 {(needed - available) / 1e9:.2f} GB；'
                              + ('已保留暫存檔，請更換磁碟後重試' if usage.total < needed + occupied
                                 else '已保留暫存檔，空間足夠時會自動繼續；可清理不需要的暫存'))
                if usage.total < needed + occupied:
                    task.status = 'failed'
                    task._force_merge_requested = False
                    task._retry_blocked = True
                    return False
        except (OSError, ValueError):
            pass
        if probe:
            return False
        if task.phase != _STAGING_WAIT:
            task.set_phase(_STAGING_WAIT)
        return False

    def staging_status(self, *, capacity_only=False):
        prefs = config._load_prefs()
        path = prefs.get('staging_dir', '')
        available = total = None
        if path:
            try:
                usage = shutil.disk_usage(path)
                available, total = usage.free, usage.total
            except OSError:
                pass
        status = {'enabled': bool(path), 'path': path, 'available_bytes': available, 'total_bytes': total,
                  'staging_refresh_seconds': config.get_staging_refresh_seconds(prefs)}
        with self._lock:
            status['waiting_count'] = sum(
                t.status in ('pending', 'merging') and t.phase == _STAGING_WAIT for t in self._tasks.values())
            if capacity_only:
                return status
            failed = []
            for task in self._tasks.values():
                if ((task.status != 'failed' and not (task.status == 'pending' and task.phase == _STAGING_WAIT))
                        or task.task_id in self._active
                        or (task.status == 'failed' and task.task_id in self._queue)):
                    continue
                workspace = self._staging_workspace(task)
                if workspace:
                    try:
                        size = self._workspace_bytes(workspace)
                    except (OSError, ValueError):
                        continue
                    failed.append({'task_id': task.task_id, 'name': task.name or task.url, 'staging_bytes': size, 'staging_dir': task.staging_dir, 'waiting': task.status == 'pending'})
            status['failed'] = failed
            status['has_staging_tasks'] = any(self._has_staging_workspace(task) for task in self._tasks.values())
            return status

    def clear_staging(self, task_id):
        with self._lock:
            task = self._tasks.get(task_id)
            if (not task or task_id in self._active
                    or (task.status == 'failed' and task_id in self._queue)
                    or not (task.status == 'failed' or (task.status == 'pending' and task.phase == _STAGING_WAIT))):
                raise ValueError('任務狀態已變更，無法清理暫存')
            workspace = self._staging_workspace(task)
            if not workspace:
                raise ValueError('無法確認暫存歸屬或已有輸出，請保留資料並重試')
            self._workspace_bytes(workspace)
            self._clear_task_staging(task, workspace)
            self._save_tasks()

    @staticmethod
    def _has_staging_workspace(task):
        return (task.staging_dir and not task.subtitles_only
                and isinstance(task.files, DownloadFiles) and os.path.lexists(task.files.workdir))

    def _clear_task_staging(self, task, workspace):
        if self._persistence_stopped:
            raise ValueError('服務正在停止，暫存清除未執行')
        if task.status in ('pending', 'merging'):
            previous_status = task.status
            task.status = 'paused'
            try:
                self._save_tasks()
            except OSError:
                task.status = previous_status
                raise
            if task.task_id in self._queue:
                self._queue.remove(task.task_id)
            task._force_merge_requested = False
            task.set_phase('已暫停，等待清除暫存')
            task.progress = task.downloaded_segments = task.total_segments = 0
        shutil.rmtree(workspace)
        if task.status in ('completed', 'skipped'):
            # The saved file record also tracks published outputs and the forced-merge filename.
            return
        task.files = None
        task._staging_needed = 0
        task._force_merge_requested = False
        task.error = None
        if task.task_id in self._queue:
            self._queue.remove(task.task_id)
        task.progress = task.downloaded_segments = task.total_segments = 0
        task.set_phase('暫存已清除；重試時須重新下載')

    def force_clear_staging(self):
        result = {'cleared_count': 0, 'skipped_count': 0, 'failed_count': 0}
        with self._lock:
            if self._persistence_stopped:
                raise ValueError('服務正在停止，暫存清除未執行')
            protected_roots = {os.path.realpath(path) for task in self._tasks.values()
                               for path in (task.dest, task.staging_dir) if path}
            for task in self._tasks.values():
                if not self._has_staging_workspace(task):
                    continue
                if (task.task_id in self._active or task.cleanup_unverified
                        or task.status not in ('paused', 'failed', 'cancelled', 'pending', 'merging', 'completed', 'skipped')):
                    result['skipped_count'] += 1
                    continue
                workspace = (self._staging_workspace_identity(task) if task.status in ('completed', 'skipped')
                             else self._staging_workspace(task))
                if not workspace or any(path == workspace or path.startswith(workspace + os.sep)
                                        for path in protected_roots):
                    result['skipped_count'] += 1
                    continue
                try:
                    self._workspace_bytes(workspace, staging_task=task)
                    self._clear_task_staging(task, workspace)
                except ValueError:
                    result['skipped_count'] += 1
                except OSError:
                    logging.exception('無法清除任務 %s 的暫存', task.task_id)
                    result['failed_count'] += 1
                else:
                    result['cleared_count'] += 1
            try:
                self._save_tasks()
            except OSError:
                logging.exception('無法儲存暫存清除後的下載工作紀錄')
                result['warning'] = '無法儲存清除後的任務狀態。'
        return result

    def start_now(self, task_id: str) -> bool:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task or task_id in self._active or task.status not in ('pending', 'paused', 'failed', 'cancelled'):
                return False
            if task.status != 'pending':
                if not self.restart_task(task_id):
                    return False
            elif not task.subtitles_only:
                reason = self._duplicate_reason(task)
                if reason:
                    raise ValueError(reason)
            if self._staging_preferred_waiting(task):
                task.set_phase(_STAGING_WAIT)
                if task_id not in self._queue:
                    self._queue.append(task_id)
                self._save_tasks()
                return True
            if not self._staging_admit(task):
                if task.status != 'failed' and task_id not in self._queue:
                    self._queue.append(task_id)
                elif task.status == 'failed' and task_id in self._queue:
                    self._queue.remove(task_id)
                self._save_tasks()
                return True
            position = self._queue.index(task_id) if task_id in self._queue else len(self._queue)
            if task_id in self._queue:
                self._queue.remove(task_id)
            previous_phase = task.phase
            if task.phase == _SLOT_WAIT:
                task.set_phase("等待下載")
            # Reserve under the dispatcher lock so concurrent requests cannot start it twice.
            self._active[task_id] = task
            try:
                task.thread = threading.Thread(target=self._run_task_with_retries, args=(task,), daemon=True,
                                               name=f'worker-{task_id}')
                task.thread.start()
            except Exception:
                self._active.pop(task_id, None)
                self._queue.insert(position, task_id)
                if previous_phase == _SLOT_WAIT:
                    task.set_phase(previous_phase)
                raise
            return True

    def resume_unfinished(self):
        with self._lock:
            for task in self._tasks.values():
                if task.status == 'pending' and task.task_id not in self._active and task.task_id not in self._queue:
                    self._queue.append(task.task_id)
            ids = [task.task_id for task in self._tasks.values() if task.status in ('paused', 'failed')]
        resumed, errors = 0, []
        for task_id in ids:
            try:
                resumed += bool(self.restart_task(task_id))
            except ValueError as exc:
                errors.append({'task_id': task_id, 'error': str(exc)})
        self.start_dispatcher()
        with self._lock:
            waiting = sum(task.status == 'pending' and task.task_id not in self._active for task in self._tasks.values())
            return {'resumed': resumed, 'errors': errors, 'waiting': waiting, 'running': len(self._active)}

    def force_merge_tasks(self, task_ids):
        if (not isinstance(task_ids, list) or not task_ids
                or any(not isinstance(tid, str) or not tid for tid in task_ids)):
            raise ValueError('請提供要強制合併的任務')
        accepted, skipped = [], []
        with self._lock:
            for tid in dict.fromkeys(task_ids):
                task = self._tasks.get(tid)
                if not task or not task.can_force_merge():
                    skipped.append(tid)
                    continue
                task._force_merge_requested = True
                task._staging_needed = 0
                task.status = 'merging'
                task.speed_bps = 0
                task.error = None
                accepted.append(tid)
                if tid in self._active:
                    task.paused_event.set()
                    if task.job is not None:
                        task.job._cancel_job = True
                    task.set_phase('等待片段寫入結束，再強制合併')
                else:
                    self._queue_force_merge(task)
            self._save_tasks()
        if accepted:
            self.start_dispatcher()
        return {'accepted': accepted, 'skipped': skipped}

    def _queue_force_merge(self, task):
        task.paused_event.clear()
        task.job = None
        task.status = 'merging'
        task.set_phase('等待強制合併')
        if task.task_id not in self._queue:
            self._queue.append(task.task_id)

    def remove_task(self, task_id: str, *, defer_save=False) -> bool:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task or task_id in self._active or task.status not in ('completed', 'skipped', 'cancelled', 'failed'):
                return False
            if (task.files or task._transferred_staging) and task.status == 'failed':
                raise ValueError('此任務仍有暫存檔，請先取消並清除檔案後再移除紀錄')
            del self._tasks[task_id]
            if not defer_save:
                try:
                    self._save_tasks()
                except OSError:
                    self._tasks[task_id] = task
                    raise
            return True

    @contextmanager
    def completed_smb_output(self, task_id):
        with self._lock:
            if self._persistence_stopped or self._state_path is None:
                raise ValueError('下載佇列目前無法儲存，請稍後重試')
            task = self._tasks.get(task_id)
            if not task or task_id in self._active or not task.can_delete_output(indexed=True):
                raise ValueError('此任務目前無法完整刪除')
            settings = task.nas_settings
            filename = task.name + '.mp4'
            original = nas.public_destination(settings, filename)
            if self.duplicate_index and (original, task.url) in self.duplicate_index.moved_origins():
                raise ValueError('成品已搬離原儲存位置，這筆下載僅保留原紀錄')
            destination = unquote(original).casefold()
            if any(other is not task and other.name and other.status == 'completed'
                   and other.nas_settings.get('enabled') and other.nas_settings.get('mode') in ('smb', 'upload')
                   and unquote(nas.public_destination(other.nas_settings, other.name + '.mp4')).casefold() == destination
                   for other in self._tasks.values()):
                raise ValueError('另有任務指向同一成品，無法完整刪除')
            yield task, filename

    def _remove_requested_record(self, task, *, defer_save=False):
        if task.remove_after_cancel and task.status in ('completed', 'skipped', 'cancelled'):
            self.remove_task(task.task_id, defer_save=defer_save)

    def clear_completed(self, task_ids=...) -> int:
        if task_ids is not ... and (not isinstance(task_ids, list) or not task_ids
                                    or any(not isinstance(tid, str) or not tid for tid in task_ids)):
            raise ValueError('請提供非空的 task_ids 文字清單')
        selected = None if task_ids is ... else set(task_ids)
        with self._lock:
            ids = [task_id for task_id, task in self._tasks.items()
                   if task.status == 'completed' and task_id not in self._active
                   and (selected is None or task_id in selected)]
            for task_id in ids:
                del self._tasks[task_id]
            self._save_tasks()
            return len(ids)

    def remove_duplicates(self):
        with self._lock:
            groups = {}
            for task in self._tasks.values():
                if not task.force_merged_file:
                    groups.setdefault(video_key(task.url, task.name), []).append(task)
            removed, protected_count = [], 0
            for tasks in groups.values():
                protected = [task for task in tasks if task.task_id in self._active or task.task_id in self._queue
                             or task.status not in ('completed', 'skipped', 'cancelled', 'failed')
                             or (task.status == 'failed' and (task.files or task.cleanup_unverified or task.remote_files))]
                keeper = protected[0] if protected else next((task for task in tasks if task.status == 'completed'),
                                                              next((task for task in reversed(tasks) if task.status != 'skipped'), None))
                protected_ids = {task.task_id for task in protected}
                removed.extend(task.task_id for task in tasks if task is not keeper and task.task_id not in protected_ids)
                protected_count += max(0, len(protected) - 1)
            for task_id in removed:
                del self._tasks[task_id]
            self._save_tasks()
            return {'removed': len(removed), 'protected': protected_count}

    def check_destination(self, task_id=None):
        task = self.get_task(task_id) if task_id else None
        if task_id and task is None:
            raise ValueError('任務不存在')
        settings = task.nas_settings.copy() if task else nas.load_settings(secret=True)
        destination = task.dest if task else (config._load_prefs().get('download_dir') or os.environ.get('DOWNLOAD_DIR') or os.path.abspath('download'))
        if not task and settings.get('enabled'):
            if settings.get('mode') == 'smb':
                destination = nas.smb_destination()
            elif settings.get('mode') == 'direct':
                destination = nas.direct_destination(settings)
        self._restore_task_password(settings)
        with ExitStack() as storage:
            if task and task.staging_dir:
                probe_destination(task.staging_dir)
            if settings.get('enabled') and settings.get('mode') == 'direct':
                nas.direct_destination(settings)
            if settings.get('enabled') and settings.get('mode') == 'smb':
                storage.enter_context(nas.open_smb_storage(settings, destination))
            probe_destination(destination)
            if settings.get('enabled') and settings.get('mode') == 'upload':
                remote = nas.smb_destination()
                storage.enter_context(nas.open_smb_storage(settings, remote))
                probe_destination(remote)
        return {'success': True, 'message': '實際目的地建立、寫入、重新命名、讀回及刪除測試成功'}

    def _duplicate_reason(self, task):
        key = video_key(task.url, task.name)
        if task.folder_policy:
            for other in self._tasks.values():
                if other is task or other.status in ('completed', 'failed', 'cancelled', 'skipped'):
                    continue
                if video_key(other.url, other.name) == key:
                    return '相同影片仍有未完成任務，請先完成或取消該任務'
            return ''
        for other in self._tasks.values():
            if (other is not task and not other.force_merged_file and other.status not in ("failed", "cancelled", "skipped")
                    and video_key(other.url, other.name) == key):
                return "相同番號或網址已在佇列或已完成，已略過"
        entry = get_history_manager().find_downloaded({'url': task.url, 'title': task.name}, similarity_threshold=1.0)
        if entry and video_key(entry['url'], entry.get('title', '')) == key:
            return "相同番號或網址已有下載紀錄，已略過"
        return ""

    def cancel_tasks(self, task_ids, *, remove_records=False):
        if (not isinstance(task_ids, list) or not task_ids
                or any(not isinstance(tid, str) or not tid for tid in task_ids)):
            raise ValueError('請提供非空的 task_ids 文字清單')
        accepted, skipped, errors, unverified = [], [], [], []
        with self._lock:
            for tid in dict.fromkeys(task_ids):
                task = self._tasks.get(tid)
                if task and remove_records:
                    task.remove_after_cancel = True
                if task and task.cleanup_unverified and task.status not in ('completed', 'skipped'):
                    unverified.append(tid)
                if not task or task.status in ('completed', 'skipped', 'cancelled'):
                    skipped.append(tid)
                    continue
                # 先停止整批派送，避免清理前面的任務時後面的任務開始下載。
                task.cancelled_event.set()
                if task.job is not None:
                    task.job._cancel_job = True
                task.status = 'cancelling'
                if tid in self._queue:
                    self._queue.remove(tid)
                accepted.append(tid)
            self._save_tasks()
        accepted_ids = set(accepted)
        for tid in accepted + skipped:
            try:
                if tid in accepted_ids:
                    self.cancel_task(tid, defer_save=True)
                task = self.get_task(tid)
                if task:
                    self._remove_requested_record(task, defer_save=True)
            except Exception as exc:
                errors.append({'task_id': tid, 'error': str(exc)})
        self._save_tasks()
        result = {'accepted': accepted, 'skipped': skipped, 'errors': errors}
        if remove_records:
            result['unverified'] = unverified
        return result

    def cancel_task(self, task_id: str, *, defer_save=False) -> bool:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task or task.status in ("completed", "skipped", "cancelled"):
                return False
            task.cancelled_event.set()
            task._force_merge_requested = False
            task.status = "cancelling"
            task.updated_at = datetime.now(timezone.utc).isoformat()
            if task_id in self._queue:
                self._queue.remove(task_id)
            active = task_id in self._active
            job = task.job
        if job is not None:
            job._cancel_job = True
            job.cancel_download(cleanup=False)
        if not active:
            try:
                with ExitStack() as storage:
                    if not task.cleanup_unverified and (task.files or task.remote_files):
                        self._restore_task_password(task.nas_settings)
                    if task.files and task.nas_settings.get("mode") == "smb":
                        storage.enter_context(nas.open_smb_storage(task.nas_settings, task.dest))
                        task.files.filesystem = storage_fs(task.staging_dir or task.dest)
                    self._cleanup_cancelled(task)
            except (OSError, nas.NasError) as exc:
                task.error = f"取消後檔案清除失敗：{exc}"
                task.status = "failed"
        if not defer_save:
            self._save_tasks()
        return True

    def _cleanup_cancelled(self, task):
        try:
            if task.cleanup_unverified:
                task.error = "缺少檔案歸屬紀錄，相關檔案已保留；請手動檢查下載目錄"
                task.status = "cancelled"
                task.updated_at = datetime.now(timezone.utc).isoformat()
                return
            self._discard_transferred_staging(task)
            if task.remote_files:
                nas.cleanup_upload(task.nas_settings, task.remote_files)
            if task.files:
                task.files.filesystem = storage_fs(task.staging_dir or task.dest)
                task.files.cleanup(cancelled=True)
            task.error = None
            task.status = "cancelled"
            task.updated_at = datetime.now(timezone.utc).isoformat()
        except (OSError, ValueError, nas.NasError) as exc:
            task.error = f"取消後檔案清除失敗：{exc}"
            task.status = "failed"

    def cancel_all(self) -> None:
        with self._lock:
            ids = list(self._tasks.keys())
        for tid in ids:
            self.cancel_task(tid)

    def _dispatch_loop(self) -> None:
        while self._running:
            try:
                self._save_tasks()
            except OSError:
                logging.exception("無法儲存下載工作紀錄")
            task_to_run = None
            with self._lock:
                self._queue.sort(key=lambda tid: not (self._tasks.get(tid) and self._staging_complete(self._tasks[tid])))
                for _ in range(len(self._queue)):
                    if len(self._active) >= self.max_concurrent:
                        for tid in self._queue:
                            task = self._tasks.get(tid)
                            if task and task.status == "pending" and task.phase in (_STAGING_WAIT, _SLOT_WAIT):
                                if self._staging_admit(task, probe=True):
                                    task.error = None
                                    if task.phase != _SLOT_WAIT:
                                        task.set_phase(_SLOT_WAIT)
                                elif task.phase == _SLOT_WAIT:
                                    task.set_phase(_STAGING_WAIT)
                        break
                    tid = self._queue.pop(0)
                    task = self._tasks.get(tid)
                    if task and not task.cancelled_event.is_set():
                        if not self._staging_admit(task):
                            if task.status != 'failed':
                                self._queue.append(tid)
                            continue
                        if task.phase in (_STAGING_WAIT, _SLOT_WAIT):
                            task.set_phase("等待下載")
                        self._active[tid] = task
                        task_to_run = task
                        break

            if task_to_run:
                t = threading.Thread(
                    target=self._run_task_with_retries,
                    args=(task_to_run,),
                    daemon=True,
                    name=f"worker-{task_to_run.task_id}",
                )
                task_to_run.thread = t
                t.start()
            else:
                time.sleep(0.5)

    def _wait_for_download_retry(self, task, seconds):
        deadline = time.monotonic() + seconds
        while not task.cancelled_event.is_set() and not task.paused_event.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            task.cancelled_event.wait(min(remaining, 0.2))
        return True

    def _run_task_with_retries(self, task: DownloadTask) -> None:
        with self._lock:
            self._active[task.task_id] = task
            force_merge = task._force_merge_requested and not task.paused_event.is_set()
        try:
            if force_merge:
                self._run_force_merge(task)
                return
            if task._transfer_needed is not None:
                (needed, can_wait), task._transfer_needed = task._transfer_needed, None
                task._retry_blocked = task._capacity_wait = False
                if not self._try_transfer_staging(task, needed):
                    if not getattr(task, '_retry_blocked', False):
                        task.error = '最終儲存位置空間不足；原暫存檔已保留'
                        if can_wait:
                            task._transfer_check_at = time.monotonic() + 10
                            task._capacity_wait = True
                            task.set_phase(_STAGING_WAIT)
                        self._finish_task(task, 'pending' if can_wait else 'failed')
                    return
            for attempt in range(_DOWNLOAD_RETRY_LIMIT + 1):
                task._retry_attempt = attempt
                task._attempt_failed = False
                task._publication_retries_exhausted = False
                task._retry_blocked = False
                task._capacity_wait = False
                self._run_task(task, retain_active=True)
                if task._transfer_needed is not None:
                    (needed, can_wait), task._transfer_needed = task._transfer_needed, None
                    if not task.cancelled_event.is_set() and not task.paused_event.is_set():
                        if self._try_transfer_staging(task, needed):
                            task._attempt_failed = task._retry_blocked = task._capacity_wait = False
                            self._run_task(task, retain_active=True)
                        elif not can_wait and task.status == 'preparing':
                            self._finish_task(task, 'failed')
                if (not task._attempt_failed or task.subtitles_only or task._publication_retries_exhausted
                        or task._retry_blocked or attempt == _DOWNLOAD_RETRY_LIMIT):
                    break
                with self._lock:
                    if task.cancelled_event.is_set() or task.paused_event.is_set():
                        break
                    task.job = None
                    task.status = 'preparing'
                    detail = f'；{task.phase}' if task.phase.startswith('下載片段失敗，') else ''
                    task.set_phase(f'下載失敗，等待重試 {attempt + 1}/{_DOWNLOAD_RETRY_LIMIT}{detail}')
                    if detail:
                        task.error = None
                    self._save_tasks()
                if self._wait_for_download_retry(task, _DOWNLOAD_RETRY_DELAY):
                    break
                task.error = None
        finally:
            task._retry_attempt = None
            with self._lock:
                self._active.pop(task.task_id, None)
                if (getattr(task, '_capacity_wait', False) and task.status == 'pending'
                        and not task.cancelled_event.is_set() and not task.paused_event.is_set()):
                    task.status = 'pending'
                    task.set_phase(_STAGING_WAIT)
                    if task.task_id not in self._queue:
                        self._queue.append(task.task_id)
                if (task.paused_event.is_set() and not task.cancelled_event.is_set()
                        and not task.force_merged_file):
                    task.status = 'paused'
                    task.error = None
                if not force_merge and task._force_merge_requested:
                    if self._running and not task.cancelled_event.is_set() and not getattr(task, '_retry_blocked', False):
                        self._queue_force_merge(task)
                    else:
                        task._force_merge_requested = False
            if task.cancelled_event.is_set() and task.status not in ('cancelled', 'failed'):
                self.cancel_task(task.task_id)
            self._remove_requested_record(task)
            self._save_tasks()

    def _try_transfer_staging(self, task, needed):
        try:
            return self._transfer_staging(task, needed)
        except (OSError, ValueError, nas.NasError) as exc:
            task.error = f'轉移暫存檔失敗：{safe_media_message(exc)}'
            task._retry_blocked = True
            task._capacity_wait = False
            self._finish_task(task, 'failed')
            return False

    def _run_force_merge(self, task):
        def commit(publish_file, source, target):
            # Serialize the final publish with cancellation and the shutdown snapshot.
            with self._lock:
                if task.cancelled_event.is_set() or task.paused_event.is_set():
                    return False
                publish_file(source, target)
                task.force_merged_file = os.path.basename(target)
                task.progress = 100
                task.status = 'completed'
                task.set_phase(f'已儲存強制合併影片：{task.force_merged_file}')
                try:
                    self._save_tasks()
                except FileExistsError as exc:
                    raise OSError('強制合併成果已儲存，任務狀態寫入失敗') from exc
                return True

        try:
            with ExitStack() as storage:
                self._discard_transferred_staging(task)
                self._restore_task_password(task.nas_settings)
                destination = task.dest
                if task.nas_settings.get('enabled'):
                    mode = task.nas_settings.get('mode')
                    if mode in ('smb', 'upload'):
                        destination = task.dest if mode == 'smb' else nas.smb_destination()
                        storage.enter_context(nas.open_smb_storage(task.nas_settings, destination))
                        if mode == 'smb':
                            task.files.filesystem = storage_fs(task.files.workdir)
                    elif mode == 'direct':
                        nas.direct_destination(task.nas_settings)
                if task.staging_dir:
                    with _StagingGuard(task.files.workdir).write(0, keep_segments=True):
                        pass
                task.files.export_partial(
                    destination, task.name, task.cancelled_event, task.paused_event, task.set_phase, commit)
            if task.force_merged_file:
                return
            if task.paused_event.is_set() or task.cancelled_event.is_set():
                task.set_phase('強制合併已停止，下載片段已保留')
            else:
                task.set_phase('找不到已下載的影片片段，請先續傳')
            self._finish_task(task, 'paused')
        except Exception as exc:
            task.error = safe_media_message(exc)
            if task.force_merged_file:
                task.set_phase(f'已儲存強制合併影片：{task.force_merged_file}，收尾時發生錯誤')
            else:
                task.set_phase('強制合併失敗')
                self._finish_task(task, 'failed')
        finally:
            with self._lock:
                task._force_merge_requested = False
                if task.cancelled_event.is_set() and not task.force_merged_file:
                    task.status = 'cancelling'

    def _retry_publication(self, task, action):
        for attempt in range(_DOWNLOAD_RETRY_LIMIT + 1):
            try:
                return action()
            except Exception:
                if (attempt == _DOWNLOAD_RETRY_LIMIT or task.cancelled_event.is_set()
                        or task.paused_event.is_set()):
                    task._publication_retries_exhausted = True
                    raise
                task.set_phase(f'儲存失敗，等待重試 {attempt + 1}/{_DOWNLOAD_RETRY_LIMIT}')
                if self._wait_for_download_retry(task, _DOWNLOAD_RETRY_DELAY):
                    task._publication_retries_exhausted = True
                    raise

    @media_use
    def _run_task(self, task: DownloadTask, *, retain_active=False) -> None:
        with self._lock:
            self._active[task.task_id] = task
        task.status = 'pausing' if task.paused_event.is_set() else "preparing"
        task.updated_at = datetime.now(timezone.utc).isoformat()

        if task.cancelled_event.is_set():
            if retain_active:
                return
            self._cleanup_cancelled(task)
            with self._lock:
                self._active.pop(task.task_id, None)
            self._remove_requested_record(task)
            self._save_tasks()
            return
        if task.paused_event.is_set():
            with self._lock:
                if not retain_active:
                    self._active.pop(task.task_id, None)
                task.status = 'paused'
            self._save_tasks()
            return

        task.set_phase('連線下載目的地')
        storage = ExitStack()
        direct_smb = task.nas_settings.get("enabled") and task.nas_settings.get("mode") == "smb"
        try:
            if task._transferred_staging:
                task._retry_blocked = True
                self._discard_transferred_staging(task)
                self._save_tasks()
                task._retry_blocked = False
            self._restore_task_password(task.nas_settings)
            if direct_smb:
                storage.enter_context(nas.open_smb_storage(task.nas_settings, task.dest))
            if task.nas_settings.get("enabled") and task.nas_settings.get("mode") == "direct":
                nas.direct_destination(task.nas_settings)

            if task.subtitles_only:
                task.status = 'subtitles'
                self._run_subtitles(task, None)
                if not task.error and task.nas_settings.get('enabled') and task.nas_settings.get('mode') == 'upload':
                    task.status = 'uploading'
                    nas.upload_video(task.nas_settings, os.path.join(task.dest, task.name + '.mp4'),
                                     task.cancelled_event, task.remote_files, subtitles_only=True)
                task.progress = 100.0
                self._finish_task(task, 'completed')
                return

            task.set_phase('測試實際下載目的地')
            probe_destination(task.dest)
            if task.staging_dir:
                with _staging_setup(task.staging_dir):
                    probe_destination(task.staging_dir)

            if task.folder_policy != "overwrite" and not (task.files and task.files.published) and existing_video(task.dest, task.url):
                task.error = "儲存目錄已有相同番號的影片，已略過"
                self._finish_task(task, "skipped")
                return

            # Temporarily configure resolution if set
            if task.resolution:
                try:
                    from uav_downloader.sites import base as M3U8Crawler
                    M3U8Crawler.set_resolution_pref(task.resolution)
                except Exception:
                    pass

            workspace = task.staging_dir or task.dest
            filesystem = storage_fs(workspace)
            if not task.files and task.cleanup_unverified:
                candidates = [name for name in filesystem.listdir(workspace)
                              if name.startswith(f'.uav-{task.task_id}-')
                              and filesystem.isdir(os.path.join(workspace, name))
                              and not filesystem.islink(os.path.join(workspace, name))]
                if len(candidates) > 1:
                    raise ValueError('此任務有多份暫存目錄，請先檢查下載目的地')
                if candidates:
                    task.files = DownloadFiles.restore(task.dest, task.task_id, {'workdir': os.path.join(workspace, candidates[0])}, task.staging_dir)
                    task.cleanup_unverified = False
            if task.files:
                task.files.filesystem = filesystem
                if filesystem.islink(task.files.workdir):
                    raise ValueError('任務暫存目錄不可使用符號連結')
            if not task.files or not task.files.filesystem.isdir(task.files.workdir):
                with _staging_setup(task.staging_dir):
                    task.files = DownloadFiles(task.dest, task.task_id, task.staging_dir)
                task.cleanup_unverified = False
                task.progress = 0
                task.downloaded_segments = 0
                task.total_segments = 0
            self._save_tasks()
            task.set_phase('讀取影片資訊與下載來源')
            job = M3U8Sites.CreateSite(
                task.url,
                savepath=task.files.workdir,
                max_workers=task.max_workers,
            )
            task.job = job
            if job is not None:
                job.download_cover = task.download_cover

            if task.cancelled_event.is_set() or task.paused_event.is_set():
                if job:
                    job._cancel_job = True
                self._finish_task(task, "cancelled")
                return

            if not job:
                task.error = "不支援的網址格式"
                self._finish_task(task, "failed")
                return

            if not job.is_url_vaildate():
                err = getattr(job, "_last_error", None)
                if isinstance(err, MirrorsBlockedError):
                    task.error = "Cloudflare 阻擋或鏡像無法存取"
                else:
                    task.error = str(err) if err else "影片解析失敗（可能已刪除或版面改版）"
                self._finish_task(task, "failed")
                return

            with self._lock:
                task.name = job.target_name() or "video"
                reason = self._duplicate_reason(task)
            if reason or (task.folder_policy != "overwrite" and not task.files.published and existing_video(task.dest, task.url, task.name)):
                task.error = reason or "儲存目錄已有相同番號的影片，已略過"
                self._finish_task(task, "skipped")
                return
            if task.nas_settings.get("enabled") and task.nas_settings.get("mode", "upload") == "upload":
                remote = nas.smb_destination()
                with nas.open_smb_storage(task.nas_settings, remote):
                    if task.folder_policy != "overwrite" and existing_video(remote, task.url, task.name):
                        task.error = "NAS 已有相同番號的影片，已略過"
                        self._finish_task(task, "skipped")
                        return
            if task.nas_settings.get("enabled") and task.nas_settings.get("mode") in ("direct", "smb"):
                if os.path.normcase(os.path.abspath(job.dest_folder())) != os.path.normcase(task.files.workdir):
                    raise nas.NasError("下載器未使用指定的 NAS 目錄，已停止下載")
                storage.enter_context(nas.reserve_direct_target(task.nas_settings, f"{task.name}.mp4", owned_paths=task.files.published if task.staging_dir else (), overwrite=task.folder_policy == "overwrite"))
            with self._lock:
                if task.paused_event.is_set() or task.cancelled_event.is_set():
                    self._finish_task(task, 'cancelled')
                    return
                task.status = "downloading"
            task.updated_at = datetime.now(timezone.utc).isoformat()

            def progress_cb(downloaded: int, total: int, speed: float) -> None:
                if task.cancelled_event.is_set() or task.paused_event.is_set():
                    return
                task.downloaded_segments = downloaded
                task.progress_unit = getattr(job, '_progress_unit', 'segments')
                if not task.phase.startswith('下載片段重試 '):
                    task.set_phase('下載影片片段', downloaded, total)
                task.total_segments = total
                task.speed_bps = speed
                if total > 0:
                    task.progress = min(100.0, (downloaded / total) * 100.0)
                task.updated_at = datetime.now(timezone.utc).isoformat()

            job._progress_callback = progress_cb
            job._stage_callback = task.set_phase
            job._resume_direct_partial = bool(task.staging_dir or task.staging_fallback)
            if task.staging_dir:
                job._staging_guard = _StagingGuard(task.files.workdir)

            ok = job.start_download()

            if task.cancelled_event.is_set() or task.paused_event.is_set() or getattr(job, "_cancel_job", False):
                self._finish_task(task, "cancelled")
                return

            if ok is False:
                task.error = "下載過程中發生錯誤"
                self._finish_task(task, "failed")
                return

            with self._lock:
                if task.paused_event.is_set() or task.cancelled_event.is_set():
                    self._finish_task(task, 'cancelled')
                    return
                task.status = 'publishing'

            # Check for AI subtitles if enabled (default false)
            if task.enable_subtitles and task.subtitle_mode != "none" and not task.subtitle_request:
                task.status = "subtitles"
                task.set_phase('處理影片字幕')
                task.updated_at = datetime.now(timezone.utc).isoformat()
                self._run_subtitles(task, job)

            if task.cancelled_event.is_set():
                self._finish_task(task, "cancelled")
                return
            video_file = os.path.join(task.files.workdir, f"{task.name}.mp4")
            if not storage_fs(video_file).isfile(video_file):
                raise OSError("下載器未產生完成的影片，已保留暫存檔")
            task.set_phase('移動完成檔案至存放位置' if task.staging_dir else '發布完成檔案至下載目的地')
            self._retry_publication(task, lambda: task.files.publish(
                task.cancelled_event, overwrite=task.folder_policy == "overwrite"))
            if task.cancelled_event.is_set():
                self._finish_task(task, "cancelled")
                return
            if task.nas_settings.get("enabled") and task.nas_settings.get("mode", "upload") == "upload":
                task.status = "uploading"
                task.set_phase('傳送影片至 NAS')
                task.updated_at = datetime.now(timezone.utc).isoformat()
                self._retry_publication(task, lambda: nas.upload_video(
                    task.nas_settings, os.path.join(task.dest, f"{task.name}.mp4"),
                    task.cancelled_event, task.remote_files))
                if task.cancelled_event.is_set():
                    self._finish_task(task, "cancelled")
                    return

            task.progress = 100.0
            self._finish_task(task, "completed")
            if task.status != "completed":
                return

            self._submit_subtitle_request(task)

            if self.duplicate_index:
                try:
                    settings = task.nas_settings
                    remote = settings.get('enabled') and settings.get('mode') in ('smb', 'upload')
                    if remote:
                        relative = settings.get('_subtitle_relative_path', '')
                        base_settings = dict(settings)
                        base_settings['directory'] = settings.get('_subtitle_base_directory', settings.get('directory', ''))
                        location = nas.public_destination(base_settings)
                        if direct_smb:
                            self.duplicate_index.record(os.path.join(task.dest, task.name + '.mp4'), task.dest,
                                                        task.url, location=location, relative_prefix=relative,
                                                        resolution=task.resolution, task_id=task.task_id)
                        else:
                            remote_root = nas.smb_destination()
                            with nas.open_smb_storage(settings, remote_root, create_directory=False):
                                self.duplicate_index.record(os.path.join(remote_root, task.name + '.mp4'), remote_root,
                                                            task.url, location=location, relative_prefix=relative, resolution=task.resolution)
                    else:
                        current = nas.load_settings()
                        root = (nas.direct_destination(current) if current.get('enabled') and current.get('mode') == 'direct'
                                else os.path.abspath(config._load_prefs().get('download_dir') or os.environ.get('DOWNLOAD_DIR') or 'download'))
                        path = os.path.join(task.dest, task.name + '.mp4')
                        if os.path.commonpath((os.path.abspath(root), os.path.abspath(path))) != os.path.abspath(root):
                            root = task.dest
                        self.duplicate_index.record(path, root, task.url, resolution=task.resolution)
                except Exception:
                    logging.exception('無法登記已完成影片；可稍後重新掃描')

            # Record to history manager
            try:
                history = get_history_manager()
                video_file = os.path.join(task.dest, f"{task.name}.mp4")
                destination = task.dest
                file_path = video_file if storage_fs(video_file).exists(video_file) else ""
                if direct_smb:
                    destination = nas.public_destination(task.nas_settings)
                    if file_path:
                        file_path = nas.public_destination(task.nas_settings, task.name + '.mp4')
                history.record_download(
                    url=task.url,
                    title=task.name,
                    dest_dir=destination,
                    file_path=file_path,
                    site=site_from_url(task.url),
                )
            except Exception:
                pass

        except StorageWriteError as exc:
            path = Path(os.path.abspath(exc.path))
            if (exc.errno == errno.ENOSPC and task.staging_dir
                    and (path == Path(task.staging_dir) != Path(task.dest)
                         or task.files and path.is_relative_to(task.files.workdir))):
                task.error = f"本機暫存空間不足；已保留片段（{exc.cause.strerror}）"
                task._retry_blocked = True
                if retain_active and self._can_transfer_staging(task):
                    task._transfer_needed = (
                        (exc.needed, not exc.intrinsic) if isinstance(exc, _StagingCapacityError) else (0, False))
                if isinstance(exc, _StagingCapacityError) and not exc.intrinsic:
                    task._staging_needed = exc.needed
                    task._capacity_wait = True
                    task.error += '；空間足夠時會自動繼續'
                else:
                    task.error += '；請釋放空間或更換磁碟後重試'
            else:
                task.error = f"儲存寫入錯誤: {exc}"
            if getattr(task, '_capacity_wait', False):
                with self._lock:
                    task.set_phase(_STAGING_WAIT)
                    self._finish_task(task, 'pending')
            elif task._transfer_needed is not None:
                self._finish_task(task, 'preparing')
            else:
                self._finish_task(task, 'failed')
        except MirrorsBlockedError:
            task.error = "Cloudflare 阻擋"
            self._finish_task(task, "failed")
        except Exception as exc:
            if task.cancelled_event.is_set():
                self._finish_task(task, "cancelled")
            else:
                task.error = str(exc)
                if isinstance(exc, DownloadIncompleteError) and task.phase.startswith('下載片段失敗，'):
                    task.error = task.phase
                if isinstance(exc, MediaRemuxError):
                    logging.error('Download task %s failed during %s: %s',
                                  task.task_id, safe_media_message(task.phase)[:256], task.error)
                self._finish_task(task, "failed")

        finally:
            if task.cancelled_event.is_set():
                self._cleanup_cancelled(task)
            elif task.status in ("completed", "skipped") and task.files:
                try:
                    task.files.cleanup()
                except OSError as exc:
                    task.error = f"影片已完成，但暫存檔清除失敗：{exc}"
            try:
                storage.close()
            except OSError as exc:
                warning = f"NAS 連線或下載鎖釋放失敗：{exc}；請確認連線後重試"
                if getattr(task, '_capacity_wait', False) and task.error:
                    task.error = task.error.replace('；空間足夠時會自動繼續', '')
                task.error = f"{task.error}；{warning}" if task.error else warning
                task._retry_blocked = True
                if (task.cancelled_event.is_set() or getattr(task, '_attempt_failed', False)
                        or task._transfer_needed is not None
                        or getattr(task, '_capacity_wait', False)):
                    task.status = "failed"
                task._capacity_wait = False
                task._transfer_needed = None
                if task.paused_event.is_set():
                    task.paused_event.clear()
                    task.status = 'failed'
            with self._lock:
                if not retain_active:
                    self._active.pop(task.task_id, None)
                task.speed_bps = 0
                if task.paused_event.is_set() and not task.cancelled_event.is_set():
                    task.status = 'paused'
                    task.error = None
                    task.updated_at = datetime.now(timezone.utc).isoformat()
            if not retain_active:
                self._remove_requested_record(task)
            self._save_tasks()

    def _run_subtitles(self, task: DownloadTask, job: Any) -> None:
        try:
            from uav_downloader.subtitles.engine import generate_subtitles
            from uav_downloader.subtitles.asr import load_settings
            target_file = os.path.join((job.dest_folder() if job else None) or task.dest, f"{task.name}.mp4")
            if not storage_fs(target_file).isfile(target_file):
                raise FileNotFoundError('找不到已完成的影片，無法重試字幕')
            generate_subtitles(
                target_file,
                mode=task.subtitle_mode,
                cancel_check=task.cancelled_event.is_set,
                asr_settings=load_settings(secret=True),
                progress_callback=lambda stage, percent: task.set_phase({
                    'audio': '擷取字幕音訊', 'transcribe_ja': '辨識日文字幕',
                    'asr_tail_retry': '重新辨識字幕異常區段', 'asr_cached': '讀取已完成辨識片段',
                    'translate_en': '翻譯英文字幕', 'translate_zh': '翻譯繁體中文字幕',
                    'translation_model': '準備本機翻譯模型',
                }.get(stage, '處理影片字幕'), percent or 0, 100 if percent is not None else 0),
            )
        except Exception as exc:
            # Subtitle error does not fail the whole download if MP4 succeeded
            task.error = f"影片已完成，但字幕生成失敗: {exc}"

    def _submit_subtitle_request(self, task: DownloadTask) -> None:
        request = task.subtitle_request
        if not request:
            return
        try:
            from uav_downloader.subtitles.profiles import ProfileSnapshot
            if self._subtitle_task_manager is None:
                raise RuntimeError('字幕工作佇列尚未接入')
            snapshots = {
                key: ProfileSnapshot(value['profile_json'], value.get('credential_ref'), value['snapshot_id'],
                                     value.get('reasoning_verification_json'))
                for key, value in request['profile_snapshots'].items()
            }
            video_path = os.path.join(task.dest, f'{task.name}.mp4')
            from uav_downloader.daemon.subtitle_files import SubtitleFileManager
            manager = getattr(self, '_subtitle_file_manager', None)
            if manager is None:
                manager = self._subtitle_file_manager = SubtitleFileManager()
            settings = task.nas_settings or {}
            if settings.get('enabled') and settings.get('mode') == 'smb':
                current = self._subtitle_nas_settings(settings, manager)
                source = manager.register_smb(video_path, storage_root=task.dest,
                                              nas_settings=current, output_mode='smb',
                                              batch_relative_path=settings.get('_subtitle_relative_path', ''))
            elif settings.get('enabled') and settings.get('mode') == 'upload':
                current = self._subtitle_nas_settings(settings, manager)
                upload_settings = dict(current, directory=settings.get('directory', ''))
                root = nas.smb_destination()
                with nas.open_smb_storage(upload_settings, root):
                    remote_video = os.path.join(root, os.path.basename(video_path))
                    source = manager.register_upload(
                        video_path, allowed_roots=[task.dest], nas_settings=current,
                        remote_root=root, remote_video_path=remote_video,
                        batch_relative_path=settings.get('_subtitle_relative_path', ''))
            else:
                roots = [task.dest]
                if task.staging_dir:
                    roots.append(task.staging_dir)
                source = manager.register(video_path, allowed_roots=roots,
                                          output_mode='local')
            self._subtitle_task_manager.submit(
                source.video_id, request.get('selected_stages'), snapshots,
                request.get('target_languages', []), video_path=video_path,
                input_result_id=request.get('input_result_id'),
                allow_reasoning=request.get('allow_reasoning', False),
                output_languages=request.get('output_languages', []))
        except Exception:
            logging.exception('影片已下載完成，但無法提交字幕工作')
            task.error = '影片完成，字幕未能加入佇列'
            try:
                self._save_tasks()
            except Exception:
                logging.exception('影片已完成，但字幕佇列警告無法保存')

    @staticmethod
    def _subtitle_nas_settings(settings, manager):
        """Revalidate base NAS identity while retaining the exact batch folder."""
        current = nas.load_settings(secret=True)
        if settings.get('_staging_upload'):
            settings = dict(settings, mode='upload')
        relative = settings.get('_subtitle_relative_path')
        if relative is None:
            if manager._nas_identity(current) != manager._nas_identity(settings):
                raise ValueError('NAS 設定已變更，無法註冊字幕影片來源')
            return current

        base_directory = settings.get('_subtitle_base_directory')
        if not isinstance(base_directory, str) or not isinstance(relative, str):
            raise ValueError('NAS 批次儲存位置無效，無法註冊字幕影片來源')
        normalized_base = base_directory.replace('\\', '/').strip('/')
        normalized_relative = relative.replace('\\', '/').strip('/')
        components = normalized_base.split('/') if normalized_base else []
        suffix = normalized_relative.split('/') if normalized_relative else []
        if (not suffix or any(part in ('', '.', '..') for part in components + suffix)
                or any(ord(char) < 32 for char in normalized_relative)):
            raise ValueError('NAS 批次儲存位置無效，無法註冊字幕影片來源')
        expected_directory = '/'.join(components + suffix)
        if settings.get('directory', '').replace('\\', '/').strip('/') != expected_directory:
            raise ValueError('NAS 批次儲存位置已變更，無法註冊字幕影片來源')
        current_base = current.get('directory', '')
        if not isinstance(current_base, str) or current_base.replace('\\', '/').strip('/') != normalized_base:
            raise ValueError('NAS 設定已變更，無法註冊字幕影片來源')
        base_settings = dict(settings, directory=current_base)
        if manager._nas_identity(current) != manager._nas_identity(base_settings):
            raise ValueError('NAS 設定已變更，無法註冊字幕影片來源')
        return current

    def _finish_task(self, task: DownloadTask, status: str) -> None:
        with self._lock:
            if status == 'failed' and getattr(task, '_retry_attempt', None) is not None:
                task._attempt_failed = True
                if (task._retry_attempt < _DOWNLOAD_RETRY_LIMIT and not task.subtitles_only
                        and not task._publication_retries_exhausted
                        and not getattr(task, '_retry_blocked', False)):
                    status = 'preparing'
            task.status = ('cancelling' if task.cancelled_event.is_set() else
                           'pausing' if task.paused_event.is_set() else status)
            if task.status == 'completed':
                task.set_phase('影片已儲存完成')
            task.updated_at = datetime.now(timezone.utc).isoformat()
        self._save_tasks()
