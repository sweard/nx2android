"""Build-gated FPSLocker conversions, NSO layout and the host's real rate policy. No game files or device."""
import hashlib
import json
import runpy
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from porter import fpslocker, pipeline
from porter.upstream import android_profile, game


DM = Path(__file__).resolve().parents[1] / 'nxnative/dm'
BUILD = '0123456789abcdef' * 2
NOP = 0xd503201f
CONFIG = """
DECLARATIONS:
  - {type: variable, name: lead, value_type: int32, default_value: 7}
  - {type: variable, name: budget, value_type: float, evaluate: FRAMETIME_TARGET * 0.8}
MASTER_WRITE:
  - {type: asm_a64, main_offset: 16, instructions: [[adrp, x7, $budget]]}
  - {type: asm_a64, main_offset: 20, instructions: [[add, x7, x7, $budget]]}
ALL_FPS:
  - {type: evaluate_write, address: [MAIN, 64], value_type: uint32, value: FPS_TARGET}
  - {type: evaluate_write, address: [MAIN, 80, 0], value_type: float, value: [FRAMETIME_TARGET, FRAMETIME_TARGET]}
"""


def review(text=CONFIG):
    digest = hashlib.sha256(text.strip().encode()).hexdigest()
    return android_profile.FpsReview(BUILD, 'warehouse', android_profile.ENGINE_RATES, 4, 2, digest, {16: NOP, 20: NOP})


def image(bss=0):
    data = bytearray(0x100)
    data[:4] = b'NSO0'
    data[0x40:0x50] = bytes.fromhex(BUILD)
    for i in range(3):
        struct.pack_into('<III', data, 0x10 + 16 * i, 0x100 + 32 * i, 32 * i, 32)
    struct.pack_into('<I', data, 0x3c, bss)
    struct.pack_into('<III', data, 0x60, 32, 32, 32)
    body = bytearray(struct.pack('<8I', *([NOP] * 8)) + bytes(64))
    struct.pack_into('<I', body, 4, 32)
    body[32:36] = b'MOD0'
    struct.pack_into('<i', body, 48, 32)
    body[64:68] = bytes([1, 3, 3, 3])  # empty eh_frame_hdr
    return data + body


def convert(text=CONFIG):
    return fpslocker.convert(text, image()[0x100:], BUILD, review=review(text))


class FpsRates(unittest.TestCase):
    def test_review_required_and_bound_to_the_entire_plan(self):
        tsv, cuts, refs = convert()
        self.assertIn('rates\t30,40,45,60,90,120\t4\n', tsv)
        self.assertEqual(cuts, [])
        self.assertEqual(refs, [(16, NOP, 'adrp', 7, 4), (20, NOP, 'add', 7, 4)])
        with self.assertRaises(fpslocker.Refused):
            fpslocker.convert(CONFIG, image()[0x100:], BUILD)
        for text, raw, bid in [(CONFIG, bytes(32), BUILD), (CONFIG, image()[0x100:], '0' * 32),
                               (CONFIG + '# changed', image()[0x100:], BUILD)]:
            with self.assertRaises(fpslocker.Refused):
                fpslocker.convert(text, raw, bid, review=review())
        for old, new in [('add, x7', 'ldr, x7'), ('x7', 'x18'), ('x7, x7', 'x7, x6'),
                         ('$budget', '$unknown'), ('x7, x7, $budget', 'x7, x7, $lead'),
                         ('offset: 20', 'offset: 16'), ('name: budget', 'name: lead')]:
            with self.subTest(new=new), self.assertRaises(fpslocker.Refused):
                convert(CONFIG.replace(old, new))

    def test_profile_guards_and_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'ExeFS').mkdir()
            (root / 'ExeFS/main').write_bytes(image())
            (root / 'game.tsv').write_text(f'build\tv0\t1.0\tmain={BUILD}\nfps_target\t30\n')
            table = root / 'fps_modes.tsv'
            table.write_text(f'{BUILD}\twarehouse\t30,40,45,60,90,120\t4\t2\t{review().digest}\t16:{NOP:x}\t20:{NOP:x}\n')
            g = game.Game(root)
            port = SimpleNamespace(g=g, o=SimpleNamespace(fps60=True), env={}, game=root, aw=root, package='org.nx2a.fixture')
            with mock.patch.object(pipeline, 'PROG'), mock.patch.object(pipeline, 'say'), \
                    mock.patch.object(fpslocker, 'fetch', return_value=CONFIG) as fetch:
                pipeline.Port.fps_unlock(port)
                self.assertIn('DM_FPS_REVIEW=1', port.fps_env)
                self.assertIn('DM_FPS_PIN=0', port.fps_env)
                self.assertIn('FPS_AUX', Path(port.env['DM_PATCHES_EXTRA']).read_text())
                self.assertIn('fpslock.tsv', port.fps_files)
                fetch.return_value = CONFIG + '# changed'
                pipeline.Port.fps_unlock(port)
                self.assertEqual((port.fps_env, port.fps_files, port.env), ([], {}, {}))
                fetch.reset_mock()
                table.write_text(f'{"1" * 32}\tfixed\t60\t0\t0\t-\n')
                pipeline.Port.fps_unlock(port)
                self.assertEqual(port.fps_env, [])
                for method, modes in [('fixed', '60'), ('elapsed', '30,40,45,60')]:
                    table.write_text(f'{BUILD}\t{method}\t{modes}\t0\t0\t-\n')
                    pipeline.Port.fps_unlock(port)
                    self.assertIn('DM_FPS_REVIEW=1', port.fps_env)
                port.o.fps60 = False
                pipeline.Port.fps_unlock(port)
                self.assertEqual(port.fps_env, [])
                fetch.assert_not_called()
            for method, modes in [('fixed', '30,60'), ('elapsed', '60,90'), ('elapsed', '45,40,60'), ('fixed', '144')]:
                table.write_text(f'{BUILD}\t{method}\t{modes}\t0\t0\t-\n')
                with self.assertRaises(android_profile.ProfileError):
                    android_profile.fps_reviews(g)

    def test_repository_builds(self):
        for table in (DM / 'games').glob('*/fps_modes.tsv'):
            with self.subTest(profile=table.parent.name):
                p = android_profile.AndroidProfile(game.Game(table.parent))
                records = android_profile.fps_reviews(p.game)
                self.assertEqual(len(records), sum(bool(s and not s.startswith('#')) for s in table.read_text().splitlines()))
                for bid in records:
                    self.assertIn(bid, android_profile.header(p))

    def test_all_android_lock_tables_and_x9u_builds(self):
        # The same game can be in both sets. The main Build ID selects the rows.
        games = DM / 'games'
        profiles = {p.parent for p in games.glob('*/android.tsv')}
        tables = {p for p in profiles if (p / 'fps_locks.tsv').exists()}
        self.assertGreaterEqual(len(tables), 15)
        archives = {p for p in profiles if (p / 'export_presets.json').exists()}
        self.assertEqual(len(archives), 9)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(pipeline, 'PROG'), \
                mock.patch.object(pipeline, 'say'), mock.patch.object(fpslocker, 'fetch') as fetch:
            root = Path(tmp)
            (root / 'ExeFS').mkdir()
            for directory in sorted(tables | archives):
                g = game.Game(directory)
                reviews = android_profile.fps_reviews(g)
                body = android_profile.header(android_profile.AndroidProfile(g))
                if directory in archives:
                    recipe = json.loads((directory / 'export_presets.json').read_text())['presets']['x9u']
                    bid = recipe['modules']['main']['build']
                    self.assertIn(bid, reviews, g.id)
                    self.assertIn(bid, body)
                if directory not in tables: continue
                rows = game.build_table(g, 'fps_locks.tsv')
                for bid in {r[0] for r in rows}:
                    with self.subTest(title=g.id, build=bid):
                        matching = [r for r in rows if r[0] == bid]
                        expected = (30, 60) if all(r[4] == 'VSYNCS_I32' for r in matching) else (30, 40, 45, 60)
                        self.assertEqual(reviews[bid].rates, expected)
                        self.assertEqual(reviews[bid].rows, len(matching))
                        mask = sum(1 << android_profile.ENGINE_RATES.index(r) for r in expected)
                        self.assertIn(f'"{bid}", FPS_LOCKS, {mask}, {len(matching)},', body)
                        port = SimpleNamespace(g=g, o=SimpleNamespace(fps60=True), env={}, game=root)
                        main = root / 'ExeFS/main'
                        main.write_bytes(bytes(64) + bytes.fromhex(bid))
                        pipeline.Port.fps_unlock(port)
                        self.assertIn('DM_FPS_REVIEW=1', port.fps_env)
                        self.assertIn('DM_FPS_TARGET=60', port.fps_env)
                        self.assertEqual(port.fps_files, {})
                        main.write_bytes(bytes(80))
                        pipeline.Port.fps_unlock(port)
                        self.assertEqual(port.fps_env, [])
            fetch.assert_not_called()

    def test_interval_tables_match_registered_cuts(self):
        g = game.Game(DM / 'games/010055D009F78000')
        review, = android_profile.fps_reviews(g).values()
        self.assertEqual((review.method, review.rates), ('interval', (30, 60)))
        ticks, steps, count = review.intervals
        cuts = runpy.run_path(str(g.dir / 'patches.py'))['CUTS'][review.build]
        patch = {off: bytes.fromhex(new) for off, _, new, _ in cuts}
        self.assertEqual(count, 6)
        self.assertEqual(patch[ticks], struct.pack('<I', 1) * count)
        self.assertEqual(patch[steps], struct.pack('<f', 1.) * count)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'game.tsv').write_text(f'build\tv0\t1.0\tmain={BUILD}\n')
            for fields in ('0x100 0x104 6', '0x100 0x200 0', '0x100 0x200 17', '0x102 0x200 6', '0x100'):
                (root / 'fps_modes.tsv').write_text(f'{BUILD} interval 30,60 2 0 - {fields}\n')
                with self.assertRaises(android_profile.ProfileError):
                    android_profile.fps_reviews(game.Game(root))

    def test_near_and_front_patch_areas(self):
        _, cuts, refs = convert()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = root / 'plan.py'
            plan.write_text(fpslocker.patches_py(BUILD, cuts, refs=refs))
            args = [sys.executable, str(DM / 'tools/patch_nso.py'), str(root / 'main'), tmp, 'main']
            env = dict(os.environ, DM_PATCHES_EXTRA=str(plan), DM_TARGET='android')
            for bss in [0, 0x8000000]:
                (root / 'main').write_bytes(image(bss))
                result = subprocess.run(args, env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                layout = dict(s[2:].split('\t') for s in (root / 'main.fixups.tsv').read_text().splitlines() if s.startswith('# '))
                page = int(layout['FPS_AUX_OFF'], 0)
                self.assertEqual(page, int(layout['KEY_PAGE_OFF'], 0) + 0x4000)
                self.assertLessEqual(page + 0x4000, int(layout['IMAGE_SIZE' if bss else 'PATCH_OFF'], 0))
                raw = (root / 'main.patched.bin').read_bytes()
                adrp, add = struct.unpack_from('<II', raw, 16)
                self.assertEqual(adrp & 0x9f00001f, 0x90000007)
                self.assertEqual(((adrp >> 29 & 3) | ((adrp >> 5 & 0x7ffff) << 2)) << 12, page)
                self.assertEqual(add, 0x91000000 | (4 << 10) | (7 << 5) | 7)
            bad = image()
            bad[0x110] ^= 1
            (root / 'main').write_bytes(bad)
            result = subprocess.run(args, env=env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('unexpected instruction', result.stderr)

    def test_native_rate_policy_and_live_writes(self):
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc:
            self.skipTest('a C compiler is needed to run the host policy')
        host = (DM / 'host/hle_fpslock.c').read_text()
        front = (DM / 'android/front_android.c').read_text()
        perf = (DM / 'android/perf_android.c').read_text()
        nvn = (DM / 'gfx/nvn/hle_nvn.c').read_text()
        harness = r'''
#include <assert.h>
#include <math.h>
#include <stdint.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define __ANDROID__ 1
#include "fps_rates.h"
#define LOG(...) do { if (0) fprintf(stderr, __VA_ARGS__); } while (0)
#define die(...) abort()
#define DM_ANDROID_FPS_REVIEWS \
    {"test", FPS_WAREHOUSE, 63, 4, 2, 0, 0, 0}, \
    {"paired", FPS_INTERVAL, 9, 2, 0, 0x4000, 0x4040, 6}, \
    {"native", FPS_LOCKS, 15, 6, 0, 0, 0, 0}
#define DM_GAME_FPS_LOCKS_N 6
#define DM_GAME_FPS_LOCKS \
    {"native","limit",32,0,FPS_F32,2,0,0}, \
    {"native","vsync",40,0,VSYNCS_I32,2,0,0}, \
    {"native","Unity",0,48,FPS_I32,1,0,0}, \
    {"native","seconds",0,52,SEC_F32,1,0,0}, \
    {"native","ms",56,4,MS_F32,1,8,0}, \
    {"native","singleton",64,4,FPS_I32,1,8,1}
static uint8_t base[0x8000], *dm_fps_state;
typedef struct {
    const char *name, *build_id;
    uint8_t *base;
    size_t fps_aux_off, key_page_off, text_end, fps_state_off;
} module_t;
static module_t g_mod[] = {{"main", "test", base, 128, 96, 32, 0}};
static int g_nmod = 1, goal = 45, enabled;
static _Atomic uint64_t g_display_period;
static _Atomic int g_fg_display_fps;
static int dm_pacing_target(const char **src) { if (src) *src = "test"; return 60; }
static int dm_framegen_enabled(void) { return enabled; }
static int fps_pin(void) { return -1; }
static int dm_pacing_ceiling(void) { return 30; }
static int dm_framegen_target(void) { return fps_output_goal(dm_fps_review_mask(), enabled, goal); }
static int rd(uint64_t address, void *out, size_t n) { memcpy(out, (void *)(uintptr_t)address, n); return 1; }
static void dm_guest_write_prepare(void *p, size_t n) { (void)p; (void)n; }
''' + host[host.index('enum { FPS_F32'):host.index('static int rd(')] + host[host.index('enum { T_I8'):host.index('// The Mac\'s DM_CTL')] + \
            front[front.index('static int fps_choice(void)'):front.index('int dm_menu_btn_autohide(void)')] + \
            front[front.index('int dm_menu_pacing_hz(void)'):front.index('void dm_fps_window_mode(int hz) {')] + \
            perf[perf.index('int dm_engine_rate(void) {'):perf.index('#endif\nstatic uint64_t fg_render_period')] + \
            perf[perf.index('static uint64_t fg_render_period(void) {'):perf.index('static int64_t g_period_now;')] + \
            nvn[nvn.index('static int dyn_engine_rate('):nvn.index('static void dyn_scale_tick(')] + r'''
static float f32(int off) { float v; memcpy(&v, base + off, 4); return v; }
static int i32(int off) { int v; memcpy(&v, base + off, 4); return v; }
static void store_i32(int off, int value) { memcpy(base + off, &value, 4); }
static void store_f32(int off, float value) { memcpy(base + off, &value, 4); }
static void link_ptr(int off, int to) { uintptr_t p = (uintptr_t)(base + to); memcpy(base + off, &p, sizeof p); }

static void paired_modes(void) {
    g_mod[0] = (module_t){"main", "paired", base, 0, sizeof base, 64, 0};
    for (int i=0; i<6; ++i) {
        store_i32(0x4000 + i*4, 1);
        store_f32(0x4040 + i*4, 1.f);
    }
    assert(!interval_plan(g_mod, 0, 0x4040, 6, 9));  // text
    assert(!interval_plan(g_mod, 0x4000, 0x4004, 6, 9));  // overlap
    assert(!interval_plan(g_mod, 0x4000, 0x7ffc, 6, 9));  // extends into keys
    store_f32(0x4040 + 20, 0.0f);
    assert(!interval_plan(g_mod, 0x4000, 0x4040, 6, 9) && !g_nimp);
    store_f32(0x4040 + 20, 1.f);
    goal = 30;
    dm_fps_review_init();
    assert(dm_fps_review_mask() == 9 && dm_fps_interval_clock());
    assert(i32(0x4000) == 2 && f32(0x4040) == 2.f);
    for (int i=0; i<4; ++i) {
        enabled = i >= 2;
        int fps = i%2 ? 30 : 60;
        goal = fps * (1 + enabled);
        g_fg_display_fps = enabled ? goal : 0;
        assert(dm_engine_rate() == fps && dm_vi_vsync_hz() == 60);
        assert(menu_render_period(dm_menu_pacing_hz(), fg_render_period()) == 1000000000ull / fps);
        dm_fps_lock_tick();
        for (int j=0; j<6; ++j) {
            assert(i32(0x4000 + j*4) == 60 / fps);
            assert(f32(0x4040 + j*4) * fps == 60.f);
        }
    }
}
static void built_in_rows(void) {
    g_mod[0] = (module_t){"main", "native", base, 0, sizeof base, 16, 0};
    dm_fps_review_init();
    assert(dm_fps_review_mask() == 15 && dm_fps_interval_clock());
    store_f32(96, 30); store_f32(100, 30);
    store_i32(104, 2); store_i32(108, 2);
    store_i32(48, 30); store_f32(52, 1.f/30); store_f32(132, 1000.f/30);
    link_ptr(32, 96); link_ptr(40, 104); link_ptr(56, 112); link_ptr(120, 128);
    link_ptr(64, 144); link_ptr(152, 160); link_ptr(160, 176); store_i32(180, 30);
    for (int i=0; i<8; ++i) {
        int hz = fps_rates[i%4];
        enabled = i >= 4;
        goal = hz * (1 + enabled);
        g_fg_display_fps = enabled ? goal : 0;
        dm_fps_lock_tick();
        assert(dm_menu_pacing_hz() == hz);  // keep 40 and 45 fps with either 1x or 2x output
        assert(dm_vi_vsync_hz() == (hz == 30 ? 60 : hz));
        assert(f32(96) == hz && f32(100) == hz && i32(48) == hz);
        assert(i32(180) == hz);
        assert(i32(104) == (hz == 30 ? 2 : 1) && i32(108) == i32(104));
        float ms = 1000.f / hz - (hz == 60 ? 0.5f : 0.f);
        assert(fabs(f32(52) * 1000 - ms) < .001 && fabs(f32(132) - ms) < .001);
    }
    goal = 120; enabled = 0; dm_fps_lock_tick();
    assert(f32(96) == 60 && i32(104) == 1);
}
int main(int argc, char **argv) {
    if (argc == 2) {
        setenv("DM_FPS_CHOICE", "1", 1);
        assert(!g_set_rate && dm_menu_rate_available() && dm_menu_pacing_hz() == 60);
        setenv("DM_FPS_REVIEW", "1", 1);
        assert(!dm_menu_rate_available());
        if (!strcmp(argv[1], "paired")) paired_modes();
        else built_in_rows();
        return 0;
    }
    assert(argc > 3);
    assert(fps_output_goal(0, 1, 0) == 0 && fps_output_goal(0, 0, 120) == 60);
    assert(fps_output_goal(8, 0, 90) == 60 && fps_output_goal(8, 1, 90) == 120);
    assert(fps_output_goal(15, 0, 120) == 60 && fps_output_goal(15, 1, 90) == 90);
    assert(!fps_output_allowed(63, 1, 45) && fps_output_allowed(63, 1, 80));
    assert(fps_engine_rate(63, 120, 90, 90) == 45);
    assert(fps_engine_rate(63, 90, 60, 60) == 30);
    assert(fps_engine_rate(63, 120, 0, 90) == 90);
    assert(fps_engine_rate(8, 120, 0, 90) == 60);
    setenv("DM_FPS_REVIEW", "1", 1);
    setenv("DM_FPS_LOCKS", argv[1], 1);
    dm_fps_review_init();
    imp_tick(base, dm_engine_rate());  // still waiting for the pointer at +80
    assert(dm_fps_review_mask() == 63 && i32(64) == 0 && i32(128) == 7);
    assert(fabs(f32(132) - 800.0/45) < 0.001);
    uintptr_t ptr = (uintptr_t)(base + 96);
    memcpy(base + 80, &ptr, sizeof ptr);  // initialized after boot
    int last = 45, samples = 12;
    for (int i = 0; i < FPS_RATE_COUNT; i++) {
        goal = fps_rates[i];
        int rate = dm_engine_rate();
        assert(rate == goal);
        imp_tick(base, rate);
        assert(i32(64) == rate && fabs(f32(132) - 800.0/rate) < 0.001);
        assert(fabs(f32(96) - 1000.0/rate) < 0.001 && f32(96) == f32(100));
        assert(dyn_engine_rate(&last, &samples) == rate && samples == 0);
        samples = 12;
        assert(dyn_engine_rate(&last, &samples) == rate && samples == 12);
    }
    enabled = 1;
    for (int i = 0; i < 4; i++) {
        goal = g_fg_display_fps = fps_rates[i] * 2;
        assert(dm_engine_rate() == fps_rates[i]);
        imp_tick(base, dm_engine_rate());
        assert(i32(64) == fps_rates[i]);
    }
    g_display_period = 16666667;
    assert(dm_engine_rate() == 30);
    enabled = 0;
    assert(dm_engine_rate() == 60);
    uint32_t state[] = {0, 1};
    dm_fps_state = (uint8_t *)state;
    assert(dm_engine_rate() == 30);
    assert(!imp_load("other", 63, 4, 2, base + 128, 96, 32));
    assert(!imp_load("test", 15, 4, 2, base + 128, 96, 32));
    assert(!imp_load("test", 63, 4, 2, NULL, 96, 32));
    for (int i = 3; i < argc; i++) {
        setenv("DM_FPS_LOCKS", argv[i], 1);
        assert(!imp_load("test", 63, 4, 2, base + 128, 96, 32));
        assert(!g_nimp && !g_imp_mask);
    }
    setenv("DM_FPS_LOCKS", argv[2], 1);
    assert(imp_load("test", 0, 0, 0, NULL, 0, 0));
    imp_tick(base, 60); assert(i32(64) == 62);
    imp_tick(base, 30); assert(i32(64) == 30);
    return 0;
}
'''
        tsv = convert()[0].replace(BUILD, 'test')
        inputs = [tsv, 'build\ttest\nlegacy\tint32\t64\t30\t62\t-\n',
                  tsv[:tsv.rfind('\n', 0, -1)], tsv.replace('aux:4', 'aux:0'), tsv.replace('0x40', '0x4'),
                  tsv.replace('0x50', '0x5f'), tsv.replace('120\t4\n', '120\t3\n'), tsv.replace('aux:4\t', 'aux:4\tnan\t')]
        with tempfile.TemporaryDirectory() as tmp:
            c, exe = Path(tmp) / 'check.c', Path(tmp) / 'check'
            c.write_text(harness, encoding='utf-8')
            args = [str(exe)]
            for i, value in enumerate(inputs):
                path = Path(tmp) / f'{i}.tsv'
                path.write_text(value, encoding='utf-8')
                args.append(str(path))
            result = subprocess.run([cc, '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-I', str(DM / 'android'),
                                     str(c), '-lm', '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            for command in (args, [str(exe), 'paired'], [str(exe), 'native']):
                result = subprocess.run(command, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
