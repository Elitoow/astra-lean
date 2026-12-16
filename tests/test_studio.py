import datetime as dt, json, os, sys, tempfile, threading, unittest, subprocess, urllib.request, urllib.error
from unittest.mock import patch
from pathlib import Path
from http.server import ThreadingHTTPServer
STUDIO=Path(__file__).resolve().parents[1]/'plugins/astra-lean/studio'
sys.path.insert(0,str(STUDIO))
import monitor, server, mcp_server

def event(i=100,c=70,o=20,limits=None,stamp='2026-12-14T12:00:00Z'):
    return {'type':'event_msg','timestamp':stamp,'payload':{'type':'token_count','info':{'total_token_usage':{'input_tokens':i,'cached_input_tokens':c,'output_tokens':o,'reasoning_output_tokens':5,'total_tokens':i+o},'model_context_window':200000},'rate_limits':limits}}

class StudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name); self.addCleanup(self.tmp.cleanup)
        self.env=patch.dict(os.environ,{'ASTRA_LEAN_HOME':str(self.root/'lean'),'CODEX_HOME':str(self.root/'codex')});self.env.start();self.addCleanup(self.env.stop)
        self.file=self.root/'codex/sessions'/dt.date.today().strftime('%Y/%m/%d')/'rollout-test.jsonl';self.file.parent.mkdir(parents=True)
    def write(self,*rows): self.file.write_text(''.join(json.dumps(x)+'\n' for x in rows),encoding='utf-8')
    def test_cumulative(self):
        self.write(event(),event(),event(200,100,30)); s=monitor.read_snapshot(self.file);self.assertEqual(s['usage']['input_tokens'],200);self.assertEqual(s['cache_percent'],50)
    def test_limits_not_fabricated(self):
        self.write(event()); self.assertIsNone(monitor.read_snapshot(self.file)['limits'])
    def test_limits_snapshot(self):
        self.write(event(limits={'primary':{'used_percent':30,'window_minutes':300,'resets_at':1234}}),event(stamp='later'));s=monitor.read_snapshot(self.file);self.assertEqual(s['limits'][0]['used_percent'],30);self.assertNotEqual(s['limits_at'],s['usage_at'])
    def test_invalid_counters(self):
        self.write(event(c=101));self.assertIsNone(monitor.read_snapshot(self.file)['cache_percent'])
    def test_partial_record(self):
        self.write(event());
        with self.file.open('ab') as f:f.write(b'{"type":')
        self.assertEqual(monitor.read_snapshot(self.file)['invalid_records'],0)
    def test_privacy(self):
        self.write({'type':'response_item','payload':{'text':'SECRET MARKER'}},event());self.assertNotIn('SECRET MARKER',json.dumps(monitor.read_snapshot(self.file)))
    def test_profile(self):
        self.assertEqual(monitor.profile(),'balanced');monitor.set_profile('off');self.assertEqual(monitor.profile(),'off');self.assertRaises(ValueError,monitor.set_profile,'bad')
    def test_discovery(self):
        self.write(event());(self.root/'codex/auth.json').write_text('secret');self.assertEqual(monitor.recent_sessions(),[self.file])
    def test_stdio(self):
        self.write(event());reqs=[{'jsonrpc':'2.0','id':i,'method':m,'params':p} for i,(m,p) in enumerate([('initialize',{'protocolVersion':'2025-11-25'}),('tools/list',{}),('resources/read',{'uri':mcp_server.URI}),('tools/call',{'name':'astra_sessions'}),('tools/call',{'name':'astra_snapshot','arguments':{'id':monitor.session_key(self.file)}})])]; out=subprocess.check_output([sys.executable,str(STUDIO/'mcp_server.py')],input=''.join(json.dumps(x)+'\n' for x in reqs),text=True);rs=[json.loads(l)['result'] for l in out.splitlines()];self.assertIn('tools',rs[1]);self.assertIn('ASTRA LEAN',rs[2]['contents'][0]['text']);self.assertEqual(rs[4]['structuredContent']['data']['usage']['input_tokens'],100)
    def test_http(self):
        self.write(event()); http=ThreadingHTTPServer(('127.0.0.1',0),server.make_handler('test-secret')); t=threading.Thread(target=http.serve_forever,daemon=True);t.start()
        try:
            base=f'http://127.0.0.1:{http.server_port}/test-secret/'
            def post(route,d):return json.load(urllib.request.urlopen(urllib.request.Request(base+route,data=json.dumps(d).encode(),headers={'Content-Type':'application/json'})))
            index=urllib.request.urlopen(base).read(); self.assertIn(b'ASTRA LEAN',index); self.assertIn(b'Arena Leaderboard',index); self.assertIn(b'Arena Leaderboard',urllib.request.urlopen(base+'benchmark').read()); self.assertIn(b'ARENA-01',urllib.request.urlopen(base+'arena-leaderboard').read()); arena=json.load(urllib.request.urlopen(base+'arena-leaderboard-data')); self.assertEqual(len(arena['participants']),10); self.assertTrue(all(x['results'] is None for x in arena['participants'])); self.assertEqual(len(arena['models']),4); self.assertEqual(len(post('sessions',{})),1);self.assertEqual(post('snapshot',{'id':monitor.session_key(self.file)})['usage']['input_tokens'],100);self.assertEqual(post('profile',{'mode':'economy'})['mode'],'economy');self.assertEqual(json.load(urllib.request.urlopen(base+'profile'))['mode'],'economy')
            global_report=post('efficiency',{'days':7});self.assertEqual(global_report['period_days'],7);self.assertIsNone(global_report['total']['total_tokens'])
            with self.assertRaises(urllib.error.HTTPError):post('efficiency',{'days':7,'root':'unsafe'})
            with self.assertRaises(urllib.error.HTTPError) as e: urllib.request.urlopen(base.replace('test-secret','wrong'))
            self.assertEqual(e.exception.code,403)
            with self.assertRaises(urllib.error.HTTPError) as e: urllib.request.urlopen(urllib.request.Request(base+'profile',headers={'Origin':'https://evil.example'}))
            self.assertEqual(e.exception.code,403)
            with self.assertRaises(urllib.error.HTTPError):post('snapshot',{'id':-1})
        finally:http.shutdown();http.server_close();t.join()
if __name__=='__main__':unittest.main()
