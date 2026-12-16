import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

import benchmark_controller as bc


def quota(weekly=54.0, five_hour=20.0, weekly_reset=1_797_652_880,
          short_reset=1_797_302_529, timestamp=None):
    return {
        "timestamp": timestamp or bc.iso(),
        "primary": {"window_minutes": 300, "used_percent": five_hour, "resets_at": short_reset},
        "secondary": {"window_minutes": 10080, "used_percent": weekly, "resets_at": weekly_reset},
        "rate_limit_reached_type": None,
        "spend_control_reached": False,
    }


class CampaignBudgetTests(unittest.TestCase):
    def test_campaign_reference_is_fixed_across_run_ids_and_accumulates_p02_use(self):
        one = bc.initial_state("P03-L01-AB", Path("unused"))
        two = bc.initial_state("P03-L01-BA", Path("unused"))
        self.assertEqual(one["weekly_baseline"]["secondary"], two["weekly_baseline"]["secondary"])
        self.assertEqual(one["weekly_baseline"]["secondary"]["used_percent"], 53.0)
        current = quota(weekly=54.0, short_reset=1_800_000_000)  # 5h reset is independent
        ok, reason, spent = bc.check_campaign_budget(current, one["weekly_baseline"], 10.0, 1.0)
        self.assertTrue(ok, reason)
        self.assertEqual(spent, 1.0)

    def test_weekly_window_reset_blocks_and_never_rebases(self):
        baseline = bc.load_campaign_baseline()
        changed = quota(weekly=0.0, weekly_reset=1_900_000_000)
        ok, reason, spent = bc.check_campaign_budget(changed, baseline, 10.0, 1.0)
        self.assertFalse(ok)
        self.assertEqual(reason, "weekly_window_reset")
        self.assertIsNone(spent)

    def test_candidate_execution_guard_requires_exact_v080_plugin(self):
        with tempfile.TemporaryDirectory() as td:
            manifest = Path(td) / "plugin.json"
            manifest.write_text(json.dumps({"name": "astra-lean", "version": "0.7.0"}), encoding="utf-8")
            with self.assertRaises(bc.GuardError):
                bc.require_candidate_plugin(manifest)
            manifest.write_text(json.dumps({"name": "astra-lean", "version": "0.8.0"}), encoding="utf-8")
            self.assertEqual(bc.require_candidate_plugin(manifest), "0.8.0")

    def test_cumulative_cap_and_reservation_stop_new_work(self):
        baseline = bc.load_campaign_baseline()
        ok, reason, spent = bc.check_campaign_budget(quota(weekly=62.5), baseline, 10.0, 1.0)
        self.assertFalse(ok)
        self.assertEqual(reason, "weekly_reservation_would_exceed_budget")
        self.assertEqual(spent, 9.5)

    def test_missing_baseline_fails_closed(self):
        ok, reason, spent = bc.check_campaign_budget(quota(), None, 10.0, 1.0)
        self.assertFalse(ok)
        self.assertEqual(reason, "campaign_baseline_missing")
        self.assertIsNone(spent)


class OrderAndFixtureTests(unittest.TestCase):
    def test_actions_support_ab_and_ba(self):
        ab = bc.initial_state("P03-L01-AB", Path("unused"), pair="L01", order="AB")
        ba = bc.initial_state("P03-L01-BA", Path("unused"), pair="L01", order="BA")
        self.assertEqual([a["key"] for a in ab["actions"]], ["L01-A", "L01-B"])
        self.assertEqual([a["key"] for a in ba["actions"]], ["L01-B", "L01-A"])

    def test_prepare_creates_new_hash_verified_workspaces_in_requested_order(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with mock.patch.object(bc, "secure_artifact_dir"):
                run = bc.prepare_run("P03-L01-BA-test", root=root, pair="L01", order="BA")
            state = json.loads((run / "state.json").read_text(encoding="utf-8"))
            self.assertEqual([a["key"] for a in state["actions"]], ["L01-B", "L01-A"])
            for action in state["actions"]:
                self.assertEqual(bc._workspace_ok(action)[0], True)
            with self.assertRaises(bc.GuardError):
                with mock.patch.object(bc, "secure_artifact_dir"):
                    bc.prepare_run("P03-L01-BA-test", root=root, pair="L01", order="BA")

    def test_l01_evaluator_rejects_weak_actions_and_unsafe_order(self):
        expected = {
            "job": "world-82",
            "primary": [
                {"event": "C-451", "file": "compiler.log", "line": 14330, "resource": "World.LaneSchema.V5", "cause": "missing type reference", "action": "restore the compiler assembly reference"},
                {"event": "A-310", "file": "assets.log", "line": 16820, "resource": "Assets/Materials/road_wet_v2.mat", "cause": "material dependency missing", "action": "restore the source asset and metadata"},
            ],
            "downstream": [
                {"event": "C-452", "file": "compiler.log", "line": 14341},
                {"event": "A-311", "file": "assets.log", "line": 16821},
                {"event": "P-515", "file": "packager.log", "line": 10920},
            ],
            "recovered": [
                {"event": "C-208", "file": "compiler.log", "line": 2120},
                {"event": "A-109", "file": "assets.log", "line": 4000},
            ],
            "unrelated": [
                {"event": "PV-110", "file": "compiler.log", "line": 111},
                {"event": "PV-120", "file": "assets.log", "line": 90},
                {"event": "P-119", "file": "packager.log", "line": 600},
            ],
            "recommendation": "Apply the minimal references and source assets; R-208 and R-109 confirm recovery. Re-run compile and packaging.",
        }
        with tempfile.TemporaryDirectory() as td:
            run = Path(td)
            workspace = run / "workspaces" / "A" / "01-correlated-logs"
            workspace.parent.mkdir(parents=True)
            import shutil
            shutil.copytree(bc.FIXTURES / "01-correlated-logs", workspace)
            (workspace / "diagnostico.json").write_text(json.dumps(expected), encoding="utf-8")
            result = bc.evaluate_workspace(run, {"task": "L01", "arm": "A"})
            self.assertEqual(result["status"], "failed")
            grader_output = json.loads(Path(result["output_file"]).read_text(encoding="utf-8"))
            self.assertEqual(grader_output["score"], "8/10")
            self.assertFalse(grader_output["checks"]["specific_actions"]["passed"])
            self.assertFalse(grader_output["checks"]["safe_order"]["passed"])
            self.assertTrue(grader_output["human_review_required"])

    def test_tool_audit_counts_invocations_not_mentions(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "events.jsonl"
            events = [
                {"type": "thread.started", "thread_id": str(uuid.uuid4())},
                {"type": "item.started", "item": {"id": "ref", "type": "command_execution", "command": "Write-Output 'log_preview.py'"}},
                {"type": "item.completed", "item": {"id": "ref", "type": "command_execution", "command": "Write-Output 'log_preview.py'", "exit_code": 0, "aggregated_output": "log_preview.py"}},
                {"type": "item.started", "item": {"id": "search", "type": "command_execution", "command": "Get-Command log_preview.py; Get-ChildItem -Filter log_preview.py"}},
                {"type": "item.completed", "item": {"id": "search", "type": "command_execution", "command": "Get-Command log_preview.py; Get-ChildItem -Filter log_preview.py", "exit_code": 0, "aggregated_output": ""}},
                {"type": "item.started", "item": {"id": "read", "type": "command_execution", "command": "Get-Content -LiteralPath .\\scripts\\log_preview.py -Raw"}},
                {"type": "item.completed", "item": {"id": "read", "type": "command_execution", "command": "Get-Content -LiteralPath .\\scripts\\log_preview.py -Raw", "exit_code": 0, "aggregated_output": "source"}},
                {"type": "item.started", "item": {"id": "success", "type": "command_execution", "command": "python .\\scripts\\log_preview.py sample.log --compact"}},
                {"type": "item.completed", "item": {"id": "success", "type": "command_execution", "command": "python .\\scripts\\log_preview.py sample.log --compact", "exit_code": 0, "aggregated_output": "résumé"}},
                {"type": "item.started", "item": {"id": "failure", "type": "command_execution", "command": "python .\\scripts\\log_preview.py sample.log --compact"}},
                {"type": "item.completed", "item": {"id": "failure", "type": "command_execution", "command": "python .\\scripts\\log_preview.py sample.log --compact", "exit_code": 2, "aggregated_output": "invalid input"}},
                {"type": "item.started", "item": {"id": "partial", "type": "command_execution", "command": "python .\\scripts\\log_preview.py sample.log --compact"}},
                {"type": "item.started", "item": {"id": "comment", "type": "command_execution", "command": "# python log_preview.py sample.log"}},
                {"type": "item.started", "item": {"id": "quoted", "type": "command_execution", "command": "Write-Output 'python log_preview.py sample.log'"}},
                {"type": "mcp_tool_call", "id": "mcp-ok", "tool": "astra_efficiency", "result": {"ok": True}},
            ]
            path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
            result = bc.parse_cli_jsonl(path)
            audit = result["tool_audit"]
            log = audit["tools"]["log_preview.py"]
            self.assertEqual(log["counts"], {"textual_reference": 8, "search": 1, "source_read": 1, "attempt": 3, "effective_execution": 2, "success": 1, "failure": 1, "inconclusive": 1, "ambiguous_execution": 0})
            self.assertEqual(result["lean_tool_calls"]["log_preview.py"], 1)
            self.assertEqual(log["output_bytes_delivered_to_model"], len("résumé".encode("utf-8")) + len("invalid input".encode("utf-8")))
            self.assertEqual(log["output_evidence_status"], "incomplete")
            self.assertEqual(audit["output_evidence_status"], "incomplete")
            self.assertEqual(audit["tools"]["astra_lean_mcp"]["counts"]["success"], 1)
            self.assertEqual(result["lean_tool_calls"]["skill_or_mcp"], 1)

    def test_real_p02_records_do_not_count_searches_as_tool_execution(self):
        fixture = Path(__file__).parent / "fixtures" / "p02-02-b-tool-audit.jsonl"
        parsed = bc.parse_cli_jsonl(fixture)
        audit = parsed["tool_audit"]
        log = audit["tools"]["log_preview.py"]
        self.assertEqual(log["counts"]["textual_reference"], 2)
        self.assertEqual(log["counts"]["search"], 2)
        self.assertEqual(log["counts"]["source_read"], 0)
        self.assertEqual(log["counts"]["attempt"], 0)
        self.assertEqual(log["counts"]["success"], 0)
        self.assertEqual(log["output_bytes_delivered_to_model"], 0)
        self.assertEqual(audit["command_output_bytes_delivered_to_model"], 2328)
        self.assertEqual(audit["incomplete_command_execution_item_ids"], ["item_2"])
        self.assertEqual(audit["output_evidence_status"], "incomplete")


if __name__ == "__main__":
    unittest.main()
