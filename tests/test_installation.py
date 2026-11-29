"""Asset-free build and launch setup tests on both supported hosts."""
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import nfshp2


class InstallationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="setup é ")
        self.addCleanup(temporary.cleanup)
        self.local = Path(temporary.name)
        self.env = {**os.environ, "NFSHP2_DATA": str(self.local), "NFSHP2_UPSTREAM": str(self.local / "upstream")}
        self.setup = nfshp2.Installation(windows=True, env=self.env)
        self.image = self.local / "Mon jeu é.ISO"
        self.image.write_bytes(b"synthetic")
        self.settings = nfshp2.DEFAULTS.copy()

    @staticmethod
    def pe_fixture(library=False):
        data = bytearray(512)
        data[:2] = b"MZ"
        struct.pack_into("<I", data, 60, 64)
        data[64:68] = b"PE\0\0"
        struct.pack_into("<HHIIIHH", data, 68, 0x8664, 1, 0, 0, 0, 112, 2 | (0x2000 if library else 0))
        struct.pack_into("<H", data, 88, 0x20B)
        struct.pack_into("<II", data, 216, 128, 384)
        return data

    def test_disc_validation_uses_the_pinned_reader_and_full_executable_digest(self):
        reader = self.setup.upstream / "scripts/pnach.py"
        reader.parent.mkdir(parents=True)
        reader.write_text("class Problem(Exception): pass\ndef read_program(path):\n"
                          "    with open(path, 'rb') as image:\n"
                          "        return 'SLUS-20362', 'SLUS_203.62', image.read()\n", encoding="utf-8")
        disc = reader.with_name("disc.py")
        disc.write_text("# synthetic companion", encoding="utf-8")
        hashes = {path.name: hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
                  for path in (reader, disc)}
        with patch.object(nfshp2, "DISC_READER_HASHES", hashes), \
                patch.object(nfshp2, "DISC_HASH", hashlib.sha256(b"synthetic").hexdigest()):
            self.assertEqual(self.setup.inspect_disc(self.image), "SLUS_203.62")
            self.image.write_bytes(b"wrong")
            with self.assertRaisesRegex(nfshp2.SettingsError, "Unsupported disc"):
                self.setup.inspect_disc(self.image)

    def test_cross_volume_copy_retains_disc_identity(self):
        game = self.setup.game_dir(self.settings)
        with patch.object(nfshp2.os, "link", side_effect=OSError):
            self.setup.bind_disc(self.image, game)
        self.assertEqual((game / "disc.iso").read_bytes(), b"synthetic")
        self.assertTrue(self.setup.disc_matches(self.image, game))
        self.image.write_bytes(b"replaced input")
        self.assertFalse(self.setup.disc_matches(self.image, game))

    def test_different_platform_executables_and_runtime_settings(self):
        windows = self.setup.executable(self.settings)
        linux = nfshp2.Installation(windows=False, env=self.env).executable(self.settings)
        self.assertEqual(windows.name, "ps2run.exe")
        self.assertEqual(linux.name, "ps2run")
        windows.parent.mkdir(parents=True)
        windows.write_bytes(self.pe_fixture())
        dll = windows.with_name("SDL2.dll")
        dll.write_bytes(self.pe_fixture(library=True))
        game = self.setup.game_dir(self.settings)
        self.setup.bind_disc(self.image, game)
        cnf = game / "disc/SYSTEM.CNF"
        cnf.parent.mkdir()
        cnf.write_text("BOOT2 = cdrom0:\\BOOT.ELF;1\n", encoding="utf-8")
        cnf.with_name("BOOT.ELF").touch()
        for name, value in (("toolchain_stamp", {}), ("dependency_stamp", {}), ("check_upstream", None), ("apply_patches", None)):
            fake = patch.object(self.setup, name, return_value=value)
            fake.start()
            self.addCleanup(fake.stop)
        record = {"build": self.setup.stamp(self.image, self.settings, ["--no-explore"]), "program": "BOOT.ELF",
                  "artifacts": self.setup.artifacts(windows, game, self.settings, "BOOT.ELF")}
        windows.with_name(".nfshp2-build.json").write_text(json.dumps(record), encoding="utf-8")
        self.assertTrue(self.setup.ready(self.image, self.settings, ["--no-explore"]))
        self.settings["nointro"] = self.settings["performance"] = True
        self.assertTrue(self.setup.ready(self.image, self.settings, ["--no-explore"]))
        self.assertFalse(self.setup.ready(self.image, self.settings, []))
        self.settings["widescreen"] = True
        self.assertFalse(self.setup.ready(self.image, self.settings, ["--no-explore"]))
        self.settings["widescreen"] = False
        windows.write_bytes(b"")
        self.assertFalse(self.setup.ready(self.image, self.settings, ["--no-explore"]))
        windows.write_bytes(self.pe_fixture()[:-1])
        self.assertFalse(self.setup.ready(self.image, self.settings, ["--no-explore"]))
        dll.unlink()
        self.assertFalse(self.setup.ready(self.image, self.settings, ["--no-explore"]))

    def test_missing_dependencies_and_busy_installation(self):
        with self.assertRaisesRegex(nfshp2.SetupError, "missing-tool is required"):
            self.setup.tool("missing-tool")
        lock = self.local / "setup.lock"
        with nfshp2.operation_lock(lock):
            with self.assertRaisesRegex(nfshp2.SetupError, "busy"):
                with nfshp2.operation_lock(lock):
                    self.fail("lock acquired twice")
        with nfshp2.operation_lock(lock):
            pass

    def test_spawn_errors_and_game_exit_return_to_caller(self):
        self.setup.developer = True
        with patch.object(self.setup, "launch_command", return_value=["game.exe"]), \
                patch("nfshp2.subprocess.run", return_value=subprocess.CompletedProcess(["game.exe"], 7)):
            self.assertEqual(self.setup.play(self.settings, [], {}), 7)
        with patch.object(self.setup, "launch_command", return_value=["game.exe"]), \
                patch("nfshp2.subprocess.run", side_effect=FileNotFoundError("game.exe")):
            with self.assertRaisesRegex(FileNotFoundError, "game.exe"):
                self.setup.play(self.settings, [], {})


if __name__ == "__main__":
    unittest.main()
