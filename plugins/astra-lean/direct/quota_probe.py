#!/usr/bin/env python3
"""Read ChatGPT limits using Codex app-server stdio. No turns, login changes or paid API."""
import argparse
from datetime import datetime, timezone
import json
import math
import queue
import subprocess
import threading
import time
from pathlib import Path


def normalize(result, now=None):
    now = now or datetime.now(timezone.utc)
    buckets = result.get('rateLimitsByLimitId')
    if buckets is not None:
        if not isinstance(buckets,dict) or 'codex' not in buckets: raise ValueError('Codex bucket unavailable')
        limit = buckets['codex']
    else:
        limit = result.get('rateLimits')
    if not isinstance(limit,dict) or limit.get('limitId') not in ('codex',None): raise ValueError('Codex bucket unavailable')
    def window(name, minutes):
        w = limit.get(name)
        if not isinstance(w,dict): raise ValueError('quota window unavailable')
        used, duration, reset = w.get('usedPercent'), w.get('windowDurationMins'), w.get('resetsAt')
        if type(used) not in (int,float) or not math.isfinite(used) or not 0<=used<=100 or duration != minutes or type(reset) is not int or reset<=now.timestamp():
            raise ValueError('invalid or reset quota window')
        return {'window_minutes':minutes,'used_percent':used,'resets_at':reset}
    return {'timestamp':now.isoformat().replace('+00:00','Z'),'timestamp_semantics':'local receipt time; backend sample age not independently provided','source':'codex_app_server_account_rateLimits_read','limit_id':'codex','primary':window('primary',300),'secondary':window('secondary',10080),'rate_limit_reached_type':limit.get('rateLimitReachedType'),'spend_control_reached':limit.get('spendControlReached')}


def probe(executable, timeout=20):
    executable = Path(executable).resolve(strict=True)
    if not executable.is_file(): raise ValueError('CLI unavailable')
    proc = subprocess.Popen([str(executable),'app-server'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding='utf-8',errors='replace',bufsize=1)
    q = queue.Queue(maxsize=256)
    def pump():
        try:
            for line in proc.stdout: q.put(line,timeout=1)
        except (OSError, ValueError, queue.Full): pass
        finally:
            try: q.put(None,timeout=1)
            except queue.Full: pass
    thread = threading.Thread(target=pump,daemon=True); thread.start()
    deadline = time.monotonic()+timeout
    def send(msg):
        proc.stdin.write(json.dumps(msg)+'\n'); proc.stdin.flush()
    def request(id, method, params=None):
        msg = {'id':id,'method':method}
        if params is not None: msg['params']=params
        send(msg)
        while True:
            remaining = deadline-time.monotonic()
            if remaining<=0: raise TimeoutError('app-server deadline')
            try: line = q.get(timeout=remaining)
            except queue.Empty: raise TimeoutError('app-server deadline') from None
            if line is None: raise ValueError('app-server closed')
            reply=json.loads(line)
            if reply.get('id')==id and 'method' not in reply:
                if 'error' in reply or not isinstance(reply.get('result'),dict): raise ValueError('app-server request failed')
                return reply['result']
            if 'id' in reply and 'method' in reply: raise ValueError('unexpected server request; refusing authentication or other actions')
    try:
        request(0,'initialize',{'clientInfo':{'name':'astra_lean','title':'Astra Lean','version':'0.9.0-alpha.1'}})
        send({'method':'initialized'})
        account=request(1,'account/read',{'refreshToken':False}).get('account')
        if not isinstance(account,dict) or account.get('type')!='chatgpt': raise ValueError('ChatGPT authentication required')
        return normalize(request(2,'account/rateLimits/read'))
    finally:
        try: proc.stdin.close()
        except OSError: pass
        try: proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill(); proc.wait(timeout=2)
        thread.join(timeout=1)
        proc.stdout.close()


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--codex',required=True); p.add_argument('--timeout',type=int,default=20,choices=range(5,61)); a=p.parse_args()
    try: print(json.dumps({'ok':True,'inference_requested':False,'snapshot':probe(a.codex,a.timeout)},indent=2))
    except (OSError,ValueError,TimeoutError,subprocess.SubprocessError):
        print(json.dumps({'ok':False,'inference_requested':False,'snapshot':None,'reason':'quota unavailable or incompatible app-server; do not start benchmark'})); raise SystemExit(2)

if __name__=='__main__': main()
