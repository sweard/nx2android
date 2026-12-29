# Vela frame generation

## 0.35.0 · Fast Hardware 2× and MLFI FG2 · local checks on 2026-12-29

- [x] Verify BananaNative `68994943` against Vela `e3938d5`. The stripped
  arm64 bridge starts with SHA-256 `b85c933d56ca`. All 20 input shaders
  matched a fresh source build. FG2 still uses the Package 40 graph.
  The new motion shader passed SPIRV-Tools v2026.5 validation and the
  upstream descriptor and block matching instruction checks.
- [x] Exercise the active-driver probe and retries with mocked Vulkan calls.
  Check hardware dispatch ID 6, FG2 dispatch ID 1, backend changes,
  settings migration, missing assets, failure recovery and 2× timing.
- [x] Compare host upgrades from 0.28, 0.32.1 and pre-hardware 0.35.0
  against fresh APK contents. Verify opt-outs, repeated upgrades, signing
  and 16 KB alignment. Build Release APKs for the OCTOPATH TRAVELER II
  and Fire Emblem Three Houses X9U presets with checkpoint support,
  Turnip Gen8 V41 and the local LSFG 4.0 default.
- [ ] Check Fast Hardware on a device with the system and imported drivers.
  Confirm a hardware midpoint, zero FG graph calls and separate real and
  displayed frame counts in moving scenes. Switch to FG2, LSFG and Off.
  Earlier device results below cover older hosts only.

### FG2 pan layout repair · local regression

- [x] Reproduce `VUID-StandaloneSpirv-None-10684` in the original
  `pan_est_1.spv`, `pan_est_2.spv` and `pan_est_3.spv`. Split the local
  array types in memory. The three outputs match an independent
  disassembly and reassembly. Both the NDK and SPIRV-Tools v2026.5
  validators accepted them. Function bodies, buffer layouts, descriptor
  bindings and workgroup sizes stayed unchanged.
- [x] Validate all 20 shaders extracted from each of the two Release APKs
  above using SPIRV-Tools v2026.5 for Vulkan 1.2. Only the three pan
  modules differ from BananaNative. The 17 shaders of both FG2-only
  layouts also pass. No device measurements were taken.
- [x] Check unmodified, partially repaired and fully repaired stages,
  reject swapped modules and verify that packaging leaves the input
  files unchanged. Upgrade signed APKs carrying the original pan shaders
  and compare every entry to a fresh build. Preserve existing assets
  when the Vela upgrade is disabled.

## Earlier · MLFI FG2 · SM8850 / HTP v81

- [x] Offer Off, LSFG 2× and MLFI FG2 in both menus. Load saved NPU modes
  2 and 3 as FG2 and send model ID 1 to the BananaNative bridge.
- [x] Package one 192×112 graph with the matching Vela shaders. Keep
  serial four-thread dispatch for FG2 alone and retain GPU SR.
- [x] Exercise packaging and missing assets, both legacy selections, menu
  layout, idle and wake, crop changes and swapchain rebuilds on the host.

### Vela 0.32.1 · BananaNative b13ff793

- [x] Rebuild the Android bridge with Vela `e724952` and NDK r27c.
  The 17 shaders used by Balanced and the Package 40 FG2 graph matched
  the BananaNative stage byte for byte. Validate the numbered pan modules,
  two Edge Snap passes, both activity passes and the midpoint warp shader.
- [x] Adopt the optional low-motion probe from `5c1feb68`. Keep the
  filtered grid as the default and leave bridge power requests off by
  default. The SR contention policy in `936b98da` requires a second HTP
  producer. The FG2-only runs below used GPU scaling.
- [x] Keep Balanced as the only response mode. Test midpoint order, idle
  pairs, cuts, recovery, stale assets and display timing with synthetic
  inputs. BananaNative's activity, flow, dispatch and power policy host
  tests also passed.
- [x] Build Vulkan debug and release hosts with checkpoints. Check APK v2
  signatures, 16 KiB alignment and exact payloads for automatic discovery,
  an explicit BananaNative stage, an older `98e436f7` stage and Vela disabled.
  On macOS, 997 tests passed and three Linux-only tests were skipped.
- [ ] Check image quality, power and sustained thermal behavior separately.

#### FG2 and LSFG after upscaler removal · 2026-12-22

X9U (OPPO PMA110), Android 17, Adreno 840, Turnip `da3f9ea9b1`.
Upgraded Octopath Traveler II 1.1.1 with the installed `x9u` data pack
from the previous combined build to a release based on `b2717481` with
the upscaler removed (APK SHA-256 prefix `b819983fcc820928`). All 18 FG2
assets matched. The APK dropped both SR models and eight shaders. The
startup log confirmed removal of the extracted cache.

On the 2560×1440 virtual display (about 120.6 Hz), both menus switched
between Handheld and Docked. In the animated title, the last complete
five-second windows before pausing showed 150 FG2 midpoints in Docked,
151 LSFG midpoints in Docked and 150 FG2 midpoints back in Handheld.
These short checks verify switching and generation only. SGSR stayed at
25% sharpness. Only the retired selector disappeared from settings.

#### Retired Universal SR experiments

The following three tests document earlier builds. The Vela upscaler and
its third mode have been removed. The original FG2 stage remains supported.

#### Universal Balanced + FG2 on Octopath Traveler II · 2026-12-22

X9U (OPPO PMA110), SM8850 / Adreno 840, Android 17, Turnip `da3f9ea9b1`,
USB power, default HTP policy. Game 1.1.1 (`0100A3501946E000`), installed
`x9u` pack, 60 FPS target, Vela 1080p, FG2 and SGSR at 25% sharpness.
Compare the installed `9cf31822` release with the release based on
`b2717481` plus the SR worker. APK SHA-256 prefixes were `5ffaed110153f26c`
and `3b9b91829049749e`. The host build used the installed pack's matching
`patch_nso.py` from `9833e6d8` in an isolated source tree. Only
`libdmhost.so` changed in the APK payload.

Cold start each build on the same 2560×1440 scrcpy virtual display and
leave the title animation running without input. Discard three five-second
windows and use the next twelve. Average FPS from display feedback, sum
generated frames and skips, and weight ready-to-display time by sample
count. Android listed 60 Hz for the virtual mode, but Vulkan reported an
8.333 ms period and the FG log measured about 120.6 Hz on both builds.

| Host | Original / displayed FPS | Generated | Queued skips | Warmup skips | Ready to display (ms) |
|---|---:|---:|---:|---:|---:|
| Serial | 29.2 / 43.7 | 876 | 479 | 327 | 84.3 |
| Next original in parallel | 29.8 / 58.6 | 1,737 | 23 | 0 | 75.6 |

The lowest five-second window on the new host averaged 50.2 displayed FPS.
The last nine ranged from 59.8 to 60.2. The bridge reported plan 2,
overlapping graph calls, no busy skips and no rejections during the sample.

Switching from Handheld to Docked and back to Vela restored
1280×720 → 1920×1080 → 2560×1440. Fixed menu labels showed
little extra detail over Handheld. The Vela capture showed some doubled
edges in the copyright line. The moving backgrounds differed between
captures, so these screenshots cannot establish a change in scene detail.

This test did not cover sustained gameplay or a measured 60 Hz display.

#### Universal Balanced on DQ VII · 2026-12-21

OPPO PMA110, SM8850 / Adreno 840, Android 17, Turnip `c5ef4bdfab`,
USB power, 2560×1440 virtual display. Asian 1.2.0, installed `x9u` pack,
release host based on `15b13ee7` with the local SR changes (APK SHA-256
prefix `45064b16e9de5758`). The device used its default HTP power policy.
The generic host did not match the installed allocator layout. Rebuilding
from the installed export receipt fixed startup. The first SR build failed
at QNN graph creation with error 1009 and fell back to SGSR from 720p.
The corrected build loads precompiled Package 38 v81 contexts.

At the village steps, turn the camera four times for 4.35 seconds each,
alternating left and right. Each sample spans about 18 seconds including
input overhead. Use `DM_VK_FG_TRACE=1`, the original and total frame rates
from actual display timestamps, mean original-frame ready-to-display time
and mean SR graph execution time. SGSR sharpness was 0%. Rows are in run order.

| Mode | SGSR input → output | Original / displayed FPS | Ready to display (ms) | SR HTP (ms) |
|---|---|---:|---:|---:|
| Vela 1080p | 1080p → 1440p | 49.3 / 49.3 | 72.4 | 11.43 |
| Handheld | 720p → 1440p | 55.1 / 55.1 | 30.6 | — |
| Docked | 1080p → 1440p | 46.7 / 46.7 | 32.4 | — |
| Vela 1080p | Off, ordinary scaling | 56.2 / 56.2 | 66.4 | 13.37 |
| Vela 1080p + FG2 | 1080p → 1440p | 30.0 / 60.0 | 70.8 | 13.46 |

The in-game menu switched Docked back to Handheld for Vela. The log shows
1280×720 → 1920×1080 on original frames, a 1920×1080 FG2 midpoint and
SGSR from 1920×1080 to 2560×1440. Four complete groups of 120 midpoints
averaged 9.11–9.16 ms per FG2 inference with no busy skips. No SR failure
or crash occurred in the corrected run. The five save files matched the
pre-test export after restoring it. These short sequential runs do not
establish sustained performance, input latency or relative image quality.
The 540p graph was packaged but this scene did not exercise it.

#### Universal Balanced on Digimon Story Time Stranger · 2026-12-21

OPPO PMA110, Android 17, Adreno 840, Turnip `da3f9ea9b1`, version 1.2.2,
`x9u-sdk-cuts` release based on `15b13ee7` with the same SR changes
(APK SHA-256 prefix `c545773d143a7e54`). Load the underground tracks
autosave. Use the DQ VII procedure above on a 2560×1440 virtual display,
with USB power and the default HTP power policy. Each row covers one
roughly 18-second sample at the same spot.

| Mode | SGSR input → output | Original / displayed FPS | Ready to display (ms) | SR HTP (ms) |
|---|---|---:|---:|---:|
| Vela 1080p | 1080p → 1440p | 20.4 / 20.4 | 45.2 | 11.49 |
| Handheld | 720p → 1440p | 24.1 / 24.1 | 39.3 | — |
| Docked | 1080p → 1440p | 20.2 / 20.2 | 47.1 | — |
| Vela 1080p | Off, ordinary scaling | 20.4 / 20.4 | 46.1 | 11.43 |
| Vela 1080p + FG2 | 1080p → 1440p | 19.3 / 38.9 | 87.7 | 11.47 |

Switching back from Docked passed through 1080p during the transition.
After 164 ms the first 720p picture went through Vela again. All 1,088
SR executions in the three measured windows produced 1080p from 720p.
FG2 generated 1080p midpoints, averaging 6.98–7.03 ms per inference in
three reports with no busy skips. The game fell short of the 60 FPS
display target. There was no crash or SR error. All five save files
matched after the test. The original settings and environment were restored.

#### Quick release comparison · 2026-12-21

OPPO PMA110, Android 17, Adreno 840, USB power, 1920×1080 virtual display,
docked, FG2 Balanced targeting 60 FPS, SR off. Compare the installed
`61d45b29` (0.28.0) with `15b13ee7` (0.32.1, default device power policy).
Keep the same game data and driver for each pair. Alternate six 4.35 s
right-stick turns at the same spot. FPS and original-frame ready-to-display
latency use the last four complete five-second display reports during turns.
Inference uses complete 120-midpoint reports within each run.

| Game and scene | Vela | Original / displayed FPS | Ready to display (ms) | Inference (ms) |
|---|---|---:|---:|---:|
| DQ VII 1.2.0, village steps, Turnip `c5ef4bdfab` | 0.28.0 | 30.0 / 59.6 | 59.5 | 3.75 |
| Same scene | 0.32.1 | 30.1 / 59.9 | 61.7 | 7.00 |
| Digimon 1.2.2, underground tracks, Turnip `da3f9ea9b1` | 0.28.0 | 27.8 / 54.8 | 61.8 | 3.54 |
| Same scene | 0.32.1 | 21.8 / 43.6 | 59.8 | 6.81 |
| Same scene, second run | 0.32.1 | 26.6 / 52.8 | 52.7 | 6.84 |

DQ VII stayed near 60 FPS with the camera parked. Digimon averaged 45.5
and 35.8 FPS in the first four full parked windows after each version's
first run. DQ VII reported about 120 Hz. Digimon's older run switched
between 90 and 120 Hz during turns and fell to 60 Hz afterwards. The
newer run stayed near 120 Hz. These short runs cannot isolate the cause
of the FPS difference. Both games retained their original settings and
all ten save files matched the pre-test exports after cleanup.

#### Vela 0.32.1 power policy comparison · 2026-12-21

Use the same installed release `15b13ee7`, device, drivers, saves and camera
motion as above. Only `DM_VELA_POWER` changed in the launch configuration.
Each sample covers the last two full five-second windows parked and the
last four during the turns. Inference uses complete 120-midpoint reports
during turns. Digimon ran in order 1, 0, 0, 1. The two 0 samples shared
a process. Each change of policy started a fresh process.

| Game | Power | Parked FPS | Turning FPS (original / displayed) | Ready to display (ms) | Inference (ms) |
|---|---:|---:|---:|---:|---:|
| DQ VII | 0 | 60.2 | 30.0 / 60.0 | 61.9 | 7.03 |
| DQ VII | 1 | 59.4 | 30.0 / 59.5 | 64.1 | 7.88 |
| Digimon | 1 | 43.5 | 25.0 / 50.1 | 56.9 | 8.32 |
| Digimon | 0 | 42.7 | 17.2 / 34.5 | 69.1 | 7.05 |
| Digimon | 0 | 37.7 | 16.8 / 34.1 | 70.1 | 7.03 |
| Digimon | 1 | 31.5 | 19.6 / 39.5 | 68.1 | 7.96 |

With power control on, both games logged `thermal=0 core=0 hmx_us=500`
at startup, a low core request and a 500 µs HMX sleep timeout. DQ VII
reported about 120 Hz during turns with power control off and 90 Hz with
it on. The opening sequence at 120 Hz on both runs also showed longer
inference with power control on (6.91 to 8.09 ms). Digimon reported about
120 Hz across all four samples. Its original FPS and GPU busy time varied
substantially, so the two higher displayed rates with power control on
need more runs before changing the default. USB charging prevented a
battery drain comparison. The original settings and save files were restored.

### Vela 0.28.0 · BananaNative refresh · 2026-12-16

- [x] **P0 · FG2-only stage.** Use the `98e436f7` bridge and activity shader.
  The new builder only needs the MLFI graph. Retain the six QNN libraries,
  five MLFI shaders, shared edge pass and dispatch plan. The local stage is
  outside Git. See [build instructions](DEVELOPMENT_GUIDE.md#x9u-npu-frame-generation-local-prototype).
- [x] **P0 · Pair validation.** Accept the complete `966fb4c1` pair for
  existing builds. Reject mismatched bridges and activity shaders, partial
  legacy exports and stale assets in FG2-only stages. Test both directory
  layouts and package only the eight FG2 assets.
- [x] **P1 · Long frames.** Extend the `8e6d2b13` measurements for Phase 5C.
  Track pre-limiter wall and CPU time, producer waits, queue depth, first
  and last replay jobs, Vulkan submission span and recorder waits. Analyze
  gaps of four or more refreshes in both directions with the live budget.
  Keep the old trace reader compatible, tracing off by default and the
  existing frame schedule. No new image copy, queue submission or wait.
- [x] Build both Android host variants and check the eight release log
  formats against the offline reader. Exercise older logs, missing fields,
  overlapping timings and low target rates with synthetic timestamps.
  On macOS, 996 of 999 host tests passed. Three require Linux process
  maps or CPU affinity. The new bridge has no device results here yet.
- [ ] Validate the new pair on hardware. Compare direction reversals
  (250–350 ms later) against longer holds and vary the sampling offset.
  Check the same scene without logging before drawing performance conclusions.

### P0 · FG2 scheduling and diagnostics · 2026-12-16

- [x] Lock stable NPU pairs to the usable display target after the existing
  warmup and pair budget. Keep the measured interval for slower pans, partial
  pairs and LSFG. Recompute the target on menu and display changes.
  Set `DM_VK_FG_FIXED=0` to restore adaptive scheduling.
- [x] Allow half a refresh of rounding slack for a chained FG2 midpoint
  at 30 → 60 FPS with fresh 119–121 Hz Vulkan feedback. Preserve the
  original's place, skip early pairs and resync on missed deadlines.
  Set `DM_VK_FG_LEAD_120=0` to disable this adjustment alone.
- [x] Add opt-in `DM_VK_FG_TRACE=1` and [offline analysis](../devtools/fg_trace.py)
  for NVN, replay, queue waits, FG2, GPU and display timings. Reuse existing
  tickets, command buffers, fences and timing feedback. No image readback.
- [x] Exercise live 60 → 80 → 90 → 120 FPS changes, a 120 FPS request
  capped at 90 and 60 Hz, 120 Hz jitter and stale feedback in host tests.
  Build both Digimon Android hosts. Verify release signing, 16 KiB alignment
  and the payload against the FG2 APK. Only `libdmhost.so` changed.
- [x] Refresh both archived Digimon profile hashes after reviewing the
  comment-only Android notes in `5cf33849`. Match the four previous receipts
  for each preset separately. Keep the original and patched SDKs distinct.
- [x] Verify the eight trace record formats in the release library against
  the offline reader. Across the macOS suite and targeted reruns, 995 of
  998 host tests passed. Three require Linux process maps or CPU affinity.
  GPU timestamps and display feedback used simulated data.
- [x] Quick **previous build** check on X9 Ultra PMA110, Android 17,
  Turnip `c5ef4bdfab`, Digimon 1.2.2 release `2ae49712`, FG2 at a 60 FPS
  target, docked, SR off. On the 1080p virtual display (60 Hz advertised,
  120.54 Hz measured), a 24 s subway camera pan gave 22.025 original and
  44.425 total displayed FPS across four complete 5 s windows, nine late
  presents and 3.67 ms mean inference across three 120-frame reports.
  USB power, no power comparison or per-frame trace.
- [ ] Check true cuts, fast pans, still scenes, wake and resizing on the
  virtual display with the FG2-only release.
- [ ] Compare the release APK with [the previous release runs](#x9-ultra--digimon-story-time-stranger--2026-12-16)
  on the same virtual display. Measure the parked view separately from the
  46-second camera pan. Report original and displayed FPS, late presents,
  graph time, skipped calls, HUD overlap and moving edges. Record the HTP
  policy and actual display clock. Keep USB-powered runs out of the power comparison.
- [ ] At a measured 120 Hz compare fixed scheduling off, fixed only and fixed
  with the midpoint adjustment. Track both directions, long intervals, 1% low
  and original latency from NVN and from queue handoff. Repeat with tracing
  off for the power comparison.

### Evidence for the change

BananaNative `966fb4c1`, `dm/games/04007EF01F8AE000/README.md`, phases
3D–3E, reports Fire Emblem 1.1.1 on SM8850 with Turnip R3 (`c5ef4bdfab`).
In its 720p battlefield replay, FG2 had RGB / edge mean absolute errors of
3.68 / 11.63, versus 5.56 / 15.20 for Quality and 6.36 / 16.38 for Ultra Fast.
Graph execution averaged 11.04, 13.19 and 8.30 ms respectively on dispatch
plan B. These errors measure reconstruction from alternating original frames
(15 → 30 FPS). On the rewind timeline FG2 edge error was 14.22 versus 14.16
for Quality. The revised pre-inference cut pass cleared all 24 earlier MLFI
failures. The results support evaluating moving edges in Digimon, where
sustained A/B and battery measurements remain open.

BananaNative's Phase 5 **device** results for Fire Emblem report a drop
in long original → generated intervals from 11.12% to 2.19% on the 120 Hz
layer with the midpoint allowance. Original submission-to-display latency
rose from 44.35 to 47.39 ms at p50 and from 49.76 to 53.78 ms at p99.
The virtual display advertised 60 Hz. Its actual 120 Hz clock, plan B and
stable 30 → 60 FPS input matter when interpreting those results. In Phase 5B, all eleven original → generated
gaps of at least four refreshes showed longer handoffs. The direct SR
fence and later reporting together gave 39.672 FPS untraced 1% low versus
40.182 in the control. Keep the present path unchanged while measuring
game and replay work separately. This project uses GPU SR.

## Historical · Phase 1 · RIFE · SM8850 / HTP v81

Upgrade the optional Android stage from Vela v0.25.1 to v0.28.0
(`52c97e3`) using BananaNative `3e4bebff`. Keep the Package 40 RIFE
Ultra Fast 224×128 and Quality 288×160 graphs, saved mode IDs, 2× cadence,
display deadlines, GPU super resolution and LSFG behavior.

- [x] Use the updated SDR `warp_mlfi` shader for HUD stability and moving edges.
- [x] Use the updated `decode_mlfi_s1` shader for both RIFE modes.
- [x] Package and extract `vela/fg/activity.spv` with the matching bridge.
  Reject incomplete stages and keep the legacy `e8ca9432` stage usable.
- [x] Skip inference and synthesis on still pairs. Present the original once,
  count idle separately and retain the last input for immediate wake-up.
- [x] Use the bridge's horizontal pan check before accepting a scene cut.
  Keep genuine scene cuts on the current-frame copy path.

### Verification

- [x] Exercise standalone and Gradle stages, missing assets, legacy fallback,
  idle, resume, hard cuts, model switches and swapchain rebuilds on the host.
- [x] Build Android Vulkan debug and release hosts and inspect the APK payload.
- [x] Compare both modes on the X9 Ultra in the same game build, driver, scene,
  resolution and refresh rate. Record display FPS, late presents, idle pairs,
  graph calls, frame times and battery power.
- [ ] Isolate a fully static menu, small HUD changes, slow and fast pans,
  bright backgrounds, genuine cuts and pause/resume on the device.

### X9 Ultra · Digimon Story: Time Stranger · 2026-12-16

Release APKs on PMA110, Android 17, Adreno 840, Turnip Mesa 27.0.0-devel
(`c5ef4bdfab`). Game 1.2.2 (v262144), docked, 1920×1080 at 60 Hz on a
virtual display, target 60, super resolution off. Compared `183ffdb7` and
the phase 1 build using the same Package 40 graphs and system-default HTP
power policy. Each run loaded slot 00 on the underground tracks and held the
right stick at 0.66 horizontally for 46 seconds without moving the player.

| Release and mode | Game / displayed FPS | Late presents | Frame time P50 / P95 (ms) | QNN (ms) | Device W | HUD overlap |
|---|---:|---:|---:|---:|---:|---:|
| Previous Ultra Fast | 19.5 / 39.7 | 17 | 48.61 / 65.73 | 5.03 | 2.89 | 88.6% |
| Previous Quality | 20.6 / 41.9 | 12 | 45.59 / 61.20 | 8.25 | 3.17 | 93.9% |
| Phase 1 Ultra Fast | 18.8 / 38.4 | 15 | 50.74 / 69.30 | 5.01 | 3.00 | 98.8% |
| Phase 1 Quality | 20.9 / 42.3 | 12 | 44.66 / 57.44 | 8.15 | 4.07 | 99.3% |

Both releases ran with RIFE enabled. Game FPS counts real frames displayed
while interpolation was active. For earlier runs with frame generation off,
see the [stationary and movement tests](VULKAN_REVIEW_TODO.md#数码宝贝长时间与移动复测b9481c4b).
FPS and late presents use the last five full 5-second windows. Frame times
use the last complete 300-frame block. QNN values average 120-midpoint
groups. Both updated modes reported 120 graph calls and zero cuts per
120 inputs in the sampled pan windows. The HUD column averages the overlap
(intersection over union) of bright button-label pixels with the pre-pan
reference over eight consecutive frames at (1090, 985), 640×47, luma ≥215.
Text stayed steadier, but moving silhouettes and rock edges still warped.

In the first four reporting windows after launch, the new modes skipped
444 and 447 still pairs respectively. Neither skipped any in the measured
autosave notice windows. There, Ultra Fast changed from 56.0 FPS at 2.78 W
to 57.5 at 3.00 W, and Quality from 59.2 at 3.42 W to 59.9 at 3.89 W.

Whole-device discharge estimates use current times voltage sampled about
once per second over the final 25 seconds of each scene. Wireless ADB,
unplugged, physical screen on. One run per row in table order, battery
temperature rising from 33.9 to 35.9 °C across measurement windows. The last
20–35 seconds of the new Quality pan averaged 3.76–4.36 W depending on the
window. These runs do not isolate a causal power change or sustained speedup.

### Host evidence · 2026-12-16

- On macOS, 990 of 993 repository tests passed across the full run and a targeted rerun of 20 shader tests with the NDK tools on PATH. Three tests need Linux for process memory maps or CPU affinity.
- Debug and release builds of the Vulkan host with runtime checkpoints and QNN headers compiled for the Tears of the Kingdom profile. APKs with the Gradle stage, standalone stage, legacy stage and no Vela passed signature and 16 KiB alignment checks. Compared with the previous X9U APK, the Vela payload changed only in the bridge, `warp_mlfi.spv`, `decode_mlfi_s1.spv` and the added `activity.spv`.
- An offscreen lavapipe run exercised the host's extraction and dispatch code with the phase 1 Vulkan passes, actual staged shaders, simulated Android assets and simulated QNN calls. Both models passed 138/138 checks in total at 641×361, 960×540 and 1920×1080. All 72 still pairs avoided inference and synthesis. The 42 moving pairs invoked the simulated graph, including horizontal pans and HUD changes. The 12 cuts used current-frame copies. The remaining 12 frames initialized history. This does not measure HTP performance, device image quality or battery use.

## Follow-up priorities

- [ ] P1 · Compare FG2 against withheld originals, then inspect adjacent-frame
  midpoints for HUD stability, disocclusion and ghosting.
- [ ] P2 · Compare serial four- and two-thread dispatch on battery power.
  Keep NPU super resolution and 3×/4× generation out of this comparison.

See the [stage and build instructions](DEVELOPMENT_GUIDE.md#x9u-npu-frame-generation-local-prototype).
