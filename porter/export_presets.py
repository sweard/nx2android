"""Version-bound export recipes stored with a game's profile.

Materialize ordinary profile files, then use the normal porter stages. Recipes
never contain player settings, save paths, checkpoints, keys or executable code.
"""
import hashlib
import json
import re
import shutil
from pathlib import Path

from porter import toolchain
from porter.upstream import BuildError, android_profile, game


FILE = 'export_presets.json'
OMIT_TABLES = {'fps_locks.tsv', 'ue_malloc.tsv'}
PROFILE_SOURCES = ('game.tsv', 'android.tsv', 'fps_locks.tsv', 'ue_malloc.tsv', 'checkpoint_heap.tsv')


def profile_sources(g):
    """Pin inherited configuration so later profile defaults cannot silently drift."""
    return {name: hashlib.sha256((g.dir / name).read_bytes()).hexdigest()
            if (g.dir / name).is_file() else None for name in PROFILE_SOURCES}


def load(g, name):
    try:
        data = json.loads(g.table(FILE).read_text(encoding='utf-8'))
        if data['schema'] != 1: raise ValueError('unsupported schema')
        recipe = data['presets'][name]
        if recipe['profile_sources'] != profile_sources(g):
            raise ValueError('base profile changed; review the archived export before updating its source hashes')
        version = recipe['version']
        registered = g.builds()[version]
        if recipe['display'] != registered['display']: raise ValueError('display version differs')
        if set(recipe['modules']) != set(g.words('modules')): raise ValueError('module list differs')
        for module, row in recipe['modules'].items():
            if row['build'] != registered[module]: raise ValueError(f'{module} Build ID differs')
        if set(recipe.get('omit_tables', [])) - OMIT_TABLES: raise ValueError('invalid omitted table')
        sdk = recipe['modules'].get('sdk', {}).get('build')
        if any(bid != sdk for bid in recipe.get('omit_sdk_cuts', [])):
            raise ValueError('only this version\'s SDK cuts may be omitted')
        if recipe.get('omit_sdk_cuts') and recipe['modules']['sdk']['cuts']:
            raise ValueError('omitted SDK must have an empty recorded cut list')
        if 'omit_main_patches_sha256' in recipe:
            main = recipe['modules']['main']
            if main['cuts'] or main['obs'] or hashlib.sha256(g.table('patches.py').read_bytes()).hexdigest() != recipe['omit_main_patches_sha256']:
                raise ValueError('review game patches before reproducing this archived export')
        if not re.fullmatch(r'[a-z0-9_-]+', name): raise ValueError('invalid preset name')
        allowed = {'language', 'field_checkpoint', 'native_keyboard'}
        if set(recipe['port']) - allowed: raise ValueError('unsupported port option')
        forbidden = {'title_id', 'program_id', 'modules', 'build', 'package', 'shader_versions'}
        if forbidden & recipe.get('game', {}).keys(): raise ValueError('identity override')
        return recipe
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise BuildError(f'{g.id}: invalid export preset {name!r}: {e}') from e


def digest(recipe):
    return hashlib.sha256(json.dumps(recipe, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def replace_rows(path, changes):
    lines = [l for l in path.read_text(encoding='utf-8').splitlines()
             if l.split('\t', 1)[0] not in changes]
    for key, value in changes.items():
        if not re.fullmatch(r'[a-z_]+', key): raise BuildError(f'invalid profile key {key!r}')
        for v in value if isinstance(value, list) else [value]:
            if '\n' in str(v) or '\r' in str(v): raise BuildError('multiline profile value')
            lines.append(f'{key}\t{v}')
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')


def materialize(g, recipe, root, name):
    """Return a normal Game in root/<title ID>; patches remain in the registry."""
    dest = Path(root) / g.id
    if dest.exists(): shutil.rmtree(dest)
    shutil.copytree(g.dir, dest, ignore=shutil.ignore_patterns('patches.py', '__pycache__', FILE))
    version = recipe['version']
    build = '\t'.join([version, recipe['display']] + [f'{m}={r["build"]}' for m, r in recipe['modules'].items()])
    replace_rows(dest / 'game.tsv', {**recipe.get('game', {}), 'build': build,
                                   'package': version, 'shader_versions': version, 'export_preset': name})
    replace_rows(dest / 'android.tsv', recipe.get('android', {}))
    for name in recipe.get('omit_tables', []): (dest / name).unlink(missing_ok=True)
    if recipe.get('regenerate_shaders'):
        # Tables are regenerated from this exact update by the regular split stage.
        for name in ('shader_map.tsv', 'shader_facts.tsv', 'shader_pairs.tsv', 'shader_map.tsv.conflicts.tsv'):
            (dest / name).write_text('', encoding='utf-8')
    selected = game.Game(dest)
    game.header(selected)  # validate typed profile values before the expensive stages
    android_profile.AndroidProfile(selected)
    return selected


def apply_options(options, recipe):
    if options.version and options.version != recipe['version']:
        raise BuildError('--version conflicts with the export preset')
    if options.fps60 or options.alias_headroom or options.stack_headroom or options.mt_replay or options.mods or options.aspect:
        raise BuildError('the export preset cannot be combined with mods, FPS, memory, replay or aspect-ratio overrides')
    options.version = recipe['version']
    options.alias_headroom = 0
    for key, value in recipe['port'].items():
        if key == 'language' and options.language: continue
        if key == 'field_checkpoint' and options.field_checkpoint is not None: continue
        if key == 'native_keyboard' and not options.native_keyboard:
            raise BuildError('the export preset requires the system keyboard')
        setattr(options, key, value)


def verify_modules(recipe, directory):
    from porter.upstream import nsp
    for name, row in recipe['modules'].items():
        if nsp.build_id(Path(directory) / name) != row['build']:
            raise BuildError(f'export preset: {name} Build ID mismatch; refusing to derive another layout')


def verify_driver(recipe, path):
    # Keep the original APK's evidence and receipt intact when packing the new default.
    expected = recipe['evidence']['libraries'].get(toolchain.TURNIP_LIB)
    actual = hashlib.sha256(Path(path).read_bytes()).hexdigest() if path else None
    if actual not in (expected, toolchain.TURNIP_SHA256):
        raise BuildError('export preset: use Turnip Gen8 V41 or supply the recorded driver with --vulkan-driver')


def verify_patches(recipe, directory):
    """Compare the actual rewrite receipt, including generated frame-step cuts."""
    for name, row in recipe['modules'].items():
        for kind in ('cuts', 'obs'):
            path = Path(directory) / f'{name}.{kind}.tsv'
            text = path.read_text(encoding='utf-8')
            bid = re.search(r'^# BUILD_ID\s+(\w+)', text, re.M)
            actual = [l.split('\t')[:3] for l in text.splitlines() if l and not l.startswith('#')]
            expected = [r[:3] for r in row[kind]]
            if not bid or bid[1] != row['build'] or actual != expected:
                raise BuildError(f'export preset: {name}.{kind} differs from the archived rewrite; review before exporting')
