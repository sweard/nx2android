from pathlib import Path
from types import SimpleNamespace
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import csrc

from porter import datapack, fsr4, paths
from porter.upstream import BuildError, android_profile
from nxnative.dm.adapters.registry import sources


class TotkFsr4Test(unittest.TestCase):
    def test_runtime_is_selected_only_for_the_registered_build(self):
        self.assertEqual({p.name for p in sources('fsr4', fsr4.TITLE, fsr4.MAIN)},
                         {'render.c', 'settings.c', 'pacing.c'})
        for capability, title, main in [('other', fsr4.TITLE, fsr4.MAIN),
                                        ('fsr4', 'another title', fsr4.MAIN),
                                        ('fsr4', fsr4.TITLE, 'another build')]:
            with self.assertRaises(ValueError): sources(capability, title, main)
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, NX2A_FSR4_RUNTIME=directory):
            for title, main in [('another title', fsr4.MAIN), (fsr4.TITLE, 'another build')]:
                self.assertIsNone(fsr4.runtime(title, main))
            with self.assertRaisesRegex(BuildError, 'libgame_fsr4.so'):
                fsr4.runtime(fsr4.TITLE, fsr4.MAIN)

    def test_data_pack_from_legacy_bundle_only_copies_upscaling_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime = root / 'runtime'
            for path in [*(runtime / 'lib' / name for name in fsr4.LIBRARIES),
                         *(runtime / 'fsr4' / name for name in fsr4.PAYLOAD_FILES)]:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'payload')
            stale = runtime / 'fsr4/fg/mlfi_fused.bin'
            stale.parent.mkdir()
            stale.touch()
            with patch.dict(os.environ, NX2A_FSR4_RUNTIME=str(runtime)):
                self.assertEqual(fsr4.runtime(fsr4.TITLE, fsr4.MAIN), runtime)
            profile = SimpleNamespace(package='org.nx2a.test', name='TotK', id=fsr4.TITLE,
                                      env=[], settings={}, requires=[])
            pack = root / 'pack'
            datapack.build(pack, profile=profile, version='1.4.3', display='1.4.3',
                           patched=None, romfs=None, shaders=None, fsr4=runtime / 'fsr4')
            payload = pack / 'fsr4'
            self.assertEqual({p.relative_to(payload).as_posix() for p in payload.rglob('*') if p.is_file()},
                             set(fsr4.PAYLOAD_FILES))

    def test_adapter_is_compiled_without_rewriting_core_sources(self):
        adapter = paths.DM / 'adapters/totk_fsr4'
        self.assertFalse(list(adapter.glob('*.patch')))
        self.assertFalse((adapter / 'overlay.py').exists())
        build = (paths.DM / 'android/build.py').read_text()
        self.assertNotIn('prepare(DM,', build)
        self.assertIn('DM_RENDER_ADAPTER=1', build)
        front = (paths.DM / 'android/front_android.c').read_text()
        self.assertIn('act->externalDataPath', front)
        self.assertNotIn('/probe-data', front)
        self.assertNotIn('dm_totk_', front)
        present = (paths.DM / 'android/gfx_vk_present.c').read_text()
        self.assertIn('vk_lsfg_prepare(', present)
        self.assertIn('checkpoint_saving(menu)', present)
        render = (adapter / 'render.c').read_text()
        self.assertNotRegex(render, r'\bS\.|\bP_att\[|#include.*\.inc')
        self.assertIn('vk_adapter_snapshot(&state)', render)

    @unittest.skipUnless(shutil.which('cc'), 'a host C compiler is required')
    def test_lsfg_settings_migration_and_frame_step(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            front = (paths.DM / 'android/front_android.c').read_text()
            settings = (paths.DM / 'adapters/totk_fsr4/settings.c').read_text()
            nvn = (paths.DM / 'gfx/nvn/hle_nvn.c').read_text()
            code = r'''
#include <assert.h>
#include <stdatomic.h>
#include <string.h>
#include <stdint.h>
static uint32_t frame_state[2];
static uint8_t *dm_fps_state = (uint8_t *)frame_state;
static int target = 60;
static int dm_framegen_target(void) { return target; }
static _Atomic int g_set_framegen;
static int dll;
static const char *legacy;
static const char *getenv(const char *key) { assert(!strcmp(key, "DM_TOTK_FSR4_FG")); return legacy; }
static int vk_lsfg_available(void) { return dll; }
''' + csrc.function(settings, 'static int saved_lsfg_enabled(') + csrc.function(front, 'int dm_framegen_enabled(') + csrc.function(settings, 'int dm_render_frame_cap(')
            code += csrc.function(nvn, 'static int fps_step_cap(')
            code += r'''
int main(void) {
    assert(!saved_lsfg_enabled(-1, 0));
    assert(saved_lsfg_enabled(-1, 1));
    assert(!saved_lsfg_enabled(2, 1));
    legacy = "1";
    assert(!saved_lsfg_enabled(-1, 1));
    assert(!saved_lsfg_enabled(0, 1));
    assert(saved_lsfg_enabled(1, 0));
    assert(!saved_lsfg_enabled(2, 1));
    float cap = 60;
    memcpy(frame_state, &cap, sizeof cap);
    assert(fps_step_cap() == 60);
    g_set_framegen = saved_lsfg_enabled(1, 1);
    assert(!dm_framegen_enabled() && fps_step_cap() == 60);
    dll = 1;
    assert(dm_framegen_enabled() && fps_step_cap() == 30);
    target = 0;
    assert(fps_step_cap() == 60);
    frame_state[1] = 1;
    assert(fps_step_cap() == 30);
    frame_state[1] = 0;
    target = 60;
    g_set_framegen = saved_lsfg_enabled(2, 1);
    assert(!dm_framegen_enabled() && fps_step_cap() == 60);
}
'''
            source = root / 'switches.c'
            source.write_text(code)
            executable = root / 'switches'
            subprocess.run(['cc', '-std=c11', '-DDM_RENDER_ADAPTER=1', source, '-o', executable], check=True)
            subprocess.run([executable], check=True)

    @unittest.skipUnless(shutil.which('cc'), 'a host C compiler is required')
    def test_fsr4_tab_layout_and_state_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'android_profile.h').write_text(android_profile.header(None))
            source = root / 'tabs.c'
            source.write_text(r'''
#include <assert.h>
#include "overlay_layout.h"
int dm_menu_lossless_import_available(void) { return 1; }
int dm_menu_audio_available(void) { return 1; }
int dm_menu_external_size_available(void) { return 1; }
int dm_menu_driver_available(void) { return 1; }
static int contains(int tab, int item) {
    for (int row = 1; row < OVM_ROWS - 1; row++)
        if (ov_menu_item(tab, row) == item) return 1;
    return 0;
}
int main(void) {
    for (int tab = 0; tab < OVM_TABS; tab++) {
        int bits = ov_menu_tab_bits(tab);
        assert(!(bits & (OVT_ST | OVE_ST | OVS_ST | (7 << OVM_CHECKPOINT_SHIFT))));
        assert(ov_menu_state_tab(bits | (OVM_ROWS << 4)) == tab);
        assert(contains(tab, OVM_ADAPTER) == (tab == OV_TAB_ADAPTER));
        assert(contains(tab, OVM_ADAPTER_FAST) == (tab == OV_TAB_ADAPTER));
        assert(contains(tab, OVM_FRAMEGEN) == (tab == OV_TAB_GAME));
        assert(contains(tab, OVM_FG_IMPORT) == (tab == OV_TAB_GAME));
        assert(contains(tab, OVM_FG_TARGET) == (tab == OV_TAB_GAME));
    }
    assert(ov_menu_body_count(OV_TAB_ADAPTER) == 2);
    assert(contains(OV_TAB_STYLE, OVM_SIZE));
    return 0;
}
''')
            executable = root / 'tabs'
            subprocess.run(['cc', '-std=gnu11', '-DDM_RENDER_ADAPTER=1', '-I', root,
                            '-I', paths.DM / 'android', '-I', paths.DM / 'host',
                            source, '-lm', '-o', executable], check=True)
            subprocess.run([executable], check=True)
