"""Exercise desktop session lifecycle with fake Telegram and a temporary vault entry."""
import asyncio
import subprocess
import sys
import tkinter as tk
import uuid
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace

from telethon.crypto import AuthKey

from desktop import Window
import session_vault


API_ID = 12345678
API_HASH = '0' * 32
DUMMY_KEY = bytes(range(256))
PREFIX = 'Quiet Inbox test - Telegram session '


class SampleClient:
    def __init__(self, session, *_args, **_kwargs):
        self.session = session
        self.disconnected = asyncio.get_running_loop().create_future()
        self.connect = AsyncMock()
        self.get_me = AsyncMock(return_value=SimpleNamespace(id=123))
        self.log_out = AsyncMock(return_value=True)
        self.disconnect = AsyncMock()

    def is_connected(self):
        return self.connect.await_count and not self.disconnect.await_count

    async def iter_dialogs(self, **_kwargs):
        for dialog in ():
            yield dialog

    def add_event_handler(self, *_args):
        pass

    def remove_event_handler(self, *_args):
        pass


async def fake_scan(client):
    await client.connect()
    client.session.set_dc(2, '192.0.2.1', 443)
    client.session.auth_key = AuthKey(DUMMY_KEY)


async def run_case(case):
    root = tk.Tk()
    root.withdraw()
    app = Window(root, lambda: (API_ID, API_HASH, False))
    client = None

    def make_client(*args, **kwargs):
        nonlocal client
        client = SampleClient(*args, **kwargs)
        if case == 'offline':
            client.connect.side_effect = OSError
        if case == 'revoked':
            client.get_me.return_value = None
        if case == 'unconfirmed-sign-out':
            client.log_out.return_value = False
        return client

    try:
        with (patch('desktop.TelegramClient', side_effect=make_client),
              patch.object(app, 'authenticate', side_effect=fake_scan) as scan,
              patch('desktop.load_mode', return_value='block' if case == 'resume' else 'preview') as mode,
              patch('desktop.messagebox.showerror') as error,
              patch('desktop.messagebox.showwarning') as warning):
            if case in ('first', 'one-time'):
                app.start(API_ID, API_HASH, False, remember=case == 'first')
            else:
                assert app.saved_login
                app.resume_saved()
            if case in ('offline', 'revoked'):
                await app.task
                error.assert_not_called()
                messages = [w['text'] for w in app.box.winfo_children() if isinstance(w, tk.Label)]
                assert any('no longer valid' in line or 'Could not connect' in line for line in messages)
                scan.assert_not_awaited()
                client.log_out.assert_not_awaited()
                assert bool(session_vault.load_session(API_ID)) == (case == 'offline')
                return

            for _ in range(50):
                if app.review or app.task.done():
                    break
                await asyncio.sleep(0)
            assert app.review and app.live == (case == 'resume')
            assert (app.auto_spam is not None) == (case == 'resume')
            mode.assert_called_once_with(123)
            error.assert_not_called()
            if case in ('first', 'one-time'):
                scan.assert_awaited_once()
            else:
                scan.assert_not_awaited()
                client.get_me.assert_awaited_once()
                assert client.session.auth_key.key == DUMMY_KEY

            sign_out = case in ('sign-out', 'unconfirmed-sign-out')
            if sign_out:
                app.sign_out()
            else:
                app.close()
            await app.task
            if sign_out or case == 'one-time':
                client.log_out.assert_awaited_once()
                assert session_vault.load_session(API_ID) is None
            else:
                client.log_out.assert_not_awaited()
                assert session_vault.load_session(API_ID).auth_key.key == DUMMY_KEY
            client.disconnect.assert_awaited_once()
            assert warning.call_count == (case == 'unconfirmed-sign-out')
    finally:
        if app.task and not app.task.done():
            app.task.cancel()
            await asyncio.gather(app.task, return_exceptions=True)
        root.destroy()


if __name__ == '__main__':
    if len(sys.argv) == 2:
        target = sys.argv[1]
        assert target.startswith(PREFIX)
        session_vault.SESSION_TARGET = target
        asyncio.run(run_case('resume'))
        print('OK saved session restored in a fresh process without QR')
    else:
        session_vault.SESSION_TARGET = PREFIX + str(uuid.uuid4())
        try:
            asyncio.run(run_case('first'))
            assert session_vault.load_session(API_ID + 1) is None
            subprocess.run([sys.executable, __file__, session_vault.SESSION_TARGET], check=True)
            for case in ('offline', 'sign-out', 'first', 'unconfirmed-sign-out', 'one-time', 'first', 'revoked'):
                asyncio.run(run_case(case))
            print('OK remembered close, temporary close, sign-out, offline retry and revoked session')
        finally:
            assert session_vault.forget_session()
