"""Prepare the title-specific sources from the host being built, retaining its data root."""
from pathlib import Path
import os
import re
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent


def prepare(dm, destination):
    prefix = 'nxnative/dm/'
    patches = [HERE / name for name in ('host.patch', 'settings.patch', 'framegen.patch', 'framegen-menu.patch')]
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        files = {'android/gfx_vk_exec.c', 'android/overlay_theme.c'}
        for patch in patches:
            files.update(re.findall(r'^--- a/nxnative/dm/(.+)$', patch.read_text(), re.M))
        files.difference_update(('gfx/tests/t_fstep.c', 'settings.tsv'))
        for name in files:
            target = root / prefix / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(dm / name, target)
        for patch in patches:
            excludes = ['--exclude=' + prefix + name for name in ('gfx/tests/t_fstep.c', 'settings.tsv')]
            if patch.name == 'host.patch':
                excludes.append('--exclude=' + prefix + 'android/front_android.c')  # standalone private data root
            subprocess.run(['git', 'apply', '-C1', *excludes, str(patch)], cwd=root, check=True,
                           env={**os.environ, 'GIT_CEILING_DIRECTORIES': str(root.parent)})
        for name, target in [('totk_fsr4.inc', 'totk_fsr4.inc'),
                             ('game_fsr4.h', 'totk_fsr4.h')]:
            shutil.copyfile(HERE / name, root / prefix / 'android' / target)
            files.add('android/' + target)
        for name in files:
            dest = destination / name
            data = (root / prefix / name).read_bytes()
            if not dest.exists() or dest.read_bytes() != data:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
