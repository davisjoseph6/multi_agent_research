"""Local integration only; no network or mail; use disposable DBs."""
from datetime import datetime, timezone
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
from src.prototype.supervisor_content import SupervisorBank
from src.prototype.supervisor_operational_intake import OperationalIntake
from src.prototype.supervisor_synthetic_store import SupervisorSyntheticStore
from src.prototype.supervisor_research_export import build_student_research_archive
import sqlite3,json
from io import BytesIO
from zipfile import ZipFile
BANK=Path(__file__).resolve().parents[1]/'data'/'supervisor_20261111'
PROGRAM='Fictional local QA programme'
def now():return datetime.now(timezone.utc)
def test_randomization_actual_registration_and_export(tmp_path):
    bank=SupervisorBank(BANK)
    store=SupervisorSyntheticStore(tmp_path,bank=bank,operational=True,live_block_randomization=True)
    intake=OperationalIntake(store,programs=(PROGRAM,))
    answers={q.question_id:(q.correct_answer if i<4 else next(a for a in 'ABCD' if a!=q.correct_answer)) for i,q in enumerate(bank.forms['screening'])}
    tokens=[]
    for _ in range(18):
        token=intake.issue(f'fictional-local-{uuid4().hex}@aivancity.education',at=now(),validity_days=30)
        intake.consent(token,checks=[True]*6,optional=False,language='en',at=now())
        assert intake.screening(token,answers=answers,at=now())['eligible']
        tokens.append(token)
    def register(token):
        assert intake.register(token,age=24,program=PROGRAM,at=now())['registered']
        return intake.learner(token,at=now())
    with ThreadPoolExecutor(max_workers=6) as pool:refs=list(pool.map(register,tokens))
    assert len(set(refs))==18
    with store._tx() as db:
        draws=db.execute('SELECT ordinal,arm,assigned_at FROM live_randomization_draws ORDER BY ordinal').fetchall()
        assert len(draws)==18
        for ordinal,arm,stamp in draws:
            assert datetime.fromisoformat(stamp).utcoffset() is not None
            assert db.execute('SELECT grp FROM participants WHERE learner_id=?',(f'STUDY_P{ordinal+1:03d}',)).fetchone()[0]==arm
    with sqlite3.connect(store.research.as_uri()+'?mode=ro',uri=True) as db:
        with ZipFile(BytesIO(build_student_research_archive(db,learner_id=refs[0]))) as z:
            data=json.loads(z.read('research_metadata.json'))
    assert data['recovery_episodes']==[]
    assert len(data['recovery_by_session'])==3
    assert all(r['episodes_started']==0 for r in data['recovery_by_session'])
    # No reallocation on restart or link resumption.
    restart=SupervisorSyntheticStore(tmp_path,bank=bank,operational=True,live_block_randomization=True)
    r=OperationalIntake(restart,programs=(PROGRAM,))
    assert [r.learner(t,at=now()) for t in tokens]==refs
