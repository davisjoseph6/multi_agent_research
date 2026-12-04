"""V2 production content approval: exact executable content + signed PDF bundle.
V1 historical HTML approvals remain unchanged; LIVE requires V2 explicitly.
No code in this module creates institutional keys, signs or approves evidence.
"""
from datetime import datetime
from hashlib import sha256
from hmac import compare_digest
import json
from pathlib import Path
import re
import subprocess

SCHEMA = 'SUPERVISOR_APPROVED_LIVE_CONTENT_V2'
HEX = re.compile(r'[a-f0-9]{64}\Z')
COMMIT = re.compile(r'[a-f0-9]{40}\Z')
BUNDLE_ID = re.compile(r'[A-Za-z0-9_-]{8,72}\Z')
# Explicit production source review, including the actual four CSV banks,
# bilingual resources, consent logic, experimental engine and fatigue UI.
FILES = (
    'src/prototype/supervisor_recovery_content.py',
    'src/prototype/supervisor_fr_resources.py',
    *(f'content/i18n/fr/C{i}.tsv' for i in range(1,9)),
    *(f'data/supervisor_20261111/{name}' for name in (
        'screening_test.csv','pretest.csv','quiz_bank_192.csv','posttest.csv')),
    'src/prototype/supervisor_content.py',
    'src/prototype/supervisor_trace_engine.py',
    'src/prototype/supervisor_i18n.py',
    'src/prototype/supervisor_consent_texts.py',
    'src/prototype/supervisor_live_scope.py',
    'src/prototype/supervisor_operational_intake.py',
    'src/prototype/supervisor_synthetic_store.py',
    'src/prototype/supervisor_vps_web.py',
    'src/prototype/templates/supervisor_vps.html',
    'src/prototype/static/supervisor_vps.js',
    'src/prototype/supervisor_live_notifications.py',
)


def _commit(value):
    if type(value) is not str or not COMMIT.fullmatch(value):
        raise ValueError('full exact source commit required')


def _regular(path):
    p=Path(path)
    if not p.is_absolute() or not p.is_file() or p.is_symlink():
        raise ValueError('existing absolute nonsymlink approval file required')
    return p


def source_hashes(root):
    root=Path(root)
    if not root.is_absolute() or not root.is_dir() or root.is_symlink():
        raise ValueError('trusted absolute source directory required')
    result={}
    for name in FILES:
        f=root/name
        if (not f.is_file() or f.is_symlink() or
                not f.resolve().is_relative_to(root.resolve())):
            raise ValueError('missing or escaped production content file: '+name)
        result[name]=sha256(f.read_bytes()).hexdigest()
    return result


def _versions():
    from .supervisor_recovery_content import CONTENT_VERSION
    from .supervisor_consent_texts import CONSENT_VERSION, NONREWARD_CONSENT_VERSION
    return CONTENT_VERSION, [CONSENT_VERSION,NONREWARD_CONSENT_VERSION]


def pending_inventory(root,commit):
    _commit(commit)
    content,consent=_versions()
    return dict(schema=SCHEMA,decision='pending',candidate_commit=commit,
        content_version=content,consent_versions=consent,
        role='principal_investigator',reviewer=None,approved_at=None,
        files_sha256=source_hashes(root),document_bundle_id=None,
        document_manifest_sha256=None,
        warning='UNSIGNED REVIEW TEMPLATE. Only institution may approve and sign exact reviewed bytes.')


def read_signed(index,signature,public_key):
    """Verify the same bytes subsequently parsed, not a separately reread file."""
    raw=_regular(index).read_bytes()
    sig=_regular(signature); key=_regular(public_key)
    if len(raw)>1_000_000:
        raise ValueError('content approval manifest exceeds size limit')
    check=subprocess.run(['openssl','dgst','-sha256','-verify',str(key),
        '-signature',str(sig)],input=raw,capture_output=True,timeout=15,check=False)
    if check.returncode or b'Verified OK' not in check.stdout:
        raise ValueError('LIVE content approval signature invalid')
    data=json.loads(raw)
    if type(data) is not dict:
        raise ValueError('invalid signed LIVE content manifest')
    return data


def validate_content(data,root,commit,*,content_version,consent_versions):
    _commit(commit)
    if (type(data) is not dict or data.get('schema')!=SCHEMA or
        data.get('decision')!='approved' or data.get('candidate_commit')!=commit or
        data.get('content_version')!=content_version or
        data.get('consent_versions')!=consent_versions or
        data.get('role')!='principal_investigator' or
        type(data.get('reviewer')) is not str or len(data['reviewer'].strip())<3):
        raise ValueError('LIVE content approval does not bind exact release')
    try:
        at=datetime.fromisoformat(data['approved_at'])
        if at.utcoffset() is None: raise ValueError('timezone required')
    except (ValueError,TypeError,KeyError,AttributeError):
        raise ValueError('timezone-aware PI approval date required') from None
    hashes=data.get('files_sha256')
    actual=source_hashes(root)
    if type(hashes) is not dict or set(hashes)!=set(actual):
        raise ValueError('incomplete production content hash inventory')
    for name,digest in actual.items():
        expected=hashes[name]
        if type(expected) is not str or not HEX.fullmatch(expected) or not compare_digest(digest,expected):
            raise ValueError('production content differs from signed approval: '+name)
    bundle=data.get('document_bundle_id'); digest=data.get('document_manifest_sha256')
    if type(bundle) is not str or not BUNDLE_ID.fullmatch(bundle) or type(digest) is not str or not HEX.fullmatch(digest):
        raise ValueError('exact independently signed PDF bundle binding required')
    return data


def require_bundle_binding(data,bundle,commit):
    if (bundle.release_commit!=commit or bundle.bundle_id!=data['document_bundle_id'] or
        not compare_digest(bundle.manifest_sha256,data['document_manifest_sha256'])):
        raise ValueError('PDF bundle differs from PI-approved binding')
    return bundle


def verify_live_content_approval(root,index,signature,public_key,commit,*,registry_root,document_version=None):
    from .supervisor_release_documents import verify,verify_current
    content,consent=_versions()
    data=validate_content(read_signed(index,signature,public_key),root,commit,
                          content_version=content,consent_versions=consent)
    registry=Path(registry_root)
    if (not registry.is_absolute() or not registry.is_dir() or registry.is_symlink() or
        registry.stat().st_mode & 0o077):
        raise ValueError('private approved document registry required')
    if document_version is None:
        bundle=verify_current(registry_root=registry,release_commit=commit,public_key=public_key)
    else:
        # Only the existing offline document activation CLI can request this
        # mode. It still needs a complete, independently signed approved PDF
        # version and the same PI binding before the pointer may switch.
        version=Path(document_version)
        versions=registry/'versions'
        if (not versions.is_dir() or versions.is_symlink() or not version.is_absolute() or
            version.is_symlink() or version.resolve().parent!=versions.resolve()):
            raise ValueError('document version outside trusted registry')
        bundle=verify(version,release_commit=commit,signature=version/'manifest.sig',institutional_public_key=public_key)
    require_bundle_binding(data,bundle,commit)
    return dict(content_approved=True,files_verified=len(FILES),
                document_bundle_id=bundle.bundle_id,document_manifest_sha256=bundle.manifest_sha256,
                institutional_signature_verified=True,real_study_release_authorized_by_this_check=False)
