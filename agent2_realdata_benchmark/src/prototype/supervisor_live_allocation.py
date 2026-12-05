"""Concealed LIVE-only allocation. Caller holds the enrollment write transaction."""
from datetime import datetime
import secrets

ARMS = ('A','B','C')
BLOCK_SIZES = (3,6,9)
POLICY = 'balanced-variable-3-6-9-v1'

def allocate(db, ordinal, at, *, limit=250):
    if not db.in_transaction or type(ordinal) is not int or ordinal < 0:
        raise ValueError('allocation requires enrollment transaction and valid ordinal')
    if limit is not None and (type(limit) is not int or limit<1):
        raise ValueError('invalid authorized enrollment limit')
    if limit is not None and ordinal >= limit:
        raise ValueError(f'maximum lifetime enrollment of {limit} reached')
    stamp = datetime.fromisoformat(at)
    if stamp.utcoffset() is None:
        raise ValueError('timezone required')
    db.execute('CREATE TABLE IF NOT EXISTS live_randomization_policy (id INTEGER PRIMARY KEY CHECK(id=1), policy TEXT NOT NULL, first_ordinal INTEGER NOT NULL, first_assignment_at TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS live_randomization_blocks (id INTEGER PRIMARY KEY, size INTEGER NOT NULL CHECK(size IN (3,6,9)))')
    db.execute("CREATE TABLE IF NOT EXISTS live_randomization_draws (ordinal INTEGER PRIMARY KEY, block_id INTEGER NOT NULL REFERENCES live_randomization_blocks(id), arm TEXT NOT NULL CHECK(arm IN ('A','B','C')), assigned_at TEXT NOT NULL)")
    policy = db.execute('SELECT policy,first_ordinal FROM live_randomization_policy WHERE id=1').fetchone()
    count = db.execute('SELECT COUNT(*) FROM live_randomization_draws').fetchone()[0]
    if policy is None:
        if count or db.execute('SELECT COUNT(*) FROM live_randomization_blocks').fetchone()[0]:
            raise ValueError('orphaned randomization history')
        db.execute('INSERT INTO live_randomization_policy VALUES (1,?,?,?)',(POLICY,ordinal,at))
    elif policy[0] != POLICY or ordinal != policy[1]+count:
        raise ValueError('randomization history inconsistent with enrollment')
    block=db.execute('SELECT id,size FROM live_randomization_blocks ORDER BY id DESC LIMIT 1').fetchone()
    used={} if block is None else dict(db.execute('SELECT arm,COUNT(*) FROM live_randomization_draws WHERE block_id=? GROUP BY arm',(block[0],)))
    if block is None or sum(used.values())==block[1]:
        block=(1 if block is None else block[0]+1,secrets.choice(BLOCK_SIZES))
        db.execute('INSERT INTO live_randomization_blocks VALUES (?,?)',tuple(block)); used={}
    bid,size=block
    if any(used.get(a,0)>size//3 for a in ARMS):raise ValueError('invalid allocation history')
    remaining=[a for a in ARMS for _ in range(size//3-used.get(a,0))]
    arm=secrets.choice(remaining)
    db.execute('INSERT INTO live_randomization_draws VALUES (?,?,?,?)',(ordinal,bid,arm,at))
    return arm
