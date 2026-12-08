"""Trusted video sources and atomic SRT publication for subtitle tasks."""
from __future__ import annotations

from contextlib import contextmanager, suppress
from dataclasses import dataclass
import hashlib
from html import escape
import json
import ntpath
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import time

from uav_downloader.core import config
from uav_downloader.core.storage import SMB_PATH_ROOT, storage_fs, storage_open
from uav_downloader.core.video_identity import video_code
from uav_downloader.daemon import nas
from uav_downloader.subtitles import asr, engine

_LANGUAGES = ('ja', 'en', 'zh-TW')
_VIDEO_EXTENSIONS = {'.mp4', '.mkv', '.avi', '.mov', '.webm', '.m4v', '.ts'}
_NAS_IDENTITY_FIELDS = ('mode', 'host', 'share', 'directory', 'username', 'direct_path')


def subtitle_cue_text(text):
    return '\n'.join(line for line in text.splitlines() if line.strip()).strip()


def srt_to_vtt(text):
    timestamps = r'(\d{2,}:[0-5]\d:[0-5]\d[,\.]\d{3})'
    blocks = ['WEBVTT']
    normalized = text.lstrip('\ufeff').replace('\r\n', '\n').replace('\r', '\n').strip()
    if not normalized:
        return 'WEBVTT\n\n'
    # Old model output can contain paragraph breaks or empty cues.
    cues = re.split(r'(?<=\n)[ \t]*\n(?=[ \t]*[0-9]+[ \t]*\n[^\n]*-->)', normalized)
    for cue in cues:
        index, _, tail = cue.partition('\n')
        cue_timing, _, text = tail.partition('\n')
        timing = re.fullmatch(
            timestamps + r'\s+-->\s+' + timestamps + r'(?:\s+[^\n]*)?', cue_timing.strip())
        if not index.strip().isdigit() or not timing:
            raise ValueError('字幕時間碼格式無效')
        start, end = (part.replace(',', '.') for part in timing.groups())
        text = subtitle_cue_text(text)
        if text:
            blocks.append(f'{start} --> {end}\n{escape(text, quote=False)}')
    return '\n\n'.join(blocks) + '\n\n'


@contextmanager
def open_preview_file(path, mode='rb'):
    filesystem = storage_fs(path)
    if filesystem.remote or os.open not in os.supports_dir_fd:
        with storage_open(path, mode) as stream:
            yield stream
        return
    anchor, *parts = Path(path).parts
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(anchor, directory_flags)
    try:
        for part in parts[:-1]:
            child = os.open(part, directory_flags, dir_fd=directory)
            os.close(directory)
            directory = child
        descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                             dir_fd=directory)
    finally:
        os.close(directory)
    with os.fdopen(descriptor, mode) as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError('預覽檔案不是一般檔案')
        yield stream


def read_video_subtitle(path, language):
    track = engine.subtitle_paths(path).get(language)
    filesystem = storage_fs(path)
    if track is None or filesystem.islink(track) or not filesystem.isfile(track):
        raise FileNotFoundError('找不到可預覽的字幕')
    return engine._read_srt_text(track, open_file=open_preview_file)


@dataclass(frozen=True)
class VideoSource:
    video_id: str
    video_path: str
    identity: str
    kind: str
    output_mode: str
    publish_path: str | None = None
    publish_identity: str | None = None
    publish_root: str | None = None


class SubtitleFileManager:
    """Resolve server-owned video ids and publish one selected SRT at a time."""

    def __init__(self, state_path=None):
        self.state_path = Path(state_path) if state_path else asr._folder() / 'subtitle_video_sources.json'
        self._lock = threading.RLock()
        self._sources = {}
        self.list_errors = []
        self.list_partial = False
        self._listed = {}
        self._indexed = {}
        if self.state_path.exists():
            data = json.loads(self.state_path.read_text(encoding='utf-8'))
            if not isinstance(data, dict) or data.get('schema') != 1 or not isinstance(data.get('sources'), dict):
                raise ValueError('字幕影片來源資料格式錯誤')
            self._sources = data['sources']

    def _save_locked(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix=self.state_path.name + '.', suffix='.tmp', dir=self.state_path.parent)
        try:
            with os.fdopen(descriptor, 'w', encoding='utf-8', newline='\n') as target:
                json.dump({'schema': 1, 'sources': self._sources}, target,
                          ensure_ascii=False, sort_keys=True, separators=(',', ':'))
                target.flush()
                os.fsync(target.fileno())
            os.replace(temporary, self.state_path)
            temporary = ''
        finally:
            if temporary:
                os.unlink(temporary)

    def publication_lock_key(self, video_id):
        """Share one lock for the subtitle stem and its provenance file."""
        with self._lock:
            descriptor = self._sources.get(video_id)
            if not isinstance(descriptor, dict):
                return video_id
            relative = (descriptor.get('relative_path') if descriptor.get('kind') == 'smb'
                        else descriptor.get('remote_relative_path')
                        if descriptor.get('output_mode') == 'upload' else None)
            nas_identity = descriptor.get('nas_identity')
            if relative and isinstance(nas_identity, list) and len(nas_identity) == len(_NAS_IDENTITY_FIELDS):
                _, host, share, directory, *_ = nas_identity
                stem = ntpath.normpath(ntpath.join(directory, os.path.splitext(relative)[0]))
                return ('nas-publication', host.casefold(), share.casefold(), stem)
            if descriptor.get('kind') == 'local' and isinstance(descriptor.get('path'), str):
                path = os.path.normcase(os.path.abspath(descriptor['path']))
                return ('local-publication', os.path.splitext(path)[0])
            return video_id

    @staticmethod
    def _media_identity(path, *, handle=None):
        try:
            return engine._media_identity(path) if handle is None else engine._media_identity(path, handle=handle)
        except engine.SubtitleError as exc:
            if isinstance(exc.__cause__, OSError):
                raise OSError('字幕影片來源離線或無讀取權限') from None
            if exc.args == ('Downloaded video file changed during subtitle setup',):
                raise ValueError('字幕來源影片已變更，請重新選取') from None
            raise

    @staticmethod
    def _nas_identity(settings):
        return [str(settings.get(key) or '') for key in _NAS_IDENTITY_FIELDS]

    @staticmethod
    def _video_id(descriptor):
        """Bind the opaque source id to both the media and its publish locator."""
        payload = json.dumps(descriptor, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':')).encode('utf-8')
        return 'source-v1:' + hashlib.sha256(payload).hexdigest()

    @staticmethod
    def _absolute_without_links(path):
        if not isinstance(path, str) or not path:
            raise ValueError('字幕影片路徑無效')
        absolute = os.path.abspath(path)
        current = os.path.splitdrive(absolute)[0] + os.path.sep
        for part in Path(absolute).parts[1:]:
            current = os.path.join(current, part)
            if os.path.islink(current):
                raise ValueError('字幕影片路徑不可經過符號連結')
        return absolute

    @classmethod
    def _validate_local(cls, path, allowed_roots):
        absolute = cls._absolute_without_links(path)
        if not os.path.isfile(absolute):
            raise ValueError('找不到可讀取的影片檔案')
        if not os.access(absolute, os.R_OK):
            raise ValueError('沒有讀取影片的權限')
        for root in allowed_roots:
            checked_root = cls._absolute_without_links(root)
            if not os.path.isdir(checked_root):
                continue
            try:
                if os.path.commonpath((checked_root, absolute)) == checked_root:
                    return absolute, checked_root
            except ValueError:
                continue
        raise ValueError('影片不在允許的下載或掛載目錄內')

    @staticmethod
    def _validate_smb_locator(filesystem, root, path):
        try:
            relative = os.path.relpath(path, root)
        except ValueError:
            raise ValueError('SMB 影片路徑超出允許目錄') from None
        if relative in ('.', '..') or relative.startswith('..' + os.path.sep) or os.path.isabs(relative):
            raise ValueError('SMB 影片路徑超出允許目錄')
        current = root
        for part in relative.split(os.path.sep):
            current = os.path.join(current, part)
            if filesystem.islink(current):
                raise ValueError('SMB 影片路徑不可經過符號連結')
        return relative

    def register(self, video_path, *, allowed_roots, nas_settings=None, output_mode='local'):
        """Register a local or mounted file after root, link and identity checks."""
        if not isinstance(allowed_roots, (list, tuple)) or not allowed_roots:
            raise ValueError('未設定允許的影片目錄')
        if output_mode not in ('local', 'upload'):
            raise ValueError('影片儲存方式無效')
        path, root = self._validate_local(video_path, allowed_roots)
        identity = self._media_identity(path)
        descriptor = {
            'kind': 'local', 'path': path, 'root': root,
            'identity': identity, 'output_mode': output_mode,
        }
        if nas_settings:
            descriptor['nas_identity'] = self._nas_identity(nas_settings)
        video_id = self._video_id(descriptor)
        with self._lock:
            self._sources[video_id] = descriptor
            self._save_locked()
        return VideoSource(video_id, path, identity, 'local', output_mode)

    def register_smb(self, video_path, *, storage_root, nas_settings, output_mode='smb',
                     batch_relative_path=''):
        """Register an active SMB virtual path without converting it to a local path."""
        if (output_mode != 'smb'
                or not isinstance(storage_root, str) or not storage_root.startswith(SMB_PATH_ROOT + os.path.sep)
                or not isinstance(video_path, str)
                or not (video_path == storage_root or video_path.startswith(storage_root + os.path.sep))):
            raise ValueError('SMB 影片路徑超出允許目錄')
        filesystem = storage_fs(video_path)
        if not filesystem.remote or filesystem.islink(video_path) or not filesystem.isfile(video_path):
            raise ValueError('找不到可讀取的 SMB 影片')
        relative = self._validate_smb_locator(filesystem, storage_root, video_path)
        relative = self._join_batch_locator(batch_relative_path, relative)
        identity = self._media_identity(video_path)
        descriptor = {
            'kind': 'smb', 'relative_path': relative,
            'identity': identity, 'nas_identity': self._nas_identity(nas_settings),
            'output_mode': output_mode,
        }
        video_id = self._video_id(descriptor)
        with self._lock:
            self._sources[video_id] = descriptor
            self._save_locked()
        return VideoSource(video_id, video_path, identity, 'smb', output_mode)

    def register_upload(self, video_path, *, allowed_roots, nas_settings,
                        remote_root, remote_video_path, batch_relative_path=''):
        """Bind a local staging copy to the exact already-uploaded SMB locator."""
        path, root = self._validate_local(video_path, allowed_roots)
        if (not isinstance(remote_root, str) or not remote_root.startswith(SMB_PATH_ROOT + os.path.sep)
                or not isinstance(remote_video_path, str)
                or not remote_video_path.startswith(remote_root + os.path.sep)):
            raise ValueError('NAS 影片路徑超出允許目錄')
        filesystem = storage_fs(remote_video_path)
        if (not filesystem.remote or filesystem.islink(remote_video_path)
                or not filesystem.isfile(remote_video_path)):
            raise ValueError('找不到已上傳的 NAS 影片')
        relative = self._validate_smb_locator(filesystem, remote_root, remote_video_path)
        relative = self._join_batch_locator(batch_relative_path, relative)
        descriptor = {
            'kind': 'local', 'path': path, 'root': root,
            'identity': self._media_identity(path), 'output_mode': 'upload',
            'nas_identity': self._nas_identity(nas_settings),
            'remote_relative_path': relative,
            'remote_identity': self._media_identity(remote_video_path),
        }
        video_id = self._video_id(descriptor)
        with self._lock:
            self._sources[video_id] = descriptor
            self._save_locked()
        return VideoSource(video_id, path, descriptor['identity'], 'local', 'upload')

    def _nas_settings(self, descriptor):
        settings = nas.load_settings(secret=True)
        if (not settings.get('enabled') or
                self._nas_identity(settings) != descriptor.get('nas_identity')):
            raise ValueError('NAS 設定已變更，請恢復原設定後重試字幕儲存')
        return settings

    @staticmethod
    def _join_batch_locator(batch_relative_path, relative_path):
        if not isinstance(batch_relative_path, str):
            raise ValueError('NAS 批次路徑無效')
        parts = batch_relative_path.replace('\\', '/').split('/') if batch_relative_path else []
        if any(part in ('', '.', '..') or any(ord(char) < 32 for char in part) for part in parts):
            raise ValueError('NAS 批次路徑無效')
        return os.path.join(*parts, relative_path) if parts else relative_path

    @contextmanager
    def resolve(self, video_id):
        with self._lock:
            descriptor = self._sources.get(video_id)
            descriptor = json.loads(json.dumps(descriptor)) if descriptor else None
        if not isinstance(descriptor, dict) or video_id != self._video_id(descriptor):
            raise ValueError('字幕影片來源不存在或識別碼無效')
        if descriptor.get('kind') == 'local':
            path, _root = self._validate_local(descriptor.get('path'), [descriptor.get('root')])
            if self._media_identity(path) != descriptor['identity']:
                raise ValueError('字幕來源影片已變更，請重新選取')
            if descriptor.get('output_mode') == 'upload':
                settings = self._nas_settings(descriptor)
                root = nas.smb_destination()
                with nas.open_smb_storage(settings, root):
                    remote_video = os.path.join(root, descriptor['remote_relative_path'])
                    filesystem = storage_fs(remote_video)
                    relative = self._validate_smb_locator(filesystem, root, remote_video)
                    if (relative != descriptor['remote_relative_path']
                            or not filesystem.remote or filesystem.islink(remote_video)
                            or not filesystem.isfile(remote_video)
                            or self._media_identity(remote_video) != descriptor.get('remote_identity')):
                        raise ValueError('NAS 影片已變更或離線，請確認已上傳的影片')
                    yield VideoSource(video_id, path, descriptor['identity'], 'local', 'upload',
                                      remote_video, descriptor['remote_identity'], root)
                return
            yield VideoSource(video_id, path, descriptor['identity'], 'local', descriptor.get('output_mode', 'local'))
            return
        if descriptor.get('kind') != 'smb':
            raise ValueError('字幕影片來源格式無效')
        settings = self._nas_settings(descriptor)
        root = nas.smb_destination()
        with nas.open_smb_storage(settings, root):
            path = os.path.join(root, descriptor['relative_path'])
            filesystem = storage_fs(path)
            relative = self._validate_smb_locator(filesystem, root, path)
            if (relative != descriptor['relative_path'] or not filesystem.remote
                    or filesystem.islink(path) or not filesystem.isfile(path)):
                raise ValueError('NAS 影片已離線或不存在')
            if self._media_identity(path) != descriptor['identity']:
                raise ValueError('字幕來源影片已變更，請重新選取')
            yield VideoSource(video_id, path, descriptor['identity'], 'smb', descriptor.get('output_mode', 'smb'),
                              path, descriptor['identity'], root)

    def verify_active(self, video_id, source):
        """Recheck a source while its resolver-owned storage context is active."""
        if source.video_id != video_id:
            raise ValueError('字幕影片來源識別碼不符')
        with self._lock:
            descriptor = self._sources.get(video_id)
            descriptor = json.loads(json.dumps(descriptor)) if descriptor else None
        if not isinstance(descriptor, dict) or video_id != self._video_id(descriptor):
            raise ValueError('字幕影片來源不存在或識別碼無效')
        if descriptor.get('kind') == 'local':
            path, _root = self._validate_local(descriptor.get('path'), [descriptor.get('root')])
            if self._media_identity(path) != descriptor['identity']:
                raise ValueError('字幕來源影片已變更，請重新選取')
            if descriptor.get('output_mode') == 'upload':
                remote = source.publish_path
                filesystem = storage_fs(remote)
                relative = self._validate_smb_locator(filesystem, source.publish_root, remote)
                if (relative != descriptor.get('remote_relative_path')
                        or not filesystem.remote or filesystem.islink(remote) or not filesystem.isfile(remote)
                        or self._media_identity(remote) != descriptor.get('remote_identity')):
                    raise ValueError('NAS 影片已變更或離線，請確認已上傳的影片')
            return
        remote = source.video_path
        filesystem = storage_fs(remote)
        if (self._validate_smb_locator(filesystem, source.publish_root, remote)
                != descriptor.get('relative_path') or not filesystem.remote
                or filesystem.islink(remote) or not filesystem.isfile(remote)
                or self._media_identity(remote) != descriptor.get('identity')):
            raise ValueError('字幕來源影片已變更或離線，請重新選取')

    @staticmethod
    def _srt(result):
        if result.segments is None:
            raise ValueError('所選字幕結果沒有可發布的文字片段')
        cues = [engine.SrtCue(
            str(index),
            f'{engine._format_srt_timestamp(segment.start)} --> {engine._format_srt_timestamp(segment.end)}',
            segment.text,
        ) for index, segment in enumerate(result.segments, 1)]
        return engine.render_srt(cues)

    @staticmethod
    def _file_hash(path):
        return engine._sha256(path)

    @staticmethod
    def _temporary(filesystem, directory, data):
        folder = filesystem.mkdtemp(prefix='.uav-subtitle-', dir=directory)
        path = os.path.join(folder, 'result.tmp')
        try:
            with storage_open(path, 'xb') as target:
                target.write(data)
                target.flush()
            return folder, path
        except BaseException:
            with suppress(OSError):
                filesystem.rmtree(folder, ignore_errors=True)
            raise

    @staticmethod
    def _safe_result_suffix(result_id):
        value = re.sub(r'[^a-zA-Z0-9_-]', '', str(result_id))[:12]
        if not value:
            raise ValueError('字幕結果識別碼無效')
        return value

    def publish_result(self, video_id, result, language, *, replace_existing=False):
        if (language not in _LANGUAGES or result.video_id != video_id
                or not isinstance(replace_existing, bool)):
            raise ValueError('字幕發布影片或語言不符')
        if (result.stage in ('asr', 'correction') and language != 'ja') or (
                result.stage == 'translation' and result.language != language) or (
                result.stage not in ('asr', 'correction', 'translation')):
            raise ValueError('字幕結果階段與輸出語言不符')
        text = self._srt(result)
        data = text.encode('utf-8')
        expected_hash = hashlib.sha256(data).hexdigest()
        with self.resolve(video_id) as source:
            if source.output_mode == 'upload':
                settings = self._nas_settings(self._sources[video_id])
                root = nas.smb_destination()
                with nas.open_smb_storage(settings, root):
                    descriptor = self._sources[video_id]
                    remote_video = os.path.join(root, descriptor['remote_relative_path'])
                    filesystem = storage_fs(remote_video)
                    relative = self._validate_smb_locator(filesystem, root, remote_video)
                    if relative != descriptor['remote_relative_path']:
                        raise ValueError('NAS 影片路徑已變更，請重新選取')
                    path = self._publish_path(remote_video, language, result.result_id,
                                              data, expected_hash, replace_existing,
                                              descriptor['remote_identity'], remote_video)
            else:
                path = self._publish_path(source.video_path, language, result.result_id,
                                          data, expected_hash, replace_existing,
                                          source.identity, source.video_path)
        return {'video_id': video_id, 'result_id': result.result_id, 'language': language,
                'publish_status': 'published', 'path': os.path.basename(path)}

    def _publish_path(self, video_path, language, result_id, data, expected_hash,
                      replace_existing, identity, source_path):
        filesystem = storage_fs(video_path)
        stem = os.path.splitext(video_path)[0]
        target = stem + f'.{language}.srt'
        manifest_path = stem + '.uav-subtitles.json'
        manifest = engine._load_subtitle_provenance(manifest_path)
        old_manifest = json.loads(json.dumps(manifest))
        old_entry = manifest['tracks'].get(language)
        linked = filesystem.islink(target)
        exists = linked or filesystem.exists(target)
        if linked and replace_existing:
            raise ValueError('字幕目標不可使用符號連結')
        old_hash = self._file_hash(target) if exists and not linked else ''
        trusted = (exists and not linked and isinstance(old_entry, dict)
                   and old_entry.get('generator') in engine.MANAGED_SUBTITLE_GENERATORS
                   and old_entry.get('media_identity') == identity
                   and old_entry.get('srt_sha256') == old_hash)
        replace_target = bool(exists and (trusted or replace_existing))
        if (exists and not replace_target and old_entry and
                old_entry.get('result_id') == result_id and old_hash == expected_hash):
            return target
        suffix = self._safe_result_suffix(result_id)
        if exists and not replace_target:
            target = stem + f'.{language}.uav-{suffix}.srt'
            counter = 2
            while filesystem.islink(target) or filesystem.exists(target):
                if not filesystem.islink(target) and self._file_hash(target) == expected_hash:
                    return target
                target = stem + f'.{language}.uav-{suffix}-{counter}.srt'
                counter += 1

        canonical = stem + f'.{language}.srt'
        if target == canonical:
            if self._media_identity(source_path) != identity:
                raise ValueError('字幕來源影片已變更，請重新選取')
            manifest['tracks'][language] = {
                'generator': engine.SUBTITLE_GENERATOR,
                'srt_sha256': expected_hash,
                'media_identity': identity,
                'result_id': result_id,
            }
            engine._save_subtitle_provenance(manifest_path, manifest)
        folder = ''
        try:
            folder, temporary = self._temporary(filesystem, os.path.dirname(target), data)
            if self._media_identity(source_path) != identity:
                raise ValueError('字幕來源影片已變更，請重新選取')
            if replace_target and (filesystem.islink(canonical) or self._file_hash(canonical) != old_hash):
                raise FileExistsError('字幕檔在發布期間已變更')
            if replace_target:
                filesystem.replace(temporary, target)
            else:
                filesystem.publish(temporary, target)
            return target
        except Exception:
            if target == canonical:
                try:
                    engine._save_subtitle_provenance(manifest_path, old_manifest)
                except Exception:
                    pass
            raise
        finally:
            if folder:
                with suppress(OSError):
                    filesystem.rmtree(folder, ignore_errors=True)

    def _configured_roots(self):
        prefs = config._load_prefs()
        roots = [prefs.get('download_dir') or os.environ.get('DOWNLOAD_DIR') or os.path.abspath('download'),
                 prefs.get('staging_dir', '')]
        settings = nas.load_settings()
        if settings.get('enabled') and settings.get('mode') == 'direct':
            try:
                roots.append(nas.direct_destination(settings))
            except ValueError:
                pass
        return [root for root in roots if isinstance(root, str) and root]

    @staticmethod
    def _video_entry(video_id, path, title, source, folder):
        name = os.path.basename(path)
        filesystem = storage_fs(path)
        languages = []
        for language, track in engine.subtitle_paths(path).items():
            try:
                if filesystem.isfile(track) and not filesystem.islink(track):
                    languages.append(language)
            except OSError:
                continue
        return {'video_id': video_id, 'name': name, 'title': title, 'source': source,
                'folder': folder.replace(os.path.sep, '/'),
                'code': video_code({'title': title}) or video_code({'title': Path(name).stem}),
                'subtitle_languages': languages}

    @contextmanager
    def preview_video(self, video_id):
        locator = self._video_locator(video_id)
        if locator is None:
            raise ValueError('影片來源已失效，請重新載入影片清單')
        path, root = locator['path'], locator['root']
        if locator['kind'] == 'local':
            self._validate_local(path, self._configured_roots())
            with open_preview_file(path) as stream:
                descriptor = {'kind': 'local', 'path': path, 'root': root,
                              'identity': self._media_identity(path, handle=stream),
                              'output_mode': 'local'}
                if self._video_id(descriptor) != video_id:
                    raise ValueError('影片已變更，請重新載入影片清單')
                yield path, stream
            return
        settings = nas.load_settings(secret=True)
        if (not settings.get('enabled') or settings.get('mode') not in ('smb', 'upload')
                or self._nas_identity(settings) != locator['settings']):
            raise ValueError('NAS 設定已變更，請重新載入影片清單')
        relative = os.path.relpath(path, root)
        root = nas.smb_destination()
        path = os.path.join(root, relative)
        with nas.open_smb_storage(settings, root, create_directory=False):
            filesystem = storage_fs(path)
            if self._validate_smb_locator(filesystem, root, path) != relative:
                raise ValueError('NAS 影片路徑已變更')
            if not filesystem.remote or not filesystem.isfile(path):
                raise ValueError('NAS 影片已離線或不存在')
            with open_preview_file(path) as stream:
                descriptor = {'kind': 'smb', 'relative_path': relative,
                              'identity': self._media_identity(path, handle=stream),
                              'output_mode': 'smb', 'nas_identity': locator['settings']}
                if self._video_id(descriptor) != video_id:
                    raise ValueError('NAS 影片已變更，請重新載入影片清單')
                yield path, stream

    @staticmethod
    def preview_track(path, language):
        return srt_to_vtt(read_video_subtitle(path, language))

    def list_videos(self, *, max_entries=1000):
        """List bounded history/configured-root videos and retain source-safe locators."""
        if not isinstance(max_entries, int) or isinstance(max_entries, bool) or not 1 <= max_entries <= 5000:
            raise ValueError('字幕影片清單上限無效')
        from uav_downloader.core.history import get_history_manager

        self.list_errors = []
        self.list_partial = False
        listed = {}
        candidates = {}
        scan_remaining = max_entries
        scan_deadline = time.monotonic() + 8.0

        def scan_expired():
            if time.monotonic() >= scan_deadline:
                self.list_partial = True
                return True
            return False

        history = get_history_manager()
        for index, entry in enumerate(history._entries.values()):
            if index >= max_entries:
                self.list_partial = True
                break
            path = entry.get('file_path')
            if not path or path.startswith('smb://'):
                continue
            if Path(path).suffix.lower() in _VIDEO_EXTENSIONS and not Path(path).name.startswith('.'):
                candidates[os.path.abspath(path)] = ('history', entry.get('title', ''), None)
        for root in self._configured_roots():
            if scan_remaining <= 0 or scan_expired():
                self.list_partial = True
                break
            try:
                root = self._absolute_without_links(root)
                pending = [root]
                while pending and scan_remaining > 0 and not scan_expired():
                    current = pending.pop()
                    try:
                        with os.scandir(current) as entries:
                            for entry in entries:
                                if scan_expired():
                                    break
                                scan_remaining -= 1
                                try:
                                    if entry.name.startswith('.') or entry.is_symlink():
                                        pass
                                    elif entry.is_dir(follow_symlinks=False):
                                        pending.append(entry.path)
                                    elif (entry.is_file(follow_symlinks=False)
                                          and Path(entry.name).suffix.lower() in _VIDEO_EXTENSIONS):
                                        origin, title, scanned_root = candidates.get(
                                            entry.path, ('configured', '', None))
                                        candidates[entry.path] = (origin, title, scanned_root or root)
                                except OSError:
                                    self.list_errors.append({'source': 'local', 'root': current,
                                                             'error': '影片離線或無讀取權限'})
                                if scan_remaining <= 0:
                                    self.list_partial = True
                                    break
                    except OSError:
                        self.list_errors.append({'source': 'local', 'root': current,
                                                 'error': '下載或掛載目錄離線或無讀取權限'})
                if pending:
                    self.list_partial = True
            except (OSError, ValueError):
                self.list_errors.append({'source': 'local', 'root': str(root),
                                         'error': '下載或掛載目錄離線或無讀取權限'})
        result = []
        for path, (origin, title, scanned_root) in candidates.items():
            if scan_expired():
                break
            try:
                root = os.path.dirname(path)
                checked, _ = self._validate_local(path, [root])
                identity = self._media_identity(checked)
                descriptor = {'kind': 'local', 'path': checked, 'root': root,
                              'identity': identity, 'output_mode': 'local'}
                video_id = self._video_id(descriptor)
                listed[video_id] = {'kind': 'local', 'path': checked, 'root': root}
                folder = os.path.relpath(root, scanned_root) if scanned_root else os.path.basename(root)
                result.append(self._video_entry(video_id, checked, title, origin,
                                                '' if folder == '.' else folder))
            except (OSError, ValueError):
                self.list_errors.append({'source': origin, 'root': os.path.dirname(path),
                                         'error': '影片離線或無讀取權限'})
        settings = nas.load_settings(secret=True)
        if (settings.get('enabled') and settings.get('mode') in ('smb', 'upload')
                and scan_remaining > 0 and not scan_expired()):
            root = nas.smb_destination()
            try:
                with nas.open_smb_storage(settings, root, create_directory=False):
                    filesystem = storage_fs(root)
                    pending = [(root, '', 0)]
                    while pending and scan_remaining > 0 and not scan_expired():
                        current, relative_dir, depth = pending.pop()
                        try:
                            with filesystem.scandir(current) as entries:
                                for entry in entries:
                                    if scan_expired():
                                        break
                                    scan_remaining -= 1
                                    name = entry.name
                                    path = os.path.join(current, name)
                                    relative = os.path.join(relative_dir, name) if relative_dir else name
                                    try:
                                        if name.startswith('.') or entry.is_symlink():
                                            pass
                                        elif entry.is_dir(follow_symlinks=False):
                                            if depth < 5:
                                                pending.append((path, relative, depth + 1))
                                            else:
                                                self.list_partial = True
                                        elif (entry.is_file(follow_symlinks=False)
                                              and Path(name).suffix.lower() in _VIDEO_EXTENSIONS):
                                            identity = self._media_identity(path)
                                            descriptor = {'kind': 'smb', 'relative_path': relative,
                                                          'identity': identity,
                                                          'nas_identity': self._nas_identity(settings),
                                                          'output_mode': 'smb'}
                                            video_id = self._video_id(descriptor)
                                            listed[video_id] = {
                                                'kind': 'smb', 'path': path, 'root': root,
                                                'settings': self._nas_identity(settings)}
                                            result.append(self._video_entry(
                                                video_id, path, '', 'smb', relative_dir))
                                    except (OSError, ValueError):
                                        self.list_errors.append({'source': 'smb', 'root': relative,
                                                                 'error': '影片離線或無讀取權限'})
                                    if scan_remaining <= 0:
                                        self.list_partial = True
                                        break
                        except OSError:
                            self.list_errors.append({'source': 'smb', 'root': relative_dir,
                                                     'error': 'NAS 目錄離線或無讀取權限'})
                    if pending:
                        self.list_partial = True
            except (OSError, ValueError):
                self.list_errors.append({'source': 'smb', 'root': '',
                                         'error': 'NAS 離線或無讀取權限'})
        if len(result) > max_entries:
            result = result[:max_entries]
            self.list_partial = True
        with self._lock:
            self._listed = listed
        return result

    def search_index(self, service, query, subtitle_filter):
        from uav_downloader.daemon.duplicate_index import _signature
        from uav_downloader.subtitles import results

        settings = nas.load_settings(secret=True)
        location = service._nas_location(settings)
        if not location:
            raise ValueError('請先設定 NAS 儲存位置')
        last_sync = service.index.last_sync(location)
        if last_sync is None:
            return {'videos': [], 'errors': [], 'partial': False, 'last_success_at': None}
        rows = service.index.search_library(location, query)
        entries, listed, errors = [], {}, []
        with service.root('nas') as (root, actual_location):
            if actual_location != location:
                raise ValueError('NAS 設定已變更，請重新搜尋')
            filesystem = storage_fs(root)
            for row in rows[:100]:
                try:
                    relative = row['relative_path']
                    if os.path.isabs(relative) or any(part in ('', '.', '..') for part in relative.split(os.sep)):
                        raise ValueError('影片路徑無效')
                    path = os.path.join(root, relative)
                    if filesystem.remote:
                        self._validate_smb_locator(filesystem, root, path)
                    else:
                        self._validate_local(path, [root])
                    expected = tuple(row[key] for key in ('size', 'mtime_ns', 'st_dev', 'st_ino'))
                    if not filesystem.isfile(path) or _signature(filesystem, path) != expected:
                        raise ValueError('影片已變更')
                    identity = self._media_identity(path)
                    if filesystem.remote:
                        descriptor = {'kind': 'smb', 'relative_path': relative, 'identity': identity,
                                      'nas_identity': self._nas_identity(settings), 'output_mode': 'smb'}
                        locator = {'kind': 'smb', 'path': path, 'root': root,
                                   'settings': self._nas_identity(settings)}
                    else:
                        folder = os.path.dirname(path)
                        descriptor = {'kind': 'local', 'path': path, 'root': folder,
                                      'identity': identity, 'output_mode': 'local'}
                        locator = {'kind': 'local', 'path': path, 'root': folder,
                                   'direct_index_settings': self._nas_identity(settings)}
                    video_id = self._video_id(descriptor)
                    entry = self._video_entry(video_id, path, '', 'smb', os.path.dirname(relative))
                    track = engine.subtitle_paths(path)['zh-TW']
                    try:
                        track_stat = filesystem.stat(track, follow_symlinks=False)
                    except FileNotFoundError:
                        missing = True
                    else:
                        missing = not stat.S_ISREG(track_stat.st_mode)
                    stale = any(item.stale and item.adopted for item in results.list_results(video_id))
                    if subtitle_filter == 'missing' and not missing:
                        continue
                    if subtitle_filter == 'stale' and not stale:
                        continue
                    entry['subtitle_status'] = 'missing' if missing else 'present'
                    entry['stale'] = stale
                    entries.append(entry)
                    listed[video_id] = locator
                except (OSError, ValueError):
                    errors.append({'source': 'nas', 'error': '影片或字幕狀態無法確認，請重新同步索引'})
        with self._lock:
            self._indexed.update(listed)
            while len(self._indexed) > 5000:
                self._indexed.pop(next(iter(self._indexed)))
        return {'videos': entries, 'errors': errors[:100], 'partial': len(rows) > 100,
                'last_success_at': last_sync}

    def _video_locator(self, video_id):
        with self._lock:
            return self._indexed.get(video_id) or self._listed.get(video_id)

    def register_history(self, video_id):
        """Register a video listed from history/configured roots by its opaque id."""
        locator = self._video_locator(video_id)
        if locator is None:
            self.list_videos()
            locator = self._video_locator(video_id)
        if locator and locator['kind'] == 'local':
            if 'direct_index_settings' in locator:
                settings = nas.load_settings()
                if (not settings.get('enabled') or settings.get('mode') != 'direct'
                        or self._nas_identity(settings) != locator['direct_index_settings']):
                    raise ValueError('NAS 設定已變更，請重新選取影片')
                self._validate_local(locator['path'], [nas.direct_destination(settings)])
            source = self.register(locator['path'], allowed_roots=[locator['root']])
            if source.video_id != video_id:
                raise ValueError('字幕來源影片已變更，請重新選取')
            return source
        if locator and locator['kind'] == 'smb':
            settings = nas.load_settings(secret=True)
            if not settings.get('enabled') or self._nas_identity(settings) != locator['settings']:
                raise ValueError('NAS 設定已變更，請重新選取影片')
            with nas.open_smb_storage(settings, locator['root']):
                source = self.register_smb(locator['path'], storage_root=locator['root'],
                                           nas_settings=settings)
            if source.video_id != video_id:
                raise ValueError('字幕來源影片已變更，請重新選取')
            return source
        raise ValueError('字幕影片不在下載紀錄或允許目錄中')
