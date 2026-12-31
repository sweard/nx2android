#!/usr/bin/env python3
# A game profile's Android keys: dm/games/<id>/android.tsv (key <TAB> value, # comments), beside the profile's game.tsv. A profile without one has not been ported to Android.
# Keys (docs/ARCHITECTURE.md "Game profiles on Android"):
#   status       playable | wip (plays, but parts are missing: the game's README.md says which) | boots | experimental
#   tested       <version> <device>: what the status was checked on
#   package      the app's package name (default org.nx2a.t<title ID in lowercase>: a package name's parts start with a letter)
#   orientation  landscape (default) | any
#   requires     device features, separated by spaces: bcn (BC texture compression)
#   sysdata      system data titles the game reads from the console's firmware, 16-digit hex title IDs separated by spaces (0100000000000802: MiiModel, the Mii heads Mario Kart 8 Deluxe builds; 0100000000000811 and 0100000000000810: the shared fonts, standard and Nintendo extension; 0100000000000814, 0100000000000813 and 0100000000000812: simplified Chinese, traditional Chinese and Korean);
#                porter extracts each from the player's firmware dump (--firmware) into the data pack, and the host mounts it in place of its stand-in (the fonts: the host decodes them)
#   setting      <name>=<value>, one row each: the pause menu's defaults on first launch (overlay, rumble, docked, fps, sr: super resolution, sharpness: 0..100 by 25, opacity: 20..80 by 5, stick_zone: 1 half screen, display: 0 fit, 1 fill, 2 stretch, fps_target: 30 or 60 with env DM_FPS_CHOICE=1)
#   env          <KEY>=<VALUE>, one row each: host switches the game needs on Android (the data pack's env.txt)
#   vk_match_depth_extent  on | off (default): opt into the matching depth/stencil extent workaround on supported drivers
#   overlay      <tablet|phone> <control> <x> <y>: moves one control of that layout (dm/android/overlay_default.tsv) to x, y as fractions of the window
#   romfs        raw (default) | zstd: zstd puts the RomFS files that compress in the data pack as packed files (porter/romfs_pack.py), which the host reads back
#   romfs_list   yes (default) | no: the data pack holds a list of every RomFS directory (porter/romfs_list.py), from which the host answers listings and lookups instead of the file system with the
#                RomFS on the SD card (porter install --romfs-at sd; not used elsewhere). A file added to the RomFS on the device by hand is not seen; mods (porter --mod) are
# Usage: android_profile.py header <id> <out.h> (android_profile.h for the host: the gamepad layouts, written only when it changes); android_profile.py list;
#   android_profile.py <id> [<key>] (the profile's keys, or one key's value); android_profile.py theme <id> (the gamepad theme pack porter puts in the APK)
# From Python: import android_profile; p = android_profile.load(<id>) (None without android.tsv); p.status, p.package, p.settings, p.env, p.overlay_table();
#   android_profile.theme(<title ID>): the theme pack's folder (dm/android/themes/themes.tsv, else the ergo pack)
import os, re, sys
from pathlib import Path
from typing import NamedTuple

HERE = Path(__file__).resolve().parent
ANDROID = HERE.parent
sys.path.insert(0, str(ANDROID.parent / 'games'))
import game   # noqa: E402  (the profile folders, DM_GAMES_DIR included)
sys.path.insert(0, str(HERE))
import settings_registry   # noqa: E402  (nxnative/dm/settings.tsv: which switches a profile may set)

STATUS = ('playable', 'wip', 'boots', 'experimental')
SETTINGS = {'overlay': ('0', '1'), 'rumble': ('0', '1'), 'docked': ('0', '1'), 'fps': ('0', '1'), 'sr': ('0', '1'), 'stick_zone': ('0', '1'),   # the pause menu's settings (front_android.c settings_load)
            'framegen': ('0', '1'), 'framegen_target': ('60', '90', '0'),  # legacy defaults, reviewed rates are selected at runtime
            'display': ('0', '1', '2'),                                                             # Display: fit, fill, stretch (overlay_layout.h ov_fit)
            'opacity': tuple(str(v) for v in range(20, 81, 5)),                                    # the gamepad's, percent (overlay_layout.h OV_OPACITY_MIN..MAX)
            'fps_target': ('30', '60'),                                                            # the pause menu's Frame rate, where the profile has DM_FPS_CHOICE=1
            'sharpness': tuple(str(v) for v in range(0, 101, 25)),                                 # super resolution's, percent by 25
            'fps_rows': tuple(str(v) for v in range(32)), 'fps_pos': tuple('01234'), 'fps_colour': tuple('01234'),   # the frame rate counter's rows (a bit each: 1 FPS, 2 SOC, 4 BAT,
            'fps_outline': tuple('01234'), 'fps_size': tuple('0123')}                                               # 8 driver, 16 graph), corner, colour, outline and size (overlay_layout.h fpso_*)
REQUIRES = ('bcn',)
# pacing <preset>: the profile's frame-pacing policy in one row (docs/ARCHITECTURE.md, Frame pacing; nxnative/dm/host/dm_pacing.c reads the switches).
# Each preset is env rows the data pack's env.txt gets before the profile's own env rows; a profile may not also set one of them.
PACING = {
    'adaptive': [],                                         # the default: the profile's fps_target, the governor steps between 60, 40 and 30
    'steady': ['DM_ADAPTIVE_FPS=0'],                        # the profile's fps_target, no governor steps
    'fixed60': ['DM_FPS_TARGET=60', 'DM_ADAPTIVE_FPS=0'],   # held at 60 fps
    'fixed30': ['DM_FPS_TARGET=30', 'DM_ADAPTIVE_FPS=0'],   # held at 30 fps
    'game': ['DM_FPS_TARGET=0', 'DM_ADAPTIVE_FPS=0'],       # the game's own frame limit, no governor
}
KINDS = {'stick_l': 'OV_STICK_L', 'stick_r': 'OV_STICK_R', 'button': 'OV_BUTTON', 'dpad': 'OV_DPAD', 'menu': 'OV_MENU'}
SINGLE = ('status', 'tested', 'package', 'orientation', 'requires', 'sysdata', 'romfs', 'romfs_list', 'vulkan_driver',
          'vk_match_depth_extent', 'elapsed_frame_step', 'no_limit_fps_hold', 'no_limit_startup_refresh', 'pacing', 'readme_name', 'readme_image', 'readme_tag')
REPEAT = ('setting', 'env', 'overlay')


class ProfileError(Exception):
    pass


ENGINE_RATES = (30, 40, 45, 60, 90, 120)


class FpsReview(NamedTuple):
    build: str
    method: str
    rates: tuple
    rows: int
    variables: int
    digest: str
    sites: dict
    intervals: tuple = ()   # integer table, float table, render mode count


def fps_reviews(g):
    """Use exact build rows for both built-in engine limiters and explicit timing adapters."""
    table = g.dir / 'fps_modes.tsv'
    builds = {b.get('main') for b in g.builds().values()}
    locks = {}
    for bid, _, ptr, field, kind, copies, ptr2 in game.build_table(g, 'fps_locks.tsv'):
        if bid not in builds: continue
        if not (0 <= int(ptr, 0) < 2**64 and 0 <= int(field, 0) < 2**32 and
                0 <= int(ptr2, 0) < 2**32 and 1 <= int(copies, 0) <= 255):
            raise ProfileError(f'{g.id}: invalid FPS lock for {bid}')
        locks.setdefault(bid, []).append(kind)
    reviews = {}
    for bid, kinds in locks.items():
        # A whole-tick interval alone cannot express a fractional tick.
        # With an independent engine limiter, that limiter controls the intermediate rates.
        rates = (30, 60) if all(k == 'VSYNCS_I32' for k in kinds) else (30, 40, 45, 60)
        reviews[bid] = FpsReview(bid, 'locks', rates, len(kinds), 0, '-', {})
    if not table.is_file(): return reviews
    explicit = set()
    for line in table.read_text(encoding='utf-8').splitlines():
        if not line or line.startswith('#'): continue
        try:
            bid, method, choices, rows, variables, digest, *checks = line.split()
            rows, variables = int(rows), int(variables)
            rates = tuple(map(int, choices.split(',')))
            intervals = ()
            if method == 'interval':
                a, b, count = (int(s, 0) for s in checks)
                if (rates != (30, 60) or rows != 2 or variables or digest != '-' or
                        not 1 <= count <= 16 or abs(a - b) < 4 * count or
                        any(o <= 0 or o % 4 or o + 4 * count > 2**32 for o in (a, b))):
                    raise ValueError
                intervals, checks = (a, b, count), []
            sites = {int(off, 0): int(word, 16) for off, word in (s.split(':') for s in checks)}
            valid = (re.fullmatch('[0-9a-f]{32}', bid) and bid not in explicit and
                     rates == tuple(r for r in ENGINE_RATES if r in rates) and 60 in rates and
                     len(sites) == len(checks) and all(0 <= a < 2**32 and a % 4 == 0 and 0 <= w < 2**32 for a, w in sites.items()) and
                     (method == 'interval' or (method == 'warehouse' and re.fullmatch('[0-9a-f]{64}', digest) and
                       0 < rows <= 64 and 0 <= variables <= rows and bool(variables) == bool(sites) and len(sites) % 2 == 0) or
                      (digest == '-' and rows == variables == 0 and not sites and
                       ((method == 'elapsed' and max(rates) == 60) or (method == 'fixed' and rates == (60,))))))
        except ValueError:
            valid = False
        if not valid: raise ProfileError(f'{table}: invalid FPS review {line!r}')
        explicit.add(bid)
        reviews[bid] = FpsReview(bid, method, rates, rows, variables, digest, sites, intervals)
    # Derived profiles copy the table but replace the build rows with the selected version.
    return {bid: r for bid, r in reviews.items() if bid in builds}


def checkpoint_builds(title):
    builds = []
    table = ANDROID.parent / 'games/checkpoint_builds.tsv'
    for line in table.read_text(encoding='utf-8').splitlines():
        if not line or line.startswith('#'): continue
        game_id, build, _ = line.split('\t')
        if not re.fullmatch('[0-9a-f]{32}', build): raise ProfileError(f'{table}: invalid main build {build!r}')
        if game_id == title.upper(): builds.append(build)
    return builds


LAYOUTS = ('tablet', 'phone')
THEMES = ANDROID / 'themes'


def default_layout():   # [{'layout', 'name', 'kind', 'anchor', 'x', 'y', 'w', 'h', 'button', 'label'}]: the tablet rows, then the phone rows, in drawing order
    rows = []
    for line in (ANDROID / 'overlay_default.tsv').read_text(encoding='utf-8').splitlines():
        if not line.strip() or line.startswith('#'): continue
        c = line.split('\t')
        if len(c) != 10 or c[0] not in LAYOUTS or c[2] not in KINDS: raise ProfileError(f'overlay_default.tsv: bad row {line!r}')
        rows.append(dict(zip(('layout', 'name', 'kind', 'anchor', 'x', 'y', 'w', 'h', 'button'), c[:9]), label='' if c[9] == '~' else c[9]))
    names = [[r['name'] for r in rows if r['layout'] == lay] for lay in LAYOUTS]
    if names[0] != names[1]: raise ProfileError('overlay_default.tsv: the layouts must have the same controls in the same order (a press is kept by its control\'s index)')
    return rows


def theme(gid):
    """The gamepad's theme pack for a title ID: its folder under dm/android/themes (themes.tsv), the ergo pack for a game with no row"""
    for line in (THEMES / 'themes.tsv').read_text(encoding='utf-8').splitlines():
        c = line.split('\t')
        if len(c) >= 2 and not line.startswith('#') and c[0].upper() == str(gid).upper():
            if not (THEMES / c[1] / 'theme.tsv').is_file(): raise ProfileError(f'themes.tsv: {gid} has the pack {c[1]!r}, which has no theme.tsv')
            return THEMES / c[1]
    return THEMES / 'ergo'


class AndroidProfile:
    def __init__(self, g):
        self.game, self.id, self.path = g, g.id, g.dir / 'android.tsv'
        self.rows = []
        for n, line in enumerate(self.path.read_text(encoding='utf-8').splitlines(), 1):
            if not line.strip() or line.lstrip().startswith('#'): continue
            k, _, v = line.partition('\t'); k, v = k.strip(), v.strip()
            if k not in SINGLE + REPEAT: raise ProfileError(f'{self.path}:{n}: unknown key {k!r} (keys: {", ".join(SINGLE + REPEAT)})')
            if k in SINGLE and any(r[0] == k for r in self.rows): raise ProfileError(f'{self.path}:{n}: {k} given twice')
            self.rows.append((k, v))
        self.check()

    def get(self, key, default=''):
        return next((v for k, v in self.rows if k == key), default)

    def values(self, key):
        return [v for k, v in self.rows if k == key]

    @property
    def name(self): return self.game.get('name', self.id)
    @property
    def status(self): return self.get('status', 'experimental')
    @property
    def tested(self): return self.get('tested')
    @property
    def package(self): return self.get('package') or f'org.nx2a.t{self.id.lower()}'
    @property
    def landscape(self): return self.get('orientation', 'landscape') == 'landscape'
    @property
    def requires(self): return self.get('requires').split()
    @property
    def vulkan_driver(self): return self.get('vulkan_driver', 'system')   # tested driver. Port.select_driver chooses the library for a new APK.
    @property
    def sysdata(self): return [int(t, 16) for t in self.get('sysdata').split()]   # title IDs
    @property
    def romfs_zstd(self): return self.get('romfs', 'raw') == 'zstd'   # the data pack's RomFS compressed (porter/romfs_pack.py)

    @property
    def romfs_list(self): return self.get('romfs_list', 'yes') == 'yes'   # the data pack holds a list of the RomFS (porter/romfs_list.py)

    @property
    def settings(self):   # {'overlay': '1', ...}: the defaults the data pack's settings.txt starts with
        return dict(v.split('=', 1) for v in self.values('setting'))

    @property
    def pacing(self): return self.get('pacing', 'adaptive')
    @property
    def env(self):   # ['KEY=VALUE', ...]: the pacing preset's rows, then the profile's env rows
        return PACING.get(self.pacing, []) + self.values('env')

    def overlay_table(self):
        """The gamepad layouts: the default ones with this profile's moves (a moved control's x is a fraction of the window's width: its anchor, no offset)"""
        rows = default_layout(); by = {(r['layout'], r['name']): r for r in rows}
        for v in self.values('overlay'):
            c = v.split()
            by[c[0], c[1]].update(anchor=c[2], x='0', y=c[3])
        return rows

    def check(self):
        bad = []
        if self.status not in STATUS: bad.append(f'status {self.status!r}: one of {", ".join(STATUS)}')
        if not re.fullmatch(r'[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+', self.package): bad.append(f'package {self.package!r} is not a package name')
        if self.get('orientation', 'landscape') not in ('landscape', 'any'): bad.append('orientation: landscape or any')
        if self.get('romfs', 'raw') not in ('raw', 'zstd'): bad.append('romfs: raw or zstd')
        if self.get('romfs_list', 'yes') not in ('no', 'yes'): bad.append('romfs_list: no or yes')
        if self.vulkan_driver not in ('system', 'turnip'): bad.append('vulkan_driver: system or turnip')
        if self.get('vk_match_depth_extent', 'off') not in ('on', 'off'): bad.append('vk_match_depth_extent: on or off')
        if self.get('elapsed_frame_step', 'off') not in ('on', 'off'): bad.append('elapsed_frame_step: on or off')
        if self.get('no_limit_fps_hold', 'on') not in ('on', 'off'): bad.append('no_limit_fps_hold: on or off')
        if self.get('no_limit_startup_refresh', 'off') not in ('on', 'off', '120'): bad.append('no_limit_startup_refresh: on, off or 120')
        readme = [k for k in ('readme_image', 'readme_tag') if self.get(k)]
        if (readme or self.get('readme_name')) and len(readme) != 2: bad.append("readme_image and readme_tag go together (README.md's Games list and the game's own README.md, docs/gen_tables.py)")
        if self.get('readme_tag') and not re.fullmatch(r'v\d+\.\d+\.\d+', self.get('readme_tag')): bad.append(f"readme_tag {self.get('readme_tag')!r}: the nx2android version tested, v<major>.<minor>.<patch>")
        # only where the repository's docs are (a checkout, or a bundle, which carries docs/images): the AppImage's engine copy (porter/paths.py engine_copy) holds nxnative alone,
        # and refused every profile with an image there, so the AppImage stopped at start-up
        root = ANDROID.parents[2]
        if self.get('readme_image') and (root / 'docs').is_dir() and not (root / self.get('readme_image')).is_file(): bad.append(f"readme_image {self.get('readme_image')!r}: no such file in the repository")
        if self.pacing not in PACING: bad.append(f'pacing {self.pacing!r}: one of {", ".join(PACING)}')
        else:
            preset = {r.split('=', 1)[0] for r in PACING[self.pacing]}
            bad += [f'env {v!r}: pacing {self.pacing} sets {v.split("=", 1)[0]} already' for v in self.values('env') if v.split('=', 1)[0] in preset]
        bad += [f'requires {r!r}: one of {", ".join(REQUIRES)}' for r in self.requires if r not in REQUIRES]
        bad += [f'sysdata {t!r}: a 16-digit hex title ID' for t in self.get('sysdata').split() if not re.fullmatch(r'[0-9A-Fa-f]{16}', t)]
        for v in self.values('setting'):
            k, eq, val = v.partition('=')
            if not eq or k not in SETTINGS or val not in SETTINGS[k]: bad.append(f'setting {v!r}: ' + ', '.join(f'{n}={"|".join(vs)}' for n, vs in SETTINGS.items()))
        bad += [f'env {v!r}: KEY=VALUE' for v in self.values('env') if not re.fullmatch(r'[A-Z_][A-Z0-9_]*=.*', v)]
        bad += settings_registry.check_env(self.env, ('profile',), 'env ')   # a typo or a debug-only switch fails the port, not silently the game
        names = {r['name'] for r in default_layout()}
        for v in self.values('overlay'):
            c = v.split()
            if len(c) != 4 or c[0] not in LAYOUTS or c[1] not in names or not all(re.fullmatch(r'\d*\.?\d+', x) for x in c[2:]):
                bad.append(f'overlay {v!r}: <tablet|phone> <control> <x> <y>, control one of {", ".join(sorted(names))}')
        if bad: raise ProfileError(f'{self.path}: ' + '; '.join(bad))


def load(gid):
    """The Android profile of a game profile (a title ID or a folder), None when the game has no android.tsv"""
    g = game.load(gid)
    return AndroidProfile(g) if (g.dir / 'android.tsv').is_file() else None


def all_profiles():   # every game profile, with its Android profile or None
    return [(g, AndroidProfile(g) if (g.dir / 'android.tsv').is_file() else None) for g in game.all_games()]


def cfloat(s): return s + ('' if '.' in s else '.0') + 'f'


def header(p):
    """android_profile.h: the gamepad layouts as DM_AOV_TABLET and DM_AOV_PHONE (overlay_layout.h's OV_LAYOUTS), and what the profile says about itself"""
    rows = p.overlay_table() if p else default_layout()
    def table(lay):
        t = ',\n    '.join(f'{{{KINDS[r["kind"]]}, {cfloat(r["anchor"])}, {cfloat(r["x"])}, {cfloat(r["y"])}, {cfloat(r["w"])}, {cfloat(r["h"])}, '
                            f'{r["button"] if r["button"] != "-" else "0"}, "{r["label"]}", "{r["name"]}"}}' for r in rows if r['layout'] == lay)
        return t.replace(chr(10), ' ' + chr(92) + chr(10))
    src = f'dm/games/{p.id}/android.tsv and dm/android/overlay_default.tsv' if p else 'dm/android/overlay_default.tsv (the profile has no android.tsv)'
    match_depth_extent = int(p is not None and p.get('vk_match_depth_extent') == 'on')
    no_limit_disables_hold = int(p is not None and p.get('no_limit_fps_hold') == 'off')
    startup_refresh = p.get('no_limit_startup_refresh', 'off') if p else 'off'
    elapsed_step = int(p is not None and p.get('elapsed_frame_step') == 'on')
    policies = []
    for review in (fps_reviews(p.game) if p else {}).values():
        if review.method == 'elapsed' and not elapsed_step:
            raise ProfileError('elapsed FPS modes require elapsed_frame_step on')
        mask = sum(1 << ENGINE_RATES.index(r) for r in review.rates)
        a, b, count = review.intervals or (0, 0, 0)
        policies.append(f'{{"{review.build}", FPS_{review.method.upper()}, {mask}, {review.rows}, {review.variables}, {a:#x}, {b:#x}, {count}}}')
    policy = '#define DM_ANDROID_FPS_REVIEWS ' + ', '.join(policies) + '\n' if policies else ''
    return (f'// Generated by dm/android/tools/android_profile.py from {src}; do not edit\n#pragma once\n'
            f'{policy}'
            f'#define DM_ANDROID_NO_LIMIT_DISABLES_HOLD {no_limit_disables_hold}\n'
            f'#define DM_ANDROID_NO_LIMIT_STARTUP_REFRESH {int(startup_refresh != "off")}\n'
            f'#define DM_ANDROID_NO_LIMIT_PREFERRED_HZ {120 if startup_refresh == "120" else 0}\n'
            f'#define DM_ANDROID_ELAPSED_FRAME_STEP {elapsed_step}\n'
            f'#define DM_ANDROID_VK_MATCH_DEPTH_EXTENT {match_depth_extent}\n'
            f'#define DM_ANDROID_STATUS "{p.status if p else "none"}"\n#define DM_AOV_N {sum(r["layout"] == "tablet" for r in rows)}\n'
            f'#define DM_AOV_TABLET \\\n    {table("tablet")}\n#define DM_AOV_PHONE \\\n    {table("phone")}\n')


if __name__ == '__main__':
    a = sys.argv[1:]
    try:
        if len(a) == 3 and a[0] == 'header':
            out = Path(a[2]); g = game.load(a[1])
            text = header(AndroidProfile(g) if (g.dir / 'android.tsv').is_file() else None)
            out.parent.mkdir(parents=True, exist_ok=True)
            if not (out.exists() and out.read_text() == text):   # written only when it changes, as game.py's header: an unchanged header must not rebuild the host
                tmp = out.with_name(out.name + '.tmp'); tmp.write_text(text); tmp.replace(out)
        elif len(a) == 2 and a[0] == 'theme':
            print(theme(a[1]))
        elif a == ['list']:
            for g, p in all_profiles():
                if p: print(f'{g.id}\t{p.status}\t{p.package}\t{g.get("name", "")}')
        elif len(a) in (1, 2):
            p = load(a[0])
            if not p: sys.exit(f'{a[0]} has no android.tsv: not ported to Android')
            if len(a) == 2: print(getattr(p, a[1]) if a[1] in ('status', 'package', 'tested') else ' '.join(p.values(a[1])))
            else:
                for k, v in p.rows: print(f'{k}\t{v}')
        else:
            sys.exit('usage: android_profile.py header <id> <out.h> | list | theme <id> | <id> [<key>]')
    except ProfileError as e:
        sys.exit(f'[RED] {e}')
