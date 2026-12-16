import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

import benchmark_controller as bc


class McpOutputAccountingTests(unittest.TestCase):
    def test_mcp_utf8_text_bytes_are_separate_from_shell_output(self):
        text = "café 🌱"
        events = [
            {"type": "item.started", "item": {"id": "m1", "type": "mcp_tool_call", "server": "astra", "tool": "compact_logs", "status": "in_progress"}},
            {"type": "item.completed", "item": {"id": "m1", "type": "mcp_tool_call", "server": "astra", "tool": "compact_logs", "status": "completed", "result": {"content": [{"type": "text", "text": text}]}}},
        ]
        audit = bc.audit_tool_events(events)
        expected = len(text.encode("utf-8"))
        self.assertEqual(audit["command_output_bytes_delivered_to_model"], 0)
        self.assertEqual(audit["mcp_text_bytes_returned_to_model"], expected)
        self.assertEqual(audit["tool_output_bytes_delivered_to_model"], expected)
        self.assertEqual(audit["mcp_tools"]["astra:compact_logs"]["text_output_bytes_returned"], expected)
        self.assertEqual(audit["mcp_tools"]["astra:compact_logs"]["success_ids"], ["m1"])

    def test_incomplete_mcp_is_not_counted_as_success(self):
        events = [{"type": "item.started", "item": {"id": "m2", "type": "mcp_tool_call", "server": "astra_lean_direct", "tool": "compact_logs", "status": "in_progress"}}]
        audit = bc.audit_tool_events(events)
        legacy = audit["tools"]["astra_lean_mcp"]
        self.assertEqual(legacy["counts"]["attempt"], 1)
        self.assertEqual(legacy["counts"]["success"], 0)
        self.assertEqual(legacy["counts"]["inconclusive"], 1)
        self.assertEqual(audit["mcp_incomplete_item_ids"], ["m2"])
        self.assertEqual(audit["output_evidence_status"], "incomplete")

    def test_frozen_p09_1_direct_mcp_fixture(self):
        fixture = Path(__file__).parent / "fixtures" / "p09_1_l01_b_mcp_events.jsonl"
        records = [json.loads(line) for line in fixture.read_text(encoding="utf-8").splitlines()]
        audit = bc.audit_tool_events(records)
        legacy = audit["tools"]["astra_lean_mcp"]
        exact = audit["mcp_tools"]["astra_lean_direct:compact_logs"]
        self.assertEqual(legacy["counts"]["attempt"], 1)
        self.assertEqual(legacy["counts"]["success"], 1)
        self.assertEqual(exact["success_ids"], ["item_6"])
        self.assertEqual(exact["text_output_bytes_returned"], 1390)
        self.assertEqual(audit["mcp_text_bytes_returned_to_model"], 1390)
        self.assertEqual(audit["command_output_bytes_delivered_to_model"], 6570)
        self.assertEqual(audit["tool_output_bytes_delivered_to_model"], 7960)


class DryRunWorkspaceHashReportTests(unittest.TestCase):
    def make_action(self, root, status):
        workspace = root / "workspace"
        workspace.mkdir()
        (workspace / "input.txt").write_text("input", encoding="utf-8")
        initial = bc.tree_hashes(workspace)
        initial_manifest = bc.sha256_bytes(json.dumps(initial, sort_keys=True).encode())
        action = {"workspace": str(workspace), "initial_hashes": initial,
                  "initial_hash_manifest_sha256": initial_manifest, "status": status}
        return action

    def test_pending_workspace_checks_initial_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            action = self.make_action(Path(td), "pending")
            report = bc._dry_run_workspace_hash_report(action)
            self.assertTrue(report["workspace_hash_ok"])
            self.assertEqual(report["workspace_hash_basis"], "initial_manifest")

    def test_completed_workspace_checks_recorded_final_manifest(self):
        with tempfile.TemporaryDirectory() as td:
            action = self.make_action(Path(td), "completed")
            (Path(action["workspace"]) / "diagnostico.json").write_text("{}", encoding="utf-8")
            final = bc.tree_hashes(Path(action["workspace"]))
            action["final_hash_manifest_sha256"] = bc.sha256_bytes(json.dumps(final, sort_keys=True).encode())
            report = bc._dry_run_workspace_hash_report(action)
            self.assertTrue(report["workspace_hash_ok"])
            self.assertFalse(report["workspace_initial_hash_ok"])
            self.assertTrue(report["workspace_final_hash_ok"])
            self.assertFalse(bc._workspace_ok(action)[0])

    def test_completed_workspace_tampering_fails_hash_report(self):
        with tempfile.TemporaryDirectory() as td:
            action = self.make_action(Path(td), "completed")
            (Path(action["workspace"]) / "diagnostico.json").write_text("{}", encoding="utf-8")
            final = bc.tree_hashes(Path(action["workspace"]))
            action["final_hash_manifest_sha256"] = bc.sha256_bytes(json.dumps(final, sort_keys=True).encode())
            (Path(action["workspace"]) / "diagnostico.json").write_text("changed", encoding="utf-8")
            report = bc._dry_run_workspace_hash_report(action)
            self.assertFalse(report["workspace_hash_ok"])
            self.assertFalse(report["workspace_final_hash_ok"])

class QuotaWindowResetClassificationTests(unittest.TestCase):
    def test_future_five_hour_marker_refresh_is_not_a_reset(self):
        before_time = dt.datetime(2026, 12, 15, 2, 0, tzinfo=dt.timezone.utc)
        after_time = before_time + dt.timedelta(seconds=60)
        weekly_reset = 1_797_652_880
        old_primary_reset = int(before_time.timestamp()) + 5 * 60 * 60
        before = {
            "timestamp": bc.iso(before_time),
            "primary": {"window_minutes": 300, "used_percent": 20, "resets_at": old_primary_reset},
            "secondary": {"window_minutes": 10080, "used_percent": 57, "resets_at": weekly_reset},
            "rate_limit_reached_type": None, "spend_control_reached": False,
        }
        after = {
            "timestamp": bc.iso(after_time),
            "primary": {"window_minutes": 300, "used_percent": 21,
                        "resets_at": old_primary_reset + 60},
            "secondary": {"window_minutes": 10080, "used_percent": 57, "resets_at": weekly_reset},
            "rate_limit_reached_type": None, "spend_control_reached": False,
        }
        baseline = {"secondary": {"window_minutes": 10080, "used_percent": 53,
                                  "resets_at": weekly_reset}}
        ok, reason, spent = bc._snapshot_after_ok(before, after, baseline, 10, 1.0, after_time)
        self.assertTrue(ok)
        self.assertEqual(reason, "ok")
        self.assertEqual(spent, 4)

    def test_crossed_five_hour_reset_boundary_blocks_next_action(self):
        before_time = dt.datetime(2026, 12, 15, 2, 0, tzinfo=dt.timezone.utc)
        after_time = before_time + dt.timedelta(seconds=120)
        weekly_reset = 1_797_652_880
        old_primary_reset = int(before_time.timestamp()) + 60
        before = {
            "timestamp": bc.iso(before_time),
            "primary": {"window_minutes": 300, "used_percent": 20, "resets_at": old_primary_reset},
            "secondary": {"window_minutes": 10080, "used_percent": 57, "resets_at": weekly_reset},
            "rate_limit_reached_type": None, "spend_control_reached": False,
        }
        after = {
            "timestamp": bc.iso(after_time),
            "primary": {"window_minutes": 300, "used_percent": 0,
                        "resets_at": int(after_time.timestamp()) + 5 * 60 * 60},
            "secondary": {"window_minutes": 10080, "used_percent": 57, "resets_at": weekly_reset},
            "rate_limit_reached_type": None, "spend_control_reached": False,
        }
        baseline = {"secondary": {"window_minutes": 10080, "used_percent": 53,
                                  "resets_at": weekly_reset}}
        ok, reason, spent = bc._snapshot_after_ok(before, after, baseline, 10, 1.0, after_time)
        self.assertFalse(ok)
        self.assertEqual(reason, "primary_window_reset")
        self.assertIsNone(spent)


if __name__ == "__main__":
    unittest.main()
