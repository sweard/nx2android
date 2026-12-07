# OCTOPATH TRAVELER II

## Game version

1.1.1 (`v131072`). Build IDs are in `game.tsv`.

## Frame rate

The archived export keeps the guest frame limit (`fps_target 0`). In 1.1.1 the game's Unreal `[Switch DeviceProfile]` sets `t.MaxFPS=30` in both `Majesty/Config/DefaultDeviceProfiles.ini` and `Majesty/Config/Switch/SwitchDeviceProfiles.ini`. Selecting 90 FPS in Android still leaves the game producing frames every 33.4 ms with that configuration.

On the X9U, an optional local Unreal patch pak overrides those two files using the installed game's copies, changing only `+CVars=t.MaxFPS=30` to `+CVars=t.MaxFPS=0` in the Switch profile. This lets the Android FPS menu pace native frames or the input to 2× frame generation. The game retains `rhi.syncinterval=2`. To revert this installation, exit the game and remove `RomFS/Majesty/Content/Paks/Majesty-NX2AFrameRate_P.pak` from the game's files directory.

## Tested devices

OPPO PMA110 (X9U), release host `7e2b1be`, Turnip. The 2026-12-04 archive reads installed export metadata; it is not a new gameplay qualification.

On 2026-12-07, the X9U ran the external-display APK on the phone screen with the local frame-pacing changes based on `de7c97b` and Turnip Mesa 27.0.0-devel (`2648b2059f`). With the patch pak and a 90 FPS limit, the title screen averaged 90.0 native FPS over 40 seconds with frame generation off. With 2× frame generation it averaged 45.0 native FPS over 40 seconds, with 89.5–90.0 FPS on display in five-second samples. At startup, changing the sync interval from 2 to 1 in a separate trial gave the same 11.1 ms median native frame time with frame generation off. Field and battle scenes remain unmeasured.

## Options

Use `porter port <folder> --export-preset x9u` for the archived export settings. User settings, saves and checkpoints are not profile inputs.

## Quirks and known issues

Keep the recorded guest address layout when updating an existing checkpoint-capable host. The shader description tables originate from [this fixed source revision](https://github.com/zFitness/nx2androidX/tree/e1e831abbc0751bd0e951d35529c65c033827305/nxnative/dm/games/0100A3501946E000); they contain metadata, not game assets. A full shader re-export from the player's dumps remains a separate check.
