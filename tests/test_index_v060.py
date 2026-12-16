import datetime as dt
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from test_efficiency import A,B,NOW,record,command,e
import test_efficiency

class IndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.db=self.root/'state/ledger.sqlite3'
    def file(self,thread,*events,cwd=r'C:\Users\PRIVATE\Project'):
        return test_efficiency.EfficiencyTests.file(self,thread,*events,cwd=cwd)
    def indexed(self,d=7): return e.report(d,self.root,NOW,index_path=self.db)
    def test_cold_warm_exact_and_no_raw_data(self):
        a=self.file(A,record(),command('call_1','PRIVATE SECRET COMMAND'))
        self.file(B,record('resp_b',owner=B)); baseline=e.report(7,self.root,NOW)
        cold=self.indexed(); warm=self.indexed()
        self.assertEqual(cold['total'],baseline['total']); self.assertEqual(cold['projects'],baseline['projects']); self.assertEqual(warm['total'],cold['total'])
        self.assertEqual(cold['coverage']['index_complete_files'],2);self.assertEqual(warm['coverage']['index_reused_files'],2);self.assertEqual(warm['coverage']['bytes_read'],0)
        self.assertFalse(warm['repeat_signal_available']);self.assertTrue(baseline['repeat_signal_available'])
        raw=self.db.read_bytes();self.assertNotIn(b'PRIVATE',raw);self.assertNotIn(b'SECRET',raw);self.assertNotIn(b'resp_b',raw);self.assertNotIn(b'call_1',raw)
    def test_modified_and_deleted_file(self):
        a=self.file(A,record()); b=self.file(B,record('resp_b',owner=B)); self.indexed()
        self.file(A,record(i=200)); b.unlink(); r=self.indexed()
        self.assertEqual(r['total']['total_tokens'],220); self.assertGreater(r['coverage']['bytes_read'],0);self.assertEqual(r['coverage']['index_complete_files'],1)
    def test_resume_unchanged_with_budget(self):
        p=self.file(A,*[record('resp_'+str(i)) for i in range(12)])
        with patch.object(e,'MAX_BYTES',1200):
            first=self.indexed();self.assertIn('index_incomplete',first['flags']);self.assertLess(first['total']['responses'],12)
            for _ in range(15):
                last=self.indexed()
                if last['coverage']['index_complete_files']==1: break
        self.assertEqual(last['total']['responses'],12);self.assertEqual(self.indexed()['coverage']['bytes_read'],0)
    def test_conflicts_same_as_stateless(self):
        self.file(A,record(),record(i=200));r=self.indexed();self.assertEqual(r['coverage']['conflicting_responses'],1);self.assertIsNone(r['total']['total_tokens'])
    def test_invalid_marker_cannot_persist_raw(self):
        self.file(A,{'type':'response_item','invalid':True,'payload':{'type':'function_call','arguments':'PRIVATE SECRET'}});self.indexed();self.assertNotIn(b'PRIVATE SECRET',self.db.read_bytes())
    def test_partial_tail_then_change(self):
        p=self.file(A,record());
        with p.open('ab') as f:f.write(b'{"token_usage_record":')
        r=self.indexed();self.assertIn('index_incomplete',r['flags']);self.file(A,record(),record('resp_b'));self.assertEqual(self.indexed()['total']['responses'],2)
    def test_broken_database_fallback(self):
        self.db.parent.mkdir();self.db.write_bytes(b'not sqlite');self.file(A,record());r=self.indexed();self.assertIn('index_unavailable_stateless_fallback',r['flags']);self.assertEqual(r['total']['responses'],1)
    def test_no_default_disk_when_explicit_root(self):
        self.file(A,record()); self.assertFalse(e.report(7,self.root,NOW)['index_enabled']); self.assertFalse(self.db.exists())
