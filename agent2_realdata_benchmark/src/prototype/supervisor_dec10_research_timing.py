"""Derive research timing from native events without opening a contacts database.
The source must be a permitted pseudonymized export or an isolated research DB.
No output contains email, token, answers, or free text.
"""
from datetime import datetime

def _timestamp(value):
    if value is None or value=="": return None
    t=datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.utcoffset() is None: raise ValueError("Naive event timestamp")
    return t

def _delta(a,b):
    if a is None or b is None: return None
    return round((a-b).total_seconds()*1000)

def timing(rows):
    """Rows in increasing event_id order; reset previous answer each session.
    Separate screen-to-answer latency, inter-answer time and inter-screen gap.
    Negative gaps remain visible for investigation, not silently clamped.
    """
    previous={}; previous_screen={}; last_id=None
    for r in rows:
        event_id=r["event_id"]
        if last_id is not None and event_id<=last_id: raise ValueError("Unordered or duplicate event id")
        last_id=event_id
        key=(r["learner_id"],r["session_no"])
        shown=_timestamp(r["shown_at"]); answered=_timestamp(r["answered_at"])
        prior=previous.get(key)
        yield dict(event_id=event_id,learner_id=key[0],session_no=key[1],
                   response_time_ms=_delta(answered,shown),
                   previous_answer_to_current_screen_ms=_delta(shown,prior),
                   inter_answer_ms=_delta(answered,prior),
                   inter_screen_ms=_delta(shown,previous_screen.get(key)))
        if shown is not None: previous_screen[key]=shown
        if answered is not None: previous[key]=answered
