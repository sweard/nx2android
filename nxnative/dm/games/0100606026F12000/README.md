<!-- game facts: made by docs/gen_tables.py from android.tsv; edit android.tsv, not this block -->
# Final Fantasy Resonance

![Final Fantasy Resonance](../../../../docs/images/final-fantasy-resonance.jpg)

| | |
|---|---|
| Status | **playable** |
| Title ID | `0100606026F12000` |
| Tested with nx2android | `v0.4.0` |
| Tested build and device | v65536 Lenovo Legion Y700 TB322FC (Snapdragon 8 Elite, Adreno 830, Android 16) |
| App package | `org.nx2a.finalfantasyresonance` |

Read the profile's porting log in the comment header of [`android.tsv`](android.tsv). Back to the [games list](../../../../README.md#games).
<!-- end of the game facts -->

## Game version

- Update 1.0.1.
- The profile was checked with `v65536` (the `tested` row of android.tsv).

## Frame rate

- 60 fps by default. For the Asian 1.0.1 release (title ID `0100B8A026F14000`), pass `--mod nxnative/dm/games/0100B8A026F14000/android_fps.pchtxt` to a regular Android port. The [build-specific patch](../0100B8A026F14000/android_fps.pchtxt) clears the cap the game sets at startup. On an OPPO PMA110 (X9U, Adreno 840, Turnip 27.0.0-devel `2648b2059f`, release host with the pacing from `1425b18`), the opening ran at 60 and 90 native fps with those limits and about 120 uncapped. At 90 with 2× frame generation it rendered 45 real frames per second.

## Tested devices

| Device | GPU | Vulkan driver | Game version | nx2android | Result |
|---|---|---|---|---|---|
| Lenovo Legion Y700 TB322FC (Snapdragon 8 Elite, Adreno 830, Android 16) | Adreno 830 | not recorded | 1.0.1 (v65536) | `v0.4.0` | playable |

Asian release: tested on the Legion Y700 TB321FU (Adreno 750) with a Turnip Vulkan driver.

## Options

- Not recorded.

## Quirks and known issues

- Not recorded.
