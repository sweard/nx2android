"""Resolve the locally prepared FSR4 bundle for a supported Vulkan game build."""
import os
from pathlib import Path

from nxnative.dm.adapters.totk_fsr4.fsr4_profile import MAIN, PAYLOAD_FILES, TITLE, supports_build
from nxnative.dm.android.apk.fsr4_config import LIBRARIES
from porter import paths
from porter.upstream import BuildError


def runtime(title, main):
    if not supports_build(title, main):
        return None
    override = os.environ.get('NX2A_FSR4_RUNTIME')
    root = Path(override) if override else paths.user_dir() / 'runtimes' / 'totk-fsr4'
    if not override and not root.exists():
        return None
    required = [root / 'lib' / name for name in LIBRARIES]
    required += [root / 'fsr4' / name for name in PAYLOAD_FILES]
    for file in required:
        if not file.is_file() or not file.stat().st_size:
            raise BuildError(f'Incomplete FSR4 runtime: {file}')
    return root
