from __future__ import annotations
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from pathlib import Path
from datetime import datetime, timezone, timedelta

LAB = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(LAB))
from arena_runner.adapters import (AstraLeanAdapter, CodexNativeAdapter, AdapterRegistry,
    STAGING_MARKETPLACE_ID,STAGING_PLUGIN_ID,AdapterContext)
from arena_runner.runner import ArenaRunner, RunnerError
from arena_runner.simulation import SimulatedCodex
from arena_budget import ArenaBudget, PHASES
from controller import benchmark_controller as bc


def timestamp(seconds=0):
    return (datetime.now(timezone.utc)+timedelta(seconds=seconds)).isoformat().replace("+00:00","Z")


def snapshot(used=53, *, account="a"*64, at=None, week_reset=None):
    now=datetime.now(timezone.utc)
    primary_reset=int((now+timedelta(hours=4)).timestamp())//3600*3600
    secondary_reset=int((now+timedelta(days=5)).timestamp())//3600*3600
    return {"timestamp":at or timestamp(),"backend_sampled_at":None,"account_type":"chatgpt",
      "account_id_sha256":account,"ordinary_usage_allowed":True,"limit_id":"codex",
      "spend_control_reached":False,"rate_limit_reached_type":None,
      "primary":{"window_minutes":300,"used_percent":5,"resets_at":primary_reset},
      "secondary":{"window_minutes":10080,"used_percent":used,"resets_at":week_reset or secondary_reset}}


def fake_codex_bundle(root:Path,*,include_host:bool=True)->Path:
    (root/"bin").mkdir(parents=True,exist_ok=True);(root/"codex-resources").mkdir(parents=True,exist_ok=True)
    cli=root/"bin"/"codex.exe";cli.write_bytes(b"fixture executable")
    (root/"bin"/"codex-exec-server.exe").write_bytes(b"fixture exec server")
    if include_host:(root/"bin"/"codex-code-mode-host.exe").write_bytes(b"fixture code-mode host")
    (root/"codex-resources"/"codex-command-runner.exe").write_bytes(b"fixture runner")
    (root/"codex-resources"/"codex-windows-sandbox-setup.exe").write_bytes(b"fixture sandbox")
    (root/"codex-package.json").write_text(json.dumps({"version":"0.177.4","entrypoint":"bin/codex.exe",
        "execServer":"bin/codex-exec-server.exe","resourcesDir":"codex-resources"}),encoding="utf-8")
    return cli


class RunnerContractTests(unittest.TestCase):
    def test_runner_selects_frozen_distributable_alpha_payload(self):
        runner=ArenaRunner(LAB)
        self.assertEqual(runner.candidate_root,(LAB.parent.parent/"dist"/"Astra-Lean-v0.9.0-alpha.1-clean").resolve())

    def test_codex_cli_version_banner_is_normalized_to_semver(self):
        runner=lambda *a,**k:SimpleNamespace(returncode=0,stdout="codex-cli 0.177.4\n")
        self.assertEqual(bc.cli_version(Path("codex"),runner=runner),"0.177.4")

    def test_registry_keeps_ten_participants_and_two_operational_adapters(self):
        registry=AdapterRegistry([CodexNativeAdapter(),AstraLeanAdapter()])
        self.assertEqual(set(registry.operational_ids),{"codex-native","astra-lean"})
        self.assertEqual(len(registry.participant_catalog),10)
        self.assertEqual(len(registry.unavailable_ids),8)

    def test_prepare_creates_independent_hash_matched_workspaces_in_requested_order(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);runner=ArenaRunner(LAB,campaign_root=root/"campaign")
            run=runner.prepare("case-ab",order="AB")
            state=json.loads((run/"state.json").read_text(encoding="utf-8"))
            self.assertEqual([x["adapter_id"] for x in state["tasks"]],["codex-native","astra-lean"])
            self.assertEqual(state["tasks"][0]["initial_hashes"],state["tasks"][1]["initial_hashes"])
            self.assertNotEqual(state["tasks"][0]["workspace"],state["tasks"][1]["workspace"])

    def test_command_configuration_is_per_invocation_and_keeps_sandbox_medium(self):
        native=CodexNativeAdapter().configure("gpt-6.3-astra","medium")
        lean=AstraLeanAdapter().configure("gpt-6.3-astra","medium")
        self.assertIn('approval_policy="never"',native)
        self.assertIn("sandbox_workspace_write.network_access=false",native)
        self.assertIn('model_reasoning_effort="medium"',native)
        self.assertIn('plugins."astra-lean@astra-lean-arena".enabled=false',native)
        self.assertIn('plugins."astra-lean@astra-lean-arena".enabled=true',lean)
        self.assertIn("plugins._default.enabled=false",lean)

    def test_marketplace_collision_is_avoided_with_unique_explicit_arena_selector(self):
        self.assertEqual(STAGING_MARKETPLACE_ID,"astra-lean-arena")
        self.assertEqual(STAGING_PLUGIN_ID,"astra-lean@astra-lean-arena")
        with tempfile.TemporaryDirectory() as td:
            home=Path(td)/"campaign"/"homes"/"marketplace-test";home.mkdir(parents=True)
            (home/".astra-arena-owned.json").write_text('{"campaign_id":"ARENA-01","run_id":"marketplace-test","purpose":"disposable Arena CLI environment"}',encoding="utf-8");seen=[]
            def fake_cli(command,**kwargs):
                seen.append(command)
                source=home/"arena-sources"/"astra-lean-0.9.0-alpha.1"/"plugins"/"astra-lean"
                cache=home/"plugins"/"cache"/"astra-lean-arena"/"astra-lean"/"0.9.0-alpha.1"
                if command[1:3]==["plugin","add"]:shutil.copytree(source,cache)
                stdout=(json.dumps({"installed":[{"pluginId":"astra-lean@astra-lean-arena","version":"0.9.0-alpha.1","enabled":True,"source":{"path":str(source)}}]})
                        if command[1:3]==["plugin","list"] else "")
                return SimpleNamespace(returncode=0,stdout=stdout)
            adapter=AstraLeanAdapter()
            result=adapter.install_into_isolated_home(Path("codex"),LAB.parent.parent/"dist"/"Astra-Lean-v0.9.0-alpha.1-clean",
                home,runner_owned_home=True,command_runner=fake_cli)
            staged=json.loads((home/"arena-sources"/"astra-lean-0.9.0-alpha.1"/".agents/plugins/marketplace.json").read_text())
            original=json.loads((LAB.parent.parent/"dist/Astra-Lean-v0.9.0-alpha.1-clean/.agents/plugins/marketplace.json").read_text())
            self.assertEqual(staged["name"],"astra-lean-arena")
            self.assertEqual(original["name"],"astra-lean-local")
            self.assertEqual(seen[1][-1],"astra-lean@astra-lean-arena")
            self.assertTrue(result["installed"])

    def test_alpha_adapter_refuses_non_pinned_codex_cli(self):
        with tempfile.TemporaryDirectory() as td:
            home=Path(td);(home/".astra-arena-owned.json").write_text('{"campaign_id":"ARENA-01"}')
            context=AdapterContext(LAB,LAB.parent.parent/"dist/Astra-Lean-v0.9.0-alpha.1-clean",home,
                "0.178.0-alpha.5",None,None,cli_path=Path("codex"),runner_owned_home=True)
            result=AstraLeanAdapter().prepare_environment(context)
            self.assertEqual(result["status"],"blocked")
            self.assertEqual(result["reason"],"codex_stable_version_mismatch")

    def test_codex_native_dry_run_blocks_missing_code_mode_host_and_accepts_complete_runtime(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);cli=fake_codex_bundle(root,include_host=False)
            context=AdapterContext(LAB,LAB,root,"0.177.4",None,None,cli_path=cli)
            self.assertEqual(CodexNativeAdapter().check_compatibility(context)["reason"],"codex_code_mode_host_missing")
            (cli.parent/"codex-code-mode-host.exe").write_bytes(b"fixture code-mode host")
            self.assertTrue(CodexNativeAdapter().check_compatibility(context)["ok"])

    def test_alpha_cache_identity_ignores_only_generated_bytecode_and_keeps_identity_checks(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);candidate=root/"candidate";source=candidate/"plugins"/"astra-lean"
            shutil.copytree(LAB.parent.parent/"dist"/"Astra-Lean-v0.9.0-alpha.1-clean"/"plugins"/"astra-lean",source)
            home=root/"home";cache=home/"plugins"/"cache"/STAGING_MARKETPLACE_ID/"astra-lean"/"0.9.0-alpha.1"
            cache.parent.mkdir(parents=True,exist_ok=True);shutil.copytree(source,cache)
            runtime_cache=cache/"studio"/"__pycache__";runtime_cache.mkdir(parents=True,exist_ok=True)
            (runtime_cache/"generated.cpython-312.pyc").write_bytes(b"runtime generated bytecode")
            adapter=AstraLeanAdapter();inventory=adapter.compare_source_cache(candidate,home)
            self.assertTrue(inventory["source_cache_match"])
            self.assertEqual(inventory["ignored_runtime_bytecode_files"],1)
            context=AdapterContext(LAB,candidate,home,"0.177.4",None,inventory,cli_path=Path("codex"),runner_owned_home=True)
            context.cli_path=fake_codex_bundle(root/"codex-runtime")
            self.assertTrue(adapter.check_compatibility(context)["ok"])
            bad_identity=dict(inventory,plugin_id="astra-lean@wrong-marketplace")
            context.plugin_inventory=bad_identity
            self.assertEqual(adapter.check_compatibility(context)["reason"],"isolated_alpha_plugin_identity_mismatch")
            (cache/"README.md").write_text("tampered distributed source",encoding="utf-8")
            changed=adapter.compare_source_cache(candidate,home);context.plugin_inventory=changed
            self.assertFalse(changed["source_cache_match"])
            self.assertEqual(adapter.check_compatibility(context)["reason"],"alpha_source_cache_mismatch")

    def test_runner_is_dry_by_default_and_requires_authorization_and_baseline(self):
        with tempfile.TemporaryDirectory() as td:
            runner=ArenaRunner(LAB,campaign_root=Path(td)/"campaign",launcher=lambda *a: self.fail("launcher called"))
            run=runner.prepare("dry")
            result=runner.run("dry")
            self.assertFalse(result["inference_started"])
            with self.assertRaisesRegex(RunnerError,"authorization"):
                runner.run("dry",authorize=True)

    def test_review_and_inference_authorization_are_separate_and_bound_to_preparation(self):
        with tempfile.TemporaryDirectory() as td:
            runner=ArenaRunner(LAB,campaign_root=Path(td)/"campaign");runner.prepare("review")
            with self.assertRaisesRegex(RunnerError,"independent human review"):
                runner.authorize_inference("review",explicit=True)
            record={"run_id":"review","prepared_manifest_sha256":runner.prepared_manifest_sha256("review"),
                "review_status":"complete","reviewer_type":"independent_human","reviewer_id":"reviewer-test",
                "decision":"accepted","review_scope_confirmed":True,"evaluator_integrity_confirmed":True}
            runner.record_independent_review("review",record)
            state=runner.authorize_inference("review",explicit=True)
            self.assertTrue(state["authorization"]["run_authorized"])
            self.assertFalse(state["inference_started"])

    def test_private_calibration_authorization_is_explicit_and_never_marks_public_validation(self):
        with tempfile.TemporaryDirectory() as td:
            runner=ArenaRunner(LAB,campaign_root=Path(td)/"campaign");runner.prepare("private-auth")
            with self.assertRaisesRegex(RunnerError,"explicit private-calibration"):
                runner.authorize_private_calibration("private-auth",explicit=False)
            state=runner.authorize_private_calibration("private-auth",explicit=True)
            auth=state["authorization"]
            self.assertTrue(auth["run_authorized"]);self.assertTrue(auth["private_calibration_authorized"])
            self.assertEqual(auth["human_review_status"],"pending")
            self.assertEqual(state["public_validation_status"],"pending_independent_review")
            self.assertEqual(auth["protocol_change_sha256"],bc.sha256_file(LAB/"ARENA-01-PRIVATE-CALIBRATION-PROTOCOL.md"))

    def test_budget_charges_global_weekly_increase_once_and_keeps_window_resets_fail_closed(self):
        plan=json.loads((LAB/"arena-01-planning.json").read_text(encoding="utf-8"));plan["run_authorized"]=True
        self.assertEqual(plan["phase_allocations_pp"],{"calibration":8.0,"main":17.0,"confirmation":5.0})
        self.assertEqual(plan["target_pp"],30.0)
        baseline=snapshot(10);current=snapshot(11)
        ledger={"campaign_id":"ARENA-01","baseline_snapshot":baseline,"last_snapshot":baseline,
            "unattributed_global_usage":[{"weekly_delta_pp":1,"phase":None,"benchmark_attributed":False}],
            "observations":[]}
        budget=ArenaBudget(plan,ledger)
        decision=budget.validate_snapshot(current)
        self.assertTrue(decision.permitted)
        self.assertEqual(decision.projected_campaign_pp,1)
        estimate=budget.recommend("Astra","calibration",current,estimated_upper_pp=1.5,now=datetime.now(timezone.utc))
        self.assertTrue(estimate.permitted)
        self.assertEqual(estimate.projected_campaign_pp,2.5)
        changed_account=snapshot(11,account="b"*64)
        self.assertEqual(budget.validate_snapshot(changed_account).reason,"account_identity_changed")
        reset=snapshot(11,week_reset=baseline["secondary"]["resets_at"]+3600)
        self.assertIn("reset_marker_changed",budget.validate_snapshot(reset).reason)

    def test_short_window_renewal_keeps_campaign_baseline_and_charges_weekly_movement(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); ledger_path=root/"ledger.json"
            runner=ArenaRunner(LAB,campaign_root=root/"campaign",campaign_ledger_path=ledger_path)
            runner.prepare("renewal")
            now=datetime.now(timezone.utc)
            baseline=snapshot(10,at=timestamp(-3600)); previous=snapshot(11,at=timestamp(-1800)); current=snapshot(14)
            for item in (baseline,previous):
                item["primary"]={"window_minutes":300,"used_percent":73,"resets_at":int((now-timedelta(minutes=5)).timestamp())}
            current["primary"]={"window_minutes":300,"used_percent":10,"resets_at":int((now+timedelta(hours=4)).timestamp())}
            ledger={"schema_version":1,"campaign_id":"ARENA-01","baseline_snapshot":baseline,"baseline_source":"official_app_server",
                "last_snapshot":previous,"planning_target_pp":20,"campaign_global_spent_pp":1,
                "unattributed_global_usage":[{"weekly_delta_pp":1}],"benchmark_attributed_quota_pp":0}
            ledger_path.write_text(json.dumps(ledger),encoding="utf-8")
            state=runner.freeze_baseline("renewal",current)
            saved=json.loads(ledger_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["baseline_snapshot"],baseline)
            self.assertEqual(state["baseline_snapshot"],baseline)
            self.assertEqual(saved["last_snapshot"],current)
            self.assertEqual(saved["campaign_global_spent_pp"],4)
            self.assertEqual(saved["planning_target_pp"],30)
            self.assertEqual(saved["benchmark_attributed_quota_pp"],0)
            self.assertEqual(saved["unattributed_global_usage"][-1]["weekly_delta_pp"],3)
            self.assertTrue(saved["unattributed_global_usage"][-1]["five_hour_window_renewed"])
            self.assertIsNone(saved["unattributed_global_usage"][-1]["five_hour_delta_percent"])

    def test_authorized_expansion_preserves_baseline_and_enforces_reserves(self):
        plan=json.loads((LAB/"arena-01-planning.json").read_text(encoding="utf-8"))
        baseline=snapshot(10); ledger={"campaign_id":"ARENA-01","baseline_snapshot":baseline,"last_snapshot":baseline}
        budget=ArenaBudget(plan,ledger)
        self.assertEqual(budget.authorized_target,30)
        self.assertTrue(budget.validate_snapshot(snapshot(31)).permitted)
        self.assertEqual(budget.validate_snapshot(snapshot(41)).reason,"campaign_budget_insufficient")
        unapproved=dict(plan,expansion_authorization=None)
        with self.assertRaisesRegex(ValueError,"authorization"): ArenaBudget(unapproved,ledger)
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); path=root/"ledger.json"
            path.write_text(json.dumps({**ledger,"schema_version":1,"planning_target_pp":30,
                "runner_observations":[],"unattributed_global_usage":[]}),encoding="utf-8")
            runner=ArenaRunner(LAB,campaign_root=root/"campaign",campaign_ledger_path=path)
            state={"baseline_snapshot":baseline,"phase":"calibration","phase_allocation_pp":8}
            self.assertTrue(runner._reservation_fits(state,snapshot(31)))
            self.assertFalse(runner._reservation_fits(state,snapshot(40)))
            saved=json.loads(path.read_text(encoding="utf-8"))
            saved["unattributed_global_usage"]=[{"phase":"calibration","weekly_delta_pp":7}]
            path.write_text(json.dumps(saved),encoding="utf-8")
            self.assertFalse(runner._reservation_fits(state,snapshot(17)))

    def test_record_observation_separates_unattributed_global_quota_from_task_metrics(self):
        prior=snapshot(10);before=snapshot(11,at=timestamp(30));after=snapshot(12,at=timestamp(60))
        state={"campaign_id":"ARENA-01","baseline_snapshot":prior,"last_snapshot":prior,
            "unattributed_global_usage":[],"results":[]}
        updated=ArenaBudget.record_observation(state,model="Astra",phase="calibration",
            snapshot_before=before,snapshot_after=after,tokens={"total":100},quality={"passed":True},elapsed_seconds=4)
        self.assertEqual(updated["results"][0]["tokens"],{"total":100})
        self.assertNotIn("quota_delta_pp",updated["results"][0])
        self.assertEqual([x["weekly_delta_pp"] for x in updated["unattributed_global_usage"]],[1,1])
        self.assertTrue(all(x["benchmark_attributed"] is False for x in updated["unattributed_global_usage"]))

    def test_record_observation_keeps_task_result_when_integer_quota_does_not_move(self):
        prior=snapshot(10);before=snapshot(11,at=timestamp(30));after=snapshot(11,at=timestamp(60))
        state={"campaign_id":"ARENA-01","baseline_snapshot":prior,"last_snapshot":prior,
            "unattributed_global_usage":[],"results":[]}
        updated=ArenaBudget.record_observation(state,model="Astra",phase="calibration",
            snapshot_before=before,snapshot_after=after,tokens={"total":120},quality={"passed":True},elapsed_seconds=5)
        self.assertEqual(updated["results"][0]["tokens"],{"total":120})
        self.assertEqual(updated["unattributed_global_usage"][0]["weekly_delta_pp"],1)
        self.assertEqual(updated["unattributed_global_usage"][1]["weekly_delta_pp"],0)
        self.assertFalse(updated["unattributed_global_usage"][1]["benchmark_attributed"])

    def test_review_bundle_omits_adapter_mapping_and_is_bound_to_prompt_hashes(self):
        with tempfile.TemporaryDirectory() as td:
            runner=ArenaRunner(LAB,campaign_root=Path(td)/"campaign");run=runner.prepare("bundle",order="BA")
            exported=runner.export_review_bundle("bundle");bundle=json.loads(Path(exported["path"]).read_text(encoding="utf-8"))
            self.assertEqual(bundle["prepared_manifest_sha256"],runner.prepared_manifest_sha256("bundle"))
            self.assertEqual([x["condition"] for x in bundle["presentations"]],["condition-1","condition-2"])
            self.assertNotIn("adapter_id",json.dumps(bundle));self.assertNotIn("codex-native",json.dumps(bundle));self.assertNotIn("astra-lean-arena",json.dumps(bundle))
            self.assertEqual(bundle["evaluator"]["expected_checks"],6)

    def test_campaign_ledger_baseline_is_fixed_across_runs_and_usage_is_not_rebased(self):
        with tempfile.TemporaryDirectory() as td:
            campaign=Path(td)/"campaign";runner=ArenaRunner(LAB,campaign_root=campaign)
            runner.prepare("first");first=runner.freeze_baseline("first",snapshot(),source="fixture")
            frozen=first["baseline_snapshot"];self.assertEqual(frozen["secondary"]["used_percent"],53)
            runner.prepare("second")
            attached=runner.freeze_baseline("second",snapshot(),source="fixture")
            self.assertEqual(attached["baseline_snapshot"],frozen)
            refreshed=runner.freeze_baseline("second",snapshot(54),source="fixture")
            self.assertEqual(refreshed["baseline_snapshot"],frozen)
            runner.prepare("third");third=runner.freeze_baseline("third",snapshot(54),source="fixture")
            self.assertEqual(third["baseline_snapshot"],frozen)
            ledger=json.loads((campaign/"campaign-ledger.json").read_text(encoding="utf-8"))
            self.assertEqual(ledger["baseline_snapshot"],frozen)
            self.assertEqual(ledger["campaign_global_spent_pp"],1)
            self.assertEqual(ledger["unattributed_global_usage"][-1]["weekly_delta_pp"],1)
            self.assertFalse(ledger["unattributed_global_usage"][-1]["benchmark_attributed"])
            self.assertFalse(ledger["rebaselining_allowed"])

    def test_existing_planning_ledger_is_extended_in_place_without_replacing_its_schema(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);ledger_path=root/"arena-01-state.json"
            original={"schema_version":1,"campaign_id":"ARENA-01","status":"not_started",
                "baseline_snapshot":None,"observations":[],"inference_started":False,"operator_note":"preserve"}
            ledger_path.write_text(json.dumps(original),encoding="utf-8")
            runner=ArenaRunner(LAB,campaign_root=root/"runtime",campaign_ledger_path=ledger_path)
            runner.prepare("legacy");runner.freeze_baseline("legacy",snapshot(),source="fixture")
            updated=json.loads(ledger_path.read_text(encoding="utf-8"))
            self.assertEqual(updated["operator_note"],"preserve");self.assertEqual(updated["observations"],[])
            self.assertIn("runner_observations",updated);self.assertEqual(updated["baseline_source"],"fixture")
            self.assertFalse(updated["inference_started"])

    def test_live_baseline_refuses_to_create_a_replacement_arena_ledger(self):
        with tempfile.TemporaryDirectory() as td:
            runner=ArenaRunner(LAB,campaign_root=Path(td)/"runtime")
            runner.prepare("no-rebase")
            with self.assertRaisesRegex(RunnerError,"existing ARENA-01 state ledger"):
                runner.capture_official_baseline("no-rebase",Path(td)/"homes/no-rebase",Path("codex-0.177.4"))

    def test_live_model_requires_an_explicit_matching_campaign_pin(self):
        with tempfile.TemporaryDirectory() as td:
            runner=ArenaRunner(LAB,campaign_root=Path(td)/"runtime");runner.prepare("model-pin")
            state=runner.load_state("model-pin")
            with self.assertRaisesRegex(RunnerError,"stable model version pin"):
                runner.require_stable_model_pin(state,"gpt-6.2-astra")
            self.assertTrue(runner.require_stable_model_pin(state,"gpt-6.3-astra")["matched"])

    def test_simulator_captures_quota_after_interrupt_and_blocks_external_or_missing_data(self):
        for scenario,expected,launches in (("interrupt","interrupted",1),("external-use","completed",2),
                                           ("quota-missing","quota_unavailable",0)):
            with self.subTest(scenario=scenario),tempfile.TemporaryDirectory() as td:
                campaign=Path(td)/"campaign";runner=ArenaRunner(LAB,campaign_root=campaign)
                runner.prepare(scenario);runner.freeze_baseline(scenario,snapshot(),source="fixture")
                fake=SimulatedCodex(scenario);result=runner.simulate(scenario,fake)
                if scenario=="external-use":
                    self.assertEqual([x["status"] for x in result["tasks"]],["completed","completed"])
                    ledger=json.loads((campaign/"campaign-ledger.json").read_text(encoding="utf-8"))
                    self.assertTrue(any(row["type"]=="unattributed_global_usage" and row["benchmark_attributed"] is False
                                        for row in ledger["unattributed_global_usage"]))
                else:self.assertEqual(result["tasks"][0]["status"],expected)
                self.assertEqual(fake.launch_count,launches)
                if scenario=="interrupt":
                    self.assertEqual(result["tasks"][0]["status"],"interrupted")

    def test_normal_simulated_cli_process_emits_codex_jsonl_and_metrics(self):
        with tempfile.TemporaryDirectory() as td:
            runner=ArenaRunner(LAB,campaign_root=Path(td)/"campaign");runner.prepare("process")
            runner.freeze_baseline("process",snapshot(),source="fixture")
            fake=SimulatedCodex("normal");result=runner.simulate("process",fake)
            self.assertEqual([x["status"] for x in result["tasks"]],["completed","completed"])
            self.assertEqual(result["tasks"][0]["metrics"]["total_tokens"],130)
            self.assertEqual(result["tasks"][1]["tool_usage"]["status"],"used")
            events=Path(result["tasks"][0]["event_file"]).read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(events),5);self.assertFalse(result["inference_started"])

    def test_offline_normal_run_collects_metrics_quality_and_tool_use_without_inference(self):
        with tempfile.TemporaryDirectory() as td:
            fake=FakeExecution([snapshot(),snapshot(53,at=timestamp(60)),snapshot(53,at=timestamp(120))])
            runner=ArenaRunner(LAB,campaign_root=Path(td)/"campaign",launcher=fake.launch,
                evaluator=fake.evaluate,auth_checker=lambda *a:{"ok":True,"mode":"ChatGPT"},
                cli_version=lambda *a:"0.177.4")
            runner.prepare("normal")
            runner.freeze_baseline("normal",snapshot(),source="fixture")
            result=runner.simulate("normal",fake)
            self.assertTrue(result["simulation"])
            self.assertFalse(result["inference_started"])
            self.assertEqual([x["status"] for x in result["tasks"]],["completed","completed"])
            self.assertEqual(result["tasks"][0]["metrics"]["total_tokens"],130)
            self.assertEqual(result["tasks"][1]["quality"]["passed"],True)
            self.assertEqual(result["tasks"][1]["tool_usage"]["status"],"used")

    def test_completed_execution_with_failed_quality_is_reported_as_quality_failure(self):
        with tempfile.TemporaryDirectory() as td:
            fake=FakeExecution([snapshot(),snapshot(53,at=timestamp(60)),snapshot(53,at=timestamp(120))],"quality-fail")
            runner=ArenaRunner(LAB,campaign_root=Path(td)/"campaign",launcher=fake.launch,
                evaluator=fake.evaluate,auth_checker=lambda *a:{"ok":True,"mode":"ChatGPT"},cli_version=lambda *a:"0.177.4")
            runner.prepare("quality-fail");runner.freeze_baseline("quality-fail",snapshot(),source="fixture")
            result=runner.simulate("quality-fail",fake)
            self.assertEqual(result["status"],"completed")
            self.assertEqual(result["overall_result_status"],"quality_failed")
            for task in result["tasks"]:
                self.assertEqual(task["status"],"completed")
                self.assertEqual(task["execution_status"],"completed")
                self.assertEqual(task["exit_code"],0)
                self.assertEqual(task["quality"]["exit_code"],1)
                self.assertEqual(task["quality_status"],"failed")
                self.assertEqual(task["result_status"],"quality_failed")
            report=(runner.run_path("quality-fail")/"reports"/"results.md").read_text(encoding="utf-8")
            self.assertIn("Execution outcome: `completed` · quality outcome: `failed` · combined result: `quality_failed`",report)
            self.assertIn("| completed | failed | quality_failed |",report)

    def test_over_reserve_stops_before_next_adapter(self):
        with tempfile.TemporaryDirectory() as td:
            fake=FakeExecution([snapshot(),snapshot(63),snapshot(63)])
            runner=ArenaRunner(LAB,campaign_root=Path(td)/"campaign",launcher=fake.launch,
                evaluator=fake.evaluate,auth_checker=lambda *a:{"ok":True,"mode":"ChatGPT"},cli_version=lambda *a:"0.177.4")
            runner.prepare("over-reserve");runner.freeze_baseline("over-reserve",snapshot(),source="fixture")
            result=runner.simulate("over-reserve",fake)
            self.assertEqual(fake.launch_count,1)
            self.assertEqual(result["tasks"][1]["status"],"pending")
            self.assertEqual(result["stop_reason"],"global_budget_reserve_exceeded")

    def test_interruption_timeout_adapter_failure_reset_account_change_and_incomplete_are_preserved(self):
        scenarios={"interrupt":"interrupted","timeout":"timeout","adapter":"adapter_incompatible",
          "reset":"blocked_reset","identity":"blocked_identity","incomplete":"incomplete"}
        for scenario,expected in scenarios.items():
            with self.subTest(scenario=scenario),tempfile.TemporaryDirectory() as td:
                fake=FakeExecution.for_scenario(scenario)
                runner=ArenaRunner(LAB,campaign_root=Path(td)/"campaign",launcher=fake.launch,
                    evaluator=fake.evaluate,auth_checker=lambda *a:{"ok":True,"mode":"ChatGPT"},
                    cli_version=lambda *a:"0.177.4")
                runner.prepare(scenario);runner.freeze_baseline(scenario,snapshot(),source="fixture")
                result=runner.simulate(scenario,fake)
                self.assertEqual(result["tasks"][0]["status"],expected)
                self.assertEqual(fake.retry_count,0)

    def test_completed_tasks_are_not_repeated_and_campaign_lock_is_exclusive(self):
        with tempfile.TemporaryDirectory() as td:
            fake=FakeExecution([snapshot(),snapshot(53,at=timestamp(60)),snapshot(53,at=timestamp(120))])
            runner=ArenaRunner(LAB,campaign_root=Path(td)/"campaign",launcher=fake.launch,
                evaluator=fake.evaluate,auth_checker=lambda *a:{"ok":True,"mode":"ChatGPT"},cli_version=lambda *a:"0.177.4")
            runner.prepare("resume");runner.freeze_baseline("resume",snapshot(),source="fixture")
            first=runner.simulate("resume",fake);count=fake.launch_count
            second=runner.simulate("resume",fake)
            self.assertEqual(fake.launch_count,count)
            self.assertEqual(len(second["completed_task_keys"]),2)
            with runner.campaign_lock():
                with self.assertRaises(RunnerError):runner.simulate("resume",fake)

    def test_campaign_lock_excludes_a_second_process(self):
        with tempfile.TemporaryDirectory() as td:
            runner=ArenaRunner(LAB,campaign_root=Path(td)/"campaign")
            marker=Path(td)/"held.txt"
            code=("import sys,time; from pathlib import Path; "
                  "from controller.benchmark_controller import RunLock; "
                  "p=Path(sys.argv[1]); "
                  "with_open=None; "
                  "lock=RunLock(p); lock.__enter__(); Path(sys.argv[2]).write_text('ready'); time.sleep(5); lock.__exit__(None,None,None)")
            env=os.environ.copy();env["PYTHONPATH"]=str(LAB)+os.pathsep+env.get("PYTHONPATH","")
            process=subprocess.Popen([sys.executable,"-c",code,str(runner.lock_path),str(marker)],env=env)
            try:
                deadline=time.time()+3
                while time.time()<deadline and not marker.exists():time.sleep(.02)
                self.assertTrue(marker.exists(),"lock-holder process did not start")
                with self.assertRaises(RunnerError):
                    with runner.campaign_lock():pass
            finally:
                process.terminate();process.wait(timeout=5)


class FakeExecution:
    def __init__(self,snapshots,scenario="normal"):
        self.snapshots=list(snapshots);self.scenario=scenario;self.launch_count=0;self.retry_count=0
    @classmethod
    def for_scenario(cls,name):
        base=snapshot()
        after=snapshot(53,at=timestamp(60))
        if name=="reset": after=snapshot(53,week_reset=after["secondary"]["resets_at"]+3600)
        if name=="identity": after=snapshot(53,account="b"*64,at=timestamp(60))
        return cls([base,after,snapshot(53,at=timestamp(120))],name)
    def compatibility(self,adapter_id):
        if self.scenario=="adapter":return {"ok":False,"reason":"simulated_adapter_failure"}
        return {"ok":True,"reason":"synthetic_compatible"}
    def launch(self,command,cwd,timeout,stdout_path,stderr_path):
        self.launch_count+=1
        if self.scenario=="adapter": raise AssertionError("incompatible adapter must block before launcher")
        if self.scenario=="interrupt": raise KeyboardInterrupt()
        if self.scenario=="timeout": return (None,True,timeout)
        if self.scenario=="incomplete":
            stdout_path.parent.mkdir(parents=True,exist_ok=True);stdout_path.write_text('{broken\n',encoding="utf-8")
            return (0,False,1.0)
        events=[{"type":"thread.started","thread_id":"123e4567-e89b-42d3-a456-426614174000"},
          {"type":"turn.started"},{"type":"item.started","item":{"id":"tool1","type":"command_execution","command":"python log_preview.py --compact"}},
          {"type":"item.completed","item":{"id":"tool1","type":"command_execution","command":"python log_preview.py --compact","exit_code":0,"aggregated_output":"preview evidence"}},
          {"type":"turn.completed","usage":{"input_tokens":100,"cached_input_tokens":20,"output_tokens":30,"reasoning_output_tokens":5}}]
        stdout_path.parent.mkdir(parents=True,exist_ok=True)
        stdout_path.write_text("".join(json.dumps(x)+"\n" for x in events),encoding="utf-8")
        return (0,False,2.0)
    def evaluate(self,run_dir,action):
        if self.scenario=="quality-fail":return {"status":"failed","passed":False,"tests_run":6,"exit_code":1}
        return {"status":"passed","passed":True,"tests_run":6,"exit_code":0}
    def next_snapshot(self):
        sample=self.snapshots.pop(0) if self.snapshots else snapshot(53)
        sample=dict(sample);sample["timestamp"]=timestamp()
        return sample


if __name__=="__main__":unittest.main()
