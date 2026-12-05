"""Distinct institutional authorization for the one-person NON-STUDY acceptance realm.

This never issues approvals. The main LIVE release still requires G01-G14.
The institution must authenticate the key out of band and actually approve the
exact grant, approved content/PDF bundle and mailbox policy before use.
"""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import json
import re
import stat
import subprocess

from . import supervisor_live_scope as sc
from . import supervisor_acceptance_safety as safety

SCHEMA = 'IJCAI2027_SUPERVISOR_ACCEPTANCE_GRANT_V1'
SCOPE = {'enrollment_limit': 1, 'external': False, 'acceptance_only': True}
MAILBOX = 'quiz-adaptatif@aivancity.ai'
HASH = re.compile(r'[0-9a-f]{64}\Z')
COMMIT = re.compile(r'[0-9a-f]{40}\Z')
BINDINGS = {
    'content_approval_sha256': 'SUPERVISOR_CONTENT_APPROVAL',
    'mail_approval_sha256': 'SUPERVISOR_MAIL_APPROVAL',
    'mail_config_sha256': 'SUPERVISOR_MAIL_CONFIG',
}
MAX = 2_000_000


def require(ok, message):
    if not ok:
        raise ValueError(message)


def strict_json(raw):
    def pairs(items):
        data = {}
        for k, v in items:
            require(k not in data, 'duplicate acceptance grant key')
            data[k] = v
        return data
    return json.loads(raw, object_pairs_hook=pairs)


def utc(value):
    require(isinstance(value, str), 'explicit timezone-aware date required')
    try:
        dt = datetime.fromisoformat(value)
        require(dt.utcoffset() is not None, 'timezone required')
        return dt.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError) as e:
        raise ValueError('invalid acceptance date') from e


def protected_file(path):
    """All grant inputs are root-owned, private, immutable to the service user.
    Config parent components must be real root-owned non-writable directories.
    This is not a substitute for authenticating the institutional trust anchor.
    """
    p = Path(path or '')
    config = safety.CONFIG_ROOT
    require(p.is_absolute() and p == p.resolve() and p.is_relative_to(config),
            'acceptance input outside canonical private config')
    for directory in p.parents:
        s = directory.lstat()
        require(stat.S_ISDIR(s.st_mode) and s.st_uid == 0 and not s.st_mode & 0o022,
                'acceptance input parent is not protected')
    s = p.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_uid == 0 and not s.st_mode & 0o027
            and 0 < s.st_size <= MAX, 'acceptance input not a protected regular file')
    raw = p.read_bytes()
    require(0 < len(raw) <= MAX, 'acceptance input size invalid')
    return raw


def validate(data, commit, *, now, program_names, hashes):
    require(isinstance(data, dict) and data.get('schema_version') == SCHEMA
            and data.get('decision') == 'approved', 'approved acceptance-specific grant required')
    require(isinstance(commit, str) and COMMIT.fullmatch(commit) and data.get('candidate_commit') == commit,
            'acceptance grant does not bind exact commit')
    scope = data.get('participant_scope')
    require(type(scope) is dict and set(scope) == set(SCOPE)
            and type(scope.get('enrollment_limit')) is int and scope['enrollment_limit'] == 1
            and scope.get('external') is False and scope.get('acceptance_only') is True,
            'acceptance must be limited to one supervisor')
    require(data.get('recipient') == sc.SUPERVISOR and data.get('mailbox') == MAILBOX
            and data.get('hostname') == safety.HOST and data.get('state_root') == str(sc.ACCEPTANCE_ROOT),
            'acceptance grant has incorrect identity or realm')
    for field in ('research_enrollment', 'research_dataset_inclusion', 'actual_points_award', 'accelerated_sessions'):
        require(data.get(field) is False, 'acceptance prohibitions must be explicit')
    for field in ('institutional_confirmation_reference', 'reviewer', 'privacy_review_reference', 'mail_authorization_reference'):
        require(isinstance(data.get(field), str) and len(data[field].strip()) >= 3,
                'actual institutional review reference required: '+field)
    require(isinstance(program_names, list) and program_names and len(set(program_names)) == len(program_names)
            and all(isinstance(s, str) and s.strip() for s in program_names)
            and data.get('programs') == program_names, 'acceptance program list mismatch')
    hours = data.get('grace_hours')
    require(type(hours) is int and 0 <= hours <= 168, 'explicit reviewed grace hours required')
    approved = utc(data.get('approved_at')); start = utc(data.get('not_before')); end = utc(data.get('expires_at'))
    require(approved <= now and approved <= start <= now < end, 'acceptance grant not currently valid')
    require(set(hashes) == set(BINDINGS), 'incomplete acceptance hash inventory')
    for field, digest in hashes.items():
        require(isinstance(data.get(field), str) and HASH.fullmatch(data[field]) and data[field] == digest,
                'acceptance binding differs: '+field)
    return end


def is_acceptance_root(root):
    return Path(root).resolve() == sc.ACCEPTANCE_ROOT


def verify_acceptance_grant(root, env, commit):
    require(is_acceptance_root(root), 'acceptance grant cannot authorize a research root')
    require(env.get('SUPERVISOR_VPS_MODE') == 'live', 'acceptance requires normal guarded LIVE mechanics')
    scope = sc.Scope(1, False, True)
    safety.validate_acceptance_environment(scope, root, env)
    # The state is separate; all approval material remains protected by root.
    paths = {field: Path(env[key]) for field, key in BINDINGS.items()}
    paths.update(grant=Path(env['SUPERVISOR_RELEASE_EVIDENCE']),
                 signature=Path(env['SUPERVISOR_INSTITUTION_SIGNATURE']),
                 key=Path(env['SUPERVISOR_INSTITUTION_PUBLIC_KEY']),
                 content_signature=Path(env['SUPERVISOR_CONTENT_SIGNATURE']),
                 mail_signature=Path(env['SUPERVISOR_MAIL_APPROVAL_SIGNATURE']))
    raw = {name: protected_file(path) for name, path in paths.items()}
    result = subprocess.run(['openssl', 'dgst', '-sha256', '-verify', str(paths['key']),
                             '-signature', str(paths['signature'])], input=raw['grant'],
                             capture_output=True, timeout=10, check=False)
    require(result.returncode == 0 and b'Verified OK' in result.stdout, 'acceptance grant signature invalid')
    data = strict_json(raw['grant'])
    programs = [s.strip() for s in env.get('SUPERVISOR_PROGRAMS', '').split('|') if s.strip()]
    digests = {name: sha256(value).hexdigest() for name, value in raw.items()}
    expires = validate(data, commit, now=datetime.now(timezone.utc), program_names=programs,
                       hashes={k: digests[k] for k in BINDINGS})
    def check_current():
        require(datetime.now(timezone.utc) < expires, 'acceptance authorization expired')
        for name, path in paths.items():
            require(sha256(protected_file(path)).hexdigest() == digests[name],
                    'acceptance authorization changed; stop and revalidate')
    check_current()
    return data, check_current


def acceptance_guard(scope, root, env, commit):
    if scope is None or not scope.acceptance_only:
        return None
    _, check = verify_acceptance_grant(root, env, commit)
    return check


def install_request_guard(app, scope, root, env, commit):
    check = acceptance_guard(scope, root, env, commit)
    if check is None:
        return app
    from flask import request
    @app.before_request
    def require_current_acceptance():
        try:
            check()
        except (ValueError, OSError):
            return ('Acceptance authorization unavailable', 503, {'Cache-Control': 'no-store'})
        # Acceptance records must not be exported into scientific results.
        if request.path.startswith('/control/api/research-export'):
            return ('', 404)
    return app
