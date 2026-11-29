"""Record package contents and gate redistribution on reviewed evidence."""
import ast
from contextlib import contextmanager
import hashlib
from importlib.metadata import distributions
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import subprocess
import tarfile
import zipfile

from setup_inventory import GRAPHICAL

INVENTORY = "component-inventory.json"
NOTICES = "THIRD_PARTY_NOTICES.txt"
EVIDENCE = Path(__file__).with_name("redistribution-approvals.json")
EXECUTABLES = {"NFSHP2-Launcher", "NFSHP2-Launcher.exe"}
SPECIAL = EXECUTABLES | set(GRAPHICAL) | {INVENTORY, NOTICES, "version.json"}
FORBIDDEN = {".iso", ".chd", ".cso", ".elf", ".ps2", ".sav", ".state", ".pnach", ".pch"}
COPYRIGHT_NAMES = {"COPYRIGHT", "LICENSE", "LICENSE.TXT", "COPYING", "NOTICE", "NOTICE.TXT"}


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
    return {"kind": "unresolved", "filename": source.name}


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
            if source:
                if source not in providers:
                    providers[source] = provenance(source, installed)
                record["component"] = providers[source]
            else:
                record["component"] = {"kind": "unresolved", "filename": path.name}
        elif name in EXECUTABLES:
            record["component"] = {"kind": "launcher", "name": "NFSHP2 launcher and PyInstaller bootloader"}
        elif name == "_internal/base_library.zip":
            record["component"] = {"kind": "python-stdlib", "name": "CPython standard library"}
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


def component_fingerprint(records):
    files = (row for row in records if row["path"].startswith(("_internal/", "licenses/"))
             and row["path"] != "_internal/base_library.zip")
    return identity(sorted(files, key=lambda row: row["path"]))


def write_inventory(stage, toc, platform_name):
    records = component_records(stage, toc)
    fingerprint = component_fingerprint(records)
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
        notices.extend((
            "Outstanding: exact component notices and provenance, corresponding source access,",
            "Qt replacement/relinking, native library obligations and Windows CRT provenance where applicable.",
        ))
    (stage / NOTICES).write_text("\n".join(notices) + "\n", encoding="utf-8")
    with (stage / NOTICES).open("rb") as stream:
        records.append({"path": NOTICES, "sha256": sha256(stream)})
    data = {"format": 1, "platform": platform_name, "componentFingerprint": fingerprint,
            "files": sorted(records, key=lambda row: row["path"])}
    (stage / INVENTORY).write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


@contextmanager
def archive_members(path):
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as archive:
            yield ((entry.filename, entry.is_dir(), None, lambda entry=entry: archive.open(entry))
                   for entry in archive.infolist())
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
            if link is not None:
                target = posixpath.normpath(posixpath.join(posixpath.dirname(relative), link))
                if not target.startswith("_internal/") or not relative.startswith("_internal/") or "\\" in link:
                    raise ValueError(f"Unsafe archive symlink: {relative}")
                records[relative] = {"link": link}
            else:
                with opener() as stream:
                    if relative == INVENTORY:
                        inventory = json.load(stream)
                    else:
                        records[relative] = {"sha256": sha256(stream)}
    if not inventory or inventory.get("format") != 1:
        raise ValueError("Inventory missing or unsupported.")
    entries = inventory["files"]
    expected = {row["path"]: {key: row[key] for key in ("sha256", "link") if key in row} for row in entries}
    platform_name = inventory["platform"]
    actual_platform = "windows-x86_64" if path.suffix == ".zip" else "linux-x86_64"
    exe = "NFSHP2-Launcher.exe" if actual_platform.startswith("windows") else "NFSHP2-Launcher"
    if (platform_name != actual_platform or (expected_platform and actual_platform != expected_platform)
            or not (set(GRAPHICAL) | {NOTICES, exe, "licenses/LGPL-3.0-only.txt"}) <= records.keys()):
        raise ValueError("Package target or required content is invalid.")
    if len(expected) != len(entries) or expected != records:
        raise ValueError("Package contents do not match the inventory.")
    fingerprint = component_fingerprint(entries)
    if inventory["componentFingerprint"] != fingerprint:
        raise ValueError("Component inventory fingerprint mismatch.")
    if require_review and not evidence_for(platform_name, fingerprint):
        raise ValueError(f"Redistribution evidence missing for {platform_name} ({fingerprint}).")
    return inventory
