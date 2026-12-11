"""Request-time production calendar; does not authorize or open LIVE."""
from datetime import datetime, timezone
from flask import request, jsonify
from .supervisor_dec09_calendar import recruitment_open, collection_open

# Read-only and participant rights remain available after collection closure.
READ_OR_RIGHTS=frozenset({"/study/api/exchange", "/study/api/status", "/study/api/consent-copy",
    "/study/api/session-summary", "/study/api/withdraw", "/study/api/programs"})

def attach(app, *, clock=None, manual=False, state_loader=None, calendar_mode="scheduled"):
    if calendar_mode not in ("scheduled", "manual-only") or (calendar_mode=="manual-only" and not manual):
        raise ValueError("invalid verified calendar mode")
    now=clock or (lambda: datetime.now(timezone.utc))
    @app.before_request
    def _production_calendar():
        path=request.path
        if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
            return None
        at=now()
        recruit,collect=(effective_windows(at,state_loader=state_loader,calendar_mode=calendar_mode) if manual else (recruitment_open(at=at),collection_open(at=at)))
        if (path=="/interest/api/apply" or (manual and path in ("/control/api/approve", "/control/api/send-invitations"))) and not recruit:
            return jsonify(error="Recruitment is closed"),409
        if not collect:
            if (path.startswith("/study/api/") and path not in READ_OR_RIGHTS) or path in (
                "/control/api/approve", "/control/api/send-invitations", "/control/api/manual-reminder"):
                return jsonify(error="Study data collection is closed"),409
        return None
    return app


# Runtime operator stop switches. The verified release fixes the calendar mode.
import json, os, stat, fcntl, tempfile
from pathlib import Path
STATE=Path("/etc/ijcai-supervisor-live/study-window.json")

def _read_state(path=STATE, *, owner=0):
    fd=os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "r") as f:
        s=os.fstat(f.fileno())
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=owner or s.st_mode & 0o027 or s.st_size>16384:
            raise ValueError("unsafe operator state")
        d=json.load(f)
    if not isinstance(d,dict) or any(type(d.get(k)) is not bool for k in ("recruitment_open","collection_open")):
        raise ValueError("invalid operator state")
    if d["recruitment_open"] and not d["collection_open"]:
        raise ValueError("inconsistent operator state")
    return d

def effective_windows(at, *, state_loader=None, calendar_mode="scheduled"):
    try:
        d=(state_loader or _read_state)()
        if any(type(d.get(k)) is not bool for k in ("recruitment_open","collection_open")):
            return False,False
        if calendar_mode not in ("scheduled","manual-only") or d.get("calendar_mode","scheduled")!=calendar_mode:
            return False,False
        if d["recruitment_open"] and not d["collection_open"]:
            return False,False
        if calendar_mode=="manual-only":
            return d["recruitment_open"],d["collection_open"]
        collect=d["collection_open"] and collection_open(at=at)
        return collect and d["recruitment_open"] and recruitment_open(at=at),collect
    except (OSError,ValueError,TypeError,AttributeError):
        return False,False

def manual_collection_open(*,at=None,calendar_mode="scheduled"):
    return effective_windows(at,calendar_mode=calendar_mode)[1]

def operator_command(action):
    # The deployment procedure must provision the initial root-owned state only
    # after authorization and readiness checks. This CLI cannot open recruitment.
    if os.geteuid()!=0: raise SystemExit("Use existing authorized sudo access")
    parent=STATE.parent
    if parent.resolve()!=parent or parent.stat().st_uid!=0 or parent.stat().st_mode & 0o022:
        raise SystemExit("Unsafe operator state directory")
    with os.fdopen(os.open(parent/"study-window.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600),"r+") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        d=_read_state()
        if action!="status":
            at=datetime.now(timezone.utc).isoformat()
            if d["recruitment_open"]:
                d["recruitment_open"]=False
                d["recruitment_closed_at"]=at
            if action=="close-collection" and d["collection_open"]:
                d["collection_open"]=False
                d["collection_closed_at"]=at
            previous=STATE.stat()
            fd,name=tempfile.mkstemp(prefix=".study-window-",dir=parent)
            try:
                with os.fdopen(fd,"w") as f:
                    os.fchown(f.fileno(),0,previous.st_gid)
                    os.fchmod(f.fileno(),0o640)
                    json.dump(d,f,sort_keys=True); f.write("\n"); f.flush(); os.fsync(f.fileno())
                os.replace(name,STATE)
                dirfd=os.open(parent,os.O_DIRECTORY)
                try: os.fsync(dirfd)
                finally: os.close(dirfd)
            finally:
                if os.path.exists(name): os.unlink(name)
        r,c=effective_windows(datetime.now(timezone.utc),calendar_mode=d.get("calendar_mode","scheduled"))
        print(json.dumps({"calendar_mode":d.get("calendar_mode","scheduled"),"manual_recruitment_open":d["recruitment_open"],"manual_collection_open":d["collection_open"],"effective_recruitment_open":r,"effective_collection_open":c,"recruitment_closed_at":d.get("recruitment_closed_at"),"collection_closed_at":d.get("collection_closed_at")},indent=2))

if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument("action",choices=["status","close-recruitment","close-collection"])
    operator_command(p.parse_args().action)
