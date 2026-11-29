"""Shared configuration and launcher process tests with synthetic data."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "launcher")]
import nfshp2
import worker


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="launcher test é ")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.path = self.folder / "play.conf"

    def test_default_and_existing_settings_round_trip(self):
        self.assertEqual(nfshp2.read_settings(self.path), nfshp2.Preferences())
        image = self.folder / "jouer été.ISO"
        self.path.write_text(
            f"# Original configuration\nwidescreen=on\niso={image}\narg=--fullscreen\n"
            "arg=--frames\narg=30\nPS2_SCALE=2\nPS2_TILE=8\n", encoding="utf-8-sig",
        )
        prefs = nfshp2.read_settings(self.path)
        self.assertEqual(prefs.image, image)
        self.assertEqual(prefs.arguments, ["--fullscreen", "--frames", "30"])
        self.assertEqual(prefs.variables, {"PS2_SCALE": "2", "PS2_TILE": "8"})
        self.assertEqual(nfshp2.profile(prefs.options), "nfshp2-wide")
        prefs.options["nointro"] = True
        nfshp2.write_settings(self.path, prefs)
        self.assertEqual(nfshp2.read_settings(self.path), prefs)

    def test_invalid_files_report_line_numbers(self):
        for text in ("iso = relative.iso", "PS2_SCALE = 5", "arg = ", "no_catchup = maybe", "bad=value"):
            with self.subTest(text=text):
                self.path.write_text(text)
                with self.assertRaisesRegex(nfshp2.SettingsError, r"play\.conf:1:"):
                    nfshp2.read_settings(self.path)
        self.path.write_bytes(b"\xff\x88")
        with self.assertRaisesRegex(nfshp2.SettingsError, "UTF-8"):
            nfshp2.read_settings(self.path)

    def test_invalid_save_leaves_existing_settings_in_place(self):
        original = b"performance = true\n"
        self.path.write_bytes(original)
        for prefs in (
            nfshp2.Preferences(arguments=["--frames\nno_catchup = true"]),
            nfshp2.Preferences(variables={"PS2_GPU_BACKEND": "unavailable"}),
            nfshp2.Preferences(image=Path("relative.iso")),
        ):
            with self.subTest(prefs=prefs), self.assertRaises(nfshp2.SettingsError):
                nfshp2.write_settings(self.path, prefs)
            self.assertEqual(self.path.read_bytes(), original)

    def test_interrupted_build_will_not_launch_a_stale_executable(self):
        env = {"NFSHP2_DATA": str(self.folder)}
        setup = nfshp2.Installation(env=env, windows=True)
        image = self.folder / "game.iso"
        image.write_bytes(b"synthetic")
        options = nfshp2.DEFAULTS.copy()
        executable = setup.executable(options)
        executable.parent.mkdir(parents=True)
        executable.touch()
        executable.with_name("SDL2.dll").touch()
        stamp = executable.with_name(".nfshp2-build.json")
        stamp.touch()
        with patch.object(setup, "ensure_upstream"), patch.object(setup, "windows_tools"), \
                patch.object(setup, "inspect_disc", return_value="BOOT.ELF"), patch.object(setup, "apply_patches"), \
                patch.object(setup, "bash", side_effect=subprocess.CalledProcessError(5, ["ninja"])):
            with self.assertRaises(subprocess.CalledProcessError):
                setup.build(image, options, nfshp2.QUICK_BUILD)
        self.assertFalse(stamp.exists())
        self.assertFalse(setup.ready(image, options, nfshp2.QUICK_BUILD))
        with patch.object(setup, "windows_tools"), self.assertRaisesRegex(nfshp2.SetupError, "Build this profile first"):
            setup.launch_command(options, [], {})


class WorkerTests(unittest.TestCase):
    def test_build_on_play_and_propagate_launch_failure(self):
        prefs = nfshp2.Preferences(image=ROOT / "synthetic.iso")
        with patch.object(worker, "Installation") as install, patch.object(worker, "read_settings", return_value=prefs), \
                patch.object(worker, "status") as status:
            setup = install.return_value
            setup.ready.side_effect = [False, True]
            setup.lock.return_value = nullcontext()
            setup.play.return_value = 9
            with self.assertRaisesRegex(nfshp2.SetupError, "game exited with code 9"):
                worker.run(ROOT, "play")
            setup.build.assert_called_once_with(prefs.image, prefs.options, nfshp2.QUICK_BUILD, reuse=True)
            self.assertEqual([call.args[0] for call in status.call_args_list], ["building", "running"])

    def test_uses_existing_runner_after_runtime_changes(self):
        prefs = nfshp2.Preferences(image=ROOT / "synthetic.iso", variables={"PS2_SCALE": "3"})
        with patch.object(worker, "Installation") as install, patch.object(worker, "read_settings", return_value=prefs), \
                patch.object(worker, "status"):
            setup = install.return_value
            setup.ready.return_value = True
            setup.lock.return_value = nullcontext()
            setup.play.return_value = 0
            self.assertEqual(worker.run(ROOT, "play"), 0)
            setup.build.assert_not_called()
            setup.play.assert_called_once_with(prefs.options, prefs.arguments, prefs.variables)

    def test_failed_spawn_is_reported_without_dumping_process_arguments(self):
        with patch.object(worker, "run", side_effect=subprocess.CalledProcessError(7, ["ninja", "private-value"])), \
                patch.object(worker, "status") as status, patch.object(sys, "stdout", Mock()), \
                patch.object(sys, "stderr", Mock()):
            process_tree = "windows_process_tree" if os.name == "nt" else "os.setsid"
            with patch("worker." + process_tree):
                self.assertEqual(worker.main(ROOT, ["build"]), 1)
            status.assert_called_once_with("error", message="ninja failed (exit 7). Check the preceding output.")

    @unittest.skipIf(os.name == "nt", "Linux worker cancellation uses a POSIX process group.")
    def test_cancel_kills_worker_and_descendants(self):
        code = (
            "import subprocess, sys; "
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(15)']); "
            "print('started', flush=True); "
            "import time; time.sleep(15)"
        )
        with subprocess.Popen([sys.executable, "-c", code], start_new_session=True, stdout=subprocess.PIPE) as child:
            try:
                self.assertEqual(child.stdout.readline(), b"started\n")
                self.assertTrue(worker.cancel(child.pid))
                self.assertEqual(child.communicate(timeout=4)[0], b"")
                self.assertNotEqual(child.returncode, 0)
            finally:
                worker.cancel(child.pid)


class LauncherProcessTests(unittest.TestCase):
    def test_worker_reports_invalid_disc_through_qprocess(self):
        try:
            from PySide6.QtCore import QCoreApplication, QProcess
        except ImportError:
            self.skipTest("Install launcher/requirements.txt for the Qt process test.")
        app = QCoreApplication.instance() or QCoreApplication([])
        process = QProcess()
        process.start(sys.executable, [str(ROOT / "launcher/main.py"), "--worker", "inspect",
                                      str(ROOT / "missing disc é.iso")])
        self.assertTrue(process.waitForFinished(10000), process.errorString())
        messages = [json.loads(line[8:]) for line in bytes(process.readAllStandardOutput()).splitlines()
                    if line.startswith(b"@nfshp2 ")]
        self.assertEqual(process.exitCode(), 1)
        self.assertTrue(messages, bytes(process.readAllStandardError()).decode(errors="replace"))
        self.assertEqual(messages[0]["phase"], "inspecting")
        self.assertEqual(messages[-1]["phase"], "error")
        self.assertIn("unpacked PS2 .iso", messages[-1]["message"])
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
