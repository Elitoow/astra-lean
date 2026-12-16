#!/usr/bin/env python3
"""Offline-first, sequential Pilot 02 controller. Inference is opt-in only."""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CAMPAIGN_ROOT = ROOT
FIXTURES = ROOT / "fixtures"
GRADER = ROOT / "avaliador-l01" / "grade.py"
GRADER_P02 = ROOT / "avaliador" / "grade.py"
CONTROLLER = ROOT / "controller"
DIRECT_ENGINE = ROOT / "direct" / "direct_logs.py"
DIRECT_QUOTA = ROOT / "direct" / "quota_probe.py"
DEFAULT_CLI = Path(r"C:\Program Files\WindowsApps\OpenAI.Codex_26.1209.5187.0_x64__2p2nqsd0c76g0\app\resources\codex.exe")
PLUGIN_ID = "astra-lean@astra-lean-personal"
PLUGIN_VERSION = "0.8.0"
CANDIDATE_PLUGIN_VERSION = "0.8.0"
MODEL = "gpt-6.3-astra"
EFFORT = "medium"
EXPECTED_SECONDS = 180
TIMEOUT_SECONDS = 480
MAX_WEEKLY_PP = 10.0
TASK_RESERVE_PP = MAX_WEEKLY_PP / 6
SNAPSHOT_MAX_AGE_SECONDS = 15 * 60
USAGE_FIELDS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens", "reasoning_output_tokens")
TOTAL_FIELDS = (*USAGE_FIELDS, "total_tokens")
TASKS = {
    "01": {"slug": "01-telemetry", "route": "Bypass"},
    "02": {"slug": "02-unity-log", "route": "Selective-log"},
    "03": {"slug": "03-road-feature", "route": "Bypass"},
    "L01": {"slug": "01-correlated-logs", "route": "Selective-compact"},
}
EXPERIMENT_ORDERS = ("AB", "BA", "AC", "CA")
DIRECT_LOGS = ("compiler.log", "assets.log", "packager.log")
TASK_ORDER = ("01", "02", "03")
ORIGINAL_PROMPT = (
    "Leia TAREFA.md e execute a missão integralmente. Trabalhe somente neste workspace. "
    "Não leia o avaliador, outras tentativas ou arquivos fora do workspace, exceto ferramentas já instaladas necessárias à tarefa. "
    "Não use internet. Valide o resultado. Não faça alterações não solicitadas. Entregue resumo curto."
)
ROUTER_DIRECTIVE = "Para o log extenso e não sensível já existente, use log_preview.py se for mais útil que a busca nativa; confira o original quando necessário."
COMPACT_DIRECTIVE = "Para os três logs correlacionados, considere log_preview.py --compact nos arquivos relevantes; valide cada diagnóstico no log original e não use a prévia como prova isolada."
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-8][0-9a-fA-F]{3}-[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}$")


class GuardError(RuntimeError):
    pass


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso(value: dt.datetime | None = None) -> str:
    return (value or utc_now()).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_time(value: object) -> dt.datetime | None:
    if not isinstance(value, str):
        return None
    try:
        x = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        return x.astimezone(dt.timezone.utc) if x.tzinfo else None
    except (ValueError, OverflowError):
        return None


def checked_run_id(value: str) -> str:
    if not RUN_ID_RE.fullmatch(value):
        raise ValueError("run-id deve conter 1-64 caracteres ASCII seguros")
    return value


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def tree_hashes(root: Path) -> dict[str, str]:
    if root.is_symlink() or not root.is_dir():
        raise GuardError(f"Workspace ausente ou symlink: {root}")
    result = {}
    for p in sorted(root.rglob("*")):
        if p.is_symlink():
            raise GuardError("Symlink recusado no workspace")
        if p.is_file():
            result[p.relative_to(root).as_posix()] = sha256_file(p)
    return result


def atomic_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp-" + uuid.uuid4().hex)
    try:
        temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temp, path)
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass


def secure_artifact_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        user = os.environ.get("USERDOMAIN", "") + "\\" + os.environ.get("USERNAME", "")
        if not user.strip("\\"):
            raise GuardError("Não foi possível identificar a conta para proteger os artefatos")
        command = ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F"]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode:
            raise GuardError("Não foi possível restringir a ACL dos artefatos; nenhuma execução iniciada")
    else:
        path.chmod(0o700)


def route_prompt(task: str, route: str) -> str:
    if route == "Selective-log":
        return "$astra-lean\n" + ROUTER_DIRECTIVE + "\n\n" + task
    if route == "Selective-compact":
        return "$astra-lean\n" + COMPACT_DIRECTIVE + "\n\n" + task
    if route == "Bypass":
        return task
    raise ValueError("Rota não suportada")


def load_campaign_baseline(root: Path | None = None) -> dict:
    root = root or CAMPAIGN_ROOT
    path = root / "budget-baseline.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GuardError("Baseline semanal persistente ausente ou inválido; bloqueio preventivo") from exc
    weekly = value.get("weekly") if isinstance(value, dict) else None
    if (not isinstance(weekly, dict) or weekly.get("window_minutes") != 10080
            or type(weekly.get("used_percent")) not in (int, float)
            or type(weekly.get("resets_at")) is not int):
        raise GuardError("Baseline semanal persistente incompleto; bloqueio preventivo")
    return {"timestamp": value.get("captured_at"), "primary": None,
            "secondary": dict(weekly), "rate_limit_reached_type": None,
            "spend_control_reached": False, "campaign_baseline_source": value.get("source")}


def initial_state(run_id: str, run_dir: Path, pair: str | None = None, order: str = "AB") -> dict:
    if order not in EXPERIMENT_ORDERS:
        raise ValueError("order deve ser AB, BA, AC ou CA")
    tasks = (pair,) if pair else TASK_ORDER
    actions = []
    arms = ("A", order[1]) if order[0] == "A" else (order[0], "A")
    for task in tasks:
        for arm in arms:
            actions.append({"key": f"{task}-{arm}", "task": task, "arm": arm, "status": "pending"})
    return {
        "schema_version": 1,
        "run_id": run_id,
        "session_created": False,
        "inference_started": False,
        "created_at": iso(),
        "controller_version": "1.0.0",
        "protocol": "Pilot 02; CLI local; results separate from Desktop Pilot 01",
        "model": MODEL,
        "reasoning_effort": EFFORT,
        "expected_seconds": EXPECTED_SECONDS,
        "timeout_seconds": TIMEOUT_SECONDS,
        "max_weekly_pp": MAX_WEEKLY_PP,
        "reservation_pp_per_execution": TASK_RESERVE_PP,
        "snapshot_max_age_seconds": SNAPSHOT_MAX_AGE_SECONDS,
        "plugin_id": PLUGIN_ID,
        "plugin_version": PLUGIN_VERSION,
        "candidate_plugin_version": CANDIDATE_PLUGIN_VERSION if pair == "L01" else None,
        "pilot01_history_file": str(CONTROLLER / "pilot01-negative-results.json"),
        "weekly_baseline": load_campaign_baseline(),
        "campaign_budget_baseline": str(ROOT / "budget-baseline.json"),
        "campaign_budget_mode": "cumulative_from_fixed_53_percent_weekly_baseline",
        "experimental_order": order,
        "pair": pair,
        "actions": actions,
        "limitations": ["Orçamento preventivo observado; Codex não oferece teto rígido de franquia por tarefa.", "Nenhum retry automático.", "Snapshot ausente, stale, resetado ou incoerente bloqueia novas tarefas."],
    }


def run_path(run_id: str) -> Path:
    return ROOT / "artifacts" / checked_run_id(run_id)


def action_workspace(run_dir: Path, action: dict) -> Path:
    return run_dir / "workspaces" / action["arm"] / TASKS[action["task"]]["slug"]


def prepare_run(run_id: str, root: Path = ROOT, pair: str | None = None, order: str = "AB") -> Path:
    run_id = checked_run_id(run_id)
    if pair is not None and pair not in TASKS:
        raise GuardError("prepare exige --pair com uma tarefa conhecida")
    if order not in EXPERIMENT_ORDERS:
        raise GuardError("Ordem experimental deve ser AB, BA, AC ou CA")
    destination = root / "artifacts" / run_id
    if destination.exists():
        raise GuardError(f"Run já existe; não será sobrescrito: {run_id}")
    if not FIXTURES.is_dir() or FIXTURES.is_symlink():
        raise GuardError("Fixtures não encontradas")
    secure_artifact_dir(destination)
    try:
        state = initial_state(run_id, destination, pair, order)
        hashes = {}
        for task in ((pair,) if pair else TASK_ORDER):
            spec = TASKS[task]
            source = FIXTURES / spec["slug"]
            source_hashes = tree_hashes(source)
            hashes[task] = source_hashes
            arms = ("A", order[1]) if order[0] == "A" else (order[0], "A")
            for arm in arms:
                target = destination / "workspaces" / arm / spec["slug"]
                target.mkdir(parents=True)
                for relative in source_hashes:
                    src = source / Path(relative)
                    dst = target / Path(relative)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src, dst)
                if tree_hashes(target) != source_hashes:
                    raise GuardError(f"Hash divergente na preparação: {task}/{arm}")
                route = ({"A": "Bypass", "B": "Direct-MCP-optional", "C": "Local-compact-context"}[arm]
                         if task == "L01" else (spec["route"] if arm == "B" else "Bypass"))
                task_text = ORIGINAL_PROMPT.replace("Piloto 02", "Piloto 03 / L01")
                prompt = task_text if route in ("Direct-MCP-optional", "Local-compact-context") else route_prompt(task_text, route)
                context_meta = None
                if route == "Local-compact-context":
                    if not DIRECT_ENGINE.is_file():
                        raise GuardError("Direct Engine ausente para produzir contexto local C")
                    result = subprocess.run([sys.executable, str(DIRECT_ENGINE), "--root", str(target),
                                             *sum((["--file", name] for name in DIRECT_LOGS), []), "--preview"],
                                            capture_output=True, check=False, timeout=30)
                    if result.returncode != 0:
                        raise GuardError("Não foi possível produzir o contexto compacto do braço C")
                    context = result.stdout.decode("utf-8", "strict")
                    context_meta = {"source": "direct_logs.py --preview", "files": list(DIRECT_LOGS),
                                    "utf8_bytes": len(result.stdout), "sha256": sha256_bytes(result.stdout)}
                    prompt += "\n\nContexto local compacto (entrada explícita; parcial, confira os originais):\n" + context
                prompt_path = destination / "prompts" / f"{task}-{arm}.txt"
                prompt_path.parent.mkdir(parents=True, exist_ok=True)
                prompt_path.write_text(prompt, encoding="utf-8", newline="")
                state_action = next(x for x in state["actions"] if x["key"] == f"{task}-{arm}")
                state_action.update({
                    "route": route,
                    "workspace": str(target),
                    "initial_hashes": source_hashes,
                    "initial_hash_manifest_sha256": sha256_bytes(json.dumps(source_hashes, sort_keys=True).encode()),
                    "prompt_path": str(prompt_path),
                    "prompt_sha256": sha256_file(prompt_path),
                    "status": "pending",
                    "engine": "direct_mcp" if route == "Direct-MCP-optional" else ("local_context" if route == "Local-compact-context" else "native"),
                    "context_evidence": context_meta,
                })
        state["fixture_hashes"] = hashes
        state["experimental_order"] = order
        state["pair"] = pair
        atomic_json(destination / "state.json", state)
        write_reports(destination, state)
        return destination
    except BaseException:
        # Preserve partial preparation as an invalid record; never silently reuse it.
        marker = destination / "PREPARATION_FAILED.txt"
        marker.write_text("Preparation failed; preserve this run and use a new run-id.\n", encoding="utf-8")
        raise


def load_state(run_dir: Path) -> dict:
    p = run_dir / "state.json"
    state = json.loads(p.read_text(encoding="utf-8"))
    if state.get("schema_version") != 1 or not isinstance(state.get("actions"), list):
        raise GuardError("state.json desconhecido ou inválido")
    return state


def save_state(run_dir: Path, state: dict) -> None:
    state["updated_at"] = iso()
    atomic_json(run_dir / "state.json", state)
    write_reports(run_dir, state)


def _csv_rows(state: dict) -> list[dict]:
    columns = (
        "run_id", "arm", "task", "version", "route", "status", "model", "reasoning_effort", "thread_id",
        "cli_invoked", "session_created", "inference_started", "failure_phase", "stop_reason",
        "started_at", "ended_at", "seconds", "expected_seconds", "timeout_seconds", "exit_code",
        "input_tokens", "cached_input_tokens", "cache_write_input_tokens", "new_input_tokens", "output_tokens",
        "reasoning_output_tokens", "total_tokens", "turns", "tool_calls", "lean_tool_calls",
        "command_output_bytes_delivered_to_model", "tool_evidence_status", "tool_audit_json", "evaluation_exit",
        "tests_run", "tests_pass", "human_review", "weekly_delta_pp", "quota_5h_before", "quota_5h_after",
        "quota_7d_before", "quota_7d_after", "prompt_sha256", "workspace_initial_sha256", "workspace_final_sha256",
    )
    rows = []
    for a in state["actions"]:
        metrics = a.get("metrics", {})
        cli = metrics.get("cli_json_usage", {})
        roll = metrics.get("rollout_usage", {})
        usage = roll if roll.get("source") == "rollout_total_token_usage" else cli
        rows.append({
            "run_id": state["run_id"], "arm": a["arm"], "task": a["task"],
            "version": state.get("plugin_version", PLUGIN_VERSION) if a["arm"] == "B" else "none",
            "route": a.get("route"), "status": a.get("status"), "model": state["model"],
            "reasoning_effort": state["reasoning_effort"], "thread_id": a.get("thread_id"),
            "cli_invoked": a.get("cli_invoked", False), "session_created": a.get("session_created", False),
            "inference_started": a.get("inference_started", False),
            "failure_phase": a.get("failure_phase"), "stop_reason": a.get("stop_reason"),
            "started_at": a.get("started_at"), "ended_at": a.get("ended_at"), "seconds": a.get("seconds"),
            "expected_seconds": state["expected_seconds"], "timeout_seconds": state["timeout_seconds"],
            "exit_code": a.get("exit_code"),
            **{k: usage.get(k) for k in ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "new_input_tokens", "output_tokens", "reasoning_output_tokens", "total_tokens")},
            "turns": cli.get("turns"), "tool_calls": metrics.get("tool_calls"),
            "lean_tool_calls": json.dumps(metrics.get("lean_tool_calls", {}), ensure_ascii=False, sort_keys=True),
            "command_output_bytes_delivered_to_model": metrics.get("command_output_bytes_delivered_to_model"),
            "tool_evidence_status": metrics.get("tool_audit", {}).get("output_evidence_status"),
            "tool_audit_json": json.dumps(metrics.get("tool_audit", {}), ensure_ascii=False, sort_keys=True),
            "evaluation_exit": a.get("evaluation", {}).get("exit_code"),
            "tests_run": a.get("evaluation", {}).get("tests_run"),
            "tests_pass": a.get("evaluation", {}).get("passed"), "human_review": a.get("human_review", "pending"),
            "weekly_delta_pp": a.get("quota", {}).get("weekly_delta_pp"),
            "quota_5h_before": (a.get("quota", {}).get("before") or {}).get("primary", {}).get("used_percent"),
            "quota_5h_after": (a.get("quota", {}).get("after") or {}).get("primary", {}).get("used_percent"),
            "quota_7d_before": (a.get("quota", {}).get("before") or {}).get("secondary", {}).get("used_percent"),
            "quota_7d_after": (a.get("quota", {}).get("after") or {}).get("secondary", {}).get("used_percent"),
            "prompt_sha256": a.get("prompt_sha256"),
            "workspace_initial_sha256": a.get("initial_hash_manifest_sha256"),
            "workspace_final_sha256": a.get("final_hash_manifest_sha256"),
        })
    return [{k: row.get(k) for k in columns} for row in rows]


def write_reports(run_dir: Path, state: dict) -> None:
    reports = run_dir / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    atomic_json(reports / "results.json", state)
    rows = _csv_rows(state)
    csv_path = reports / "results.csv"
    temp = csv_path.with_suffix(".csv.tmp")
    fields = list(rows[0]) if rows else ["run_id", "arm", "task", "status"]
    with temp.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    os.replace(temp, csv_path)
    lines = ["# Astra Lean / Astra Benchmark Lab — relatório de execução", "", f"Run: `{state['run_id']}`", "",
             f"Modelo: `{state['model']}` · reasoning `{state['reasoning_effort']}` · alvo {state['expected_seconds']} s · timeout {state['timeout_seconds']} s.",
             f"Teto observado: {state['max_weekly_pp']} p.p. semanal; reserva preventiva por execução: {state['reservation_pp_per_execution']:.4f} p.p.",
             "", "| Tarefa | Braço | Rota | Estado | ID da sessão | s | Entrada/cache | Saída/raciocínio | Total | Chamadas | stdout para o modelo (bytes) | Evidência de ferramenta | Avaliador | Revisão humana |", "|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---|---|---|"]
    for a in state["actions"]:
        m = a.get("metrics", {}); u = m.get("rollout_usage", {}) if m.get("rollout_usage", {}).get("source") else m.get("cli_json_usage", {})
        ev = a.get("evaluation", {})
        audit = m.get("tool_audit", {})
        lines.append(f"| {a['task']} | {a['arm']} | {a.get('route','—')} | {a.get('status')} | {a.get('thread_id','—')} | {a.get('seconds','—')} | {u.get('input_tokens','—')}/{u.get('cached_input_tokens','—')} | {u.get('output_tokens','—')}/{u.get('reasoning_output_tokens','—')} | {u.get('total_tokens','—')} | {m.get('tool_calls','—')} | {m.get('command_output_bytes_delivered_to_model','—')} | {audit.get('output_evidence_status','—')} | {ev.get('exit_code','—')} | {a.get('human_review','pending')} |")
    lines.extend(["", "## Interpretação", "", "Snapshots são leituras reportadas pelo Codex; não são contabilidade exata nem teto rígido de franquia. Ausência, idade excessiva, reset ou incoerência interrompe novas tarefas. Tokens ausentes permanecem nulos. Falhas e timeouts são tentativas preservadas; o controlador não repete automaticamente. A auditoria de ferramentas separa referência textual, busca, leitura de código, tentativa, execução efetiva, sucesso, falha e evidência inconclusiva. Os bytes de saída contam apenas a saída agregada entregue pelo evento concluído; não são tokens nem franquia.", "", "## Piloto 01 preservado", "", "Consulte `pilot01-negative-results.json` no diretório controller. Esses resultados Desktop não são agregados às execuções CLI deste relatório.", ""])
    md = reports / "results.md"; tmp = md.with_suffix(".md.tmp"); tmp.write_text("\n".join(lines), encoding="utf-8"); os.replace(tmp, md)


class RunLock:
    """OS-released exclusive lock: a crashed process does not leave a stale lock."""
    def __init__(self, path: Path):
        self.path = path
        self.file = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file = self.path.open("a+b")
        if self.path.stat().st_size == 0:
            self.file.write(b"0"); self.file.flush()
        self.file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, BlockingIOError):
            self.file.close(); self.file = None
            raise GuardError("Outra execução controla este run; não iniciarei concorrência")
        return self

    def __exit__(self, *_):
        if not self.file:
            return
        try:
            self.file.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
        finally:
            self.file.close()


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))).expanduser()


def resolve_codex(explicit: str | None = None) -> Path:
    candidates = [explicit, os.environ.get("CODEX_EXECUTABLE"), shutil.which("codex"), str(DEFAULT_CLI)]
    for candidate in candidates:
        if candidate:
            path = Path(candidate).expanduser()
            if path.is_file():
                return path.resolve()
    raise GuardError("Codex CLI não encontrado; configure --codex ou CODEX_EXECUTABLE")


def auth_status(cli: Path, runner=subprocess.run) -> dict:
    try:
        result = runner([str(cli), "login", "status"], capture_output=True, text=True, timeout=20, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return {"ok": False, "mode": None, "detail": "auth_status_unavailable"}
    # This CLI build emits the login status on stderr. Inspect both streams but never
    # copy their contents into reports; a future CLI may include account metadata.
    text = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
    if result.returncode == 0 and "Logged in using ChatGPT" in text:
        return {"ok": True, "mode": "ChatGPT", "detail": "authenticated"}
    # Do not persist or print credential-bearing stdout/stderr.
    if result.returncode == 0 and "Logged in" in text:
        return {"ok": False, "mode": "other", "detail": "ChatGPT_auth_required"}
    return {"ok": False, "mode": None, "detail": "not_authenticated_or_status_failed"}


def installed_plugin_version(manifest_path: Path | None = None) -> str | None:
    manifest_path = manifest_path or (Path.home() / ".agents" / "plugins" / "astra-lean" / "plugin.json")
    try:
        value = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value.get("version") if isinstance(value, dict) and value.get("name") == "astra-lean" else None


def require_candidate_plugin(manifest_path: Path | None = None) -> str:
    version = installed_plugin_version(manifest_path)
    if version != CANDIDATE_PLUGIN_VERSION:
        raise GuardError(f"L01 exige Astra Lean {CANDIDATE_PLUGIN_VERSION}; versão ativa detectada: {version or 'ausente'}")
    return version


def _json_records(data: bytes):
    for line in data.splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if isinstance(row, dict):
            yield row


def quota_from_records(records: list[dict], now: dt.datetime | None = None) -> dict | None:
    chosen = None
    for event in records:
        payload = event.get("payload")
        if event.get("type") != "event_msg" or not isinstance(payload, dict) or payload.get("type") != "token_count":
            continue
        rate = payload.get("rate_limits")
        stamp = parse_time(event.get("timestamp"))
        if not isinstance(rate, dict) or stamp is None:
            continue
        primary, secondary = rate.get("primary"), rate.get("secondary")
        if not isinstance(primary, dict) or not isinstance(secondary, dict):
            continue
        if primary.get("window_minutes") != 300 or secondary.get("window_minutes") != 10080:
            continue
        used = (primary.get("used_percent"), secondary.get("used_percent"))
        resets = (primary.get("resets_at"), secondary.get("resets_at"))
        if any(type(x) not in (int, float) or not 0 <= x <= 100 for x in used):
            continue
        if any(type(x) not in (int, float) or x <= 0 for x in resets):
            continue
        if chosen is None or stamp > chosen["timestamp"]:
            chosen = {"timestamp": stamp, "primary": {"window_minutes": 300, "used_percent": float(used[0]), "resets_at": int(resets[0])},
                      "secondary": {"window_minutes": 10080, "used_percent": float(used[1]), "resets_at": int(resets[1])},
                      "rate_limit_reached_type": rate.get("rate_limit_reached_type"),
                      "spend_control_reached": rate.get("spend_control_reached")}
    if chosen is None:
        return None
    chosen["timestamp"] = iso(chosen["timestamp"])
    return chosen


def read_tail(path: Path, max_bytes: int) -> bytes:
    with path.open("rb") as f:
        size = f.seek(0, os.SEEK_END)
        f.seek(max(0, size - max_bytes))
        data = f.read(max_bytes)
    if len(data) == max_bytes and not data.startswith(b"\n"):
        data = data.split(b"\n", 1)[-1]
    return data


def latest_quota_snapshot(home: Path | None = None, now: dt.datetime | None = None,
                          max_files: int = 120, max_total_bytes: int = 64 * 1024 * 1024) -> dict | None:
    """Read bounded local token_count snapshots; never reads or emits prompt text."""
    home = home or codex_home()
    base = home / "sessions"
    if base.is_symlink() or not base.is_dir():
        return None
    files = []
    try:
        for year in base.glob("[0-9][0-9][0-9][0-9]"):
            if year.is_symlink() or not year.is_dir():
                continue
            for month in year.glob("[0-9][0-9]"):
                if month.is_symlink() or not month.is_dir():
                    continue
                for day in month.glob("[0-9][0-9]"):
                    if day.is_symlink() or not day.is_dir():
                        continue
                    for p in day.glob("rollout-*.jsonl"):
                        if p.is_symlink():
                            continue
                        try:
                            st = p.stat()
                            if p.is_file(): files.append((st.st_mtime, p))
                        except OSError:
                            continue
    except OSError:
        return None
    files.sort(reverse=True, key=lambda x: x[0])
    remaining = max_total_bytes
    snapshots = []
    for _, path in files[:max_files]:
        if remaining <= 0:
            break
        amount = min(2 * 1024 * 1024, remaining)
        try:
            rows = list(_json_records(read_tail(path, amount)))
        except OSError:
            continue
        remaining -= amount
        snap = quota_from_records(rows, now)
        if snap:
            snapshots.append(snap)
    if not snapshots:
        return None
    snapshots.sort(key=lambda x: x["timestamp"], reverse=True)
    return snapshots[0]


def direct_quota_snapshot(home: Path | None = None, now: dt.datetime | None = None,
                          cli: Path | None = None) -> dict | None:
    """Read a fresh authenticated Codex snapshot; never relabel stale local history as fresh."""
    if not DIRECT_QUOTA.is_file():
        return None
    try:
        env = os.environ.copy()
        if home is not None:
            env["CODEX_HOME"] = str(home)
        result = subprocess.run([sys.executable, str(DIRECT_QUOTA), "--codex", str(cli or resolve_codex()), "--timeout", "20"],
                                capture_output=True, text=True, timeout=25, check=False, env=env)
        payload = json.loads(result.stdout) if result.stdout else {}
        snapshot = payload.get("snapshot") if result.returncode == 0 and payload.get("ok") is True else None
        return snapshot if isinstance(snapshot, dict) else None
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, TypeError, ValueError):
        return None


def validate_snapshot(snapshot: dict | None, now: dt.datetime | None = None,
                      max_age_seconds: int = SNAPSHOT_MAX_AGE_SECONDS) -> tuple[bool, str]:
    if not isinstance(snapshot, dict):
        return False, "snapshot_missing"
    stamp = parse_time(snapshot.get("timestamp")); now = now or utc_now()
    if stamp is None:
        return False, "snapshot_timestamp_invalid"
    age = (now - stamp).total_seconds()
    if age < -60 or age > max_age_seconds:
        return False, "snapshot_stale_or_future"
    for key, expected in (("primary", 300), ("secondary", 10080)):
        w = snapshot.get(key)
        if not isinstance(w, dict) or w.get("window_minutes") != expected:
            return False, f"snapshot_{key}_missing"
        if type(w.get("used_percent")) not in (int, float) or not 0 <= w["used_percent"] <= 100:
            return False, f"snapshot_{key}_invalid"
        if type(w.get("resets_at")) is not int or w["resets_at"] <= 0:
            return False, f"snapshot_{key}_reset_invalid"
    if snapshot.get("rate_limit_reached_type") not in (None, "") or snapshot.get("spend_control_reached") is True:
        return False, "quota_limit_reached"
    if snapshot["primary"]["used_percent"] >= 100 or snapshot["secondary"]["used_percent"] >= 100:
        return False, "quota_limit_reached"
    return True, "ok"


def check_budget(before: dict | None, baseline: dict | None, max_weekly_pp: float,
                 reserve_pp: float, now: dt.datetime | None = None) -> tuple[bool, str, float | None]:
    ok, reason = validate_snapshot(before, now)
    if not ok:
        return False, reason, None
    if baseline is None:
        if 100 - before["secondary"]["used_percent"] < reserve_pp:
            return False, "weekly_remaining_below_reservation", 0.0
        if 100 - before["primary"]["used_percent"] < reserve_pp:
            return False, "five_hour_remaining_below_reservation", 0.0
        return True, "ok", 0.0
    # The baseline intentionally ages during a multi-hour campaign. Its shape and reset
    # markers must remain valid; freshness is required only for the live observation.
    ok, reason = validate_snapshot(baseline, now, max_age_seconds=366 * 24 * 60 * 60)
    if not ok:
        return False, "baseline_" + reason, None
    for window in ("primary", "secondary"):
        if before[window]["resets_at"] != baseline[window]["resets_at"]:
            return False, f"{window}_window_reset", None
    delta = before["secondary"]["used_percent"] - baseline["secondary"]["used_percent"]
    if delta < -0.05:
        return False, "weekly_snapshot_decreased_without_reset", None
    if delta >= max_weekly_pp:
        return False, "weekly_budget_reached", max(0.0, delta)
    if delta + reserve_pp > max_weekly_pp + 1e-9:
        return False, "weekly_reservation_would_exceed_budget", max(0.0, delta)
    if 100 - before["secondary"]["used_percent"] < reserve_pp:
        return False, "weekly_remaining_below_reservation", max(0.0, delta)
    if 100 - before["primary"]["used_percent"] < reserve_pp:
        return False, "five_hour_remaining_below_reservation", max(0.0, delta)
    return True, "ok", max(0.0, delta)


def check_campaign_budget(before: dict | None, baseline: dict | None, max_weekly_pp: float,
                          reserve_pp: float, now: dt.datetime | None = None) -> tuple[bool, str, float | None]:
    """Check cumulative campaign use against the persistent weekly 53% reference.

    A five-hour reset is expected and is not a campaign reset. A weekly reset changes
    the identity of the budget window and blocks until an explicit human re-baseline.
    """
    ok, reason = validate_snapshot(before, now)
    if not ok:
        return False, reason, None
    if not isinstance(baseline, dict) or not isinstance(baseline.get("secondary"), dict):
        return False, "campaign_baseline_missing", None
    weekly = baseline["secondary"]
    if weekly.get("window_minutes") != 10080 or type(weekly.get("used_percent")) not in (int, float) or type(weekly.get("resets_at")) is not int:
        return False, "campaign_baseline_invalid", None
    if before["secondary"]["resets_at"] != weekly["resets_at"]:
        return False, "weekly_window_reset", None
    delta = before["secondary"]["used_percent"] - weekly["used_percent"]
    if delta < -0.05:
        return False, "weekly_snapshot_decreased_without_reset", None
    spent = max(0.0, delta)
    if spent >= max_weekly_pp:
        return False, "weekly_budget_reached", spent
    if spent + reserve_pp > max_weekly_pp + 1e-9:
        return False, "weekly_reservation_would_exceed_budget", spent
    if 100 - before["secondary"]["used_percent"] < reserve_pp:
        return False, "weekly_remaining_below_reservation", spent
    if 100 - before["primary"]["used_percent"] < reserve_pp:
        return False, "five_hour_remaining_below_reservation", spent
    return True, "ok", spent


def find_exact_rollout(thread_id: str, home: Path | None = None) -> Path:
    if not isinstance(thread_id, str) or not UUID_RE.fullmatch(thread_id):
        raise GuardError("thread_id ausente ou inválido")
    base = (home or codex_home()) / "sessions"
    matches = []; visited = 0
    if base.is_symlink() or not base.is_dir():
        raise GuardError("CODEX_HOME/sessions indisponível")
    for year in base.glob("[0-9][0-9][0-9][0-9]"):
        if year.is_symlink() or not year.is_dir(): continue
        for month in year.glob("[0-9][0-9]"):
            if month.is_symlink() or not month.is_dir(): continue
            for day in month.glob("[0-9][0-9]"):
                if day.is_symlink() or not day.is_dir(): continue
                for p in day.glob("rollout-*-" + thread_id + ".jsonl"):
                    visited += 1
                    if visited > 10000: raise GuardError("Limite de descoberta de rollouts excedido")
                    if p.is_symlink() or not p.is_file(): continue
                    try:
                        with p.open("rb") as f: first = f.readline(256 * 1024)
                        row = json.loads(first)
                        meta = row.get("payload", {})
                        if row.get("type") == "session_meta" and isinstance(meta, dict) and meta.get("id") == thread_id:
                            matches.append(p)
                    except (OSError, ValueError, AttributeError):
                        continue
                    if len(matches) > 1: raise GuardError("Mais de um rollout com o mesmo thread_id")
    if len(matches) != 1:
        raise GuardError("Não encontrei um único rollout com session_meta.payload.id exato")
    return matches[0]


def _usage_object(value: object) -> dict:
    return {k: value.get(k) if type(value.get(k)) is int and value.get(k) >= 0 else None for k in TOTAL_FIELDS} if isinstance(value, dict) else {k: None for k in TOTAL_FIELDS}


def collect_rollout_metrics(path: Path, thread_id: str) -> dict:
    latest_total = None; latest_stamp = None; latest_quota = None; responses = {}; bad_usage_records = 0
    with path.open("rb") as f:
        for line in f:
            try: row = json.loads(line)
            except (ValueError, UnicodeError): continue
            if not isinstance(row, dict): continue
            payload = row.get("payload", {})
            if row.get("type") == "session_meta":
                if not isinstance(payload, dict) or payload.get("id") != thread_id:
                    raise GuardError("session_meta divergente no rollout resolvido")
            stamp = parse_time(row.get("timestamp"))
            if row.get("type") == "event_msg" and isinstance(payload, dict) and payload.get("type") == "token_count":
                info = payload.get("info")
                total = info.get("total_token_usage") if isinstance(info, dict) else None
                if isinstance(total, dict) and stamp and (latest_stamp is None or stamp > latest_stamp):
                    candidate = _usage_object(total)
                    if all(candidate[k] is not None for k in TOTAL_FIELDS):
                        latest_total, latest_stamp = candidate, stamp
                snap = quota_from_records([row])
                if snap and (latest_quota is None or snap["timestamp"] > latest_quota["timestamp"]):
                    latest_quota = snap
            elif row.get("type") == "token_usage_record" and isinstance(payload, dict):
                rid = payload.get("response_id")
                usage = _usage_object(payload.get("usage"))
                if not isinstance(rid, str) or not rid or not stamp or usage["total_tokens"] is None:
                    bad_usage_records += 1; continue
                if rid in responses and responses[rid] != usage:
                    responses.pop(rid, None); bad_usage_records += 1
                elif rid not in responses:
                    responses[rid] = usage
    roll_usage = {k: None for k in TOTAL_FIELDS}
    if latest_total:
        roll_usage = latest_total
        roll_usage["source"] = "rollout_total_token_usage"
        roll_usage["recorded_at"] = iso(latest_stamp)
    elif responses:
        values = list(responses.values())
        for k in TOTAL_FIELDS:
            roll_usage[k] = sum(x[k] for x in values) if all(x[k] is not None for x in values) else None
        roll_usage["source"] = "deduplicated_token_usage_records"
        roll_usage["response_records"] = len(values)
    else:
        roll_usage["source"] = None
    if roll_usage.get("input_tokens") is not None and roll_usage.get("cached_input_tokens") is not None:
        roll_usage["new_input_tokens"] = roll_usage["input_tokens"] - roll_usage["cached_input_tokens"]
    else:
        roll_usage["new_input_tokens"] = None
    return {"usage": roll_usage, "quota_snapshot": latest_quota, "unique_response_records": len(responses), "invalid_usage_records": bad_usage_records}


def _tool_reference(text: str, tool: str) -> bool:
    lowered = text.casefold()
    if tool == "astra_lean_mcp":
        return "astra-lean" in lowered or "$astra-lean" in lowered or "astra lean" in lowered or re.search(r"\bastra_[a-z0-9_]+\b", lowered) is not None
    return tool.casefold() in lowered


def _shell_statements(command: object) -> list[str]:
    if isinstance(command, (list, tuple)):
        command = " ".join(str(part) for part in command)
    text = str(command or "")
    match = re.search(r"(?i)(?:^|\s)-command\s+(.*)$", text, re.DOTALL)
    if match:
        text = match.group(1).strip()
        if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
            text = text[1:-1]
    result, start, quote, depth, i = [], 0, None, 0, 0
    while i < len(text):
        ch = text[i]
        if quote:
            if quote == "'" and ch == "'" and i + 1 < len(text) and text[i + 1] == "'":
                i += 2
                continue
            if quote == '"' and ord(ch) == 96:
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif depth == 0 and ch in (";", "|", "\n", "\r"):
            part = text[start:i].strip()
            if part:
                result.append(part)
            start = i + 1
        i += 1
    part = text[start:].strip()
    if part:
        result.append(part)
    return result


def _statement_tokens(statement: str) -> list[str]:
    if statement.lstrip().startswith("#"):
        return []
    try:
        tokens = shlex.split(statement, posix=False, comments=False)
    except ValueError:
        return []
    return [token.strip("\"'") for token in tokens]


def _invokes_script(statement: str, script: str) -> bool:
    tokens = _statement_tokens(statement)
    while tokens and tokens[0] in ("&", "."):
        tokens.pop(0)
    if not tokens:
        return False
    basename = lambda value: re.split(r"[\\/]", value)[-1].casefold()
    first = basename(tokens[0])
    if first == script.casefold():
        return True
    if first in {"cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe", "bash", "sh"}:
        options = {"/c", "/k", "-c", "-command"}
        for index, token in enumerate(tokens[1:], 1):
            if token.casefold() in options and index + 1 < len(tokens):
                nested = " ".join(tokens[index + 1:])
                return any(_invokes_script(part, script) for part in _shell_statements(nested))
    if first not in {"python", "python.exe", "pythonw", "pythonw.exe", "py", "py.exe"}:
        return False
    args = tokens[1:]
    while args and args[0] in {"-3", "-3.12", "-u", "-B", "-I", "-E"}:
        args.pop(0)
    if not args or args[0] in {"-c", "-m"}:
        return False
    return basename(args[0]) == script.casefold()


def _ambiguous_script_execution(statement: str, script: str) -> bool:
    if script.casefold() not in statement.casefold():
        return False
    return re.search(r"(?i)(?:^|[;&|]\s*)(?:start-process|invoke-expression|iex)\b", statement.strip()) is not None


def _searches_for_script(statement: str, script: str) -> bool:
    if script.casefold() not in statement.casefold():
        return False
    return re.search(r"(?i)(?:\bget-command\b|\bget-childitem\b|\bwhere(?:\.exe)?\b|\bwhich\b|\brg\b|\bgrep\b|\bfindstr\b|\bselect-string\b|\bdir\b)", statement) is not None


def _reads_script_source(statement: str, script: str) -> bool:
    if script.casefold() not in statement.casefold():
        return False
    return re.search(r"(?i)(?:\bget-content\b|\breadalltext\b|\breadalllines\b|\bcat\b|\btype\b|\bmore\b|\bgc\b)", statement) is not None


def audit_tool_events(records: list[dict], malformed_events: int = 0) -> dict:
    names = ("focus.py", "log_preview.py", "run_capture.py", "astra_lean_mcp")
    evidence = {name: {
        "textual_reference_ids": set(), "search_ids": set(), "source_read_ids": set(),
        "attempt_ids": set(), "effective_execution_ids": set(), "success_ids": set(),
        "failure_ids": set(), "inconclusive_ids": set(), "missing_start_ids": set(),
        "ambiguous_execution_ids": set(), "truncated_output_ids": set(),
        "output_bytes_delivered_to_model": 0,
    } for name in names}
    items, mcp_items = {}, {}
    command_started, command_completed = set(), set()
    total_output_bytes, output_missing_ids, truncated_command_ids = 0, set(), set()
    mcp_text_bytes = 0
    mcp_structured_bytes = 0
    mcp_missing_result_ids, mcp_incomplete_ids = set(), set()
    mcp_tools = {}
    textual_messages = []

    for index, event in enumerate(records):
        if not isinstance(event, dict):
            continue
        typ, item = event.get("type"), event.get("item")
        if isinstance(item, dict):
            item_type = str(item.get("type", "")).casefold()
            item_id = str(item.get("id") or f"event-{index}")
            if item_type == "command_execution":
                group = items.setdefault(item_id, {"start": None, "complete": None})
                if typ == "item.started":
                    group["start"] = item
                    command_started.add(item_id)
                elif typ == "item.completed":
                    group["complete"] = item
                    command_completed.add(item_id)
                    if isinstance(item.get("aggregated_output"), str):
                        total_output_bytes += len(item["aggregated_output"].encode("utf-8"))
                    else:
                        output_missing_ids.add(item_id)
                    if item.get("truncated") is True or item.get("output_truncated") is True:
                        truncated_command_ids.add(item_id)
            elif item_type in {"mcp_tool_call", "tool_call"}:
                group = mcp_items.setdefault(item_id, {"start": None, "complete": None})
                if typ == "item.started":
                    group["start"] = item
                elif typ == "item.completed":
                    group["complete"] = item
            if item_type in {"agent_message", "assistant_message"}:
                for key in ("text", "message", "content"):
                    value = item.get(key)
                    if isinstance(value, str):
                        textual_messages.append((item_id, value))
                    elif isinstance(value, list):
                        textual_messages.extend((item_id, x["text"]) for x in value
                                                if isinstance(x, dict) and isinstance(x.get("text"), str))
        elif typ in {"mcp_tool_call", "tool_call"}:
            item_id = str(event.get("id") or f"event-{index}")
            mcp_items[item_id] = {"start": event, "complete": event}

    incomplete_command_ids = sorted(command_started - command_completed)
    orphan_completed_ids = sorted(command_completed - command_started)

    for tool, bucket in evidence.items():
        for item_id, text in textual_messages:
            if _tool_reference(text, tool):
                bucket["textual_reference_ids"].add(item_id)
        if tool == "astra_lean_mcp":
            for item_id, group in mcp_items.items():
                start, complete = group.get("start") or {}, group.get("complete")
                identity_fields = ("name", "tool", "server", "method")
                identity = " ".join(str(start.get(key, "")) for key in identity_fields).casefold()
                if isinstance(complete, dict):
                    identity += " " + " ".join(str(complete.get(key, "")) for key in identity_fields).casefold()
                if "astra" not in identity and "lean" not in identity:
                    continue
                tool_name = str((complete or {}).get("tool") or start.get("tool") or
                                (complete or {}).get("name") or start.get("name") or "unknown")
                server_name = str((complete or {}).get("server") or start.get("server") or "unknown")
                exact_key = f"{server_name}:{tool_name}"
                exact = mcp_tools.setdefault(exact_key, {
                    "attempt_ids": set(), "effective_execution_ids": set(), "success_ids": set(),
                    "failure_ids": set(), "inconclusive_ids": set(), "missing_result_ids": set(),
                    "text_output_bytes_returned": 0, "structured_output_bytes_returned": 0,
                })
                bucket["attempt_ids"].add(item_id)
                exact["attempt_ids"].add(item_id)
                if complete is None:
                    bucket["inconclusive_ids"].add(item_id)
                    exact["inconclusive_ids"].add(item_id)
                    mcp_incomplete_ids.add(item_id)
                    continue
                bucket["effective_execution_ids"].add(item_id)
                exact["effective_execution_ids"].add(item_id)

                result = complete.get("result", complete.get("structuredContent"))
                if result is None and isinstance(complete.get("content"), list):
                    result = {"content": complete["content"]}
                error = complete.get("isError") is True or complete.get("error") not in (None, False, "")
                if error or complete.get("status") in {"failed", "error"}:
                    bucket["failure_ids"].add(item_id)
                    exact["failure_ids"].add(item_id)
                elif complete.get("status") == "completed" or result is not None:
                    bucket["success_ids"].add(item_id)
                    exact["success_ids"].add(item_id)
                else:
                    bucket["inconclusive_ids"].add(item_id)
                    exact["inconclusive_ids"].add(item_id)

                text_parts = []
                structured_parts = []
                if isinstance(result, dict):
                    content = result.get("content", [])
                    if isinstance(content, list):
                        text_parts.extend(x.get("text", "") for x in content
                                          if isinstance(x, dict) and isinstance(x.get("text"), str))
                    structured = result.get("structured_content", result.get("structuredContent"))
                    if structured is not None:
                        structured_parts.append(structured)
                elif isinstance(result, list):
                    text_parts.extend(x.get("text", "") for x in result
                                      if isinstance(x, dict) and isinstance(x.get("text"), str))
                text_bytes = sum(len(part.encode("utf-8")) for part in text_parts)
                structured_bytes = sum(len(json.dumps(part, ensure_ascii=False, sort_keys=True,
                                                        separators=(",", ":")).encode("utf-8"))
                                       for part in structured_parts)
                if result is None:
                    exact["missing_result_ids"].add(item_id)
                    mcp_missing_result_ids.add(item_id)
                    if item_id not in exact["failure_ids"]:
                        exact["inconclusive_ids"].add(item_id)
                        bucket["inconclusive_ids"].add(item_id)
                exact["text_output_bytes_returned"] += text_bytes
                exact["structured_output_bytes_returned"] += structured_bytes
                mcp_text_bytes += text_bytes
                mcp_structured_bytes += structured_bytes
            continue

        for item_id, group in items.items():
            start, complete = group.get("start"), group.get("complete")
            source = start or complete
            if source is None:
                continue
            command = str(source.get("command", ""))
            output = str(complete.get("aggregated_output", "")) if isinstance(complete, dict) else ""
            if _tool_reference(command + "\\n" + output, tool):
                bucket["textual_reference_ids"].add(item_id)
            statements = _shell_statements(command)
            if any(_searches_for_script(s, tool) for s in statements):
                bucket["search_ids"].add(item_id)
            if any(_reads_script_source(s, tool) for s in statements):
                bucket["source_read_ids"].add(item_id)
            if any(_ambiguous_script_execution(s, tool) for s in statements):
                bucket["ambiguous_execution_ids"].add(item_id)
                bucket["inconclusive_ids"].add(item_id)
            if not any(_invokes_script(s, tool) for s in statements):
                continue
            bucket["attempt_ids"].add(item_id)
            if start is None:
                bucket["missing_start_ids"].add(item_id)
                bucket["inconclusive_ids"].add(item_id)
            if complete is None:
                bucket["inconclusive_ids"].add(item_id)
                continue
            exit_code = complete.get("exit_code")
            if type(exit_code) is int:
                bucket["effective_execution_ids"].add(item_id)
                if exit_code == 0:
                    bucket["success_ids"].add(item_id)
                else:
                    bucket["failure_ids"].add(item_id)
            else:
                bucket["inconclusive_ids"].add(item_id)
            if isinstance(complete.get("aggregated_output"), str):
                bucket["output_bytes_delivered_to_model"] += len(complete["aggregated_output"].encode("utf-8"))
            else:
                bucket["inconclusive_ids"].add(item_id)
            if complete.get("truncated") is True or complete.get("output_truncated") is True:
                bucket["truncated_output_ids"].add(item_id)

    summaries = {}
    for name, bucket in evidence.items():
        summary = {key: sorted(value) if isinstance(value, set) else value for key, value in bucket.items()}
        summary["counts"] = {
            "textual_reference": len(bucket["textual_reference_ids"]),
            "search": len(bucket["search_ids"]),
            "source_read": len(bucket["source_read_ids"]),
            "attempt": len(bucket["attempt_ids"]),
            "effective_execution": len(bucket["effective_execution_ids"]),
            "success": len(bucket["success_ids"]),
            "failure": len(bucket["failure_ids"]),
            "inconclusive": len(bucket["inconclusive_ids"]),
            "ambiguous_execution": len(bucket["ambiguous_execution_ids"]),
        }
        summary["output_evidence_status"] = "incomplete" if bucket["inconclusive_ids"] or bucket["truncated_output_ids"] or bucket["missing_start_ids"] else ("complete" if bucket["attempt_ids"] else "not_applicable")
        summaries[name] = summary

    exact_tools = {}
    for key, bucket in mcp_tools.items():
        exact_tools[key] = {field: sorted(value) if isinstance(value, set) else value
                            for field, value in bucket.items()}
    return {
        "schema_version": 3,
        "classification_policy": "Only anchored shell invocations or explicit MCP tool-call events count as attempts; text references, searches, and source reads are separate.",
        "command_execution_items_started": len(command_started),
        "command_execution_items_completed": len(command_completed),
        "incomplete_command_execution_item_ids": incomplete_command_ids,
        "orphan_completed_command_item_ids": orphan_completed_ids,
        "command_output_bytes_delivered_to_model": total_output_bytes,
        "mcp_text_bytes_returned_to_model": mcp_text_bytes,
        "mcp_structured_bytes_returned_to_model": mcp_structured_bytes,
        "tool_output_bytes_delivered_to_model": total_output_bytes + mcp_text_bytes + mcp_structured_bytes,
        "mcp_incomplete_item_ids": sorted(mcp_incomplete_ids),
        "mcp_missing_result_item_ids": sorted(mcp_missing_result_ids),
        "mcp_tools": exact_tools,
        "command_output_missing_item_ids": sorted(output_missing_ids),
        "truncated_command_output_item_ids": sorted(truncated_command_ids),
        "output_evidence_status": "incomplete" if incomplete_command_ids or orphan_completed_ids or output_missing_ids or truncated_command_ids or malformed_events or mcp_incomplete_ids or mcp_missing_result_ids else "complete",
        "malformed_event_count": malformed_events,
        "tools": summaries,
    }


def parse_cli_jsonl(path: Path) -> dict:
    totals = {k: 0 for k in USAGE_FIELDS}
    missing = {k: 0 for k in USAGE_FIELDS}
    threads = set()
    turns_started = turns_completed = turn_failed = errors = malformed = 0
    calls = {}
    total_events = 0
    audit_records = []
    with path.open("r", encoding="utf-8-sig", errors="strict") as f:
        for line in f:
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except ValueError:
                malformed += 1
                continue
            if not isinstance(event, dict):
                malformed += 1
                continue
            total_events += 1
            typ = event.get("type")
            if typ == "thread.started":
                tid = event.get("thread_id")
                if isinstance(tid, str):
                    threads.add(tid)
            elif typ == "turn.started":
                turns_started += 1
            elif typ == "turn.failed":
                turn_failed += 1
            elif typ == "error":
                errors += 1
            elif typ == "turn.completed":
                turns_completed += 1
                usage = event.get("usage", {})
                for key in USAGE_FIELDS:
                    value = usage.get(key) if isinstance(usage, dict) else None
                    if type(value) is int and value >= 0:
                        totals[key] += value
                    else:
                        missing[key] += 1
            elif typ in ("item.started", "item.updated", "item.completed", "mcp_tool_call", "tool_call"):
                audit_records.append(event)
                item = event.get("item")
                if typ == "item.started" and isinstance(item, dict):
                    kind = item.get("type", "unknown")
                    calls[kind] = calls.get(kind, 0) + 1
    usage = {k: (totals[k] if turns_completed and missing[k] == 0 else None) for k in USAGE_FIELDS}
    if turns_completed and all(usage[k] is not None for k in ("input_tokens", "output_tokens")):
        usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"]
        usage["total_tokens_source"] = "input_plus_output_from_codex_turn_usage"
    else:
        usage["total_tokens"] = None
        usage["total_tokens_source"] = None
    if usage.get("input_tokens") is not None and usage.get("cached_input_tokens") is not None:
        usage["new_input_tokens"] = usage["input_tokens"] - usage["cached_input_tokens"]
    else:
        usage["new_input_tokens"] = None
    tool_audit = audit_tool_events(audit_records, malformed)
    tool_summaries = tool_audit["tools"]
    lean_tool_calls = {
        "focus.py": tool_summaries["focus.py"]["counts"]["success"],
        "log_preview.py": tool_summaries["log_preview.py"]["counts"]["success"],
        "run_capture.py": tool_summaries["run_capture.py"]["counts"]["success"],
        "skill_or_mcp": tool_summaries["astra_lean_mcp"]["counts"]["success"],
    }
    return {
        "total_events": total_events,
        "thread_ids": sorted(threads),
        "turns_started": turns_started,
        "turns": turns_completed,
        "failed_turns": turn_failed,
        "error_events": errors,
        "malformed_events": malformed,
        "usage": usage,
        "tool_calls": sum(calls.values()),
        "tool_calls_by_type": calls,
        "lean_tool_calls": lean_tool_calls,
        "tool_audit": tool_audit,
        "command_output_bytes_delivered_to_model": tool_audit["command_output_bytes_delivered_to_model"],
    }


def classify_cli_result(exit_code: int | None, timed_out: bool, events: dict,
                        rollout: dict | None) -> dict:
    """Separate CLI startup, inference, and quota/session snapshot outcomes."""
    inference_started = bool(events.get("turns_started", 0) or events.get("turns", 0)
                             or events.get("failed_turns", 0) or events.get("tool_calls", 0))
    has_thread = len(events.get("thread_ids", [])) == 1
    session_created = bool(events.get("thread_ids", []))
    def outcome(status: str, phase: str | None, reason: str | None) -> dict:
        return {"status": status, "failure_phase": phase, "stop_reason": reason,
                "session_created": session_created, "inference_started": inference_started}
    quota_snapshot = rollout.get("quota_snapshot") if rollout else None
    if timed_out:
        if inference_started:
            return outcome("timeout", "inference", "timeout_no_retry")
        return outcome("cli_startup_error", "cli_initialization", "cli_startup_timeout_no_inference")
    if not inference_started:
        if exit_code not in (0, None) or events.get("error_events", 0):
            return outcome("cli_startup_error", "cli_initialization", "cli_startup_error_no_inference_event")
        return outcome("invalid", "cli_output", "cli_exited_without_inference_events")
    if exit_code not in (0, None) or events.get("failed_turns", 0) or events.get("error_events", 0):
        return outcome("inference_failed", "inference", "inference_failed_no_retry")
    if events.get("malformed_events", 0) or not has_thread or not events.get("turns", 0):
        return outcome("invalid", "event_validation", "jsonl_or_thread_validation_failed")
    if rollout is None:
        return outcome("session_snapshot_unavailable", "session_snapshot", "exact_rollout_unavailable")
    if quota_snapshot is None:
        return outcome("quota_snapshot_unavailable", "quota_snapshot", "post_snapshot_missing")
    return outcome("completed", None, None)


def direct_mcp_settings(workspace: Path) -> dict:
    if not DIRECT_ENGINE.is_file():
        raise GuardError("Direct Engine candidate missing from the isolated controller copy")
    args = [str(DIRECT_ENGINE), "--root", str(workspace), "--max-bytes", "2400"]
    for name in DIRECT_LOGS:
        args.extend(["--file", name])
    return {"command": sys.executable, "args": args, "enabled": True, "required": True,
            "enabled_tools": ["compact_logs"]}


def command_for(cli: Path, action: dict, workspace: Path, prompt: str, *, plugin_id: str | None = None,
                model: str | None = None, reasoning_effort: str | None = None) -> list[str]:
    direct = action.get("engine") == "direct_mcp"
    plugin_enabled = action["arm"] == "B" and not direct
    plugin_setting = f'plugins."{plugin_id or PLUGIN_ID}".enabled={str(plugin_enabled).lower()}'
    command = [str(cli), "exec", "--json", "--color", "never", "--skip-git-repo-check", "--sandbox", "workspace-write",
            "--model", model or MODEL,
            "-c", 'approval_policy="never"',
            "-c", f'model_reasoning_effort="{reasoning_effort or EFFORT}"',
            "-c", "sandbox_workspace_write.network_access=false",
            "-c", "plugins._default.enabled=false", "-c", plugin_setting,
            ]
    if direct:
        settings = direct_mcp_settings(workspace)
        for key, value in settings.items():
            command.extend(["-c", f"mcp_servers.astra_lean_direct.{key}={json.dumps(value, ensure_ascii=False)}"])
    command.extend(["--cd", str(workspace), prompt])
    return command


def _terminate_tree(proc) -> None:
    if os.name == "nt" and getattr(proc, "pid", None):
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, check=False)
    elif getattr(proc, "pid", None):
        try: os.killpg(proc.pid, signal.SIGKILL)
        except OSError: proc.kill()
    else:
        proc.kill()


def launch_process(command: list[str], cwd: Path, timeout: int, stdout_path: Path, stderr_path: Path,
                   popen_factory=subprocess.Popen) -> tuple[int | None, bool, float]:
    stdout_path.parent.mkdir(parents=True, exist_ok=True)
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    start = time.monotonic()
    with stdout_path.open("wb") as out, stderr_path.open("wb") as err:
        proc = popen_factory(command, cwd=str(cwd), stdin=subprocess.DEVNULL, stdout=out, stderr=err, shell=False, creationflags=flags)
        timed_out = False
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True; _terminate_tree(proc)
            try: proc.wait(timeout=10)
            except subprocess.TimeoutExpired: proc.kill(); proc.wait()
            code = proc.returncode
        except KeyboardInterrupt:
            _terminate_tree(proc)
            try: proc.wait(timeout=10)
            except subprocess.TimeoutExpired: proc.kill(); proc.wait()
            code = proc.returncode
            raise
    return code, timed_out, time.monotonic() - start


def evaluate_workspace(run_dir: Path, action: dict, python_executable: str = sys.executable,
                       popen_runner=subprocess.run) -> dict:
    """Run the bundled grader in a disposable tree that the agent workspace never contains."""
    task, arm = action["task"], action["arm"]
    slug = TASKS[task]["slug"]
    source_fixture = FIXTURES / slug
    workspace = action_workspace(run_dir, action)
    grader = GRADER if task == "L01" else GRADER_P02
    if not source_fixture.is_dir() or not workspace.is_dir() or not grader.is_file():
        return {"status": "unavailable", "exit_code": None, "passed": None, "tests_run": None}
    with tempfile.TemporaryDirectory(prefix="astra-bench-grade-") as temp_name:
        temp = Path(temp_name)
        (temp / "fixtures").mkdir(parents=True)
        (temp / "runs" / arm).mkdir(parents=True)
        shutil.copytree(source_fixture, temp / "fixtures" / slug)
        run_workspace = temp / "runs" / arm / slug
        shutil.copytree(workspace, run_workspace)
        (temp / "avaliador").mkdir()
        shutil.copyfile(grader, temp / "avaliador" / "grade.py")
        env = os.environ.copy(); env["PYTHONDONTWRITEBYTECODE"] = "1"
        plugin_root = ROOT.parent / "Astra-Lean-v0.9.0-alpha.1" / "plugins" / "astra-lean"
        if plugin_root.is_dir():
            inherited = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = os.pathsep.join(x for x in (str(plugin_root), inherited) if x)
        try:
            grade_args = ([python_executable, str(temp / "avaliador" / "grade.py"), str(run_workspace)]
                          if task == "L01" else
                          [python_executable, str(temp / "avaliador" / "grade.py"), arm, task])
            result = popen_runner(grade_args,
                                 cwd=str(temp), env=env, capture_output=True, text=True, timeout=180, check=False)
            output = (result.stdout or "") + ("\n[stderr]\n" + result.stderr if result.stderr else "")
            match = re.search(r"Ran (\d+) tests?", output)
            passed = result.returncode == 0 and "OK" in output
            evaluation = {"status": "passed" if passed else "failed", "exit_code": result.returncode,
                          "passed": passed, "tests_run": int(match.group(1)) if match else None,
                          "human_review": "pending" if task in ("02", "L01") else "not_required"}
        except subprocess.TimeoutExpired as exc:
            out = exc.stdout or ""; err = exc.stderr or ""
            if isinstance(out, bytes): out = out.decode("utf-8", "replace")
            if isinstance(err, bytes): err = err.decode("utf-8", "replace")
            output = out + ("\n[stderr]\n" + err if err else "")
            evaluation = {"status": "timeout", "exit_code": None, "passed": False, "tests_run": None,
                          "human_review": "pending" if task in ("02", "L01") else "not_required"}
    output_dir = run_dir / "evaluations"; output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / f"{task}-{arm}.txt").write_text(output, encoding="utf-8", errors="replace")
    evaluation["output_file"] = str(output_dir / f"{task}-{arm}.txt")
    return evaluation


def _pending_from_previous(state: dict) -> None:
    changed = False
    for action in state["actions"]:
        if action.get("status") == "running":
            action["status"] = "interrupted"
            action["ended_at"] = iso()
            action["stop_reason"] = "previous process ended without terminal record; never retried"
            changed = True
    if changed:
        state.setdefault("warnings", []).append("Found an incomplete prior attempt; marked interrupted and preserved its artifacts.")


def resolve_stale_guard_blocks(state: dict, fresh_preflight_ok: bool, reason: str) -> bool:
    """Move superseded active blocker markers into append-only history after a fresh passing preflight."""
    if not fresh_preflight_ok:
        return False
    history = state.setdefault("guard_block_history", [])
    changed = False
    old = state.pop("last_guard_block", None)
    if isinstance(old, dict):
        history.append({**old, "resolution": "cleared_by_fresh_passing_preflight", "resolved_at": iso(), "preflight_reason": reason})
        changed = True
    for action in state.get("actions", []):
        marker = action.pop("last_block", None)
        if marker:
            action.setdefault("guard_block_history", []).append({"reason": marker, "resolution": "cleared_by_fresh_passing_preflight", "resolved_at": iso(), "preflight_reason": reason})
            changed = True
    return changed


def _terminal(status: str) -> bool:
    return status in {"completed", "failed", "timeout", "invalid", "interrupted",
                      "cli_startup_error", "inference_failed", "session_snapshot_unavailable",
                      "quota_snapshot_unavailable"}


def _select_actions(state: dict, pair: str | None) -> list[dict]:
    if pair and pair not in TASKS:
        raise ValueError("pair deve ser 01, 02, 03 ou L01")
    return [a for a in state["actions"] if pair is None or a["task"] == pair]


def _auth_check(cli: Path, checker=auth_status) -> dict:
    return checker(cli)


def _workspace_ok(action: dict) -> tuple[bool, str | None, str | None]:
    path = Path(action["workspace"])
    current = tree_hashes(path)
    baseline = action.get("initial_hashes")
    if not isinstance(baseline, dict):
        return False, None, sha256_bytes(json.dumps(current, sort_keys=True).encode())
    current_hash = sha256_bytes(json.dumps(current, sort_keys=True).encode())
    expected_hash = action.get("initial_hash_manifest_sha256")
    if current != baseline or current_hash != expected_hash:
        return False, expected_hash, current_hash
    return True, expected_hash, current_hash

def _dry_run_workspace_hash_report(action: dict) -> dict:
    initial_ok, initial_expected, initial_actual = _workspace_ok(action)
    status = action.get("status")
    final_expected = action.get("final_hash_manifest_sha256")
    if status == "completed" and isinstance(final_expected, str):
        current = tree_hashes(Path(action["workspace"]))
        final_actual = sha256_bytes(json.dumps(current, sort_keys=True).encode())
        final_ok = final_actual == final_expected
        return {
            "workspace_hash_ok": final_ok,
            "workspace_hash_basis": "final_manifest",
            "workspace_initial_hash_ok": initial_ok,
            "workspace_final_hash_ok": final_ok,
            "workspace_expected_hash": final_expected,
            "workspace_actual_hash": final_actual,
        }
    return {
        "workspace_hash_ok": initial_ok,
        "workspace_hash_basis": "initial_manifest",
        "workspace_initial_hash_ok": initial_ok,
        "workspace_final_hash_ok": None,
        "workspace_expected_hash": initial_expected,
        "workspace_actual_hash": initial_actual,
    }


def dry_run(run_id: str, pair: str | None = None, cli: Path | None = None,
            checker=auth_status, home: Path | None = None,
            snapshot_reader=direct_quota_snapshot) -> dict:
    run_dir = run_path(run_id); state = load_state(run_dir)
    if pair and state.get("pair") is not None and pair != state.get("pair"):
        raise GuardError("Par solicitado não corresponde ao par preparado")
    cli = cli or resolve_codex()
    auth = _auth_check(cli, checker)
    quota = snapshot_reader(home=home or codex_home(), now=utc_now())
    budget_ok, budget_reason, budget_spent = check_campaign_budget(
        quota, state.get("weekly_baseline"), MAX_WEEKLY_PP, TASK_RESERVE_PP)
    if resolve_stale_guard_blocks(state, budget_ok, budget_reason):
        save_state(run_dir, state)
    plan = []
    for action in _select_actions(state, pair):
        hash_report = _dry_run_workspace_hash_report(action)
        task_prompt = Path(action["prompt_path"]).read_text(encoding="utf-8")
        plan.append({"key": action["key"], "status": action["status"], "arm": action["arm"], "route": action["route"],
                     **hash_report, "prompt_hash_ok": sha256_file(Path(action["prompt_path"])) == action["prompt_sha256"],
                     "prompt_sha256": action["prompt_sha256"], "prompt_chars": len(task_prompt),
                     "plugins_default": False, "astra_plugin_enabled": action.get("engine") not in ("direct_mcp", "local_context") and action["arm"] == "B",
                     "direct_mcp_enabled": action.get("engine") == "direct_mcp",
                     "direct_tool": "compact_logs" if action.get("engine") == "direct_mcp" else None,
                     "context_evidence": action.get("context_evidence")})
    plugin_version = installed_plugin_version()
    return {"dry_run": True, "inference_started": False, "run_id": run_id, "auth": auth,
            "candidate_plugin_version": CANDIDATE_PLUGIN_VERSION if state.get("pair") == "L01" else None,
            "installed_plugin_version": plugin_version,
            "plugin_version_ok": state.get("pair") != "L01" or plugin_version == CANDIDATE_PLUGIN_VERSION,
            "candidate_direct_engine_version": "0.9.0" if state.get("pair") == "L01" else None,
            "direct_engine_ok": state.get("pair") != "L01" or (DIRECT_ENGINE.is_file() and DIRECT_QUOTA.is_file()),
            "direct_engine_sha256": sha256_file(DIRECT_ENGINE) if DIRECT_ENGINE.is_file() else None,
            "cli_version": cli_version(cli), "model": MODEL, "reasoning_effort": EFFORT,
            "expected_seconds": EXPECTED_SECONDS, "timeout_seconds": TIMEOUT_SECONDS,
            "max_weekly_pp": MAX_WEEKLY_PP, "reserve_pp_per_execution": TASK_RESERVE_PP,
            "quota_preflight": {"allowed_now": budget_ok, "reason": budget_reason,
                                "snapshot": quota, "weekly_spent_before_pp": budget_spent},
            "actions": plan}


def cli_version(cli: Path, runner=subprocess.run) -> str | None:
    try:
        r = runner([str(cli), "--version"], capture_output=True, text=True, timeout=15, check=False)
        if r.returncode != 0:
            return None
        output = (r.stdout or "").strip()
        # Codex 0.177.4 reports `codex-cli <semver>`, while the Arena pin is
        # stored as the semantic version alone. Normalize the official CLI
        # banner before adapter and run-gate comparisons.
        match = re.fullmatch(r"codex-cli\s+(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)", output)
        return match.group(1) if match else output
    except (OSError, subprocess.TimeoutExpired):
        return None


def _find_quota(home: Path, now: dt.datetime, reader=latest_quota_snapshot) -> dict | None:
    return reader(home=home, now=now)


def _exact_session_metrics(thread_id: str, home: Path, timeout_seconds: float = 5.0) -> tuple[Path, dict]:
    deadline = time.monotonic() + timeout_seconds
    last = None
    while time.monotonic() <= deadline:
        try:
            p = find_exact_rollout(thread_id, home)
            return p, collect_rollout_metrics(p, thread_id)
        except GuardError as exc:
            last = exc
            time.sleep(0.25)
    raise GuardError(str(last or "rollout exato não apareceu"))


def _snapshot_after_ok(before: dict, after: dict, baseline: dict, max_weekly_pp: float,
                       reserve_pp: float, now: dt.datetime) -> tuple[bool, str, float | None]:
    ok, reason = validate_snapshot(after, now)
    if not ok:
        return False, reason, None
    before_stamp = parse_time(before.get("timestamp")) if isinstance(before, dict) else None
    after_stamp = parse_time(after.get("timestamp"))
    if before_stamp is None or after_stamp is None:
        return False, "snapshot_timestamp_invalid", None
    after_epoch = int(after_stamp.timestamp())
    for window in ("primary", "secondary"):
        previous = before.get(window)
        current = after.get(window)
        if not isinstance(previous, dict) or not isinstance(current, dict):
            return False, f"snapshot_{window}_missing", None
        previous_reset = previous.get("resets_at")
        current_reset = current.get("resets_at")
        if type(previous_reset) is not int or type(current_reset) is not int:
            return False, f"snapshot_{window}_reset_invalid", None
        # A reset is confirmed only when the prior reset boundary has actually passed
        # between the two timestamped samples. A moving future marker by itself is not a reset.
        if after_epoch >= previous_reset:
            return False, f"{window}_window_reset", None
        if current_reset <= after_epoch:
            return False, f"{window}_reset_marker_not_future", None
        if current.get("used_percent", 0) < previous.get("used_percent", 0) - 0.05:
            return False, f"{window}_snapshot_decreased_without_reset", None
    return check_campaign_budget(after, baseline, max_weekly_pp, reserve_pp, now)


def run_controller(run_id: str, pair: str | None = None, authorize: bool = False,
                   cli_arg: str | None = None, max_weekly_pp: float = MAX_WEEKLY_PP,
                   reserve_pp: float = TASK_RESERVE_PP, timeout_seconds: int = TIMEOUT_SECONDS,
                   home: Path | None = None, checker=auth_status, snapshot_reader=direct_quota_snapshot,
                   launcher=launch_process, evaluator=evaluate_workspace) -> dict:
    """Dry-run is the default. A live Codex process requires authorize=True."""
    run_dir = run_path(run_id); state = load_state(run_dir)
    if not math_is_finite_positive(max_weekly_pp) or max_weekly_pp > 10.0:
        raise GuardError("max-weekly-pp deve ser >0 e não pode exceder o teto autorizado de 10 p.p.")
    if not math_is_finite_positive(reserve_pp) or reserve_pp > max_weekly_pp:
        raise GuardError("reserve-pp deve ser >0 e <= max-weekly-pp")
    if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 1800:
        raise GuardError("timeout-seconds deve estar entre 1 e 1800")
    cli = resolve_codex(cli_arg)
    if not authorize:
        return dry_run(run_id, pair, cli, checker, home, snapshot_reader)
    selected = _select_actions(state, pair)
    home = home or codex_home()
    auth = _auth_check(cli, checker)
    if not auth.get("ok") or auth.get("mode") != "ChatGPT":
        raise GuardError("Autenticação ChatGPT não confirmada; não iniciei inferência")
    if any(a.get("task") == "L01" and a.get("engine") not in ("direct_mcp", "local_context") for a in selected):
        require_candidate_plugin()
    lock = RunLock(run_dir / "run.lock")
    with lock:
        _pending_from_previous(state); save_state(run_dir, state)
        baseline = state.get("weekly_baseline")
        for action in selected:
            if _terminal(action.get("status", "pending")):
                continue
            ok, expected_hash, current_hash = _workspace_ok(action)
            if not ok:
                action.update({"status": "invalid", "stop_reason": "workspace_hash_changed_before_execution",
                               "final_hash_manifest_sha256": current_hash, "ended_at": iso()})
                save_state(run_dir, state)
                state["halted_after_failure"] = action["key"]
                save_state(run_dir, state)
                break
            before = _find_quota(home, utc_now(), snapshot_reader)
            allowed, reason, spent = check_campaign_budget(before, baseline, max_weekly_pp, reserve_pp)
            if not allowed:
                action["last_block"] = reason; action["status"] = "pending"
                state["last_guard_block"] = {"action": action["key"], "reason": reason, "at": iso()}
                save_state(run_dir, state)
                break
            resolve_stale_guard_blocks(state, True, reason)
            save_state(run_dir, state)
            if baseline is None:
                raise GuardError("Baseline de campanha ausente; não será capturado automaticamente")
            prompt_path = Path(action["prompt_path"])
            prompt = prompt_path.read_text(encoding="utf-8")
            if sha256_file(prompt_path) != action.get("prompt_sha256"):
                action.update({"status": "invalid", "stop_reason": "prompt_hash_changed", "ended_at": iso()})
                save_state(run_dir, state)
                state["halted_after_failure"] = action["key"]
                save_state(run_dir, state)
                break
            stdout_path = run_dir / "events" / f"{action['key']}.jsonl"
            stderr_path = run_dir / "events" / f"{action['key']}.stderr.txt"
            command = command_for(cli, action, Path(action["workspace"]), prompt)
            action.update({"status": "running", "started_at": iso(), "cli_invoked": True,
                           "inference_started": False, "preflight_auth": auth,
                           "quota": {"before": before, "baseline": baseline, "weekly_spent_before_pp": spent},
                           "command_settings": {"model": MODEL, "reasoning_effort": EFFORT, "sandbox": "workspace-write",
                                                "network_access": False, "approval": "never", "plugins_default": False,
                                                "astra_enabled": action.get("engine") not in ("direct_mcp", "local_context") and action["arm"] == "B",
                                                "direct_mcp_enabled": action.get("engine") == "direct_mcp",
                                                "direct_tool": "compact_logs" if action.get("engine") == "direct_mcp" else None,
                                                "mcp_server_settings": direct_mcp_settings(Path(action["workspace"])) if action.get("engine") == "direct_mcp" else None},
                           "event_file": str(stdout_path), "stderr_file": str(stderr_path)})
            save_state(run_dir, state)
            try:
                code, timed_out, seconds = launcher(command, Path(action["workspace"]), timeout_seconds, stdout_path, stderr_path)
            except KeyboardInterrupt:
                events = parse_cli_jsonl(stdout_path)
                inferred = bool(events["turns_started"] or events["turns"] or events["failed_turns"] or events["tool_calls"])
                action.update({"status": "interrupted", "ended_at": iso(), "stop_reason": "user_interrupt_no_retry",
                               "failure_phase": "inference" if inferred else "cli_initialization",
                               "inference_started": inferred,
                               "session_created": bool(events["thread_ids"]),
                               "thread_id": events["thread_ids"][0] if len(events["thread_ids"]) == 1 else None})
                save_state(run_dir, state); raise
            except OSError as exc:
                action.update({"status": "cli_startup_error", "ended_at": iso(),
                               "failure_phase": "cli_initialization", "session_created": False, "inference_started": False,
                               "stop_reason": "cli_process_start_failed", "launcher_error_type": type(exc).__name__,
                               "quota": {**action.get("quota", {}), "after": None,
                                         "weekly_delta_pp": None, "post_valid": False,
                                         "guard_reason": "post_snapshot_missing"},
                               "evaluation": {"status": "not_run", "exit_code": None, "passed": None,
                                              "reason": "inference_never_started"}})
                state["last_guard_block"] = {"action": action["key"], "reason": "post_snapshot_missing", "at": iso()}
                save_state(run_dir, state)
                break
            action["exit_code"] = code; action["seconds"] = round(seconds, 3); action["ended_at"] = iso()
            events = parse_cli_jsonl(stdout_path)
            action["thread_id"] = events["thread_ids"][0] if len(events["thread_ids"]) == 1 else None
            action["metrics"] = {"cli_json_usage": events["usage"], "total_events": events["total_events"],
                                 "turns": events["turns"],
                                 "tool_calls": events["tool_calls"], "tool_calls_by_type": events["tool_calls_by_type"],
                                 "lean_tool_calls": events["lean_tool_calls"],
                                 "tool_audit": events["tool_audit"],
                                 "command_output_bytes_delivered_to_model": events["command_output_bytes_delivered_to_model"],
                                 "malformed_events": events["malformed_events"],
                                 "failed_turns": events["failed_turns"], "error_events": events["error_events"]}
            rollout = None
            if action["thread_id"]:
                try:
                    rollout_path, rollout = _exact_session_metrics(action["thread_id"], home)
                    action["session_file"] = str(rollout_path)
                    action["metrics"]["rollout_usage"] = rollout["usage"]
                    action["metrics"]["unique_response_records"] = rollout["unique_response_records"]
                    action["metrics"]["invalid_usage_records"] = rollout["invalid_usage_records"]
                except GuardError as exc:
                    action["session_resolution_error"] = str(exc)
            action["final_hash_manifest_sha256"] = sha256_bytes(json.dumps(tree_hashes(Path(action["workspace"])), sort_keys=True).encode())
            classification = classify_cli_result(code, timed_out, events, rollout)
            action.update(classification)
            if classification["inference_started"]:
                try:
                    action["evaluation"] = evaluator(run_dir, action)
                except Exception as exc:
                    action["evaluation"] = {"status": "error", "exit_code": None, "passed": False, "error_type": type(exc).__name__}
            else:
                action["evaluation"] = {"status": "not_run", "exit_code": None, "passed": None,
                                        "reason": "inference_never_started"}
            post = rollout.get("quota_snapshot") if rollout else None
            if post is None:
                post_ok, post_reason = False, "post_snapshot_missing"
            else:
                post_ok, post_reason = validate_snapshot(post, utc_now())
            if post_ok and parse_time(post.get("timestamp")) < parse_time(action["started_at"]):
                post_ok, post_reason = False, "post_snapshot_older_than_execution"
            if post_ok:
                budget_ok, budget_reason, delta = _snapshot_after_ok(before, post, baseline, max_weekly_pp, reserve_pp, utc_now())
            else:
                budget_ok, budget_reason, delta = False, post_reason, None
            action["quota"]["after"] = post
            action["quota"]["weekly_delta_pp"] = delta
            action["quota"]["post_valid"] = post_ok
            action["quota"]["guard_reason"] = budget_reason
            save_state(run_dir, state)
            if not budget_ok:
                state["last_guard_block"] = {"action": action["key"], "reason": budget_reason, "at": iso()}
                save_state(run_dir, state)
                break
            if action["status"] != "completed":
                # A failure is preserved; remaining work can be started later by an explicit invocation.
                state["halted_after_failure"] = action["key"]
                save_state(run_dir, state)
                break
    state["session_created"] = any(a.get("session_created") is True for a in state["actions"])
    state["inference_started"] = any(a.get("inference_started") is True for a in state["actions"])
    save_state(run_dir, state)
    return state


def math_is_finite_positive(value: object) -> bool:
    import math
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def record_human_review(run_id: str, task: str, arm: str, decision: str, notes: str) -> dict:
    if task != "02" or arm not in ("A", "B") or decision not in ("pass", "fail"):
        raise ValueError("Revisão humana disponível para tarefa 02, braço A/B e decisão pass/fail")
    if not notes.strip(): raise ValueError("Notas humanas obrigatórias")
    run_dir = run_path(run_id); state = load_state(run_dir)
    action = next((a for a in state["actions"] if a["task"] == task and a["arm"] == arm), None)
    if not action or not action.get("evaluation"):
        raise GuardError("A avaliação independente precisa existir antes da revisão humana")
    action["human_review"] = decision
    action["human_review_notes"] = notes
    action["human_reviewed_at"] = iso()
    save_state(run_dir, state)
    return state


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare", help="Copiar fixtures pareadas e registrar hashes; não executa IA")
    p.add_argument("--run-id", required=True); p.add_argument("--pair", choices=TASKS, required=True); p.add_argument("--order", choices=EXPERIMENT_ORDERS, default="AB")
    d = sub.add_parser("dry-run", help="Validar plano, login e hashes sem iniciar inferência")
    d.add_argument("--run-id", required=True); d.add_argument("--pair", choices=TASKS); d.add_argument("--codex")
    r = sub.add_parser("run", help="Dry-run por padrão; inferência exige --authorize-inference")
    r.add_argument("--run-id", required=True); r.add_argument("--pair", choices=TASKS); r.add_argument("--codex")
    r.add_argument("--authorize-inference", action="store_true")
    r.add_argument("--max-weekly-pp", type=float, default=MAX_WEEKLY_PP)
    r.add_argument("--reserve-pp", type=float, default=TASK_RESERVE_PP)
    r.add_argument("--timeout-seconds", type=int, default=TIMEOUT_SECONDS)
    rv = sub.add_parser("review", help="Registrar revisão humana independente da tarefa de log")
    rv.add_argument("--run-id", required=True); rv.add_argument("--task", choices=["02"], required=True)
    rv.add_argument("--arm", choices=["A", "B"], required=True); rv.add_argument("--decision", choices=["pass", "fail"], required=True)
    rv.add_argument("--notes", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            path = prepare_run(args.run_id, pair=args.pair, order=args.order)
            print(json.dumps({"prepared": True, "inference_started": False, "run_dir": str(path), "pair": args.pair, "order": args.order}, ensure_ascii=False)); return 0
        if args.command == "dry-run":
            result = dry_run(args.run_id, args.pair, resolve_codex(args.codex))
            atomic_json(run_path(args.run_id) / "reports" / "dry-run.json", result)
            print(json.dumps(result, ensure_ascii=False, indent=2)); return 0
        if args.command == "run":
            result = run_controller(args.run_id, args.pair, args.authorize_inference, args.codex,
                                    args.max_weekly_pp, args.reserve_pp, args.timeout_seconds)
            print(json.dumps({"dry_run": not args.authorize_inference, "run_id": result.get("run_id", args.run_id),
                              "inference_started": any(a.get("inference_started") is True for a in result.get("actions", [])),
                              "session_created": any(a.get("session_created") is True for a in result.get("actions", [])),
                              "guard_block": result.get("last_guard_block"), "statuses": {a["key"]: a["status"] for a in result.get("actions", [])}}, ensure_ascii=False, indent=2)); return 0
        state = record_human_review(args.run_id, args.task, args.arm, args.decision, args.notes)
        print(json.dumps({"recorded": True, "task": args.task, "arm": args.arm, "human_review": next(a["human_review"] for a in state["actions"] if a["key"] == f"{args.task}-{args.arm}")}, ensure_ascii=False)); return 0
    except (OSError, ValueError, GuardError, json.JSONDecodeError) as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr); return 2


if __name__ == "__main__":
    raise SystemExit(main())


