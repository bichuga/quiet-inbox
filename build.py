from pathlib import Path
import subprocess
import sys
import os

os.chdir(Path(__file__).parent)
run = lambda *cmd: subprocess.run(cmd, check=True)
run(sys.executable, 'notices.py')
run(sys.executable, '-m', 'PyInstaller', '--noconfirm', '--onefile', '--windowed',
    '--name', 'QuietInbox', '--icon', 'quiet.ico', '--add-data', 'quiet.ico;.',
    '--add-data', 'mark.png;.', '--add-data', 'NOTICES.txt;.', '--exclude-module', 'PIL',
    '--exclude-module', 'numpy', '--exclude-module', 'setuptools',
    '--hidden-import', 'win32timezone', 'desktop.py')
run('dist/QuietInbox.exe', '--self-test')
if '--portable-only' not in sys.argv:
    run(os.environ.get('WIX_EXE', 'wix'), 'build', '-arch', 'x64', 'installer.wxs',
        '-o', 'dist/QuietInbox-Setup.msi')
