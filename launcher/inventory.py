"""Record package contents and gate redistribution on reviewed evidence."""
import ast
from contextlib import contextmanager
import hashlib
from importlib.metadata import distribution, distributions
import json
import os
from pathlib import Path, PurePosixPath
import re
import posixpath
import platform
import subprocess
import sys
import sysconfig
import stat
import tarfile
import zipfile

from setup_inventory import GRAPHICAL
from native_payload import excluded_native
from version_info import VERSION_FILE, commit_id, version_tag

INVENTORY = "component-inventory.json"
NOTICES = "THIRD_PARTY_NOTICES.txt"
EVIDENCE = Path(__file__).with_name("redistribution-approvals.json")
EXECUTABLES = {"NFSHP2-Launcher", "NFSHP2-Launcher.exe"}
SPECIAL = EXECUTABLES | set(GRAPHICAL) | {INVENTORY, NOTICES, VERSION_FILE}
FORBIDDEN = {".iso", ".chd", ".cso", ".elf", ".ps2", ".sav", ".state", ".pnach", ".pch"}
COPYRIGHT_NAMES = {"COPYRIGHT", "LICENSE", "LICENSE.TXT", "COPYING", "NOTICE", "NOTICE.TXT"}
NOTICE_FILES = {
    "CPython-LICENSE.txt", "Expat-COPYING.txt", "PyInstaller-COPYING.txt", "GPL-3.0-only.txt", "LGPL-3.0-only.txt",
    "BLAKE2-notice.txt", "HACL-MIT.txt", "mpdecimal-BSD.txt",
    "upstream-sources.json", "pyside-shiboken/attributions.json", "qtbase/attributions.json",
    "qtimageformats/attributions.json", "qtsvg/attributions.json", "qttranslations/attributions.json",
}
PLATFORM_NOTICES = {
    "linux-x86_64": {"ICU-73.2-LICENSE.txt", "qtwayland/attributions.json"},
    "windows-x86_64": {"CPython-Windows-upstream.spdx.json", "OpenSSL-3-LICENSE.txt",
                       "mpdecimal-4.0.0-COPYRIGHT.txt", "xz-5.2.5-COPYING", "zlib-1.3.1-LICENSE"},
}


def sha256(stream):
    checksum = hashlib.sha256()
    for block in iter(lambda: stream.read(1 << 20), b""):
        checksum.update(block)
    return checksum.hexdigest()


def identity(entries):
    return hashlib.sha256(json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def installed_files():
    packages = {}
    for package in distributions():
        for item in package.files or ():
            try:
                path = item.locate().resolve()
            except OSError:
                continue
            packages[path] = package
    return packages


def provenance(source, installed):
    if source in installed:
        package = installed[source]
        return {"kind": "python-wheel", "name": package.metadata["Name"], "version": package.version,
                "licenseExpression": package.metadata.get("License-Expression"),
                "projectURLs": package.metadata.get_all("Project-URL") or []}
    if os.name == "nt" and source.is_relative_to(Path(sys.base_prefix).resolve()):
        if source.name.casefold() in ("libssl-3.dll", "libcrypto-3.dll"):
            return {"kind": "cpython-windows-dependency", "name": "OpenSSL", "version": "3.0.18"}
        if source.name.casefold() == "libffi-8.dll":
            return {"kind": "cpython-windows-dependency", "name": "libffi", "version": "3.4.4"}
        if source.suffix.lower() == ".pyd" or re.fullmatch(r"python\d+\.dll", source.name, re.I):
            return cpython_origin()
    if (source.is_relative_to(Path(sysconfig.get_path("stdlib")).resolve())
            or source == (Path(sysconfig.get_config_var("LIBDIR") or "") /
                          (sysconfig.get_config_var("LDLIBRARY") or "")).resolve()):
        return cpython_origin()
    if os.name == "posix" and source.is_file():
        commands = (("rpm", "-qf", "--qf", "%{NAME}\t%{VERSION}-%{RELEASE}\t%{LICENSE}\t%{SOURCERPM}", str(source)),
                    ("dpkg-query", "-S", str(source)))
        for command in commands:
            try:
                result = subprocess.run(command, capture_output=True, text=True, timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                continue
            if result.returncode == 0:
                fields = result.stdout.strip().split("\t")
                if len(fields) == 4:
                    return dict(zip(("name", "version", "reportedLicense", "sourceRpm"), fields), kind="rpm")
                name = result.stdout.strip().split(": ", 1)[0]
                result = subprocess.run(["dpkg-query", "-W", "-f=${Version}", name],
                                        capture_output=True, text=True, timeout=10)
                return {"kind": "deb", "name": name, "version": result.stdout.strip() or None}
    runtime = {"kind": "unresolved", "filename": source.name}
    if os.name == "nt" and source.suffix.lower() in (".dll", ".pyd"):
        import pefile
        try:
            with pefile.PE(str(source), fast_load=True) as image:
                image.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
                if getattr(image, "VS_FIXEDFILEINFO", None):
                    item = image.VS_FIXEDFILEINFO[0]
                    runtime["fileVersion"] = ".".join(str(value) for value in (
                        item.FileVersionMS >> 16, item.FileVersionMS & 0xFFFF,
                        item.FileVersionLS >> 16, item.FileVersionLS & 0xFFFF))
        except (OSError, pefile.PEFormatError):
            pass
    return runtime


def cpython_origin():
    return {"kind": "cpython", "name": "CPython", "version": platform.python_version()}


def component_records(stage, toc_path):
    toc = ast.literal_eval(toc_path.read_text(encoding="utf-8"))
    origins = {}
    for row in toc:
        if isinstance(row, list):
            for entry in row:
                if isinstance(entry, tuple) and len(entry) == 3 and isinstance(entry[1], str):
                    origins[PurePosixPath(entry[0].replace("\\", "/")).as_posix()] = Path(entry[1]).resolve()
    installed = installed_files()
    providers = {}
    records = []
    for path in sorted(stage.rglob("*")):
        name = path.relative_to(stage).as_posix()
        if path.is_symlink():
            records.append({"path": name, "link": os.readlink(path)})
            continue
        if not path.is_file() or name == INVENTORY:
            continue
        with path.open("rb") as stream:
            record = {"path": name, "sha256": sha256(stream)}
        if name.startswith("_internal/") and not name.startswith("_internal/base_library.zip"):
            source = origins.get(name) or origins.get(name.removeprefix("_internal/"))
            if re.fullmatch(r"libicu(?:data|i18n|uc)\.so\.73", path.name):
                record["component"] = {"kind": "qt-wheel-dependency", "name": "ICU", "version": "73.2"}
            elif source:
                if source not in providers:
                    providers[source] = provenance(source, installed)
                record["component"] = providers[source]
            else:
                record["component"] = {"kind": "unresolved", "filename": path.name}
        elif name in EXECUTABLES:
            record["component"] = {"kind": "launcher", "name": "NFSHP2 launcher and PyInstaller bootloader"}
        elif name == "_internal/base_library.zip":
            record["component"] = cpython_origin()
        records.append(record)
    return records


def evidence_for(platform_name, fingerprint):
    if not EVIDENCE.exists():
        return None
    approvals = json.loads(EVIDENCE.read_bytes())
    approval = approvals.get(platform_name, {}).get(fingerprint)
    required = {"inventory", "notices", "sourceAccess", "qtRelinking", "systemLibraries", "windowsRuntime"}
    if (not isinstance(approval, dict) or not required <= approval.keys()
            or not all(isinstance(approval[key], str) and approval[key].strip() for key in required)):
        return None
    return approval


def embedded_modules(toc_path):
    pyz = toc_path.with_name("PYZ-00.toc")
    if not pyz.is_file():
        return []
    packages = installed_files()
    stdlib = Path(sysconfig.get_path("stdlib")).resolve()
    prefix = Path(sys.base_prefix).resolve()
    project = Path(__file__).resolve().parents[1]
    records = []
    for part in ast.literal_eval(pyz.read_text(encoding="utf-8")):
        if not isinstance(part, list):
            continue
        for name, path, kind in part:
            if not path or not kind.startswith("PYMODULE"):
                continue
            source = Path(path).resolve()
            if source in packages:
                origin = provenance(source, packages)
            elif source.is_relative_to(project):
                origin = {"kind": "project"}
            elif source.is_relative_to(stdlib) or (
                    source.is_relative_to(prefix) and any(re.fullmatch(r"python\d+\.zip", p) for p in source.parts)):
                origin = cpython_origin()
            else:
                origin = {"kind": "unresolved", "filename": source.name}
            records.append({"module": name, "component": origin})
    return sorted(records, key=lambda entry: entry["module"])


def component_fingerprint(records, modules=None):
    files = sorted((row for row in records if row["path"].startswith(("_internal/", "licenses/"))
                    and (modules is not None or row["path"] != "_internal/base_library.zip")),
                   key=lambda row: row["path"])
    if modules is None:
        return identity(files)
    return identity({"files": files, "embeddedPython": [
        module for module in modules if module["component"]["kind"] != "project"]})


def write_inventory(stage, toc, platform_name):
    records = component_records(stage, toc)
    modules = embedded_modules(toc)
    fingerprint = component_fingerprint(records, modules)
    review = evidence_for(platform_name, fingerprint)
    notices = [
        "NFSHP2 Recomp launcher", "",
        "This file describes the package review status. See launcher/THIRD_PARTY.md and licenses/.",
        f"Platform: {platform_name}", f"Redistributed component fingerprint: {fingerprint}",
        "Redistribution: reviewed match" if review else "Redistribution: BLOCKED pending review of this exact native payload.",
    ]
    if review:
        notices.extend(f"{key}: {value}" for key, value in sorted(review.items()))
    else:
        notices.append("See launcher/THIRD_PARTY.md for outstanding review items and library replacement instructions.")
    (stage / NOTICES).write_text("\n".join(notices) + "\n", encoding="utf-8")
    with (stage / NOTICES).open("rb") as stream:
        records.append({"path": NOTICES, "sha256": sha256(stream)})
    data = {"format": 1, "platform": platform_name, "componentFingerprint": fingerprint, "embeddedPython": modules,
            "files": sorted(records, key=lambda row: row["path"])}
    (stage / INVENTORY).write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


@contextmanager
def archive_members(path):
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as archive:
            def members():
                for entry in archive.infolist():
                    if stat.S_ISLNK(entry.external_attr >> 16):
                        raise ValueError(f"Unsupported ZIP symlink: {entry.filename}")
                    yield entry.filename, entry.is_dir(), None, lambda entry=entry: archive.open(entry)
            yield members()
    else:
        with tarfile.open(path, "r:gz") as archive:
            def members():
                for entry in archive:
                    if not (entry.isdir() or entry.issym() or entry.isfile()):
                        raise ValueError(f"Unsupported archive entry: {entry.name}")
                    yield entry.name, entry.isdir(), entry.linkname if entry.issym() else None, lambda entry=entry: archive.extractfile(entry)
            yield members()


def inspect_archive(path, *, require_review=False, expected_platform=None):
    seen, records = set(), {}
    inventory = None
    metadata = None
    notice = None
    windows = path.suffix == ".zip"
    with archive_members(path) as members:
        for name, directory, link, opener in members:
            parts = PurePosixPath(name).parts
            if (not parts or parts[0] != "NFSHP2-Launcher" or ".." in parts or "\\" in name
                    or any(":" in part for part in parts)):
                raise ValueError(f"Invalid archive path: {name}")
            if directory:
                continue
            relative = "/".join(parts[1:])
            suffix = PurePosixPath(relative).suffix.lower()
            if (relative.casefold() in seen or suffix in FORBIDDEN
                    or PurePosixPath(relative).name.lower().startswith(("ps2run", "ra-credentials"))
                    or (relative not in SPECIAL and not relative.startswith(("_internal/", "licenses/")))):
                raise ValueError(f"Disallowed or duplicate archive content: {relative}")
            seen.add(relative.casefold())
            if link is None and relative.startswith("_internal/") and excluded_native(PurePosixPath(relative), windows):
                raise ValueError(f"Excluded runtime cannot be redistributed: {relative}")
            if link is not None:
                target = posixpath.normpath(posixpath.join(posixpath.dirname(relative), link))
                if not target.startswith("_internal/") or not relative.startswith("_internal/") or "\\" in link:
                    raise ValueError(f"Unsafe archive symlink: {relative}")
                records[relative] = {"link": link}
            else:
                with opener() as stream:
                    if relative == INVENTORY:
                        inventory = json.load(stream)
                    elif relative == NOTICES:
                        raw = stream.read(262145)
                        if len(raw) > 262144:
                            raise ValueError("Invalid third-party notice size.")
                        notice = raw.decode("utf-8")
                        records[relative] = {"sha256": hashlib.sha256(raw).hexdigest()}
                    elif relative == VERSION_FILE:
                        raw = stream.read(8193)
                        if len(raw) > 8192:
                            raise ValueError("Invalid version metadata size.")
                        metadata = json.loads(raw)
                        records[relative] = {"sha256": hashlib.sha256(raw).hexdigest()}
                    else:
                        records[relative] = {"sha256": sha256(stream)}
    for relative, data in records.items():
        visited = {relative}
        while "link" in data:
            relative = posixpath.normpath(posixpath.join(posixpath.dirname(relative), data["link"]))
            if relative in visited or relative not in records:
                raise ValueError(f"Archive contains a dangling or recursive symlink: {relative}")
            visited.add(relative)
            data = records[relative]
    if not inventory or inventory.get("format") != 1:
        raise ValueError("Inventory missing or unsupported.")
    entries = inventory["files"]
    expected = {row["path"]: {key: row[key] for key in ("sha256", "link") if key in row} for row in entries}
    platform_name = inventory["platform"]
    actual_platform = "windows-x86_64" if windows else "linux-x86_64"
    exe = "NFSHP2-Launcher.exe" if actual_platform.startswith("windows") else "NFSHP2-Launcher"
    if (platform_name != actual_platform or (expected_platform and actual_platform != expected_platform)
            or not (set(GRAPHICAL) | {NOTICES, exe, "licenses/LGPL-3.0-only.txt"}) <= records.keys()):
        raise ValueError("Package target or required content is invalid.")
    required_licenses = {f"licenses/{name}" for name in NOTICE_FILES | PLATFORM_NOTICES[actual_platform]}
    if not required_licenses <= records.keys():
        raise ValueError("Package is missing required baseline license notices.")
    if len(expected) != len(entries) or expected != records:
        raise ValueError("Package contents do not match the inventory.")
    fingerprint = component_fingerprint(entries, inventory.get("embeddedPython"))
    if inventory["componentFingerprint"] != fingerprint:
        raise ValueError("Component inventory fingerprint mismatch.")
    if metadata is not None:
        if metadata["version"] != "development":
            version_tag(metadata["version"])
            commit_id(metadata["commit"])
        elif metadata["commit"] is not None:
            commit_id(metadata["commit"])
        inventory["buildMetadata"] = metadata
    inventory["noticeText"] = notice
    if require_review and not evidence_for(platform_name, fingerprint):
        raise ValueError(f"Redistribution evidence missing for {platform_name} ({fingerprint}).")
    return inventory
