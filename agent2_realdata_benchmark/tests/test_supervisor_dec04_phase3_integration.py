"""Disposable integration tests: no network or real participant mail."""
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import pytest
from src.prototype.supervisor_live_allocation import allocate
from src.prototype.supervisor_live_scope import Scope, SUPERVISOR
from src.prototype.supervisor_live_notifications import notice
from src.prototype.supervisor_content import SupervisorBank
from src.prototype.supervisor_operational_intake import OperationalIntake
from src.prototype.supervisor_synthetic_store import SupervisorSyntheticStore, SyntheticStudyError
from src.prototype.supervisor_recruitment import RecruitmentLedger, RecruitmentError
BANK=Path(__file__).resolve().parents[1]/'data'/'supervisor_20261111'
T=datetime.now(timezone.utc)
HOST='study.selfhealing-edu.fr'
LINK=f'https://{HOST}/study/#invite='+('A'*54)

def test_configurable_allocation_no_fixed_ceiling():
    db=sqlite3.connect(':memory:');db.execute('BEGIN IMMEDIATE')
    for i in range(1200):allocate(db,i,T.isoformat(),limit=None)
    assert db.execute('SELECT COUNT(*) FROM live_randomization_draws').fetchone()[0]==1200
    for bid,size in db.execute('SELECT id,size FROM live_randomization_blocks'):
        counts=dict(db.execute('SELECT arm,COUNT(*) FROM live_randomization_draws WHERE block_id=? GROUP BY arm',(bid,)))
        assert all(v<=size//3 for v in counts.values())
        if sum(counts.values())==size:assert counts==dict.fromkeys('ABC',size//3)
    with pytest.raises(ValueError,match='1200'):allocate(db,1200,T.isoformat(),limit=1200)
    db.commit();db.close()

@pytest.mark.parametrize('kind,session,pc',[('invitation',1,0),('completion',2,41.1),('visit',2,41.1),('idle',2,44),('final',3,100)])
def test_bilingual_points_by_recipient(kind,session,pc):
    for email,school in [('test@example.org',False),('other@aivancity.ai',False),('test@aivancity.education',True),(SUPERVISOR,True)]:
        subject,body=notice(kind,session=session,percent=pc,link=LINK,host=HOST,scheduled=T,email=email)
        assert subject.startswith('AIvancity recherche quiz : ')
        assert ('ai points' in body.lower())==school
        assert '150' not in body and 'dpo@aivancity.ai' in body and body.count(LINK)==2
        if school:assert 'may be awarded at the end of the study' in body

def test_scope_and_actual_intake(tmp_path):
    root=tmp_path;root.chmod(0o700)
    store=SupervisorSyntheticStore(root,bank=SupervisorBank(BANK),operational=True,live_block_randomization=True,live_scope=Scope())
    intake=OperationalIntake(store,programs=('Fictional test',));ledger=RecruitmentLedger(root,live_scope=Scope())
    for e in ('test@example.org',SUPERVISOR):
        with pytest.raises(SyntheticStudyError):intake.issue(e,at=T)
        with pytest.raises(RecruitmentError):ledger.apply(email=e,questionnaire='external',language='en',privacy_accepted=True,at=T)
    # Expanded scope here is a local synthetic test, not an authorization.
    scope=Scope(None,True,False)
    store=SupervisorSyntheticStore(root,bank=SupervisorBank(BANK),operational=True,live_block_randomization=True,live_scope=scope)
    intake=OperationalIntake(store,programs=('Fictional test',));ledger=RecruitmentLedger(root,live_scope=scope)
    for email,kind,count in [('test@example.org','external',5),('student@aivancity.education','school',6)]:
        ledger.apply(email=email,questionnaire=kind,language='en',privacy_accepted=True,at=T)
        token=intake.issue(email,at=T)
        for lang in ('fr','en'):
            info=intake.consent_requirements(token,language=lang,at=T)
            assert len(info['required'])==count
            assert ('ai points' in ' '.join(info['required']).lower())==(kind=='school')
        intake.consent(token,checks=[True]*count,optional=False,language='en',at=T)
        answers={q.question_id:(q.correct_answer if i<4 else next(a for a in 'ABCD' if a!=q.correct_answer)) for i,q in enumerate(store.bank.forms['screening'])}
        assert intake.screening(token,answers=answers,at=T)['eligible']
        assert intake.register(token,age=24,program='Fictional test',at=T)['registered']
