"""Separate Gunicorn entrypoint for protected recruitment and admin preview.

No public questionnaire or email delivery in staging. LIVE can be enabled
ONLY after the same cryptographic institutional and content approval check
used by the participant /study/ WSGI, signed English/French recruitment
privacy PDFs, and a separately signed provider-neutral mailbox policy.

Do not add this service to the existing Caddy public routes automatically.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess

from scripts.supervisor_vps_wsgi import _release_verified, require_current_pi_bundle
from src.prototype import supervisor_local_release as local_release
from src.prototype.supervisor_recruitment import RecruitmentLedger
from src.prototype.supervisor_recruitment_web import make_recruitment_app
from src.prototype.supervisor_recruitment_dispatch import InvitationDispatcher
from src.prototype.supervisor_operational_intake import OperationalIntake
from src.prototype.supervisor_synthetic_store import SupervisorSyntheticStore
from src.prototype.supervisor_content import SupervisorBank
from src.prototype.supervisor_mail_providers import (
    build_mail_router, EncryptedRefreshVault, MailDeliveryJournal,
)
from src.prototype.supervisor_live_mail_scope import require_institutional_graph
from scripts.supervisor_vps_wsgi import BANK
from src.prototype.supervisor_release_documents import verify_current

ROOT=Path(__file__).resolve().parents[1]


def make_wsgi_app():
    mode=os.environ.get("SUPERVISOR_VPS_MODE","staging")
    if mode not in ("staging","live"):
        raise RuntimeError("invalid study release mode")
    root=Path(os.environ.get("SUPERVISOR_VPS_ROOT",""))
    if not root.is_absolute() or not root.is_dir() or root.is_symlink():
        raise RuntimeError("existing protected state directory required")
    host=os.environ.get("SUPERVISOR_RECRUITMENT_HOST","localhost")
    commit=os.environ.get("SUPERVISOR_VPS_COMMIT","")
    if len(commit)!=40:
        raise RuntimeError("exact source revision required")
    local_policy=None
    if mode=="live":
        actual=subprocess.run(["git","rev-parse","HEAD"],
                     cwd=ROOT.parent,capture_output=True,
                     text=True,check=True,timeout=5).stdout.strip()
        if actual!=commit:
            raise RuntimeError("LIVE recruitment commit does not match reviewed release")
        dirty=subprocess.run(["git","status","--porcelain"],cwd=ROOT.parent,
                     capture_output=True,text=True,check=True,
                     timeout=5).stdout.strip()
        if dirty:
            raise RuntimeError("LIVE recruitment checkout is modified")
        if not _release_verified(commit):
            raise RuntimeError("institutional LIVE release verification required")
        local_policy=local_release.load(ROOT,commit) if local_release.enabled() else None
        # The 16-file signed bundle below is the authoritative source for
        # English/French recruitment privacy PDFs. Do not require an
        # unrelated legacy environment marker that cannot prove approval.
        if host in ("localhost","demo.selfhealing-edu.fr") or "demo" in host:
            raise RuntimeError("non-demo canonical recruitment domain required")
    else:
        record=ROOT.parent/".supervisor-source-revision"
        if not record.is_file() or record.read_text().strip()!=commit:
            raise RuntimeError("staging source marker mismatch")
    privacy_notices=None
    if mode=="live":
        bundle=local_policy.bundle if local_policy else verify_current(
            registry_root=os.environ["SUPERVISOR_DOC_BUNDLE_ROOT"],
            release_commit=commit,
            public_key=os.environ["SUPERVISOR_INSTITUTION_PUBLIC_KEY"],
        )
        if local_policy is None:
            require_current_pi_bundle(bundle,commit)
        # Institutionally signed manifest binds all bilingual privacy PDF
        # hashes, so no single unapproved notice can be substituted.
        privacy_notices={
            language:bundle.file(f"recruitment_privacy_{language}")
            for language in ("en","fr")
        }
    from src.prototype.supervisor_live_scope import load_after_verification
    scope=local_policy.scope if local_policy else (load_after_verification(os.environ["SUPERVISOR_RELEASE_EVIDENCE"],root) if mode=="live" else None)
    from src.prototype.supervisor_acceptance_safety import validate_acceptance_environment
    validate_acceptance_environment(scope,root,os.environ)
    ledger=RecruitmentLedger(root,live_scope=scope)
    dispatcher=None
    mailer=None
    store=None
    if mode=="live":
        # A single approved provider-neutral route is required; Graph
        # application, Graph delegated and Gmail delegated are choices
        # *inside* the cryptographically verified router, not transports.
        if os.environ.get("SUPERVISOR_MAIL_TRANSPORT") != "provider_router":
            raise RuntimeError("signed, provider-neutral email route configuration required")
        vault=None
        if os.environ.get("SUPERVISOR_MAIL_VAULT_DIR"):
            vault=EncryptedRefreshVault(
                os.environ["SUPERVISOR_MAIL_VAULT_DIR"],
                os.environ["SUPERVISOR_MAIL_VAULT_KEY_FILE"],
            )
        journal=MailDeliveryJournal(
            os.environ["SUPERVISOR_MAIL_AUDIT_DB"],
            os.environ["SUPERVISOR_MAIL_AUDIT_KEY_FILE"],
        )
        mailer=local_policy.mail_router(journal) if local_policy else build_mail_router(
            config_file=os.environ["SUPERVISOR_MAIL_CONFIG"],
            approval_file=os.environ["SUPERVISOR_MAIL_APPROVAL"],
            approval_signature=os.environ["SUPERVISOR_MAIL_APPROVAL_SIGNATURE"],
            institution_key=os.environ["SUPERVISOR_INSTITUTION_PUBLIC_KEY"],
            release_commit=commit,vault=vault,journal=journal,
        )
        require_institutional_graph(mailer)
        from src.prototype.supervisor_acceptance_safety import restrict_acceptance_router
        from src.prototype.supervisor_acceptance_authorization import acceptance_guard
        restrict_acceptance_router(mailer,scope,root,guard=acceptance_guard(scope,root,os.environ,commit))
        study_host=os.environ.get("SUPERVISOR_VPS_HOST","")
        if not study_host or "demo" in study_host:
            raise RuntimeError("real participant study must use canonical non-demo domain")
        store=SupervisorSyntheticStore(
            root,bank=SupervisorBank(BANK),operational=True,live_block_randomization=True,live_scope=scope)
        programs=tuple(v.strip() for v in os.environ.get(
            "SUPERVISOR_PROGRAMS",""
        ).split("|") if v.strip())
        intake=OperationalIntake(store,programs=programs,inactivity_days=7,document_bundle=bundle)
        from src.prototype.supervisor_dec10_live_calendar import effective_windows
        from datetime import datetime, timezone
        automatic_window=(lambda: effective_windows(datetime.now(timezone.utc),calendar_mode=local_policy.calendar_mode)[0]) if local_policy and local_policy.supervisor_verification_enabled else None
        dispatcher=InvitationDispatcher(
            intake=intake,ledger=ledger,sender=mailer,
            hostname=study_host,live_verified=True,automatic_window=automatic_window,
        )
    # The public application serves ONLY /interest/* via Caddy HTTPS.
    # The researcher control instance is a different systemd process bound
    # to SSH-only 127.0.0.1:8890: it requires localhost host headers,
    # serves NO intake forms, and still enforces all signed LIVE gates.
    control_only=os.environ.get("SUPERVISOR_RECRUITMENT_CONTROL_ONLY","0")=="1"
    if control_only and mode!="live":
        raise RuntimeError("private control mode is reserved for signed LIVE releases")
    app=make_recruitment_app(
        ledger,
        hostname="localhost" if control_only else host,
        proxy_mode=mode=="live" and not control_only,
        public_intake_enabled=mode=="live" and not control_only,
        research_db=root/"supervisor_operational_study.sqlite3",
        contacts_db=root/"supervisor_operational_contacts.sqlite3",
        dispatcher=dispatcher,inactivity_sender=mailer,
        operational_store=store,live_verified=mode=="live",
        privacy_notices=None if control_only else privacy_notices,
        automatic_invitations=bool(local_policy and local_policy.supervisor_verification_enabled and not control_only),
        intake_rate_secret=(
            os.environ["SUPERVISOR_INTAKE_RATE_SECRET"].encode("utf-8")
            if mode=="live" and not control_only else None
        ),
    )
    from src.prototype.supervisor_acceptance_authorization import install_request_guard
    if mode=="live" and not scope.acceptance_only:
        from src.prototype.supervisor_dec10_live_calendar import attach
        attach(app, manual=True, calendar_mode=local_policy.calendar_mode if local_policy else "scheduled")
    local_release.install_guard(app,local_policy)
    return install_request_guard(app,scope,root,os.environ,commit)
