import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
SCRIPTS=ROOT/'plugins/astra-lean/skills/astra-lean/scripts'
sys.path[:0]=[str(SCRIPTS),str(ROOT),str(ROOT/'benchmarks')]
import lean, install, analyze, log_preview

class Tests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory(); self.addCleanup(self.t.cleanup); self.p=Path(self.t.name)
    def events(self, events, name='events.jsonl'):
        p=self.p/name; p.write_text('\n'.join(json.dumps(e) for e in events),encoding='utf-8'); return p
    def usage(self,i=100,c=80,o=10,r=4):
        return {'type':'turn.completed','usage':dict(zip(lean.FIELDS,[i,c,o,r]))}
    def test_usage(self):
        u=lean.read_usage(self.events([self.usage(),self.usage(200,100,20,5)])); self.assertEqual(u['new_input_tokens'],120); self.assertEqual(u['reasoning_output_tokens'],9); self.assertTrue(u['complete']); self.assertAlmostEqual(lean.estimate(u,[8,.4,40]),(120*8+180*.4+30*40)/1e6)
    def test_bad_cache(self):
        self.assertFalse(lean.read_usage(self.events([self.usage(1,2)]))['complete'])
    def test_bad_reasoning(self):
        self.assertFalse(lean.read_usage(self.events([self.usage(r=11)]))['complete'])
    def test_missing(self):
        self.assertIsNone(lean.read_usage(self.events([{'type':'turn.completed','usage':{}}]))['input_tokens'])
    def test_empty(self):
        self.assertFalse(lean.read_usage(self.events([]))['complete'])
    def test_failed(self):
        self.assertIsNone(lean.estimate(lean.read_usage(self.events([self.usage(),{'type':'turn.failed'}])),[8,.4,40]))
    def test_malformed(self):
        p=self.events([self.usage()]); p.write_text(p.read_text()+'\n{',encoding='utf-8'); self.assertFalse(lean.read_usage(p)['complete'])
    def test_wrong_types(self):
        self.assertFalse(lean.read_usage(self.events([self.usage(i=True)]))['complete'])
    def test_search(self):
        subprocess.run(['git','init','-q',str(self.p)],check=True); (self.p/'main.py').write_text('def engine():\n    return 3\n# engine\n'); (self.p/'secret.json').write_text('engine'); (self.p/'untracked.py').write_text('engine'); subprocess.run(['git','-C',str(self.p),'add','main.py','secret.json'],check=True); r=lean.search(self.p,'engine',1); self.assertEqual(r['total_matches'],2); self.assertEqual(r['omitted'],1); self.assertEqual(r['hits'][0]['file'],'main.py'); self.assertEqual(r['skipped'],1)
    def test_symbols(self):
        (self.p/'a.py').write_text('class Engine:\n    async def run(self):\n        pass\n'); self.assertEqual([x['name'] for x in lean.symbols(self.p,'a.py')],['Engine','run'])
    def test_traversal(self):
        with self.assertRaises(ValueError): lean.safe_file(self.p,'../x')
    def test_symlink(self):
        (self.p/'a.py').write_text('x')
        try: (self.p/'b.py').symlink_to(self.p/'a.py')
        except OSError as e:
            if getattr(e,'winerror',None)==1314: self.skipTest('Windows symlink privilege unavailable')
            raise
        with self.assertRaises(ValueError): lean.safe_file(self.p,'b.py')
    def test_secret(self):
        for name in ['.env','secret.json','credentials.json','id_rsa','a.key']:
            (self.p/name).write_text('data');
            with self.assertRaises(ValueError): lean.safe_file(self.p,name)
    def test_install(self):
        dest=install.install(self.p); self.assertTrue((dest/'SKILL.md').exists()); self.assertEqual(install.uninstall(self.p),dest); self.assertFalse(dest.exists())
    def test_install_no_overwrite(self):
        install.install(self.p)
        with self.assertRaises(ValueError): install.install(self.p)
    def test_uninstall_modified(self):
        dest=install.install(self.p); (dest/'SKILL.md').write_text('changed');
        with self.assertRaises(ValueError): install.uninstall(self.p)
        self.assertTrue(dest.exists())
    def test_hook_disabled(self):
        env={**os.environ,'PLUGIN_DATA':str(self.p),'ASTRA_LEAN_OBSERVE':'0'}; r=subprocess.run([sys.executable,str(SCRIPTS/'observe.py')],input='{}',text=True,env=env,capture_output=True); self.assertEqual(r.returncode,0); self.assertFalse(list(self.p.iterdir()))
    def test_hook_metadata(self):
        env={**os.environ,'PLUGIN_DATA':str(self.p),'ASTRA_LEAN_OBSERVE':'1'}; e={'hook_event_name':'PostToolUse','tool_name':'Bash','tool_input':{'command':'SECRET'},'session_id':'PRIVATE'}; r=subprocess.run([sys.executable,str(SCRIPTS/'observe.py')],input=json.dumps(e),text=True,env=env,capture_output=True); self.assertEqual(r.stdout,''); row=json.loads((self.p/'astra-lean-events.jsonl').read_text()); self.assertEqual(set(row),{'event','time_utc_epoch'})
    def test_preview(self):
        p=self.p/'log'; p.write_text('start\nnoise\nERROR failure\nnoise\nend\n'); o=io.StringIO();
        with contextlib.redirect_stdout(o): log_preview.preview(p,1,1,1)
        self.assertIn('ERROR failure',o.getvalue()); self.assertIn('omitted',o.getvalue()); self.assertIn('noise',p.read_text())
    def test_preview_warning_flood_does_not_hide_error(self):
        p=self.p/'log'; p.write_text('warning noisy\n'*100+'ERROR actual failure\n'+'noise\n'*100)
        o=io.StringIO()
        with contextlib.redirect_stdout(o): log_preview.preview(p,1,1,2)
        self.assertIn('ERROR actual failure',o.getvalue()); self.assertIn('omitted',o.getvalue())
    def test_report(self):
        p=self.events([self.usage()]); m={'uniform_rates_usd_per_million':[8,.4,40],'attempts':[dict(task='A',replicate=1,arm=a,events=p.name,passed=s,seconds=2,quota_delta=q) for a,s,q in [('baseline',True,2),('lean',False,1)]]}; f=self.p/'m.json'; f.write_text(json.dumps(m)); r=analyze.report(f); self.assertTrue(r['paired_coverage']); self.assertEqual(r['arms']['baseline']['observed_quota_per_success'],2); self.assertIsNone(r['arms']['lean']['uniform_estimate_per_success']); self.assertFalse(r['observed_pair_gate_passed']); self.assertEqual(r['arms']['baseline']['tokens_per_success']['new_input_tokens'],20)
    def test_duplicate(self):
        p=self.events([self.usage()]); r=dict(task='A',replicate=1,arm='baseline',events=p.name,passed=True,seconds=2); f=self.p/'m.json'; f.write_text(json.dumps({'attempts':[r,r]}));
        with self.assertRaises(ValueError): analyze.report(f)
    def test_manifest(self):
        plugin=json.loads((ROOT/'plugins/astra-lean/plugin.json').read_text()); market=json.loads((ROOT/'.agents/plugins/marketplace.json').read_text()); self.assertEqual(plugin['name'],market['plugins'][0]['name']); self.assertTrue((ROOT/market['plugins'][0]['source']['path']/'skills/astra-lean/SKILL.md').is_file())
