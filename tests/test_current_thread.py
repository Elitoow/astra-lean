import datetime as dt, json, os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
STUDIO=Path(__file__).resolve().parents[1]/'plugins/astra-lean/studio'
sys.path.insert(0,str(STUDIO))
import monitor, mcp_server
from test_studio import event
A='019f0aaf-4ff1-7283-993f-c36fd4380f6e'
B='019f0aaf-4ff1-7283-993f-c36fd4380f6f'
C='019f0aaf-4ff1-7283-993f-c36fd4380f70'

class CurrentThreadTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.env=patch.dict(os.environ,{'CODEX_HOME':str(self.root),'ASTRA_LEAN_HOME':str(self.root/'lean')}); self.env.start();self.addCleanup(self.env.stop)
        self.lookup=monitor.CurrentThread()
        self.server=patch.object(mcp_server,'current_thread',self.lookup);self.server.start();self.addCleanup(self.server.stop)
    def make(self,id,usage,age=0,header_id=None):
        day=dt.date.today()-dt.timedelta(days=age)
        folder=self.root/'sessions'/day.strftime('%Y/%m/%d');folder.mkdir(parents=True,exist_ok=True)
        p=folder/('rollout-'+day.isoformat()+'T10-00-00-'+id+'.jsonl')
        p.write_text(''.join(json.dumps(r)+'\n' for r in [{'type':'session_meta','payload':{'id':header_id or id,'cwd':r'C:\Users\Private\Project','instructions':'SECRET INSTRUCTIONS'}},{'type':'response_item','payload':{'text':'SECRET MESSAGE'}},event(usage)]),encoding='utf-8')
        return p
    def test_exact_not_latest_and_old_session(self):
        self.make(A,200,age=45);self.make(B,500)
        r=self.lookup.snapshot({'threadId':A})
        self.assertEqual(r['state'],'matched');self.assertEqual(r['snapshot']['usage']['input_tokens'],200)
        self.assertEqual(r['session_suffix'],A[-8:]);self.assertNotIn('SECRET',str(r));self.assertNotIn('Private',str(r))
    def test_mcp_dispatch_uses_reserved_meta(self):
        self.make(A,200);self.make(B,500)
        def request(thread):
            return mcp_server.dispatch('tools/call',{'name':'astra_current','arguments':{},'_meta':{'threadId':thread}})['structuredContent']['data']
        self.assertEqual(request(A)['snapshot']['usage']['input_tokens'],200)
        self.assertEqual(request(B)['snapshot']['usage']['input_tokens'],500)
        self.assertEqual(request(A)['snapshot']['usage']['input_tokens'],200)
    def test_missing_meta_never_scans(self):
        with patch.object(monitor,'find_thread_file',side_effect=AssertionError):
            for meta in (None,{}, {'threadId':None},{'threadId':'../../auth.json'},{'threadId':A.upper()},{'threadId':42}):
                self.assertEqual(self.lookup.snapshot(meta),{'state':'no_host_id'})
    def test_argument_cannot_override_host(self):
        self.make(A,200); self.make(B,500)
        r=mcp_server.dispatch('tools/call',{'name':'astra_current','arguments':{'threadId':B},'_meta':{'threadId':A}})
        self.assertTrue(r['isError'])
    def test_missing_exact_and_wrong_header(self):
        self.make(B,500);self.make(A,200,header_id=B)
        self.assertEqual(self.lookup.snapshot({'threadId':A}),{'state':'no_exact_session'})
        self.assertEqual(self.lookup.snapshot({'threadId':C}),{'state':'no_exact_session'})
    def test_duplicate_exact_files_fail_closed(self):
        self.make(A,200);self.make(A,500,age=1)
        self.assertEqual(self.lookup.snapshot({'threadId':A}),{'state':'no_exact_session'})
    def test_deleted_or_replaced_session_clears_cache(self):
        path=self.make(A,200);self.make(B,500)
        self.assertEqual(self.lookup.snapshot({'threadId':A})['state'],'matched')
        path.unlink()
        self.assertEqual(self.lookup.snapshot({'threadId':A}),{'state':'no_exact_session'})
        self.make(A,300,header_id=B)
        self.assertEqual(self.lookup.snapshot({'threadId':A}),{'state':'no_exact_session'})
    def test_title_latest_exact_and_privacy(self):
        self.make(A,200)
        rows=[{'id':A,'thread_name':'Antigo'},{'id':B,'thread_name':'Outro privado'},{'id':A,'thread_name':'Atualize Astra Lean'}]
        p=self.root/'session_index.jsonl';p.write_text(''.join(json.dumps(r)+'\n' for r in rows),encoding='utf-8')
        r=self.lookup.snapshot({'threadId':A});self.assertEqual(r['label'],'Atualize Astra Lean');self.assertNotIn('Outro privado',str(r))
        with p.open('a',encoding='utf-8') as f:f.write(json.dumps({'id':A,'thread_name':'SECRET '*100})+'\n')
        self.assertIn('Project',self.lookup.snapshot({'threadId':A})['label'])
    def test_symlink_not_followed(self):
        path=self.make(A,200); outside=self.root/'outside.jsonl';path.rename(outside)
        try:path.symlink_to(outside)
        except OSError:self.skipTest('Symlink privilege unavailable')
        self.assertEqual(self.lookup.snapshot({'threadId':A}),{'state':'no_exact_session'})
    def test_app_only_tool_no_arguments(self):
        t=next(x for x in mcp_server.tools() if x['name']=='astra_current')
        self.assertEqual(t['_meta']['ui']['visibility'],['app']);self.assertFalse(t['inputSchema']['properties']);self.assertFalse(t['inputSchema']['additionalProperties'])
        self.assertEqual(len(mcp_server.tools()),8)
    def test_new_session_retry_and_live_values(self):
        self.assertEqual(self.lookup.snapshot({'threadId':A}),{'state':'no_exact_session'})
        self.make(A,200);self.assertEqual(self.lookup.snapshot({'threadId':A})['snapshot']['usage']['input_tokens'],200)
        self.make(A,400);self.assertEqual(self.lookup.snapshot({'threadId':A})['snapshot']['usage']['input_tokens'],400)
