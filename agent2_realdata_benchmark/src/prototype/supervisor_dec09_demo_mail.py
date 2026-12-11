"""Restricted demo-only institutional Graph transport.

Does not authorize LIVE, enrollment, or an experiment. Use the existing native
MailRoute and MailDeliveryJournal for lifecycle delivery and deduplication.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import uuid
from pathlib import Path
from urllib import error, parse, request

HOST = 'demo.selfhealing-edu.fr'
RECIPIENT = 'yaacoub@aivancity.ai'
SENDER = 'quiz-adaptatif@aivancity.ai'
DEMO_ROOT = Path('/var/lib/ijcai-supervisor-demo')
CONFIG_ROOT = Path('/etc/ijcai-supervisor-demo')
INTERVAL_SECONDS = 60


def require_recipient(to):
    if not isinstance(to, str) or to.casefold() != RECIPIENT:
        raise ValueError('recipient outside supervisor demo scope')
    return RECIPIENT


def validate_realm(root, host):
    root = Path(root)
    if root != DEMO_ROOT or root.resolve() != root or host != HOST:
        raise ValueError('dedicated demo state and canonical demo hostname required')
    st = root.stat()
    if not stat.S_ISDIR(st.st_mode) or st.st_mode & 0o077:
        raise ValueError('private demo state directory required')


def _read(path, limit):
    path = Path(path)
    if not path.is_absolute() or path.resolve() != path or not path.is_relative_to(CONFIG_ROOT):
        raise ValueError('protected demo configuration path required')
    for parent in path.parents:
        st = parent.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
            raise ValueError('unsafe demo configuration directory')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_nlink != 1 or st.st_mode & 0o027:
            raise ValueError('unsafe demo configuration file')
        raw = f.read(limit + 1)
        if not 0 < len(raw) <= limit:
            raise ValueError('invalid demo configuration size')
        return raw


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _post(url, data, headers):
    opener = request.build_opener(_NoRedirect(), request.ProxyHandler({}))
    req = request.Request(url, data=data, headers=headers, method='POST')
    with opener.open(req, timeout=30) as resp:
        return resp.status, resp.read(1_000_000)


class DemoGraphSender:
    """Native MailRoute sender interface; restricted before every network call."""
    def __init__(self, *, tenant, client_id, secret_path, read=None, post=None):
        if not isinstance(tenant, str) or not re.fullmatch(r'[0-9a-fA-F-]{36}|[A-Za-z0-9.-]+\.onmicrosoft\.com', tenant):
            raise ValueError('invalid tenant')
        if not tenant.endswith('.onmicrosoft.com'):
            uuid.UUID(tenant)
        uuid.UUID(client_id)
        self.tenant = tenant
        self.client_id = client_id
        self.secret_path = Path(secret_path)
        if self.secret_path != CONFIG_ROOT / 'graph-client.secret':
            raise ValueError('invalid demo credential path')
        self._read = read or _read
        self._post = post or _post

    def send(self, to, subject, body, delivery_key=None):
        from .supervisor_mail_providers import MailDeliveryError, MailDeliveryUnknown
        to = require_recipient(to)
        if not isinstance(subject, str) or not isinstance(body, str) or not subject or not body:
            raise ValueError('invalid mail content')
        # Never retain or display credentials, Graph token, or invitation body.
        try:
            secret = self._read(self.secret_path, 65536).decode().strip()
            if not secret:
                raise ValueError('empty credential')
            fields = parse.urlencode(dict(client_id=self.client_id, client_secret=secret,
                scope='https://graph.microsoft.com/.default', grant_type='client_credentials')).encode()
            status, data = self._post('https://login.microsoftonline.com/'+self.tenant+'/oauth2/v2.0/token',
                fields, {'Content-Type':'application/x-www-form-urlencoded'})
            token = json.loads(data)['access_token']
            if status != 200 or not isinstance(token, str) or not token:
                raise ValueError('invalid token response')
        except Exception:
            raise MailDeliveryError('demo Graph authentication failed before send') from None
        message = {'message': {'subject': subject, 'body': {'contentType':'Text','content':body},
                    'toRecipients':[{'emailAddress':{'address':to}}]}, 'saveToSentItems':True}
        try:
            status, _ = self._post('https://graph.microsoft.com/v1.0/users/'+parse.quote(SENDER,safe='')+'/sendMail',
                  json.dumps(message).encode(), {'Authorization':'Bearer '+token,'Content-Type':'application/json'})
        except error.HTTPError as ex:
            # Uncertain or retryable responses are not retried by this transport.
            if ex.code in (400,401,403,404,413,422):
                raise MailDeliveryError('demo Graph request rejected') from None
            raise MailDeliveryUnknown('demo Graph delivery outcome uncertain') from None
        except Exception:
            raise MailDeliveryUnknown('demo Graph delivery outcome uncertain') from None
        if status != 202:
            raise MailDeliveryUnknown('demo Graph delivery outcome uncertain')
        # Accepted by Graph, not proof of inbox delivery.


class DemoRecipientRoute:
    """Scope check before the native journal or provider can be invoked."""
    def __init__(self, route):
        self._route = route
        self.provider = route.provider
        self.email = route.email
        self.identifier = route.identifier
        self.journal = route.journal
        if self.provider != 'graph_application' or self.email != SENDER or self.journal is None:
            raise ValueError('native institutional Graph route and journal required')

    def send(self, *, to, subject, body, delivery_key=None):
        to = require_recipient(to)
        # Stable fallback for native callers with no key. Native workflow keys
        # should be supplied where available; never retry an uncertain send.
        if delivery_key is None:
            delivery_key = hashlib.sha256(json.dumps([to,subject,body],ensure_ascii=False,
                separators=(',',':')).encode()).hexdigest()
        return self._route.send(to=to,subject=subject,body=body,delivery_key=delivery_key)


def build_demo_route(*, root, host, tenant, client_id):
    """Explicit demo-only factory. Caller must enforce authorization & data isolation."""
    from .supervisor_mail_providers import MailDeliveryJournal, MailRoute
    validate_realm(root, host)
    key = CONFIG_ROOT / 'audit.key'
    _read(key, 65536)  # Verify protected key before native initialization.
    sender = DemoGraphSender(tenant=tenant,client_id=client_id,secret_path=CONFIG_ROOT/'graph-client.secret')
    journal = MailDeliveryJournal(Path(root)/'mail_audit.sqlite3',key)
    route = MailRoute(sender=sender,provider='graph_application',sender_email=SENDER,
                      journal=journal,identifier='supervisor_demo')
    return DemoRecipientRoute(route)
