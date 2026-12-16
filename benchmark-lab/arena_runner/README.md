# Astra Benchmark Arena Runner (P09.8)

An offline first, sequential controller for the first ARENA-01 Native versus Astra Lean calibration. It reuses the qualified Benchmark Controller for command construction, JSONL parsing, exact session resolution, workspace hashing, evaluation, quota probing, and process locking.

## Operational adapters

- `codex-native`: Codex CLI with every plugin disabled for that invocation.
- `astra-lean`: the private `0.9.0-alpha.1` package selected through the isolated marketplace alias `astra-lean-arena`.

The registry retains Ponytail, Caveman, RTK, Headroom, Context Mode, Graphify, Serena, and TokenEconomizer. Their entries remain `partial` or `blocked`; they are not qualified arms. The adapter lifecycle is `prepare_environment`, `check_compatibility`, `configure`, `command`, `collect_metrics`, `verify_tool_usage`, `evaluate_quality`, `cleanup`, and `rollback_environment`.

## Gates and accounting

- `prepare` creates separate workspaces in AB or BA order and stores initial file hashes and prompt hashes.
- Dry run is the default. A live `run` needs an explicit `--authorize-inference`, a matching independent human review record, an authenticated isolated `CODEX_HOME`, a fresh official quota baseline, the pinned CLI, a verified Alpha source/cache, and unchanged workspace hashes.
- Every Codex invocation uses `--sandbox workspace-write`, `approval_policy="never"`, network access disabled, default plugins disabled, the fixed per-run model, and reasoning `medium`. There is no YOLO flag, permanent config write, retry, or paid API fallback.
- A single campaign-wide OS lock serializes all run IDs. Completed tasks are skipped on resume. A running task recovered after a crash is preserved as interrupted and is never retried automatically.
- Live baseline capture and execution must use the existing `candidate/benchmark-lab/arena-01-state.json`; the runner extends it in place and preserves its pre-existing `observations` schema. Temporary tests use a separate temp ledger. `runner_observations` stores the immutable official baseline, latest checkpoint, and unattributed account-level observations across runs. The fixed internal 53% reference remains separate. No baseline or 20 p.p. budget is granted again per run.
- Rate-limit windows are whole percentages. The runner applies a 1 p.p. rounding margin plus a configurable 0.5 p.p. task reserve, checks the 2/14/4 p.p. phase allocations and the 20 p.p. campaign planning reference, and stops on resets, changed account identity, stale/missing snapshots, external usage, limits, or a reserve breach. The guard is preventive, not a hard quota guarantee.
- Token metrics, quality, elapsed time, tool execution evidence, and global quota movement are reported separately. Quota deltas are marked `shared_account_unattributed` and never described as per-task billing.

## Local qualification

From the P09.7 workspace root:

```powershell
$env:PYTHONPATH = (Resolve-Path '.\candidate\benchmark-lab').Path
python -m unittest discover -s .\candidate\benchmark-lab\arena_runner\tests -v
python -m unittest discover -s .\candidate\benchmark-lab\arena_runner\package_tests -v
python -m unittest discover -s .\candidate\benchmark-lab\controller\tests -v
```

The simulator launches a separate local Python process that emits Codex-shaped JSONL. It never invokes Codex or a model:

```powershell
python -m arena_runner.cli --campaign-root '.\evidence\p098-cli-smoke\campaign' prepare --run-id p098-demo --order AB
python -m arena_runner.cli --campaign-root '.\evidence\p098-cli-smoke\campaign' simulate --run-id p098-demo --scenario normal
```

Scenarios: `normal`, `over-reserve`, `interrupt`, `timeout`, `adapter`, `reset`, `identity`, `external-use`, `quota-missing`, and `incomplete`.

## Preparing an authorized future run

`prepare`, `init-home`, `stage-astra`, `dry-run`, `capture-baseline`, `export-review`, `record-review`, and `authorize` do not start a model turn. Run inference only after all review and budget gates are approved. See the exact PowerShell sequence in `P09.8-REPORT.md`.

To create a review record, obtain an independent review of the frozen task/evaluator bundle. The record must contain:

```json
{
  "run_id": "ARENA-01-CAL-L01-AB-001",
  "prepared_manifest_sha256": "<value from review-digest>",
  "review_status": "complete",
  "reviewer_type": "independent_human",
  "reviewer_id": "<reviewer identity>",
  "decision": "accepted",
  "review_scope_confirmed": true,
  "evaluator_integrity_confirmed": true
}
```

Create it only after reviewing `export-review`'s bundle. The bundle omits adapter IDs/mapping, while noting that route wording can reveal a condition. The record digest binds review to the prepared hashes; the CLI does not authenticate a reviewer's identity. Human review remains an external governance step.

## Private staged marketplace behavior

Codex CLI 0.178.0-alpha.5 was the only `codex` executable found on this host. In an isolated `CODEX_HOME`, registering the Alpha under the production alias `astra-lean-personal` still resolved the existing global 0.8.0 source. The Arena adapter therefore selects a copy of the candidate under the distinct `astra-lean-arena` alias and verifies the exact plugin ID, version, source path, and 46 source/cache file hashes. This avoids ambiguous selection in the experimental run and leaves the user's active marketplace configuration untouched. The production alias conflict itself remains a release blocker until a stable-CLI source migration is qualified.

The adapter refuses live setup unless the executable reports Codex CLI `0.177.4`; the currently installed alpha CLI is recorded as a qualification limitation. Live execution also requires an explicit matching stable model pin in `arena-01-planning.json`; the inherited pins are still null.
