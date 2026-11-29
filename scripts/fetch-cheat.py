#!/usr/bin/env python3
"""Fetch a pinned optional game patch for the verified US executable."""
import hashlib
import importlib.util
import os
from pathlib import Path
import sys
import urllib.request

REVISION = 'f63492f8ce9bbbf8eba57b2616fed3bc17c0740f'
ELF_SHA256 = '7335b8ed479481082c648958f4b5be4da65b74d042d0ab2f5237df801eafacc2'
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
    local = Path(os.environ.get('NFSHP2_DATA', root / '.local'))
    upstream = Path(os.environ.get('NFSHP2_UPSTREAM', local / 'ps2-native-recomp'))
    spec = importlib.util.spec_from_file_location('upstream_pnach', upstream / 'scripts/pnach.py')
    pnach = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pnach)
    serial, _, data = pnach.read_program(sys.argv[2])
    if serial != 'SLUS-20362' or hashlib.sha256(data).hexdigest() != ELF_SHA256:
        sys.exit('The optional game patches support only the verified US SLUS-20362 executable.')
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
