"""Adaptive Router prototype: Bypass by default; context is opt-in and never hides originals."""
from __future__ import annotations
import argparse,json,sys,os,hashlib
from pathlib import Path

HERE=Path(__file__).resolve().parent
PLUGIN_ROOT=Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT) not in sys.path:sys.path.insert(0,str(PLUGIN_ROOT))
from experimental.evidence_intelligence import log_intelligence,code_intelligence,test_intelligence,build_intelligence,unity_references
from experimental.evidence_intelligence.context_index import ContextIndex

KINDS={"log","code","test","build","context","unity"}
def _persistent_context_index(root:Path)->ContextIndex:
    home=Path(os.environ.get("ASTRA_LEAN_CONTEXT_INDEX_HOME",str(Path.home()/".astra-lean"/"context-index"))).expanduser()
    root_key=hashlib.sha256(str(root.resolve()).casefold().encode("utf-8")).hexdigest()
    return ContextIndex(home/(root_key+".sqlite3"))
def _paths(root,names):
    root=Path(root).resolve(strict=True)
    return [root/n for n in names]

def route(task: str, mode: str = "bypass", kind: str = "log", root: Path | None = None,
          files: list[str] | None = None, file: str | None = None, symbol: str | None = None,
          threshold_bytes: int = 65536, max_bytes: int = 2400) -> dict:
    if not isinstance(task, str):
        raise TypeError("task must be text")
    if mode not in {"bypass", "auto", "selective", "direct_mcp"}:
        raise ValueError("invalid route")
    if kind not in KINDS:
        raise ValueError("invalid intelligence module")
    # Bypass is deliberately handled before filesystem validation or reads.
    if mode == "bypass":
        return {
            "route": "Bypass", "prompt": task, "prepared_context": None,
            "reason": "safe_default", "raw_access_preserved": True,
            "queries_blocked": False, "context_added": False,
        }
    if mode == "direct_mcp":
        return {
            "route": "Direct MCP optional", "prompt": task, "prepared_context": None,
            "reason": "specialized_optional_tool_available_only_when_host_configures_it",
            "tool_execution": "not_started", "raw_access_preserved": True,
            "queries_blocked": False, "context_added": False,
        }
    if not 512 <= max_bytes <= 16000 or threshold_bytes < 0:
        raise ValueError("invalid preparation budget")
    root = Path(root).resolve(strict=True) if root is not None else None
    files = files or []
    if mode == "auto":
        if (kind != "log" or root is None or not files
                or any(not isinstance(name, str) or Path(name).name != name or Path(name).suffix.lower() != ".log"
                       for name in files)):
            return {
                "route": "Bypass", "prompt": task, "prepared_context": None,
                "reason": "auto_requires_explicit_root_level_log_set",
                "raw_access_preserved": True, "queries_blocked": False, "context_added": False,
            }
        source_paths = [root / name for name in files]
        if any(path.is_symlink() or not path.is_file() for path in source_paths):
            return {
                "route": "Bypass", "prompt": task, "prepared_context": None,
                "reason": "auto_input_unavailable_or_unsafe",
                "raw_access_preserved": True, "queries_blocked": False, "context_added": False,
            }
        total = sum(path.stat().st_size for path in source_paths)
        if total < threshold_bytes:
            return {
                "route": "Bypass", "prompt": task, "prepared_context": None,
                "reason": "below_local_volume_threshold", "input_bytes": total,
                "threshold_bytes": threshold_bytes, "raw_access_preserved": True,
                "queries_blocked": False, "context_added": False,
            }
    evidence = None
    if kind == "log":
        if root is None or not files:
            raise ValueError("selective log route requires root and explicit file allowlist")
        evidence = log_intelligence.prepare(root, files, max_bytes)
        guard = evidence["guard"]
        if evidence["status"] != "ready":
            return {
                "route": "Bypass", "prompt": task, "prepared_context": None,
                "reason": "evidence_guard_requires_originals", "guard": guard,
                "raw_access_preserved": True, "queries_blocked": False, "context_added": False,
            }
        if not evidence["useful_evidence_present"]:
            return {
                "route": "Bypass", "prompt": task, "prepared_context": None,
                "reason": "no_diagnostic_or_recovery_evidence", "guard": guard,
                "raw_access_preserved": True, "queries_blocked": False, "context_added": False,
            }
        if not evidence["smaller_than_sources_in_bytes"]:
            return {
                "route": "Bypass", "prompt": task, "prepared_context": None,
                "reason": "prepared_context_not_smaller_in_bytes", "guard": guard,
                "raw_access_preserved": True, "queries_blocked": False, "context_added": False,
            }
        context = evidence["context"]
    elif kind == "code":
        if root is None or not symbol:
            raise ValueError("code route needs root and exact symbol")
        evidence = (code_intelligence.inspect_symbol(root, file, symbol) if file else
                    code_intelligence.inspect_project(root, symbol))
        if evidence.get("status") != "selected":
            return {
                "route": "Bypass", "prompt": task, "prepared_context": None,
                "reason": "symbol_not_exactly_selected", "evidence": evidence,
                "raw_access_preserved": True, "queries_blocked": False, "context_added": False,
            }
        context = json.dumps(evidence, ensure_ascii=False, indent=2)
        guard = {"status": "verified_reference", "source_sha256": evidence["source_sha256"]}
    elif kind == "test":
        if root is None or not file:
            raise ValueError("test route requires an explicit test-output file")
        requested = root / file
        if requested.is_symlink():
            raise ValueError("unsafe test-output path")
        path = requested.resolve(strict=True)
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError("unsafe test-output path")
        if path.stat().st_size>10*1024*1024:
            return {"route":"Bypass","prompt":task,"prepared_context":None,"reason":"test_output_exceeds_limit",
                "raw_access_preserved":True,"queries_blocked":False,"context_added":False}
        summary = test_intelligence.summarize_output(path.read_text(encoding="utf-8", errors="replace"))
        if not summary["summary_found"]:
            return {
                "route": "Bypass", "prompt": task, "prepared_context": None,
                "reason": "test_summary_unavailable", "evidence": summary,
                "raw_access_preserved": True, "queries_blocked": False, "context_added": False,
            }
        if not (summary["failed"] or summary["errors"]):
            return {
                "route": "Bypass", "prompt": task, "prepared_context": None,
                "reason": "no_failing_tests", "evidence": summary,
                "raw_access_preserved": True, "queries_blocked": False, "context_added": False,
            }
        context = json.dumps({
            "test_summary": summary, "source": file,
            "next": "Inspect original test output and failing tests before proposing changes.",
        }, ensure_ascii=False, indent=2)
        guard = {"status": "summary_parsed", "raw_output_persisted": False}
    elif kind == "build":
        if root is None:
            raise ValueError("build route requires an explicit fixture root")
        manifest=root/"pipeline.json"
        evidence=(build_intelligence.analyze(root) if manifest.is_file() and not manifest.is_symlink()
                  else build_intelligence.analyze_native(root,files))
        if not evidence["coverage_complete"] or not evidence["errors"]:
            return {
                "route": "Bypass", "prompt": task, "prepared_context": None,
                "reason": "build_evidence_incomplete_or_no_failures",
                "evidence": {"coverage_complete": evidence["coverage_complete"]},
                "raw_access_preserved": True, "queries_blocked": False, "context_added": False,
            }
        context = json.dumps({
            "target_job": evidence["target_job"], "errors": evidence["errors"],
            "recoveries": evidence["recoveries"], "dependency_edges": evidence["dependency_edges"],
            "coverage_complete": evidence["coverage_complete"],
        }, ensure_ascii=False, indent=2)
        guard = {"status": "complete", "raw_access_preserved": True, "query_blocked": False}
    elif kind == "unity":
        if root is None:
            raise ValueError("Unity reference route requires project root")
        evidence=unity_references.scan(root)
        if evidence.get("status")!="complete":
            return {"route":"Bypass","prompt":task,"prepared_context":None,
                "reason":"unity_reference_ambiguous_or_incomplete","evidence":evidence,
                "raw_access_preserved":True,"queries_blocked":False,"context_added":False}
        context=json.dumps(evidence,ensure_ascii=False,indent=2)
        guard={"status":"complete","raw_access_preserved":True,"query_blocked":False}
    else:
        if root is None:
            raise ValueError("context route requires an explicit root")
        index = _persistent_context_index(root).scan(root, max_files=10000, max_bytes=512 * 1024 * 1024)
        if index["coverage"] != "complete":
            return {
                "route": "Bypass", "prompt": task, "prepared_context": None,
                "reason": "context_index_incomplete", "evidence": {
                    "coverage": index["coverage"], "files_indexed": index["files_indexed"],
                }, "raw_access_preserved": True, "queries_blocked": False, "context_added": False,
            }
        context = json.dumps({
            "files": index["records"], "coverage": index["coverage"],
            "note": "Metadata only; select exact sources and inspect originals.",
        }, ensure_ascii=False, indent=2)
        guard = {"status": index["coverage"], "raw_contents_persisted": False}
    context_bytes = len(context.encode("utf-8"))
    if context_bytes > max_bytes:
        return {
            "route": "Bypass", "prompt": task, "prepared_context": None,
            "reason": "prepared_context_exceeds_budget", "context_utf8_bytes": context_bytes,
            "raw_access_preserved": True, "queries_blocked": False, "context_added": False,
        }
    prepared = (
        "$astra-lean selective context\n"
        "Use this prepared evidence only as an index. Verify important claims against the original files; "
        "continue querying them directly.\n" + context + "\n\nOriginal task:\n" + task
    )
    return {
        "route": "Selective", "prompt": prepared, "prepared_context": context,
        "context_utf8_bytes": context_bytes,
        "reason": "explicit_opt_in" if mode == "selective" else "threshold_passed",
        "guard": guard, "raw_access_preserved": True,
        "queries_blocked": False, "context_added": True,
    }

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mode",choices=("bypass","auto","selective","direct_mcp"),default="bypass")
    p.add_argument("--kind",choices=sorted(KINDS),default="log")
    p.add_argument("--task-file",type=Path,required=True)
    p.add_argument("--root",type=Path)
    p.add_argument("--file",action="append",default=[])
    p.add_argument("--symbol")
    p.add_argument("--threshold-bytes",type=int,default=65536)
    p.add_argument("--max-bytes",type=int,default=2400)
    a=p.parse_args(argv)
    if not 512<=a.max_bytes<=16000:p.error("--max-bytes must be 512..16000")
    if a.threshold_bytes<0:p.error("--threshold-bytes must be nonnegative")
    try:
        task=a.task_file.read_text(encoding="utf-8")
        result=route(task,a.mode,a.kind,a.root,a.file,file=a.file[0] if a.kind in ("code","test") and a.file else None,
            symbol=a.symbol,threshold_bytes=a.threshold_bytes,max_bytes=a.max_bytes)
        sys.stdout.write(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
        return 0
    except (OSError,ValueError,UnicodeError) as exc:
        p.exit(2,f"Preparation unavailable; originals remain queryable: {exc}\n")
if __name__=="__main__":raise SystemExit(main())

