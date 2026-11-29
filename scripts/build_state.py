"""Validation and recovery for private native build products."""
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile


def digest(path):
    with path.open("rb") as data:
        result = hashlib.sha256()
        for block in iter(lambda: data.read(1 << 20), b""):
            result.update(block)
    return result.hexdigest()


def atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def native_image(path, windows, *, library=False):
    """Check format, machine and file-backed segment bounds before executing."""
    try:
        size = path.stat().st_size
        with path.open("rb") as stream:
            header = stream.read(64)
            if len(header) < 64:
                return False
            if windows:
                if header[:2] != b"MZ":
                    return False
                offset, = struct.unpack_from("<I", header, 60)
                stream.seek(offset)
                pe = stream.read(24)
                if len(pe) < 24 or pe[:4] != b"PE\0\0":
                    return False
                machine, count, _, _, _, optional, flags = struct.unpack("<HHIIIHH", pe[4:])
                if machine != 0x8664 or not 0 < count <= 96 or optional < 112:
                    return False
                if not flags & 2 or bool(flags & 0x2000) != library or stream.read(2) != b"\x0b\x02":
                    return False
                stream.seek(offset + 24 + optional)
                for _ in range(count):
                    section = stream.read(40)
                    length, start = struct.unpack_from("<II", section, 16)
                    if length and (not start or start + length > size):
                        return False
                return True
            if header[:6] != b"\x7fELF\x02\x01" or struct.unpack_from("<HH", header, 16) not in ((2, 62), (3, 62)):
                return False
            offset, = struct.unpack_from("<Q", header, 32)
            stride, count = struct.unpack_from("<HH", header, 54)
            if stride != 56 or not count or offset + stride * count > size:
                return False
            stream.seek(offset)
            loads = 0
            for _ in range(count):
                kind, _, start, _, _, length = struct.unpack_from("<IIQQQQ", stream.read(stride))
                if kind == 1:
                    loads += 1
                    if start + length > size:
                        return False
            return loads > 0
    except (OSError, OverflowError, struct.error):
        return False


def dependency_files(directory):
    return {path.relative_to(directory).as_posix(): digest(path)
            for path in sorted(directory.rglob("*")) if path.is_file()}


def ensure_dependency(parent, name, required, install):
    """Use only a completed, verified extraction. Keep replaced trees for inspection."""
    parent.mkdir(parents=True, exist_ok=True)
    directory = parent / name
    receipt = parent / f".nfshp2-{name}.json"
    try:
        if (all((directory / name).is_file() for name in required)
                and json.loads(receipt.read_bytes()) == dependency_files(directory)):
            return
    except (OSError, ValueError):
        pass
    receipt.unlink(missing_ok=True)
    if directory.exists() or directory.is_symlink():
        backup = Path(tempfile.mkdtemp(dir=parent, prefix=f".nfshp2-{name}-previous-"))
        directory.replace(backup / name)
    install()
    if any(not (directory / item).is_file() for item in required):
        raise OSError(f"Incomplete {name} extraction. Retry its installation.")
    atomic_write(receipt, json.dumps(dependency_files(directory), sort_keys=True).encode())
