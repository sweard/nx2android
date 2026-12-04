"""Persistent settings and workload policy across the optional adapter boundary."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

DM = Path(__file__).resolve().parents[1] / 'nxnative/dm'
ADAPTER = DM / 'adapters/totk_fsr4'


@unittest.skipUnless(shutil.which('cc'), 'a host C compiler is required')
class RenderAdapter(unittest.TestCase):
    def run_c(self, code):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'dm.h').write_text('#define LOG(...) ((void)0)\n')
            source = root / 'check.c'; source.write_text(code)
            exe = root / 'check'
            subprocess.run(['cc', '-std=gnu11', '-DDM_RENDER_ADAPTER=1', '-I', root,
                            '-I', ADAPTER, '-I', DM / 'android', '-I', DM / 'gfx/nvn',
                            source, '-lm', '-o', exe], check=True, capture_output=True)
            subprocess.run([exe], check=True, capture_output=True)

    def test_settings_roundtrip_legacy_migration_and_checkpoint_reset(self):
        self.run_c(r'''
#include <assert.h>
#include "settings.c"
int dm_framegen_enabled(void) { return 1; }
int dm_framegen_target(void) { return 60; }
int main(void) {
    setenv("DM_TOTK_FSR4", "2", 1); setenv("VELA_FAST", "2", 1);
    dm_render_settings_begin(1);
    assert(dm_totk_fsr4_mode()==2 && dm_totk_fsr4_fast_mode()==2);
    assert(!dm_render_settings_read("framegen=1")); // front-end owns this key
    assert(dm_render_settings_read("fsr4=0"));
    assert(dm_render_settings_read("fsr4_fast=1"));
    assert(dm_render_settings_read("framegen_backend=2"));
    assert(!dm_render_settings_finish(1));
    assert(!dm_render_settings_read("fsr4=2"));
    assert(!dm_render_settings_read("framegen_backend=3"));
    FILE *f=tmpfile(); assert(f);
    dm_render_settings_write(f,0); rewind(f);
    char saved[160]={0}; fread(saved,1,sizeof saved-1,f); fclose(f);
    assert(!strcmp(saved,"fsr4=0\nfsr4_fast=1\nframegen_backend=0\n"));
    dm_render_toggle(0); dm_render_toggle(1);
    assert(dm_totk_fsr4_mode()==2 && dm_totk_fsr4_fast_mode()==0);
    dm_render_settings_begin(0); // normal loading preserves an unset option
    assert(dm_totk_fsr4_fast_mode()==0 && dm_render_settings_finish(1));
    dm_render_settings_begin(1); // checkpoint loading clears optional overrides
    assert(dm_totk_fsr4_fast_mode()==2);
    setenv("DM_TOTK_FSR4_FG","1",1);
    assert(!dm_render_settings_finish(1));
    dm_render_settings_read("framegen_backend=1");
    assert(dm_render_settings_finish(0));
    assert(dm_render_frame_cap(60)==30 && dm_render_frame_cap(0)==0);
    assert(!strcmp(dm_render_label(-1,0),"FSR4"));
    assert(!strcmp(dm_render_label(1,1),"FSR 4 Fast"));
}
''')

    def test_pacing_window_scene_transition_and_disabled_policy(self):
        self.run_c(r'''
#include <assert.h>
#include "pacing.c"
static int mode=2;
int dm_totk_fsr4_mode(void) { return mode; }
static int tick(nvn_fstep *step, nvn_fgpu *gpu, double shown, double work) {
    nvn_frame_sample sample={.shown=shown,.cost=work,.replay=work,.gpu=work,
        .vsync_ns=1e9/60,.gpu_age=1,.minimum=1,.maximum=3,.cap=60,.previous_hold=step->k};
    step->shown_slack=step->k>1?.45:0;
    return dm_render_frame_step(step,gpu,&sample);
}
int main(void) {
    nvn_fstep step={.k=3,.step=3,.kmin=1}; nvn_fgpu gpu={0};
    for(int i=0;i<60;i++) tick(&step,&gpu,3,1.78);
    assert(step.k==2 && step.fit_two_window);
    // Reporting a statistics window must not erase eligible display feedback.
    for(int i=0;i<20;i++) dm_render_present_sample(34,1000./30);
    dm_render_present_report();
    double mean=0;
    assert(fstep_two_screen(60,7,&mean)==20 && mean==34);
    assert(fstep_two_screen(60,4,&mean)==0);
    dm_render_present_sample(0,1000./30);
    assert(fstep_two_screen(60,7,&mean)==0);
    // First queued async scene resets load-only references, preserving debt.
    step=(nvn_fstep){.k=3,.step=3,.kmin=1,.debt=2.5,.cref=5,.cn=30};
    gpu=(nvn_fgpu){.ref=.3,.cur=2,.n=30};
    totk_fsr_scene_ready();
    nvn_frame_sample scene={.shown=0,.cost=0,.vsync_ns=1e9/60,.gpu_age=1,
        .minimum=1,.maximum=3,.cap=60,.previous_hold=3};
    dm_render_frame_step(&step,&gpu,&scene);
    assert(scene.scene_entry && step.k==2 && step.cref==0 && gpu.ref==0);
    assert(step.no_speculative_probe);
    // Switching the adapter off restores the ordinary controller's choices.
    mode=0; step=(nvn_fstep){.k=2,.step=2,.kmin=1};
    nvn_fstep ordinary=step;
    for(int i=0;i<120;i++) {
        ordinary.shown_slack=ordinary.k>1?.45:0;
        int expected=nvn_fstep_next(&ordinary,2,1.6,1,3,0,0);
        assert(tick(&step,&gpu,2,1.6)==expected);
        assert(step.k==ordinary.k && step.debt==ordinary.debt);
        assert(!step.no_speculative_probe && !step.fit_two_window && !step.late_limit);
    }
}
''')
