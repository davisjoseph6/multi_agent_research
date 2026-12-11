"""Native demo assembly. Not LIVE authorization; no network on import.
The caller must supply existing approved originals and a validated program list.
Only the public questionnaire/study paths and a private control app are exposed.
"""
from datetime import datetime, timezone
from pathlib import Path
from .supervisor_dec09_demo_scope import DemoScope, create_demo_scope
from .supervisor_dec09_demo_mail import HOST, DemoRecipientRoute, validate_realm


def _bound(obj, scope):
    if obj is None:
        return
    if not any(getattr(obj, name, None) is scope for name in ('live_scope','scope')):
        raise ValueError('native component does not share the demo scope')
    # The ledger does not retain its constructor directory under the same
    # names as the store. Its native constructor now validates and records it.
    from .supervisor_recruitment import RecruitmentLedger
    if type(obj) is RecruitmentLedger:
        root = getattr(obj, '_dec09_demo_root', None)
    else:
        root = getattr(obj, 'folder', None)
    if root is None:
        raise ValueError('native component root is not bound')
    scope.bind_root(root)


def enable_demo(scope, *, store=None, ledger=None, sender=None, host=None, live=False):
    if scope is None:
        return False
    if type(scope) is not DemoScope or live:
        raise ValueError('explicit isolated demo scope required; not LIVE')
    if host not in (HOST, 'localhost'):
        raise ValueError('wrong demo component hostname')
    if store is None and ledger is None:
        raise ValueError('no bound demo component')
    _bound(store, scope)
    _bound(ledger, scope)
    if sender is not None and type(sender) is not DemoRecipientRoute:
        raise ValueError('restricted demo mail route required')
    return True



def require_demo_outbound(scope, *, store, ledger, dispatcher, sender, host, proxy, public):
    # Authorize only matching demo outbound objects, never general LIVE.
    from .supervisor_recruitment_dispatch import InvitationDispatcher
    if not ((host == HOST and proxy is True and public is True) or
            (host == 'localhost' and proxy is False and public is False)):
        raise ValueError('wrong demo recruitment surface')
    if not enable_demo(scope, store=store, ledger=ledger, sender=sender, host=host):
        raise ValueError('explicit demo capability required')
    if store is None or ledger is None or type(dispatcher) is not InvitationDispatcher:
        raise ValueError('native bound demo dispatcher required')
    if dispatcher._dec09_demo_enabled is not True:
        raise ValueError('validated demo dispatcher required')
    binding=dispatcher._dec09_demo_binding
    if not isinstance(binding,tuple) or len(binding)!=5:
        raise ValueError('missing demo dispatcher binding')
    bound_scope,bound_store,bound_ledger,bound_route,bound_host=binding
    if (bound_scope is not scope or bound_store is not store or
            bound_ledger is not ledger or bound_host != HOST or
            type(bound_route) is not DemoRecipientRoute or
            (sender is not None and sender is not bound_route)):
        raise ValueError('demo dispatcher/store/ledger/mail binding mismatch')
    return True


def restrict_http(app, surface):
    from flask import abort, request
    def _dec09_http_boundary():
        path = request.path
        if surface == 'public':
            if not (path.startswith('/interest/') or path.startswith('/study/')):
                abort(404)
        elif surface == 'recruitment':
            if path not in ('/interest/school', '/interest/privacy/en',
                    '/interest/privacy/fr', '/interest/app.js',
                    '/interest/app.css', '/interest/api/apply'):
                abort(404)
        elif surface == 'study':
            if not path.startswith('/study/'):
                abort(404)
        elif surface == 'control':
            if not path.startswith('/control/'):
                abort(404)
        else:
            abort(404)
        if path.startswith('/control/api/research-export') or path == '/study/api/staging-next-session':
            abort(404)
    app.before_request_funcs.setdefault(None,[]).insert(0,_dec09_http_boundary)
    return app


def assemble(*, root, bank, programs, document_bundle, privacy_notices, route, rate_secret):
    """Construct the actual native apps against a single isolated state root.
    No mail is sent by this factory. Control must be bound to loopback only.
    The caller must validate original documents, not supply pending review drafts.
    """
    from .supervisor_recruitment import RecruitmentLedger
    from .supervisor_recruitment_dispatch import InvitationDispatcher
    from .supervisor_recruitment_web import make_recruitment_app
    from .supervisor_synthetic_store import SupervisorSyntheticStore
    from .supervisor_operational_intake import OperationalIntake
    from .supervisor_vps_web import make_supervisor_vps_app
    root=Path(root)
    validate_realm(root, HOST)
    scope=create_demo_scope(root, HOST)
    if not programs or not isinstance(rate_secret, bytes) or len(rate_secret)<32:
        raise ValueError('configured program list and private rate secret required')
    if document_bundle is None or set(privacy_notices or {}) != {'en','fr'}:
        raise ValueError('existing approved internal documents required')
    for path in privacy_notices.values():
        if not Path(path).is_file() or Path(path).is_symlink():
            raise ValueError('existing original privacy notice required')
    if type(route) is not DemoRecipientRoute:
        raise ValueError('restricted native demo route required')
    store=SupervisorSyntheticStore(root,bank=bank,operational=True,
        live_block_randomization=True,live_scope=scope)
    ledger=RecruitmentLedger(root,live_scope=scope)
    intake=OperationalIntake(store,programs=tuple(programs),inactivity_days=7,
        document_bundle=document_bundle)
    dispatcher=InvitationDispatcher(intake=intake,ledger=ledger,sender=route,
        hostname=HOST,live_verified=False,demo_scope=scope)
    common=dict(research_db=root/'supervisor_operational_study.sqlite3',
        contacts_db=root/'supervisor_operational_contacts.sqlite3',
        dispatcher=dispatcher,inactivity_sender=route,operational_store=store,
        live_verified=False,demo_scope=scope)
    public=make_recruitment_app(ledger,hostname=HOST,proxy_mode=True,
        public_intake_enabled=True,privacy_notices=privacy_notices,
        intake_rate_secret=rate_secret,**common)
    control=make_recruitment_app(ledger,hostname='localhost',proxy_mode=False,
        public_intake_enabled=False,privacy_notices=None,**common)
    study=make_supervisor_vps_app(intake,hostname=HOST,proxy_mode=True,
        release_mode='staging',release_authorized=False,demo_scope=scope)
    return dict(store=store,ledger=ledger,intake=intake,scope=scope,route=route,
        recruitment=restrict_http(public,'recruitment'),
        control=restrict_http(control,'control'),study=restrict_http(study,'study'))


def run_due(runtime, *, grace_hours):
    """Native scheduled-session and completion reconciliation, real time only.
    This does NOT implement any separate native inactivity job yet.
    """
    from .supervisor_operational_scheduler import reconcile
    from .supervisor_live_notifications import reconcile_completion
    store,ledger,route=(runtime[k] for k in ('store','ledger','route'))
    enable_demo(runtime['scope'],store=store,ledger=ledger,sender=route,host=HOST)
    now=datetime.now(timezone.utc)
    from .supervisor_dec09_notification_context import notification_context
    with notification_context((runtime['scope'],store,ledger,route,HOST)):
        completion=reconcile_completion(store,ledger,host=HOST,at=now,send=route.send)
        sessions=reconcile(store,at=now,grace_hours=grace_hours,
            send=lambda to,subject,body: route.send(to=to,subject=subject,body=body),
            live_route=route,live_ledger=ledger,live_host=HOST)
    return dict(sessions=sessions,completion=completion)
