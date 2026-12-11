"""LIVE-only bilingual notices. No mail on import. Existing visit policy unchanged."""
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
import hmac
import os
import re
import stat

PREFIX = 'AIvancity recherche quiz : '
FR = ('Merci de votre inscription et de votre participation à notre recherche pour améliorer les pratiques pédagogiques à aivancity. '
      'Les séances sont volontairement espacées de quelques jours. '
      'Vous pouvez arrêter sans sanction. Vos résultats et votre participation sont sans incidence sur vos notes. Vos coordonnées et résultats sont confidentiels ; les données de recherche sont pseudonymisées et accessibles uniquement aux personnes habilitées. '
      'Merci de ne pas utiliser d’IA générative afin de ne pas fausser les résultats. Prenez le temps de lire les questions : aucune limite de réponse chronométrée, mais respectez le calendrier. Amusez-vous et ne partagez jamais votre lien personnel.')
EN = ('Thank you for enrolling and participating in our research to improve educational practices at aivancity. '
      'Sessions are deliberately spaced several days apart. '
      'You may stop without penalty. Your participation and scores do not affect academic grades. Contact details and scores are confidential; research data are pseudonymized and restricted to authorized personnel. '
      'Please do not use generative AI, as it could bias the results. Take your time reading each question: there is no timed response limit, but follow the study schedule. Enjoy the experiment and never share your private link.')


def progress(db, ref):
    n = dict(db.execute("SELECT phase,COUNT(*) FROM events WHERE learner_id=? AND action_type='QUESTION' AND phase IN ('PRETEST','QUIZ','POSTTEST') GROUP BY phase", (ref,)))
    counts = [n.get('PRETEST',0),n.get('QUIZ',0),n.get('POSTTEST',0),db.execute('SELECT COUNT(*) FROM surveys WHERE learner_id=?',(ref,)).fetchone()[0]]
    if any(not 0<=x<=cap for x,cap in zip(counts,(16,55,16,3))):
        raise ValueError('inconsistent progress counts')
    return round(100*sum(counts)/90,1)


def validate_link(link, host):
    from .supervisor_dec09_notification_context import demo_notification_host_allowed as _dec09_demo_host_allowed
    if not isinstance(host,str) or not re.fullmatch(r'[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}',host) or (('demo' in host) and not _dec09_demo_host_allowed(link, host)):
        raise ValueError('approved canonical host required')
    if not isinstance(link,str) or not link.startswith('https://'+host+'/study/#invite='):
        raise ValueError('invalid private link')
    token=link.split('#invite=',1)[1]
    if not re.fullmatch(r'[A-Za-z0-9_-]{32,256}',token):
        raise ValueError('invalid private capability')
    return sha256(token.encode('ascii')).hexdigest()


def notice(kind, *, session, percent, link, host, scheduled=None, email=None):
    validate_link(link,host)
    if type(session) is not int or session not in (1,2,3) or type(percent) not in (int,float) or not 0<=percent<=100:
        raise ValueError('invalid session/progress')
    from .supervisor_live_scope import internal, REWARD_FR, REWARD_EN, DPO
    fr,en=FR,EN
    if email is not None and internal(email):
        fr+=' '+REWARD_FR
        en+=' '+REWARD_EN
    fr+=' Pour vos droits : '+DPO+'.'
    en+=' For your rights: '+DPO+'.'

    if kind=='invitation':
        if percent!=0 or session!=1: raise ValueError('invitation must be unclaimed')
        subject='Invitation / Invitation'
        title_fr='Merci de votre intérêt. Lisez la notice avant de décider de participer.'
        title_en='Thank you for your interest. Read the information sheet before deciding to participate.'
        fr=fr.replace('Merci de votre inscription et de votre participation','Merci de votre intérêt')
        en=en.replace('Thank you for enrolling and participating','Thank you for your interest')
    elif kind in ('completion','visit'):
        if session not in (2,3) or not isinstance(scheduled,datetime) or scheduled.utcoffset() is None: raise ValueError('scheduled visit required')
        date=scheduled.astimezone(ZoneInfo('Europe/Paris'))
        subject=f'Séance {session} / Session {session}' if kind=='completion' else f'Séance {session} : rappel / Reminder'
        title_fr=(f'Merci d’avoir terminé la séance {session-1}. ' if kind=='completion' else '')+f'La séance {session} ouvrira le {date:%d/%m/%Y à %H:%M} (Paris).'
        title_en=(f'Thank you for completing session {session-1}. ' if kind=='completion' else '')+f'Session {session} opens on {date:%d/%m/%Y at %H:%M} (Paris).'
    elif kind=='idle':
        subject=f'Séance {session} : reprise / Resume'
        title_fr=f'Vous pouvez reprendre votre séance {session} là où vous vous êtes arrêté(e).'
        title_en=f'You can resume session {session} where you left off.'
    elif kind=='final':
        if session!=3 or percent!=100: raise ValueError('final notice requires completion')
        subject='Étude terminée / Study complete'
        title_fr='Merci d’avoir terminé les trois séances !'
        title_en='Thank you for completing all three sessions!'
    else: raise ValueError('unknown notice')
    return PREFIX+subject, f'{title_fr}\nProgression : {percent:g} %\n\n{fr}\n\nLien privé : {link}\n\n--- ENGLISH ---\n\n{title_en}\nCompletion: {percent:g}%\n\n{en}\n\nPrivate link: {link}'


def private_link(ledger, *, email, host, digest):
    """Original credential only, never reissue. Candidate file must be 0600.
    Caller must independently match current registered invitation and contact.
    """
    candidates=[c for c in ledger.candidates() if c['email'].casefold()==email.casefold()]
    if len(candidates)!=1 or not candidates[0]['approved_for_invitation'] or candidates[0]['invitation_status']!='accepted':
        raise ValueError('no accepted invitation for participant')
    cid=candidates[0]['candidate_id']
    if type(cid) is not int or cid<1: raise ValueError('invalid candidate reference')
    path=ledger.file.parent/f'candidate-invite-{cid:06d}.txt'
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode)!=0o600 or info.st_uid!=os.geteuid() or info.st_size>2048:
            raise ValueError('unsafe private invitation file')
        raw=os.read(fd,2049).decode('utf-8')
    finally: os.close(fd)
    if not raw.endswith('\n') or raw.count('\n')!=1: raise ValueError('invalid private file')
    link=raw[:-1]
    if not hmac.compare_digest(validate_link(link,host),digest): raise ValueError('private link no longer matches registered token')
    return link


def identity(db, ref):
    row=db.execute("SELECT p.status,l.step,l.session_no,c.email,c.token_hash FROM participants p JOIN learner_state l USING(learner_id) JOIN pii.contacts c USING(learner_id) JOIN pii.invitations i ON i.learner_id=p.learner_id AND i.token_hash=c.token_hash AND i.email=c.email COLLATE NOCASE WHERE p.learner_id=? AND i.state='registered' AND p.status IN ('active','completed')",(ref,)).fetchone()
    if row is None: raise ValueError('no active registered contact')
    return row


def registered_message(store,ledger,*,ref,email,host,kind,session,scheduled=None):
    """Used by existing reminders; recheck current stage immediately before send."""
    with store._tx() as db:
        row=identity(db,ref)
        if row['status']!='active' or row['email'].casefold()!=email.casefold():raise ValueError('contact no longer eligible')
        if kind=='idle' and (row['step'] not in ('PRETEST','QUIZ','POSTTEST','SURVEY') or row['session_no']!=session):raise ValueError('inactivity reminder no longer due')
        if kind=='visit':
            plan=db.execute('SELECT scheduled_for,status FROM sessions WHERE learner_id=? AND session_no=?',(ref,session)).fetchone()
            if row['step']!='WAITING_NEXT_SESSION' or row['session_no']!=session-1 or not plan or plan['status']!='scheduled' or datetime.fromisoformat(plan['scheduled_for'])!=scheduled:raise ValueError('visit reminder no longer due')
        pc=progress(db,ref);digest=row['token_hash']
    link=private_link(ledger,email=email,host=host,digest=digest)
    return notice(kind,session=session,percent=pc,link=link,host=host,scheduled=scheduled,email=email)


def ensure_schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS pii.session_completion_notices(learner_id TEXT NOT NULL, session_no INTEGER NOT NULL CHECK(session_no IN (1,2,3)), ended_at TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('dispatching','accepted','uncertain')), PRIMARY KEY(learner_id,session_no))")
    # Keep only minimal receipt status; revoke/erase with contact lifecycle.
    db.execute('CREATE TRIGGER IF NOT EXISTS pii.completion_notice_contact_deleted AFTER DELETE ON contacts BEGIN DELETE FROM session_completion_notices WHERE learner_id=OLD.learner_id; END')
    db.execute('CREATE TRIGGER IF NOT EXISTS pii.completion_notice_contact_rotated AFTER UPDATE OF token_hash ON contacts WHEN OLD.token_hash!=NEW.token_hash BEGIN DELETE FROM session_completion_notices WHERE learner_id=OLD.learner_id; END')


def receipt_state(db,ref,session):
    if not db.execute("SELECT 1 FROM pii.sqlite_master WHERE type='table' AND name='session_completion_notices'").fetchone():return 'pending'
    row=db.execute('SELECT state FROM pii.session_completion_notices WHERE learner_id=? AND session_no=?',(ref,session)).fetchone()
    return row[0] if row else 'pending'


def _eligible(db,ref):
    row=identity(db,ref);session=row['session_no'];phase=row['step']
    if (row['status'],phase)==('active','WAITING_NEXT_SESSION') and session in (1,2):
        plan=db.execute('SELECT scheduled_for,status FROM sessions WHERE learner_id=? AND session_no=?',(ref,session+1)).fetchone()
        if not plan or plan['status']!='scheduled':raise ValueError('next visit unavailable')
        kind='completion';scheduled=datetime.fromisoformat(plan['scheduled_for'])
    elif (row['status'],phase,session)==('completed','DONE',3):kind='final';scheduled=None
    else:raise ValueError('completion notice no longer due')
    visit=db.execute('SELECT ended_at,status FROM sessions WHERE learner_id=? AND session_no=?',(ref,session)).fetchone()
    if not visit or visit['status']!='completed' or not visit['ended_at']:raise ValueError('session not completed')
    return row,session,kind,scheduled,visit['ended_at']


def reconcile_completion(store, ledger, *, host, at, send):
    """Hourly LIVE-only worker. send is an already verified MailRoute.send.
    No retries for dispatching/uncertain sends. Never hold a DB lock during mail.
    Does not alter schedules or extend eligibility. A crash may require manual
    reconciliation. A withdrawal concurrent with an in-flight send cannot recall it.
    """
    if not store.live_block_randomization or at.utcoffset() is None or not callable(send):raise ValueError('verified LIVE worker required')
    out=dict(accepted=0,uncertain=0,unavailable=0)
    with store._tx() as db:
        ensure_schema(db)
        if db.execute('SELECT closed_at FROM collection_status WHERE one=1').fetchone()[0] is not None:return out
        refs=[r[0] for r in db.execute("SELECT p.learner_id FROM participants p JOIN learner_state l USING(learner_id) WHERE (p.status='active' AND l.step='WAITING_NEXT_SESSION') OR (p.status='completed' AND l.step='DONE')")]
    for ref in refs:
        try:
            with store._tx() as db:
                row,session,kind,scheduled,ended=_eligible(db,ref)
                if receipt_state(db,ref,session)!='pending':continue
                if datetime.fromisoformat(ended)>at or (scheduled and scheduled<=at):continue # stale notice
                email=row['email'];digest=row['token_hash'];pc=progress(db,ref)
            link=private_link(ledger,email=email,host=host,digest=digest)
            subject,body=notice(kind,session=session+1 if kind=='completion' else 3,percent=pc,link=link,host=host,scheduled=scheduled,email=email)
            with store._tx() as db:
                if db.execute('SELECT closed_at FROM collection_status WHERE one=1').fetchone()[0] is not None:continue
                row2,s2,k2,scheduled2,ended2=_eligible(db,ref)
                if (row2['token_hash'],s2,k2,scheduled2,ended2)!=(digest,session,kind,scheduled,ended):continue
                if receipt_state(db,ref,session)!='pending':continue
                db.execute("INSERT INTO pii.session_completion_notices VALUES(?,?,?,'dispatching')",(ref,session,ended))
        except (ValueError,OSError):
            out['unavailable']+=1;continue
        # Stable journal key does not contain recipient or token.
        key='study-completion:'+sha256(f'{ref}:{session}:{ended}'.encode()).hexdigest()
        try:
            send(to=email,subject=subject,body=body,delivery_key=key)
        except Exception:
            state='uncertain'
        else:state='accepted'
        with store._tx() as db:
            db.execute("UPDATE pii.session_completion_notices SET state=? WHERE learner_id=? AND session_no=? AND ended_at=? AND state='dispatching'",(state,ref,session,ended))
        out[state]+=1
    return out
