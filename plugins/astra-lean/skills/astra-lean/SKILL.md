---
name: astra-lean
description: Explicit opt-in for large logs or exact code retrieval, not routine tasks.
---
Prefer native tools unless these help. Resolve scripts relative to this skill directory:
- Existing non-sensitive log: `python scripts/log_preview.py FILE [FILE...] --compact`.
- Authorized noninteractive verbose command: `python scripts/run_capture.py --log NEW_PRIVATE_FILE -- EXE ARGS`.
- Exact Python symbol: `python scripts/focus.py ROOT FILE --symbol NAME` (or `--range START END`).
Preserve raw evidence, exit status, required tests, security and model effort. Inspect omitted context as needed. Never rerun solely to filter. No profile lookup or settings changes.
