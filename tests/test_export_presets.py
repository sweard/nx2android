"""Archived exports retain their version, layout and actual rewrite policy."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from porter import export_presets as exports, host
from porter.pipeline import Options
from porter.upstream import BuildError, android_profile, game, nsp
from test_provisional_patch_warning import fixture_nso

REPO = Path(__file__).resolve().parents[1]


class ExportPresets(unittest.TestCase):
    def test_all_archives_materialize_and_host_accepts_only_the_same_recipe(self):
        paths = sorted((REPO / 'nxnative/dm/games').glob('*/export_presets.json'))
        self.assertEqual(len(paths), 9)
        for path in paths:
            g = game.Game(path.parent)
            for name in json.loads(path.read_text())['presets']:
                recipe = exports.load(g, name)
                with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
                    one = exports.materialize(g, recipe, a, name)
                    two = exports.materialize(g, recipe, b, name)
                    enabled = g.id == '0100F2C0115B6000' and name == 'x9u'
                    if enabled:
                        self.assertEqual((one.int('mem_reserve'), one.int('mem_alias')), (0x140000000, 0x98000000))
                        self.assertFalse(one.values('sys_resource'))
                        self.assertNotEqual(one.int('mem_alias'), g.int('mem_alias'))
                    base = android_profile.header(android_profile.AndroidProfile(g))
                    exported = android_profile.header(android_profile.AndroidProfile(one))
                    for flag in ('DM_ANDROID_NO_LIMIT_DISABLES_HOLD', 'DM_ANDROID_NO_LIMIT_STARTUP_REFRESH'):
                        self.assertIn(f'#define {flag} 0\n', base)
                        self.assertIn(f'#define {flag} {int(enabled)}\n', exported)
                    self.assertIn('#define DM_ANDROID_NO_LIMIT_PREFERRED_HZ 0\n', base)
                    self.assertIn(f'#define DM_ANDROID_NO_LIMIT_PREFERRED_HZ {120 if enabled else 0}\n', exported)
                    self.assertEqual(game.header(one), game.header(two))
                    self.assertFalse((one.dir / 'patches.py').exists())
                    manifest = {'version': recipe['version'], 'profile_h': hashlib.sha256(game.header(one).encode()).hexdigest(),
                                'export_preset': {'name': name, 'sha256': exports.digest(recipe)}}
                    host.check_profile('org.example.test', manifest, g.id)
                    for old, current in json.loads(path.read_text()).get('compatible_receipts', {}).items():
                        if current == exports.digest(recipe):
                            manifest['export_preset']['sha256'] = old
                            host.check_profile('org.example.test', manifest, g.id)
                    manifest['export_preset']['sha256'] = '0' * 64
                    with self.assertRaisesRegex(BuildError, 'preset changed'):
                        host.check_profile('org.example.test', manifest, g.id)

    def test_memory_and_runtime_env_are_not_inherited_from_other_exports(self):
        g = game.load('010062E01FE0C000')
        r = exports.load(g, 'x9u')
        with tempfile.TemporaryDirectory() as root:
            selected = exports.materialize(g, r, root, 'x9u')
            self.assertEqual(selected.int('mem_reserve'), 0x940000000)
            self.assertEqual(selected.int('mem_alias'), 0x918000000)
            self.assertEqual(android_profile.AndroidProfile(selected).env, [])
            self.assertNotEqual(g.int('mem_alias'), selected.int('mem_alias'))
        for external in (True, False):
            o = Options(Path('.'), external_display=external)
            exports.apply_options(o, r)
            self.assertEqual(o.external_display, external)
            self.assertTrue(o.field_checkpoint)
        o = Options(Path('.'), version='v0')
        with self.assertRaisesRegex(BuildError, 'version conflicts'): exports.apply_options(o, r)
        o.version = ''; o.alias_headroom = 8
        with self.assertRaisesRegex(BuildError, 'memory'): exports.apply_options(o, r)

    def test_wrong_module_or_patch_receipt_is_rejected(self):
        g = game.load('0100A3501946E000'); r = exports.load(g, 'x9u')
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            for name, row in r['modules'].items():
                for kind in ('cuts', 'obs'):
                    (root / f'{name}.{kind}.tsv').write_text(f'# BUILD_ID\t{row["build"]}\n')
            exports.verify_patches(r, root)
            (root / 'main.cuts.tsv').write_text('# BUILD_ID\t' + r['modules']['main']['build'] + '\n0x10\t00000000\t1f2003d5\tunexpected cut\n')
            with self.assertRaisesRegex(BuildError, 'main.cuts'): exports.verify_patches(r, root)
            fixture_nso(root / 'main')
            with self.assertRaisesRegex(BuildError, 'Build ID mismatch'): exports.verify_modules(r, root)

    def test_inherited_profile_drift_is_rejected(self):
        g = game.load('010062E01FE0C000')
        with patch.object(exports, 'profile_sources', return_value={}):
            with self.assertRaisesRegex(BuildError, 'base profile changed'):
                exports.load(g, 'x9u')

    def test_archived_main_without_new_title_patches(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            exe = root / 'ExeFS'; exe.mkdir()
            fixture_nso(exe / 'main')
            image = bytearray((exe / 'main').read_bytes())
            bid = '135c83cdea06aec2d858e1bc7d53d72f'
            image[0x40:0x50] = bytes.fromhex(bid)
            (exe / 'main').write_bytes(image)
            profile = root / 'profile/0100000000AAA000'; profile.mkdir(parents=True)
            (profile / 'game.tsv').write_text('title_id\t0100000000AAA000\nmodules\tmain\n')
            g = game.Game(profile)
            env = dict(os.environ, J='1', DM_TARGET='android', DM_EXPORT_MAIN_UNPATCHED=bid)
            out, logs = root / 'mods', root / 'logs'
            nsp.rewrite(sys.executable, REPO / 'nxnative', exe, out, env, logs, g)
            for name in ('main.cuts.tsv', 'main.obs.tsv'):
                self.assertEqual((out / name).read_text().strip(), '# BUILD_ID\t' + bid)
            del env['DM_EXPORT_MAIN_UNPATCHED']
            with self.assertRaises(BuildError):
                nsp.rewrite(sys.executable, REPO / 'nxnative', exe, out, env, logs, g)

    def test_sdk_omission_is_scoped_and_invalidates_rewrite_cache(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root); exe = root / 'ExeFS'; exe.mkdir(); (root / 'RomFS').mkdir()
            fixture_nso(exe / 'sdk')
            image = bytearray((exe / 'sdk').read_bytes())
            bid = 'c668ae02ea221e429677aa61d3dab7c6'
            image[0x40:0x50] = bytes.fromhex(bid); (exe / 'sdk').write_bytes(image)
            profile = root / 'profile/0100000000AAA000'; profile.mkdir(parents=True)
            (profile / 'game.tsv').write_text('title_id\t0100000000AAA000\nmodules\tsdk\n')
            g = game.Game(profile)
            env = dict(os.environ, J='1', DM_TARGET='android', DM_EXPORT_SDK_UNPATCHED=bid)
            out, logs = root / 'mods', root / 'logs'
            with patch.object(nsp.PROG, 'say'), patch.object(nsp.PROG, 'stage'), patch.object(nsp.PROG, 'set'), patch.object(nsp.PROG, 'end'):
                nsp.rewrite(sys.executable, REPO / 'nxnative', exe, out, env, logs, g)
                self.assertEqual((out / 'sdk.cuts.tsv').read_text().strip(), '# BUILD_ID\t' + bid)
                # Without the recipe, the normal SDK cuts must be attempted (and
                # reject this synthetic image), rather than reusing the old output.
                env.pop('DM_EXPORT_SDK_UNPATCHED')
                with self.assertRaises(BuildError):
                    nsp.rewrite(sys.executable, REPO / 'nxnative', exe, out, env, logs, g)


if __name__ == '__main__': unittest.main()
