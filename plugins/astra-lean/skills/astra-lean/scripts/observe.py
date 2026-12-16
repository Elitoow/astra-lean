#!/usr/bin/env python3
"""Optional observational hook. No commands, prompts, outputs or IDs retained."""
import json
import os
import sys
import time
from pathlib import Path

def main():
    # Only explicit opt-in and valid plugin-owned data location.
    if os.environ.get('ASTRA_LEAN_OBSERVE')!='1' or not os.environ.get('PLUGIN_DATA'): return
    try:
        event=json.load(sys.stdin)
        if not isinstance(event,dict) or event.get('hook_event_name')!='PostToolUse' or event.get('tool_name')!='Bash': return
        data=Path(os.environ['PLUGIN_DATA']); data.mkdir(parents=True,exist_ok=True)
        dest=data/'astra-lean-events.jsonl'
        if dest.is_symlink() or (dest.exists() and dest.stat().st_size>=1024*1024): return
        record={'event':'post_shell','time_utc_epoch':int(time.time())}
        with dest.open('a',encoding='utf-8') as f: f.write(json.dumps(record)+'\n')
    except (OSError,ValueError,TypeError): pass
if __name__=='__main__': main()
