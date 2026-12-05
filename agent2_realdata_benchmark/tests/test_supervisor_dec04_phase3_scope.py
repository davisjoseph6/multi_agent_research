import unittest, sqlite3
from src.prototype.supervisor_live_scope import *
class ScopeTests(unittest.TestCase):
    def test_legacy_scope(self):
        s=from_verified_index({},'/var/lib/ijcai-supervisor-live')
        self.assertEqual(s.enrollment_limit,250);self.assertEqual(s.category('test@aivancity.education'),'school')
        for a in ('test@example.org',SUPERVISOR,'test@aivancity.ai'):
            with self.assertRaises(ValueError):s.category(a)
    def test_expanded_scope(self):
        s=from_verified_index({'participant_scope':dict(enrollment_limit=None,external=True,acceptance_only=False)},'/var/lib/ijcai-supervisor-live')
        self.assertIsNone(s.enrollment_limit);self.assertEqual(s.category('test@example.org'),'external')
        self.assertEqual(s.category('test@aivancity.ai'),'external')
        with self.assertRaises(ValueError):s.category(SUPERVISOR)
    def test_acceptance_only(self):
        s=from_verified_index({'participant_scope':dict(enrollment_limit=1,external=False,acceptance_only=True)},ACCEPTANCE_ROOT)
        self.assertEqual(s.category(SUPERVISOR.upper()),'school')
        for a in ('other@aivancity.ai','student@aivancity.education','yaacoub+test@aivancity.ai'):
            with self.assertRaises(ValueError):s.category(a)
        with self.assertRaises(ValueError):s.bind_root('/var/lib/ijcai-supervisor-live')
    def test_bad_scope(self):
        for v in (False,0,-1,'unlimited',1.5):
            with self.assertRaises(ValueError):Scope(v)
        with self.assertRaises(ValueError):from_verified_index({'participant_scope':{}},'/tmp/live')
        with self.assertRaises(ValueError):Scope(None,True,True)
    def test_consent_and_debrief(self):
        legacy=lambda lang:(('one','two','three','four','150 AI points','six'),'optional')
        for lang in ('en','fr'):
            for e in ('test@aivancity.education',SUPERVISOR,'test@example.org','other@aivancity.ai'):
                c,optional,version,reward=revised_consent(lang,e,legacy,'v1.0','v1.1-nonreward-DRAFT')
                self.assertEqual(len(c),6 if internal(e) else 5);self.assertNotIn('150',' '.join(c));self.assertEqual(optional,'optional');self.assertEqual(reward,internal(e))
                self.assertEqual('ai points' in ' '.join(c).lower(),internal(e))
                d=debrief(lang,reward);self.assertEqual('ai points' in d.lower(),internal(e));self.assertNotIn('150',d);self.assertIn(DPO,d)
if __name__=='__main__':unittest.main(verbosity=2)
