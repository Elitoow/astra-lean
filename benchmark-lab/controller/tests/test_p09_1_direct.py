import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import benchmark_controller as bc


class DirectEnginePreparationTests(unittest.TestCase):
    def prepare(self, root, run_id, order):
        with mock.patch.object(bc, "secure_artifact_dir"):
            return bc.prepare_run(run_id, root=root, pair="L01", order=order)

    def test_ac_has_independent_native_and_context_workspaces(self):
        with tempfile.TemporaryDirectory() as td:
            run = self.prepare(Path(td), "P091-L01-AC-test", "AC")
            state = json.loads((run / "state.json").read_text(encoding="utf-8"))
            self.assertEqual([a["key"] for a in state["actions"]], ["L01-A", "L01-C"])
            a, c = state["actions"]
            self.assertEqual(a["engine"], "native")
            self.assertEqual(c["engine"], "local_context")
            self.assertNotEqual(a["workspace"], c["workspace"])
            self.assertEqual(a["initial_hashes"], c["initial_hashes"])
            self.assertTrue(bc._workspace_ok(a)[0])
            self.assertTrue(bc._workspace_ok(c)[0])
            prompt_a = Path(a["prompt_path"]).read_text(encoding="utf-8")
            prompt_c = Path(c["prompt_path"]).read_text(encoding="utf-8")
            self.assertNotIn("COMPACT EVIDENCE", prompt_a)
            self.assertIn("COMPACT EVIDENCE (partial", prompt_c)
            self.assertEqual(c["context_evidence"]["files"], list(bc.DIRECT_LOGS))
            self.assertGreater(c["context_evidence"]["utf8_bytes"], 0)

    def test_ab_b_exposes_only_optional_direct_compact_tool_per_run(self):
        with tempfile.TemporaryDirectory() as td:
            run = self.prepare(Path(td), "P091-L01-AB-test", "AB")
            state = json.loads((run / "state.json").read_text(encoding="utf-8"))
            a, b = state["actions"]
            self.assertEqual(a["engine"], "native")
            self.assertEqual(b["engine"], "direct_mcp")
            self.assertEqual(Path(a["prompt_path"]).read_bytes(), Path(b["prompt_path"]).read_bytes())
            cmd_a = bc.command_for(Path("codex.exe"), a, Path(a["workspace"]), "mission")
            cmd_b = bc.command_for(Path("codex.exe"), b, Path(b["workspace"]), "mission")
            self.assertFalse(any("mcp_servers.astra_lean_direct" in x for x in cmd_a))
            overrides = [cmd_b[i + 1] for i, v in enumerate(cmd_b[:-1]) if v == "-c" and "mcp_servers.astra_lean_direct" in cmd_b[i + 1]]
            self.assertEqual(len(overrides), 5)
            self.assertTrue(any("enabled_tools=[\"compact_logs\"]" in x for x in overrides))
            self.assertIn('plugins."astra-lean@astra-lean-personal".enabled=false', cmd_b)
            self.assertIn("plugins._default.enabled=false", cmd_b)
            self.assertNotIn("0.9.0", " ".join(cmd_b))

    def test_passing_fresh_preflight_archives_old_blocks_without_erasing_history(self):
        state = {"last_guard_block": {"action": "L01-A", "reason": "snapshot_stale_or_future", "at": "old"},
                 "actions": [{"key": "L01-A", "status": "pending", "last_block": "snapshot_stale_or_future"}]}
        self.assertTrue(bc.resolve_stale_guard_blocks(state, True, "ok"))
        self.assertNotIn("last_guard_block", state)
        self.assertNotIn("last_block", state["actions"][0])
        self.assertEqual(state["guard_block_history"][0]["reason"], "snapshot_stale_or_future")
        self.assertEqual(state["actions"][0]["guard_block_history"][0]["preflight_reason"], "ok")

    def test_failed_or_missing_preflight_does_not_clear_block(self):
        state = {"last_guard_block": {"reason": "quota_snapshot_missing"}, "actions": []}
        self.assertFalse(bc.resolve_stale_guard_blocks(state, False, "quota_snapshot_missing"))
        self.assertIn("last_guard_block", state)
        self.assertNotIn("guard_block_history", state)


if __name__ == "__main__":
    unittest.main()
