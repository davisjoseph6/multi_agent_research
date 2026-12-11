"""GENERAL LIVE functional checks; fixture mail only, no authorization or real send."""
from datetime import datetime, timezone, timedelta
import hashlib, re, secrets
from pathlib import Path
import pytest
from flask import Flask
from src.prototype.supervisor_live_scope import Scope, configure_general_live_scope
from src.prototype.supervisor_dec10_live_calendar import attach
from src.prototype.supervisor_dec10_research_timing import timing

PI="yaacoub@aivancity.ai"

def test_exact_pi_general_scope():
    legacy=Scope(250,False,False)
    with pytest.raises((ValueError,RuntimeError)):
        legacy.category(PI)
    assert configure_general_live_scope(legacy) is legacy
    s=configure_general_live_scope(legacy,enabled="1",host="study.selfhealing-edu.fr")
    assert s.enrollment_limit==250
    assert s.category(PI)==s.category("fictional001@aivancity.education")=="school"
    assert s.category(PI.upper())=="school"
    for address in ("other@aivancity.ai","outside@example.invalid","yaacoub@aivancity.ai.example.invalid",
                    "yaacoub@aivancity.ai,other@example.invalid"):
        with pytest.raises((ValueError,RuntimeError)):
            s.category(address)

def test_pi_exception_is_explicit_and_never_accepted_for_other_scopes():
    normal=Scope(250,False,False)
    for host in ("demo.selfhealing-edu.fr","localhost",""):
        with pytest.raises(ValueError):
            configure_general_live_scope(normal,enabled="1",host=host)
    for scope in (Scope(1,False,True), Scope(250,True,False), Scope(249,False,False)):
        assert configure_general_live_scope(scope) is scope
        with pytest.raises(ValueError):
            configure_general_live_scope(scope,enabled="1",host="study.selfhealing-edu.fr")
    with pytest.raises(ValueError):
        configure_general_live_scope(normal,enabled="true",host="study.selfhealing-edu.fr")


def test_calendar_real_dates():
    now=[datetime(2026,12,10,tzinfo=timezone.utc)]
    app=Flask(__name__)
    paths=("/interest/api/apply","/study/api/answer","/study/api/item","/study/api/withdraw",
           "/study/api/status","/control/api/send-invitations","/control/api/manual-reminder")
    for i,p in enumerate(paths): app.add_url_rule(p,str(i),lambda: ("ok",200),methods=["POST"])
    attach(app,clock=lambda:now[0])
    c=app.test_client()
    for p in paths: assert c.post(p).status_code==200
    now[0]=datetime(2026,12,13,23,tzinfo=timezone.utc)
    assert c.post(paths[0]).status_code==409
    assert c.post(paths[1]).status_code==200
    now[0]=datetime(2026,12,23,23,tzinfo=timezone.utc)
    for p in (paths[0],paths[1],paths[2],paths[5],paths[6]): assert c.post(p).status_code==409
    for p in (paths[3],paths[4]): assert c.post(p).status_code==200

def test_separate_inter_question_and_response_durations():
    t=datetime(2026,12,10,tzinfo=timezone.utc)
    rows=[dict(event_id=i,learner_id="P001",session_no=s,shown_at=(t+timedelta(seconds=a)).isoformat(),
               answered_at=(t+timedelta(seconds=b)).isoformat()) for i,s,a,b in [(1,1,0,4),(2,1,7,12),(3,2,20,23)]]
    r=list(timing(rows))
    assert r[0]["response_time_ms"]==4000
    assert r[1]["response_time_ms"]==5000
    assert r[1]["inter_answer_ms"]==8000
    assert r[1]["previous_answer_to_current_screen_ms"]==3000
    assert r[1]["inter_screen_ms"]==7000
    assert r[2]["inter_screen_ms"] is None
    assert r[2]["inter_answer_ms"] is None

def test_native_250_questionnaires_and_invitations(tmp_path):
    """Exercise native ledger, approval, dispatcher and mail journal at target volume.
    This is not a concurrency test or a claim that 250 participants completed sessions.
    The test uses an in-memory capture of fake transport calls, not Microsoft Graph.
    """
    from src.prototype.supervisor_recruitment import RecruitmentLedger
    from src.prototype.supervisor_recruitment_dispatch import InvitationDispatcher
    from src.prototype.supervisor_operational_intake import OperationalIntake
    from src.prototype.supervisor_synthetic_store import SupervisorSyntheticStore
    from src.prototype.supervisor_content import SupervisorBank
    from src.prototype.supervisor_mail_providers import MailRoute, MailRouter, MailDeliveryJournal
    from reportlab.pdfgen import canvas
    state=tmp_path/"state"; state.mkdir(mode=0o700)
    doc=tmp_path/"FICTIONAL-NOT-APPROVED.pdf"
    c=canvas.Canvas(str(doc)); c.drawString(72,720,"FICTIONAL TEST ONLY"); c.save()
    # The fixture has a real fictional manifest digest, distinct from its PDF digest.
    # Nothing here is institutional approval evidence or used outside this test.
    import json
    from src.prototype.supervisor_release_documents import REQUIRED
    document_sha256=hashlib.sha256(doc.read_bytes()).hexdigest()
    class Bundle:
        def __init__(self):
            self.bundle_id="FICTIONAL-ONLY"
            self.release_commit="0"*40
            self.version_dir=tmp_path
            self.documents={k:{"path":doc.name,"sha256":document_sha256,
                               "status":"fictional"} for k in sorted(REQUIRED)}
            raw=json.dumps({"decision":"not-approved","documents":self.documents},sort_keys=True).encode()
            self.manifest_sha256=hashlib.sha256(raw).hexdigest()
            manifest=tmp_path/"FICTIONAL-MANIFEST.json"
            manifest.write_bytes(raw)
            manifest.chmod(0o600)
        def file(self,key): return self.version_dir/self.documents[key]["path"]
        def digest(self,key): return self.documents[key]["sha256"]
    scope=configure_general_live_scope(Scope(250,False,False),enabled="1",host="study.selfhealing-edu.fr")
    ledger=RecruitmentLedger(state,live_scope=scope)
    bank=SupervisorBank(Path.cwd()/"data/supervisor_20261111")
    store=SupervisorSyntheticStore(state,bank=bank,operational=True,live_block_randomization=True,live_scope=scope)
    intake=OperationalIntake(store,programs=("Fictional Programme",),inactivity_days=7,document_bundle=Bundle())
    actor="davis.joseph@aivancity.education"; at=datetime(2026,12,10,9,tzinfo=timezone.utc)
    ledger.provision(email=actor,temporary_password=secrets.token_urlsafe(36),at=at)
    addresses=[PI]+[f"fictional{i:03d}@aivancity.education" for i in range(1,250)]
    captures=[]
    class FakeSender:
        def send(self,to,subject,body,delivery_key=None):
            assert to in addresses
            captures.append((to,subject,body))
    key=tmp_path/"audit.key"; key.write_bytes(secrets.token_hex(32).encode("ascii")); key.chmod(0o600)
    route=MailRoute(sender=FakeSender(),provider="graph_application",sender_email="quiz-adaptatif@aivancity.ai",
                    journal=MailDeliveryJournal(state/"mail_audit.sqlite3",key),identifier="fictional_live")
    router=MailRouter(routes={"fictional_live":route},default="fictional_live",by_actor={actor:"fictional_live"},allowed_actors={"fictional_live": {actor}})
    window=[True]
    dispatcher=InvitationDispatcher(intake=intake,ledger=ledger,sender=router,hostname="study.selfhealing-edu.fr",live_verified=True,automatic_window=lambda:window[0])
    from src.prototype.supervisor_recruitment_web import make_recruitment_app
    app=make_recruitment_app(ledger,hostname="study.selfhealing-edu.fr",proxy_mode=True,
        public_intake_enabled=True,live_verified=True,dispatcher=dispatcher,
        privacy_notices={"en":doc,"fr":doc},intake_rate_secret=b"x"*32,
        automatic_invitations=True)
    client=app.test_client()
    def apply(email):
        return client.post("/interest/api/apply",base_url="https://study.selfhealing-edu.fr",
            headers={"Origin":"https://study.selfhealing-edu.fr","X-Study-Request":"1","X-Forwarded-Proto":"https"},
            json=dict(email=email,first_name="Fictional",last_name="Participant",questionnaire="school",
                language="en",privacy_accepted=True))
    for email in addresses[:2]:
        assert apply(email).get_json()==dict(received=True,no_enrollment=True,invitation_queued=True)
    assert apply(addresses[0]).status_code==202
    assert len(ledger.pending_automatic_invitations())==2
    assert not captures
    window[0]=False
    assert dispatcher.dispatch_automatic(at=at)["accepted"]==0
    assert not captures
    window[0]=True
    assert dispatcher.dispatch_automatic(at=at)["accepted"]==2
    assert dispatcher.dispatch_automatic(at=at)["accepted"]==0
    assert len(captures)==2
    assert not ledger.pending_automatic_invitations()
    for email in addresses[2:]:
        ledger.apply(email=email,first_name="Fictional",last_name="Participant",questionnaire="school",language="en",
                     privacy_accepted=True,at=at,privacy_sha256=document_sha256)
    rows=ledger.candidates(); assert len(rows)==250
    ids=[]
    for row in rows:
        values=[row[k] for k in ("id","candidate_id") if k in row]
        assert values and len(set(values))==1 and type(values[0]) is int
        if row["invitation_status"]!="accepted":
            ids.append(values[0])
    assert len(ids)==248
    for start in range(0,len(ids),10):
        batch=ids[start:start+10]
        assert ledger.approve(ids=batch,actor=actor,at=at)==len(batch)
        dispatcher.dispatch(actor=actor,at=at,ids=batch,all_approved=False)
    assert len(captures)==250
    assert {m[0] for m in captures}==set(addresses)
    tokens=[]
    for _,_,body in captures:
        found=set(re.findall(r"https://study\.selfhealing-edu\.fr/study/\#invite=([A-Za-z0-9_-]{32,})",body))
        assert len(found)==1,"Expected one private credential per bilingual invitation"
        tokens.extend(found)
    assert len(set(tokens))==250
    assert not ledger.selected_for_invitation(all_approved=True)
    # Reopen the ledger to verify persisted recruitment status without resending.
    reopened=RecruitmentLedger(state,live_scope=scope)
    assert len(reopened.candidates())==250
    assert not reopened.selected_for_invitation(all_approved=True)

    # Exercise actual native consent, screening and enrollment for both categories.
    from src.prototype.supervisor_dec10_research_classification import classification
    from src.prototype.supervisor_research_export import student_research_ids
    selected = (PI, "fictional001@aivancity.education")
    for address in selected:
        message = next(body for to, _, body in captures if to == address)
        token = re.search(r"https://study\.selfhealing-edu\.fr/study/\#invite=([A-Za-z0-9_-]{32,})", message).group(1)
        copy = intake.consent_requirements(token, language="en", at=at)
        declarations = copy["required"]
        assert len(declarations)==6
        if address==PI:
            assert copy["verification_only"] is True
            assert copy["ai_points_eligible"] is False
            assert "operational verification only" in declarations[5]
            assert intake.information_is_school(token,at=at)
            assert not intake.reward_eligible(token,at=at)
            with pytest.raises(ValueError,match="cannot be shared"):
                intake.consent(token,checks=[True]*6,optional=True,language="en",at=at)
            fr=intake.consent_requirements(token,language="fr",at=at)
            assert len(fr["required"])==6 and fr["verification_only"] is True
        else:
            assert copy["ai_points_eligible"] is True
            assert "verification_only" not in copy
        intake.consent(token, checks=[True]*len(declarations), optional=False, language="en", at=at)
        answers = {q.question_id: (
            q.correct_answer if i < 4 else next(k for k in "ABCD" if k != q.correct_answer)
        ) for i,q in enumerate(bank.forms["screening"])}
        assert intake.screening(token, answers=answers, at=at)["eligible"]
        assert intake.register(token, age=25, program="Fictional Programme", at=at)["registered"]

    with store._tx() as db:
        records = {r["email"]:r["learner_id"] for r in db.execute(
            "SELECT email,learner_id FROM pii.contacts"
        )}
        assert set(records) == set(selected)
        assert classification(db, records[PI])["include_in_primary_analysis"] is False
        assert db.execute("SELECT open_data_consent FROM participants WHERE learner_id=?",(records[PI],)).fetchone()[0]==0
        assert student_research_ids(db) == [records[selected[1]]]
        assert db.execute("SELECT COUNT(*) FROM live_randomization_draws").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM live_verification_randomization_draws").fetchone()[0] == 1
        assert db.execute("SELECT ordinal FROM live_randomization_draws").fetchone()[0] == 0
        assert db.execute("SELECT ordinal FROM live_verification_randomization_draws").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 6
