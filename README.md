# Astra Lean (`v0.9.0-alpha.1`) — LLM Workflow Efficiency & A/B Evaluation Harness

> **Status:** Experimental Research & Evaluation Alpha (`0.9.0-alpha.1`).
> Local-first coding workflow, incremental usage telemetry, and A/B benchmark arena for testing whether token-saving strategies actually outperform native LLM agent baselines.

---

## Why Astra Lean Exists

Many "token-saving" prompts and MCP tools claim massive reductions based solely on **synthetic compression ratios** (e.g., shrinking a 1.1 MB log down to 3.7 KB). However, **reducing tool output bytes does not automatically reduce total session tokens or wall-clock latency**—because extra system instructions, MCP schemas, and tool round-trips add their own token and time overhead.

**Astra Lean** was built to answer this empirically:
1. Provide a zero-dependency, local-first evidence retrieval & preprocessing toolkit (`focus.py`, `log_preview.py`, `lean.py`, `run_capture.py`).
2. Track session/thread token usage locally without fabricating missing quota or rate-limit data (`studio/` MCP + HTTP UI + SQLite incremental index).
3. Run reproducible, hash-verified **A/B evaluations** (`benchmark-lab/arena_runner` & `controller`) comparing **Native Baseline** vs. **Direct MCP** vs. **Local Preprocessing**.

---

## Empirical A/B Benchmark Findings

All real-inference benchmarks below were executed against **GPT-6.3 Astra Medium** with strict separation between **execution success**, **quality score**, **synthetic compression**, and **actual session token usage**.

### 1. Synthetic Compression vs. Real Session Tokens
- **Smart Output (Synthetic Log Benchmark):** Compressed a `1,108,912 B` synthetic log to `3,743 B` (**99.66% byte reduction / 296.3×**).
- **Key QA Finding:** Synthetic byte reduction did **not** translate to automatic token savings when exposed as an always-on MCP tool.

### 2. Real A/B Pair Results (5 Valid Pairs)

| Benchmark | Strategy Tested | Native Tokens | Astra Lean Tokens | Token Delta | Duration Delta | Quality (Both Arms) | Winner |
| :--- | :--- | ---: | ---: | ---: | ---: | :---: | :--- |
| **P09.1 AC** | **Local Preprocessing** (context prepared pre-inference) | 183,982 | 144,101 | **−21.68%** | **−22.88%** (`71.6s → 55.2s`) | 10/10 vs 10/10 | **Astra Lean** |
| **P09.1 AB** | **Direct MCP** (model-facing compaction tool) | 145,138 | 164,714 | +13.49% | +15.66% (`58.8s → 68.1s`) | 10/10 vs 10/10 | Native |
| **Piloto 01 (BENCH-01)** | v0.6.0 Skill + Tools | 127,077 | 131,146 | +3.20% | — | 9/9 vs 9/9 | Native |
| **Piloto 01 (BENCH-02)** | v0.6.0 Skill + Tools | 112,055 | 136,808 | +22.09% | — | 9/9 vs 9/9 | Native |
| **ARENA-07** | v0.9.0-alpha.1 Desktop Plugin | 77,459 | 82,602 | +6.64% | +16.23% (`49.0s → 57.0s`) | 10/10 vs 10/10 | Native |

### 3. Architectural Takeaway
- **Always-on MCP / plugin instructions add baseline overhead** (in `ARENA-07`, time-to-first-token increased from `2.319 s` to `5.629 s`, and the agent did not even invoke `log_preview.py` or MCP tools).
- **Targeted Local Preprocessing (`P09.1 AC`)** achieved **21.68% token savings** and **22.88% faster completion** at identical **10/10 quality**.
- **Conclusion:** The highest-leverage architecture is a **Bypass-first Adaptive Router**—zero plugin/tool overhead on routine tasks, invoking local preprocessing only when large logs or targeted symbol extraction justify it.

---

## Repository Structure

```text
astra-lean/
├── plugins/astra-lean/
│   ├── skills/astra-lean/scripts/   # Core CLI: lean.py, focus.py, log_preview.py, run_capture.py, observe.py
│   ├── studio/                      # MCP server (mcp_server.py), HTTP fallback (server.py), SQLite index (ledger_index.py), efficiency.py
│   └── direct/                      # Experimental read-only MCP log tool & quota_probe.py
├── benchmark-lab/
│   ├── arena_runner/                # Hash-verified A/B Arena Runner, adapters, isolated homes, offline simulator & tests
│   └── controller/                  # Benchmark Controller: JSONL capture, session/usage metrics & tests
├── benchmarks/                      # Offline A/B analysis scripts (analyze.py, local_fixture.py)
├── tests/                           # Core unit & integration tests (plugin, Studio, Band, security/traversal guards)
├── docs/                            # Versioned release notes, test logs, and research notes
├── install.py                       # Standalone local installer/uninstaller (no overwrites)
├── LICENSE                          # MIT License
└── THIRD-PARTY-NOTICES.md           # Optional parser toolchain notices
```

---

## Quickstart & Running Offline Tests

All core modules and offline evaluation suites run with **Python 3.10+** standard library only (no API keys or model calls required):

```powershell
# Run core plugin, Studio, Band, and Efficiency unit tests (111 tests, stdlib only)
$env:PYTHONPATH = (Resolve-Path ".\tests").Path
python -m unittest tests.test_band tests.test_capture tests.test_compact_v080 tests.test_current_thread tests.test_direct_v090 tests.test_efficiency tests.test_focus_v060 tests.test_index_v060 tests.test_lean tests.test_native tests.test_p094_studio tests.test_studio tests.test_zero_waste
```

### Core CLI Tools (Local Evidence Retrieval)

```powershell
# Check local environment
python plugins/astra-lean/skills/astra-lean/scripts/lean.py doctor

# Extract Python AST symbol or exact line range from an authorized file
python plugins/astra-lean/skills/astra-lean/scripts/focus.py . path/to/file.py --symbol ClassName.method
python plugins/astra-lean/skills/astra-lean/scripts/focus.py . path/to/file.py --range 10 60

# Compact log preview prioritizing failure patterns while preserving byte limits
python plugins/astra-lean/skills/astra-lean/scripts/log_preview.py path/to/test.log --compact
```

---

## Privacy, Data Integrity & Limitations

- **No fabricated metrics:** When account quota, rate-limit windows, or session fields are missing or ambiguous, the controller and Studio explicitly report `null` / block execution rather than synthesizing estimates.
- **Local-only telemetry:** The Studio SQLite index stores structured event metadata, session UUIDs, and hashed identifiers—never raw source code, message bodies, or shell command text.
- **Experimental status:** Public marketplace distribution is not yet finalized; live Codex CLI `0.177.4` pinning and independent blind human review of `ARENA-07` remain separate release gates.

## Project History

- **Public release:** repository created 2026-12-16.
- **Lineage:** Earlier local versions (v0.3.1 to v0.6.0) exist on the author's machine; this repository starts at v0.9.0-alpha.1. Original dates are not verified.
- **Last verified push:** 2026-12-16. Status: alpha, mixed benchmark results.
- **Development and AI assistance:** Most code was generated with AI coding assistants (including Codex, ChatGPT and Claude) under the owner's direction; some parts were written by the owner. Line-by-line authorship is not claimed. Owner's contribution: requirements, technical direction, domain knowledge, testing, quality evaluation, integration and decisions.
- **Limits:** Experimental; limitations and negative results are kept in the docs.
