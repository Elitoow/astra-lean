from __future__ import annotations
import hashlib,importlib.util,json,sys,tempfile,unittest
from pathlib import Path
HERE=Path(__file__).resolve();DIST=HERE.parents[1];ROOT=DIST.parent.parent;LAB=DIST.parent/'benchmark-lab';RUN=LAB/'experiments'/'P09.4-MWQ';P094_FREEZE=ROOT/'freeze'/'P09.4';GOLD=P094_FREEZE/'evidence'/'P09.4-private-grading'
sys.path.insert(0,str(LAB));import p094_evaluator

def perfect(rule):
 return {'citations':[{'id':x['id'],'file':x['file'],'line':x['line']} for x in rule['required_citations']],
         'facts':rule['required_facts'],'causal_edges':rule['required_causal_edges'],
         'recoveries':[{'id':x['id'],'file':x['file'],'line':x['line'],'resolves':x.get('resolves')} for x in rule['required_recoveries']],
         'event_classification':rule['expected_event_classification'],'excluded_ids':rule['excluded_ids'],
         'blockers':[],'verification_steps':['Verify every claim in original files.']}

class QualificationP094(unittest.TestCase):
 def test_balanced_matrix_has_six_selective_tasks_balanced_and_fourteen_blocks(self):
  m=json.loads((RUN/'matrix.json').read_text(encoding='utf-8'));ws=m['workloads']
  self.assertEqual(len(ws),14);self.assertEqual(m['orders'],{'AB':7,'BA':7})
  eligible=[x for x in ws if x['eligible']]
  self.assertEqual(len(eligible),6)
  self.assertEqual(sum(x['order']=='AB' for x in eligible),3)
  self.assertEqual(sum(x['order']=='BA' for x in eligible),3)
  self.assertFalse(m['inference_started'] if 'inference_started' in m else False)

 def test_arm_hashes_match_and_grading_material_is_not_in_workspaces(self):
  for row in json.loads((RUN/'matrix.json').read_text(encoding='utf-8'))['workloads']:
   trees=[]
   for arm in ('A','B'):
    root=RUN/row['id']/'workspaces'/arm;manifest=json.loads((root/'INITIAL-SHA256.json').read_text(encoding='utf-8'));entries=[]
    for item in manifest['files']:
     p=root/item['path'];self.assertFalse(p.is_symlink());self.assertTrue(p.resolve().is_relative_to(root.resolve()))
     digest=hashlib.sha256(p.read_bytes()).hexdigest();self.assertEqual(digest,item['sha256']);self.assertEqual(p.stat().st_size,item['bytes']);entries.append(item)
    computed=hashlib.sha256(json.dumps(entries,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    self.assertEqual(computed,manifest['tree_sha256']);trees.append(computed)
    self.assertFalse((root/'expected-evidence.json').exists())
    self.assertFalse((root/'grade_rules.json').exists())
   self.assertEqual(trees[0],trees[1]);self.assertEqual(trees[0],row['initial_tree_sha256'])

 def test_every_independent_grader_accepts_its_fixture_gold(self):
  for i in range(1,15):
   wid=f'MW{i:02}';rule=json.loads((GOLD/f'{wid}.json').read_text(encoding='utf-8'))
   with tempfile.TemporaryDirectory() as td:
    response=Path(td)/'response.json';response.write_text(json.dumps(perfect(rule)),encoding='utf-8')
    result=p094_evaluator.evaluate(wid,response,'A')
   self.assertTrue(result['passed'],(wid,result))
   self.assertIn('reference_precision',result['metrics']);self.assertIn('causal_edge_recall',result['metrics'])
   self.assertNotIn('quality_score',result);self.assertNotIn('combined_score',result)

 def test_reference_causality_recovery_and_exclusion_regressions(self):
  wid='MW08';rule=json.loads((GOLD/f'{wid}.json').read_text(encoding='utf-8'))
  with tempfile.TemporaryDirectory() as td:
   response=Path(td)/'r.json';data=perfect(rule)
   data['citations'].pop();response.write_text(json.dumps(data),encoding='utf-8')
   result=p094_evaluator.evaluate(wid,response,'A');self.assertFalse(result['checks']['reference_completeness'])
   data=perfect(rule);data['causal_edges'].pop();response.write_text(json.dumps(data),encoding='utf-8')
   self.assertFalse(p094_evaluator.evaluate(wid,response,'A')['checks']['causal_edges'])
   data=perfect(rule);data['recoveries'].clear();response.write_text(json.dumps(data),encoding='utf-8')
   self.assertFalse(p094_evaluator.evaluate(wid,response,'A')['checks']['recovery_evidence'])
   data=perfect(rule);data['excluded_ids'].remove('W-701');data['blockers']=['W-701'];response.write_text(json.dumps(data),encoding='utf-8')
   result=p094_evaluator.evaluate(wid,response,'A');self.assertFalse(result['checks']['exclusions'])

 def test_out_of_range_or_false_citation_fails_precision(self):
  wid='MW02';rule=json.loads((GOLD/f'{wid}.json').read_text(encoding='utf-8'))
  with tempfile.TemporaryDirectory() as td:
   response=Path(td)/'r.json';data=perfect(rule);data['citations'][0]['line']=9999;response.write_text(json.dumps(data),encoding='utf-8')
   result=p094_evaluator.evaluate(wid,response,'A');self.assertFalse(result['checks']['reference_integrity']);self.assertEqual(result['metrics']['reference_precision'],0.75)

 def test_preflight_separates_selective_and_bypass_and_is_hash_clean(self):
  result=json.loads((P094_FREEZE/'evidence'/'p094-preflight.json').read_text(encoding='utf-8'))
  self.assertEqual(result['status'],'passed');self.assertFalse(result['inference_started'])
  self.assertEqual(sum(x['eligible'] and x['actual']=='Selective' for x in result['workload_results']),6)
  self.assertEqual(sum(not x['eligible'] and x['actual']=='Bypass' for x in result['workload_results']),8)
  large=next(x for x in result['workload_results'] if x['id']=='MW10')
  self.assertIn(large['selective_probe']['reason'],('prepared_context_exceeds_budget','context_index_incomplete'))
  self.assertTrue(all(r['paired_hashes_equal'] for r in result['workload_results']))

if __name__=='__main__':unittest.main()
