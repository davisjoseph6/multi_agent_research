import sqlite3,tempfile,unittest
from types import SimpleNamespace
from src.prototype.supervisor_live_mail_scope import require_institutional_graph
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from datetime import datetime,timezone
from src.prototype.supervisor_live_allocation import allocate
from src.prototype.supervisor_recovery_metrics import recovery_metrics,ACTIONS
AT='2026-12-04T00:00:00+00:00'
class Tests(unittest.TestCase):
    def test_concurrent_blocks_and_preservation(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'db';db=sqlite3.connect(p);db.execute('CREATE TABLE people (id INTEGER PRIMARY KEY, arm TEXT)');db.executemany('INSERT INTO people VALUES (?,?)',[(0,'A'),(1,'B')]);db.commit();db.close()
            def run(_):
                db=sqlite3.connect(p,timeout=30)
                try:
                    with db:
                        db.execute('BEGIN IMMEDIATE');n=db.execute('SELECT COUNT(*) FROM people').fetchone()[0];a=allocate(db,n,AT);db.execute('INSERT INTO people VALUES (?,?)',(n,a))
                finally:db.close()
            with ThreadPoolExecutor(max_workers=12) as pool:list(pool.map(run,range(248)))
            db=sqlite3.connect(p);self.assertEqual(db.execute('SELECT arm FROM people WHERE id<2 ORDER BY id').fetchall(),[('A',),('B',)]);self.assertEqual(db.execute('SELECT first_ordinal,first_assignment_at FROM live_randomization_policy').fetchone(),(2,AT));self.assertEqual(db.execute('SELECT COUNT(*) FROM live_randomization_draws').fetchone()[0],248)
            for i,size in db.execute('SELECT id,size FROM live_randomization_blocks'):
                counts=dict(db.execute('SELECT arm,COUNT(*) FROM live_randomization_draws WHERE block_id=? GROUP BY arm',(i,)));self.assertTrue(all(x<=size//3 for x in counts.values()));
                if sum(counts.values())==size:self.assertEqual(counts,dict.fromkeys('ABC',size//3))
            db.close()
    def test_rollback(self):
        db=sqlite3.connect(':memory:');db.execute('BEGIN IMMEDIATE');allocate(db,0,AT);db.rollback();db.execute('BEGIN IMMEDIATE');allocate(db,0,AT);db.commit();db.close()
    def test_recovery(self):
        base=dict(session_no=1,phase='QUIZ',concept_id='C1',shown_at=AT,answered_at=AT,response_time_ms=1000,trigger='',recovery_attempt='',recovery_outcome='');rows=[dict(base,event_id=1,action_type='QUESTION',trigger='5a',recovery_attempt='C1: concept 1/2, session 1/2')]
        for i,a in enumerate(ACTIONS,2):rows.append(dict(base,event_id=i,action_type=a,recovery_outcome='RECOVERED' if a=='SOCRATIC_HINT' else ''))
        episodes,summary=recovery_metrics(rows,'STUDY_P001','A');self.assertEqual(len(episodes),1);self.assertEqual(summary[0]['episodes_completed'],1);self.assertEqual(summary[0]['recovery_response_time_ms'],4000);self.assertEqual(summary[1]['episodes_started'],0)
        self.assertEqual(recovery_metrics(rows[:2],'STUDY_P001','A')[0][0]['outcome'],'INCOMPLETE');self.assertEqual(recovery_metrics([],'STUDY_P002','B')[1][0]['episodes_started'],0)
    def test_graph_scope(self):
        route=SimpleNamespace(provider='graph_application',email='quiz-adaptatif@aivancity.ai');router=SimpleNamespace(routes={'study':route},default='study');self.assertIs(require_institutional_graph(router),router)
        route.provider='gmail_delegated'
        with self.assertRaises(RuntimeError):require_institutional_graph(router)
        route.provider='graph_application';route.email='another@example.test'
        with self.assertRaises(RuntimeError):require_institutional_graph(router)
if __name__=='__main__':unittest.main()
