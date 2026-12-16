#!/usr/bin/env python3
"""Opt-in read-only log evidence. Host must pass an explicit allowlist of non-sensitive files."""
import argparse
import json
import os
import stat
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/astra-lean/scripts'))
from log_preview import compact

NAME = 'compact_logs'
TOOL = {
    'name': NAME,
    'description': 'Read compact diagnostic and recovery evidence from approved logs. Partial; verify original lines.',
    'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False},
    'annotations': {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False},
}


def validate(root, names):
    root = Path(root).resolve(strict=True)
    if not root.is_dir() or not 1 <= len(names) <= 8 or len(set(names)) != len(names):
        raise ValueError('invalid workspace or log allowlist')
    paths = []
    for name in names:
        # Intentionally limited to files in the root; no recursive access or arbitrary user paths.
        if not isinstance(name, str) or not name or any(c in name for c in '/\\:\x00') or Path(name).suffix.lower() != '.log':
            raise ValueError('root-level .log files only')
        p = root / name
        st = p.lstat()
        if not stat.S_ISREG(st.st_mode) or getattr(st, 'st_file_attributes', 0) & 0x400 or st.st_nlink != 1 or p.resolve(strict=True).parent != root:
            raise ValueError('links and special files refused')
        paths.append(p)
    return paths


def evidence(root, names, budget=2400):
    return compact(validate(root, names), budget)


def dispatch(method, params, root, names, budget):
    if method == 'initialize':
        offered = params.get('protocolVersion')
        return {'protocolVersion': offered if offered in ('2024-11-05','2025-03-26','2025-06-18','2025-11-25') else '2025-11-25', 'capabilities': {'tools': {}}, 'serverInfo': {'name': 'astra-lean-direct', 'version': '0.9.0-alpha.1'}}
    if method == 'ping': return {}
    if method == 'tools/list': return {'tools': [TOOL]}
    if method == 'tools/call':
        if params.get('name') != NAME or params.get('arguments', {}) != {}:
            return {'isError': True, 'content': [{'type':'text','text':'Unknown tool or arguments; only approved logs are available.'}]}
        try:
            text = evidence(root, names, budget)
            return {'content': [{'type':'text','text':text}]}
        except (OSError, ValueError, UnicodeError):
            return {'isError': True, 'content': [{'type':'text','text':'Approved log unavailable or changed; inspect originals with native tools.'}]}
    raise KeyError(method)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', required=True, type=Path)
    p.add_argument('--file', action='append', required=True)
    p.add_argument('--max-bytes', type=int, default=2400)
    p.add_argument('--preview', action='store_true', help='Print evidence locally rather than start MCP')
    p.add_argument('--overrides', action='store_true', help='Print JSON list of per-call Codex arguments only; no execution')
    a = p.parse_args()
    if not 512 <= a.max_bytes <= 16000: p.error('invalid byte budget')
    try:
        validate(a.root, a.file)
        root = a.root.resolve(strict=True)
        if a.preview and a.overrides: p.error('choose one mode')
        if a.preview:
            sys.stdout.buffer.write(evidence(root, a.file, a.max_bytes).encode('utf-8')); return
        if a.overrides:
            args = [str(Path(__file__).resolve()), '--root', str(root), '--max-bytes', str(a.max_bytes)]
            for f in a.file: args.extend(['--file', f])
            entries = {'command': sys.executable, 'args': args, 'enabled': True, 'required': True, 'enabled_tools': [NAME]}
            out = []
            for k,v in entries.items(): out += ['-c', 'mcp_servers.astra_lean_direct.' + k + '=' + json.dumps(v, ensure_ascii=False)]
            print(json.dumps(out, ensure_ascii=True)); return
    except (ValueError,OSError): p.exit(2,'Invalid or unavailable approved logs.\n')
    for line in sys.stdin.buffer:
        try:
            msg = json.loads(line)
            if not isinstance(msg,dict) or 'id' not in msg: continue
            response = {'jsonrpc':'2.0','id':msg['id']}
            try: response['result'] = dispatch(msg.get('method'),msg.get('params') or {},root,a.file,a.max_bytes)
            except KeyError: response['error'] = {'code':-32601,'message':'Method not found'}
            except (TypeError, AttributeError, ValueError): response['error'] = {'code':-32602,'message':'Invalid request'}
            print(json.dumps(response,ensure_ascii=True),flush=True)
        except (ValueError,TypeError): continue

if __name__ == '__main__': main()
