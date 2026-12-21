"""Extend a BananaNative b13ff793 FG2 stage with Vela 0.32.1 Universal Balanced for Android."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
ANDROID = ROOT / 'nxnative/dm/android'


def verified(path, digest):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f'Unexpected Vela input: {path}')
    return data


def build(args, work):
    source = args.banana / 'dm/gfx/vk_android/vela'
    headers = args.banana / 'dm/third_party/vulkan-headers/include'
    vendor = work / 'vendor'
    for line in (source / 'provider-files.tsv').read_text().splitlines():
        digest, src, dst = line.split('\t')
        dest = vendor / dst
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(verified(args.vela / 'provider' / src, digest))
    subprocess.run(['git', 'apply', '-C1', source / 'provider.patch'], cwd=vendor, check=True)
    (work / 'vulkan').mkdir()
    (work / 'vulkan/vulkan.h').write_text('#include <vulkan/vulkan_core.h>\n')
    cxx = next((args.ndk / 'toolchains/llvm/prebuilt').glob('*/bin/aarch64-linux-android33-clang++'))
    lib = work / 'libbanana_vela.so'
    subprocess.run([cxx, '-std=c++20', '-O2', '-Wno-missing-field-initializers', '-fPIC',
                    '-shared', '-fvisibility=hidden', '-static-libstdc++', '-Wl,-z,max-page-size=16384',
                    '-Wl,--no-undefined', '-I', work, '-I', headers, '-I', args.qnn_sdk / 'include/QNN',
                    '-I', source, ANDROID / 'vela/npusr.cpp', '-ldl', '-llog', '-landroid', '-o', lib], check=True)

    dest = work / 'sr'
    dest.mkdir()
    compiler = next((args.ndk / 'shader-tools').glob('*/glslc'))
    for shader in ('pack_s2d4_fast', 'pyr_down', 'flow_coarse', 'flow_cand', 'flow_cand_fast',
                   'flow_lk_iter', 'unpack_temporal_d2s2', 'unpack_temporal_d2s3'):
        src = 'flow_cand' if shader == 'flow_cand_fast' else shader
        inp = args.vela / 'npu-layer/npusr/shaders' / (src + '.comp')
        out = dest / (shader + '.spv')
        subprocess.run([compiler, '--target-env=vulkan1.2', '-O', inp, '-o', out], check=True)
        spec = ['--set-spec-const-default-value', '0:1'] if src != shader else []
        subprocess.run([compiler.with_name('spirv-opt'), *spec, '--freeze-spec-const',
                        '--fold-spec-const-op-composite', '-O', out, '-o', out], check=True)
        subprocess.run([compiler.with_name('spirv-val'), '--target-env', 'vulkan1.2', out], check=True)
    manifest = ANDROID / 'apk/vela_sr_0321.sha256'
    for line in manifest.read_text().splitlines():
        digest, name = line.split()
        if name.endswith('.bin'):
            (dest / name).write_bytes(verified(args.graphs / name, digest))
        else:
            verified(dest / name, digest)
    shutil.copytree(dest, args.stage / 'assets/vela/sr', dirs_exist_ok=True)
    shutil.copy2(lib, args.stage / 'jniLibs/arm64-v8a' / lib.name)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('banana', 'vela', 'qnn-sdk', 'ndk', 'graphs', 'stage'):
        parser.add_argument('--' + name, type=lambda p: Path(p).resolve(), required=True)
    args = parser.parse_args()
    if not (args.stage / 'assets/vela/fg/mlfi/pan_est_7.spv').is_file():
        parser.error('--stage must be an existing Vela 0.32.1 FG2 stage')
    with tempfile.TemporaryDirectory() as tmp:
        build(args, Path(tmp))
