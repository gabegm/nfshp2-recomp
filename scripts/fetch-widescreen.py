#!/usr/bin/env python3
"""Fetch the pinned widescreen and controller patch after validating the disc."""
import hashlib
from pathlib import Path
import sys
import urllib.request
from nfshp2 import DISC_HASH as ELF_SHA256, Installation, SetupError

REVISION = '8afa626253d5fdcb23e660314779c91e6b8cbb8a'
NAME = 'SLUS-20362_1D2818AF.pnach'
PATCH_SHA256 = '44e4db575bf821702fc7f015fd3ba7333c58bfff8e273e4879a3ac56a2c36f46'
URL = f'https://raw.githubusercontent.com/PCSX2/pcsx2_patches/{REVISION}/patches/{NAME}'


def main():
    if len(sys.argv) != 2:
        sys.exit('Usage: python3 scripts/fetch-widescreen.py /path/to/disc.iso')
    root = Path(__file__).resolve().parents[1]
    setup = Installation(root=root)
    local = setup.data
    try:
        setup.verified_program(Path(sys.argv[1]), ELF_SHA256)
    except (OSError, SetupError) as error:
        sys.exit(str(error))
    target = local / 'widescreen' / NAME
    if target.exists():
        patch = target.read_bytes()
    else:
        print(f'Downloading PCSX2 patch revision {REVISION} into .local/', file=sys.stderr)
        with urllib.request.urlopen(URL, timeout=30) as response:
            patch = response.read(1 << 20)
    if hashlib.sha256(patch).hexdigest() != PATCH_SHA256:
        sys.exit('Community patch checksum mismatch; refusing to apply it.')
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        temporary = target.with_suffix('.download')
        temporary.write_bytes(patch)
        temporary.replace(target)
    print(target)


if __name__ == '__main__':
    main()
