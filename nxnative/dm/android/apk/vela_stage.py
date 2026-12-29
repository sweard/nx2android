"""Validate a matched Vela bridge and midpoint shader set for new APKs and host updates."""
import hashlib
import struct
from pathlib import Path

LIBRARIES = tuple('lib' + name + '.so' for name in
                  ('banana_vela', 'QnnHtp', 'QnnSystem', 'QnnHtpV81', 'QnnHtpV81Stub', 'QnnHtpV81Skel', 'QairtHtpV81Skel'))


# 0.32.1 and 0.35.0 share these three input modules. Their stage manifests
# pin the original hashes. Pin the APK bytes separately so repaired stages
# can also be packaged directly, without accepting another shader variant.
FIXED_PAN = {
    'pan_est_1.spv': 'd09cc93017b0f1ca311f452a817f368ca27f44801263193107edb14ad7c96f9b',
    'pan_est_2.spv': '013f377ca6272c5d58e9c583361f323b64b76e684e69c47da893943a8aff2615',
    'pan_est_3.spv': 'dcd5484047e67eb75cf1c65b73204e91dd278a1c7b82644aee8697df176deb17',
}


def _split_pan_arrays(shader):
    """Split local arrays from PanBuf types in the three digest-checked modules (VUID 10684)."""
    op_array, op_pointer, op_composite, op_function, op_decorate = 28, 32, 44, 54, 71
    workgroup, function, array_stride = 4, 7, 6
    words = struct.unpack(f'<{len(shader) // 4}I', shader)
    stride, local = set(), set()
    declarations = []
    i = 5  # SPIR-V header
    while i < len(words):
        size, op = words[i] >> 16, words[i] & 0xffff
        if not size or i + size > len(words):
            raise ValueError('invalid instruction in Vela pan shader')
        if op == op_function:
            break
        inst = words[i:i + size]
        if op == op_decorate and inst[2] == array_stride:
            stride.add(inst[1])
        elif op == op_pointer and inst[2] in (workgroup, function):
            local.add(inst[3])
        declarations.append((op, inst))
        i += size

    # Keep the decorated types and all buffer offsets. Only local pointers
    # and their constant initializers use the new undecorated array types.
    out = list(words[:5])
    clones = {}
    for op, inst in declarations:
        if op == op_array and inst[1] in stride and inst[1] in local:
            out.extend(inst)
            clones[inst[1]] = out[3]  # next unused result ID
            inst = (inst[0], out[3], *inst[2:])
            out[3] += 1
        elif op == op_pointer and inst[2] in (workgroup, function) and inst[3] in clones:
            inst = (*inst[:3], clones[inst[3]])
        elif op == op_composite and inst[1] in clones:
            inst = (inst[0], clones[inst[1]], *inst[2:])
        out.extend(inst)
    return struct.pack(f'<{len(out)}I', *out) + shader[i * 4:]


def validated_stage(stage):
    libs = stage / 'jniLibs/arm64-v8a'
    assets = stage / 'assets/vela/fg'
    if not libs.is_dir() and (stage / 'stripped_native_libs').is_dir():
        libs = stage / 'stripped_native_libs/debug/stripDebugDebugSymbols/out/lib/arm64-v8a'
        assets = stage / 'assets/debug/mergeDebugAssets/vela/fg'
    libraries = [libs / name for name in LIBRARIES]
    graph = assets / 'mlfi/mlfi_fg2_192_s160_3lvl_u8.bin'
    for p in libraries:
        if not p.is_file() or not p.stat().st_size: raise ValueError(f'incomplete Vela stage: {p}')
    bridge = libraries[0].read_bytes()
    if b'vela_universal_balanced\0' in bridge:
        raise ValueError('retired SR bridge, use the original BananaNative FG2 stage')
    # b13ff793 constructs numbered shader paths at runtime. Check the
    # midpoint interface even on a stripped Gradle build.
    pan = b'pan_est_\0' in bridge or b'edge_snap480_\0' in bridge
    edge = (b'pan_est_', b'edge_snap480_', b'activity_detail.spv',
            b'DM_VELA_PAN', b'DM_VELA_POWER') if pan else (b'edge_snap480.spv',)
    for symbol in (b'vela_init', b'vela_interpolate_dispatch', graph.stem.encode(), b'activity.spv', *edge):
        if symbol + b'\0' not in bridge:
            raise ValueError(f'incompatible MLFI FG2 bridge: missing {symbol.decode()}')
    # 98e436f7 removed the multi-model entry points and the activity
    # shader's 4-byte push constant together. Never mix the two layouts.
    retired = (b'vela_interpolate_rife\0', b'vela_interpolate_model\0', b'vela_interpolate_format\0')
    legacy = sum(symbol in bridge for symbol in retired)
    if legacy not in (0, len(retired)) or (pan and (legacy or b'edge_snap480.spv\0' in bridge)):
        raise ValueError(f'inconsistent Vela bridge entry points: {libraries[0]}')
    # The 0.32.1 pack, decode and warp modules retain their old names but
    # changed interfaces. Numbered pan modules cannot be interchanged either.
    # 0.35 ships a new warp shader. Its first bridge predates QCOM support.
    current_warp = b'warp_gffe.spv\0' in bridge
    block = ('qcom_bm_luma.spv', 'qcom_bm_motion.spv', 'warp_mlfi_bm.spv')
    markers = sum(name.encode() + b'\0' in bridge for name in block)
    if (current_warp and not pan) or (markers and (not current_warp or markers != len(block))):
        raise ValueError(f'inconsistent Vela hardware bridge: {libraries[0]}')
    manifest = Path(__file__).with_name('vela_fg2_0350.sha256' if current_warp else 'vela_fg2_0321.sha256')
    current = {assets / name: digest for digest, name in
               (line.split() for line in manifest.read_text(encoding='ascii').splitlines())}
    if pan:
        shaders = [p for p in current if markers or p.name not in block]
    else:
        shaders = [assets / 'activity.spv', assets / 'edge_snap480.spv']
        shaders.extend(assets / 'mlfi' / name for name in ('pack_mlfi_qrgb.spv', 'pack_mlfi_fused.spv',
                       'decode_mlfi_s1.spv', 'decode_mlfi_s3.spv', 'warp_mlfi.spv'))
    if not legacy:
        expected = {graph, *shaders}
        # BananaNative also builds a prediction shader. Leave it out of Balanced APKs.
        if pan: expected.add(assets / 'mlfi/warp_predict.spv')
        if current_warp: expected.add(assets / 'mlfi/warp_gffe.spv')
        if markers:
            expected.update(assets / 'mlfi' / name for name in ('warp_gffe_bm.spv', 'warp_predict_bm.spv'))
        for asset in assets.rglob('*'):
            if asset.is_file() and asset not in expected:
                raise ValueError(f'unexpected asset in Vela stage: {asset}')
    model = graph.read_bytes() if graph.is_file() else b''
    if not model or hashlib.sha256(model).hexdigest() != 'c5ef16bf1719abbc97d68aed1193d1693992a159cc9e95f722e98bd30a1d3b3f':
        raise ValueError(f'missing or unexpected Vela Package 40 v81 graph: {graph}')
    payload = {graph: model}
    for p in shaders:
        if not p.is_file(): raise ValueError(f'incomplete Vela stage: {p}')
        shader = p.read_bytes()
        if len(shader) < 20 or len(shader) % 4 or shader[:4] != b'\x03\x02\x23\x07':
            raise ValueError(f'invalid Vela SPIR-V: {p}')
        digest = hashlib.sha256(shader).hexdigest()
        if pan or p.name == 'activity.spv':
            expected_sha = '10e9ed8ea0cf9a3ff8730039a9f50d65f0995a5565dfb481a2f487a7a9e2a90a' if legacy else current[p]
            fixed = FIXED_PAN.get(p.name) if pan else None
            if fixed and digest == expected_sha:
                shader = _split_pan_arrays(shader)
                digest = hashlib.sha256(shader).hexdigest()
            if digest != (fixed or expected_sha):
                raise ValueError(f'{p.name} does not match the Vela bridge. Rebuild both in a fresh stage: {p}')
        elif p.stem in ('pack_mlfi_qrgb', 'decode_mlfi_s1', 'warp_mlfi') and digest == current[p]:
            raise ValueError(f'Vela 0.32.1 shader with an older bridge: {p}')
        payload[p] = shader
    return libraries, {f'vela/fg/{p.relative_to(assets).as_posix()}': data for p, data in payload.items()}
