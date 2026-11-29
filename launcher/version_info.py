"""Build metadata stored with a launcher archive."""
import json
from pathlib import Path
import re
import subprocess

VERSION_FILE = "version.json"
VERSION_PATTERN = r"v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
SHA_PATTERN = r"[a-f0-9]{40}"
DEVELOPMENT = {"version": "development", "commit": None}


def version_tag(value):
    if not re.fullmatch(VERSION_PATTERN, value):
        raise ValueError("Release versions must look like v1.2.3.")
    return value


def commit_id(value):
    if not isinstance(value, str) or not re.fullmatch(SHA_PATTERN, value):
        raise ValueError("Expected a full Git commit ID.")
    return value


def git_output(root, *arguments):
    return subprocess.check_output(["git", "-C", str(root), *arguments], stderr=subprocess.PIPE,
                                   text=True, timeout=20).strip()


def build_metadata(root, version=None):
    if version:
        version_tag(version)
    try:
        head = commit_id(git_output(root, "rev-parse", "HEAD"))
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        if version:
            raise ValueError("A release build requires its Git checkout and tag.") from error
        return DEVELOPMENT.copy()
    if version:
        tagged = git_output(root, "rev-parse", f"refs/tags/{version}^{{commit}}")
        if tagged != head or git_output(root, "status", "--porcelain", "--untracked-files=all"):
            raise ValueError(f"Release {version} requires a clean checkout at its exact tagged commit.")
    return {"version": version or "development", "commit": head}


def metadata_text(metadata):
    return json.dumps(metadata, indent=2, sort_keys=True) + "\n"


def read_metadata(path):
    try:
        data = json.loads(Path(path).read_bytes())
        if data["version"] != "development":
            version_tag(data["version"])
            commit_id(data["commit"])
        elif data["commit"] is not None:
            commit_id(data["commit"])
        return data
    except (OSError, ValueError, KeyError, TypeError):
        return DEVELOPMENT.copy()


def archive_name(platform_name, version=None):
    if platform_name not in ("windows-x86_64", "linux-x86_64"):
        raise ValueError(f"Unsupported package target: {platform_name}")
    suffix = "zip" if platform_name.startswith("windows") else "tar.gz"
    if version:
        return f"nfshp2-recomp-{version_tag(version)}-{platform_name}.{suffix}"
    label = "Windows" if suffix == "zip" else "Linux"
    return f"NFSHP2-Launcher-{label}-x64.{suffix}"
