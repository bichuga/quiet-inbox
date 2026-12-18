"""Offline review tests. Pass --demo to show the fictional sample data."""
import asyncio
from datetime import datetime, timedelta
import sys
import tkinter as tk
from unittest.mock import patch

from telethon import types as t, functions as f
from desktop import Window
from review import Review, BLOCKED, ARCHIVE, moderate, stamp

now = datetime(2026, 5, 12, 15, 46).astimezone()
names = ['Alex P.', 'Daily Offers', 'Sofia Martin', 'Mark D.', 'Hiring Team', 'Travel Deals']
users = [t.User(i + 100, first_name=n, access_hash=i + 20) for i, n in enumerate(names)]


class Sample:
    def __init__(self):
        self.calls = []
        self.eligible = True
        self.refuse = None

    async def get_entity(self, peer):
        return users[peer.user_id - 100]

    async def get_messages(self, user, **kwargs):
        texts = ['Hi! Are you interested in a part-time job you can do from home?', 'We pay daily. Can I send you the details?']
        return [t.Message(id=i+1, peer_id=t.PeerUser(user.id), date=now-timedelta(minutes=1-i),
                          message=msg) for i, msg in reversed(list(enumerate(texts)))]

    async def __call__(self, req):
        bytes(req)
        if isinstance(req, f.contacts.GetBlockedRequest):
            return t.contacts.Blocked([t.PeerBlocked(t.PeerUser(users[1].id), now)], [], users)
        if isinstance(req, f.messages.GetPeerSettingsRequest):
            return t.messages.PeerSettings(t.PeerSettings(report_spam=self.eligible), [], [])
        assert isinstance(req, (f.messages.ReportSpamRequest, f.contacts.BlockRequest))
        self.calls.append(type(req).__name__)
        return self.refuse != self.calls[-1]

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
        view.add(users[i], now-timedelta(minutes=i*35), 'archived', 'Example')
    view.list.selection_set('100')
    root.update()
    if not view.history_task:
        view.selected()
    await view.history_task
    root.update()
    print('Review size', root.winfo_reqwidth(), root.winfo_reqheight())
    assert 'part-time' in view.body.get('1.0','end') and stamp(now) in view.body.get('1.0','end')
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
    view.switch(ARCHIVE)
    await view.list_task
    assert view.rows[ARCHIVE][100].name == 'Alex P.'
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
