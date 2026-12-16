import datetime as dt, json, os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
STUDIO=Path(__file__).resolve().parents[1]/'plugins/astra-lean/studio'
sys.path.insert(0,str(STUDIO))
import monitor, mcp_server
from test_studio import event

class BandTests(unittest.TestCase):
    def test_separate_entrypoints(self):
        tools={x['name']:x for x in mcp_server.tools()}
        studio,band=tools['astra_studio'],tools['astra_band']
        self.assertEqual(studio['_meta']['openai/ui']['entrypoints'],[{'type':'global'}])
        self.assertEqual(band['_meta']['openai/ui']['entrypoints'],[{'type':'thread'}])
        self.assertNotEqual(studio['_meta']['ui']['resourceUri'],band['_meta']['ui']['resourceUri'])
        self.assertEqual(band['inputSchema']['required'],[])
    def test_band_resource(self):
        r=mcp_server.dispatch('resources/read',{'uri':mcp_server.BAND_URI})['contents'][0]
        self.assertIn('data-view="band"',r['text']); self.assertIn('ui/initialize',r['text'])
        self.assertNotIn('ui/message',r['text']);self.assertNotIn('ui/update-model-context',r['text'])
        self.assertEqual(len(mcp_server.dispatch('resources/list',{})['resources']),2)
    def test_open_does_not_discover(self):
        with patch.object(mcp_server.registry,'discover',side_effect=AssertionError):
            self.assertIn('mode',mcp_server.call('astra_band',{}))
            self.assertIn('mode',mcp_server.call('astra_studio',{}))
    def test_stable_selection_and_privacy(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'CODEX_HOME':tmp}):
            folder=Path(tmp)/'sessions'/dt.date.today().strftime('%Y/%m/%d');folder.mkdir(parents=True)
            a=folder/'rollout-first.jsonl'; b=folder/'rollout-second.jsonl'
            meta={'type':'session_meta','payload':{'cwd':r'C:\Users\Private\Project A','instructions':'SECRET'}}
            a.write_text(json.dumps(meta)+'\n'+json.dumps(event(100))+'\n')
            reg=monitor.SessionRegistry(); rows=reg.discover(); key=rows[0]['id']
            self.assertIn('Project A',rows[0]['label']); self.assertNotIn('Private',str(rows));self.assertNotIn('SECRET',str(rows))
            b.write_text(json.dumps(event(300))+'\n');os.utime(b,(a.stat().st_mtime+10,)*2)
            self.assertNotEqual(reg.discover()[0]['id'],key)
            self.assertEqual(reg.snapshot(key)['usage']['input_tokens'],100)
            with self.assertRaises(ValueError):reg.snapshot('unlisted')
            with self.assertRaises(ValueError):reg.snapshot(0)
    def test_profile_shared(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{'ASTRA_LEAN_HOME':tmp}):
            mcp_server.call('astra_set_profile',{'mode':'economy'})
            self.assertEqual(mcp_server.call('astra_band',{})['mode'],'economy')
            self.assertEqual(mcp_server.call('astra_studio',{})['mode'],'economy')
