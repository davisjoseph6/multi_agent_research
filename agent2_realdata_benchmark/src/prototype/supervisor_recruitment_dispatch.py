"""Verified-LIVE bulk invitation dispatch with private capability files.

Admin staff can send to selected or all pre-approved candidates. One issued
student credential per address. No re-sending after an uncertain provider result:
an authorized operator must reconcile the message in the actual provider account.
This is not mounted by the old staging participant portal.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import os
import stat

from scripts.supervisor_vps_admin import (
    write_private, read_retryable_invitation,
)
from .supervisor_operational_intake import OperationalIntake
from .supervisor_live_notifications import notice
from .supervisor_recruitment import (
    RecruitmentLedger,RecruitmentError,ADMIN_EMAILS,utc,AUTOMATIC_INVITATION_ACTOR
)


class InvitationDispatcher:
    def __init__(self, *, intake: OperationalIntake,
                 ledger: RecruitmentLedger, sender,
                 hostname: str, live_verified: bool = False,
                 allow_test_examples: bool = False, demo_scope=None, automatic_window=None,):
        from .supervisor_dec09_demo_runtime import enable_demo as _enable_dec09_demo
        self._dec09_demo_enabled = _enable_dec09_demo(demo_scope, store=intake.store, ledger=ledger, sender=sender, host=hostname, live=live_verified)
        if self._dec09_demo_enabled and sender is None:
            raise ValueError('demo sender required')
        self._dec09_demo_binding = (
            (demo_scope, intake.store, ledger, sender, hostname)
            if self._dec09_demo_enabled is True else None
        )
        if live_verified is not True and self._dec09_demo_enabled is not True:
            raise RecruitmentError("signed institutional LIVE release required")
        if not isinstance(intake,OperationalIntake) or not isinstance(ledger,RecruitmentLedger):
            raise TypeError("private recruitment ledger and operational study required")
        if (type(hostname) is not str or "/" in hostname or "." not in hostname
                or ("demo" in hostname and not (
                    self._dec09_demo_enabled is True
                    and hostname == "demo.selfhealing-edu.fr"
                ))):
            raise RecruitmentError("approved non-demo canonical study host required")
        if not hasattr(sender,"send") or not callable(sender.send):
            raise TypeError("signed provider-neutral sender required")
        if type(allow_test_examples) is not bool:
            raise TypeError("fixture restriction must be explicit")
        self.intake=intake
        self.ledger=ledger
        self.sender=sender
        self.hostname=hostname
        self.allow_test_examples=allow_test_examples
        if automatic_window is not None:
            from .supervisor_live_scope import GeneralLiveScope
            if (not callable(automatic_window) or live_verified is not True or
                type(ledger.live_scope) is not GeneralLiveScope or
                type(intake.store.live_scope) is not GeneralLiveScope or
                hostname!="study.selfhealing-edu.fr" or not hasattr(sender,"routes")):
                raise RecruitmentError("automatic dispatch restricted to verified combined GENERAL LIVE")
        self.automatic_window=automatic_window
        self.root=ledger.file.parent
        if self.root != intake.store.folder:
            raise RecruitmentError("private candidate and contact databases must share state root")
        if self.root.stat().st_mode & 0o077:
            raise RecruitmentError("state directory must be owner-only")

    def dispatch_automatic(self, *, at: datetime, limit=8):
        if self.automatic_window is None:
            raise RecruitmentError("automatic dispatch not configured")
        totals=dict(accepted=0,uncertain=0,unavailable=0)
        for cid in self.ledger.pending_automatic_invitations(limit=limit):
            if not self.automatic_window():
                break
            try:
                result=self.dispatch(actor=AUTOMATIC_INVITATION_ACTOR,at=at,ids=[cid])
                for key in ("accepted","uncertain"):
                    totals[key]+=result[key]
            except (ValueError,OSError):
                totals["unavailable"]+=1
        return totals

    def dispatch(self, *, actor: str, at: datetime,
                 ids: list[int] | None = None, all_approved: bool = False):
        automatic=actor==AUTOMATIC_INVITATION_ACTOR
        if automatic:
            if (self.automatic_window is None or all_approved or not self.automatic_window() or
                not isinstance(ids,list) or len(ids)!=1 or ids[0] not in self.ledger.pending_automatic_invitations(limit=25)):
                raise RecruitmentError("automatic invitation is not pending or recruitment closed")
        elif actor not in ADMIN_EMAILS:
            raise RecruitmentError("only approved researchers may issue links")
        candidates=self.ledger.selected_for_invitation(
            ids=ids,all_approved=all_approved)
        result=dict(selected=len(candidates),accepted=0,
                    uncertain=0,rejected=0,pii_exposed=False,
                    delivery_not_guaranteed=True)
        for candidate in candidates:
            cid=candidate["candidate_id"]
            email=candidate["email"]
            if not candidate["approved_for_invitation"] or candidate["invitation_status"]=="accepted":
                result["rejected"]+=1
                continue
            if candidate["invitation_status"] not in ("potential","prepared"):
                result["rejected"]+=1
                continue
            private=self.root/f"candidate-invite-{cid:06d}.txt"
            newly_generated=None
            if private.exists():
                # Original capability is verified against the independently
                # protected contacts DB. Never expose its secret to the API.
                link=read_retryable_invitation(
                    path=private,root=self.root,host=self.hostname,
                    email=email,intake=self.intake,at=at,
                )
            else:
                token=self.intake.issue(
                    email,at=at,allow_example=self.allow_test_examples,
                    validity_days=30 if self.intake.store.live_block_randomization else 21
                )
                newly_generated=token
                link=f"https://{self.hostname}/study/#invite={token}"
                try:
                    write_private(private,link)
                except BaseException:
                    self.intake.cancel_unclaimed_private_file_failure(token)
                    raise
            try:
                self.ledger.mark_prepared(
                    candidate_id=cid,actor=actor,at=at)
                self.ledger.reserve_mail(
                    candidate_id=cid,actor=actor,at=at)
            except BaseException:
                # Do not revoke an existing invitation that may already have
                # reached someone. The protected file and ledger can be audited.
                raise
            subject=("Invitation privée à l'étude d'apprentissage" if
                     candidate["language"]=="fr" else
                     "Private invitation to the adaptive learning study")
            body=(
                "Votre lien privé d'accès à l'étude :\n" if candidate["language"]=="fr"
                else "Your private study invitation link:\n"
            )+link+(
                "\n\nVeuillez lire les informations et donner votre consentement avant de commencer."
                if candidate["language"]=="fr" else
                "\n\nPlease review the participant information and provide consent before beginning."
            )
            if self.intake.store.live_block_randomization:
                from .supervisor_dec09_notification_context import notification_context
                with notification_context(self._dec09_demo_binding):
                    subject,body=notice('invitation',session=1,percent=0,link=link,host=self.hostname,email=email)
            try:
                # A mailbox choice is authorized by a separately signed
                # sender policy, never by the caller's researcher role.
                if automatic:
                    if not self.automatic_window():
                        raise RecruitmentError("recruitment closed before delivery")
                    provider=self.sender.routes[self.sender.default]
                else:
                    provider=(self.sender.for_actor(actor)
                              if hasattr(self.sender,"for_actor") else self.sender)
                if hasattr(provider,"journal"):
                    provider.send(to=email,subject=subject,body=body,
                                  delivery_key=f"study-invite:{cid}")
                else:
                    provider.send(to=email,subject=subject,body=body)
            except Exception:
                self.ledger.finish_mail(
                    candidate_id=cid,accepted=False,actor=actor,at=at)
                result["uncertain"]+=1
                # Never retry automatically: any provider's acceptance reply
                # can be lost after it has already accepted the message.
                continue
            self.ledger.finish_mail(
                candidate_id=cid,accepted=True,actor=actor,at=at)
            result["accepted"]+=1
        return result
