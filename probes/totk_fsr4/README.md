# Tears of the Kingdom FSR 4.1.1 Android probe

This is the standalone 1.4.3 experiment used on the Find X9 Ultra. The builder exports the pinned host base `684e2e28fb4f0c6a8cc80f60f97f4dbe70224b7f` into a new directory and applies the host changes there. The normal port pipeline does not build this APK.

The Vulkan replay locates the game's scene color and depth before the HUD pass. The motion shader uses depth and adjacent camera transforms and applies Link's first-bone motion and local image matching to the corresponding pixels. In asynchronous mode, one slot runs on the HTP while Vulkan prepares the other. The post-processing pass uses the matching previous-frame scene color, exposure and HTP output. The game draws the current HUD afterwards. Resolution changes can reset history for one frame. Vulkan and HTP share DMA-BUF allocations without CPU copies of the model tensors.

The frame-step patch uses actual presentation history across statistics windows and avoids sustained 20 FPS holds after isolated work spikes. On cold entry the first asynchronous submission starts a fresh two-vsync trial. The host retains real-time compensation and can still try one vsync when recent work fits, or hold three when overload persists.

## Regular 1.4.3 APK

The ordinary Android Vulkan port uses the current checkout's host and the regular game's package, signing key and data directory. The adapter is selected for title `0100F2C0115B6000` and main build `277178b7dba1b6d4949a84778d4abc58` when its local runtime is installed. Prepare the runtime once on the build machine using the dependency revisions below.

```sh
python3 probes/totk_fsr4/prepare_runtime.py \
  --bridge-ndk /path/to/ndk/28.2.13676358 --vulkan-headers /path/to/Vulkan-Headers \
  --vela-provider /path/to/vela/provider --qnn-sdk /path/to/qairt/2.47.0.260601 \
  --qnn-runtime /path/to/htp-v81-runtime
```

The default output is `runtimes/totk-fsr4` in the nx2android user directory. For another location, pass `--out DIR` and set `NX2A_FSR4_RUNTIME=DIR` when porting. The regular port includes the bridge and QNN libraries in the APK and installs the models and shaders under `files/fsr4/` with the data pack. A host-only refresh retains the adapter on existing FSR4 builds. The **FSR4** tab contains NPU upscaling, Fast mode, FSR4 frame generation and its serial/concurrent dispatch setting. The **Game** tab contains the LSFG switch and Lossless.dll import. Both tabs adjust the same frame-rate target. With the 60 FPS target and an active frame-generation backend, the game steps at up to 30 real FPS and aims to display 60 FPS including midpoints. No Limit and switching frame generation off restore the game’s own frame-step target. With a newly built runtime, FSR4 frame generation can initialize on a 1080p window frame before the first eligible upscale scene. Enabling either frame-generation backend turns the other off. FSR4 frame generation also enables its required NPU upscaler. Turning the upscaler off stops FSR4 frame generation. Existing installations retain their frame-generation choice when upgraded. To prepare the optional FSR4 ML backend as well, supply the two frame-generation inputs described below.

## Build

Use the Android NDK r27c for the host and r28.2 for the bridge, Vulkan-Headers at `9fbc2a782ee3f8a4db64e7d991e23da75e893f44`, and QAIRT `2.47.0.260601`. Point `--vela-provider` at the `provider` directory from Vela `647dab6a95fc0f62e2b4be22aa42fb86bafb9c1a`. The file manifest checks all provider sources before applying the asynchronous bridge patch. [Vela project and licence](https://github.com/zrprod9-cmyk/vela) · [Provider sources](https://github.com/zrprod9-cmyk/vela/tree/647dab6a95fc0f62e2b4be22aa42fb86bafb9c1a/provider)

Supply the Android HTP v81 QNN libraries listed in `build.py` and `nf4_k1h.bin` plus `nf4_k1h_360.bin` from Vela NPU package 22 under `--qnn-runtime`. Under `--pack-files`, supply the compatible `classes.dex`, `assets/`, and `lib/arm64-v8a/libvulkan_freedreno.so` from the local Android build. The verification used Turnip 27.0.0-devel (`2648b2059f`).

```sh
python3 probes/totk_fsr4/build.py \
  --out .gamedump/TearsOfTheKingdom/fsr4-rebuild \
  --host-ndk /path/to/ndk-r27c --bridge-ndk /path/to/ndk-r28.2 \
  --vulkan-headers /path/to/Vulkan-Headers \
  --vela-provider /path/to/vela/provider \
  --qnn-sdk /path/to/qairt/2.47.0.260601 \
  --qnn-runtime /path/to/htp-v81-files \
  --pack-files /path/to/local-apk-files \
  --signing-key /path/to/local-probe-signing-key.json
```

The output contains `TotkFsr4Probe.apk`, `fsr4/` for the runtime payload and `host-src/` for the isolated source. The test package is `org.nx2a.zeldatearsofthekingdom.fsr4probe`. Its private game data directory is `files/probe-data`. Put the game's own 1.4.3 data pack there alongside the generated `fsr4/`. The APK manifest requests the device's `libcdsprpc.so`. Model files, SDK binaries, game files, ROM keys and signing keys are local build inputs.

Provider code retains its upstream GPL-3.0 terms. Vela's provider notices attribute AMD shader material and the other third-party components. [Provider GPL-3.0 text](PROVIDER-GPL-3.0.txt) · [Provider licensing notes](https://github.com/zrprod9-cmyk/vela/blob/647dab6a95fc0f62e2b4be22aa42fb86bafb9c1a/provider/README.md#license)

## Verification

The pause menu's **Game** tab has an **FSR 4 (NPU)** switch. It takes effect when play resumes and saves `fsr4=0/1` in the probe's `settings.txt`. On uses asynchronous NPU processing. Before the first menu choice, `DM_TOTK_FSR4=2` in `env.txt` selects asynchronous operation, `1` selects synchronous operation for comparisons, and `0` or an absent value keeps it off. Remove the saved `fsr4=` line to test the environment defaults again.

The **FSR 4 Fast** switch sits below **FSR 4 (NPU)**. It saves `fsr4_fast=0/1` and selects Vela's lighter Vulkan passes around the same NPU network. The first eligible frame after a change initializes the new shaders and resets reconstruction history. Switching in either direction paused gameplay for about five seconds on the Find X9 Ultra. Before the first menu choice, `VELA_FAST=1` in `env.txt` selects Fast. Remove the saved `fsr4_fast=` line to restore the environment default.

The probe uses one FSR 4.1.1 shader bundle (`general/1080/performance`) with whichever scene size the game's dynamic resolution selects. The bundle name does not control the game's render scale. In the Gerudo Highlands comparison on the Find X9 Ultra, the FSR4 Vulkan work averaged 4.88–5.06 ms across two Standard runs and 5.46 ms with Fast. Both held close to 30 FPS during camera rotation. The short captures looked similar and were not aligned frame by frame.

Lossless Scaling frame generation can be enabled separately with a compatible `Lossless.dll` in the probe's data directory. Its timing log reports generated submissions and displayed frames separately. On the Find X9 Ultra at 60 Hz, a matched camera pass averaged 29.7 real and 57.5 total FPS with both enabled, versus 29.9 real and 59.7 total FPS with Lossless alone. In one launch reporting about 120 Hz, Lossless submitted roughly 140 generated frames per five seconds, but the driver reported at most two of them displayed in each measured window. The uncapped follow-up stayed at 60 Hz, so that 120 Hz behavior remains unresolved.

### FSR 4.0.2 frame generation trial

Add `--framegen-model /path/to/v81/mlfi_fused_320_w8a8.bin` from Vela NPU package 25 and `--vela-framegen-shaders /path/to/vela/npu-layer/npufg/shaders` from the pinned Vela commit to the build command. The 480×270 `mlfi_fused.bin` from package 22 also builds for comparison. Put the generated `fg/` directory under the probe's existing `files/probe-data/fsr4/` directory. Set `DM_TOTK_FSR4_FG=1` in `env.txt`, enable **FSR 4 (NPU)** and toggle **Frame generation**. Omit the environment setting for the Lossless comparison.

This trial uses the fused Vela graph on consecutive 1080p SDR window frames. It shares the upscaler's QNN device, moves the packed color, flow and weights via DMA-BUF, and reuses the Android present pacing and accounting. The present thread waits for the pack submission and one graph execution. With serial dispatch, the 320×180 path gives an in-flight upscale up to 8 ms to finish. When it misses that budget, presentation proceeds with the original frame. The input includes the game's HUD. Matching game motion and depth to the delayed upscaled color, and composing the HUD separately, are follow-up work. Logs identify the backend as `FSR4 ML` and distinguish graph outputs from frames that reached the display.

Open the pause menu's **Game** tab and choose **Serial** or **Concurrent** under **FG dispatch**. The choice is saved as `fsr4_fg_concurrent=0/1` and takes effect when play resumes. This row is available with the FSR4 ML backend. Concurrent is the default. Before the first menu choice, `DM_TOTK_FSR4_FG_CONCURRENT=0` in `env.txt` selects Serial. Remove the saved `fsr4_fg_concurrent=` line to restore the environment default.

In Concurrent mode the upscaler worker and presentation thread can call QNN at the same time from their own contexts. Each path owns its buffers and waits on its GPU fence. Serial calls take the same lock exclusively, so they wait for any work still running from the previous mode. The `overlap` counter in `FSR4 FG midpoint` measures overlapping host calls.

On the Find X9 Ultra at 60 Hz, the smaller graph's sampled execution time was about 13.4 ms. With the same Gerudo Highlands save and 720923 APK, FSR4 ML averaged 29.7 real and 55.6 displayed FPS during camera rotation and 29.9 real and 58.3 displayed FPS during lateral movement. Lossless averaged 29.9 real and 59.6 displayed FPS during rotation and 30.0 real and 59.9 displayed FPS during lateral movement. Dynamic resolution and the game's 60 FPS target remained enabled in both runs.

The profile keeps its default 60 FPS target and dynamic resolution. The patched host defaults to `DM_FSTEP_RECOVER_30=7`. Use `6` to compare the previous cold-entry behavior. `DM_FSTEP_TRACE=1` and `DM_TOTK_FSR4_FRAMELOG=1` log per-frame decisions and FSR4 input. Set `DM_NVN_TSV` to a writable path in the test app and `DM_NVN_TSV_CALLS=0` to collect presentation timestamps. Remove the diagnostic settings for ordinary use.

- The APK's DUMP-permission bridge activity runs a synthetic Vulkan to HTP and back comparison at 720p and 1080p. The test compares shared-buffer output byte for byte with direct QNN execution.
- `DM_TOTK_FSR4_CAPTURE=<positive tag>` records up to eight fields in `fsr4/`. Run `python3 probes/totk_fsr4/analyze_fields.py <capture-dir>` with NumPy and OpenCV to compare the output vectors against independently tracked points.
- `python3 probes/totk_fsr4/analyze_pacing.py <run-dir>` reads `complete.log`, `frame-times.tsv`, and `phase-boundaries.json`. The phase list has `label`, `first`, `last` and `mode` per window, with optional `commands` for stick inputs or `exact` to use the entire window.
- Build `host-src/nxnative/dm/gfx/tests/t_fstep.c` with `cc -std=c11 -O2 ... -lm` to run the controller tests, including sustained overload and cold-entry recovery.

The Find X9 Ultra comparison used the same Gerudo Highlands save. For 300 matched 720p input frames at the 30 FPS target, asynchronous reconstruction averaged 29.85 FPS versus 24.12 FPS synchronously. Median render-thread reconstruction call time dropped from 17.59 ms to 0.10 ms. The two latest cold launches used the default 60 FPS target and game dynamic resolution. The 12 seconds after the first asynchronous submission averaged 29.93 and 29.68 FPS, holding two vsyncs throughout. Camera rotation and lateral movement averaged 30.07 and 29.96 FPS in the first run. Initial FSR4 setup still took about six seconds and occasional presentation intervals were about 50 ms.
