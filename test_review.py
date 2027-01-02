"""Offline review tests. Pass --demo to show the fictional sample data."""
import asyncio
from datetime import datetime, timedelta
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractItemView
from unittest.mock import AsyncMock, patch

from telethon import types as t, functions as f
from desktop import Window, make_window
from quiet_inbox import OpeningChat
from review import Review, BLOCKED, MATCHES, moderate, stamp
from saved_chats import SavedChats

now = datetime(2026, 12, 18, 11, 45).astimezone()
# Fictional senders and deliberately mangled pitches for the offline demo.
scripts = {
    'Vanessa 💋': [
        'Hello handsome, are you married man?',
        'My husband is away for business. I am wanting little naughty adventure with you 😈',
        'Also are you interesting to earning $3000 every daily from home!',
        'Kindly do not informing my husband about both.',
    ],
    'Jessica HR': ['Hello dear, are you want earning money from home! Salary $800 every daily. No working experience is needing.'],
    'Mr. Kelvin': ['Congratulation sir! You are successfully hired for job which you have not apply.'],
    'Crypto King': ['I am professional expert trader since 3 month. Your money will be multiplying very safety.'],
    'Isabella': ['Hello handsome, you having wife? Me also having husband but is not problem for we.'],
    'Sophia Recruiter': ['We are looking for serious peoples who wanting part time full time from home! Only 10 minute working per day.'],
    'Daniel CEO': ['Your salary is ready for receiving. Kindly deposit $250 for unlocking your payment successful.'],
    'Zoe Rose': ['My husband is travelling for business. I am very boring and lonely in my bed tonight 😘'],
    'Linda Business': ['Dear kindly tell me are you tired of being poverty? I am having immediately solution for you.'],
}
names = list(scripts)
dates = [now - timedelta(minutes=n) for n in (3, 88, 173, 944, 1151, 1438, 2269, 2515, 2840)]
users = [t.User(i + 100, first_name=n, access_hash=i + 20,
                photo=t.UserProfilePhoto(i + 500, 1) if i < 8 else None)
         for i, n in enumerate(names)]


class Sample:
    def __init__(self):
        self.calls = []
        self.eligible = True
        self.refuse = None
        self.blocked = {101}
        self.downloads = []
        self.deleted_through = {}
        self.unavailable = set()
        self.block_page_size = 50
        self.pre_delete = lambda req: None
        self.on_report = lambda: None

    async def download_profile_photo(self, user, file, download_big):
        assert file is bytes
        self.downloads.append((user.id, download_big))
        if user.id in self.unavailable:
            return None
        return (Path(__file__).parent / 'docs' / 'sample' / f'{user.id}.png').read_bytes()

    async def get_entity(self, peer):
        return users[peer.user_id - 100]

    async def get_messages(self, user, limit, offset_id=0):
        if isinstance(user, t.InputPeerUser):
            user = await self.get_entity(user)
        texts = scripts[user.first_name]
        start = dates[user.id - 100]
        return [t.Message(id=i+1, peer_id=t.PeerUser(user.id), from_id=t.PeerUser(user.id),
                          date=start+timedelta(minutes=i),
                          message=msg) for i, msg in reversed(list(enumerate(texts)))
                if (not offset_id or i+1 < offset_id) and i+1 > self.deleted_through.get(user.id, 0)][:limit]

    async def iter_messages(self, user, reverse=False):
        messages = await self.get_messages(user, limit=None)
        for message in reversed(messages) if reverse else messages:
            yield message

    async def __call__(self, req):
        bytes(req)
        if isinstance(req, f.contacts.GetBlockedRequest):
            ordered = sorted(self.blocked)
            page = ordered[req.offset:req.offset + self.block_page_size]
            return t.contacts.BlockedSlice(len(ordered), [t.PeerBlocked(t.PeerUser(uid), now) for uid in page],
                                           [], users)
        if isinstance(req, f.messages.GetPeerDialogsRequest):
            messages = []
            for wrapped in req.peers:
                messages.extend(await self.get_messages(await self.get_entity(wrapped.peer), 1))
            return SimpleNamespace(messages=messages)
        if isinstance(req, f.messages.GetPeerSettingsRequest):
            return t.messages.PeerSettings(t.PeerSettings(report_spam=self.eligible), [], [])
        if isinstance(req, f.users.GetFullUserRequest):
            uid = req.id.user_id
            return SimpleNamespace(full_user=SimpleNamespace(id=uid, blocked=uid in self.blocked),
                                   users=[await self.get_entity(req.id)])
        if isinstance(req, f.messages.DeleteHistoryRequest):
            assert not req.revoke and req.max_id > 0 and req.peer.user_id in self.blocked
            self.pre_delete(req)
            self.calls.append(type(req).__name__)
            self.deleted_through[req.peer.user_id] = req.max_id
            return t.messages.AffectedHistory(1, 1, 0)
        assert isinstance(req, (f.messages.ReportSpamRequest, f.contacts.BlockRequest, f.contacts.UnblockRequest))
        self.calls.append(type(req).__name__)
        if self.refuse == self.calls[-1]:
            return False
        if isinstance(req, f.messages.ReportSpamRequest):
            self.on_report()
        if isinstance(req, f.contacts.UnblockRequest):
            self.blocked.discard(req.id.user_id)
        if isinstance(req, f.contacts.BlockRequest):
            self.blocked.add(req.id.user_id)
        return True

async def check_auto_mode(app):
    app.setup()
    client = Sample()
    view = app.review = Review(app, client)

    async def deliver(index, text, *, burst=False, reply=False):
        user = users[index]
        with patch.dict(scripts, {names[index]: [text]}):
            message = (await client.get_messages(user, 1))[0]
            event = SimpleNamespace(message=message, date=message.date)
            opening = OpeningChat(t.InputPeerUser(user.id, user.access_hash), user, [message])
            if burst:
                scripts[names[index]].extend(f'Follow-up {n}' for n in range(7))
            history = await client.get_messages(user, 10)
            if reply:
                history.insert(0, t.Message(2, t.PeerUser(user.id), out=True, message='My reply'))
            with (patch('review.find_opening_chat', return_value=opening),
                  patch('review.filter_opening_chat', return_value='archived'),
                  patch.object(client, 'get_messages', wraps=client.get_messages) as load):
                if reply:
                    load.return_value = history
                await view.receive(event)

    with patch('desktop.messagebox.askyesno', return_value=False):
        view.mode_buttons['block'].click()
    assert app.auto_spam is None and not app.live
    await deliver(0, 'Are you near me?')
    assert not client.calls
    with patch('desktop.messagebox.askyesno', return_value=True):
        view.mode_buttons['block'].click()
    assert app.auto_spam is not None and app.live
    await deliver(0, 'Are you near me?')
    assert client.calls == ['ReportSpamRequest', 'BlockRequest']
    assert 100 in view.rows[BLOCKED] and view.rows[MATCHES][100].status == BLOCKED
    await deliver(0, 'Are you near me?')
    await deliver(2, 'Hello', burst=True)
    await deliver(3, 'Hi', reply=True)
    assert client.calls == ['ReportSpamRequest', 'BlockRequest'] * 2
    assert 103 in view.rows[MATCHES] and 103 not in client.blocked
    view.history(view.rows[MATCHES][103])
    view.dismiss_button.trigger()
    assert 103 not in view.rows[MATCHES] and 103 not in view.items

    client.eligible = False
    await deliver(4, 'Hello there')
    assert 104 in view.rows[BLOCKED] and 104 in client.blocked
    client.eligible = True
    client.on_report = lambda: app.set_mode('filter')
    await deliver(5, 'How are you?')
    assert app.auto_spam is None and app.live and 105 not in client.blocked
    assert client.calls == ['ReportSpamRequest', 'BlockRequest'] * 2 + ['BlockRequest', 'ReportSpamRequest']
    app.apply_mode('block')
    now_utc = datetime.now().astimezone()
    recent = now_utc - timedelta(days=2)
    older = now_utc - timedelta(days=4)
    client.blocked.add(106)

    async def dialogs(**kwargs):
        assert kwargs == {'ignore_pinned': True}
        for index, latest in ((6, recent), (7, recent), (8, recent), (1, older)):
            user = users[index]
            yield SimpleNamespace(entity=user, date=latest,
                                  input_entity=t.InputPeerUser(user.id, user.access_hash))

    async def oldest(peer, limit, reverse):
        assert limit == 1 and reverse
        return [t.Message(1, t.PeerUser(peer.user_id),
                          date=older if peer.user_id == 107 else recent, message='First message')]

    with (patch.object(client, 'iter_dialogs', dialogs, create=True),
          patch.object(client, 'get_messages', side_effect=oldest),
          patch('review.inspect_opening', return_value=object()),
          patch.object(view, 'handle_opening', new_callable=AsyncMock) as accept):
        await view.lookback()
        accept.assert_awaited_once()
        assert accept.await_args.args[1].peer_id == t.PeerUser(108)
    print('OK lookback skips blocked, old conversations and dialogs outside three days')
    view.cancel_reads()
    print('OK opt-in, plain greetings, opening bursts, outgoing replies, declined reporting and stopping before block')


async def main():
    qt, root = make_window()
    demo = '--demo' in sys.argv
    app = Window(root, lambda: (None, None, True))
    tmp = TemporaryDirectory()
    app.saved_chats = SavedChats(Path(tmp.name) / 'saved-chats.sqlite3')
    qt.processEvents()
    client = Sample()
    app.live = True
    view = app.review = Review(app, client)
    assert MATCHES == 'Matched'
    for i in reversed(range(len(users))):
        view.add(users[i], dates[i], 'archived' if i < 7 else 'preview', scripts[names[i]][0])
    view.rows[MATCHES][101].status = 'Blocked'
    view.insert(view.rows[MATCHES][101])
    view.select_sender(100)
    qt.processEvents()
    if not view.history_task:
        view.selected()
    await view.history_task
    qt.processEvents()
    assert [view.list.item(i).uid for i in range(view.list.count())] == list(range(100, 109))
    view.search.setText('salary $800')
    assert [uid for uid, item in view.items.items() if not item.isHidden()] == [101]
    view.status.setCurrentText('Preview')
    assert all(item.isHidden() for item in view.items.values())
    view.search.clear()
    assert not view.items[108].isHidden() and view.items[101].isHidden()
    view.status.setCurrentText('All statuses')
    view.select_sender(100)
    await view.history_task
    transcript = view.body.toPlainText()
    positions = [transcript.index(msg) for msg in scripts[names[0]]]
    assert positions == sorted(positions)
    assert stamp(now) in view.body.toPlainText()
    if demo:
        root.setWindowTitle('Quiet Inbox - Sample data')
        root.show()
        for _ in range(3000):
            if app.finished:
                break
            qt.processEvents()
            await asyncio.sleep(.03)
        root.hide()
        return
    with patch('review.messagebox.askyesno', return_value=False):
        view.confirm()
        assert not client.calls and not view.action
    with patch('review.messagebox.askyesno', return_value=True), patch('review.messagebox.showinfo'):
        client.unavailable.add(100)
        view.confirm()
        await view.action
        assert not client.calls and not app.saved_chats.list()
        client.unavailable.clear()

        def check_preserved(req):
            key, info, deleted = app.saved_chats.list()[0]
            assert info['sender_id'] == req.peer.user_id and not deleted
            assert app.saved_chats.image(key) is not None
            assert [m[3] for m in app.saved_chats.messages(key)] == scripts[names[0]]
        client.pre_delete = check_preserved
        view.confirm()
        view.confirm()
        await view.action
        await view.list_task
        assert client.calls == ['ReportSpamRequest', 'BlockRequest', 'DeleteHistoryRequest']
        assert view.rows[MATCHES][100].status == BLOCKED and 100 in view.items
        saved = view.rows[BLOCKED][100]
        assert saved.status == BLOCKED and saved.history_deleted
        view.select_sender(100)
        await view.history_task
        assert view.act.isHidden() and not view.report_menu.isVisible()
        assert all(msg in view.body.toPlainText() for msg in scripts[names[0]])
        view.photos.toggle(view.active)
        await view.photos.large_task
        assert view.photos.original is not None
        assert scripts[names[0]][0].encode() not in app.saved_chats.path.read_bytes()
    client.pre_delete = lambda req: None
    print('OK cancellation, unavailable photo, duplicate click, Report spam, and earlier chat and photo')
    view.refresh()
    await view.list_task
    assert view.rows[BLOCKED][101].date == now
    view.select_sender(100)
    await view.history_task
    assert not view.unblock.isHidden()
    with patch('review.messagebox.askyesno', return_value=False):
        view.confirm_unblock()
        assert not view.action and 100 in client.blocked
    with patch('review.messagebox.askyesno', return_value=True):
        client.refuse = 'UnblockRequest'
        view.confirm_unblock()
        await view.action
        assert 100 in view.rows[BLOCKED] and 100 in client.blocked
        client.refuse = None
        view.confirm_unblock()
        view.confirm_unblock()
        await view.action
        await view.list_task
        assert client.calls.count('UnblockRequest') == 2
        assert 100 not in client.blocked and 100 not in view.rows[BLOCKED] and 101 in client.blocked
        assert 100 in view.reports and view.rows[MATCHES][100].status == 'Unblocked'
    client.deleted_through.pop(100)
    view.add(users[0], dates[0], 'archived', scripts[names[0]][0])
    print('OK unblock confirmation, failure, duplicate click, refresh and prior report')
    view.select_sender(101)
    await view.history_task
    await view.photos.preview_task
    assert not view.photo_preview.isHidden() and view.photo_preview.source
    root.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    root.resize(960, 540)
    root.show()
    for _ in range(5):
        qt.processEvents()
    assert view.photo_preview.width() == view.photo_preview.height()
    assert view.photo_preview.width() == view.chat_scroll.viewport().width()
    assert view.chat_scroll.verticalScrollBar().maximum() > 0
    old_width = view.photo_preview.width()
    root.resize(1110, 540)
    for _ in range(5):
        qt.processEvents()
    assert view.photo_preview.width() > old_width
    assert view.photo_preview.width() == view.photo_preview.height()
    assert view.photo_preview.width() == view.chat_scroll.viewport().width()
    root.resize(730, 1040)
    for _ in range(5):
        qt.processEvents()
    assert view.chat_scroll.verticalScrollBar().maximum() == 0
    assert view.photo_preview.width() == view.photo_preview.height() == view.chat_scroll.viewport().width()
    root.hide()
    assert view.panel.currentWidget() is view.chat_scroll
    view.photo_preview.leave()
    await view.photos.large_task
    assert view.photo_preview.isHidden()
    assert view.photos.original and (101, True) in client.downloads
    assert view.panel.currentWidget() is view.photos.viewer
    view.photos.fullscreen()
    assert view.photos.dialog.isFullScreen()
    QTest.keyClick(view.photos.dialog.canvas, Qt.Key.Key_Right)
    await view.photos.large_task
    assert view.active.user.id == 102 and view.photos.dialog.canvas.source
    QTest.keyClick(view.photos.dialog.canvas, Qt.Key.Key_Escape)
    assert view.photos.dialog is None and view.photos.viewer is not None
    view.select_sender(101)
    await view.history_task
    view.photos.toggle(view.active)
    await view.photos.large_task
    transcript = view.body.toPlainText()
    view.row_click(101, False)
    assert view.photos.viewer is None and view.body.toPlainText() == transcript
    view.row_click(101, True)
    await view.photos.large_task
    assert view.photos.viewer is not None
    downloads = len(client.downloads)
    view.photo_canvas.resize(480, 360)
    assert len(client.downloads) == downloads
    view.view_photo.click()
    assert view.photos.original is None and view.photos.viewer is None
    view.photos.toggle(view.active)
    await view.photos.large_task
    view.photos.viewer.leave()
    assert view.photos.viewer is None
    view.photos.toggle(view.active)
    view.photos.toggle(view.active)
    assert view.photos.viewer is None
    view.photos.toggle(view.active)
    view.select_sender(100)
    await view.history_task
    assert view.photos.viewer is None and view.photos.original is None
    view.select_sender(108)
    await view.history_task
    assert view.view_photo.isHidden() and view.photo_preview.isHidden()
    print('OK full photo, close and private photo fallback')
    messages = [f'Test message {i:02d}' for i in range(25)]
    with patch.dict(scripts, {names[8]: messages}):
        view.history(view.visible_row(108))
        await view.history_task
        assert view.has_more and view.before == 6
        view.older.click()
        await view.history_task
        transcript = view.body.toPlainText()
        assert [line for line in transcript.splitlines() if line in messages] == messages
        assert not view.has_more
    print('OK chronological history across pages')
    client.eligible = False
    client.calls.clear()
    assert (await moderate(client, users[1]))[:2] == (True,False)
    assert client.calls == ['BlockRequest']
    client.eligible = True
    client.refuse = 'BlockRequest'
    assert (await moderate(client, users[1]))[:2] == (False, True)
    client.refuse = 'ReportSpamRequest'
    assert (await moderate(client, users[1]))[:2] == (True, False)
    client.calls.clear()
    assert (await moderate(client, t.User(100, contact=True)))[:2] == (False, False)
    assert not client.calls
    print('OK partial failures, ineligible report and contact protection')
    client.refuse = None
    client.blocked = {101, 102, 103}
    client.block_page_size = 1
    client.unavailable = {103}
    view.refresh()
    await view.list_task
    assert set(view.rows[BLOCKED]) == {101}
    view.next.click()
    await view.list_task
    assert set(view.rows[BLOCKED]) == {101, 102}
    view.select_sender(101)
    await view.history_task
    with patch('review.messagebox.askyesno', return_value=False), patch('review.messagebox.showinfo'):
        view.report_menu.trigger()
        assert view.action is None
    assert client.deleted_through == {}

    def add_late_message(req):
        if req.peer.user_id == 101:
            scripts[names[1]].append('New message after confirmation')

    client.pre_delete = add_late_message
    with (patch('review.messagebox.askyesno', return_value=True), patch('review.messagebox.showinfo'),
          patch.dict(scripts, {names[1]: list(scripts[names[1]])})):
        view.report_menu.trigger()
        await view.action
        await view.list_task
        assert [m.message for m in await client.get_messages(users[1], 10)] == ['New message after confirmation']
    assert client.calls == ['ReportSpamRequest', 'DeleteHistoryRequest']
    assert set(client.deleted_through) == {101}
    assert client.blocked == {101, 102, 103}
    assert view.rows[BLOCKED][101].status == BLOCKED and not view.rows[BLOCKED][101].history_deleted

    # Version 1.3.0 copies did not explicitly store block state.
    old = app.saved_chats.save(102, names[2], [(9, None, False, 'Previously reviewed')], None)
    app.saved_chats.mark_deleted(old)

    client.calls.clear()
    client.blocked.add(104)
    client.block_page_size = 50
    view.refresh()
    await view.list_task
    assert view.list.selectionMode() == QAbstractItemView.SelectionMode.ExtendedSelection
    view.select_sender(101)
    view.selected()
    assert view.delete_button.isEnabled() and not view.delete_button.isHidden()
    with patch('review.messagebox.askyesno', return_value=False):
        view.delete_button.click()
        assert view.action is None and client.calls == []

    # Sender 103 has an unavailable photo. Sender 104 is unblocked after the list loads.
    client.blocked.remove(104)
    for uid in (101, 102, 103, 104):
        view.items[uid].setSelected(True)
    view.selected()
    assert view.act.isHidden() and view.unblock.isHidden()

    def check_updated_history(req):
        chat_id = req.peer.user_id
        key, _, _ = next(item for item in app.saved_chats.list() if item[1]['sender_id'] == chat_id)
        kept = [message[3] for message in app.saved_chats.messages(key)]
        assert kept == ([scripts[names[1]][0], 'Later message'] if chat_id == 101
                        else [scripts[names[2]][0], 'Previously reviewed'])

    client.pre_delete = check_updated_history
    with (patch('review.messagebox.askyesno', return_value=True), patch('review.messagebox.showinfo') as info,
          patch.dict(scripts, {names[1]: [*scripts[names[1]], 'Later message']})):
        view.delete_button.click()
        await view.action
        assert '1 of 3' in info.call_args.args[1]
    assert client.calls == ['DeleteHistoryRequest']
    assert client.deleted_through == {101: 2} and client.blocked == {101, 102, 103}
    assert view.rows[BLOCKED][101].status == BLOCKED and view.rows[BLOCKED][101].history_deleted
    assert view.rows[BLOCKED][102].status == BLOCKED and view.rows[BLOCKED][102].history_deleted
    print('OK selected Telegram deletion, cancellation, stale blocks, retained history and no new spam reports')

    view.cancel_reads()
    app.open_blocked()
    saved_view = app.review
    await saved_view.list_task
    assert saved_view.offline
    assert set(saved_view.rows[BLOCKED]) == {101, 102}
    row = saved_view.rows[BLOCKED][101]
    saved_view.select_sender(row.user.id)
    await saved_view.history_task
    saved_view.photos.toggle(row)
    await saved_view.photos.large_task
    assert saved_view.photos.original
    with patch('review.messagebox.askyesno', return_value=True):
        saved_view.confirm_forget(row)
        await saved_view.action
        await saved_view.list_task
    assert set(saved_view.rows[BLOCKED]) == {102}
    print('OK blocked pagination, single-button cleanup, newer messages protected, and previous conversations')
    saved_view.cancel_reads()
    await check_auto_mode(app)
    root.hide()
    await asyncio.get_running_loop().shutdown_default_executor()
    tmp.cleanup()


if __name__ == '__main__':
    asyncio.run(main())
