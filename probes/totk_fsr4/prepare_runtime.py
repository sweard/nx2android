"""Prepare the local FSR4 runtime consumed by regular Tears of the Kingdom ports."""
import argparse
from pathlib import Path
import shutil
import sys
import tempfile

from build import QNN_LIBRARIES, REPO, build_bridge, prepare_bridge, prepare_payload

sys.path.insert(0, str(REPO))
from porter import paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('bridge-ndk', 'vulkan-headers', 'vela-provider', 'qnn-sdk', 'qnn-runtime'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--framegen-model', type=Path)
    parser.add_argument('--vela-framegen-shaders', type=Path)
    parser.add_argument('--out', type=Path, default=paths.user_dir() / 'runtimes/totk-fsr4')
    args = parser.parse_args()
    if bool(args.framegen_model) != bool(args.vela_framegen_shaders):
        parser.error('Frame generation needs both --framegen-model and --vela-framegen-shaders')
    if args.out.exists():
        parser.error(f'The output already exists: {args.out}')
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.out.parent) as temporary:
        work = Path(temporary)
        source, bundle = work / 'source', work / 'bundle'
        libs = bundle / 'lib'
        libs.mkdir(parents=True)
        prepare_bridge(source, args.vela_provider)
        glslc = build_bridge(source, libs, args, probe=False)
        for name in QNN_LIBRARIES:
            shutil.copyfile(args.qnn_runtime / name, libs / name)
        prepare_payload(bundle / 'fsr4', args, glslc)
        bundle.rename(args.out)
    print(args.out)


if __name__ == '__main__':
    main()
