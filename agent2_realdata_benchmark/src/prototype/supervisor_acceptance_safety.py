"""Additional restrictions for already authenticated acceptance-only scope.
Never verifies or grants approval. Normal LIVE and staging are unchanged.
"""
from pathlib import Path

HOST = 'acceptance.selfhealing-edu.fr'  # Proposed dedicated host; deployment requires approval.
CONFIG_ROOT = Path('/etc/ijcai-supervisor-acceptance')


def _absolute(value):
    p = Path(value or '')
    if not p.is_absolute():
        raise ValueError('absolute acceptance-only path required')
    # Reject symlinks, including intermediate components, to prevent sharing.
    if p != p.resolve():
        raise ValueError('canonical nonsymlink acceptance-only path required')
    return p


def validate_acceptance_environment(scope, root, env):
    if scope is None or not scope.acceptance_only:
        return
    root = _absolute(root)
    scope.bind_root(root)
    for key in ('SUPERVISOR_VPS_HOST', 'SUPERVISOR_RECRUITMENT_HOST'):
        if env.get(key) != HOST:
            raise ValueError('acceptance requires its separate canonical hostname')
    config = _absolute(CONFIG_ROOT)
    for key in ('SUPERVISOR_RELEASE_EVIDENCE', 'SUPERVISOR_INSTITUTION_SIGNATURE',
                'SUPERVISOR_INSTITUTION_PUBLIC_KEY', 'SUPERVISOR_CONTENT_APPROVAL',
                'SUPERVISOR_CONTENT_SIGNATURE', 'SUPERVISOR_MAIL_CONFIG',
                'SUPERVISOR_MAIL_APPROVAL', 'SUPERVISOR_MAIL_APPROVAL_SIGNATURE',
                'SUPERVISOR_MAIL_AUDIT_KEY_FILE'):
        if not _absolute(env.get(key)).is_relative_to(config):
            raise ValueError('acceptance approval/configuration cannot reference LIVE files')
    if _absolute(env.get('SUPERVISOR_DOC_BUNDLE_ROOT')) != root/'document_registry':
        raise ValueError('acceptance requires its own document registry')
    if _absolute(env.get('SUPERVISOR_MAIL_AUDIT_DB')) != root/'mail_audit.sqlite3':
        raise ValueError('acceptance requires its own mail journal')
    if env.get('SUPERVISOR_MAIL_VAULT_DIR') or env.get('SUPERVISOR_MAIL_VAULT_KEY_FILE'):
        raise ValueError('acceptance uses institutional application mail, not delegated vaults')


class AcceptanceRoute:
    """Guard before reservation or provider invocation, preserving delivery keys."""
    def __init__(self, route, scope, guard=None):
        self._guard = guard
        self._route = route
        self._scope = scope
        self.provider = route.provider
        self.email = route.email
        self.identifier = route.identifier
        self.journal = route.journal

    def send(self, *, to, subject, body, delivery_key=None):
        try:
            if self._scope.category(to) != 'school':
                raise ValueError('not school scope')
        except (ValueError, TypeError):
            raise ValueError('recipient outside supervisor acceptance scope') from None
        if self._guard is not None:
            self._guard()
        return self._route.send(to=to.casefold(), subject=subject, body=body,
                                delivery_key=delivery_key)


def restrict_acceptance_router(router, scope, root, *, guard=None):
    if scope is None or not scope.acceptance_only:
        return router
    root = _absolute(root)
    scope.bind_root(root)
    if len(router.routes) != 1 or router.default not in router.routes:
        raise ValueError('one authorized acceptance mail route required')
    route = router.routes[router.default]
    if route.provider != 'graph_application' or route.email != 'quiz-adaptatif@aivancity.ai':
        raise ValueError('acceptance institutional sender required')
    if route.journal is None or _absolute(route.journal.path) != root/'mail_audit.sqlite3':
        raise ValueError('acceptance mail journal must be isolated')
    # MailRouter.for_actor retains its independently verified actor restrictions.
    router.routes = {router.default: AcceptanceRoute(route, scope, guard)}
    return router
