"""Build Intelligence: dependency and event references from an explicit pipeline/log set."""
from __future__ import annotations
import json,re
from pathlib import Path
ERROR=re.compile(r"^\[(?P<job>[^]]+)\] ERROR (?P<event>[A-Za-z0-9_-]+) (?P<message>.*)$")
RECOVERY=re.compile(r"^\[(?P<job>[^]]+)\] INFO (?P<event>[A-Za-z0-9_-]+) .*?resolved (?P<resolved>[A-Za-z0-9_-]+)\b",re.I)

def analyze(root:Path,pipeline_name:str="pipeline.json")->dict:
    root=Path(root).resolve(strict=True)
    pipeline_path=root/pipeline_name
    if pipeline_path.is_symlink() or not pipeline_path.resolve(strict=True).is_relative_to(root):
        raise ValueError("unsafe pipeline path")
    pipeline=json.loads(pipeline_path.read_text(encoding="utf-8"))
    names=pipeline.get("logs")
    if not isinstance(names,list) or not names or any(not isinstance(n,str) or Path(n).name!=n or Path(n).suffix.lower()!=".log" for n in names):
        raise ValueError("pipeline must list root-level .log files")
    dependencies=pipeline.get("dependencies",{})
    if not isinstance(dependencies,dict):raise ValueError("invalid dependency map")
    edges=[]
    for stage,parents in dependencies.items():
        if isinstance(parents,list):
            edges.extend({"from":str(p),"to":str(stage)} for p in parents if isinstance(p,str))
    errors=[];resolutions=[]
    for name in names:
        path=root/name
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root):raise ValueError("unsafe log path")
        with path.open("r",encoding="utf-8",errors="replace") as f:
            for line_number,line in enumerate(f,1):
                line=line.rstrip("\r\n")
                match=ERROR.match(line)
                if match:
                    message=match["message"]
                    errors.append({"event":match["event"],"file":name,"line":line_number,
                        "job":match["job"],"class":"downstream" if re.search(r"blocked by|prerequisite|skipped",message,re.I) else "candidate_root"})
                resolved=RECOVERY.match(line)
                if resolved:
                    resolutions.append({"event":resolved["event"],"file":name,"line":line_number,
                        "resolves":resolved["resolved"],"job":resolved["job"]})
    resolved_ids={r["resolves"] for r in resolutions}
    target=pipeline.get("target_job")
    for row in errors:
        if row["job"]!=target:row["class"]="unrelated"
        elif row["event"] in resolved_ids:row["class"]="recovered"
    by_id={r["event"]:r for r in errors}
    for edge in edges:
        # Match dependency-stage terminal failures only when the source error was parsed.
        edge["source_error_ids"]=[k for k,v in by_id.items() if v["class"] in ("candidate_root","downstream") and v["file"].startswith(edge["from"])]
    counts={"errors_seen":len(errors),"classified":sum(bool(r.get("class")) for r in errors),
        "candidate_root":sum(r["class"]=="candidate_root" for r in errors),
        "downstream":sum(r["class"]=="downstream" for r in errors),
        "recovered":sum(r["class"]=="recovered" for r in errors),
        "unrelated":sum(r["class"]=="unrelated" for r in errors)}
    return {"schema_version":1,"target_job":target,"artifact":pipeline.get("artifact"),
        "stages":pipeline.get("stages",[]),"dependency_edges":edges,"errors":errors,"recoveries":resolutions,
        "coverage_complete":counts["errors_seen"]==counts["classified"],"counts":counts,
        "raw_access_preserved":True,"query_blocked":False,
        "note":"Candidate classifications are based on event text and pipeline metadata; inspect referenced original lines before acting."}

UNITY_CS=re.compile(r"^(?P<file>(?:Assets|Packages)/[^:(]+\.cs)\((?P<line>\d+),(?P<column>\d+)\):\s*(?P<severity>error|warning)\s+(?P<code>CS\d+):\s*(?P<message>.*)$",re.I)
TSC=re.compile(r"^(?P<file>[^(:]+\.(?:ts|tsx|js|jsx))\((?P<line>\d+),(?P<column>\d+)\):\s*(?P<severity>error|warning)\s+(?P<code>TS\d+):\s*(?P<message>.*)$",re.I)
WEBPACK=re.compile(r"^ERROR in (?P<file>\S+)",re.I)

def analyze_native(root:Path,files:list[str])->dict:
    """Parse known Unity/TypeScript/webpack diagnostic lines; unknown failures remain incomplete."""
    root=Path(root).resolve(strict=True)
    if not files or len(files)>32:raise ValueError("explicit allowlist of 1..32 build logs required")
    errors=[];warnings=[];unknown=[];source_map={};recognized=[]
    for name in files:
        path=root/name
        if path.is_symlink() or Path(name).is_absolute() or not path.resolve(strict=True).is_relative_to(root) or not path.is_file():
            raise ValueError("unsafe build log path")
        if path.stat().st_size>16*1024*1024:raise ValueError("build log exceeds 16 MiB")
        for line_no,line in enumerate(path.read_text(encoding="utf-8",errors="replace").splitlines(),1):
            match=UNITY_CS.match(line) or TSC.match(line)
            if match:
                row={"file":name,"line":line_no,"severity":match["severity"].lower(),"code":match["code"],
                     "source_file":match["file"],"source_line":int(match["line"]),"source_column":int(match["column"]),
                     "message":match["message"],"class":"diagnostic_reference"}
                (errors if row["severity"]=="error" else warnings).append(row);recognized.append(line_no);continue
            if WEBPACK.match(line):
                source_map[line_no]=WEBPACK.match(line)["file"];continue
            if re.match(r"^(?:Build completed with result Failed|Build: Failed|Failed to compile\.)$",line.strip(),re.I):
                recognized.append(line_no);continue
            if re.search(r"\b(?:error|failed|exception|BuildMethodException)\b",line,re.I):
                unknown.append({"file":name,"line":line_no,"text":line[:500]})
    known_error_lines={r["line"] for r in errors}
    return {"schema_version":1,"format":"native_build_logs","target_job":None,"artifact":None,"stages":[],
        "errors":errors,"warnings":warnings,"recoveries":[],"dependency_edges":[],
        "unknown_failure_lines":unknown,"logs":files,"error_count":len(errors),"warning_count":len(warnings),
        "coverage_complete":bool(errors) and not unknown,"status":"ready" if errors and not unknown else "incomplete",
        "source_reference_coverage":"exact_file_line_column","raw_access_preserved":True,"query_blocked":False,
        "note":"Parsed error rows are source pointers only; no causal or fix inference. Unknown failures force Bypass."}

