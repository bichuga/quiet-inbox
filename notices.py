"""Collect the redistribution notices from the Windows build environment."""
import sys
from importlib.metadata import distribution
from pathlib import Path

prefix = Path(sys.base_prefix)
texts = ['Quiet Inbox 2.0.2  /  Third-party notices', 'Python', (prefix/'LICENSE.txt').read_text(encoding='utf-8')]
texts.extend([
    'Qt 6.11.3, PySide6 Essentials 6.11.3, and Shiboken 6.11.3',
    'Copyright (C) The Qt Company Ltd. and other contributors. '
    'Quiet Inbox uses these libraries under the GNU Lesser General Public License version 3. '
    'You may modify and replace these libraries and reverse engineer the application to debug '
    'your modifications. The complete corresponding Qt and PySide6/Shiboken source archives '
    'are provided alongside the installer at https://github.com/bichuga/quiet-inbox/releases/tag/v2.0.2.',
    'To use compatible replacements, close Quiet Inbox and replace the corresponding DLLs, '
    'Python extensions, and plugins under _internal next to QuietInbox.exe. Keep their filenames '
    'and relative paths. You can use either the installed app or an extracted copy of the portable '
    'archive. Launch QuietInbox.exe again. The archives include build instructions and third-party notices.',
])
for license_name in ('LGPL-3.0-only.txt', 'GPL-3.0-only.txt'):
    texts.append((Path('docs/licenses') / license_name).read_text(encoding='utf-8'))
for name in ('Telethon', 'pywin32', 'Pillow', 'qrcode', 'pyaes', 'pyasn1', 'rsa', 'colorama', 'pyinstaller'):
    dist = distribution(name)
    path = next(f for f in dist.files if (str(f) == 'win32/License.txt' if name == 'pywin32'
                else f.name.lower().startswith(('license', 'copying'))))
    texts.extend([name + ' ' + dist.version, Path(path.locate()).read_text(encoding='utf-8', errors='replace')])
Path('NOTICES.txt').write_text('\n\n'.join(texts), encoding='utf-8')

