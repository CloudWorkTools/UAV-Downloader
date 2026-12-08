import smbclient

from uav_downloader.daemon import nas, nas_browser


def main():
    settings = dict(enabled=True, mode='smb', host='storage-check', share='check',
                    directory='下載目錄', username='smbtest', password='smb-ci-only')
    nas.save_settings(settings)

    smbclient.register_session(settings['host'], username=settings['username'], password=settings['password'])
    try:
        outside = smbclient.listdir(r'\\storage-check\check\範圍外')
        assert '隔離範圍外.txt' in outside, outside
    finally:
        smbclient.reset_connection_cache()

    root = nas_browser.list_files([])
    assert root['success'], root
    names = {entry['name'] for entry in root['entries']}
    assert {'一月收藏', '空資料夾', '使用說明.txt'} <= names, names
    unexpected = names & {'外部指標', '範圍外', '隔離範圍外.txt'}
    assert not unexpected, unexpected
    empty = nas_browser.list_files(['空資料夾'])
    assert empty == {'success': True, 'entries': []}, empty
    for path in (['外部指標'], ['..', '範圍外']):
        result = nas_browser.list_files(path)
        assert result['success'] is False and 'entries' not in result, result
    nas.save_settings({**settings, 'directory': '不存在的下載目錄'})
    missing = nas_browser.list_files([])
    assert missing.get('code') == 'missing' and 'entries' not in missing, missing
    print('NAS browsing against Samba: PASS (download root, empty folder, traversal and link rejected)')


if __name__ == '__main__':
    main()
