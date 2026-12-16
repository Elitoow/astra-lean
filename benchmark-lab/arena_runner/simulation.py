from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCENARIOS=("normal","over-reserve","interrupt","timeout","adapter","reset","identity","external-use","quota-missing","incomplete")

def _snapshot(used=53,account="a"*64,reset_shift=0):
    now=datetime.now(timezone.utc)
    primary=int((now+timedelta(hours=4)).timestamp())//3600*3600
    weekly=int((now+timedelta(days=5)).timestamp())//3600*3600+reset_shift
    return {"timestamp":now.isoformat().replace("+00:00","Z"),"backend_sampled_at":None,"account_type":"chatgpt",
      "account_id_sha256":account,"ordinary_usage_allowed":True,"limit_id":"codex","spend_control_reached":False,
      "rate_limit_reached_type":None,"primary":{"window_minutes":300,"used_percent":5,"resets_at":primary},
      "secondary":{"window_minutes":10080,"used_percent":used,"resets_at":weekly}}

class SimulatedCodex:
    """Deterministic offline host substitute; never invokes Codex or a model."""
    def __init__(self,name="normal"):
        if name not in SCENARIOS:raise ValueError(f"unknown scenario: {name}")
        self.name=name;self.launch_count=0;self.retry_count=0;self.read_count=0
    def compatibility(self,adapter_id):
        return {"ok":False,"reason":"simulated_adapter_failure"} if self.name=="adapter" else {"ok":True,"reason":"synthetic_compatible"}
    def next_snapshot(self):
        self.read_count+=1
        if self.name=="quota-missing" and self.read_count==1:return None
        used=53
        if self.name=="over-reserve" and self.read_count>=2:used=55
        if self.name=="external-use" and self.read_count>=3:used=54
        account="b"*64 if self.name=="identity" and self.read_count>=2 else "a"*64
        reset=3600 if self.name=="reset" and self.read_count>=2 else 0
        return _snapshot(used,account,reset)
    def launch(self,command,cwd,timeout,stdout_path,stderr_path):
        self.launch_count+=1
        worker=Path(__file__).with_name("simulation_worker.py")
        stdout_path.parent.mkdir(parents=True,exist_ok=True)
        env=__import__('os').environ.copy();env["PYTHONDONTWRITEBYTECODE"]="1"
        error_output=stderr_path.open("wb")
        try:
            proc=subprocess.Popen([sys.executable,str(worker),"--scenario",self.name,"--events",str(stdout_path)],
                cwd=str(cwd),env=env,stdout=error_output,stderr=subprocess.STDOUT)
            start=time.monotonic()
            if self.name=="interrupt":
                time.sleep(.05);proc.terminate();proc.wait(timeout=5);raise KeyboardInterrupt()
            wait_seconds=.05 if self.name=="timeout" else timeout
            try:code=proc.wait(timeout=wait_seconds);timed_out=False
            except subprocess.TimeoutExpired:
                proc.kill();proc.wait(timeout=5);code=proc.returncode;timed_out=True
            elapsed=time.monotonic()-start
            return (code,timed_out,elapsed)
        finally:error_output.close()
    @staticmethod
    def evaluate(run_dir,action):return {"status":"passed","passed":True,"tests_run":6,"exit_code":0,"source":"synthetic"}

