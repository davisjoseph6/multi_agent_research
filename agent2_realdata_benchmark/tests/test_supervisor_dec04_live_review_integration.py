"""Real repository PDF registry integration with ephemeral test-only signatures."""
from datetime import datetime, timezone
from hashlib import sha256
import json, subprocess
from pathlib import Path
import pytest
from src.prototype import supervisor_live_content_review as review
from src.prototype.supervisor_release_documents import new_draft, activate, REQUIRED, DocumentReleaseError

COMMIT='a'*40

def write_json(path,value):
    path.write_text(json.dumps(value,sort_keys=True));path.chmod(0o600)

def sign(key,manifest,sig):
    subprocess.run(['openssl','dgst','-sha256','-sign',str(key),'-out',str(sig),str(manifest)],check=True,capture_output=True)
    sig.chmod(0o600)

def test_signed_real_pdf_registry_and_pi_binding(tmp_path):
    src=tmp_path/'source';src.mkdir()
    for name in review.FILES:
        f=src/name;f.parent.mkdir(parents=True,exist_ok=True);f.write_text('fictional source fixture')
    registry=tmp_path/'registry';registry.mkdir(mode=0o700)
    inputs=tmp_path/'inputs';inputs.mkdir(mode=0o700)
    for name in REQUIRED:
        f=inputs/(name+'.pdf');f.write_bytes(b'%PDF-1.7\nSynthetic fixture only\n%%EOF\n');f.chmod(0o600)
    key=tmp_path/'test-only.key';pub=tmp_path/'test-only.pub'
    subprocess.run(['openssl','genpkey','-algorithm','RSA','-pkeyopt','rsa_keygen_bits:2048','-out',str(key)],check=True,capture_output=True)
    subprocess.run(['openssl','pkey','-in',str(key),'-pubout','-out',str(pub)],check=True,capture_output=True)
    def approved_bundle():
        version=new_draft(registry,release_commit=COMMIT,source_dir=inputs)
        manifest=version/'manifest.json';data=json.loads(manifest.read_text())
        data.update(decision='approved',reviewer='Synthetic fixture signer ONLY',reviewed_at=datetime.now(timezone.utc).isoformat())
        for entry in data['documents'].values():entry['status']='approved'
        write_json(manifest,data);sign(key,manifest,version/'manifest.sig')
        return version
    version=approved_bundle();index=tmp_path/'PI.json';sig=tmp_path/'PI.sig'
    data=review.pending_inventory(src,COMMIT);assert data['decision']=='pending'
    data.update(decision='approved',reviewer='Synthetic fixture PI ONLY',approved_at=datetime.now(timezone.utc).isoformat(),document_bundle_id=version.name,document_manifest_sha256=sha256((version/'manifest.json').read_bytes()).hexdigest())
    write_json(index,data);sign(key,index,sig)
    def verify(candidate=None):
        return review.verify_live_content_approval(src,index,sig,pub,COMMIT,registry_root=registry,document_version=candidate)
    with pytest.raises(DocumentReleaseError,match='no institutionally activated'):verify()
    assert verify(version)['content_approved']
    assert not (registry/'current').exists()
    # The callback represents the content part of the production gate, not
    # actual independent approval; the registry fixture is wholly synthetic.
    activate(registry_root=registry,version=version,release_commit=COMMIT,public_key=pub,institutional_release_check=lambda c: c==COMMIT and verify(version)['content_approved'])
    assert verify()['document_bundle_id']==version.name
    another=approved_bundle()
    with pytest.raises(ValueError,match='differs'):verify(another)
    p=version/'files'/'participant_information_school_en.pdf';p.write_bytes(b'%PDF-1.7\nModified fixture\n%%EOF\n')
    with pytest.raises(DocumentReleaseError,match='bytes changed'):verify()


def test_real_source_inventory_has_no_legacy_annex_placeholders():
    root=Path(__file__).resolve().parents[1]
    result=review.pending_inventory(root,COMMIT)
    assert result['decision']=='pending' and result['document_bundle_id'] is None
    assert len(result['files_sha256'])==len(review.FILES)
    assert not any(name.startswith('content/consent/') for name in result['files_sha256'])
    assert 'data/supervisor_20261111/quiz_bank_192.csv' in result['files_sha256']
