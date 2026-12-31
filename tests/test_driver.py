# porter driver without a device: another Vulkan driver library in an installed port's APK (nxnative/dm/android/apk/apkdriver.py) and env.txt's DM_VK_DRIVER row
# (porter/driver.py). The device is made up: pull hands over an APK built by mkapk.py, install and push keep what they were given (python -m unittest discover tests).
import hashlib, io, json, os, shutil, subprocess, sys, tempfile, unittest, zipfile
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
os.environ.setdefault('NX2A_HOME', tempfile.mkdtemp(prefix='nx2a_test_home_'))
from porter import datapack, driver, fetch, paths, pipeline, toolchain   # noqa: E402
from porter.adb import Adb                     # noqa: E402
from porter.upstream import BuildError         # noqa: E402

APK = REPO / 'nxnative/dm/android/apk'
PKG = 'org.nx2a.test'
HOOKS = ('libadrenotools.so', 'libhook_impl.so', 'libmain_hook.so', 'libfile_redirect_hook.so', 'libgsl_alloc_hook.so')


def libs(apk):   # the APK's libraries {name: bytes}; stored entries must remain aligned
    out = {}
    with zipfile.ZipFile(apk) as z:
        raw = Path(apk).read_bytes()
        for i in z.infolist():
            if i.compress_type == zipfile.ZIP_STORED:
                start = i.header_offset + 30 + int.from_bytes(raw[i.header_offset + 26:i.header_offset + 28], 'little') + int.from_bytes(raw[i.header_offset + 28:i.header_offset + 30], 'little')
                align = 16384 if i.filename.startswith('lib/') else 4
                assert start % align == 0, (i.filename, start)
            if i.filename.startswith('lib/arm64-v8a/'):
                out[i.filename.split('/')[-1]] = z.read(i)
    assert b'APK Sig Block 42' in raw   # signed again (APK Signature Scheme v2)
    return out


class Device(Adb):
    def __init__(self, apk, env):
        super().__init__('adb'); self.serial = 'dev'; self.apk, self.env_text, self.ops, self.installed_apk = apk, env, [], None
    def pick(self): return 'dev'
    def run(self, *a, timeout=None, check=True, retries=3):
        a = [str(x) for x in a]; self.ops.append(a[0])
        if a[0] == 'pull': shutil.copyfile(self.apk, a[2]); return ''
        if a[0] == 'push': self.env_text = Path(a[1]).read_text(encoding='utf-8'); return ''
        if a[0] == 'install': self.installed_apk = Path(a[-1]).read_bytes(); return 'Success'
        if a[0] == 'shell' and a[1].startswith('pm path'): return f'package:/data/app/{PKG}/base.apk\n'
        if a[0] == 'shell' and a[1].startswith('cat '): return self.env_text
        return ''


class DriverTest(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp(prefix='nx2a_driver_test_'))
        self.addCleanup(shutil.rmtree, self.t, ignore_errors=True)

    def test_default_download_cache_and_integrity(self):
        archive = io.BytesIO()
        data = b'V41'
        with zipfile.ZipFile(archive, 'w') as z:
            z.writestr(toolchain.TURNIP_LIB, data)
            z.writestr('meta.json', '{"name":"Turnip Gen8 V41"}')
        def download(item, dest):
            self.assertEqual(item.url, 'https://github.com/StevenMXZ/Adreno-Tools-Drivers/releases/download/v27-r4/Turnip_Gen8_V41.zip')
            self.assertEqual(item.hash, '7de273e2f306beaa3134d64e922f15ddd0a4a841a062e81b1d8a4877b4ae6906')
            dest.write_bytes(archive.getvalue())
        old = self.t / 'turnip/Turnip_Gen8_V39' / toolchain.TURNIP_LIB
        old.parent.mkdir(parents=True)
        old.write_bytes(b'V39')
        with (patch.object(toolchain, 'LOCAL_TOOLS', self.t), patch.object(toolchain, 'player_tools', return_value=self.t / 'cache'),
              patch.object(fetch, 'player_tools', return_value=self.t / 'cache'), patch.object(fetch, '_download', side_effect=download) as get,
              patch.object(toolchain, 'TURNIP_SHA256', hashlib.sha256(data).hexdigest())):
            lib = fetch.turnip_v41()
            self.assertEqual(lib.read_bytes(), data)
            self.assertEqual(json.loads(lib.with_name('meta.json').read_text())['name'], 'Turnip Gen8 V41')
            self.assertEqual(fetch.turnip_v41(), lib)
            self.assertEqual(get.call_count, 1)
            lib.write_bytes(b'wrong')
            with self.assertRaisesRegex(BuildError, 'SHA-256 mismatch'): fetch.turnip_v41()
            self.assertEqual(old.read_bytes(), b'V39')

    def test_port_driver_selection(self):
        lib = self.t.resolve() / 'libvulkan_freedreno.so'
        lib.write_bytes(b'V41')
        other = self.t.resolve() / 'custom.so'
        other.write_bytes(b'custom')
        def select(*, recipe=None, system=False, gl=False, explicit=None, configured=''):
            port = pipeline.Port(pipeline.Options(self.t, vulkan_driver=explicit))
            port.gl, port.driver_system, port.export_recipe = gl, system, recipe
            port.cfg = {'turnip': configured}
            port.select_driver()
            return port.o.vulkan_driver
        with (patch.object(fetch, 'turnip_v41', return_value=lib) as get,
              patch.object(toolchain, 'TURNIP_SHA256', hashlib.sha256(lib.read_bytes()).hexdigest())):
            self.assertEqual(select(), lib)
            self.assertEqual(select(recipe={'evidence': {'libraries': {}}}), lib)
            recipe = {'evidence': {'libraries': {lib.name: hashlib.sha256(other.read_bytes()).hexdigest()}}}
            self.assertEqual(select(recipe=recipe), lib)
            self.assertEqual(select(recipe=recipe, explicit=other), other)
            self.assertEqual(select(configured=str(other)), other)
            self.assertEqual(select(explicit=other, configured='missing.so'), other)
            self.assertIsNone(select(system=True, configured=str(other)))
            self.assertIsNone(select(gl=True))
            self.assertEqual(get.call_count, 3)
            with self.assertRaisesRegex(BuildError, 'config turnip'): select(configured='missing.so')
            other.write_bytes(b'unknown')
            with self.assertRaisesRegex(BuildError, 'export preset'): select(recipe=recipe, explicit=other)

    def apk(self, with_driver=True, extra_libs=(), library=None):   # a port's APK as porter makes it: the host, the old driver (Mr Purple's T30) and adrenotools' libraries
        extra = ['--driver', str(library)] if library else []
        for n in (('libvulkan.purple.so',) + HOOKS if with_driver else ()) + extra_libs:
            (self.t / n).write_bytes(n.encode() * 50); extra += ['--extra-so', str(self.t / n)]
        so = self.t / 'libdmhost.so'; so.write_bytes(b'\x7fELF' + b'\0' * 60)
        subprocess.run([sys.executable, str(APK / 'mkapk.py'), str(so), str(self.t / 'a.apk'), str(paths.signing_key()), '--lib', 'dmhost', '--release'] + extra, check=True, capture_output=True)
        return self.t / 'a.apk'

    def tool(self, *a):
        return subprocess.run([sys.executable, str(APK / 'apkdriver.py'), *map(str, a)], capture_output=True, text=True)

    def test_env_row(self):
        self.assertEqual(driver.env_with_driver('DM_LANG=en-US\nDM_VK_DRIVER=libvulkan.purple.so\nDM_CTL=x\n', 'libvulkan_freedreno.so'),
                         'DM_LANG=en-US\nDM_VK_DRIVER=libvulkan_freedreno.so\nDM_CTL=x\n')   # in place
        self.assertEqual(driver.env_with_driver('DM_LANG=en-US\n', 'libx.so'), 'DM_LANG=en-US\nDM_VK_DRIVER=libx.so\n')   # appended
        self.assertEqual(driver.env_with_driver('A=1\nDM_VK_DRIVER=liba.so\nDM_VK_DRIVER=libb.so\n', ''), 'A=1\n')   # the device's driver: no row

    def test_swap_and_system(self):
        new = self.t / 'vulkan.freedreno.so'; new.write_bytes(b'turnip' * 100)
        src = self.apk()
        with zipfile.ZipFile(src) as z:
            self.assertEqual(z.getinfo('lib/arm64-v8a/libdmhost.so').compress_type, zipfile.ZIP_DEFLATED)
        r = self.tool(src, self.t / 'b.apk', paths.signing_key(), '--driver', new)
        self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(json.loads(r.stdout), {'driver': 'libvulkan.freedreno.so', 'dropped': ['libvulkan.purple.so']})
        got = libs(self.t / 'b.apk')
        self.assertEqual(set(got), {'libdmhost.so', 'libvulkan.freedreno.so', *HOOKS}); self.assertEqual(got['libvulkan.freedreno.so'], new.read_bytes())
        r = self.tool(self.t / 'b.apk', self.t / 'c.apk', paths.signing_key(), '--system')
        self.assertEqual(json.loads(r.stdout), {'driver': '', 'dropped': ['libvulkan.freedreno.so']}); self.assertEqual(set(libs(self.t / 'c.apk')), {'libdmhost.so', *HOOKS})

    def test_needs_adrenotools(self):   # ported without --vulkan-driver: no libadrenotools to load a driver with
        new = self.t / 'libvulkan_freedreno.so'; new.write_bytes(b'x')
        r = self.tool(self.apk(with_driver=False), self.t / 'b.apk', paths.signing_key(), '--driver', new)
        self.assertNotEqual(r.returncode, 0); self.assertIn('--vulkan-driver', r.stderr); self.assertFalse((self.t / 'b.apk').exists())

    def test_package_driver_label(self):
        library = self.t / 'vulkan.freedreno.so'
        library.write_bytes(b'\0Mesa 27.0.0-devel (git-123456)\0')
        meta = self.t / 'meta.json'
        meta.write_text(json.dumps({'libraryName': library.name, 'name': 'Mesa Turnip v27.0.0 - Revision 3'}))
        src = self.apk(with_driver=False, extra_libs=HOOKS, library=library)
        def labels(apk):
            with zipfile.ZipFile(apk) as z:
                return {name: z.read(name) for name in z.namelist() if name.startswith('assets/vulkan-driver/')}
        tag = 'assets/vulkan-driver/libvulkan.freedreno.so.txt'
        self.assertEqual(labels(src), {tag: b'TURNIP 27.0.0-R3'})
        self.assertEqual(libs(src)['libvulkan.freedreno.so'], library.read_bytes())
        host = self.t / 'host.apk'
        r = self.tool(src, host, paths.signing_key(), '--host', self.t / 'libdmhost.so')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(labels(host), labels(src))

        for name, metadata, label in [
            ('libvulkan_freedreno.so', '{"libraryName":"libvulkan_freedreno.so","name":"Turnip Gen8 V41","driverVersion":"Vulkan 1.4.370"}', b'TURNIP GEN8 V41'),
            ('vulkan.freedreno.so', '{"libraryName":"another.so","name":"Turnip Gen8 V41"}', b'TURNIP 27.0.0'),
            ('vulkan.freedreno.so', '{', b'TURNIP 27.0.0'),
            ('vulkan.freedreno.so', '{"libraryName":"another.so","name":"27.0.0-R4"}', b'TURNIP 27.0.0'),
            ('vulkan.freedreno.so', '{"libraryName":"vulkan.freedreno.so","name":"26.2.0-R5"}', b'TURNIP 27.0.0'),
            ('turnip_v27.0.0-r6.so', '{}', b'TURNIP 27.0.0-R6'),
            ('Turnip_27.0.0-R7/libvulkan.so', '{}', b'TURNIP 27.0.0-R7'),
        ]:
            new = self.t / name
            new.parent.mkdir(exist_ok=True)
            new.write_bytes(library.read_bytes())
            meta.write_text(metadata)
            out = self.t / 'new.apk'
            r = self.tool(host, out, paths.signing_key(), '--driver', new)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(list(labels(out).values()), [label])
        r = self.tool(out, self.t / 'system.apk', paths.signing_key(), '--system')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(labels(self.t / 'system.apk'), {})

    def test_porter_driver(self):   # porter driver on a made-up device: the APK reinstalled with the library, env.txt naming it
        new = self.t / 'libvulkan_freedreno.so'; new.write_bytes(b'turnip')
        dev = Device(self.apk(extra_libs=('libaux.so',)), 'DM_LANG=en-US\nDM_VK_DRIVER=libvulkan.purple.so\n')
        out = driver.swap(dev, PKG, new)
        self.assertEqual(out, {'driver': 'libvulkan_freedreno.so', 'dropped': ['libvulkan.purple.so'], 'package': PKG})
        self.assertEqual(dev.env_text, 'DM_LANG=en-US\nDM_VK_DRIVER=libvulkan_freedreno.so\n')
        apk = self.t / 'installed.apk'; apk.write_bytes(dev.installed_apk); self.assertIn('libvulkan_freedreno.so', libs(apk))
        self.assertIn('libaux.so', libs(apk))
        self.assertEqual(dev.ops, ['shell', 'pull', 'shell', 'shell', 'install', 'push'])   # pm path, pull, cat env.txt, force-stop, install, push
        with self.assertRaises(BuildError): driver.swap(dev, PKG, self.t / 'missing.so')

    def test_local_lsfg_default(self):
        from porter import cli
        for cmd in (['port', str(self.t)], ['host']):
            parse = cli._parser().parse_args
            self.assertFalse(parse(cmd).no_lsfg_dll)
            self.assertTrue(parse(cmd + ['--no-lsfg-dll']).no_lsfg_dll)
            self.assertFalse(parse(cmd).no_vela_stage)
            self.assertTrue(parse(cmd + ['--no-vela-stage']).no_vela_stage)
        with patch.object(sys, 'path', [str(APK), *sys.path]):
            import apkdriver
        dll = self.t / 'Lossless.dll'
        other = ('assets/vela/fg/activity.spv', b'keep', 4)
        old = (apkdriver.LSFG_ASSET, b'old', 4)
        data = b'MZ' + b'x' * 100
        with patch.object(apkdriver, 'LSFG_LOCAL', dll), patch.object(apkdriver, 'LSFG4_SHA256', hashlib.sha256(data).hexdigest()):
            self.assertEqual(apkdriver.package_lsfg([other], False), [other])
            self.assertEqual(apkdriver.package_lsfg([other, old], False), [other, old])
            dll.write_bytes(data)
            for entries in ([other], [other, old]):
                self.assertEqual(apkdriver.package_lsfg(entries, False), [other, (apkdriver.LSFG_ASSET, data, 4)])
                self.assertEqual(apkdriver.package_lsfg(entries, True), [other])
            dll.write_bytes(b'wrong')
            with self.assertRaisesRegex(SystemExit, 'Unexpected LSFG'):
                apkdriver.package_lsfg([other], False)
            self.assertEqual(apkdriver.package_lsfg([other, old], True), [other])

    def test_host_swap(self):   # apkdriver.py --host: libdmhost.so replaced, the driver library kept
        so = self.t / 'new_host.so'; so.write_bytes(b'\x7fELF new host' * 10)
        r = self.tool(self.apk(), self.t / 'b.apk', paths.signing_key(), '--host', so)
        self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(json.loads(r.stdout), {'driver': 'libvulkan.purple.so', 'dropped': []})
        got = libs(self.t / 'b.apk'); self.assertEqual(got['libdmhost.so'], so.read_bytes()); self.assertEqual(got['libvulkan.purple.so'], b'libvulkan.purple.so' * 50)
        with zipfile.ZipFile(self.t / 'b.apk') as z:
            for name in ('lsfg-vk-LICENSE.txt', 'lsfg4-COPYING.txt', 'lsfg4-NOTICE.txt', 'dxbc-LICENSE.txt'):
                self.assertEqual(z.namelist().count('META-INF/' + name), 1)
        self.assertNotEqual(self.tool(self.apk(), self.t / 'c.apk', paths.signing_key()).returncode, 0)   # nothing to change

    def test_reuse_deflate_and_verify_old_crc(self):
        source, updated = self.t / 'input.apk', self.t / 'updated.apk'
        host = self.t / 'host.so'
        host.write_bytes(b'new host' * 100)
        name = 'assets/weights.bin'
        weights = bytes(range(256)) * 2048
        with zipfile.ZipFile(source, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=1) as z:
            z.writestr('lib/arm64-v8a/libdmhost.so', b'old')
            with z.open(name, 'w', force_zip64=True) as entry:
                entry.write(weights)
            z.writestr('assets/dexopt/baseline.prof', b'p' * 500)
            z.writestr('resources.arsc', b'r' * 500)

        def compressed(path):
            raw = path.read_bytes()
            with zipfile.ZipFile(path) as z:
                info = z.getinfo(name)
                self.assertEqual(z.read(name), weights)
                h = info.header_offset
                start = h + 30 + int.from_bytes(raw[h+26:h+28], 'little') + int.from_bytes(raw[h+28:h+30], 'little')
                return raw[start:start+info.compress_size]

        r = self.tool(source, updated, paths.signing_key(), '--host', host)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(compressed(source), compressed(updated))
        with zipfile.ZipFile(updated) as z:
            self.assertIsNone(z.testzip())
            for stored in ('resources.arsc', 'assets/dexopt/baseline.prof'):
                self.assertEqual(z.getinfo(stored).compress_type, zipfile.ZIP_STORED)
        raw = bytearray(source.read_bytes())
        cd_name = raw.rindex(name.encode())
        raw[cd_name - 46 + 16] ^= 1   # corrupt the central directory CRC
        source.write_bytes(raw)
        r = self.tool(source, updated, paths.signing_key(), '--host', host)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('CRC', r.stderr)

    def test_update_stored_apk(self):
        source, updated = self.t / 'legacy.apk', self.t / 'updated.apk'
        files = {'lib/arm64-v8a/libdmhost.so': b'old host', 'lib/arm64-v8a/libtiny.so': b'x',
                 'resources.arsc': b'resource table' * 100, 'assets/dexopt/baseline.prof': b'p' * 100,
                 'assets/dexopt/baseline.profm': b'm' * 100, 'assets/model.bin': b'weights' * 100}
        with zipfile.ZipFile(source, 'w', compression=zipfile.ZIP_STORED) as z:
            for name, data in files.items(): z.writestr(name, data)
        host = self.t / 'host.so'
        host.write_bytes(b'new host' * 100)
        r = self.tool(source, updated, paths.signing_key(), '--host', host)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(libs(updated)['libdmhost.so'], host.read_bytes())
        with zipfile.ZipFile(updated) as z:
            for name, data in files.items():
                is_host = name.endswith('/libdmhost.so')
                method = zipfile.ZIP_DEFLATED if is_host or name == 'assets/model.bin' else zipfile.ZIP_STORED
                self.assertEqual(z.getinfo(name).compress_type, method, name)
                self.assertEqual(z.read(name), host.read_bytes() if is_host else data)

    def test_host_assets(self):   # apkdriver.py --asset: a new asset added, one the APK has replaced, the rest kept (porter host: the overlay font)
        so = self.t / 'new_host.so'; so.write_bytes(b'\x7fELF new host' * 10)
        font, lic = self.t / 'ui.bin', self.t / 'LICENSE.txt'; font.write_bytes(b'NXPF font' * 20); lic.write_bytes(b'OFL')
        r = self.tool(self.apk(), self.t / 'b.apk', paths.signing_key(), '--host', so, '--asset', f'font/ui.bin={font}', '--asset', f'font/LICENSE.txt={lic}')
        self.assertEqual(r.returncode, 0, r.stderr); libs(self.t / 'b.apk')
        with zipfile.ZipFile(self.t / 'b.apk') as z: self.assertEqual((z.read('assets/font/ui.bin'), z.read('assets/font/LICENSE.txt')), (font.read_bytes(), b'OFL'))
        font.write_bytes(b'NXPF newer font')
        r = self.tool(self.t / 'b.apk', self.t / 'c.apk', paths.signing_key(), '--asset', f'font/ui.bin={font}')
        self.assertEqual(r.returncode, 0, r.stderr)
        with zipfile.ZipFile(self.t / 'c.apk') as z:
            self.assertEqual(z.read('assets/font/ui.bin'), b'NXPF newer font'); self.assertEqual(z.namelist().count('assets/font/ui.bin'), 1); self.assertEqual(z.read('assets/font/LICENSE.txt'), b'OFL')
        self.assertNotEqual(self.tool(self.t / 'b.apk', self.t / 'd.apk', paths.signing_key(), '--asset', 'no-equals').returncode, 0)

    def test_stale_sources(self):   # porter host: the rewriter's sources the device's modules were made with, against this checkout's
        import hashlib
        from porter import host
        tools = REPO / 'nxnative/dm/tools'
        def row(rel, ok=True): return (hashlib.sha256((tools / rel).read_bytes()).hexdigest() if ok else '0' * 64) + '  ' + rel
        fft, other = '010038B015560000', '01004AB00A260000'   # two games with patches.py
        good = [row('patch_nso.py'), row('sdk_patches.py'), row(f'../games/{fft}/patches.py'), row(f'../games/{other}/patches.py', ok=False), '0' * 64 + '  ../../../../build/fpslock/patches.py']
        self.assertEqual(host.stale_sources('\n'.join(good), fft), [])   # another game's patches and a file outside the repository do not count
        self.assertEqual(host.stale_sources('\n'.join([row('patch_nso.py', ok=False)] + good[1:]), fft), ['patch_nso.py'])
        self.assertEqual(host.stale_sources('\n'.join(good[:2] + [row(f'../games/{fft}/patches.py', ok=False)]), fft), [f'../games/{fft}/patches.py'])
        self.assertEqual(host.stale_sources('\n'.join(good[:2]), fft), [f'../games/{fft}/patches.py'])   # patches registered for the game since the port

    def test_stale_sdk_patches(self):   # porter host: a changed sdk_patches.py counts only when it changes what the port's modules got
        import hashlib
        from porter import host
        tools = REPO / 'nxnative/dm/tools'
        def row(rel, ok=True): return (hashlib.sha256((tools / rel).read_bytes()).hexdigest() if ok else '0' * 64) + '  ' + rel
        bdsp, sdk = '0100000011D90000', '2d369d9999e3e10e665106f840ffff9b'   # Brilliant Diamond (no patches.py) and its SDK 11.4.3 build, which sdk_patches.py cuts
        cuts = host._tables(tools / 'sdk_patches.py')['CUTS'][sdk]
        def tsv(rows): return f'# BUILD_ID\t{sdk}\n' + ''.join(f'{o:#x}\t{ob}\t{nb}\t{why}\n' for o, ob, nb, why in rows)
        main = host.module_tables('# BUILD_ID\t94ceae325c205c4b9d6f7235552f28fd\n', '# BUILD_ID\t94ceae325c205c4b9d6f7235552f28fd\n')
        record = '\n'.join([row('patch_nso.py'), row('sdk_patches.py', ok=False)])
        self.assertEqual(host.module_tables(tsv(cuts), '')['cuts'][0], (cuts[0][0], cuts[0][1], cuts[0][2]))
        self.assertEqual(host.stale_sources(record, bdsp, modules=[main, host.module_tables(tsv(cuts), f'# BUILD_ID\t{sdk}\n')]), [])   # changed for other builds only
        self.assertEqual(host.stale_sources(record, bdsp, modules=[main, host.module_tables(tsv(cuts[:-1]), '')]), ['sdk_patches.py'])   # a cut of its build added since
        self.assertEqual(host.stale_sources(record, bdsp, modules=[host.module_tables(tsv([]), '')]), ['sdk_patches.py'])
        self.assertEqual(host.stale_sources(record, bdsp), ['sdk_patches.py'])   # nothing known of the modules
        self.assertEqual(host.stale_sources(record, bdsp, modules=[]), ['sdk_patches.py'])
        main_cut = [(0x100, '00', '01', 'fps')]   # a --fps60 port: its extra cuts follow main's registered ones (none here)
        fps = host.module_tables(tsv(main_cut).replace(sdk, '94ceae325c205c4b9d6f7235552f28fd'), '')
        sdk_mod = host.module_tables(tsv(cuts), '')
        self.assertEqual(host.stale_sources(record, bdsp, modules=[fps, sdk_mod]), ['sdk_patches.py'])
        self.assertEqual(host.stale_sources(record + '\n' + '0' * 64 + '  ../../../../build/fpslock/patches.py', bdsp, modules=[fps, sdk_mod]), [])


class DriverLibrary(unittest.TestCase):   # --vulkan-driver takes a .so or a driver's folder (meta.json's libraryName, else its one .so)
    def setUp(self):
        self.t = Path(tempfile.mkdtemp(prefix='nx2a_test_drvlib_')); self.addCleanup(shutil.rmtree, self.t, True)

    def test_file_and_folder(self):
        d = self.t / 'turnip-gen8'; d.mkdir(); (d / 'libvulkan_freedreno.so').write_bytes(b'x'); (d / 'other.so').write_bytes(b'y')
        (d / 'meta.json').write_text(json.dumps({'name': 'Turnip Gen8 V39-patched', 'driverVersion': 'Vulkan 1.4.367', 'author': 'StevenMXZ', 'libraryName': 'libvulkan_freedreno.so'}), encoding='utf-8')
        lib, about = driver.library(d)
        self.assertEqual(lib, (d / 'libvulkan_freedreno.so').resolve())
        self.assertIn('Turnip Gen8 V39-patched, Vulkan 1.4.367 by StevenMXZ', about)
        self.assertEqual(driver.library(d / 'other.so')[0], (d / 'other.so').resolve())
        one = self.t / 'one'; one.mkdir(); (one / 'vulkan.purple.so').write_bytes(b'z')   # no meta.json: the folder's one library
        self.assertEqual(driver.library(one)[0].name, 'vulkan.purple.so')

    def test_refusals(self):
        two = self.t / 'two'; two.mkdir(); (two / 'a.so').write_bytes(b'a'); (two / 'b.so').write_bytes(b'b')
        bad = self.t / 'bad'; bad.mkdir(); (bad / 'meta.json').write_text('{"libraryName": "missing.so"}', encoding='utf-8')
        txt = self.t / 'x.txt'; txt.write_text('x')
        for p in (two, bad, txt, self.t / 'none'):
            with self.assertRaises(BuildError): driver.library(p)


class HostDevice(Adb):   # porter host's made-up device: a port's data pack (nx2a-data.json, mods/) and its installed APK
    def __init__(self, apk, files, debuggable=False):
        super().__init__('adb'); self.serial = 'dev'; self.apk, self.files, self.debuggable, self.ops, self.installed_apk = apk, files, debuggable, [], None
    def pick(self): return 'dev'
    def run(self, *a, timeout=None, check=True, retries=3):
        a = [str(x) for x in a]; self.ops.append(a[0] if a[0] != 'shell' else a[1].split()[0])
        if a[0] == 'pull': shutil.copyfile(self.apk, a[2]); return ''
        if a[0] == 'install': self.installed_apk = Path(a[-1]).read_bytes(); return 'Success'
        if a[0] != 'shell': return ''
        cmd = a[1]
        if cmd.startswith('pm path'): return f'package:/data/app/{PKG}/base.apk\n'
        if cmd.startswith('dumpsys package'): return '    flags=[ DEBUGGABLE HAS_CODE ]\n' if self.debuggable else '    flags=[ HAS_CODE ]\n'
        if cmd.startswith('ls '): return '\n'.join(n.split('/', 1)[1] for n in self.files if n.startswith('mods/')) + '\n'
        if cmd.startswith('cat '):
            path = cmd.split()[1].strip("'")
            return next((v for k, v in self.files.items() if path.endswith('/files/' + k)), '')
        return ''


class HostTest(unittest.TestCase):   # porter host's update(): its refusals, the debug or release build and the install, without an NDK (build.py is stood in for)
    BDSP, SDK = '0100000011D90000', '2d369d9999e3e10e665106f840ffff9b'   # Brilliant Diamond: a registered version, no patches.py of its own, an SDK build that sdk_patches.py cuts

    def setUp(self):
        from unittest import mock
        from porter import host
        self.host, self.t = host, Path(tempfile.mkdtemp(prefix='nx2a_host_test_'))
        self.addCleanup(shutil.rmtree, self.t, ignore_errors=True)
        so = self.t / 'libdmhost.so'; so.write_bytes(b'\x7fELF old host' * 8)
        subprocess.run([sys.executable, str(APK / 'mkapk.py'), str(so), str(self.t / 'a.apk'), str(paths.signing_key()), '--lib', 'dmhost', '--release'], check=True, capture_output=True)
        self.builds, real = [], subprocess.run
        def run(argv, *a, **kw):   # build.py stood in for: a made-up libdmhost.so in --out; everything else (apkdriver.py, game.py header) runs
            argv = [str(x) for x in argv]
            if argv[1].endswith('build.py'):
                self.builds.append(argv); out = Path(argv[argv.index('--out') + 1]); (out / 'libdmhost.so').write_bytes(b'\x7fELF new host' * 8)
                return subprocess.CompletedProcess(argv, 0, '', '')
            return real(argv, *a, **kw)
        for p in (mock.patch.object(host.subprocess, 'run', side_effect=run), mock.patch.object(host.toolchain, 'find_ndk', return_value=(self.t / 'ndk', '27.2'))):
            p.start(); self.addCleanup(p.stop)

    def files(self, **man):
        import hashlib
        tools = REPO / 'nxnative/dm/tools'
        record = ''.join(f'{hashlib.sha256((tools / r).read_bytes()).hexdigest()}  {r}\n' for r in ('patch_nso.py', 'nso_code.py', 'nso_asm.py', 'sdk_patches.py'))
        cuts = self.host._tables(tools / 'sdk_patches.py')['CUTS'][self.SDK]
        manifest = dict(title_id=self.BDSP, package=PKG, version='v393216', profile_h=self.host.profile_hash(self.BDSP)); manifest.update(man)
        return {'nx2a-data.json': json.dumps({k: v for k, v in manifest.items() if v is not None}), 'mods/build_src.sha256': record,
                'mods/sdk.cuts.tsv': f'# BUILD_ID\t{self.SDK}\n' + ''.join(f'{o:#x}\t{ob}\t{nb}\t{w}\n' for o, ob, nb, w in cuts), 'mods/sdk.obs.tsv': f'# BUILD_ID\t{self.SDK}\n'}

    def refused(self, files, says):
        dev = HostDevice(self.t / 'a.apk', files)
        with self.assertRaises(BuildError) as e: self.host.update(dev, PKG)
        self.assertIn(says, str(e.exception)); self.assertEqual(self.builds, []); self.assertIsNone(dev.installed_apk)

    def test_refusals(self):
        self.refused(self.files(title_id='../../etc/passwd'), 'not a title ID')   # never a path or a build.py --game argument
        self.refused(self.files(title_id='0100000011D9000'), 'not a title ID')
        self.refused(self.files(title_id=None), 'no title ID')
        self.refused(self.files(title_id='0100000000000ABC'), 'no profile of')
        self.refused(self.files(version='v458752'), 'not a version the profile')   # a derived profile's port, with its own alias region
        self.refused(self.files(profile_h=None), 'no profile_h')                    # a pack from before porter recorded it
        self.refused(self.files(profile_h='0' * 64), 'another profile')             # --alias-headroom, or the profile changed since
        f = self.files(); f['mods/build_src.sha256'] = f['mods/build_src.sha256'].replace(f['mods/build_src.sha256'][:64], '0' * 64)
        self.refused(f, 'patch_nso.py')                                              # the rewriter changed since the port
        f = self.files(); f['mods/build_src.sha256'] = ''
        self.refused(f, 'no mods/build_src.sha256')

    def test_profile_header_keys(self):   # defines added after profile_h was recorded, off: the older hash is accepted
        import hashlib
        from unittest import mock
        def sha(b): return hashlib.sha256(b).hexdigest()
        cur = b'#define A 1\n#define DM_GAME_TEX_CPU_UNCACHED 0\n#define B 2\n#define DM_GAME_FPS_CEILING 0\n#define C 3\n'
        no_fc = cur.replace(b'#define DM_GAME_FPS_CEILING 0\n', b'')
        old = no_fc.replace(b'#define DM_GAME_TEX_CPU_UNCACHED 0\n', b'')
        def check(header, h):
            with mock.patch.object(self.host, 'profile_header', return_value=header): self.host.check_profile(PKG, dict(version='v393216', profile_h=h), self.BDSP)
        for h in (sha(cur), sha(no_fc), sha(old)): check(cur, h)
        check(no_fc, sha(no_fc))                                  # a header that has no FPS_CEILING line yet
        live = cur.replace(b'FPS_CEILING 0', b'FPS_CEILING 30')   # fps_ceiling 30: a different behaviour, so the older port is refused
        check(live, sha(live))
        for h in (sha(old), sha(no_fc), '0' * 64):
            with self.assertRaises(BuildError) as e: check(live, h)
            self.assertIn('another profile', str(e.exception))
        with self.assertRaises(BuildError): check(cur, sha(old.replace(b'#define B 2\n', b'#define B 3\n')))   # another layout value

    def test_profile_header_lf(self):   # game.py header writes LF bytes on every OS (Windows' text mode wrote CRLF, so porter host refused every port), and a CRLF-hashed port is still accepted
        import hashlib
        from unittest import mock
        header = self.host.profile_header(self.BDSP)
        self.assertNotIn(b'\r', header)
        sys.path.insert(0, str(self.host.DM / 'games'))
        try: import game
        finally: sys.path.pop(0)
        self.assertEqual(header, game.header(game.load(self.BDSP)).encode())   # the bytes porter port hashes are game.py's text as it is
        old = self.t / 'gen' / 'game_profile.h'; old.parent.mkdir(); old.write_bytes(header.replace(b'\n', b'\r\n'))   # a CRLF header a build made before: written again as LF
        subprocess.run([sys.executable, str(self.host.DM / 'games/game.py'), 'header', self.BDSP, str(old)], check=True)
        self.assertEqual(old.read_bytes(), header)
        def check(header, h):
            with mock.patch.object(self.host, 'profile_header', return_value=header): self.host.check_profile(PKG, dict(version='v393216', profile_h=h), self.BDSP)
        lf = b'#define A 1\n#define DM_GAME_FPS_CEILING 0\n'
        crlf = lf.replace(b'\n', b'\r\n')
        for made in (lf, crlf):   # the header made again here, either way
            check(made, hashlib.sha256(lf).hexdigest())
            check(made, hashlib.sha256(crlf).hexdigest())                      # a port made on Windows before the fix
            check(made, hashlib.sha256(b'#define A 1\r\n').hexdigest())        # ... and before FPS_CEILING was added
            with self.assertRaises(BuildError): check(made, hashlib.sha256(b'#define A 2\n').hexdigest())
        self.assertIn('Pokémon'.encode('utf-8'), header)
        legacy = 'Pokémon\r\n'.encode('utf-8')   # the Windows form of a header is CRLF and UTF-8 on every OS
        self.assertEqual(self.host.windows_text('Pokémon\n'.encode('utf-8')), legacy)
        check(header, hashlib.sha256(self.host.windows_text(header)).hexdigest())   # Brilliant Diamond ported on Windows before the fix

    def test_host_checkpoint_capability(self):
        from unittest.mock import Mock
        apk = self.t / 'capability.apk'
        host = 'lib/arm64-v8a/libdmhost.so'
        callbacks = b'offerCheckpoint\0offerRuntimeCheckpoint\0checkpointStatus\0requestCheckpoint\0chooseCheckpoint\0saveConflictId\0resolveSaveConflict\0'
        for previous in (False, True):
            with zipfile.ZipFile(apk, 'w') as z:
                z.writestr(host, b'offerRuntimeCheckpoint\0' if previous else b'offerCheckpoint\0')
                z.writestr('classes.dex', callbacks)
            for requested in (None, True, False):
                adb = Mock()
                adb.shell.side_effect = [PKG + '/org.nx2a.GameActivity', 'present']
                self.assertEqual(self.host.checkpoint_build(adb, PKG, apk, requested), previous if requested is None else requested)
        for launcher, shaders, error in [('android.app.NativeActivity', 'present', 'activity'),
                                        ('org.nx2a.KeyboardExternalActivity', 'present', 'activity'),
                                        ('org.nx2a.GameActivity', '', 'shaders.dmsv')]:
            adb = Mock()
            adb.shell.side_effect = [PKG + '/' + launcher, shaders]
            with self.assertRaisesRegex(BuildError, error): self.host.checkpoint_build(adb, PKG, apk, True)

        with zipfile.ZipFile(apk, 'w') as z:
            z.writestr(host, b'offerRuntimeCheckpoint\0')
            z.writestr('classes.dex', callbacks + b'Lorg/nx2a/CheckpointActivity;\0')
        adb = Mock()
        adb.shell.side_effect = [PKG + '/org.nx2a.KeyboardExternalActivity', 'present']
        self.assertTrue(self.host.checkpoint_build(adb, PKG, apk, None))
        adb.shell.side_effect = [PKG + '/org.nx2a.ExternalActivity']
        with self.assertRaisesRegex(BuildError, 'activity'): self.host.checkpoint_build(adb, PKG, apk, True)

    def test_unregistered_checkpoint_host_is_bound_to_installed_build(self):
        from unittest.mock import patch
        build = 'a6bd61cfb142e663f59f4d92b4ed0474'
        files = self.files()
        dev = HostDevice(self.t / 'a.apk', files)
        with patch.object(self.host, 'checkpoint_build', return_value=True):
            with self.assertRaisesRegex(BuildError, 'valid main Build ID'):
                self.host.update(dev, PKG, field_checkpoint=True)
            files['mods/main.fixups.tsv'] = f'# BUILD_ID\t{build}\n'
            out = self.host.update(dev, PKG, field_checkpoint=True)
        self.assertTrue(out['field_checkpoint'])
        self.assertIn('--field-checkpoint', self.builds[0])
        self.assertEqual(self.builds[0][self.builds[0].index('--checkpoint-build') + 1], build)

    def test_checkpoint_host_update_passes_the_build_option(self):
        from unittest.mock import patch
        title = '010062E01FE0C000'
        files = self.files(title_id=title, version='v262144', profile_h=self.host.profile_hash(title))
        import hashlib
        patch_path = REPO / 'nxnative/dm/games' / title / 'patches.py'
        files['mods/build_src.sha256'] += f'{hashlib.sha256(patch_path.read_bytes()).hexdigest()}  ../games/{title}/patches.py\n'
        files['mods/main.fixups.tsv'] = '# BUILD_ID\t135c83cdea06aec2d858e1bc7d53d72f\n'
        dev = HostDevice(self.t / 'a.apk', files)
        with self.assertRaisesRegex(BuildError, 'activity'):
            self.host.update(dev, PKG, field_checkpoint=True)
        with patch.object(self.host, 'checkpoint_build', return_value=True) as detect:
            out = self.host.update(dev, PKG, field_checkpoint=True)
        self.assertTrue(detect.call_args.args[-1])
        self.assertIn('--field-checkpoint', self.builds[0])
        self.assertNotIn('--checkpoint-build', self.builds[0])
        self.assertTrue(out['field_checkpoint'])
        self.assertIsNotNone(dev.installed_apk)

    def test_host_omits_lsfg_default(self):
        apk = self.t / 'a.apk'
        entry = 'assets/lsfg/Lossless.dll'
        with zipfile.ZipFile(apk, 'a') as z:
            if entry not in z.namelist(): z.writestr(entry, b'previous')
        dev = HostDevice(apk, self.files())
        self.host.update(dev, PKG, no_lsfg_dll=True)
        with zipfile.ZipFile(io.BytesIO(dev.installed_apk)) as z:
            self.assertNotIn(entry, z.namelist())

    def test_update(self):
        for debuggable in (False, True):
            self.builds.clear()
            dev = HostDevice(self.t / 'a.apk', self.files(title_id=self.BDSP.lower()), debuggable)
            out = self.host.update(dev, PKG, jobs=2)
            self.assertEqual((out['title_id'], out['debug']), (self.BDSP, debuggable))
            self.assertEqual(len(self.builds), 1); b = self.builds[0]
            self.assertEqual(b[b.index('--game') + 1], self.BDSP); self.assertEqual('--release' in b, not debuggable)
            apk = self.t / 'installed.apk'; apk.write_bytes(dev.installed_apk); self.assertEqual(libs(apk)['libdmhost.so'], b'\x7fELF new host' * 8)
            from porter.pipeline import UI_FONT
            with zipfile.ZipFile(apk) as z: self.assertEqual(z.read('assets/font/ui.bin'), UI_FONT.read_bytes())   # the overlay font an older port lacks
            self.assertEqual(dev.ops[-3:], ['pull', 'am', 'install'])


if __name__ == '__main__':
    unittest.main()
