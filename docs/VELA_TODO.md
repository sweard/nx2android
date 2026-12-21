# Vela NPU frame generation TODO

## Current · MLFI FG2 · SM8850 / HTP v81

- [x] Offer Off, LSFG 2× and MLFI FG2 in both menus. Load saved NPU modes
  2 and 3 as FG2 and send model ID 1 to the BananaNative bridge.
- [x] Package one 192×112 graph with the matching Vela shaders. Keep
  serial four-thread dispatch as the default and retain GPU SR.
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
  producer. This host runs SR on the GPU.
- [x] Keep Balanced as the only response mode. Test midpoint order, idle
  pairs, cuts, recovery, stale assets and display timing with synthetic
  inputs. BananaNative's activity, flow, dispatch and power policy host
  tests also passed.
- [x] Build Vulkan debug and release hosts with checkpoints. Check APK v2
  signatures, 16 KiB alignment and exact payloads for automatic discovery,
  an explicit BananaNative stage, an older `98e436f7` stage and Vela disabled.
  On macOS, 997 tests passed and three Linux-only tests were skipped.
- [ ] Device image quality, driver timing, power and thermal behavior remain
  unverified for this integration. Earlier measurements below use older builds.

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
