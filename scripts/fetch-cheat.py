#!/usr/bin/env python3
"""Fetch a pinned optional game patch for the verified US executable."""
import hashlib
import os
from pathlib import Path
import sys
import urllib.request
from nfshp2 import DISC_HASH as ELF_SHA256, Installation, SetupError

REVISION = 'f63492f8ce9bbbf8eba57b2616fed3bc17c0740f'
PATCHES = {
    'no-catchup': (
        'Disable%20Catchup/SLUS-20362_1D2818AF_no-catchup.pnach',
        '462fb2359b382a8c9a3f46ffad159b366170d49be2269b0fdaf3bc9604d2e3dc',
    ),
    'speed-boost': (
        'Speed%20Boost%20for%20all%20cars/SLUS-20362_1D2818AF_nitro.pnach',
        'ddb06da928bda834ee80c791bb8923d1285f552547ee0d8c41edb021805ddd13',
    ),
}


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in PATCHES:
        sys.exit('Usage: python3 scripts/fetch-cheat.py {no-catchup|speed-boost} /path/to/disc.iso')
    root = Path(__file__).resolve().parents[1]
    setup = Installation(root=root)
    local = setup.data
    try:
        setup.verified_program(Path(sys.argv[2]), ELF_SHA256)
    except (OSError, SetupError) as error:
        sys.exit(str(error))
    path, expected_hash = PATCHES[sys.argv[1]]
    cache = Path(os.environ.get('NFSHP2_PATCH_CACHE', local / 'cheats'))
    target = cache / Path(path).name
    if target.exists():
        patch = target.read_bytes()
    else:
        url = f'https://raw.githubusercontent.com/CookiePLMonster/Console-Cheat-Codes/{REVISION}/PS2/Need%20for%20Speed%20Hot%20Pursuit%202/{path}'
        print(f'Downloading pinned {sys.argv[1]} patch into .local/', file=sys.stderr)
        with urllib.request.urlopen(url, timeout=30) as response:
            patch = response.read(1 << 20)
    if hashlib.sha256(patch).hexdigest() != expected_hash:
        sys.exit('Optional game patch checksum mismatch; refusing to apply it.')
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        temporary = target.with_suffix('.download')
        temporary.write_bytes(patch)
        temporary.replace(target)
    print(target)


if __name__ == '__main__':
    main()
