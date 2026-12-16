import hashlib, subprocess, sys, tempfile, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; SCRIPTS=ROOT/'plugins/astra-lean/skills/astra-lean/scripts'
sys.path.insert(0,str(SCRIPTS))
from log_preview import compact
class Compact(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.root=Path(self.tmp.name)
    def file(self,name,contents):
        p=self.root/name; p.write_bytes(contents.encode('utf-8') if isinstance(contents,str) else contents); return p
    def test_multi_file_exact_group_and_recovery(self):
        a=self.file('a.log','INFO warm\nERROR E1 missing\nINFO ok\nERROR E1 missing\nINFO REC retry succeeded; resolved E1\n')
        b=self.file('b.log','ERROR E1 missing\nWARNING W2\nINFO CUST-ID linked\n')
        h=hashlib.sha256(a.read_bytes()).hexdigest(); out=compact([a,b],2400,['CUST-ID'])
        self.assertIn('F1:2..4 x2 ERROR E1 missing',out); self.assertIn('F2:1 ERROR E1 missing',out)
        self.assertIn('F1:5 INFO REC retry succeeded; resolved E1',out); self.assertIn('F2:3 INFO CUST-ID linked',out)
        self.assertIn('Groups shown 5/5',out); self.assertEqual(h,hashlib.sha256(a.read_bytes()).hexdigest())
    def test_budget_omissions_and_utf8(self):
        p=self.file('a.log','\n'.join('ERROR %s '%i+'ação'*20 for i in range(50)))
        result=compact([p],512); self.assertLessEqual(len(result.encode()),512); self.assertNotIn('omitted groups 0;',result)
    def test_no_silent_long_line(self):
        p=self.file('a.log','ERROR '+'x'*3000+'\nERROR next\n'); out=compact([p]); self.assertIn('long matching lines omitted 1',out); self.assertIn('F1:2 ERROR next',out)
    def test_binary_and_bad_encoding_rejected(self):
        for i,raw in enumerate((b'ERROR\x00',b'ERROR \xff')):
            with self.assertRaises(ValueError): compact([self.file(str(i),raw)])
    def test_cli_legacy_and_compact(self):
        p=self.file('a.log','INFO hello\nERROR E1\n')
        for args,expected in [([],b'PREVIEW ONLY'),(['--compact'],b'COMPACT EVIDENCE')]:
            r=subprocess.run([sys.executable,str(SCRIPTS/'log_preview.py'),str(p),*args],capture_output=True); self.assertEqual(r.returncode,0,r.stderr); self.assertIn(expected,r.stdout)
    def test_ambiguous_repeats_not_normalized(self):
        p=self.file('a.log','ERROR E1 item 1\nERROR E1 item 2\n'); out=compact([p]); self.assertIn('F1:1 ERROR E1 item 1',out); self.assertIn('F1:2 ERROR E1 item 2',out)
    def test_control_escaping_and_bounds(self):
        p=self.file('a.log','ERROR \x1b[2J\n'); self.assertNotIn('\x1b',compact([p])); self.assertIn('\\u001b',compact([p]))
        for budget in (511,16001):
            with self.assertRaises(ValueError): compact([p],budget)
