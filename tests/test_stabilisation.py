"""Recovery, verification and lifecycle regressions using private synthetic fixtures."""
import os
from pathlib import Path
import subprocess
from queue import Queue
import threading
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "launcher")]
import nfshp2
from build_state import ensure_dependency
import worker


class StateTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="recomp 試験 ")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_dependency_with_sentinel_but_missing_files_is_reinstalled_after_interruption(self):
        def interrupt():
            directory.mkdir()
            (directory / "sentinel").write_text("partial")
            raise InterruptedError()

        def complete():
            directory.mkdir()
            (directory / "sentinel").write_text("complete")
            (directory / "required").write_text("data")

        directory = self.root / "sdl2"
        requirements = ("sentinel", "required")
        with self.assertRaises(InterruptedError):
            ensure_dependency(self.root, "sdl2", requirements, interrupt)
        ensure_dependency(self.root, "sdl2", requirements, complete)
        self.assertEqual((directory / "sentinel").read_text(), "complete")
        self.assertEqual(next(self.root.glob(".nfshp2-sdl2-previous-*/sdl2/sentinel")).read_text(), "partial")
        ensure_dependency(self.root, "sdl2", requirements, lambda: self.fail("completed extraction reused"))

    def test_iso_rebind_after_move_preserves_save_and_rejects_new_content(self):
        for windows in (False, True):
            if not windows and os.name == "nt":
                continue  # Linux uses a symlink, which can require privileges on Windows.
            with self.subTest(windows=windows):
                data = self.root / str(windows)
                data.mkdir()
                setup = nfshp2.Installation(windows=windows, env={"NFSHP2_DATA": str(data)})
                source = data / "disc.iso"
                source.write_bytes(b"same disc")
                game = setup.game_dir(nfshp2.DEFAULTS)
                with patch.object(os, "link", side_effect=OSError("cross-volume")):
                    setup.bind_disc(source, game)
                save = game / "player.ps2"
                save.write_bytes(b"synthetic save")
                moved = source.rename(data / "Moved disc.iso")
                setup.bind_disc(moved, game)
                self.assertTrue(setup.disc_matches(moved, game))
                self.assertEqual(save.read_bytes(), b"synthetic save")
                other = data / "different.iso"
                other.write_bytes(b"wrong disc")
                with self.assertRaisesRegex(nfshp2.SetupError, "different disc content"):
                    setup.bind_disc(other, game)

    def test_compound_patch_recovers_if_interrupted_after_first_file(self):
        patcher = nfshp2.load_script(ROOT / "scripts/apply-runtime-patches.py")
        repo = self.root / "sources"
        repo.mkdir()
        patcher.git(repo, "init", "-q")
        for name in ("a", "b"):
            (repo / name).write_bytes(b"original\n")
        series = self.root / "two.patch"
        series.write_bytes(b"".join(
            f"diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n@@ -1 +1 @@\n-original\n+updated\n".encode()
            for name in ("a", "b")))
        replace = patcher.replace_file

        def interrupted(path, data):
            if path.name == "b":
                raise InterruptedError()
            replace(path, data)

        with patch.object(patcher, "replace_file", side_effect=interrupted), self.assertRaises(InterruptedError):
            patcher.apply_series(repo, [series])
        self.assertEqual((repo / "a").read_bytes(), b"updated\n")
        self.assertEqual((repo / "b").read_bytes(), b"original\n")
        patcher.apply_series(repo, [series])
        self.assertEqual((repo / "b").read_bytes(), b"updated\n")
        self.assertFalse((repo / ".nfshp2-patches.json").exists())

    def test_snapshot_rejects_external_update_for_read_and_write(self):
        path = self.root / "play.conf"
        original = b"PS2_SCALE=02\nPS2_GPU_BACKEND=auto\nPS2_KEYBOARD_WITH_PAD=no\n"
        path.write_bytes(original)
        revision = nfshp2.settings_revision(original)
        prefs = nfshp2.read_settings(path, revision)
        self.assertEqual(prefs.variables["PS2_SCALE"], "02")
        path.write_bytes(b"widescreen=true\n")
        for operation in (lambda: nfshp2.read_settings(path, revision),
                          lambda: nfshp2.write_settings(path, prefs, revision)):
            with self.assertRaisesRegex(nfshp2.SettingsError, "changed outside"):
                operation()
        self.assertEqual(path.read_bytes(), b"widescreen=true\n")

    def test_managed_option_names_are_rejected_only_as_options(self):
        for flag in nfshp2.RESERVED:
            args = [flag] if flag not in nfshp2.RUNNER_VALUES else [flag, "file"]
            for form in (args, [flag + "=file"]):
                with self.subTest(form=form), self.assertRaises(nfshp2.SettingsError):
                    nfshp2.validate_runner_args(form)
            nfshp2.validate_runner_args(["--arg", flag])
        args = ["--arg", "--fullscreen", "--window", "--arg", "--widescreen"]
        self.assertEqual(nfshp2.split_display(args), (["--window"], args[:2] + args[3:]))
        options = nfshp2.DEFAULTS.copy()
        self.assertEqual(nfshp2.flag_overrides(options, args, nfshp2.DEFAULTS), args)
        self.assertFalse(options["widescreen"])

    def test_all_entrypoints_use_the_installation_lock(self):
        env = {**os.environ, "NFSHP2_DATA": str(self.root)}
        image = self.root / "disc.iso"
        image.touch()
        setup = nfshp2.Installation(env=env)
        with setup.lock():
            for args in (["build", str(image)], ["play"], ["release-launcher", "--play", str(image)]):
                result = subprocess.run([sys.executable, str(ROOT / "scripts/nfshp2.py"), *args],
                                        env=env, capture_output=True, text=True, timeout=5)
                self.assertIn("busy", result.stderr, (args, result.stderr))
        with setup.lock():
            pass

    def test_recomplauncher_uses_configured_profile_and_custom_root(self):
        env = {**os.environ, "NFSHP2_DATA": str(self.root), "NFSHP2_UPSTREAM": str(self.root / "custom")}
        setup = nfshp2.Installation(env=env)
        image = self.root / "disc.iso"
        image.touch()
        nfshp2.write_settings(setup.settings, nfshp2.Preferences(options={**nfshp2.DEFAULTS, "speed_boost": True}))
        with patch.object(setup, "build") as build, patch.object(setup, "ready", return_value=True) as ready, \
                patch.object(setup, "play", return_value=0) as play:
            setup.release_launcher(["--prepare", str(image)])
            setup.release_launcher(["--play", str(image)])
        self.assertTrue(build.call_args.args[1]["speed_boost"])
        self.assertEqual(ready.call_args.args[0], image)
        self.assertTrue(play.call_args.args[0]["speed_boost"])
        self.assertEqual(setup.upstream, (self.root / "custom").resolve())

    def test_gui_readiness_refresh_keeps_filesystem_check_in_worker(self):
        try:
            from window import Launcher
        except ImportError:
            self.skipTest("Install PySide6 for the GUI responsiveness tests.")
        view = Mock()
        view.setup.ready.side_effect = AssertionError("Filesystem validation on the GUI thread")
        view.setup.windows = True
        view.validated = True
        view.prefs = nfshp2.Preferences()
        view.tabs.count.return_value = 5
        view.tabs.tabText.side_effect = ["Setup", "Graphics", "Controls", "Gameplay", "Achievements"].__getitem__
        view.process = None
        Launcher.refresh(view)
        view.setup.ready.assert_not_called()

    def test_gui_caps_unterminated_log_output_and_batches_lines(self):
        try:
            from window import Launcher
        except ImportError:
            self.skipTest("Install PySide6 for the GUI responsiveness tests.")
        view = Mock()
        view.buffer = b""
        view.process.bytesAvailable.return_value = 0
        view.process.read.return_value = b"line\n" * 4000 + b"X" * 240000
        Launcher.read_output(view)
        self.assertEqual(len(view.buffer), 16 * 1024)
        view.output.appendPlainText.assert_called_once()
        self.assertLessEqual(len(view.output.appendPlainText.call_args.args[0].splitlines()), 2000)

    def test_inventory_gate_rejects_unreviewed_fingerprint(self):
        import inventory
        with patch.object(inventory, "EVIDENCE", self.root / "unreviewed.json"):
            self.assertIsNone(inventory.evidence_for("linux-x86_64", "not-reviewed"))


@unittest.skipIf(os.name == "nt", "Windows parent termination uses a native Job Object.")
class SupervisionTests(unittest.TestCase):
    def test_eof_cancels_detached_worker(self):
        code = (
            "import os,sys; os.setsid(); "
            "sys.path[:0]=sys.argv[1:]; from worker import Supervision; "
            "print('ready',flush=True); Supervision(sys.stdin.buffer).watch()"
        )
        with subprocess.Popen([sys.executable, "-c", code, str(ROOT / "scripts"), str(ROOT / "launcher")],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
            self.assertEqual(child.stdout.readline(), b"ready\n")
            self.assertEqual(child.communicate(timeout=5)[0], b"")
            self.assertEqual(child.returncode, -9)


class ParentDeathTests(unittest.TestCase):
    def test_workers_release_output_after_unexpected_parent_exit(self):
        worker_script = """import os, sys
sys.path[:0] = sys.argv[1:]
from worker import Supervision, windows_process_tree
if os.name == 'nt':
    windows_process_tree()
else:
    os.setsid()
print('worker-ready', flush=True)
Supervision(sys.stdin.buffer).watch()
"""
        parent_script = """import subprocess, sys, time
child = subprocess.Popen([sys.executable, '-c', sys.argv[1], *sys.argv[2:]], stdin=subprocess.PIPE)
time.sleep(30)
"""
        with subprocess.Popen(
            [sys.executable, "-c", parent_script, worker_script, str(ROOT / "scripts"), str(ROOT / "launcher")],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        ) as parent:
            ready = Queue()
            reader = threading.Thread(target=lambda: ready.put(parent.stdout.readline()), daemon=True)
            reader.start()
            try:
                self.assertEqual(ready.get(timeout=10).rstrip(b"\r\n"), b"worker-ready")
            finally:
                parent.kill()
            # The descendant inherits the output pipe. EOF proves it exited after
            # the parent was killed, rather than merely surviving in its session.
            output, error = parent.communicate(timeout=8)
            self.assertEqual((output, error), (b"", b""))


if __name__ == "__main__":
    unittest.main()
