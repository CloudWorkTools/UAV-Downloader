"""Safe recycling of indexed local video copies."""
import ctypes
import errno
import functools
import json
import os
import re
import sqlite3
import stat
import threading
import uuid
from datetime import datetime, timedelta, timezone
from contextlib import ExitStack, contextmanager, nullcontext

from uav_downloader.core.storage import storage_fs
from uav_downloader.daemon.download_files import VIDEO_EXTENSIONS

_condition = threading.Condition()
_active = 0
_recycling = False


def media_use(function):
    @functools.wraps(function)
    def wrapped(*args, **kwargs):
        global _active
        with _condition:
            while _recycling:
                _condition.wait()
            _active += 1
        try:
            return function(*args, **kwargs)
        finally:
            with _condition:
                _active -= 1
                _condition.notify_all()
    return wrapped


@contextmanager
def _exclusive():
    global _recycling
    with _condition:
        if _active or _recycling:
            raise ValueError('下載或字幕任務使用中，請稍後重試')
        _recycling = True
    try:
        yield
    finally:
        with _condition:
            _recycling = False
            _condition.notify_all()


def _identity(info):
    return [str(value) for value in (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)]


def _validated(index, copy_id, root, location):
    root = os.path.abspath(root)
    fs = storage_fs(root)
    row = index.get(copy_id)
    if not row or not row['available'] or row['location'] != (location or root):
        raise ValueError('影片副本不存在或不在允許的目錄')
    relative = row['relative_path']
    if not isinstance(relative, str) or os.path.isabs(relative) or any(p in ('', '.', '..') for p in relative.split(os.sep)):
        raise ValueError('影片路徑無效')
    current = root
    for part in relative.split(os.sep):
        current = os.path.join(current, part)
        if fs.islink(current) or getattr(fs.stat(current, follow_symlinks=False), 'st_reparse_tag', 0):
            raise ValueError('影片路徑不可經過符號連結')
    info = fs.stat(current, follow_symlinks=False)
    expected = [str(row[key]) for key in ('st_dev', 'st_ino', 'size', 'mtime_ns')]
    if expected[1] == '0' or not stat.S_ISREG(info.st_mode) or _identity(info) != expected:
        raise ValueError('影片已變更，請重新掃描')
    return root, row, current, expected


def _sidecar_pattern(stem):
    language = r'\.(?:ja|en|zh|zh-tw|zh-cn)'
    suffix = rf'(?:{language})?\.(?:srt|ass|ssa|vtt|jpg|jpeg|png|webp)|{language}\.uav-[a-z0-9_-]+\.srt|\.uav-subtitles\.json'
    return re.compile(re.escape(stem) + '(?:' + suffix + ')', re.I)


def _sidecars(fs, path):
    directory, name = os.path.split(path)
    stem = os.path.splitext(name)[0].casefold()
    names = fs.listdir(directory)
    if sum(os.path.splitext(item)[0].casefold() == stem and
           os.path.splitext(item)[1].casefold() in VIDEO_EXTENSIONS for item in names) != 1:
        return []
    longer_stems = [os.path.splitext(item)[0].casefold() for item in names
                    if os.path.splitext(item)[1].casefold() in VIDEO_EXTENSIONS
                    and os.path.splitext(item)[0].casefold().startswith(stem + '.')]
    pattern = _sidecar_pattern(stem)
    return sorted(item for item in names if
                  (pattern.fullmatch(item.casefold()) and
                   not any(item.casefold().startswith(other + '.') for other in longer_stems) and
                   not (longer_stems and os.path.splitext(item)[1].casefold() in {'.jpg', '.jpeg', '.png', '.webp'}) and
                   not fs.islink(os.path.join(directory, item)) and
                   fs.isfile(os.path.join(directory, item))))


def preview(index, copy_id, root, *, location=None, open_location=None):
    root, row, path, identity = _validated(index, copy_id, root, location)
    fs = storage_fs(path)
    other_copies = None
    candidates = {}
    safe_code = row['code'] and not any(marker in row['part'] for marker in ('sample', 'forced'))
    if safe_code:
        candidates.update((copy['id'], copy) for copy in index.lookup(row['code'])
                          if copy['part'] == row['part'])
    if row['sha256']:
        for group in index.groups():
            if group['kind'] == 'sha256' and group['key'] == row['sha256']:
                candidates.update((copy['id'], copy) for copy in group['files'])
    if safe_code or row['sha256']:
        other_copies = 0
        for copy in candidates.values():
            if copy['id'] == copy_id:
                continue
            try:
                if copy['location'] == row['location']:
                    context = nullcontext(root)
                elif open_location:
                    context = open_location(copy['location'])
                else:
                    raise ValueError('無法確認其他儲存位置')
                with context as copy_root:
                    _validated(index, copy['id'], copy_root, copy['location'])
                other_copies += 1
            except (OSError, ValueError):
                other_copies = None
                break
    names = _sidecars(fs, path)
    sidecars = [[name, _identity(fs.stat(os.path.join(os.path.dirname(path), name), follow_symlinks=False))]
                for name in names]
    return {'id': copy_id, 'path': row['path'], 'token': {'video': identity, 'sidecars': sidecars},
            'other_copies': other_copies,
            'sidecars': names, 'recycle_supported': fs.remote}


def _rename(source, target, *, source_fd=-100, target_fd=-100):
    libc = ctypes.CDLL(None, use_errno=True)
    rename = getattr(libc, 'renameat2', None)
    if rename is None:
        raise OSError(errno.ENOTSUP, '此系統無法安全重新命名')
    if rename(source_fd, os.fsencode(source), target_fd, os.fsencode(target), 1):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def _open_move_directory(stack, root, directory):
    if not hasattr(os, 'O_NOFOLLOW') or not hasattr(os, 'O_DIRECTORY'):
        raise ValueError('此系統無法安全搬移本機影片')
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    stack.callback(os.close, fd)
    for part in os.path.relpath(directory, root).split(os.sep):
        if part == '.':
            continue
        fd = os.open(part, flags, dir_fd=fd)
        stack.callback(os.close, fd)
    return fd


def move_batch_copy(index, copy_id, root, location, folder):
    with _exclusive(), index._lock, ExitStack() as stack:
        root, row, source, identity = _validated(index, copy_id, root, location)
        fs = storage_fs(root)
        directory = os.path.join(root, folder) if folder else root
        if fs.islink(root) or fs.islink(directory) or not fs.isdir(directory):
            raise ValueError('目的地已變更，請重新確認')
        if os.path.dirname(source) == directory:
            return 'already'
        files = [(os.path.basename(source), identity)]
        files.extend((name, _identity(fs.stat(os.path.join(os.path.dirname(source), name), follow_symlinks=False)))
                     for name in _sidecars(fs, source))
        moves = [(os.path.join(os.path.dirname(source), name), os.path.join(directory, name), expected)
                 for name, expected in files]
        stem = os.path.splitext(files[0][0])[0].casefold()
        overlaps = _sidecar_pattern(stem)
        for name in fs.listdir(directory):
            other, extension = os.path.splitext(name.casefold())
            related = extension in VIDEO_EXTENSIONS and (other == stem or other.startswith(stem + '.')
                                                         or stem.startswith(other + '.'))
            if related or overlaps.fullmatch(name.casefold()):
                raise ValueError('目的地已有同名影片或可能共用的附檔，已保留原檔')
        if any(fs.islink(target) or fs.exists(target) for _, target, _ in moves):
            raise ValueError('目的地已有同名影片或附檔，已保留原檔')

        directories = {}
        if not fs.remote:
            for path in (os.path.dirname(source), directory):
                directories[path] = _open_move_directory(stack, root, path)

        def rename(old, new, expected):
            if fs.remote:
                fs.rename_checked(old, new, expected)
            else:
                old_dir, old_name = os.path.split(old)
                new_dir, new_name = os.path.split(new)
                old_fd, new_fd = directories[old_dir], directories[new_dir]
                info = os.stat(old_name, dir_fd=old_fd, follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode) or _identity(info) != expected:
                    raise ValueError('影片或附檔已變更，請重新查重')
                _rename(old_name, new_name, source_fd=old_fd, target_fd=new_fd)

        moved = []
        unknown = False
        try:
            for old, new, expected in moves:
                try:
                    rename(old, new, expected)
                except OSError:
                    if fs.remote:
                        try:
                            if _identity(fs.stat(old, follow_symlinks=False)) != expected:
                                unknown = True
                        except FileNotFoundError:
                            try:
                                if _identity(fs.stat(new, follow_symlinks=False)) == expected:
                                    moved.append((old, new, expected))
                                else:
                                    unknown = True
                            except OSError:
                                unknown = True
                        except OSError:
                            unknown = True
                    raise
                moved.append((old, new, expected))
                if _identity(fs.stat(new, follow_symlinks=False)) != expected:
                    raise ValueError('搬移結果無法確認，請檢查來源及目的地')
            index.relocate(row, os.path.relpath(moves[0][1], root))
        except (OSError, ValueError, sqlite3.Error) as exc:
            rollback_failed = unknown
            for old, new, expected in reversed(moved):
                try:
                    rename(new, old, expected)
                except (OSError, ValueError):
                    rollback_failed = True
            if rollback_failed:
                raise ValueError('搬移中斷，部分檔案未能移回，請檢查來源及目的地') from exc
            if isinstance(exc, ValueError):
                raise
            raise ValueError('儲存位置無法完成搬移，請確認磁碟及檔案權限') from exc
        return 'moved'


def recycle(index, copy_id, token, root, *, location=None):
    with _exclusive():
        return _recycle_locked(index, copy_id, token, root, location=location)


def _recycle_locked(index, copy_id, token, root, *, location=None, auto_cleanup=True):
    root, row, source, identity = _validated(index, copy_id, root, location)
    if not storage_fs(root).remote:
        raise ValueError('本機儲存目前無法安全鎖定檔案，請勿回收')
    current = preview(index, copy_id, root, location=location)
    if token != current['token']:
        raise ValueError('影片或附檔已變更，請重新預覽')
    trash = os.path.join(root, '.uav-trash')
    fs = storage_fs(root)
    if fs.islink(trash):
        raise ValueError('回收目錄不可為符號連結')
    fs.makedirs(trash, exist_ok=True)
    operation = uuid.uuid4().hex
    folder = os.path.join(trash, operation)
    fs.makedirs(folder)
    record = {'id': copy_id, 'location': row['location'],
              'relative_path': row['relative_path'], 'identity': identity,
              'sidecars': token['sidecars'], 'created_at': datetime.now(timezone.utc).isoformat(),
              'complete': False, 'auto_cleanup': auto_cleanup}
    record_path = os.path.join(folder, 'record.json')
    with fs.open(record_path, 'x', encoding='utf-8') as out:
        json.dump(record, out, ensure_ascii=False)
        out.flush()
        if not fs.remote:
            os.fsync(out.fileno())
    _validated(index, copy_id, root, location)
    if fs.remote:
        fs.rename_checked(source, os.path.join(folder, 'video'), identity)
    else:
        _rename(source, os.path.join(folder, 'video'))
    index.mark_missing(copy_id)
    for number, (name, sidecar_identity) in enumerate(token['sidecars']):
        try:
            fs.rename_checked(os.path.join(os.path.dirname(source), name),
                              os.path.join(folder, f'sidecar-{number}'), sidecar_identity)
        except (ValueError, OSError) as exc:
            raise ValueError(f'附檔回收未完成，請從回收紀錄還原：{operation}') from exc
    record['complete'] = True
    temporary = os.path.join(folder, 'record-' + uuid.uuid4().hex + '.json')
    with fs.open(temporary, 'x', encoding='utf-8') as output:
        json.dump(record, output, ensure_ascii=False)
        output.flush()
    fs.replace(temporary, record_path)
    return {'operation_id': operation, 'path': row['path']}



def _read_record(fs, folder, root, location):
    with fs.open(os.path.join(folder, 'record.json'), 'r', encoding='utf-8') as src:
        record = json.load(src)
    if not isinstance(record, dict):
        raise ValueError('回收紀錄無效')
    relative = record.get('relative_path')
    sidecars = record.get('sidecars', [])
    def valid_identity(value):
        return isinstance(value, list) and len(value) == 4 and all(isinstance(item, str) and item.isascii() and item.isdigit() and len(item) <= 20 for item in value) and value[1] != '0'
    def valid_name(value):
        return (isinstance(value, str) and bool(value) and value not in ('.', '..')
                and not any(c in value for c in '/\\:*?"<>|') and not value.endswith((' ', '.'))
                and not re.fullmatch(r'(?i)(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?', value)
                and not any(ord(c) < 32 for c in value))
    if (record.get('location') != (location or root) or not isinstance(relative, str)
            or not all(valid_name(part) for part in relative.split('/'))
            or not valid_identity(record.get('identity')) or not isinstance(sidecars, list)
            or len(sidecars) > 1000):
        raise ValueError('回收紀錄路徑或身分無效')
    original_stem = os.path.splitext(os.path.basename(relative))[0]
    pattern = _sidecar_pattern(original_stem.casefold())
    names = []
    for item in sidecars:
        if (not isinstance(item, list) or len(item) != 2 or not valid_name(item[0])
                or not pattern.fullmatch(item[0].casefold()) or not valid_identity(item[1])):
            raise ValueError('回收附檔紀錄無效')
        names.append(item[0].casefold())
    if len(names) != len(set(names)):
        raise ValueError('回收附檔紀錄重複')
    restore_stem = record.get('restore_stem')
    if restore_stem is not None and (not valid_name(restore_stem) or
            not re.fullmatch(re.escape(original_stem) + r'(?: \(\d+\))?', restore_stem)):
        raise ValueError('還原檔名無效')
    return record


def restore(index, operation_id, root, *, location=None):
    if not isinstance(operation_id, str) or len(operation_id) != 32 or any(c not in '0123456789abcdef' for c in operation_id):
        raise ValueError('回收紀錄無效')
    root = os.path.abspath(root)
    fs = storage_fs(root)
    if not fs.remote:
        raise ValueError('本機儲存目前無法安全鎖定檔案，請勿還原')
    with _exclusive():
        folder = os.path.join(root, '.uav-trash', operation_id)
        if any(fs.islink(p) for p in (os.path.join(root, '.uav-trash'), folder)):
            raise ValueError('回收目錄不可為符號連結')
        record = _read_record(fs, folder, root, location)
        relative, sidecars = record['relative_path'], record.get('sidecars', [])
        directory = root
        for part in relative.split(os.sep)[:-1]:
            directory = os.path.join(directory, part)
            if fs.islink(directory) or not fs.isdir(directory):
                raise ValueError('原目錄不存在或包含符號連結')
        original_name = os.path.basename(relative)
        original_stem, video_ext = os.path.splitext(original_name)
        restore_stem = record.get('restore_stem')
        pending_names = ([restore_stem + video_ext] +
                         [restore_stem + name[len(original_stem):]
                          for i, (name, _identity_value) in enumerate(sidecars)
                          if fs.exists(os.path.join(folder, f'sidecar-{i}'))]) if restore_stem else []
        retry_name = (fs.exists(os.path.join(folder, 'video')) and
                      any(fs.exists(os.path.join(directory, name)) for name in pending_names))
        changed = False
        if restore_stem is None or retry_name:
            restore_stem = None
            for number in range(10000):
                candidate = original_stem if not number else f'{original_stem} ({number})'
                names = [candidate + video_ext] + [candidate + name[len(original_stem):]
                         for i, (name, _identity_value) in enumerate(record.get('sidecars', []))
                         if fs.exists(os.path.join(folder, f'sidecar-{i}'))]
                if not any(fs.exists(os.path.join(directory, name)) for name in names):
                    restore_stem = candidate
                    break
            if restore_stem is None:
                raise ValueError('無法建立還原檔名')
            record['restore_stem'] = restore_stem
            changed = True
        if record.get('auto_cleanup') is not False:
            record['auto_cleanup'] = False
            changed = True
        if changed:
            temporary = os.path.join(folder, 'record-' + uuid.uuid4().hex + '.json')
            with fs.open(temporary, 'x', encoding='utf-8') as output:
                json.dump(record, output, ensure_ascii=False)
                output.flush()
            fs.replace(temporary, os.path.join(folder, 'record.json'))
        if (not isinstance(restore_stem, str) or os.path.basename(restore_stem) != restore_stem
                or restore_stem in ('', '.', '..')):
            raise ValueError('還原檔名無效')
        entries = [('video', restore_stem + video_ext, record['identity'])]
        for number, (name, identity) in enumerate(record.get('sidecars', [])):
            if not isinstance(name, str) or name in ('', '.', '..') or os.path.basename(name) != name:
                raise ValueError('回收附檔紀錄無效')
            if not name.casefold().startswith(original_stem.casefold() + '.'):
                raise ValueError('回收附檔紀錄無效')
            entries.append((f'sidecar-{number}', restore_stem + name[len(original_stem):], identity))
        restored = []
        for stored, name, identity in entries:
            source = os.path.join(folder, stored)
            if not fs.exists(source):
                continue
            if _identity(fs.stat(source, follow_symlinks=False)) != identity:
                raise ValueError('回收檔案已變更')
            target = os.path.join(directory, name)
            fs.rename_checked(source, target, identity)
            if stored == 'video':
                index.record(target, root, location=record['location'])
            restored.append(target)
        if not restored:
            raise ValueError('回收紀錄沒有可還原檔案')
        return {'path': restored[0], 'paths': restored, 'operation_id': operation_id}



def recovery_records(root, *, location=None):
    root = os.path.abspath(root)
    trash = os.path.join(root, '.uav-trash')
    fs = storage_fs(root)
    if fs.islink(trash):
        raise ValueError('無法安全讀取回收目錄')
    if not fs.exists(trash):
        return []
    try:
        days = retention_days()
        retention_unknown = False
    except (OSError, ValueError):
        days = None
        retention_unknown = True
    records = []
    for operation in fs.listdir(trash):
        if len(operation) != 32 or any(c not in '0123456789abcdef' for c in operation):
            continue
        folder = os.path.join(trash, operation)
        if fs.islink(folder):
            continue
        try:
            with fs.open(os.path.join(folder, 'record.json'), 'r', encoding='utf-8') as stream:
                record = json.load(stream)
            if record.get('location') == (location or root) and any(
                    fs.isfile(os.path.join(folder, name)) for name in
                    ['video'] + [f'sidecar-{i}' for i in range(len(record.get('sidecars', [])))]):
                created = record.get('created_at')
                expires = None
                try:
                    timestamp = datetime.fromisoformat(created)
                    if timestamp.tzinfo and record.get('complete') is True and record.get('auto_cleanup') is True and days is not None:
                        expires = (timestamp.astimezone(timezone.utc) + timedelta(days=days)).isoformat()
                except (TypeError, ValueError, OverflowError):
                    pass
                records.append({'operation_id': operation, 'relative_path': record['relative_path'],
                                'created_at': created, 'expires_at': expires,
                                'retention_unknown': bool(retention_unknown and created and record.get('complete') is True and record.get('auto_cleanup') is True),
                                'sidecars': [item[0] for item in record.get('sidecars', [])],
                                'complete': record.get('complete') is True})
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return records


def retention_days():
    from uav_downloader.daemon import nas
    try:
        with (nas._directory() / 'recycle-retention.json').open(encoding='utf-8') as source:
            value = json.load(source)
    except FileNotFoundError:
        return 7
    if value == {'mode': 'manual'}:
        return None
    if value == {'mode': '7'}:
        return 7
    raise ValueError('回收保留設定無效')


def delete_recycled(root, operation_id, *, location=None, expired_only=False, now=None):
    if not isinstance(operation_id, str) or len(operation_id) != 32 or any(c not in '0123456789abcdef' for c in operation_id):
        raise ValueError('回收紀錄無效')
    root = os.path.abspath(root)
    fs = storage_fs(root)
    if not fs.remote:
        raise ValueError('此儲存位置不支援安全刪除')
    with _exclusive():
        return _delete_recycled_locked(root, operation_id, location=location, expired_only=expired_only, now=now)


def _delete_recycled_locked(root, operation_id, *, location=None, expired_only=False, now=None):
    fs = storage_fs(root)
    folder = os.path.join(root, '.uav-trash', operation_id)
    for path in (os.path.join(root, '.uav-trash'), folder):
        if fs.islink(path) or getattr(fs.stat(path, follow_symlinks=False), 'st_reparse_tag', 0):
            raise ValueError('回收目錄不可經過符號連結')
    record = _read_record(fs, folder, root, location)
    if expired_only:
        days = retention_days()
        if days is None or record.get('complete') is not True or record.get('auto_cleanup') is not True:
            return False
        try:
            created = datetime.fromisoformat(record.get('created_at'))
            current = now or datetime.now(timezone.utc)
            if created.tzinfo is None or current.tzinfo is None or current < created + timedelta(days=days):
                return False
        except (ValueError, TypeError, OverflowError):
            return False
    entries = [('video', record['identity'])] + [
        (f'sidecar-{number}', item[1]) for number, item in enumerate(record.get('sidecars', []))]
    for name, identity in entries:
        path = os.path.join(folder, name)
        if fs.exists(path):
            fs.delete_checked(path, identity)
            if fs.exists(path):
                raise ValueError('刪除結果無法確認，請重新檢查')
    return True


def delete_copy(index, copy_id, token, root, *, location=None):
    with _exclusive():
        result = _recycle_locked(index, copy_id, token, root, location=location, auto_cleanup=False)
        try:
            _delete_recycled_locked(os.path.abspath(root), result['operation_id'], location=location)
        except (OSError, ValueError) as exc:
            raise ValueError(f"永久刪除未完成，請檢查回收紀錄：{result['operation_id']}") from exc
        return result
