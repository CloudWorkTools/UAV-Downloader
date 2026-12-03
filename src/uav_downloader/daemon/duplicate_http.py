"""Background duplicate scans over configured storage roots."""
import os
import threading
import hmac
from contextlib import contextmanager

from uav_downloader.core import config
from uav_downloader.core.storage import storage_fs
from uav_downloader.core.history import get_history_manager
from uav_downloader.daemon import nas


class DuplicateService:
    def __init__(self, index, files):
        self.index = index
        self.files = files
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.status = {'state': 'idle', 'count': 0, 'path': '', 'error': ''}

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
    def root(self, root_id):
        roots = {root['id']: root['label'] for root in self.roots()}
        if root_id not in roots:
            raise ValueError('掃描範圍不存在，請重新選擇')
        location = roots[root_id]
        if location.startswith('smb://'):
            settings = nas.load_settings(secret=True)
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

    def start(self, action, root_id, ids=None, scopes=None):
        with self.lock:
            if self.status['state'] == 'running':
                return dict(self.status)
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
            results = {}
            for url in urls:
                result = self.index.classify(url, config.get_resolution_pref(), self.open_location)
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
        if method == 'POST' and path in ('/api/duplicates/recycle', '/api/duplicates/restore'):
            expected = os.environ.get('UAV_RECYCLE_ADMIN_TOKEN', '')
            supplied = body.get('admin_token')
            if not expected or not isinstance(supplied, str) or not hmac.compare_digest(expected.encode(), supplied.encode()):
                raise PermissionError('回收管理權限驗證失敗，或尚未設定管理權杖')
        if method == 'POST' and path in ('/api/duplicates/recycle/preview', '/api/duplicates/recycle', '/api/duplicates/restore', '/api/duplicates/recovery'):
            from uav_downloader.daemon import duplicate_recycle
            if path in ('/api/duplicates/recycle/preview', '/api/duplicates/recycle'):
                copy_id = body.get('id')
                if type(copy_id) is not int:
                    raise ValueError('影片識別碼無效')
                row = self.index.get(copy_id)
                if not row:
                    raise ValueError('影片副本不存在')
                root_id = next((item['id'] for item in self.roots() if item['label'] == row['location']), None)
            else:
                root_id = body.get('root')
            with self.root(root_id) as (root, location):
                if path.endswith('/preview'):
                    return duplicate_recycle.preview(self.index, copy_id, root, location=location,
                                                     open_location=self.open_location)
                if path.endswith('/recycle'):
                    return duplicate_recycle.recycle(self.index, copy_id, body.get('token'), root, location=location)
                if path.endswith('/restore'):
                    return duplicate_recycle.restore(self.index, body.get('operation_id'), root, location=location)
                return {'records': duplicate_recycle.recovery_records(root, location=location)}
        raise ValueError('不支援的查重操作')
