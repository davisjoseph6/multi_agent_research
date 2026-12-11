"""Prepare private production configuration from EXISTING verified originals.

Run locally on the VPS from a clean tested checkout. No external documents
are created, no signature is simulated, no mail is sent and no services or
routing are started. The operator must independently verify actual approvals.
"""
from argparse import ArgumentParser
from hashlib import sha256
import json
import os
from pathlib import Path
import pwd
import secrets
import stat
import subprocess
import tempfile

from src.prototype import supervisor_local_release as local
from src.prototype.supervisor_live_content_review import source_hashes

ROOT = Path(__file__).resolve().parents[1]
PENDING = local.CONFIG / "pending-inputs-v3-whwmirjd"
UNITS = ("study.service", "recruitment.service", "control.service",
         "reminders.service", "reminders.timer")


def original(path):
    p = Path(path).expanduser()
    if not p.is_absolute() or p.resolve() != p:
        raise ValueError("use an existing canonical absolute original file path")
    with os.fdopen(os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("original must be a regular file")
        raw = f.read(32*1024*1024+1)
    if not raw or len(raw)>32*1024*1024:
        raise ValueError("original file size invalid")
    return raw


def private_write(path, raw, gid, mode=0o640):
    flags=os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW
    fd=os.open(path,flags,mode)
    try:
        with os.fdopen(fd,"wb") as f:
            os.fchown(f.fileno(),0,gid)
            os.fchmod(f.fileno(),mode)
            f.write(raw); f.flush(); os.fsync(f.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def bound(path):
    return {"path":str(path),"sha256":sha256(local.protected_bytes(path)).hexdigest()}


def env_bytes(values):
    lines=[]
    for key,value in sorted(values.items()):
        if not isinstance(value,str) or any(c in value for c in ("\r","\n","\0")):
            raise ValueError("invalid environment value")
        lines.append(key+'="'+value.replace("\\","\\\\").replace('"','\\"')+'"')
    return ("\n".join(lines)+"\n").encode()


def ask(message, default=None):
    value=input(message+(" ["+str(default)+"]" if default else "")+": ").strip()
    if not value and default is not None:
        return str(default)
    if not value:
        raise ValueError("existing verified input required")
    return value


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("--pending",type=Path,default=PENDING)
    parser.add_argument("--decision",type=Path)
    parser.add_argument("--supervisor-verification",type=Path,
                        help="Existing correspondence covering the same-production non-research verification")
    parser.add_argument("--ethics-approval",type=Path)
    parser.add_argument("--manual-only",action="store_true",
                        help="Use manual closing only where the existing approved research schedule permits this")
    parser.add_argument("--calendar-evidence",type=Path,
                        help="Existing decision covering the revised research schedule, not merely permission to edit software")
    parser.add_argument("--mailbox-authorization",type=Path)
    parser.add_argument("--document",action="append",default=[],metavar="KEY=ABSOLUTE_PATH")
    parser.add_argument("--program",action="append")
    parser.add_argument("--grace-hours",type=int)
    parser.add_argument("--mail-actor",action="append")
    args=parser.parse_args()
    if os.geteuid()!=0:
        raise SystemExit("use existing authorized VPS sudo access")
    if local.CONFIG.resolve()!=local.CONFIG or local.CONFIG.stat().st_uid!=0 or local.CONFIG.stat().st_mode & 0o022:
        raise SystemExit("unsafe production configuration directory")
    if local.RECORD.exists() or local.RECORD.is_symlink() or (local.CONFIG/"live.env").exists() or (local.CONFIG/"live.env").is_symlink():
        raise SystemExit("existing deployment configuration must not be overwritten")
    from src.prototype.supervisor_dec10_live_calendar import _read_state
    state=_read_state()
    if state["recruitment_open"] or state["collection_open"]:
        raise SystemExit("production windows must remain closed during preparation")
    for unit in UNITS:
        name="ijcai-supervisor-live-"+unit
        status=dict(line.split("=",1) for line in subprocess.check_output(
            ["systemctl","show",name,"-p","LoadState","-p","ActiveState"],text=True).splitlines() if "=" in line)
        if status != {"LoadState":"loaded","ActiveState":"inactive"}:
            raise SystemExit("all GENERAL LIVE units must be loaded and inactive")
    commit=subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip()
    if subprocess.check_output(["git","status","--porcelain"],cwd=ROOT,text=True).strip():
        raise SystemExit("exact clean tested checkout required")
    pending=args.pending
    local.protected_bytes(pending/"mail-routes.PENDING.json")
    local.protected_bytes(pending/"mail-audit.key")
    print("Use only existing originals reviewed against the institutional mailbox and approved protocol.")
    paths={
        "institutional_decision":args.decision or Path(ask("Original institutional decision file (existing)")),
        "supervisor_verification":args.supervisor_verification or Path(ask("Existing supervisor correspondence requesting the same production journey (not a new document)")),
        "ethics_approval":args.ethics_approval or Path(ask("Original ethics approval evidence (existing)")),
        "mailbox_authorization":args.mailbox_authorization or Path(ask("Existing IT/owner mailbox scope evidence")),
    }
    if args.manual_only:
        if args.calendar_evidence is None:
            parser.error("--manual-only requires the existing decision covering the research schedule")
        paths["calendar_authorization"]=args.calendar_evidence
    elif args.calendar_evidence is not None:
        parser.error("--calendar-evidence requires --manual-only")
    evidence={key:original(path) for key,path in paths.items()}
    overrides={}
    for item in args.document:
        k,sep,v=item.partition("=")
        if not sep or k not in local.DOCUMENTS or k in overrides:
            raise ValueError("invalid document path override")
        overrides[k]=Path(v)
    docs={}
    for key in sorted(local.DOCUMENTS):
        default=pending/"candidate-documents"/(key+".pdf")
        path=overrides.get(key)
        if path is None:
            path=default if default.is_file() else Path(ask("Approved original PDF for "+key))
        raw=original(path)
        if not raw.startswith(b"%PDF-"):
            raise ValueError("approved original PDF required")
        docs[key]=raw
    programs=args.program or [p.strip() for p in ask("Existing approved programme list separated by |").split("|")]
    grace=args.grace_hours if args.grace_hours is not None else int(ask("Existing approved missed-session grace in hours"))
    actors=args.mail_actor or [a.strip() for a in ask("Existing authorized mailbox operator addresses separated by |").split("|")]
    if not programs or any(not p or "|" in p for p in programs) or not 0<=grace<=72:
        raise ValueError("invalid programme list or grace hours")
    if any(a not in local.ADMIN_EMAILS for a in actors):
        raise ValueError("mailbox operator is not an existing approved application administrator")
    print("Confirm ONLY if you are authorized to verify these originals, the exact executable content,")
    print("student-only research plus one non-research supervisor verification using the same workflow,")
    print("total lifetime cap 250, programme list, reminder grace,")
    print("Calendar:", "MANUAL-ONLY (verify authority for no automatic end date)" if args.manual_only else "original scheduled deadlines plus manual early closure")
    if args.manual_only:
        print("Verify that participant notices, consent, ethics scope and contact retention permit the revised schedule.")
    print("mailbox-owner permission and scoped Graph application, and removal of direct contacts at collection end.")
    print("This records your local verification of existing approvals. It does not create institutional approval.")
    if input("Type VERIFIED EXISTING APPROVALS to prepare configuration: ").strip()!="VERIFIED EXISTING APPROVALS":
        raise SystemExit("no configuration written")
    gid=pwd.getpwnam("ijcai-supervisor-live").pw_gid
    dest=Path(tempfile.mkdtemp(prefix="reviewed-inputs-",dir=local.CONFIG))
    os.chown(dest,0,gid); dest.chmod(0o750)
    record_written=False
    try:
        doc_bindings={}; evidence_bindings={}
        for key,raw in docs.items():
            path=dest/(key+".pdf")
            private_write(path,raw,gid); doc_bindings[key]=bound(path)
        for key,raw in evidence.items():
            path=dest/(key+".original")
            private_write(path,raw,gid); evidence_bindings[key]=bound(path)
        mail=pending/"mail-routes.PENDING.json"
        config=local._json(local.protected_bytes(mail))
        # Bind the exact existing approved route; do not generate or replace credentials.
        item=config["routes"][config["default"]]
        local.protected_bytes(item["client_secret_file"])
        env={
            local.ENV:str(local.RECORD),"SUPERVISOR_VPS_MODE":"live",
            "SUPERVISOR_VPS_ROOT":str(local.STATE),"SUPERVISOR_VPS_HOST":local.HOST,
            "SUPERVISOR_RECRUITMENT_HOST":local.HOST,"SUPERVISOR_VPS_COMMIT":commit,
            "SUPERVISOR_GENERAL_LIVE_PI_EXCEPTION":"1","SUPERVISOR_PROGRAMS":"|".join(programs),
            "SUPERVISOR_LIVE_GRACE_HOURS":str(grace),"SUPERVISOR_MAIL_TRANSPORT":"provider_router",
            "SUPERVISOR_MAIL_CONFIG":str(mail),
            "SUPERVISOR_MAIL_AUDIT_DB":str(local.STATE/"mail_audit.sqlite3"),
            "SUPERVISOR_MAIL_AUDIT_KEY_FILE":str(pending/"mail-audit.key"),
            "SUPERVISOR_INTAKE_RATE_SECRET":secrets.token_hex(32),
        }
        record={
            "schema":local.SCHEMA,"commit":commit,
            "existing_approvals_verified_by_operator":True,
            "supervisor_verification":True,
            "calendar_mode":"manual-only" if args.manual_only else "scheduled",
            "source_sha256":source_hashes(ROOT),"evidence":evidence_bindings,
            "documents":doc_bindings,"programs":programs,"grace_hours":grace,
            "mail_config":bound(mail),"mail_actors":actors,
            "scope":{"enrollment_limit":250,"external":False,"acceptance_only":False},
            "retention":"remove-direct-contacts-at-collection-end",
        }
        private_write(local.RECORD,(json.dumps(record,indent=2,sort_keys=True)+"\n").encode(),gid)
        record_written=True
        local.load(ROOT,commit,env=env)
        output=dest/"live.env.REVIEWED"
        private_write(output,env_bytes(env),gid,0o600)
        print("PASS: reviewed existing-approval configuration validated locally")
        print("COMMIT:",commit)
        print("REVIEWED_ENV:",output)
        print("GENERAL LIVE CLOSED. No public activation or provider request.")
    except BaseException:
        if record_written:
            local.RECORD.unlink(missing_ok=True)
        # Preserve evidence copies only in private root-owned directory for operator review.
        raise


if __name__=="__main__":
    main()
