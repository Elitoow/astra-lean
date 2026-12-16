from __future__ import annotations

import argparse
import json
from pathlib import Path

from .runner import ArenaRunner, RunnerError, DEFAULT_TIMEOUT_SECONDS
from .adapters import AdapterContext, AstraLeanAdapter
from .simulation import SCENARIOS, SimulatedCodex, _snapshot

def main(argv=None)->int:
    p=argparse.ArgumentParser(prog="astra-arena",description="ARENA-01 local controller. Inference requires explicit authorization and an official baseline; private calibration is not public validation.")
    p.add_argument("--campaign-root",type=Path)
    p.add_argument("--campaign-ledger",type=Path)
    sub=p.add_subparsers(dest="command",required=True)
    prep=sub.add_parser("prepare");prep.add_argument("--run-id",required=True);prep.add_argument("--order",choices=("AB","BA"),default="AB")
    init=sub.add_parser("init-home");init.add_argument("--run-id",required=True)
    stage=sub.add_parser("stage-astra");stage.add_argument("--run-id",required=True);stage.add_argument("--cli",type=Path,required=True);stage.add_argument("--code-home",type=Path,required=True)
    dry=sub.add_parser("dry-run");dry.add_argument("--run-id",required=True);dry.add_argument("--cli",type=Path);dry.add_argument("--code-home",type=Path)
    sim=sub.add_parser("simulate");sim.add_argument("--run-id",required=True);sim.add_argument("--scenario",choices=SCENARIOS,default="normal")
    baseline=sub.add_parser("capture-baseline");baseline.add_argument("--run-id",required=True);baseline.add_argument("--code-home",type=Path,required=True);baseline.add_argument("--cli",type=Path,required=True)
    review=sub.add_parser("record-review");review.add_argument("--run-id",required=True);review.add_argument("--record",type=Path,required=True)
    export=sub.add_parser("export-review");export.add_argument("--run-id",required=True)
    digest=sub.add_parser("review-digest");digest.add_argument("--run-id",required=True)
    authorize=sub.add_parser("authorize");authorize.add_argument("--run-id",required=True);authorize.add_argument("--authorize-inference",action="store_true",required=True)
    private_auth=sub.add_parser("authorize-private-calibration");private_auth.add_argument("--run-id",required=True);private_auth.add_argument("--authorize-private-calibration",action="store_true",required=True)
    clean=sub.add_parser("cleanup");clean.add_argument("--run-id",required=True);clean.add_argument("--cli",type=Path,required=True);clean.add_argument("--code-home",type=Path,required=True)
    run=sub.add_parser("run");run.add_argument("--run-id",required=True);run.add_argument("--cli",type=Path,required=True);run.add_argument("--code-home",type=Path,required=True)
    run.add_argument("--authorize-inference",action="store_true",help="explicitly allow execution after review and budget gates pass")
    run.add_argument("--timeout-seconds",type=int,default=DEFAULT_TIMEOUT_SECONDS)
    a=p.parse_args(argv);controller=ArenaRunner(campaign_root=a.campaign_root,campaign_ledger_path=a.campaign_ledger)
    try:
        if a.command=="prepare":
            path=controller.prepare(a.run_id,order=a.order);result={"run_dir":str(path),"status":"prepared","inference_started":False}
        elif a.command=="init-home":result={"code_home":str(controller.initialize_isolated_home(a.run_id)),"inference_started":False}
        elif a.command=="stage-astra":
            state=controller.load_state(a.run_id);version=controller.cli_version_reader(a.cli)
            owner=json.loads((a.code_home/".astra-arena-owned.json").read_text(encoding="utf-8"))
            if owner.get("run_id")!=a.run_id:raise RunnerError("isolated home belongs to another run")
            ctx=AdapterContext(controller.lab_root,controller.candidate_root,a.code_home,version,None,None,cli_path=a.cli,runner_owned_home=True)
            result=AstraLeanAdapter().prepare_environment(ctx)
        elif a.command=="dry-run":result=controller.dry_run(a.run_id,cli=a.cli,code_home=a.code_home)
        elif a.command=="simulate":
            state=controller.load_state(a.run_id)
            if state.get("baseline_snapshot") is None:controller.freeze_baseline(a.run_id,_snapshot(),source="fixture")
            result=controller.simulate(a.run_id,SimulatedCodex(a.scenario))
        elif a.command=="capture-baseline":result=controller.capture_official_baseline(a.run_id,a.code_home,a.cli)
        elif a.command=="record-review":result=controller.record_independent_review(a.run_id,json.loads(a.record.read_text(encoding="utf-8")))
        elif a.command=="export-review":result=controller.export_review_bundle(a.run_id)
        elif a.command=="review-digest":result={"run_id":a.run_id,"prepared_manifest_sha256":controller.prepared_manifest_sha256(a.run_id)}
        elif a.command=="authorize":result=controller.authorize_inference(a.run_id,explicit=a.authorize_inference)
        elif a.command=="authorize-private-calibration":result=controller.authorize_private_calibration(a.run_id,explicit=a.authorize_private_calibration)
        elif a.command=="cleanup":
            state=controller.load_state(a.run_id);owner=json.loads((a.code_home/".astra-arena-owned.json").read_text(encoding="utf-8"))
            if owner.get("run_id")!=a.run_id:raise RunnerError("isolated home belongs to another run")
            ctx=AdapterContext(controller.lab_root,controller.candidate_root,a.code_home,controller.cli_version_reader(a.cli),None,None,cli_path=a.cli,runner_owned_home=True)
            result=AstraLeanAdapter().cleanup(ctx)
        else:result=controller.run(a.run_id,authorize=a.authorize_inference,cli=a.cli,code_home=a.code_home,timeout_seconds=a.timeout_seconds)
        print(json.dumps(result,indent=2,ensure_ascii=False,default=str));return 0
    except (RunnerError,ValueError,OSError) as exc:
        print(json.dumps({"error":type(exc).__name__,"message":str(exc),"inference_started":False},ensure_ascii=False));return 2

if __name__=="__main__":raise SystemExit(main())
