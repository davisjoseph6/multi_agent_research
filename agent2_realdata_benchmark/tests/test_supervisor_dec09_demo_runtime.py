from types import SimpleNamespace
import inspect
import pytest
from flask import Flask
from src.prototype import supervisor_dec09_demo_mail as mail
from src.prototype.supervisor_dec09_demo_scope import create_demo_scope
from src.prototype.supervisor_dec09_demo_runtime import enable_demo, restrict_http
from src.prototype.supervisor_recruitment_web import make_recruitment_app
from src.prototype.supervisor_recruitment_dispatch import InvitationDispatcher
from src.prototype.supervisor_vps_web import make_supervisor_vps_app


def test_explicit_native_parameters():
    for obj in (make_recruitment_app,InvitationDispatcher,make_supervisor_vps_app):
        assert inspect.signature(obj).parameters['demo_scope'].default is None


def test_demo_scope_identity_and_live_separation(tmp_path,monkeypatch):
    tmp_path.chmod(0o700)
    monkeypatch.setattr(mail,'DEMO_ROOT',tmp_path)
    scope=create_demo_scope(tmp_path,mail.HOST)
    store=SimpleNamespace(live_scope=scope,folder=tmp_path)
    assert enable_demo(scope,store=store,host=mail.HOST)
    assert not enable_demo(None)
    with pytest.raises(ValueError):
        enable_demo(scope,store=store,host=mail.HOST,live=True)
    with pytest.raises(ValueError):
        enable_demo(scope,store=store,host='study.selfhealing-edu.fr')
    with pytest.raises(ValueError):
        enable_demo(scope,store=store,host=mail.HOST,sender=object())
    with pytest.raises(ValueError):
        enable_demo(scope,store=SimpleNamespace(live_scope=None,folder=tmp_path),host=mail.HOST)


@pytest.mark.parametrize('surface,allowed,denied',[
    ('recruitment','/interest/school','/control/api/approve'),
    ('control','/control/api/approve','/interest/student'),
    ('study','/study/api/status','/control/api/approve')])
def test_http_surfaces(surface,allowed,denied):
    app=Flask(__name__)
    app.add_url_rule('/<path:path>','dummy',lambda path:'fictional')
    restrict_http(app,surface)
    client=app.test_client()
    assert client.get(allowed).status_code==200
    assert client.get(denied).status_code==404
    assert client.get('/control/api/research-export-all.zip').status_code==404
    assert client.get('/study/api/staging-next-session').status_code==404


def test_native_apps_open_questionnaire_offline(tmp_path,monkeypatch):
    # The only documents and messages in this test are fictional fixtures.
    # No actual study participant or real provider is contacted.
    import hashlib
    import socket
    from pathlib import Path
    from src.prototype.supervisor_content import SupervisorBank
    from src.prototype.supervisor_dec09_demo_runtime import assemble
    from src.prototype.supervisor_mail_providers import MailRoute, MailDeliveryJournal
    from reportlab.pdfgen import canvas
    state=tmp_path/'state'; state.mkdir(mode=0o700)
    monkeypatch.setattr(mail,'DEMO_ROOT',state)
    def no_network(*args,**kwargs):
        pytest.fail('unexpected network or mail in startup test')
    monkeypatch.setattr(socket,'create_connection',no_network)
    monkeypatch.setattr(socket.socket,'connect',no_network)
    doc=tmp_path/'fictional-notice.pdf'
    pdf=canvas.Canvas(str(doc)); pdf.drawString(72,720,'FICTIONAL TEST ONLY'); pdf.save()
    class FixtureBundle:
        def file(self,key): return doc
        def digest(self,key): return hashlib.sha256(doc.read_bytes()).hexdigest()
    key=tmp_path/'key'; key.write_bytes(b'x'*32); key.chmod(0o600)
    journal=MailDeliveryJournal(state/'mail_audit.sqlite3',key)
    route=mail.DemoRecipientRoute(MailRoute(sender=SimpleNamespace(send=no_network),
        provider='graph_application',sender_email=mail.SENDER,journal=journal,identifier='supervisor_demo'))
    bank=SupervisorBank(Path.cwd()/'data'/'supervisor_20261111')
    runtime=assemble(root=state,bank=bank,programs=('fictional-test-program',),
        document_bundle=FixtureBundle(),privacy_notices={'en':doc,'fr':doc},
        route=route,rate_secret=b'x'*32)
    assert runtime['ledger']._dec09_demo_root == state
    assert any(getattr(runtime['ledger'], name, None) is runtime['scope'] for name in ('live_scope','scope'))
    client=runtime['recruitment'].test_client()
    base='https://'+mail.HOST
    headers={'X-Forwarded-Proto':'https','X-Forwarded-Host':mail.HOST}
    response=client.get('/interest/school',base_url=base,headers=headers)
    assert response.status_code==200, f'native questionnaire status {response.status_code}'
    assert client.get('/control/api/overview',base_url=base,headers=headers).status_code in (401,403,404)
    study=runtime['study'].test_client()
    assert study.get('/study/',base_url=base,headers=headers).status_code==200
    assert study.post('/study/api/staging-next-session',base_url=base,headers=headers).status_code in (401,403,404)



def test_native_ledger_explicit_root(tmp_path,monkeypatch):
    from src.prototype.supervisor_recruitment import RecruitmentLedger
    state=tmp_path/'state'; state.mkdir(mode=0o700)
    other=tmp_path/'other'; other.mkdir(mode=0o700)
    monkeypatch.setattr(mail,'DEMO_ROOT',state)
    scope=create_demo_scope(state,mail.HOST)
    with pytest.raises(ValueError):
        RecruitmentLedger(other,live_scope=scope)
    assert not list(other.iterdir()), 'wrong-root ledger wrote data before validation'
    ledger=RecruitmentLedger(state,live_scope=scope)
    assert ledger._dec09_demo_root == state
    assert enable_demo(scope,ledger=ledger,host=mail.HOST)
    with pytest.raises(ValueError):
        enable_demo(create_demo_scope(state,mail.HOST),ledger=ledger,host=mail.HOST)
    ledger._dec09_demo_root=other
    with pytest.raises(ValueError):
        enable_demo(scope,ledger=ledger,host=mail.HOST)
    # Ordinary ledger initialization does not gain a demo marker.
    plain=RecruitmentLedger(other)
    assert not hasattr(plain,'_dec09_demo_root')


def test_native_dispatcher_without_demo_still_requires_live():
    from src.prototype.supervisor_recruitment import RecruitmentError
    with pytest.raises(RecruitmentError, match='signed institutional LIVE release required'):
        InvitationDispatcher(intake=SimpleNamespace(store=None), ledger=None,
            sender=None, hostname=mail.HOST, live_verified=False)


def test_native_dispatcher_rejects_unbound_demo(tmp_path,monkeypatch):
    tmp_path.chmod(0o700)
    monkeypatch.setattr(mail,'DEMO_ROOT',tmp_path)
    scope=create_demo_scope(tmp_path,mail.HOST)
    store=SimpleNamespace(live_scope=scope,folder=tmp_path)
    # Reject a non-native sender, even with a valid demo scope and root.
    with pytest.raises(ValueError):
        InvitationDispatcher(intake=SimpleNamespace(store=store),ledger=None,
            sender=object(),hostname=mail.HOST,live_verified=False,demo_scope=scope)
    # An ordinary LIVE flag cannot be combined with demo authorization.
    with pytest.raises(ValueError):
        InvitationDispatcher(intake=SimpleNamespace(store=store),ledger=None,
            sender=None,hostname=mail.HOST,live_verified=True,demo_scope=scope)
    with pytest.raises(ValueError):
        InvitationDispatcher(intake=SimpleNamespace(store=store),ledger=None,
            sender=None,hostname=mail.HOST,live_verified=False,demo_scope=scope)


def test_native_dispatcher_hostname_guard_truth_table():
    # Exercise the actual constructor guard, without constructing a real participant.
    import ast
    tree=ast.parse(inspect.getsource(InvitationDispatcher))
    cls=tree.body[0]
    method=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='__init__')
    guards=[n for n in method.body if isinstance(n,ast.If) and len(n.body)==1 and
        isinstance(n.body[0],ast.Raise) and ast.unparse(n.body[0].exc)==
        "RecruitmentError('approved non-demo canonical study host required')"]
    assert len(guards)==1
    expr=compile(ast.Expression(guards[0].test),'<native hostname guard>','eval')
    def rejected(host,enabled):
        return eval(expr,{'__builtins__':{'type':type,'str':str}},
            {'hostname':host,'self':SimpleNamespace(_dec09_demo_enabled=enabled)})
    assert rejected(mail.HOST,False)
    assert not rejected(mail.HOST,True)
    assert rejected(mail.HOST,1)
    assert not rejected('study.selfhealing-edu.fr',False)
    for host in ('other-demo.selfhealing-edu.fr','demo.selfhealing-edu.fr.evil.invalid',
                 'demo.selfhealing-edu.fr/path','localhost',None,42):
        assert rejected(host,True)
        assert rejected(host,False)
    # The independent scope validator rejects noncanonical demo hosts even if
    # the ordinary hostname guard would permit them.


def test_native_public_recruitment_guard_truth_table():
    import ast
    tree=ast.parse(inspect.getsource(make_recruitment_app))
    guards=[n for n in tree.body[0].body if isinstance(n,ast.If) and len(n.body)==1 and
        isinstance(n.body[0],ast.Raise) and ast.unparse(n.body[0].exc)==
        "ValueError('public recruitment forms require signed LIVE release')"]
    assert len(guards)==1
    expr=compile(ast.Expression(guards[0].test),'<native recruitment guard>','eval')
    def rejected(public,live,demo,host,proxy):
        return eval(expr,{'__builtins__':{}},dict(public_intake_enabled=public,
            live_verified=live,_dec09_demo_enabled=demo,hostname=host,proxy_mode=proxy))
    assert rejected(True,False,False,mail.HOST,True)
    assert not rejected(True,False,True,mail.HOST,True)
    assert rejected(True,False,True,'localhost',True)
    assert rejected(True,False,True,'other-demo.example.invalid',True)
    assert rejected(True,False,True,mail.HOST,False)
    assert rejected(True,False,1,mail.HOST,True)
    assert not rejected(True,True,False,'study.selfhealing-edu.fr',True)
    assert not rejected(False,False,False,'localhost',False)


@pytest.mark.parametrize('surface',['study','control','recruitment'])
def test_independent_native_surfaces_offline(surface,tmp_path,monkeypatch):
    # Each surface gets its own fresh fictional state. An earlier factory
    # failure cannot mask the independent study or control startup result.
    import hashlib
    import socket
    from pathlib import Path
    from reportlab.pdfgen import canvas
    from src.prototype.supervisor_content import SupervisorBank
    from src.prototype.supervisor_recruitment import RecruitmentLedger
    from src.prototype.supervisor_operational_intake import OperationalIntake
    from src.prototype.supervisor_synthetic_store import SupervisorSyntheticStore
    from src.prototype.supervisor_mail_providers import MailRoute, MailDeliveryJournal
    state=tmp_path/'state'; state.mkdir(mode=0o700)
    monkeypatch.setattr(mail,'DEMO_ROOT',state)
    def no_network(*args,**kwargs):
        pytest.fail('unexpected network or mail in independent startup test')
    monkeypatch.setattr(socket,'create_connection',no_network)
    monkeypatch.setattr(socket.socket,'connect',no_network)
    doc=tmp_path/'fictional-notice.pdf'
    pdf=canvas.Canvas(str(doc)); pdf.drawString(72,720,'FICTIONAL TEST ONLY'); pdf.save()
    class FixtureBundle:
        def file(self,key): return doc
        def digest(self,key): return hashlib.sha256(doc.read_bytes()).hexdigest()
    scope=create_demo_scope(state,mail.HOST)
    bank=SupervisorBank(Path.cwd()/'data'/'supervisor_20261111')
    store=SupervisorSyntheticStore(state,bank=bank,operational=True,
        live_block_randomization=True,live_scope=scope)
    intake=OperationalIntake(store,programs=('fictional-test-program',),inactivity_days=7,
        document_bundle=FixtureBundle())
    headers={'X-Forwarded-Proto':'https','X-Forwarded-Host':mail.HOST}
    base='https://'+mail.HOST
    if surface=='study':
        app=make_supervisor_vps_app(intake,hostname=mail.HOST,proxy_mode=True,
            release_mode='staging',release_authorized=False,demo_scope=scope)
        client=restrict_http(app,'study').test_client()
        assert client.get('/study/',base_url=base,headers=headers).status_code==200
        assert client.post('/study/api/staging-next-session',base_url=base,headers=headers).status_code==404
        return
    ledger=RecruitmentLedger(state,live_scope=scope)
    key=tmp_path/'audit.key'; key.write_bytes(b'x'*32); key.chmod(0o600)
    journal=MailDeliveryJournal(state/'mail_audit.sqlite3',key)
    route=mail.DemoRecipientRoute(MailRoute(sender=SimpleNamespace(send=no_network),
        provider='graph_application',sender_email=mail.SENDER,journal=journal,identifier='supervisor_demo'))
    dispatcher=InvitationDispatcher(intake=intake,ledger=ledger,sender=route,
        hostname=mail.HOST,live_verified=False,demo_scope=scope)
    common=dict(research_db=state/'supervisor_operational_study.sqlite3',
        contacts_db=state/'supervisor_operational_contacts.sqlite3',dispatcher=dispatcher,
        inactivity_sender=route,operational_store=store,live_verified=False,demo_scope=scope)
    from src.prototype.supervisor_dec09_demo_runtime import require_demo_outbound
    bound=dict(store=store,ledger=ledger,dispatcher=dispatcher,sender=route,
        host=mail.HOST,proxy=True,public=True)
    assert require_demo_outbound(scope,**bound)
    for wrong in (dict(sender=object()),dict(dispatcher=object()),
                  dict(host='study.selfhealing-edu.fr'),dict(proxy=False),
                  dict(public=False),dict(store=None),dict(ledger=None)):
        with pytest.raises(ValueError):
            require_demo_outbound(scope,**(bound|wrong))
    second_route=mail.DemoRecipientRoute(MailRoute(sender=SimpleNamespace(send=no_network),
        provider='graph_application',sender_email=mail.SENDER,journal=journal,identifier='supervisor_demo'))
    with pytest.raises(ValueError):
        require_demo_outbound(scope,**(bound|dict(sender=second_route)))
    # Native factory must reject the wrong route before any outbound operation.
    with pytest.raises(ValueError):
        make_recruitment_app(ledger,hostname=mail.HOST,proxy_mode=True,
            public_intake_enabled=True,privacy_notices={'en':doc,'fr':doc},
            intake_rate_secret=b'x'*32,**(common|dict(inactivity_sender=second_route)))
    if surface=='control':
        app=make_recruitment_app(ledger,hostname='localhost',proxy_mode=False,
            public_intake_enabled=False,privacy_notices=None,**common)
        client=restrict_http(app,'control').test_client()
        assert client.get('/interest/student').status_code==404
        assert client.get('/control/api/research-export-all.zip').status_code==404
        return
    app=make_recruitment_app(ledger,hostname=mail.HOST,proxy_mode=True,
        public_intake_enabled=True,privacy_notices={'en':doc,'fr':doc},
        intake_rate_secret=b'x'*32,**common)
    client=restrict_http(app,'recruitment').test_client()
    assert client.get('/interest/school',base_url=base,headers=headers).status_code==200
    assert client.get('/control/api/overview',base_url=base,headers=headers).status_code==404


def test_dec09_native_student_only_boundary():
    app=Flask(__name__)
    app.add_url_rule('/<path:path>', 'dummy', lambda path:'fictional', methods=['GET','POST'])
    client=restrict_http(app,'recruitment').test_client()
    assert client.get('/interest/school').status_code==200
    for denied in ('/interest/external','/interest/researcher','/interest/other',
                   '/control/api/approve','/control/api/research-export-all.zip'):
        assert client.get(denied).status_code==404
    for allowed in ('/interest/privacy/en','/interest/privacy/fr','/interest/app.js','/interest/app.css'):
        assert client.get(allowed).status_code==200
    assert client.post('/interest/api/apply').status_code==200
