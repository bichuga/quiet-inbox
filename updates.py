"""Download verified Windows installers from the official GitHub repository."""
import base64
import ctypes
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

VERSION = '1.1.0'
RELEASES = 'https://github.com/bichuga/quiet-inbox/releases'
LATEST = 'https://api.github.com/repos/bichuga/quiet-inbox/releases/latest'
INSTALLER = 'QuietInbox-Setup.msi'
MAX_INSTALLER = 100 * 1024 * 1024


@dataclass(frozen=True)
class Update:
    tag: str
    digest: str | None
    size: int

    @property
    def url(self):
        return f'{RELEASES}/download/{self.tag}/{INSTALLER}'


class ReleaseRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        dest = urlsplit(newurl)
        if (not req.full_url.startswith(RELEASES + '/download/') or
                dest.scheme != 'https' or dest.netloc != 'release-assets.githubusercontent.com'):
            raise ValueError('Unexpected GitHub redirect')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def parse_release(data, current=VERSION):
    tag = data.get('tag_name')
    if data.get('draft') or data.get('prerelease') or not isinstance(tag, str):
        return None
    if not re.fullmatch(r'v(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}', tag):
        return None
    if tuple(map(int, tag[1:].split('.'))) <= tuple(map(int, current.split('.'))):
        return None
    for asset in data.get('assets', []):
        if asset.get('name') == INSTALLER and asset.get('state') == 'uploaded':
            digest, size = asset.get('digest'), asset.get('size')
            if (isinstance(digest, str) and re.fullmatch(r'sha256:[0-9a-f]{64}', digest)
                    and type(size) is int and 0 < size <= MAX_INSTALLER):
                update = Update(tag, digest.removeprefix('sha256:'), size)
                if asset.get('browser_download_url') == update.url:
                    return update
    return Update(tag, None, 0)


def open_github(url):
    headers = {'User-Agent': f'QuietInbox/{VERSION}'}
    if url == LATEST:
        headers.update({'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28'})
    return build_opener(ReleaseRedirect()).open(Request(url, headers=headers), timeout=12)


def check_release():
    with open_github(LATEST) as response:
        data = response.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise ValueError('GitHub release metadata is too large')
    return parse_release(json.loads(data))


def download_update(update, cancelled):
    directory = Path(tempfile.mkdtemp(prefix='QuietInbox-update-'))
    package = directory / INSTALLER
    digest = hashlib.sha256()
    received = 0
    deadline = time.monotonic() + 180
    try:
        with open_github(update.url) as response, package.open('xb') as file:
            while chunk := response.read1(128 * 1024):
                received += len(chunk)
                if cancelled.is_set() or received > update.size or time.monotonic() > deadline:
                    raise ValueError('Unexpected installer size or download timed out')
                digest.update(chunk)
                file.write(chunk)
        if received != update.size or digest.hexdigest() != update.digest:
            raise ValueError('Installer checksum did not match GitHub')
        return package
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        raise


def is_installed():
    local = os.environ.get('LOCALAPPDATA')
    return bool(local and getattr(sys, 'frozen', False) and
                Path(sys.executable).resolve() == Path(local, 'Programs', 'Quiet Inbox Desktop', 'QuietInbox.exe').resolve())


# The one-file launcher still holds the installed EXE open after Python exits.
# Wait for both processes before letting Windows Installer replace the file.
INSTALL_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$app = $env:QUIET_UPDATE_EXE
$installer = $env:QUIET_UPDATE_MSI
$log = Join-Path ([IO.Path]::GetDirectoryName($installer)) 'install.log'
try {
    $appProcess = Get-Process -Id $env:QUIET_UPDATE_PID -ErrorAction SilentlyContinue
    $launcher = Get-Process -Id $env:QUIET_UPDATE_PARENT -ErrorAction SilentlyContinue
    if ($appProcess) { Wait-Process -InputObject $appProcess -Timeout 120 }
    if ($launcher -and $launcher.Path -eq $app) { Wait-Process -InputObject $launcher -Timeout 30 }
    $sha256 = [Security.Cryptography.SHA256]::Create()
    $stream = [IO.File]::OpenRead($installer)
    try {
        $digest = [BitConverter]::ToString($sha256.ComputeHash($stream)).Replace('-', '')
    } finally {
        $stream.Dispose()
        $sha256.Dispose()
    }
    if ($digest -ne $env:QUIET_UPDATE_HASH) {
        throw 'The downloaded installer failed verification.'
    }
    $argsForMsi = @('/i', ('"' + $installer + '"'), '/passive', '/norestart', '/l*v', ('"' + $log + '"'))
    $result = Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\msiexec.exe') -ArgumentList $argsForMsi -PassThru -Wait
    if ($result.ExitCode -eq 3010) { throw 'Restart Windows to finish installing the update.' }
    if ($result.ExitCode -ne 0) { throw "Windows Installer returned code $($result.ExitCode)." }
    Remove-Item -LiteralPath $log -Force -ErrorAction SilentlyContinue
} catch {
    Add-Type -AssemblyName System.Windows.Forms
    [void][Windows.Forms.MessageBox]::Show("Quiet Inbox could not finish updating. ${_}", 'Quiet Inbox update')
} finally {
    Remove-Item -LiteralPath $installer -Force -ErrorAction SilentlyContinue
    if (!(Test-Path -LiteralPath $log)) {
        Remove-Item -LiteralPath ([IO.Path]::GetDirectoryName($installer)) -ErrorAction SilentlyContinue
    }
}
Remove-Item Env:QUIET_UPDATE_EXE,Env:QUIET_UPDATE_MSI,Env:QUIET_UPDATE_HASH,Env:QUIET_UPDATE_PID,Env:QUIET_UPDATE_PARENT
if (Test-Path -LiteralPath $app) { Start-Process -FilePath $app }
"""


def launch_install(package, update):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith('_PYI_') and k.upper() != 'PSMODULEPATH'}
    env.update(QUIET_UPDATE_EXE=sys.executable, QUIET_UPDATE_MSI=str(package),
               QUIET_UPDATE_HASH=update.digest, QUIET_UPDATE_PID=str(os.getpid()),
               QUIET_UPDATE_PARENT=str(os.getppid()), PYINSTALLER_RESET_ENVIRONMENT='1')
    powershell = Path(os.environ['SystemRoot'], 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')
    script = base64.b64encode(INSTALL_SCRIPT.encode('utf-16-le')).decode('ascii')
    ctypes.windll.kernel32.SetDllDirectoryW(None)
    try:
        subprocess.Popen([str(powershell), '-NoProfile', '-NonInteractive', '-EncodedCommand', script],
                         env=env, cwd=package.parent.parent, creationflags=subprocess.CREATE_NO_WINDOW)
    finally:
        if getattr(sys, 'frozen', False):
            ctypes.windll.kernel32.SetDllDirectoryW(sys._MEIPASS)
