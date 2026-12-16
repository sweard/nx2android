"""Run the CPU WriteTexels path and the Vulkan staging queue against a byte oracle."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

from csrc import function

ROOT = Path(__file__).resolve().parents[1]
DM = ROOT / 'nxnative/dm'


@unittest.skipUnless(shutil.which('cc') and os.name != 'nt', 'requires a POSIX C compiler')
class WriteTexels(unittest.TestCase):
    def test_staged_copies_and_guest_storage(self):
        hle = (DM / 'gfx/nvn/hle_nvn.c').read_text()
        harness = Path(__file__).with_name('vk_write_texels.c').read_text()
        writers = [function(hle, prefix) for prefix in (
            'static int write_region_bl(', 'static void prepare_region(', 'static void write_texels(')]
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'test.c'
            src.write_text(harness.replace('/* PRODUCTION WRITERS */', '\n'.join(writers)))
            exe = Path(tmp) / 'test'
            args = ['cc', '-std=gnu11', '-O1', '-Wall', '-Werror', '-pthread']
            for folder in ('android', 'gfx/tex', 'gfx/nvn', 'gfx/nvn/include', 'third_party/vulkan-headers/include', 'third_party/zstd'):
                args.extend(['-I', str(DM / folder)])
            subprocess.run([*args, str(src), str(DM / 'gfx/tex/nvn_deswizzle.c'),
                            str(DM / 'gfx/nvn/nvn_tex.c'), str(DM / 'third_party/zstd/nx2a_zstd.c'),
                            '-o', str(exe)], check=True)
            env = os.environ.copy()
            env.pop('DM_VK_WT_COMPACT', None)
            subprocess.run([str(exe)], check=True, env=env)
            subprocess.run([str(exe)], check=True, env=dict(env, DM_VK_WT_COMPACT='0'))
            subprocess.run([str(exe)], check=True, env=dict(env, DM_VK_WT_COMPACT='1'))
