"""Task-local notification authorization for the dedicated demo, never LIVE."""
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urlsplit
from . import supervisor_dec09_demo_mail as mail

_active = ContextVar('dec09_notification_binding', default=None)

@contextmanager
def notification_context(binding):
    if binding is None:
        yield
        return
    from .supervisor_dec09_demo_runtime import enable_demo
    from .supervisor_synthetic_store import SupervisorSyntheticStore
    from .supervisor_recruitment import RecruitmentLedger
    scope, store, ledger, route, host = binding
    if (type(store) is not SupervisorSyntheticStore or type(ledger) is not RecruitmentLedger or host != mail.HOST
            or type(route) is not mail.DemoRecipientRoute
            or not enable_demo(scope, store=store, ledger=ledger, sender=route, host=host)):
        raise ValueError('validated demo notification binding required')
    token = _active.set(binding)
    try:
        yield
    finally:
        _active.reset(token)


def demo_notification_host_allowed(link, host):
    binding = _active.get()
    if binding is None or host != mail.HOST or binding[4] != host:
        return False
    if not isinstance(link, str) or any(ord(c) < 33 or ord(c) == 127 for c in link):
        return False
    try:
        parsed = urlsplit(link)
        return (parsed.scheme == 'https' and parsed.netloc == host
                and parsed.path in ('/study', '/study/'))
    except ValueError:
        return False
