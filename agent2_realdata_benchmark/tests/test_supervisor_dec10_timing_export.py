"""Common derived timing fields in the classified native research archive."""
import csv, io, json, zipfile
import pytest
from src.prototype.supervisor_dec10_research_classification import add_archive_labels

@pytest.mark.parametrize("cohort,include", [("student",True),("institutional_exception",False)])
def test_general_live_common_derived_event_timing(cohort,include):
    source=io.BytesIO()
    content=("event_id,learner_id,session_no,shown_at,answered_at,response_time_ms,action_type\n"
             "1,L1,1,2026-12-10T10:00:00+00:00,2026-12-10T10:00:04+00:00,4000,QUESTION\n"
             "2,L1,1,2026-12-10T10:00:07+00:00,2026-12-10T10:00:12+00:00,5000,HINT\n"
             "3,L1,2,2026-12-13T10:00:12+00:00,2026-12-13T10:00:15+00:00,3000,QUESTION\n")
    with zipfile.ZipFile(source,"w") as z:
        z.writestr("participant.json",json.dumps({"learner_id":"L1"}))
        z.writestr("events.csv",content)
        z.writestr("sessions.csv","learner_id,session,status\nL1,1,completed\n")
    raw=add_archive_labels(source.getvalue(),"L1",{"research_cohort":cohort,"include_in_primary_analysis":include})
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        r=list(csv.DictReader(io.StringIO(z.read("events.csv").decode())))
        assert len(r)==3
        assert [x["response_time_ms"] for x in r]==["4000","5000","3000"]
        assert [x["action_type"] for x in r]==["QUESTION","HINT","QUESTION"]
        assert [x["inter_screen_ms"] for x in r]==["","7000",""]
        assert [x["inter_answer_ms"] for x in r]==["","8000",""]
        assert [x["previous_answer_to_current_screen_ms"] for x in r]==["","3000",""]
        assert all(x["research_cohort"]==cohort and x["include_in_primary_analysis"]==str(include) for x in r)
        assert "inter_screen_ms" not in z.read("sessions.csv").decode()
        assert json.loads(z.read("participant.json"))["include_in_primary_analysis"] is include
