"""Build the standalone FSR4 test APK from local, pinned dependencies."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
ADAPTER = REPO/'nxnative/dm/adapters/totk_fsr4'
BASE = '684e2e28fb4f0c6a8cc80f60f97f4dbe70224b7f'
TITLE = '0100F2C0115B6000'
PACKAGE = 'org.nx2a.zeldatearsofthekingdom.fsr4probe'
sys.path.insert(0, str(REPO/'nxnative/dm/android/apk'))
from fsr4_config import QNN_LIBRARIES
MODELS = ('nf4_k1h_360.bin', 'nf4_k1h.bin')
FG_MODEL_SHA256 = {
    '694dff1717361c451803ce18f1c69f3e8aebb20e07c35240a8323fb79af4e109',  # package 22 v81 480
    '95ef3e42c399821ed9e8aa6ee1f59c71a1c2de47540960f6689a4b89d4b57338',  # package 25 v81 320
}
FG_SHADERS = {
    'decode_mlfi_s1': '7c6948d65717319614cdd42e4cef70016e121769ab00023330ae5001a643ee0a',
    'decode_mlfi_s3': 'f77b9f6a23c524d1b105977f36a6c21cfdc6cee333073596eafd08f48ea96120',
    'warp_mlfi': 'd3f339e86dca6471542d90eea222c14cecc0ad72f2c77420672d9f1c5bc7f57f',
}


def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def apply_patches(source, *names):
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(source.parent))
    run('git', 'apply', '-C1', *((ADAPTER/name if (ADAPTER/name).is_file() else HERE/name) for name in names), cwd=source, env=env)


def prepare_host(source):
    source.mkdir()
    with subprocess.Popen(['git', 'archive', BASE, 'nxnative'], cwd=REPO, stdout=subprocess.PIPE) as archive:
        run('tar', '-xf', '-', '-C', source, stdin=archive.stdout)
        if archive.wait():
            raise RuntimeError(f'Could not export host base {BASE}')
    apply_patches(source, 'host.patch', 'apk.patch')
    apply_patches(source, 'settings.patch')
    apply_patches(source, 'framegen.patch', 'capture.patch')
    android = source/'nxnative/dm/android'
    shutil.copyfile(ADAPTER/'totk_fsr4.inc', android/'totk_fsr4.inc')
    shutil.copyfile(HERE/'totk_motion_probe.inc', android/'totk_motion_probe.inc')
    shutil.copyfile(ADAPTER/'game_fsr4.h', android/'totk_fsr4.h')
    return android


def prepare_bridge(source, vela):
    source.mkdir()
    for name in ('game_fsr4.cpp', 'game_fsr4.h', 'game_framegen.inc', 'vk_functions.inc', 'vulkan_htp_bridge.cpp'):
        shutil.copyfile((ADAPTER if name == 'game_fsr4.h' else HERE)/name, source/name)
    vendor = source/'vendor'
    for line in (HERE/'provider-files.tsv').read_text().splitlines():
        digest, original, relative = line.split('\t')
        data = (vela/original).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f'Vela provider revision mismatch in {original}')
        dest = vendor/relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    apply_patches(vendor, 'provider.patch')


def ndk_tool(ndk, location, name):
    binary = name + ('.exe' if sys.platform == 'win32' else '')
    return next((path for path in (ndk/location).glob(f'*/{binary}') if path.is_file()), None)


def build_bridge(source, out, args, *, probe=True):
    cxx = ndk_tool(args.bridge_ndk, 'toolchains/llvm/prebuilt', 'bin/aarch64-linux-android31-clang++')
    glslc = ndk_tool(args.bridge_ndk, 'shader-tools', 'glslc')
    if cxx is None or glslc is None:
        raise ValueError('The bridge NDK must provide the API 31 C++ driver and glslc')
    flags = ('-std=c++20', '-O2', '-Wno-missing-field-initializers', '-fPIC', '-shared',
             '-fvisibility=hidden', '-static-libstdc++', '-Wl,--no-undefined',
             '-I', args.vulkan_headers/'include', '-I', args.qnn_sdk/'include/QNN')
    run(cxx, *flags, source/'game_fsr4.cpp', '-ldl', '-llog', '-o', out/'libgame_fsr4.so')
    if probe:
        run(cxx, *flags, '-DBUILD_AS_APP', source/'vulkan_htp_bridge.cpp',
        '-landroid', '-ldl', '-llog', '-o', out/'libfsr4_bridge_probe.so')
    return glslc


def prepare_payload(payload, args, glslc):
    bundle = args.vela_provider/'vela_assets/fsr411/general/1080/performance'
    target = payload/'general/1080/performance'
    target.mkdir(parents=True)
    for file in sorted(bundle.glob('pass-*.spv')) + [bundle/'initializers.bin']:
        shutil.copyfile(file, target/file.name)
    shutil.copyfile(args.qnn_runtime/'nf4_k1h.bin', payload/'nf4_k1h.bin')
    run(glslc, '--target-env=vulkan1.3', '-O0', HERE/'motion.comp', '-o', payload/'motion.spv')
    if args.framegen_model:
        fg = payload/'fg'
        fg.mkdir()
        if hashlib.sha256(args.framegen_model.read_bytes()).hexdigest() not in FG_MODEL_SHA256:
            raise ValueError('Expected a supported Vela HTP v81 fused frame generation model')
        shutil.copyfile(args.framegen_model, fg/'mlfi_fused.bin')
        run(glslc, '--target-env=vulkan1.3', '-O', HERE/'framegen_pack.comp', '-o', fg/'pack_mlfi_fused.spv')
        for name, digest in FG_SHADERS.items():
            shader = args.vela_framegen_shaders/f'{name}.comp'
            if hashlib.sha256(shader.read_bytes()).hexdigest() != digest:
                raise ValueError(f'Vela frame generation source revision mismatch in {shader.name}')
            run(glslc, '--target-env=vulkan1.3', '-O', shader, '-o', fg/f'{name}.spv')


def package(android, host, args):
    files = args.pack_files
    apk = args.out/'TotkFsr4Probe.apk'
    cmd = [sys.executable, android/'apk/mkapk.py', host/'libdmhost.so', apk, args.signing_key,
           '--package', PACKAGE, '--label', 'TotK Scene Probe', '--lib', 'dmhost', '--landscape',
           '--version-name', '1.4.3-motion-probe', '--version-code', args.version_code,
           '--activity', 'org.nx2a.GameActivity', '--dex', files/'classes.dex']
    for file in sorted((files/'assets').rglob('*')):
        if file.is_file():
            cmd += ['--asset', f'{file.relative_to(files / "assets").as_posix()}={file}']
    libraries = sorted(p for p in host.glob('*.so') if p.name != 'libdmhost.so')
    libraries += [files/'lib/arm64-v8a/libvulkan_freedreno.so']
    libraries += [args.qnn_runtime/name for name in QNN_LIBRARIES]
    for lib in libraries:
        cmd += ['--extra-so', lib]
    for name in MODELS:
        cmd += ['--asset', f'npu/{name}={args.qnn_runtime / name}']
    run(*cmd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    names = ('out', 'host-ndk', 'bridge-ndk', 'vulkan-headers', 'vela-provider', 'qnn-sdk',
             'qnn-runtime', 'pack-files', 'signing-key')
    for name in names:
        parser.add_argument(f'--{name}', type=lambda value: Path(value).resolve(), required=True)
    parser.add_argument('--framegen-model', type=lambda value: Path(value).resolve())
    parser.add_argument('--vela-framegen-shaders', type=lambda value: Path(value).resolve())
    parser.add_argument('--version-code', default='720927')
    args = parser.parse_args()
    if bool(args.framegen_model) != bool(args.vela_framegen_shaders):
        parser.error('Frame generation needs both --framegen-model and --vela-framegen-shaders')
    args.out.mkdir(parents=True)
    android = prepare_host(args.out/'host-src')
    bridge = args.out/'bridge-src'
    prepare_bridge(bridge, args.vela_provider)
    host = args.out/'lib'
    run(sys.executable, android/'build.py', '--game', TITLE, '--ndk', args.host_ndk,
        '--out', host, '--lib', '--adrenotools', '--jobs', '8')
    glslc = build_bridge(bridge, host, args)
    prepare_payload(args.out/'fsr4', args, glslc)
    package(android, host, args)


if __name__ == '__main__':
    main()
