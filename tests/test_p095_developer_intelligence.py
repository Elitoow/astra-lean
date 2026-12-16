from __future__ import annotations
import json,os,sys,tempfile,unittest
from unittest.mock import patch
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
PLUGIN=ROOT/"plugins"/"astra-lean"
sys.path.insert(0,str(PLUGIN))
from experimental.evidence_intelligence.code_intelligence import inspect_symbol,inspect_project
import experimental.evidence_intelligence.code_intelligence as code_intelligence
from experimental.evidence_intelligence.context_index import ContextIndex
from experimental.evidence_intelligence.test_intelligence import summarize_output,summarize_trx
from experimental.evidence_intelligence.build_intelligence import analyze_native
from experimental.evidence_intelligence.unity_references import scan as scan_unity
from experimental.evidence_intelligence.adaptive_router import route

class P095CodeParserTests(unittest.TestCase):
    def test_typescript_ast_selects_exact_symbol_and_imports(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/"x.ts").write_text("export function x(a: number) { return a; }\n",encoding="utf-8")
            (root/"src.ts").write_text("import { x } from './x';\nexport function target(a: number) { return x(a); }\n",encoding="utf-8")
            result=inspect_symbol(root,"src.ts","target")
            self.assertEqual(result["status"],"selected");self.assertEqual(result["parser"],"typescript")
            self.assertEqual(result["imports"][0]["specifier"],"./x");self.assertEqual(result["imports"][0]["targets"],["x.ts"])
            self.assertEqual(result["selected_lines"][1]["line"],2)
            self.assertEqual(result["reference_semantics"],"syntactic_only")

    def test_javascript_and_tsx_are_parsed_by_typescript_grammar(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/"view.tsx").write_text("export function View(){ return <div/>; }\n",encoding="utf-8")
            self.assertEqual(inspect_symbol(root,"view.tsx","View")["status"],"selected")

    def test_roslyn_parses_csharp_declaration_and_usings(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/"Road.cs").write_text("using System;\nclass Road { int Count() { return 1; } }\n",encoding="utf-8")
            result=inspect_symbol(root,"Road.cs","Count")
            self.assertEqual(result["status"],"selected");self.assertEqual(result["parser"],"csharp")
            self.assertEqual(result["imports"][0]["specifier"],"System")

    def test_ambiguous_or_invalid_source_bypasses(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/"a.ts").write_text("function duplicate(){}",encoding="utf-8");(root/"b.js").write_text("function duplicate(){}",encoding="utf-8")
            self.assertEqual(inspect_project(root,"duplicate")["reason"],"symbol_missing_or_ambiguous")
            (root/"bad.ts").write_text("function broken( {",encoding="utf-8")
            self.assertEqual(inspect_symbol(root,"bad.ts","broken")["status"],"incomplete")

    def test_unavailable_syntax_parser_bypasses_and_preserves_original_access(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/"source.ts").write_text("export function target(){}",encoding="utf-8")
            with patch.object(code_intelligence,"_parse",side_effect=RuntimeError("parser missing")):
                result=inspect_symbol(root,"source.ts","target")
            self.assertEqual(result["status"],"incomplete")
            self.assertEqual(result["reason"],"parser_unavailable_or_failure")
            self.assertTrue(result["raw_access_preserved"])
            self.assertFalse(result["query_blocked"])

    def test_project_parser_resource_cap_bypasses_without_partial_binding(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            for i in range(65):(root/f"m{i}.js").write_text(f"export const x{i}=1;",encoding="utf-8")
            result=inspect_project(root,"absent")
            self.assertEqual(result["status"],"incomplete");self.assertEqual(result["reason"],"external_parser_file_limit")

    def test_router_preserves_bypass_for_missing_exact_symbol(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/"x.js").write_text("export const value=1",encoding="utf-8")
            result=route("explain",mode="selective",kind="code",root=root,file="x.js",symbol="missing")
            self.assertEqual(result["route"],"Bypass");self.assertTrue(result["raw_access_preserved"])

    def test_unresolved_or_ambiguous_relative_dependency_bypasses(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/"main.ts").write_text("import {x} from './dep'; export function target(){return x;}\n",encoding="utf-8")
            result=inspect_symbol(root,"main.ts","target")
            self.assertEqual(result["status"],"incomplete");self.assertEqual(result["reason"],"local_dependency_unresolved_or_ambiguous")
            (root/"dep.ts").write_text("export const x=1;",encoding="utf-8");(root/"dep.js").write_text("export const x=1;",encoding="utf-8")
            self.assertEqual(inspect_symbol(root,"main.ts","target")["status"],"incomplete")

class P095TestAndBuildTests(unittest.TestCase):
    def test_jest_summary(self):
        result=summarize_output("FAIL src/a.test.js\nTest Suites: 1 failed, 1 total\nTests: 1 failed, 2 passed, 3 total\n")
        self.assertEqual(result["format"],"jest");self.assertEqual(result["failed"],1);self.assertEqual(result["tests_run"],3)

    def test_dotnet_test_summary_and_failures(self):
        result=summarize_output("Failed A.B.Test [2 ms]\nFailed! - Failed: 1, Passed: 4, Skipped: 0, Total: 5, Duration: 0.2s\n")
        self.assertEqual(result["format"],"dotnet_test");self.assertEqual(result["failures"],["A.B.Test"])
        self.assertEqual(result["passed"],4)

    def test_trx_counts_and_rejects_dtd(self):
        trx='<TestRun xmlns="urn:test"><ResultSummary><Counters total="2" executed="2" passed="1" failed="1"/></ResultSummary><Results><UnitTestResult testName="ok" outcome="Passed"/><UnitTestResult testName="bad" outcome="Failed"/></Results></TestRun>'
        result=summarize_trx(trx);self.assertEqual(result["failed"],1);self.assertEqual(result["failures"],["bad"])
        self.assertFalse(summarize_trx('<!DOCTYPE x [<!ENTITY y "z">]><TestRun/>')["summary_found"])

    def test_native_build_parses_source_references_and_unknown_forces_incomplete(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/"build.log").write_text("Assets/A.cs(7,3): error CS1002: ; expected\n",encoding="utf-8")
            parsed=analyze_native(root,["build.log"])
            self.assertTrue(parsed["coverage_complete"]);self.assertEqual(parsed["errors"][0]["source_line"],7)
            (root/"build.log").write_text("Build failed with unknown diagnostic\n",encoding="utf-8")
            self.assertFalse(analyze_native(root,["build.log"])["coverage_complete"])

class P095UnityAndIndexTests(unittest.TestCase):
    def test_unity_guid_asmdef_and_serialized_reference(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);guid="a"*32
            (root/"Code.cs.meta").write_text("fileFormatVersion: 2\nguid: "+guid+"\n",encoding="utf-8")
            (root/"Core.asmdef").write_text(json.dumps({"name":"Core","references":[]}),encoding="utf-8")
            (root/"Scene.unity").write_text("  m_Script: {fileID: 11500000, guid: "+guid+", type: 3}\n",encoding="utf-8")
            result=scan_unity(root);self.assertEqual(result["status"],"complete")
            self.assertEqual(result["serialized_references"][0]["targets"],["Code.cs"])

    def test_unity_duplicate_guid_bypasses(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);guid="b"*32
            for name in ("A.cs","B.cs"):(root/(name+".meta")).write_text("guid: "+guid+"\n",encoding="utf-8")
            (root/"Asset.prefab").write_text("m_Script: {fileID: 1, guid: "+guid+", type: 3}\n",encoding="utf-8")
            self.assertEqual(scan_unity(root)["status"],"needs_review")

    def test_unity_missing_guid_target_is_incomplete(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/"Asset.prefab").write_text("m_Script: {fileID: 1, guid: "+"c"*32+", type: 3}\n",encoding="utf-8")
            result=scan_unity(root);self.assertEqual(result["status"],"needs_review")
            routed=route("inspect Unity ref",mode="selective",kind="unity",root=root)
            self.assertEqual(routed["route"],"Bypass")

    def test_index_file_cap_marks_coverage_partial(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);(root/"a.py").write_text("x=1");(root/"b.py").write_text("y=2")
            result=ContextIndex().scan(root,max_files=1)
            self.assertEqual(result["coverage"],"partial");self.assertEqual(result["files_indexed"],1)

    def test_context_route_uses_project_scoped_persistent_database(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/"project";root.mkdir();(root/"a.py").write_text("def target(): return 1\n",encoding="utf-8")
            cache=Path(td)/"cache";old=os.environ.get("ASTRA_LEAN_CONTEXT_INDEX_HOME");os.environ["ASTRA_LEAN_CONTEXT_INDEX_HOME"]=str(cache)
            try:
                result=route("index this",mode="selective",kind="context",root=root,max_bytes=512)
                self.assertEqual(result["route"],"Selective")
                files=list(cache.glob("*.sqlite3"));self.assertEqual(len(files),1)
                self.assertNotIn("def target",files[0].read_bytes().decode("latin1"))
            finally:
                if old is None:os.environ.pop("ASTRA_LEAN_CONTEXT_INDEX_HOME",None)
                else:os.environ["ASTRA_LEAN_CONTEXT_INDEX_HOME"]=old

    def test_persistent_index_detects_same_size_same_mtime_content_change(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/"project";root.mkdir();p=root/"a.cs";p.write_text("class A {}\n",encoding="utf-8")
            db=Path(td)/"cache.sqlite3";index=ContextIndex(db)
            first=index.scan(root);second=index.scan(root)
            self.assertTrue(first["persistent"]);self.assertEqual(second["files_reused"],1);self.assertGreater(second["bytes_read"],0)
            old=p.stat();p.write_text("class B {}\n",encoding="utf-8");os.utime(p,ns=(old.st_atime_ns,old.st_mtime_ns))
            third=index.scan(root);self.assertEqual(third["files_changed"],["a.cs"])
            raw=db.read_bytes();self.assertNotIn(b"class B",raw);self.assertFalse(third["raw_contents_persisted"])

    def test_index_prunes_deleted_rows_only_after_complete_scan(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/"p";root.mkdir();a=root/"a.py";a.write_text("x=1")
            index=ContextIndex(Path(td)/"db.sqlite3");index.scan(root);a.unlink()
            self.assertEqual(index.scan(root)["files_indexed"],0)
            import sqlite3
            con=sqlite3.connect(index.database_path)
            try:self.assertEqual(con.execute("select count(*) from file_metadata").fetchone()[0],0)
            finally:con.close()

if __name__=="__main__":unittest.main()
