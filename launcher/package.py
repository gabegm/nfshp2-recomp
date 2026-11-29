"""Freeze the launcher and create a portable archive on the current OS."""
import argparse
import gzip
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(Path(__file__).resolve().parent)]
from setup_inventory import stage as stage_setup
from inventory import INVENTORY, NOTICES, inspect_archive, write_inventory
from native_payload import prune
from redistribution import write_notices
from version_info import VERSION_FILE, archive_name, build_metadata, metadata_text

NAME = "NFSHP2-Launcher"


def archive(stage, output):
    def normalize(entry):
        entry.mtime = 0
        entry.uid = entry.gid = 0
        entry.uname = entry.gname = ""
        return entry

    if os.name == "nt":
        with zipfile.ZipFile(output, "w") as package:
            for source in sorted(stage.rglob("*")):
                if source.is_file():
                    entry = zipfile.ZipInfo(source.relative_to(stage.parent).as_posix())
                    entry.compress_type = zipfile.ZIP_DEFLATED
                    with source.open("rb") as data, package.open(entry, "w") as target:
                        shutil.copyfileobj(data, target)
    else:
        with output.open("wb") as file, gzip.GzipFile(filename="", mode="wb", fileobj=file, mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode="w") as package:
                package.add(stage, arcname=NAME, filter=normalize)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--output", type=Path, help="folder for the portable archive")
    group.add_argument("--inspect", type=Path, help="verify an existing archive against its inventory")
    parser.add_argument("--require-reviewed", action="store_true", help="require matching redistribution evidence")
    parser.add_argument("--version", default="", help="version tag for an exact-source release archive")
    args = parser.parse_args()
    if args.inspect:
        try:
            info = inspect_archive(args.inspect, require_review=args.require_reviewed)
        except (ValueError, OSError, KeyError) as error:
            parser.error(str(error))
        print(f"Verified {len(info['files'])} file inventory entries for {info['platform']}.")
        return
    if args.require_reviewed:
        parser.error("--require-reviewed applies to --inspect")
    if platform.machine().lower() not in ("amd64", "x86_64") or sys.platform not in ("linux", "win32"):
        parser.error("Use Windows x86-64 or Linux x86-64 to build the corresponding package.")
    target = "windows-x86_64" if os.name == "nt" else "linux-x86_64"
    try:
        metadata = build_metadata(ROOT, args.version)
        filename = archive_name(target, args.version)
    except (ValueError, subprocess.SubprocessError) as error:
        parser.error(str(error))
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="nfshp2-package-") as temporary:
        work = Path(temporary)
        dist = work / "dist"
        # Keep Qt, the bindings and their Python package files replaceable on disk.
        command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--debug", "noarchive",
                   "--name", NAME, "--paths", str(ROOT / "scripts"),
                   "--distpath", str(dist), "--workpath", str(work / "build"), "--specpath", str(work)]
        if os.name == "nt":
            command.append("--windowed")
        env = {**os.environ, "PYTHONHASHSEED": "0", "SOURCE_DATE_EPOCH": "1735689600"}
        subprocess.run([*command, str(ROOT / "launcher/main.py")], check=True, env=env)
        stage = dist / NAME
        prune(stage, windows=os.name == "nt")
        stage_setup(stage, graphical=True)
        write_notices(stage, work / "upstream-notices")
        (stage / VERSION_FILE).write_text(metadata_text(metadata), encoding="utf-8")
        write_inventory(stage, work / "build" / NAME / "COLLECT-00.toc", target)
        output = args.output / filename
        # Write on the destination volume so the final rename is atomic.
        with tempfile.TemporaryDirectory(dir=args.output, prefix=".launcher-") as staging:
            artifact = Path(staging) / filename
            archive(stage, artifact)
            inspect_archive(artifact)
            artifact.replace(output)
        for name in (INVENTORY, NOTICES):
            shutil.copy2(stage / name, args.output / name)
    print(f"Created {output.resolve()}")


if __name__ == "__main__":
    main()
