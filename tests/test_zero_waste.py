import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import sys
ROOT=Path(__file__).resolve().parents[1]
PLUGIN=ROOT/'plugins/astra-lean'
sys.path.insert(0,str(PLUGIN/'studio'))
import ledger_index

class ZeroWaste(unittest.TestCase):
    def test_micro_skill_no_profile_read(self):
        text=(PLUGIN/'skills/astra-lean/SKILL.md').read_text(encoding='utf-8')
        self.assertLess(len(text.encode('utf-8')),850)
        self.assertNotIn('studio_profile.py',text)
        self.assertNotIn('profile.json',text)
        self.assertIn('No profile lookup',text)
        self.assertIn('required tests',text)
    def test_windows_stat_fstat_ctime_difference(self):
        a=SimpleNamespace(st_dev=1,st_ino=2,st_size=3,st_mtime_ns=4,st_ctime_ns=5)
        b=SimpleNamespace(**{**vars(a),'st_ctime_ns':6})
        with patch.object(ledger_index.os,'name','nt'):
            self.assertEqual(ledger_index.LedgerIndex.fingerprint(a),ledger_index.LedgerIndex.fingerprint(b))
            b.st_mtime_ns=7
            self.assertNotEqual(ledger_index.LedgerIndex.fingerprint(a),ledger_index.LedgerIndex.fingerprint(b))
        b.st_mtime_ns=4
        with patch.object(ledger_index.os,'name','posix'):
            self.assertNotEqual(ledger_index.LedgerIndex.fingerprint(a),ledger_index.LedgerIndex.fingerprint(b))
    def test_no_duplicate_model_visible_tools(self):
        import mcp_server
        self.assertEqual(len(mcp_server.tools()),8)
        self.assertTrue(all(t['_meta']['ui']['visibility']==['app'] for t in mcp_server.tools()))
    def test_router_identical_and_no_implicit_skill_actions(self):
        a,b=[(PLUGIN/'studio'/f'{v}.html').read_text(encoding='utf-8') for v in ('index','band')]
        def extract(t): return t.split('// BEGIN LOCAL ROUTER')[1].split('// END LOCAL ROUTER')[0]
        self.assertEqual(extract(a),extract(b))
        for x in (a,b):
            self.assertNotIn('data-copy="$astra-lean',x)
            self.assertNotIn('ui/message',x)
            self.assertNotIn('ui/update-model-context',x)
