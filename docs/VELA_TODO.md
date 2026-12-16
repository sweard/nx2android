# Vela NPU frame generation TODO

## Phase 1 · P0 · SM8850 / HTP v81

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

## Phase 2 · Candidates

- [ ] P1 · Test `edge_snap480` on Quality and native `decode_rife_hires` on Ultra Fast.
- [ ] P1 · Investigate recovery after a stale HTP performance request.
- [ ] P1 · Compile and compare RIFE Ultra 448×256 against Quality at 30 → 60 FPS.
- [ ] P2 · Evaluate 576×320 under sustained thermal and frame-time constraints.
- [ ] P2 · Compare Instant, Fast and Max Smooth with input-to-display measurements.

Keep NPU super-resolution scheduling and 3×/4× generation outside phase 1.
See the [stage and build instructions](DEVELOPMENT_GUIDE.md#x9u-npu-frame-generation-local-prototype).
