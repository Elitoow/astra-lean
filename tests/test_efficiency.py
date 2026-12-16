import datetime as dt
import json, os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
STUDIO=Path(__file__).resolve().parents[1]/'plugins/astra-lean/studio'
sys.path.insert(0,str(STUDIO))
import efficiency as e, mcp_server
from test_studio import event
A='019f0aaf-4ff1-7283-993f-c36fd4380f6e'
B='019f0aaf-4ff1-7283-993f-c36fd4380f6f'
C='019f0aaf-4ff1-7283-993f-c36fd4380f70'
NOW=dt.datetime.now(dt.timezone.utc)

def record(id='resp_a',owner=A,model='gpt-6.3-astra',i=100,c=80,o=20,age=0):
    return {'type':'token_usage_record','timestamp':(NOW-dt.timedelta(days=age,seconds=2)).isoformat(),'payload':{'response_id':id,'thread_id':owner,'model':model,'usage':{'input_tokens':i,'cached_input_tokens':c,'output_tokens':o,'reasoning_output_tokens':5,'total_tokens':i+o},'thread_token_usage':{'total_tokens':999999}}}

def command(cid,args,age=0):
    return {'type':'response_item','timestamp':(NOW-dt.timedelta(days=age,seconds=1)).isoformat(),'payload':{'type':'function_call','name':'exec_command','call_id':cid,'arguments':args}}

class EfficiencyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.env=patch.dict(os.environ,{'CODEX_HOME':str(self.root)});self.env.start();self.addCleanup(self.env.stop)
    def file(self,thread,*events,cwd=r'C:\Users\PRIVATE\Project',day=None):
        folder=self.root/'sessions'/(day or NOW.date()).strftime('%Y/%m/%d');folder.mkdir(parents=True,exist_ok=True)
        p=folder/f'rollout-example-{thread}.jsonl'
        rows=[{'type':'session_meta','payload':{'id':thread,'cwd':cwd,'instructions':'SECRET'}}]+list(events)
        p.write_text(''.join(json.dumps(r)+'\n' for r in rows),encoding='utf-8');return p
    def report(self,d=7): return e.report(d,self.root,NOW)
    def test_unique_response_not_cumulative(self):
        a=record();b=record('resp_b',i=300,c=200,o=30)
        self.file(A,a,a,event(10000,7000),b)
        r=self.report();self.assertEqual(r['total']['total_tokens'],450);self.assertEqual(r['total']['new_input_tokens'],120);self.assertEqual(r['total']['responses'],2);self.assertEqual(r['coverage']['duplicate_responses'],1);self.assertAlmostEqual(r['total']['cache_percent'],70)
    def test_fork_and_old_resumed(self):
        old=NOW.date()-dt.timedelta(days=90);a=record()
        self.file(A,a,day=old);self.file(B,a,record('resp_b',owner=B),cwd=r'D:\Other\Project')
        r=self.report();self.assertEqual(r['total']['responses'],2);self.assertEqual(len(r['projects']),2);self.assertEqual(r['coverage']['inherited_records'],1)
        self.assertNotIn('PRIVATE',str(r));self.assertNotIn('SECRET',str(r));self.assertNotIn('resp_a',str(r))
    def test_duplicate_cross_file_unknown_owner(self):
        a=record();a['payload'].pop('thread_id');self.file(A,a);self.file(B,a);self.assertEqual(self.report()['total']['responses'],1)
    def test_conflict_excluded(self):
        self.file(A,record(),record(i=200),record());r=self.report();self.assertIsNone(r['total']['total_tokens']);self.assertEqual(r['coverage']['conflicting_responses'],1)
    def test_period_and_model(self):
        self.file(A,record(age=1),record('resp_b',model='gpt-6-luna'),record('resp_c',age=15,model=None))
        self.assertEqual(self.report(1)['total']['responses'],1);self.assertEqual(self.report(7)['total']['responses'],2);r=self.report(30);self.assertEqual(r['total']['responses'],3);self.assertEqual(len(r['days']),30);self.assertEqual(r['coverage']['unknown_model_responses'],1);self.assertIn('Não informado',[x['label'] for x in r['models']])
    def test_missing_cache_not_zero(self):
        self.file(A,record(),record('resp_b',c=101));r=self.report();self.assertIsNone(r['total']['cached_input_tokens']);self.assertIsNone(r['total']['cache_percent']);self.assertIsNone(r['total']['new_input_tokens']);self.assertEqual(r['total']['total_tokens'],240)
    def test_invalid_record_and_legacy(self):
        a=record();a['payload']['usage']['total_tokens']=12345
        self.file(A,a);self.file(B,event(stamp=(NOW-dt.timedelta(seconds=1)).isoformat()));r=self.report();self.assertEqual(r['coverage']['legacy_files'],1);self.assertEqual(r['coverage']['missing_response_fields'],1);self.assertIsNone(r['total']['total_tokens'])
    def test_repeat_is_signal_not_savings(self):
        self.file(A,command('call_1','SECRET COMMAND'),command('call_1','SECRET COMMAND'),command('call_2','SECRET COMMAND'),command('call_3','OTHER'));r=self.report();self.assertEqual(r['coverage']['exec_calls'],3);self.assertEqual(r['coverage']['repeated_exec_calls'],1);self.assertNotIn('SECRET COMMAND',str(r));self.assertNotIn('call_1',str(r))
    def test_snapshot_not_sum(self):
        a=event(limits={'limit_id':'codex','primary':{'used_percent':20,'window_minutes':300,'resets_at':100}},stamp=(NOW-dt.timedelta(seconds=4)).isoformat());b=event(limits={'limit_id':'codex','primary':{'used_percent':25,'window_minutes':300,'resets_at':100}},stamp=(NOW-dt.timedelta(seconds=2)).isoformat());self.file(A,a,b);r=self.report();self.assertEqual(r['limits'][0]['used_percent'],25);self.assertEqual(len(r['daily_limits']),1);self.assertEqual(r['coverage']['limit_snapshots'],2)
    def test_bounds_and_partial(self):
        p=self.file(A,record());self.file(B,record('resp_b',owner=B));
        with patch.object(e,'MAX_FILES',1): self.assertIn('scan_bound',self.report()['flags'])
        with patch.object(e,'MAX_BYTES',1): self.assertIn('byte_bound',self.report()['flags'])
        with p.open('ab') as f:f.write(b'{"token_usage_record":')
        self.assertIn('partial_or_oversize_record',self.report()['flags'])
    def test_outside_symlink(self):
        p=self.file(A,record());outside=self.root/'outside.jsonl';p.rename(outside)
        try:p.symlink_to(outside)
        except OSError:self.skipTest('Symlink privilege unavailable')
        r=self.report();self.assertEqual(r['total']['responses'],0);self.assertEqual(r['coverage']['skipped_files'],1)
    def test_invalid_args_and_mcp(self):
        for days in (True,0,8,'7'):
            with self.assertRaises(ValueError):e.report(days,self.root,NOW)
        with patch.object(e,'report',return_value={'ok':True}) as spy:
            self.assertEqual(mcp_server.call('astra_efficiency',{'days':7}),{'ok':True});spy.assert_called_once_with(7)
        with self.assertRaises(ValueError):mcp_server.call('astra_efficiency',{'days':7,'root':'secret'})
        t=next(t for t in mcp_server.tools() if t['name']=='astra_efficiency');self.assertEqual(t['_meta']['ui']['visibility'],['app']);self.assertFalse(t['annotations']['readOnlyHint'])
    def test_no_implicit_scan(self):
        with patch.object(e,'report',side_effect=AssertionError):
            mcp_server.call('astra_studio',{});mcp_server.call('astra_band',{});mcp_server.dispatch('resources/read',{'uri':mcp_server.URI})
    def test_empty(self):
        r=self.report();self.assertIn('sessions_unavailable',r['flags']);self.assertEqual(r['total']['responses'],0);self.assertIsNone(r['total']['total_tokens'])
