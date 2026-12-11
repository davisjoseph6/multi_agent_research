from datetime import datetime, timezone
from flask import Flask
from src.prototype.supervisor_dec10_live_calendar import attach, effective_windows, _read_state
import json, os, pytest

NOW=datetime(2026,12,10,tzinfo=timezone.utc)
PATHS=("/interest/api/apply","/study/api/answer","/study/api/item","/study/api/withdraw","/study/api/status","/control/api/send-invitations","/control/api/approve","/control/api/manual-reminder","/study/api/register")

def test_manual_independent_stops():
    state=dict(recruitment_open=True,collection_open=True)
    app=Flask(__name__)
    for i,p in enumerate(PATHS): app.add_url_rule(p,str(i),lambda:("ok",200),methods=["POST"])
    attach(app,clock=lambda:NOW,manual=True,state_loader=lambda:state.copy())
    c=app.test_client()
    assert all(c.post(p).status_code==200 for p in PATHS)
    state["recruitment_open"]=False
    for i,p in enumerate(PATHS): assert c.post(p).status_code==(409 if i in (0,5,6) else 200)
    state["collection_open"]=False
    for i,p in enumerate(PATHS): assert c.post(p).status_code==(200 if i in (3,4) else 409)

def test_missing_or_corrupt_state_fails_closed():
    def missing(): raise FileNotFoundError()
    assert effective_windows(NOW,state_loader=missing)==(False,False)
    assert effective_windows(NOW,state_loader=lambda:{})==(False,False)
    assert effective_windows(NOW,state_loader=lambda:dict(recruitment_open="true",collection_open=True))==(False,False)

def test_operator_cannot_extend_calendar():
    opened=lambda:dict(recruitment_open=True,collection_open=True)
    assert effective_windows(datetime(2026,12,14,tzinfo=timezone.utc),state_loader=opened)==(False,True)
    assert effective_windows(datetime(2026,12,24,tzinfo=timezone.utc),state_loader=opened)==(False,False)

def test_state_file_permissions(tmp_path):
    p=tmp_path/"state.json"
    p.write_text(json.dumps(dict(recruitment_open=True,collection_open=True)))
    p.chmod(0o640)
    assert _read_state(p,owner=os.getuid())["collection_open"]
    p.chmod(0o666)
    with pytest.raises(ValueError): _read_state(p,owner=os.getuid())
    link=tmp_path/"link"; link.symlink_to(p)
    with pytest.raises(OSError): _read_state(link,owner=os.getuid())
