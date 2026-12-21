"""Archived exports retain their version, layout and actual rewrite policy."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from porter import datapack, export_presets as exports, host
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

    def test_digimon_replay_settings_reach_the_exported_data_pack(self):
        g = game.load('010062E01FE0C000')
        replay = ['DM_NVN_ASYNC=1', 'DM_VK_MT_REPLAY=1', 'DM_NVN_ACQ_REPLAYED=0',
                  'DM_PIN_REPLAY=prime', 'DM_VK_PASS_SPLIT=128', 'DM_VK_PASS_SPLIT_DEPTH=1']
        keys = {row.split('=')[0] for row in replay}
        for name in ('', 'x9u-sdk-cuts', 'x9u'):
            with self.subTest(preset=name), tempfile.TemporaryDirectory() as tmp:
                selected = exports.materialize(g, exports.load(g, name), tmp, name) if name else g
                profile = android_profile.AndroidProfile(selected)
                dst = Path(tmp) / 'data'
                datapack.build(dst, profile=profile, version='v262144', display='1.2.2',
                               patched=None, romfs=None, shaders=None)
                rows = (dst / 'env.txt').read_text().splitlines()
                self.assertCountEqual([row for row in rows if row.split('=')[0] in keys],
                                      [] if name == 'x9u' else replay)
                if name == 'x9u-sdk-cuts':
                    self.assertCountEqual(profile.env, replay)

    def test_digimon_receipts_before_android_notes_still_select_their_own_recipe(self):
        g = game.load('010062E01FE0C000')
        receipts = {'x9u': 'd9b911c6e247835324c063fddf37a397587ec8fd7c5d9b362fe44a8f0dd215ae',
                    'x9u-sdk-cuts': 'bb223b9f5030db15226deeb01d42a709e7bf83f1d8014c7ee852fdd1e9109b77'}
        for name, digest in receipts.items():
            manifest = {'version': exports.load(g, name)['version'],
                        'profile_h': hashlib.sha256(host.profile_header(g.id, name)).hexdigest(),
                        'export_preset': {'name': name, 'sha256': digest}}
            host.check_profile('org.example.test', manifest, g.id)
            manifest['export_preset']['sha256'] = next(v for k, v in receipts.items() if k != name)
            with self.assertRaisesRegex(BuildError, 'preset changed'):
                host.check_profile('org.example.test', manifest, g.id)

    def test_host_restores_only_the_enabled_builds_fps_table(self):
        for title in ('0100505021440000', '0100A3501946E000'):
            g = game.load(title)
            recipe = exports.load(g, 'x9u')
            main = recipe['modules']['main']['build']
            digest = exports.digest(recipe)
            with self.subTest(title=title), tempfile.TemporaryDirectory() as tmp:
                archived = exports.materialize(g, recipe, tmp, 'x9u')
                original = game.header(archived).encode()
                self.assertNotIn(main, android_profile.fps_reviews(archived))
                off = host.materialize_host_profile(g, recipe, tmp, 'x9u', main, 'DM_FPS_REVIEW=1\nDM_FPS_REVIEW=0\n')
                self.assertEqual(game.header(off).encode(), original)
                enabled = host.materialize_host_profile(g, recipe, tmp, 'x9u', main, 'DM_FPS_REVIEW=0\nDM_FPS_REVIEW=1\r\n')
                self.assertEqual(android_profile.fps_reviews(enabled)[main].rates, (30, 40, 45, 60))
                self.assertEqual(host.without_moved(game.header(enabled).encode()), original)
                self.assertFalse((enabled.dir / 'ue_malloc.tsv').exists())
                self.assertEqual(exports.digest(recipe), digest)
                with self.assertRaisesRegex(BuildError, 'Build ID'):
                    host.materialize_host_profile(g, recipe, tmp, 'x9u', '0' * 32, 'DM_FPS_REVIEW=1')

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
