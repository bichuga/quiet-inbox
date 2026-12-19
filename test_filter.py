import sys,asyncio
sys.path.insert(0,sys.argv[1])
import quiet_inbox as q
from telethon import types as t, functions as f, events
from types import SimpleNamespace
from unittest.mock import AsyncMock

async def case(name, live=True, expected=False, auto=False, **kw):
    uid=12425124
    peer=t.PeerUser(uid)
    sender=t.User(uid, access_hash=4242, **kw)
    def msg(i,out=False):
        return t.Message(id=i,peer_id=peer,from_id=peer,message="test",out=out)
    history=[msg(100)]
    ev=events.NewMessage.Event(t.Message(id=100,peer_id=t.PeerChat(14),from_id=peer,message='test') if name=='group' else history[0])
    ev.get_sender=AsyncMock(return_value=sender)
    ev.get_input_chat=AsyncMock(return_value=t.InputPeerUser(uid,4242))
    if name=='prior':history.append(msg(99))
    if name=='reply':history.insert(0,msg(101,True))
    if name=='burst':history.insert(0,msg(101))
    if name=='long_burst':history[:0]=[msg(i) for i in range(107,100,-1)]

    d=t.Dialog(peer,history[0].id,0,0,len(history),0,0,0,t.PeerNotifySettings())
    if name=='read':d.unread_count=0
    if name=='pinned':d.pinned=True
    if name=='archived':d.folder_id=1
    if name=='stale':d.top_message+=1
    if name=='new_contact':sender=t.User(uid,contact=True)
    changes=[]
    class Fake:
        async def get_messages(self,p,limit):return history[:limit]
        async def iter_messages(self,p,reverse=False):
            for message in reversed(history) if reverse else history:
                yield message
        async def __call__(self,req):
            bytes(req)
            if isinstance(req,f.messages.GetPeerDialogsRequest):
                if name=='incoming_race':
                    history.insert(0,msg(101))
                    d.top_message=101
                return SimpleNamespace(users=[sender],dialogs=[d])
            assert isinstance(req,f.account.UpdateNotifySettingsRequest)
            assert req.peer.peer.user_id==uid
            changes.append("mute")
            return name!='failed'
        async def edit_folder(self,p,folder):
            assert p.user_id==uid and folder==1
            changes.append("archive")
    if auto:
        opening=await q.find_opening_chat(Fake(), ev, auto=True)
        assert bool(opening)==expected,(name,opening)
        if opening:
            await q.filter_opening_chat(Fake(), opening, live)
    else:
        await q.inspect_chat(Fake(),ev,live)
    assert changes==(['mute','archive'] if expected and name!='archived' else
                     ['mute'] if name=='failed' else []),(name,changes)
    print('OK',name)
async def main():
    await case('preview',False)
    for name in ('stranger','burst'):await case(name,expected=True)
    for name in ('prior','reply','read','pinned','archived','stale','new_contact','failed','group'):await case(name)
    for name in ('verified','bot','support','contact','mutual_contact','min','deleted','is_self'):await case(name,**{name:True})
    for name in ('long_burst','read','archived','incoming_race'):await case(name,auto=True,expected=True)
    await case('verified',auto=True,expected=True,verified=True)
    for name in ('prior','reply','pinned','new_contact','group'):await case(name,auto=True)
asyncio.run(main())


