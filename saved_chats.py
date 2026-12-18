"""Local copies of chats the user chose to block. Protect their contents with DPAPI."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import gzip
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3

from PIL import Image
import win32crypt
from win32cryptcon import CRYPTPROTECT_UI_FORBIDDEN


def protect(data):
    return win32crypt.CryptProtectData(data, 'Quiet Inbox saved chat', None, None, None, CRYPTPROTECT_UI_FORBIDDEN)


def unprotect(data):
    return win32crypt.CryptUnprotectData(data, None, None, None, CRYPTPROTECT_UI_FORBIDDEN)[1]


class SavedChats:
    def __init__(self, path=None):
        self.path = (Path(path) if path is not None else
                     Path(os.environ['LOCALAPPDATA']) / 'Quiet Inbox' / 'saved-chats.sqlite3').absolute()

    @contextmanager
    def database(self, write=False):
        if write:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        # Read-only connections never create a database when no chat has been saved.
        connection = sqlite3.connect(self.path) if write else sqlite3.connect(
            self.path.as_uri() + '?mode=ro', uri=True)
        with closing(connection) as db, db:
            if write:
                db.execute('PRAGMA secure_delete=ON')
                db.execute('''CREATE TABLE IF NOT EXISTS chats (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    info BLOB NOT NULL, history BLOB NOT NULL, photo BLOB,
                    deleted INTEGER NOT NULL DEFAULT 0
                )''')
            yield db

    def save(self, sender_id, name, messages, image):
        metadata = dict(sender_id=sender_id, name=name, date=datetime.now(timezone.utc).isoformat(),
                        has_photo=image is not None)
        photo = None
        if image is not None:
            with BytesIO() as buffer:
                image.save(buffer, format='JPEG', quality=94)
                photo = protect(buffer.getvalue())
        info = protect(json.dumps(metadata).encode('utf-8'))
        history = protect(gzip.compress(json.dumps(messages).encode('utf-8')))
        with self.database(write=True) as db:
            return db.execute('INSERT INTO chats(info, history, photo) VALUES (?, ?, ?)',
                              (info, history, photo)).lastrowid

    def list(self):
        if not self.path.is_file():
            return []
        with self.database() as db:
            return [(key, json.loads(unprotect(info)), deleted)
                    for key, info, deleted in db.execute(
                        'SELECT id, info, deleted FROM chats ORDER BY id DESC')]

    def messages(self, key):
        with self.database() as db:
            row = db.execute('SELECT history FROM chats WHERE id=?', (key,)).fetchone()
        return json.loads(gzip.decompress(unprotect(row[0]))) if row else []

    def image(self, key):
        with self.database() as db:
            row = db.execute('SELECT photo FROM chats WHERE id=?', (key,)).fetchone()
        if row and row[0]:
            with Image.open(BytesIO(unprotect(row[0])), formats=['JPEG']) as photo:
                return photo.convert('RGB')

    def mark_deleted(self, key):
        with self.database(write=True) as db:
            db.execute('UPDATE chats SET deleted=1 WHERE id=?', (key,))

    def mark_blocked(self, key):
        with self.database(write=True) as db:
            row = db.execute('SELECT info FROM chats WHERE id=?', (key,)).fetchone()
            if row:
                info = json.loads(unprotect(row[0]))
                info['blocked'] = True
                db.execute('UPDATE chats SET info=? WHERE id=?',
                           (protect(json.dumps(info).encode('utf-8')), key))

    def mark_unblocked(self, sender_id):
        if not self.path.is_file():
            return
        entries = [(key, info) for key, info, _ in self.list() if info['sender_id'] == sender_id]
        with self.database(write=True) as db:
            for key, info in entries:
                info['blocked'] = False
                db.execute('UPDATE chats SET info=? WHERE id=?',
                           (protect(json.dumps(info).encode('utf-8')), key))

    def remove_sender(self, sender_id):
        keys = [(key,) for key, info, _ in self.list() if info['sender_id'] == sender_id]
        with self.database(write=True) as db:
            db.executemany('DELETE FROM chats WHERE id=?', keys)
