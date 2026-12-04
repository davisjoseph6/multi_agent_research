"""Cryptographic unit tests, entirely disposable synthetic fixtures."""
import json, tempfile, subprocess, unittest
from pathlib import Path
from datetime import datetime, timezone
from types import SimpleNamespace
try:
    from src.prototype import supervisor_live_content_review as m
except ModuleNotFoundError:
    import supervisor_live_content_review as m

COMMIT='a'*40
class CoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory(); cls.base=Path(cls.tmp.name)
        cls.key=cls.base/'TEST-ONLY.key'; cls.pub=cls.base/'TEST-ONLY.pub'
        subprocess.run(['openssl','genpkey','-algorithm','RSA','-pkeyopt','rsa_keygen_bits:2048','-out',str(cls.key)],check=True,capture_output=True)
        subprocess.run(['openssl','pkey','-in',str(cls.key),'-pubout','-out',str(cls.pub)],check=True,capture_output=True)
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=self.base);self.d=Path(self.temp.name);self.root=self.d/'src';self.root.mkdir()
        for name in m.FILES:
            p=self.root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text('fictional fixture '+name)
        self.index=self.d/'manifest.json';self.sig=self.d/'manifest.sig'
        self.data=dict(schema=m.SCHEMA,decision='approved',candidate_commit=COMMIT,role='principal_investigator',reviewer='TEST ONLY',approved_at=datetime.now(timezone.utc).isoformat(),content_version='test',consent_versions=['test-school','test-external'],files_sha256=m.source_hashes(self.root),document_bundle_id='test-bundle-0001',document_manifest_sha256='e'*64)
    def tearDown(self):self.temp.cleanup()
    def sign(self):
        self.index.write_text(json.dumps(self.data))
        subprocess.run(['openssl','dgst','-sha256','-sign',str(self.key),'-out',str(self.sig),str(self.index)],check=True,capture_output=True)
    def validate(self):
        return m.validate_content(m.read_signed(self.index,self.sig,self.pub),self.root,COMMIT,content_version='test',consent_versions=['test-school','test-external'])
    def test_exact_signed_content(self):
        self.sign();self.assertEqual(self.validate(),self.data);self.assertEqual(len(self.data['files_sha256']),len(m.FILES))
    def test_legacy_html_not_production_resource(self):
        p=self.root/'content/consent/info_sheet_en_v1.0.html';p.parent.mkdir(parents=True);p.write_text('[email]')
        self.sign();self.validate()
        self.assertNotIn(str(p.relative_to(self.root)),m.FILES)
    def test_signature_tampering(self):
        self.sign();self.index.write_text('{}')
        with self.assertRaisesRegex(ValueError,'signature'):self.validate()
    def test_pending_and_legacy_schema(self):
        self.data['decision']='pending';self.sign()
        with self.assertRaisesRegex(ValueError,'bind'):self.validate()
        self.data.update(decision='approved',schema='SUPERVISOR_APPROVED_CONTENT_V1');self.sign()
        with self.assertRaisesRegex(ValueError,'bind'):self.validate()
    def test_content_tampering(self):
        self.sign();(self.root/m.FILES[0]).write_text('tampered')
        with self.assertRaisesRegex(ValueError,'differs'):self.validate()
    def test_missing_hash(self):
        del self.data['files_sha256'][m.FILES[0]];self.sign()
        with self.assertRaisesRegex(ValueError,'incomplete'):self.validate()
    def test_required_bundle_binding(self):
        self.data['document_manifest_sha256']=None;self.sign()
        with self.assertRaisesRegex(ValueError,'bundle binding'):self.validate()
    def test_wrong_bundle_and_commit(self):
        self.sign();data=self.validate()
        obj=SimpleNamespace(release_commit=COMMIT,bundle_id=data['document_bundle_id'],manifest_sha256='e'*64)
        self.assertIs(m.require_bundle_binding(data,obj,COMMIT),obj)
        for key,bad in [('release_commit','b'*40),('bundle_id','other-bundle'),('manifest_sha256','f'*64)]:
            orig=getattr(obj,key);setattr(obj,key,bad)
            with self.assertRaisesRegex(ValueError,'differs'):m.require_bundle_binding(data,obj,COMMIT)
            setattr(obj,key,orig)
    def test_wrong_commit(self):
        self.data['candidate_commit']='b'*40;self.sign()
        with self.assertRaisesRegex(ValueError,'bind'):self.validate()
    def test_missing_source(self):
        self.sign();(self.root/m.FILES[0]).unlink()
        with self.assertRaisesRegex(ValueError,'missing'):self.validate()
if __name__=='__main__':unittest.main(verbosity=2)
