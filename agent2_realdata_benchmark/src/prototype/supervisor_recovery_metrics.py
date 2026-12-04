"""Derive episode and session measurements from the existing immutable event log."""
from datetime import datetime
ACTIONS=('CONCEPT_SUMMARY','DROP_2','WORKED_EXAMPLE','SOCRATIC_HINT')

def recovery_metrics(events, learner_id, arm):
    episodes=[]; summary=[]
    for session in (1,2,3):
        pending=None; rows=[]
        for e in events:
            if e['session_no']!=session or e['phase']!='QUIZ':continue
            if e['action_type']=='QUESTION' and e.get('recovery_attempt'):
                if pending is not None:raise ValueError('overlapping recovery episode')
                pending=dict(learner_id=learner_id,arm=arm,session=session,episode=len(rows)+1,trigger_event_id=e['event_id'],concept=e['concept_id'],trigger=e['trigger'],trigger_at=e['answered_at'],first_shown_at=None,last_answered_at=None,actions_completed=0,response_time_ms=0,elapsed_seconds=None,outcome='INCOMPLETE')
                rows.append(pending)
            elif e['action_type'] in ACTIONS:
                if pending is None or pending['concept']!=e['concept_id'] or ACTIONS[pending['actions_completed']]!=e['action_type']:
                    raise ValueError('inconsistent recovery sequence')
                if pending['first_shown_at'] is None:pending['first_shown_at']=e['shown_at']
                pending['last_answered_at']=e['answered_at'];pending['actions_completed']+=1
                pending['response_time_ms']+=e['response_time_ms']
                pending['elapsed_seconds']=(datetime.fromisoformat(e['answered_at'])-datetime.fromisoformat(pending['first_shown_at'])).total_seconds()
                if e['action_type']=='SOCRATIC_HINT':
                    pending['outcome']=e['recovery_outcome'] or 'UNSPECIFIED';pending=None
        episodes.extend(rows)
        summary.append(dict(learner_id=learner_id,arm=arm,session=session,episodes_started=len(rows),episodes_completed=sum(r['actions_completed']==4 for r in rows),recovery_response_time_ms=sum(r['response_time_ms'] for r in rows),observed_recovery_elapsed_seconds=sum(r['elapsed_seconds'] or 0 for r in rows)))
    return episodes,summary
