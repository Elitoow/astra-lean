#!/usr/bin/env python3
"""Analyze manually collected A/B attempts. No Codex invocation or network."""
import argparse
import collections
import json
import math
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'plugins/astra-lean/skills/astra-lean/scripts'))
from lean import read_usage, estimate

def report(manifest):
    path=Path(manifest).resolve(); data=json.loads(path.read_text(encoding='utf-8')); arms=collections.defaultdict(list); keys=set(); paired=collections.defaultdict(set)
    rates=data.get('uniform_rates_usd_per_million')
    if rates is not None and (not isinstance(rates,list) or len(rates)!=3 or any(type(x) not in (int,float) or x<0 or not math.isfinite(x) for x in rates)): raise ValueError('invalid rates')
    for r in data['attempts']:
        key=(r['task'],r['replicate'],r['arm']);
        if key in keys: raise ValueError('duplicate task/replicate/arm')
        keys.add(key); paired[key[:2]].add(key[2])
        if type(r['passed']) is not bool or type(r['seconds']) not in (int,float) or not math.isfinite(r['seconds']) or r['seconds']<0: raise ValueError('invalid outcome/time')
        u=read_usage(path.parent/r['events']); quota=r.get('quota_delta')
        if quota is not None and (type(quota) not in (int,float) or not math.isfinite(quota) or quota<0): raise ValueError('invalid quota delta')
        arms[r['arm']].append((r,u,estimate(u,rates) if rates is not None else None,quota))
    result={}
    for arm,rows in arms.items():
        n=len(rows); wins=sum(r['passed'] for r,u,c,q in rows); complete=all(u['complete'] for r,u,c,q in rows); cost=sum(c for r,u,c,q in rows) if all(c is not None for r,u,c,q in rows) else None
        quota=sum(q for r,u,c,q in rows) if all(q is not None for r,u,c,q in rows) else None
        result[arm]={'attempts':n,'passed':wins,'success_rate':wins/n,'elapsed_seconds':sum(r['seconds'] for r,u,c,q in rows),'usage_complete':complete,'tokens':{k:sum(u[k] for r,u,c,q in rows) if complete else None for k in ('new_input_tokens','cached_input_tokens','output_tokens','reasoning_output_tokens')},'uniform_estimate_usd':cost,'uniform_estimate_per_success':cost/wins if wins and cost is not None else None,'observed_quota_total':quota,'observed_quota_per_success':quota/wins if wins and quota is not None else None}
    for a in result.values():
        a['tokens_per_success']={k:v/a['passed'] if v is not None and a['passed'] else None for k,v in a['tokens'].items()}
    balanced=bool(paired) and len(arms)>=2 and all(x==set(arms) for x in paired.values())
    checks=[]
    if balanced and set(arms)=={'baseline','lean'}:
        outcomes={(r['task'],r['replicate'],r['arm']):r['passed'] for rows in arms.values() for r,u,c,q in rows}
        checks=[{'task':t,'replicate':rep} for t,rep in paired if outcomes[t,rep,'baseline'] and not outcomes[t,rep,'lean']]
    comparable=balanced and set(arms)=={'baseline','lean'}
    return {'metadata':data.get('metadata',{}),'paired_coverage':balanced,'observed_quality_regressions':checks if comparable else None,'observed_pair_gate_passed':not checks if comparable else None,'arms':result,'warning':'Descriptive only; costs include failed attempts with available complete usage. Missing/failed event usage makes estimate unknown. Quota deltas manually measured in same window/unit. No claim of statistical significance or quality parity.'}

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('manifest'); a=p.parse_args(); print(json.dumps(report(a.manifest),indent=2,ensure_ascii=False))
