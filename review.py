"""Review private chats and manage explicitly enabled spam actions."""
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import tkinter as tk
from tkinter import ttk
import dialogs as messagebox
import unicodedata

from telethon import errors, functions, types, utils
from quiet_inbox import filter_opening_chat, find_opening_chat, inspect_opening, opening_messages, unknown
from photos import Photos, download, photo_key

INK, MUTED, PAPER, ACCENT = '#171833', '#535773', '#f4f5fb', '#5142bc'
GREEN, RED = '#087657', '#b42b49'
MATCHES, BLOCKED = 'Matched', 'Blocked'
STATES = {'preview': 'Preview', 'archived': 'Filtered', 'partial': 'Muted', 'failed': 'Check chat'}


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
    blocked_on_telegram: bool = False
    history_deleted: bool = False

    @property
    def name(self):
        return clean(utils.get_display_name(self.user)).strip()[:100] or self.user.username or f'User {self.user.id}'


async def moderate(client, user, already_blocked=False, already_reported=False, *,
                   allowed=lambda: True, automatic=False):
    """Report first because blocking can remove the reporting option."""
    if not allowed():
        return False, False, 'Moderation stopped.'
    if not unknown(user, include_verified=automatic):
        return False, False, 'No action taken. This sender is not an unknown private user.'
    peer = utils.get_input_peer(user)
    fresh = await client.get_entity(peer)
    if not unknown(fresh, include_verified=automatic) or fresh.id != user.id:
        return False, False, 'Could not confirm a non-contact. No action taken.'
    if not allowed():
        return False, False, 'Moderation stopped.'
    sent = already_reported
    report = 'Reported earlier.' if sent else 'Spam reporting unavailable for this chat.'
    if not sent:
        try:
            async with asyncio.timeout(10 if automatic else None):
                data = await client(functions.messages.GetPeerSettingsRequest(peer))
                if not allowed():
                    return already_blocked, sent, 'Moderation stopped.'
                if data.settings.report_spam:
                    sent = bool(await client(functions.messages.ReportSpamRequest(peer)))
                    report = 'Spam report sent.' if sent else 'Spam report not confirmed.'
        except Exception:
            report = 'Spam report not confirmed.'
    blocked = already_blocked
    if not blocked and allowed():
        try:
            blocked = bool(await client(functions.contacts.BlockRequest(peer)))
        except Exception:
            blocked = False
    return blocked, sent, ('Blocked. ' if blocked else 'Block not confirmed. ') + report


async def snapshot(client, store, row, cached_photo=None, *, blocked_only=False):
    peer = utils.get_input_peer(row.user)
    if not isinstance(peer, types.InputPeerUser):
        raise ValueError('Expected a private user')
    if blocked_only:
        full = await client(functions.users.GetFullUserRequest(types.InputUser(peer.user_id, peer.access_hash)))
        if full.full_user.id != peer.user_id or not full.full_user.blocked:
            raise ValueError('Could not confirm the sender is still blocked')
        fresh = next((user for user in full.users if isinstance(user, types.User) and user.id == peer.user_id), None)
        if fresh is None or fresh.is_self:
            raise ValueError('Expected a blocked private sender')
    else:
        fresh = await client.get_entity(peer)
        if not unknown(fresh) or fresh.id != row.user.id:
            raise ValueError('Could not confirm sender')

    history = []
    async for message in client.iter_messages(peer):
        history.append((message.id, message.date.isoformat() if message.date else None,
                        bool(message.out), content(message)))
    newest_id = max((message[0] for message in history), default=0)
    if not newest_id and row.saved_id is not None:
        return peer, 0, row.saved_id, row.has_photo
    if row.saved_id is not None:
        older = await asyncio.to_thread(store.messages, row.saved_id)
        by_id = {message[0]: message for message in [*older, *history]}
        history = [by_id[mid] for mid in sorted(by_id)]
    else:
        history.reverse()
    photo = cached_photo
    if photo is None and row.has_photo and row.saved_id is not None:
        photo = await asyncio.to_thread(store.image, row.saved_id)
    if photo is None and photo_key(fresh):
        photo = await download(client, fresh, True)
        if photo is None:
            photo = await download(client, fresh, False)
    if photo is None and (row.has_photo or photo_key(fresh)):
        raise ValueError('Could not fetch available profile photo')
    key = await asyncio.to_thread(store.save, fresh.id, row.name, history, photo)
    return peer, newest_id, key, photo is not None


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
    def __init__(self, app, client, offline=False):
        self.app, self.client = app, client
        self.px, self.font = app.px, app.font
        self.offline = offline
        self.rows = {MATCHES: {}, BLOCKED: {}}
        self.list_task = self.history_task = self.action = None
        self.lookback_task = None
        self.processing = set()
        self.auto_running = False
        self.auto_attempted = set()
        self.dismissed = set()
        self.deleting = self.stop_deleting = False
        self.copies = {}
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
        a.page('REVIEW', MATCHES)
        box = a.box
        top = tk.Frame(box, bg='white')
        top.pack(fill='x', pady=(p(6), p(13)))
        if self.offline:
            self.button(top, 'Back', a.close_blocked, PAPER, MUTED).pack(side='right')
        else:
            self.button(top, 'Sign out', a.sign_out, PAPER, MUTED).pack(side='right')
            switcher = tk.Frame(top, bg='#dcd8f5', padx=p(1), pady=p(1))
            switcher.pack(side='right', padx=p(8))
            self.mode_buttons = {}
            for mode, label in [('preview', 'Preview'), ('filter', 'Auto-Filter'), ('block', 'Auto-Block')]:
                button = self.button(switcher, label, lambda mode=mode: a.set_mode(mode))
                button.pack(side='left', padx=p(1))
                self.mode_buttons[mode] = button
            self.mode_changed()
        bar = tk.Frame(box, bg='white')
        bar.pack(fill='x', pady=(0, p(9)))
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
        self.blocked_actions = tk.Menu(self.list, tearoff=False)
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
        self.list.bind('<ButtonRelease-1>', self.row_click)
        self.list.bind('<Button-3>', self.blocked_menu)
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
        self.delete_button = self.button(foot, 'Delete from Telegram', self.confirm_delete, PAPER)
        self.dismiss_button = self.button(foot, 'Dismiss match', self.dismiss_match, PAPER)
        self.act = self.button(foot, 'Report spam', self.confirm, RED, 'white')
        self.unblock = self.button(foot, 'Unblock', self.confirm_unblock, GREEN, 'white')
        self.older = self.button(foot, 'Older messages', self.history_more, PAPER)
        if not self.offline:
            self.next.pack(side='left')
            self.act.pack(side='right')
            self.older.pack(side='right', padx=p(8))
        self.note = self.label(box, '', 13)
        self.note.pack(fill='x', pady=(p(10), 0))
        self.refresh()
        a.root.update_idletasks()
        a.root.minsize(a.root.winfo_reqwidth(), a.root.winfo_reqheight())
        a.root.resizable(True, True)
        if a.root.winfo_ismapped():
            x = max(0, (a.root.winfo_screenwidth() - a.root.winfo_reqwidth()) // 2)
            y = max(0, (a.root.winfo_screenheight() - a.root.winfo_reqheight() - 72) // 2)
            a.root.geometry(f'+{x}+{y}')

    def mode_changed(self):
        for mode, button in self.mode_buttons.items():
            selected = mode == self.app.mode
            button.configure(bg=ACCENT if selected else PAPER, fg='white' if selected else ACCENT,
                             relief='sunken' if selected else 'flat')

    async def receive(self, event):
        token = self.app.auto_spam
        live = self.app.live
        opening = await find_opening_chat(self.client, event, auto=token is not None)
        if opening is None or self.app.stopping:
            return
        await self.handle_opening(opening, event.message, token, live)

    def start_lookback(self):
        if self.lookback_task:
            self.lookback_task.cancel()
        self.lookback_task = asyncio.create_task(self.lookback())

    async def lookback(self):
        cutoff = datetime.now(timezone.utc) - timedelta(days=3)
        token, live = self.app.auto_spam, self.app.live
        try:
            async for dialog in self.client.iter_dialogs(ignore_pinned=True):
                if self.app.stopping or token is not self.app.auto_spam or live != self.app.live:
                    return
                if not dialog.date:
                    continue
                if dialog.date < cutoff:
                    break
                user = dialog.entity
                peer = dialog.input_entity
                if (not unknown(user, include_verified=token is not None)
                        or not isinstance(peer, types.InputPeerUser)
                        or user.id in self.dismissed or user.id in self.processing
                        or user.id in self.auto_attempted or user.id in self.rows[BLOCKED]):
                    continue
                try:
                    oldest = await self.client.get_messages(peer, limit=1, reverse=True)
                    if not oldest or not isinstance(oldest[0], types.Message) or not oldest[0].date or oldest[0].date < cutoff:
                        continue
                    first = oldest[0]
                    opening = await inspect_opening(self.client, peer, first.id, auto=token is not None)
                    if not opening:
                        continue
                    full = await self.client(functions.users.GetFullUserRequest(
                        types.InputUser(peer.user_id, peer.access_hash)))
                    if full.full_user.id != peer.user_id or full.full_user.blocked:
                        continue
                    await self.handle_opening(opening, first, token, live)
                except (errors.RPCError, OSError, TimeoutError):
                    self.note.configure(text='Could not finish checking a recent chat.')
        except (errors.RPCError, OSError, TimeoutError):
            if not self.app.stopping:
                self.note.configure(text='Could not finish the three-day lookback. Reconnect to retry.')

    async def handle_opening(self, opening, first, token, live):
        uid = opening.user.id
        if (self.app.stopping or token is not self.app.auto_spam or live != self.app.live
                or uid in self.processing or uid in self.dismissed
                or uid in self.auto_attempted or uid in self.rows[BLOCKED]):
            return
        self.processing.add(uid)
        try:
            await self.process_opening(opening, first, token, live)
        finally:
            self.processing.discard(uid)

    async def process_opening(self, opening, first, token, live):
        def still_enabled():
            return (token is not None and token is self.app.auto_spam and
                    self.app.live and not self.app.stopping)

        try:
            result = await filter_opening_chat(self.client, opening, live,
                                               lambda: self.app.live and not self.app.stopping)
        except Exception:
            if not still_enabled():
                raise
            result = 'failed'
        if self.app.stopping:
            return
        user = opening.user
        if user.id in self.dismissed:
            return
        self.add(user, first.date, result, content(first))
        if result == 'preview' or not still_enabled() or user.id in self.auto_attempted:
            return
        if self.action:
            await asyncio.shield(self.action)
        if not still_enabled() or self.action or user.id not in self.rows[MATCHES]:
            return
        self.auto_attempted.add(user.id)
        self.auto_running = True
        self.action = asyncio.create_task(self.auto_moderate(opening, still_enabled))
        self.buttons()
        await asyncio.shield(self.action)

    async def auto_moderate(self, opening, still_enabled):
        user = opening.user
        result = 'Chat kept for review.'
        try:
            async with asyncio.timeout(25):
                if not still_enabled():
                    return
                # New messages from this sender are fine. A reply from us changes the decision.
                if not await opening_messages(self.client, opening.peer, opening.messages[-1].id,
                                              allow_long=True):
                    return
                blocked, reported, result = await moderate(
                    self.client, user, already_reported=user.id in self.reports,
                    allowed=still_enabled, automatic=True)
            if reported:
                self.reports.add(user.id)
            if blocked and not self.app.stopping:
                row = Chat(user, datetime.now(timezone.utc), BLOCKED, blocked_on_telegram=True)
                self.record_block(row)
        except Exception:
            result = 'Automatic action not confirmed. Check Blocked or review the chat.'
        finally:
            self.action = None
            self.auto_running = False
            if not self.app.stopping:
                self.buttons()
                name = clean(user.first_name or 'New sender').strip()[:26]
                self.note.configure(text=f'{name}   /   {result}')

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
        self.write('Choose a name to review messages.')
        self.view_photo.configure(state='disabled')
        self.unblock.pack_forget()
        self.act.configure(state='disabled')
        self.dismiss_button.configure(state='disabled')
        self.delete_button.configure(state='disabled')
        self.older.configure(state='disabled')

    def visible_row(self, uid):
        return self.rows[MATCHES].get(uid) or self.rows[BLOCKED].get(uid)

    def record_block(self, row, *, append=False):
        uid = row.user.id
        self.rows[BLOCKED][uid] = row
        match = self.rows[MATCHES].get(uid)
        if match:
            match.status, match.blocked_on_telegram = row.status, row.blocked_on_telegram
            match.saved_id, match.has_photo = row.saved_id, row.has_photo
            match.history_deleted = row.history_deleted
        if uid not in self.dismissed:
            shown = match or row
            self.insert(shown, append=append)
            if self.active is shown:
                self.history(shown)

    def refresh(self, selected_block=None):
        if self.list_task:
            self.list_task.cancel()
        self.list.configure(selectmode='browse' if self.offline else 'extended')
        if not self.offline:
            self.delete_button.pack(side='left', padx=self.px(6), after=self.next)
            self.dismiss_button.pack(side='left', padx=self.px(6), after=self.delete_button)
        self.hint.configure(text='Select a sender to review. Hold Ctrl or Shift to select multiple.')
        self.reset()
        self.photos.clear()
        self.list.delete(*self.list.get_children())
        for row in self.rows[MATCHES].values():
            if row.user.id not in self.dismissed:
                self.insert(row)
        self.rows[BLOCKED].clear()
        self.offset = 0
        self.copies = {}
        self.load_more(selected_block)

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
            self.note.configure(text='Messages appear oldest first.')
        except Exception:
            if self.active is row and not self.app.stopping:
                self.write('Could not load this conversation.')

    def insert(self, row, *, append=False):
        uid = str(row.user.id)
        values = (stamp(row.date, True), row.status)
        options = dict(text='  ' + row.name, image=self.photos.icon(row), values=values)
        if self.list.exists(uid):
            self.list.item(uid, **options)
        else:
            self.list.insert('', 'end' if append else 0, iid=uid, **options)
        self.photos.schedule()

    def row_click(self, event):
        if len(self.list.selection()) > 1 or event.state & 5:  # Shift or Ctrl
            return
        uid = self.list.identify_row(event.y)
        row = self.visible_row(int(uid)) if uid else None
        if row is None:
            return
        element = self.list.identify_element(event.x, event.y)
        if element.rsplit('.', 1)[-1] == 'image':
            self.photos.toggle(row)
        elif row is not self.active:
            self.history(row)
        else:
            self.photos.close()

    def add(self, user, date, status, message):
        row = Chat(user, date, STATES[status], message)
        self.rows[MATCHES][user.id] = row
        self.insert(row)
        self.note.configure(text='Match found. Select a sender to review the chat.')

    def load_more(self, selected_block=None):
        self.next.configure(state='disabled')
        self.note.configure(text='Loading blocked senders…')
        self.list_task = asyncio.create_task(self.fetch_blocked(selected_block))

    async def fetch_blocked(self, selected_block):
        problem = ''
        if not self.offset:
            try:
                entries = await asyncio.to_thread(self.app.saved_chats.list)
                for key, info, deleted in entries:
                    self.copies.setdefault(info['sender_id'], (key, info, bool(deleted)))
            except Exception:
                problem = 'Some earlier conversations could not be opened.'

        batch, more = [], False
        if not self.offline:
            try:
                page = await self.client(functions.contacts.GetBlockedRequest(offset=self.offset, limit=50))
                users = {u.id: u for u in page.users if isinstance(u, types.User)}
                batch = [Chat(users[b.peer_id.user_id], b.date, BLOCKED, blocked_on_telegram=True)
                         for b in page.blocked if isinstance(b.peer_id, types.PeerUser)
                         and b.peer_id.user_id in users]
                self.offset += len(page.blocked)
                more = bool(page.blocked) and self.offset < getattr(page, 'count', 0)
            except Exception:
                problem = 'Could not refresh the Telegram block list.'
                more = bool(self.offset)

        if self.offline or (problem and not self.offset):
            for _, info, deleted in self.copies.values():
                if info.get('blocked', deleted):
                    user = types.User(info['sender_id'], first_name=info['name'])
                    batch.append(Chat(user, datetime.fromisoformat(info['date']), BLOCKED))

        if self.app.stopping:
            return
        if selected_block and all(row.user.id != selected_block.user.id for row in batch):
            batch.insert(0, selected_block)
        for row in batch:
            if row.user.id in self.copies:
                row.saved_id, info, row.history_deleted = self.copies[row.user.id]
                row.has_photo = info['has_photo']
            self.record_block(row, append=True)
        self.next.configure(state='normal' if more else 'disabled')
        self.note.configure(text=problem or f'{len(self.list.get_children())} senders shown.')
        if selected_block:
            uid = str(selected_block.user.id)
            self.list.selection_set(uid)
            self.list.see(uid)

    def selected(self, event=None):
        ids = self.list.selection()
        if len(ids) == 1:
            row = self.visible_row(int(ids[0]))
            if row and row is not self.active:
                self.history(row)
        elif len(ids) > 1:
            self.reset()
            self.name.configure(text=f'{len(ids)} senders selected')
            self.write('Select one sender to review their messages.')
        elif self.active:
            self.reset()
        self.buttons()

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

    def can_report(self, row):
        return (row is not None and not self.offline and not self.app.stopping and
                not self.action and len(self.list.selection()) <= 1 and
                not row.history_deleted and unknown(row.user))

    def buttons(self):
        row = self.active
        self.dismiss_button.configure(state='normal' if row and not self.action and not self.offline
                                      else 'disabled')
        self.act.configure(state='normal' if self.can_report(row) else 'disabled')
        self.delete_button.configure(
            text='Stop after current' if self.deleting else 'Delete from Telegram',
            state='normal' if (self.deleting and not self.stop_deleting or
                               not self.action and self.selected_blocked()) else 'disabled')
        if row and row.blocked_on_telegram and len(self.list.selection()) <= 1:
            self.unblock.pack(side='right', padx=self.px(6), before=self.older)
            self.unblock.configure(state='disabled' if self.action else 'normal')
        else:
            self.unblock.pack_forget()

    def dismiss_match(self):
        if self.offline or self.active is None or self.action:
            return
        uid = self.active.user.id
        self.dismissed.add(uid)
        self.rows[MATCHES].pop(uid, None)
        self.list.delete(str(uid))
        self.reset()
        self.note.configure(text='Match dismissed.')

    def selected_blocked(self):
        if self.offline or self.app.stopping:
            return []
        rows = self.rows[BLOCKED]
        return [rows[uid] for item in self.list.selection() if (uid := int(item)) in rows
                and rows[uid].blocked_on_telegram]

    def confirm_delete(self):
        if self.deleting:
            self.stop_deleting = True
            self.buttons()
            return
        rows = self.selected_blocked()
        if self.action or not rows:
            return
        target = f'your conversation with {rows[0].name}' if len(rows) == 1 else f'{len(rows)} selected conversations'
        if not messagebox.askyesno('Delete from Telegram?',
                f'Delete {target} from your Telegram account? The senders will stay blocked.',
                default='no', icon='warning', parent=self.app.root):
            return
        cached = self.photos.original if len(rows) == 1 and rows[0] is self.active else None
        self.deleting = True
        self.action = asyncio.create_task(self.delete_selected(rows, cached))
        self.buttons()

    async def delete_selected(self, rows, cached):
        checked = cleared = 0
        try:
            for row in rows:
                if self.stop_deleting or self.app.stopping:
                    break
                checked += 1
                self.note.configure(text=f'Processing {checked} of {len(rows)}…')
                try:
                    peer, newest, key, has_photo = await asyncio.wait_for(
                        snapshot(self.client, self.app.saved_chats, row, cached, blocked_only=True), 90)
                    await asyncio.to_thread(self.app.saved_chats.mark_blocked, key)
                except Exception:
                    continue
                try:
                    deleted = await delete_saved_history(self.client, self.app.saved_chats, peer, newest, key)
                except Exception:
                    deleted = False
                cleared += int(deleted)
                if current := self.rows[BLOCKED].get(row.user.id):
                    current.saved_id, current.has_photo, current.history_deleted = key, has_photo, deleted
                    self.record_block(current)
        finally:
            self.action = None
            self.deleting = self.stop_deleting = False
            if not self.app.stopping:
                self.buttons()
                result = f'Telegram history is clear for {cleared} of {checked} checked conversations.'
                if checked < len(rows):
                    result += f' Stopped with {len(rows) - checked} left to check.'
                if cleared < checked:
                    result += ' Check Telegram for the remaining conversations.'
                self.note.configure(text=result)
                messagebox.showinfo('Delete from Telegram', result, parent=self.app.root)

    def blocked_menu(self, event):
        if self.action or self.app.stopping:
            return
        iid = self.list.identify_row(event.y)
        row = self.rows[BLOCKED].get(int(iid)) if iid else None
        if row and row.saved_id is not None:
            menu = self.blocked_actions
            menu.delete(0, 'end')
            menu.add_command(label='Forget conversation', command=lambda: self.confirm_forget(row))
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()

    def confirm_forget(self, row):
        if self.action or self.app.stopping:
            return
        if messagebox.askyesno('Forget conversation?', f'Remove the old conversation with {row.name} from Quiet Inbox?',
                               default='no', parent=self.app.root):
            self.action = asyncio.create_task(self.forget(row))
            self.buttons()

    async def forget(self, row):
        try:
            await asyncio.to_thread(self.app.saved_chats.remove_sender, row.user.id)
        except Exception:
            if not self.app.stopping:
                self.note.configure(text='Could not remove the conversation.')
        else:
            if not self.app.stopping:
                match = self.rows[MATCHES].get(row.user.id)
                if match:
                    match.saved_id = None
                    match.has_photo = False
                self.refresh()
        finally:
            self.action = None
            if not self.app.stopping:
                self.buttons()

    def confirm_unblock(self):
        row = self.active
        if (self.action or self.app.stopping or len(self.list.selection()) > 1 or
                not row or not row.blocked_on_telegram):
            return
        if not messagebox.askyesno('Unblock sender?',
                f'Unblock {row.name} (Telegram ID {row.user.id})?\n\n'
                'They may be able to message you again. Previous reports remain submitted.',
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
            if ok:
                await asyncio.to_thread(self.app.saved_chats.mark_unblocked, uid)
        except Exception:
            ok = False
        finally:
            self.action = None
        if self.app.stopping:
            return
        if not ok:
            self.note.configure(text='Could not finish updating the sender’s status. Click Refresh to check.')
            self.buttons()
            return
        self.rows[BLOCKED].pop(uid, None)
        match = self.rows[MATCHES].get(uid)
        if match:
            match.status = 'Unblocked'
            match.blocked_on_telegram = False
        self.refresh()
        self.buttons()
        self.note.configure(text=f'Unblocked {row.name[:32]}.')

    def confirm(self):
        row = self.active
        if not self.can_report(row):
            return
        text = (f'{row.name}\nTelegram ID {row.user.id}\n\n'
                'Report spam? Quiet Inbox will block this sender and remove your copy of the Telegram '
                'conversation. Telegram may review reported messages.')
        if not messagebox.askyesno('Report spam', text, default='no', icon='warning', parent=self.app.root):
            return
        self.action = asyncio.create_task(self.perform(row, self.photos.original))
        self.buttons()
        self.note.configure(text='Working…')

    async def perform(self, row, cached_photo=None):
        blocked = None
        result = ''
        try:
            try:
                peer, newest, key, has_photo = await asyncio.wait_for(
                    snapshot(self.client, self.app.saved_chats, row, cached_photo), 90)
            except Exception:
                result = 'Could not prepare this conversation. No changes were made in Telegram.'
                return

            uid = row.user.id
            success, reported, result = await moderate(
                self.client, row.user, row.blocked_on_telegram, uid in self.reports)
            if reported:
                self.reports.add(uid)
            if not success:
                return

            date = row.date if row.blocked_on_telegram else datetime.now(timezone.utc)
            blocked = Chat(row.user, date, BLOCKED, saved_id=key, has_photo=has_photo,
                           blocked_on_telegram=True)
            try:
                await asyncio.to_thread(self.app.saved_chats.mark_blocked, key)
                blocked.history_deleted = await delete_saved_history(self.client, self.app.saved_chats, peer, newest, key)
            except Exception:
                pass
            if not blocked.history_deleted:
                result += ' Telegram did not confirm the conversation was removed.'
        except Exception:
            result = 'Could not confirm the result. Refresh Matched and try again.'
        except asyncio.CancelledError:
            return
        finally:
            self.action = None
            if not self.app.stopping and result:
                if blocked:
                    self.record_block(blocked)
                self.note.configure(text=f'{row.name[:26]}   /   {result}')
                self.buttons()
                messagebox.showinfo('Telegram response', f'{row.name}\n\n{result}', parent=self.app.root)

    def cancel_reads(self):
        if self.lookback_task:
            self.lookback_task.cancel()
        self.photos.clear()
        for task in (self.history_task, self.list_task):
            if task:
                task.cancel()
        self.rows.clear()
        self.active = None
