from pathlib import Path
from shutil import copy2, make_archive
import subprocess
import sys
import os
from uuid import UUID, uuid5
from xml.etree.ElementTree import Element, SubElement, ElementTree, indent

os.chdir(Path(__file__).resolve().parent)
APP = Path('dist/QuietInbox')
NS = 'http://wixtoolset.org/schemas/v4/wxs'
COMPONENT_NAMESPACE = UUID('495574b8-6894-45ea-be65-01b02075445c')


def run(*args):
    subprocess.run(args, check=True)


def runtime_manifest():
    """Install replaceable runtime files with per-user component key paths."""
    wix = Element('Wix', xmlns=NS)
    fragment = SubElement(wix, 'Fragment')
    root = SubElement(fragment, 'DirectoryRef', Id='INSTALLDIR')
    group = SubElement(fragment, 'ComponentGroup', Id='QtRuntime')

    def include(parent, folder):
        for path in sorted(folder.iterdir()):
            component_uuid = uuid5(COMPONENT_NAMESPACE, path.relative_to(APP).as_posix())
            key = component_uuid.hex
            if path.is_dir():
                directory = SubElement(parent, 'Directory', Id='D' + key, Name=path.name)
                include(directory, path)
                component = SubElement(directory, 'Component', Id='C' + key, Guid=str(component_uuid))
                SubElement(component, 'RemoveFolder', Id='R' + key, On='uninstall')
            else:
                component = SubElement(parent, 'Component', Id='C' + key, Guid=str(component_uuid))
                SubElement(component, 'File', Id='F' + key, Source=str(path.resolve()))
            SubElement(component, 'RegistryValue', Root='HKCU', Key=r'Software\QuietInboxDesktop\Runtime',
                       Name=key, Value='1', Type='integer', KeyPath='yes')
            SubElement(group, 'ComponentRef', Id='C' + key)

    runtime = APP / '_internal'
    directory = SubElement(root, 'Directory', Id='RuntimeDir', Name=runtime.name)
    include(directory, runtime)
    cleanup = SubElement(directory, 'Component',
                         Id='RuntimeCleanup', Guid='85531943-02f5-4c6f-bc72-d1e359b0e76e')
    SubElement(cleanup, 'RemoveFolder', Id='RemoveRuntimeDir', On='uninstall')
    SubElement(cleanup, 'RegistryValue', Root='HKCU', Key=r'Software\QuietInboxDesktop\Runtime',
               Name='Installed', Value='1', Type='integer', KeyPath='yes')
    SubElement(group, 'ComponentRef', Id='RuntimeCleanup')
    indent(wix)
    manifest = Path('build/qt-runtime.wxs')
    ElementTree(wix).write(manifest, encoding='utf-8', xml_declaration=True)
    return manifest


run(sys.executable, 'notices.py')
run(sys.executable, '-m', 'PyInstaller', '--noconfirm', '--onedir', '--windowed',
    '--name', 'QuietInbox', '--icon', 'quiet.ico', '--add-data', 'quiet.ico;.',
    '--add-data', 'mark.png;.', '--exclude-module', 'numpy', '--exclude-module', 'setuptools',
    '--hidden-import', 'win32timezone', 'desktop.py')
# The widgets UI uses Qt's raster renderer and does not use the software OpenGL fallback.
(APP / '_internal/PySide6/opengl32sw.dll').unlink(missing_ok=True)
copy2('NOTICES.txt', APP)
run(str(APP / 'QuietInbox.exe'), '--self-test')
make_archive('dist/QuietInbox-Portable', 'zip', root_dir=APP.parent, base_dir=APP.name)
if '--portable-only' not in sys.argv:
    run(os.environ.get('WIX_EXE', 'wix'), 'build', '-arch', 'x64', 'installer.wxs',
        str(runtime_manifest()), '-o', 'dist/QuietInbox-Setup.msi')
