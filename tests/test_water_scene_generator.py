from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SKILL = Path(__file__).resolve().parents[1] / '.agents/skills/water-scene-generation'


class WaterSceneGeneratorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.skill = self.folder / 'water-scene-generation'
        shutil.copytree(SKILL, self.skill, ignore=shutil.ignore_patterns('source'))
        self.output = self.folder / 'ocean-site'

    def generate(self, *args, stdlib_only=False):
        command = [sys.executable]
        if stdlib_only:
            command.append('-S')
        command.extend([self.skill / 'scripts/generate_realtime.py', *args])
        return subprocess.run(command, cwd=self.folder, capture_output=True, text=True, timeout=10)

    def test_generates_standalone_site_without_optional_packages(self):
        result = self.generate('--output', self.output, stdlib_only=True)

        self.assertEqual(result.returncode, 0, result.stderr)
        assets = {
            'index.html', 'ocean-poster.webp', 'wave-parallax.mjs', 'wave-sky.webp',
            'wave-spectrum.webp', 'LICENSE-UAV-Downloader', 'LICENSE-Three',
        }
        self.assertEqual({asset.name for asset in self.output.iterdir()}, assets)
        for asset in assets:
            with self.subTest(asset=asset):
                self.assertEqual((self.output / asset).read_bytes(), (self.skill / 'realtime' / asset).read_bytes())

    def test_rejects_existing_output_without_modifying_it(self):
        self.output.mkdir()
        existing = self.output / 'index.html'
        existing.write_bytes(b'Existing site')

        result = self.generate('--output', self.output)

        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(set(self.output.iterdir()), {existing})
        self.assertEqual(existing.read_bytes(), b'Existing site')

    def test_photo_uses_optional_horizon_crop(self):
        try:
            from PIL import Image, features
        except ImportError:
            self.skipTest('Pillow is unavailable')
        if not features.check('webp'):
            self.skipTest('Pillow has no WebP support')

        photo = self.folder / 'seascape.png'
        source = Image.new('RGB', (128, 100), (120, 160, 220))
        source.paste((0, 30, 70), (0, 42, 128, 100))
        source.save(photo)

        cases = (('cropped', ('--horizon', '0.42'), 42, 220), ('full', (), 100, 70))
        for name, options, height, bottom_blue in cases:
            with self.subTest(name=name):
                output = self.folder / name
                result = self.generate('--output', output, '--image', photo, *options)

                self.assertEqual(result.returncode, 0, result.stderr)
                with Image.open(output / 'wave-sky.webp') as sky:
                    self.assertEqual(sky.format, 'WEBP')
                    self.assertEqual(sky.size, (128, height))
                    self.assertAlmostEqual(sky.getpixel((64, height - 1))[2], bottom_blue, delta=15)
