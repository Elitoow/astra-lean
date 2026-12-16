"""Fail-closed ARENA-01 budget gate using the official App Server quota fields.

The backend exposes account ID, limit ID, window role/duration, used percent and
reset epoch, but no stable window ID, denominator, or backend sampling time.
This module never manufactures those fields. Local receipt time is used only for
freshness, and account-level deltas remain explicitly unattributed.
"""
from __future__ import annotations
import json, math, re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

PHASES={"calibration":4.0,"main":12.0,"confirmation":4.0}
MODELS={"Astra","Sol","Terra","Luna"}

def _time(value:str)->datetime:
    parsed=datetime.fromisoformat(value.replace("Z","+00:00"))
    if parsed.tzinfo is None: raise ValueError("timestamp must include timezone")
    return parsed.astimezone(timezone.utc)

def _window(snapshot:dict,key:str,duration:int)->dict|None:
    value=snapshot.get(key)
    if not isinstance(value,dict): return None
    used=value.get("used_percent"); mins=value.get("window_minutes"); reset=value.get("resets_at")
    if type(used) is not int or not 0<=used<=100: return None
    if type(mins) is not int or mins!=duration: return None
    if type(reset) is not int or reset<=0: return None
    return value

def _snapshot_error(snapshot:dict,now:datetime,max_age:int)->str|None:
    if not isinstance(snapshot,dict): return "snapshot_missing_required_fields"
    if snapshot.get("account_type")!="chatgpt": return "chatgpt_account_required"
    fingerprint=snapshot.get("account_id_sha256")
    if not isinstance(fingerprint,str) or re.fullmatch(r"[0-9a-f]{64}",fingerprint) is None:
        return "official_account_id_unavailable"
    if snapshot.get("ordinary_usage_allowed") is not True: return "ordinary_usage_not_confirmed"
    if snapshot.get("spend_control_reached") is True: return "spend_control_reached"
    if snapshot.get("rate_limit_reached_type") is not None: return "rate_limit_reached"
    if snapshot.get("limit_id")!="codex": return "codex_limit_id_required"
    try: captured=_time(snapshot.get("timestamp"))
    except (TypeError,ValueError): return "snapshot_timestamp_invalid"
    age=(now-captured).total_seconds()
    if age<0 or age>max_age: return "snapshot_stale"
    # The App Server has no backend sample timestamp. Reject a claimed value
    # rather than silently treating a local timestamp as backend provenance.
    if snapshot.get("backend_sampled_at") is not None: return "unsupported_backend_sample_time"
    if _window(snapshot,"primary",300) is None: return "five_hour_window_unavailable_or_invalid"
    if _window(snapshot,"secondary",10080) is None: return "weekly_window_unavailable_or_invalid"
    return None

def _identity_error(anchor:dict,current:dict,now:datetime)->str|None:
    if anchor.get("account_id_sha256")!=current.get("account_id_sha256"):
        return "account_identity_changed"
    if anchor.get("limit_id")!=current.get("limit_id"):
        return "limit_id_changed"
    for key,duration in (("primary",300),("secondary",10080)):
        old=_window(anchor,key,duration); new=_window(current,key,duration)
        if old is None or new is None: return f"{key}_window_unavailable_or_invalid"
        if old["window_minutes"]!=new["window_minutes"]: return f"{key}_window_duration_changed"
        confirmed_primary_rollover=False
        if old["resets_at"]!=new["resets_at"]:
            try:
                old_sample=_time(anchor.get("timestamp")).timestamp()
                new_sample=_time(current.get("timestamp")).timestamp()
            except (TypeError,ValueError): return "snapshot_timestamp_invalid"
            crossed=old_sample<old["resets_at"]<=new_sample<new["resets_at"]
            if key=="primary" and crossed:
                # The previous five-hour boundary has passed. Only this short
                # window may roll forward; the weekly campaign anchor stays fixed.
                confirmed_primary_rollover=True
            elif crossed:
                return f"{key}_window_reset_requires_rebaseline"
            else:
                # A future marker moving before the old boundary is ambiguous.
                return f"{key}_reset_marker_changed_ambiguous"
        if new["resets_at"]<=int(now.timestamp()): return f"{key}_reset_marker_expired"
        if new["used_percent"]<old["used_percent"] and not confirmed_primary_rollover:
            return f"{key}_usage_decreased_without_confirmed_reset"
    return None

def _usage_deltas(anchor:dict,current:dict)->dict[str,int|None]:
    """Return coarse positive movement by official window; never mix denominators."""
    return {key:(None if key=="primary" and anchor[key]["resets_at"]!=current[key]["resets_at"] else
                 max(0,current[key]["used_percent"]-anchor[key]["used_percent"]))
            for key in ("primary","secondary")}

@dataclass(frozen=True)
class Decision:
    permitted:bool
    status:str
    reason:str
    planned_reserve_pp:float|None=None
    projected_campaign_pp:float|None=None

class ArenaBudget:
    """20 pp planning gate; charges all observed shared-account deltas."""
    def __init__(self,plan:dict,state:dict,*,max_snapshot_age_seconds:int=900):
        self.plan=plan;self.state=state;self.max_age=max_snapshot_age_seconds
        if plan.get("campaign_id")!="ARENA-01": raise ValueError("separate ARENA-01 ledger required")
        allocations=plan.get("phase_allocations_pp",{})
        if set(allocations)!=set(PHASES) or any(not math.isfinite(float(v)) or float(v)<=0 for v in allocations.values()):
            raise ValueError("phase allocations invalid")
        self.phase_allocations={k:float(v) for k,v in allocations.items()}
        auth=plan.get("expansion_authorization")
        approved=(isinstance(auth,dict) and auth.get("status")=="approved" and auth.get("approved_by") and
            auth.get("approval_reference") and auth.get("approved_at") and auth.get("justification") and
            float(auth.get("authorized_total_pp",20.0))==float(plan.get("authorized_expansion_pp",20.0)))
        declared=float(plan.get("authorized_expansion_pp",20.0))
        target=float(plan.get("target_pp",0))
        if target!=20.0 and not (approved and target==declared and target>20.0):
            raise ValueError("ARENA-01 expanded target requires matching operator authorization")
        self.authorized_target=declared if approved else 20.0
        if declared<=20 and sum(self.phase_allocations.values())!=20: raise ValueError("base phase allocations must sum to 20 p.p.")
        if declared>20 and approved and sum(self.phase_allocations.values())!=declared: raise ValueError("approved expansion requires matching phase allocations")
        if declared>20 and not approved and sum(self.phase_allocations.values())!=20: raise ValueError("unapproved expansion cannot alter phase allocations")
        if {m.get("label") for m in plan.get("models",[])}!=MODELS: raise ValueError("all four named models must be present")
        if state.get("campaign_id") not in (None,"ARENA-01"): raise ValueError("campaign ledger mismatch")
        self.observations=list(state.get("observations",[]))

    def validate_snapshot(self,snapshot:dict,now:datetime|None=None)->Decision:
        now=(now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        err=_snapshot_error(snapshot,now,self.max_age)
        if err: return Decision(False,"blocked",err)
        anchor=self.state.get("baseline_snapshot")
        if anchor:
            err=_snapshot_error(anchor,now,10**12)
            if err: return Decision(False,"blocked","campaign_baseline_invalid:"+err)
            err=_identity_error(anchor,snapshot,now)
            if err: return Decision(False,"blocked",err)
        previous=self.state.get("last_snapshot")
        deltas={"primary":0,"secondary":0}
        if previous:
            err=_snapshot_error(previous,now,10**12)
            if err: return Decision(False,"blocked","last_snapshot_invalid:"+err)
            err=_identity_error(previous,snapshot,now)
            if err: return Decision(False,"blocked",err)
            deltas=_usage_deltas(previous,snapshot)
        # A marker that is already past cannot qualify a current snapshot even
        # when no prior checkpoint exists to compare it with.
        for key in ("primary","secondary"):
            if snapshot[key]["resets_at"]<=int(now.timestamp()):
                return Decision(False,"blocked",f"{key}_reset_marker_expired")
        baseline=self.state.get("baseline_snapshot")
        campaign_delta=(max(0,snapshot["secondary"]["used_percent"]-baseline["secondary"]["used_percent"])
                        if isinstance(baseline,dict) else 0)
        target=self.authorized_target
        if campaign_delta>target:
            return Decision(False,"blocked","campaign_budget_insufficient",projected_campaign_pp=float(campaign_delta))
        movement=bool(deltas["primary"] or deltas["secondary"])
        reason=("official_snapshot_valid_with_unattributed_global_increase" if movement
                else "official_snapshot_valid_local_receipt_fresh")
        return Decision(True,"ready",reason,projected_campaign_pp=float(campaign_delta))

    def recommend(self,model:str,phase:str,snapshot:dict,*,estimated_upper_pp:float|None=None,
                  uncertainty_fraction:float=0.25,now:datetime|None=None)->Decision:
        if model not in MODELS or phase not in PHASES: return Decision(False,"blocked","unknown_model_or_phase")
        valid=self.validate_snapshot(snapshot,now)
        if not valid.permitted: return valid
        if self.plan.get("run_authorized") is not True: return Decision(False,"blocked","benchmark_inference_not_authorized")
        config=next((x for x in self.plan.get("models",[]) if x.get("label")==model),{})
        if not config.get("stable_version_pin"): return Decision(False,"blocked","stable_model_version_not_pinned")
        if self.state.get("baseline_snapshot") is None: return Decision(False,"blocked","campaign_baseline_not_frozen")
        rows=[x for x in self.observations if x.get("model")==model and x.get("phase")==phase and
              x.get("benchmark_attributed") is True and x.get("quota_delta_pp") is not None and
              x.get("snapshot_pair_valid") is True]
        if estimated_upper_pp is None:
            if not rows: return Decision(False,"blocked","no_model_specific_quota_observation_or_reservation")
            estimated_upper_pp=max(float(x["quota_delta_pp"]) for x in rows)*(1.0+max(0.0,uncertainty_fraction))
        if not math.isfinite(estimated_upper_pp) or estimated_upper_pp<=0: return Decision(False,"blocked","invalid_preventive_reservation")
        baseline=self.state.get("baseline_snapshot")
        if not isinstance(baseline,dict): return Decision(False,"blocked","campaign_baseline_not_frozen")
        total=max(0.0,float(snapshot["secondary"]["used_percent"]-baseline["secondary"]["used_percent"]))
        phase_used=sum(float(x.get("weekly_delta_pp",0)) for x in self.state.get("unattributed_global_usage",[])
                       if x.get("phase")==phase)
        phase_used+=sum(float(x["quota_delta_pp"]) for x in self.observations
                        if x.get("phase")==phase and x.get("benchmark_attributed") is True and x.get("snapshot_pair_valid") is True)
        remaining=self.phase_allocations[phase]-phase_used
        if estimated_upper_pp>remaining: return Decision(False,"blocked","phase_reserve_exceeded",estimated_upper_pp,total+estimated_upper_pp)
        projected=total+estimated_upper_pp; extra=self.plan.get("expansion_authorization")
        approved=(isinstance(extra,dict) and extra.get("status")=="approved" and extra.get("approved_by") and
            extra.get("approval_reference") and extra.get("approved_at") and extra.get("justification") and
            float(extra.get("authorized_total_pp",20.0))==float(self.plan.get("authorized_expansion_pp",20.0)))
        if float(self.plan.get("authorized_expansion_pp",20.0))>20.0 and not approved:
            return Decision(False,"approval_required","expansion_requires_separate_authorization",estimated_upper_pp,projected)
        if projected>float(self.plan.get("authorized_expansion_pp",20.0)):
            return Decision(False,"approval_required","additional_budget_requires_separate_authorization",estimated_upper_pp,projected)
        if projected>20.0 and self.plan.get("authorized_expansion_pp",20.0)<=20.0:
            return Decision(False,"approval_required","20pp_is_planning_reference_expansion_not_automatically_granted",estimated_upper_pp,projected)
        return Decision(True,"ready","model_specific_reservation_within_plan",estimated_upper_pp,projected)

    @staticmethod
    def record_observation(state:dict,*,model:str,phase:str,snapshot_before:dict,snapshot_after:dict,
                           tokens:dict,quality:dict,elapsed_seconds:float)->dict:
        if model not in MODELS or phase not in PHASES: raise ValueError("unknown model or phase")
        now_after=_time(snapshot_after.get("timestamp"))
        for snap in (snapshot_before,snapshot_after):
            err=_snapshot_error(snap,now_after,10**12)
            if err: raise ValueError("official quota snapshot invalid: "+err)
        if _time(snapshot_after["timestamp"])<=_time(snapshot_before["timestamp"]): raise ValueError("quota snapshots must bracket the run in time")
        reset_error=_identity_error(snapshot_before,snapshot_after,now_after)
        if reset_error: raise ValueError("quota snapshot pair not attributable: "+reset_error)
        before=snapshot_before["secondary"]["used_percent"];after=snapshot_after["secondary"]["used_percent"]
        delta=float(after-before)
        if delta<0: raise ValueError("weekly quota movement cannot be negative without an official reset")
        if not isinstance(tokens,dict): raise TypeError("token metrics must remain separate")
        if not math.isfinite(float(elapsed_seconds)) or elapsed_seconds<=0: raise ValueError("invalid elapsed time")
        previous=state.get("last_snapshot")
        if previous is None:
            raise ValueError("official Arena baseline/last snapshot must be frozen before recording a task")
        prior_error=_snapshot_error(previous,now_after,10**12)
        if prior_error: raise ValueError("last quota snapshot invalid: "+prior_error)
        prior_identity=_identity_error(previous,snapshot_before,_time(snapshot_before["timestamp"]))
        if prior_identity: raise ValueError("pre-run snapshot does not match previous checkpoint: "+prior_identity)
        pre_delta=_usage_deltas(previous,snapshot_before)
        pair={"account_id_sha256":snapshot_before["account_id_sha256"],"limit_id":"codex",
              "window_role":"secondary","window_minutes":10080,"resets_at":snapshot_before["secondary"]["resets_at"],
              "started_at":snapshot_before["timestamp"],"finished_at":snapshot_after["timestamp"],
              "usage_attribution":"unattributed_global_account_usage","benchmark_attributed":False,
              "concurrent_usage_separable":False,
              "resolution_note":"backend usedPercent is an integer; small deltas may be unobserved"}
        row={"model":model,"phase":phase,"quota_snapshot_pair":pair,
             "tokens":tokens,"quality":quality,"elapsed_seconds":float(elapsed_seconds),"snapshot_pair_valid":True}
        short_delta=_usage_deltas(snapshot_before,snapshot_after)["primary"]
        global_row={"phase":phase,"weekly_delta_pp":delta,"five_hour_delta_pp":short_delta,
                    "five_hour_window_renewed":short_delta is None,
                    "attribution":"unattributed_global_account_usage","benchmark_attributed":False,
                    "campaign_budget_charge_pp":delta,"quota_snapshot_pair":pair}
        result=dict(state);result["campaign_id"]="ARENA-01";result["results"]=[*state.get("results",[]),row]
        movement_rows=list(state.get("unattributed_global_usage",[]))
        if pre_delta["primary"] or pre_delta["secondary"] or pre_delta["primary"] is None:
            movement_rows.append({"phase":None,"weekly_delta_pp":pre_delta["secondary"],
                "five_hour_window_renewed":pre_delta["primary"] is None,
                "five_hour_delta_pp":pre_delta["primary"],"attribution":"unattributed_global_account_usage",
                "benchmark_attributed":False,"campaign_budget_charge_pp":pre_delta["secondary"],
                "interval":"previous_checkpoint_to_pre_run_snapshot"})
        movement_rows.append(global_row)
        result["unattributed_global_usage"]=movement_rows
        result["last_snapshot"]=snapshot_after
        return result

def load_plan(path:Path)->dict: return json.loads(Path(path).read_text(encoding="utf-8"))
def load_state(path:Path)->dict: return json.loads(Path(path).read_text(encoding="utf-8"))
