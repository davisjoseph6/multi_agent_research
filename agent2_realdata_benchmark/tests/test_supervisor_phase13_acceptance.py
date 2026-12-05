"""Real application integration using reserved example address, isolated temporary state, no mail."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import pytest
from src.prototype import supervisor_live_scope as sc
from src.prototype.supervisor_acceptance_safety import restrict_acceptance_router
from src.prototype.supervisor_content import SupervisorBank
from src.prototype.supervisor_synthetic_store import SupervisorSyntheticStore,SyntheticStudyError
from src.prototype.supervisor_operational_intake import OperationalIntake
from src.prototype.supervisor_recruitment import RecruitmentLedger,RecruitmentError
from src.prototype.supervisor_mail_providers import MailRoute,MailRouter,MailDeliveryJournal

BANK=Path(__file__).resolve().parents[1]/'data'/'supervisor_20261111'
T=datetime.now(timezone.utc)
EMAIL='fictional-supervisor@example.org'
PROGRAM='Fictional test'

@pytest.fixture
def fixture(tmp_path,monkeypatch):
    root=tmp_path.resolve();root.chmod(0o700)
    monkeypatch.setattr(sc,'ACCEPTANCE_ROOT',root)
    monkeypatch.setattr(sc,'SUPERVISOR',EMAIL)
    scope=sc.Scope(1,False,True)
    return root,scope

def test_scope_intake_and_persistence(fixture):
    root,scope=fixture
    store=SupervisorSyntheticStore(root,bank=SupervisorBank(BANK),operational=True,live_block_randomization=True,live_scope=scope)
    intake=OperationalIntake(store,programs=(PROGRAM,),inactivity_days=7)
    ledger=RecruitmentLedger(root,live_scope=scope)
    for email in ('other@example.org','student@aivancity.education','fictional-supervisor+alias@example.org'):
        with pytest.raises(SyntheticStudyError):intake.issue(email,at=T)
        with pytest.raises(RecruitmentError):ledger.apply(email=email,questionnaire='school',language='en',privacy_accepted=True,at=T)
    with pytest.raises(RecruitmentError):ledger.apply(email=EMAIL,questionnaire='external',language='en',privacy_accepted=True,at=T)
    ledger.apply(email=EMAIL,questionnaire='school',language='en',privacy_accepted=True,at=T)
    token=intake.issue(EMAIL,at=T)
    with store._tx() as db:
        expiry=db.execute('SELECT expires_at FROM pii.invitations WHERE token_hash=?',(intake.digest(token),)).fetchone()[0]
    assert datetime.fromisoformat(expiry)==T+timedelta(days=30)
    for lang in ('fr','en'):
        copy=intake.consent_requirements(token,language=lang,at=T)
        assert len(copy['required'])==6 and copy['ai_points_eligible'] is True
    intake.consent(token,checks=[True]*6,optional=False,language='en',at=T)
    answers={q.question_id:(q.correct_answer if i<4 else next(a for a in 'ABCD' if a!=q.correct_answer)) for i,q in enumerate(store.bank.forms['screening'])}
    assert intake.screening(token,answers=answers,at=T)['eligible']
    assert intake.register(token,age=24,program=PROGRAM,at=T)['registered']
    reopened=SupervisorSyntheticStore(root,bank=SupervisorBank(BANK),operational=True,live_block_randomization=True,live_scope=scope)
    with reopened._tx() as db:
        assert db.execute('SELECT COUNT(*) FROM participants').fetchone()[0]==1
        assert db.execute('SELECT COUNT(*) FROM live_randomization_draws').fetchone()[0]==1
    assert OperationalIntake(reopened,programs=(PROGRAM,)).status(token,at=T)['stage']=='participant'

class FakeSender:
    def __init__(self):self.calls=[]
    def send(self,**kwargs):self.calls.append(kwargs)

def test_real_mail_router_denial_before_receipt(fixture):
    root,scope=fixture
    key=root/'test.key';key.write_bytes(b'X'*32);key.chmod(0o600)
    journal=MailDeliveryJournal(root/'mail_audit.sqlite3',key)
    sender=FakeSender();route=MailRoute(sender=sender,provider='graph_application',sender_email='quiz-adaptatif@aivancity.ai',journal=journal,identifier='fixture')
    actor='fictional-actor@example.org'
    router=MailRouter({'test':route},'test',allowed_actors={'test':frozenset({actor})})
    restrict_acceptance_router(router,scope,root)
    with pytest.raises(ValueError):router.send(to='other@example.org',subject='test',body='test')
    with pytest.raises(ValueError):router.routes['test'].send(to='other@example.org',subject='test',body='test',delivery_key='denied')
    with pytest.raises(Exception):router.for_actor('unapproved@example.org')
    with journal._connect() as db:assert db.execute('SELECT COUNT(*) FROM mail_receipts').fetchone()[0]==0
    router.for_actor(actor).send(to=EMAIL,subject='test',body='test',delivery_key='once')
    assert len(sender.calls)==1
    with pytest.raises(Exception):router.routes['test'].send(to=EMAIL,subject='test',body='test',delivery_key='once')
    assert len(sender.calls)==1
    with journal._connect() as db:assert db.execute('SELECT state FROM mail_receipts').fetchall()==[('accepted',)]
