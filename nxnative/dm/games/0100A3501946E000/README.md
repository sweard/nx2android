<!-- game facts: made by docs/gen_tables.py from android.tsv; edit android.tsv, not this block -->
# OCTOPATH TRAVELER II

![OCTOPATH TRAVELER II](../../../../docs/images/octopath-traveler-ii.jpg)

| | |
|---|---|
| Status | **playable** |
| Title ID | `0100A3501946E000` |
| Tested with nx2android | `v0.5.1` |
| Tested build and device | v131072 Lenovo Legion Y700 TB322FC (Snapdragon 8 Elite, Adreno 830, Android 16) |
| App package | `org.nx2a.octopathtraveler2` |

Read the profile's porting log in the comment header of [`android.tsv`](android.tsv). Back to the [games list](../../../../README.md#games).
<!-- end of the game facts -->
## Game version

- Update 1.1.1.
- The profile was checked with `v131072` (the `tested` row of android.tsv).

## Frame rate

- 60 fps (30 on Switch). The game limits itself to 30; the profile raises the engine's limit to 60. Story scenes, walking and battles hold 60 on the tested device, with a few dropped frames.

## Tested devices

| Device | GPU | Vulkan driver | Game version | nx2android | Result |
|---|---|---|---|---|---|
| Lenovo Legion Y700 (TB322FC) | Adreno 830 | system | 1.1.1 (v131072) | `v0.5.1` | plays: the settings, the title, the Castti and Hikari prologues, the first battle, a save loaded after a restart, docked and handheld |

## Options

- None: the default options work.

## Quirks and known issues

- The menu (X) does not open on Castti's ship at the start of her story. This is the game's own lock: it opens later in the story.
- Continue on the title stays closed until the game writes its first story save.
- Bright flashes and colour splits in battle (hits, Break) and the moving cloud shadows on the desert are the game's own effects.

## Archived X9U export

### Frame rate

The archived export keeps the guest frame limit (`fps_target 0`). In 1.1.1 the game's Unreal `[Switch DeviceProfile]` sets `t.MaxFPS=30` in both `Majesty/Config/DefaultDeviceProfiles.ini` and `Majesty/Config/Switch/SwitchDeviceProfiles.ini`. Selecting 90 FPS in Android still leaves the game producing frames every 33.4 ms with that configuration.

On the X9U, an optional local Unreal patch pak overrides those two files using the installed game's copies, changing only `+CVars=t.MaxFPS=30` to `+CVars=t.MaxFPS=0` in the Switch profile. This lets the Android FPS menu pace native frames or the input to 2× frame generation. The game retains `rhi.syncinterval=2`. To revert this installation, exit the game and remove `RomFS/Majesty/Content/Paks/Majesty-NX2AFrameRate_P.pak` from the game's files directory.

### Tested device

On 2026-12-22 both pause menus cycled between Handheld and Docked on the X9U virtual display. FG2 and LSFG 2× each generated frames in the animated title. An older Vela 1080p selection now opens in Handheld. The separate Super resolution switch still controls SGSR.

OPPO PMA110 (X9U), release host `7e2b1be`, Turnip. The 2026-12-04 archive reads installed export metadata; it is not a new gameplay qualification.

On 2026-12-07, the X9U ran the external-display APK on the phone screen with the local frame-pacing changes based on `de7c97b` and Turnip Mesa 27.0.0-devel (`2648b2059f`). With the patch pak and a 90 FPS limit, the title screen averaged 90.0 native FPS over 40 seconds with frame generation off. With 2× frame generation it averaged 45.0 native FPS over 40 seconds, with 89.5–90.0 FPS on display in five-second samples. At startup, changing the sync interval from 2 to 1 in a separate trial gave the same 11.1 ms median native frame time with frame generation off. Field and battle scenes remain unmeasured.

### Export

Use `porter port <folder> --export-preset x9u` for the archived export settings. User settings, saves and checkpoints are not profile inputs.

### Compatibility

Keep the recorded guest address layout when updating an existing checkpoint-capable host. The shader description tables originate from [this fixed source revision](https://github.com/zFitness/nx2androidX/tree/e1e831abbc0751bd0e951d35529c65c033827305/nxnative/dm/games/0100A3501946E000); they contain metadata, not game assets. A full shader re-export from the player's dumps remains a separate check.
