"""Log Intelligence reuses the bounded Astra Lean compact_logs implementation."""
from __future__ import annotations
import hashlib, sys
from pathlib import Path
PLUGIN_ROOT=Path(__file__).resolve().parents[2]
if str(PLUGIN_ROOT/"direct") not in sys.path: sys.path.insert(0,str(PLUGIN_ROOT/"direct"))
from direct_logs import validate as validate_log_paths
from log_preview import compact
from .evidence_guard import audit_preview

def prepare(root: Path, names: list[str], max_bytes: int = 2400) -> dict:
    paths = validate_log_paths(root, names)
    before = {path.name: (path.stat().st_size, path.stat().st_mtime_ns) for path in paths}
    preview, manifest = compact(paths, max_bytes, return_manifest=True)
    guard = audit_preview(root, names, preview, manifest)
    after = {path.name: (path.stat().st_size, path.stat().st_mtime_ns) for path in paths}
    changed = before != after
    source_bytes = sum(size for size, _ in before.values())
    useful_evidence = guard["expected_matching_occurrences"] > 0
    ratio_candidate = guard["status"] == "complete" and source_bytes > 0 and len(preview.encode("utf-8")) < source_bytes
    status = "ready" if guard["status"] == "complete" and not changed else "needs_originals"
    return {
        "status": status,
        "context": preview,
        "context_utf8_bytes": len(preview.encode("utf-8")),
        "source_bytes": source_bytes,
        "compact_byte_ratio": round(len(preview.encode("utf-8")) / source_bytes, 6) if source_bytes else None,
        "useful_evidence_present": useful_evidence,
        "smaller_than_sources_in_bytes": ratio_candidate,
        "guard": guard,
        "source_changed_during_prepare": changed,
        "source_sha256": guard["source_sha256_by_file_index"],
        "raw_access_preserved": True,
        "query_blocked": False,
    }

