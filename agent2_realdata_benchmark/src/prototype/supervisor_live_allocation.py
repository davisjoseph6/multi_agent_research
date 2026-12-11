"""Concealed LIVE-only allocation. Caller holds the enrollment write transaction."""
from datetime import datetime
import secrets

ARMS = ('A','B','C')
BLOCK_SIZES = (3,6,9)
POLICY = 'balanced-variable-3-6-9-v1'

def allocate(db, ordinal, at, *, limit=250, namespace='live_randomization'):
    if namespace not in ('live_randomization', 'live_verification_randomization'):
        raise ValueError('invalid allocation namespace')
    if not db.in_transaction or type(ordinal) is not int or ordinal < 0:
        raise ValueError('allocation requires enrollment transaction and valid ordinal')
    if limit is not None and (type(limit) is not int or limit<1):
        raise ValueError('invalid authorized enrollment limit')
    if limit is not None and ordinal >= limit:
        raise ValueError(f'maximum lifetime enrollment of {limit} reached')
    stamp = datetime.fromisoformat(at)
    if stamp.utcoffset() is None:
        raise ValueError('timezone required')
    db.execute(f'CREATE TABLE IF NOT EXISTS {namespace}_policy (id INTEGER PRIMARY KEY CHECK(id=1), policy TEXT NOT NULL, first_ordinal INTEGER NOT NULL, first_assignment_at TEXT NOT NULL)')
    db.execute(f'CREATE TABLE IF NOT EXISTS {namespace}_blocks (id INTEGER PRIMARY KEY, size INTEGER NOT NULL CHECK(size IN (3,6,9)))')
    db.execute(f"CREATE TABLE IF NOT EXISTS {namespace}_draws (ordinal INTEGER PRIMARY KEY, block_id INTEGER NOT NULL REFERENCES {namespace}_blocks(id), arm TEXT NOT NULL CHECK(arm IN ('A','B','C')), assigned_at TEXT NOT NULL)")
    policy = db.execute(f'SELECT policy,first_ordinal FROM {namespace}_policy WHERE id=1').fetchone()
    count = db.execute(f'SELECT COUNT(*) FROM {namespace}_draws').fetchone()[0]
    if policy is None:
        if count or db.execute(f'SELECT COUNT(*) FROM {namespace}_blocks').fetchone()[0]:
            raise ValueError('orphaned randomization history')
        db.execute(f'INSERT INTO {namespace}_policy VALUES (1,?,?,?)',(POLICY,ordinal,at))
    elif policy[0] != POLICY or ordinal != policy[1]+count:
        raise ValueError('randomization history inconsistent with enrollment')
    block=db.execute(f'SELECT id,size FROM {namespace}_blocks ORDER BY id DESC LIMIT 1').fetchone()
    used={} if block is None else dict(db.execute(f'SELECT arm,COUNT(*) FROM {namespace}_draws WHERE block_id=? GROUP BY arm',(block[0],)))
    if block is None or sum(used.values())==block[1]:
        block=(1 if block is None else block[0]+1,secrets.choice(BLOCK_SIZES))
        db.execute(f'INSERT INTO {namespace}_blocks VALUES (?,?)',tuple(block)); used={}
    bid,size=block
    if any(used.get(a,0)>size//3 for a in ARMS):raise ValueError('invalid allocation history')
    remaining=[a for a in ARMS for _ in range(size//3-used.get(a,0))]
    arm=secrets.choice(remaining)
    db.execute(f'INSERT INTO {namespace}_draws VALUES (?,?,?,?)',(ordinal,bid,arm,at))
    return arm


def allocate_general_live(db, ordinal, at, *, scope, contact_email):
    """Use the same concealed randomization policy in independent draw streams.

    The one verification journey must not consume any student draw. The
    original lifetime cap remains a cap on all registrations, including it.
    Existing records with shared allocation must not be silently migrated.
    """
    from .supervisor_dec10_research_classification import TABLE, is_nonresearch
    from .supervisor_live_scope import GeneralLiveScope
    if type(scope) is not GeneralLiveScope:
        return allocate(db, ordinal, at, limit=scope.enrollment_limit if scope is not None else 250)
    if not db.in_transaction or ordinal < 0 or ordinal >= scope.enrollment_limit:
        raise ValueError("GENERAL LIVE enrollment limit reached or invalid transaction")

    def count_draws(namespace):
        name = namespace + "_draws"
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone():
            return db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
        return 0

    verification_count = count_draws("live_verification_randomization")
    student_count = count_draws("live_randomization")
    if verification_count not in (0,1) or student_count + verification_count != ordinal:
        raise ValueError("GENERAL LIVE allocation history requires separate verified streams")
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (TABLE,)).fetchone():
        exceptional = db.execute(f"SELECT COUNT(*) FROM {TABLE} WHERE institutional_exception=1").fetchone()[0]
        if exceptional > verification_count:
            raise ValueError("existing non-research allocation needs explicit migration")
    if is_nonresearch(scope, contact_email):
        return allocate(db, verification_count, at, limit=1, namespace="live_verification_randomization")
    return allocate(db, student_count, at, limit=scope.enrollment_limit)
