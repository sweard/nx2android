from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import csrc

from nxnative.dm.adapters.totk_fsr4 import overlay
from porter import fsr4, paths
from porter.upstream import BuildError, android_profile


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

    @unittest.skipUnless(shutil.which('cc'), 'a host C compiler is required')
    def test_framegen_switches_are_exclusive_and_preserve_old_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            overlay.prepare(paths.DM, root)
            front = (root / 'android/front_android.c').read_text()
            layout = (root / 'android/overlay_layout.h').read_text()
            nvn = (root / 'gfx/nvn/hle_nvn.c').read_text()
            enum = layout.split('enum totk_fg_backend {', 1)[1].split('};', 1)[0]
            code = r'''
#include <assert.h>
#include <stdatomic.h>
#include <string.h>
#include <stdint.h>
static uint32_t frame_state[2];
static uint8_t *dm_fps_state = (uint8_t *)frame_state;
static int target = 60;
static int dm_framegen_target(void) { return target; }
static _Atomic int g_set_framegen, g_set_fsr4;
static int dll, model, saves;
static const char *legacy;
static const char *getenv(const char *key) { assert(!strcmp(key, "DM_TOTK_FSR4_FG")); return legacy; }
static int dm_totk_fsr4_mode(void) { return atomic_load(&g_set_fsr4); }
static int vk_lsfg_available(void) { return dll; }
static int dm_totk_fsr_fg_model_available(void) { return model; }
static void settings_save(void) { ++saves; }
''' + 'enum totk_fg_backend {' + enum + '};' + '\n'.join(
                csrc.function(front, head) for head in ('static int saved_framegen_backend(',
                    'int dm_totk_framegen_backend(', 'static void menu_toggle_framegen('))
            code += csrc.between(front, 'int dm_framegen_enabled(void) {', 'int dm_framegen_target(')
            code += csrc.function(nvn, 'static int fps_step_cap(')
            code += r'''
int main(void) {
    assert(saved_framegen_backend(-1, 0) == TOTK_FG_OFF);
    assert(saved_framegen_backend(-1, 1) == TOTK_FG_LSFG);
    legacy = "1";
    assert(saved_framegen_backend(-1, 1) == TOTK_FG_FSR4);
    assert(saved_framegen_backend(TOTK_FG_OFF, 1) == TOTK_FG_OFF);
    assert(saved_framegen_backend(TOTK_FG_LSFG, 1) == TOTK_FG_LSFG);
    float cap = 60;
    memcpy(frame_state, &cap, sizeof cap);
    assert(fps_step_cap() == 60);
    dll = 1;
    menu_toggle_framegen(TOTK_FG_LSFG);
    menu_toggle_framegen(TOTK_FG_FSR4);
    assert(dm_totk_framegen_backend() == TOTK_FG_LSFG && saves == 1);
    assert(fps_step_cap() == 30);
    model = 1;
    menu_toggle_framegen(TOTK_FG_FSR4);
    assert(dm_totk_framegen_backend() == TOTK_FG_FSR4 && g_set_fsr4);
    assert(fps_step_cap() == 30);
    target = 0;
    assert(fps_step_cap() == 60);
    frame_state[1] = 1;
    assert(fps_step_cap() == 30);
    frame_state[1] = 0;
    target = 60;
    dll = 0;
    menu_toggle_framegen(TOTK_FG_LSFG);
    assert(dm_totk_framegen_backend() == TOTK_FG_FSR4 && saves == 2);
    menu_toggle_framegen(TOTK_FG_FSR4);
    assert(dm_totk_framegen_backend() == TOTK_FG_OFF && g_set_fsr4 && fps_step_cap() == 60);
    menu_toggle_framegen(TOTK_FG_FSR4);
    dll = 1;
    menu_toggle_framegen(TOTK_FG_LSFG);
    assert(dm_totk_framegen_backend() == TOTK_FG_LSFG && g_set_fsr4);
    menu_toggle_framegen(TOTK_FG_LSFG);
    assert(dm_totk_framegen_backend() == TOTK_FG_OFF);
}
'''
            source = root / 'switches.c'
            source.write_text(code)
            executable = root / 'switches'
            subprocess.run(['cc', '-std=c11', source, '-o', executable], check=True)
            subprocess.run([executable], check=True)

    @unittest.skipUnless(shutil.which('cc'), 'a host C compiler is required')
    def test_fsr4_tab_layout_and_state_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            overlay.prepare(paths.DM, root)
            (root / 'android_profile.h').write_text(android_profile.header(None))
            source = root / 'tabs.c'
            source.write_text(r'''
#include <assert.h>
#include "overlay_layout.h"
static int selected;
int dm_totk_fsr_fg_selected(void) { return selected; }
int dm_menu_lossless_import_available(void) { return 1; }
int dm_menu_audio_available(void) { return 1; }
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
        assert(contains(tab, OVM_FSR4) == (tab == OV_TAB_FSR4));
        assert(contains(tab, OVM_FSR4_FAST) == (tab == OV_TAB_FSR4));
        assert(contains(tab, OVM_FSR4_FG) == (tab == OV_TAB_FSR4));
        assert(contains(tab, OVM_FRAMEGEN) == (tab == OV_TAB_GAME));
        assert(contains(tab, OVM_FG_IMPORT) == (tab == OV_TAB_GAME));
        assert(contains(tab, OVM_FG_TARGET) == (tab == OV_TAB_GAME || tab == OV_TAB_FSR4));
    }
    assert(!contains(OV_TAB_FSR4, OVM_FG_DISPATCH));
    selected = 1;
    assert(contains(OV_TAB_FSR4, OVM_FG_DISPATCH));
    assert(ov_menu_body_count(OV_TAB_FSR4) == OVM_VISIBLE);
    assert(contains(OV_TAB_STYLE, OVM_SIZE));
    return 0;
}
''')
            executable = root / 'tabs'
            subprocess.run(['cc', '-std=gnu11', '-I', root / 'android', '-I', root,
                            '-I', paths.DM / 'android', '-I', paths.DM / 'host',
                            source, '-lm', '-o', executable], check=True)
            subprocess.run([executable], check=True)
