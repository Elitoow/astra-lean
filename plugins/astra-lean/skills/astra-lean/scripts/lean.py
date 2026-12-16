#!/usr/bin/env python3
"""Local, opt-in evidence and Codex usage utilities. Standard library only."""
import argparse
import ast
import collections
import json
import math
import re
import shutil
import subprocess
from pathlib import Path

FIELDS = ('input_tokens', 'cached_input_tokens', 'output_tokens', 'reasoning_output_tokens')
SECRET = re.compile(r'(^|[./_\\-])(\.env|env|credentials?|secrets?|tokens?|passwords?|id_rsa|id_ed25519)([./_\\-]|$)', re.I)
EXT = {'.py','.cs','.rs','.go','.js','.jsx','.ts','.tsx','.cpp','.c','.h','.hpp','.java','.kt','.md','.toml','.json','.yaml','.yml','.sql','.gd','.shader','.html','.css'}
MAX_BYTES = 512 * 1024

def safe_file(root, relative):
    root = Path(root).resolve()
    rel = Path(relative)
    if rel.is_absolute() or '..' in rel.parts or SECRET.search(rel.as_posix()) or rel.suffix.lower() in {'.pem','.key','.pfx','.p12'}:
        raise ValueError('unsafe or sensitive path')
    p = root / rel
    if any(x.is_symlink() for x in [p, *p.parents] if x != root and root in x.parents):
        raise ValueError('symlink excluded')
    if not p.resolve().is_relative_to(root) or not p.is_file() or p.stat().st_size > MAX_BYTES:
        raise ValueError('not an eligible file')
    return p

def tracked(root):
    root = Path(root).resolve()
    top = subprocess.check_output(['git','-C',str(root),'rev-parse','--show-toplevel'], text=True).strip()
    if Path(top).resolve() != root:
        raise ValueError('ROOT must be the Git repository root')
    raw = subprocess.check_output(['git','-C',str(root),'ls-files','-z'])
    return sorted(set(raw.decode('utf-8', errors='surrogateescape').split('\0')) - {''})

def search(root, query, limit=20):
    words = set(re.findall(r'\w+',query.casefold()))
    if not words: raise ValueError('query needs words')
    hits = []; skipped = 0; scanned = 0; total = 0
    files = tracked(root)
    for rel in files:
        if Path(rel).suffix.lower() not in EXT or any(part.lower() in {'vendor','node_modules','library','temp','obj','dist','build','generated'} for part in Path(rel).parts):
            skipped += 1; continue
        try:
            p = safe_file(root, rel)
            text = p.read_text(encoding='utf-8')
            if '\x00' in text: raise ValueError('binary')
        except (OSError, UnicodeError, ValueError):
            skipped += 1; continue
        scanned += 1
        for i,line in enumerate(text.splitlines(),1):
            matched = words & set(re.findall(r'\w+',line.casefold()))
            if matched:
                total += 1
                score = len(matched)*2 + int(query.casefold() in line.casefold())*3
                hits.append((score,rel,i))
    hits.sort(key=lambda h:(-h[0],h[1],h[2]))
    # Only locations, no source snippets; recover exact evidence via native reads.
    return {'kind':'lexical candidates only','scanned':scanned,'skipped':skipped,'total_matches':total,'omitted':max(0,total-limit),'hits':[{'file':r,'line':n,'score':s} for s,r,n in hits[:limit]]}

def symbols(root, relative):
    p = safe_file(root,relative)
    if p.suffix != '.py': raise ValueError('native AST only supports Python; use native/LSP tools for other languages')
    tree = ast.parse(p.read_text(encoding='utf-8'))
    return [{'name':n.name,'kind':type(n).__name__,'start':n.lineno,'end':n.end_lineno} for n in ast.walk(tree) if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef))]

def ranges(path,start,end):
    if start<1 or end<start: raise ValueError('invalid line range')
    with Path(path).open(encoding='utf-8',errors='replace') as f:
        for n,line in enumerate(f,1):
            if n>end: break
            if n>=start: print(f'{n}: {line.rstrip()}')

def read_usage(path):
    sums=collections.Counter(); missing=collections.Counter(); bad=0; turns=0; failed=0; errors=0
    with Path(path).open(encoding='utf-8-sig') as f:
        for line in f:
            if not line.strip(): continue
            try: e=json.loads(line)
            except ValueError: bad+=1; continue
            if not isinstance(e,dict): bad+=1; continue
            if e.get('type')=='turn.failed': failed+=1
            if e.get('type')=='error': errors+=1
            if e.get('type')!='turn.completed': continue
            u=e.get('usage'); turns+=1
            if not isinstance(u,dict): u={}
            for k in FIELDS:
                v=u.get(k)
                if type(v) is not int or v<0: missing[k]+=1
                else: sums[k]+=v
            if type(u.get('cached_input_tokens')) is int and type(u.get('input_tokens')) is int and u['cached_input_tokens']>u['input_tokens']: bad+=1
            if type(u.get('reasoning_output_tokens')) is int and type(u.get('output_tokens')) is int and u['reasoning_output_tokens']>u['output_tokens']: bad+=1
    values={k:None if not turns or missing[k] else sums[k] for k in FIELDS}
    i,c=values['input_tokens'],values['cached_input_tokens']
    complete=bool(turns and not bad and not failed and not errors and all(v is not None for v in values.values()))
    return {'turns':turns,'failed_turns':failed,'error_events':errors,'invalid_records':bad,'complete':complete,**values,'new_input_tokens':i-c if i is not None and c is not None and i>=c and not bad else None,'note':'Reported exec events only; failed or missing usage can undercount; no quota conversion.'}

def estimate(u, rates):
    if not u['complete'] or u['new_input_tokens'] is None: return None
    if any(not math.isfinite(r) or r<0 for r in rates): raise ValueError('invalid rates')
    return sum(u[k]*r for k,r in zip(('new_input_tokens','cached_input_tokens','output_tokens'),rates))/1e6

def doctor():
    return {x: bool(shutil.which(x)) for x in ['codex','git','rg','rtk','uvx','context-mode','graphify','headroom']}

def main():
    p=argparse.ArgumentParser(description=__doc__); s=p.add_subparsers(dest='cmd',required=True)
    a=s.add_parser('search'); a.add_argument('root'); a.add_argument('query'); a.add_argument('--limit',type=int,default=20,choices=range(1,201))
    a=s.add_parser('symbols'); a.add_argument('root'); a.add_argument('file')
    a=s.add_parser('ranges'); a.add_argument('file'); a.add_argument('start',type=int); a.add_argument('end',type=int)
    a=s.add_parser('usage'); a.add_argument('file'); a.add_argument('--rates',nargs=3,type=float,metavar=('NEW','CACHED','OUTPUT'),help='Optional illustrative USD per million, uniform rates only')
    s.add_parser('doctor'); a=p.parse_args()
    try:
        if a.cmd=='ranges': ranges(a.file,a.start,a.end); return
        if a.cmd=='search': out=search(a.root,a.query,a.limit)
        elif a.cmd=='symbols': out=symbols(a.root,a.file)
        elif a.cmd=='doctor': out=doctor()
        else:
            out=read_usage(a.file)
            if a.rates is not None: out['uniform_rate_estimate_usd']=estimate(out,a.rates); out['pricing_warning']='Illustrative only; excludes writes, per-request context tiers and speed. Not subscription usage.'
        print(json.dumps(out,ensure_ascii=True,indent=2))
    except (OSError,ValueError,SyntaxError,subprocess.CalledProcessError) as e: p.exit(2,f'{e}\n')
if __name__=='__main__': main()
