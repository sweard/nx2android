<!-- game facts: made by docs/gen_tables.py from android.tsv; edit android.tsv, not this block -->
# The Legend of Zelda: Tears of the Kingdom

![The Legend of Zelda: Tears of the Kingdom](../../../../docs/images/the-legend-of-zelda-tears-of-the-kingdom.jpg)

| | |
|---|---|
| Status | **experimental** |
| Title ID | `0100F2C0115B6000` |
| Tested with nx2android | `v0.3.0` |
| Tested build and device | v720896 Lenovo Legion Y700 TB322FC (Snapdragon 8 Elite, Adreno 830, Android 16) |
| App package | `org.nx2a.zeldatearsofthekingdom` |
| Vulkan driver | Turnip: the port packs Mesa's Turnip driver when the porter finds it (`vulkan_driver turnip`) |

The profile sets these for you (`android.tsv`); a player changes the pause menu ones in the game, and the env rows in the data pack's `env.txt`:

| Row | What it does |
|---|---|
| `docked=0` | pause menu default on first launch: docked mode (1) or handheld mode (0) |
| `DM_VK_FDZ=0` | no fragment-depth variants: draws that test a depth buffer a fragment shader wrote through `gl_FragDepth` (in the last two presents) normally get a variant of … |
| `DM_NVN_ASYNC=1` | asynchronous replay: submissions and presents run on a replay thread, syncs wait for the job's replay and then its GPU fence |
| `DM_PIN_REPLAY=prime` | pin the replay thread to fast cores: 0 = no, "prime" = the fastest core, "need" = the fastest core only while the replay is slow, other values = the big cores |

Read the profile's porting log in the comment header of [`android.tsv`](android.tsv). Back to the [games list](../../../../README.md#games).
<!-- end of the game facts -->

## Game version

- Update 1.4.3.
- The profile was checked with `v720896` (the `tested` row of android.tsv).

## Frame rate

- 30 fps, 60 in caves and shrines.
- On the X9U at 90 Hz, the `x9u` export preset records Vulkan commands on a separate thread. In the Emergency Shelter (1.4.3, docked 1080p, SGSR, fixed camera, 30 seconds per backend), NPU 2× went from 39.45 to 44.99 real frames/s entering the presenter and from 78.88 to 88.31 frames/s on screen. LSFG 2× went from 38.83 to 42.56 real frames/s and from 77.63 to 84.31 frames/s on screen. With the same 45 FPS game step and interpolation bypassed, the original settings delivered 44.74 frames/s on screen.
- X9U Emergency Shelter, 320×180 Vela graph, 1920×1080 window, SGSR to 2560×1440 and 50% sharpness. Three 60-second samples from in-game display feedback averaged 40.3 FPS with the original NPU path, 50.7 FPS with an adaptive HTP performance request, and 58.9 FPS after also starting inference before swapchain acquisition. QNN graph execution averaged 13.42, 4.92 and 4.94 ms per generated midpoint, respectively. The final GPU fence wait averaged 3.16 ms and includes queued work on the graphics queue.

## Tested devices

| Device | GPU | Vulkan driver | Game version | nx2android | Result |
|---|---|---|---|---|---|
| Lenovo Legion Y700 TB322FC (Snapdragon 8 Elite, Adreno 830, Android 16) | Adreno 830 | Turnip | 1.4.3 (v720896) | `v0.3.0` | experimental |
| OPPO Find X9 Ultra (SM8850, Android 17) | Adreno 840 | Turnip Mesa 27.0.0-devel `2648b2059f` | 1.4.3 (v720896) | Local Vela prototype on `c939a66f` | Emergency Shelter, docked, 60 FPS limit. Over 60 seconds per backend in the same view, optimized Vela averaged 29.4 real / 58.9 total FPS on display. LSFG averaged 29.4 real / 58.9 total FPS. |
| OPPO Find X9 Ultra (SM8850, Android 17) | Adreno 840 | Turnip Mesa 26.3.0-devel `9c7e022677` | 1.4.3 (v720896) | Local Vela v0.25.1 (Package 40) build on `31799d58` | In-place update of the release APK. In the same fixed Emergency Shelter view at 90 Hz (docked, SGSR, 50% sharpness), Ultra Fast averaged 43.6 real / 87.0 total FPS on display and Quality averaged 44.2 / 88.0 over 30 seconds each. Mean QNN graph execution per generated frame was 2.79 ms and 4.07 ms, respectively. |

## Options

- Smoothest with a Turnip Vulkan driver.
- The Game tab offers Super resolution and Sharpness. LSFG frame generation requires a compatible Lossless.dll. X9U builds packaged with the optional Vela provider offer **RIFE Ultra Fast** and **RIFE Quality** for NPU 2×. In the earlier docked Emergency Shelter test, MLFI and LSFG both generated 1920×1080 frames, which SGSR scaled to 2560×1440 at 50% sharpness.

## Quirks and known issues

- **work in progress**: 60 fps in the open world.
