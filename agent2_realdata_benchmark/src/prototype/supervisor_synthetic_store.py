"""Private, SQLite-backed synthetic supervisor parallel-group session runtime.

This is an isolated integration harness, NOT a released student application.
It accepts only .test contacts and automatically generated SYN_SUPERVISOR_ IDs.
No human enrollment route, email service, or real participant credentials.
The eight research tables and separate contact database are an implementation
of data_to_save.docx, with append-only event/state history.
"""
from __future__ import annotations

from .supervisor_dec09_demo_scope import session_interval as _dec09_session_interval
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import secrets
import sqlite3

from .supervisor_content import SupervisorBank
from .supervisor_i18n import LANGUAGES, localize_public, validate_french_bank
from .supervisor_trace_engine import SupervisorTraceEngine, SESSION_BLOCKS
from .supervisor_recovery_content import CONTENT_VERSION, recovery_resource

GROUPS = ("A", "B", "C")
FORMS = ("PRETEST", "QUIZ", "POSTTEST", "SURVEY",
         "WAITING_NEXT_SESSION", "DONE")


def iso(at: datetime) -> str:
    if not isinstance(at, datetime) or at.tzinfo is None:
        raise ValueError("timezone-aware timestamp required")
    return at.astimezone(timezone.utc).isoformat()


def dump(x) -> str:
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


class SyntheticStudyError(ValueError):
    pass


class SupervisorSyntheticStore:
    """Bank-pinned, synthetic-only participant state and append-only audit log."""

    def __init__(self, folder: str | Path, *, bank: SupervisorBank,
                 operational: bool = False,
                 qa_early_preview_emails: frozenset[str] = frozenset(),
                 live_block_randomization: bool = False, live_scope=None):
        # Default is the original, strictly fictional, reference-harness
        # behavior. The separately gated VPS service may opt into a
        # real-contact-capable storage schema; no API is enabled by this flag.
        if type(operational) is not bool:
            raise SyntheticStudyError("explicit operational boolean required")
        if (type(qa_early_preview_emails) is not frozenset or
                (qa_early_preview_emails and not operational) or
                any(type(email) is not str or email != email.casefold()
                    or "@" not in email or len(email)>254
                    for email in qa_early_preview_emails)):
            raise SyntheticStudyError("invalid QA-only preview allowlist")
        # No LIVE route can invoke the staging preview endpoint. The only
        # operational allowlist is passed explicitly by the disposable,
        # loopback-only private self-acceptance harness.
        self._qa_early_preview_emails = qa_early_preview_emails
        self.operational = operational
        if type(live_block_randomization) is not bool or (live_block_randomization and (not operational or qa_early_preview_emails)):
            raise SyntheticStudyError("LIVE block randomization requires a separate operational environment")
        self.live_block_randomization = live_block_randomization
        if live_scope is not None:
            from .supervisor_live_scope import Scope
            if not isinstance(live_scope,Scope) or not live_block_randomization:
                raise SyntheticStudyError("verified scope requires LIVE randomization")
            live_scope.bind_root(folder)
        self.live_scope = live_scope
        self.folder = Path(folder)
        if not self.folder.is_dir() or self.folder.is_symlink():
            raise SyntheticStudyError("existing nonsymlink private directory required")
        if not isinstance(bank, SupervisorBank):
            raise TypeError("supervisor bank is required")
        self.bank = bank
        validate_french_bank(bank)  # missing translation fails closed
        prefix = "supervisor_operational" if self.operational else "supervisor_fictional"
        self.research = self.folder / f"{prefix}_study.sqlite3"
        self.contacts = self.folder / f"{prefix}_contacts.sqlite3"
        if self.research.is_symlink() or self.contacts.is_symlink():
            raise SyntheticStudyError("symlinked databases refused")
        with self._tx() as db:
            db.executescript("\n              CREATE TABLE IF NOT EXISTS config (\n                config_version TEXT PRIMARY KEY,\n                created_at TEXT NOT NULL,\n                app_commit TEXT NOT NULL,\n                files_json TEXT NOT NULL,\n                parameters_json TEXT NOT NULL\n              );\n              CREATE TABLE IF NOT EXISTS participants (\n                learner_id TEXT PRIMARY KEY,\n                grp TEXT NOT NULL CHECK(grp IN ('A','B','C')),\n                registered_at TEXT NOT NULL,\n                consent_version TEXT NOT NULL,\n                consent_at TEXT NOT NULL,\n                consent_lang TEXT NOT NULL DEFAULT 'en',\n                study_language TEXT NOT NULL DEFAULT 'en' CHECK(study_language IN ('en','fr')),\n                open_data_consent INTEGER NOT NULL DEFAULT 0,\n                econ_course INTEGER NOT NULL,\n                screening_score INTEGER NOT NULL,\n                eligible INTEGER NOT NULL CHECK(eligible=1),\n                age INTEGER,\n                program TEXT,\n                status TEXT NOT NULL DEFAULT 'active',\n                missed_sessions INTEGER NOT NULL DEFAULT 0,\n                status_changed_at TEXT NOT NULL,\n                config_version TEXT NOT NULL REFERENCES config(config_version)\n              );\n              CREATE TABLE IF NOT EXISTS screening_log (\n                timestamp TEXT NOT NULL,\n                score INTEGER NOT NULL CHECK(score BETWEEN 6 AND 8),\n                eligible INTEGER NOT NULL CHECK(eligible=0)\n              );\n              CREATE TABLE IF NOT EXISTS deletion_log (\n                learner_id TEXT NOT NULL,\n                deleted_at TEXT NOT NULL,\n                channel TEXT NOT NULL CHECK(channel IN ('website','email'))\n              );\n              CREATE TABLE IF NOT EXISTS collection_status (\n                one INTEGER PRIMARY KEY CHECK(one=1),\n                closed_at TEXT\n              );\n              CREATE TABLE IF NOT EXISTS erasure_authorization (\n                one INTEGER PRIMARY KEY CHECK(one=1)\n              );\n              CREATE TABLE IF NOT EXISTS sessions (\n                learner_id TEXT NOT NULL REFERENCES participants(learner_id),\n                session_no INTEGER NOT NULL CHECK(session_no IN (1,2,3)),\n                scheduled_for TEXT NOT NULL,\n                started_at TEXT,\n                ended_at TEXT,\n                status TEXT NOT NULL DEFAULT 'scheduled',\n                PRIMARY KEY(learner_id,session_no)\n              );\n              CREATE TABLE IF NOT EXISTS learner_state (\n                learner_id TEXT PRIMARY KEY REFERENCES participants(learner_id),\n                updated_at TEXT NOT NULL,\n                session_no INTEGER NOT NULL,\n                step TEXT NOT NULL,\n                step_index INTEGER NOT NULL,\n                pending_recovery TEXT,\n                state_json TEXT NOT NULL\n              );\n              CREATE TABLE IF NOT EXISTS events (\n                event_id INTEGER PRIMARY KEY AUTOINCREMENT,\n                learner_id TEXT NOT NULL REFERENCES participants(learner_id),\n                session_no INTEGER NOT NULL,\n                request_id TEXT NOT NULL UNIQUE,\n                shown_at TEXT NOT NULL,\n                answered_at TEXT NOT NULL,\n                response_time_ms INTEGER NOT NULL,\n                phase TEXT NOT NULL,\n                block_index INTEGER,\n                mode TEXT,\n                action_type TEXT NOT NULL,\n                question_id TEXT,\n                concept_id TEXT,\n                bloom_level INTEGER,\n                options_shown TEXT,\n                answer_given TEXT,\n                is_correct INTEGER,\n                content_id TEXT,\n                display_language TEXT CHECK(display_language IN ('en','fr')),\n                free_text TEXT,\n                mastery_before REAL,\n                mastery_after REAL,\n                D_before REAL,\n                D_after REAL,\n                bloom_after INTEGER,\n                rule_tags TEXT,\n                trigger TEXT,\n                recovery_attempt TEXT,\n                recovery_outcome TEXT\n              );\n              CREATE TABLE IF NOT EXISTS state_history (\n                event_id INTEGER PRIMARY KEY REFERENCES events(event_id),\n                learner_id TEXT NOT NULL REFERENCES participants(learner_id),\n                state_json TEXT NOT NULL\n              );\n              CREATE TABLE IF NOT EXISTS surveys (\n                learner_id TEXT NOT NULL REFERENCES participants(learner_id),\n                session_no INTEGER NOT NULL,\n                submitted_at TEXT NOT NULL,\n                Q1 INTEGER NOT NULL CHECK(Q1 BETWEEN 1 AND 7),\n                Q2 INTEGER NOT NULL CHECK(Q2 BETWEEN 1 AND 7),\n                Q3 INTEGER NOT NULL CHECK(Q3 BETWEEN 1 AND 7),\n                Q4 INTEGER NOT NULL CHECK(Q4 BETWEEN 1 AND 7),\n                Q5 INTEGER NOT NULL CHECK(Q5 BETWEEN 1 AND 7),\n                Q6 INTEGER NOT NULL CHECK(Q6 BETWEEN 1 AND 7),\n                time_ms INTEGER NOT NULL,\n                PRIMARY KEY(learner_id,session_no)\n              );\nBEGIN IMMEDIATE;\n\n              CREATE TRIGGER IF NOT EXISTS no_event_update\n                BEFORE UPDATE ON events BEGIN\n                  SELECT RAISE(ABORT,'events append-only');\n                END;\n              DROP TRIGGER IF EXISTS no_event_delete;\n              CREATE TRIGGER no_event_delete\n                BEFORE DELETE ON events\n                WHEN NOT EXISTS(SELECT one FROM erasure_authorization)\n                BEGIN SELECT RAISE(ABORT,'events append-only'); END;\n              CREATE TRIGGER IF NOT EXISTS no_history_update\n                BEFORE UPDATE ON state_history BEGIN\n                  SELECT RAISE(ABORT,'history append-only');\n                END;\n              DROP TRIGGER IF EXISTS no_history_delete;\n              CREATE TRIGGER no_history_delete\n                BEFORE DELETE ON state_history\n                WHEN NOT EXISTS(SELECT one FROM erasure_authorization)\n                BEGIN SELECT RAISE(ABORT,'history append-only'); END;\n            \nCOMMIT;\n")
            db.executescript("""
              CREATE TABLE IF NOT EXISTS pii.contacts (
                learner_id TEXT PRIMARY KEY,
                email TEXT NOT NULL COLLATE NOCASE UNIQUE,
                token_hash TEXT NOT NULL UNIQUE,
                token_created_at TEXT NOT NULL,
                reminders_sent TEXT NOT NULL DEFAULT '[]'
              );
            """)
            if self.operational:
                # Invitations, including email addresses, remain in the
                # attached private contacts database, not research events.
                db.execute("""
                    CREATE TABLE IF NOT EXISTS operational_rendered(
                        learner_id TEXT PRIMARY KEY REFERENCES participants(learner_id),
                        render_id TEXT NOT NULL UNIQUE,
                        phase TEXT NOT NULL,
                        action TEXT,
                        question_id TEXT,
                        rendered_at TEXT NOT NULL,
                        resumed_after_idle INTEGER NOT NULL DEFAULT 0
                    )
                """)
                # Forward-only migration of an existing fictional staging DB.
                # Preserve every invitation, answer and in-progress render ID.
                rendered_fields={row["name"] for row in db.execute(
                    "PRAGMA table_info(operational_rendered)"
                )}
                if "resumed_after_idle" not in rendered_fields:
                    db.execute(
                        "ALTER TABLE operational_rendered "
                        "ADD COLUMN resumed_after_idle INTEGER NOT NULL DEFAULT 0"
                    )
                db.execute("""
                    CREATE TABLE IF NOT EXISTS pii.reminder_outbox(
                        learner_id TEXT NOT NULL,
                        session_no INTEGER NOT NULL,
                        kind TEXT NOT NULL CHECK(kind IN ('visit_reminder')),
                        scheduled_for TEXT NOT NULL,
                        status TEXT NOT NULL CHECK(status IN ('pending','sent')),
                        attempts INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL,
                        sent_at TEXT,
                        PRIMARY KEY(learner_id,session_no,kind,scheduled_for)
                    )
                """)
                db.execute("""
                    CREATE TABLE IF NOT EXISTS pii.inactivity_outbox(
                        learner_id TEXT NOT NULL,
                        activity_at TEXT NOT NULL,
                        kind TEXT NOT NULL CHECK(kind IN ('automatic','manual')),
                        slot TEXT NOT NULL,
                        state TEXT NOT NULL CHECK(state IN ('dispatching','accepted','uncertain')),
                        at TEXT NOT NULL,
                        accepted_at TEXT,
                        PRIMARY KEY(learner_id,activity_at,kind,slot)
                    )
                """)
                db.execute("""
                    CREATE TABLE IF NOT EXISTS pii.invitations(
                        token_hash TEXT PRIMARY KEY,
                        email TEXT NOT NULL COLLATE NOCASE UNIQUE,
                        expires_at TEXT NOT NULL,
                        state TEXT NOT NULL CHECK(state IN
                            ('invited','consented','screened','registered')),
                        consent_lang TEXT,
                        consent_at TEXT,
                        optional INTEGER,
                        answers_json TEXT,
                        learner_id TEXT
                    )
                """)
                db.execute("""
                    CREATE TABLE IF NOT EXISTS pii.consent_document_history(
                        learner_id TEXT PRIMARY KEY,
                        bundle_sha256 TEXT NOT NULL,
                        information_sha256 TEXT NOT NULL,
                        document_version TEXT NOT NULL,
                        captured_at TEXT NOT NULL
                    )
                """)
                fields={r["name"] for r in db.execute("PRAGMA pii.table_info(invitations)")}
                for field in ("document_bundle_sha256","information_sha256",
                              "document_version"):
                    if field not in fields:
                        db.execute("ALTER TABLE pii.invitations ADD COLUMN "+field+" TEXT")
            db.execute(
                "INSERT OR IGNORE INTO collection_status(one,closed_at) VALUES(1,NULL)"
            )
            participant_fields = {row["name"] for row in db.execute(
                "PRAGMA table_info(participants)"
            )}
            if "consent_lang" not in participant_fields:
                db.execute("ALTER TABLE participants ADD COLUMN consent_lang "
                           "TEXT NOT NULL DEFAULT 'en'")
            if "open_data_consent" not in participant_fields:
                db.execute("ALTER TABLE participants ADD COLUMN open_data_consent "
                           "INTEGER NOT NULL DEFAULT 0")
            if "study_language" not in participant_fields:
                db.execute("ALTER TABLE participants ADD COLUMN study_language "
                           "TEXT NOT NULL DEFAULT 'en' CHECK(study_language IN ('en','fr'))")
            event_fields = {row["name"] for row in db.execute(
                "PRAGMA table_info(events)"
            )}
            if "display_language" not in event_fields:
                # Legacy event rows remain NULL (unknown): do not fabricate
                # the language in which a historic question was displayed.
                db.execute("ALTER TABLE events ADD COLUMN display_language "
                           "TEXT CHECK(display_language IN ('en','fr'))")
            row = db.execute(
                "SELECT files_json FROM config WHERE config_version=?",
                ("supervisor_20261111_v1",),
            ).fetchone()
            hashes = dump(self.bank.sha256)
            if row and row["files_json"] != hashes:
                raise SyntheticStudyError("bank changes cannot mutate a live configuration")
            if not row:
                db.execute(
                    "INSERT INTO config VALUES(?,?,?,?,?)", (
                        "supervisor_20261111_v1",
                        datetime.now(timezone.utc).isoformat(),
                        "SUPERVISOR_PARALLEL_OFFLINE_ONLY",
                        hashes,
                        dump({
                            "p_learn": .10, "p_slip": .10, "p_guess": .25,
                            "initial": [0.20,0.50,0.75],
                            "blocks": list(SESSION_BLOCKS),
                            "max_recoveries_per_session": 2,
                            "max_recoveries_per_concept": 2,
                            "drop_from_peak": .25,
                            "recovered_threshold": .50,
                            "screening_exclusion": 6,
                            "fatigue_items": 6,
                        }),
                    ),
                )
        if self.live_block_randomization:
            from .supervisor_live_notifications import ensure_schema
            with self._tx() as db:
                ensure_schema(db)
        for path in (self.research, self.contacts):
            path.chmod(0o600)

    @contextmanager
    def _tx(self):
        db = sqlite3.connect(self.research, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=15000")
        db.execute("ATTACH DATABASE ? AS pii", (str(self.contacts),))
        db.execute("PRAGMA pii.secure_delete=ON")
        db.execute("BEGIN IMMEDIATE")
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _ref(self, ref: str):
        prefix = "STUDY_P" if self.operational else "SYN_SUPERVISOR_P"
        if (not isinstance(ref, str) or not re.fullmatch(
                re.escape(prefix) + r"\d{3,8}", ref)):
            raise SyntheticStudyError("learner reference is invalid")

    def _authenticated(self, db, ref: str, token: str):
        self._ref(ref)
        if not isinstance(token, str) or len(token) < 32:
            raise SyntheticStudyError("invalid fictional token")
        row = db.execute(
            "SELECT token_hash FROM pii.contacts WHERE learner_id=?", (ref,)
        ).fetchone()
        if (row is None or not secrets.compare_digest(
            hashlib.sha256(token.encode()).hexdigest(), row["token_hash"]
        )):
            raise SyntheticStudyError("invalid fictional token")
        status = db.execute(
            "SELECT status FROM participants WHERE learner_id=?", (ref,)
        ).fetchone()
        if status is None or status["status"] in ("withdrawn", "removed", "expired"):
            raise SyntheticStudyError("fictional participant is inactive")

    def _state(self, db, ref):
        row = db.execute(
            "SELECT state_json FROM learner_state WHERE learner_id=?", (ref,)
        ).fetchone()
        if row is None:
            raise SyntheticStudyError("unknown fictional participant")
        return json.loads(row["state_json"])

    @staticmethod
    def _response_ms(shown_at: datetime, answered_at: datetime) -> int:
        start, stop = datetime.fromisoformat(iso(shown_at)), datetime.fromisoformat(iso(answered_at))
        delta = (stop - start).total_seconds() * 1000
        if not 0 <= delta <= 86_400_000:
            raise SyntheticStudyError("response time outside accepted range")
        return round(delta)

    def _append(self, db, ref, state, *, request_id: str,
                shown_at: datetime, answered_at: datetime,
                phase: str, action: str, question_id=None,
                concept=None, level=None, block_index=None,
                mode=None, options_shown="", choice=None,
                correct=None, before=None, after=None,
                D_before=None, D_after=None, rule_tags="",
                trigger="", recovery_attempt="", recovery_outcome="",
                content_id=None, free_text=None):
        if (not isinstance(request_id, str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{8,100}", request_id)):
            raise SyntheticStudyError("unique request ID required")
        ms = self._response_ms(shown_at, answered_at)
        current = db.execute(
            "SELECT event_id FROM events WHERE request_id=?", (request_id,)
        ).fetchone()
        if current:
            raise SyntheticStudyError("duplicate request ID rejected")
        language_row = db.execute(
            "SELECT study_language FROM participants WHERE learner_id=?",
            (ref,),
        ).fetchone()
        language = language_row["study_language"]
        if language not in LANGUAGES:
            raise SyntheticStudyError("unknown study display language")
        if self.operational:
            # The browser may have been closed for several days. An item
            # reopened after the 24h timing limit is safely re-exposed
            # without advancing the assessment. Tag that answer so analysts
            # can distinguish response time since reopening from continuous
            # on-screen response time. Do not silently mix those measures.
            render=db.execute(
                "SELECT resumed_after_idle FROM operational_rendered "
                "WHERE learner_id=? AND phase=?",(ref,phase),
            ).fetchone()
            if render is not None and render["resumed_after_idle"]>0:
                rule_tags=(rule_tags+";" if rule_tags else "")+"TIMING_RESTART_AFTER_24H_IDLE"
        # Content identifiers must distinguish what actually appeared in
        # English or French when the participant changes languages midway.
        if (language == "fr" and isinstance(content_id,str)
                and content_id.startswith(CONTENT_VERSION + "_")
                and not content_id.endswith("_fr")):
            content_id += "_fr"
        db.execute(
            """UPDATE learner_state SET updated_at=?,session_no=?,step=?,
               step_index=?,pending_recovery=?,state_json=? WHERE learner_id=?""",
            (iso(answered_at), state["session"], state["phase"],
             state["index"], state.get("pending_recovery"),
             dump(state), ref),
        )
        cur = db.execute(
            """INSERT INTO events(
                learner_id,session_no,request_id,shown_at,answered_at,
                response_time_ms,phase,block_index,mode,action_type,
                question_id,concept_id,bloom_level,options_shown,answer_given,
                is_correct,content_id,display_language,free_text,mastery_before,mastery_after,
                D_before,D_after,bloom_after,rule_tags,trigger,
                recovery_attempt,recovery_outcome
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (ref, state["session"], request_id, iso(shown_at),
             iso(answered_at), ms, phase, block_index, mode, action,
             question_id, concept, level, options_shown, choice,
             None if correct is None else int(correct),
             content_id, language, free_text, before, after, D_before, D_after,
             state["engine"]["bloom"][concept] if concept and state.get("engine") else None,
             rule_tags, trigger, recovery_attempt, recovery_outcome),
        )
        db.execute(
            "INSERT INTO state_history(event_id,learner_id,state_json) VALUES(?,?,?)",
            (cur.lastrowid, ref, dump(state)),
        )
        return cur.lastrowid

    def register(self, *, contact_email: str,
                 econ_course: bool, screening_answers: dict[str, str],
                 consent_version: str, consent_given: bool,
                 age: int | None, program: str, at: datetime,
                 consent_lang: str = "en",
                 open_data_consent: bool = False,
                 consent_at: datetime | None = None,
                 invitation_token: str | None = None) -> dict:
        """Eligible fictional candidates alone consume the A/B/C rotation."""
        if (consent_given is not True or not isinstance(consent_version, str)
                or not consent_version.strip()):
            raise SyntheticStudyError("explicit versioned consent required")
        eligible, score = self.bank.eligible(
            econ_course=econ_course,
            screening_answers=screening_answers,
        )
        if not eligible:
            return {"eligible": False, "screening_score": score,
                    "group_assigned": False, "synthetic_only": True}
        if not isinstance(contact_email, str) or not re.fullmatch(
                r"[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}",
                contact_email, flags=re.IGNORECASE,
        ) or len(contact_email) > 254:
            raise SyntheticStudyError("invalid contact email")
        if self.operational:
            if self.live_scope is not None:
                try:self.live_scope.category(contact_email)
                except ValueError as exc:raise SyntheticStudyError(str(exc)) from exc
            if contact_email.lower().endswith(".test"):
                raise SyntheticStudyError("operational intake cannot use test email")
            if (not isinstance(invitation_token,str) or len(invitation_token)<40
                    or len(invitation_token)>256 or not re.fullmatch(
                        r"[A-Za-z0-9_-]+",invitation_token)):
                raise SyntheticStudyError("verified invitation token required")
        elif not contact_email.lower().endswith(".test") or invitation_token is not None:
            raise SyntheticStudyError("only invented .test contacts in fictional mode")
        if age is not None and (
                type(age) is not int or not 18 <= age <= 120):
            raise SyntheticStudyError("invalid fictional age")
        if not isinstance(program, str) or len(program) > 160:
            raise SyntheticStudyError("invalid fictional academic program")
        if consent_lang not in ("en", "fr") or type(open_data_consent) is not bool:
            raise SyntheticStudyError("explicit consent language and optional choice required")
        if age is None or age > 99:
            raise SyntheticStudyError("fictional age must be between 18 and 99")
        if not isinstance(program, str) or not program.strip():
            raise SyntheticStudyError("academic program required")
        consent_clicked = iso(consent_at if consent_at is not None else at)
        now = iso(at)
        token = invitation_token if self.operational else secrets.token_urlsafe(40)
        with self._tx() as db:
            if db.execute(
                "SELECT closed_at FROM collection_status WHERE one=1"
            ).fetchone()["closed_at"] is not None:
                raise SyntheticStudyError("data collection is closed")
            if db.execute(
                "SELECT 1 FROM pii.contacts WHERE email=? COLLATE NOCASE",
                (contact_email,),
            ).fetchone():
                raise SyntheticStudyError(
                    "This email is already registered. Use the link sent to you by email."
                )
            if self.operational:
                invitation = db.execute(
                    "SELECT * FROM pii.invitations WHERE token_hash=?",
                    (hashlib.sha256(token.encode()).hexdigest(),),
                ).fetchone()
                if (not invitation or invitation["state"] != "screened"
                        or invitation["email"].casefold() != contact_email.casefold()
                        or invitation["consent_lang"] != consent_lang
                        or invitation["consent_at"] != consent_clicked
                        or invitation["optional"] != int(open_data_consent)
                        or invitation["answers_json"] != dump(screening_answers)
                        or invitation["expires_at"] < now):
                    raise SyntheticStudyError("invitation or consent is not verified")
            ordinal = (db.execute("SELECT COUNT(*) FROM participants").fetchone()[0]
                       + db.execute("SELECT COUNT(*) FROM deletion_log").fetchone()[0])
            prefix = "STUDY_P" if self.operational else "SYN_SUPERVISOR_P"
            ref = f"{prefix}{ordinal + 1:03d}"
            if self.live_block_randomization:
                from .supervisor_live_allocation import allocate
                try:
                    group = allocate(db, ordinal, now, limit=self.live_scope.enrollment_limit if self.live_scope is not None else 250)
                except ValueError as exc:
                    raise SyntheticStudyError(str(exc)) from exc
            else:
                # Refuse to silently return to rotation once this DB has used blocks.
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='live_randomization_policy'").fetchone():
                    raise SyntheticStudyError("randomization policy cannot be disabled after enrollment")
                group = GROUPS[ordinal % 3]
            db.execute(
                """INSERT INTO participants(
                   learner_id,grp,registered_at,consent_version,consent_at,
                   consent_lang,study_language,open_data_consent,
                   econ_course,screening_score,eligible,age,program,status,
                   missed_sessions,status_changed_at,config_version
                 ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (ref, group, now, consent_version, consent_clicked, consent_lang,
                 consent_lang, int(open_data_consent), int(econ_course), score, 1, age,
                 program, "active", 0, now, "supervisor_20261111_v1"),
            )
            from .supervisor_dec10_research_classification import record as _record_research_classification
            _record_research_classification(db, ref, contact_email, self.live_scope, 'main')
            db.execute(
                "INSERT INTO pii.contacts(learner_id,email,token_hash,token_created_at)"
                " VALUES(?,?,?,?)",
                (ref, contact_email,
                 hashlib.sha256(token.encode()).hexdigest(), now),
            )
            if self.operational:
                db.execute(
                    "UPDATE pii.invitations SET state='registered', learner_id=? "
                    "WHERE token_hash=?",
                    (ref,hashlib.sha256(token.encode()).hexdigest()),
                )
                provenance=db.execute(
                    "SELECT document_bundle_sha256,information_sha256,document_version "
                    "FROM pii.invitations WHERE token_hash=?",
                    (hashlib.sha256(token.encode()).hexdigest(),),
                ).fetchone()
                if provenance and provenance["document_bundle_sha256"]:
                    db.execute(
                        "INSERT INTO pii.consent_document_history VALUES(?,?,?,?,?)",
                        (ref,provenance["document_bundle_sha256"],
                         provenance["information_sha256"],
                         provenance["document_version"],now),
                    )
            for i, offset in enumerate((0, 4, 8), 1):
                db.execute(
                    "INSERT INTO sessions(learner_id,session_no,scheduled_for,"
                    "started_at,status) VALUES(?,?,?,?,?)",
                    (ref, i, iso(at + timedelta(days=offset)),
                     now if i == 1 else None,
                     "in_progress" if i == 1 else "scheduled"),
                )
            state = dict(phase="PRETEST", session=1, index=0,
                         pretest_answers={}, posttest_answers={},
                         engine=None, pending_recovery=None)
            db.execute(
                "INSERT INTO learner_state VALUES(?,?,?,?,?,?,?)",
                (ref,now,1,"PRETEST",0,None,dump(state)),
            )
            # Screen each scored screening item as an append-only event
            # without linking the actual email or revealing treatment.
            for i, item in enumerate(self.bank.forms["screening"]):
                self._append(
                    db, ref, state, request_id=f"{ref}_screen_{i:02d}",
                    shown_at=at, answered_at=at,
                    phase="SCREENING", action="QUESTION",
                    question_id=item.question_id,
                    concept=item.concept, level=item.level,
                    options_shown="ABCD",
                    choice=screening_answers[item.question_id],
                    correct=self.bank.grade(
                        item.question_id,
                        screening_answers[item.question_id],
                        form="screening",
                    ),
                )
        return {"eligible": True, "screening_score": score,
                "fictional_learner_id": ref,
                "fictional_private_token": token,
                "synthetic_only": True}

    def set_study_language(self, ref: str, token: str, language: str) -> None:
        """Persist display language without altering signed consent language."""
        if language not in LANGUAGES:
            raise SyntheticStudyError("language must be en or fr")
        with self._tx() as db:
            self._authenticated(db, ref, token)
            db.execute(
                "UPDATE participants SET study_language=? WHERE learner_id=?",
                (language, ref),
            )

    def progress(self, ref: str, token: str) -> dict:
        with self._tx() as db:
            self._authenticated(db, ref, token)
            state = self._state(db, ref)
            participant = db.execute(
                "SELECT study_language FROM participants WHERE learner_id=?",
                (ref,),
            ).fetchone()
        return {
            "phase": state["phase"], "session": state["session"],
            "index": state["index"], "study_language": participant["study_language"],
            "synthetic_only": True,
            "human_enrollment_authorized": False,
        }

    def next_item(self, ref: str, token: str):
        """No answer key, group, contact, token hash or private state is returned."""
        with self._tx() as db:
            self._authenticated(db, ref, token)
            state = self._state(db, ref)
            participant = db.execute(
                "SELECT study_language FROM participants WHERE learner_id=?",
                (ref,),
            ).fetchone()
            language = participant["study_language"]
        if state["phase"] in ("PRETEST", "POSTTEST"):
            form = state["phase"].lower()
            item = self.bank.forms[form][state["index"]]
            return dict(kind="question", phase=state["phase"],
                        **localize_public(item.public(), language=language),
                        synthetic_only=True)
        if state["phase"] == "QUIZ":
            engine = SupervisorTraceEngine.restore(state["engine"])
            step = engine.next_action()
            if step is None:
                return dict(kind="block_complete", synthetic_only=True)
            if step["qid"] != "—":
                item = self.bank.get(step["qid"], form="practice")
                public = localize_public(item.public(), language=language)
                options = public["options"]
                if step["action"] == "DROP_2":
                    distractor = next(k for k in "ABCD"
                                      if k != item.correct_answer)
                    options = {k: options[k]
                               for k in "ABCD"
                               if k in (distractor, item.correct_answer)}
                response = dict(kind="question" if step["action"] == "QUESTION"
                                else "recovery", action=step["action"],
                                question_id=item.question_id,
                                question_text=public["question_text"],
                                options=options, language=language,
                                synthetic_only=True)
                if step["action"] == "SOCRATIC_HINT":
                    response["resource"] = recovery_resource(
                        step["concept"], "SOCRATIC_HINT",
                        question_text=public["question_text"],
                        language=language,
                    )
                return response
            return dict(kind="recovery", action=step["action"],
                        content_status="REQUIRES_INDEPENDENT_REVIEW",
                        resource=recovery_resource(
                            step["concept"],step["action"],language=language,
                        ), language=language,
                        synthetic_only=True)
        return dict(kind=state["phase"].lower(), synthetic_only=True)

    def answer_assessment(self, ref: str, token: str, *,
                          request_id: str, item_id: str, choice: str,
                          shown_at: datetime, answered_at: datetime) -> dict:
        with self._tx() as db:
            self._authenticated(db, ref, token)
            state = self._state(db, ref)
            phase = state["phase"]
            if phase not in ("PRETEST", "POSTTEST"):
                raise SyntheticStudyError("independent assessment not active")
            form = phase.lower()
            item = self.bank.forms[form][state["index"]]
            if item.question_id != item_id:
                raise SyntheticStudyError("assessment item is not next in sequence")
            score = self.bank.grade(item_id, choice, form=form)
            state[form + "_answers"][item_id] = choice
            state["index"] += 1
            if state["index"] == 16:
                if phase == "PRETEST":
                    initial = self.bank.initialize_qmatrix(
                        state["pretest_answers"])
                    participant = db.execute(
                        "SELECT grp FROM participants WHERE learner_id=?", (ref,)
                    ).fetchone()
                    engine = SupervisorTraceEngine(participant["grp"], initial)
                    state["engine"] = engine.snapshot()
                    state["phase"] = "QUIZ"
                else:
                    state["phase"] = "SURVEY"
                state["index"] = 0
            self._append(
                db, ref, state, request_id=request_id,
                shown_at=shown_at, answered_at=answered_at,
                phase=phase, action="QUESTION", question_id=item_id,
                concept=item.concept, level=item.level,
                options_shown="ABCD", choice=choice, correct=score,
            )
        # Never return immediate correctness or assessment scores.
        return {"accepted": True, "synthetic_only": True}

    def answer_quiz(self, ref: str, token: str, *,
                    request_id: str, item_id: str | None, choice: str | None,
                    shown_at: datetime, answered_at: datetime,
                    free_text: list[str] | None = None) -> dict:
        with self._tx() as db:
            self._authenticated(db, ref, token)
            state = self._state(db, ref)
            if state["phase"] != "QUIZ":
                raise SyntheticStudyError("adaptive block not active")
            engine = SupervisorTraceEngine.restore(state["engine"])
            step = engine.next_action()
            if step is None or step["qid"] != (item_id or "—"):
                raise SyntheticStudyError("the pending step must be completed in order")
            concept = step["concept"]
            before, D_before = engine.mastery[concept], engine.degradation
            action = step["action"]
            # Optional for old deterministic fixture calls. Browser Socratic
            # re-attempts send two non-empty typed reflections, which are
            # stored together in the existing free_text audit field.
            if free_text is not None and (
                action != "SOCRATIC_HINT" or type(free_text) is not list
                or len(free_text) != 2 or any(
                    type(s) is not str or not 1 <= len(s.strip()) <= 500
                    for s in free_text
                )
            ):
                raise SyntheticStudyError(
                    "only a Socratic re-attempt accepts two brief reflections"
                )
            saved_reflection = dump([s.strip() for s in free_text]) if free_text is not None else None
            if action in ("QUESTION", "DROP_2", "SOCRATIC_HINT"):
                if type(choice) is not str or choice not in "ABCD":
                    raise SyntheticStudyError("A/B/C/D answer required")
                correct = self.bank.grade(item_id, choice, form="practice")
                if action == "DROP_2":
                    item = self.bank.get(item_id, form="practice")
                    distractor = next(k for k in "ABCD"
                                      if k != item.correct_answer)
                    if choice not in (item.correct_answer, distractor):
                        raise SyntheticStudyError("DROP_2 accepts exactly two shown options")
                scripted = "correct" if correct else "wrong"
                options_shown = (
                    "".join(k for k in "ABCD"
                            if k in (self.bank.get(item_id, form="practice").correct_answer,
                                     next(t for t in "ABCD" if t != self.bank.get(item_id, form="practice").correct_answer)))
                    if action == "DROP_2" else "ABCD"
                )
            else:
                if choice is not None:
                    raise SyntheticStudyError("reading step takes no scored answer")
                correct = None
                scripted = ""
                options_shown = ""
            number = engine.question_in_session + (action == "QUESTION")
            completed_step = engine.submit(scripted)
            state["engine"] = engine.snapshot()
            state["index"] = engine.question_in_session
            state["pending_recovery"] = (
                engine.pending[0]["action"] if engine.pending else None)
            if engine.next_action() is None:
                state["phase"] = "POSTTEST" if state["session"] == 3 else "SURVEY"
                state["index"] = 0
            self._append(
                db, ref, state, request_id=request_id,
                shown_at=shown_at, answered_at=answered_at,
                phase="QUIZ", action=action,
                question_id=None if step["qid"] == "—" else item_id,
                concept=concept, level=step["level"],
                mode=step["mode"],
                block_index=number if action == "QUESTION" else None,
                options_shown=options_shown,
                choice=choice, correct=correct, before=before,
                after=engine.mastery[concept], D_before=D_before,
                D_after=engine.degradation,
                rule_tags=completed_step.get("rule_tags", ""),
                trigger=completed_step.get("trigger", ""),
                recovery_attempt=completed_step.get("recovery_attempt", ""),
                recovery_outcome=completed_step.get("recovery_outcome", ""),
                content_id=(
                    f"{CONTENT_VERSION}_{concept}_{action}"
                    if action in ("CONCEPT_SUMMARY", "WORKED_EXAMPLE", "SOCRATIC_HINT")
                    else None
                ),
                free_text=saved_reflection,
            )
        # Practice and graded recovery only: reveal correctness AFTER the
        # response is committed, without exposing any question answer key.
        # Independent pretest/posttest and screening remain feedback-blind.
        return {"accepted": True, "synthetic_only": True,
                "previous_correct": correct if correct is not None else None,
                "feedback_phase": "QUIZ"}

    def submit_survey(self, ref: str, token: str, *,
                      values: tuple[int, int, int, int, int, int],
                      time_ms: int, request_id: str, at: datetime) -> dict:
        if (len(values) != 6 or any(
                type(v) is not int or not 1 <= v <= 7 for v in values)
                or type(time_ms) is not int or time_ms < 0):
            raise SyntheticStudyError("six validated 1..7 fatigue responses required")
        with self._tx() as db:
            self._authenticated(db, ref, token)
            state = self._state(db, ref)
            if state["phase"] != "SURVEY":
                raise SyntheticStudyError("fatigue survey is not due")
            session = state["session"]
            db.execute(
                "INSERT INTO surveys VALUES(?,?,?,?,?,?,?,?,?,?)",
                (ref, session, iso(at), *values, time_ms),
            )
            db.execute(
                "UPDATE sessions SET ended_at=?,status='completed' "
                "WHERE learner_id=? AND session_no=?",
                (iso(at), ref, session),
            )
            if session < 3:
                # A learner may pause a quiz or finish a visit late. The
                # original D0/D4/D8 dates cannot force the next visit to
                # start less than three full days after the preceding one
                # actually finished. Respect an existing later approved
                # schedule; only move earlier scheduled visits forward.
                next_session=db.execute(
                    "SELECT scheduled_for,status FROM sessions "
                    "WHERE learner_id=? AND session_no=?",
                    (ref,session+1),
                ).fetchone()
                if (next_session is None or next_session["status"]!="scheduled"):
                    raise SyntheticStudyError("upcoming session not available")
                interval=_dec09_session_interval(self, timedelta(days=3))
                earliest=at + interval
                planned=datetime.fromisoformat(next_session["scheduled_for"])
                if planned < earliest or (
                    interval != timedelta(days=3) and planned > earliest
                ):
                    db.execute(
                        "UPDATE sessions SET scheduled_for=? "
                        "WHERE learner_id=? AND session_no=? AND status='scheduled'",
                        (iso(earliest),ref,session+1),
                    )
                    # Old pending messages refer to superseded dates and
                    # must not be sent. Retain sent records for private audit.
                    db.execute(
                        "DELETE FROM pii.reminder_outbox "
                        "WHERE learner_id=? AND session_no=? "
                        "AND status='pending' AND scheduled_for!=?",
                        (ref,session+1,iso(earliest)),
                    )
            if session == 3:
                state["phase"] = "DONE"
                db.execute(
                    "UPDATE participants SET status='completed',"
                    "status_changed_at=? WHERE learner_id=?",
                    (iso(at), ref),
                )
            else:
                state["phase"] = "WAITING_NEXT_SESSION"
                state["index"] = 0
            self._append(
                db, ref, state, request_id=request_id,
                shown_at=at - timedelta(milliseconds=time_ms),
                answered_at=at, phase="SURVEY",
                action="SURVEY", content_id="SIX_ITEM_NASA_TLX_UNREVIEWED",
            )
        return {"accepted": True, "session_completed": session,
                "synthetic_only": True}

    def open_next_session(self, ref: str, token: str, at: datetime, *, staging_preview: bool = False):
        with self._tx() as db:
            self._authenticated(db, ref, token)
            state = self._state(db, ref)
            if state["phase"] != "WAITING_NEXT_SESSION":
                raise SyntheticStudyError("next session is not scheduled")
            next_n = state["session"] + 1
            next_session = db.execute(
                "SELECT scheduled_for,status FROM sessions "
                "WHERE learner_id=? AND session_no=?",
                (ref, next_n),
            ).fetchone()
            if not next_session or next_session["status"] != "scheduled":
                raise SyntheticStudyError("next visit not scheduled")
            preview_early = iso(at) < next_session["scheduled_for"]
            if preview_early:
                if not (staging_preview is True and self.operational):
                    raise SyntheticStudyError("next session date has not arrived")
                # Only explicitly invited reserved fictional test identities
                # may bypass the schedule in the STAGING reviewer route.
                identity = db.execute(
                    "SELECT email FROM pii.contacts WHERE learner_id=?",
                    (ref,),
                ).fetchone()
                allowed_fictional = (identity is not None and
                                     identity["email"].lower().endswith(".example"))
                allowed_private_qa = (identity is not None and
                    identity["email"].casefold() in self._qa_early_preview_emails)
                if not (allowed_fictional or allowed_private_qa):
                    raise SyntheticStudyError("review-only QA contact required")
                updated = db.execute(
                    "UPDATE sessions SET scheduled_for=? "
                    "WHERE learner_id=? AND session_no=? AND status='scheduled'",
                    (iso(at), ref, next_n),
                )
                if updated.rowcount != 1:
                    raise SyntheticStudyError("next visit changed during review")
            engine = SupervisorTraceEngine.restore(state["engine"])
            engine.new_session(next_n)
            state.update(
                phase="QUIZ", session=next_n, index=0,
                engine=engine.snapshot(), pending_recovery=None,
            )
            db.execute(
                "UPDATE learner_state SET session_no=?,step='QUIZ',step_index=0,"
                "pending_recovery=NULL,updated_at=?,state_json=? WHERE learner_id=?",
                (next_n,iso(at),dump(state),ref),
            )
            db.execute(
                "UPDATE sessions SET status='in_progress',started_at=? "
                "WHERE learner_id=? AND session_no=?",
                (iso(at),ref,next_n),
            )
        return {"session_started": next_n, "synthetic_only": True,
                "staging_preview_advance": bool(preview_early)}

    def mark_missed(self, ref: str, token: str, *,
                    at: datetime, reschedule_for: datetime | None):
        """Two missed visits remove the learner. A retry must be <=48h away."""
        with self._tx() as db:
            self._authenticated(db,ref,token)
            state = self._state(db,ref)
            if state["phase"] != "WAITING_NEXT_SESSION":
                raise SyntheticStudyError("only upcoming sessions may be missed")
            n = state["session"] + 1
            row = db.execute(
                "SELECT missed_sessions FROM participants WHERE learner_id=?",
                (ref,),
            ).fetchone()
            misses = row["missed_sessions"] + 1
            db.execute(
                "UPDATE participants SET missed_sessions=?,status=?,"
                "status_changed_at=? WHERE learner_id=?",
                (misses,"removed" if misses >= 2 else "active",iso(at),ref),
            )
            if misses < 2:
                if (reschedule_for is None or
                        not timedelta(0) <= (
                            datetime.fromisoformat(iso(reschedule_for)) -
                            datetime.fromisoformat(iso(at))) <= timedelta(days=2)):
                    raise SyntheticStudyError("reschedule must occur within two days")
                db.execute(
                    "UPDATE sessions SET scheduled_for=?,status='scheduled' "
                    "WHERE learner_id=? AND session_no=?",
                    (iso(reschedule_for),ref,n),
                )
            else:
                db.execute(
                    "UPDATE sessions SET status='missed' "
                    "WHERE learner_id=? AND session_no=?",
                    (ref,n),
                )
                db.execute(
                    "UPDATE pii.contacts SET token_hash=? WHERE learner_id=?",
                    (hashlib.sha256(secrets.token_bytes(48)).hexdigest(), ref),
                )
        return {"missed_count": misses,
                "removed": misses >= 2, "synthetic_only": True}

    def export_anonymous_events(self, *, ref: str, token: str) -> list[dict]:
        """Caller-authenticated synthetic data; never join personal contacts."""
        with self._tx() as db:
            self._authenticated(db,ref,token)
            return [
                dict(row) for row in db.execute(
                    "SELECT * FROM events WHERE learner_id=? ORDER BY event_id",
                    (ref,),
                )
            ]


    def log_screening_exclusion(self, score: int, *, at: datetime) -> None:
        """Anonymously record only an excluded 6..8 score and its time."""
        if type(score) is not int or not 6 <= score <= 8:
            raise SyntheticStudyError("only excluded screening results can be logged")
        with self._tx() as db:
            if db.execute(
                "SELECT closed_at FROM collection_status WHERE one=1"
            ).fetchone()["closed_at"] is not None:
                raise SyntheticStudyError("data collection is closed")
            db.execute(
                "INSERT INTO screening_log(timestamp,score,eligible) VALUES(?,?,0)",
                (iso(at),score),
            )

    def withdraw(self, ref: str, token: str, *,
                 delete: bool, at: datetime, channel: str = "website") -> dict:
        """Atomic fictional erasure or stop/keep; no external mail delivery.

        The confirmation address is for the isolated trusted preview worker
        only. No real send is performed, and a real verified sender is a
        separate deployment gate.
        """
        if type(delete) is not bool or channel not in ("website","email"):
            raise SyntheticStudyError("explicit withdrawal and channel required")
        with self._tx() as db:
            self._authenticated(db,ref,token)
            row=db.execute(
                "SELECT email FROM pii.contacts WHERE learner_id=?",(ref,)
            ).fetchone()
            if row is None or (not self.operational and
                               not row["email"].lower().endswith(".test")):
                raise SyntheticStudyError("only fictional contact confirmation allowed")
            recipient=row["email"]
            if delete:
                db.execute("INSERT INTO erasure_authorization(one) VALUES(1)")
                try:
                    if self.operational:
                        db.execute("DELETE FROM pii.invitations WHERE learner_id=?",
                                   (ref,))
                        db.execute("DELETE FROM pii.consent_document_history WHERE learner_id=?",
                                   (ref,))
                        db.execute("DELETE FROM pii.reminder_outbox WHERE learner_id=?",
                                   (ref,))
                        db.execute("DELETE FROM operational_rendered WHERE learner_id=?",
                                   (ref,))
                    for name in ("state_history","events","surveys",
                                 "learner_state","sessions"):
                        db.execute(f"DELETE FROM {name} WHERE learner_id=?",(ref,))
                    db.execute("DELETE FROM pii.contacts WHERE learner_id=?",(ref,))
                    db.execute("DELETE FROM participants WHERE learner_id=?",(ref,))
                finally:
                    db.execute("DELETE FROM erasure_authorization")
                db.execute(
                    "INSERT INTO deletion_log(learner_id,deleted_at,channel) "
                    "VALUES(?,?,?)",(ref,iso(at),channel),
                )
            else:
                db.execute(
                    "UPDATE participants SET status='withdrawn',"
                    "status_changed_at=? WHERE learner_id=?",(iso(at),ref),
                )
                if self.operational:
                    db.execute("DELETE FROM pii.invitations WHERE learner_id=?",
                               (ref,))
                    db.execute("DELETE FROM pii.reminder_outbox WHERE learner_id=?",
                               (ref,))
                    db.execute("DELETE FROM operational_rendered WHERE learner_id=?",
                               (ref,))
                db.execute(
                    "UPDATE pii.contacts SET token_hash=? WHERE learner_id=?",
                    (hashlib.sha256(secrets.token_bytes(48)).hexdigest(),ref),
                )
        return {
            "withdrawn":True, "data_deleted":delete,
            "fictional_confirmation_recipient":recipient,
            "real_email_sent":False,"synthetic_only":True,
        }

    def offline_admin_withdraw(self, ref: str, *, delete: bool,
                               at: datetime, channel: str = "email") -> dict:
        """Offline request after independently verified owner identity.

        Staff must separately verify the sender and record institutional
        authorization. Never expose this method as a public HTTP route.
        """
        self._ref(ref)
        if type(delete) is not bool or channel != "email":
            raise SyntheticStudyError("offline email-forwarded withdrawal required")
        with self._tx() as db:
            row=db.execute(
                "SELECT email FROM pii.contacts WHERE learner_id=?",(ref,)
            ).fetchone()
            if row is None or (not self.operational and
                               not row["email"].lower().endswith(".test")):
                raise SyntheticStudyError("fictional contact record required")
            recipient=row["email"]
            status=db.execute(
                "SELECT status FROM participants WHERE learner_id=?",(ref,)
            ).fetchone()
            if status is None or status["status"] in ("withdrawn","removed"):
                raise SyntheticStudyError("already inactive")
            if delete:
                db.execute("INSERT INTO erasure_authorization(one) VALUES(1)")
                try:
                    if self.operational:
                        db.execute("DELETE FROM pii.invitations WHERE learner_id=?",
                                   (ref,))
                        db.execute("DELETE FROM pii.consent_document_history WHERE learner_id=?",
                                   (ref,))
                        db.execute("DELETE FROM pii.reminder_outbox WHERE learner_id=?",
                                   (ref,))
                        db.execute("DELETE FROM operational_rendered WHERE learner_id=?",
                                   (ref,))
                    for name in ("state_history","events","surveys",
                                 "learner_state","sessions"):
                        db.execute(f"DELETE FROM {name} WHERE learner_id=?",(ref,))
                    db.execute("DELETE FROM pii.contacts WHERE learner_id=?",(ref,))
                    db.execute("DELETE FROM participants WHERE learner_id=?",(ref,))
                finally:
                    db.execute("DELETE FROM erasure_authorization")
                db.execute(
                    "INSERT INTO deletion_log(learner_id,deleted_at,channel) "
                    "VALUES(?,?,?)",(ref,iso(at),channel),
                )
            else:
                db.execute(
                    "UPDATE participants SET status='withdrawn',status_changed_at=? "
                    "WHERE learner_id=?",(iso(at),ref),
                )
                if self.operational:
                    db.execute("DELETE FROM pii.invitations WHERE learner_id=?",
                               (ref,))
                    db.execute("DELETE FROM pii.reminder_outbox WHERE learner_id=?",
                               (ref,))
                    db.execute("DELETE FROM operational_rendered WHERE learner_id=?",
                               (ref,))
                db.execute(
                    "UPDATE pii.contacts SET token_hash=? WHERE learner_id=?",
                    (hashlib.sha256(secrets.token_bytes(48)).hexdigest(),ref),
                )
        return {"withdrawn":True,"data_deleted":delete,
                "fictional_confirmation_recipient":recipient,
                "real_email_sent":False,"synthetic_only":True}

    def points_export(self) -> list[dict]:
        """Operator-only local export; no participant-facing HTTP endpoint."""
        with self._tx() as db:
            rows=db.execute(
                "SELECT p.learner_id,c.email,p.status_changed_at "
                "FROM participants p JOIN pii.contacts c "
                "ON p.learner_id=c.learner_id "
                "WHERE p.status='completed' ORDER BY p.learner_id",
            ).fetchall()
            from .supervisor_dec10_research_classification import classification
            result=[]
            for r in rows:
                labels=classification(db,r["learner_id"])
                if labels is not None and labels["include_in_primary_analysis"] is not True:
                    continue
                if self.operational or r["email"].lower().endswith(".test"):
                    result.append({"email":r["email"],"completed_at":r["status_changed_at"]})
            return result

    def close_collection(self) -> dict:
        """Wipe fictional PII; separate backup purge must be verified."""
        with self._tx() as db:
            row=db.execute(
                "SELECT closed_at FROM collection_status WHERE one=1"
            ).fetchone()
            if row["closed_at"] is not None:
                raise SyntheticStudyError("data collection already closed")
            if self.operational:
                active=db.execute(
                    "SELECT COUNT(*) FROM participants WHERE status='active'"
                ).fetchone()[0]
                if active:
                    raise SyntheticStudyError(
                        "cannot purge operational contacts while learners remain active"
                    )
            count=db.execute("SELECT COUNT(*) FROM pii.contacts").fetchone()[0]
            db.execute("DELETE FROM pii.contacts")
            if self.operational:
                db.execute("DELETE FROM pii.invitations")
                db.execute("DELETE FROM pii.reminder_outbox")
            db.execute(
                "UPDATE collection_status SET closed_at=? WHERE one=1",
                (datetime.now(timezone.utc).isoformat(),),
            )
        return {"fictional_contacts_deleted":count,
                "research_preserved":True,"backups_deleted":False,
                "synthetic_only":True}
