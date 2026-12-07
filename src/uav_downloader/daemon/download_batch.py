"""Preview and confirm one batch's destination without changing preferences."""
import os
import re
import sqlite3
import uuid
from contextlib import ExitStack, nullcontext
from datetime import datetime

from uav_downloader.core import config
from uav_downloader.core.storage import storage_fs
from uav_downloader.daemon import nas


def folder_name(value):
    if not isinstance(value, str) or len(value) > 1000:
        raise ValueError('資料夾名稱無效')
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', value).strip().rstrip('. ')[:100]
    if not value or value in ('.', '..'):
        value = '下載_' + datetime.now().strftime('%Y%m%d')
    if re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', value):
        value = '_' + value
    return value


def destination(manager, body, *, commit=False):
    mode = body.get('storage', 'query')
    policy = body.get('policy', 'new')
    naming = body.get('naming', 'date')
    if mode not in ('query', 'settings') or policy not in ('new', 'merge', 'overwrite') or naming not in ('date', 'number', 'custom'):
        raise ValueError('不支援的資料夾選項')
    name = folder_name(body.get('name', '')) if mode == 'query' else ''
    settings = nas.load_settings(secret=True)
    base = os.path.abspath(config._load_prefs().get('download_dir') or os.environ.get('DOWNLOAD_DIR') or 'download')
    if settings.get('enabled') and settings.get('mode') == 'direct':
        base = nas.direct_destination(settings)
    remote = settings.get('enabled') and settings.get('mode') in ('smb', 'upload')
    with ExitStack() as stack:
        root = base
        if remote:
            root = nas.smb_destination()
            # Register the backend without creating folders during preview.
            from uav_downloader.core.smb_storage import SmbStorage
            from uav_downloader.core.storage import registered_storage
            backend = SmbStorage(settings, root)
            stack.callback(backend.close)
            stack.enter_context(registered_storage(root, backend))
        filesystem = storage_fs(root)
        target = os.path.join(root, name) if name else root
        exists = filesystem.exists(target)
        if filesystem.islink(target):
            raise ValueError('資料夾不可使用符號連結')
        if exists and not filesystem.isdir(target):
            raise ValueError('此名稱已被檔案使用，請修改資料夾名稱')
        original_exists = exists
        if name and exists and policy == 'new' and naming != 'custom':
            stem = name + ('_' + datetime.now().strftime('%Y%m%d') if naming == 'date' else '')
            candidate = stem if naming == 'date' else stem + '_2'
            number = 2 if naming == 'date' else 3
            while filesystem.exists(os.path.join(root, candidate)):
                candidate = stem + '_' + str(number)
                number += 1
            name, target = candidate, os.path.join(root, candidate)
        final_settings = dict(settings)
        if name and remote:
            final_settings['directory'] = '/'.join(filter(None, [settings.get('directory', '').replace('\\', '/'), name]))
            # Keep the user-selected base and the exact batch locator separate.
            # The subtitle hook compares account/share identity against current
            # settings, then maps the completed video using this stored locator.
            final_settings['_subtitle_base_directory'] = settings.get('directory', '')
            final_settings['_subtitle_relative_path'] = name
        if name and settings.get('enabled') and settings.get('mode') == 'direct':
            final_settings['direct_path'] = os.path.join(base, name)
        display = nas.public_destination(final_settings) if remote else os.path.join(base, name) if name else base
        def same_destination(task):
            return (nas.public_destination(task.nas_settings) == display if remote and task.nas_settings.get('enabled') and task.nas_settings.get('mode') in ('smb', 'upload') else os.path.abspath(task.dest) == display)
        with manager._lock:
            unfinished = [task for task in manager._tasks.values()
                          if task.status not in ('completed', 'skipped', 'cancelled', 'failed') and same_destination(task)]
            busy = bool(unfinished)
            overwrite_busy = any(task.folder_policy == 'overwrite' for task in unfinished)
        count = sum(filesystem.isfile(os.path.join(target, item)) and not item.startswith('.uav-') for item in filesystem.listdir(target)) if filesystem.isdir(target) else 0
        result = {'success': True, 'name': name, 'destination': display,
                  'base_destination': nas.public_destination(settings) if remote else base, 'exists': original_exists,
                  'move_requires_nas_login': bool(remote),
                  'file_count': count, 'busy': busy, 'overwrite_busy': overwrite_busy,
                  'can_submit': (not busy or (policy == 'merge' and not overwrite_busy))
                  and not (name and original_exists and policy == 'new' and naming == 'custom')}
        if not commit:
            return result
        if body.get('expected_destination') != display:
            raise ValueError('儲存位置已變更，請重新確認資料夾')
        if not result['can_submit']:
            if overwrite_busy:
                raise ValueError('此資料夾有未完成的覆寫任務，請待任務結束後再追加')
            if busy:
                raise ValueError('此資料夾有未完成任務，請使用合併模式或待任務結束後再試')
            raise ValueError('此名稱已存在，請修改資料夾名稱')
        if name and policy == 'new':
            filesystem.makedirs(target, exist_ok=False)
        else:
            filesystem.makedirs(target, exist_ok=True)
        local = os.path.join(base, name) if name else base
        if remote and settings.get('mode') == 'upload':
            local = os.path.join(base, '.uav-batches', uuid.uuid4().hex)
        if remote and settings.get('mode') == 'smb':
            local = nas.smb_destination()
            final_settings['_smb_path'] = local
        return result, local, final_settings


def move_duplicates(service, moves, result, credentials):
    from uav_downloader.daemon.duplicate_recycle import move_batch_copy

    location = result['base_destination']
    with nas._lock:
        root_id = next((root['id'] for root in service.roots() if root['label'] == location), None)
        if root_id is None:
            return [dict(url=url, error='儲存位置已變更，請重新查重') for url in moves]
        try:
            with service.root(root_id, credentials=credentials) as (root, current_location):
                if current_location != location:
                    raise ValueError('儲存位置已變更，請重新查重')
                outcomes = []
                resolution = config.get_resolution_pref()
                def open_same_location(path):
                    if path != location:
                        raise ValueError('影片位於其他儲存位置')
                    return nullcontext(root)

                for url, copies in moves.items():
                    try:
                        with service.index._lock:
                            matches = service.index.classify(url, resolution, open_same_location)
                            eligible = [m for m in matches['matches'] if m.get('move_key')]
                            target = [m for m in eligible if os.path.dirname(m['relative_path']) == result['name']]
                            if not target and len(eligible) != 1:
                                raise ValueError('找到多份相符影片，已保留原檔' if eligible
                                                 else '未找到同一儲存位置內可確認的副本，已保留原檔')
                            item = (target or eligible)[0]
                            if not target and item['move_key'] not in copies:
                                raise ValueError('原檔位置或內容已變更，請重新查重')
                            state = move_batch_copy(service.index, item['id'], root, location, result['name'])
                        outcomes.append(dict(url=url, status=state))
                    except ValueError as exc:
                        outcomes.append(dict(url=url, error=str(exc)))
                    except (OSError, sqlite3.Error):
                        outcomes.append(dict(url=url, error='無法存取檔案，請確認儲存位置及權限'))
                return outcomes
        except (OSError, ValueError, sqlite3.Error):
            return [dict(url=url, error='無法開啟搬移位置，請確認儲存設定及權限') for url in moves]


def submit(manager, body, *, duplicate_service=None):
    urls = body.get('urls')
    moves = body.get('move_items', [])
    if (not isinstance(moves, list) or len(moves) > 500
            or any(not isinstance(item, dict) or not isinstance(item.get('url'), str)
                   or not isinstance(item.get('copies'), list) or len(item['copies']) > 500
                   or any(not isinstance(key, str) or not re.fullmatch(r'[0-9a-f]{64}', key) for key in item['copies'])
                   for item in moves)):
        raise ValueError('搬移影片清單無效')
    move_urls = {item['url']: set(item['copies']) for item in moves}
    if (not isinstance(urls, list) or not 1 <= len(urls) + len(moves) <= 500
            or len(move_urls) != len(moves)
            or any(not isinstance(url, str) or not url.startswith(('http://', 'https://')) or len(url) > 4096
                   for url in [*urls, *move_urls])):
        raise ValueError('請提供 1 至 500 個有效影片網址')
    if set(urls).intersection(move_urls):
        raise ValueError('同一部影片只能選擇下載或搬移')
    force_urls = body.get('force_urls', [])
    if (not isinstance(force_urls, list) or len(force_urls) > 500 or any(not isinstance(url, str) or url not in urls for url in force_urls)):
        raise ValueError('仍要下載的影片清單無效')
    request_id = body.get('request_id')
    if not isinstance(request_id, str) or not request_id or len(request_id) > 100:
        raise ValueError('批次識別碼無效，請重新開啟下載視窗')
    subtitle_request = None
    if body.get('subtitle_request') is not None:
        from uav_downloader.daemon.subtitle_http import prepare_download_request
        try:
            subtitle_request = prepare_download_request(body['subtitle_request'])
        except Exception as exc:
            raise ValueError(str(getattr(exc, 'message', '字幕工作要求格式無效'))) from None
    if duplicate_service is None and getattr(manager, 'duplicate_index', None):
        from uav_downloader.daemon.duplicate_http import DuplicateService
        duplicate_service = DuplicateService(manager.duplicate_index, None)

    duplicate_reasons = {}
    if duplicate_service:
        for url in dict.fromkeys(urls):
            if url not in force_urls and duplicate_service.index.classify(
                    url, config.get_resolution_pref(), duplicate_service.open_location)['skip']:
                duplicate_reasons[url] = '相同來源及畫質偏好已有可用的完整影片，已略過'

    with manager._lock, (nas._lock if move_urls else nullcontext()):
        request_body = {key: value for key, value in body.items() if key != 'move_session'}
        if not hasattr(manager, '_batch_results'):
            manager._batch_results = {}
        if request_id in manager._batch_results:
            previous_body, response = manager._batch_results[request_id]
            if previous_body != request_body:
                raise ValueError('此批次已加入佇列，請關閉視窗後重新下載')
            return response
        credentials = None
        if move_urls:
            if manager._persistence_stopped:
                raise ValueError('服務正在停止，請稍後重新確認下載')
            if not duplicate_service:
                raise ValueError('查重索引無法使用，請重新開啟下載視窗')
            current = nas.load_settings()
            if current.get('enabled') and current.get('mode') in ('smb', 'upload'):
                credentials = duplicate_service.session_credentials(body.get('move_session'))
        result, dest, settings = destination(manager, body, commit=True)
        previous_ids = set(manager._tasks)
        try:
            tasks = [manager.add_task(url, batch_destination=(dest, settings),
                                      folder_policy=body.get('policy', 'new'), defer_start=True,
                                      subtitle_request=subtitle_request, duplicate_skip_reason=duplicate_reasons.get(url, ''))
                     for url in dict.fromkeys(urls)]
            manager._save_tasks()
        except Exception:
            for task_id in set(manager._tasks) - previous_ids:
                manager._tasks.pop(task_id)
                if task_id in manager._queue:
                    manager._queue.remove(task_id)
            raise
        response = dict(result, tasks=[task.to_dict() for task in tasks])
        if move_urls:
            response['moves'] = move_duplicates(duplicate_service, move_urls, result, credentials)
        manager.start_dispatcher()
        manager._batch_results[request_id] = (request_body, response)
        if len(manager._batch_results) > 100:
            del manager._batch_results[next(iter(manager._batch_results))]
        return response
