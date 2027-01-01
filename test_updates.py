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


async def test_update_banner():
    from desktop import Window, make_window

    qt, root = make_window()
    app = Window(root, lambda: (None, None, False))
    assert app.update_banner.isHidden()
    with (patch('updates.check_release', return_value=update),
          patch('updates.is_installed', return_value=True),
          patch('desktop.messagebox.askyesno', return_value=False) as offer):
        await app.check_update(manual=False)
        assert not app.update_banner.isHidden()
        assert '2.10.0' in app.update_notice.text()
        qt.processEvents()
        await app.update_task
        offer.assert_called_once()
        assert not app.update_banner.isHidden()  # Later leaves the banner available.
        app.page('CONNECT', 'Reconnect')
        assert not app.update_banner.isHidden()
        app.update_cta.click()
        await app.update_task
        assert offer.call_count == 2
    with patch('updates.check_release', return_value=None):
        await app.check_update(manual=False)
        assert app.update_banner.isHidden()


if __name__ == '__main__':
    import asyncio

    asyncio.run(test_update_banner())
    print('OK automatic update banner, Later, page transition, and retry')
