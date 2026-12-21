#!/usr/bin/env python3
# mkapk.py: build and sign a code-less NativeActivity APK with the Python standard library only (no JDK, no Android SDK).
#   binary AndroidManifest.xml (AXML) -> compressed APK -> APK Signature Scheme v2 (RSA-2048, SHA-256) with a self-signed cert.
# Usage: mkapk.py <lib.so> <out.apk> [key.json] [--package P] [--label L] [--lib NAME] [--landscape] [--icon icon.png [--icon-fg fg.png --icon-bg bg.png]] [--release] [--version-code N] [--version-name V]   (the key is created on first use and reused, so reinstalls keep the same signer)
import hashlib, json, os, struct, sys, time

from pathlib import Path
import argparse as _ap
_p = _ap.ArgumentParser(); _p.add_argument('so'); _p.add_argument('out'); _p.add_argument('key', nargs='?'); _p.add_argument('--package', default='org.nx2a.probe')
_p.add_argument('--label', default='NX2A Probe'); _p.add_argument('--lib', default='probe'); _p.add_argument('--landscape', action='store_true')
_vela = _p.add_mutually_exclusive_group()
_vela.add_argument('--vela-stage', type=Path, help='override tools/vela-stage for an NVN game (or use BananaNative Gradle debug intermediates)')
_vela.add_argument('--no-vela-stage', action='store_true', help='omit the Vela bridge, QNN runtime, MLFI FG2 and Universal SR assets')
_p.add_argument('--extra-so', action='append', default=[], help='another arm64 library packed beside the main one (a Vulkan validation layer)')
_p.add_argument('--driver', help='the original Vulkan library, alongside its optional meta.json')
_p.add_argument('--icon', help='launcher icon (a PNG, used at its own size: nodpi)')
_p.add_argument('--icon-fg', help='with --icon-bg: an adaptive icon\'s foreground layer (a PNG of the 108 dp layer, the launcher\'s mask shows the middle 72 dp); --icon stays for older launchers')
_p.add_argument('--icon-bg', help='the adaptive icon\'s background layer (a PNG, like --icon-fg)')
_p.add_argument('--asset', action='append', default=[], metavar='NAME=FILE', help='a file the app reads with AAssetManager as NAME (assets/NAME in the APK): the gamepad theme')
_p.add_argument('--dex', help='optional classes.dex for a custom NativeActivity')
_p.add_argument('--compose-dir', help='build the Android UI and resources in this directory')
_p.add_argument('--compose-sdk', help='Android SDK root for the Android UI')
_p.add_argument('--activity', default='android.app.NativeActivity', help='NativeActivity class name')
_p.add_argument('--release', action='store_true', help='not debuggable')
_p.add_argument('--game-mode-performance', action='store_true', help='declare Performance Game Mode (requires the native NVN pacing policy)')
_p.add_argument('--version-code', type=int, default=1, help='versionCode: a later port of the game must have a higher one to install over it')
_p.add_argument('--version-name', default='1.0', help='versionName: the version the player sees (the game\'s display version)'); ARGS = _p.parse_args()
# Direct NVN builds also use the local stage when Porter did not supply a path.
if ARGS.lib == 'dmhost' and ARGS.game_mode_performance and not ARGS.no_vela_stage and ARGS.vela_stage is None:
    local_stage = Path(__file__).resolve().parents[4] / 'tools/vela-stage'
    if local_stage.exists():
        ARGS.vela_stage = local_stage
    else:
        print('Vela stage missing. Building without NPU frame generation.', file=sys.stderr)
if ARGS.vela_stage:
    stage = ARGS.vela_stage
    libs = stage / 'jniLibs/arm64-v8a'
    assets = stage / 'assets/vela/fg'
    if not libs.is_dir() and (stage / 'stripped_native_libs').is_dir():
        libs = stage / 'stripped_native_libs/debug/stripDebugDebugSymbols/out/lib/arm64-v8a'
        assets = stage / 'assets/debug/mergeDebugAssets/vela/fg'
    libraries = [libs / ('lib' + name + '.so') for name in
                 ('banana_vela', 'QnnHtp', 'QnnSystem', 'QnnHtpV81', 'QnnHtpV81Stub', 'QnnHtpV81Skel', 'QairtHtpV81Skel')]
    graph = assets / 'mlfi/mlfi_fg2_192_s160_3lvl_u8.bin'
    for p in libraries:
        if not p.is_file() or not p.stat().st_size: _p.error(f'incomplete Vela stage: {p}')
    bridge = libraries[0].read_bytes()
    # b13ff793 constructs numbered shader paths at runtime. Check the
    # midpoint interface even on a stripped Gradle build.
    pan = b'pan_est_\0' in bridge or b'edge_snap480_\0' in bridge
    edge = (b'pan_est_', b'edge_snap480_', b'activity_detail.spv',
            b'DM_VELA_PAN', b'DM_VELA_POWER') if pan else (b'edge_snap480.spv',)
    for symbol in (b'vela_init', b'vela_interpolate_dispatch', graph.stem.encode(), b'activity.spv', *edge):
        if symbol + b'\0' not in bridge:
            _p.error(f'incompatible MLFI FG2 bridge: missing {symbol.decode()}')
    # 98e436f7 removed the multi-model entry points and the activity
    # shader's 4-byte push constant together. Never mix the two layouts.
    retired = (b'vela_interpolate_rife\0', b'vela_interpolate_model\0', b'vela_interpolate_format\0')
    legacy = sum(symbol in bridge for symbol in retired)
    if legacy not in (0, len(retired)) or (pan and (legacy or b'edge_snap480.spv\0' in bridge)):
        _p.error(f'inconsistent Vela bridge entry points: {libraries[0]}')
    # The 0.32.1 pack, decode and warp modules retain their old names but
    # changed interfaces. Numbered pan modules cannot be interchanged either.
    manifest = Path(__file__).with_name('vela_fg2_0321.sha256')
    current = {assets / name: digest for digest, name in
               (line.split() for line in manifest.read_text(encoding='ascii').splitlines())}
    if pan:
        shaders = list(current)
    else:
        shaders = [assets / 'activity.spv', assets / 'edge_snap480.spv']
        shaders.extend(assets / 'mlfi' / name for name in ('pack_mlfi_qrgb.spv', 'pack_mlfi_fused.spv',
                       'decode_mlfi_s1.spv', 'decode_mlfi_s3.spv', 'warp_mlfi.spv'))
    if not legacy:
        expected = {graph, *shaders}
        # BananaNative also builds a prediction shader. Leave it out of Balanced APKs.
        if pan: expected.add(assets / 'mlfi/warp_predict.spv')
        for asset in assets.rglob('*'):
            if asset.is_file() and asset not in expected:
                _p.error(f'unexpected asset in FG2-only stage: {asset}')
    if not graph.is_file() or hashlib.sha256(graph.read_bytes()).hexdigest() != 'c5ef16bf1719abbc97d68aed1193d1693992a159cc9e95f722e98bd30a1d3b3f':
        _p.error(f'missing or unexpected Vela Package 40 v81 graph: {graph}')
    for p in shaders:
        if not p.is_file(): _p.error(f'incomplete Vela stage: {p}')
        shader = p.read_bytes()
        if len(shader) < 20 or len(shader) % 4 or shader[:4] != b'\x03\x02\x23\x07':
            _p.error(f'invalid Vela SPIR-V: {p}')
        digest = hashlib.sha256(shader).hexdigest()
        if pan or p.name == 'activity.spv':
            expected_sha = '10e9ed8ea0cf9a3ff8730039a9f50d65f0995a5565dfb481a2f487a7a9e2a90a' if legacy else current[p]
            if digest != expected_sha:
                _p.error(f'{p.name} does not match the Vela bridge. Rebuild both in a fresh stage: {p}')
        elif p.stem in ('pack_mlfi_qrgb', 'decode_mlfi_s1', 'warp_mlfi') and digest == current[p]:
            _p.error(f'Vela 0.32.1 shader with an older bridge: {p}')
    # FSR4 files in a BananaNative stage are unrelated to Universal SR.
    # SR is optional, but a bridge exporting this ABI requires its complete pack.
    if b'vela_universal_balanced\0' in bridge:
        if not pan: _p.error('Vela Balanced SR requires the 0.32.1 bridge')
        manifest = Path(__file__).with_name('vela_sr_0321.sha256')
        for line in manifest.read_text(encoding='ascii').splitlines():
            digest, name = line.split()
            path = assets.parent / 'sr' / name
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                _p.error(f'missing or unexpected Vela Balanced SR asset: {path}')
            ARGS.asset.append(f'vela/sr/{name}={path}')
    ARGS.extra_so.extend(map(str, libraries))
    ARGS.asset.extend(f'vela/fg/{p.relative_to(assets).as_posix()}={p}' for p in (graph, *shaders))
PKG, LIB, LABEL = ARGS.package, ARGS.lib, ARGS.label
if ARGS.activity != 'android.app.NativeActivity' and not (ARGS.dex or ARGS.compose_dir): _p.error('--activity requires --dex or --compose-dir')
if ARGS.compose_dir and (ARGS.dex or not ARGS.compose_sdk or ARGS.activity not in ('org.nx2a.GameActivity', 'org.nx2a.ExternalActivity', 'org.nx2a.KeyboardExternalActivity')):
    _p.error('--compose-dir requires --compose-sdk and a game UI activity, and is exclusive with --dex')
if bool(ARGS.icon_fg) != bool(ARGS.icon_bg) or (ARGS.icon_fg and not ARGS.icon): _p.error('--icon-fg and --icon-bg go together, with --icon')
MIN_SDK, TARGET_SDK = 29, 36
ANDROID_NS = 'http://schemas.android.com/apk/res/android'
# configChanges: what the game takes without its activity made again. Android relaunches the activity for any other change while it runs, and that ends the game
# (front_android.c on_destroy: one game per process): switching dark mode (uiMode) ended Link's Awakening in the emulator's Android 13 image. The rest are what
# Android can change during play (a keyboard or controller connected, split screen, the language, the font size): the set game engines declare
CONFIG_CHANGES = (0x0001 | 0x0002 | 0x0004 | 0x0008 | 0x0010 | 0x0020 | 0x0040 | 0x0080 | 0x0100 | 0x0200 | 0x0400 | 0x0800 | 0x1000 | 0x2000 | 0x4000
                  | 0x10000000 | 0x40000000)   # mcc mnc locale touchscreen keyboard keyboardHidden navigation orientation screenLayout uiMode screenSize
                                               # smallestScreenSize density layoutDirection colorMode fontWeightAdjustment fontScale

# ---------------- binary XML ----------------
ATTR_IDS = {  # android: attribute resource IDs (frameworks/base/core/res/res/values/public.xml)
    'label': 0x01010001, 'icon': 0x01010002, 'name': 0x01010003, 'hasCode': 0x0101000c, 'debuggable': 0x0101000f, 'exported': 0x01010010,
    'configChanges': 0x0101001f, 'screenOrientation': 0x0101001e, 'value': 0x01010024, 'resource': 0x01010025, 'minSdkVersion': 0x0101020c, 'versionCode': 0x0101021b,
    'versionName': 0x0101021c, 'targetSdkVersion': 0x01010270, 'maxSdkVersion': 0x01010271, 'isGame': 0x010103f4, 'extractNativeLibs': 0x010104ea, 'appCategory': 0x01010545,
    'required': 0x0101028e, 'requestLegacyExternalStorage': 0x01010603, 'enableOnBackInvokedCallback': 0x0101066c, 'drawable': 0x01010199,
    'supportsPerformanceGameMode': 0x01010657}   # framework public-final.xml; GameModeConfig since API33
T_REF, T_STRING, T_INT_DEC, T_INT_HEX, T_BOOL = 0x01, 0x03, 0x10, 0x11, 0x12
ICON_ID, ICON_FG_ID, ICON_BG_ID = 0x7f010000, 0x7f010001, 0x7f010002   # drawable/icon, icon_fg, icon_bg in resources.arsc (res_table)
# A plain icon is drawn small on a white disc by Android 8+ launchers; an adaptive one fills the launcher's icon shape
ADAPTIVE_ICON = ('adaptive-icon', [], [('background', [(True, 'drawable', ('ref', ICON_BG_ID))], []), ('foreground', [(True, 'drawable', ('ref', ICON_FG_ID))], [])])
GAME_MODE_ID = 0x7f020000   # xml/game_mode_config; drawable IDs stay unchanged
GAME_MODE_CONFIG = ('game-mode-config', [(True, 'supportsPerformanceGameMode', True)], [])

# (tag, [(ns_android?, name, value)], children)
MANIFEST = ('manifest', [(False, 'package', PKG), (True, 'versionCode', ARGS.version_code), (True, 'versionName', ARGS.version_name)], [
    ('uses-sdk', [(True, 'minSdkVersion', MIN_SDK), (True, 'targetSdkVersion', TARGET_SDK)], []),
    ('uses-permission', [(True, 'name', 'android.permission.VIBRATE')], []),   # rumble and the touch gamepad's taps (a normal permission: granted at install)
    # Local play over the LAN (env.txt's DM_LAN=1, hle_ldn.c / hle_socket.c): sockets, the Wi-Fi address, and a multicast lock without which the Wi-Fi driver drops the broadcasts
    # other players scan with. All normal permissions (granted at install); a game with DM_LAN off opens no socket
    ('uses-permission', [(True, 'name', 'android.permission.INTERNET')], []),
    ('uses-permission', [(True, 'name', 'android.permission.ACCESS_NETWORK_STATE')], []),
    ('uses-permission', [(True, 'name', 'android.permission.ACCESS_WIFI_STATE')], []),
    ('uses-permission', [(True, 'name', 'android.permission.CHANGE_WIFI_MULTICAST_STATE')], []),
    # A RomFS read from a folder outside the app's files folder (porter install --romfs-at: a game dump another app also reads, a folder on the SD card; env.txt's DM_ROMFS):
    # All files access from Android 11 (an appop, off until porter's `appops set` or the player's switch in Settings turns it on), and on Android 10, which has no
    # All files access, READ_EXTERNAL_STORAGE in the legacy storage view (requestLegacyExternalStorage below; `pm grant`). Neither is asked for at run time, so a port
    # that reads its RomFS from its files folder runs as before; requestLegacyExternalStorage is ignored from Android 11 with this target SDK
    ('uses-permission', [(True, 'name', 'android.permission.MANAGE_EXTERNAL_STORAGE')], []),
    ('uses-permission', [(True, 'name', 'android.permission.READ_EXTERNAL_STORAGE'), (True, 'maxSdkVersion', 29)], []),
    ('application', [(True, 'label', LABEL)] + ([(True, 'icon', ('ref', ICON_ID))] if ARGS.icon else []) + [(True, 'hasCode', bool(ARGS.dex or ARGS.compose_dir)), (True, 'debuggable', not ARGS.release), (True, 'isGame', True), (True, 'extractNativeLibs', True),
        (True, 'requestLegacyExternalStorage', True),
        (True, 'appCategory', 0),   # a game (appCategory game = 0, and the older isGame): Android's game mode and game dashboard, and the device maker's game tools, apply to it
        # no predictive back: from target SDK 36 the system takes the back gesture itself and finishes the activity, which ends the game (front_android.c on_destroy), without
        # dispatching KEYCODE_BACK; opted out, the gesture comes as the Back key, which opens the front end's menu
        (True, 'enableOnBackInvokedCallback', False)], ([
        # #294: opt in only with the matching native performance policy; this mode replaces OEM interventions.
        ('meta-data', [(True, 'name', 'android.game_mode_config'), (True, 'resource', ('ref', GAME_MODE_ID))], []),
        ('meta-data', [(True, 'name', 'com.android.app.gamemode.performance.enabled'), (True, 'value', True)], []),   # Android 12, before XML config
        ] if ARGS.game_mode_performance else []) + [
        ('activity', [(True, 'name', ARGS.activity), (True, 'exported', True), (True, 'configChanges', ('hex', CONFIG_CHANGES))] + ([(True, 'screenOrientation', 6)] if ARGS.landscape else []), [
            ('meta-data', [(True, 'name', 'android.app.lib_name'), (True, 'value', LIB)], []),
            ('intent-filter', [], [
                ('action', [(True, 'name', 'android.intent.action.MAIN')], []),
                ('category', [(True, 'name', 'android.intent.category.LAUNCHER')], [])])])])])

if ARGS.vela_stage:
    application = next(node for node in MANIFEST[2] if node[0] == 'application')
    application[2].append(('uses-native-library', [(True, 'name', 'libcdsprpc.so'), (True, 'required', False)], []))

def axml(root):
    # string pool: attribute names that carry resource IDs come first, in resource-map order
    res_names = sorted({n for _, n, _ in walk_attrs(root) if n in ATTR_IDS}, key=lambda n: ATTR_IDS[n])
    strings = list(res_names)
    def s(x):
        if x not in strings: strings.append(x)
        return strings.index(x)
    s('android'); s(ANDROID_NS)
    body = []
    def chunk(t, hsize, payload): return struct.pack('<HHI', t, hsize, 8 + len(payload)) + payload
    def node(n, line=[1]):
        tag, attrs, kids = n
        enc = []
        for is_ns, name, v in attrs:
            ns = s(ANDROID_NS) if is_ns else 0xffffffff
            if isinstance(v, bool): raw, dt, data = 0xffffffff, T_BOOL, 0xffffffff if v else 0
            elif isinstance(v, int): raw, dt, data = 0xffffffff, T_INT_DEC, v
            elif isinstance(v, tuple): raw, dt, data = 0xffffffff, T_REF if v[0] == 'ref' else T_INT_HEX, v[1]
            else: raw, dt, data = s(v), T_STRING, s(v)
            enc.append((ATTR_IDS.get(name, 0xffffffff) if is_ns else 0xffffffff, struct.pack('<IIIHBBI', ns, s(name), raw, 8, 0, dt, data)))
        enc.sort(key=lambda a: a[0])   # resource-ID attributes ascending, plain ones (package) last
        a = b''.join(e for _, e in enc)
        body.append(chunk(0x0102, 16, struct.pack('<II', line[0], 0xffffffff) + struct.pack('<IIHHHHHH', 0xffffffff, s(tag), 20, 20, len(attrs), 0, 0, 0) + a))
        line[0] += 1
        for k in kids: node(k)
        body.append(chunk(0x0103, 16, struct.pack('<IIII', line[0], 0xffffffff, 0xffffffff, s(tag)))); line[0] += 1
    ns = struct.pack('<IIII', 1, 0xffffffff, s('android'), s(ANDROID_NS))
    node(root)
    nodes = chunk(0x0100, 16, ns) + b''.join(body) + chunk(0x0101, 16, ns)
    # UTF-16 string pool
    offs, data = [], b''
    for x in strings:
        offs.append(len(data)); u = x.encode('utf-16-le'); data += struct.pack('<H', len(x)) + u + b'\0\0'
    data += b'\0' * (-len(data) % 4)
    hdr = struct.pack('<IIIII', len(strings), 0, 0, 28 + 4 * len(strings), 0)
    pool = chunk(0x0001, 28, hdr + b''.join(struct.pack('<I', o) for o in offs) + data)
    rmap = chunk(0x0180, 8, b''.join(struct.pack('<I', ATTR_IDS[n]) for n in res_names))
    return chunk(0x0003, 8, pool + rmap + nodes)

# ---------------- resources.arsc: the icon's drawables ----------------
def rchunk(t, hsize, header, body=b''): return struct.pack('<HHI', t, hsize, hsize + len(body)) + header + body
def string_pool(strings):   # UTF-16 string pool chunk
    offs, data = [], b''
    for x in strings:
        offs.append(len(data)); data += struct.pack('<H', len(x)) + x.encode('utf-16-le') + b'\0\0'
    data += b'\0' * (-len(data) % 4)
    return rchunk(0x0001, 28, struct.pack('<IIIII', len(strings), 0, 0, 28 + 4 * len(strings), 0), b''.join(struct.pack('<I', o) for o in offs) + data)
NODPI = struct.pack('<I', 64) + b'\0' * 10 + struct.pack('<H', 0xffff) + b'\0' * 48                                       # ResTable_config: density nodpi, the rest any
ANYDPI_V26 = struct.pack('<I', 64) + b'\0' * 10 + struct.pack('<H', 0xfffe) + b'\0' * 8 + struct.pack('<HH', 26, 0) + b'\0' * 36   # density anydpi, sdkVersion 26
def res_table(drawables, game_mode=False):   # drawable i is ICON_ID + i; the optional Game Mode XML is type 2, entry 0
    default = struct.pack('<I', 64) + b'\0' * 60
    groups = [drawables] + ([[('game_mode_config', [(default, 'res/xml/game_mode_config.xml')])]] if game_mode else [])
    paths = [p for group in groups for _, files in group for _, p in files]
    types, keys = string_pool(['drawable', 'xml'] if game_mode else ['drawable']), string_pool([n for group in groups for n, _ in group])
    # an entry with files for more than one config varies by density and SDK version (ResTable_config CONFIG_DENSITY | CONFIG_VERSION)
    typs, key_base = b'', 0
    for type_id, group in enumerate(groups, 1):
        if not group: continue
        typs += rchunk(0x0202, 16, struct.pack('<BBHI', type_id, 0, 0, len(group)), b''.join(struct.pack('<I', 0x0500 if len(f) > 1 else 0) for _, f in group))
        for config in dict.fromkeys(c for _, files in group for c, _ in files):
            offs, entries = [], b''
            for i, (_, files) in enumerate(group):
                path = dict(files).get(config)
                if path is None: offs.append(0xffffffff); continue   # NO_ENTRY: no file for this config
                offs.append(len(entries)); entries += struct.pack('<HHI', 8, 0, key_base + i) + struct.pack('<HBBI', 8, 0, T_STRING, paths.index(path))
            typs += rchunk(0x0201, 20 + 64, struct.pack('<BBHII', type_id, 0, 0, len(group), 20 + 64 + 4 * len(group)) + config,
                           b''.join(struct.pack('<I', o) for o in offs) + entries)
        key_base += len(group)
    name = PKG.encode('utf-16-le')[:254].ljust(256, b'\0')
    pkg = rchunk(0x0200, 288, struct.pack('<I', 0x7f) + name + struct.pack('<IIIII', 288, len(groups), 288 + len(types), key_base, 0), types + keys + typs)
    return rchunk(0x0002, 12, struct.pack('<I', 1), string_pool(paths) + pkg)

def walk_attrs(n):
    for a in n[1]: yield a
    for k in n[2]: yield from walk_attrs(k)

from apksign import build_zip, cert, gen_key, sign_v2

def main():
    so, out = ARGS.so, ARGS.out
    keyf = ARGS.key if ARGS.key else os.path.join(os.path.dirname(os.path.abspath(out)), 'probe-signing-key.json')
    if os.path.exists(keyf): k = {a: int(v) for a, v in json.load(open(keyf)).items() if a != 'cert'}; crt = bytes.fromhex(json.load(open(keyf))['cert'])
    else:
        t = time.time(); k = gen_key(); crt = cert(k)
        json.dump({**{a: str(v) for a, v in k.items()}, 'cert': crt.hex()}, open(keyf, 'w'))
        print(f'new signing key {keyf} ({time.time() - t:.1f} s)')
    if ARGS.compose_dir:
        from compose_apk import build_shell
        entries = build_shell(ARGS, ANDROID_NS, MANIFEST, ADAPTIVE_ICON, GAME_MODE_CONFIG)
    else:
        entries = [('AndroidManifest.xml', axml(MANIFEST), 4)]
    entries.append((f'lib/arm64-v8a/lib{LIB}.so', open(so, 'rb').read(), 16384))
    if LIB == 'dmhost':
        license_path = os.path.join(os.path.dirname(__file__), 'lsfg-vk-LICENSE.txt')
        with open(license_path, 'rb') as f:
            entries.append(('META-INF/lsfg-vk-LICENSE.txt', f.read(), 4))
    if ARGS.dex: entries.append(('classes.dex', open(ARGS.dex, 'rb').read(), 4))
    if ARGS.driver:
        from apkdriver import driver_entries
        entries += driver_entries(ARGS.driver)
    entries += [(f'lib/arm64-v8a/{os.path.basename(x)}', open(x, 'rb').read(), 16384) for x in ARGS.extra_so]
    entries += [(f'assets/{n}', open(f, 'rb').read(), 4) for n, _, f in (x.partition('=') for x in ARGS.asset)]
    drawables = []
    if ARGS.icon and not ARGS.compose_dir:
        icon = [(NODPI, 'res/drawable-nodpi-v4/icon.png')] + ([(ANYDPI_V26, 'res/drawable-anydpi-v26/icon.xml')] if ARGS.icon_fg else [])
        drawables = [('icon', icon)] + ([('icon_fg', [(NODPI, 'res/drawable-nodpi-v4/icon_fg.png')]), ('icon_bg', [(NODPI, 'res/drawable-nodpi-v4/icon_bg.png')])] if ARGS.icon_fg else [])
        entries += [('res/drawable-nodpi-v4/icon.png', open(ARGS.icon, 'rb').read(), 4)]
        if ARGS.icon_fg: entries += [('res/drawable-anydpi-v26/icon.xml', axml(ADAPTIVE_ICON), 4), ('res/drawable-nodpi-v4/icon_fg.png', open(ARGS.icon_fg, 'rb').read(), 4),
                                     ('res/drawable-nodpi-v4/icon_bg.png', open(ARGS.icon_bg, 'rb').read(), 4)]
    if not ARGS.compose_dir:
        if drawables or ARGS.game_mode_performance: entries.append(('resources.arsc', res_table(drawables, ARGS.game_mode_performance), 4))
        if ARGS.game_mode_performance: entries.append(('res/xml/game_mode_config.xml', axml(GAME_MODE_CONFIG), 4))
    z, cd, eocd = build_zip(entries)
    apk = sign_v2(z, cd, eocd, k, crt)
    open(out, 'wb').write(apk)
    print(f'{out}: {len(apk)} bytes, signer SHA-256 {hashlib.sha256(crt).hexdigest()[:16]}...')

if __name__ == '__main__': main()
