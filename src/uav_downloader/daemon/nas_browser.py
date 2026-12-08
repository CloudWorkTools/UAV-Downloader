"""Read a directory within the configured NAS download location."""
import errno
import ntpath
import os
import stat
from contextlib import ExitStack, contextmanager

from uav_downloader.daemon import nas


class Unbrowsable(ValueError):
    pass


def _safe(info):
    return not stat.S_ISLNK(info.st_mode) and not (
        getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _valid_component(part):
    return (isinstance(part, str) and part and part not in ('.', '..')
            and len(part) <= 255 and not any(c in part for c in '/\\\x00:'))


@contextmanager
def _mounted_directory(root, path):
    with ExitStack() as stack:
        if os.open in os.supports_dir_fd and os.scandir in os.supports_fd and hasattr(os, 'O_NOFOLLOW'):
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            directory = os.open(root, flags)
            stack.callback(os.close, directory)
            for part in path:
                info = os.stat(part, dir_fd=directory, follow_symlinks=False)
                if not _safe(info) or not stat.S_ISDIR(info.st_mode):
                    raise Unbrowsable
                directory = os.open(part, flags, dir_fd=directory)
                stack.callback(os.close, directory)
        else:
            directory = root
            for part in path:
                directory = os.path.join(directory, part)
                info = os.stat(directory, follow_symlinks=False)
                if not _safe(info) or not stat.S_ISDIR(info.st_mode):
                    raise Unbrowsable
        with os.scandir(directory) as entries:
            yield entries


def _mounted_entries(settings, path):
    root = nas.direct_destination(settings)
    with _mounted_directory(root, path) as items:
        for item in items:
            info = item.stat(follow_symlinks=False)
            if _safe(info) and (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                yield item.name, stat.S_ISDIR(info.st_mode), info.st_size, info.st_mtime


def _smb_entries(settings, path):
    from smbclient._io import SMBDirectoryIO, SMBFileTransaction
    from smbclient._os import query_info
    from smbprotocol.file_info import FileAttributeTagInformation, FileInformationClass
    from smbprotocol.open import CreateOptions

    root = nas.smb_destination()
    with nas.open_smb_storage(settings, root, create_directory=False) as backend, ExitStack() as stack:
        share, subdirectory = ntpath.splitdrive(backend.root)
        directory = share
        expected_share = ntpath.normcase(share)
        # Retain ancestor handles without delete sharing while the child is enumerated.
        for part in ['', *filter(None, subdirectory.split('\\')), *path]:
            if part and part != part.rstrip('. '):
                raise Unbrowsable
            directory = ntpath.join(directory, part)
            handle = stack.enter_context(SMBDirectoryIO(
                directory, share_access='rw', create_options=CreateOptions.FILE_OPEN_REPARSE_POINT,
                **backend.options))
            if ntpath.normcase(handle.fd.tree_connect.share_name) != expected_share:
                raise Unbrowsable
            with SMBFileTransaction(handle) as tx:
                query_info(tx, FileAttributeTagInformation)
            if tx.results[0]['file_attributes'].get_value() & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise Unbrowsable

        for item in handle.query_directory('*', FileInformationClass.FILE_ID_FULL_DIRECTORY_INFORMATION):
            name = item['file_name'].get_value().decode('utf-16-le')
            attributes = item['file_attributes'].get_value()
            if not _valid_component(name) or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                continue
            yield (name, bool(attributes & stat.FILE_ATTRIBUTE_DIRECTORY), item['end_of_file'].get_value(),
                   item['last_write_time'].get_value().timestamp())
        if ntpath.normcase(handle.fd.tree_connect.share_name) != expected_share:
            raise Unbrowsable


def list_files(path):
    if not isinstance(path, list) or len(path) > 64 or not all(_valid_component(part) for part in path):
        return {'success': False, 'code': 'invalid_path', 'error': '資料夾路徑無效'}
    try:
        settings = nas.load_settings(secret=True)
        if not settings.get('enabled'):
            return {'success': False, 'code': 'disabled', 'error': '尚未啟用 NAS，請先完成連線設定'}
        read = _mounted_entries if settings.get('mode') == 'direct' else _smb_entries
        entries = [
            {'name': name, 'directory': directory, 'size': size, 'modified_at': modified}
            for name, directory, size, modified in read(settings, path)
        ]
        if nas.load_settings(secret=True) != settings:
            return {'success': False, 'code': 'changed', 'error': 'NAS 設定已變更，請重新讀取'}
        entries.sort(key=lambda item: (not item['directory'], item['name'].casefold(), item['name']))
        return {'success': True, 'entries': entries}
    except Unbrowsable:
        return {'success': False, 'code': 'invalid_path', 'error': '無法瀏覽此資料夾'}
    except (OSError, ValueError) as exc:
        if getattr(exc, 'errno', None) in (errno.ENOENT, errno.ENOTDIR):
            return {'success': False, 'code': 'missing', 'error': '找不到此資料夾，請返回上一層'}
        return {'success': False, 'code': 'unavailable', 'error': '無法讀取 NAS，請確認連線與讀取權限後重試'}
