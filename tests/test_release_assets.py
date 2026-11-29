"""Asset assembly, release metadata and deny-by-default publication checks."""
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "launcher"), str(ROOT / "scripts")]
import inventory
import release_assets as release
from setup_inventory import stage
import version_info as version


class ReleaseTests(unittest.TestCase):
    tag = "v0.3.0"
    revision = "1" * 40

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.approvals = self.root / "synthetic-approvals.json"
        patcher = patch.object(inventory, "EVIDENCE", self.approvals)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_assets(self):
        input_dir = self.root / "input"
        approvals = {}
        for target in release.PLATFORMS:
            source = input_dir / f"launcher-{target}"
            source.mkdir(parents=True)
            build = self.root / target / "NFSHP2-Launcher"
            windows = target.startswith("windows")
            binary = "NFSHP2-Launcher.exe" if windows else "NFSHP2-Launcher"
            stage(build, graphical=True)
            for name in (binary, "licenses/LGPL-3.0-only.txt", "licenses/CPython-LICENSE.txt",
                         "licenses/PyInstaller-COPYING.txt", "licenses/GPL-3.0-only.txt",
                         "_internal/fixture.dll"):
                filename = build / name
                filename.parent.mkdir(parents=True, exist_ok=True)
                filename.write_text("synthetic test fixture", encoding="utf-8")
            (build / version.VERSION_FILE).write_text(version.metadata_text(
                {"version": self.tag, "commit": self.revision}), encoding="utf-8")
            toc = self.root / "mock.toc"
            toc.write_text("([],)", encoding="utf-8")
            fingerprint = inventory.component_fingerprint(inventory.component_records(build, toc), [])
            approvals[target] = {fingerprint: {key: "synthetic test evidence" for key in (
                "inventory", "notices", "sourceAccess", "qtRelinking", "systemLibraries", "windowsRuntime")}}
            self.approvals.write_text(json.dumps(approvals), encoding="utf-8")
            inventory.write_inventory(build, toc, target)
            name = version.archive_name(target, self.tag)
            if windows:
                with zipfile.ZipFile(source / name, "w") as archive:
                    for path in build.rglob("*"):
                        if path.is_file():
                            archive.write(path, path.relative_to(build.parent).as_posix())
            else:
                with tarfile.open(source / name, "w:gz") as archive:
                    archive.add(build, arcname=build.name)
            for sidecar in (inventory.INVENTORY, inventory.NOTICES):
                (source / sidecar).write_bytes((build / sidecar).read_bytes())
            names = [name]
            if not windows:
                legacy = release.legacy_name(self.tag)
                legacy_files = self.root / "legacy"
                stage(legacy_files, graphical=False)
                (legacy_files / "nfshp2-launcher").chmod(0o755)
                with tarfile.open(source / legacy, "w:gz") as archive:
                    for path in legacy_files.rglob("*"):
                        if path.is_file():
                            member = archive.gettarinfo(str(path), path.relative_to(legacy_files).as_posix())
                            if member.name == "nfshp2-launcher":
                                member.mode = 0o755
                            with path.open("rb") as stream:
                                archive.addfile(member, stream)
                names.append(legacy)
            (source / release.SUMS).write_text(
                "".join(f"{release.checksum(source / name)}  {name}\n" for name in names), encoding="ascii")
        return input_dir

    def test_version_requires_clean_exact_tag(self):
        for bad in ("0.3.0", "v00.3.0", "v1.2", "v1.2.3+other", "v1.2.3\n"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                version.version_tag(bad)
        with patch.object(version, "git_output", side_effect=[self.revision, "2" * 40]):
            with self.assertRaisesRegex(ValueError, "exact tagged commit"):
                version.build_metadata(self.root, self.tag)
        with patch.object(version, "git_output", side_effect=[self.revision, self.revision, " M launcher/main.py"]):
            with self.assertRaisesRegex(ValueError, "clean checkout"):
                version.build_metadata(self.root, self.tag)
        with patch.object(version, "git_output", side_effect=[self.revision, self.revision, ""]):
            self.assertEqual(version.build_metadata(self.root, self.tag),
                             {"version": self.tag, "commit": self.revision})
        with patch.object(version, "git_output", side_effect=subprocess.CalledProcessError(1, ["git"])):
            self.assertEqual(version.build_metadata(self.root), version.DEVELOPMENT)

    def test_assemble_exactly_two_reviewed_platforms_and_verify_checksum(self):
        input_dir = self.make_assets()
        output = self.root / "draft"
        release.assemble(input_dir, output, self.tag, self.revision)
        release.verify(output, self.tag, self.revision)
        self.assertEqual(len(list(output.iterdir())), 7)
        windows = output / version.archive_name("windows-x86_64", self.tag)
        windows.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
            release.verify(output, self.tag, self.revision)

    def test_missing_review_or_wrong_commit_prevents_draft_assets(self):
        input_dir = self.make_assets()
        output = self.root / "draft"
        with self.assertRaisesRegex(ValueError, "source revision mismatch"):
            release.assemble(input_dir, output, self.tag, "2" * 40)
        self.assertFalse(output.exists())
        self.approvals.unlink()
        with self.assertRaisesRegex(ValueError, "Redistribution evidence missing"):
            release.assemble(input_dir, output, self.tag, self.revision)
        self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
