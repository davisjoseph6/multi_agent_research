"""Research-only classification for the explicitly configured GENERAL LIVE scope.
No email address is stored in this metadata. No participant-facing behavior is changed.
"""
import csv
import functools
import inspect
import io
import json
import sqlite3
import zipfile

TABLE="general_live_research_classification"
FIELDS=("research_cohort","include_in_primary_analysis")


def is_nonresearch(scope, contact_email):
    from .supervisor_live_scope import GeneralLiveScope, SUPERVISOR
    return (type(scope) is GeneralLiveScope and isinstance(contact_email, str)
            and contact_email.casefold() == SUPERVISOR)


def record(db, learner_id, contact_email, scope, schema="main"):
    from .supervisor_live_scope import GeneralLiveScope
    if type(scope) is not GeneralLiveScope:
        return
    if schema not in ("main", "study", "research"):
        raise ValueError("Unrecognized research database schema")
    if not db.in_transaction:
        raise ValueError("Research classification must be inside native registration transaction")
    # This is the same native participant, not a second registration or allocation.
    if scope.category(contact_email)!="school":
        raise ValueError("Research classification requires school scope")
    institutional=int(is_nonresearch(scope, contact_email))
    db.execute(f"CREATE TABLE IF NOT EXISTS {schema}.{TABLE} ("
               "learner_id TEXT PRIMARY KEY REFERENCES participants(learner_id) ON DELETE CASCADE, "
               "institutional_exception INTEGER NOT NULL CHECK(institutional_exception IN (0,1)))")
    # Keep deletion semantics even on connections without foreign_keys enabled.
    db.execute(f"CREATE TRIGGER IF NOT EXISTS {schema}.general_live_classification_erase "
               "AFTER DELETE ON participants BEGIN "
               f"DELETE FROM {TABLE} WHERE learner_id=OLD.learner_id; END")
    db.execute(f"INSERT INTO {schema}.{TABLE}(learner_id,institutional_exception) VALUES (?,?)",
               (learner_id,institutional))


def classification(db, learner_id):
    found=[]
    for _,schema,_ in db.execute("PRAGMA database_list"):
        if schema not in ("main","study","research"):
            continue
        if db.execute(f"SELECT 1 FROM {schema}.sqlite_master WHERE type='table' AND name=?",(TABLE,)).fetchone():
            found.append(schema)
    if not found: return None  # legacy/staging: native output remains exactly unchanged
    if len(found)!=1: raise ValueError("Ambiguous research classification database")
    row=db.execute(f"SELECT institutional_exception FROM {found[0]}.{TABLE} WHERE learner_id=?",(learner_id,)).fetchone()
    if row is None or row[0] not in (0,1):
        raise ValueError("Missing or invalid GENERAL LIVE research classification")
    exceptional=bool(row[0])
    return {"research_cohort":"institutional_exception" if exceptional else "student",
            "include_in_primary_analysis":not exceptional}


def _json_labels(obj, learner_id, labels):
    count=0
    if isinstance(obj,dict):
        if obj.get("learner_id")==learner_id or obj.get("participant_id")==learner_id:
            if any(k in obj for k in FIELDS): raise ValueError("Classification fields already exist")
            obj.update(labels); count+=1
        for key,value in list(obj.items()):
            if key not in FIELDS: count+=_json_labels(value,learner_id,labels)
    elif isinstance(obj,list):
        for value in obj: count+=_json_labels(value,learner_id,labels)
    return count


def add_archive_labels(raw, learner_id, labels):
    # Work on the existing native per-participant archive. The native cohort
    # builder must use this same function so its normal byte limit still applies.
    # Do not silently rewrite archives containing a file checksum manifest.
    if not isinstance(raw,bytes) or not zipfile.is_zipfile(io.BytesIO(raw)):
        raise ValueError("Unexpected native participant archive return type")
    target=io.BytesIO(); json_count=csv_count=0
    with zipfile.ZipFile(io.BytesIO(raw)) as src:
        infos=src.infolist()
        if len(infos)>500 or sum(i.file_size for i in infos)>128*1024*1024:
            raise ValueError("Unexpected native participant archive size")
        if len({i.filename for i in infos})!=len(infos):
            raise ValueError("Duplicate native archive entry")
        names={i.filename for i in infos if not i.is_dir()}
        with zipfile.ZipFile(target,"w") as dst:
            dst.comment=src.comment
            for info in infos:
                content=src.read(info)
                name=info.filename.lower()
                if name.endswith((".sha256","sha256sums",".sig",".sha512",".md5")):
                    raise ValueError("Native signed/checksummed archive needs direct exporter integration")
                if name.endswith(".json"):
                    obj=json.loads(content.decode("utf-8-sig"))
                    # Reject apparent file-level checksum manifests instead of invalidating them.
                    def checksum_manifest(value):
                        if isinstance(value,dict):
                            if any(str(k) in names and isinstance(v,str) and len(v) in (32,40,64,128)
                                   for k,v in value.items()): return True
                            if isinstance(value.get("path"),str) and value["path"] in names and any(k in value for k in ("sha256","checksum","digest")): return True
                            return any(checksum_manifest(v) for v in value.values())
                        if isinstance(value,list): return any(checksum_manifest(v) for v in value)
                        return False
                    if checksum_manifest(obj): raise ValueError("Native archive checksum manifest requires review")
                    n=_json_labels(obj,learner_id,labels)
                    if n:
                        json_count+=n
                        content=(json.dumps(obj,ensure_ascii=False,indent=2)+"\n").encode("utf-8")
                elif name.endswith(".csv"):
                    text=content.decode("utf-8-sig")
                    reader=csv.reader(io.StringIO(text,newline=""))
                    header=next(reader,None)
                    if header and "learner_id" in header:
                        if any(k in header for k in FIELDS): raise ValueError("Duplicate classification columns")
                        i=header.index("learner_id"); output=io.StringIO(newline="")
                        writer=csv.writer(output,lineterminator="\n")
                        rows=list(reader)
                        for row in rows:
                            if len(row)!=len(header) or row[i]!=str(learner_id):
                                raise ValueError("Unexpected participant row in native export")
                        # Native events.csv supplies the actual persisted screen/answer
                        # timestamps. Add the same derived intervals for all participants.
                        event_keys={"event_id","learner_id","session_no","shown_at","answered_at"}
                        derived={}; extra=[]
                        if event_keys.issubset(header):
                            from .supervisor_dec10_research_timing import timing
                            extra=["previous_answer_to_current_screen_ms","inter_answer_ms","inter_screen_ms"]
                            if any(k in header for k in extra):
                                raise ValueError("Duplicate derived timing columns")
                            inputs=[]
                            for row in rows:
                                item=dict(zip(header,row))
                                item["event_id"]=int(item["event_id"])
                                item["session_no"]=int(item["session_no"])
                                inputs.append(item)
                            derived={r["event_id"]:r for r in timing(sorted(inputs,key=lambda r:r["event_id"]))}
                            if len(derived)!=len(rows):
                                raise ValueError("Incomplete derived event timing")
                        writer.writerow(header+list(FIELDS)+extra)
                        for row in rows:
                            values=[]
                            if extra:
                                values=[derived[int(row[header.index("event_id")])][k] for k in extra]
                            writer.writerow(row+[labels[FIELDS[0]],str(labels[FIELDS[1]])]+values); csv_count+=1
                        content=output.getvalue().encode("utf-8")
                dst.writestr(info,content)
    if json_count==0:
        raise ValueError("Native participant JSON lacks recognized pseudonymous identifier; review required")
    return target.getvalue()


def wrap_student_export(native):
    sig=inspect.signature(native)
    if list(sig.parameters)[:2]!=["db","learner_id"]:
        raise ValueError("Unexpected native export signature")
    @functools.wraps(native)
    def wrapped(*args,**kwargs):
        bound=sig.bind(*args,**kwargs)
        result=native(*args,**kwargs)
        labels=classification(bound.arguments["db"],bound.arguments["learner_id"])
        if labels is None: return result
        if not isinstance(result,bytes):
            raise ValueError("Unexpected native export result; direct integration required")
        return add_archive_labels(result,bound.arguments["learner_id"],labels)
    return wrapped
