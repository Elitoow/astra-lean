#!/usr/bin/env python3
"""Explicit, bounded source evidence for Python definitions and selected line ranges.
No network, no edits, no automatic repository traversal or context rewriting.
"""
import argparse
import ast
import json
from pathlib import Path
from lean import safe_file

MAX_PACKET = 24_000
MAX_LINES = 240


def definitions(tree):
    result=[]
    def visit(node, scope=()):
        if isinstance(node,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef)):
            qualified=(*scope,node.name)
            start=min([node.lineno]+[d.lineno for d in node.decorator_list])
            result.append({'symbol':'.'.join(qualified),'start':start,'end':node.end_lineno,'kind':type(node).__name__})
            scope=qualified
        for child in ast.iter_child_nodes(node): visit(child,scope)
    visit(tree)
    return result


def packet(root, relative, symbol=None, spans=None, max_chars=MAX_PACKET):
    if type(max_chars) is not int or not 1000<=max_chars<=MAX_PACKET: raise ValueError('invalid character budget')
    if bool(symbol)==bool(spans): raise ValueError('choose one exact symbol or explicit ranges')
    p=safe_file(root,relative); text=p.read_text(encoding='utf-8'); lines=text.splitlines()
    if '\x00' in text: raise ValueError('binary file')
    if symbol:
        if p.suffix!='.py': raise ValueError('AST supports Python only; use explicit ranges or native language-aware tools')
        matches=[d for d in definitions(ast.parse(text)) if d['symbol']==symbol]
        if len(matches)!=1:
            return {'file':str(relative),'status':'ambiguous_or_missing','matches':matches[:30], 'note':'Use exact qualified symbol or inspect definitions; no source selected.'}
        spans=[(matches[0]['start'],matches[0]['end'])]
    if len(spans)>12: raise ValueError('maximum 12 ranges')
    normalized=[]
    for start,end in sorted(spans):
        if not 1<=start<=end<=len(lines): raise ValueError('range outside source')
        if normalized and start<=normalized[-1][1]+1: normalized[-1]=(normalized[-1][0],max(end,normalized[-1][1]))
        else: normalized.append((start,end))
    ranges=[{'start':a,'end':b} for a,b in normalized]
    if sum(b-a+1 for a,b in normalized)>MAX_LINES:
        return {'file':str(relative),'status':'over_budget','ranges':ranges,'note':'No partial definition returned; read full relevant source or request narrower explicit ranges.'}
    blocks=[{'start':a,'end':b,'source':'\n'.join(lines[a-1:b])} for a,b in normalized]
    if sum(len(b['source']) for b in blocks)>max_chars:
        return {'file':str(relative),'status':'over_budget','ranges':ranges,'note':'No partial definition returned; inspect original source.'}
    return {'file':str(relative),'status':'selected','source_lines':len(lines),'selected_lines':sum(b-a+1 for a,b in normalized),'blocks':blocks,'note':'Exact selected lines, not complete dependency analysis. Inspect callers, tests, imports and omitted context as needed.'}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('root');p.add_argument('file');g=p.add_mutually_exclusive_group(required=True);g.add_argument('--symbol');g.add_argument('--range',dest='spans',action='append',nargs=2,type=int,metavar=('START','END'));p.add_argument('--max-chars',type=int,default=MAX_PACKET);a=p.parse_args()
    try: print(json.dumps(packet(a.root,a.file,a.symbol,a.spans,a.max_chars),ensure_ascii=True))
    except (ValueError,OSError,UnicodeError,SyntaxError) as exc: p.exit(2,f'{exc}\n')

if __name__=='__main__': main()
