"""Local deployment verification of existing institutional decisions.

This is NOT a source of institutional approval. An authorized operator must
verify the original decisions and approved materials before installing the
root-owned deployment record. No signatures, approvals or evidence are
generated here. The legacy signed deployment path remains independent.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import stat

from .supervisor_live_content_review import source_hashes, COMMIT
from .supervisor_live_scope import Scope, GeneralLiveScope, configure_general_live_scope
from .supervisor_mail_providers import (
    CONFIG_SCHEMA, GUID, ADMIN_EMAILS, MailRoute, MailRouter, GraphMailSender,
)

HOST = "study.selfhealing-edu.fr"
STATE = Path("/var/lib/ijcai-supervisor-live")
CONFIG = Path("/etc/ijcai-supervisor-live")
RECORD = CONFIG / "local-release.json"
ENV = "SUPERVISOR_LOCAL_RELEASE_RECORD"
DOCUMENTS = frozenset(f"{kind}_{lang}" for kind in (
    "participant_information_school", "consent_record_school",
    "privacy_participant", "recruitment_privacy", "instructional_review",
    "fatigue_instrument",
) for lang in ("en", "fr"))
EVIDENCE = frozenset(("institutional_decision", "ethics_approval", "mailbox_authorization"))
SCHEMA = "IJCAI_EXISTING_APPROVALS_LOCAL_DEPLOYMENT_V1"


def enabled(env=None):
    env = os.environ if env is None else env
    return ENV in env


def protected_bytes(path, *, max_bytes=32*1024*1024):
    p = Path(path)
    if not p.is_absolute() or p.resolve() != p or not p.is_relative_to(CONFIG):
        raise ValueError("local release input must be canonical and inside production config")
    for parent in p.parents:
        info = parent.stat()
        if info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError("local release parent is not protected")
    with os.fdopen(os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o027:
            raise ValueError("local release input must be root-owned and private")
        raw = f.read(max_bytes + 1)
    if not raw or len(raw) > max_bytes:
        raise ValueError("local release input size invalid")
    return raw


def _json(raw):
    def unique(pairs):
        out = {}
        for k, v in pairs:
            if k in out:
                raise ValueError("duplicate local release field")
            out[k] = v
        return out
    data = json.loads(raw, object_pairs_hook=unique)
    if type(data) is not dict:
        raise ValueError("local release JSON object required")
    return data


def _checked(entry):
    if type(entry) is not dict or set(entry) != {"path", "sha256"}:
        raise ValueError("missing local release file binding")
    p = Path(entry["path"])
    raw = protected_bytes(p)
    if sha256(raw).hexdigest() != entry["sha256"]:
        raise ValueError("local release input changed")
    return p, raw


@dataclass(frozen=True)
class LocalDocumentBundle:
    release_commit: str
    bundle_id: str
    manifest_sha256: str
    documents: dict

    def file(self, key):
        p, raw = _checked(self.documents[key])
        if not raw.startswith(b"%PDF-"):
            raise ValueError("approved original PDF required")
        return p

    def digest(self, key):
        self.file(key)
        return self.documents[key]["sha256"]


class StudentMailRoute(MailRoute):
    """Enforce the locally reviewed exact recipient scope before contacting Graph."""
    def send(self, *, to, subject, body, delivery_key=None):
        self.release_guard()
        if self.release_scope.category(to) != "school":
            raise ValueError("recipient outside student-only release")
        return super().send(to=to, subject=subject, body=body, delivery_key=delivery_key)


@dataclass(frozen=True)
class LocalRelease:
    bundle: LocalDocumentBundle
    scope: Scope
    route: dict
    route_id: str
    actors: frozenset
    grace_hours: int
    calendar_mode: str = "scheduled"

    @property
    def supervisor_verification_enabled(self):
        return type(self.scope) is GeneralLiveScope

    def require_current(self):
        if sha256(protected_bytes(RECORD)).hexdigest() != self.bundle.manifest_sha256:
            raise ValueError("local release configuration revoked or changed")

    def mail_router(self, journal):
        item = self.route
        secret = protected_bytes(item["client_secret_file"]).decode("utf-8").strip()
        sender = GraphMailSender(
            tenant_id=item["tenant"], client_id=item["client_id"],
            client_secret=secret, sender_email=item["email"], live_release_verified=True,
        )
        route = StudentMailRoute(sender=sender, provider="graph_application",
                          sender_email=item["email"], journal=journal, identifier=self.route_id)
        route.release_guard = self.require_current
        route.release_scope = self.scope
        return MailRouter({self.route_id: route}, self.route_id,
                          allowed_actors={self.route_id: self.actors})


def load(root, commit, *, env=None):
    """Fail closed unless an existing-approval record binds all local inputs.

    This verifies integrity and operator-controlled configuration, not the
    authenticity of a forwarded email or the merits of an ethics decision.
    Those must be verified from the original institutional records first.
    """
    env = os.environ if env is None else env
    if (env.get(ENV) != str(RECORD) or env.get("SUPERVISOR_VPS_MODE") != "live"
            or env.get("SUPERVISOR_VPS_ROOT") != str(STATE)
            or any(env.get(k) != HOST for k in (
                "SUPERVISOR_VPS_HOST", "SUPERVISOR_RECRUITMENT_HOST"))
            or not COMMIT.fullmatch(commit) or env.get("SUPERVISOR_VPS_COMMIT") != commit
            or env.get("SUPERVISOR_GENERAL_LIVE_PI_EXCEPTION", "0") not in ("0", "1")
            or env.get("SUPERVISOR_MAIL_TRANSPORT") != "provider_router"):
        raise ValueError("local release restricted to exact production configuration")
    raw = protected_bytes(RECORD)
    data = _json(raw)
    expected = {"schema", "commit", "existing_approvals_verified_by_operator",
                "source_sha256", "evidence", "documents", "programs",
                "grace_hours", "mail_config", "mail_actors", "scope", "retention",
                "supervisor_verification"}
    # Old reviewed records retain the original dated calendar.
    if "calendar_mode" in data:
        expected.add("calendar_mode")
    calendar_mode=data.get("calendar_mode","scheduled")
    if calendar_mode not in ("scheduled","manual-only"):
        raise ValueError("invalid reviewed calendar mode")
    if (set(data) != expected or data["schema"] != SCHEMA or data["commit"] != commit
            or data["existing_approvals_verified_by_operator"] is not True
            or type(data["scope"]) is not dict
            or type(data["scope"].get("enrollment_limit")) is not int
            or data["scope"].get("external") is not False
            or data["scope"].get("acceptance_only") is not False
            or data["scope"] != {"enrollment_limit": 250, "external": False, "acceptance_only": False}):
        raise ValueError("existing approval review and exact student-only release required")
    verification = data["supervisor_verification"]
    if (type(verification) is not bool or
            env.get("SUPERVISOR_GENERAL_LIVE_PI_EXCEPTION", "0") != str(int(verification))):
        raise ValueError("reviewed supervisor verification scope does not match configuration")
    if data["source_sha256"] != source_hashes(root):
        raise ValueError("reviewed executable content changed")
    programs = data["programs"]
    if (type(programs) is not list or not programs
            or any(type(v) is not str or not v.strip() or "|" in v for v in programs)
            or len(set(programs)) != len(programs)
            or env.get("SUPERVISOR_PROGRAMS") != "|".join(programs)):
        raise ValueError("approved academic program configuration changed")
    grace = data["grace_hours"]
    if (type(grace) is not int or not 0 <= grace <= 72
            or env.get("SUPERVISOR_LIVE_GRACE_HOURS") != str(grace)):
        raise ValueError("approved missed-session grace configuration changed")
    if data["retention"] != "remove-direct-contacts-at-collection-end":
        raise ValueError("existing approved retention policy must be verified")
    required_evidence = EVIDENCE | ({"supervisor_verification"} if verification else set())
    if calendar_mode=="manual-only":
        required_evidence = required_evidence | {"calendar_authorization"}
    if type(data["evidence"]) is not dict or set(data["evidence"]) != required_evidence:
        raise ValueError("existing institutional, ethics and mailbox evidence required")
    for entry in data["evidence"].values():
        _checked(entry)
    docs = data["documents"]
    if type(docs) is not dict or set(docs) != DOCUMENTS:
        raise ValueError("complete original school-only document inventory required")
    for entry in docs.values():
        p, pdf = _checked(entry)
        if p.suffix.lower() != ".pdf" or not pdf.startswith(b"%PDF-"):
            raise ValueError("original approved PDF required")
    p, config_raw = _checked(data["mail_config"])
    if str(p) != env.get("SUPERVISOR_MAIL_CONFIG"):
        raise ValueError("reviewed mailbox route changed")
    config = _json(config_raw)
    route_id = config.get("default")
    routes = config.get("routes")
    if (config.get("schema") != CONFIG_SCHEMA or type(routes) is not dict
            or type(route_id) is not str or set(routes) != {route_id}):
        raise ValueError("one reviewed institutional route required")
    item = routes[route_id]
    if (type(item) is not dict or item.get("provider") != "graph_application"
            or item.get("email") != "quiz-adaptatif@aivancity.ai"
            or item.get("from_alias") is not None
            or not GUID.fullmatch(item.get("tenant", ""))
            or not GUID.fullmatch(item.get("client_id", ""))):
        raise ValueError("reviewed dedicated Graph mailbox required")
    actors = data["mail_actors"]
    if (type(actors) is not list or not actors or any(type(a) is not str or a not in ADMIN_EMAILS for a in actors)
            or len(set(actors)) != len(actors)):
        raise ValueError("existing authorized mailbox operators required")
    by_actor = config.get("by_actor", {})
    if type(by_actor) is not dict or any(a not in actors or r != route_id for a,r in by_actor.items()):
        raise ValueError("unapproved mailbox actor route")
    secret = protected_bytes(item["client_secret_file"])
    if len(secret.strip()) < 20:
        raise ValueError("existing Graph credential is missing")
    if env.get("SUPERVISOR_MAIL_AUDIT_DB") != str(STATE/"mail_audit.sqlite3"):
        raise ValueError("private production mail audit required")
    protected_bytes(env["SUPERVISOR_MAIL_AUDIT_KEY_FILE"])
    digest = sha256(raw).hexdigest()
    scope = configure_general_live_scope(Scope(), enabled=str(int(verification)), host=HOST)
    return LocalRelease(LocalDocumentBundle(commit, "local-"+digest[:24], digest, docs),
                        scope.bind_root(STATE), item, route_id, frozenset(actors), grace, calendar_mode)


def install_guard(app, release):
    if release is None:
        return app
    from flask import request, jsonify
    from .supervisor_dec10_live_calendar import READ_OR_RIGHTS

    @app.before_request
    def _local_release_guard():
        # Preserve read-only privacy information and participant rights.
        if request.method not in ("POST", "PUT", "PATCH", "DELETE") or request.path in READ_OR_RIGHTS:
            return None
        try:
            release.require_current()
        except (ValueError, OSError):
            return jsonify(error="Production release configuration unavailable"), 503
        return None
    return app
