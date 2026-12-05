"""No network, no actual participant addresses or mail."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pytest
from src.prototype.supervisor_content import SupervisorBank
from src.prototype.supervisor_operational_intake import OperationalIntake
from src.prototype.supervisor_synthetic_store import SupervisorSyntheticStore, SyntheticStudyError
from src.prototype.supervisor_live_scope import Scope
from src.prototype.supervisor_live_notifications import notice
BANK=Path(__file__).resolve().parents[1]/'data'/'supervisor_20261111'
T=datetime(2026,12,4,12,tzinfo=timezone.utc)
HOST='study.selfhealing-edu.fr'
LINK=f'https://{HOST}/study/#invite='+('A'*54)

@pytest.mark.parametrize('live,days',[(True,30),(False,21)])
def test_issuance_default(tmp_path,live,days):
    tmp_path.chmod(0o700)
    store=SupervisorSyntheticStore(tmp_path,bank=SupervisorBank(BANK),operational=True,live_block_randomization=live,live_scope=Scope() if live else None)
    intake=OperationalIntake(store,programs=('Fictional test',))
    token=intake.issue('fixture@aivancity.education',at=T)
    with store._tx() as db:
        exp=db.execute('SELECT expires_at FROM pii.invitations WHERE token_hash=?',(intake.digest(token),)).fetchone()[0]
    assert datetime.fromisoformat(exp)==T+timedelta(days=days)
    if live:
        with pytest.raises(SyntheticStudyError,match='30 days'):intake.issue('second@aivancity.education',at=T,validity_days=29)

@pytest.mark.parametrize('kind,session,pc',[('invitation',1,0),('completion',2,41.1),('visit',2,41.1),('idle',2,44),('final',3,100)])
@pytest.mark.parametrize('email,school',[('test@example.org',False),('other@aivancity.ai',False),('test@aivancity.education',True),('yaacoub@aivancity.ai',True)])
def test_common_notice(kind,session,pc,email,school):
    s,b=notice(kind,session=session,percent=pc,link=LINK,host=HOST,scheduled=T,email=email)
    fr,en=b.split('--- ENGLISH ---')
    assert s.startswith('AIvancity recherche quiz : ') and ' / ' in s
    assert 'sans incidence sur vos notes' in fr and 'do not affect academic grades' in en
    assert 'quelques jours' in fr and 'several days' in en
    assert 'ne partagez jamais' in fr and 'never share' in en
    assert 'pseudonymisées' in fr and 'pseudonymized' in en
    assert 'dpo@aivancity.ai' in fr and 'dpo@aivancity.ai' in en
    assert ('ai points' in fr.lower())==school and ('ai points' in en.lower())==school
    assert '150' not in b and b.count(LINK)==2
    assert f'Completion: {pc:g}%' in en
