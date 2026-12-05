"""Synthetic cryptographic tests. No institutional key, mail or real study state."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import json
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from src.prototype import supervisor_acceptance_authorization as a
from src.prototype import supervisor_live_scope as sc
from src.prototype import supervisor_acceptance_safety as safety

COMMIT='a'*40

class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.base=Path(cls.tmp.name)
        cls.key=cls.base/'fixture.key';cls.pub=cls.base/'fixture.pub'
        subprocess.run(['openssl','genpkey','-algorithm','RSA','-pkeyopt','rsa_keygen_bits:2048','-out',str(cls.key)],check=True,capture_output=True)
        subprocess.run(['openssl','pkey','-in',str(cls.key),'-pubout','-out',str(cls.pub)],check=True,capture_output=True)
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=self.base);self.addCleanup(self.temp.cleanup)
        self.d=Path(self.temp.name).resolve();self.root=self.d/'acceptance';self.root.mkdir();self.config=self.d/'config';self.config.mkdir()
        for mod,name,value in [(sc,'ACCEPTANCE_ROOT',self.root),(safety,'CONFIG_ROOT',self.config)]:
            patcher=patch.object(mod,name,value);patcher.start();self.addCleanup(patcher.stop)
        # Disposable fixture uses the real cryptographic path but substitutes
        # the root-owned config reader so tests can run under unprivileged CI.
        patcher=patch.object(a,'protected_file',side_effect=lambda p:Path(p).read_bytes());patcher.start();self.addCleanup(patcher.stop)
        self.env={'SUPERVISOR_VPS_MODE':'live','SUPERVISOR_VPS_HOST':safety.HOST,'SUPERVISOR_RECRUITMENT_HOST':safety.HOST,'SUPERVISOR_PROGRAMS':'Fictional test','SUPERVISOR_DOC_BUNDLE_ROOT':str(self.root/'document_registry'),'SUPERVISOR_MAIL_AUDIT_DB':str(self.root/'mail_audit.sqlite3')}
        for k in ('SUPERVISOR_RELEASE_EVIDENCE','SUPERVISOR_INSTITUTION_SIGNATURE','SUPERVISOR_INSTITUTION_PUBLIC_KEY','SUPERVISOR_CONTENT_APPROVAL','SUPERVISOR_CONTENT_SIGNATURE','SUPERVISOR_MAIL_CONFIG','SUPERVISOR_MAIL_APPROVAL','SUPERVISOR_MAIL_APPROVAL_SIGNATURE','SUPERVISOR_MAIL_AUDIT_KEY_FILE'):
            p=self.config/k;p.write_bytes(b'fictional fixture');self.env[k]=str(p)
        Path(self.env['SUPERVISOR_INSTITUTION_PUBLIC_KEY']).write_bytes(self.pub.read_bytes())
        self.index=Path(self.env['SUPERVISOR_RELEASE_EVIDENCE']);self.sig=Path(self.env['SUPERVISOR_INSTITUTION_SIGNATURE'])
        now=datetime.now(timezone.utc)
        self.data=dict(schema_version=a.SCHEMA,decision='approved',candidate_commit=COMMIT,participant_scope=dict(a.SCOPE),recipient=sc.SUPERVISOR,mailbox=a.MAILBOX,hostname=safety.HOST,state_root=str(self.root),research_enrollment=False,research_dataset_inclusion=False,actual_points_award=False,accelerated_sessions=False,institutional_confirmation_reference='TEST ONLY',reviewer='TEST ONLY',privacy_review_reference='TEST ONLY',mail_authorization_reference='TEST ONLY',programs=['Fictional test'],grace_hours=24,approved_at=(now-timedelta(days=2)).isoformat(),not_before=(now-timedelta(days=1)).isoformat(),expires_at=(now+timedelta(days=40)).isoformat())
        self.data.update({f:sha256(Path(self.env[k]).read_bytes()).hexdigest() for f,k in a.BINDINGS.items()})
    def sign(self,raw=None):
        self.index.write_bytes(json.dumps(self.data).encode() if raw is None else raw)
        subprocess.run(['openssl','dgst','-sha256','-sign',str(self.key),'-out',str(self.sig),str(self.index)],check=True,capture_output=True)
    def verify(self):return a.verify_acceptance_grant(self.root,self.env,COMMIT)
    def reject(self,**changes):
        self.data.update(changes);self.sign()
        with self.assertRaises(ValueError):self.verify()
    def test_exact_and_revocation(self):
        self.sign();data,check=self.verify();self.assertEqual(data,self.data);check()
        self.index.write_text('{}')
        with self.assertRaises(ValueError):check()
    def test_signature_tamper(self):
        self.sign();self.index.write_bytes(self.index.read_bytes()+b' ')
        with self.assertRaisesRegex(ValueError,'signature'):self.verify()
    def test_wrong_commit(self):self.reject(candidate_commit='b'*40)
    def test_pending(self):self.reject(decision='pending')
    def test_wrong_scope(self):self.reject(participant_scope={'enrollment_limit':2,'external':True,'acceptance_only':True})
    def test_expired(self):self.reject(expires_at=(datetime.now(timezone.utc)-timedelta(hours=1)).isoformat())
    def test_wrong_identity(self):self.reject(recipient='fictional-other@example.org')
    def test_research_inclusion(self):self.reject(research_dataset_inclusion=True)
    def test_wrong_programs(self):self.reject(programs=['wrong'])
    def test_bound_file_changed(self):
        self.sign();Path(self.env['SUPERVISOR_MAIL_CONFIG']).write_text('different fixture')
        with self.assertRaises(ValueError):self.verify()
    def test_wrong_root(self):
        self.sign()
        with self.assertRaises(ValueError):a.verify_acceptance_grant(self.d,self.env,COMMIT)
    def test_duplicate_key(self):
        self.sign(b'{"decision":"approved","decision":"approved"}')
        with self.assertRaisesRegex(ValueError,'duplicate'):self.verify()
    def test_sender_guard(self):
        class Sender:
            provider='graph_application';email=a.MAILBOX;identifier='fixture';journal=None
            def __init__(self):self.calls=[]
            def send(self,**kw):self.calls.append(kw)
        self.sign();_,guard=self.verify();sender=Sender()
        route=safety.AcceptanceRoute(sender,sc.Scope(1,False,True),guard)
        route.send(to=sc.SUPERVISOR,subject='fictional',body='fictional',delivery_key='test')
        self.index.unlink()
        with self.assertRaises((ValueError,OSError)):route.send(to=sc.SUPERVISOR,subject='fictional',body='fictional')
        self.assertEqual(len(sender.calls),1)
    def test_main_guard_unchanged(self):
        self.assertIsNone(a.acceptance_guard(sc.Scope(),self.d,{},COMMIT))
        self.assertIsNone(a.acceptance_guard(None,self.d,{},COMMIT))

if __name__=='__main__':unittest.main(verbosity=2)
