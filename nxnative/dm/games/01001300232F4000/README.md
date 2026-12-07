<!-- game facts: made by docs/gen_tables.py from android.tsv; edit android.tsv, not this block -->
# OCTOPATH TRAVELER 0 (Chinese release)

![OCTOPATH TRAVELER 0 (Chinese release)](../../../../docs/images/octopath-traveler-0-chinese.jpg)

| | |
|---|---|
| Status | **playable** |
| Title ID | `01001300232F4000` |
| Tested with nx2android | `v0.4.0` |
| Tested build and device | v327680 Xiaomi 23117RK66C (Android 16) |
| App package | `org.nx2a.t01001300232f4000` |
| Needs | a GPU that reads BC-compressed textures (Adreno, Xclipse; not Mali or PowerVR) |

Read the profile's porting log in the comment header of [`android.tsv`](android.tsv). Back to the [games list](../../../../README.md#games).
<!-- end of the game facts -->

## Game version

- Updates 1.0.4 (v262144) and 1.0.5 (v327680).
- The Chinese and Korean release.

## Frame rate

- 60 fps.

An optional Unreal configuration mod for 1.0.4 releases the engine MaxFPS setting, both FrameRateLimit settings and the Switch sync interval so the Android FPS menu can pace the game. Supply the original files listed in `unreal_fps.tsv`, extracted with their paths intact from this version's base pak. From the repository root run:

```sh
python devtools/unreal_fps_mod.py 01001300232F4000 EXTRACTED_ROOT MOD_DIRECTORY
```

For an installed port, exit the game and copy the generated pak from the mod's `romfs` tree to the same relative path under the device's `files/RomFS`. Remove that added pak to revert. The generator verifies the original INI hashes before writing. On 2026-12-07, OPPO PMA110 (X9U), release host `de7c97b-dirty` (pacing changes in `1425b18`), Turnip 27.0.0-devel (`2648b2059f`). The title screen averaged 90 native FPS over the last 600 frames at the 90 FPS setting. With 2× generation, five-second samples measured 44.7–45.0 real and 87.7–89.9 total FPS. These samples cover startup only.

## Tested devices

| Device | GPU | Vulkan driver | Game version | nx2android | Result |
|---|---|---|---|---|---|
| Xiaomi 23117RK66C (Android 16) | not recorded | not recorded | 1.0.5 (v327680) | `v0.4.0` | playable |
| OPPO Find X9 Ultra PMA110 (Android 17) | Adreno 840 | Turnip Mesa 27.0.0-devel (git-2648b2059f) | 1.0.4 (v262144) | `242fed9` | character creation and the opening village and cathedral scenes in Simplified Chinese |

## Options

- Port with Game language: Chinese (Simplified) (`--language zh-Hans`).

## Quirks and known issues

- Not recorded.
