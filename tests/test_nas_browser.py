import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from uav_downloader.daemon import nas_browser


class NasBrowserTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.settings = patch.object(nas_browser.nas, 'load_settings', return_value={'enabled': True, 'mode': 'direct'})
        self.destination = patch.object(nas_browser.nas, 'direct_destination', return_value=str(self.root))
        self.settings.start()
        self.destination.start()
        self.addCleanup(self.settings.stop)
        self.addCleanup(self.destination.stop)

    def test_lists_one_level_sorted_and_empty(self):
        (self.root / 'z').mkdir()
        (self.root / 'b.txt').write_text('abc')
        (self.root / 'a.txt').write_text('a')
        result = nas_browser.list_files([])
        self.assertEqual([item['name'] for item in result['entries']], ['z', 'a.txt', 'b.txt'])
        self.assertEqual(result['entries'][2]['size'], 3)
        self.assertEqual(nas_browser.list_files(['z'])['entries'], [])

    def test_rejects_traversal_and_symlink(self):
        for path in (['..'], ['a/b'], [''], [None], 'x'):
            self.assertEqual(nas_browser.list_files(path)['code'], 'invalid_path')
        os.symlink(self.root.parent, self.root / 'outside')
        self.assertEqual(nas_browser.list_files(['outside'])['code'], 'invalid_path')
        self.assertEqual(nas_browser.list_files([])['entries'], [])

    @unittest.skipUnless(os.name == 'posix', 'POSIX filename semantics')
    def test_mounted_filenames_are_browsable_but_smb_separators_are_rejected(self):
        for name in ('目錄:一', '目錄\\二'):
            (self.root / name).mkdir()
            self.assertEqual(nas_browser.list_files([name]), {'success': True, 'entries': []})
            with patch.object(nas_browser.nas, 'load_settings', return_value={'enabled': True, 'mode': 'smb'}):
                self.assertEqual(nas_browser.list_files([name])['code'], 'invalid_path')

    def test_missing_disabled_and_safe_error(self):
        self.assertEqual(nas_browser.list_files(['gone'])['code'], 'missing')
        with patch.object(nas_browser.nas, 'load_settings', return_value={'enabled': False}):
            self.assertEqual(nas_browser.list_files([])['code'], 'disabled')
        with patch.object(nas_browser.nas, 'load_settings',
                          return_value={'enabled': True, 'mode': 'direct', 'direct_path': str(self.root / 'gone')}):
            self.destination.stop()
            try:
                self.assertEqual(nas_browser.list_files([])['code'], 'missing')
            finally:
                self.destination.start()
        with patch.object(nas_browser.nas, 'direct_destination', side_effect=OSError('secret')):
            result = nas_browser.list_files([])
            self.assertEqual(result['code'], 'unavailable')
            self.assertNotIn('secret', str(result))
