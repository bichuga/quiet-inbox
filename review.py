"""Review private chats in memory. Each moderation request needs a user action."""
import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import tkinter as tk
from tkinter import messagebox, ttk
import unicodedata

from telethon import functions, types, utils
from quiet_inbox import unknown
from photos import Photos, download, photo_key

INK, MUTED, PAPER, ACCENT = '#171833', '#535773', '#f4f5fb', '#5142bc'
GREEN, RED = '#087657', '#b42b49'
MATCHES, ARCHIVE, BLOCKED, SAVED = 'New matches', 'Archived', 'Blocked', 'Saved chats'
STATES = {'preview': 'Preview', 'archived': 'Archived', 'partial': 'Muted', 'failed': 'Check chat'}


def clean(text):
    return ''.join(c for c in text if unicodedata.category(c) not in ('Cf', 'Cc', 'Cs'))


def stamp(date, compact=False):
    if not date:
        return 'Unknown time'
    return date.astimezone().strftime('%d %b  %H:%M' if compact else '%d %b %Y   %H:%M:%S')


def content(message):
    if message.message:
        return message.message
    if message.photo:
        return '[Photo]'
    if message.voice:
        return '[Voice message]'
    if message.video:
        return '[Video]'
    return '[Attachment or service message]'


@dataclass
class Chat:
    user: object
    date: datetime
    status: str
    snippet: str = ''
    saved_id: int | None = None
    has_photo: bool = False

    @property
    def key(self):
        return self.saved_id if self.saved_id is not None else self.user.id

    @property
    def name(self):
        return clean(utils.get_display_name(self.user)).strip()[:100] or self.user.username or f'User {self.user.id}'


async def moderate(client, user, already_blocked=False, already_reported=False):
    """Report first because blocking can remove the reporting option."""
    if not unknown(user):
        return False, False, 'No action taken. This sender is not an unknown private user.'
    peer = utils.get_input_peer(user)
    fresh = await client.get_entity(peer)
    if not unknown(fresh) or fresh.id != user.id:
        return False, False, 'Could not confirm a non-contact. No action taken.'
    sent = already_reported
    report = 'Reported earlier.' if sent else 'Spam reporting unavailable for this chat.'
    if not sent:
        try:
            data = await client(functions.messages.GetPeerSettingsRequest(peer))
            if data.settings.report_spam:
                sent = bool(await client(functions.messages.ReportSpamRequest(peer)))
                report = 'Spam report sent.' if sent else 'Spam report not confirmed.'
        except Exception:
            report = 'Spam report not confirmed.'
    blocked = already_blocked
    if not blocked:
        try:
            blocked = bool(await client(functions.contacts.BlockRequest(peer)))
        except Exception:
            blocked = False
    return blocked, sent, ('Blocked. ' if blocked else 'Block not confirmed. ') + report


async def snapshot(client, store, row, cached_photo=None, *, require_unknown=True):
    peer = utils.get_input_peer(row.user)
    if not isinstance(peer, types.InputPeerUser):
        raise ValueError('Expected a private user')
    fresh = await client.get_entity(peer)
    if (not isinstance(fresh, types.User) or fresh.id != row.user.id or fresh.is_self or
            (require_unknown and not unknown(fresh))):
        raise ValueError('Could not confirm sender')

    history = []
    async for message in client.iter_messages(peer):
        history.append((message.id, message.date.isoformat() if message.date else None,
                        bool(message.out), content(message)))
    newest_id = max((message[0] for message in history), default=0)
    if not newest_id and not require_unknown:
        return peer, 0, None
    photo = cached_photo
    if photo is None and photo_key(fresh):
        photo = await download(client, fresh, True)
        if photo is None:
            photo = await download(client, fresh, False)
        if photo is None:
            raise ValueError('Could not fetch available profile photo')
    key = await asyncio.to_thread(store.save, fresh.id, row.name, history[::-1], photo)
    return peer, newest_id, key


async def delete_saved_history(client, store, peer, newest_id, key):
    # Limit the request to the history already captured. New messages can arrive during a copy.
    if newest_id:
        request = functions.messages.DeleteHistoryRequest(peer, newest_id, revoke=False)
        async with asyncio.timeout(45):
            remaining = None
            while True:
                offset = (await client(request)).offset
                if offset <= 0:
                    break
                if remaining is not None and offset >= remaining:
                    raise RuntimeError('Telegram did not finish clearing the history')
                remaining = offset
    if any(await asyncio.wait_for(client.get_messages(peer, limit=1), 20)):
        return False
    await asyncio.to_thread(store.mark_deleted, key)
    return True


class Review:
    def __init__(self, app, client, saved_only=False):
        self.app, self.client = app, client
        self.px, self.font = app.px, app.font
        self.saved_only = saved_only
        self.rows = {SAVED: {}} if saved_only else {MATCHES: {}, ARCHIVE: {}, BLOCKED: {}, SAVED: {}}
        self.tab = SAVED if saved_only else MATCHES
        self.list_task = self.history_task = self.action = None
        self.bulk = self.bulk_stop = False
        self.reports = set()
        self.offset = 0
        self.active = None
        self.photos = Photos(self)
        self.build()

    def button(self, parent, text, command, bg='#eceafb', fg=ACCENT):
        return tk.Button(parent, text=text, command=command, bg=bg, fg=fg,
                         activebackground='#dedbf6', activeforeground=INK,
                         font=self.font(14, True), padx=self.px(13), pady=self.px(8),
                         relief='flat', bd=0, cursor='hand2')

    def label(self, parent, text, size=14, color=MUTED, bold=False):
        return tk.Label(parent, text=text, bg='white', fg=color, anchor='w',
                        font=self.font(size, bold))

    def build(self):
        a, p = self.app, self.px
        a.page('REVIEW', 'Saved chats' if self.saved_only else 'Chat review')
        box = a.box
        top = tk.Frame(box, bg='white')
        top.pack(fill='x', pady=(p(6), p(13)))
        self.status = self.label(top, '', 14, INK, True)
        self.status.pack(side='left')
        if self.saved_only:
            self.button(top, 'Back', a.close_saved, PAPER, MUTED).pack(side='right')
        else:
            self.button(top, 'Sign out', a.sign_out, PAPER, MUTED).pack(side='right')
            self.mode = self.button(top, '', a.toggle, ACCENT, 'white')
            self.mode.pack(side='right', padx=p(8))
            self.mode_changed()
        bar = tk.Frame(box, bg='white')
        bar.pack(fill='x', pady=(0, p(9)))
        self.tabs = {}
        for tab in self.rows:
            b = self.button(bar, tab, lambda tab=tab: self.switch(tab))
            b.pack(side='left', padx=(0, p(4)))
            self.tabs[tab] = b
        self.button(bar, 'Refresh', self.refresh, 'white').pack(side='right')
        self.hint = self.label(box, '', 13)
        self.hint.pack(fill='x', pady=(0, p(10)))
        middle = tk.Frame(box, bg='white')
        middle.pack(fill='both', expand=True)
        height = max(p(312), min(p(445), a.root.winfo_screenheight()-p(490)-105))
        left = tk.Frame(middle, bg='white', width=p(437), height=height)
        left.pack(side='left', fill='y')
        left.pack_propagate(False)
        style = ttk.Style()
        style.theme_use('clam')
        style.configure('Review.Treeview', rowheight=p(44), font=self.font(14), foreground=INK,
                        background='white', borderwidth=0, fieldbackground='white')
        style.layout('Review.Treeview.Item', [('Treeitem.padding', {'sticky': 'nswe', 'children': [
            ('Treeitem.image', {'side': 'left', 'sticky': ''}),
            ('Treeitem.text', {'side': 'left', 'sticky': 'nswe'})]})])
        style.configure('Review.Treeview.Heading', font=self.font(12, True), background=PAPER,
                        foreground=MUTED, relief='flat', padding=p(7))
        style.map('Review.Treeview', background=[('selected', '#e5e3fb')],
                  foreground=[('selected', ACCENT)])
        self.list = ttk.Treeview(left, columns=('date','state'), show='tree headings',
                                 style='Review.Treeview', selectmode='browse')
        for column, title, width in [('#0','Sender',202), ('date','Local time',118), ('state','Status',90)]:
            self.list.column(column, width=p(width), minwidth=p(50), anchor='w')
            self.list.heading(column, text=title, anchor='w')
        scroll = ttk.Scrollbar(left, command=self.list.yview)
        def scrolled(first, last):
            scroll.set(first, last)
            self.photos.schedule()
        self.list.configure(yscrollcommand=scrolled)
        scroll.pack(side='right', fill='y')
        self.list.pack(fill='both', expand=True)
        self.list.bind('<<TreeviewSelect>>', self.selected)
        self.list.bind('<ButtonRelease-1>', self.avatar_click)
        self.list.bind('<Return>', lambda e: self.photos.toggle(self.active))
        self.list.bind('<Map>', lambda e: self.photos.schedule())
        right = tk.Frame(middle, bg='white', width=p(414), height=height)
        right.pack(side='left', fill='both', expand=True, padx=(p(18), 0))
        right.pack_propagate(False)
        title = tk.Frame(right, bg='white')
        title.pack(fill='x')
        self.view_photo = self.button(title, 'View photo', lambda: self.photos.toggle(self.active), PAPER)
        self.view_photo.pack(side='right')
        self.name = self.label(title, '', 18, INK, True)
        self.name.pack(side='left', fill='x', expand=True)
        self.info = self.label(right, '', 13)
        self.info.pack(fill='x', pady=(0, p(7)))
        panel = self.panel = tk.Frame(right, bg=PAPER)
        panel.pack(fill='both', expand=True)
        panel.bind('<Configure>', self.photos.resize)
        self.body = tk.Text(panel, wrap='word', font=self.font(15), bg=PAPER, fg=INK,
                            bd=0, padx=p(12), pady=p(10), relief='flat', cursor='arrow')
        sc = ttk.Scrollbar(panel, command=self.body.yview)
        self.body.configure(yscrollcommand=sc.set)
        sc.pack(side='right', fill='y')
        self.body.pack(fill='both', expand=True)
        self.body.tag_configure('when', font=self.font(12, True), foreground=ACCENT, spacing3=p(4))
        foot = tk.Frame(box, bg='white')
        foot.pack(fill='x', pady=(p(14), 0))
        self.next = self.button(foot, 'Load more', self.load_more, PAPER)
        self.next.pack(side='left')
        self.delete_all = self.button(foot, 'Delete all', self.start_bulk, RED, 'white')
        self.act = self.button(foot, 'Block & Report', self.confirm, RED, 'white')
        self.act.pack(side='right')
        self.unblock = self.button(foot, 'Unblock', self.confirm_unblock, GREEN, 'white')
        self.older = self.button(foot, 'Older messages', self.history_more, PAPER)
        self.older.pack(side='right', padx=p(8))
        self.note = self.label(box, '', 13)
        self.note.pack(fill='x', pady=(p(10), 0))
        self.switch(self.tab)
        a.root.update_idletasks()
        a.root.minsize(a.root.winfo_reqwidth(), a.root.winfo_reqheight())
        a.root.resizable(True, True)
        if a.root.winfo_ismapped():
            x = max(0, (a.root.winfo_screenwidth() - a.root.winfo_reqwidth()) // 2)
            y = max(0, (a.root.winfo_screenheight() - a.root.winfo_reqheight() - 72) // 2)
            a.root.geometry(f'+{x}+{y}')

    def mode_changed(self):
        self.mode.configure(text='Switch to Preview' if self.app.live else 'Turn on Live mode')
        self.status.configure(text='LIVE    /    Auto-mute and archive on' if self.app.live else
                              'PREVIEW    /    Automatic filtering off', fg=GREEN if self.app.live else ACCENT)

    def write(self, text):
        self.body.configure(state='normal')
        self.body.delete('1.0', 'end')
        self.body.insert('end', text)
        self.body.configure(state='disabled')

    def reset(self):
        self.has_more = False
        self.photos.close()
        if self.history_task:
            self.history_task.cancel()
        self.active = None
        self.name.configure(text='Select a sender')
        self.info.configure(text='Times use this PC’s local time zone.')
        self.write('Choose a name to review messages.\n\nMessage attachments stay in Telegram. Deleted chats may have no messages left to show.')
        self.view_photo.configure(state='disabled')
        self.unblock.pack_forget()
        self.act.configure(state='disabled')
        self.older.configure(state='disabled')

    def switch(self, tab, select=None):
        if self.list_task:
            self.list_task.cancel()
        self.tab = tab
        for key, button in self.tabs.items():
            button.configure(bg=ACCENT if key == tab else PAPER, fg='white' if key == tab else MUTED)
        self.hint.configure(text={
            MATCHES: 'First messages matched since sign-in. Only you can block or report someone.',
            ARCHIVE: 'Archived non-contacts from Telegram, including chats archived outside Quiet Inbox.',
            BLOCKED: 'Your Telegram block list. The time column shows when each person was blocked.',
            SAVED: 'Conversations and profile photos you can review later. The time column shows when each was saved.'
        }[tab])
        self.reset()
        self.photos.clear()
        self.list.delete(*self.list.get_children())
        self.next.configure(state='disabled')
        if tab == BLOCKED:
            self.delete_all.pack(side='left', padx=self.px(6))
        else:
            self.delete_all.pack_forget()
        self.update_bulk_button()
        if tab == MATCHES:
            for row in self.rows[tab].values():
                self.insert(row)
            self.note.configure(text='Waiting for new private chats.' if not self.rows[tab] else 'Select a name to review messages.')
        elif tab == SAVED:
            self.rows[SAVED].clear()
            self.list_task = asyncio.create_task(self.fetch_saved(select))
        else:
            self.rows[tab].clear()
            self.offset = 0
            self.load_more()

    def refresh(self):
        if self.tab == MATCHES and self.active:
            self.history(self.active)
        else:
            self.switch(self.tab)

    async def fetch_saved(self, select):
        try:
            entries = await asyncio.to_thread(self.app.saved_chats.list)
        except Exception:
            if self.tab == SAVED and not self.app.stopping:
                self.note.configure(text='Could not open Saved chats. Click Refresh to try again.')
            return
        if self.tab != SAVED or self.app.stopping:
            return
        for key, info, deleted in entries:
            user = types.User(info['sender_id'], first_name=info['name'])
            row = Chat(user, datetime.fromisoformat(info['date']), 'Deleted' if deleted else 'Saved',
                       saved_id=key, has_photo=info['has_photo'])
            self.rows[SAVED][key] = row
            self.insert(row)
        self.note.configure(text=f'{len(entries)} saved chats.')
        if select in self.rows[SAVED]:
            self.list.selection_set(str(select))
            self.list.see(str(select))

    async def read_saved(self, row):
        try:
            messages = await asyncio.to_thread(self.app.saved_chats.messages, row.saved_id)
            if self.active is not row or self.app.stopping:
                return
            self.write('' if messages else 'No messages were available.')
            self.body.configure(state='normal')
            for _, date, outgoing, text in messages:
                timestamp = stamp(datetime.fromisoformat(date)) if date else stamp(None)
                self.body.insert('end', ('You' if outgoing else 'Received') + '    ' + timestamp + '\n', 'when')
                self.body.insert('end', text + '\n\n', ())
            self.body.configure(state='disabled')
            self.note.configure(text='Deleted from Telegram.' if row.status == 'Deleted' else
                                'Telegram deletion has not been confirmed.')
        except Exception:
            if self.active is row and not self.app.stopping:
                self.write('Could not open this saved chat.')

    def insert(self, row):
        uid = str(row.key)
        values = (stamp(row.date, True), row.status)
        options = dict(text='  ' + row.name, image=self.photos.icon(row), values=values)
        if self.list.exists(uid):
            self.list.item(uid, **options)
        else:
            self.list.insert('', 0 if self.tab == MATCHES else 'end', iid=uid, **options)
        self.photos.schedule()

    def avatar_click(self, event):
        uid = self.list.identify_row(event.y)
        if not uid or self.list.identify_region(event.x, event.y) != 'tree':
            return
        box = self.list.bbox(uid, '#0')
        if box and 0 <= event.x - box[0] <= self.photos.size + self.px(4):
            self.photos.toggle(self.rows[self.tab].get(int(uid)))

    def add(self, user, date, status, message):
        row = Chat(user, date, STATES[status], message)
        self.rows[MATCHES][user.id] = row
        if self.tab == MATCHES:
            self.insert(row)
            self.note.configure(text='New match. Select a sender to review the chat.')
        self.tabs[MATCHES].configure(text=f'New matches ({len(self.rows[MATCHES])})')

    def load_more(self):
        self.next.configure(state='disabled')
        self.note.configure(text='Loading from Telegram…')
        self.list_task = asyncio.create_task(self.fetch(self.tab))

    async def fetch(self, tab):
        try:
            if tab == BLOCKED:
                page = await self.client(functions.contacts.GetBlockedRequest(offset=self.offset, limit=50))
                users = {u.id: u for u in page.users if isinstance(u, types.User)}
                batch = [Chat(users[b.peer_id.user_id], b.date, 'Blocked') for b in page.blocked
                         if isinstance(b.peer_id, types.PeerUser) and b.peer_id.user_id in users]
                self.offset += len(page.blocked)
                more = bool(page.blocked) and self.offset < getattr(page, 'count', 0)
            else:
                # Page through all archive types, showing only non-contact private chats.
                if self.offset == 0:
                    self.dialogs = self.client.iter_dialogs(folder=1).__aiter__()
                batch, more = [], True
                for _ in range(100):
                    try:
                        d = await anext(self.dialogs)
                    except StopAsyncIteration:
                        more = False
                        break
                    self.offset += 1
                    if unknown(d.entity):
                        batch.append(Chat(d.entity, d.date, 'Archived'))
            if self.tab != tab or self.app.stopping:
                return
            for row in batch:
                self.rows[tab][row.user.id] = row
                self.insert(row)
            self.next.configure(state='normal' if more else 'disabled')
            self.note.configure(text=f'{len(self.rows[tab])} senders shown.' + (' Load more to see older entries.' if more else ''))
        except Exception:
            self.note.configure(text='Could not load this list. Check your connection and click Refresh.')

    def selected(self, event=None):
        ids = self.list.selection()
        if ids:
            row = self.rows[self.tab].get(int(ids[0]))
            if row and row is not self.active:
                self.history(row)

    def history(self, row):
        self.reset()
        self.active = row
        self.view_photo.configure(state='normal' if self.photos.key(row) else 'disabled')
        self.name.configure(text=row.name[:32] + ('…' if len(row.name) > 32 else ''))
        handle = '@' + row.user.username if row.user.username else f'ID {row.user.id}'
        self.info.configure(text=f'{handle}\n{row.status}   /   {stamp(row.date)}')
        self.write(row.snippet or 'Loading messages…')
        if row.saved_id is not None:
            self.buttons()
            self.history_task = asyncio.create_task(self.read_saved(row))
            return
        self.note.configure(text='Messages appear oldest first. Selecting a conversation does not mark it read.')
        self.before = 0
        self.buttons()
        self.history_more()

    def history_more(self):
        self.has_more = False
        self.older.configure(state='disabled')
        self.history_task = asyncio.create_task(self.messages(self.active, self.before))

    async def messages(self, row, before):
        try:
            page = await self.client.get_messages(row.user, limit=20, offset_id=before)
            if self.active is not row or self.app.stopping:
                return
            messages = [m for m in page if m is not None]
            if not before:
                self.write('' if messages else 'No messages available. The chat may have been deleted.')
            if messages:
                # Telegram returns each page newest first. Prepend older pages to keep the whole chat in order.
                self.body.configure(state='normal')
                self.body.mark_set('page_start', '1.0')
                self.body.mark_gravity('page_start', 'right')
                for m in reversed(messages):
                    self.body.insert('page_start', ('You' if m.out else 'Received') + '    ' + stamp(m.date) + '\n', 'when')
                    self.body.insert('page_start', content(m) + '\n\n', ())
                self.body.mark_unset('page_start')
                self.body.configure(state='disabled')
                self.body.yview_moveto(0)
                self.before = messages[-1].id
            if len(page) == 20 and self.before != before:
                self.has_more = True
                if self.photos.viewer is None:
                    self.older.configure(state='normal')
            self.buttons()
        except Exception:
            if self.active is row and not self.app.stopping:
                if not before and not row.snippet:
                    self.write('Message history unavailable.')
                self.note.configure(text='Could not load messages. Click Refresh to try again.')
                self.buttons()

    def buttons(self):
        self.update_bulk_button()
        row = self.active
        if not row:
            return
        if row.saved_id is not None:
            self.act.configure(text='Remove saved chat', state='disabled' if self.action else 'normal')
            self.unblock.pack_forget()
            return
        blocked = row.status == 'Blocked'
        sent = row.user.id in self.reports
        label = ('Reported' if sent else 'Report spam') if blocked else ('Block' if sent else 'Block & Report')
        enabled = unknown(row.user) and not (blocked and sent) and not self.action
        self.act.configure(text=label, state='normal' if enabled else 'disabled')
        if blocked:
            self.unblock.pack(side='right', padx=self.px(6), before=self.older)
            self.unblock.configure(state='disabled' if self.action else 'normal')
        else:
            self.unblock.pack_forget()

    def update_bulk_button(self):
        self.delete_all.configure(
            text='Stop after current' if self.bulk else 'Delete all',
            state='normal' if (self.bulk and not self.bulk_stop) or not self.action else 'disabled')

    def start_bulk(self):
        if self.bulk:
            self.bulk_stop = True
            self.update_bulk_button()
            return
        if self.action or self.app.stopping or self.tab != BLOCKED:
            return
        self.action = asyncio.create_task(self.perform_bulk())
        self.buttons()

    async def perform_bulk(self):
        completed = attempted = empty = 0
        last_key = None
        result = ''
        try:
            self.note.configure(text='Checking the Telegram block list…')
            users = {}
            offset = 0
            while True:
                page = await asyncio.wait_for(self.client(functions.contacts.GetBlockedRequest(
                    offset=offset, limit=50)), 25)
                by_id = {u.id: u for u in page.users if isinstance(u, types.User) and not u.is_self}
                for entry in page.blocked:
                    if isinstance(entry.peer_id, types.PeerUser) and entry.peer_id.user_id in by_id:
                        user = by_id[entry.peer_id.user_id]
                        users[user.id] = Chat(user, entry.date, 'Blocked')
                offset += len(page.blocked)
                if not page.blocked or offset >= getattr(page, 'count', 0):
                    break
            if not users:
                result = 'No blocked private chats to delete.'
                return
            if not messagebox.askyesno('Delete all blocked chats?',
                    f'Delete your Telegram chat history for {len(users)} blocked senders?\n\n'
                    'This includes any blocked contacts and leaves the senders blocked.',
                    default='no', icon='warning', parent=self.app.root):
                result = 'Deletion cancelled.'
                return
            self.bulk, self.bulk_stop = True, False
            self.update_bulk_button()
            for row in users.values():
                if self.bulk_stop or self.app.stopping:
                    break
                attempted += 1
                self.note.configure(text=f'Checking chat {attempted} of {len(users)}…')
                try:
                    peer, newest, key = await asyncio.wait_for(
                        snapshot(self.client, self.app.saved_chats, row, require_unknown=False), 90)
                    if key is None:
                        empty += 1
                        continue
                    last_key = key
                    deleted = await delete_saved_history(self.client, self.app.saved_chats, peer, newest, key)
                except Exception:
                    continue
                if deleted:
                    completed += 1
                    self.discard_deleted(row.user.id)
            result = (f'{completed} of {attempted} chats marked Deleted.'
                      + (f' {empty} already had no history.' if empty else '')
                      + (' Stopped.' if self.bulk_stop else '')
                      + (' Check Telegram for any remaining chats.' if completed + empty != attempted else ''))
        except Exception:
            result = 'Could not finish checking the Telegram block list.'
        finally:
            self.action = None
            self.bulk = self.bulk_stop = False
            if not self.app.stopping:
                self.buttons()
                if last_key is not None and self.tab in (BLOCKED, SAVED):
                    self.switch(SAVED, last_key)
                if result:
                    messagebox.showinfo('Delete all', result, parent=self.app.root)

    def discard_deleted(self, uid):
        for tab in (MATCHES, ARCHIVE):
            self.rows[tab].pop(uid, None)
            if tab == self.tab and self.list.exists(str(uid)):
                self.list.delete(str(uid))
        self.tabs[MATCHES].configure(text=f'New matches ({len(self.rows[MATCHES])})')

    def confirm_unblock(self):
        row = self.active
        if self.action or self.app.stopping or not row or row.status != 'Blocked':
            return
        if not messagebox.askyesno('Unblock sender?',
                f'Unblock {row.name} (Telegram ID {row.user.id})?\n\nThey may be able to message you again. '
                'This keeps previous reports, mutes and archive settings in place.',
                parent=self.app.root, default='no'):
            return
        self.action = asyncio.create_task(self.perform_unblock(row))
        self.buttons()
        self.note.configure(text='Waiting for Telegram…')

    async def perform_unblock(self, row):
        uid = row.user.id
        try:
            peer = utils.get_input_peer(row.user)
            ok = await self.client(functions.contacts.UnblockRequest(peer))
        except Exception:
            ok = False
        finally:
            self.action = None
        if self.app.stopping:
            return
        if not ok:
            self.note.configure(text='Unblock not confirmed. Refresh the Blocked list to check.')
            self.buttons()
            return
        self.rows[BLOCKED].pop(uid, None)
        for tab in (MATCHES, ARCHIVE):
            item = self.rows[tab].get(uid)
            if item:
                item.status = 'Archived' if tab == ARCHIVE else 'Unblocked'
                if self.tab == tab:
                    self.insert(item)
        if self.tab == BLOCKED:
            # A removal shifts the server's offsets, so restart pagination.
            self.switch(BLOCKED)
        elif self.active and self.active.user.id == uid:
            self.history(self.active)
        self.buttons()
        self.note.configure(text=f'Unblocked {row.name[:32]}. Previous reports and chat settings are unchanged.')

    def confirm(self):
        row = self.active
        if not row or self.action or self.app.stopping:
            return
        if row.saved_id is not None:
            if messagebox.askyesno('Remove saved chat?', f'Remove {row.name} from Saved chats?',
                                   default='no', parent=self.app.root):
                self.action = asyncio.create_task(self.remove_saved(row))
                self.buttons()
            return
        if not unknown(row.user):
            return
        blocked = row.status == 'Blocked'
        sent = row.user.id in self.reports
        if sent and blocked:
            return
        text = f'{row.name}\nTelegram ID {row.user.id}\n\n'
        if not blocked:
            text += 'Block this sender and delete the chat from your Telegram account?\n\n'
        if not sent:
            text += 'Send a spam report to Telegram if available? Telegram may review messages. Only report actual spam.'
            if not blocked:
                text += ' The block will still be attempted if reporting is unavailable. The chat is deleted only after the block succeeds.'
        if not messagebox.askyesno(self.act['text'], text, default='no', icon='warning', parent=self.app.root):
            return
        self.action = asyncio.create_task(self.perform(row, blocked, sent, self.photos.original))
        self.buttons()
        self.note.configure(text='Waiting for Telegram…')

    async def remove_saved(self, row):
        try:
            await asyncio.to_thread(self.app.saved_chats.remove, row.saved_id)
        except Exception:
            self.note.configure(text='Could not remove this saved chat.')
        else:
            if self.tab == SAVED:
                self.switch(SAVED)
        finally:
            self.action = None
            if not self.app.stopping:
                self.buttons()

    async def perform(self, row, blocked, sent, cached_photo=None):
        key = None
        deleted = False
        result = ''
        try:
            if not blocked:
                try:
                    peer, newest, key = await asyncio.wait_for(
                        snapshot(self.client, self.app.saved_chats, row, cached_photo), 90)
                except Exception:
                    result = 'Could not prepare this chat. No changes were made in Telegram.'
                    return
            success, reported, result = await moderate(self.client, row.user, blocked, sent)
            if reported:
                self.reports.add(row.user.id)
            if success:
                for tab in (MATCHES, ARCHIVE, BLOCKED):
                    rows = self.rows[tab]
                    if row.user.id in rows:
                        rows[row.user.id].status = 'Blocked'
                        if tab == self.tab:
                            self.insert(rows[row.user.id])
            if success and key is not None:
                try:
                    deleted = await delete_saved_history(self.client, self.app.saved_chats, peer, newest, key)
                except Exception:
                    pass
                if deleted:
                    self.discard_deleted(row.user.id)
                    result += ' Deleted from Telegram.'
                else:
                    result += ' Telegram deletion was not confirmed.'
        except Exception:
            result = 'Could not confirm the result. Check the block list and try again later.'
        except asyncio.CancelledError:
            return
        finally:
            self.action = None
            if not self.app.stopping and result:
                if deleted and (self.active is row or self.tab == SAVED):
                    self.switch(SAVED, key)
                elif deleted and self.active and self.active.user.id == row.user.id:
                    self.reset()
                self.note.configure(text=f'{row.name[:26]}   /   {result}')
                self.buttons()
                messagebox.showinfo('Telegram response', f'{row.name}\n\n{result}', parent=self.app.root)

    def cancel_reads(self):
        self.photos.clear()
        for task in (self.history_task, self.list_task):
            if task:
                task.cancel()
        self.rows.clear()
        self.active = None
