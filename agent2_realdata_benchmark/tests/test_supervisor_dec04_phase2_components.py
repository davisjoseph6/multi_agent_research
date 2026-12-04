import json, tempfile, sqlite3, unittest, os
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from src.prototype.supervisor_live_notifications import *
from src.prototype.graph_delivery_helpers import TokenCache,send_with_throttle,retry_delay
T=datetime(2026,12,4,0,tzinfo=timezone.utc)
HOST='study.selfhealing-edu.fr'
TOKEN='A'*54;LINK=f'https://{HOST}/study/#invite={TOKEN}';DIGEST=validate_link(LINK,HOST)
class FakeLedger:
    def __init__(self,root):self.file=root/'ledger.db';self.email='fictional@example.test';self.path=root/'candidate-invite-000001.txt';self.path.write_text(LINK+'\n');self.path.chmod(0o600)
    def candidates(self):return [dict(email=self.email,candidate_id=1,approved_for_invitation=1,invitation_status='accepted')]
class Store:
    live_block_randomization=True
    def __init__(self,root):
        self.path=root/'study.db';self.pii=root/'contacts.db'
        with self._tx() as db:
            db.executescript('''CREATE TABLE participants(learner_id TEXT PRIMARY KEY,status TEXT);
            CREATE TABLE learner_state(learner_id TEXT PRIMARY KEY,step TEXT,session_no INT);
            CREATE TABLE events(learner_id TEXT,phase TEXT,action_type TEXT);
            CREATE TABLE surveys(learner_id TEXT,session_no INT);
            CREATE TABLE sessions(learner_id TEXT,session_no INT,scheduled_for TEXT,ended_at TEXT,status TEXT);
            CREATE TABLE collection_status(one INT,closed_at TEXT);
            CREATE TABLE pii.contacts(learner_id TEXT,email TEXT,token_hash TEXT);
            CREATE TABLE pii.invitations(learner_id TEXT,email TEXT,token_hash TEXT,state TEXT);
            INSERT INTO collection_status VALUES(1,NULL);
            INSERT INTO participants VALUES('P1','active');
            INSERT INTO learner_state VALUES('P1','WAITING_NEXT_SESSION',1);
            INSERT INTO surveys VALUES('P1',1);''')
            db.execute('INSERT INTO pii.contacts VALUES(?,?,?)',('P1','fictional@example.test',DIGEST))
            db.execute('INSERT INTO pii.invitations VALUES(?,?,?,?)',('P1','fictional@example.test',DIGEST,'registered'))
            db.execute('INSERT INTO sessions VALUES(?,?,?,?,?)',('P1',1,T.isoformat(),T.isoformat(),'completed'))
            db.execute('INSERT INTO sessions VALUES(?,?,?,?,?)',('P1',2,(T+timedelta(days=3)).isoformat(),None,'scheduled'))
            db.executemany('INSERT INTO events VALUES(?,?,?)',[('P1','PRETEST','QUESTION')]*16+[('P1','QUIZ','QUESTION')]*20+[('P1','QUIZ','DROP_2')]*4)
    @contextmanager
    def _tx(self):
        db=sqlite3.connect(self.path,isolation_level=None);db.row_factory=sqlite3.Row;db.execute('ATTACH DATABASE ? AS pii',(str(self.pii),));db.execute('BEGIN IMMEDIATE')
        try:yield db;db.commit()
        except BaseException:db.rollback();raise
        finally:db.close()
class Tests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.store=Store(self.root);self.ledger=FakeLedger(self.root);self.sent=[]
    def tearDown(self):self.tmp.cleanup()
    def run_worker(self,send=None,at=T):return reconcile_completion(self.store,self.ledger,host=HOST,at=at,send=send or (lambda **kw:self.sent.append(kw)))
    def test_completion_and_restart(self):
        self.assertEqual(self.run_worker()['accepted'],1);self.assertEqual(self.run_worker()['accepted'],0);self.assertEqual(len(self.sent),1)
        m=self.sent[0];self.assertTrue(m['subject'].startswith(PREFIX));self.assertIn('41.1%',m['body']);self.assertIn('Progression : 41.1 %',m['body']);self.assertEqual(m['body'].count(LINK),2);self.assertNotIn(TOKEN,m['delivery_key'])
        with self.store._tx() as db:self.assertEqual(receipt_state(db,'P1',1),'accepted')
    def test_concurrent_worker_reservation(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes=list(pool.map(lambda _:self.run_worker(),range(8)))
        self.assertEqual(sum(r['accepted'] for r in outcomes),1)
        self.assertEqual(len(self.sent),1)
    def test_uncertain_never_retry(self):
        def fail(**kw):self.sent.append(kw);raise TimeoutError()
        self.assertEqual(self.run_worker(fail)['uncertain'],1);self.run_worker();self.assertEqual(len(self.sent),1)
    def test_wrong_token_and_permissions(self):
        self.ledger.path.chmod(0o644);self.assertEqual(self.run_worker()['unavailable'],1)
        self.ledger.path.chmod(0o600);self.ledger.path.write_text(LINK.replace(TOKEN,'B'*54)+'\n');self.assertEqual(self.run_worker()['unavailable'],1);self.assertFalse(self.sent)
    def test_erasure_and_revocation(self):
        self.run_worker()
        with self.store._tx() as db:
            db.execute("UPDATE pii.contacts SET token_hash='revoked' WHERE learner_id='P1'");self.assertEqual(receipt_state(db,'P1',1),'pending')
        self.run_worker();self.assertEqual(len(self.sent),1)
        with self.store._tx() as db:db.execute("DELETE FROM pii.contacts WHERE learner_id='P1'")
        self.run_worker();self.assertEqual(len(self.sent),1)
    def test_no_stale_schedule_or_closed(self):
        self.run_worker(at=T+timedelta(days=3));self.assertFalse(self.sent)
        with self.store._tx() as db:db.execute("UPDATE collection_status SET closed_at=?",(T.isoformat(),))
        self.run_worker();self.assertFalse(self.sent)
    def test_final(self):
        with self.store._tx() as db:
            db.execute("UPDATE participants SET status='completed'");db.execute("UPDATE learner_state SET session_no=3,step='DONE'")
            db.executemany('INSERT INTO events VALUES(?,?,?)',[('P1','QUIZ','QUESTION')]*35+[('P1','POSTTEST','QUESTION')]*16)
            db.executemany('INSERT INTO surveys VALUES(?,?)',[('P1',2),('P1',3)])
            db.execute('INSERT INTO sessions VALUES(?,?,?,?,?)',('P1',3,T.isoformat(),T.isoformat(),'completed'))
        self.assertEqual(self.run_worker()['accepted'],1);self.assertIn('Completion: 100%',self.sent[0]['body'])
    def test_invite_and_reminder(self):
        s,b=notice('invitation',session=1,percent=0,link=LINK,host=HOST);self.assertIn('Thank you for your interest',b);self.assertNotIn('Thank you for enrolling',b)
        s,b=registered_message(self.store,self.ledger,ref='P1',email=self.ledger.email,host=HOST,kind='visit',session=2,scheduled=T+timedelta(days=3));self.assertIn('41.1%',b)
        with self.assertRaises(ValueError):registered_message(self.store,self.ledger,ref='P1',email=self.ledger.email,host=HOST,kind='idle',session=1)
    def test_cache(self):
        c=TokenCache();calls=[];t=[10];f=lambda:(calls.append(1) or (200,json.dumps(dict(access_token='fake',expires_in=3600)).encode()))
        for _ in range(5):self.assertEqual(c.get(f,clock=lambda:t[0]),'fake')
        self.assertEqual(len(calls),1);t[0]+=3541;c.get(f,clock=lambda:t[0]);self.assertEqual(len(calls),2)
    def test_429_bounded(self):
        attempts=[];wait=[]
        def call():
            attempts.append(1)
            if len(attempts)<3:raise HTTPError('https://example.test',429,'throttled',{'Retry-After':'4'},None)
            return 202,b''
        send_with_throttle(call,wait=wait.append);self.assertEqual(wait,[4,4]);self.assertEqual(len(attempts),3)
        with self.assertRaises(ValueError):send_with_throttle(lambda:(429,b''),wait=lambda _:None)
        with self.assertRaises(ValueError):retry_delay('120',0)
    def test_unknown_not_retried(self):
        for exc in (TimeoutError(),URLError('network'),HTTPError('https://example.test',403,'forbidden',{},None),HTTPError('https://example.test',500,'unknown',{},None)):
            attempts=[]
            def call():attempts.append(1);raise exc
            with self.assertRaises(type(exc)):send_with_throttle(call,wait=lambda _:self.fail('unsafe retry'))
            self.assertEqual(len(attempts),1)
if __name__=='__main__':unittest.main(verbosity=2)
