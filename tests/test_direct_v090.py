import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

DIRECT=Path(__file__).resolve().parents[1]/'plugins/astra-lean/direct'
sys.path.insert(0,str(DIRECT))
import direct_logs, quota_probe

class DirectTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);(self.root/'build.log').write_text('INFO boot\nERROR E123 failed\nRECOVERED E123\n')
    def test_evidence(self):
        t=direct_logs.evidence(self.root,['build.log'],512)
        self.assertIn('F1:2 ERROR E123 failed',t);self.assertIn('RECOVERED E123',t);self.assertLessEqual(len(t.encode()),512)
    def test_refuses_other_files(self):
        for f in ('../build.log','C:build.log','x/build.log','x\\build.log','secret.txt','missing.log'):
            with self.subTest(f=f), self.assertRaises((ValueError,OSError)):direct_logs.validate(self.root,[f])
    def test_refuses_duplicate(self):
        with self.assertRaises(ValueError):direct_logs.validate(self.root,['build.log','build.log'])
    def test_refuses_symlink(self):
        try:(self.root/'link.log').symlink_to(self.root/'build.log')
        except OSError:self.skipTest('symlink unavailable')
        with self.assertRaises(ValueError):direct_logs.validate(self.root,['link.log'])
    def test_refuses_hardlink(self):
        import os
        try:os.link(self.root/'build.log',self.root/'hard.log')
        except OSError:self.skipTest('hardlink unavailable')
        with self.assertRaises(ValueError):direct_logs.validate(self.root,['hard.log'])
    def test_arguments_cannot_select_other_files(self):
        for a in ({'path':'secret.log'},{'files':['secret.log']},[],None):
            self.assertTrue(direct_logs.dispatch('tools/call',{'name':'compact_logs','arguments':a},self.root,['build.log'],512)['isError'])
    def test_stdio(self):
        requests=[{'id':1,'method':'initialize','params':{'protocolVersion':'2025-11-25'}},{'method':'notifications/initialized'},{'id':2,'method':'tools/list'},{'id':3,'method':'tools/call','params':{'name':'compact_logs','arguments':{}}}]
        cmd=[sys.executable,str(DIRECT/'direct_logs.py'),'--root',str(self.root),'--file','build.log','--max-bytes','512']
        proc=subprocess.run(cmd,input='\n'.join(map(json.dumps,requests))+'\n',encoding='utf-8',capture_output=True,timeout=5,check=True)
        a,b,c=map(json.loads,proc.stdout.splitlines());self.assertEqual(a['result']['protocolVersion'],'2025-11-25');self.assertEqual(len(b['result']['tools']),1);self.assertIn('ERROR E123',c['result']['content'][0]['text'])
    def test_overrides_only(self):
        cmd=[sys.executable,str(DIRECT/'direct_logs.py'),'--root',str(self.root),'--file','build.log','--overrides']
        p=subprocess.run(cmd,capture_output=True,encoding='utf-8',timeout=5,check=True);a=json.loads(p.stdout)
        self.assertEqual(a[::2],['-c']*5);self.assertIn('mcp_servers.astra_lean_direct.required=true',a)
        self.assertNotIn('--authorize-inference',' '.join(a))

class QuotaTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,1,1,tzinfo=timezone.utc);t=int(self.now.timestamp())+10000
        self.data={'rateLimits':{'limitId':'codex','primary':{'usedPercent':41,'windowDurationMins':300,'resetsAt':t},'secondary':{'usedPercent':56,'windowDurationMins':10080,'resetsAt':t},'rateLimitReachedType':None}}
    def test_normalize(self):
        q=quota_probe.normalize(self.data,self.now);self.assertEqual(q['secondary']['used_percent'],56);self.assertEqual(q['primary']['window_minutes'],300);self.assertIn('receipt',q['timestamp_semantics'])
    def test_multi_bucket(self):
        x=self.data['rateLimits'];self.data['rateLimitsByLimitId']={'codex':x,'other':{'limitId':'other'}};self.assertEqual(quota_probe.normalize(self.data,self.now)['limit_id'],'codex')
        del self.data['rateLimitsByLimitId']['codex'];self.assertRaises(ValueError,quota_probe.normalize,self.data,self.now)
    def test_fail_closed_windows(self):
        for key,val in [('usedPercent',True),('usedPercent',float('nan')),('usedPercent',101),('windowDurationMins',15),('resetsAt',0)]:
            w=self.data['rateLimits']['primary'];old=w[key];w[key]=val
            with self.subTest(key=key,val=val),self.assertRaises(ValueError):quota_probe.normalize(self.data,self.now)
            w[key]=old
        self.data['rateLimits']['secondary']=None;self.assertRaises(ValueError,quota_probe.normalize,self.data,self.now)
    def test_probe_protocol_simulated(self):
        # Real subprocess, simulated app-server; no actual credentials or network.
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'fake.py';p.write_text('''import sys,json,time\nfor line in sys.stdin:\n m=json.loads(line); method=m['method']\n if method=='initialized': continue\n if method=='initialize': r={}\n elif method=='account/read': r={'account':{'type':'chatgpt','email':'private@example.test'}}\n elif method=='account/rateLimits/read':\n  t=int(time.time())+3600; r={'rateLimits':{'limitId':'codex','primary':{'usedPercent':43,'windowDurationMins':300,'resetsAt':t},'secondary':{'usedPercent':56,'windowDurationMins':10080,'resetsAt':t}}}\n else: raise RuntimeError('unexpected method')\n print(json.dumps({'id':m['id'],'result':r}),flush=True)\n''')
            original=subprocess.Popen
            def launch(args,**kwargs):
                self.assertEqual(args[1:],['app-server']);return original([sys.executable,str(p)],**kwargs)
            with patch.object(quota_probe.subprocess,'Popen',side_effect=launch):q=quota_probe.probe(sys.executable,5)
            self.assertEqual(q['secondary']['used_percent'],56);self.assertNotIn('private@example.test',json.dumps(q))
    def test_rejects_api_auth(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'fake.py';p.write_text('''import sys,json\nfor line in sys.stdin:\n m=json.loads(line)\n if m['method']=='initialized':continue\n assert m['method'] in ('initialize','account/read')\n print(json.dumps({'id':m['id'],'result':{'account':{'type':'apiKey'}}}),flush=True)\n''')
            original=subprocess.Popen
            with patch.object(quota_probe.subprocess,'Popen',side_effect=lambda a,**kw:original([sys.executable,str(p)],**kw)):
                with self.assertRaises(ValueError):quota_probe.probe(sys.executable,5)

if __name__=='__main__':unittest.main()
