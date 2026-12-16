from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from controller import benchmark_controller as bc
from arena_budget import ArenaBudget, PHASES
from .adapters import (AdapterContext, AdapterError, AdapterRegistry, AstraLeanAdapter,
                       CodexNativeAdapter, MODEL_CATALOG, STABLE_CLI, STAGING_PLUGIN_ID)

LAB_ROOT=Path(__file__).resolve().parents[1]
DEFAULT_CAMPAIGN_ROOT=Path.home()/".astra-arena"/"ARENA-01"
WORKLOAD_ID="L01"
WORKLOAD_SLUG="01-correlated-logs"
DEFAULT_MODEL=MODEL_CATALOG["Astra"]
REASONING_EFFORT="medium"
DEFAULT_TIMEOUT_SECONDS=480
DEFAULT_EXPECTED_SECONDS=180
TASK_RESERVE_PP=0.5
ROUNDING_MARGIN_PP=1.0
TERMINAL={"completed","failed","timeout","interrupted","adapter_incompatible","blocked_reset",
          "blocked_identity","quota_unavailable","incomplete","cli_startup_error","quota_snapshot_unavailable"}


class RunnerError(RuntimeError):
    pass


def utc_now()->datetime:
    return datetime.now(timezone.utc)


def now_iso()->str:
    return utc_now().isoformat(timespec="milliseconds").replace("+00:00","Z")


def read_json(path:Path)->dict:
    try:
        value=json.loads(path.read_text(encoding="utf-8"))
    except (OSError,json.JSONDecodeError) as exc:
        raise RunnerError(f"cannot read JSON state: {path.name}") from exc
    if not isinstance(value,dict): raise RunnerError("state document must be a JSON object")
    return value


class ArenaRunner:
    """Sequential Arena executor using the qualified Codex Controller primitives."""
    def __init__(self,lab_root:Path=LAB_ROOT,*,campaign_root:Path|None=None,campaign_ledger_path:Path|None=None,
        adapters=None,launcher=None,evaluator=None,auth_checker=None,cli_version=None,
        snapshot_reader=None,session_resolver=None):
        self.lab_root=Path(lab_root).resolve()
        # Prefer the frozen, distributable Alpha payload. The adjacent working
        # copy can contain build outputs and generated paths that are not part
        # of the release and can fail Windows staging on long paths.
        candidates=(self.lab_root.parent.parent/"dist"/"Astra-Lean-v0.9.0-alpha.1-clean",
                    self.lab_root.parent/"Astra-Lean-v0.9.0-alpha.1-clean",
                    self.lab_root.parent/"Astra-Lean-v0.9.0-alpha.1")
        self.candidate_root=next((path for path in candidates if path.is_dir()),candidates[-1])
        campaign_root_was_explicit=campaign_root is not None
        self.campaign_root=Path(campaign_root or DEFAULT_CAMPAIGN_ROOT).resolve()
        self.runs_root=self.campaign_root/"runs"
        self.lock_path=self.campaign_root/"campaign.lock"
        default_ledger=(self.campaign_root/"campaign-ledger.json" if campaign_root_was_explicit
                        else self.lab_root/"arena-01-state.json")
        self.ledger_path=Path(campaign_ledger_path or default_ledger).resolve()
        self.registry=AdapterRegistry(adapters or [CodexNativeAdapter(),AstraLeanAdapter()])
        self.launcher=launcher or bc.launch_process
        self.evaluator=evaluator or bc.evaluate_workspace
        self.auth_checker=auth_checker
        self.cli_version_reader=cli_version or bc.cli_version
        self.snapshot_reader=snapshot_reader or bc.direct_quota_snapshot
        self.session_resolver=session_resolver or bc._exact_session_metrics

    def run_path(self,run_id:str)->Path:
        return self.runs_root/bc.checked_run_id(run_id)

    def budget_plan(self)->tuple[float,dict]:
        plan=read_json(self.lab_root/"arena-01-planning.json")
        budget=ArenaBudget(plan,{"campaign_id":"ARENA-01"})
        return budget.authorized_target,dict(budget.phase_allocations)

    def campaign_lock(self):
        lock=bc.RunLock(self.lock_path)
        class _WrappedLock:
            def __enter__(inner):
                try:return lock.__enter__()
                except bc.GuardError as exc:raise RunnerError(str(exc)) from exc
            def __exit__(inner,*args):return lock.__exit__(*args)
        return _WrappedLock()

    def prepare(self,run_id:str,*,order:str="AB",workload:str=WORKLOAD_ID)->Path:
        run_id=bc.checked_run_id(run_id)
        if order not in ("AB","BA"): raise RunnerError("Arena calibration order must be AB or BA")
        if workload!=WORKLOAD_ID: raise RunnerError("P09.8 currently supports the frozen L01 calibration workload only")
        source=self.lab_root/"fixtures"/WORKLOAD_SLUG
        if not source.is_dir() or source.is_symlink(): raise RunnerError("frozen L01 fixture unavailable")
        run_dir=self.run_path(run_id)
        if run_dir.exists(): raise RunnerError("run id already exists; preserve it and choose a new id")
        bc.secure_artifact_dir(run_dir)
        target,phases=self.budget_plan()
        state={"schema_version":1,"campaign_id":"ARENA-01","run_id":run_id,"workload":WORKLOAD_ID,
            "workload_source":"frozen_fixture","experimental_order":order,"phase":"calibration",
            "created_at":now_iso(),"status":"prepared","model":DEFAULT_MODEL,"model_family":"Astra",
            "reasoning_effort":REASONING_EFFORT,"expected_seconds":DEFAULT_EXPECTED_SECONDS,
            "timeout_seconds":DEFAULT_TIMEOUT_SECONDS,"budget_target_pp":target,
            "phase_allocation_pp":phases["calibration"],"rounding_margin_pp":ROUNDING_MARGIN_PP,
            "task_reserve_pp":TASK_RESERVE_PP,"baseline_snapshot":None,"baseline_source":None,
            "last_snapshot":None,"authorization":{"run_authorized":False,"human_review_status":"pending"},
            "validation_scope":"private_calibration_unreviewed","public_validation_status":"pending_independent_review",
            "inference_started":False,"simulation":False,"tasks":[],"history":[],"stop_reason":None}
        original_hashes=bc.tree_hashes(source)
        prompt_source=bc.ORIGINAL_PROMPT.replace("Piloto 02","ARENA-01 Calibration L01")
        adapter_order=("codex-native","astra-lean") if order=="AB" else ("astra-lean","codex-native")
        try:
            for ordinal,adapter_id in enumerate(adapter_order,1):
                adapter=self.registry.get(adapter_id)
                arm="A" if adapter_id=="codex-native" else "B"
                workspace=run_dir/"workspaces"/arm/WORKLOAD_SLUG
                workspace.parent.mkdir(parents=True,exist_ok=True)
                shutil.copytree(source,workspace)
                copied_hashes=bc.tree_hashes(workspace)
                if copied_hashes!=original_hashes: raise RunnerError("workspace initial hash mismatch")
                route="Bypass" if adapter_id=="codex-native" else "Selective-compact"
                prompt=prompt_source if route=="Bypass" else bc.route_prompt(prompt_source,route)
                prompt_path=run_dir/"prompts"/(arm+".txt")
                prompt_path.parent.mkdir(parents=True,exist_ok=True)
                prompt_path.write_text(prompt,encoding="utf-8",newline="")
                state["tasks"].append({"ordinal":ordinal,"key":f"calibration-{ordinal:02d}-{adapter_id}",
                    "adapter_id":adapter_id,"adapter_version":adapter.version,"arm":arm,"route":route,
                    "workspace":str(workspace),"initial_hashes":copied_hashes,
                    "initial_hash_manifest_sha256":bc.sha256_bytes(json.dumps(copied_hashes,sort_keys=True).encode()),
                    "prompt_path":str(prompt_path),"prompt_sha256":bc.sha256_file(prompt_path),
                    "status":"pending","attempts":0,"human_review":"pending"})
            state["fixture_hashes"]=original_hashes
            state["fixture_hash_manifest_sha256"]=bc.sha256_bytes(json.dumps(original_hashes,sort_keys=True).encode())
            bc.atomic_json(run_dir/"state.json",state)
            self._write_reports(run_dir,state)
            return run_dir
        except BaseException:
            (run_dir/"PREPARATION_FAILED.txt").write_text("Preparation failed; preserve this run and use a new run-id.\n",encoding="utf-8")
            raise

    def load_state(self,run_id:str)->dict:
        path=self.run_path(run_id)/"state.json"
        state=read_json(path)
        if state.get("schema_version")!=1 or state.get("campaign_id")!="ARENA-01" or not isinstance(state.get("tasks"),list):
            raise RunnerError("unknown or invalid Arena run state")
        return state

    def prepared_manifest_sha256(self,run_id:str)->str:
        state=self.load_state(run_id)
        payload={"run_id":state["run_id"],"fixture_hash_manifest_sha256":state["fixture_hash_manifest_sha256"],
            "tasks":[{"key":t["key"],"adapter_id":t["adapter_id"],"initial_hash_manifest_sha256":t["initial_hash_manifest_sha256"],
                      "prompt_sha256":t["prompt_sha256"]} for t in state["tasks"]]}
        return bc.sha256_bytes(json.dumps(payload,sort_keys=True,separators=(",",":")).encode())

    def export_review_bundle(self,run_id:str)->dict:
        state=self.load_state(run_id);run_dir=self.run_path(run_id)
        presentations=[]
        for index,task in enumerate(state["tasks"],1):
            prompt_path=Path(task["prompt_path"])
            if not prompt_path.is_file() or bc.sha256_file(prompt_path)!=task["prompt_sha256"]:
                raise RunnerError("cannot export review bundle after prompt hash changed")
            presentations.append({"condition":f"condition-{index}","prompt":prompt_path.read_text(encoding="utf-8"),
                "prompt_sha256":task["prompt_sha256"],"initial_workspace_hashes":task["initial_hashes"]})
        grader=Path(bc.GRADER)
        bundle={"schema_version":1,"run_id":run_id,"prepared_manifest_sha256":self.prepared_manifest_sha256(run_id),
            "workload":state["workload"],"fixture_hashes":state["fixture_hashes"],
            "presentations":presentations,"evaluator":{"sha256":bc.sha256_file(grader),"expected_checks":6,
                "policy":"Use the existing independent evaluator without edits."},
            "review_scope":"Check task clarity, fixture integrity, route protocol and evaluator adequacy before execution.",
            "budget_protocol":{"target_pp":self.budget_plan()[0],"phase_allocations_pp":self.budget_plan()[1],
                "global_weekly_increase":"charged once against campaign; separately recorded as unattributed; not benchmark consumption"},
            "validation_policy":"Private technical calibration, if explicitly operator-authorized, is not independent scientific review and is not public validation.",
            "blindness_note":"Adapter identifiers and arm mapping are omitted. Route wording may reveal a condition; do not infer or record the hidden mapping.",
            "inference_executed":False}
        path=run_dir/"review-bundle.json";bc.atomic_json(path,bundle)
        return {"path":str(path),"sha256":bc.sha256_file(path),"prepared_manifest_sha256":bundle["prepared_manifest_sha256"],
                "inference_started":False}

    def record_independent_review(self,run_id:str,record:dict)->dict:
        state=self.load_state(run_id)
        required={"review_status":"complete","reviewer_type":"independent_human","decision":"accepted",
                  "review_scope_confirmed":True,"evaluator_integrity_confirmed":True}
        if any(record.get(key)!=value for key,value in required.items()) or not isinstance(record.get("reviewer_id"),str) or not record["reviewer_id"].strip():
            raise RunnerError("independent human review record is incomplete")
        if record.get("run_id")!=run_id or record.get("prepared_manifest_sha256")!=self.prepared_manifest_sha256(run_id):
            raise RunnerError("review record does not match the frozen task preparation")
        state["authorization"]["human_review_status"]="complete"
        state["authorization"]["reviewer_id"]=record["reviewer_id"].strip()
        state["authorization"]["review_record_sha256"]=bc.sha256_bytes(json.dumps(record,sort_keys=True,separators=(",",":")).encode())
        state["authorization"]["review_record_path"]="external_record"
        self.save_state(run_id,state);return state

    def authorize_inference(self,run_id:str,*,explicit:bool)->dict:
        if explicit is not True:raise RunnerError("explicit inference authorization flag required")
        state=self.load_state(run_id)
        if state.get("authorization",{}).get("human_review_status")!="complete":
            raise RunnerError("independent human review must be recorded before authorization")
        state["authorization"]["run_authorized"]=True
        state["authorization"]["authorized_at"]=now_iso()
        state["authorization"]["authorization_source"]="explicit_operator_cli"
        self.save_state(run_id,state);return state

    def authorize_private_calibration(self,run_id:str,*,explicit:bool)->dict:
        """Record an operator-only private calibration authorization, never a human review."""
        if explicit is not True:raise RunnerError("explicit private-calibration authorization flag required")
        protocol=self.lab_root/"ARENA-01-PRIVATE-CALIBRATION-PROTOCOL.md"
        if not protocol.is_file():raise RunnerError("documented private calibration protocol is required")
        state=self.load_state(run_id)
        auth=state.setdefault("authorization",{})
        auth.update({"run_authorized":True,"private_calibration_authorized":True,
            "authorization_scope":"private_technical_calibration","authorization_source":"explicit_operator_cli",
            "authorized_at":now_iso(),"protocol_change_sha256":bc.sha256_file(protocol),
            "human_review_status":auth.get("human_review_status","pending"),
            "public_validation_status":"pending_independent_review"})
        state["validation_scope"]="private_calibration_unreviewed"
        state["public_validation_status"]="pending_independent_review"
        self.save_state(run_id,state);return state

    def require_stable_model_pin(self,state:dict,model:str)->dict:
        plan=read_json(self.lab_root/"arena-01-planning.json")
        row=next((item for item in plan.get("models",[]) if item.get("label")==state.get("model_family")),None)
        pin=row.get("stable_version_pin") if isinstance(row,dict) else None
        if pin!=model:raise RunnerError("stable model version pin is missing or does not match the selected Arena model")
        return {"model_family":state.get("model_family"),"stable_version_pin":pin,"matched":True}

    def save_state(self,run_id:str,state:dict)->None:
        state["updated_at"]=now_iso()
        run_dir=self.run_path(run_id)
        bc.atomic_json(run_dir/"state.json",state)
        self._write_reports(run_dir,state)

    def campaign_ledger(self)->dict|None:
        if not self.ledger_path.is_file():return None
        ledger=read_json(self.ledger_path)
        if ledger.get("campaign_id")!="ARENA-01" or ledger.get("schema_version")!=1:
            raise RunnerError("campaign ledger schema or identity mismatch")
        return ledger

    def _record_global_snapshot(self,ledger:dict,snapshot:dict,*,source:str,run_id:str,
                                phase:str|None,task_key:str|None,task_status:str|None=None)->dict:
        """Checkpoint global account movement separately from benchmark results."""
        baseline=ledger.get("baseline_snapshot")
        previous=ledger.get("last_snapshot") or baseline
        if not isinstance(baseline,dict) or not isinstance(previous,dict):
            raise RunnerError("frozen official Arena baseline is required for quota accounting")
        weekly_delta=max(0,int(snapshot["secondary"]["used_percent"])-int(previous["secondary"]["used_percent"]))
        primary_renewed=previous["primary"]["resets_at"]!=snapshot["primary"]["resets_at"]
        # Percentages across different five-hour windows are not comparable.
        five_hour_delta=(None if primary_renewed else
            max(0,int(snapshot["primary"]["used_percent"])-int(previous["primary"]["used_percent"])))
        campaign_delta=max(0,int(snapshot["secondary"]["used_percent"])-int(baseline["secondary"]["used_percent"]))
        if weekly_delta or five_hour_delta or primary_renewed:
            row={"type":"unattributed_global_usage","run_id":run_id,"phase":phase,"task_key":task_key,
                "task_status_context":task_status,"captured_at":now_iso(),
                "from_snapshot_at":previous.get("timestamp"),"to_snapshot_at":snapshot.get("timestamp"),
                "weekly_delta_pp":weekly_delta,"five_hour_delta_percent":five_hour_delta,
                "five_hour_window_renewed":primary_renewed,
                "five_hour_previous_resets_at":previous["primary"]["resets_at"],
                "five_hour_current_resets_at":snapshot["primary"]["resets_at"],
                "campaign_global_weekly_delta_pp":campaign_delta,"campaign_budget_charge_pp":weekly_delta,
                "attribution":"unattributed_global_account_usage","benchmark_attributed":False,
                "source":source,"integer_percent_resolution":True}
            ledger.setdefault("unattributed_global_usage",[]).append(row)
        ledger["last_snapshot"]=snapshot
        ledger["campaign_global_spent_pp"]=campaign_delta
        ledger["unattributed_global_spent_pp"]=sum(int(x.get("weekly_delta_pp",0)) for x in ledger.get("unattributed_global_usage",[]))
        ledger.setdefault("benchmark_attributed_quota_pp",0.0)
        ledger["budget_accounting"]={"baseline_weekly_used_percent":baseline["secondary"]["used_percent"],
            "latest_weekly_used_percent":snapshot["secondary"]["used_percent"],
            "campaign_global_spent_pp":campaign_delta,"unattributed_global_spent_pp":ledger["unattributed_global_spent_pp"],
            "benchmark_attributed_quota_pp":ledger["benchmark_attributed_quota_pp"],
            "campaign_target_pp":float(ledger.get("planning_target_pp",20.0)),
            "campaign_remaining_pp":max(0.0,float(ledger.get("planning_target_pp",20.0))-campaign_delta),
            "rounding_margin_pp":ROUNDING_MARGIN_PP,"baseline_rebased":False}
        return {"weekly_delta_pp":weekly_delta,"five_hour_delta_percent":five_hour_delta,
                "campaign_global_weekly_delta_pp":campaign_delta,"benchmark_attributed":False}

    def freeze_baseline(self,run_id:str,snapshot:dict,*,source:str="official_app_server")->dict:
        state=self.load_state(run_id)
        existing_ledger=self.campaign_ledger()
        if state.get("baseline_snapshot") is not None and (
                existing_ledger is None or state.get("baseline_snapshot")!=existing_ledger.get("baseline_snapshot")):
            raise RunnerError("run baseline does not match the immutable campaign baseline")
        if source not in ("official_app_server","fixture"): raise RunnerError("unrecognized snapshot source")
        plan=read_json(self.lab_root/"arena-01-planning.json")
        target,phases=self.budget_plan()
        ledger=existing_ledger
        if ledger is None or ledger.get("baseline_snapshot") is None:
            gate=ArenaBudget(plan,{"campaign_id":"ARENA-01"}).validate_snapshot(snapshot,utc_now())
            if not gate.permitted: raise RunnerError("baseline snapshot blocked: "+gate.reason)
            ledger=ledger or {"schema_version":1,"campaign_id":"ARENA-01","status":"not_started",
                "baseline_snapshot":None,"observations":[],"inference_started":False}
            if ledger.get("status") not in ("not_started","baseline_frozen") or ledger.get("inference_started") is True:
                raise RunnerError("existing Arena ledger has activity; refusing to seed or rebase")
            if ledger.get("observations"):
                raise RunnerError("existing Arena ledger has observations without a baseline; manual recovery required")
            ledger.update({"planning_target_pp":target,"phase_allocations_pp":phases,
                "baseline_snapshot":snapshot,"baseline_source":source,"last_snapshot":snapshot,
                "runner_observations":[],"unattributed_global_usage":[],"benchmark_attributed_quota_pp":0.0,
                "campaign_global_spent_pp":0.0,"rounding_margin_pp":ROUNDING_MARGIN_PP,
                "baseline_frozen_at":now_iso(),"rebaselining_allowed":False,
                "status":"baseline_frozen","inference_started":False})
            bc.atomic_json(self.ledger_path,ledger)
        else:
            if ledger.get("baseline_source")=="official_app_server" and source!="official_app_server":
                raise RunnerError("fixture cannot replace an official campaign ledger")
            gate=ArenaBudget(plan,{"campaign_id":"ARENA-01","baseline_snapshot":ledger.get("baseline_snapshot"),
                "last_snapshot":ledger.get("last_snapshot")}).validate_snapshot(snapshot,utc_now())
            if not gate.permitted: raise RunnerError("campaign checkpoint blocked; no reset or rebaseline: "+gate.reason)
            ledger["planning_target_pp"]=target
            ledger["phase_allocations_pp"]=phases
            self._record_global_snapshot(ledger,snapshot,source=source,run_id=run_id,phase=None,task_key=None)
            ledger["rounding_margin_pp"]=ROUNDING_MARGIN_PP
            ledger.setdefault("unattributed_global_usage",[])
            ledger.setdefault("benchmark_attributed_quota_pp",0.0)
            bc.atomic_json(self.ledger_path,ledger)
        state["baseline_snapshot"]=ledger["baseline_snapshot"]
        state["baseline_source"]=ledger["baseline_source"]
        state["last_snapshot"]=ledger["last_snapshot"]
        state["campaign_ledger_path"]=str(self.ledger_path)
        state["budget_target_pp"]=target
        state["phase_allocation_pp"]=phases["calibration"]
        state["rounding_margin_pp"]=ROUNDING_MARGIN_PP
        state["task_reserve_pp"]=TASK_RESERVE_PP
        state["baseline_frozen_at"]=now_iso()
        state["status"]="baseline_frozen"
        state.setdefault("validation_scope","private_calibration_unreviewed")
        state.setdefault("public_validation_status","pending_independent_review")
        state.setdefault("authorization",{})
        state["authorization"].setdefault("run_authorized",False)
        state["authorization"].setdefault("human_review_status","pending")
        self.save_state(run_id,state)
        return state

    def capture_official_baseline(self,run_id:str,code_home:Path,cli:Path|None=None)->dict:
        if self.ledger_path!=(self.lab_root/"arena-01-state.json").resolve():
            raise RunnerError("live baseline must use the existing ARENA-01 state ledger; replacement ledgers are refused")
        cli=Path(cli or bc.resolve_codex()).resolve()
        if self.cli_version_reader(cli)!=STABLE_CLI:raise RunnerError("official baseline must use the pinned Codex CLI")
        snapshot=self._read_snapshot(Path(code_home),cli)
        if not isinstance(snapshot,dict): raise RunnerError("official account/rateLimits/read unavailable; baseline not changed")
        return self.freeze_baseline(run_id,snapshot,source="official_app_server")

    def _read_snapshot(self,home:Path,cli:Path)->dict|None:
        if self.snapshot_reader is bc.direct_quota_snapshot:
            return self.snapshot_reader(home=home,now=utc_now(),cli=cli)
        return self.snapshot_reader(home=home,now=utc_now())

    def _context(self,code_home:Path|None,cli_version:str|None,auth:dict|None,
                 adapter_id:str,*,simulation:bool=False,cli_path:Path|None=None)->AdapterContext:
        adapter=self.registry.get(adapter_id)
        inventory=None
        if adapter_id=="astra-lean":
            if simulation:
                inventory={"plugin_id":"astra-lean@astra-lean-local","version":"0.9.0-alpha.1","source_cache_match":True}
            elif code_home is not None:
                inventory=AstraLeanAdapter().compare_source_cache(self.candidate_root,code_home)
        return AdapterContext(self.lab_root,self.candidate_root,code_home,cli_version,auth,inventory,bc,
                              cli_path,simulation or bool(code_home and (code_home/".astra-arena-owned.json").is_file()))

    def initialize_isolated_home(self,run_id:str)->Path:
        run_id=bc.checked_run_id(run_id);self.load_state(run_id)
        home=(self.campaign_root/"homes"/run_id).resolve()
        home.mkdir(parents=True,exist_ok=True)
        marker=home/".astra-arena-owned.json"
        if marker.exists():raise RunnerError("isolated CODEX_HOME already initialized; preserve it and inspect before reuse")
        bc.atomic_json(marker,{"campaign_id":"ARENA-01","run_id":run_id,"created_at":now_iso(),
                               "purpose":"disposable Arena CLI environment","credentials_copied":False})
        return home

    def dry_run(self,run_id:str,*,cli:Path|None=None,code_home:Path|None=None,
                auth:dict|None=None,simulation:bool=False)->dict:
        state=self.load_state(run_id);reports=[]
        detected_version=(self.cli_version_reader(cli) if cli else None)
        for task in state["tasks"]:
            adapter=self.registry.get(task["adapter_id"])
            context=self._context(code_home,detected_version,auth,task["adapter_id"],simulation=simulation,cli_path=cli)
            compatibility=adapter.check_compatibility(context)
            workspace=Path(task["workspace"])
            current=bc.tree_hashes(workspace)
            hashes_ok=current==task["initial_hashes"]
            prompt_path=Path(task["prompt_path"])
            prompt_hash_ok=prompt_path.is_file() and bc.sha256_file(prompt_path)==task["prompt_sha256"]
            cmd=adapter.command(cli or Path("codex"),task,workspace,prompt_path.read_text(encoding="utf-8"),
                                state["model"],state["reasoning_effort"])
            reports.append({"key":task["key"],"adapter_id":task["adapter_id"],"status":task["status"],
                "compatibility":compatibility,"workspace_hash_ok":hashes_ok,"prompt_hash_ok":prompt_hash_ok,
                "invocation":cmd,"per_invocation_config_only":True})
        return {"dry_run":True,"inference_started":False,"run_id":run_id,
            "cli_version":detected_version,"model":state["model"],"reasoning_effort":state["reasoning_effort"],
            "tasks":reports,"baseline_frozen":state.get("baseline_snapshot") is not None}

    def run(self,run_id:str,*,authorize:bool=False,cli:Path|None=None,code_home:Path|None=None,
            model:str|None=None,reasoning_effort:str="medium",timeout_seconds:int=DEFAULT_TIMEOUT_SECONDS,
            max_age_seconds:int=900)->dict:
        if not authorize:
            return self.dry_run(run_id,cli=cli,code_home=code_home)
        state=self.load_state(run_id)
        auth_record=state.get("authorization",{})
        independent_ok=(auth_record.get("human_review_status")=="complete" and
                        auth_record.get("run_authorized") is True)
        protocol=self.lab_root/"ARENA-01-PRIVATE-CALIBRATION-PROTOCOL.md"
        private_ok=(auth_record.get("private_calibration_authorized") is True and
                    auth_record.get("authorization_scope")=="private_technical_calibration" and
                    auth_record.get("protocol_change_sha256")==bc.sha256_file(protocol) if protocol.is_file() else False)
        if not (independent_ok or private_ok):
            raise RunnerError("independent review or explicit documented private-calibration authorization is required")
        if state.get("baseline_source")!="official_app_server" or not state.get("baseline_snapshot"):
            raise RunnerError("a frozen official App Server baseline is required")
        if self.ledger_path!=(self.lab_root/"arena-01-state.json").resolve():
            raise RunnerError("live execution must use the existing ARENA-01 state ledger")
        if code_home is None or code_home.resolve()==(Path.home()/".codex").resolve():
            raise RunnerError("an isolated CODEX_HOME is required; active global home is refused")
        allowed_home=(self.campaign_root/"homes").resolve()
        if not code_home.resolve().is_relative_to(allowed_home):
            raise RunnerError("CODEX_HOME must be under this campaign's isolated homes directory")
        owner=code_home/".astra-arena-owned.json"
        try:owner_record=read_json(owner)
        except RunnerError as exc:raise RunnerError("initialize this run's isolated CODEX_HOME first") from exc
        if owner_record.get("run_id")!=run_id or owner_record.get("campaign_id")!="ARENA-01":
            raise RunnerError("CODEX_HOME ownership marker does not match this run")
        selected_model=model or state["model"]
        if selected_model not in MODEL_CATALOG.values(): raise RunnerError("unapproved Arena model slug")
        self.require_stable_model_pin(state,selected_model)
        if reasoning_effort!="medium": raise RunnerError("Arena reasoning effort is fixed at medium")
        if type(timeout_seconds) is not int or not 1<=timeout_seconds<=1800: raise RunnerError("timeout out of range")
        cli=Path(cli or bc.resolve_codex()).resolve()
        version=self.cli_version_reader(cli)
        if version!=STABLE_CLI: raise RunnerError("Codex CLI stable pin mismatch")
        auth=self._auth_status(cli,Path(code_home))
        if auth.get("ok") is not True or auth.get("mode")!="ChatGPT": raise RunnerError("ChatGPT login not confirmed in isolated CODEX_HOME")
        return self._execute(run_id,cli,Path(code_home),selected_model,reasoning_effort,timeout_seconds,
                             max_age_seconds,simulation=False)

    def simulate(self,run_id:str,scenario)->dict:
        """Run the exact state machine with the explicitly synthetic fake host; never calls Codex."""
        if not callable(getattr(scenario,"launch",None)) or not callable(getattr(scenario,"next_snapshot",None)):
            raise RunnerError("simulation requires a fake execution provider")
        return self._execute(run_id,Path("codex-simulated"),Path("CODEX_HOME-simulated"),
            DEFAULT_MODEL,REASONING_EFFORT,DEFAULT_TIMEOUT_SECONDS,900,simulation=True,fake=scenario)

    def _execute(self,run_id:str,cli:Path,code_home:Path,model:str,effort:str,timeout:int,max_age:int,
                 *,simulation:bool,fake=None)->dict:
        state=self.load_state(run_id);run_dir=self.run_path(run_id)
        with self.campaign_lock():
            if any(task.get("status")=="running" for task in state["tasks"]):
                for task in state["tasks"]:
                    if task.get("status")=="running":
                        task.update({"status":"interrupted","stop_reason":"previous process ended; no retry","ended_at":now_iso()})
                self.save_state(run_id,state)
            state["simulation"]=simulation
            state["model"]=model;state["reasoning_effort"]=effort
            state["timeout_seconds"]=timeout
            for task in state["tasks"]:
                if task["status"]!="pending": continue
                if simulation:
                    before=fake.next_snapshot()
                else:
                    before=self._read_snapshot(code_home,cli)
                if not isinstance(before,dict):
                    task.update({"status":"quota_unavailable","stop_reason":"pre_snapshot_missing","ended_at":now_iso()})
                    state["stop_reason"]="pre_snapshot_missing";self.save_state(run_id,state);break
                budget_gate=self._budget_gate(state,before,max_age,simulation,compare_last=True)
                if not budget_gate["ok"]:
                    task.update({"status":budget_gate["status"],"stop_reason":budget_gate["reason"],
                                 "quota_guard":budget_gate,"ended_at":now_iso()})
                    state["stop_reason"]=budget_gate["reason"];self.save_state(run_id,state);break
                ledger=self.campaign_ledger()
                if ledger is None:raise RunnerError("persistent campaign ledger missing before task")
                self._record_global_snapshot(ledger,before,
                    source="synthetic_fixture" if simulation else "official_app_server",run_id=run_id,
                    phase=None,task_key=None)
                bc.atomic_json(self.ledger_path,ledger)
                state["last_snapshot"]=before
                if not self._reservation_fits(state,before):
                    task["status"]="pending";task["last_budget_block"]="global_budget_reserve_exceeded"
                    state["stop_reason"]="global_budget_reserve_exceeded";state["last_observed_global_change_pp"]=self._observed_change(state,before)
                    self.save_state(run_id,state);break
                if bc.tree_hashes(Path(task["workspace"]))!=task["initial_hashes"]:
                    task.update({"status":"incomplete","stop_reason":"workspace_hash_changed","ended_at":now_iso()})
                    state["stop_reason"]="workspace_hash_changed";self.save_state(run_id,state);break
                adapter=self.registry.get(task["adapter_id"])
                version=STABLE_CLI if simulation else self.cli_version_reader(cli)
                context=self._context(code_home,version,{"ok":True,"mode":"ChatGPT"} if simulation else None,
                                      task["adapter_id"],simulation=simulation,cli_path=cli)
                compatibility=(fake.compatibility(task["adapter_id"]) if simulation and callable(getattr(fake,"compatibility",None))
                               else adapter.check_compatibility(context))
                if not compatibility.get("ok"):
                    task.update({"status":"adapter_incompatible","compatibility":compatibility,"ended_at":now_iso()})
                    state["stop_reason"]="adapter_incompatible";self.save_state(run_id,state);break
                prompt_path=Path(task["prompt_path"])
                if not prompt_path.is_file() or bc.sha256_file(prompt_path)!=task["prompt_sha256"]:
                    task.update({"status":"incomplete","stop_reason":"prompt_hash_changed","ended_at":now_iso()})
                    state["stop_reason"]="prompt_hash_changed";self.save_state(run_id,state);break
                prompt=prompt_path.read_text(encoding="utf-8")
                command=adapter.command(cli,task,Path(task["workspace"]),prompt,model,effort)
                action={"task":"L01","arm":task["arm"],"engine":"native" if task["adapter_id"]=="codex-native" else "astra_lean",
                        "workspace":task["workspace"],"initial_hashes":task["initial_hashes"]}
                event_path=run_dir/"events"/(task["key"]+".jsonl")
                stderr_path=run_dir/"events"/(task["key"]+".stderr.txt")
                task.update({"status":"running","attempts":task.get("attempts",0)+1,"started_at":now_iso(),
                    "cli_invoked":not simulation,"inference_started":False,"command_settings":{"model":model,
                    "reasoning_effort":effort,"sandbox":"workspace-write","approval":"never",
                    "network_access":False,"plugins_default":False,"plugin_id":adapter.plugin_id,
                    "plugin_enabled":adapter.plugin_id is not None},"event_file":str(event_path),"stderr_file":str(stderr_path),
                    "pre_quota_snapshot":before,"pre_observed_global_change_pp":self._observed_change(state,before)})
                self.save_state(run_id,state)
                try:
                    if simulation:
                        exit_code,timed_out,elapsed=fake.launch(command,Path(task["workspace"]),timeout,event_path,stderr_path)
                    else:
                        exit_code,timed_out,elapsed=self._launch_with_home(command,Path(task["workspace"]),timeout,event_path,stderr_path,code_home)
                except KeyboardInterrupt:
                    try:after=fake.next_snapshot() if simulation else self._read_snapshot(code_home,cli)
                    except Exception:after=None
                    task["quota_after_snapshot"]=after
                    if isinstance(after,dict):
                        post=self._budget_gate(state,after,max_age,simulation,compare_last=False)
                        task["post_quota_guard"]={**post,"source":"synthetic_fixture" if simulation else "official_app_server"}
                        if post["ok"]:
                            ledger=self.campaign_ledger()
                            quota_delta=self._record_global_snapshot(ledger,after,
                                source="synthetic_fixture" if simulation else "official_app_server",run_id=run_id,
                                phase=state.get("phase"),task_key=task["key"],task_status="interrupted")
                            bc.atomic_json(self.ledger_path,ledger)
                            task["quota_guard"]={"ok":True,"campaign_global_weekly_change_pp":self._observed_change(state,after),
                                "interval_global_weekly_change_pp":quota_delta["weekly_delta_pp"],
                                "five_hour_delta_percent":quota_delta["five_hour_delta_percent"],
                                "attribution":"unattributed_global_account_usage","benchmark_attributed":False,
                                "integer_percent_resolution":True,"rounding_margin_pp":ROUNDING_MARGIN_PP}
                            state["last_snapshot"]=after
                        else:state["stop_reason"]=post["reason"]
                    else:
                        task["post_quota_guard"]={"ok":False,"status":"quota_unavailable","reason":"post_interrupt_snapshot_missing"}
                        state["stop_reason"]="post_interrupt_snapshot_missing"
                    task.update({"status":"interrupted","ended_at":now_iso(),"stop_reason":"interrupt_no_retry",
                        "inference_started":self._event_file_shows_turn(event_path),"failure_phase":"execution"})
                    if task["inference_started"] and not simulation:
                        ledger=self.campaign_ledger();ledger["inference_started"]=True;ledger["status"]="in_progress"
                        bc.atomic_json(self.ledger_path,ledger)
                    if state.get("stop_reason") is None:state["stop_reason"]="interrupted"
                    self.save_state(run_id,state);break
                except (OSError,subprocess.SubprocessError) as exc:
                    task.update({"status":"cli_startup_error","ended_at":now_iso(),"failure_phase":"cli_initialization",
                        "stop_reason":"cli_process_start_failed","launcher_error_type":type(exc).__name__,"inference_started":False})
                    state["stop_reason"]="cli_startup_error";self.save_state(run_id,state);break
                if simulation:
                    after=fake.next_snapshot()
                else:
                    after=self._read_snapshot(code_home,cli)
                try:
                    metrics=adapter.collect_metrics(event_path,bc)
                except (OSError,UnicodeError,ValueError,json.JSONDecodeError):
                    metrics={"event_parse":{"malformed_events":None,"turns":0,"thread_ids":[],"usage":{}},
                             "total_tokens":None,"input_tokens":None,"cached_input_tokens":None,
                             "output_tokens":None,"reasoning_output_tokens":None,"tool_audit":{},"lean_tool_calls":{}}
                thread_ids=metrics.get("thread_ids",[])
                exact_rollout=None
                if thread_ids and not simulation:
                    try:
                        session_path,exact_rollout=self.session_resolver(thread_ids[0],code_home)
                        task["session_file"]=str(session_path)
                    except (bc.GuardError,OSError,ValueError,subprocess.SubprocessError) as exc:
                        task["session_resolution_error"]=type(exc).__name__
                rollout_for_classification=None
                if isinstance(after,dict) and (simulation or exact_rollout is not None):
                    rollout_for_classification={"usage":(exact_rollout or {}).get("usage",{}),"quota_snapshot":after}
                parsed=metrics.get("event_parse",{})
                classification=bc.classify_cli_result(exit_code,timed_out,parsed,rollout_for_classification)
                status=classification["status"]
                if status=="invalid":status="incomplete"
                if status in {"session_snapshot_unavailable","quota_snapshot_unavailable"}:status="incomplete"
                if status=="cli_startup_error" and timed_out:status="timeout"
                task.update({**classification,"status":status,"execution_status":status,"exit_code":exit_code,"timed_out":timed_out,
                    "seconds":round(float(elapsed),3),"ended_at":now_iso(),"metrics":metrics,
                    "tool_usage":{**adapter.verify_tool_usage(metrics),"evidence_scope":"synthetic" if simulation else "live"},
                    "inference_started":False if simulation else classification["inference_started"],
                    "quota_after_snapshot":after})
                if task.get("inference_started") and not simulation:
                    ledger=self.campaign_ledger();ledger["inference_started"]=True;ledger["status"]="in_progress"
                    bc.atomic_json(self.ledger_path,ledger)
                if exact_rollout:
                    task["metrics"]["rollout_usage"]=exact_rollout.get("usage")
                    task["metrics"]["unique_response_records"]=exact_rollout.get("unique_response_records")
                quality={"status":"not_run","passed":None,"reason":"inference_not_completed"}
                if status=="completed":
                    try:
                        quality=(fake.evaluate(run_dir,task) if simulation else adapter.evaluate_quality(run_dir,action,self.evaluator))
                    except Exception as exc:
                        quality={"status":"error","passed":False,"error_type":type(exc).__name__}
                task["quality"]=quality
                task["quality_status"]=quality.get("status","unknown")
                task["result_status"]=("completed_quality_passed" if quality.get("passed") is True else
                    "quality_failed" if quality.get("passed") is False and quality.get("status")!="error" else
                    "quality_evaluation_error" if quality.get("status")=="error" else
                    "quality_inconclusive") if status=="completed" else "execution_failed"
                post_gate=self._budget_gate(state,after,max_age,simulation,compare_last=False)
                if not post_gate["ok"]:
                    task["quota_guard"]={**post_gate,"source":"official_app_server" if not simulation else "synthetic_fixture"}
                    task["status"]=post_gate["status"]
                    state["stop_reason"]=post_gate["reason"]
                    self.save_state(run_id,state);break
                ledger=self.campaign_ledger()
                if ledger is None:raise RunnerError("persistent campaign ledger missing during execution")
                quota_delta=self._record_global_snapshot(ledger,after,
                    source="synthetic_fixture" if simulation else "official_app_server",run_id=run_id,
                    phase=state.get("phase"),task_key=task["key"],task_status=task["status"])
                bc.atomic_json(self.ledger_path,ledger)
                task["quota_guard"]={"ok":True,"source":"official_app_server" if not simulation else "synthetic_fixture",
                    "campaign_global_weekly_change_pp":self._observed_change(state,after),
                    "interval_global_weekly_change_pp":quota_delta["weekly_delta_pp"],
                    "five_hour_delta_percent":quota_delta["five_hour_delta_percent"],
                    "attribution":"unattributed_global_account_usage","benchmark_attributed":False,
                    "integer_percent_resolution":True,"rounding_margin_pp":ROUNDING_MARGIN_PP}
                state["last_snapshot"]=after
                state["last_observed_global_change_pp"]=self._observed_change(state,after)
                state["history"].append({"task_key":task["key"],"status":task["status"],"captured_at":now_iso(),
                    "campaign_global_weekly_change_pp":self._observed_change(state,after),
                    "quota_attribution":"unattributed_global_account_usage","benchmark_attributed":False})
                self.save_state(run_id,state)
                if task["status"]!="completed":
                    state["stop_reason"]=task["status"];self.save_state(run_id,state);break
            state["inference_started"]=False if simulation else any(t.get("inference_started") is True for t in state["tasks"])
            state["status"]="completed" if all(t.get("status")=="completed" for t in state["tasks"]) else "incomplete"
            execution_complete=all(t.get("execution_status",t.get("status"))=="completed" for t in state["tasks"])
            quality_failed=any(t.get("quality_status")=="failed" or
                               (t.get("quality") or {}).get("passed") is False for t in state["tasks"])
            quality_complete=bool(state["tasks"]) and all((t.get("quality") or {}).get("passed") is True for t in state["tasks"])
            state["execution_status"]="completed" if execution_complete else "incomplete"
            state["quality_status"]="failed" if quality_failed else "passed" if quality_complete else "pending_or_inconclusive"
            state["overall_result_status"]=("execution_incomplete_quality_failed" if not execution_complete and quality_failed else
                "execution_incomplete" if not execution_complete else "quality_failed" if quality_failed else
                "completed_quality_passed" if quality_complete else "quality_inconclusive")
            self.save_state(run_id,state)
            state["completed_task_keys"]=[t["key"] for t in state["tasks"] if t.get("status")=="completed"]
            return state

    def _budget_gate(self,state:dict,snapshot:dict|None,max_age:int,simulation:bool,*,compare_last:bool)->dict:
        if not isinstance(snapshot,dict): return {"ok":False,"status":"quota_unavailable","reason":"snapshot_missing"}
        campaign=self.campaign_ledger()
        if campaign is None:return {"ok":False,"status":"quota_unavailable","reason":"persistent_campaign_ledger_missing"}
        ledger_state={"campaign_id":"ARENA-01","baseline_snapshot":campaign.get("baseline_snapshot")}
        if compare_last: ledger_state["last_snapshot"]=campaign.get("last_snapshot")
        plan=read_json(self.lab_root/"arena-01-planning.json")
        try: decision=ArenaBudget(plan,ledger_state,max_snapshot_age_seconds=max_age).validate_snapshot(snapshot,utc_now())
        except (ValueError,TypeError): return {"ok":False,"status":"quota_unavailable","reason":"snapshot_schema_invalid"}
        if not decision.permitted:
            reason=decision.reason
            status="blocked_identity" if reason.startswith(("account_identity_changed","limit_id_changed","campaign_baseline_invalid:account_identity","campaign_baseline_invalid:limit_id")) else (
                "blocked_reset" if "reset" in reason or "window" in reason or "decreased" in reason else "quota_unavailable")
            return {"ok":False,"status":status,"reason":reason}
        return {"ok":True,"status":"ready","reason":decision.reason}

    def _observed_change(self,state:dict,snapshot:dict)->int:
        baseline=state.get("baseline_snapshot")
        if not isinstance(baseline,dict): return 0
        start=baseline.get("secondary",{}).get("used_percent")
        current=snapshot.get("secondary",{}).get("used_percent")
        if type(start) is not int or type(current) is not int: return 0
        return current-start

    def _reservation_fits(self,state:dict,snapshot:dict)->bool:
        observed=max(0,self._observed_change(state,snapshot))
        allowance=float(state.get("phase_allocation_pp",PHASES["calibration"]))
        used_this_phase=0
        ledger=self.campaign_ledger() or {}
        for row in ledger.get("runner_observations",[]):
            if row.get("type")=="task" and row.get("phase")==state.get("phase") and type(row.get("interval_global_change_pp")) is int:
                used_this_phase+=max(0,row["interval_global_change_pp"])
        campaign_limit=float(ledger.get("planning_target_pp",20.0))
        for row in ledger.get("unattributed_global_usage",[]):
            if row.get("phase")==state.get("phase") and type(row.get("weekly_delta_pp")) is int:
                used_this_phase+=max(0,row["weekly_delta_pp"])
        return (observed+ROUNDING_MARGIN_PP+TASK_RESERVE_PP<=campaign_limit and
                used_this_phase+ROUNDING_MARGIN_PP+TASK_RESERVE_PP<=allowance)

    def _auth_status(self,cli:Path,home:Path)->dict:
        env=os.environ.copy();env["CODEX_HOME"]=str(home)
        checker=lambda path:bc.auth_status(path,runner=lambda command,**kwargs:subprocess.run(command,env=env,**kwargs))
        return (self.auth_checker(cli) if self.auth_checker else bc._auth_check(cli,checker))

    def _launch_with_home(self,command:list[str],cwd:Path,timeout:int,stdout:Path,stderr:Path,home:Path):
        env=os.environ.copy();env["CODEX_HOME"]=str(home)
        def popen_factory(args,**kwargs): return subprocess.Popen(args,env=env,**kwargs)
        return bc.launch_process(command,cwd,timeout,stdout,stderr,popen_factory=popen_factory)

    @staticmethod
    def _event_file_shows_turn(path:Path)->bool:
        try:
            events=bc.parse_cli_jsonl(path)
            return bool(events.get("turns_started") or events.get("turns") or events.get("failed_turns"))
        except (OSError,UnicodeError,ValueError): return False

    def _write_reports(self,run_dir:Path,state:dict)->None:
        reports=run_dir/"reports";reports.mkdir(parents=True,exist_ok=True)
        bc.atomic_json(reports/"results.json",state)
        rows=[]
        for task in state.get("tasks",[]):
            metrics=task.get("metrics",{});usage=metrics.get("rollout_usage") or metrics.get("cli_json_usage") or {}
            rows.append({"run_id":state.get("run_id"),"task_key":task.get("key"),"adapter_id":task.get("adapter_id"),
                "status":task.get("status"),"execution_status":task.get("execution_status",task.get("status")),
                "quality_status":task.get("quality_status",(task.get("quality") or {}).get("status")),
                "result_status":task.get("result_status"),"model":state.get("model"),"reasoning_effort":state.get("reasoning_effort"),
                "seconds":task.get("seconds"),"input_tokens":usage.get("input_tokens"),
                "cached_input_tokens":usage.get("cached_input_tokens"),"output_tokens":usage.get("output_tokens"),
                "reasoning_output_tokens":usage.get("reasoning_output_tokens"),"total_tokens":usage.get("total_tokens"),
                "tool_usage":task.get("tool_usage",{}).get("status"),"quality_passed":task.get("quality",{}).get("passed"),
                "validation_scope":state.get("validation_scope","private_calibration_unreviewed"),
                "public_validation_status":state.get("public_validation_status","pending_independent_review"),
                "global_observed_change_pp":(task.get("quota_guard") or {}).get("global_observed_change_pp"),
                "quota_attribution":"shared_account_unattributed" if task.get("quota_guard") else None})
        csv_path=reports/"results.csv"
        with csv_path.open("w",encoding="utf-8-sig",newline="") as stream:
            writer=csv.DictWriter(stream,fieldnames=list(rows[0]) if rows else ["run_id","task_key","status"])
            writer.writeheader();writer.writerows(rows)
        lines=["# ARENA-01 calibration run","",f"Run: `{state.get('run_id')}`",f"State: `{state.get('status')}`",
            f"Execution outcome: `{state.get('execution_status','not_recorded')}` · quality outcome: `{state.get('quality_status','not_recorded')}` · combined result: `{state.get('overall_result_status','not_recorded')}`",
            f"Host: Codex CLI `{STABLE_CLI}` · model `{state.get('model')}` · reasoning `{state.get('reasoning_effort')}`",
            "","Quota is a global integer-percent account signal with rounding margin; increases are charged once to the campaign and kept unattributed, not reported as benchmark consumption. Tokens and quality remain separate.",
            f"Validation scope: `{state.get('validation_scope','private_calibration_unreviewed')}` · public validation: `{state.get('public_validation_status','pending_independent_review')}`.",
            "An operator-authorized private calibration is not independent human validation and cannot be described as publicly validated.","",
            "| Task | Adapter | Execution | Quality status | Result | Seconds | Total tokens | Tool status | Quality passed | Observed global p.p. |","|---|---|---|---|---|---:|---:|---|---|---:|"]
        for row in rows:
            lines.append(f"| {row['task_key']} | {row['adapter_id']} | {row['execution_status']} | {row['quality_status']} | {row['result_status']} | {row['seconds']} | {row['total_tokens']} | {row['tool_usage']} | {row['quality_passed']} | {row['global_observed_change_pp']} |")
        (reports/"results.md").write_text("\n".join(lines)+"\n",encoding="utf-8")

