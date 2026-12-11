from datetime import datetime, timedelta, timezone
import pytest
from src.prototype.supervisor_dec09_calendar import (
    RECRUITMENT_START, RECRUITMENT_END, COLLECTION_END,
    recruitment_open, collection_open, require_recruitment_open,
    require_collection_open, StudyWindowClosed,
)

@pytest.mark.parametrize('point,delta,recruit,collect', [
    (RECRUITMENT_START, -1, False, False),
    (RECRUITMENT_START, 0, True, True),
    (RECRUITMENT_END, -1, True, True),
    (RECRUITMENT_END, 0, False, True),
    (COLLECTION_END, -1, False, True),
    (COLLECTION_END, 0, False, False),
    (COLLECTION_END, 1, False, False),
])
def test_boundaries(point, delta, recruit, collect):
    at = point + timedelta(microseconds=delta)
    for value in (at, at.astimezone(timezone.utc)):
        assert recruitment_open(at=value) is recruit
        assert collection_open(at=value) is collect
        for guard, allowed in ((require_recruitment_open, recruit),
                               (require_collection_open, collect)):
            if allowed:
                assert guard(at=value) is None
            else:
                with pytest.raises(StudyWindowClosed):
                    guard(at=value)

@pytest.mark.parametrize('value', [datetime(2026,12,9), '2026-12-09'])
def test_reject_ambiguous_time(value):
    with pytest.raises(ValueError):
        recruitment_open(at=value)
    with pytest.raises(ValueError):
        collection_open(at=value)


def test_utc_boundaries():
    assert RECRUITMENT_START.astimezone(timezone.utc).isoformat() == '2026-12-08T23:00:00+00:00'
    assert RECRUITMENT_END.astimezone(timezone.utc).isoformat() == '2026-12-13T23:00:00+00:00'
    assert COLLECTION_END.astimezone(timezone.utc).isoformat() == '2026-12-23T23:00:00+00:00'
