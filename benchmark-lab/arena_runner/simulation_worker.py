from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

def main():
    p=argparse.ArgumentParser();p.add_argument("--scenario",required=True);p.add_argument("--events",type=Path,required=True);a=p.parse_args()
    a.events.parent.mkdir(parents=True,exist_ok=True)
    if a.scenario=="incomplete":a.events.write_text("{broken\n",encoding="utf-8");return 0
    events=[{"type":"thread.started","thread_id":"123e4567-e89b-42d3-a456-426614174000"},{"type":"turn.started"}]
    if a.scenario not in ("timeout","interrupt"):
        events.extend([{"type":"item.started","item":{"id":"tool1","type":"command_execution","command":"python log_preview.py --compact"}},
          {"type":"item.completed","item":{"id":"tool1","type":"command_execution","command":"python log_preview.py --compact","exit_code":0,"aggregated_output":"preview evidence"}},
          {"type":"turn.completed","usage":{"input_tokens":100,"cached_input_tokens":20,"output_tokens":30,"reasoning_output_tokens":5}}])
    a.events.write_text("".join(json.dumps(x)+"\n" for x in events),encoding="utf-8")
    if a.scenario in ("timeout","interrupt"):time.sleep(5)
    return 0

if __name__=="__main__":raise SystemExit(main())
