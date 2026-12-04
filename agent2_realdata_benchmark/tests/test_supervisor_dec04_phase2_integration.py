"""Full-store + mocked institutional sender tests. Never call external services."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
from uuid import uuid4
import json
from src.prototype.supervisor_content import SupervisorBank
from src.prototype.supervisor_synthetic_store import SupervisorSyntheticStore
from src.prototype.supervisor_operational_intake import OperationalIntake
from src.prototype.supervisor_recruitment import RecruitmentLedger
from src.prototype.supervisor_recruitment_dispatch import InvitationDispatcher
from src.prototype.supervisor_live_notifications import reconcile_completion,receipt_state,progress
from src.prototype.supervisor_vps_web import make_supervisor_vps_app
from src.prototype.supervisor_graph_mail import GraphMailSender
from src.prototype.supervisor_live_allocation import allocate
import sqlite3,pytest
BANK=Path(__file__).resolve().parents[1]/'data'/'supervisor_20261111'
HOST='study.selfhealing-edu.fr'
PROGRAM='Fictional local software test'

class FakeRoute:
    def __init__(self):self.messages=[]
    def send(self,**kw):self.messages.append(kw)


def test_three_completed_sessions_and_private_notification_status(tmp_path):
    t=datetime.now(timezone.utc);store=SupervisorSyntheticStore(tmp_path,bank=SupervisorBank(BANK),operational=True,live_block_randomization=True)
    intake=OperationalIntake(store,programs=(PROGRAM,));ledger=RecruitmentLedger(tmp_path);mail=FakeRoute()
    email=f'fictional-dec04-{uuid4().hex}@aivancity.education'
    ledger.apply(email=email,questionnaire='school',language='fr',privacy_accepted=True,at=t)
    cid=ledger.candidates()[0]['candidate_id'];actor='davis.joseph@aivancity.education'
    ledger.approve(ids=[cid],actor=actor,at=t)
    assert InvitationDispatcher(intake=intake,ledger=ledger,sender=mail,hostname=HOST,live_verified=True).dispatch(actor=actor,at=t,ids=[cid])['accepted']==1
    assert 'Completion: 0%' in mail.messages[0]['body']
    token=(tmp_path/f'candidate-invite-{cid:06d}.txt').read_text().strip().split('#invite=',1)[1]
    intake.consent(token,checks=[True]*6,optional=False,language='en',at=t)
    bank=store.bank;answers={q.question_id:(q.correct_answer if i<4 else next(a for a in 'ABCD' if a!=q.correct_answer)) for i,q in enumerate(bank.forms['screening'])}
    assert intake.screening(token,answers=answers,at=t)['eligible']
    assert intake.register(token,age=24,program=PROGRAM,at=t)['registered'];ref=intake.learner(token,at=t)
    app=make_supervisor_vps_app(intake,hostname=HOST,proxy_mode=True,release_mode='live',release_authorized=True);client=app.test_client()
    def post(path,data):
        r=client.post('/study/api/'+path,json=data,base_url='https://'+HOST,headers={'Origin':'https://'+HOST,'X-Study-Request':'1','X-Forwarded-Proto':'https','X-Forwarded-For':'127.0.0.1'},environ_overrides={'REMOTE_ADDR':'127.0.0.1'})
        assert r.status_code==200,r.json;return r.json
    post('exchange',{'token':token})
    for session,expected in ((1,41.1),(2,64.4),(3,100.0)):
        at=t+timedelta(days=(session-1)*4)
        for step in range(120):
            phase=store.progress(ref,token)['phase']
            if phase=='SURVEY':break
            item=store.next_item(ref,token);qid=item.get('question_id');req=uuid4().hex
            if phase in ('PRETEST','POSTTEST'):
                store.answer_assessment(ref,token,item_id=qid,choice=bank.get(qid,form=phase.lower()).correct_answer,request_id=req,shown_at=at,answered_at=at)
            elif phase=='QUIZ':
                choice=bank.get(qid,form='practice').correct_answer if qid else None
                store.answer_quiz(ref,token,item_id=qid,choice=choice,request_id=req,shown_at=at,answered_at=at)
            else:pytest.fail('unexpected phase')
        else:pytest.fail('quiz failed to reach survey')
        store.submit_survey(ref,token,values=(4,4,4,4,4,4),time_ms=0,request_id=uuid4().hex,at=at)
        with store._tx() as db:assert progress(db,ref)==expected;assert receipt_state(db,ref,session)=='pending'
        # Browser receives truthful pending status before mocked Graph acceptance.
        assert post('session-summary',{})['sessions'][-1]['completion_mail_state']=='pending'
        assert reconcile_completion(store,ledger,host=HOST,at=at,send=mail.send)['accepted']==1
        assert reconcile_completion(store,ledger,host=HOST,at=at,send=mail.send)['accepted']==0
        summary=post('session-summary',{});assert summary['completion_percent']==expected;assert summary['sessions'][-1]['completion_mail_state']=='accepted'
        assert f'Completion: {expected:g}%' in mail.messages[-1]['body']
        if session<3:store.open_next_session(ref,token,at=t+timedelta(days=session*4))
    assert len(mail.messages)==4
    assert all(m['subject'].startswith('AIvancity recherche quiz : ') for m in mail.messages)


def test_actual_graph_class_cache_mocked():
    urls=[]
    def transport(url,**kwargs):
        urls.append(url)
        if 'login.microsoftonline' in url:return 200,json.dumps({'access_token':'mock-token','expires_in':3600}).encode()
        assert kwargs['headers']['Authorization']=='Bearer mock-token'
        return 202,b''
    client=GraphMailSender(tenant_id='1'*8+'-1111-1111-1111-'+'1'*12,client_id='2'*8+'-2222-2222-2222-'+'2'*12,client_secret='test-only-not-real-secret',sender_email='quiz-adaptatif@aivancity.ai',live_release_verified=True,transport=transport)
    for _ in range(3):client.send(to='synthetic@example.test',subject='Test',body='Synthetic')
    assert len([u for u in urls if 'login.microsoftonline' in u])==1
    assert len([u for u in urls if 'sendMail' in u])==3


def test_lifetime_ceiling():
    with sqlite3.connect(':memory:') as db:
        db.execute('BEGIN IMMEDIATE')
        with pytest.raises(ValueError,match='250'):allocate(db,250,datetime.now(timezone.utc).isoformat())
