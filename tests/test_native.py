import json,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
PLUGIN=ROOT/'plugins/astra-lean'
sys.path.insert(0,str(PLUGIN/'studio'))
import mcp_server
class NativeTests(unittest.TestCase):
    def test_manifest(self):
        m=json.loads((PLUGIN/'mcp.json').read_text())['mcpServers']['astra-lean-studio']
        self.assertEqual(m['type'],'stdio');self.assertTrue(Path(m['args'][0].replace('${PLUGIN_ROOT}',str(PLUGIN))).is_file())
        self.assertTrue(json.loads((PLUGIN/'plugin.json').read_text())['extensions']['com.openai']['requires_local_executor'])
    def test_entrypoints(self):
        t=mcp_server.tools()[0]; self.assertEqual(t['title'],'Astra Lean Studio');self.assertEqual({e['type'] for e in t['_meta']['openai/ui']['entrypoints']},{'global'});self.assertEqual(t['_meta']['ui']['resourceUri'],mcp_server.URI)
        self.assertEqual(t['inputSchema']['required'],[])
    def test_visibility(self):
        for t in mcp_server.tools():self.assertEqual(t['_meta']['ui']['visibility'],['app'])
    def test_resource(self):
        r=mcp_server.dispatch('resources/read',{'uri':mcp_server.URI})['contents'][0];self.assertEqual(r['mimeType'],'text/html;profile=mcp-app');self.assertIn('ui/initialize',r['text']);self.assertNotIn('ui/update-model-context',r['text']);self.assertNotIn('ui/message',r['text'])
