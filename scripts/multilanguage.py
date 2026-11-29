#!/usr/bin/env python3
"""Prepare the community language-menu patch for the verified US executable."""
from pathlib import Path
import struct
import sys
from nfshp2 import DISC_HASH as ELF_SHA256, Installation, SetupError

ADDRESSES = (0x0016F908, 0x001EEC0C)
REPLACEMENT = 0x0000102D


def file_offset(data, address):
    table, = struct.unpack_from('<I', data, 28)
    stride, count = struct.unpack_from('<HH', data, 42)
    for index in range(count):
        kind, offset, virtual, _, size, _, _, _ = struct.unpack_from('<8I', data, table + index * stride)
        if kind == 1 and virtual <= address and address + 4 <= virtual + size:
            return offset + address - virtual
    raise ValueError(f'Patch address {address:08X} is outside the executable.')


def main():
    if len(sys.argv) != 2:
        sys.exit('Usage: python3 scripts/multilanguage.py /path/to/disc.iso')
    root = Path(__file__).resolve().parents[1]
    setup = Installation(root=root)
    local = setup.data
    try:
        _, data = setup.verified_program(Path(sys.argv[1]), ELF_SHA256)
    except (OSError, SetupError) as error:
        sys.exit(str(error))
    for address in ADDRESSES:
        offset = file_offset(data, address)
        # Both verified sites are calls. The full executable hash above checks
        # the exact original bytes without publishing them in this setup.
        if struct.unpack_from('<I', data, offset)[0] >> 26 != 3:
            sys.exit(f'Expected a call at {address:08X}; refusing to patch.')
    target = local / 'multilanguage' / 'SLUS-20362_1D2818AF.pnach'
    target.parent.mkdir(parents=True, exist_ok=True)
    content = ('gametitle=Need for Speed - Hot Pursuit 2 (USA)\n'
               '// Language-menu unlock by Felixthecat1970, shared in issue #1.\n'
               '[Unlock multilanguage for USA]\n' +
               ''.join(f'patch=0,EE,{0x20000000 | address:08X},extended,{REPLACEMENT:08X}\n'
                       for address in ADDRESSES))
    if not target.exists() or target.read_text() != content:
        temporary = target.with_suffix('.tmp')
        temporary.write_text(content)
        temporary.replace(target)
    print(target)


if __name__ == '__main__':
    main()
