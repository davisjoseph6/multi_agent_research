"""December 2026 production study window. Not an enrollment authorization.

Call at the actual server-side operation, using the current trusted clock.
Do not apply these windows to demo, withdrawal, access to privacy information,
retention/deletion, or administrative read-only operations.
"""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

PARIS = ZoneInfo('Europe/Paris')
RECRUITMENT_START = datetime(2026, 12, 9, tzinfo=PARIS)
RECRUITMENT_END = datetime(2026, 12, 14, tzinfo=PARIS)
COLLECTION_END = datetime(2026, 12, 24, tzinfo=PARIS)


class StudyWindowClosed(ValueError):
    """The requested operation falls outside the configured study window."""


def _time(at):
    if at is None:
        return datetime.now(timezone.utc)
    if not isinstance(at, datetime) or at.utcoffset() is None:
        raise ValueError('timezone-aware server time required')
    return at.astimezone(timezone.utc)


def recruitment_open(*, at=None):
    return RECRUITMENT_START <= _time(at) < RECRUITMENT_END


def collection_open(*, at=None):
    return RECRUITMENT_START <= _time(at) < COLLECTION_END


def require_recruitment_open(*, at=None):
    if not recruitment_open(at=at):
        raise StudyWindowClosed('Recruitment is not open')


def require_collection_open(*, at=None):
    if not collection_open(at=at):
        raise StudyWindowClosed('Study data collection is not open')
