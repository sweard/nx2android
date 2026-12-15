"""Optional Vulkan descriptor paths with a host-side driver and real Vulkan headers."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

import csrc

DM = csrc.REPO / 'nxnative/dm'


@unittest.skipUnless(shutil.which('cc') and os.name != 'nt', 'POSIX C compiler required')
class DescriptorPaths(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory(prefix='vk-descriptors-')
        cls.addClassCleanup(folder.cleanup)
        d = Path(folder.name)
        header = csrc.read('nxnative/dm/android/gfx_vk.h')
        decl = csrc.between(header, '// ---- Vulkan entry points', 'extern char g_vk_driver')
        shader = csrc.between(header, '// ---- shaders (gfx_vk_shader.c)', 'vkshader_t *vk_shader(')
        (d / 'runtime.h').write_text(decl.replace('X(vkCreateAndroidSurfaceKHR)', '').replace(
            'X(vkGetAndroidHardwareBufferPropertiesANDROID)', '') + shader, encoding='utf-8')
        cls.exe = d / 'test'
        subprocess.run(['cc', '-std=gnu11', '-pthread', '-Wall', '-Wextra', '-Werror',
                        '-Wno-missing-field-initializers', '-Wno-unused-function', '-Wno-unused-parameter',
                        '-I', d, '-I', DM / 'third_party/vulkan-headers/include',
                        '-I', DM / 'gfx/nvn', '-I', DM / 'android',
                        csrc.REPO / 'tests/vk_descriptor_paths.c', '-o', cls.exe], check=True)

    def test_probe_and_missing_function(self):
        subprocess.run([self.exe, 'caps'], check=True, timeout=10)

    def test_dynamic_offsets_and_late_fallback(self):
        subprocess.run([self.exe, 'buffer'], check=True, timeout=10)

    def test_append_only_bindless_and_slot_reuse(self):
        subprocess.run([self.exe, 'table'], check=True, timeout=10)

    @unittest.skipUnless(shutil.which('glslc') and shutil.which('spirv-val'), 'SPIR-V tools required')
    def test_indexed_shader(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / 'shader.spv'
            subprocess.run(['glslc', '--target-env=vulkan1.1', '-O', DM / 'android/shaders/blitindexed.frag', '-o', out], check=True)
            subprocess.run(['spirv-val', '--target-env', 'vulkan1.1', out], check=True)
