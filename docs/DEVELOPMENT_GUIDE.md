# Development guide

How to run nx2android from the repository, build the player's bundle and send changes. Players need none of this: the [README](../README.md) and [packaging/INSTALL.md](../packaging/INSTALL.md) cover the app. How the pieces fit together: [ARCHITECTURE.md](ARCHITECTURE.md).

## Setup from the repository

Install [Python](https://www.python.org) 3.11 or later and `python -m pip install -r requirements.txt`, then `python -m porter tools --download` (or install them yourself):
- [Android NDK r27c](https://developer.android.com/ndk/downloads)
- JDK 17+ and Android SDK Platform 36 (`ANDROID_HOME`) for the default external-screen app. The bundled Gradle Wrapper downloads Gradle and the Android dependencies on the first build. A `--no-external-display --no-native-keyboard` build skips Java and the Android SDK.
- [.NET SDK 10](https://dotnet.microsoft.com/download)
- Android [platform-tools](https://developer.android.com/tools/releases/platform-tools) (adb), to install from the tool
- your own `prod.keys`, dumped from your Switch

On arm64 Linux the NDK has x86_64 host tools only. `dm/android/build.py` uses `<NDK>/toolchains/llvm/prebuilt/linux-aarch64/bin` instead when that folder holds a `clang`, and `linux-x86_64` otherwise (so qemu-user or box64 setups work as before). Make the folder yourself:
- link `sysroot` beside `bin` to `../linux-x86_64/sysroot`;
- put in `bin` a wrapper `clang` (and `clang++`) running an arm64 LLVM 18 build with `--sysroot` set to that `sysroot` and nothing else: the wrapper passes no `-resource-dir`, so that LLVM's own `lib/clang/18/lib/linux/` must hold `libclang_rt.builtins-aarch64-android.a` (Linaro's LLVM 18.1.8 does; check with `ls`; a stock LLVM build that lacks it needs `-resource-dir` pointing at the NDK's `linux-x86_64/lib/clang/18`, which has the builtins and `libunwind.a`);
- link `ld.lld` and the `llvm-*` tools to the same LLVM;
- for the backend's own shaders, link `<NDK>/shader-tools/linux-aarch64/glslc` to a native `glslc` (Arch: `shaderc`, `/usr/bin/glslc`).

On Windows, the Android host linker reads its object list from a UTF-8 response file (`dmhost.rsp` or `libdmhost.rsp` in the build output). This avoids `WinError 206` in long checkout paths. Clang is invoked with `--rsp-quoting=windows` so backslashes and spaces in those paths survive response-file parsing.

## Port a game

The app:

```
python -m gui
```

Check the **Setup** tab, choose the game's folder (the base game NSP, XCI, NSZ or XCZ, its update and DLC) on the **Port** tab, and click **Port**.

The base game, its update and the DLC may be separate files, or one merged dump (a rebuilt card, "(1G+1U)"): porter reads every title a dump carries from its tickets and
content-meta headers and takes the update and the DLC from the same file (nx_extract picks the NCAs from the dump's content metas). As with a separate update file, the update
needs a [v<N>] tag in the file name; without one it is taken for the newest version the profile registers, and the extracted build IDs are checked as always.

Or the command line:

```
python -m porter doctor
python -m porter port "D:\Games\NEO" -k "D:\keys\prod.keys" --install
```

Add `--jobs=1` to rewrite the game's modules one at a time. A positive `--jobs N`
also controls the parallel shader and host build work; the default is the CPU
count (eight if unavailable). Serial rewriting reduces concurrent work but does
not cap a single module's memory use. Changing `--jobs` preserves reusable
rewrite outputs, so a completed rewrite need not run again for a different limit.

An indirect tail call may load its target with `ldp x18, xN, [xM]`, restore a
fixed-size frame, and branch before later error blocks. When every other
`br x18` form fails, the rewriter tries nxnative's padded-thunk and framed
tail-call proofs before stopping at `jump table <addr>`, so a module that already
rewrites keeps its output. It still refuses an unproven `br x18`. Synthetic
coverage is in `tests/test_x18_tail_calls.py` and
`tests/test_x18_tail_call_forms.py`. A fresh port is still needed to confirm a
failing game's whole module.

The APK (`NeoTheWorldEndsWithYou.apk`) and the data pack (`NeoTheWorldEndsWithYou-data/`) appear in the game folder (`-o` picks another). `python -m porter install <App>-data` installs a port made earlier; with `--romfs-at <folder on the device>` the app reads the game's RomFS from a folder already there (an emulator's dump of the same version) instead of a copy in its files folder ([ARCHITECTURE.md](ARCHITECTURE.md#the-port), A RomFS already on the device). The first port takes a while (extraction, rewriting the game's code, translating its shaders); later ones reuse what has not changed. `python -m porter -h` lists the commands.

Set **Game language** to **Follow Android system language** in the GUI, or pass `--language system`.
At launch the Android host maps the device's locale to a language supported by the game.
Restart the app after changing the device language.

### Saves

`porter saves` does what the app's **Saves** tab does (see the README's [Saves](../README.md#saves)):

```
python -m porter saves list
python -m porter saves export "D:\Backups\Celeste"
python -m porter saves import "D:\Backups\Celeste\20261030-141200"
```

How the export folders are laid out: [ARCHITECTURE.md](ARCHITECTURE.md#saves).

### Vulkan driver

New Vulkan ports, including all X9U presets, default to [Turnip Gen8 V41](https://github.com/StevenMXZ/Adreno-Tools-Drivers/releases/tag/v27-r4)
for Adreno 8xx. Porter looks for the standard `Turnip_Gen8_V41.zip` extracted under
`tools/turnip/Turnip_Gen8_V41/` in the checkout or `toolchains/turnip/Turnip_Gen8_V41/`
in the player's settings folder. Keep `meta.json` beside `libvulkan_freedreno.so` for the package label.
If absent, porter downloads the standard ZIP from that release, checks its SHA-256 and caches
both files in the player's folder. It verifies the library on each use. A failed download
or invalid library stops the port. OpenGL ES ports keep the device's GL driver.

Use `--vulkan-driver system` for the device driver or `--vulkan-driver <library.so>` for a local
arm64 library. Both take precedence over `porter config turnip <library.so>`, which sets a
persistent override. Clear it with `python -m porter config turnip ""`. An existing installation
keeps its packaged driver on `porter host` updates.

`porter driver` changes the Vulkan driver of a port already on the device, without the game's files: the app's APK is rebuilt with the library and installed over it (the saves stay), and its `env.txt` names it. The app needs the adrenotools libraries. Current Java-activity ports include them, even with the system driver as default. On a port with an in-game selection, choose **Game → Vulkan driver → Package default** to follow `env.txt`. The menu shows a short version such as **TURNIP 27.0.0-R3** when available. To preserve a distributor revision, keep the matching `meta.json` beside the library or keep the version and revision in its file or folder name. A bare Mesa development build may only identify the base version. Existing apps need a rebuilt APK for this menu change.

In **Game → Vulkan driver → Import .so / ZIP**, a driver ZIP supplies the list label from the root `meta.json` field `name` and the arm64 library from the root entry named by `libraryName`. A standalone `.so` prompts for a label. The selected driver takes effect on the next cold start. The list offers **Delete** alongside each imported driver and keeps at least one imported entry. Confirming deletion removes the entry immediately. If it was selected for the next launch, that launch uses the system driver. Files for the running driver are reclaimed at the next cold start.

```
python -m porter driver "D:\Drivers\libvulkan_freedreno.so" --package org.nx2a.supermario3dworld
python -m porter driver --system --package org.nx2a.supermario3dworld
```

`--system` goes back to the device's own driver. How it works: [ARCHITECTURE.md](ARCHITECTURE.md#the-port).

### Host update

`porter host` brings a port on the device to this checkout's host (the runtime: Vulkan backend, front end, Horizon services), also without the game's files: its `libdmhost.so` is built again from the profile (a few seconds) and installed over the app (the saves stay):

```
python -m porter host --package org.nx2a.supermario3dworld
```

It refuses when the game's code on the device was rewritten with other rewriter sources than this checkout's; then port the game again from its files. It also refuses a host built from another profile header than this checkout's (another layout, `--alias-headroom` or a derived profile); a header that differs only by defines added later that are off (`ADDED_DEFINES` in `porter/host.py`) is accepted. The data pack is not changed. How it works: [ARCHITECTURE.md](ARCHITECTURE.md#the-port).

### Archived export presets

`python -m porter port <folder> --export-preset x9u` selects the named recipe in
that game's `export_presets.json`. The normal external-display default applies. Add
`--no-external-display` to reproduce the archived single-screen checkpoint configuration. The nine PMA110 exports archived on 2026-12-04
pin their game version, every module Build ID, package, language, guest memory
layout, Android environment and rewrite receipts. Supply the player's matching
dumps and keys as usual. These presets use V41 even if the archived APK used the
system driver. To reproduce an older driver, pass `--vulkan-driver system` or
the recorded library. Supplied libraries must match the SHA-256 of V41 or of
the preset's recorded driver. Drivers,
models, game assets and keys are not stored in the recipe.
Inherited profile source hashes are pinned too: changing a base profile requires
reviewing its archived preset before exporting again, rather than silently
adopting the new memory, runtime or engine-table defaults.

The [X9U archive inventory](X9U_EXPORT_ARCHIVE.md) lists versions and patch counts,
and distinguishes the installed state from later repository defaults.

Presets materialize ordinary profile files inside the game's build folder and
run the regular pipeline. A mismatched build or rewritten cut/observation table
stops the export. For Digimon Story Time Stranger 1.2.2, `x9u` retains the
original unpatched SDK and empty profile environment. New `x9u-sdk-cuts`
data packs keep the SDK cuts and include the standard profile's replay and
pass splitting settings. The preset leaves the FPS cap and aspect ratio
unchanged. Install the new data pack to apply the settings to an existing
port. An APK-only update leaves its `env.txt` in place. A preset's shader
tables can request regeneration from its pinned update. This is distinct from
verifying the shader bundle currently installed on a phone.

The new data pack records the preset name and digest. `porter host` requires the
same recipe and generated header before updating such a pack. If the installed
pack already sets `DM_FPS_REVIEW=1` and its recipe omits `fps_locks.tsv`, the
host rebuild includes the pinned lock table for the exact main Build ID. Other
omissions and the archived export itself stay unchanged. Old packs without
a preset receipt retain the existing strict checks. Archiving a recipe does not
retroactively certify an old header hash. The archived `pack_profile_h` is
provenance, not an update bypass. Presets neither import nor replace player
settings, saves or checkpoints; the normal installer still preserves settings.

## Layout

- `porter/`: the port pipeline (`python -m porter`).
- `gui/`: the desktop app (`python -m gui`).
- `nxnative/`: our fork of nxnative (see [nxnative](#nxnative)), with the Android runtime in `nxnative/dm/android/` and the game profiles in `nxnative/dm/games/`.
- `packaging/`: the player's bundle (`python packaging/build_bundle.py`).
- `devtools/`: scripts for bringing up a game on a connected device (`devtools/device.json` names the device: `{"serial": "...", "package": "..."}`).
- `probes/`, `RESEARCH.md`: the feasibility study and the first on-device probes.
- `.githooks/`: the commit-msg hook (see [Commit messages](#commit-messages)).

## Adding a game

Each game is a profile in `nxnative/dm/games/<title ID>/` with an `android.tsv`: [ARCHITECTURE.md](ARCHITECTURE.md#adding-a-game). A finished port adds, in the profile's commit, the game's own page `nxnative/dm/games/<title ID>/README.md` ([GAME_README_TEMPLATE.md](GAME_README_TEMPLATE.md): game version, frame rate, tested devices, options, quirks), its place in the [README](../README.md#games)'s games list (the profile's `readme_image` and `readme_tag` rows: a gameplay frame captured on the device in `docs/images/` and the tag of the nx2android version it was tested on) and [PORT_CHECKLIST.md](PORT_CHECKLIST.md); `python docs/gen_tables.py` writes the list, the page's facts block, the checklist's ticks and its count from the profiles (and starts the page from the template), so pull requests do not edit the same lines. The porter's options: a field of `porter/pipeline.py` `Options` and a `porter port` argument of the same name (`Options.from_args`).

## Releases and version numbers

The version is `0.MINOR.PATCH`. A release that only adds games and fixes bugs raises the patch version; a release with any other core change (a new feature or a change in behaviour) raises the minor version. The major version stays 0 while the project is early. A release checks only the games it adds or fixes, not the older ones; a break in an older game is fixed by a later patch release. The version is in `porter/__init__.py`, raised by a commit `chore(release): version <x.y.z>`.

## Building the bundle

```
python -m pip install -r requirements.txt pyinstaller
python packaging/build_bootloader.py      (Windows only)
python packaging/build_bundle.py
```

On Windows, `build_bootloader.py` compiles PyInstaller's launcher on this PC (it needs the Microsoft C++ Build Tools), because a few antivirus engines flag the prebuilt one every PyInstaller app shares. Run it again after installing or upgrading PyInstaller.

`dist/nx2android/` and `dist/nx2android-<version>-<os>-<cpu>.zip` (`windows-x64`, `macos-arm64`, `linux-x64`, `linux-arm64`): the app, the committed `nxnative/` and the install guide; no toolchains, keys or game files. Publishing a release builds the macOS, Windows and Linux zips on GitHub's runners and attaches them (`.github/workflows/release-macos.yml`, `release-windows.yml`, `release-linux.yml`, which builds both Linux cpus on Ubuntu 24.04 (`ubuntu-latest` for x64, so the system libraries the bundle carries are never older than glibc 2.39); `--clobber` replaces a zip of the same name, so do not upload them by hand). The Linux workflow also packs each Linux bundle as `nx2android-<version>-linux-<cpu>.AppImage` (`packaging/build_appimage.py`, on Linux after `build_bundle.py`; it downloads appimagetool and the AppImage runtime at pinned versions) and starts it once as a check. An AppImage is a read-only mount at a new path each launch, so the app copies `nxnative/` to the user folder once for each AppImage and runs the engine from there (`porter/paths.py` `engine_copy`). Run either workflow by hand (Actions → Run workflow) for a test build of a branch, kept as the run's artifact.

## Android gamepad

In **Gamepad → Stick area → Half**, each stick appears at the touch-down point
only while its finger is held, and disappears on release or cancellation. This
applies to themed controls, the fallback overlay and the external-screen
controller. **Circle** keeps its fixed, visible sticks. The layout editor always
shows the sticks so their size and saved placement can still be adjusted.

## Android motion

The default accelerometer shake detector still sends `DM_BTN_SHAKE` on devices
with or without a gyroscope. Ordinary gyro aiming below the shake threshold is
unchanged. `DM_MOTION_RAW=1` in `env.txt` opts in to keeping measured acceleration
and angular velocity during strong flicks instead of replacing them with the
fixed shake waveform. A game profile can supply the same setting through an
`env` row in `android.tsv` (see [Game profiles on Android](ARCHITECTURE.md#game-profiles-on-android)).
No profile enables it by default.

The opt-in requires an active gyroscope; without one, or with `DM_MOTION=0`, the
synthetic shake fallback remains. Explicit controller/keyboard `Shake` always
overrides raw motion. Physical Android validation of Super Mario Odyssey hand
and directional cap throws and Tears of the Kingdom bow aiming is still required
before enabling the opt-in in a profile. Host sensor tests verify routing and
axis preservation, not game recognition or device behavior.

## Tests

`test_attachment_alias` and `test_masked_color_attachments` compile the production
colour-alias, clear-routing and masked-attachment policy with `cc -Werror`.
They cover restoration before colour writes/clears, live disabling, pixel-history
exclusion, eligibility boundaries and bounded prune logging/counters. These host
checks do not qualify GPU rendering or performance. For device A/B, use a debug
build and toggle `DM_VK_X_PRUNE_COLOR=0/1` through `DM_CTL`; keep the view, driver,
resolution and pass-split settings fixed. Replay reports every 600 presents show
pruned passes and early endings by colour writes, clears and alpha-to-coverage,
both per-frame averages and cumulative totals. Pruning defaults on; pixel history
retains attachments automatically. Disable pruning explicitly when using colour-
format filters with pass dumps or pass traces.

```
python -m unittest discover tests
```

`test_avc_color` exercises the Android AVC format reader, SPS declarations,
picture queue and output conversion on the host. Synthetic SPS cases cover
untagged decoder defaults, independently declared range, parameter changes,
byte-prefix truncation, emulation prevention and optional SPS/VUI syntax.
`probes/avc_color.md` describes the decoder probes and remaining RGBA device check.

**Every push and pull request** runs them on GitHub (`.github/workflows/tests.yml`): Linux with gcc and with clang, macOS, and Windows with MinGW gcc, plus an NDK compile of the Android host (debug and release). A Windows PC without a POSIX C compiler skips about 150 C harness tests, so a red Tests run is the first place such a break shows: wait for it before you merge into main. The release workflows run the tests again before they build the bundles.

**Shader translator changes**: the CI runs the synthetic shader tests (`tests/test_spirv_per_vertex.py`); game shaders are game data and stay on your PC. `python devtools/shader_corpus.py record` (on main) and `check` (on the change) translate the split shaders of every port in `.gamedump` with the checkout's translator and list, game by game, the shaders whose SPIR-V the change touches (`--sample N` for a quick look: 300 shaders take seconds). The translator's key ignores comments and whitespace (`porter/codekey.py`), so a comment-only change keeps every game's shader bundle.

**C harnesses** compile code cut out of core sources with their own stubs. Cut with `tests/csrc.py` (`csrc.function(src, 'static void f(')` takes a whole function; `csrc.between(src, begin, end)`), which names the source and the marker when the code moved. A cut function that calls a new symbol needs a stub in that harness: the Tests run on the pull request shows which.

`test_shader_constant_buffer_address` executes the production SSA rule through
a .NET 10 reflection harness. It checks wrapping, truncation, carry bounds, signed
shifts, near matches, block-local sharing and idempotence across generated graphs.
SDK, reference-pack, runtime and cached-package prerequisites are checked before
building. Restore uses an empty local feed with remote sources cleared and NuGet
audit disabled; build uses `--no-restore`. Missing dependencies and command timeouts
skip rather than fail release runners. `test_shader_integer_input_flow` keeps the
original direct-use inference contract; Function temporaries and vector/copy
graphs do not gain new inferred types. `test_shader_export_checks` verifies that
baseline inference precedes address optimization, types remain fixed across
retries, and failed or incompatible optimized products fall back to the exact
baseline SPIR-V and reflection with one diagnostic. Unsupported baseline input
signatures skip optimization without dropping the shader. Buffer-texture retries
precede baseline capture, and fallback restores their updated reflection too.
Finalization checks cover file-backed lowering for accepted and fallback vertex
products, handle remaps and bounded aggregate module memory.

`test_nvn_sampler_cache` exercises the production sampler initializer, finalizer,
comparison and object layout. It checks that all four formerly skipped filter/wrap
fields participate in an opaque-object CRC, preserves guard bytes beyond the
smallest public object, and models hash lookup followed by semantic comparison:
10,000 alternating requests must retain two entries. The cache model is separate
from gameplay validation.

`test_vk_pixel_history` exercises production ROI/HDR helpers and mocked Vulkan
capture/fence/resource behavior. Its harness also runs natively on Android.
See [diagnostic switches](../.claude/skills/switch-android-port/references/switches.md)
for pixel-history usage and limits.

`test_fragment_output_masks` compiles the production attachment-state loop and
checks sparse output maps, absent fragment shaders, channel masks, integer
formats and the flat diagnostic shader's all-target output. The optional
[fragment-output replay](../tests/vk_fragment_output_masks.md) adds pipeline
observations and pixel checks; its build script supports Windows, macOS and
Linux NDK hosts and does not contact a device. Host checks do not qualify
physical GPU rendering.

`test_avc_frame_layout` and `test_avc_output_buffer` compile extracted production
MediaCodec layout and drain code on the host. They cover bounded plane copies,
metadata fallbacks, unknown-format NV12 compatibility, once-only drop logs and
fatal picture-allocation failure. The layout harness selects C99 stdio on MinGW;
`NX2A_TEST_SANITIZE=1` enables ASan/UBSan for the layout harness. The optional
[AVC MediaCodec probe](../probes/avc_frame_layout.md) lives beside the AAC probes
and builds with a macOS, Linux or Windows NDK. Host tests do not qualify a
physical Android decoder or gameplay.

The Vulkan-header harnesses need a discoverable NDK; set `ANDROID_NDK_HOME`
when it is not found automatically. They skip if no NDK headers are found.
`test_texture_format_aliases` compiles the production storage lookup, upload
decisions, eviction, pool cleanup and NVN texture initializer under ASan/UBSan.
It checks same-format plain/packaged peers in both orders, all orderings of two
formats and their metadata peers, late CPU-write marks, and unique image retirement.
A byte-store double at the GPU upload boundary checks visibility through those
peers; it does not execute Vulkan uploads. The selected compiler is `CC`, then
`cc`, then `clang`; a sanitizer link probe skips explicitly if unsupported.
`test_texture_transfers` captures the actual Vulkan copy, resolve, blit and clear
commands with NDK headers. It checks format, subresource and sRGB clear semantics,
pooled/dedicated temporary retirement and injected allocation failures without
running a GPU. The manual Android fixture builder supports macOS, Linux and
Windows; see [texture-family validation](../tests/vk_texture_aliases.md).

For Vulkan investigations, keep diagnostic and benchmark runs separate.
Enable `DM_LOG_FPS=1` for recorder wait sites and graphics descriptor binds
per 600 frames. `DM_VK_PART_TIMES=1` uses separate GPU queries on each main
command buffer. The completion thread reports the last closed frame, or an
incomplete count if a submission was dropped or a query was missing. Coverage
is the union within each submission summed over the frame. It can include
stalls and overlapping submissions. It is not GPU utilization. Recorder waits
are CPU wall time and can overlap it. Leave the final open frame out of averages.

With FPS logging, `DM_VK_SUBMIT_STATS=1` reports each closed submission
frame. Match its frame number to `GPU parts`. The wall and thread CPU totals
cover slot acquisition through final submission. Slot waits include completion
processing. Recorder CPU is sampled between the first commits of successive
frames and includes presentation work (-1 if unavailable). The core number is
a single sample. The final-submit time includes queue locking and any recorder
wait. These times overlap. Do not add them. The tiny bucket counts up to four
recorded draws, including zero. The small bucket excludes split, resumed,
failed, synchronization, transfer, post-processing, dispatch, clear and
transform-feedback work. The exclusion counts overlap. `pair_final_ms` totals
the first final-submit cost of each adjacent small pair within a frame. NVN
job fences and resource dependencies can still make those boundaries mandatory.

For an in-scene CPU scheduling comparison with `DM_VK_MT_REPLAY=1`, leave
`DM_PIN_REPLAY` unchanged. In a debug build, append `env DM_PIN_RECORD=prime`
to the control file. The Vulkan recorder is restricted to the highest-rated
CPUs within its original affinity. Append `env DM_PIN_RECORD=0` to restore
that mask. The default is off. Verify the thread ID and transition in the
log, discard settling frames and compare equal windows in both orders.
Sample the recorder and replay CPU IDs with their frequency policies.
A rated maximum does not predict the active frequency or thermal limits.
Do not count a refused change as a successful toggle.

Use `DM_VK_PASS_TIMES=1` and set `DM_VK_LIST_AT=now#2` once in the scene.
Join pass timings by fence and query index. A GPU frequency of -1 means
unavailable. `DM_VK_BARRIER_STATS=1` with FPS logging reports conservative
attachment candidates only. Buffer and transfer dependencies still need
independent checks. Never use the count alone to remove a barrier.

`DM_VK_PIPE_TIMES=1` logs per-key queue, takeover, wait and driver calls.
Run `python devtools/pipeline_history.py history.json log.txt --record vk_pipelines.bin --out trial.bin`
on copies from one title and driver to test prewarming the keys with the
highest total critical wait and synchronous compilation time first. The
trial contains the same complete PPE4 keys in a different order. Use separate
output files and compare against the original record in an isolated install.
Also enable `DM_VK_PROF_SLOW=1` to include observed replay-thread compute
builds in a separate section of the history. Compute pipelines are outside
PPE4. Check the logged shader count against `DM_VK_COMPUTE_WARM_MAX` before
attributing a first-use stall to the order of the graphics record.

Compute prewarming defaults to a 250 ms soft budget across bundle sizes.
First exercise the target scene to record successful synchronous builds over
20 ms. On later starts the low-priority worker attempts up to 8 expensive
variants by default (`DM_VK_COMPUTE_WARM_TOP`, maximum 16). It waits for
graphics prewarming and queued or active asynchronous draws before each
attempt and stops starting work after 60 seconds.

`DM_VK_COMPUTE_WARM_TOP=0` disables history and selection.
`DM_VK_COMPUTE_BUDGET_MS=0` restores full prewarming for bundles within the
normal cap. Above that cap, a zero budget requires an explicit positive TOP
to select historical keys. A zero `DM_VK_COMPUTE_WARM_MAX` or the presence
of `DM_VK_NOPREWARM` disables both compute prewarm paths. Compare TOP 0
and 8 using the same graphics record, compute history, save and driver.
Check prewarm duration, loading skips, first-use stalls and memory separately.

`DM_VK_DQ_PARTS=1` is an experimental startup option requiring
`DM_VK_MT_REPLAY=1`. Only early submissions with already allocated successor
buffers can move to the recorder. It ends and submits uploads before main
work and begins the next buffer in FIFO order. Producers drain before taking
the shared queue lock. Pool growth and the final fence or timeline signal stay
synchronous. Keep the option off outside controlled tests.

The protected-pool harness uses real page protection
and a mutex/condition-variable rendezvous on macOS and Linux, handling each
platform's protection-fault signal. The zero-copy diagnostics fixture forces
slab and reuse-cache misses to exercise allocation/import failure cleanup; it
does not validate the slab or reuse-cache implementations.

`test_gui_inspect` runs real Qt event loops and synthetic child processes with
PySide6's offscreen platform (skipped when PySide6 is not installed). It checks
that inspection shows stderr for missing/invalid JSON, completes a failed launch,
escapes diagnostic text, and preserves structured errors, unsupported-title
results and list callers. Process callbacks run once and release the process.
These tests need no game files, keys, devices or browser, and do not identify the
cause of a particular player's inspection failure.

`test_descriptor_hash` exercises the Vulkan descriptor-content cache (`g_setc`)
with owned static keys, including every buffer, image and texel-view field.
Different C padding bytes do not prevent reuse; dynamic offsets stay outside the
static key. Constant-hash cases verify exact equality under forced collisions,
source mutation, replacement and submission epochs. Bounded-arena exhaustion
bypasses new cache entries while retaining existing hits and counting capacity
bypasses; oversized keys and explicitly disabled caching remain uncached. The
separate per-stage memo uses generation counters. These host checks do not
establish a natural collision, game symptom or device performance result.

`test_dmsv` checks both shader-bundle versions and the native reader. Publication
uses a unique staging directory beside the destination, flushes the file, verifies
every shader and reflection payload, then atomically replaces the destination.
Injected write, sync, readback and replacement failures leave the previous bundle
intact and clean up staging; concurrent writers cannot overwrite each other's
scratch files. The same contract applies to direct shader exports and CLI repacks.
This protects completed file publication, not power-loss durability of the parent
directory or semantic SPIR-V validation.

`test_vk_cube_views` compiles production image setup, view selection, both view caches and descriptor fallback. Square single-sample 2D arrays with at least six layers are cube-compatible, even when their total layer count is not a multiple of six. Selected cube-array views still require six-face groups, while a single cube uses six consecutive layers. Refused cube views emit one red diagnostic with image dimensions, creation flags, mip and layer ranges, then use the typed dummy. Tests cover seven/eight/fourteen-layer images, range boundaries, cache reuse and the diagnostic; host mocks do not qualify a physical Vulkan driver or establish the cause of the rendering reported in [issue #112](https://github.com/shirai91/nx2android/issues/112).

`test_vk_driver_cache` compiles the production driver-segment builder, cache lookup
and scratch allocator with mocked Vulkan allocation calls. A constant-hash test
stub checks that unequal segments never share a cached copy; it does not generate
a natural hash collision or establish a game symptom. Equal segments reuse the
existing copy without allocating. Each entry keeps a CPU copy of its live prefix
(up to 0x968 bytes; about 2.35 MiB of content across 1,024 entries). Candidate hits
compare 0x648 bytes for c0 or 0x968 for c2 in ordinary CPU memory, never the mapped
scratch allocation. If two banks hash alike, comparison includes the longer live
prefix and its implicit zero tail, preserving exact equality in both directions.
Scratch references are reusable only in their submission; recycling waits for
completion before the next epoch. GPU-written segments must remain outside this
immutable cache. Full descriptor-set key
equality is separate; these tests do not measure device performance.

Shader and translator reuse checks content receipts with relative output names,
sizes and SHA-256 hashes, including translator dependencies. The bundle takes
the fast path when size and modification time match on Windows. POSIX also
checks change time and file identity. Changed metadata falls back to hashing,
and matching contents refresh the recorded metadata. The Windows fast path can
miss a same-size edit that preserves the original modification time.
The shader key includes the translator's actual output bytes and the export helpers
`shader_vk.py`, `dmsv.py` and `shader_products.py`; unrelated Android tools do not
invalidate it. Inputs changing during generation stop publication. The changed key
and receipt format make existing ports translate once before reuse resumes.

The exporter records every expected shader (including geometry topology variants)
and failed key/reason in `shaders.dmsv.report.json`. It checks SPIR-V framing and
entry-point stage and requires reflection beside each emitted module. Valid
products from an interrupted batch are kept. Missing or invalid outputs get a
`[RED]` diagnostic. Before retrying integer vertex inputs, the exporter removes
the first pass's outputs to prevent reuse of an incompatible input interface.
`dmsv.write` reads each payload back and the runtime checks framing and reflection.
The porter compares the emitted keys and stages with the expected and failed
inventory and rejects an empty result before publishing the bundle, report or
receipt. An export with at least one valid shader can be reused with unchanged
inputs and products. The receipt records the failure count and the published
report's digest. A missing or changed report or changed input triggers a rebuild.
`test_shader_cache` and `test_shader_export_checks` exercise these contracts without
game files or a GPU.

Native harnesses discover Vulkan headers through `ANDROID_NDK_HOME` (or the
porter tool installation). Set it to an installed NDK when the SDK is outside the
usual locations. The POSIX probe uses mutexes and condition variables supported on
macOS and Linux. Protected-page tests handle both SIGSEGV and macOS SIGBUS and
keep their concurrent CPU writer checks; the zero-copy failure fixture supplies
the current allocator context while forcing cache misses to exercise every
allocation/import failure stage.

`test_vk_copy_back` exercises protected guest memory with the real dirty-page tracker: preserving independent CPU writes in the same cache line, successive submissions and snapshot initialization, cached/uncached and untracked pools, 200 partial/unaligned/overlapping range cases, and writes from another CPU thread. It also injects failed and partially successful bulk `mprotect` calls; a bulk unprotect failure stops the host with a `[RED]` message before publishing writable page states or continuing the copy. It also checks snapshot copy volume across clean and dirty 64 KB blocks, a partial tail, and full versus partial completion merges. These CPU tests do not establish correct rendering on a device.

`test_vk_memory_diagnostics` also checks per-buffer cached-memory compatibility, restricted memory-type masks, diagnostics disabled, and unchanged coherent memory selection. The candidate lookup is diagnostic; cached allocation requires the separate opt-in switch. `test_vk_cached_pools` injects creation, allocation, mapping and binding failures and verifies cleanup, coherent fallback, unsupported types, missing cache functions, default-off behaviour, device-loss handling and rejecting failed/timed-out GPU waits before readback. `test_vk_copy_back` also models separate CPU-cache/device bytes to check flush before GPU use, invalidate before merging, independent CPU writes, partial merges, clean submissions and fatal cache-maintenance errors. Cache-range tests check 5,000 generated ranges for both flush and invalidate, plus explicit boundary/overflow cases and multiple cache-atom sizes. Native readback tests cover empty/non-intersecting transfers, unaligned disjoint writes with independent CPU changes in the same atom, clipping at both pool ends, subsequent uploads/baselines, and full invalidation for uncertain writers. These mocks do not emulate an actual GPU driver.

With `DM_VK_MEM_DIAG=1`, `pool-flush`, `pool-invalidate` and `merge-scan` separate cache maintenance from result processing. Timing is per pool operation or merge range, not per submission; compare cumulative means and call counts. `merge-scan` includes changed-byte copying and page preparation. Scanned bytes differ from the existing changed-byte counter. Instrumentation is outside the 4 KB loop; logging and clocks still add overhead.

`copyback-breakdown` reports per-submission total copy-back time, summed non-coherent pool invalidation time, call count and logical bytes, remaining time, and cumulative means/percentage. The invalidation interval includes `pool_cache_sync` and its existing diagnostics, not only the Vulkan call; its logical bytes count requested intervals before atom rounding, excluding allocation padding. The remaining time includes lock waits, merges, iteration and measurement overhead. All inner phases overlap the outer total. Reports appear for the first three submissions and at most once per second afterwards, only with `DM_VK_MEM_DIAG=1`. No cache ranges or synchronization behavior change.

`test_vk_readback_ranges` checks conservative descriptor eligibility before descriptor memo returns and coverage when the transfer range list fills. Additional `test_vk_copy_back` cases check zero-work submissions, clipped disjoint transfer ranges, independent CPU updates, baseline reuse and full fallback for unknown writers, on both coherent and simulated non-coherent memory. A range limit is not proof of complete GPU-write tracking: new writers must use the conservative fallback unless their full destination is known.

The `sync-scan`, `sync-protect`, `sync-upload` and `sync-baseline` phases report per-sync totals for dirty-block loop residual, page protection, guest-to-buffer copies and baseline copies. Scan time includes loop and instrumentation overhead; it is not a pure dirty-query measurement. Timers run around uploaded blocks only, not every clean block. Allocation/metadata and flush costs remain in the outer `cpu-to-gpu` total; inner phases overlap that total and must not be added to it. Diagnostics can perturb performance.

`baseline-reason` reports per-sync and cumulative full-snapshot counts/MiB by mutually exclusive reason: `resync` (not synchronized yet, including newly registered tracking; takes priority over missing tracking), `untracked` (already synchronized but no tracking span), `incomplete-uncached` (tracked incremental sync with no completion merge since the last one, NVN CPU_UNCACHED flag) and `incomplete-other`. NVN CPU_UNCACHED is distinct from Vulkan HOST_CACHED. Incremental baseline block copies are excluded. The first three syncs and then at most once per second per thread report all categories. No memory contents are logged.

Eligible transfer-only completion also reuses NVN CPU_UNCACHED baselines. Native cases cover coherent and simulated non-coherent memory, empty/disjoint writes, independent CPU changes, incremental and clean snapshot volume, and fallback-to-eligible transitions. The old exclusion fails these tests. This does not change CPU_UNCACHED merge coverage for uncertain submissions; their baselines are reused too (no full snapshot of the pool at the next sync).

## Runtime performance defaults

The twelve P0 and P1 optimizations are enabled by default in the Android runtime, including when an existing data pack omits these settings. To disable an optimization, set its value to `0` in the data pack's `env.txt` and restart the game. Remove the override and restart to restore the default. Existing explicit values take precedence. For an A/B comparison change one setting at a time and use the same APK and game data on both sides.

| Priority | Default setting | Behavior and limits |
| --- | --- | --- |
| P0-1 | `DM_VK_DQ_BATCH=8` | Publish groups of 2–64 recorded commands when the separate `DM_VK_MT_REPLAY=1` option is active. Drains include partially filled groups. Check the publication count and waits by call site. |
| P0-2 | `DM_VK_RECYCLE_USED=1` | Recycle completed slots without blocking and reset only touched pools and command buffers. Independently test `DM_VK_SLOTS=7` or `8` against the usual 6. Measure slot waits, input latency and memory separately. |
| P0-3 | `DM_VK_MEMO_RANGES=1` | Keep a stage's cached constant buffers across disjoint deferred writes. Check disjoint hits and run `DM_VK_X_SETVERIFY=1` in a separate correctness run. |
| P0-4 | `DM_VK_AUTO_SPLIT=1` | Two consecutive 24-frame windows with a 25% cost difference change the draw threshold. Replay-heavy frames halve a large threshold or start at 128 if unset. GPU-heavy frames double an existing threshold. Missing timings or a 100 ms spike restore the baseline. The existing depth gate still applies. |
| P0-5 | `DM_VK_PRUNE_MRT=1` | Extend masked-colour pruning to individual unused targets in mixed passes. Requires the existing colour pruning path. Compare pruned passes, forced pass endings and pixels. |
| P0-6 | `DM_ADPF_ADAPT=1` | Use pacing-adjusted work reports, refresh thread membership sooner under sustained load and direct overload hints to the pressured unit where available. The existing ADPF disable switch takes precedence. |
| P1-1 | `DM_VK_WARM_RANK=1` | Learn up to 128 slow graphics pipelines (at least 20 ms), sampling every 127th lookup. Reorder the next startup in memory by peak cost weighted by sampled use, up to twice the peak cost. Keep the PPE4 list order on disk. |
| P1-2 | `DM_VK_COMPUTE_BUDGET_MS=250` | Select historical slow compute keys for both small and large bundles after graphics prewarm and while the async draw queue is idle. Accept 1–5000 ms of driver compilation and default to the top 8 unless `DM_VK_COMPUTE_WARM_TOP` is set. The first run learns keys. An in-progress driver call can exceed the budget. |
| P1-3 | `DM_VK_SPV_DCE=1` | Drop unreferenced chains of pure arithmetic, conversions and comparisons from the final Android SPIR-V. Keep annotated results and all loads, stores and calls. Retry the original module if creation fails. |
| P1-4 | `DM_VK_PACK_STATE=1` | Batch adjacent dirty vertex bindings and combine or suppress redundant stencil-face updates. Retain forced vertex rebinding on affected drivers. |
| P1-5 | `DM_VK_WT_COMPACT=1` | Skip earlier copies completely covered by later writes to the same mip, layer and depth slice in one validated WriteTexels batch. Inspect saved texture bytes. |
| P1-6 | `DM_HLE_WAIT_BATCH=1` | Select up to 16 waiters in priority and FIFO order in one scan. Check scans, selected candidates and batches over capacity. Compare signal-heavy scenes and check synchronization, timeouts and checkpoint restore. |

The prewarm switches honor `DM_VK_NOPREWARM`. The compute budget also honors `DM_VK_COMPUTE_WARM_MAX=0`. The graphics ranking file is `vk_graphics_<identity>.bin`. Missing or invalid ranking data leaves the normal order intact.

Use `DM_LOG_FPS=1` for diagnostic runs. Pair `DM_VK_SUBMIT_STATS=1` with `DM_VK_PART_TIMES=1` to separate submission and recording waits from GPU spans. Spans can include waits. Avoid adding overlapping times. For timing runs disable tracing and interpolation, keep the same actual viewport, driver, save and input, and alternate baseline and experiment in ABBA order. Separate cold and warm runs. Record native FPS, P95/P99 frame times, skipped draws, memory, thermal state and image correctness. A lower call count alone does not establish higher FPS.

Host checks include `test_runtime_optimizations`, `test_vk_dq`, `test_vk_indirect_compute`, `test_masked_color_attachments`, `test_vk_compute_history` and `test_vk_write_texels`. Put the NDK's `spirv-as` and `spirv-val` on PATH to validate a complete shader before and after optimization. No device performance claim follows from these tests.

### P2 Vulkan experiments

All eight settings are Android-only startup experiments. They default to zero. Add the required settings to `env.txt`, restart, and remove them to return to the baseline. Use the same `DM_VK_MT_REPLAY` value on both sides of a comparison. The recorder-specific paths need `DM_VK_MT_REPLAY=1`. No game profile enables these experiments.

| Step | Example setting | Scope and fallback |
| --- | --- | --- |
| 1 | `DM_VK_ACCESS_TRACK=1` | Collect access counts for adjacent passes and, with the recorder enabled, read-after-write, write-after-read, write-after-write and possible aliases for transfers. Leaves synchronization unchanged. |
| 2 | `DM_VK_FINE_BARRIERS=1` | With the recorder, automatically track transfer groups. Collapse consecutive full barriers and narrow internal dependencies to transfer stages. Disjoint byte ranges of the same buffer can omit the internal dependency. Keep the outer ordering, image transitions, ownership transfers, shader and unknown boundaries. |
| 3 | `DM_VK_SECONDARY=1` | With the recorder, use one secondary per eligible render pass by default. Dynamic rendering, queries, transform feedback, push constants, direct calls, partial or oversized packets use the inline path. A slot can use 64 secondaries per lane. |
| 4 | `DM_VK_SECONDARY_WORKERS=2` | With step 3, add up to three workers beside the recorder. Divide the pass at fully rebound draws, normally every 32 draws. A worker creation failure reduces parallelism. Recording failures replay the whole pass inline. |
| 5 | `DM_VK_SECONDARY_AUTO=1` | With step 3, tune task size between 16 and 128 draws from average recording cost. Aim for 200 microseconds per task. Keep short passes inline and merge a short tail with its neighbour. |
| 6 | `DM_VK_DESCRIPTOR_CAPS=1` | Log descriptor indexing features, table limits, descriptor buffer eligibility and alignment. The probe alone leaves device creation and descriptor bindings unchanged. |
| 7 | `DM_VK_DESCRIPTOR_BUFFER=1` | Request `VK_EXT_descriptor_buffer` on eligible Vulkan 1.3 devices. Use a 1 MiB arena per active slot for two-stage graphics draws with image/sampler and registered uniform buffers. Bake dynamic offsets into addresses. Imported pools, unsupported descriptors, missing functions, failed variants and capacity limits keep ordinary sets. |
| 8 | `DM_VK_BINDLESS=1` | On capable indexing devices, reuse identical image and sampler arrays of 2–32 elements on set misses. Drawn texture blits use a 64-entry table of image/sampler pairs. A full table still accepts a hit. New pairs beyond capacity use a standard set. The game's shader ABI and profile-specific slot interpretation are unchanged. |

For example, compare step 3 alone with steps 3–5 using the same recorder configuration. Use `DM_LOG_FPS=1` for diagnostic runs. Inspect the transfer, secondary and descriptor counters alongside the native frame times. Transfer analysis needs already published records on both sides. Keep queue batching fixed between runs. A cold descriptor buffer run may build an extra pipeline, and collecting complete writes can cost more than memoized sets. Compare cold and warm runs separately.

The host tests in `test_vk_dq` and `test_vk_descriptor_paths` use simulated driver entry points. The shader check uses the NDK's `glslc` and `spirv-val`. On a future device run, first check a debug build with Vulkan validation enabled, then compare images, guest progress, frame times, latency, memory and thermal state without validation. Include a large pass, an early split, overlay/present overlap, a scene with changing texture bindings, and a driver without the optional extensions.

## Android power optimizations

All three optimizations are enabled by default when their prerequisites are met. To disable one, set its value to `0` in the data pack's `env.txt` and restart. Removing the entry or setting it to `1` restores the default on restart. These switches preserve the SGSR setting, replay mode, frame target, refresh request, frame generation, resolution, filter and game clock.

| Default | Eligible work | Limits and checks |
| --- | --- | --- |
| `DM_VK_DQ_ADAPTIVE_SPIN=1` | With `DM_VK_MT_REPLAY=1`, two consecutive waits that reached the sleep path and took at least 100 µs start reducing the 50 µs spin budget. Further long waits halve it down to 3.125 µs. | A hit or short wait resets the budget. The next wait after every 16 long waits uses the full budget. `DM_VK_DQ_SPIN=1` overrides this option. Check recorder spin time, sleep count and drain latency. Waking a sleeping thread can delay a short burst. |
| `DM_VK_LETTERBOX_CLEAR=1` | A plain blit with an active overlay clears up to four uncovered strips inside that pass. This removes a full-target transfer clear and its write barrier. | Full coverage, SGSR and frames without an overlay retain their paths. Compare odd margins, the gamepad band, rotated output and generated frames. A driver with a fast full clear may gain little or regress. |
| `DM_VK_SR_ROTATE=1` | When SGSR is active, rotate the game and overlay vertices into the swapchain to skip a full-screen copy. Requires a 90° or 270° pre-transform, a full source, 8-bit RGBA/BGRA UNORM input and output, and 2×, 3:2 or 4:3 scaling on both axes. | Check the SGSR log for `fused rotation 90` or `-90`. Zero means no fusion. Check both orientations, overlay edges, frame generation, the pause menu and switching SGSR off and back on. Test sRGB and crops for fallback. |

`test_vk_dq` checks the budgets and command order. `test_vk_present_commands` checks blit coverage, SGSR target selection and sprite edge coverage. `test_vk_present_timing` checks alternating original and generated frames. For later power comparisons keep the scene, brightness, driver, refresh, frame generation and thermal starting point fixed. Alternate disabled and default runs in ABBA order, varying one setting at a time. Check image equality, actual FPS, P95/P99 frame times and energy per presented frame. Spin duration, cleared area and logical image traffic alone cannot establish a battery saving.

A local arm64 macOS check used the recorder from `test_vk_dq` with stub driver calls, `DM_VK_DQ_BATCH=8` and 1,000 bursts per process. Each burst called `put_call` in order, drained at `vkEndCommandBuffer` and slept for 500 µs unless marked continuous. The table shows medians of four runs per setting in ABBA then BAAB order. CPU time includes both threads. The percentiles measure individual drains.

| Commands per burst | Process CPU time, fixed → adaptive | Recorder spin time | P95 drain time |
| --- | --- | --- | --- |
| 8 | 78.52 → 35.18 ms | 51.14 → 7.16 ms | 12 → 12 µs |
| 128 | 87.22 → 74.02 ms | 52.17 → 38.87 ms | 8 → 8 µs |
| 2,048 continuous | 180.33 → 179.65 ms | 47.14 → 46.52 ms | 1 → 1 µs |

The clearest benefit came from sparse bursts. Continuous traffic showed little difference. A separate software Vulkan check with lavapipe matched all RGBA bytes in 64 pairs of pre-overlay readbacks across UNORM and sRGB, vertical flips, both rendering paths and eight rectangles. These host checks leave Android driver cost and device power unmeasured.

For SGSR, a local lavapipe comparison used the previous two-pass shaders as the reference. It covered both quarter turns, vertical flips, translucent sprites, ramps, noise and checkerboards. Full-size cases included 720p and 1080p into 2560×1440 on a 3168×1440 target and 720p into 1920×1080 on a 2400×1080 target, at sharpness 0, 25 and 100. Of 1,968 image pairs, 504 used fused rotation. In those pairs 0.087% of pixels differed, by at most one 8-bit step per channel. The remaining pairs used the fallback and matched exactly. These are host results only. At 3168×1440 RGBA8, skipping the intermediate write and read removes 34.8 MiB of logical image traffic per fused frame. Compression, tile storage and caching affect actual memory traffic.

## Pull requests

A pull request needs at least one run on a real Android device by its author, named in its text (device, driver, game and version, commit, what was played, proof). Community testers only confirm a tested result. [CONTRIBUTING.md](../CONTRIBUTING.md) has the full rule; `.github/pull_request_template.md` asks for each item.

## Commit messages

[Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/), with commitlint's `config-conventional` types and limits:

```
<type>[(<scope>)][!]: <description>

[body, after one blank line]

[footers: Co-Authored-By: …, BREAKING CHANGE: <what breaks>]
```

- type: `feat`, `fix`, `perf`, `refactor`, `docs`, `test`, `build`, `ci`, `chore`, `style` or `revert`, lower case.
- scope: optional and free, the part touched: `vk`, `android`, `porter`, `gui`, `profile`, `status`, `release`…
- description: no full stop at the end; it may start with a capital (game and API names). Header, body and footer lines at most 100 characters (a lone URL may run longer).
- `!` before the `:` or a `BREAKING CHANGE:` footer marks a breaking change.

```
fix(vk): a transfer read where a run of rasterizer-discard draws ends (XC3 grass flicker)
feat(profile): Tales of Eternia Remastered playable on update 2.0.0 (v65536)
docs(status): bundle 8372959 ported Tales of Eternia Remastered from scratch
chore(release): version 0.1.1
```

`.githooks/commit-msg` refuses other messages (merges, reverts and `fixup!` commits from git pass). Turn it on once per clone:

```
git config core.hooksPath .githooks
```

The commits before 2026-10-28 predate the rule.

## nxnative

`nxnative/` started as a squashed git subtree of [seedds/nxnative](https://github.com/seedds/nxnative) (upstream 6034fca, 2026-10-24). Since 2026-10-29 it is our own fork: no `git subtree pull`, cherry-pick or merge from upstream, and the repository has no `upstream` remote (removed 2026-10-31): `origin` is the only one. Upstream's profiles are still a good reference when bringing up a game it has; read them on GitHub (`https://github.com/seedds/nxnative/tree/main/dm/games/<title ID>`) and write our own.

The Vulkan driver pipeline cache (`vk_pipeline_cache.bin` under `DM_ROOT`) now has a
versioned envelope containing the device, driver, API and UUID identity, a renderer
cache ABI, a bounded length and SHA-256 digest. A legacy raw cache is accepted only
when its first 32 bytes match Vulkan's version-one device and pipeline-cache UUID
header, then upgraded to the envelope on the next save even without new pipelines.
Legacy files have no digest or extended identity, so they retain only those older
compatibility checks until migration. Mismatched or corrupt envelopes start empty;
a driver rejection retries empty, and failure to create that cache is logged.
Pipeline creation marks the cache dirty even when its size stays unchanged. A
complete snapshot with the same size and SHA-256 as the last accepted load or
successful save skips publication. Besides the present timer, a save also starts on
a thread of its own after 64 new pipelines, at most once per gap: 15 s for every
whole 16 MB of cache (at least 15 s, at most 120 s), as each save rewrites the whole file.
Other saves use one fixed `.tmp` file under the
I/O lock, so the next write reuses an interrupted save's staging file. Publication
requires successful writes and synchronization; failed or incomplete snapshots and
pending legacy migrations remain eligible for retry. `DM_VK_NOPCACHE` still means
start empty, while allowing newly built pipelines to be saved. Bump `PCACHE_ABI`
when changing the renderer's persistent cache contract.

The replay statistics printed every 600 presents include cumulative descriptor
sets reused, new sets and `key arena bypasses`. A bypass counts each otherwise
cacheable miss whose owned key does not fit in the current submission's bounded
arena. Existing entries can still hit after exhaustion. Tracing, explicitly
disabled caching and oversized keys do not increment this counter. The arena
resets each submission; the counter remains cumulative for the host process.

## Pause menu and system keyboard

`python -m porter port <folder>` packages `org.nx2a.KeyboardExternalActivity`, its Unicode keyboard and an additional Material 3 pause drawer by default (`--native-keyboard`). In immersive mode, swipe quickly right with one finger from the leftmost 18 dp to open the drawer. The menu button, Android Back and a controller's Home/Menu key open the original pause panel. Its **Exit game** button requires two taps. A different control or a controller key cancels confirmation. Visible controls keep their touch targets. The edge strip takes priority over the floating half-screen stick, which can still start anywhere else in its usual area. Touches that already belong to the game keep reaching it until a menu swipe is confirmed. In the drawer, under **Style → Menu theme**, select **System**, **Light** or **Dark**. The choice is remembered per installed app. The layout editor and save picker still use the C overlay and return to the panel or drawer that opened them.

In games with `DM_LAN=1`, open the original pause panel for **LAN**. The swipe drawer keeps its four tabs. When Local Play is on, the game runs while the menu is open. Save export and the save picker still pause the game.

**Game → Mode** offers Handheld and Docked. Profiles with `DM_OPMODE_LOCK=1` hide this setting in both menus and keep the profile's mode. Otherwise, settings and checkpoints keep their saved operation mode on upgrade. A former Vela 1080p selection returns to Handheld. Super resolution still applies SGSR on the GPU independently of FG2 or LSFG.

The Gradle project at `nxnative/dm/android/compose/` builds and shrinks the Android UI with R8. The pause-menu JNI declarations and the existing keyboard, driver and checkpoint callbacks keep their JVM names. Look in the port build's `android/compose/build/outputs/mapping/release/` for the R8 mapping and configuration. The Android resource APK is then combined with the port's native libraries and signed with the player's existing key. An older installed APK needs a new APK from `porter port` to receive the Compose drawer because `porter host` replaces only the native library.

Use `--no-external-display` for the single-screen `org.nx2a.GameActivity`, or use `--no-native-keyboard` for the controller keyboard with `org.nx2a.ExternalActivity`. Both external-display activities keep the swipe drawer on the phone when a display connects or disconnects. A `--no-external-display --no-native-keyboard` APK remains code-less and uses the C menu. Installation and save requests resolve the installed package's launcher activity.

### Per-build engine limits

Use `--fps60` on a normal port to enable the [per-build FPS choices](../README.md). Install a matching APK and data pack. Archived `--export-preset` builds keep their existing restrictions. A port with no matching review or a rejected Warehouse file keeps the original profile. The port log reports which path ran.

Each `nxnative/dm/games/<title ID>/fps_modes.tsv` row holds the full lowercase main Build ID, timing method, increasing comma-separated engine rates, total write rows, auxiliary variable count, Warehouse SHA-256 or `-`, and any `offset:original_word` pairs. Use tabs between fields. The digest covers UTF-8 text after removing carriage returns and stripping outer whitespace. Keep the source YAML outside the repository. Review both original instructions for every address pair. Use `fixed` for a 60 Hz simulation, `elapsed` for a frame-step adapter with `elapsed_frame_step on`, and `warehouse` for the reviewed memory writes. Keep the two counts at zero for fixed and elapsed builds.

For paired fixed-step tables, use `interval` with rates `30,60`, two rows, zero variables and `-` for the digest. Append the main offsets of the integer render interval and floating-point animation step, followed by the number of modes. Both arrays must start at one after rewriting and lie outside executable text. The host checks every mode before using either array.

An Android profile with `fps_locks.tsv` gets a menu from the rows for each registered main build. A separate `fps_modes.tsv` entry takes precedence for its build. With only whole-tick interval rows the menu offers 30 and 60 FPS. With an independent limiter it also offers 40 and 45. These paths work offline. For the X9U game versions, select the matching update on a normal port, for example `python -m porter port <folder> --version v327680 --fps60` for Fire Emblem Three Houses 1.2.0. Keep `--export-preset x9u` for reproducing the archived settings.

Run `python -m unittest tests.test_fpslocker_rates tests.test_overlay_layout tests.test_vk_present_timing` to exercise conversion, both NSO layouts, live switching, interpolation and display limits with synthetic data. When device validation is scheduled, compare game time against wall time in the same scene at each rate, include movie transitions, check both real and displayed FPS, and check the frame-time budget after changing the interpolation backend.

### LSFG 4.0 on Vulkan (local build)

The normal Android Vulkan build compiles the bundled DXBC translator with the NDK's C++17 compiler and links the C++ runtime statically into `libdmhost.so`. No additional downloads or shared libraries are needed. A host update suffices for an APK that already has the LSFG 2× menu and importer. Both packaging paths include the [LSFG notices](../nxnative/dm/android/apk/lsfg4-NOTICE.txt).

For private use, put the supported Lossless Scaling 3.3.0.0 DLL at `tools/lsfg/Lossless.dll` (ignored by Git). The packagers verify its file digest before adding it as `assets/lsfg/Lossless.dll`. Without the local file, a new APK has no default and a host update preserves any existing default. Driver-only updates preserve the APK's assets. Pass `--no-lsfg-dll` to `porter port`, `porter host`, `mkapk.py --lib dmhost` or `apkdriver.py --host` to exclude the DLL even when an old APK contains it. Use this option for packages intended for others. The DLL is extractable from the signed APK.

Use `python -m unittest discover -s tests -p 'test_lsfg*.py'` for the resource reader, device requirements, graph, history and allocation retries. On a device, import your own DLL and check for `LSFG 4.0 SDR 2x (50% flow)` or `LSFG 3.1 Performance` in the log after enabling LSFG 2×. Check motion, HUD stability, pause/resume and size changes in the same scene. Measure sustained frame timing separately from initial pipeline creation.

On 2026-12-22 a standalone probe linked the Release LSFG objects (NDK r27c) and ran on an OPPO Find X9 Ultra, Android 17, system Adreno 840 driver `0x8034a038`. A checkerboard square moved 20 pixels per input. At both 1280×720 and 1920×1080 the measured midpoint center was within 0.05 pixels of the expected position for 4.0 (6/6 per size) and 0.15 pixels for 3.1 (4/4 per size). The probe skipped one midpoint, reset history and checked DLL removal and re-detection. This offscreen test used no game, APK, swapchain or NPU.

On the same device and driver, a separate Release probe used Android's asset manager to read the compressed DLL from a signed, uninstalled APK. It detected LSFG 4.0 and created the Vulkan pipelines and 1280×720 graph without extracting a DLL to `DM_ROOT`. This test covered asset loading and pipeline setup only.

On 2026-12-29, the local merge of `c9669c37` and `edb8b502` was tested on an OPPO Find X9 Ultra (PMA110, Android 17, Turnip Gen8 V41 `da3f9ea9b1`). A separate Release package (`org.nx2a.ot2.merge.test`, GameActivity, 2560×1440 virtual display) ran OCTOPATH TRAVELER II 1.1.1 (`0100A3501946E000`, main `0d9649011312f62e93f6a5673a09d7e9`, SDK `5bcf525f24eb28658a8d67ac27800d9b`). At the animated title screen the drawer switched to FG2 and the native menu switched it off and back to the bundled LSFG 4.0. Both generators reached 30 real and 60 displayed FPS in steady five-second samples at 1280×720. Off showed 30 FPS.

Cold restore initially rejected the audio renderer's guest event slot with `-EBADMSG`. After restoring the slot's event checks, the same checkpoint resumed at frame 2817. The corrected APK (SHA-256 prefix `72d8acadf7f0`) saved a new checkpoint and resumed at frame 3300 with Options selected. A game volume change made after restore survived a normal launch. This exercised system data only. Story saves and multiplayer were not tested on the device.

### X9U NPU frame generation (local prototype)

For NVN ports, `python -m porter port` automatically bundles the local Vela stage from `tools/vela-stage` in the checkout or `vela-stage` in the player toolchain folder, in that order. Pass `--vela-stage <stage>` to override the directory or `--no-vela-stage` to omit the payload. If neither directory exists, Porter reports that Vela frame generation is unavailable and continues. An incomplete stage fails validation. Direct `mkapk.py` builds with `--lib dmhost --game-mode-performance` also look in `tools/vela-stage` unless explicitly disabled. The default applies to packaging only. The player still chooses a frame generation mode in the game.

Use the output of BananaNative `68994943` with Vela `v0.35.0` (`e3938d5`). Set `SPIRV_TOOLS` to the bin directory of a recent SPIRV-Tools build with `SPV_QCOM_image_processing` support. The NDK r27c tools alone cannot process the block matching shader. Pass the directory containing `jniLibs/arm64-v8a` and `assets/vela/fg`, or the Gradle debug `android/app/build/intermediates` directory. To build a fresh stage with NDK r27c, run this from the BananaNative checkout with absolute input paths.

```sh
python scripts/build_vela_android.py --ndk "$ANDROID_NDK_HOME" \
    --qnn-sdk "$QNN_SDK_ROOT" --vulkan-headers "$PWD/dm/third_party/vulkan-headers" \
    --vela-provider "$VELA/provider" --runtime "$RUNTIME" --models "$SR_MODELS" \
    --mlfi-graph "$FG_MODELS/mlfi_fg2_192_s160_3lvl_u8.bin" --spirv-tools "$SPIRV_TOOLS" --out "$NEW_STAGE"
```

The builder reads `npu-layer/` beside `provider/`, the six QNN libraries under `$RUNTIME/lib` and the Package 40 SM8850 graphs. BananaNative's builder also checks six FSR 4 graphs in `$SR_MODELS`. The hardware APK takes seven libraries (including `libbanana_vela.so`) and 21 files under `assets/vela/fg`. Both modes use Balanced 2× timing. The packager skips the prediction, GFFE and SR assets. The separate Super resolution switch controls GPU scaling.

Use the original FG2 stage. Replace any stage extended with Universal SR before packaging. Rebuild the full APK to remove the old bridge, upscaling assets and drawer code. The host updater leaves the old drawer and SR assets in place. At startup the app removes the old upscaler's known files from its private cache.

The package check matches the bridge, the v81 graph digest and [20 hardware stage shader digests](../nxnative/dm/android/apk/vela_fg2_0350.sha256). The earlier 0.35.0 bridge without hardware support and the [0.32.1 bridge](../nxnative/dm/android/apk/vela_fg2_0321.sha256) each package 17 shaders. Use a fresh output directory. Some shaders have the same filename across releases but use different bindings. The two Edge Snap passes and eight pan modules now live under `fg/mlfi/`. Complete `98e436f7` and `966fb4c1` stages retain their single `fg/edge_snap480.spv` layout. Only FG2 assets are packaged from the multi-model stage. With a local hardware stage, `porter host` replaces all seven Vela libraries and the FG assets as a unit in APKs that already carry the bridge. A missing or older stage keeps the installed set. Use `porter host --no-vela-stage` to skip the upgrade. Rebuild the APK for the new Compose drawer or to add Vela to a port that omitted it.

Keep the original BananaNative stage intact. New APKs and Vela upgrades via `porter host` repair the FG2 array layouts of `pan_est_1.spv`, `pan_est_2.spv` and `pan_est_3.spv` in memory. The manifests above describe the upstream files. [The packager](../nxnative/dm/android/apk/vela_stage.py) also accepts the exact repaired digest for each module. It rejects unknown or swapped files. Packaging the stage needs only Python. To verify the result with a current `spirv-val --target-env vulkan1.2`, extract the shaders from `assets/vela/fg/` in the finished APK.

Fast Hardware needs a Vulkan 1.3 driver supporting Qualcomm block matching. It does not load the FG2 graph. FG2 still requires SM8850 (HTP v81). On startup the game log reports the available Vela modes. Check the backend name on the first midpoint and the five-second frame counters to distinguish hardware interpolation from FG2 fallback.

Vela 0.32.1 and 0.35.0 leave HTP power management to the device by default. With `DM_VELA_POWER=1` the bridge requests core and HMX settings based on graph load and Android thermal status. Unsupported requests fall back to device policy. The host skips its own performance request on this stage. For older stages the host uses the optional headers under `tools/qairt/2.47.0.260601/include/QNN` or `$QNN_SDK_ROOT/include/QNN` to request streaming performance while interpolating. Pause, window loss and leaving NPU mode release that host request.

In **Game → Frame generation**, select **Off**, **LSFG 2×**, **MLFI FG2** or **Fast Hardware 2×**. FG2 packs consecutive game window images into a 192×112 input and generates a midpoint at the cropped window size. Both prior NPU presets migrate to FG2. Switching modes takes effect on resume and the choice persists on restart. LSFG uses the player's imported Lossless.dll or the private APK default. All modes use the existing **FPS limit** control. The host logs the first Vela midpoint size. Every 120 generated midpoints it reports mean pack time, time blocked on Vulkan fences within that stage, HTP lock wait, QNN graph execution and total bridge wall time. The post-inference GPU warp is submitted asynchronously. The latency stage from dequeue to swapchain acquisition includes NPU preparation on scheduled pairs. The five-second frame-generation log identifies the active backend, reports display feedback where available and counts still pairs as `idle` separately from missing history. The activity bridge also reports eligible pairs, generated frames, cuts, busy skips and graph calls every 120 inputs. A cut can produce a current-frame copy without a graph call. See the [FG2 validation plan and earlier X9U measurements](VELA_TODO.md).

#### FG2 timing and diagnostics

These are startup settings in the data pack's `env.txt`. Restart after changing them.

| Setting | Default | Effect |
|---|---:|---|
| `DM_VELA_FLOW` | 1 | Set to 0 for the 480×270 decoder alone. Edge Snap setup failure uses the same fallback. |
| `DM_VELA_PAN` | 1 | On 0.32.1 and 0.35.0, estimate camera motion before Edge Snap. Set to 0 to disable pan correction. Missing subgroup operations also disable it. |
| `DM_VELA_LOW_MOTION` | 0 | On 0.32.1 and 0.35.0, use the filtered grid. Mode 1 also measures native RGB changes. Mode 2 pauses on identical RGB or three consecutive pairs with dispersed one-level noise. |
| `DM_VELA_DISPATCH` | 0 | Keep serial four-thread FG. Plans 1, 2 and 3 select concurrent four-thread, concurrent two-thread and serial two-thread dispatch. `-1` selects plan 2. |
| `DM_VELA_POWER` | 0 | On 0.32.1 and 0.35.0, set to 1 for experimental thermal-aware QNN requests. |
| `DM_VK_FG_FIXED` | 1 | Use the usable output period on stable Vela pairs. Set to 0 for the previous adaptive timing, including on 120 Hz displays. |
| `DM_VK_FG_LEAD_120` | 1 | Allow half a refresh of rounding slack on fixed 30 → 60 FPS midpoints with recent 119–121 Hz Vulkan feedback. Set to 0 to compare fixed timing alone. |
| `DM_VK_FG_TRACE` | 0 | Log per-frame CPU, replay, queue, inference, GPU and display timing. Leave off for normal use and power measurements. |

Fixed timing follows the selected **output** FPS after the game and display
limits apply. On a supported profile, 40 → 80 FPS uses 12.5 ms per image
even if Android selects a 90 Hz mode. Changing the goal or the usable rate
restarts warmup. A sustained 20 FPS scene with a 60 FPS limit keeps its
measured half-interval of about 25 ms.

Save the `fgtrace` lines from a single process, then run
`python devtools/fg_trace.py game.log --csv frames.csv`. The CSV has one row
per presentation with times in nanoseconds. A generated image shares its game
ticket with the following original. The summary separates swapchains and
display rates, skips gaps in the sequence and reports the two interval
directions separately. The 1% low is the reciprocal of the mean of the
slowest 1% of positive intervals. Compare NVN-ready and queue-fill timing
alongside display feedback. A virtual display's advertised rate can differ
from the Vulkan clock. Missing feedback, pending GPU results at shutdown and
unavailable clock calibration are counted separately. A GPU completion time
of zero means unknown. Tracing adds logging overhead.

For a long pan, start with `four_or_more_midpoint` and `four_or_more_followup`.
Each counts gaps of at least four rounded refresh intervals that also exceed
the current pair budget. The first is original → generated, the second
generated → original. Only the first crosses a ticket boundary. Compare
`four_game_long` against `four_or_more_traced` (both NVN ready times) and
`four_handoff_grew` against `four_handoff_traced` (also both fill times).
The thresholds are half a refresh beyond two output periods for the game,
and half a refresh of additional ready-to-fill time for the handoff.

`pre_limit_wall` and `pre_cpu` run from the previous push to FPS tick entry
on the same producer. `guest` includes condition waits, sleep and yield.
`sync` measures blocking NVN sync calls. `pending` includes the job in flight
at enqueue. Compare the first and last job wait and work times with the
Vulkan `submit_span` and recorder wait. These intervals overlap. A counter
ending in `_over_refresh` flags an observation, not a cause. Older traces
still load and leave the additional CSV fields blank.

### Runtime checkpoints

For an NVN/Vulkan game, `python -m porter port <folder>` enables **Save checkpoint** and cold-start restore with the system keyboard in both the default external-display build and the single-screen build. Open the pause menu on the phone to save. On the next launch, the phone shows the restore choice even with an external display connected. A build outside the [checkpoint build list](../nxnative/dm/games/checkpoint_builds.tsv) uses the experimental path bound to the exact main Build ID in the pack. Startup checks the installed build and guest layout before offering the action. Use `--no-field-checkpoint` to opt out. `--field-checkpoint` explicitly requests the feature on an eligible port.

For an installed port with matching modules and a game profile in this checkout, `python -m porter host --package <package>` preserves its current checkpoint capability. Pass `--field-checkpoint` to enable it on an APK that already has the checkpoint UI, including for an unregistered checkpoint Build ID, or `--no-field-checkpoint` to disable it. Host updates replace the native library in the installed APK and retain its activity. External-display APKs built before checkpoint support need a new APK from `porter port` to get the phone dialogs. These flags do not change the data pack format. In the new startup dialog, **Start normally** preserves the checkpoint and **Delete checkpoint** explicitly clears it.

For log collection, failure diagnosis, and verification on a new game, see the runtime checkpoint onboarding guide. [English](CHECKPOINT_ONBOARDING.en.md) · [简体中文](CHECKPOINT_ONBOARDING.md)


JNI passes ordinary UTF-8 byte arrays, which preserve supplementary characters. The guest's minimum and maximum lengths are UTF-16 units, and native output truncation preserves complete UTF-8 code points. The guest passes its request-local minimum length to a host pthread and joins it. That worker attaches to the VM, looks up and calls the Java method, and detaches on its own pthread stack. The bridge caches method presence or absence for the activity class. When the optional method is absent, the guest uses the overlay keyboard after the worker exits.

Cancel, pause and destruction release waiting callers without accepting text. Requests are serialized, and a concurrent request is cancelled with a log line. The native dialog takes activity window focus, so the regular Android window-focus callback reports the transition to the guest. The bridge supports text entry. Additional guest keyboard modes and candidate/update callbacks are outside its scope.

Run the asset-free emulator contract probe with:

```sh
python tests/android/keyboard_smoke.py --sdk "$ANDROID_HOME" --ndk "$ANDROID_NDK_HOME" --serial emulator-5554 --out /tmp/nx2a-keyboard
```

It builds through the production APK packager, uses the real guest keyboard conversion and JNI bridge, and checks Unicode/UTF-16 output, minimum length, cancel, background/resume, repeated requests and bounded UTF-8 output. Add `--without-java` to verify the explicit opt-out fallback. The probe installs only `org.nx2a.keyboardtest` and uninstalls it afterward. Run it on a dedicated emulator. No game dump is needed. The probe covers the single-screen keyboard in the emulator.

### CPU descriptor readiness

`python -m unittest discover -s tests -p test_cpu_handle_readiness.py -v` executes the production tracking, deferred-coverage, live-switch and descriptor-preflight functions. It requires `host_cc.ubsan()` and defaults to UBSan; set `NX2A_TEST_SANITIZE=1` to also use ASan on a host with that runtime. A compiler without UBSan is reported as an explicit capability skip. The manual Android build runner and physical-device procedure are in `tests/vk_cpu_handle_readiness.md`. The runner only builds artifacts. Physical-driver behavior, real-game racy-read/cut/wait counts and timing remain separate validation.

For live A/B testing, use a `DM_CTL` env update with `DM_VK_CPU_READY=0`, then restore `DM_VK_CPU_READY=1`. Values take effect at a submission boundary. Disabling allows unsynchronized CPU descriptor reads; the default remains enabled.

## Runtime GLSLC shader preparation

Some NVN games compile shaders with their own GLSLC at startup (for example, Fire Emblem: Three Houses and Catherine: Full Body). The porter captures these outputs before the offline shader split. If the extraction already contains every complete `glslc_capture/*.glslc` output named by the profile, it reuses them without a device. Otherwise, connect an ARM64 Android device with USB debugging and configure `adb`, even when building without `--install`.

The capture builds a headless NVN host with null graphics, copies the rewritten modules and RomFS to a unique `/data/local/tmp/nx2a-glslc-*` directory, and runs the game's own compiler for up to 60 seconds. It uses fresh temporary saves, leaves installed apps alone, and removes its device directory afterward. Allow enough device space for an additional copy of the RomFS. Logs are in `<title ID>_build/logs/android_glslc.log` and `android_glslc_host.log`.

Incomplete captures leave previous outputs intact. Only the packed version can be captured with its rewritten modules; if another shader-source version needs a capture, port that version separately first. A provisional profile has no expected-output list, so any complete output permits a best-effort split; this does not prove complete shader coverage or game playability. Runtime compilers inside NRO modules are not detected by this preparation stage yet.

Regression tests: `python -m unittest discover -s tests -p test_glslc_capture.py`. For transport integration on a dedicated ARM64 emulator, run `python tests/android/glslc_smoke.py --ndk <NDK> --adb <adb> --serial emulator-<port> --out <scratch>`. This runs the production capture writer with synthetic compiler output through the real device deadline, transfer and publication path. It does not execute a commercial game's compiler or qualify gameplay.
