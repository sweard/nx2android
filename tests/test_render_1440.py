"""Run the Android scene-size override against synthetic Unreal registrations."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

DM = Path(__file__).resolve().parents[1] / 'nxnative/dm'


@unittest.skipUnless(sys.platform.startswith('linux') and shutil.which('cc'), 'uses process_vm_readv on Linux')
class SceneResolution(unittest.TestCase):
    def test_docked_scene_and_restore(self):
        code = r"""
#include <assert.h>
#include <sys/uio.h>
#include <string.h>
// Synthetic registrations all point into this process. Run even in CI sandboxes
// where process_vm_readv/writev are blocked by the syscall filter.
static ssize_t transfer(const struct iovec *dst, const struct iovec *src) {
    assert(dst->iov_len == src->iov_len);
    memcpy(dst->iov_base, src->iov_base, src->iov_len);
    return (ssize_t)src->iov_len;
}
#define process_vm_readv(pid, l, nl, r, nr, flags) transfer(l, r)
#define process_vm_writev(pid, l, nl, r, nr, flags) transfer(r, l)
#include "render_1440.c"

module_t g_mod[MAX_MOD];
int g_nmod = 1;
static int docked = 1, writes;
int dm_opmode(void) { return docked; }
double dm_log_elapsed(void) { return 0; }
void dm_guest_write_prepare(void *p, size_t n) { assert(p && n == 8); ++writes; }

static uintptr_t objects[4][16];
static uint32_t *bind_field(int i, int object) {
    const cvar_layout *f = &profile.fields[i];
    uintptr_t b = (uintptr_t)g_mod[0].base;
    uintptr_t *wrapper = (uintptr_t *)(b + f->wrapper);
    wrapper[0] = b + f->wrapper_vtable;
    wrapper[1] = (uintptr_t)objects[object];
    wrapper[2] = wrapper[1] + f->offset;
    objects[object][0] = b + f->object_vtable;
    return (uint32_t *)wrapper[2];
}
int main(void) {
    strcpy(g_mod[0].name, "main");
    g_mod[0].size = 0xa000000;
    g_mod[0].base = calloc(1, g_mod[0].size);
    assert(g_mod[0].base);
    dm_render_1440_select(1);
    assert(dm_render_1440_requested());  // settings round-trip before first present
    dm_render_1440_tick();
    assert(!writes && dm_render_modes() == 2 && dm_render_mode() == 1);
    if (!profile.build) { free(g_mod[0].base); return 0; }
    strcpy(g_mod[0].build_id, profile.build);
    uint32_t *screen = bind_field(0,0), *dynamic = bind_field(1,1);
    uint32_t *secondary = profile.fields[2].wrapper ? bind_field(2,2) : NULL;
    screen[0] = float_bits(70); screen[1] = float_bits(75);
    dynamic[0] = 2; dynamic[1] = 1;
    objects[1][0]++;
    dm_render_1440_tick();
    assert(!writes && dm_render_modes() == 2);
    objects[1][0]--;
    docked = 0; dm_render_1440_tick();
    assert(!writes && dm_render_modes() == 3 && dm_render_mode() == 0);
    docked = 1; dm_render_1440_tick();
    assert(dm_render_mode() == 2 && screen[0] == float_bits(133.33333f) && screen[1] == screen[0]);
    assert(dynamic[0] == 0 && dynamic[1] == 0);
    if (secondary) assert(secondary[0] == float_bits(100) && secondary[1] == secondary[0]);
    int n = writes; dm_render_1440_tick(); assert(n == writes);
    screen[1] = float_bits(80); dm_render_1440_tick();
    assert(screen[1] == screen[0]);
    assert(dm_render_1440_release());  // capture without baking in the override
    assert(screen[0] == float_bits(70) && screen[1] == float_bits(80));
    assert(dynamic[0] == 2 && dynamic[1] == 1);
    if (secondary) assert(!secondary[0] && !secondary[1]);
    objects[1][0]++;
    dm_render_1440_tick();
    assert(dm_render_modes() == 2 && screen[0] == float_bits(70));
    objects[1][0]--;
    dm_render_1440_tick();
    uint32_t *replacement = bind_field(0,3);
    screen[0] = 123; replacement[0] = float_bits(90);
    dm_render_1440_tick();
    assert(screen[0] == 123 && replacement[0] == float_bits(133.33333f));
    dynamic[1] = 3;
    dm_render_1440_select(0); dm_render_1440_tick();
    assert(screen[0] == 123 && replacement[0] == float_bits(90));
    assert(dynamic[0] == 2 && dynamic[1] == 3 && dm_render_mode() == 1);
    free(g_mod[0].base);
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'check.c').write_text(code)
            for title in ('0100A3501946E000', '01001300232F4000', '0100B8A026F14000',
                          '0100505021440000', '0100D7C01F254000', '0100000000010000'):
                with self.subTest(title=title):
                    (root / 'game_profile.h').write_text(f'#define DM_GAME_PROGRAM_ID 0x{title}ull\n')
                    subprocess.run(['cc', '-std=gnu11', '-D_GNU_SOURCE', '-Wall', '-Werror',
                                    '-I', tmp, '-I', str(DM / 'android'), '-I', str(DM / 'host'),
                                    'check.c', '-o', 'check'], cwd=tmp, check=True)
                    subprocess.run([str(root / 'check')], cwd=tmp, check=True, timeout=10)
