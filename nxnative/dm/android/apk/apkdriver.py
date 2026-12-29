#!/usr/bin/env python3
# apkdriver.py: an installed port's APK again with another Vulkan driver library (DM_VK_DRIVER, gfx_vk_core.c vk_init), or with none (the device's own driver), and/or with its
# host library built again (--host: porter host), without the game's files: every other entry is kept as it is, the ZIP is written and signed again by apksign.py with the
# player's key (the same signer, so it installs over the app and keeps its saves). --asset NAME=FILE puts FILE in as assets/NAME, replacing an entry of that name (porter host: the
# overlay's font, which an APK ported before it came lacks).
# The driver is loaded through libadrenotools and its hook libraries, also carried by Java-activity ports with in-game driver import. A custom driver needs these hooks.
# Usage: apkdriver.py <in.apk> <out.apk> <key.json> [--driver <lib.so> | --system] [--host <libdmhost.so>] [--asset NAME=FILE ...]   → prints the driver library's name in the APK ('' with --system)
import argparse, hashlib, json, os, re, struct, sys, zipfile
from pathlib import Path

from apksign import DeflatedEntry, build_zip, must_store, sign_v2

ABI = 'lib/arm64-v8a/'
OWN = {'libdmhost.so', 'libadrenotools.so', 'libhook_impl.so', 'libmain_hook.so', 'libfile_redirect_hook.so', 'libgsl_alloc_hook.so'}
NEEDS = {'libadrenotools.so', 'libhook_impl.so', 'libmain_hook.so', 'libfile_redirect_hook.so', 'libgsl_alloc_hook.so'}   # what loads a driver (porter/pipeline.py ADRENOTOOLS_LIBS)


def lib_name(path):   # the package manager extracts only lib*.so from lib/<abi>/ (porter/pipeline.py driver_lib_name)
    n = os.path.basename(path)
    return n if n.startswith('lib') else 'lib' + n


KEEP = object()   # rebuild(driver=KEEP): the driver library the APK has stays
LABEL_DIR = 'assets/vulkan-driver/'
LSFG_ASSET = 'assets/lsfg/Lossless.dll'
LSFG_LOCAL = Path(__file__).resolve().parents[4] / 'tools/lsfg/Lossless.dll'
# Only this local 3.3.0.0 build is eligible for automatic inclusion. Imports use the shader-set check.
LSFG4_SHA256 = '91bf76c28891de37b93ebf34c21b4f195da518a0a6f69e9f5dd642e04bb0d540'


def update_vela(entries, stage):
    # Preserve a port's opt-out and never downgrade its bridge to a pre-hardware stage.
    if not stage or not any(name == ABI + 'libbanana_vela.so' for name, _, _ in entries):
        return entries
    from vela_stage import validated_stage
    try:
        libraries, assets = validated_stage(stage)
    except ValueError as e:
        raise SystemExit(str(e))
    if 'vela/fg/mlfi/warp_mlfi_bm.spv' not in assets:
        return entries
    replace = {ABI + p.name for p in libraries}
    kept = [e for e in entries if e[0] not in replace and not e[0].startswith('assets/vela/fg/')]
    kept.extend((ABI + p.name, p.read_bytes(), 16384) for p in libraries)
    kept.extend(('assets/' + n, data, 4) for n, data in assets.items())
    return kept


def package_lsfg(entries, omit):
    # A host update without a local DLL keeps the APK's existing default unless explicitly omitted.
    if not omit and not LSFG_LOCAL.exists():
        return entries
    entries = [e for e in entries if e[0] != LSFG_ASSET]
    if not omit:
        if not LSFG_LOCAL.is_file() or LSFG_LOCAL.stat().st_size > 32 * 1024 * 1024:
            raise SystemExit(f'Invalid {LSFG_LOCAL}. Use --no-lsfg-dll to omit it.')
        data = LSFG_LOCAL.read_bytes()
        if hashlib.sha256(data).hexdigest() != LSFG4_SHA256:
            raise SystemExit(f'Unexpected LSFG 4.0 DLL at {LSFG_LOCAL}. Use --no-lsfg-dll to omit it.')
        entries.append((LSFG_ASSET, data, 4))
        print('Bundling local Lossless.dll for private use. Use --no-lsfg-dll to omit it.', file=sys.stderr)
    return entries


def lsfg_notices():
    here = Path(__file__).resolve().parent
    paths = {name: here / name for name in ('lsfg-vk-LICENSE.txt', 'lsfg4-COPYING.txt', 'lsfg4-NOTICE.txt')}
    paths['dxbc-LICENSE.txt'] = here.parents[1] / 'third_party/dxbc/LICENSE.md'
    return [('META-INF/' + name, path.read_bytes(), 4) for name, path in paths.items()]


def driver_label(path, data):
    # Mesa reports e.g. "27.0.0-devel". The distributor's R number often lives only in the unpacked ZIP's metadata or name.
    sources = [path.stem]
    if re.search(r'(?i)turnip|freedreno|(?:^|[-_ ])v?\d+\.\d+\.\d+[-_ ]r\d+', path.parent.name):
        sources.append(path.parent.name)
    try:
        with path.with_name('meta.json').open('rb') as f:
            meta = json.loads(f.read(65536))
        if isinstance(meta, dict) and meta.get('libraryName') == path.name:
            # Gen8 releases share Mesa's version string. Keep the distributor's build number in the package menu.
            name = meta.get('name')
            if isinstance(name, str) and re.fullmatch(r'Turnip Gen[0-9]+ V[0-9]+', name, re.I | re.ASCII):
                return name.upper()
            sources[:0] = [s for s in (meta.get('name'), meta.get('driverVersion')) if isinstance(s, str)]
    except (OSError, ValueError, RecursionError):
        pass
    mesa = re.search(rb'\bMesa (\d+\.\d+\.\d+)(?:-([Rr]\d+))?', data)
    version = mesa[1].decode() if mesa else ''
    revision = mesa[2].decode().upper() if mesa and mesa[2] else ''
    for source in sources:
        match = re.search(r'(?<![0-9])([0-9]+\.[0-9]+\.[0-9]+)(?![0-9])', source)
        if match:
            if version and match[1] != version: continue
            version = match[1]
        if not revision:
            rev = re.search(r'(?i)(?:^|[-_ (])r(?:ev(?:ision)?[. _-]*)?([0-9]+)(?![a-z0-9])', source)
            if rev: revision = 'R' + rev[1]
    if not version: return ''
    turnip = mesa or any('turnip' in s.lower() or 'freedreno' in s.lower() for s in sources)
    return ('TURNIP ' if turnip else '') + version + ('-' + revision if revision else '')


def driver_entries(driver):
    path = Path(driver)
    name, data = lib_name(path), path.read_bytes()
    entries = [(ABI + name, data, 16384)]
    label = driver_label(path, data)
    if label: entries.append((LABEL_DIR + name + '.txt', label.encode('ascii'), 4))
    return entries


def kept_entry(z, info):
    if info.compress_type != zipfile.ZIP_DEFLATED or must_store(info.filename) or info.compress_size >= info.file_size:
        return z.read(info)
    # Keep ZipFile's local-header, overlap and CRC checks. Bound the inflated
    # working set and copy only the raw DEFLATE stream, excluding data descriptors.
    with z.open(info) as entry:
        while entry.read(256 * 1024):
            pass
    z.fp.seek(info.header_offset + 26)
    name_len, extra_len = struct.unpack('<HH', z.fp.read(4))
    z.fp.seek(name_len + extra_len, os.SEEK_CUR)
    payload = z.fp.read(info.compress_size)
    if len(payload) != info.compress_size:
        raise zipfile.BadZipFile(f'Truncated entry: {info.filename}')
    return DeflatedEntry(payload, info.file_size, info.CRC)


def rebuild(src, driver=KEEP, host=None, assets=None, previous_driver=None):
    """src's entries with every driver library dropped and driver (a path, or None for the device's own) added, libdmhost.so replaced by host (a path) when given, and
    assets ({name: path}) put in as assets/<name>, an entry of that name replaced, the others added after the APK's own:
    ([(name, data, align)], dropped names, the driver library's name)"""
    with zipfile.ZipFile(src) as z:
        return rebuild_entries(z, src, driver, host, assets, previous_driver)


def rebuild_entries(z, src, driver, host, assets, previous_driver):
    if any(i.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) for i in z.infolist()):
        raise SystemExit(f'{src}: unsupported APK compression method (expected stored or deflated entries)')
    libs = {os.path.basename(i.filename) for i in z.infolist() if i.filename.startswith(ABI)}
    if 'libdmhost.so' not in libs: raise SystemExit(f'{src}: not an nx2android port (no {ABI}libdmhost.so)')
    if driver not in (KEEP, None) and not NEEDS <= libs:
        raise SystemExit(f'{src} has no libadrenotools (it was ported without --vulkan-driver): port the game again with --vulkan-driver once; later driver changes need no game files')
    from vela_stage import LIBRARIES
    candidates = libs - OWN - set(LIBRARIES)
    if previous_driver is not None:
        candidates &= {previous_driver}
    elif len(candidates) > 1:
        if driver is not KEEP: raise SystemExit('APK contains multiple extra libraries: specify --previous-driver from DM_VK_DRIVER')
        candidates.clear()
    assets = dict(assets or {}); entries, dropped, kept = [], [], ''
    for i in z.infolist():
        base = os.path.basename(i.filename)
        if driver is not KEEP and i.filename.startswith(LABEL_DIR): continue
        if i.filename.startswith(ABI) and base in candidates:
            if driver is KEEP: kept = base
            else: dropped.append(base); continue
        if host and i.filename == ABI + 'libdmhost.so':
            data = Path(host).read_bytes()
        elif i.filename.startswith('assets/') and i.filename[7:] in assets:
            data = Path(assets[i.filename[7:]]).read_bytes()
        else:
            data = kept_entry(z, i)
        entries.append((i.filename, data, 16384 if i.filename.startswith('lib/') else 4))
    have = {e for e, _, _ in entries}
    if host:
        notices = lsfg_notices()
        names = {e[0] for e in notices}
        entries = [e for e in entries if e[0] not in names] + notices
    entries += [(f'assets/{n}', open(f, 'rb').read(), 4) for n, f in assets.items() if f'assets/{n}' not in have]
    if driver is KEEP: return entries, dropped, kept
    added = ''
    if driver:
        added = lib_name(driver)
        if added in OWN or added in libs - candidates: raise SystemExit(f'{driver}: name conflicts with a packaged library')
        at = next(n for n, (e, _, _) in enumerate(entries) if e == ABI + 'libdmhost.so') + 1
        entries[at:at] = driver_entries(driver)
    return entries, dropped, added


def main():
    p = argparse.ArgumentParser(description='an installed port\'s APK with another Vulkan driver library, signed again with the same key')
    p.add_argument('src'); p.add_argument('out'); p.add_argument('key')
    g = p.add_mutually_exclusive_group(); g.add_argument('--driver', help='the driver library (.so, such as Mesa\'s Turnip)'); g.add_argument('--system', action='store_true', help='no driver library: the device\'s own')
    p.add_argument('--previous-driver', help='installed DM_VK_DRIVER library name (empty for the system driver)')
    p.add_argument('--host', help='libdmhost.so built again from this checkout (porter host); the driver stays unless --driver / --system is given')
    p.add_argument('--vela-stage', type=Path, help='upgrade an existing Vela installation with a Fast Hardware stage on --host')
    p.add_argument('--no-lsfg-dll', action='store_true', help='remove the bundled Lossless.dll on a host update')
    p.add_argument('--asset', action='append', default=[], metavar='NAME=FILE', help='FILE as assets/NAME, replacing an entry of that name (porter host: the overlay font)')
    a = p.parse_args()
    if a.vela_stage and not a.host: p.error('--vela-stage requires --host')
    if a.no_lsfg_dll and not a.host: p.error('--no-lsfg-dll requires --host')
    if not (a.driver or a.system or a.host or a.asset): p.error('give --driver, --system, --host or --asset')
    if any('=' not in x or x.startswith('=') for x in a.asset): p.error('--asset takes NAME=FILE')
    assets = {n: f for n, _, f in (x.partition('=') for x in a.asset)}
    entries, dropped, added = rebuild(a.src, None if a.system else a.driver or KEEP, a.host, assets, a.previous_driver)
    if a.host:
        entries = update_vela(entries, a.vela_stage)
        entries = package_lsfg(entries, a.no_lsfg_dll)
    kj = json.load(open(a.key)); k = {n: int(v) for n, v in kj.items() if n != 'cert'}; crt = bytes.fromhex(kj['cert'])
    z, cd, eocd = build_zip(entries)
    open(a.out, 'wb').write(sign_v2(z, cd, eocd, k, crt))
    print(json.dumps({'driver': added, 'dropped': dropped}))


if __name__ == '__main__': sys.exit(main())
