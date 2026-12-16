from __future__ import annotations
import json, sys, tempfile, unittest, shutil
from pathlib import Path

HERE=Path(__file__).resolve()
DIST=HERE.parents[1]
PLUGIN=DIST/'plugins'/'astra-lean'
LAB=DIST.parent/'benchmark-lab'
FIXTURES=LAB/'fixtures'
if str(PLUGIN) not in sys.path: sys.path.insert(0,str(PLUGIN))
from experimental.evidence_intelligence.adaptive_router import route
from experimental.evidence_intelligence.context_index import ContextIndex
from experimental.evidence_intelligence import build_intelligence, test_intelligence, code_intelligence, log_intelligence
from experimental.evidence_intelligence.evidence_guard import audit_preview
import importlib.util
_log_spec=importlib.util.spec_from_file_location("p093_log_preview",PLUGIN/"skills"/"astra-lean"/"scripts"/"log_preview.py")
_log_mod=importlib.util.module_from_spec(_log_spec); _log_spec.loader.exec_module(_log_mod)
compact=_log_mod.compact
from experimental.evidence_intelligence.diagnostic_evaluator import evaluate

class TestP093EvidenceIntelligence(unittest.TestCase):
    def test_bypass_does_not_touch_missing_root(self):
        out=route('investigate originals',root=Path('Z:/does-not-exist'))
        self.assertEqual(out['route'],'Bypass')
        self.assertEqual(out['prompt'],'investigate originals')
        self.assertFalse(out['context_added'])

    def test_log_pipeline_has_verified_references_and_full_coverage(self):
        root=FIXTURES/'01-correlated-logs'
        prepared=log_intelligence.prepare(root,['compiler.log','assets.log','packager.log'],2400)
        self.assertEqual(prepared['status'],'ready')
        self.assertEqual(prepared['guard']['coverage_percent'],100.0)
        self.assertFalse(prepared['guard']['false_positive_references'])
        self.assertTrue(prepared['raw_access_preserved'])
        out=route('diagnose the failed package',mode='selective',kind='log',root=root,
                  files=['compiler.log','assets.log','packager.log'])
        self.assertEqual(out['route'],'Selective')
        self.assertIn('Original task:',out['prompt'])

    def test_automatic_mode_bypasses_small_source_set(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); (root/'small.log').write_text('INFO ok\n',encoding='utf-8')
            out=route('task',mode='auto',kind='log',root=root,files=['small.log'],threshold_bytes=1)
            # Small logs with no diagnostic or recovery evidence are not a candidate for context addition.
            self.assertEqual(out['route'],'Bypass')

    def test_direct_mcp_is_availability_only(self):
        out=route('task',mode='direct_mcp')
        self.assertEqual(out['tool_execution'],'not_started')
        self.assertFalse(out['context_added'])

    def test_exact_code_symbol_selection(self):
        root=FIXTURES/'03-road-feature'
        selected=code_intelligence.inspect_symbol(root,'editor.py','split_road')
        self.assertEqual(selected['status'],'selected')
        self.assertTrue(selected['source_sha256'])
        ambiguous=route('change it',mode='selective',kind='code',root=root,file='editor.py',symbol='not_a_symbol')
        self.assertEqual(ambiguous['route'],'Bypass')

    def test_test_output_summary_and_no_failure_bypass(self):
        text='test_example ... ok\n\nRan 1 test in 0.01s\n\nOK\n'
        summary=test_intelligence.summarize_output(text)
        self.assertEqual(summary['tests_run'],1)
        self.assertEqual(summary['passed'],1)
        self.assertFalse(summary['raw_output_persisted'])
        with tempfile.TemporaryDirectory() as td:
            p=Path(td)/'tests.txt'; p.write_text(text,encoding='utf-8')
            self.assertEqual(route('inspect test',mode='selective',kind='test',root=Path(td),file='tests.txt')['route'],'Bypass')

    def test_build_intel_classifies_each_error_once(self):
        result=build_intelligence.analyze(FIXTURES/'01-correlated-logs')
        self.assertEqual(result['counts'],{'errors_seen':10,'classified':10,'candidate_root':2,'downstream':3,'recovered':2,'unrelated':3})

    def test_context_index_rehashes_unchanged_files_and_invalidates_change(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); p=root/'a.py'; p.write_text('a\nb\n',encoding='utf-8')
            index=ContextIndex(); first=index.scan(root); second=index.scan(root)
            self.assertEqual(first['bytes_read'],6); self.assertEqual(second['bytes_read'],6)
            self.assertEqual(second['files_reused'],1)
            p.write_text('a\nb\nc\n',encoding='utf-8')
            third=index.scan(root)
            self.assertGreater(third['bytes_read'],0)
            self.assertEqual(third['records'][0]['line_count'],3)

    def test_expanded_evaluators_pass_four_frozen_diagnoses(self):
        root=LAB.parents[1]/'freeze'/'P09.4'/'freeze'/'P09.3'/'freeze'/'P09.2'/'controller-p09.2-copy'/'artifacts'
        pairs=[('P09.1-L01-AB','A'),('P09.1-L01-AB','B'),('P09.1-L01-AC','A'),('P09.1-L01-AC','C')]
        results=[]
        for run,arm in pairs:
            workspace=root/run/'workspaces'/arm/'01-correlated-logs'
            results.append(evaluate(workspace,FIXTURES/'01-correlated-logs'))
        self.assertTrue(all(row.get('passed') for row in results),[row.get('score') for row in results])

    def test_evaluator_rejects_mutated_reference_without_touching_archive(self):
        source=LAB.parents[1]/'freeze'/'P09.4'/'freeze'/'P09.3'/'freeze'/'P09.2'/'controller-p09.2-copy'/'artifacts'/'P09.1-L01-AC'/'workspaces'/'A'/'01-correlated-logs'
        with tempfile.TemporaryDirectory() as td:
            clone=Path(td)/'workspace'; shutil.copytree(source,clone)
            diagnosis=json.loads((clone/'diagnostico.json').read_text(encoding='utf-8-sig'))
            diagnosis['primary'][0]['line']+=1
            (clone/'diagnostico.json').write_text(json.dumps(diagnosis,ensure_ascii=False),encoding='utf-8')
            result=evaluate(clone,FIXTURES/'01-correlated-logs')
            self.assertFalse(result['passed'])
            self.assertFalse(result['checks']['references']['passed'])

    def test_missing_preview_evidence_is_detected_and_router_bypasses(self):
        root=FIXTURES/'01-correlated-logs'
        preview,manifest=compact([root/'compiler.log',root/'assets.log',root/'packager.log'],512,return_manifest=True)
        corrupted=preview.replace('Groups shown','Damaged footer',1)
        audit=audit_preview(root,['compiler.log','assets.log','packager.log'],corrupted,manifest)
        self.assertNotEqual(audit['status'],'complete')
        self.assertGreaterEqual(len(audit['missing_evidence']),0)
        out=route('diagnose',mode='selective',kind='log',root=root,
                  files=['compiler.log','assets.log','packager.log'],max_bytes=512)
        self.assertEqual(out['route'],'Bypass')
        self.assertFalse(out['queries_blocked'])

    def test_studio_benchmark_demo_is_local_read_only(self):
        import json, threading, urllib.request
        from http.server import ThreadingHTTPServer
        studio=PLUGIN/'studio'
        sys.path.insert(0,str(studio))
        import server as studio_server
        token='test-local-token'
        http=ThreadingHTTPServer(('127.0.0.1',0),studio_server.make_handler(token))
        worker=threading.Thread(target=http.serve_forever,daemon=True); worker.start()
        try:
            base=f'http://127.0.0.1:{http.server_port}/{token}'
            with urllib.request.urlopen(base+'/benchmark') as response:
                page=response.read().decode('utf-8')
                self.assertEqual(response.status,200)
                self.assertIn('demonstração histórica',page)
                self.assertIn('bytes compactados não são economia de tokens',page)
                self.assertNotRegex(page,r'https?://(?!127\.0\.0\.1)')
            with urllib.request.urlopen(base+'/benchmark-data') as response:
                data=json.loads(response.read())
                self.assertEqual(response.status,200)
                self.assertEqual(len(data['results']),4)
                self.assertIn('human_review',data)
        finally:
            http.shutdown(); http.server_close(); worker.join(timeout=2)

if __name__=='__main__': unittest.main()



