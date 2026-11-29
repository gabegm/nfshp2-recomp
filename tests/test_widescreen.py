"""Patch validation tests using synthetic data only; no disc image is required."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import nfshp2


class WidescreenFetchTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        source = Path(__file__).resolve().parents[1] / 'scripts/fetch-widescreen.py'
        spec = importlib.util.spec_from_file_location('widescreen_fetch', source)
        self.helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.helper)
        self.helper.__file__ = str(self.root / 'scripts/fetch-widescreen.py')
        self.elf = b'synthetic executable'
        self.payload = b'synthetic community patch'
        self.helper.ELF_SHA256 = hashlib.sha256(self.elf).hexdigest()
        self.helper.PATCH_SHA256 = hashlib.sha256(self.payload).hexdigest()
        self.program('SLUS-20362', self.elf)

    def program(self, serial, data):
        source = self.root / '.local/ps2-native-recomp/scripts/pnach.py'
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text(f'def read_program(path):\n    return {serial!r}, "BOOT", {data!r}\n')
        # Ensure importlib cannot reuse a same-size, same-second fixture cache.
        for cached in source.parent.glob('__pycache__/*'):
            cached.unlink()

    def invoke(self, data=None):
        response = io.BytesIO(self.payload if data is None else data)
        reader = self.root / ".local/ps2-native-recomp/scripts/pnach.py"
        disc = reader.with_name("disc.py")
        disc.write_text("# synthetic companion", encoding="utf-8")
        iso = self.root / "synthetic.iso"
        iso.touch()
        hashes = {path.name: hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                  for path in (reader, disc)}
        with patch.object(nfshp2, 'DISC_READER_HASHES', hashes), \
                patch.object(sys, 'argv', ['fetch-widescreen.py', str(iso)]), \
                patch.object(self.helper.urllib.request, 'urlopen', return_value=response) as request, \
                contextlib.redirect_stdout(io.StringIO()) as output, \
                contextlib.redirect_stderr(io.StringIO()):
            self.helper.main()
        return Path(output.getvalue().strip()), request

    def test_validated_download_is_pinned_and_cached(self):
        target, request = self.invoke()
        self.assertEqual(target.read_bytes(), self.payload)
        request.assert_called_once_with(self.helper.URL, timeout=30)
        self.assertIn(self.helper.REVISION, self.helper.URL)
        _, request = self.invoke()
        request.assert_not_called()

    def test_wrong_region_is_rejected_even_with_identical_program_bytes(self):
        self.program('SLES-50731', self.elf)
        with self.assertRaises(SystemExit), patch.object(self.helper.urllib.request, 'urlopen') as request:
            self.invoke()
        request.assert_not_called()

    def test_different_executable_is_rejected(self):
        self.program('SLUS-20362', b'another revision')
        with self.assertRaises(SystemExit):
            self.invoke()
        self.assertFalse((self.root / '.local/widescreen').exists())

    def test_bad_download_is_not_saved(self):
        with self.assertRaises(SystemExit):
            self.invoke(b'unexpected download')
        self.assertFalse((self.root / '.local/widescreen').exists())

    def test_changed_cache_is_rejected(self):
        target, _ = self.invoke()
        target.write_bytes(b'modified cache')
        with self.assertRaises(SystemExit):
            self.invoke()
        self.assertEqual(target.read_bytes(), b'modified cache')


@unittest.skipIf(os.name == 'nt', 'Linux Bash launch entry point and POSIX executable fixtures.')
class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        scripts = self.root / 'scripts'
        scripts.mkdir()
        for name in ('play.sh', 'nfshp2.py', 'build_state.py'):
            shutil.copy2(Path(__file__).resolve().parents[1] / 'scripts' / name, scripts / name)
        (scripts / 'nointro.py').write_text(
            'from pathlib import Path\nimport sys\n'
            'root=Path(__file__).resolve().parents[1]\n'
            '(root/"nointro-source.txt").write_text(sys.argv[1])\n'
            'print(root/".local/intro-patch.txt")\n')
        upstream = self.root / '.local/ps2-native-recomp'
        for game in ('nfshp2', 'nfshp2-wide', 'nfshp2-lang', 'nfshp2-wide-lang',
                     'nfshp2-modern', 'nfshp2-wide-lang-modern'):
            disc = upstream / 'games' / game / 'disc'
            disc.mkdir(parents=True)
            (disc / 'SYSTEM.CNF').write_text('BOOT2 = cdrom0:\\BOOT.ELF;1\n')
            runner = upstream / 'build' / ('native-' + game) / 'ps2run'
            runner.parent.mkdir(parents=True)
            runner.write_text('#!/usr/bin/env python3\nimport json,os,sys\n'
                              'print(json.dumps({"args":sys.argv,"tile":os.getenv("PS2_TILE"),'
                              '"keys":os.getenv("PS2_KEYS"),"decode":os.getenv("PS2_DECODE"),'
                              '"scale":os.getenv("PS2_SCALE")}))\n')
            runner.chmod(0o755)
        for game in ('nfshp2-wide', 'nfshp2-lang', 'nfshp2-wide-lang',
                     'nfshp2-modern', 'nfshp2-wide-lang-modern'):
            (upstream / 'games' / game / 'patches.txt').write_text('')
        self.environment = {k: v for k, v in os.environ.items() if not k.startswith('PS2_')}
        self.environment['NFSHP2_DEVELOPER'] = '1'

    def launch(self, *args):
        return subprocess.run(['bash', str(self.root / 'scripts/play.sh'), *args],
                              env=self.environment, text=True, capture_output=True)

    def test_standard_uses_unpatched_program(self):
        result = self.launch('--performance', '--frames', '1')
        self.assertEqual(result.returncode, 0, result.stderr)
        run = json.loads(result.stdout)
        self.assertEqual(run['args'][1], 'games/nfshp2/disc/BOOT.ELF')
        self.assertNotIn('--widescreen', run['args'])
        self.assertEqual(run['tile'], '4')
        self.assertEqual(run['decode'], '0')
        self.assertIsNone(run['scale'])

    def test_private_settings_select_profile_and_runner_arguments(self):
        (self.root / '.local/play.conf').write_text(
            '# personal launch settings\n'
            'performance = true\n'
            'nointro = yes\n'
            'widescreen = on\n'
            'PS2_TILE = 8\n'
            'arg = --fullscreen\n'
            'arg = --press\n'
            'arg = 100:start\n')
        result = self.launch('--frames', '1')
        self.assertEqual(result.returncode, 0, result.stderr)
        run = json.loads(result.stdout)
        args = run['args']
        self.assertEqual(args[1], 'games/nfshp2-wide/patched/BOOT.ELF')
        self.assertEqual(run['tile'], '8')
        self.assertIn('--widescreen', args)
        self.assertIn('--fullscreen', args)
        self.assertEqual(args[args.index('--press') + 1], '100:start')
        self.assertIn(str(self.root / '.local/intro-patch.txt'), args)
        self.assertIsNone(run['scale'])

    def test_cli_and_environment_override_private_settings(self):
        (self.root / '.local/play.conf').write_text(
            'widescreen = true\nnointro = true\nperformance = true\nPS2_TILE = 8\n')
        self.environment['PS2_TILE'] = '16'
        result = self.launch('--no-widescreen', '--no-nointro', '--no-performance')
        self.assertEqual(result.returncode, 0, result.stderr)
        run = json.loads(result.stdout)
        self.assertEqual(run['args'][1], 'games/nfshp2/disc/BOOT.ELF')
        self.assertNotIn('--patches', run['args'])
        self.assertEqual(run['tile'], '16')
        self.assertIsNone(run['decode'])

    def test_invalid_private_setting_fails_before_launch(self):
        (self.root / '.local/play.conf').write_text('unexpected = true\n')
        result = self.launch()
        self.assertEqual(result.returncode, 2)
        self.assertIn('play.conf:1: unknown setting unexpected', result.stderr)

    def test_tile_size_respects_explicit_override(self):
        self.environment['PS2_TILE'] = '8'
        result = self.launch('--performance', '--frames', '1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['tile'], '8')

    def test_normal_launcher_leaves_tile_size_unset(self):
        result = self.launch('--frames', '1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(json.loads(result.stdout)['tile'])

    def test_widescreen_uses_matching_program_and_runtime_patches_in_either_flag_order(self):
        for flags in [('--performance', '--widescreen'), ('--widescreen', '--performance'),
                      ('--frames', '1', '--widescreen', '--performance')]:
            with self.subTest(flags=flags):
                result = self.launch(*flags, '--frames', '1')
                self.assertEqual(result.returncode, 0, result.stderr)
                args = json.loads(result.stdout)['args']
                self.assertEqual(args[1], 'games/nfshp2-wide/patched/BOOT.ELF')
                self.assertEqual(args[args.index('--patches') + 1], 'games/nfshp2-wide/patches.txt')
                self.assertEqual(args[args.index('--memcard') + 1], 'games/nfshp2/player.ps2')
                self.assertEqual(args[args.index('--quick-dir') + 1], 'games/nfshp2-wide')
                self.assertEqual(args.count('--widescreen'), 1)

    def test_missing_widescreen_build_fails_without_stretching_the_standard_build(self):
        (self.root / '.local/ps2-native-recomp/build/native-nfshp2-wide/ps2run').unlink()
        result = self.launch('--widescreen')
        self.assertEqual(result.returncode, 1)
        self.assertIn('Build this profile first', result.stderr)

    def test_multilanguage_selects_patched_executable_and_own_quick_saves(self):
        for flags, game in [(('--multilanguage',), 'nfshp2-lang'),
                            (('--widescreen', '--multilanguage'), 'nfshp2-wide-lang')]:
            with self.subTest(flags=flags):
                result = self.launch(*flags, '--frames', '1')
                self.assertEqual(result.returncode, 0, result.stderr)
                args = json.loads(result.stdout)['args']
                self.assertEqual(args[1], f'games/{game}/patched/BOOT.ELF')
                self.assertEqual(args[args.index('--patches') + 1], f'games/{game}/patches.txt')
                self.assertEqual(args[args.index('--quick-dir') + 1], f'games/{game}')
                self.assertEqual(args.count('--widescreen'), int('wide' in game))

    def test_modern_controls_selects_a_separate_patched_profile(self):
        (self.root / '.local/play.conf').write_text(
            'widescreen = true\nmultilanguage = true\nmodern_controls = true\n')
        result = self.launch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('press left/right to choose Setup E-H', result.stderr)
        args = json.loads(result.stdout)['args']
        self.assertEqual(args[1], 'games/nfshp2-wide-lang-modern/patched/BOOT.ELF')
        self.assertEqual(args[args.index('--patches') + 1],
                         'games/nfshp2-wide-lang-modern/patches.txt')
        result = self.launch('--no-modern-controls')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['args'][1],
                         'games/nfshp2-wide-lang/patched/BOOT.ELF')
        result = self.launch('--no-widescreen', '--no-multilanguage')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['args'][1],
                         'games/nfshp2-modern/patched/BOOT.ELF')

    def test_nointro_combines_with_each_profile_without_controller_presses(self):
        for flags, game in [(('--nointro', '--performance'), 'nfshp2'),
                            (('--performance', '--widescreen', '--nointro'), 'nfshp2-wide'),
                            (('--multilanguage', '--nointro'), 'nfshp2-lang'),
                            (('--widescreen', '--multilanguage', '--nointro'), 'nfshp2-wide-lang')]:
            with self.subTest(flags=flags):
                result = self.launch(*flags)
                self.assertEqual(result.returncode, 0, result.stderr)
                args = json.loads(result.stdout)['args']
                self.assertNotIn('--nointro', args)
                self.assertNotIn('--press', args)
                self.assertIn(str(self.root / '.local/intro-patch.txt'), args)
                self.assertEqual((self.root / 'nointro-source.txt').read_text(),
                                 f'games/{game}/disc/BOOT.ELF')
                if game != 'nfshp2':
                    self.assertIn(f'games/{game}/patches.txt', args)

    def test_nointro_leaves_state_and_replay_resumes_alone(self):
        for option in ('--load-state', '--replay'):
            with self.subTest(option=option):
                result = self.launch('--nointro', '--', option, 'synthetic-save')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn('--patches', json.loads(result.stdout)['args'])
                self.assertFalse((self.root / 'nointro-source.txt').exists())


if __name__ == '__main__':
    unittest.main()
