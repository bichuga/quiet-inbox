"""Quiet Inbox. Optional local Telegram client. Run with --help before signing in."""
import argparse
import asyncio
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from getpass import getpass

import pywintypes
import win32cred
import winerror
from telethon import TelegramClient, events, functions, types
from telethon.sessions import MemorySession


API_TARGET = 'Quiet Inbox - Telegram API'


def valid_api(api_id, api_hash):
    return (bool(re.fullmatch('[0-9]{1,10}', api_id)) and 0 < int(api_id) < 2**31
            and bool(re.fullmatch('[a-fA-F0-9]{32}', api_hash)))


def saved_api():
    try:
        entry = win32cred.CredRead(API_TARGET, win32cred.CRED_TYPE_GENERIC)
        api_id, api_hash = entry['CredentialBlob'].decode('utf-16-le').split(':', 1)
        if not valid_api(api_id, api_hash):
            raise ValueError
        return int(api_id), api_hash, False
    except pywintypes.error as exc:
        save = exc.winerror == winerror.ERROR_NOT_FOUND
    except (ValueError, KeyError, AttributeError):
        save = False

    return None, None, save


def api_credentials():
    api_id, api_hash, save = saved_api()
    if api_id:
        print('Using API credentials from Windows Credential Manager.')
        return api_id, api_hash, False
    if save:
        print('After sign-in, Windows Credential Manager will remember the API ID and hash on this PC.')
    else:
        print('Could not read saved API credentials. Using manual entry for this run only.')
    print('Get your API credentials from https://my.telegram.org under API development tools.')
    while True:
        api_id = input('API ID: ').strip()
        api_hash = getpass('API hash (hidden): ').strip()
        if valid_api(api_id, api_hash):
            return int(api_id), api_hash, save
        print('Check the numeric API ID and the 32-character hexadecimal API hash.')


def remember_api(api_id, api_hash):
    # Keep both values in the protected blob, out of the visible username.
    try:
        win32cred.CredWrite({
            'Type': win32cred.CRED_TYPE_GENERIC,
            'TargetName': API_TARGET,
            'UserName': 'Quiet Inbox',
            'CredentialBlob': f'{api_id}:{api_hash}',
            'Persist': win32cred.CRED_PERSIST_LOCAL_MACHINE,
        }, 0)
    except pywintypes.error:
        print('Windows could not save API credentials. You can continue this session.')
        return False
    else:
        print('API credentials saved in Windows Credential Manager for Preview and Live.')
        return True


def unknown(user):
    return (isinstance(user, types.User) and user.id != 777000
            and not (user.min or user.is_self or user.contact or user.mutual_contact
                     or user.bot or user.deleted or user.verified or user.support))


@dataclass
class OpeningChat:
    peer: types.InputPeerUser
    user: types.User
    messages: list[types.Message]


async def find_opening_chat(client, event):
    if not event.is_private or event.out or event.sender_id != event.chat_id:
        return
    if not unknown(await event.get_sender()):
        return
    peer = await event.get_input_chat()
    if not isinstance(peer, types.InputPeerUser) or peer.user_id != event.sender_id:
        return

    # Only act on the first visible message. Allow a small burst from the same
    # sender, but skip if there is older history, a reply or a service message.
    history = await client.get_messages(peer, limit=6)
    if not history or len(history) >= 6 or history[-1].id != event.id:
        return
    if any(not isinstance(m, types.Message) or m.out or m.sender_id != peer.user_id
           for m in history):
        return

    # Recheck contact and chat state after fetching history. Skip uncertain cases.
    result = await client(functions.messages.GetPeerDialogsRequest(
        [types.InputDialogPeer(peer)]))
    user = next((u for u in result.users if u.id == peer.user_id), None)
    if not unknown(user) or len(result.dialogs) != 1:
        return
    d = result.dialogs[0]
    if (not isinstance(d, types.Dialog) or d.peer != types.PeerUser(peer.user_id)
            or d.folder_id or d.pinned or isinstance(d.draft, types.DraftMessage)
            or d.top_message != history[0].id or d.unread_count != len(history)
            or d.read_outbox_max_id or d.notify_settings.mute_until is not None):
        return

    return OpeningChat(peer, user, history)


async def filter_opening_chat(client, opening, apply, still_live=lambda: True):
    peer = opening.peer
    if not apply or not still_live():
        print(f'Preview: would mute and archive user {peer.user_id}.')
        return 'preview'
    # A mute keeps subsequent messages in the archive. No deletion or blocking.
    settings = types.InputPeerNotifySettings(
        mute_until=datetime(2038, 1, 19, 3, 14, 7, tzinfo=timezone.utc))
    ok = await client(functions.account.UpdateNotifySettingsRequest(
        types.InputNotifyPeer(peer), settings))
    if not ok:
        print(f'Mute declined for {peer.user_id}. Skipped archive.')
        return 'failed'
    print(f'Muted {peer.user_id}.')
    try:
        await client.edit_folder(peer, folder=1)
    except Exception:
        print(f'Archive failed for {peer.user_id}. This chat is already muted.')
        return 'partial'
    print(f'Archived {peer.user_id}.')
    return 'archived'


async def inspect_chat(client, event, apply, still_live=lambda: True):
    opening = await find_opening_chat(client, event)
    if opening:
        return await filter_opening_chat(client, opening, apply, still_live)


async def run(apply):
    print('Quiet Inbox | LIVE - mute and archive new chats from unknown senders' if apply else
          'Quiet Inbox | PREVIEW - no chats will be changed')
    print('This creates a full Telegram login in memory. Never share your codes.')
    api_id, api_hash, save_api = api_credentials()
    client = TelegramClient(MemorySession(), api_id, api_hash,
                            device_model='Quiet Inbox', sequential_updates=True)
    signed_in = False
    handle = None
    try:
        await client.start(phone=lambda: getpass('Phone with country code (hidden): '),
                           code_callback=lambda: getpass('Telegram login code (hidden): '))
        signed_in = True
        if save_api:
            remember_api(api_id, api_hash)

        @client.on(events.NewMessage(incoming=True))
        async def handle(event):
            try:
                await inspect_chat(client, event, apply)
            except Exception as error:
                print(f'Could not finish checking chat {event.chat_id} ({type(error).__name__}).')

        print('LIVE: matching chats will be muted and archived.' if apply else
              'PREVIEW: no chats will be changed. Restart with --apply to enable.')
        print('Watching new messages. Press Ctrl+C once to stop and sign out.')
        await client(functions.updates.GetStateRequest())
        await client.disconnected
    finally:
        if handle is not None:
            client.remove_event_handler(handle)
        try:
            if signed_in:
                if not client.is_connected():
                    await asyncio.wait_for(client.connect(), timeout=8)
                if not await asyncio.wait_for(client.log_out(), timeout=8):
                    raise RuntimeError('Logout failed')
                print('Signed out.')
        except Exception:
            print('Sign-out unconfirmed. End Quiet Inbox in Telegram > Settings > Devices.')
        finally:
            if client.is_connected():
                await client.disconnect()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true',
                        help='Mute and archive new private chats from unknown people. Default: preview.')
    parser.add_argument('--shortcut', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        asyncio.run(run(args.apply))
    except KeyboardInterrupt:
        pass
    except Exception as error:
        print(f'Stopped ({type(error).__name__}). Check credentials, connection and Telegram > Devices.')
        raise SystemExit(1)
    finally:
        if args.shortcut:
            try:
                input('Press Enter to close.')
            except (EOFError, KeyboardInterrupt):
                pass

