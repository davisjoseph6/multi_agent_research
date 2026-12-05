"""Additional restriction for the December institutional LIVE release only."""
SENDER = 'quiz-adaptatif@aivancity.ai'

def require_institutional_graph(router):
    if len(router.routes)!=1 or router.default not in router.routes:
        raise RuntimeError('exactly one institutional LIVE mail route required')
    route=router.routes[router.default]
    if route.provider!='graph_application' or route.email!=SENDER:
        raise RuntimeError('LIVE mail must use the dedicated institutional Graph mailbox')
    return router
