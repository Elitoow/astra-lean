"""Test Intelligence inventories tests and summarizes explicit output; it never executes tests."""
from __future__ import annotations
import ast,re,xml.etree.ElementTree as ET
from pathlib import Path
SUMMARY=re.compile(r"Ran\s+(\d+)\s+tests?\s+in\s+([0-9.]+)\s*s",re.I)
PYTEST=re.compile(r"(?:(\d+)\s+)?(passed|failed|error|skipped|xfailed|xpassed)",re.I)

def inventory(root:Path,max_files:int=2000)->dict:
    root=Path(root).resolve(strict=True);found=[];problems=[];seen=set();skipped=[]
    files=sorted(root.rglob("test*.py"))+sorted(root.rglob("*_test.py"))
    for path in files:
        if path in seen:continue
        seen.add(path)
        if len(seen)>max_files:skipped.append("file_limit");break
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root):
            skipped.append("unsafe_path");continue
        try:text=path.read_text(encoding="utf-8");tree=ast.parse(text,filename=str(path))
        except (OSError,UnicodeError,SyntaxError):
            problems.append({"file":path.relative_to(root).as_posix(),"status":"unreadable_or_invalid"});continue
        for node in ast.walk(tree):
            if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                found.append({"file":path.relative_to(root).as_posix(),"line":node.lineno,"test":node.name})
            elif isinstance(node,ast.ClassDef) and node.name.startswith("Test"):
                found.append({"file":path.relative_to(root).as_posix(),"line":node.lineno,"test_class":node.name})
    return {"tests":found,"count":len(found),"problems":problems,"skipped":skipped,
            "source_roots":[str(root)],"raw_access_preserved":True}

def summarize_output(text: str) -> dict:
    if not isinstance(text, str):
        raise TypeError("test output must be text")
    result = {
        "tests_run": None, "seconds": None, "passed": 0, "failed": 0, "errors": 0,
        "skipped": 0, "xfailed": 0, "xpassed": 0, "summary_found": False,
    }
    result.update(format="unknown", failures=[], raw_access_preserved=True)
    trx = summarize_trx(text) if text.lstrip().startswith("<?xml") or "<TestRun" in text[:512] else None
    if trx is not None:
        return trx
    jest_suite=re.search(r"^Test Suites:\s*(.*)$",text,re.M)
    jest_tests=re.search(r"^Tests:\s*(.*)$",text,re.M)
    jest_counts={}
    if jest_tests:
        for n,label in re.findall(r"(\d+)\s+(failed|passed|pending|skipped|todo|total)",jest_tests.group(1),re.I):
            jest_counts[label.lower()]=int(n)
    if jest_tests and "total" in jest_counts:
        result.update(format="jest",tests_run=jest_counts["total"],passed=jest_counts.get("passed",0),
            failed=jest_counts.get("failed",0),skipped=jest_counts.get("skipped",0)+jest_counts.get("pending",0)+jest_counts.get("todo",0),summary_found=True)
        result["failures"]=[m.group(1).strip() for m in re.finditer(r"^\s*●\s+(.+)$",text,re.M)]
        result["unclassified"]=max(0,result["tests_run"]-sum(result[k] for k in ("passed","failed","errors","skipped")))
        result["raw_output_persisted"]=False
        return result
    dotnet=re.search(r"(?:Failed|Passed)!\s*-\s*Failed:\s*(\d+),\s*Passed:\s*(\d+),\s*Skipped:\s*(\d+),\s*Total:\s*(\d+)(?:,\s*Duration:\s*([0-9:.]+))?",text,re.I)
    if not dotnet:dotnet=re.search(r"^Failed:\s*(\d+),\s*Passed:\s*(\d+),\s*Skipped:\s*(\d+),\s*Total:\s*(\d+)(?:,\s*Duration:\s*([0-9:.]+))?",text,re.M|re.I)
    if dotnet:
        result.update(format="dotnet_test",failed=int(dotnet[1]),passed=int(dotnet[2]),skipped=int(dotnet[3]),
            tests_run=int(dotnet[4]),seconds=_duration_seconds(dotnet[5]),summary_found=True,
            failures=[m.group(1).strip() for m in re.finditer(r"^\s*Failed\s+(.+?)(?:\s+\[|$)",text,re.M)])
        result["unclassified"]=max(0,result["tests_run"]-sum(result[k] for k in ("passed","failed","errors","skipped")))
        result["raw_output_persisted"]=False
        return result
    summary = SUMMARY.search(text)
    if summary:
        result.update(format="unittest",tests_run=int(summary.group(1)), seconds=float(summary.group(2)), summary_found=True)
    unittest_statuses = re.findall(r"^.+?\.\.\.\s+(ok|FAIL|ERROR|skipped)(?:\s|$)", text, re.M)
    for status in unittest_statuses:
        key = {"ok": "passed", "FAIL": "failed", "ERROR": "errors", "skipped": "skipped"}[status]
        result[key] += 1
    if not unittest_statuses:
        for count, status in PYTEST.findall(text):
            key = status.lower()
            if key in result:
                result[key] += int(count or 1)
        failed = re.search(r"^FAILED\s+\((.*?)\)", text, re.M)
        if failed:
            detail = failed.group(1).lower()
            for label in ("failures", "errors", "skipped"):
                match = re.search(label + r"=(\d+)", detail)
                if match:
                    result[{"failures": "failed", "errors": "errors", "skipped": "skipped"}[label]] += int(match.group(1))
    if result["tests_run"] is not None:
        explicit = sum(result[key] for key in ("passed", "failed", "errors", "skipped"))
        result["unclassified"] = max(0, result["tests_run"] - explicit)
    else:
        result["unclassified"] = None
    result["raw_output_persisted"] = False
    return result

def _duration_seconds(value):
    if not value:return None
    try:
        parts=[float(x) for x in value.split(":")]
        total=0.0
        for part in parts:total=total*60+part
        return total
    except ValueError:return None

def summarize_trx(text:str)->dict|None:
    if len(text.encode("utf-8"))>10*1024*1024 or "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        return {"format":"trx","summary_found":False,"reason":"size_or_dtd_limit","raw_output_persisted":False}
    try:root=ET.fromstring(text)
    except ET.ParseError:return None
    if root.tag.rsplit("}",1)[-1]!="TestRun":return None
    def attrs(elem):return {k.rsplit("}",1)[-1]:v for k,v in elem.attrib.items()}
    results=[attrs(e) for e in root.iter() if e.tag.rsplit("}",1)[-1]=="UnitTestResult"]
    summary_nodes=[attrs(e) for e in root.iter() if e.tag.rsplit("}",1)[-1]=="Counters"]
    counts=summary_nodes[-1] if summary_nodes else {}
    outcomes={"Passed":"passed","Failed":"failed","Error":"errors","NotExecuted":"skipped","Timeout":"errors","Aborted":"errors","Inconclusive":"skipped"}
    computed={v:sum(1 for row in results if row.get("outcome")==k) for k,v in outcomes.items()}
    total=int(counts.get("total",len(results)) or 0)
    failures=[row.get("testName") for row in results if row.get("outcome") in {"Failed","Error","Timeout"} and row.get("testName")]
    classified=sum(computed.values())
    return {"format":"trx","tests_run":total,"passed":computed["passed"],"failed":computed["failed"],
        "errors":computed["errors"],"skipped":computed["skipped"],"summary_found":bool(counts) or bool(results),
        "unclassified":max(0,total-classified),"failures":failures,"duration_ms":int(counts.get("duration",0) or 0),
        "raw_output_persisted":False,"raw_access_preserved":True}

