// Workload-specific recovery; the shared controller owns step state and statistics.
#include "nvn_frame_adapter.h"
#include "dm.h"
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>
#define TWIN 300
static double g_pres_iv[TWIN], g_pres_exp[TWIN];
static uint64_t g_presn, g_pres_summary;
void dm_render_present_sample(double interval_ms, double expected_ms) {
    g_pres_exp[g_presn % TWIN] = expected_ms;
    g_pres_iv[g_presn++ % TWIN] = interval_ms;
}
void dm_render_present_report(void) { g_pres_summary = g_presn; }
static _Atomic int g_fs_scene_ready;
void totk_fsr_scene_ready(void) { atomic_store(&g_fs_scene_ready, 1); }

// Isolated asynchronous-upscaling experiment. In the Gerudo scene, a GPU p50 below 28.33 ms and p95 near 30 ms kept breaking
// the consecutive-fit run at hold 3. Let a sustained window of work near the actual two-vsync budget start the normal trial.
enum { FSTEP_RETRY_WINDOW = 60 };
static struct {
    uint8_t samples[FSTEP_RETRY_WINDOW];
    unsigned cursor, count, fits, on_time;
} g_fs_retry;

static void fstep_retry_two(nvn_fstep *step, double cost, int eligible, int enabled) {
    step->fit_two_window = 0;
    if (!eligible) {
        if (g_fs_retry.count) memset(&g_fs_retry, 0, sizeof g_fs_retry);
        return;
    }
    uint8_t sample = (cost <= 1.85) | ((cost <= 2.0 + FSTEP_LATE) << 1);
    unsigned i = g_fs_retry.cursor;
    uint8_t old = g_fs_retry.samples[i];
    g_fs_retry.samples[i] = sample;
    g_fs_retry.cursor = (i + 1) % FSTEP_RETRY_WINDOW;
    if (g_fs_retry.count < FSTEP_RETRY_WINDOW) g_fs_retry.count++;
    g_fs_retry.fits = g_fs_retry.fits - (old & 1) + (sample & 1);
    g_fs_retry.on_time = g_fs_retry.on_time - (old >> 1) + (sample >> 1);
    step->fit_two_window = enabled && g_fs_retry.count == FSTEP_RETRY_WINDOW && g_fs_retry.fits >= 54 && g_fs_retry.on_time >= 58;
}

// The residual acquire-to-acquire time can include short scheduling jitter after the 3→2 trial. In the Gerudo scene,
// 35–37 ms intervals tripped cost three times in a row even with 26–28 ms of GPU work and about 19 ms of replay.
// For two-vsync holds only, allow that jitter while actual GPU/replay work and the running cadence are on budget.
enum { FSTEP_JITTER_WINDOW = 30 };
static struct {
    double samples[FSTEP_JITTER_WINDOW], sum;
    unsigned cursor, count;
} g_fs_jitter;

// Use the driver feedback already sampled by QueuePresentTexture. Only use intervals from the current two-vsync run.
static unsigned fstep_two_screen(unsigned window, int recovery, double *mean) {
    unsigned n = 0;
    double sum = 0;
    // Do not flush live feedback when the 300-frame report closes. After frame 2400 the old cursor
    // only exposed 4–6 samples, disabling jitter qualification even though the rolling window was on budget.
    uint64_t available = recovery >= 5 ? g_presn : g_presn - g_pres_summary;
    if (recovery >= 6 && (!available || !g_pres_iv[(g_presn - 1) % TWIN])) return 0;
    for (unsigned j = 0; j < window && j < available; j++) {
        unsigned i = (g_presn - j - 1) % TWIN;
        if (g_pres_exp[i] < 33.0 || g_pres_exp[i] > 34.0) break;
        if (!g_pres_iv[i]) continue;
        sum += g_pres_iv[i] < 0 ? 50.0 : g_pres_iv[i];
        n++;
    }
    *mean = n ? sum / n : 0;
    return n;
}

static double fstep_two_cost(nvn_fstep *step, double shown, double cost, double work, int eligible, int recovery, double *screen_mean, unsigned *screen_samples) {
    if (!eligible) {
        if (g_fs_jitter.count) memset(&g_fs_jitter, 0, sizeof g_fs_jitter);
        return cost;
    }
    unsigned i = g_fs_jitter.cursor;
    g_fs_jitter.sum += shown - g_fs_jitter.samples[i];
    g_fs_jitter.samples[i] = shown;
    g_fs_jitter.cursor = (i + 1) % FSTEP_JITTER_WINDOW;
    if (g_fs_jitter.count < FSTEP_JITTER_WINDOW) g_fs_jitter.count++;

    const double budget = 2.0 + FSTEP_LATE;
    unsigned reported = recovery >= 6 || (recovery >= 3 && work <= budget)
        ? fstep_two_screen(recovery >= 4 ? 60 : 24, recovery, screen_mean) : 0;
    *screen_samples = reported;
    int screen_fits = reported >= 8 && *screen_mean <= (recovery >= 4 ? 36.5 : 34.5);
    // The display samples arrive eight presents late. Let a new two-vsync hold collect them while the work still fits.
    int collecting = recovery >= 4 && work <= budget && reported < 8 && g_fs_jitter.count <= 24;
    if (work <= budget && (screen_fits || collecting)) {
        // A short delay before acquiring the next texture need not cost a refresh on screen. Keep the actual simulation debt,
        // and qualify only intervals shorter than three vsyncs while replay and GPU work fit and the display is on cadence.
        step->shown_slack = 0.85;
        return cost > budget && cost <= budget + step->shown_slack ? work : cost;
    }
    int pace_fits = g_fs_jitter.count < FSTEP_JITTER_WINDOW || g_fs_jitter.sum <= 2.075 * FSTEP_JITTER_WINDOW;
    if (pace_fits && work <= budget && cost > budget && cost <= budget + step->shown_slack) return work;
    return cost;
}
int dm_render_frame_step(nvn_fstep *step, nvn_fgpu *gpu_state, nvn_frame_sample *sample) {
    double shown=sample->shown, cost=sample->cost, rpl=sample->replay, gpu=sample->gpu,
           cpu=sample->cpu, v=sample->vsync_ns;
    uint64_t pw=sample->pacing_ns, pq=sample->queue_ns;
    unsigned gpu_age=sample->gpu_age;
    int link=sample->link, kmin=sample->minimum, kmax=sample->maximum, fixed=sample->fixed,
        c=sample->cap, k0=sample->previous_hold, scene_entry=0;
    extern int dm_totk_fsr4_mode(void);
    const char *recover = getenv("DM_FSTEP_RECOVER_30"), *trace = getenv("DM_FSTEP_TRACE");
    int async_on = dm_totk_fsr4_mode() == 2, recovery = async_on ? (recover ? atoi(recover) : 7) : 0;
    int adaptive = !link && kmin == 1 && !fixed && gpu_age && async_on;
    static int scene_applied;
    int scene_ready = atomic_load(&g_fs_scene_ready);
    step->no_speculative_probe = recovery >= 7 && !link && kmin == 1 && !fixed && scene_ready;
    // Loading and first-use graph setup are unlike gameplay. Do not inherit their pace or compare the first steady world
    // with a title/failed-probe GPU reference: that ratio admitted a 60 FPS probe at 23.77 ms and then caused a four-second drop.
    if (step->no_speculative_probe && !scene_applied && kmax >= 2) {
        scene_applied = scene_entry = 1;
        nvn_fstep_begin_scene(step);
        memset(gpu_state, 0, sizeof *gpu_state);
        LOG("[nvn] frame step: first asynchronous gameplay submission at present %llu, trial at hold 2 (target %d fps)",
            (unsigned long long)sample->present, c);
    }
    double raw_cost = cost, screen_mean = 0;
    unsigned screen_samples = 0;
    fstep_retry_two(step, raw_cost, adaptive && !scene_entry && k0 == 3, recovery >= 1);
    cost = fstep_two_cost(step, shown, raw_cost, rpl > gpu ? rpl : gpu, adaptive && step->k == 2 && rpl > 0 && recovery >= 2,
                          recovery, &screen_mean, &screen_samples);
    // At hold 2, a short submission burst can exceed the budget in replay first and then in adjacent GPU samples.
    // Require about 200 ms of consecutive lateness while fresh presentation feedback still shows a viable cadence.
    // Keep the original cutoff when actual presentation falls behind or a substantial stall is already visible on the CPU.
    step->late_limit = recovery >= 6 && screen_samples >= 8 && screen_mean <= 36.5 && shown < 4.5 && raw_cost < 4.5
        ? 6 : 0;
    int fit0 = step->fit_run, trial0 = step->trial;
    int n = nvn_fstep_next(step, shown, cost, kmin, kmax, fixed, sample->slowed);
    if ((trace && atoi(trace)) || (step->fit_two_window && k0 == 3 && step->k == 2)) {
        const double ms = v / 1e6;
        LOG("[nvn] pacing trace: present %llu target %d recover %d hold %d -> %d step %d shown %.3f pace %.3f queue %.3f cpu %.3f replay %.3f gpu %.3f age %u cost %.3f fit %d -> %d late %d trial %d -> %d window %u/%u/%u ready %d debt %.3f raw %.3f screen %.3f samples %u report_age %llu limit %d scene %d speculate %d",
            (unsigned long long)sample->present, c, recovery, k0, step->k, n, shown * ms, pw / 1e6, pq / 1e6,
            cpu * ms, rpl * ms, gpu * ms, gpu_age, cost * ms, fit0, step->fit_run, step->late_run, trial0, step->trial,
            g_fs_retry.fits, g_fs_retry.on_time, g_fs_retry.count, step->fit_two_window, step->debt, raw_cost * ms, screen_mean,
            screen_samples, (unsigned long long)(g_presn - g_pres_summary), step->late_limit ? step->late_limit : 3,
            scene_ready, !step->no_speculative_probe);
    }
    sample->scene_entry=scene_entry;
    sample->cost=cost;
    return n;
}
