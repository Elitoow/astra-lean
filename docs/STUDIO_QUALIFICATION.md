# Astra Lean Studio 0.3.0 — qualification

## Verified
- Original 22 unit tests preserved and passing.
- 10 new tests pass: cumulative usage, missing limits, dated limit snapshots, invalid counters, partial records, privacy, profile persistence, discovery, stdio MCP exchange, local HTTP requests and rejected unauthorized requests.
- JavaScript syntax checked with Node.js.
- No Codex runs or paid calls performed.

## Not verified
- Windows launch, actual Codex desktop installation, native MCP Apps rendering and toolbar/sidebar entrypoints.
- Real account quota and real session coverage; samples are synthetic. Rollout schema may vary and fields may be missing. The snapshot reader reads at most the last 8 MiB, lists 30 files across 14 days, and does not estimate billing or subscription consumption.
- Browser end-to-end smoke test attempted but local Chromium refused localhost navigation with ERR_BLOCKED_BY_ADMINISTRATOR. HTTP endpoints were exercised directly by tests. Interactive visual validation remains pending on Windows.
- Profile is an advisory file read by the skill on explicit invocation; it does not unload the plugin, change active tasks, or control model settings. No claim of quality or token savings.
- MCP UI bridge is experimental. Browser companion works independently of host extensions; MCP outputs are returned to the connected host, while the standalone local server performs no external requests. Do not enable MCP if unnecessary.

## References
- https://developers.openai.com/plugins/build/extensions (ChatGPT extension surfaces; Codex compositor support not established)
- https://developers.openai.com/plugins/build/chatgpt-ui (MCP Apps and fallback)
- https://developers.openai.com/plugins/build/plugins (manifest and local packaging)
- https://github.com/openai/codex/issues/14880 (missing rate limits in local rollouts)
- https://github.com/openai/codex/issues/14489 (repeated token snapshots)

Next: open ABRIR-STUDIO.bat on Windows; select a recent session; compare counters with Codex; verify profile persistence and restart; then qualify native MCP rendering separately. No hooks and no modifications to Codex application binaries.
