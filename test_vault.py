import sys, uuid, asyncio, subprocess, contextlib, io
from unittest.mock import patch, AsyncMock, MagicMock
sys.path.insert(0,sys.argv[1])
import quiet_inbox as q
from quiet_inbox import win32cred as w, pywintypes, winerror
target=sys.argv[2] if len(sys.argv)>2 else 'Quiet Inbox test '+str(uuid.uuid4())
assert target.startswith('Quiet Inbox test ')
q.API_TARGET=target
dummy=(12345678,'a0'*16)
def login(live, fail=False):
    client=MagicMock()
    client.start=AsyncMock(side_effect=RuntimeError if fail else None)
    client.on.return_value=lambda cb:cb
    client.log_out=AsyncMock(return_value=True)
    client.disconnect=AsyncMock()
    async def done():pass
    if not fail:
        client.return_value=done()
        client.disconnected=done()
    with patch.object(q,'TelegramClient',return_value=client) as make, patch('builtins.input',side_effect=AssertionError if live else [str(dummy[0])]), patch.object(q,'getpass',side_effect=AssertionError if live else [dummy[1]]),contextlib.redirect_stdout(io.StringIO()) as buf:
        try:asyncio.run(q.run(live))
        except RuntimeError:assert fail
        assert make.call_args.args[1:] ==dummy
        assert isinstance(make.call_args.args[0],q.MemorySession)
        assert str(dummy[0]) not in buf.getvalue() and dummy[1] not in buf.getvalue()
        if not fail:client.log_out.assert_awaited_once()
def check_empty():
    try:w.CredRead(target,w.CRED_TYPE_GENERIC)
    except pywintypes.error as e:assert e.winerror==winerror.ERROR_NOT_FOUND
    else:raise AssertionError
if len(sys.argv)>2:
    login(True)
    print('Fresh Live process reused the saved test credentials without prompting')
    sys.exit()
check_empty()
try:
    login(False,True)
    check_empty()
    print('Failed sign-in saved nothing')
    login(False)
    saved=w.CredRead(target,w.CRED_TYPE_GENERIC)
    assert saved['Persist']==w.CRED_PERSIST_LOCAL_MACHINE
    assert saved['UserName']=='Quiet Inbox'
    print('Simulated Preview sign-in wrote to the local Windows vault')
    subprocess.run([sys.executable,'-I','-B',__file__,sys.argv[1],target],check=True)
    with patch.object(w,'CredRead',return_value={'CredentialBlob':b'bad'}),patch('builtins.input',return_value=str(dummy[0])),patch.object(q,'getpass',return_value=dummy[1]):
        assert q.api_credentials()==(*dummy,False)
    print('Unreadable entry was not overwritten')
finally:
    try:w.CredDelete(target,w.CRED_TYPE_GENERIC)
    except pywintypes.error as e:assert e.winerror==winerror.ERROR_NOT_FOUND
check_empty()
print('Temporary credential removed')
