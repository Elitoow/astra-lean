"""Exact, parser-backed symbol packets. Python keeps using Astra's focus extractor."""
from __future__ import annotations
import hashlib, json, os, subprocess, sys
import ast
from pathlib import Path

PLUGIN_ROOT=Path(__file__).resolve().parents[2]
SCRIPT_DIR=PLUGIN_ROOT/"skills"/"astra-lean"/"scripts"
if str(SCRIPT_DIR) not in sys.path:sys.path.insert(0,str(SCRIPT_DIR))
import focus
TS_PARSER=PLUGIN_ROOT/"experimental"/"syntax_parsers"/"typescript"/"parse.js"
CS_PROJECT=PLUGIN_ROOT/"experimental"/"syntax_parsers"/"roslyn"/"AstraLean.CSharpParser.csproj"
SUPPORTED={".py":"python.ast", ".cs":"csharp", ".js":"typescript", ".jsx":"typescript", ".mjs":"typescript",
           ".cjs":"typescript", ".ts":"typescript", ".tsx":"typescript", ".mts":"typescript", ".cts":"typescript"}
MAX_SOURCE_BYTES=2*1024*1024
MAX_PROJECT_SOURCE_BYTES=64*1024*1024
MAX_EXTERNAL_PARSE_FILES=64
MAX_OUTPUT_BYTES=64*1024
MODULE_SUFFIXES=(".ts",".tsx",".js",".jsx",".mjs",".cjs",".mts",".cts")

def _safe_source(root:Path,relative_file:str)->tuple[Path,str]:
    root=Path(root).resolve(strict=True)
    requested=root/relative_file
    if requested.is_symlink():raise ValueError("source symlinks are not indexed")
    path=requested.resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file():raise ValueError("source path escapes root or is not a file")
    if path.stat().st_size>MAX_SOURCE_BYTES:raise ValueError("source exceeds parser size limit")
    text=path.read_text(encoding="utf-8")
    return path,text

def _parse(path:Path,text:str)->dict:
    ext=path.suffix.lower()
    if ext not in SUPPORTED:raise ValueError("unsupported source language")
    if ext==".py":
        try:tree=ast.parse(text,filename=path.name)
        except SyntaxError as exc:return {"status":"parse_incomplete","diagnostics":[{"line":exc.lineno,"message":exc.msg}],"parser":"python.ast"}
        offsets=[0]
        for row in text.splitlines(keepends=True):offsets.append(offsets[-1]+len(row))
        declarations=[];identifiers=[];imports=[]
        for node in ast.walk(tree):
            if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
                start=node.lineno;end=node.end_lineno or start
                declarations.append({"name":node.name,"kind":type(node).__name__,"start":start,"end":end,
                    "startOffset":offsets[start-1]+node.col_offset,"endOffset":offsets[end-1]+getattr(node,"end_col_offset",0)})
            elif isinstance(node,ast.Name):identifiers.append({"name":node.id,"line":node.lineno,
                "startOffset":offsets[node.lineno-1]+node.col_offset,"endOffset":offsets[node.lineno-1]+node.end_col_offset})
            elif isinstance(node,ast.Import):imports.extend({"specifier":alias.name,"line":node.lineno} for alias in node.names)
            elif isinstance(node,ast.ImportFrom):imports.append({"specifier":"."*node.level+(node.module or ""),"line":node.lineno})
        return {"file":path.name,"parseDiagnostics":[],"declarations":declarations,"imports":imports,
                "identifiers":identifiers,"parser":"python.ast"}
    req=json.dumps({"file":path.name,"source":text},ensure_ascii=False)
    if SUPPORTED[ext]=="typescript":
        run=subprocess.run(["node",str(TS_PARSER)],input=req,text=True,capture_output=True,
                           timeout=10,check=False,cwd=str(TS_PARSER.parent))
    else:
        sdk=subprocess.run(["dotnet","--version"],capture_output=True,text=True,timeout=5,check=True).stdout.strip()
        roslyn=Path(os.environ.get("ProgramFiles",r"C:\Program Files"))/"dotnet"/"sdk"/sdk/"Roslyn"/"bincore"
        run=subprocess.run(["dotnet","run","--project",str(CS_PROJECT),"--configuration","Release",
            "-p:RoslynBin="+str(roslyn)],input=req,text=True,capture_output=True,timeout=35,check=False,
            cwd=str(CS_PROJECT.parent))
    if run.returncode or len(run.stdout.encode("utf-8"))>MAX_OUTPUT_BYTES:
        raise RuntimeError("syntax parser unavailable or output limit reached")
    data=json.loads(run.stdout)
    if data.get("parseDiagnostics"):
        return {"status":"parse_incomplete","diagnostics":data["parseDiagnostics"],"parser":SUPPORTED[ext]}
    data["parser"]=SUPPORTED[ext]
    return data

def _resolve_local_imports(root:Path,source:Path,imports:list[dict])->list[dict]:
    result=[]
    for item in imports:
        spec=item.get("specifier")
        if not isinstance(spec,str):
            result.append({**item,"resolution":"incomplete"});continue
        if not spec.startswith("."):
            result.append({**item,"resolution":"external_or_alias_unresolved","targets":[]});continue
        base=(source.parent/spec).resolve()
        candidates=[base] if base.suffix else [base.with_suffix(s) for s in MODULE_SUFFIXES]+[base/s for s in ("index"+s for s in MODULE_SUFFIXES)]
        matches=[]
        for path in candidates:
            try:
                if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root):matches.append(path.resolve())
            except OSError:continue
        matches=sorted(set(matches),key=lambda p:p.as_posix().casefold())
        result.append({**item,"resolution":"resolved" if len(matches)==1 else "ambiguous" if len(matches)>1 else "missing",
                       "targets":[p.relative_to(root).as_posix() for p in matches]})
    return result

def inspect_symbol(root:Path,relative_file:str,symbol:str,max_chars:int=focus.MAX_PACKET)->dict:
    root=Path(root).resolve(strict=True)
    path,text=_safe_source(root,relative_file)
    if path.suffix.lower()==".py":
        packet=focus.packet(root,relative_file,symbol=symbol,max_chars=max_chars)
        packet["parser"]="python.ast"
    else:
        try:
            parsed=_parse(path,text)
        except (OSError,UnicodeError,ValueError,RuntimeError,subprocess.SubprocessError):
            return {"status":"incomplete","reason":"parser_unavailable_or_failure",
                    "parser":SUPPORTED.get(path.suffix.lower()),"file":path.relative_to(root).as_posix(),
                    "raw_access_preserved":True,"query_blocked":False}
        if parsed.get("status")=="parse_incomplete":
            return {"status":"incomplete","reason":"syntax_errors","diagnostics":parsed["diagnostics"],"parser":parsed["parser"]}
        found=[d for d in parsed["declarations"] if d["name"]==symbol]
        if len(found)!=1:
            return {"status":"not_selected","reason":"symbol_missing_or_ambiguous","candidate_count":len(found),
                    "file":path.relative_to(root).as_posix(),"parser":parsed["parser"],"raw_access_preserved":True}
        declaration=found[0]
        source_lines=text.splitlines()
        start=max(1,declaration["start"]-2);end=min(len(source_lines),declaration["end"]+2)
        refs=[r for r in parsed["identifiers"] if r["name"]==symbol and
              not declaration["startOffset"]<=r["startOffset"]<declaration["endOffset"]]
        resolved_imports=_resolve_local_imports(root,path,parsed["imports"])
        if any(x["resolution"] in {"missing","ambiguous","incomplete"} for x in resolved_imports):
            return {"status":"incomplete","reason":"local_dependency_unresolved_or_ambiguous","imports":resolved_imports,
                    "file":path.relative_to(root).as_posix(),"raw_access_preserved":True,"query_blocked":False}
        packet={"status":"selected","file":path.relative_to(root).as_posix(),"symbol":symbol,
            "symbol_kind":declaration["kind"],"source_lines":{"start":start,"end":end},
            "selected_lines":[{"line":i,"text":source_lines[i-1]} for i in range(start,end+1)],
            "imports":resolved_imports,"syntactic_references":refs,"reference_semantics":"syntactic_only",
            "parser":parsed["parser"],"note":"Exact AST declaration. Identifier references are syntactic, not compiler-bound; inspect original files.",
            "raw_access_preserved":True,"query_blocked":False}
    packet["source_sha256"]=hashlib.sha256(path.read_bytes()).hexdigest()
    packet["raw_access_preserved"]=True;packet["query_blocked"]=False
    return packet

def inspect_project(root:Path,symbol:str,max_files:int=10000)->dict:
    """Find one exact declaration project-wide; report syntax-only refs/imports and ambiguity."""
    root=Path(root).resolve(strict=True)
    if not 1<=max_files<=10000:raise ValueError("max_files must be 1..10000")
    files=sorted((p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED and
        not p.is_symlink() and not any(part in {".git","node_modules","Library","Temp","obj","bin"} for part in p.relative_to(root).parts)),
        key=lambda p:p.relative_to(root).as_posix().casefold())
    if len(files)>max_files:return {"status":"incomplete","reason":"file_limit","files_discovered":len(files),"raw_access_preserved":True}
    total_bytes=0;external_count=0
    for path in files:
        try:size=path.stat().st_size
        except OSError:return {"status":"incomplete","reason":"stat_error","raw_access_preserved":True}
        if size>MAX_SOURCE_BYTES:return {"status":"incomplete","reason":"per_file_size_limit","file":path.relative_to(root).as_posix(),"raw_access_preserved":True}
        total_bytes+=size
        if path.suffix.lower() in SUPPORTED and SUPPORTED[path.suffix.lower()]!="python.ast":external_count+=1
        if total_bytes>MAX_PROJECT_SOURCE_BYTES:return {"status":"incomplete","reason":"project_byte_limit","files_discovered":len(files),"raw_access_preserved":True}
    if external_count>MAX_EXTERNAL_PARSE_FILES:
        return {"status":"incomplete","reason":"external_parser_file_limit","external_parser_files":external_count,
                "limit":MAX_EXTERNAL_PARSE_FILES,"raw_access_preserved":True}
    parsed_files=[];candidates=[]
    for path in files:
        try:
            text=path.read_text(encoding="utf-8"); parsed=_parse(path,text)
        except (OSError,UnicodeError,ValueError,RuntimeError,subprocess.SubprocessError):
            return {"status":"incomplete","reason":"unreadable_or_parser_failure","file":path.relative_to(root).as_posix(),"raw_access_preserved":True}
        if parsed.get("status")=="parse_incomplete":
            return {"status":"incomplete","reason":"syntax_errors","file":path.relative_to(root).as_posix(),"raw_access_preserved":True}
        rel=path.relative_to(root).as_posix();parsed_files.append((rel,path,text,parsed))
        for d in parsed["declarations"]:
            if d["name"]==symbol:candidates.append((rel,path,text,parsed,d))
    if len(candidates)!=1:return {"status":"not_selected","reason":"symbol_missing_or_ambiguous","candidate_count":len(candidates),"files_scanned":len(files),"raw_access_preserved":True}
    rel,path,text,parsed,d=candidates[0]
    resolved_imports=_resolve_local_imports(root,path,parsed["imports"])
    if any(x["resolution"] in {"missing","ambiguous","incomplete"} for x in resolved_imports):
        return {"status":"incomplete","reason":"local_dependency_unresolved_or_ambiguous","imports":resolved_imports,"raw_access_preserved":True}
    refs=[]
    for other_rel,_,_,other in parsed_files:
        for ref in other["identifiers"]:
            if ref["name"]==symbol:refs.append({"file":other_rel,"line":ref["line"],"parser":other["parser"]})
    return {"status":"selected","symbol":symbol,"declaration":{"file":rel,"line_start":d["start"],"line_end":d["end"],"kind":d["kind"]},
        "files_scanned":len(files),"syntactic_references":refs,"reference_semantics":"syntactic_only_not_semantic_binding",
        "imports":resolved_imports,"source_sha256":hashlib.sha256(path.read_bytes()).hexdigest(),
        "parser":parsed["parser"],"raw_access_preserved":True,"query_blocked":False,
        "note":"Imports and identifier occurrences come from syntax trees; no project compilation or symbol binding was performed."}
