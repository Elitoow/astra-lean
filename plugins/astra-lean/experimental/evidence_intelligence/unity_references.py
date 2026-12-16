"""Conservative Unity .meta/.asmdef/YAML reference index; no editor project mutation."""
from __future__ import annotations
import json,re
from pathlib import Path

GUID=re.compile(r"(?im)^guid:[ \t]*([0-9a-f]{32})[ \t]*$")
YAML_REF=re.compile(r"\{[^{}]*\bfileID:\s*(-?\d+)\s*,[^{}]*\bguid:\s*([0-9a-f]{32})\b[^{}]*\}")
MAX_FILES=10000;MAX_TEXT=2*1024*1024

def scan(root:Path,max_files:int=MAX_FILES)->dict:
    root=Path(root).resolve(strict=True)
    if not 1<=max_files<=MAX_FILES:raise ValueError("max_files must be 1..10000")
    paths=[]
    for p in root.rglob("*"):
        if any(x in {"Library","Temp","obj","bin",".git","node_modules"} for x in p.relative_to(root).parts):continue
        if p.is_symlink():continue
        if p.is_file() and (p.name.endswith(".meta") or p.suffix.lower() in {".asmdef",".unity",".prefab",".asset",".mat",".controller"}):paths.append(p)
    paths.sort(key=lambda p:p.relative_to(root).as_posix().casefold())
    if len(paths)>max_files:return {"status":"incomplete","reason":"file_limit","files_discovered":len(paths),"raw_access_preserved":True}
    guid_paths={};duplicates=[];refs=[];asmdefs=[];processed=0
    for path in paths:
        if path.stat().st_size>MAX_TEXT:continue
        try:text=path.read_text(encoding="utf-8")
        except (OSError,UnicodeError):return {"status":"incomplete","reason":"unreadable","file":path.relative_to(root).as_posix(),"raw_access_preserved":True}
        rel=path.relative_to(root).as_posix();processed+=1
        if path.name.endswith(".meta"):
            found=GUID.findall(text[:4096])
            if len(set(found))==1:guid_paths.setdefault(found[0],[]).append(rel[:-5])
            elif len(set(found))>1:duplicates.append({"file":rel,"reason":"multiple_guid_fields"})
        elif path.suffix.lower()==".asmdef":
            try:data=json.loads(text)
            except (ValueError,TypeError):return {"status":"incomplete","reason":"invalid_asmdef","file":rel,"raw_access_preserved":True}
            asmdefs.append({"file":rel,"name":data.get("name"),"references":data.get("references",[])})
        else:
            for line_no,line in enumerate(text.splitlines(),1):
                for match in YAML_REF.finditer(line):refs.append({"file":rel,"line":line_no,"file_id":match[1],"guid":match[2]})
    for guid,files in guid_paths.items():
        if len(files)>1:duplicates.append({"guid":guid,"files":files,"reason":"duplicate_guid"})
    asm_names={}
    for row in asmdefs:
        if isinstance(row.get("name"),str):asm_names.setdefault(row["name"],[]).append(row)
    for row in asmdefs:
        resolved=[]
        for raw in row.get("references",[]) if isinstance(row.get("references"),list) else []:
            if not isinstance(raw,str):resolved.append({"reference":raw,"status":"invalid"});continue
            if raw.startswith("GUID:"):
                targets=guid_paths.get(raw[5:].lower(),[])
                status="resolved" if len(targets)==1 else "missing_or_ambiguous"
                resolved.append({"reference":raw,"status":status,"targets":targets})
            else:
                targets=asm_names.get(raw,[])
                status="resolved" if len(targets)==1 else "missing_or_ambiguous"
                resolved.append({"reference":raw,"status":status,"targets":[x["file"] for x in targets]})
        row["resolved_references"]=resolved
        if any(x["status"]!="resolved" for x in resolved):duplicates.append({"file":row["file"],"reason":"unresolved_asmdef_reference"})
    for name,rows in asm_names.items():
        if len(rows)>1:duplicates.append({"assembly":name,"files":[x["file"] for x in rows],"reason":"duplicate_assembly_name"})
    for ref in refs:
        targets=guid_paths.get(ref["guid"],[])
        ref["resolution"]="resolved" if len(targets)==1 else "missing_or_ambiguous"
        ref["targets"]=targets
    has_ambiguous=bool(duplicates or any(r["resolution"]!="resolved" for r in refs))
    return {"schema_version":1,"status":"needs_review" if has_ambiguous else "complete",
        "files_scanned":processed,"guid_count":len(guid_paths),"duplicate_or_invalid_guids":duplicates,
        "serialized_references":refs,"asmdefs":asmdefs,"coverage":"complete" if not has_ambiguous else "incomplete",
        "parser":"anchored Unity YAML field extraction; not a general YAML parser",
        "raw_contents_persisted":False,"raw_access_preserved":True,"query_blocked":False,
        "limitations":["Only inline serialized object references with fileID and guid on the same line are resolved.",
          "GUID mappings rely on .meta files; package and generated assets may be absent.",
          ".asmdef references are reported as declared strings; assembly resolution is not compiled."]}
