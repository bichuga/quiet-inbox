"""Keep Telegram authorization in the current Windows user's credential store."""
from struct import error as StructError

import pywintypes
import win32cred
import winerror
from telethon.sessions import StringSession

SESSION_TARGET = 'Quiet Inbox - Telegram session'


def load_session(api_id):
    try:
        entry = win32cred.CredRead(SESSION_TARGET, win32cred.CRED_TYPE_GENERIC)
        stored_id, token = entry['CredentialBlob'].decode('utf-16-le').split(':', 1)
        if stored_id == str(api_id) and token:
            session = StringSession(token)
            if session.auth_key:
                return session
    except (pywintypes.error, ValueError, StructError, KeyError, AttributeError):
        pass
    return None


def remember_session(api_id, session):
    token = session.save()
    if not token:
        return False
    try:
        win32cred.CredWrite({
            'Type': win32cred.CRED_TYPE_GENERIC,
            'TargetName': SESSION_TARGET,
            'UserName': 'Quiet Inbox',
            'CredentialBlob': f'{api_id}:{token}',
            'Persist': win32cred.CRED_PERSIST_LOCAL_MACHINE,
        }, 0)
    except pywintypes.error:
        return False
    return True


def forget_session():
    try:
        win32cred.CredDelete(SESSION_TARGET, win32cred.CRED_TYPE_GENERIC)
    except pywintypes.error as exc:
        return exc.winerror == winerror.ERROR_NOT_FOUND
    return True
