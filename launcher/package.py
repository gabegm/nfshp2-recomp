"""Freeze the launcher and create a portable archive on the current OS."""
import argparse
import gzip
from importlib.metadata import distribution
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(Path(__file__).resolve().parent)]
from setup_inventory import stage as stage_setup
from inventory import INVENTORY, NOTICES, inspect_archive, write_inventory
from version_info import VERSION_FILE, archive_name, build_metadata, metadata_text

NAME = "NFSHP2-Launcher"


def notices(stage):
    licenses = stage / "licenses"
    licenses.mkdir()
    qt_version = distribution("PySide6-Essentials").version
    python_version = platform.python_version()
    sources = {
        "CPython-LICENSE.txt": f"https://raw.githubusercontent.com/python/cpython/v{python_version}/LICENSE",
        **{filename: f"https://raw.githubusercontent.com/qt/qtbase/v{qt_version}/LICENSES/{filename}"
           for filename in ("LGPL-3.0-only.txt", "GPL-3.0-only.txt", "GPL-2.0-only.txt")},
    }
    # Both supported Python builds may collect OpenSSL 3. The exact ABI,
    # versions and source provenance still require per-package review.
    sources["OpenSSL-3-LICENSE.txt"] = "https://raw.githubusercontent.com/openssl/openssl/openssl-3.0/LICENSE.txt"
    for filename, url in sources.items():
        with urllib.request.urlopen(url, timeout=25) as response:
            (licenses / filename).write_bytes(response.read())
    packages = ["PyInstaller", "pyinstaller-hooks-contrib", "altgraph", "packaging"]
    if os.name == "nt":
        packages.extend(("pefile", "pywin32-ctypes"))
    for name in packages:
        installed = distribution(name)
        for path in installed.files:
            if path.name.upper().startswith(("COPYING", "LICENSE")) and any(
                    parent.name.endswith(".dist-info") for parent in path.parents):
                shutil.copy2(path.locate(), licenses / f"{name}-{path.name}")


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
        command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir",
                   "--name", NAME, "--paths", str(ROOT / "scripts"),
                   "--distpath", str(dist), "--workpath", str(work / "build"), "--specpath", str(work)]
        if os.name == "nt":
            command.append("--windowed")
        env = {**os.environ, "PYTHONHASHSEED": "0", "SOURCE_DATE_EPOCH": "1735689600"}
        subprocess.run([*command, str(ROOT / "launcher/main.py")], check=True, env=env)
        stage = dist / NAME
        # Keep desktop and offscreen QPA backends. Embedded/console and
        # framebuffer backends are outside these desktop distributions.
        for name in ("libqeglfs.so", "libqlinuxfb.so", "libqminimalegl.so", "libqvnc.so", "libqvkkhrdisplay.so"):
            for plugin in stage.glob(f"_internal/**/platforms/{name}"):
                plugin.unlink()
        stage_setup(stage, graphical=True)
        notices(stage)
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
