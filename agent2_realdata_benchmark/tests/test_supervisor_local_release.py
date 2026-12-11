"""Fictional local release fixtures: no network or institutional approvals."""
from hashlib import sha256
import json
from pathlib import Path
import pytest

from src.prototype import supervisor_local_release as local


@pytest.fixture
def fixture(monkeypatch, tmp_path):
    blobs = {}
    def put(name, raw):
        path = str(local.CONFIG / name)
        blobs[path] = raw
        return {"path": path, "sha256": sha256(raw).hexdigest()}
    evidence = {k: put(k + ".fictional", b"fictional fixture only") for k in local.EVIDENCE}
    docs = {k: put(k + ".pdf", b"%PDF- fictional fixture") for k in local.DOCUMENTS}
    secret = put("fictional.key", b"0"*64)["path"]
    audit = put("fictional.audit", b"1"*64)["path"]
    config = {"schema": local.CONFIG_SCHEMA, "default":"institutional",
              "routes":{"institutional":{"provider":"graph_application",
              "email":"quiz-adaptatif@aivancity.ai",
              "tenant":"00000000-0000-0000-0000-000000000001",
              "client_id":"00000000-0000-0000-0000-000000000002",
              "client_secret_file":secret}}}
    mail = put("routes.json", json.dumps(config).encode())
    commit = "a"*40
    source = {"fictional.py":"b"*64}
    data = {"schema":local.SCHEMA, "commit":commit,
            "existing_approvals_verified_by_operator":True, "source_sha256":source,
            "supervisor_verification":False,
            "evidence":evidence,"documents":docs,"programs":["Fictional programme"],
            "grace_hours":48,"mail_config":mail,
            "mail_actors":[next(iter(local.ADMIN_EMAILS))],
            "scope":{"enrollment_limit":250,"external":False,"acceptance_only":False},
            "retention":"remove-direct-contacts-at-collection-end"}
    env = {local.ENV:str(local.RECORD),"SUPERVISOR_VPS_MODE":"live",
           "SUPERVISOR_VPS_ROOT":str(local.STATE),
           "SUPERVISOR_VPS_HOST":local.HOST,"SUPERVISOR_RECRUITMENT_HOST":local.HOST,
           "SUPERVISOR_VPS_COMMIT":commit,"SUPERVISOR_MAIL_TRANSPORT":"provider_router",
           "SUPERVISOR_PROGRAMS":"Fictional programme","SUPERVISOR_LIVE_GRACE_HOURS":"48",
           "SUPERVISOR_MAIL_CONFIG":mail["path"],
           "SUPERVISOR_MAIL_AUDIT_DB":str(local.STATE/"mail_audit.sqlite3"),
           "SUPERVISOR_MAIL_AUDIT_KEY_FILE":audit}
    def read(path, **kw):
        if str(path)==str(local.RECORD):
            return json.dumps(data).encode()
        return blobs[str(path)]
    monkeypatch.setattr(local,"protected_bytes",read)
    monkeypatch.setattr(local,"source_hashes",lambda root: source.copy())
    return tmp_path,commit,env,data,blobs


def test_local_release_binds_existing_material_and_school_scope(fixture):
    root,commit,env,data,blobs=fixture
    grant=local.load(root,commit,env=env)
    assert grant.scope.category("fictional@aivancity.education")=="school"
    for address in ("outside@example.invalid", "yaacoub@aivancity.ai"):
        with pytest.raises(ValueError):
            grant.scope.category(address)
    assert grant.bundle.release_commit==commit
    assert grant.bundle.digest("participant_information_school_en")==data["documents"]["participant_information_school_en"]["sha256"]
    assert grant.grace_hours==48
    router=grant.mail_router(None)
    with pytest.raises(ValueError):
        router.send(to="outside@example.invalid",subject="fictional",body="fictional")
    with pytest.raises(Exception):
        router.for_actor("outside@example.invalid")


@pytest.mark.parametrize("key,value",[
    ("existing_approvals_verified_by_operator",False),("commit","c"*40),
    ("source_sha256",{}),("evidence",{}),("documents",{}),
    ("programs",["Different"] ),("grace_hours",47),
    ("scope",{"enrollment_limit":250,"external":True,"acceptance_only":False}),
    ("retention","indefinite"),("mail_actors",["outside@example.invalid"]),
])
def test_local_release_rejects_mismatched_review(fixture,key,value):
    root,commit,env,data,blobs=fixture
    data[key]=value
    with pytest.raises((ValueError,TypeError)):
        local.load(root,commit,env=env)


@pytest.mark.parametrize("key,value",[
    (local.ENV,"/tmp/local-release.json"),("SUPERVISOR_VPS_ROOT","/tmp"),
    ("SUPERVISOR_VPS_HOST","demo.selfhealing-edu.fr"),
    ("SUPERVISOR_RECRUITMENT_HOST","localhost"),
    ("SUPERVISOR_GENERAL_LIVE_PI_EXCEPTION","1"),
    ("SUPERVISOR_MAIL_TRANSPORT","smtp"),
])
def test_local_release_rejects_unreviewed_environment(fixture,key,value):
    root,commit,env,data,blobs=fixture
    env[key]=value
    with pytest.raises(ValueError):
        local.load(root,commit,env=env)


def test_combined_local_release_uses_same_scope_for_intake_and_mail(fixture, monkeypatch):
    from src.prototype.supervisor_live_scope import SUPERVISOR
    from src.prototype.supervisor_dec10_research_classification import is_nonresearch
    root,commit,env,data,blobs=fixture
    data["supervisor_verification"]=True
    env["SUPERVISOR_GENERAL_LIVE_PI_EXCEPTION"]="1"
    with pytest.raises(ValueError):
        local.load(root,commit,env=env)
    # Fictional fixture only: existing correspondence is a separate bound input.
    data["evidence"]["supervisor_verification"]=dict(data["evidence"]["institutional_decision"])
    grant=local.load(root,commit,env=env)
    assert grant.scope.category(SUPERVISOR)=="school"
    assert grant.scope.category("fictional@aivancity.education")=="school"
    assert is_nonresearch(grant.scope,SUPERVISOR)
    assert not is_nonresearch(grant.scope,"fictional@aivancity.education")
    captured=[]
    monkeypatch.setattr(local.GraphMailSender,"send",lambda self,**kw:captured.append(kw["to"]))
    router=grant.mail_router(None)
    router.send(to=SUPERVISOR,subject="fictional",body="fictional")
    router.send(to="fictional@aivancity.education",subject="fictional",body="fictional")
    for address in ("outside@example.invalid", "other@aivancity.ai"):
        with pytest.raises(ValueError):
            router.send(to=address,subject="fictional",body="fictional")
    assert captured==[SUPERVISOR,"fictional@aivancity.education"]
    data["supervisor_verification"]=False
    with pytest.raises(ValueError):
        router.send(to=SUPERVISOR,subject="fictional",body="fictional")
    with pytest.raises(ValueError):
        local.load(root,commit,env=env)


def test_manual_only_requires_existing_calendar_scope_evidence(fixture):
    root,commit,env,data,blobs=fixture
    assert local.load(root,commit,env=env).calendar_mode=="scheduled"
    data["calendar_mode"]="manual-only"
    with pytest.raises(ValueError):
        local.load(root,commit,env=env)
    # Fictional scope evidence is only a test of binding, never real approval.
    path=str(local.CONFIG/"calendar.fictional")
    raw=b"fictional revised schedule fixture only"
    blobs[path]=raw
    data["evidence"]["calendar_authorization"]={"path":path,"sha256":sha256(raw).hexdigest()}
    assert local.load(root,commit,env=env).calendar_mode=="manual-only"
    blobs[path]=b"changed"
    with pytest.raises(ValueError,match="changed"):
        local.load(root,commit,env=env)


def test_local_release_rejects_changed_original(fixture):
    root,commit,env,data,blobs=fixture
    blobs[data["evidence"]["ethics_approval"]["path"]]=b"changed"
    with pytest.raises(ValueError,match="changed"):
        local.load(root,commit,env=env)
