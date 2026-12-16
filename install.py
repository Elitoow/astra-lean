#!/usr/bin/env python3
"""Install/remove standalone skill without touching Codex config or other skills."""
import argparse
import hashlib
import json
import shutil
from pathlib import Path

BASE=Path(__file__).resolve().parent
SOURCE=BASE/'plugins/astra-lean/skills/astra-lean'
MARKER='.astra-lean-install.json'

def inventory(p):
    if p.is_symlink(): raise ValueError('symlink destination refused')
    result={}
    for f in sorted(p.rglob('*')):
        if f.is_symlink(): raise ValueError('symlink refused')
        if f.is_file() and f.name!=MARKER:
            result[f.relative_to(p).as_posix()]=hashlib.sha256(f.read_bytes()).hexdigest()
    return result

def destination(root):
    return Path(root).expanduser().resolve()/'.agents/skills/astra-lean'

def install(root):
    dest=destination(root)
    if dest.exists() or dest.is_symlink(): raise ValueError('Already exists; uninstall intact version or back up manually. No overwrite.')
    dest.parent.mkdir(parents=True,exist_ok=True)
    shutil.copytree(SOURCE,dest,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
    (dest/MARKER).write_text(json.dumps({'version':'0.9.0-alpha.1','files':inventory(dest)},indent=2),encoding='utf-8')
    return dest

def uninstall(root):
    dest=destination(root)
    if dest.is_symlink() or not (dest/MARKER).is_file(): raise ValueError('Not an installation owned by this installer')
    m=json.loads((dest/MARKER).read_text(encoding='utf-8'))
    if inventory(dest)!=m['files']: raise ValueError('Files changed; preserve/back up and remove manually')
    shutil.rmtree(dest)
    return dest

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('action',choices=['install','uninstall']); p.add_argument('--root',default=str(Path.home()),help='Home directory or project root')
    a=p.parse_args()
    try: print((install if a.action=='install' else uninstall)(a.root))
    except (OSError,ValueError,KeyError) as e: p.exit(2,f'{e}\n')
if __name__=='__main__': main()
