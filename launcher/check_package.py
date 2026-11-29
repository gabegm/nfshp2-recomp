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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    subprocess.run([sys.executable, str(ROOT / "scripts/check-public-files.py")], cwd=ROOT, check=True)
    subprocess.run([sys.executable, str(ROOT / "launcher/package.py"), "--output", str(output)],
                   cwd=ROOT, check=True)
    archive = output / ("NFSHP2-Launcher-Windows-x64.zip" if os.name == "nt"
                        else "NFSHP2-Launcher-Linux-x64.tar.gz")
    info = inspect_archive(archive)
    with tempfile.TemporaryDirectory(prefix="packaged launcher 試験 ") as directory:
        base = Path(directory)
        if os.name == "nt":
            with zipfile.ZipFile(archive) as package:
                package.extractall(base)
        else:
            with tarfile.open(archive, "r:gz") as package:
                package.extractall(base, filter="data")
        binary = base / "NFSHP2-Launcher" / ("NFSHP2-Launcher.exe" if os.name == "nt" else "NFSHP2-Launcher")
        environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen",
                       "NFSHP2_DATA": str(base / "private settings")}
        subprocess.run([str(binary), "--smoke-test"], env=environment, cwd=base, check=True, timeout=45)
    with archive.open("rb") as stream:
        checksum = sha256(stream)
    (output / "SHA256SUMS.txt").write_text(f"{checksum}  {archive.name}\n", encoding="ascii", newline="\n")
    approved = evidence_for(info["platform"], info["componentFingerprint"]) is not None
    print(f"Validated extracted {info['platform']} package and worker with Qt offscreen.")
    print(f"Redistribution review: {'matched' if approved else 'pending'}")
    if destination := os.environ.get("GITHUB_OUTPUT"):
        with Path(destination).open("a", encoding="utf-8") as file:
            file.write(f"approved={'true' if approved else 'false'}\n")


if __name__ == "__main__":
    main()
