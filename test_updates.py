"""Offline regression tests for GitHub release selection and verification."""
import hashlib
from io import BytesIO
import shutil
from threading import Event
from unittest.mock import patch

import updates

payload = b'fictional MSI'
tag = 'v2.10.0'
checksum = hashlib.sha256(payload).hexdigest()
asset = {
    'name': updates.INSTALLER,
    'state': 'uploaded',
    'digest': 'sha256:' + checksum,
    'size': len(payload),
    'browser_download_url': f'{updates.RELEASES}/download/{tag}/{updates.INSTALLER}',
}
release = {'tag_name': tag, 'assets': [asset]}
update = updates.parse_release(release, current='2.9.0')
assert update and update.digest == checksum and update.size == len(payload)
assert updates.parse_release(release, current='2.10.0') is None
assert updates.parse_release(release, current='3.0.0') is None
assert updates.parse_release({**release, 'prerelease': True}, current='2.9.0') is None
assert updates.parse_release({**release, 'tag_name': '../../other'}, current='2.9.0') is None
for changed in ({'browser_download_url': 'https://example.org/setup.msi'},
                {'digest': None}, {'size': updates.MAX_INSTALLER + 1}):
    bad = updates.parse_release({**release, 'assets': [{**asset, **changed}]}, current='2.9.0')
    assert bad and bad.digest is None

cancelled = Event()
with patch('updates.open_github', return_value=BytesIO(payload)):
    package = updates.download_update(update, cancelled)
    try:
        assert package.read_bytes() == payload
    finally:
        shutil.rmtree(package.parent)

for data in (payload[:-1], bytes(len(payload)), payload + b'x', payload):
    if data == payload:
        cancelled.set()
    with patch('updates.open_github', return_value=BytesIO(data)):
        try:
            updates.download_update(update, cancelled)
        except ValueError:
            pass
        else:
            raise AssertionError('Invalid or cancelled MSI accepted')
print('OK newer release selection, official download URL, checksum, size and cancellation')
