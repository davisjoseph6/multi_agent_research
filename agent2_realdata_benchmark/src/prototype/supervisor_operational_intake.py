"""Persistent invitation-only intake for the supervisor's parallel RCT.

This module is usable in a TEST deployment with reserved *.example addresses.
Human enrollment is a separate institutional release decision, not a property
of a database schema or the presence of a TLS certificate.

Invitations live in the *contacts* SQLite attachment, not the deidentified
research tables. No participant may choose an arm, bypass screening, or create
their own invitation. Only the offline staff CLI may issue invitations.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import re
import secrets

from .supervisor_consent_texts import CONSENT_VERSION, required_for_recipient
from .supervisor_synthetic_store import (
    SupervisorSyntheticStore, SyntheticStudyError, dump, iso,
)

_ALLOWED = re.compile(r"[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}\Z")
_TOKEN = re.compile(r"[A-Za-z0-9_-]{40,256}\Z")


class OperationalIntake:
    def __init__(self, store: SupervisorSyntheticStore, *,
                 programs: tuple[str, ...],
                 inactivity_days: int | None = None,
                 document_bundle=None):
        if not isinstance(store, SupervisorSyntheticStore) or not store.operational:
            raise TypeError("separately configured operational database required")
        if not programs or any(type(v) is not str or not v.strip()
                               for v in programs):
            raise ValueError("non-empty institutionally reviewed program list required")
        self.store = store
        self.programs = tuple(programs)
        if inactivity_days is not None and inactivity_days != 7:
            raise ValueError("only explicit seven-day policy is supported")
        self.inactivity_days = inactivity_days
        self.document_bundle = document_bundle

    def _required(self,language,email):
        if self.store.live_block_randomization:
            from .supervisor_consent_texts import required, NONREWARD_CONSENT_VERSION
            from .supervisor_live_scope import revised_consent
            statements, optional, version, school = revised_consent(
                language,email,required,CONSENT_VERSION,NONREWARD_CONSENT_VERSION)
            from .supervisor_dec10_research_classification import is_nonresearch
            if is_nonresearch(self.store.live_scope,email):
                # Same six declarations and native screening, without pretending
                # that the non-research operator is a student or consenting to publication.
                copy=list(statements)
                if language=="en":
                    copy[0]="I have read the student information sheet as part of verifying the production workflow."
                    copy[2]="For this verification I will use a test profile with no prior economics or behavioral science course. Eligibility, screening and academic profile answers are verification scenario values."
                    copy[4]="I understand that no AI points are awarded for these verification records."
                    copy[5]="I agree to processing my responses for operational verification only, separately from student research. These responses will not be used in research analysis or open-access publication."
                    optional="Open-access research sharing does not apply to these verification records."
                else:
                    copy[0]="avoir lu la notice étudiante dans le cadre de la vérification du parcours en production ;"
                    copy[2]="utiliser un profil de vérification sans cours préalable d’économie ou de sciences comportementales ; les réponses d’éligibilité, de sélection et de formation sont des valeurs de scénario de vérification ;"
                    copy[4]="comprendre qu’aucun AI point n’est attribué pour ces données de vérification ;"
                    copy[5]="accepter le traitement de mes réponses uniquement pour la vérification opérationnelle, séparément des données étudiantes, sans analyse scientifique ni publication en accès ouvert."
                    optional="Le partage de données scientifiques en accès ouvert ne s’applique pas à ces données de vérification."
                return tuple(copy),optional,"v1.0-verification-nonresearch-v1",True
            return statements,optional,version,school
        return required_for_recipient(language,email)

    def _enforce_idle_expiry(self, db, row, *, at: datetime) -> None:
        """LIVE-only 7-day expiry of an unfinished, active session.

        A normal planned wait between study sessions is not abandonment.
        Incomplete responses remain in the research database. Contacts stay
        isolated for subject-rights requests; reapplication needs a fresh
        questionnaire and explicit staff reconciliation before reinvitation.
        """
        if self.inactivity_days is None or row["state"]!="registered":
            return
        ref=row["learner_id"]
        if not ref:
            return
        participant=db.execute(
            "SELECT status FROM participants WHERE learner_id=?", (ref,)
        ).fetchone()
        state=db.execute(
            "SELECT step,updated_at FROM learner_state WHERE learner_id=?",
            (ref,),
        ).fetchone()
        if participant is None or state is None or participant["status"]!="active":
            return
        if state["step"] in ("WAITING_NEXT_SESSION","DONE"):
            return
        from datetime import timedelta
        expired=at - datetime.fromisoformat(state["updated_at"])
        if expired < timedelta(days=7):
            return
        # Revoke the capability in the same paired-database transaction as
        # the terminal status update. No historical answers are erased.
        db.execute(
            "UPDATE participants SET status='expired',status_changed_at=? "
            "WHERE learner_id=? AND status='active'",(iso(at),ref),
        )
        db.execute(
            "UPDATE pii.contacts SET token_hash=? WHERE learner_id=?",
            (sha256(secrets.token_bytes(48)).hexdigest(),ref),
        )
        db.execute("DELETE FROM pii.invitations WHERE learner_id=?", (ref,))
        db.execute("DELETE FROM pii.reminder_outbox WHERE learner_id=?", (ref,))
        db.execute("DELETE FROM operational_rendered WHERE learner_id=?", (ref,))
        db.execute(
            "UPDATE sessions SET status='expired' "
            "WHERE learner_id=? AND status='in_progress'",(ref,),
        )
        # The caller must reject after committing; never roll back revocation
        # by raising inside the transaction.

    @staticmethod
    def digest(token: str) -> str:
        if not isinstance(token,str) or not _TOKEN.fullmatch(token):
            raise SyntheticStudyError("invalid invitation credential")
        return sha256(token.encode("ascii")).hexdigest()

    def issue(self, email: str, *, at: datetime, validity_days: int | None = None,
              allow_example: bool = False) -> str:
        if (type(email) is not str or len(email)>254
                or not _ALLOWED.fullmatch(email)):
            raise SyntheticStudyError("invalid invitation recipient")
        if self.store.live_scope is not None:
            try:self.store.live_scope.category(email)
            except ValueError as exc:raise SyntheticStudyError(str(exc)) from exc
        if email.lower().endswith(".test"):
            raise SyntheticStudyError("fictional .test contacts refused")
        if allow_example:
            if not email.lower().endswith(".example"):
                raise SyntheticStudyError("TEST sender requires reserved .example")
        elif email.lower().endswith((".example",".invalid",".localhost")):
            raise SyntheticStudyError("non-deliverable production email")
        if validity_days is None:
            validity_days = 30 if self.store.live_block_randomization else 21
        if self.store.live_block_randomization and validity_days != 30:
            raise SyntheticStudyError("LIVE invitations require 30 days from issuance")
        if type(validity_days) is not int or not 1 <= validity_days <= 30:
            raise SyntheticStudyError("invitation validity must be 1..30 days")
        token=secrets.token_urlsafe(40)
        digest=self.digest(token)
        until=iso(at+timedelta(days=validity_days))
        with self.store._tx() as db:
            if db.execute(
                "SELECT closed_at FROM collection_status WHERE one=1"
            ).fetchone()["closed_at"] is not None:
                raise SyntheticStudyError("collection has closed")
            if db.execute(
                "SELECT 1 FROM pii.contacts WHERE email=? COLLATE NOCASE",
                (email,),
            ).fetchone():
                raise SyntheticStudyError("contact already registered")
            if db.execute(
                "SELECT 1 FROM pii.invitations WHERE email=? COLLATE NOCASE",
                (email,),
            ).fetchone():
                raise SyntheticStudyError("invitation already issued")
            db.execute(
                "INSERT INTO pii.invitations(token_hash,email,expires_at,state)"
                " VALUES(?,?,?,'invited')",(digest,email,until),
            )
        return token

    def cancel_unclaimed_private_file_failure(self, token: str) -> None:
        """Offline only: undo a brand-new invite if secret-file creation failed.

        Only a still-unclaimed, not-yet-distributed capability is eligible.
        Registered, consented and screened invitations cannot be revoked by
        this narrow compensation path. Never call from a participant route.
        """
        digest=self.digest(token)
        with self.store._tx() as db:
            row=db.execute(
                "SELECT state FROM pii.invitations WHERE token_hash=?",
                (digest,),
            ).fetchone()
            if row is None or row["state"]!="invited":
                raise SyntheticStudyError("private file failure cleanup cannot change active invitation")
            changed=db.execute(
                "DELETE FROM pii.invitations WHERE token_hash=? AND state='invited'",
                (digest,),
            )
            if changed.rowcount!=1:
                raise SyntheticStudyError("new invitation changed during file failure cleanup")

    def rotate_registered_test(self, email: str, *, new_token: str,
                               at: datetime) -> str:
        """Rotate an existing registered .example fixture without losing progress.

        Offline/staging administrative operation, never a participant route.
        The caller writes the new capability into a protected file *before*
        invoking this transaction. Existing cookies and shared invitation
        URLs immediately become invalid after the successful commit.
        """
        if (type(email) is not str or not _ALLOWED.fullmatch(email)
                or not email.lower().endswith(".example")):
            raise SyntheticStudyError("staging rotation requires a reserved .example address")
        new_hash = self.digest(new_token)
        with self.store._tx() as db:
            record = db.execute(
                "SELECT token_hash,learner_id FROM pii.invitations "
                "WHERE email=? COLLATE NOCASE AND state='registered'",
                (email,),
            ).fetchone()
            if record is None or not record["learner_id"]:
                raise SyntheticStudyError("registered fictional invitation required")
            old_hash = record["token_hash"]
            ref = record["learner_id"]
            active = db.execute(
                "SELECT status FROM participants WHERE learner_id=?",
                (ref,),
            ).fetchone()
            contact = db.execute(
                "SELECT token_hash FROM pii.contacts WHERE learner_id=? "
                "AND email=? COLLATE NOCASE",
                (ref, email),
            ).fetchone()
            if (active is None or active["status"] != "active"
                    or contact is None or contact["token_hash"] != old_hash
                    or new_hash == old_hash):
                raise SyntheticStudyError("registered study identity not eligible for rotation")
            if db.execute(
                "SELECT 1 FROM pii.invitations WHERE token_hash=?",
                (new_hash,),
            ).fetchone():
                raise SyntheticStudyError("replacement credential already exists")
            changed = db.execute(
                "UPDATE pii.contacts SET token_hash=?,token_created_at=? "
                "WHERE learner_id=? AND token_hash=?",
                (new_hash, iso(at), ref, old_hash),
            )
            if changed.rowcount != 1:
                raise SyntheticStudyError("contact credential was changed concurrently")
            changed = db.execute(
                "UPDATE pii.invitations SET token_hash=? "
                "WHERE learner_id=? AND token_hash=? AND state='registered'",
                (new_hash, ref, old_hash),
            )
            if changed.rowcount != 1:
                raise SyntheticStudyError("invitation credential was changed concurrently")
        return ref

    def rotate_private_qa_invitation(self, email: str, *, new_token: str,
                                     at: datetime) -> dict:
        """Recover a lost PRIVATE QA link without creating a new student.

        Only explicitly allowed loopback QA identities may use this method.
        The production intake/store has an empty QA allowlist, so even a
        privileged LIVE caller cannot invoke it successfully. Both contacts
        and invite credential are replaced in one SQLite transaction.
        Answers, arm, consent, BKT, sessions and rendered items are untouched.
        The caller MUST be a signed-in, CSRF-protected QA researcher.
        """
        if (type(email) is not str or not _ALLOWED.fullmatch(email)
                or email != email.casefold()
                or email not in self.store._qa_early_preview_emails
                or not self.store.operational):
            raise SyntheticStudyError("private QA recovery requires allowlisted identity")
        digest = self.digest(new_token)
        with self.store._tx() as db:
            if db.execute("SELECT closed_at FROM collection_status WHERE one=1"
                          ).fetchone()["closed_at"] is not None:
                raise SyntheticStudyError("QA collection has closed")
            row = db.execute(
                "SELECT token_hash,learner_id,expires_at,state "
                "FROM pii.invitations WHERE email=? COLLATE NOCASE",
                (email,),
            ).fetchone()
            if row is None or row["state"] not in (
                    "invited","consented","screened","registered"):
                raise SyntheticStudyError("recoverable QA invitation not found")
            old_hash, ref, stage = row["token_hash"], row["learner_id"], row["state"]
            if old_hash == digest or db.execute(
                "SELECT 1 FROM pii.invitations WHERE token_hash=?", (digest,)
            ).fetchone():
                raise SyntheticStudyError("invalid replacement credential")
            if stage == "registered":
                participant = db.execute(
                    "SELECT status FROM participants WHERE learner_id=?", (ref,)
                ).fetchone()
                contact = db.execute(
                    "SELECT token_hash,email FROM pii.contacts WHERE learner_id=?",
                    (ref,),
                ).fetchone()
                if (not ref or participant is None or
                        participant["status"] != "active" or
                        contact is None or contact["email"].casefold() != email or
                        contact["token_hash"] != old_hash):
                    raise SyntheticStudyError("QA participant is not eligible for recovery")
                change = db.execute(
                    "UPDATE pii.contacts SET token_hash=?,token_created_at=? "
                    "WHERE learner_id=? AND token_hash=?",
                    (digest,iso(at),ref,old_hash),
                )
                if change.rowcount != 1:
                    raise SyntheticStudyError("QA contact changed during recovery")
            elif row["expires_at"] < iso(at):
                raise SyntheticStudyError("unregistered QA invitation has expired")
            change = db.execute(
                "UPDATE pii.invitations SET token_hash=? "
                "WHERE email=? COLLATE NOCASE AND token_hash=? AND state=?",
                (digest,email,old_hash,stage),
            )
            if change.rowcount != 1:
                raise SyntheticStudyError("QA invitation changed during recovery")
        return dict(stage=stage,learner_id=ref if stage=="registered" else None)

    def _record(self, db, token: str, *, at: datetime):
        row=db.execute("SELECT * FROM pii.invitations WHERE token_hash=?",
                       (self.digest(token),)).fetchone()
        if row is None:
            raise SyntheticStudyError("invitation not found")
        if row["state"] != "registered" and row["expires_at"] < iso(at):
            raise SyntheticStudyError("invitation has expired")
        return row

    def status(self, token: str, *, at: datetime) -> dict:
        rejected=False
        with self.store._tx() as db:
            row=self._record(db,token,at=at)
            self._enforce_idle_expiry(db,row,at=at)
            state=row["state"]
            if state=="registered":
                participant=db.execute(
                    "SELECT status FROM participants WHERE learner_id=?",
                    (row["learner_id"],)
                ).fetchone()
                rejected=participant is None or participant["status"]=="expired"
                if rejected:
                    result=None
                else:
                    self.store._authenticated(db,row["learner_id"],token)
                    progress=self.store._state(db,row["learner_id"])
                    result=dict(stage="participant",phase=progress["phase"],
                                session=progress["session"],
                                index=progress["index"],
                                study_language=db.execute(
                                    "SELECT study_language FROM participants "
                                    "WHERE learner_id=?",(row["learner_id"],)
                                ).fetchone()[0])
            else:
                result=dict(stage=state,language=row["consent_lang"] or "en")
        if rejected:
            raise SyntheticStudyError("Session expired after seven days without activity. Please reapply via the interest questionnaire.")
        return result

    def consent_requirements(self, token: str, *, language: str,
                             at: datetime) -> dict:
        with self.store._tx() as db:
            row=self._record(db,token,at=at)
            statements, optional, version, eligible = self._required(
                language, row["email"]
            )
            from .supervisor_dec10_research_classification import is_nonresearch
            verification=is_nonresearch(self.store.live_scope,row["email"])
            result=dict(required=list(statements), optional=optional,
                        version=version, ai_points_eligible=eligible and not verification,
                        no_email_exposed=True)
            if verification:
                result["verification_only"]=True
            return result

    def reward_eligible(self, token: str, *, at: datetime) -> bool:
        from .supervisor_dec09_demo_scope import DemoScope
        if type(self.store.live_scope) is DemoScope:
            self.store.live_scope.bind_root(self.store.folder)
            return False
        with self.store._tx() as db:
            row=self._record(db,token,at=at)
            from .supervisor_dec10_research_classification import is_nonresearch
            return not is_nonresearch(self.store.live_scope,row["email"]) and self._required("en",row["email"])[3]

    def information_is_school(self, token: str, *, at: datetime) -> bool:
        from .supervisor_live_scope import GeneralLiveScope
        if type(self.store.live_scope) is not GeneralLiveScope:
            return self.reward_eligible(token,at=at)
        with self.store._tx() as db:
            row=self._record(db,token,at=at)
            return self._required("en",row["email"])[3]

    def consent(self, token: str, *, checks: list[bool], optional: bool,
                language: str, at: datetime) -> dict:
        if (type(checks) is not list or any(type(x) is not bool for x in checks)
                or not all(checks) or type(optional) is not bool
                or language not in ("en","fr")):
            raise SyntheticStudyError("all required declarations and optional choice")
        with self.store._tx() as db:
            row=self._record(db,token,at=at)
            if row["state"] != "invited":
                raise SyntheticStudyError("consent is not the next stage")
            statements, _, version, eligible = self._required(
                language,row["email"]
            )
            if len(checks)!=len(statements):
                raise SyntheticStudyError("required declaration count mismatch")
            from .supervisor_dec10_research_classification import is_nonresearch
            if optional and is_nonresearch(self.store.live_scope,row["email"]):
                raise SyntheticStudyError("verification records cannot be shared as research")
            db.execute(
                "UPDATE pii.invitations SET state='consented',consent_lang=?,"
                "consent_at=?,optional=? WHERE token_hash=?",
                (language,iso(at),int(optional),self.digest(token)),
            )
            if self.document_bundle is not None:
                variant="school" if eligible else "external"
                key="participant_information_"+variant+"_"+language
                db.execute(
                    "UPDATE pii.invitations SET document_bundle_sha256=?,"
                    "information_sha256=?,document_version=? WHERE token_hash=?",
                    (self.document_bundle.manifest_sha256,
                     self.document_bundle.digest(key),
                     self.document_bundle.bundle_id,
                     self.digest(token)),
                )
        return dict(stage="screening",consent_version=version)

    def screening(self, token: str, *, answers: dict[str,str],
                  at: datetime) -> dict:
        if type(answers) is not dict:
            raise SyntheticStudyError("screening responses required")
        eligible,score=self.store.bank.eligible(
            econ_course=False,screening_answers=answers,
        )
        with self.store._tx() as db:
            row=self._record(db,token,at=at)
            if row["state"]!="consented":
                raise SyntheticStudyError("consent required before screening")
            if not eligible:
                # Non-research verification must not contribute even anonymous screening data.
                from .supervisor_dec10_research_classification import is_nonresearch
                if not is_nonresearch(self.store.live_scope, row["email"]):
                    db.execute(
                        "INSERT INTO screening_log(timestamp,score,eligible) "
                        "VALUES(?,?,0)",(iso(at),score),
                    )
                db.execute("DELETE FROM pii.invitations WHERE token_hash=?",
                           (self.digest(token),))
                return dict(eligible=False,stage="excluded")
            db.execute(
                "UPDATE pii.invitations SET state='screened',answers_json=? "
                "WHERE token_hash=?",
                (dump(answers),self.digest(token)),
            )
            return dict(eligible=True,stage="registration")

    def exclude_prior_course(self, token: str, *, at: datetime) -> None:
        with self.store._tx() as db:
            row=self._record(db,token,at=at)
            if row["state"] not in ("invited","consented"):
                raise SyntheticStudyError("economics course exclusion is not due")
            db.execute("DELETE FROM pii.invitations WHERE token_hash=?",
                       (self.digest(token),))

    def register(self, token: str, *, age: int, program: str,
                 at: datetime) -> dict:
        if type(age) is not int or not 18<=age<=99:
            raise SyntheticStudyError("age must be 18..99")
        if program not in self.programs:
            raise SyntheticStudyError("choose an approved academic program")
        with self.store._tx() as db:
            row=self._record(db,token,at=at)
            if row["state"]!="screened" or not row["answers_json"]:
                raise SyntheticStudyError("eligibility screening not complete")
            # Read values from trusted private state, not from client fields.
            saved=dict(email=row["email"],language=row["consent_lang"],
                       optional=bool(row["optional"]),
                       consent_at=datetime.fromisoformat(row["consent_at"]),
                       answers=__import__("json").loads(row["answers_json"]))
        version=self._required(saved["language"],saved["email"])[2]
        result=self.store.register(
            contact_email=saved["email"],econ_course=False,
            screening_answers=saved["answers"],
            consent_version=version,consent_given=True,
            age=age,program=program,at=at,
            consent_lang=saved["language"],
            open_data_consent=saved["optional"],
            consent_at=saved["consent_at"],
            invitation_token=token,
        )
        if not result["eligible"]:
            raise SyntheticStudyError("inconsistent eligible screening")
        return dict(registered=True,stage="participant",session=1,phase="PRETEST")

    def learner(self, token: str, *, at: datetime):
        expired=False
        ref=None
        with self.store._tx() as db:
            row=self._record(db,token,at=at)
            if row["state"]!="registered":
                raise SyntheticStudyError("participant has not registered")
            self._enforce_idle_expiry(db,row,at=at)
            ref=row["learner_id"]
            participant=db.execute(
                "SELECT status FROM participants WHERE learner_id=?", (ref,)
            ).fetchone()
            expired=participant is not None and participant["status"]=="expired"
            if not expired:
                self.store._authenticated(db,ref,token)
        if expired:
            raise SyntheticStudyError("Session expired after seven days without activity. Please reapply via the interest questionnaire.")
        return ref
