import json
from types import SimpleNamespace
import pytest
from src.prototype import supervisor_dec09_demo_mail as m
from src.prototype.supervisor_mail_providers import MailDeliveryError, MailDeliveryUnknown

TENANT='21e3f437-43d4-4ee7-9670-a6bebd6c9061'
CLIENT='00000000-0000-4000-8000-000000000001'

def make(post):
    return m.DemoGraphSender(tenant=TENANT,client_id=CLIENT,
       secret_path=m.CONFIG_ROOT/'graph-client.secret',read=lambda *a:b'fictional-secret',post=post)

@pytest.mark.parametrize('address',['student@aivancity.education','outside@example.invalid',
    'yaacoub@aivancity.ai,other@example.invalid','Antoun <yaacoub@aivancity.ai>','',None])
def test_scope_before_network(address):
    def forbidden(*args):
        pytest.fail('network called for unauthorized recipient')
    with pytest.raises(ValueError):
        make(forbidden).send(address,'subject','body')


def test_graph_message():
    calls=[]
    def post(url,data,headers):
        calls.append((url,data,headers))
        return (200,b'{"access_token":"fictional-token"}') if len(calls)==1 else (202,b'')
    make(post).send(m.RECIPIENT.upper(),'subject','body','stable-key')
    assert len(calls)==2
    assert calls[0][0].startswith('https://login.microsoftonline.com/')
    assert calls[1][0].endswith('/users/quiz-adaptatif%40aivancity.ai/sendMail')
    assert json.loads(calls[1][1])['message']['toRecipients']==[{'emailAddress':{'address':m.RECIPIENT}}]


def test_auth_failure_no_send():
    calls=[]
    def post(*args):
        calls.append(args)
        return 200,b'{}'
    with pytest.raises(MailDeliveryError):
        make(post).send(m.RECIPIENT,'subject','body')
    assert len(calls)==1


def test_uncertain_no_retry():
    calls=[]
    def post(*args):
        calls.append(args)
        if len(calls)==1:
            return 200,b'{"access_token":"fictional-token"}'
        raise TimeoutError()
    with pytest.raises(MailDeliveryUnknown):
        make(post).send(m.RECIPIENT,'subject','body')
    assert len(calls)==2


def test_wrapper_scope_and_key():
    calls=[]
    route=SimpleNamespace(provider='graph_application',email=m.SENDER,identifier='demo',
        journal=object(),send=lambda **kw:calls.append(kw))
    wrapped=m.DemoRecipientRoute(route)
    with pytest.raises(ValueError):
        wrapped.send(to='student@aivancity.education',subject='subject',body='body')
    assert calls==[]
    wrapped.send(to=m.RECIPIENT,subject='subject',body='body',delivery_key='native-key')
    assert calls[-1]['delivery_key']=='native-key'
    wrapped.send(to=m.RECIPIENT,subject='subject',body='body')
    wrapped.send(to=m.RECIPIENT,subject='subject',body='body')
    assert calls[-1]['delivery_key']==calls[-2]['delivery_key']


def test_wrong_host_or_root():
    with pytest.raises(ValueError):
        m.validate_realm(m.DEMO_ROOT,'study.selfhealing-edu.fr')
    with pytest.raises(ValueError):
        m.validate_realm('/var/lib/ijcai-supervisor-live',m.HOST)


def test_native_route_and_journal(tmp_path):
    # This test runs against the repository's actual native journal and route.
    # All HTTP is injected; no credentials or real network access are used.
    import base64
    import os
    from src.prototype.supervisor_mail_providers import MailDeliveryJournal, MailRoute
    tmp_path.chmod(0o700)
    journal=None
    for i, material in enumerate((b'x'*32,b'78'*32,base64.urlsafe_b64encode(b'x'*32))):
        key=tmp_path/f'audit-{i}.key'
        key.write_bytes(material); key.chmod(0o600)
        try:
            journal=MailDeliveryJournal(tmp_path/f'audit-{i}.sqlite3',key)
        except (ValueError,TypeError,RuntimeError,OSError):
            continue
        break
    assert journal is not None, 'native journal constructor rejected test key formats'
    calls=[]
    def post(url,data,headers):
        calls.append(url)
        return (200,b'{"access_token":"fictional-token"}') if url.endswith('/token') else (202,b'')
    route=MailRoute(sender=make(post),provider='graph_application',sender_email=m.SENDER,
                    journal=journal,identifier='supervisor_demo')
    wrapped=m.DemoRecipientRoute(route)
    with pytest.raises(ValueError):
        wrapped.send(to='student@aivancity.education',subject='subject',body='body',delivery_key='a'*64)
    assert calls==[]
    wrapped.send(to=m.RECIPIENT,subject='subject',body='body',delivery_key='a'*64)
    assert len(calls)==2
    try:
        wrapped.send(to=m.RECIPIENT,subject='subject',body='body',delivery_key='a'*64)
    except (MailDeliveryError,MailDeliveryUnknown,ValueError):
        pass
    assert len(calls)==2, 'duplicate attempted a second provider call'
