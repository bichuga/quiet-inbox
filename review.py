"""Review private chats and manage explicitly enabled spam actions."""
import asyncio
from math import ceil
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from PySide6.QtCore import QItemSelectionModel, Qt, QTimer
from PySide6.QtGui import QFont, QKeySequence, QShortcut, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QHBoxLayout, QLineEdit,
                               QListWidgetItem, QMenu, QScrollArea, QSplitter, QStackedWidget, QTextEdit,
                               QVBoxLayout, QWidget)

from matched_list import ConversationDelegate, ConversationList, local_time
import theme
import dialogs as messagebox
import unicodedata

from telethon import errors, functions, types, utils
from quiet_inbox import filter_opening_chat, find_opening_chat, inspect_opening, opening_messages, unknown
from photos import PhotoCanvas, Photos, download, photo_key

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
    search_text: str = ''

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
        self.build()

    def build(self):
        a = self.app
        a.page('OFFLINE' if self.offline else 'REVIEW', MATCHES)
        self.photos = Photos(self)
        self.mode_buttons = {}
        if self.offline:
            a.header.insertWidget(a.header.count()-1, theme.button('Back to sign-in', a.close_blocked))
        else:
            a.header.insertWidget(2, theme.label('● Connected', role='connected'))
            self.mode_group = QButtonGroup(a.box)
            for mode, title in [('preview', 'Preview'), ('filter', 'Auto-Filter'), ('block', 'Auto-Block')]:
                tips = {'preview': 'Show matches without taking action',
                        'filter': 'Mute and archive matching chats',
                        'block': 'Block new non-contact senders and report when Telegram allows it'}
                toggle = theme.button(title, lambda _checked=False, mode=mode: self.choose_mode(mode),
                                      'mode', tips[mode])
                toggle.setCheckable(True)
                self.mode_group.addButton(toggle)
                a.header.insertWidget(a.header.count()-1, toggle)
                self.mode_buttons[mode] = toggle
            self.mode_changed()

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(12)
        a.form.addWidget(split, 1)
        left = QWidget()
        left.setObjectName('surface')
        left.setMinimumWidth(280)
        side = QVBoxLayout(left)
        side.setContentsMargins(10, 10, 10, 10)
        side.setSpacing(8)
        split.addWidget(left)
        heading = QHBoxLayout()
        self.heading = theme.label(MATCHES, 14, bold=True)
        heading.addWidget(self.heading)
        heading.addStretch()
        heading.addWidget(theme.button('↻', self.refresh, 'icon', 'Refresh matches'))
        side.addLayout(heading)
        filters = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText('Search matches')
        self.search.setAccessibleName('Search loaded names and messages')
        self.search.setClearButtonEnabled(True)
        filters.addWidget(self.search, 1)
        self.status = QComboBox()
        self.status.setAccessibleName('Filter by status')
        self.status.addItems(['All statuses', BLOCKED, 'Preview', 'Filtered', 'Muted', 'Check chat', 'Unblocked'])
        filters.addWidget(self.status)
        side.addLayout(filters)
        self.items = {}
        self.list = ConversationList()
        self.list.setAccessibleName(MATCHES)
        self.list.setMouseTracking(True)
        self.list.setUniformItemSizes(True)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection if not self.offline
                                   else QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setToolTip('Hold Ctrl or Shift to select multiple senders.' if not self.offline else '')
        self.list.setItemDelegate(ConversationDelegate(self))
        self.list.itemSelectionChanged.connect(self.selected)
        self.list.clicked_part.connect(self.row_click)
        self.list.verticalScrollBar().valueChanged.connect(self.photos.schedule)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.blocked_menu)
        side.addWidget(self.list, 1)
        self.search.textChanged.connect(self.apply_filters)
        self.status.currentTextChanged.connect(self.apply_filters)
        QShortcut(QKeySequence('Ctrl+F'), left, activated=self.search.setFocus)
        self.next = theme.button('Load more', self.load_more)
        side.addWidget(self.next)

        right = QWidget()
        right.setObjectName('surface')
        right.setMinimumWidth(330)
        detail = QVBoxLayout(right)
        detail.setContentsMargins(14, 12, 14, 12)
        detail.setSpacing(8)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 2)
        split.setSizes([350, 610])
        title = QHBoxLayout()
        self.name = theme.label('', 15, bold=True)
        self.name.setMinimumWidth(0)
        title.addWidget(self.name, 1)
        self.view_photo = theme.button('View photo', lambda: self.photos.toggle(self.active))
        title.addWidget(self.view_photo)
        self.more_menu = QMenu(right)
        self.dismiss_button = self.more_menu.addAction('Dismiss match', self.dismiss_match)
        self.forget_button = self.more_menu.addAction('Forget conversation', self.forget_active)
        self.report_menu = self.more_menu.addAction('Report spam', self.confirm)
        self.more = theme.button('⋯', lambda: self.more_menu.popup(
            self.more.mapToGlobal(self.more.rect().bottomLeft())), 'icon', 'More actions')
        title.addWidget(self.more)
        detail.addLayout(title)
        self.info = theme.label(role='muted')
        self.info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        detail.addWidget(self.info)
        self.panel = QStackedWidget()
        self.chat_scroll = QScrollArea()
        self.chat_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # Keep the photo width stable when its height crosses the scrolling threshold.
        self.chat_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        chat = QWidget()
        chat_content = QVBoxLayout(chat)
        chat_content.setContentsMargins(0, 0, 0, 0)
        self.chat_scroll.setWidget(chat)
        self.panel.addWidget(self.chat_scroll)
        self.photo_preview = PhotoCanvas(self.photos, preview=True)
        self.photo_preview.hide()
        chat_content.addWidget(self.photo_preview)

        self.body = QTextEdit(readOnly=True)
        self.body.setAccessibleName('Conversation')
        self.body.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body_resize = QTimer(self.body)
        body_resize.setSingleShot(True)
        body_resize.timeout.connect(self.resize_transcript)
        self.body.document().documentLayout().documentSizeChanged.connect(lambda: body_resize.start(0))
        self.body.setMinimumHeight(100)
        chat_content.addWidget(self.body, 1)
        self.photo_canvas = PhotoCanvas(self.photos)
        self.panel.addWidget(self.photo_canvas)
        detail.addWidget(self.panel, 1)

        actions = QHBoxLayout()
        self.older = theme.button('Older messages', self.history_more)
        self.act = theme.button('Report spam', self.confirm, 'danger')
        self.unblock = theme.button('Unblock', self.confirm_unblock)
        self.delete_button = theme.button('Delete from Telegram', self.confirm_delete, 'danger')
        for widget in (self.older, self.act, self.unblock, self.delete_button):
            actions.addWidget(widget)
        actions.insertStretch(1)
        detail.addLayout(actions)
        self.note = theme.label(role='muted', wrap=True)
        a.form.addWidget(self.note)
        self.refresh()

    def choose_mode(self, mode):
        self.app.set_mode(mode)
        self.mode_changed()

    def mode_changed(self):
        for mode, button in self.mode_buttons.items():
            button.setChecked(mode == self.app.mode)

    def selected_ids(self):
        return [item.uid for item in self.list.selectedItems() if not item.isHidden()]

    def select_sender(self, uid):
        if item := self.items.get(uid):
            self.list.setCurrentItem(item, QItemSelectionModel.SelectionFlag.ClearAndSelect)
            self.list.scrollToItem(item)

    def adjacent_photo(self, direction):
        if self.active is None:
            return None
        origin = self.list.row(self.items[self.active.user.id])
        for index in range(origin + direction, self.list.count() if direction > 0 else -1, direction):
            item = self.list.item(index)
            row = self.visible_row(item.uid)
            if not item.isHidden() and self.photos.key(row):
                return row
        return None

    def apply_filters(self):
        query = self.search.text().strip().casefold()
        status = self.status.currentText()
        count = 0
        self.list.blockSignals(True)
        for uid, item in self.items.items():
            row = self.visible_row(uid)
            text = ' '.join((row.name, row.user.username or '', row.snippet, row.search_text)).casefold()
            visible = (status == 'All statuses' or status == row.status) and query in text
            if not visible:
                item.setSelected(False)
            item.setHidden(not visible)
            count += visible
        self.list.blockSignals(False)
        total = len(self.items)
        self.heading.setText(f'Matched ({count})' if count == total else f'Matched ({count} of {total})')
        self.selected()
        self.photos.schedule()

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
                    self.note.setText('Could not finish checking a recent chat.')
        except (errors.RPCError, OSError, TimeoutError):
            if not self.app.stopping:
                self.note.setText('Could not finish the three-day lookback. Reconnect to retry.')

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
            result = 'Automatic action not confirmed. Review the chat in Matched.'
        finally:
            self.action = None
            self.auto_running = False
            if not self.app.stopping:
                self.buttons()
                name = clean(user.first_name or 'New sender').strip()[:26]
                self.note.setText(f'{name}   /   {result}')

    def resize_transcript(self):
        document_height = self.body.document().documentLayout().documentSize().height()
        self.body.setMinimumHeight(max(100, ceil(document_height)))

    def write(self, text):
        self.body.setPlainText(text)

    def render_messages(self, messages, *, prepend=False):
        cursor = self.body.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        when = QTextCharFormat()
        when.setFontWeight(QFont.Weight.DemiBold)
        plain = QTextCharFormat()
        cursor.beginEditBlock()
        for outgoing, date, text in messages:
            cursor.insertText(f"{'You' if outgoing else 'Received'}    {stamp(date)}\n", when)
            cursor.insertText(text + '\n\n', plain)
        cursor.endEditBlock()
        if not prepend:
            self.chat_scroll.verticalScrollBar().setValue(0)

    def reset(self):
        self.has_more = False
        self.photos.close()
        self.photos.clear_preview()
        if self.history_task:
            self.history_task.cancel()
        self.active = None
        self.name.setText('Select a sender')
        self.name.setToolTip('')
        self.info.clear()
        self.write('')
        self.buttons()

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
            self.insert(shown, update_filter=not append)
            if self.active is shown:
                self.update_detail(shown)
                self.photos.show_preview(shown)
                self.buttons()

    def refresh(self, selected_block=None):
        if self.list_task:
            self.list_task.cancel()
        self.reset()
        self.photos.clear()
        self.list.blockSignals(True)
        self.list.clear()
        self.items.clear()
        self.list.blockSignals(False)
        self.rows[BLOCKED].clear()
        for row in self.rows[MATCHES].values():
            if row.user.id not in self.dismissed:
                self.insert(row, update_filter=False)
        self.apply_filters()
        self.offset = 0
        self.copies = {}
        self.load_more(selected_block)

    async def read_saved(self, row):
        try:
            messages = await asyncio.to_thread(self.app.saved_chats.messages, row.saved_id)
            if self.active is not row or self.app.stopping:
                return
            self.write('' if messages else 'No messages were available.')
            self.render_messages((outgoing, datetime.fromisoformat(date) if date else None, text)
                                 for _, date, outgoing, text in messages)
            self.learn_messages(row, [text for _, _, _, text in messages])
        except Exception:
            if self.active is row and not self.app.stopping:
                self.write('Could not load this conversation.')

    def learn_messages(self, row, texts, *, update_filter=True):
        if texts:
            row.search_text = (' '.join(texts) + ' ' + row.search_text)[:80000]
            if not row.snippet:
                row.snippet = next((text for text in texts if text.strip()), '')
            self.insert(row, update_filter=update_filter)

    def insert(self, row, *, update_filter=True):
        uid = row.user.id
        # Negative timestamps sort the newest conversations first.
        key = (-row.date.timestamp() if row.date else float('inf'), uid)
        self.list.blockSignals(True)
        item = self.items.get(uid)
        selected = bool(item and item.isSelected())
        if item and item.order != key:
            self.list.takeItem(self.list.row(item))
        if item is None or item.order != key:
            if item is None:
                item = QListWidgetItem()
                item.uid = uid
            item.order = key
            low, high = 0, self.list.count()
            while low < high:
                mid = (low + high) // 2
                if self.list.item(mid).order < key:
                    low = mid + 1
                else:
                    high = mid
            self.list.insertItem(low, item)
            item.setSelected(selected)
            self.items[uid] = item
        item.setText(f'{row.name} · {row.status} · {local_time(row.date)}\n{row.snippet}')
        item.setToolTip(row.name)
        self.list.blockSignals(False)
        if update_filter:
            self.apply_filters()

    def row_click(self, uid, avatar):
        row = self.visible_row(uid)
        if avatar:
            self.photos.toggle(row)
        elif row is self.active:
            self.photos.close()
            self.buttons()
        elif row:
            self.history(row)

    def add(self, user, date, status, message):
        row = Chat(user, date, STATES[status], message)
        self.rows[MATCHES][user.id] = row
        self.insert(row)
        self.note.setText('')

    def load_more(self, selected_block=None):
        self.next.setEnabled(False)
        self.note.setText('Loading blocked senders…')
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
        self.apply_filters()
        self.next.setVisible(more)
        self.note.setText(problem)
        if selected_block:
            self.select_sender(selected_block.user.id)
        await self.load_previews(batch)
        self.next.setEnabled(more)

    async def load_previews(self, batch):
        saved = [row for row in batch if row.saved_id is not None]

        def read_copies():
            result = {}
            for row in saved:
                try:
                    result[row.user.id] = [text for _, _, _, text in self.app.saved_chats.messages(row.saved_id)]
                except Exception:
                    continue
            return result

        texts = await asyncio.to_thread(read_copies) if saved else {}
        remote = [row for row in batch if row.saved_id is None and
                  not getattr(self.visible_row(row.user.id), 'snippet', '')]
        if remote and self.client:
            try:
                peers = [types.InputDialogPeer(utils.get_input_peer(row.user)) for row in remote
                         if row.user.access_hash is not None and not row.user.deleted]
                if peers:
                    result = await asyncio.wait_for(
                        self.client(functions.messages.GetPeerDialogsRequest(peers)), 8)
                    for message in result.messages:
                        if isinstance(message.peer_id, types.PeerUser):
                            texts.setdefault(message.peer_id.user_id, []).append(content(message))
            except (ValueError, OSError, errors.RPCError, TimeoutError):
                pass
        if self.app.stopping:
            return
        for uid, snippets in texts.items():
            if row := self.visible_row(uid):
                self.learn_messages(row, snippets, update_filter=False)
        self.apply_filters()

    def selected(self):
        ids = self.selected_ids()
        if len(ids) == 1:
            row = self.visible_row(ids[0])
            if row and row is not self.active:
                self.history(row)
        elif len(ids) > 1:
            self.reset()
            self.name.setText(f'{len(ids)} senders selected')
        elif self.active or self.name.text() != 'Select a sender':
            self.reset()
        self.buttons()

    def update_detail(self, row):
        self.name.setText(row.name[:33] + ('…' if len(row.name) > 33 else ''))
        self.name.setToolTip(row.name)
        handle = '@' + row.user.username if row.user.username else f'ID {row.user.id}'
        self.info.setText(f'{handle}   ·   {row.status}   ·   {stamp(row.date)}')

    def history(self, row):
        self.reset()
        self.active = row
        self.update_detail(row)
        self.photos.show_preview(row)
        self.write(row.snippet or 'Loading messages…')
        self.chat_scroll.verticalScrollBar().setValue(0)
        self.before = 0
        self.buttons()
        if row.saved_id is not None:
            self.history_task = asyncio.create_task(self.read_saved(row))
        elif self.client:
            self.history_more()
        else:
            self.write(row.snippet)

    def history_more(self):
        if self.active is None or self.client is None:
            return
        self.has_more = False
        self.older.hide()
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
                chronological = [(m.out, m.date, content(m)) for m in reversed(messages)]
                self.render_messages(chronological, prepend=bool(before))
                self.before = messages[-1].id
                self.learn_messages(row, [text for _, _, text in chronological])
            self.has_more = len(page) == 20 and self.before != before
            self.buttons()
        except Exception:
            if self.active is row and not self.app.stopping:
                if not before and not row.snippet:
                    self.write('Message history unavailable.')
                self.note.setText('Could not load messages. Refresh to try again.')
                self.buttons()

    def can_report(self, row):
        return (row is not None and not self.offline and not self.app.stopping and
                not self.action and len(self.selected_ids()) <= 1 and
                not row.history_deleted and unknown(row.user))

    def buttons(self):
        row = self.active
        busy = bool(self.action or self.app.stopping)
        blocked = bool(row and row.blocked_on_telegram)
        can_report = bool(row and not blocked and self.can_report(row))
        can_dismiss = bool(row and not self.offline and not blocked)
        can_forget = bool(row and row.saved_id is not None)
        self.view_photo.setVisible(bool(row and self.photos.key(row)))
        self.dismiss_button.setVisible(can_dismiss)
        self.dismiss_button.setEnabled(not busy)
        self.forget_button.setVisible(can_forget)
        self.forget_button.setEnabled(not busy)
        self.report_menu.setVisible(blocked and self.can_report(row))
        self.more.setVisible(can_dismiss or can_forget or self.report_menu.isVisible())
        self.act.setVisible(can_report)
        self.unblock.setVisible(blocked)
        self.unblock.setEnabled(not busy)
        self.older.setVisible(self.has_more and self.photos.viewer is None)
        selected = self.selected_blocked()
        self.delete_button.setText('Stop after current' if self.deleting else
                                   (f'Delete {len(selected)} from Telegram' if len(selected) > 1
                                    else 'Delete from Telegram'))
        self.delete_button.setVisible(bool(selected or self.deleting))
        self.delete_button.setEnabled(not self.stop_deleting if self.deleting else not busy)

    def dismiss_match(self):
        if self.offline or self.active is None or self.action:
            return
        uid = self.active.user.id
        self.dismissed.add(uid)
        self.rows[MATCHES].pop(uid, None)
        self.list.takeItem(self.list.row(self.items.pop(uid)))
        self.apply_filters()
        self.note.setText('Match dismissed.')

    def selected_blocked(self):
        if self.offline or self.app.stopping:
            return []
        rows = self.rows[BLOCKED]
        return [rows[uid] for uid in self.selected_ids() if uid in rows
                and rows[uid].blocked_on_telegram and not rows[uid].history_deleted]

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
        cached = self.photos.original if (len(rows) == 1 and self.active
                                         and rows[0].user.id == self.active.user.id) else None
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
                self.note.setText(f'Processing {checked} of {len(rows)}…')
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
                self.note.setText(result)
                messagebox.showinfo('Delete from Telegram', result, parent=self.app.root)

    def blocked_menu(self, point):
        if self.action or self.app.stopping:
            return
        item = self.list.itemAt(point)
        row = self.visible_row(item.uid) if item else None
        if row and row.saved_id is not None:
            menu = QMenu(self.list)
            menu.addAction('Forget conversation', lambda: self.confirm_forget(row))
            menu.exec(self.list.viewport().mapToGlobal(point))

    def forget_active(self):
        if self.active:
            self.confirm_forget(self.active)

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
                self.note.setText('Could not remove the conversation.')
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
        if (self.action or self.app.stopping or len(self.selected_ids()) > 1 or
                not row or not row.blocked_on_telegram):
            return
        if not messagebox.askyesno('Unblock sender?',
                f'Unblock {row.name} (Telegram ID {row.user.id})?\n\n'
                'They may be able to message you again. Previous reports remain submitted.',
                parent=self.app.root, default='no'):
            return
        self.action = asyncio.create_task(self.perform_unblock(row))
        self.buttons()
        self.note.setText('Waiting for Telegram…')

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
            self.note.setText('Could not finish updating the sender’s status. Click Refresh to check.')
            self.buttons()
            return
        self.rows[BLOCKED].pop(uid, None)
        match = self.rows[MATCHES].get(uid)
        if match:
            match.status = 'Unblocked'
            match.blocked_on_telegram = False
        self.refresh()
        self.buttons()
        self.note.setText(f'Unblocked {row.name[:32]}.')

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
        self.note.setText('Working…')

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
                self.note.setText(f'{row.name[:26]}   /   {result}')
                self.buttons()
                messagebox.showinfo('Telegram response', f'{row.name}\n\n{result}', parent=self.app.root)

    def cancel_reads(self):
        if self.lookback_task:
            self.lookback_task.cancel()
        self.photos.clear()
        self.photos.clear_preview()
        for task in (self.history_task, self.list_task):
            if task:
                task.cancel()
        self.rows.clear()
        self.active = None
