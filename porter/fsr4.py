"""Resolve the locally prepared FSR4 bundle for a supported Vulkan game build."""
import os
from pathlib import Path

from nxnative.dm.android.apk.fsr4_config import LIBRARIES, MAIN, TITLE
from porter import paths
from porter.upstream import BuildError


def runtime(title, main):
    if (title, main) != (TITLE, MAIN):
        return None
    override = os.environ.get('NX2A_FSR4_RUNTIME')
    root = Path(override) if override else paths.user_dir() / 'runtimes' / 'totk-fsr4'
    if not override and not root.exists():
        return None
    passes = root / 'fsr4/general/1080/performance'
    required = [root / 'lib' / name for name in LIBRARIES]
    required += [root / 'fsr4' / name for name in ('motion.spv', 'nf4_k1h.bin')]
    required += [passes / 'initializers.bin', *(passes / f'pass-{n:02}.spv' for n in range(29))]
    if (root / 'fsr4/fg').exists():
        required += [root / 'fsr4/fg' / name for name in (
            'mlfi_fused.bin', 'pack_mlfi_fused.spv', 'decode_mlfi_s1.spv', 'decode_mlfi_s3.spv', 'warp_mlfi.spv')]
    for file in required:
        if not file.is_file() or not file.stat().st_size:
            raise BuildError(f'Incomplete FSR4 runtime: {file}')
    return root
