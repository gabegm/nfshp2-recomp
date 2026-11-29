"""Restrict PyInstaller's collected native libraries to the portable payload."""
from pathlib import PurePosixPath
import re
import subprocess


MICROSOFT_RUNTIME = re.compile(
    r"(?:api-ms-win-crt-[\w-]+|ucrtbase|(?:msvcp|msvcr|vcruntime|vccorlib|vcomp|concrt)\d[\w-]*)\.dll",
    re.IGNORECASE,
)


def excluded_native(path, windows):
    name = path.name
    if windows:
        return bool(MICROSOFT_RUNTIME.fullmatch(name) or name.lower() in ("qdirect2d.dll", "opengl32sw.dll"))
    if name.startswith(("libQt6EglFS", "libQt6EglFs")) or "egldeviceintegrations" in path.parts:
        return True
    if name in ("libqeglfs.so", "libqlinuxfb.so", "libqminimalegl.so", "libqvnc.so", "libqvkkhrdisplay.so"):
        return True
    # Direct children of _internal are the loader's aliases and host libraries.
    # The aliases are checked with their targets by prune(); keep the interpreter.
    return (len(path.parts) == 2 and path.parts[0] == "_internal"
            and bool(re.search(r"\.so(?:\.|$)", name)) and not name.startswith("libpython"))


def prune(stage, windows):
    internal = stage / "_internal"
    for file in internal.rglob("*"):
        if not file.is_symlink() and file.is_file() and excluded_native(PurePosixPath(file.relative_to(stage)), windows):
            file.unlink()
    for link in internal.rglob("*"):
        if link.is_symlink() and not link.exists():
            link.unlink()


def elf_requirements(stage):
    """Inspect imports only. Version definitions are versions a library provides."""
    maximum = {}
    for file in sorted(stage.rglob("*")):
        if file.is_symlink() or not file.is_file():
            continue
        with file.open("rb") as stream:
            if stream.read(4) != b"\x7fELF":
                continue
        output = subprocess.check_output(["readelf", "--wide", "--version-info", file], text=True)
        imports = output.partition("Version needs section")[2]
        if "Name: GLIBC_PRIVATE" in imports:
            raise ValueError(f"Nonportable GLIBC_PRIVATE dependency in {file.relative_to(stage)}.")
        for family, version in re.findall(r"Name: (GLIBCXX|GLIBC|CXXABI)_(\d+(?:\.\d+)*)(?:\s|$)", imports):
            parts = tuple(map(int, version.split(".")))
            if family not in maximum or parts > maximum[family][0]:
                maximum[family] = parts, file.relative_to(stage).as_posix()
    if "GLIBC" not in maximum:
        raise ValueError("No glibc imports found in the Linux launcher payload.")
    return maximum
