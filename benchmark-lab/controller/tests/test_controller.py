import datetime as dt
import json
import tempfile
import unittest
import uuid
from types import SimpleNamespace
from pathlib import Path
import sys
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import benchmark_controller as bc


def snapshot(weekly=54.0, five_hour=12.0, stamp=None, week_reset=1_797_652_880, short_reset=1_900_000_000):
    stamp = stamp or bc.iso()
    return {
        "timestamp": stamp,
        "primary": {"window_minutes": 300, "used_percent": five_hour, "resets_at": short_reset},
        "secondary": {"window_minutes": 10080, "used_percent": weekly, "resets_at": week_reset},
        "rate_limit_reached_type": None,
        "spend_control_reached": False,
    }


def rollout(home: Path, thread_id: str, weekly: float, tokens: int = 100):
    now = bc.iso()
    target = home / "sessions" / "2026" / "12" / "14" / f"rollout-2026-12-14T00-00-00-{thread_id}.jsonl"
    target.parent.mkdir(parents=True, exist_ok=True)
    records = [
        {"type": "session_meta", "payload": {"id": thread_id}},
        {"type": "event_msg", "timestamp": now, "payload": {"type": "token_count", "info": {
            "total_token_usage": {"input_tokens": tokens, "cached_input_tokens": 10,
                                  "cache_write_input_tokens": 0, "output_tokens": 20,
                                  "reasoning_output_tokens": 5, "total_tokens": tokens + 20},
            "last_token_usage": {"input_tokens": tokens, "cached_input_tokens": 10,
                                 "cache_write_input_tokens": 0, "output_tokens": 20,
                                 "reasoning_output_tokens": 5, "total_tokens": tokens + 20},
        }, "rate_limits": snapshot(weekly=weekly, stamp=now)}},
    ]
    target.write_text("".join(json.dumps(x) + "\n" for x in records), encoding="utf-8")
    return target


class RoutingAndCommandTests(unittest.TestCase):
    def test_bypass_prompt_is_byte_for_byte_original(self):
        self.assertEqual(bc.route_prompt(bc.ORIGINAL_PROMPT, "Bypass"), bc.ORIGINAL_PROMPT)

    def test_selective_prompt_is_the_router_envelope(self):
        self.assertEqual(bc.route_prompt(bc.ORIGINAL_PROMPT, "Selective-log"),
                         "$astra-lean\n" + bc.ROUTER_DIRECTIVE + "\n\n" + bc.ORIGINAL_PROMPT)

    def test_group_config_is_per_invocation(self):
        a = bc.command_for(Path("codex.exe"), {"arm": "A"}, Path("ws"), "prompt")
        b = bc.command_for(Path("codex.exe"), {"arm": "B"}, Path("ws"), "prompt")
        config_a = [a[i + 1] for i, value in enumerate(a[:-1]) if value == "-c"]
        config_b = [b[i + 1] for i, value in enumerate(b[:-1]) if value == "-c"]
        self.assertIn('approval_policy="never"', config_a)
        self.assertIn('model_reasoning_effort="medium"', config_a)
        self.assertIn("sandbox_workspace_write.network_access=false", config_a)
        self.assertIn("plugins._default.enabled=false", config_a)
        self.assertIn(f'plugins."{bc.PLUGIN_ID}".enabled=false', config_a)
        self.assertIn(f'plugins."{bc.PLUGIN_ID}".enabled=true', config_b)
        self.assertIn("--model", a); self.assertIn(bc.MODEL, a)
        self.assertEqual(a[1], "exec")
        self.assertIn("--json", a); self.assertIn("--color", a)
        self.assertIn("--skip-git-repo-check", a)
        self.assertIn("--sandbox", a); self.assertIn("workspace-write", a)
        self.assertIn("--cd", a); self.assertIn(str(Path("ws")), a)
        self.assertNotIn("--ask-for-approval", a)
        self.assertNotIn("--yolo", a)

    def test_command_builder_accepts_isolated_marketplace_plugin_id(self):
        args = bc.command_for(Path("codex.exe"), {"arm": "B"}, Path("ws"), "prompt",
                              plugin_id="astra-lean@astra-lean-local")
        settings = [args[i + 1] for i, value in enumerate(args[:-1]) if value == "-c"]
        self.assertIn('plugins."astra-lean@astra-lean-local".enabled=true', settings)
        self.assertNotIn(f'plugins."{bc.PLUGIN_ID}".enabled=true', settings)

    def test_command_builder_keeps_four_family_model_choice_per_invocation(self):
        args = bc.command_for(Path("codex.exe"), {"arm": "A"}, Path("ws"), "prompt",
                              model="gpt-6.1-terra", reasoning_effort="medium")
        self.assertEqual(args[args.index("--model") + 1], "gpt-6.1-terra")
        self.assertIn('model_reasoning_effort="medium"', args)

    def test_cli_result_classifies_startup_inference_and_snapshot_failures(self):
        startup = {"total_events": 0, "thread_ids": [], "turns_started": 0, "turns": 0,
                   "failed_turns": 0, "error_events": 0, "tool_calls": 0, "malformed_events": 0}
        result = bc.classify_cli_result(2, False, startup, None)
        self.assertEqual(result["status"], "cli_startup_error")
        self.assertFalse(result["session_created"])
        self.assertFalse(result["inference_started"])
        inferred = {**startup, "total_events": 3, "thread_ids": [str(uuid.uuid4())],
                    "turns_started": 1, "turns": 1}
        self.assertEqual(bc.classify_cli_result(0, False, inferred, None)["status"], "session_snapshot_unavailable")
        self.assertTrue(bc.classify_cli_result(0, False, inferred, None)["session_created"])
        self.assertTrue(bc.classify_cli_result(0, False, inferred, None)["inference_started"])
        self.assertEqual(bc.classify_cli_result(0, False, inferred, {"quota_snapshot": None})["status"], "quota_snapshot_unavailable")
        self.assertEqual(bc.classify_cli_result(None, True, inferred, None)["status"], "timeout")
        failed = {**inferred, "failed_turns": 1}
        self.assertEqual(bc.classify_cli_result(1, False, failed, None)["status"], "inference_failed")


class MetricsAndSessionTests(unittest.TestCase):
    def test_direct_quota_probe_uses_the_isolated_codex_home(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp) / "arena-home"
            seen = {}
            def fake_run(command, **kwargs):
                seen.update(kwargs)
                return SimpleNamespace(returncode=0, stdout=json.dumps({"ok":False}), stderr="")
            with mock.patch.object(bc.subprocess, "run", side_effect=fake_run):
                self.assertIsNone(bc.direct_quota_snapshot(home=home))
            self.assertEqual(seen["env"]["CODEX_HOME"], str(home))

    def test_direct_quota_probe_uses_the_same_pinned_cli(self):
        seen={}
        def fake_run(command,**kwargs):
            seen["command"]=command
            return SimpleNamespace(returncode=0,stdout=json.dumps({"ok":False}),stderr="")
        with mock.patch.object(bc.subprocess,"run",side_effect=fake_run):
            self.assertIsNone(bc.direct_quota_snapshot(home=Path("isolated"),cli=Path("codex-0.177.4.exe")))
        self.assertEqual(seen["command"][seen["command"].index("--codex")+1],"codex-0.177.4.exe")

    def test_jsonl_usage_tools_and_thread_id(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "events.jsonl"
            events = [
                {"type": "thread.started", "thread_id": str(uuid.uuid4())},
                {"type": "turn.started"},
                {"type": "item.started", "item": {"id": "tool_1", "type": "command_execution", "command": "python log_preview.py"}},
                {"type": "turn.completed", "usage": {"input_tokens": 100, "cached_input_tokens": 20,
                    "output_tokens": 30, "reasoning_output_tokens": 7}},
            ]
            path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
            parsed = bc.parse_cli_jsonl(path)
            self.assertEqual(parsed["turns"], 1)
            self.assertEqual(parsed["usage"]["total_tokens"], 130)
            self.assertEqual(parsed["usage"]["new_input_tokens"], 80)
            self.assertEqual(parsed["lean_tool_calls"]["log_preview.py"], 0)
            audit = parsed["tool_audit"]["tools"]["log_preview.py"]
            self.assertEqual(audit["counts"]["attempt"], 1)
            self.assertEqual(audit["counts"]["success"], 0)
            self.assertEqual(audit["counts"]["inconclusive"], 1)

    def test_missing_usage_stays_null_and_malformed_is_counted(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "events.jsonl"
            path.write_text('{"type":"turn.completed","usage":{}}\nnot-json\n', encoding="utf-8")
            parsed = bc.parse_cli_jsonl(path)
            self.assertIsNone(parsed["usage"]["input_tokens"])
            self.assertEqual(parsed["malformed_events"], 1)

    def test_exact_rollout_id_and_unique_match(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d); tid = str(uuid.uuid4()); path = rollout(home, tid, 10)
            self.assertEqual(bc.find_exact_rollout(tid, home), path)
            other = path.with_name("rollout-duplicate-" + tid + ".jsonl")
            other.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
            with self.assertRaises(bc.GuardError): bc.find_exact_rollout(tid, home)


class BudgetTests(unittest.TestCase):
    def test_requires_both_windows_and_freshness(self):
        now = dt.datetime.now(dt.timezone.utc)
        self.assertEqual(bc.validate_snapshot(None, now)[1], "snapshot_missing")
        old = snapshot(stamp=bc.iso(now - dt.timedelta(minutes=16)))
        self.assertEqual(bc.validate_snapshot(old, now)[1], "snapshot_stale_or_future")
        incomplete = snapshot(); del incomplete["secondary"]
        self.assertEqual(bc.validate_snapshot(incomplete, now)[1], "snapshot_secondary_missing")

    def test_blocks_limits_and_resets(self):
        full = snapshot(weekly=100)
        self.assertEqual(bc.validate_snapshot(full)[1], "quota_limit_reached")
        baseline = snapshot(weekly=5)
        reset = snapshot(weekly=5, week_reset=baseline["secondary"]["resets_at"] + 1)
        self.assertEqual(bc.check_budget(reset, baseline, 10, 1)[1], "secondary_window_reset")

    def test_weekly_budget_and_reservation(self):
        baseline = snapshot(weekly=10)
        near_cap = snapshot(weekly=18.5)
        allowed, reason, used = bc.check_budget(near_cap, baseline, 10, 1.67)
        self.assertFalse(allowed); self.assertEqual(reason, "weekly_reservation_would_exceed_budget")
        self.assertAlmostEqual(used, 8.5)
        allowed, _, _ = bc.check_budget(snapshot(weekly=17), baseline, 10, 1.67)
        self.assertTrue(allowed)
        allowed, reason, _ = bc.check_budget(snapshot(weekly=99.0), None, 10, 1.67)
        self.assertFalse(allowed); self.assertEqual(reason, "weekly_remaining_below_reservation")

    def test_baseline_can_age_but_live_snapshot_must_be_fresh(self):
        now = dt.datetime.now(dt.timezone.utc)
        baseline = snapshot(weekly=10, stamp=bc.iso(now - dt.timedelta(hours=3)))
        live = snapshot(weekly=11, stamp=bc.iso(now))
        self.assertTrue(bc.check_budget(live, baseline, 10, 1)[0])


class PreparationAndControllerTests(unittest.TestCase):
    def test_prepare_hashes_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            with mock.patch.object(bc, "secure_artifact_dir", lambda p: p.mkdir(parents=True, exist_ok=True)):
                path = bc.prepare_run("unit-run", root=root)
            state = bc.load_state(path)
            self.assertEqual(len(state["actions"]), 6)
            for action in state["actions"]:
                self.assertTrue(bc._workspace_ok(action)[0])
            with self.assertRaises(bc.GuardError): bc.prepare_run("unit-run", root=root)

    def test_dry_run_never_calls_launcher(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            with mock.patch.object(bc, "ROOT", root), mock.patch.object(bc, "secure_artifact_dir", lambda p: p.mkdir(parents=True, exist_ok=True)):
                path = bc.prepare_run("dry-run", root=root)
                # Exercise the zero-inference guard through dry_run with explicit readers.
                result = bc.dry_run("dry-run", "01", Path(bc.__file__), checker=lambda _: {"ok": True, "mode": "ChatGPT"},
                                    home=root / "home", snapshot_reader=lambda **_: None)
                self.assertTrue(result["dry_run"]); self.assertFalse(result["inference_started"])
                self.assertFalse(result["quota_preflight"]["allowed_now"])
                self.assertEqual(result["quota_preflight"]["reason"], "snapshot_missing")
                self.assertEqual(len(result["actions"]), 2)

    def test_missing_quota_blocks_before_launcher(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); fake_cli = root / "codex.exe"; fake_cli.write_text("mock")
            with mock.patch.object(bc, "ROOT", root), mock.patch.object(bc, "secure_artifact_dir", lambda p: p.mkdir(parents=True, exist_ok=True)):
                path = bc.prepare_run("blocked", root=root)
                called = []
                blocked = bc.run_controller("blocked", "01", True, str(fake_cli), home=root / "home",
                    checker=lambda _: {"ok": True, "mode": "ChatGPT"}, snapshot_reader=lambda **_: None,
                    launcher=lambda *args: called.append(args), evaluator=lambda *_: {})
                self.assertEqual(called, [])
                self.assertEqual(blocked["last_guard_block"]["reason"], "snapshot_missing")
                self.assertEqual(bc.load_state(path)["actions"][0]["status"], "pending")

    def test_simulated_pair_is_sequential_and_collects_independent_metrics(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); home = root / "home"; fake_cli = root / "codex.exe"; fake_cli.write_text("mock")
            with mock.patch.object(bc, "ROOT", root), mock.patch.object(bc, "secure_artifact_dir", lambda p: p.mkdir(parents=True, exist_ok=True)):
                run_dir = bc.prepare_run("simulated", root=root)
                baseline = snapshot(weekly=54)
                live = {"value": baseline}
                baseline["timestamp"] = bc.iso()
                calls = []
                def reader(**_): return live["value"]
                def fake_launcher(command, cwd, timeout, out_path, err_path):
                    calls.append(command)
                    tid = str(uuid.uuid4()); current = 54.0 + len(calls)
                    rollout(home, tid, current, tokens=100 + len(calls))
                    live["value"] = snapshot(weekly=current)
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    out_path.write_text("\n".join([
                        json.dumps({"type": "thread.started", "thread_id": tid}),
                        json.dumps({"type": "turn.started"}),
                        json.dumps({"type": "item.started", "item": {"id": "focus-1", "type": "command_execution", "command": "python focus.py"}}),
                        json.dumps({"type": "item.completed", "item": {"id": "focus-1", "type": "command_execution", "command": "python focus.py", "exit_code": 0, "aggregated_output": "ok"}}),
                        json.dumps({"type": "turn.completed", "usage": {"input_tokens": 90, "cached_input_tokens": 10,
                            "output_tokens": 20, "reasoning_output_tokens": 4}}),
                    ]) + "\n", encoding="utf-8")
                    err_path.write_text("", encoding="utf-8")
                    return 0, False, 42.0
                state = bc.run_controller("simulated", "01", True, str(fake_cli), home=home,
                    checker=lambda _: {"ok": True, "mode": "ChatGPT"}, snapshot_reader=reader,
                    launcher=fake_launcher, evaluator=lambda *_: {"status": "passed", "exit_code": 0, "passed": True})
                actions = [a for a in state["actions"] if a["task"] == "01"]
                self.assertEqual([a["status"] for a in actions], ["completed", "completed"])
                self.assertEqual(len(calls), 2)
                self.assertEqual(["--model" in c for c in calls], [True, True])
                self.assertEqual(actions[0]["metrics"]["rollout_usage"]["total_tokens"], 121)
                self.assertEqual(actions[0]["metrics"]["lean_tool_calls"]["focus.py"], 1)
                self.assertEqual(actions[0]["seconds"], 42.0)
                self.assertEqual(actions[0]["quota"]["weekly_delta_pp"], 2.0)

    def test_timeout_or_failure_is_terminal_and_never_retried(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); fake_cli = root / "codex.exe"; fake_cli.write_text("mock")
            with mock.patch.object(bc, "ROOT", root), mock.patch.object(bc, "secure_artifact_dir", lambda p: p.mkdir(parents=True, exist_ok=True)):
                bc.prepare_run("failure", root=root)
                current = snapshot(weekly=54)
                home = root / "home"
                launched = []
                def fail(command, cwd, timeout, out_path, err_path):
                    launched.append(command); out_path.parent.mkdir(parents=True, exist_ok=True)
                    tid = str(uuid.uuid4())
                    rollout(home, tid, weekly=54)
                    out_path.write_text("\n".join([
                        json.dumps({"type": "thread.started", "thread_id": tid}),
                        json.dumps({"type": "turn.started"}),
                        json.dumps({"type": "turn.failed", "error": {"message": "fixture failure"}}),
                    ]) + "\n", encoding="utf-8")
                    err_path.write_text("", encoding="utf-8")
                    return 1, False, 5.0
                state = bc.run_controller("failure", "01", True, str(fake_cli), home=home,
                    checker=lambda _: {"ok": True, "mode": "ChatGPT"}, snapshot_reader=lambda **_: current,
                    launcher=fail, evaluator=lambda *_: {})
                self.assertEqual(len(launched), 1)
                self.assertEqual(state["actions"][0]["status"], "inference_failed")
                self.assertTrue(state["actions"][0]["inference_started"])
                self.assertEqual(state["actions"][1]["status"], "pending")
                resumed = bc.run_controller("failure", "01", True, str(fake_cli), home=home,
                    checker=lambda _: {"ok": True, "mode": "ChatGPT"}, snapshot_reader=lambda **_: None,
                    launcher=fail, evaluator=lambda *_: {})
                self.assertEqual(len(launched), 1)
                self.assertEqual(resumed["actions"][0]["status"], "inference_failed")

    def test_cli_argument_error_does_not_claim_inference_started(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); fake_cli = root / "codex.exe"; fake_cli.write_text("mock")
            with mock.patch.object(bc, "ROOT", root), mock.patch.object(bc, "secure_artifact_dir", lambda p: p.mkdir(parents=True, exist_ok=True)):
                bc.prepare_run("startup-error", root=root)
                attempts = []
                def rejected_args(command, cwd, timeout, out_path, err_path):
                    attempts.append(command); out_path.parent.mkdir(parents=True, exist_ok=True)
                    out_path.write_text("", encoding="utf-8")
                    err_path.write_text("error: unexpected argument '--ask-for-approval' found\n", encoding="utf-8")
                    return 2, False, 0.171
                eval_calls = []
                state = bc.run_controller("startup-error", "01", True, str(fake_cli), home=root / "home",
                    checker=lambda _: {"ok": True, "mode": "ChatGPT"}, snapshot_reader=lambda **_: snapshot(),
                    launcher=rejected_args, evaluator=lambda *args: eval_calls.append(args))
                action = state["actions"][0]
                self.assertEqual(len(attempts), 1)
                self.assertEqual(action["status"], "cli_startup_error")
                self.assertEqual(action["failure_phase"], "cli_initialization")
                self.assertFalse(action["session_created"])
                self.assertFalse(action["inference_started"])
                self.assertTrue(action["cli_invoked"])
                self.assertFalse(state["session_created"])
                self.assertFalse(state["inference_started"])
                self.assertEqual(eval_calls, [])
                self.assertEqual(action["quota"]["guard_reason"], "post_snapshot_missing")
                self.assertEqual(state["actions"][1]["status"], "pending")

    def test_timeout_before_turn_is_cli_startup_error(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); fake_cli = root / "codex.exe"; fake_cli.write_text("mock")
            with mock.patch.object(bc, "ROOT", root), mock.patch.object(bc, "secure_artifact_dir", lambda p: p.mkdir(parents=True, exist_ok=True)):
                bc.prepare_run("timeout", root=root)
                launched = []
                def timed_out(command, cwd, timeout, out_path, err_path):
                    launched.append(command); out_path.parent.mkdir(parents=True, exist_ok=True)
                    out_path.write_text("", encoding="utf-8"); err_path.write_text("", encoding="utf-8")
                    return -9, True, 480.0
                state = bc.run_controller("timeout", "01", True, str(fake_cli), home=root / "home",
                    checker=lambda _: {"ok": True, "mode": "ChatGPT"}, snapshot_reader=lambda **_: snapshot(),
                    launcher=timed_out, evaluator=lambda *_: {})
                self.assertEqual(len(launched), 1)
                self.assertEqual(state["actions"][0]["status"], "cli_startup_error")
                self.assertEqual(state["actions"][0]["stop_reason"], "cli_startup_timeout_no_inference")
                self.assertFalse(state["actions"][0]["inference_started"])
                self.assertEqual(state["actions"][1]["status"], "pending")

    def test_evaluator_runs_in_disposable_tree_outside_agent_workspace(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d); run_dir = root / "run"
            workspace = run_dir / "workspaces" / "B" / "02-unity-log"
            workspace.mkdir(parents=True); (workspace / "answer.txt").write_text("fixture output", encoding="utf-8")
            action = {"task": "02", "arm": "B", "workspace": str(workspace)}
            observed = {}
            def fake_runner(command, cwd, **kwargs):
                grade_root = Path(cwd)
                observed["workspace_copy"] = grade_root / "runs" / "B" / "02-unity-log" / "answer.txt"
                observed["grade_file"] = grade_root / "avaliador" / "grade.py"
                observed["workspace_exists_during_run"] = observed["workspace_copy"].is_file()
                observed["grade_exists_during_run"] = observed["grade_file"].is_file()
                observed["outside_original"] = grade_root != run_dir
                observed["has_prompt_files"] = any((run_dir / "prompts").glob("*.txt")) if (run_dir / "prompts").exists() else False
                return SimpleNamespace(returncode=0, stdout="Ran 2 tests in 0.01s\n\nOK\n", stderr="")
            with mock.patch.object(bc, "FIXTURES", Path(bc.ROOT) / "fixtures"), mock.patch.object(bc, "GRADER", Path(bc.ROOT) / "avaliador" / "grade.py"):
                result = bc.evaluate_workspace(run_dir, action, popen_runner=fake_runner)
            self.assertEqual(result["status"], "passed")
            self.assertEqual(result["human_review"], "pending")
            self.assertTrue(observed["workspace_exists_during_run"])
            self.assertTrue(observed["grade_exists_during_run"])
            self.assertTrue(observed["outside_original"])


if __name__ == "__main__":
    unittest.main()
