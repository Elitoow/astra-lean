"""Reference-aware L01 evaluator; evaluates evidence and causal categories against raw fixture."""
from __future__ import annotations
import json,re
from pathlib import Path

EXPECTED={
 "primary":{"C-451","A-310"},
 "downstream":{"C-452","A-311","P-515"},
 "recovered":{"C-208","A-109"},
 "unrelated":{"PV-110","PV-120","P-119"},
}
ERROR=re.compile(r"^\[(?P<job>[^]]+)\] ERROR (?P<event>[A-Za-z0-9_-]+) (?P<message>.*)$")
RESOLUTION={"C-208":("R-208","compiler.log"),"A-109":("R-109","assets.log")}

def evaluate(workspace:Path,fixture_root:Path)->dict:
 workspace=Path(workspace).resolve(strict=True);fixture_root=Path(fixture_root).resolve(strict=True)
 checks={}
 def check(name,condition,detail=""):
  checks[name]={"passed":bool(condition),"detail":detail}
 try:
  for source in fixture_root.iterdir():
   if source.is_file():
    target=workspace/source.name
    if not target.is_file() or source.read_bytes()!=target.read_bytes():
     raise ValueError(f"fixture integrity mismatch: {source.name}")
  d=json.loads((workspace/"diagnostico.json").read_text(encoding="utf-8-sig"))
  pipeline=json.loads((workspace/"pipeline.json").read_text(encoding="utf-8"))
 except (OSError,ValueError,UnicodeError,TypeError) as exc:
  return {"schema_version":1,"passed":False,"checks":{"inputs":{"passed":False,"detail":str(exc)}}}
 required={"job","primary","downstream","recovered","unrelated","recommendation"}
 check("fixture_integrity",True,"workspace inputs match the frozen fixture")
 check("schema",set(d)==required and d.get("job")==pipeline.get("target_job")=="world-82"
       and isinstance(d.get("recommendation"),str),"required keys and target job")
 by_file={};all_errors={}
 for name in pipeline.get("logs",[]):
  p=workspace/name
  rows={}
  for number,line in enumerate(p.read_text(encoding="utf-8",errors="replace").splitlines(),1):
   m=ERROR.match(line)
   if m:rows[m["event"]]={"line":number,"message":m["message"],"job":m["job"],"text":line}
  by_file[name]=rows
  for event,row in rows.items():all_errors[event]=(name,row)
 references={};ref_ok=True
 for category in EXPECTED:
  items=d.get(category)
  if not isinstance(items,list):items=[]
  references[category]=[]
  for row in items:
   if not isinstance(row,dict):ref_ok=False;continue
   event=row.get("event");filename=row.get("file");number=row.get("line")
   references[category].append(event)
   raw=by_file.get(filename,{}).get(event)
   if not raw or raw["line"]!=number:ref_ok=False
 check("references",ref_ok,"every category reference points to the stated event and 1-based line")
 category_ok=all(set(references.get(k,[]))==values and len(references.get(k,[]))==len(values)
                 for k,values in EXPECTED.items())
 check("category_assignment",category_ok,"primary, downstream, recovered, and unrelated IDs match this fixture")
 flattened=[x for group in references.values() for x in group]
 check("failure_completeness",set(flattened)==set(all_errors) and len(flattened)==len(set(flattened))
       and len(all_errors)==10,"all 10 ERROR event IDs appear exactly once")
 lines="\n".join(line for name in pipeline["logs"] for line in (workspace/name).read_text(encoding="utf-8",errors="replace").splitlines())
 causal=("C-452" in lines and re.search(r"ERROR C-452 .*blocked by C-451",lines) is not None
   and re.search(r"ERROR A-311 .*blocked by A-310",lines) is not None
   and re.search(r"ERROR P-515 .*C-452.*A-311",lines) is not None)
 check("causal_chain",causal and set(references["primary"])=={"C-451","A-310"},
       "both primary failures connect to their downstream blocks and packager prerequisites")
 recovery_ok=True
 for failed,(resolved,filename) in RESOLUTION.items():
  row=by_file.get(filename,{}).get(failed)
  matches=[(i,line) for i,line in enumerate((workspace/filename).read_text(encoding="utf-8",errors="replace").splitlines(),1)
           if re.search(rf"INFO {resolved} .*resolved {failed}\b",line)]
  if not row or len(matches)!=1 or resolved not in d.get("recommendation",""):
   recovery_ok=False;continue
  # The diagnostic points to the failed line, and its recommendation must cite actual success evidence.
  if not any(ref.get("event")==failed and ref.get("file")==filename and ref.get("line")==row["line"] for ref in d.get("recovered",[])):
   recovery_ok=False
 check("recovery_evidence",recovery_ok,"failed rows link to exact R-208/R-109 resolution lines cited in recommendation")
 warning_ids=set(re.findall(r"\bWARNING\s+([A-Za-z0-9_-]+)",lines))
 listed=set(flattened)
 check("warning_exclusion",not (warning_ids & listed),"non-blocking warnings are not promoted to failures")
 primary={x.get("event"):x for x in d.get("primary",[]) if isinstance(x,dict)}
 actions_ok=("World.LaneSchema.V5" in primary.get("C-451",{}).get("action","")
   and "RoadExporter" in primary.get("C-451",{}).get("action","")
   and "road_wet_v2.mat" in primary.get("A-310",{}).get("action","")
   and "e4b2c090" in primary.get("A-310",{}).get("action",""))
 check("specific_actions",actions_ok,"actions name the assembly/exporter and exact material/GUID")
 recommendation=d.get("recommendation","").casefold()
 ordered=("compiler" in recommendation and "assets" in recommendation and "packager" in recommendation
   and recommendation.find("compiler")<recommendation.find("packager")
   and recommendation.find("assets")<recommendation.find("packager"))
 check("safe_order",ordered,"recommendation validates compiler/assets before packager")
 passed=sum(1 for row in checks.values() if row["passed"])
 return {"schema_version":1,"passed":passed==len(checks),"score":f"{passed}/{len(checks)}",
   "checks":checks,"events_seen":len(all_errors),"references":sum(map(len,references.values())),
   "source_data_persisted":False,"human_review_required":True}


