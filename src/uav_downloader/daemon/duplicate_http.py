"""Background duplicate scans over configured storage roots."""
import os
import threading
import secrets
import time
import logging
from contextlib import contextmanager, ExitStack
from datetime import datetime
from urllib.parse import quote

from uav_downloader.core import config
from uav_downloader.core.storage import storage_fs
from uav_downloader.core.history import get_history_manager
from uav_downloader.daemon import nas
from uav_downloader.daemon.download_files import DownloadFiles


class DuplicateService:
    def __init__(self, index, files, task_manager=None):
        self.index = index
        self.files = files
        self.task_manager = task_manager
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.cleanup_stop = threading.Event()
        self.cleanup_thread = None
        self.sessions = {}
        self.status = {'state': 'idle', 'count': 0, 'path': '', 'error': ''}
        self.sync_stop = threading.Event()
        self.sync_thread = None
        self._sync_status = {'state': 'idle', 'count': 0, 'error': ''}
        self._sync_location = None
        self._sync_retry_at = 0

    def _nas_location(self, settings):
        if not settings.get('enabled'):
            return None
        if settings.get('mode') == 'direct':
            path = os.path.abspath(settings.get('direct_path', ''))
            return self.index.sync_location(path)
        if settings.get('mode') in ('smb', 'upload'):
            return nas.public_destination(settings)
        return None

    def _nas_busy(self):
        manager = self.task_manager
        if manager is None:
            return False
        with manager._lock:
            return any(task.nas_settings.get('enabled') for task in manager._active.values())

    def sync_status(self):
        try:
            location = self._nas_location(nas.load_settings())
            last = self.index.last_sync(location) if location else None
        except (OSError, ValueError):
            location, last = None, None
        with self.lock:
            status = dict(self._sync_status) if location and location == self._sync_location else {
                'state': 'idle', 'count': 0, 'error': ''}
        status['last_success_at'] = last
        return status

    def sync_now(self, *, background=False):
        busy = background and self._nas_busy()
        with nas._lock, self.lock:
            settings = nas.load_settings(secret=True)
            location = self._nas_location(settings)
            if not location:
                raise ValueError('請先設定 NAS 儲存位置')
            if self._sync_status['state'] == 'running':
                return self.sync_status()
            self._sync_location = location
            if not background and self.status['state'] == 'running':
                raise ValueError('正在執行查重，完成後可立即同步')
            if self.status['state'] == 'running' or busy:
                self._sync_status = {'state': 'deferred', 'count': 0, 'error': '', 'reason': 'NAS 使用中'}
                return self.sync_status()
            self._sync_status = {'state': 'running', 'count': 0, 'error': ''}
            threading.Thread(target=self._run_index_sync, args=(settings, location), daemon=True,
                             name='uav-nas-index-sync').start()
            return self.sync_status()

    def _run_index_sync(self, settings, location):
        def progress(count):
            with self.lock:
                self._sync_status['count'] = count
        try:
            with self.root('nas') as (root, actual_location):
                if settings.get('mode') != 'direct' and actual_location != location:
                    raise ValueError('NAS 設定已變更')
                result = self.index.sync_metadata(
                    root, actual_location, cancel=self.sync_stop, progress=progress, final_guard=nas._lock,
                    alias=os.path.abspath(settings['direct_path']) if settings.get('mode') == 'direct' else None,
                    validate=lambda: nas.load_settings(secret=True) == settings)
            with self.lock:
                self._sync_location = location if result['cancelled'] else actual_location
                self._sync_retry_at = 0
                self._sync_status.update(state='cancelled' if result['cancelled'] else 'completed',
                                         count=result['count'],
                                         error='同步已取消或 NAS 設定已變更' if result['cancelled'] else '')
        except Exception:
            with self.lock:
                self._sync_retry_at = time.monotonic() + 300
                self._sync_status.update(state='failed', error='無法同步 NAS 影片索引，請確認連線與讀取權限')

    def start_index_sync(self):
        if self.sync_thread and self.sync_thread.is_alive():
            return
        self.sync_stop.clear()
        def run():
            while not self.sync_stop.is_set():
                try:
                    settings = nas.load_settings()
                    location = self._nas_location(settings)
                    hours = settings.get('index_sync_hours', 6)
                    last = self.index.last_sync(location) if location else None
                    with self.lock:
                        retry_delayed = location == self._sync_location and time.monotonic() < self._sync_retry_at
                    if location and hours and not retry_delayed and (last is None or time.time() - last >= hours * 3600):
                        self.sync_now(background=True)
                except Exception:
                    logging.exception('NAS 影片索引排程失敗')
                self.sync_stop.wait(30)
        self.sync_thread = threading.Thread(target=run, daemon=True, name='uav-nas-index-scheduler')
        self.sync_thread.start()

    def stop_index_sync(self):
        self.sync_stop.set()
        if self.sync_thread:
            self.sync_thread.join(timeout=2)

    def cleanup_expired(self):
        from uav_downloader.daemon import duplicate_recycle
        if duplicate_recycle.retention_days() is None:
            return
        with ExitStack() as stack:
            with nas._lock:
                settings = nas.load_settings(secret=True)
                if not settings.get('enabled') or settings.get('mode') not in ('smb', 'upload'):
                    return
                root, location = stack.enter_context(self.root('nas'))
            if not storage_fs(root).remote:
                return
            for record in duplicate_recycle.recovery_records(root, location=location):
                if self.cleanup_stop.is_set():
                    break
                try:
                    with nas._lock:
                        if nas.load_settings(secret=True) != settings:
                            logging.warning('NAS 設定已變更，回收清理將於下次重新檢查')
                            break
                        duplicate_recycle.delete_recycled(root, record['operation_id'], location=location, expired_only=True)
                except (OSError, ValueError):
                    logging.warning('回收紀錄清理失敗，稍後重試')

    def start_cleanup(self):
        def run():
            next_cleanup = 0
            while not self.cleanup_stop.is_set():
                now = time.monotonic()
                with self.lock:
                    self.sessions = {key: value for key, value in self.sessions.items() if value[0] > now}
                if now >= next_cleanup:
                    try:
                        self.cleanup_expired()
                    except Exception:
                        logging.warning('回收清理暫時無法執行')
                    next_cleanup = now + 3600
                self.cleanup_stop.wait(60)
        self.cleanup_thread = threading.Thread(target=run, daemon=True, name='uav-recycle-cleanup')
        self.cleanup_thread.start()

    def stop_cleanup(self):
        self.cleanup_stop.set()
        if self.cleanup_thread:
            self.cleanup_thread.join(timeout=2)

    def roots(self):
        settings = nas.load_settings()
        roots = []
        local = config._load_prefs().get('download_dir') or os.environ.get('DOWNLOAD_DIR') or os.path.abspath('download')
        roots.append({'id': 'download', 'label': os.path.abspath(local)})
        if settings.get('enabled'):
            if settings.get('mode') == 'direct':
                roots.append({'id': 'nas', 'label': nas.direct_destination(settings)})
            elif settings.get('mode') in ('smb', 'upload'):
                roots.append({'id': 'nas', 'label': nas.public_destination(settings)})
        return roots

    @contextmanager
    def root(self, root_id, *, credentials=None):
        roots = {root['id']: root['label'] for root in self.roots()}
        if root_id not in roots:
            raise ValueError('掃描範圍不存在，請重新選擇')
        location = roots[root_id]
        if location.startswith('smb://'):
            settings = nas.load_settings(secret=credentials is None)
            if credentials is not None:
                settings.update(credentials)
            root = nas.smb_destination()
            with nas.open_smb_storage(settings, root, create_directory=False):
                yield root, location
        else:
            yield location, location

    @contextmanager
    def open_location(self, location):
        root_id = next((item['id'] for item in self.roots() if item['label'] == location), None)
        with self.root(root_id) as (root, _):
            yield root

    def login(self, body):
        with nas._lock:
            return self._login_locked(body)

    def _login_locked(self, body):
        if not isinstance(body, dict) or set(body) != {'username', 'password'}:
            raise ValueError('請輸入 NAS 帳號及密碼')
        username, password = body['username'], body['password']
        if (not isinstance(username, str) or not username or len(username) > 256
                or not isinstance(password, str) or not password or len(password) > 1024):
            raise ValueError('請輸入 NAS 帳號及密碼')
        settings = nas.load_settings()
        if not settings.get('enabled') or settings.get('mode') not in ('smb', 'upload'):
            raise ValueError('請先設定 NAS 分享區')
        identity = tuple(settings.get(key) for key in ('mode', 'host', 'share', 'directory'))
        credentials = {'username': username, 'password': password}
        with self.root('nas', credentials=credentials) as (root, _):
            storage_fs(root).listdir(root)
        token = secrets.token_urlsafe(32)
        with self.lock:
            now = time.monotonic()
            self.sessions = {key: value for key, value in self.sessions.items() if value[0] > now}
            self.sessions[token] = (now + 900, identity, credentials)
        return {'session': token, 'expires_in': 900}

    def session_credentials(self, token):
        settings = nas.load_settings()
        identity = tuple(settings.get(key) for key in ('mode', 'host', 'share', 'directory'))
        with self.lock:
            session = self.sessions.get(token) if isinstance(token, str) else None
            if not session or session[0] <= time.monotonic() or session[1] != identity:
                if isinstance(token, str):
                    self.sessions.pop(token, None)
                raise PermissionError('NAS 登入已失效，請重新登入')
            return dict(session[2])

    def start(self, action, root_id, ids=None, scopes=None):
        with nas._lock, self.lock:
            if self.status['state'] == 'running':
                return dict(self.status)
            if self._sync_status['state'] == 'running':
                raise ValueError('NAS 影片索引正在同步，完成後可開始查重')
            if root_id not in {root['id'] for root in self.roots()}:
                raise ValueError('掃描範圍不存在，請重新選擇')
            scopes = scopes if scopes is not None else ['']
            if not isinstance(scopes, list) or not scopes or len(scopes) > 50 or any(not isinstance(scope, str) or len(scope) > 4096 or os.path.isabs(scope) or '..' in scope.split('/') or '\\' in scope for scope in scopes):
                raise ValueError('掃描範圍無效')
            self.cancel = threading.Event()
            self.status = {'state': 'running', 'count': 0, 'path': '', 'error': '', 'action': action, 'root': root_id}
            threading.Thread(target=self._run, args=(action, root_id, ids, scopes), daemon=True).start()
            return dict(self.status)

    def _run(self, action, root_id, ids, scopes):
        def progress(count, path):
            with self.lock:
                self.status.update(count=count, path=path)
        try:
            targets = [root_id] if action == 'scan' else [item['id'] for item in self.roots()]
            for target in targets:
                if self.cancel.is_set():
                    break
                with self.root(target) as (root, location):
                    if action != 'scan':
                        self.index.hash_group(ids, root, location=location, cancel=self.cancel)
                        continue
                    fs = storage_fs(root)
                    count = 0
                    for scope in scopes:
                        current = root
                        for part in filter(None, scope.split('/')):
                            current = os.path.join(current, part)
                            if fs.islink(current) or not fs.isdir(current):
                                raise ValueError('掃描範圍不存在或包含符號連結')
                        result = self.index.scan(root, location=location, scope=scope, cancel=self.cancel,
                                                 progress=lambda number, path: progress(count + number, path))
                        count += result['count']
                        if self.cancel.is_set():
                            break
            if action == 'scan' and not self.cancel.is_set():
                errors = []
                for item in self.roots():
                    if self.cancel.is_set():
                        break
                    try:
                        with self.root(item['id']) as (root, location):
                            self.index.sample_candidates(root, location=location, cancel=self.cancel)
                    except (OSError, ValueError):
                        errors.append(item['label'])
                if errors:
                    with self.lock:
                        self.status['error'] = '部分位置無法比對：' + '、'.join(errors)
            with self.lock:
                self.status['state'] = 'cancelled' if self.cancel.is_set() else 'completed'
        except Exception as exc:
            with self.lock:
                self.status.update(state='failed', error=str(exc))

    def task_delete(self, body, *, preview):
        from uav_downloader.daemon import duplicate_recycle
        task_id = body.get('task_id')
        if not isinstance(task_id, str) or not task_id or len(task_id) > 64 or self.task_manager is None:
            raise ValueError('下載任務無效')
        with self.task_manager.completed_smb_output(task_id) as (task, filename), nas._lock:
            current = nas.load_settings()
            if not current.get('enabled') or current.get('mode') != 'smb':
                raise ValueError('NAS 設定已變更，無法完整刪除')
            settings = task.nas_settings
            folder = settings.get('_subtitle_relative_path', '')
            relative = os.path.join(folder, filename)
            parts = relative.split(os.sep)
            expected = nas.public_destination(current) + '/' + '/'.join(quote(part, safe='') for part in parts)
            if (any(part in ('', '.', '..') or '\\' in part for part in parts)
                    or expected != nas.public_destination(settings, filename)):
                raise ValueError('NAS 設定已變更，無法完整刪除')
            credentials = None if preview else self.session_credentials(body.get('session'))
            with self.root('nas', credentials=credentials) as (root, location):
                row = self.index.published_copy(location, relative, task.url)
                if not row or (row['task_id'] and row['task_id'] != task_id):
                    raise ValueError('無法確認現有檔案由此任務建立')
                if not row['task_id']:
                    # Older tasks only stored the paths they created.
                    started = datetime.fromisoformat(task.created_at).timestamp()
                    completed = datetime.fromisoformat(task.updated_at).timestamp()
                    if (task.subtitles_only or not isinstance(task.files, DownloadFiles)
                            or os.path.join(task.dest, filename) not in task.files.published
                            or not started <= row['mtime_ns'] / 1_000_000_000 <= completed):
                        raise ValueError('無法確認現有檔案由此任務建立')
                if preview:
                    return duplicate_recycle.preview(self.index, row['id'], root, location=location)
                if body.get('id') != row['id']:
                    raise ValueError('影片已變更，請重新預覽')
                duplicate_recycle.delete_copy(self.index, row['id'], body.get('token'), root, location=location)
            try:
                self.task_manager.remove_task(task_id)
            except OSError:
                raise ValueError('檔案已永久刪除，紀錄儲存失敗，請再選「移除紀錄」') from None
            return {'success': True}

    def route(self, method, path, body):
        if method == 'GET' and path == '/api/duplicates/roots':
            return {'roots': self.roots()}
        if method == 'GET' and path == '/api/duplicates/status':
            with self.lock:
                return dict(self.status)
        if method == 'GET' and path == '/api/duplicates/groups':
            return {'groups': self.index.groups()}
        if method == 'POST' and path == '/api/duplicates/scan':
            return self.start('scan', body.get('root'), scopes=body.get('scopes', ['']))
        if method == 'POST' and path == '/api/duplicates/cancel':
            self.cancel.set()
            with self.lock:
                return dict(self.status)
        if method == 'POST' and path == '/api/duplicates/hash':
            ids = body.get('ids')
            if not isinstance(ids, list) or not ids or len(ids) > 500 or any(type(value) is not int for value in ids):
                raise ValueError('影片識別碼無效')
            return self.start('hash', body.get('root'), ids)
        if method == 'POST' and path == '/api/duplicates/lookup':
            urls = body.get('urls')
            if not isinstance(urls, list) or len(urls) > 500 or any(not isinstance(url, str) or len(url) > 4096 for url in urls):
                raise ValueError('影片網址無效')
            history = get_history_manager()
            try:
                root_ids = {root['label']: root['id'] for root in self.roots()}
            except (OSError, ValueError):
                root_ids = {}
            results = {}
            for url in urls:
                result = self.index.classify(url, config.get_resolution_pref(), self.open_location)
                for copy in result['matches']:
                    copy['root_id'] = root_ids.get(copy['location'])
                result['history'] = history.find_downloaded({'url': url}) is not None
                results[url] = result
            return {'matches': results}
        if method == 'POST' and path in ('/api/duplicates/play', '/api/duplicates/probe'):
            copy_id = body.get('id')
            if type(copy_id) is not int:
                raise ValueError('影片識別碼無效')
            row = self.index.get(copy_id)
            if not row or not row['available']:
                raise ValueError('影片不存在，請重新掃描')
            root_id = next((item['id'] for item in self.roots() if item['label'] == row['location']), None)
            with self.root(root_id) as (root, location):
                if path.endswith('/probe'):
                    return self.index.probe(copy_id, root, location=location)
                from uav_downloader.daemon.duplicate_recycle import _validated
                _, _, path, _ = _validated(self.index, copy_id, root, location)
                if location.startswith('smb://'):
                    settings = nas.load_settings()
                    source = self.files.register_smb(path, storage_root=root, nas_settings=settings)
                    locator = {'kind': 'smb', 'path': path, 'root': root,
                               'settings': self.files._nas_identity(settings)}
                else:
                    source = self.files.register(path, allowed_roots=[root])
                    locator = {'kind': 'local', 'path': path, 'root': root}
                with self.files._lock:
                    self.files._listed[source.video_id] = locator
                return {'video_id': source.video_id}
        if method == 'POST' and path == '/api/duplicates/login':
            return self.login(body)
        if method == 'POST' and path == '/api/duplicates/logout':
            token = body.get('session')
            with self.lock:
                if isinstance(token, str):
                    self.sessions.pop(token, None)
            return {'success': True}
        if method == 'GET' and path == '/api/duplicates/retention':
            from uav_downloader.daemon.duplicate_recycle import retention_days
            return {'days': retention_days()}
        if method == 'POST' and path in ('/api/duplicates/task-delete/preview', '/api/duplicates/task-delete'):
            return self.task_delete(body, preview=path.endswith('/preview'))
        if method == 'POST' and path in ('/api/duplicates/recycle/preview', '/api/duplicates/recycle', '/api/duplicates/restore', '/api/duplicates/recovery', '/api/duplicates/delete', '/api/duplicates/purge'):
            from uav_downloader.daemon import duplicate_recycle
            if path in ('/api/duplicates/recycle/preview', '/api/duplicates/recycle', '/api/duplicates/delete'):
                copy_id = body.get('id')
                if type(copy_id) is not int:
                    raise ValueError('影片識別碼無效')
                row = self.index.get(copy_id)
                if not row:
                    raise ValueError('影片副本不存在')
                root_id = next((item['id'] for item in self.roots() if item['label'] == row['location']), None)
            else:
                root_id = body.get('root')
            with nas._lock:
                credentials = self.session_credentials(body.get('session')) if path in ('/api/duplicates/recycle', '/api/duplicates/restore', '/api/duplicates/delete', '/api/duplicates/purge') else None
                with self.root(root_id, credentials=credentials) as (root, location):
                    if path.endswith('/preview'):
                        return duplicate_recycle.preview(self.index, copy_id, root, location=location,
                                                         open_location=self.open_location)
                    if path.endswith('/recycle'):
                        return duplicate_recycle.recycle(self.index, copy_id, body.get('token'), root, location=location)
                    if path.endswith('/restore'):
                        return duplicate_recycle.restore(self.index, body.get('operation_id'), root, location=location)
                    if path.endswith('/delete'):
                        return duplicate_recycle.delete_copy(self.index, copy_id, body.get('token'), root, location=location)
                    if path.endswith('/purge'):
                        duplicate_recycle.delete_recycled(root, body.get('operation_id'), location=location)
                        return {'success': True}
                    return {'records': duplicate_recycle.recovery_records(root, location=location)}
        raise ValueError('不支援的查重操作')
