# DRAGON QUEST III HD-2D Remake

## Game version

1.1.2 (`v262144`). Build IDs are in `game.tsv`.

## Frame rate

On a normal port, `--fps60` checks the [1.1.2 Warehouse file](https://github.com/masagrator/FPSLocker-Warehouse/blob/v4/SaltySD/plugins/FPSLocker/patches/01003E601E324000/A6BD61CFB142E663.yaml) for the exact main build. It sets the engine cap, VSync and dynamic resolution budget for 30, 40, 45 or 60 FPS. With 2× interpolation the corresponding output targets are 60, 80, 90 and 120 FPS. These choices await device validation.

The archived export keeps the guest frame limit (`fps_target 0`). No new FPS or allocator patch is enabled.

## Tested devices

OPPO PMA110 (X9U), release host `7e2b1be`, Turnip. The 2026-12-04 archive reads installed export metadata; it is not a new gameplay qualification.

## Options

Use `porter port <folder> --export-preset x9u` for the archived export settings. User settings, saves and checkpoints are not profile inputs.

## Quirks and known issues

Keep the recorded guest address layout when updating an existing checkpoint-capable host. The shader description tables originate from [this fixed source revision](https://github.com/zFitness/nx2androidX/tree/e1e831abbc0751bd0e951d35529c65c033827305/nxnative/dm/games/01003E601E324000); they contain metadata, not game assets. A full shader re-export from the player's dumps remains a separate check.
