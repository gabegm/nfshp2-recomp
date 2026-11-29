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
sys.path.insert(0, str(ROOT / "scripts"))
from nfshp2 import RUNTIME_PATCHES

NAME = "NFSHP2-Launcher"
SETUP_FILES = (
    "README.md", "LICENSE", "scripts/build.sh", "scripts/play.sh",
    "scripts/build.cmd", "scripts/play.cmd", "scripts/nfshp2.py",
    "scripts/ra-login.py", "scripts/apply-runtime-patches.py",
    "scripts/fetch-widescreen.py", "scripts/fetch-cheat.py",
    "scripts/multilanguage.py", "scripts/nointro.py",
    "src/retroachievements.cpp", "src/retroachievements.hpp", "patches/LICENSE.upstream",
    "launcher/THIRD_PARTY.md",
)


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
    parser.add_argument("--output", type=Path, required=True, help="folder for the portable archive")
    args = parser.parse_args()
    if platform.machine().lower() not in ("amd64", "x86_64") or sys.platform not in ("linux", "win32"):
        parser.error("Use Windows x86-64 or Linux x86-64 to build the corresponding package.")
    args.output.mkdir(parents=True, exist_ok=True)
    platform_name = "Windows-x64.zip" if os.name == "nt" else "Linux-x64.tar.gz"
    filename = f"{NAME}-{platform_name}"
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
        for name in (*SETUP_FILES, *(f"patches/{patch}.patch" for patch in RUNTIME_PATCHES)):
            destination = stage / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, destination)
        notices(stage)
        output = args.output / filename
        # Write on the destination volume so the final rename is atomic.
        with tempfile.TemporaryDirectory(dir=args.output, prefix=".launcher-") as staging:
            artifact = Path(staging) / filename
            archive(stage, artifact)
            artifact.replace(output)
    print(f"Created {output.resolve()}")


if __name__ == "__main__":
    main()
