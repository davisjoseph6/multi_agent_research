"""Release-gated, one-shot operational reminder and missed-session job.

Run from a systemd timer under the dedicated service account. No SMTP in
staging. LIVE mode requires the same institutional signature check as WSGI.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from email.message import EmailMessage
import json
import os
import smtplib
import ssl

from scripts.supervisor_vps_admin import load
from scripts.supervisor_vps_wsgi import ROOT
from src.prototype import supervisor_local_release as local_release
from src.prototype.supervisor_operational_scheduler import reconcile
from src.prototype.supervisor_mail_providers import (
    build_mail_router, EncryptedRefreshVault, MailDeliveryJournal,
)
from src.prototype.supervisor_live_mail_scope import require_institutional_graph
from src.prototype.supervisor_recruitment import RecruitmentLedger
from src.prototype.supervisor_inactivity_worker import reconcile_inactivity
from src.prototype.supervisor_live_notifications import reconcile_completion


def send_notice(to: str, subject: str, body: str):
    host=os.environ["SUPERVISOR_SMTP_HOST"]
    port=int(os.environ.get("SUPERVISOR_SMTP_PORT","587"))
    sender=os.environ["SUPERVISOR_SMTP_FROM"]
    username=os.environ["SUPERVISOR_SMTP_USER"]
    password=os.environ["SUPERVISOR_SMTP_PASSWORD"]
    if not host or not sender or not username or not password:
        raise RuntimeError("approved SMTP sender is not configured")
    mail=EmailMessage()
    mail["From"]=sender
    mail["To"]=to
    mail["Subject"]=subject
    mail["Message-ID"]=f"<supervisor-reminder-{os.urandom(12).hex()}@{sender.split('@')[-1]}>"
    mail.set_content(body)
    with smtplib.SMTP(host,port,timeout=25) as smtp:
        smtp.ehlo()
        smtp.starttls(context=ssl.create_default_context())
        smtp.ehlo()
        smtp.login(username,password)
        smtp.send_message(mail)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--grace-hours",type=int,required=True)
    parser.add_argument("--send",action="store_true")
    parser.add_argument("--at",help="timezone-aware ISO time, TEST ONLY")
    parser.add_argument("--manual-ref",help="verified LIVE only: manually encourage one student after four days")
    parser.add_argument("--invitations-only",action="store_true",help="Process bounded automatic invitation queue on verified combined production")
    args=parser.parse_args()
    intake,mode=load()
    local_policy=local_release.load(ROOT,os.environ["SUPERVISOR_VPS_COMMIT"]) if mode=="live" and local_release.enabled() else None
    if local_policy is not None and args.grace_hours!=local_policy.grace_hours:
        parser.error("worker grace period must match reviewed deployment record")
    if args.invitations_only and (not args.send or args.manual_ref or not local_policy or not local_policy.supervisor_verification_enabled):
        parser.error("automatic invitation worker requires verified combined LIVE and --send")
    guard=None
    scope=intake.store.live_scope
    if scope is not None and scope.acceptance_only:
        from src.prototype.supervisor_acceptance_authorization import verify_acceptance_grant
        grant,guard=verify_acceptance_grant(intake.store.folder,os.environ,os.environ["SUPERVISOR_VPS_COMMIT"])
        if args.grace_hours!=grant['grace_hours']:
            parser.error("acceptance worker grace period must match signed grant")
    if args.send and mode!="live":
        parser.error("network mail disabled in staging")
    if args.at and mode=="live":
        parser.error("historical or simulated time disabled in live mode")
    when=datetime.fromisoformat(args.at) if args.at else datetime.now(timezone.utc)
    if when.tzinfo is None:
        parser.error("timezone-aware time required")
    if args.manual_ref and (mode!="live" or not args.send):
        parser.error("--manual-ref requires an approved LIVE Graph send")
    if mode=="staging":
        result=reconcile(
            intake.store,at=when,grace_hours=args.grace_hours,
            send=None,
        )
        print(json.dumps(result,indent=2,sort_keys=True))
        return
    # The same independently signed LIVE gate was just evaluated by load().
    if args.send:
        if os.environ.get("SUPERVISOR_MAIL_TRANSPORT") != "provider_router":
            parser.error("signed provider-neutral mail routes required in LIVE mode")
        vault=(EncryptedRefreshVault(
            os.environ["SUPERVISOR_MAIL_VAULT_DIR"],
            os.environ["SUPERVISOR_MAIL_VAULT_KEY_FILE"],
        ) if os.environ.get("SUPERVISOR_MAIL_VAULT_DIR") else None)
        journal=MailDeliveryJournal(
            os.environ["SUPERVISOR_MAIL_AUDIT_DB"],
            os.environ["SUPERVISOR_MAIL_AUDIT_KEY_FILE"],
        )
        router=local_policy.mail_router(journal) if local_policy else build_mail_router(
            config_file=os.environ["SUPERVISOR_MAIL_CONFIG"],
            approval_file=os.environ["SUPERVISOR_MAIL_APPROVAL"],
            approval_signature=os.environ["SUPERVISOR_MAIL_APPROVAL_SIGNATURE"],
            institution_key=os.environ["SUPERVISOR_INSTITUTION_PUBLIC_KEY"],
            release_commit=os.environ["SUPERVISOR_VPS_COMMIT"],
            vault=vault,journal=journal,
        )
        require_institutional_graph(router)
        from src.prototype.supervisor_acceptance_safety import restrict_acceptance_router
        restrict_acceptance_router(router,intake.store.live_scope,intake.store.folder,guard=guard)
        callback=router.send
        live_route=router.routes[router.default]
    else:
        callback=None
        live_route=None
    ledger=RecruitmentLedger(intake.store.folder,live_scope=intake.store.live_scope)
    if args.invitations_only:
        from src.prototype.supervisor_dec10_live_calendar import effective_windows
        from src.prototype.supervisor_recruitment_dispatch import InvitationDispatcher
        def open_window():
            local_policy.require_current()
            return effective_windows(datetime.now(timezone.utc),calendar_mode=local_policy.calendar_mode)[0]
        if not open_window():
            print(json.dumps({"automatic_invitations":"recruitment closed"}))
            return
        dispatcher=InvitationDispatcher(intake=intake,ledger=ledger,sender=router,
            hostname=os.environ["SUPERVISOR_VPS_HOST"],live_verified=True,automatic_window=open_window)
        print(json.dumps({"automatic_invitations":dispatcher.dispatch_automatic(at=when)}))
        return
    completion=dict(skipped="no send or targeted check")
    if live_route is not None and not args.manual_ref:
        completion=reconcile_completion(intake.store,ledger,host=os.environ["SUPERVISOR_VPS_HOST"],at=when,send=live_route.send)
    from src.prototype.supervisor_dec10_live_calendar import manual_collection_open
    if not scope.acceptance_only and not manual_collection_open(at=when,calendar_mode=local_policy.calendar_mode if local_policy else "scheduled"):
        print(json.dumps(dict(session_completion=completion,scheduled_visits="collection closed",incomplete_sessions="collection closed")))
        return
    if args.manual_ref:
        sessions=dict(skipped="manual targeted check")
    else:
        sessions=reconcile(
            intake.store,at=when,grace_hours=args.grace_hours,
            send=(lambda to,subject,body:
                  callback(to=to,subject=subject,body=body))
                  if callback else None,
            live_route=live_route,live_ledger=ledger,live_host=os.environ.get("SUPERVISOR_VPS_HOST"),
        )
    inactivity=reconcile_inactivity(
        intake.store,ledger,at=when,send=callback,
        live_verified=True,manual_ref=args.manual_ref,
    )
    print(json.dumps(dict(scheduled_visits=sessions,
                          incomplete_sessions=inactivity,session_completion=completion),
                     indent=2,sort_keys=True))


if __name__=="__main__":
    main()
