#!/usr/bin/env python3
"""Build an optional RomFS frame-rate mod from the player's extracted Unreal config files."""
import argparse
import hashlib
import re
import struct
import tempfile
from pathlib import Path

GAMES = Path(__file__).resolve().parents[1] / 'nxnative/dm/games'


def config_files(recipe, root):
    files = {}
    for line in recipe.read_text(encoding='utf-8').splitlines():
        if not line or line.startswith('#'):
            continue
        name, digest, old, new = line.split('\t')
        if name in files:
            raise ValueError(f'{name}: duplicate recipe entry')
        data = (root / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f'{name}: configuration differs from the tested build')
        before, after = old.encode('ascii'), new.encode('ascii')
        lines = data.splitlines(keepends=True)
        if sum(src.rstrip(b'\r\n') == before for src in lines) != 1:
            raise ValueError(f'{name}: expected exactly one {old!r}')
        files[name] = b''.join(after + src[len(before):] if src.rstrip(b'\r\n') == before else src for src in lines)
    return files


def fstring(text):
    data = text.encode('ascii') + b'\0'
    return struct.pack('<i', len(data)) + data


def patch_pak(files):
    """UE v8 (five compression slots), plain entries with a SHA-1 index."""
    data = bytearray()
    index = bytearray(fstring('../../../') + struct.pack('<i', len(files)))
    for name, contents in files.items():
        attributes = struct.pack('<qqi', len(contents), len(contents), 0) + hashlib.sha1(contents).digest() + bytes(5)
        index.extend(fstring(name) + struct.pack('<q', len(data)) + attributes)
        data.extend(bytes(8) + attributes + contents)
    footer = bytes(17) + struct.pack('<IIqq', 0x5a6f12e1, 8, len(data), len(index))
    return data + index + footer + hashlib.sha1(index).digest() + bytes(160)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('title_id', help='16-digit title ID')
    parser.add_argument('extracted', type=Path, help='directory containing the original project Config tree')
    parser.add_argument('mod', type=Path, help='output mod directory')
    args = parser.parse_args()
    if not re.fullmatch('[0-9A-Fa-f]{16}', args.title_id):
        parser.error('invalid title ID')
    try:
        files = config_files(GAMES / args.title_id.upper() / 'unreal_fps.tsv', args.extracted)
        projects = {name.split('/')[0] for name in files}
        if len(projects) != 1:
            raise ValueError('expected configuration for one project')
        project = projects.pop()
        dest = args.mod / 'romfs' / project / 'Content/Paks' / f'{project}-NX2AFrameRate_P.pak'
        blob = patch_pak(files)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            temp = Path(tmp) / dest.name
            temp.write_bytes(blob)
            temp.replace(dest)
        print(dest)
    except (OSError, ValueError) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
