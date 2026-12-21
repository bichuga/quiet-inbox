"""Collect the redistribution notices from the Windows build environment."""
import sys
from importlib.metadata import distribution
from pathlib import Path

prefix = Path(sys.base_prefix)
texts = ['Quiet Inbox 1.8.1  /  Third-party notices', 'Python', (prefix/'LICENSE.txt').read_text(encoding='utf-8')]
for path in prefix.glob('tcl/*/license.terms'):
    texts.extend([path.parent.name, path.read_text(encoding='utf-8', errors='replace')])
for name in ('Telethon', 'pywin32', 'Pillow', 'qrcode', 'pyaes', 'pyasn1', 'rsa', 'colorama', 'pyinstaller'):
    dist = distribution(name)
    path = next(f for f in dist.files if (str(f) == 'win32/License.txt' if name == 'pywin32'
                else f.name.lower().startswith(('license', 'copying'))))
    texts.extend([name + ' ' + dist.version, Path(path.locate()).read_text(encoding='utf-8', errors='replace')])
Path('NOTICES.txt').write_text('\n\n'.join(texts), encoding='utf-8')

