"""Build, verify and smoke-test an archive using the actual packaged launcher."""
import argparse
from pathlib import Path
import os
import subprocess
import sys
import tarfile
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from package import ROOT, inspect_archive
from inventory import evidence_for, sha256
from native_payload import elf_requirements
from version_info import archive_name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--version", default="", help="exact Git tag for release packaging")
    parser.add_argument("--linux-glibc-max", help="highest permitted glibc import, for example 2.35")
    parser.add_argument("--test-xcb", action="store_true", help="also run the Linux launcher under Xvfb with Qt XCB")
    args = parser.parse_args()
    if os.name == "nt" and (args.linux_glibc_max or args.test_xcb):
        parser.error("ELF and XCB checks apply to Linux packages.")
    output = args.output.resolve()
    subprocess.run([sys.executable, str(ROOT / "scripts/check-public-files.py")], cwd=ROOT, check=True)
    subprocess.run([sys.executable, str(ROOT / "launcher/package.py"), "--output", str(output),
                    "--version", args.version], cwd=ROOT, check=True)
    target = "windows-x86_64" if os.name == "nt" else "linux-x86_64"
    archive = output / archive_name(target, args.version)
    info = inspect_archive(archive)
    with tempfile.TemporaryDirectory(prefix="packaged launcher 試験 ") as directory:
        base = Path(directory)
        if os.name == "nt":
            with zipfile.ZipFile(archive) as package:
                package.extractall(base)
        else:
            with tarfile.open(archive, "r:gz") as package:
                package.extractall(base, filter="data")
            requirements = elf_requirements(base / "NFSHP2-Launcher")
            for family, (version, file) in sorted(requirements.items()):
                print(f"Maximum imported {family}_{'.'.join(map(str, version))} in {file}")
            if args.linux_glibc_max and requirements["GLIBC"][0] > tuple(map(int, args.linux_glibc_max.split("."))):
                parser.error(f"Package exceeds the glibc {args.linux_glibc_max} compatibility ceiling.")
        binary = base / "NFSHP2-Launcher" / ("NFSHP2-Launcher.exe" if os.name == "nt" else "NFSHP2-Launcher")
        environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen",
                       "NFSHP2_DATA": str(base / "private settings")}
        subprocess.run([str(binary), "--smoke-test"], env=environment, cwd=base, check=True, timeout=45)
        if args.test_xcb:
            environment["QT_QPA_PLATFORM"] = "xcb"
            subprocess.run(["xvfb-run", "-a", str(binary), "--smoke-test"], env=environment, cwd=base,
                           check=True, timeout=45)
            print("Validated extracted Linux package with Qt XCB under Xvfb.")
    assets = [archive]
    if args.version and os.name != "nt":
        from release_assets import legacy_name, validate_legacy
        legacy = output / legacy_name(args.version)
        subprocess.run(["bash", str(ROOT / "scripts/package-linux.sh"), args.version, str(legacy)],
                       cwd=ROOT, check=True)
        validate_legacy(legacy)
        assets.append(legacy)
    sums = []
    for asset in assets:
        with asset.open("rb") as stream:
            sums.append(f"{sha256(stream)}  {asset.name}\n")
    (output / "SHA256SUMS.txt").write_text("".join(sums), encoding="ascii", newline="\n")
    approved = evidence_for(info["platform"], info["componentFingerprint"]) is not None
    print(f"Validated extracted {info['platform']} package and worker with Qt offscreen.")
    print(f"Redistribution review: {'matched' if approved else 'pending'}")
    if destination := os.environ.get("GITHUB_OUTPUT"):
        with Path(destination).open("a", encoding="utf-8") as file:
            file.write(f"approved={'true' if approved else 'false'}\n")


if __name__ == "__main__":
    main()
