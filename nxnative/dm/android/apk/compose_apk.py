"""Build the default single-screen Activity as an unsigned Android resource APK."""

import os
from pathlib import Path
import shutil
import subprocess
from xml.etree import ElementTree as ET
from zipfile import ZipFile


CONFIG_CHANGES = (
    'mcc|mnc|locale|touchscreen|keyboard|keyboardHidden|navigation|orientation|screenLayout|'
    'uiMode|screenSize|smallestScreenSize|density|layoutDirection|colorMode|fontWeightAdjustment|fontScale'
)
RESOURCE_NAMES = {
    0x7f010000: '@drawable/icon',
    0x7f010001: '@drawable/icon_fg',
    0x7f010002: '@drawable/icon_bg',
    0x7f020000: '@xml/game_mode_config',
}


def android_xml(node, namespace):
    tag, attrs, children = node
    item = ET.Element(tag)
    for android, name, value in attrs:
        if tag == 'manifest':
            continue  # AGP supplies package and version from the same porter options.
        if tag == 'application' and name in ('debuggable', 'extractNativeLibs'):
            continue  # Set by the build type and jniLibs packaging options.
        if isinstance(value, bool):
            value = str(value).lower()
        elif name == 'configChanges':
            value = CONFIG_CHANGES
        elif isinstance(value, tuple):
            value = RESOURCE_NAMES[value[1]]
        elif name == 'screenOrientation':
            value = 'sensorLandscape'
        elif name == 'appCategory':
            value = 'game'
        elif tag == 'application' and name == 'label':
            value = '@string/nx2a_game_name'
        item.set(f'{{{namespace}}}{name}' if android else name, str(value))
    for child in children:
        item.append(android_xml(child, namespace))
    return item


def write_if_changed(path, contents):
    if not path.is_file() or path.read_bytes() != contents:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)


def build_shell(args, namespace, manifest, adaptive_icon, game_mode):
    ET.register_namespace('android', namespace)
    stage = Path(args.compose_dir).resolve()

    def xml(node):
        return ET.tostring(android_xml(node, namespace), encoding='utf-8', xml_declaration=True)

    write_if_changed(stage / 'AndroidManifest.xml', xml(manifest))
    values = ET.Element('resources')
    label = ET.SubElement(values, 'string', name='nx2a_game_name', translatable='false')
    label.text = '"' + args.label.replace('\\', '\\\\').replace('"', '\\"') + '"'
    resources = {
        'values/label.xml': ET.tostring(values, encoding='utf-8'),
        'drawable-nodpi/icon.png': Path(args.icon).read_bytes() if args.icon else None,
        'drawable-nodpi/icon_fg.png': Path(args.icon_fg).read_bytes() if args.icon_fg else None,
        'drawable-nodpi/icon_bg.png': Path(args.icon_bg).read_bytes() if args.icon_bg else None,
        'drawable-anydpi-v26/icon.xml': xml(adaptive_icon) if args.icon_fg else None,
        'xml/game_mode_config.xml': xml(game_mode) if args.game_mode_performance else None,
    }
    for name, contents in resources.items():
        resource = stage / 'res' / name
        if contents is None:
            resource.unlink(missing_ok=True)
        else:
            write_if_changed(resource, contents)

    project = Path(__file__).resolve().parents[1] / 'compose'
    java_home = os.environ.get('JAVA_HOME')
    java = Path(java_home) / 'bin' / ('java.exe' if os.name == 'nt' else 'java') if java_home else shutil.which('java')
    if not java or not Path(java).is_file():
        raise SystemExit('The single-screen Android menu requires JDK 17 or newer.')
    env = dict(os.environ, ANDROID_HOME=str(Path(args.compose_sdk).resolve()))
    env.pop('ANDROID_SDK_ROOT', None)
    wrapper = project / 'gradle/wrapper/gradle-wrapper.jar'
    result = subprocess.run([java, '-classpath', wrapper, 'org.gradle.wrapper.GradleWrapperMain',
                             '--console=plain', '--project-cache-dir', stage / 'gradle-cache',
                             '-Pnx2aStage=' + str(stage), '-Pnx2aPackage=' + args.package,
                             '-Pnx2aVersionCode=' + str(args.version_code), '-Pnx2aVersionName=' + args.version_name,
                             '-Pnx2aDebug=' + str(not args.release).lower(), 'assembleRelease'],
                            cwd=project, env=env)
    if result.returncode:
        raise SystemExit(f'The single-screen Android UI build failed (Gradle exit {result.returncode}).')
    apk = stage / 'build/outputs/apk/release/compose-release-unsigned.apk'
    with ZipFile(apk) as shell:
        return [(entry.filename, shell.read(entry), 16384 if entry.filename.startswith('lib/') else 4)
                for entry in shell.infolist() if not entry.is_dir()]
