"""Build the patched Windows runner with an original synthetic fixture."""
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

from nfshp2 import Installation


def main():
    if os.name != "nt":
        raise SystemExit("This smoke test targets native Windows.")
    with tempfile.TemporaryDirectory(prefix="recomp smoke é ") as folder:
        root = Path(folder)
        installation = Installation(env={**os.environ, "NFSHP2_DATA": str(root), "PS2_JOBS": "2"})
        installation.windows_tools(provision=True)
        installation.ensure_upstream()
        installation.apply_patches()
        installation.bash("setup.sh", "--native-only")

        # Minimal ELF32 with a branch to itself and its delay slot.
        data = bytearray(0x108)
        data[:7] = b"\x7fELF\x01\x01\x01"
        struct.pack_into("<HHIIIIIHHHHHH", data, 16, 2, 8, 1, 0x100000, 52, 0, 0, 52, 32, 1, 40, 0, 0)
        struct.pack_into("<8I", data, 52, 1, 0x100, 0x100000, 0, 8, 8, 5, 4)
        struct.pack_into("<2I", data, 0x100, 0x1000FFFF, 0)
        elf = root / "BOOT.ELF"
        elf.write_bytes(data)
        iso = root / "fixture é.iso"
        installation.run([sys.executable, str(installation.upstream / "scripts/mkiso.py"), str(iso), str(elf)])
        installation.bash("port.sh", "fixture", iso.as_posix(), "--native-only", "--no-explore")
        build = installation.upstream / "build/native-fixture"
        assert (build / "SDL2.dll").is_file()
        # No wgpu device needed to check that the PE and its DLLs can load.
        result = subprocess.run([str(build / "ps2run.exe")], env=installation.env, capture_output=True)
        assert result.returncode == 2 and b"usage: ps2run" in result.stderr, result


if __name__ == "__main__":
    main()
