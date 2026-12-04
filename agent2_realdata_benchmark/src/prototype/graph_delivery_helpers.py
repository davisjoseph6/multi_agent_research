"""Bounded Graph transport helpers. No network during import."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from threading import Lock
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
import json

class TokenCache:
    def __init__(self):
        self.lock=Lock();self.token=None;self.until=0
    def get(self, fetch, *, clock=monotonic):
        with self.lock:
            if self.token and clock()<self.until:return self.token
            started=clock();status,raw=fetch()
            data=json.loads(raw.decode('utf-8'))
            token=data.get('access_token') if isinstance(data,dict) else None
            if status!=200 or not isinstance(token,str) or not token.strip() or any(c in token for c in '\r\n'):
                raise ValueError('invalid OAuth response')
            lifetime=data.get('expires_in')
            self.token=None;self.until=0
            # No assumed lifetime; refresh early, based on monotonic clock.
            if type(lifetime) is int and 120<lifetime<=86400:
                self.token=token;self.until=started+lifetime-60
            return token


def retry_delay(header, attempt, *, now=None):
    if header is None:return float(2**attempt)
    try:
        value=float(int(header))
    except (ValueError,TypeError):
        try:
            when=parsedate_to_datetime(header)
            if when.utcoffset() is None:raise ValueError()
            value=max(0,(when-(now or datetime.now(timezone.utc))).total_seconds())
        except (ValueError,TypeError,OverflowError):raise ValueError('invalid Retry-After') from None
    if not 0<=value<=20:raise ValueError('Retry-After exceeds bounded worker budget')
    return value


def send_with_throttle(request, *, wait=sleep):
    """Retry only explicit rejection 429, maximum 3 attempts total.
    A timeout, 5xx, 401, 403 or malformed result is never retried here.
    """
    for i in range(3):
        try:
            status,raw=request()
            header=None
        except HTTPError as exc:
            if exc.code!=429:raise
            status=429;header=exc.headers.get('Retry-After') if exc.headers else None
        if status==202:return
        if status!=429 or i==2:raise ValueError('Graph did not accept the mail request')
        wait(retry_delay(header,i))
