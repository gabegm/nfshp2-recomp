#!/usr/bin/env python3
"""Validate an overlapping runtime patch stack privately before updating sources."""
from pathlib import Path, PurePosixPath
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile


def git(directory, *args, check=True):
    result = subprocess.run(['git', '-C', str(directory), *map(str, args)],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if check and result.returncode:
        raise RuntimeError(result.stderr.decode(errors='replace').strip())
    return result


def digest(data):
    return hashlib.sha256(data).hexdigest()


def replace_file(target, data):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".nfshp2-patch-", delete=False) as output:
            temporary = Path(output.name)
            output.write(data)
        temporary.chmod(stat.S_IMODE(target.stat().st_mode))
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def finish_transaction(upstream):
    journal = upstream / ".nfshp2-patches.json"
    if not journal.exists():
        return
    entries = json.loads(journal.read_bytes())
    replacements = []
    for name, entry in entries.items():
        target = source_path(upstream, name)
        current = digest(target.read_bytes())
        data = bytes.fromhex(entry["replacement"])
        if current not in (entry["original"], digest(data)):
            raise RuntimeError(f"Runtime file changed during an interrupted patch operation: {name}")
        if current != digest(data):
            replacements.append((target, data))
    for target, data in replacements:
        replace_file(target, data)
    journal.unlink()


def source_path(upstream, name):
    path = PurePosixPath(name)
    source = upstream / name
    if (path.is_absolute() or any(part in ('..', '.git') for part in path.parts)
            or source.is_symlink() or not source.is_file() or not source.resolve().is_relative_to(upstream)):
        raise ValueError(f'Expected a safe, existing runtime source: {name}')
    return source


def apply_series(upstream, patches, *, verify=False, write=True):
    upstream = Path(upstream).resolve()
    journal = upstream / ".nfshp2-patches.json"
    if write and not verify:
        finish_transaction(upstream)
    elif not write and journal.exists():
        raise RuntimeError("An interrupted runtime patch installation requires repair.")
    patches = [Path(patch).resolve() for patch in patches]
    if not patches:
        raise ValueError('At least one patch is required.')
    paths = set()
    for patch in patches:
        for row in git(upstream, 'apply', '--numstat', '-z', patch).stdout.split(b'\0'):
            if row:
                name = row.decode().split('\t', 2)[2]
                source_path(upstream, name)
                paths.add(name)
    paths = sorted(paths)
    original = {name: (upstream / name).read_bytes() for name in paths}
    with tempfile.TemporaryDirectory(prefix='runtime-patches-', dir=upstream.parent) as folder:
        staging = Path(folder)
        git(staging, 'init', '-q')
        git(staging, 'config', '--local', 'core.autocrlf', 'false')
        if verify:
            changed_paths = set(git(upstream, 'diff', '--no-ext-diff', '--name-only', '-z', 'HEAD').stdout.decode().split('\0'))
            untracked = git(upstream, 'ls-files', '--others', '--exclude-standard', '-z').stdout
            extra = changed_paths - set(paths) - {""}
            generated = (".nfshp2-", "third_party/", "build/", "games/", "generated/", "log/")
            unexpected = [path for path in untracked.decode().split("\0") if path and not path.startswith(generated)]
            if extra or unexpected:
                raise RuntimeError("Unexpected upstream sources. Use an isolated pinned checkout or explicitly enable NFSHP2_DEVELOPER=1.")
        allowed = {}
        for name in paths:
            target = staging / name
            target.parent.mkdir(parents=True, exist_ok=True)
            data = git(upstream, 'show', 'HEAD:' + name).stdout if verify else original[name]
            target.write_bytes(data)
            allowed[name] = {digest(data)}
        if not verify:
            # Developer use still supports applying overlapping patches to a custom base.
            for patch in reversed(patches):
                if git(staging, 'apply', '--reverse', '--check', patch, check=False).returncode == 0:
                    git(staging, 'apply', '--reverse', patch)
        for patch in patches:
            git(staging, 'apply', '--check', patch)
            git(staging, 'apply', patch)
            if verify:
                for name in paths:
                    allowed[name].add(digest((staging / name).read_bytes()))
        if verify and any(digest(data) not in allowed[name] for name, data in original.items()):
            raise RuntimeError("Modified runtime sources differ from the pinned patch stack.")
        changed = {name: (staging / name).read_bytes() for name in paths
                   if (staging / name).read_bytes() != original[name]}
        if changed and not write:
            raise RuntimeError("Runtime patch stack changed. Rebuild this profile.")
        if any((upstream / name).read_bytes() != data for name, data in original.items()):
            raise RuntimeError('Runtime sources changed during validation; retry after editing finishes.')
        if verify and journal.exists():
            journal.unlink()
        if changed:
            entries = {name: {"original": digest(original[name]), "replacement": data.hex()}
                       for name, data in changed.items()}
            with tempfile.NamedTemporaryFile(dir=upstream, prefix=".nfshp2-journal-", delete=False) as output:
                temporary = Path(output.name)
                output.write(json.dumps(entries).encode())
                output.flush()
                os.fsync(output.fileno())
            temporary.replace(upstream / ".nfshp2-patches.json")
            finish_transaction(upstream)
    return len(changed)


if __name__ == '__main__':
    try:
        if len(sys.argv) < 3:
            raise ValueError('Usage: apply-runtime-patches.py UPSTREAM PATCH [PATCH ...]')
        verify = '--verify' in sys.argv[2:]
        check = '--check' in sys.argv[2:]
        patches = [arg for arg in sys.argv[2:] if arg not in ('--verify', '--check')]
        changed = apply_series(sys.argv[1], patches, verify=verify, write=not check)
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(f'Runtime patch validation failed: {error}')
    print(f'Verified {len(patches)} runtime patches; updated {changed} source files.')
