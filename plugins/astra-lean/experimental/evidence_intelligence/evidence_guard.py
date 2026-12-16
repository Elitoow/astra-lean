"""Non-blocking integrity and coverage checks for prepared local log evidence."""
from __future__ import annotations
import hashlib, re, sys
from collections import defaultdict
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
for candidate in (PLUGIN_ROOT / "direct", PLUGIN_ROOT / "skills" / "astra-lean" / "scripts"):
    if str(candidate) not in sys.path: sys.path.insert(0, str(candidate))
from log_preview import DIAG, RECOVERY
from direct_logs import validate as validate_log_paths

HEADER = re.compile(r"^F(?P<index>\d+)=(?P<name>.*): (?P<lines>\d+) lines, (?P<matches>\d+) matches$")
RECORD = re.compile(r"^F(?P<index>\d+):(?P<first>\d+)(?:\.\.(?P<last>\d+) x(?P<count>\d+))? (?P<text>.*)$")
FOOTER = re.compile(r"^Groups shown (?P<shown>\d+)/(?P<total>\d+); omitted groups (?P<omitted>\d+); untracked matching lines (?P<untracked>\d+); long matching lines omitted (?P<long>\d+)\.$")

def _escape_line(value: str) -> str:
    return "".join(c if c.isprintable() or c == "\t" else f"\\u{ord(c):04x}" for c in value)

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""): digest.update(chunk)
    return digest.hexdigest()

def _audit_generated_preview(root: Path, names: list[str], preview: str, manifest: dict) -> dict:
    paths = validate_log_paths(root, names)
    expected = {
        (row["file_index"], row["rendered_text_sha256"]): row
        for row in manifest.get("groups", []) if isinstance(row, dict)
    }
    actual, headers, footer = {}, {}, None
    for line in preview.splitlines():
        header = HEADER.match(line)
        if header:
            headers[int(header.group("index"))] = {
                "name": header.group("name"), "lines": int(header.group("lines")),
                "matches": int(header.group("matches")),
            }
            continue
        record = RECORD.match(line)
        if record:
            file_index = int(record.group("index"))
            rendered = record.group("text")
            key = (file_index, hashlib.sha256(rendered.encode("utf-8")).hexdigest())
            actual[key] = {
                "first_line": int(record.group("first")),
                "last_line": int(record.group("last") or record.group("first")),
                "count": int(record.group("count") or 1),
            }
            continue
        parsed = FOOTER.match(line)
        if parsed:
            footer = {key: int(value) for key, value in parsed.groupdict().items()}

    missing = []
    represented_occurrences = 0
    for key, row in expected.items():
        found = actual.get(key)
        wanted = {"first_line": row["first_line"], "last_line": row["last_line"], "count": row["count"]}
        if found != wanted:
            missing.append({"file": paths[key[0] - 1].name, **wanted})
        else:
            represented_occurrences += row["count"]
    extras = [
        {"file_index": key[0], "first_line": row["first_line"]}
        for key, row in actual.items() if key not in expected
    ]
    header_mismatches = []
    source_hashes, source_changed = {}, []
    for source in manifest.get("sources", []):
        index = source["file_index"]
        path = paths[index - 1]
        expected_name = source["name"]
        if headers.get(index) != {
            "name": expected_name, "lines": source["lines"], "matches": source["matches"]
        }:
            header_mismatches.append(path.name)
        signature = source["signature"]
        current = path.stat()
        actual_signature = {
            "device": current.st_dev, "inode": getattr(current, "st_ino", 0),
            "size": current.st_size, "mtime_ns": current.st_mtime_ns,
        }
        if actual_signature != signature:
            source_changed.append(path.name)
        source_hashes[index] = source["sha256"]
    total_occurrences = manifest.get("matching_occurrences", 0)
    footer_missing = footer is None
    if footer is not None and (
        footer["shown"] != len(actual)
        or footer["total"] != manifest.get("expected_groups")
        or footer["omitted"] > 0
        or footer["untracked"] > 0
        or footer["long"] > 0
    ):
        footer_missing = True
    complete = not (
        missing or extras or header_mismatches or source_changed or footer_missing
        or represented_occurrences != total_occurrences
    )
    coverage = represented_occurrences / total_occurrences if total_occurrences else 1.0
    return {
        "schema_version": 1, "status": "complete" if complete else ("partial" if headers else "inconclusive"),
        "audit_method": "single_pass_preprocessor_manifest_plus_postscan_file_signature",
        "coverage_percent": round(coverage * 100, 4),
        "expected_matching_occurrences": total_occurrences,
        "represented_matching_occurrences": represented_occurrences,
        "expected_groups": manifest.get("expected_groups"),
        "represented_groups": len(actual),
        "missing_evidence": missing, "false_positive_references": extras,
        "header_mismatches": header_mismatches, "source_changed_during_audit": source_changed,
        "footer": footer, "source_sha256_by_file_index": source_hashes,
        "raw_access_preserved": True, "native_queries_blocked": False,
        "next_action": "inspect_originals" if not complete else "continue_with_originals_available",
        "privacy": "No raw log lines are returned in this audit object.",
    }

def audit_preview(root: Path, names: list[str], preview: str, manifest: dict | None = None) -> dict:
    """Verify prepared evidence; use trusted one-pass metadata or independently rescan originals."""
    if manifest is not None:
        return _audit_generated_preview(root, names, preview, manifest)
    paths = validate_log_paths(root, names)
    expected, line_counts, match_counts, source_hashes, headers = {}, {}, {}, {}, {}
    modified_during_scan, total_matches = [], 0
    for index, path in enumerate(paths, 1):
        before = path.stat()
        groups = defaultdict(list)
        digest = hashlib.sha256()
        lines = matches = 0
        with path.open("rb") as stream:
            for line_number, raw in enumerate(stream, 1):
                digest.update(raw)
                try:
                    line = raw.rstrip(b"\r\n").decode("utf-8", errors="strict")
                except UnicodeDecodeError:
                    raise ValueError("source log is not UTF-8; inspect the original directly")
                lines = line_number
                if DIAG.search(line) or RECOVERY.search(line):
                    matches += 1
                    groups[_escape_line(line)].append(line_number)
        after = path.stat()
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns
        ):
            modified_during_scan.append(path.name)
        line_counts[index] = lines
        match_counts[index] = matches
        total_matches += matches
        source_hashes[index] = digest.hexdigest()
        for escaped, locations in groups.items():
            expected[(index, escaped)] = {
                "first": locations[0], "last": locations[-1], "count": len(locations),
                "kind": "error" if "ERROR" in escaped else (
                    "recovery" if RECOVERY.search(escaped) else "diagnostic"
                ),
            }

    actual, footer = {}, None
    for line in preview.splitlines():
        header = HEADER.match(line)
        if header:
            headers[int(header.group("index"))] = {
                "name": header.group("name"), "lines": int(header.group("lines")),
                "matches": int(header.group("matches")),
            }
            continue
        record = RECORD.match(line)
        if record:
            actual[(int(record.group("index")), record.group("text"))] = {
                "first": int(record.group("first")),
                "last": int(record.group("last") or record.group("first")),
                "count": int(record.group("count") or 1),
            }
            continue
        parsed_footer = FOOTER.match(line)
        if parsed_footer:
            footer = {key: int(value) for key, value in parsed_footer.groupdict().items()}

    missing = []
    for (index, text), info in expected.items():
        found = actual.get((index, text))
        if found != {key: info[key] for key in ("first", "last", "count")}:
            missing.append({
                "file": paths[index - 1].name, "first_line": info["first"],
                "last_line": info["last"], "occurrences": info["count"], "kind": info["kind"],
            })
    extras = []
    for (index, text), info in actual.items():
        expected_info = expected.get((index, text))
        if expected_info is None or any(expected_info[k] != info[k] for k in ("first", "last", "count")):
            # Do not echo source text into an audit artifact.
            extras.append({"file_index": index, "first_line": info["first"]})
    mismatches = []
    for index, path in enumerate(paths, 1):
        expected_name = path.name.encode("unicode_escape").decode("ascii")[:64]
        if headers.get(index) != {
            "name": expected_name, "lines": line_counts[index], "matches": match_counts[index]
        }:
            mismatches.append(path.name)

    omitted = footer is None or any(footer[key] > 0 for key in ("omitted", "untracked", "long"))
    represented = sum(
        info["count"] for key, info in expected.items()
        if actual.get(key) == {field: info[field] for field in ("first", "last", "count")}
    )
    coverage = represented / total_matches if total_matches else 1.0
    complete = not (missing or extras or mismatches or modified_during_scan or omitted)
    return {
        "schema_version": 1, "status": "complete" if complete else ("partial" if headers else "inconclusive"),
        "coverage_percent": round(coverage * 100, 4),
        "expected_matching_occurrences": total_matches, "represented_matching_occurrences": represented,
        "expected_groups": len(expected), "represented_groups": len(actual),
        "missing_evidence": missing, "false_positive_references": extras,
        "header_mismatches": mismatches, "source_changed_during_audit": modified_during_scan,
        "footer": footer, "source_sha256_by_file_index": source_hashes,
        "raw_access_preserved": True, "native_queries_blocked": False,
        "next_action": "inspect_originals" if not complete else "continue_with_originals_available",
        "privacy": "No raw log lines are returned in this audit object.",
    }

