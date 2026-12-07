import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

from devtools.unreal_fps_mod import config_files, patch_pak

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'nxnative/dm/gfx/tools'))
import uepak


class UnrealFpsMod(unittest.TestCase):
    def test_only_the_verified_line_changes_in_the_patch(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'Game/Config/Test.ini'
            source.parent.mkdir(parents=True)
            original = b'[Game]\r\nRate=30\r\nOther=30\r\n'
            source.write_bytes(original)
            recipe = root / 'recipe.tsv'
            digest = hashlib.sha256(original).hexdigest()
            recipe.write_text(f'Game/Config/Test.ini\t{digest}\tRate=30\tRate=0\n')
            patch = root / 'override_P.pak'
            patch.write_bytes(patch_pak(config_files(recipe, root)))
            pak = uepak.Pak(patch)
            try:
                self.assertEqual(pak.mount, '../../../')
                self.assertEqual(pak.read('Game/Config/Test.ini'), original.replace(b'Rate=30', b'Rate=0'))
            finally:
                pak.f.close()
            source.write_bytes(original + b'\n')
            with self.assertRaisesRegex(ValueError, 'differs from the tested build'):
                config_files(recipe, root)
