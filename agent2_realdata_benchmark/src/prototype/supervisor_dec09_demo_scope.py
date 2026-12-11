"""Explicit demo scope. Not a LIVE release authorization.
The caller must validate the demo entry capability, preserve approved content,
and keep the demo runtime, admin routes, exports and credentials isolated.
"""
from datetime import timedelta
from pathlib import Path
from .supervisor_live_scope import Scope
from .supervisor_dec09_demo_mail import HOST, INTERVAL_SECONDS, require_recipient, validate_realm


class DemoScope(Scope):
    __slots__ = ()

    def __init__(self):
        # Do not impersonate the older signed-acceptance or general LIVE mode.
        super().__init__(1, False, False)

    def category(self, email):
        require_recipient(email)
        return 'school'

    def bind_root(self, root):
        validate_realm(root, HOST)
        return Path(root)


def create_demo_scope(root, host):
    validate_realm(root, host)
    scope = DemoScope()
    scope.bind_root(root)
    return scope


def session_interval(store, ordinary):
    """Change only the native scheduling duration in the dedicated demo realm."""
    scope = getattr(store, 'live_scope', None)
    if type(scope) is DemoScope:
        scope.bind_root(getattr(store, 'folder'))
        return timedelta(seconds=INTERVAL_SECONDS)
    return ordinary
