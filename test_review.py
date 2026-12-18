"""Offline review tests. Pass --demo to show the fictional sample data."""
import asyncio
from datetime import datetime, timedelta
import sys
from pathlib import Path
import tkinter as tk
from unittest.mock import patch

from telethon import types as t, functions as f
from desktop import Window
from review import Review, BLOCKED, ARCHIVE, moderate, stamp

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

    async def download_profile_photo(self, user, file, download_big):
        assert file is bytes
        self.downloads.append((user.id, download_big))
        return (Path(__file__).parent / 'docs' / 'sample' / f'{user.id}.png').read_bytes()

    async def get_entity(self, peer):
        return users[peer.user_id - 100]

    async def get_messages(self, user, limit, offset_id):
        texts = scripts[user.first_name]
        start = dates[user.id - 100]
        return [t.Message(id=i+1, peer_id=t.PeerUser(user.id), date=start+timedelta(minutes=i),
                          message=msg) for i, msg in reversed(list(enumerate(texts)))
                if not offset_id or i+1 < offset_id][:limit]

    async def __call__(self, req):
        bytes(req)
        if isinstance(req, f.contacts.GetBlockedRequest):
            return t.contacts.Blocked([t.PeerBlocked(t.PeerUser(uid), now) for uid in self.blocked], [], users)
        if isinstance(req, f.messages.GetPeerSettingsRequest):
            return t.messages.PeerSettings(t.PeerSettings(report_spam=self.eligible), [], [])
        assert isinstance(req, (f.messages.ReportSpamRequest, f.contacts.BlockRequest, f.contacts.UnblockRequest))
        self.calls.append(type(req).__name__)
        if self.refuse == self.calls[-1]:
            return False
        if isinstance(req, f.contacts.UnblockRequest):
            self.blocked.discard(req.id.user_id)
        if isinstance(req, f.contacts.BlockRequest):
            self.blocked.add(req.id.user_id)
        return True

    async def iter_dialogs(self, folder):
        from types import SimpleNamespace
        assert folder == 1
        yield SimpleNamespace(entity=users[0], date=now)


async def main():
    root = tk.Tk()
    demo = '--demo' in sys.argv
    if not demo:
        root.withdraw()
    app = Window(root, lambda: (None, None, True))
    root.update_idletasks()
    print('Setup size', root.winfo_reqwidth(), root.winfo_reqheight())
    client = Sample()
    app.live = True
    view = app.review = Review(app, client)
    for i in reversed(range(len(users))):
        view.add(users[i], dates[i], 'archived' if i < 7 else 'preview', scripts[names[i]][0])
    view.rows['New matches'][101].status = 'Blocked'
    view.insert(view.rows['New matches'][101])
    view.list.selection_set('100')
    root.update()
    if not view.history_task:
        view.selected()
    await view.history_task
    root.update()
    print('Review size', root.winfo_reqwidth(), root.winfo_reqheight())
    transcript = view.body.get('1.0', 'end')
    positions = [transcript.index(msg) for msg in scripts[names[0]]]
    assert positions == sorted(positions)
    assert stamp(now) in view.body.get('1.0','end')
    if demo:
        root.title('Quiet Inbox - Sample data')
        for _ in range(3000):
            if app.finished:
                break
            root.update()
            await asyncio.sleep(.03)
        root.destroy()
        return
    with patch('review.messagebox.askyesno', return_value=False):
        view.confirm()
        assert not client.calls and not view.action
    with patch('review.messagebox.askyesno', return_value=True), patch('review.messagebox.showinfo'):
        view.confirm()
        view.confirm()
        await view.action
        assert client.calls == ['ReportSpamRequest', 'BlockRequest']
        view.confirm()
        assert not view.action and view.active.status == 'Blocked'
    print('OK cancel, double click, report, block, deduplication')
    view.switch(BLOCKED)
    await view.list_task
    assert view.rows[BLOCKED][101].date == now
    view.history(view.rows[BLOCKED][100])
    await view.history_task
    assert view.unblock.winfo_manager() == 'pack'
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
        assert 100 in view.reports and view.rows['New matches'][100].status == 'Unblocked'
    print('OK unblock confirmation, failure, duplicate click, refresh and prior report')
    view.history(view.rows[BLOCKED][101])
    await view.history_task
    view.view_photo.invoke()
    await view.photos.large_task
    assert view.photos.large and client.downloads[-1] == (101, True)
    assert view.photos.viewer.master is view.panel
    downloads = len(client.downloads)
    with patch.object(view.panel, 'winfo_width', return_value=480), \
            patch.object(view.panel, 'winfo_height', return_value=360):
        view.photos.resize(None)
        render = view.photos.render_pending
        assert render is not None
        root.after_cancel(render)
        view.photos.render()
    assert max(view.photos.large.width(), view.photos.large.height()) == 360
    assert len(client.downloads) == downloads
    view.view_photo.invoke()
    assert view.photos.large is None and view.photos.viewer is None
    view.photos.toggle(view.active)
    await view.photos.large_task
    view.photos.viewer.invoke()
    assert view.photos.viewer is None
    view.photos.toggle(view.active)
    view.photos.toggle(view.active)
    assert view.photos.viewer is None
    view.photos.toggle(view.active)
    view.history(view.rows['New matches'][100])
    await view.history_task
    assert view.photos.viewer is None and view.photos.large is None
    view.switch('New matches')
    view.history(view.rows['New matches'][108])
    await view.history_task
    assert str(view.view_photo['state']) == 'disabled'
    print('OK full photo, close and private photo fallback')
    messages = [f'Test message {i:02d}' for i in range(25)]
    with patch.dict(scripts, {names[8]: messages}):
        view.history(view.rows['New matches'][108])
        await view.history_task
        assert view.has_more and view.before == 6
        view.older.invoke()
        await view.history_task
        transcript = view.body.get('1.0', 'end')
        assert [line for line in transcript.splitlines() if line in messages] == messages
        assert not view.has_more
    print('OK chronological history across pages')
    view.switch(ARCHIVE)
    await view.list_task
    assert view.rows[ARCHIVE][100].name == names[0]
    print('OK blocked and archived lists')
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
    root.destroy()


if __name__ == '__main__':
    asyncio.run(main())
