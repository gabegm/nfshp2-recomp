"""Validate the versioned platform artifacts and assemble a checked draft payload."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(Path(__file__).resolve().parent)]
from inventory import INVENTORY, NOTICES, inspect_archive, sha256
from setup_inventory import COMMON, GRAPHICAL
from version_info import archive_name, commit_id, version_tag


PLATFORMS = ("linux-x86_64", "windows-x86_64")
SUMS = "SHA256SUMS.txt"


def legacy_name(version):
    return f"nfshp2-recomp-{version_tag(version)}-Linux-x64.tar.gz"


def validate_legacy(archive):
    expected = set(COMMON) | {"nfshp2-launcher", "recomplauncher.json"}
    found = set()
    with tarfile.open(archive, "r:gz") as package:
        for member in package:
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts or "\\" in member.name:
                raise ValueError(f"Invalid legacy archive path: {member.name}")
            if member.isdir():
                continue
            name = path.as_posix()
            if not member.isfile() or name not in expected or name in found:
                raise ValueError(f"Disallowed legacy archive entry: {member.name}")
            if name == "nfshp2-launcher" and not member.mode & 0o111:
                raise ValueError("Legacy launcher lost its executable permission.")
            source_name = "scripts/nfshp2-launcher" if name == "nfshp2-launcher" else name
            with package.extractfile(member) as stream:
                if sha256(stream) != checksum(ROOT / source_name):
                    raise ValueError(f"Legacy file differs from the tagged source: {name}")
            found.add(name)
    if found != expected:
        raise ValueError("Legacy RecompLauncher archive is incomplete.")


def checksum(path):
    if not path.is_file() or path.is_symlink():
        raise ValueError(f"Expected a regular asset file: {path.name}")
    with path.open("rb") as stream:
        return sha256(stream)


def check_sums(folder, names):
    sums = {}
    for line in (folder / SUMS).read_text(encoding="ascii").splitlines():
        found = re.fullmatch(r"([a-f0-9]{64})  ([a-zA-Z0-9_.-]+)", line)
        if not found or found[2] in sums:
            raise ValueError("Unexpected checksum list format or duplicate asset.")
        sums[found[2]] = found[1]
    if set(sums) != set(names):
        raise ValueError("Checksum asset names do not match the required assets.")
    for name, expected in sums.items():
        if checksum(folder / name) != expected:
            raise ValueError(f"Checksum mismatch: {name}")


def reviewed(archive, platform_name, version, revision):
    info = inspect_archive(archive, require_review=True, expected_platform=platform_name)
    if info.get("buildMetadata") != {"version": version, "commit": revision}:
        raise ValueError(f"Version or source revision mismatch: {archive.name}")
    hashes = {row["path"]: row.get("sha256") for row in info["files"]}
    if any(hashes.get(name) != checksum(ROOT / name) for name in GRAPHICAL):
        raise ValueError(f"Setup files differ from the tagged source: {archive.name}")
    return info


def original_inventory(info):
    return {key: value for key, value in info.items() if key not in ("buildMetadata", "noticeText")}


def notice_section(platform_name, text):
    normalized = "\n".join(text.splitlines()).rstrip()
    return f"=== {platform_name} ===\n{normalized}\n\n"


def assemble(input_dir, output, version, revision):
    if output.exists():
        raise ValueError(f"Output already exists: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix="release-assets-") as temporary:
        stage = Path(temporary) / output.name
        stage.mkdir()
        notices = []
        assets = []
        for target in PLATFORMS:
            source = input_dir / f"launcher-{target}"
            name = archive_name(target, version)
            names = [name, legacy_name(version)] if target.startswith("linux") else [name]
            if not source.is_dir():
                raise ValueError(f"Missing reviewed {target} package artifact. Inspect CI redistribution reports.")
            check_sums(source, names)
            info = reviewed(source / name, target, version, revision)
            external = json.loads((source / INVENTORY).read_bytes())
            if external != original_inventory(info):
                raise ValueError(f"Detached inventory differs from the archive for {target}.")
            notice = (source / NOTICES).read_bytes()
            expected = next(row["sha256"] for row in info["files"] if row["path"] == NOTICES)
            if hashlib.sha256(notice).hexdigest() != expected:
                raise ValueError(f"Detached notices differ from the archive for {target}.")
            notices.append(notice_section(target, notice.decode("utf-8")))
            inventory_name = f"component-inventory-{target}.json"
            shutil.copyfile(source / INVENTORY, stage / inventory_name)
            assets.append(inventory_name)
            for filename in names:
                shutil.copyfile(source / filename, stage / filename)
                assets.append(filename)
        (stage / NOTICES).write_text("".join(notices), encoding="utf-8", newline="\n")
        assets.append(NOTICES)
        (stage / SUMS).write_text("".join(f"{checksum(stage / name)}  {name}\n" for name in sorted(assets)),
                                 encoding="ascii", newline="\n")
        verify(stage, version, revision)
        stage.replace(output)


def verify(folder, version, revision):
    legacy = legacy_name(version)
    names = {legacy, NOTICES}
    for target in PLATFORMS:
        names.add(archive_name(target, version))
        names.add(f"component-inventory-{target}.json")
    if set(path.name for path in folder.iterdir()) != names | {SUMS}:
        raise ValueError("Draft directory does not contain the exact required asset set.")
    check_sums(folder, names)
    validate_legacy(folder / legacy)
    notices = []
    for target in PLATFORMS:
        info = reviewed(folder / archive_name(target, version), target, version, revision)
        attached = json.loads((folder / f"component-inventory-{target}.json").read_bytes())
        if attached != original_inventory(info):
            raise ValueError(f"Draft inventory mismatch for {target}.")
        notices.append(notice_section(target, info["noticeText"]))
    if (folder / NOTICES).read_text(encoding="utf-8") != "".join(notices):
        raise ValueError("Draft notices differ from the reviewed platform notices.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("assemble", "verify"))
    parser.add_argument("--version", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--input", type=Path)
    args = parser.parse_args()
    try:
        version, revision = version_tag(args.version), commit_id(args.revision)
        if args.mode == "assemble":
            if not args.input:
                raise ValueError("--input is required for assembly.")
            assemble(args.input, args.output, version, revision)
        else:
            verify(args.output, version, revision)
    except (OSError, ValueError, KeyError, tarfile.TarError) as error:
        parser.error(str(error))
    print(f"Verified the reviewed release asset set for {version} at {revision}.")


if __name__ == "__main__":
    main()
