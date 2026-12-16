import sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'plugins/astra-lean/skills/astra-lean/scripts'))
from focus import packet

class FocusTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        (self.root/'a.py').write_text('class A:\n    @staticmethod\n    def x():\n        return 1\n\nclass B:\n    def x(self):\n        return 2\n',encoding='utf-8')
    def test_qualified_and_decorator(self):
        r=packet(self.root,'a.py',symbol='A.x');self.assertEqual(r['blocks'][0]['start'],2);self.assertIn('@staticmethod',r['blocks'][0]['source']);self.assertNotIn('return 2',r['blocks'][0]['source'])
    def test_not_guess(self): self.assertEqual(packet(self.root,'a.py',symbol='x')['status'],'ambiguous_or_missing')
    def test_merge_ranges(self): self.assertEqual(packet(self.root,'a.py',spans=[(1,3),(2,4)])['selected_lines'],4)
    def test_budget_preserves_no_partial(self):
        (self.root/'b.py').write_text('def f():\n'+''.join('    x=1\n' for i in range(250)));r=packet(self.root,'b.py',symbol='f');self.assertEqual(r['status'],'over_budget');self.assertNotIn('blocks',r)
    def test_refuses_outside_and_sensitive(self):
        for p in ('../a.py','.env','secret.py'):
            with self.assertRaises(ValueError): packet(self.root,p,spans=[(1,1)])
    def test_invalid_range(self):
        with self.assertRaises(ValueError):packet(self.root,'a.py',spans=[(2,99)])
