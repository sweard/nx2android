# A port on the device brought to this nx2android checkout's host (python -m porter host …), without the game's files: libdmhost.so is built again from the repository's
# profile (dm/android/build.py, as the port's host stage builds it: a debug build for a debuggable app) and put in place of the installed APK's by
# nxnative/dm/android/apk/apkdriver.py --host (with the overlay's font, assets/font/, which an APK ported before it came lacks), signed with the player's key (the same signer: it installs over the app, its saves stay). The data on the device is not touched.
# The game's rewritten modules on the device (mods/) must still fit the host: mods/build_src.sha256 holds the hashes of the rewriter and the patch files that made them
# (patch_nso.py), and any of them changed since (the rewriter, the SDK's patches, the game's own) needs a port again from the game's files. Other games' patch files do not matter,
# being keyed by their own build IDs. The host is built from the repository's profile, so the port must have been made from it too: its version one the profile registers and the
# hash of the game_profile.h it was built with (nx2a-data.json profile_h, which porter port writes) this checkout's, or this checkout's without defines added since (ADDED_DEFINES) that are at their off value. A port made on Windows before game.py wrote the header as bytes hashed the same header with CRLF newlines (still UTF-8), and that form is accepted too. A derived profile (a version the profile does not register, with
# its automatic alias headroom) or --alias-headroom compiled another DM_GAME_MEM_ALIAS into libdmhost.so, and the repository's would give the game a smaller alias region; --stack-headroom compiled another DM_GAME_MEM_STACK, with the same result for the stack region. Nor does a change in sdk_patches.py for other SDK builds: the cuts and observation gates it and the game's patches.py give the build IDs of
# the port's modules are checked against those mods/<module>.cuts.tsv and .obs.tsv list. A changed shader translator or data pack is not carried over either: a port again does that.
import hashlib, json, os, re, shlex, subprocess, sys, tempfile, zipfile
from pathlib import Path

from porter import datapack, paths, toolchain
from porter.adb import AdbError
from porter.driver import installed_apk
from porter.paths import DM
from porter.upstream import BuildError, android_profile, say


def module_tables(cuts_tsv, obs_tsv):
    """A rewritten module's build ID, cuts and observation gates from its mods/<module>.cuts.tsv and .obs.tsv (patch_nso.py). → {'build_id', 'cuts', 'obs'}"""
    bid, rows = '', {'cuts': [], 'obs': []}
    for kind, text in (('cuts', cuts_tsv), ('obs', obs_tsv)):
        for ln in text.splitlines():
            f = ln.rstrip('\r').split('\t')
            if f[0] == '# BUILD_ID' and len(f) > 1: bid = bid or f[1].strip().lower()
            elif len(f) >= 3 and not f[0].startswith('#'): rows[kind].append((int(f[0], 16), f[1].strip().lower(), f[2].strip().lower()))
    return {'build_id': bid, **rows}


def _tables(path):   # CUTS, OBS and FRAME_STEP of a patch file, as patch_nso.py load_patches reads them
    import importlib.util
    spec = importlib.util.spec_from_file_location(f'nx2a_host_{abs(hash(str(path)))}', path); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return {k: getattr(m, k, {}) for k in ('CUTS', 'OBS', 'FRAME_STEP')}


def sdk_patches_fit(modules, title_id, extra, tools=DM / 'tools', recipe=None):
    """True when this checkout's sdk_patches.py, with the game's own patches.py, gives each of the port's modules the cuts and observation gates it was rewritten with.
    modules: module_tables() of every module; extra: the port had patch files outside the repository (--fps60 cuts after the registered ones of main)."""
    if not modules or any(not m['build_id'] for m in modules): return False
    files = [tools / 'sdk_patches.py'] + [p for p in [DM / 'games' / title_id / 'patches.py'] if p.is_file()]
    try: tables = [_tables(p) for p in files]
    except Exception: return False
    for m in modules:
        bid = m['build_id']
        if any(bid in t['FRAME_STEP'] for t in tables[:1]): return False   # a frame step the SDK's patches now give it
        cuts = [(o, ob.lower(), nb.lower()) for t in tables for o, ob, nb, _ in t['CUTS'].get(bid, [])]
        if recipe and bid in recipe.get('omit_sdk_cuts', []): cuts = []
        obs = [(o, str(n).lower(), str(w).lower()) for t in tables for o, n, w, _ in t['OBS'].get(bid, [])]
        if recipe and recipe.get('omit_main_patches_sha256') and bid == recipe['modules']['main']['build']:
            cuts, obs = [], []
        if m['obs'] != obs: return False
        if m['cuts'] != cuts and not (extra and m['cuts'][:len(cuts)] == cuts): return False
    return True


def stale_sources(record, title_id, tools=DM / 'tools', modules=None, recipe=None):
    """The rewriter's sources that changed since the port: record is mods/build_src.sha256 ("<sha256>  <path from dm/tools>" per line); another game's patches.py is left out,
    and so is a file outside the repository (a --fps60 port's patches.py in its build folder). A changed sdk_patches.py is left out too when modules (module_tables() of the
    port's modules) show it gives them what they were rewritten with (sdk_patches_fit). → [path]"""
    out = []
    for ln in record.splitlines():
        h, _, rel = ln.strip().partition('  ')
        if not h or not rel: continue
        p = (tools / rel).resolve()
        if p.name == 'patches.py' and p.parent.parent == (DM / 'games').resolve() and p.parent.name.upper() != title_id.upper(): continue
        if DM.resolve() not in p.parents: continue
        if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest() != h: out.append(rel)
    if 'sdk_patches.py' in out and modules is not None:
        extra = any(DM.resolve() not in (tools / ln.strip().partition('  ')[2]).resolve().parents for ln in record.splitlines() if ln.strip().partition('  ')[2])
        if sdk_patches_fit(modules, title_id, extra, tools, recipe): out.remove('sdk_patches.py')
    own = DM / 'games' / title_id / 'patches.py'
    if own.is_file() and not any(Path(ln.strip().partition('  ')[2]).name == 'patches.py' and title_id.upper() in ln.upper() for ln in record.splitlines()):
        out.append(Path(os.path.relpath(own, tools)).as_posix())   # patches registered for the game since the port: its modules on the device lack them
    return out


TITLE_ID = re.compile(r'[0-9A-Fa-f]{16}')


def clean_env():   # the environment without DM_GAMES_DIR / DM_GAMES_FIRST: the host and its profile header come from the repository's profile only
    return {k: v for k, v in os.environ.items() if k not in ('DM_GAMES_DIR', 'DM_GAMES_FIRST')}


def profile_header(title_id, preset=None):
    """the game_profile.h (bytes) the repository's profile of title_id makes (dm/games/game.py header, as dm/android/build.py makes it)"""
    with tempfile.TemporaryDirectory(prefix='nx2a_profile_') as t:
        if preset:
            from porter import export_presets
            from porter.upstream import game
            g = game.Game(DM / 'games' / title_id)
            selected = export_presets.materialize(g, export_presets.load(g, preset), t, preset)
            return game.header(selected).encode()
        h = Path(t) / 'game_profile.h'
        r = subprocess.run([sys.executable, str(DM / 'games/game.py'), 'header', title_id, str(h)], capture_output=True, text=True, errors='replace', env=clean_env())
        if r.returncode or not h.is_file(): raise BuildError(f'{title_id}: the profile header did not build: ' + ((r.stderr.strip() or r.stdout.strip()).splitlines() or ['no output'])[-1])
        return h.read_bytes()


def profile_hash(title_id):
    """sha256 of the game_profile.h the repository's profile of title_id makes"""
    return hashlib.sha256(profile_header(title_id)).hexdigest()


# Header defines added to dm/games/game.py after profile_h began to be recorded, in the order they were added, each with its value when the key is off. They change no layout:
# a port made before one was added and a profile that leaves it off differ only by that line, so check_profile accepts the older hash. A new define that is off by default is appended here.
ADDED_DEFINES = (('DM_GAME_TEX_CPU_UNCACHED', '0'), ('DM_GAME_FPS_CEILING', '0'), ('DM_GAME_TBUF_2D_ROW', '0'), ('DM_GAME_TEX_SPARSE_UPLOAD', '0'), ('DM_GAME_ALIAS_WRITABLE', '0'),
                 ('DM_GAME_SHADER_KEY_SKIP_OFF', '0'), ('DM_GAME_SHADER_KEY_SKIP_LEN', '0'))
# Header lines that moved from the core into the profile without changing what the host does: the per-build tables (dm/games/game.py BUILD_TABLES) were compiled
# into every host before; a port made then has the same rows in its host, so its profile_h is the header without these lines.
MOVED_PREFIXES = (b'#define DM_GAME_FPS_LOCKS', b'#define DM_GAME_UE_MALLOC')


def without_moved(header):
    """header without the MOVED_PREFIXES lines, or None when it has none"""
    lines = header.splitlines(keepends=True); kept = [ln for ln in lines if not ln.lstrip().startswith(MOVED_PREFIXES)]
    return b''.join(kept) if len(kept) != len(lines) else None


def older_hashes(header):
    """[(names, sha256)] of header without the k most recently added defines (k = 1, 2, ...), as long as each of those is at its default value in header"""
    lines, out = header.splitlines(keepends=True), []
    def has(n): return any(ln.split()[:2] == [b'#define', n.encode()] for ln in lines)
    for k in range(1, len(ADDED_DEFINES) + 1):
        names = [(n, v) for n, v in ADDED_DEFINES[-k:] if has(n)]   # a define the header does not have is not there to drop
        if not names: continue
        drop = {f'#define {n} {v}'.encode() for n, v in names}
        if not all(any(ln.strip() == d for ln in lines) for d in drop): break
        out.append(([n for n, _ in names], hashlib.sha256(b''.join(ln for ln in lines if ln.strip() not in drop)).hexdigest()))
    return out


def windows_text(header):
    """header (UTF-8, LF) as game.py wrote it in text mode on Windows before it wrote bytes: CRLF, still UTF-8 (porter port runs game.py with PYTHONUTF8=1). None when it has no such form.
    A port made on Windows then recorded that file's hash as profile_h."""
    try: return header.decode('utf-8').replace('\n', '\r\n').encode('utf-8')
    except UnicodeError: return None


def check_profile(package, manifest, title_id):
    """Refuses (BuildError) a port not made from this checkout's profile of title_id: its version unregistered, or its profile header's hash absent or another (a header that lacks only ADDED_DEFINES at their off value is accepted). A port made on Windows before game.py wrote the header as bytes hashed the same header with CRLF newlines (still UTF-8), and that form is accepted too."""
    sys.path.insert(0, str(DM / 'games'))
    try: import game
    finally: sys.path.pop(0)
    builds = game.load(title_id).builds()
    preset = manifest.get('export_preset')
    if preset:
        from porter import export_presets
        if not isinstance(preset, dict) or set(preset) != {'name', 'sha256'}:
            raise BuildError(f'{package}: invalid export preset receipt')
        recipe = export_presets.load(game.Game(DM / 'games' / title_id), preset['name'])
        current = export_presets.digest(recipe)
        receipts = json.loads((DM / 'games' / title_id / export_presets.FILE).read_text()).get('compatible_receipts', {})
        if (preset['sha256'] != current and receipts.get(str(preset['sha256'])) != current) or recipe['version'] != manifest.get('version'):
            raise BuildError(f'{package}: export preset changed; port the game again')
    ver = manifest.get('version', '')
    if ver not in builds:
        raise BuildError(f'{package}: {ver or "no version"} is not a version the profile of {title_id} registers ({", ".join(builds) or "none"}): the port came from a derived profile '
                         f'with its own alias region; port the game again')
    if not manifest.get('profile_h'):
        raise BuildError(f'{package}: no profile_h in nx2a-data.json (a data pack made before nx2android recorded the profile the host was built from): port the game again')
    header = profile_header(title_id, preset['name'] if preset else None).replace(b'\r\n', b'\n')
    moved = without_moved(header)
    for variant in (header, windows_text(header), moved, moved and windows_text(moved)):
        if variant is None: continue
        if manifest['profile_h'] == hashlib.sha256(variant).hexdigest(): return
        for names, h in older_hashes(variant):
            if manifest['profile_h'] == h:
                say(f'{package}: the host on the device was built before {", ".join(names)} existed in the profile header; they are off (default) in this checkout\'s profile of {title_id}, so the update goes on')
                return
    raise BuildError(f'{package}: the host on the device was built from another profile of {title_id} than this checkout\'s (another layout, --alias-headroom, --stack-headroom or a derived profile): '
                     f'port the game again')


def checkpoint_build(adb, package, src, requested):
    # Field hosts (including releases predating this CLI) look up this exact Java callback in checkpoint_ui.c.
    if requested is False: return False
    try:
        with zipfile.ZipFile(src) as apk:
            if requested is None and b'offerRuntimeCheckpoint\0' not in apk.read('lib/arm64-v8a/libdmhost.so'):
                return False
            dex = apk.read('classes.dex') if 'classes.dex' in apk.namelist() else b''
    except (OSError, KeyError, zipfile.BadZipFile) as exc:
        raise BuildError(f'{package}: could not inspect the installed host: {exc}') from exc
    launcher = adb.shell(f'cmd package resolve-activity --brief -a android.intent.action.MAIN -c android.intent.category.LAUNCHER {shlex.quote(package)}')
    callbacks = ('offerCheckpoint', 'offerRuntimeCheckpoint', 'checkpointStatus', 'requestCheckpoint', 'chooseCheckpoint', 'saveConflictId', 'resolveSaveConflict')
    launchers = launcher.splitlines()
    single = f'{package}/org.nx2a.GameActivity' in launchers
    external = (f'{package}/org.nx2a.KeyboardExternalActivity' in launchers
                and b'Lorg/nx2a/CheckpointActivity;\0' in dex)
    if not (single or external) or not all(name.encode() + b'\0' in dex for name in callbacks):
        raise BuildError(f'{package}: the installed activity lacks the runtime checkpoint UI; rebuild the APK with porter port --field-checkpoint')
    shaders = shlex.quote(datapack.files_folder(package) + '/shaders.dmsv')
    if adb.shell(f'test -s {shaders} && echo present', check=False).strip() != 'present':
        raise BuildError(f'{package}: runtime checkpoints require the NVN/Vulkan data pack (missing shaders.dmsv)')
    return True


def materialize_host_profile(g, recipe, root, name, main, env_text):
    """Keep the archived layout when an installed pack has since enabled reviewed engine rates."""
    from porter import export_presets
    omitted = recipe.get('omit_tables', [])
    # Android applies env.txt in order. The last assignment wins.
    review = next((line.rstrip().partition('=')[2] for line in reversed(env_text.splitlines())
                   if line.startswith('DM_FPS_REVIEW=')), None)
    if 'fps_locks.tsv' in omitted and review == '1':
        rates = android_profile.fps_reviews(g).get(main)
        if main != recipe['modules']['main']['build'] or not rates or rates.method != 'locks':
            raise BuildError(f'{g.id}: no matching FPS lock table for main Build ID {main!r}')
        recipe = {**recipe, 'omit_tables': [table for table in omitted if table != 'fps_locks.tsv']}
    return export_presets.materialize(g, recipe, root, name)


def update(adb, package, jobs=os.cpu_count() or 8, *, field_checkpoint=None, no_lsfg_dll=False, no_vela_stage=False):
    """package's libdmhost.so built again from this checkout and installed. → {'package', 'title_id', 'debug', 'host', 'field_checkpoint'}"""
    files = datapack.files_folder(package)
    try: manifest = json.loads(adb.read_text(f'{files}/nx2a-data.json') or '{}')
    except ValueError: manifest = {}
    if not isinstance(manifest, dict): manifest = {}
    title_id = manifest.get('title_id', '')
    if not title_id: raise BuildError(f'{package}: no title ID in {files}/nx2a-data.json (a data pack made before nx2android wrote one): port the game again')
    if not isinstance(title_id, str) or not TITLE_ID.fullmatch(title_id): raise BuildError(f'{package}: {title_id!r} in {files}/nx2a-data.json is not a title ID (16 hexadecimal digits)')
    title_id = title_id.upper()
    if not (DM / 'games' / title_id / 'game.tsv').is_file():
        raise BuildError(f'{package}: no profile of {title_id} in this checkout (an experimental port\'s profile stays in its build folder): port the game again')
    check_profile(package, manifest, title_id)
    recipe = None
    preset = manifest.get('export_preset')
    if preset:
        from porter import export_presets
        from porter.upstream import game
        recipe = export_presets.load(game.Game(DM / 'games' / title_id), preset['name'])
    record = adb.read_text(f'{files}/mods/build_src.sha256')
    if not record.strip(): raise BuildError(f'{package}: no mods/build_src.sha256 on the device: port the game again')
    names = sorted({n.strip().rsplit('/', 1)[-1][:-len('.cuts.tsv')] for n in adb.shell(f'ls {shlex.quote(files)}/mods', check=False).split() if n.strip().endswith('.cuts.tsv')})
    modules = [module_tables(adb.read_text(f'{files}/mods/{n}.cuts.tsv'), adb.read_text(f'{files}/mods/{n}.obs.tsv')) for n in names]
    stale = stale_sources(record, title_id, modules=modules, recipe=recipe)
    if stale: raise BuildError(f'{package}: the game\'s code on the device was rewritten with other sources than this checkout\'s ({", ".join(stale)}): port the game again from its files')
    debug = 'DEBUGGABLE' in adb.shell(f'dumpsys package {shlex.quote(package)} | grep -m1 flags=', check=False)
    ndk, _ = toolchain.find_ndk()
    if not ndk: raise BuildError('no Android NDK found: python -m porter tools --download')
    with tempfile.TemporaryDirectory(prefix='nx2a_host_') as t:
        build_env = clean_env()
        fixups = adb.read_text(f'{files}/mods/main.fixups.tsv')
        match = re.search(r'^# BUILD_ID\s+([0-9a-f]{32})\s*$', fixups, re.MULTILINE)
        main = match[1] if match else ''
        if recipe:
            pdir = Path(t) / 'profile'
            env_text = adb.read_text(f'{files}/env.txt') if 'fps_locks.tsv' in recipe.get('omit_tables', []) else ''
            materialize_host_profile(game.Game(DM / 'games' / title_id), recipe, pdir, preset['name'], main, env_text)
            build_env.update(DM_GAMES_DIR=str(pdir), DM_GAMES_FIRST='1')
        src, out = Path(t) / 'installed.apk', Path(t) / 'host.apk'
        adb.run('pull', installed_apk(adb, package), src, timeout=600)
        enabled = checkpoint_build(adb, package, src, field_checkpoint)
        registered = main in android_profile.checkpoint_builds(title_id)
        checkpoint_args = ['--field-checkpoint'] if enabled else []
        if enabled and not registered:
            if not main:
                raise BuildError(f'{package}: runtime checkpoints require a valid main Build ID in mods/main.fixups.tsv')
            checkpoint_args += ['--checkpoint-build', main]
        mode = 'experimental' if enabled and not registered else 'enabled' if enabled else 'disabled'
        say(f'Runtime checkpoints: {mode} for {title_id} / {main or "unknown build"}')
        say(f'{package}: building the host of {title_id} ({"debug" if debug else "release"} build)')
        r = subprocess.run([sys.executable, str(DM / 'android/build.py'), '--game', title_id, '--ndk', str(ndk), '--out', t, '--lib', '--jobs', str(jobs)] + ([] if debug else ['--release']) + checkpoint_args,
                           capture_output=True, text=True, errors='replace', env=build_env)
        so = Path(t) / 'libdmhost.so'
        if r.returncode or not so.is_file(): raise BuildError(f'{package}: the host did not build: ' + ((r.stderr.strip() or r.stdout.strip()).splitlines() or ['no output'])[-1])
        from porter.pipeline import ui_font_assets   # the overlay's font: an APK ported before it came has none, and the new host looks for it
        fonts = [a for n, f in ui_font_assets().items() for a in ('--asset', f'{n}={f}')]
        stage = paths.LOCAL_TOOLS / 'vela-stage'
        if not stage.exists(): stage = paths.player_tools() / 'vela-stage'
        r = subprocess.run([sys.executable, str(DM / 'android/apk/apkdriver.py'), str(src), str(out), str(paths.signing_key()), '--host', str(so)] + fonts
                           + (['--vela-stage', str(stage.resolve())] if not no_vela_stage and stage.exists() else [])
                           + (['--no-lsfg-dll'] if no_lsfg_dll else []),
                           capture_output=True, text=True, errors='replace')
        if r.returncode: raise BuildError((r.stderr.strip() or r.stdout.strip()).splitlines()[-1])
        size = so.stat().st_size
        adb.shell(f'am force-stop {shlex.quote(package)}', check=False)
        try: adb.install(out, package)
        except AdbError as e: raise BuildError(str(e)) from e
    say(f'{package}: host of this checkout installed ({size / 2**20:.1f} MB); the game\'s data on the device is unchanged')
    return {'package': package, 'title_id': title_id, 'debug': debug, 'host': size, 'field_checkpoint': enabled}
