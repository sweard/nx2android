from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

from nxnative.dm.adapters.totk_fsr4 import overlay
from porter import fsr4, paths
from porter.upstream import BuildError


class TotkFsr4Test(unittest.TestCase):
    def test_runtime_is_selected_only_for_the_registered_build(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, NX2A_FSR4_RUNTIME=directory):
            for title, main in [('another title', fsr4.MAIN), (fsr4.TITLE, 'another build')]:
                self.assertIsNone(fsr4.runtime(title, main))
            with self.assertRaisesRegex(BuildError, 'libgame_fsr4.so'):
                fsr4.runtime(fsr4.TITLE, fsr4.MAIN)

    def test_release_overlay_keeps_the_regular_root_and_lsfg_failure_path(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            overlay.prepare(paths.DM, output)
            front = (output / 'android/front_android.c').read_text()
            self.assertIn('act->externalDataPath', front)
            self.assertNotIn('/probe-data', front)
            self.assertIn('int dm_totk_fsr4_mode(void)', front)
            present = (output / 'android/gfx_vk_present.c').read_text()
            self.assertIn('vk_lsfg_prepare(', present)
            self.assertIn('checkpoint_saving(menu)', present)
            self.assertFalse((output / 'android/gfx_vk_lsfg.c').exists())
            self.assertNotIn('totk_motion_probe.inc', (output / 'android/gfx_vk_exec_passes.inc').read_text())
