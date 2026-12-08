"""Persistent, read-only inventory of video copies on storage roots."""
import hashlib
import json
import math
import os
import re
import sqlite3
import stat
import shutil
import subprocess
import threading
import time
import unicodedata
from collections import defaultdict
from contextlib import nullcontext
from urllib.parse import quote

from uav_downloader.core.storage import storage_fs
from uav_downloader.core.video_identity import canonical_code, url_slug
from uav_downloader.daemon.download_files import FORCE_MERGE_PREFIX, VIDEO_EXTENSIONS

_SAMPLE_SIZE = 64 * 1024


def _part(name):
    text = os.path.splitext(name)[0].casefold()
    markers = []
    if FORCE_MERGE_PREFIX in name:
        markers.append('forced')
    if re.search(r'樣片|样片|sample|trailer|preview', text):
        markers.append('sample')
    match = re.search(r'(?:\b(?:cd|disc|disk|part|pt)[\s._-]*(\d+)|第\s*([一二三四五六七八九十\d]+)\s*[集部篇]|(?<![上中下])[上中下]集)', text, re.I)
    if match:
        markers.append(match.group(0).replace(' ', '').casefold())
    return '+'.join(markers)


def _signature(fs, path):
    stat = fs.stat(path)
    return (stat.st_size, getattr(stat, 'st_mtime_ns', int(stat.st_mtime * 1_000_000_000)),
            getattr(stat, 'st_dev', 0), getattr(stat, 'st_ino', 0))


def _display(location, relative):
    if location.startswith('smb://'):
        return location.rstrip('/') + '/' + '/'.join(quote(part, safe='') for part in relative.split(os.sep))
    return os.path.join(location, relative)


class DuplicateIndex:
    def __init__(self, db_path):
        self.db_path = os.fspath(db_path)
        os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
        self._lock = threading.RLock()
        with self._connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS copies (
                id INTEGER PRIMARY KEY, location TEXT NOT NULL, relative_path TEXT NOT NULL,
                code TEXT NOT NULL, part TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
                available INTEGER NOT NULL, checked REAL NOT NULL, source TEXT NOT NULL DEFAULT '',
                st_dev TEXT NOT NULL DEFAULT '0', st_ino TEXT NOT NULL DEFAULT '0', resolution TEXT NOT NULL DEFAULT '',
                duration_seconds REAL, width INTEGER, height INTEGER,
                sample_hash TEXT, sha256 TEXT, UNIQUE(location, relative_path))''')
            if 'resolution' not in {row['name'] for row in db.execute('PRAGMA table_info(copies)')}:
                db.execute("ALTER TABLE copies ADD COLUMN resolution TEXT NOT NULL DEFAULT ''")
            columns = {row['name'] for row in db.execute('PRAGMA table_info(copies)')}
            for field, kind in [('duration_seconds', 'REAL'), ('width', 'INTEGER'), ('height', 'INTEGER'),
                                ('task_id', "TEXT NOT NULL DEFAULT ''")]:
                if field not in columns:
                    db.execute(f'ALTER TABLE copies ADD COLUMN {field} {kind}')
            db.execute('CREATE INDEX IF NOT EXISTS copies_code ON copies(code, available)')
            db.execute('CREATE INDEX IF NOT EXISTS copies_size ON copies(size, available)')
            db.execute('CREATE TABLE IF NOT EXISTS moved_origins (path TEXT, source TEXT, PRIMARY KEY(path, source))')
            db.execute('CREATE TABLE IF NOT EXISTS sync_success (location TEXT PRIMARY KEY, checked REAL NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS sync_alias (configured TEXT PRIMARY KEY, location TEXT NOT NULL)')

    def _connect(self):
        db = sqlite3.connect(self.db_path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _row(row):
        value = dict(row)
        value['available'] = bool(value['available'])
        value['st_dev'], value['st_ino'] = int(value['st_dev']), int(value['st_ino'])
        value['path'] = _display(value['location'], value['relative_path'])
        return value

    def record(self, path, root, source='', *, location=None, relative_prefix='', resolution='', task_id=''):
        root, path = os.path.abspath(root), os.path.abspath(path)
        if os.path.commonpath((root, path)) != root or path == root:
            raise ValueError('影片不在指定根目錄內')
        fs = storage_fs(path)
        if fs.islink(path) or not fs.isfile(path):
            raise ValueError('影片不存在或為符號連結')
        size, mtime, dev, ino = _signature(fs, path)
        relative = os.path.join(relative_prefix, os.path.relpath(path, root)) if relative_prefix else os.path.relpath(path, root)
        if os.path.isabs(relative) or '..' in relative.split(os.sep):
            raise ValueError('影片相對路徑無效')
        location = location or root
        with self._lock, self._connect() as db:
            self._record_metadata(db, location, relative, (size, mtime, dev, ino), source, resolution, task_id)

    def _record_metadata(self, db, location, relative, signature, source='', resolution='', task_id=''):
        size, mtime, dev, ino = signature
        db.execute('''INSERT INTO copies(location,relative_path,code,part,size,mtime_ns,available,checked,source,st_dev,st_ino,resolution,task_id)
                VALUES(?,?,?,?,?,?,1,?,?,?,?,?,?) ON CONFLICT(location,relative_path) DO UPDATE SET
                code=excluded.code,part=excluded.part,
                sample_hash=CASE WHEN copies.size=excluded.size AND copies.mtime_ns=excluded.mtime_ns AND copies.st_dev=excluded.st_dev AND copies.st_ino=excluded.st_ino THEN copies.sample_hash END,
                sha256=CASE WHEN copies.size=excluded.size AND copies.mtime_ns=excluded.mtime_ns AND copies.st_dev=excluded.st_dev AND copies.st_ino=excluded.st_ino THEN copies.sha256 END,
                duration_seconds=CASE WHEN copies.size=excluded.size AND copies.mtime_ns=excluded.mtime_ns AND copies.st_dev=excluded.st_dev AND copies.st_ino=excluded.st_ino THEN copies.duration_seconds END,
                width=CASE WHEN copies.size=excluded.size AND copies.mtime_ns=excluded.mtime_ns AND copies.st_dev=excluded.st_dev AND copies.st_ino=excluded.st_ino THEN copies.width END,
                height=CASE WHEN copies.size=excluded.size AND copies.mtime_ns=excluded.mtime_ns AND copies.st_dev=excluded.st_dev AND copies.st_ino=excluded.st_ino THEN copies.height END,
                size=excluded.size,mtime_ns=excluded.mtime_ns,st_dev=excluded.st_dev,st_ino=excluded.st_ino,available=1,checked=excluded.checked,
                source=CASE WHEN excluded.source != '' THEN excluded.source WHEN copies.size=excluded.size AND copies.mtime_ns=excluded.mtime_ns AND copies.st_dev=excluded.st_dev AND copies.st_ino=excluded.st_ino THEN copies.source ELSE '' END,
                task_id=CASE WHEN excluded.source != '' THEN excluded.task_id WHEN copies.size=excluded.size AND copies.mtime_ns=excluded.mtime_ns AND copies.st_dev=excluded.st_dev AND copies.st_ino=excluded.st_ino THEN copies.task_id ELSE '' END,
                resolution=CASE WHEN excluded.source != '' THEN excluded.resolution WHEN copies.size=excluded.size AND copies.mtime_ns=excluded.mtime_ns AND copies.st_dev=excluded.st_dev AND copies.st_ino=excluded.st_ino THEN copies.resolution ELSE '' END''',
                (location, relative, canonical_code(os.path.basename(relative)), _part(os.path.basename(relative)), size, mtime, time.time(), source, str(dev), str(ino), resolution or '', task_id))
        if source:
            db.execute('DELETE FROM moved_origins WHERE path=? AND source=?',
                       (_display(location, relative), source))

    def scan(self, root, *, location=None, scope='', cancel=None, progress=None):
        root = os.path.abspath(root)
        location = location or root
        if os.path.isabs(scope) or '..' in scope.split(os.sep):
            raise ValueError('掃描範圍無效')
        scope = os.path.normpath(scope) if scope else ''
        fs = storage_fs(root)
        baseline = self._rows('SELECT * FROM copies WHERE location=? AND available=1', (location,))
        seen = set()
        pending = [os.path.join(root, scope)]
        count = 0
        while pending:
            if cancel and cancel.is_set():
                return {'cancelled': True, 'count': count}
            directory = pending.pop()
            for name in fs.listdir(directory):
                if cancel and cancel.is_set():
                    return {'cancelled': True, 'count': count}
                if name.casefold().startswith(('.uav-', '.trash', '@eadir', '$recycle.bin')):
                    continue
                path = os.path.join(directory, name)
                if fs.islink(path):
                    continue
                if fs.isdir(path):
                    pending.append(path)
                elif os.path.splitext(name)[1].casefold() in VIDEO_EXTENSIONS and fs.isfile(path):
                    self.record(path, root, location=location)
                    seen.add(os.path.relpath(path, root))
                    count += 1
                    if progress:
                        progress(count, path)
        if cancel and cancel.is_set():
            return {'cancelled': True, 'count': count}
        self._sample_candidates(root, location, cancel)
        if cancel and cancel.is_set():
            return {'cancelled': True, 'count': count}
        with self._lock, self._connect() as db:
            for row in baseline:
                if (not scope or row['relative_path'].startswith(scope + os.sep)) and row['relative_path'] not in seen:
                    db.execute('UPDATE copies SET available=0 WHERE id=? AND checked=?', (row['id'], row['checked']))
        return {'cancelled': False, 'count': count}

    def last_sync(self, location):
        with self._lock, self._connect() as db:
            row = db.execute('SELECT checked FROM sync_success WHERE location=?', (location,)).fetchone()
            return row['checked'] if row else None

    def sync_location(self, configured):
        with self._lock, self._connect() as db:
            row = db.execute('SELECT location FROM sync_alias WHERE configured=?', (configured,)).fetchone()
            return row['location'] if row else configured

    @staticmethod
    def _sync_entries(fs, root, directory):
        from uav_downloader.daemon.nas_browser import _mounted_directory, _safe, _smb_items

        parts = [] if directory == root else os.path.relpath(directory, root).split(os.sep)
        if fs.remote:
            for name, attributes, _ in _smb_items(fs, parts):
                if attributes & stat.FILE_ATTRIBUTE_DIRECTORY:
                    yield name, None
                elif os.path.splitext(name)[1].casefold() in VIDEO_EXTENSIONS:
                    info = fs.stat(os.path.join(directory, name), follow_symlinks=False)
                    if _safe(info) and stat.S_ISREG(info.st_mode):
                        yield name, info
        else:
            with _mounted_directory(root, parts) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        if _safe(entry.stat(follow_symlinks=False)):
                            yield entry.name, None
                    elif os.path.splitext(entry.name)[1].casefold() in VIDEO_EXTENSIONS:
                        info = entry.stat(follow_symlinks=False)
                        if _safe(info) and stat.S_ISREG(info.st_mode):
                            yield entry.name, info

    def sync_metadata(self, root, location, *, cancel=None, progress=None, validate=None, final_guard=None, alias=None):
        root = os.path.abspath(root)
        fs = storage_fs(root)
        baseline = {row['relative_path']: row['checked'] for row in self._rows(
            'SELECT * FROM copies WHERE location=?', (location,))}
        pending, found = [root], {}
        while pending:
            if cancel and cancel.is_set():
                return {'cancelled': True, 'count': len(found)}
            directory = pending.pop()
            for name, info in self._sync_entries(fs, root, directory):
                if cancel and cancel.is_set():
                    return {'cancelled': True, 'count': len(found)}
                if name.casefold().startswith(('.uav-', '.trash', '@eadir', '$recycle.bin')):
                    continue
                path = os.path.join(directory, name)
                if info is None:
                    pending.append(path)
                else:
                    found[os.path.relpath(path, root)] = (
                        info.st_size, getattr(info, 'st_mtime_ns', int(info.st_mtime * 1_000_000_000)),
                        getattr(info, 'st_dev', 0), getattr(info, 'st_ino', 0))
                    if progress:
                        progress(len(found))
        with final_guard or nullcontext(), self._lock, self._connect() as db:
            if (cancel and cancel.is_set()) or (validate and not validate()):
                return {'cancelled': True, 'count': len(found)}
            current = {row['relative_path']: row['checked'] for row in db.execute(
                'SELECT relative_path,checked FROM copies WHERE location=?', (location,))}
            for relative, signature in found.items():
                if current.get(relative) == baseline.get(relative):
                    self._record_metadata(db, location, relative, signature)
            for relative, checked in baseline.items():
                if relative not in found:
                    db.execute('UPDATE copies SET available=0 WHERE location=? AND relative_path=? AND checked=?',
                               (location, relative, checked))
            completed = time.time()
            db.execute('INSERT OR REPLACE INTO sync_success(location,checked) VALUES(?,?)', (location, completed))
            if alias:
                db.execute('INSERT OR REPLACE INTO sync_alias(configured,location) VALUES(?,?)', (alias, location))
        return {'cancelled': False, 'count': len(found), 'last_success_at': completed}

    def _rows(self, sql, args=()):
        with self._lock, self._connect() as db:
            return [self._row(row) for row in db.execute(sql, args)]

    def get(self, copy_id):
        rows = self._rows('SELECT * FROM copies WHERE id=?', (copy_id,))
        return rows[0] if rows else None

    def published_copy(self, location, relative, source):
        rows = self._rows('SELECT * FROM copies WHERE location=? AND relative_path=? AND source=? AND available=1',
                          (location, relative, source))
        return rows[0] if rows else None

    def task_output_ids(self):
        with self._lock, self._connect() as db:
            return {row['task_id'] for row in db.execute(
                "SELECT DISTINCT task_id FROM copies WHERE task_id != '' AND available=1")}

    def mark_missing(self, copy_id):
        with self._lock, self._connect() as db:
            db.execute('UPDATE copies SET available=0, checked=? WHERE id=?', (time.time(), copy_id))

    def relocate(self, row, relative):
        with self._lock, self._connect() as db:
            db.execute('DELETE FROM copies WHERE location=? AND relative_path=? AND id!=?',
                       (row['location'], relative, row['id']))
            updated = db.execute('UPDATE copies SET relative_path=?, checked=? WHERE id=? AND relative_path=?',
                                 (relative, time.time(), row['id'], row['relative_path']))
            if updated.rowcount != 1:
                raise ValueError('影片索引已變更，請重新查重')
            if row['location'].startswith('smb://'):
                db.execute('DELETE FROM moved_origins WHERE path=? AND source=?',
                           (_display(row['location'], relative), row['source']))
                db.execute('INSERT OR IGNORE INTO moved_origins VALUES (?, ?)', (row['path'], row['source']))

    def moved_origins(self):
        with self._lock, self._connect() as db:
            return {tuple(row) for row in db.execute('SELECT path, source FROM moved_origins')}

    def search_library(self, location, query, limit=100):
        normalize = lambda value: unicodedata.normalize('NFKC', value).casefold()
        words = normalize(query).split()
        clauses = ['location=?', 'available=1']
        args = [location]
        for word in words:
            clauses.append('(instr(normalize(relative_path), ?) > 0 OR instr(normalize(code), ?) > 0)')
            args.extend((word, word))
        args.append(limit + 1)
        with self._lock, self._connect() as db:
            db.create_function('normalize', 1, normalize)
            return [self._row(row) for row in db.execute(
                'SELECT * FROM copies WHERE ' + ' AND '.join(clauses)
                + ' ORDER BY relative_path LIMIT ?', args)]

    def lookup(self, code):
        code = canonical_code(code) or str(code or '').casefold()
        if not code:
            return []
        return self._rows('SELECT * FROM copies WHERE code=? AND available=1 ORDER BY location,relative_path', (code,))

    def classify(self, url, resolution, open_root):
        code = canonical_code(url_slug(url))
        matches = self._rows('SELECT * FROM copies WHERE source=? OR (code != \'\' AND code=?) ORDER BY location,relative_path', (url, code))
        skip = False
        for row in matches:
            row['confirmed'] = False
            try:
                if not row['available']:
                    continue
                with open_root(row['location']) as root:
                    fs = storage_fs(root)
                    path = root
                    for component in row['relative_path'].split(os.sep):
                        if component in ('', '.', '..'):
                            raise ValueError('影片路徑無效')
                        path = os.path.join(path, component)
                        if fs.islink(path):
                            raise ValueError('影片路徑包含符號連結')
                    expected = (row['size'], row['mtime_ns'], row['st_dev'], row['st_ino'])
                    row['confirmed'] = fs.isfile(path) and _signature(fs, path) == expected
            except (OSError, ValueError):
                pass
            if (row['confirmed'] and not row['part'] and row['source'] == url
                    and resolution in ('1080', '720', '480', '360')
                    and row['resolution'] == resolution and row['height'] == int(resolution)):
                identity = [row[key] for key in ('id', 'location', 'relative_path', 'size', 'mtime_ns', 'st_dev', 'st_ino')]
                row['move_key'] = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
                skip = True
        return {'matches': matches, 'skip': skip}

    def probe(self, copy_id, root, *, location=None):
        root = os.path.abspath(root)
        row = self.get(copy_id)
        if not row or not row['available'] or row['location'] != (location or root):
            raise ValueError('影片不存在，請重新掃描')
        fs = storage_fs(root)
        path = root
        for component in row['relative_path'].split(os.sep):
            if component in ('', '.', '..'):
                raise ValueError('影片路徑無效')
            path = os.path.join(path, component)
            if fs.islink(path):
                raise ValueError('影片路徑包含符號連結')
        expected = (row['size'], row['mtime_ns'], row['st_dev'], row['st_ino'])
        if not fs.isfile(path) or _signature(fs, path) != expected:
            raise ValueError('影片已變更，請重新掃描')
        duration, width, height = None, None, None
        executable = shutil.which('ffprobe')
        if executable:
            try:
                with fs.media_source(path) as source:
                    protocols = 'http,tcp' if fs.remote else 'file'
                    result = subprocess.run([executable, '-v', 'error', '-protocol_whitelist', protocols,
                        '-show_entries', 'format=duration:stream=codec_type,width,height',
                        '-of', 'json', source], capture_output=True, timeout=20, check=True)
                parsed = json.loads(result.stdout)
                candidate = float(parsed.get('format', {}).get('duration', 0))
                if math.isfinite(candidate) and candidate > 0:
                    duration = candidate
                for stream in parsed.get('streams', []):
                    if stream.get('codec_type') == 'video':
                        w, h = stream.get('width'), stream.get('height')
                        if type(w) is int and type(h) is int and 0 < w <= 65536 and 0 < h <= 65536:
                            width, height = w, h
                            break
            except (OSError, ValueError, TypeError, subprocess.SubprocessError):
                pass
        if fs.islink(path) or _signature(fs, path) != expected:
            self._invalidate_hashes(row)
            raise ValueError('影片已變更，請重新掃描')
        with self._lock, self._connect() as db:
            db.execute('UPDATE copies SET duration_seconds=?,width=?,height=? WHERE id=? AND size=? AND mtime_ns=? AND st_dev=? AND st_ino=? AND available=1',
                       (duration, width, height, row['id'], row['size'], row['mtime_ns'], str(row['st_dev']), str(row['st_ino'])))
        return {'duration_seconds': duration, 'width': width, 'height': height}

    def _digest(self, row, root, *, full, cancel):
        path = os.path.join(root, row['relative_path'])
        fs = storage_fs(path)
        expected = (row['size'], row['mtime_ns'], row['st_dev'], row['st_ino'])
        if fs.islink(path) or _signature(fs, path) != expected:
            self._invalidate_hashes(row)
            return None
        digest = hashlib.sha256()
        with fs.open(path, 'rb') as stream:
            if full:
                while True:
                    if cancel and cancel.is_set():
                        return None
                    chunk = stream.read(1024 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
            else:
                for offset in sorted({0, max(0, row['size'] // 2 - _SAMPLE_SIZE // 2), max(0, row['size'] - _SAMPLE_SIZE)}):
                    if cancel and cancel.is_set():
                        return None
                    stream.seek(offset)
                    digest.update(stream.read(_SAMPLE_SIZE))
        if fs.islink(path) or _signature(fs, path) != expected:
            self._invalidate_hashes(row)
            return None
        return digest.hexdigest()

    def sample_candidates(self, root, *, location=None, cancel=None):
        root = os.path.abspath(root)
        self._sample_candidates(root, location or root, cancel)

    def _sample_candidates(self, root, location, cancel):
        rows = self._rows('''SELECT * FROM copies WHERE available=1 AND size IN
            (SELECT size FROM copies WHERE available=1 GROUP BY size HAVING COUNT(*)>1)''')
        for row in rows:
            if cancel and cancel.is_set():
                return
            if row['location'] != location or row['sample_hash']:
                continue
            try:
                value = self._digest(row, root, full=False, cancel=cancel)
            except OSError:
                continue
            if value:
                self._save_hash(row, 'sample_hash', value)

    def _invalidate_hashes(self, row):
        with self._lock, self._connect() as db:
            db.execute('UPDATE copies SET sample_hash=NULL,sha256=NULL WHERE id=? AND size=? AND mtime_ns=? AND st_dev=? AND st_ino=?',
                       (row['id'], row['size'], row['mtime_ns'], str(row['st_dev']), str(row['st_ino'])))

    def _save_hash(self, row, field, value):
        with self._lock, self._connect() as db:
            db.execute(f'UPDATE copies SET {field}=? WHERE id=? AND size=? AND mtime_ns=? AND st_dev=? AND st_ino=? AND available=1',
                       (value, row['id'], row['size'], row['mtime_ns'], str(row['st_dev']), str(row['st_ino'])))

    def hash_group(self, ids, root, *, location=None, cancel=None):
        root = os.path.abspath(root)
        location = location or root
        rows = self._rows('SELECT * FROM copies WHERE location=? AND available=1', (location,))
        ids = set(ids)
        result = []
        for row in rows:
            if row['id'] not in ids or (cancel and cancel.is_set()):
                continue
            try:
                value = self._digest(row, root, full=True, cancel=cancel)
            except OSError:
                self._invalidate_hashes(row)
                value = None
            if value:
                self._save_hash(row, 'sha256', value)
            result.append({'id': row['id'], 'sha256': value})
        return result

    def groups(self):
        rows = self._rows('SELECT * FROM copies WHERE available=1 ORDER BY location,relative_path')
        groups = []
        for kind, field in [('code', 'code'), ('sample', 'sample_hash'), ('sha256', 'sha256')]:
            grouped = defaultdict(list)
            for row in rows:
                key = row[field]
                if key:
                    grouped[(key, row['part']) if kind == 'code' else (key, row['size'])].append(row)
            for key, files in grouped.items():
                if len(files) > 1:
                    groups.append({'kind': kind, 'key': key[0], 'files': files})
        return groups
