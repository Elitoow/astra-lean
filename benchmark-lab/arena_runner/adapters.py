from __future__ import annotations

import json
import hashlib
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from controller import benchmark_controller as bc

STABLE_CLI = "0.177.4"
ALPHA_VERSION = "0.9.0-alpha.1"
STAGING_PLUGIN_ID = "astra-lean@astra-lean-arena"
STAGING_MARKETPLACE_ID = "astra-lean-arena"
MODEL_CATALOG = {
    "Astra": "gpt-6.3-astra",
    "Sol": "gpt-6.2-sol",
    "Terra": "gpt-6.1-terra",
    "Luna": "gpt-6-luna",
}


def _plugin_tree_hashes(root:Path)->tuple[dict[str,str],int]:
    """Hash distributed plugin files while excluding only runtime Python bytecode."""
    if root.is_symlink() or not root.is_dir():raise bc.GuardError(f"plugin tree missing or symlink: {root}")
    hashes={};ignored=0
    for path in sorted(root.rglob("*")):
        if path.is_symlink():raise bc.GuardError("symlink refused in plugin tree")
        if not path.is_file():continue
        relative=path.relative_to(root)
        if "__pycache__" in relative.parts or path.suffix.lower() in (".pyc",".pyo"):
            ignored+=1;continue
        hashes[relative.as_posix()]=bc.sha256_file(path)
    return hashes,ignored

PARTICIPANT_CATALOG = [
    {"id":"ponytail","version":"5.4.0","status":"partial","reason":"isolated plugin lifecycle only"},
    {"id":"caveman","version":"5.1.0","status":"blocked","reason":"provider/proxy routes and mixed license need review"},
    {"id":"rtk","version":"1.3.0","status":"blocked","reason":"hooks not runtime-qualified"},
    {"id":"headroom","version":"0.46.0","status":"blocked","reason":"proxy route prohibited; MCP route unqualified"},
    {"id":"context-mode","version":"2.2.20","status":"partial","reason":"isolated plugin lifecycle only"},
    {"id":"graphify","version":"0.9.130","status":"partial","reason":"isolated plugin lifecycle only"},
    {"id":"serena","version":"2.1.0","status":"blocked","reason":"MCP/dependencies unqualified"},
    {"id":"tokeneconomizer","version":"0.1.0","status":"blocked","reason":"declared Codex compatibility ends before 0.177.4"},
    {"id":"astra-lean","version":ALPHA_VERSION,"status":"operational_offline","reason":"P09.8 adapter; isolated lifecycle/runtime qualification required"},
    {"id":"codex-native","version":STABLE_CLI,"status":"operational_offline","reason":"P09.8 adapter; ChatGPT entitlement remains host-gated"},
]


class AdapterError(RuntimeError):
    pass


@dataclass
class AdapterContext:
    lab_root: Path
    candidate_root: Path
    code_home: Path | None = None
    cli_version: str | None = None
    auth: dict | None = None
    plugin_inventory: dict | None = None
    controller: Any = bc
    cli_path: Path | None = None
    runner_owned_home: bool = False


class WorkloadAdapter(Protocol):
    adapter_id: str
    display_name: str
    version: str
    arm: str
    plugin_id: str | None

    def prepare_environment(self, context: AdapterContext) -> dict: ...
    def check_compatibility(self, context: AdapterContext) -> dict: ...
    def configure(self, model: str, reasoning_effort: str) -> list[str]: ...
    def command(self, cli: Path, action: dict, workspace: Path, prompt: str,
                model: str, reasoning_effort: str) -> list[str]: ...
    def collect_metrics(self, event_path: Path, controller: Any = bc) -> dict: ...
    def verify_tool_usage(self, metrics: dict) -> dict: ...
    def evaluate_quality(self, run_dir: Path, action: dict, evaluator=None) -> dict: ...
    def cleanup(self, context: AdapterContext) -> dict: ...
    def rollback_environment(self, context: AdapterContext) -> dict: ...


class BaseCodexAdapter:
    adapter_id = ""
    display_name = ""
    version = STABLE_CLI
    arm = "A"
    plugin_id: str | None = None

    def prepare_environment(self, context: AdapterContext) -> dict:
        return {"status":"ready","changes":[],"isolated":True}

    def check_compatibility(self, context: AdapterContext) -> dict:
        version = context.cli_version
        if version != STABLE_CLI:
            return {"ok":False,"reason":"codex_stable_version_mismatch","observed_cli_version":version}
        runtime=self.inspect_runtime(context.cli_path)
        if not runtime["ok"]:return runtime
        return {"ok":True,"reason":"codex_cli_stable_version_and_runtime_bundle_matched",
                "observed_cli_version":version,"runtime":runtime}

    @staticmethod
    def inspect_runtime(cli_path:Path|None)->dict:
        if cli_path is None:return {"ok":False,"reason":"codex_cli_path_unavailable"}
        cli=Path(cli_path).resolve()
        if not cli.is_file():return {"ok":False,"reason":"codex_cli_executable_missing"}
        host=cli.parent/"codex-code-mode-host.exe"
        if not host.is_file():return {"ok":False,"reason":"codex_code_mode_host_missing","expected_path":str(host)}
        root=cli.parent.parent if cli.parent.name.lower()=="bin" else cli.parent
        manifest_path=root/"codex-package.json"
        if not manifest_path.is_file():return {"ok":False,"reason":"codex_runtime_manifest_missing"}
        try:manifest=json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError,json.JSONDecodeError):return {"ok":False,"reason":"codex_runtime_manifest_invalid"}
        expected_entrypoint=(root/manifest.get("entrypoint","" )).resolve()
        if manifest.get("version")!=STABLE_CLI or expected_entrypoint!=cli:
            return {"ok":False,"reason":"codex_runtime_manifest_mismatch"}
        exec_server=root/manifest.get("execServer","bin/codex-exec-server.exe")
        resources=root/manifest.get("resourcesDir","codex-resources")
        required=(exec_server,resources/"codex-command-runner.exe",resources/"codex-windows-sandbox-setup.exe")
        missing=[str(path) for path in required if not path.is_file()]
        if missing:return {"ok":False,"reason":"codex_runtime_helper_missing","missing_paths":missing}
        return {"ok":True,"package_version":manifest["version"],"entrypoint":str(cli),
            "code_mode_host":str(host),"exec_server":str(exec_server),
            "windows_command_runner":str(required[1]),"windows_sandbox_setup":str(required[2])}

    def configure(self, model: str, reasoning_effort: str) -> list[str]:
        if model not in MODEL_CATALOG.values():
            raise AdapterError("model must be one of the four Arena catalog slugs")
        if reasoning_effort != "medium":
            raise AdapterError("ARENA-01 reasoning effort is fixed at medium")
        plugin_id = self.plugin_id or STAGING_PLUGIN_ID
        enabled = self.plugin_id is not None
        return [
            'approval_policy="never"',
            'model_reasoning_effort="medium"',
            "sandbox_workspace_write.network_access=false",
            "plugins._default.enabled=false",
            f'plugins."{plugin_id}".enabled={str(enabled).lower()}',
        ]

    def command(self, cli: Path, action: dict, workspace: Path, prompt: str,
                model: str, reasoning_effort: str) -> list[str]:
        return bc.command_for(cli, {"arm":self.arm,"engine":"native"},workspace,prompt,
            plugin_id=self.plugin_id or STAGING_PLUGIN_ID,model=model,reasoning_effort=reasoning_effort)

    def collect_metrics(self, event_path: Path, controller: Any = bc) -> dict:
        parsed=controller.parse_cli_jsonl(event_path)
        usage=parsed.get("usage") or {}
        return {"cli_json_usage":usage,"input_tokens":usage.get("input_tokens"),
            "cached_input_tokens":usage.get("cached_input_tokens"),"output_tokens":usage.get("output_tokens"),
            "reasoning_output_tokens":usage.get("reasoning_output_tokens"),"total_tokens":usage.get("total_tokens"),
            "turns":parsed.get("turns"),"thread_ids":parsed.get("thread_ids",[]),
            "tool_calls":parsed.get("tool_calls"),"tool_calls_by_type":parsed.get("tool_calls_by_type",{}),
            "lean_tool_calls":parsed.get("lean_tool_calls",{}),"tool_audit":parsed.get("tool_audit",{}),
            "command_output_bytes_delivered_to_model":parsed.get("command_output_bytes_delivered_to_model"),
            "malformed_events":parsed.get("malformed_events"),"event_parse":parsed}

    def verify_tool_usage(self, metrics: dict) -> dict:
        return {"status":"not_applicable","effective_calls":0,"output_evidence_status":
            metrics.get("tool_audit",{}).get("output_evidence_status","inconclusive"),
            "note":"Native arm has no Astra tool usage requirement."}

    def evaluate_quality(self, run_dir: Path, action: dict, evaluator=None) -> dict:
        return (evaluator or bc.evaluate_workspace)(run_dir,action)

    def cleanup(self, context: AdapterContext) -> dict:
        return {"status":"complete","persistent_config_changes":False,"artifacts_preserved":True}

    def rollback_environment(self, context: AdapterContext) -> dict:
        return {"status":"not_required","reason":"adapter uses per-invocation configuration only"}


class CodexNativeAdapter(BaseCodexAdapter):
    adapter_id="codex-native"
    display_name="Codex Native"
    version=STABLE_CLI
    arm="A"


class AstraLeanAdapter(BaseCodexAdapter):
    adapter_id="astra-lean"
    display_name="Astra Lean"
    version=ALPHA_VERSION
    arm="B"
    plugin_id=STAGING_PLUGIN_ID

    def check_compatibility(self, context: AdapterContext) -> dict:
        cli_check=super().check_compatibility(context)
        if not cli_check["ok"]:
            return cli_check
        manifest=context.candidate_root/"plugins"/"astra-lean"/"plugin.json"
        if not manifest.is_file():
            return {"ok":False,"reason":"alpha_plugin_manifest_missing"}
        try:
            plugin=json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError,json.JSONDecodeError):
            return {"ok":False,"reason":"alpha_plugin_manifest_invalid"}
        if plugin.get("name")!="astra-lean" or plugin.get("version")!=ALPHA_VERSION:
            return {"ok":False,"reason":"alpha_plugin_version_mismatch","observed_version":plugin.get("version")}
        if context.plugin_inventory is None:
            return {"ok":False,"reason":"isolated_alpha_plugin_not_verified"}
        if context.plugin_inventory.get("source_cache_match") is not True:
            return {"ok":False,"reason":"alpha_source_cache_mismatch"}
        if context.plugin_inventory.get("plugin_id")!=STAGING_PLUGIN_ID or context.plugin_inventory.get("version")!=ALPHA_VERSION:
            return {"ok":False,"reason":"isolated_alpha_plugin_identity_mismatch"}
        return {"ok":True,"reason":"stable_cli_and_isolated_alpha_source_cache_matched",
                "plugin_id":context.plugin_inventory["plugin_id"],"version":context.plugin_inventory["version"]}

    def verify_tool_usage(self, metrics: dict) -> dict:
        audit=metrics.get("tool_audit") or {}
        status=audit.get("output_evidence_status")
        calls=metrics.get("lean_tool_calls") or {}
        # lean_tool_calls is derived from the same audit rows; summing both
        # would double-count each successful event.
        if isinstance(calls,dict) and calls:
            effective=sum(int(value or 0) for value in calls.values())
        else:
            tools=audit.get("tools") if isinstance(audit.get("tools"),dict) else {}
            effective=sum(int((row.get("counts") or {}).get("success",0) or 0)
                          for row in tools.values() if isinstance(row,dict))
        if effective:
            result="used"
        elif status=="complete":
            result="not_used"
        else:
            result="inconclusive"
        return {"status":result,"effective_calls":effective,"output_evidence_status":status,
                "forced_use":False}

    def prepare_environment(self, context: AdapterContext) -> dict:
        if context.code_home is None:
            return {"status":"blocked","reason":"isolated_CODEX_HOME_required"}
        if not context.runner_owned_home:
            return {"status":"blocked","reason":"runner_owned_isolated_home_required"}
        if context.cli_path is None:
            return {"status":"blocked","reason":"official_codex_cli_required"}
        if context.cli_version!=STABLE_CLI:
            return {"status":"blocked","reason":"codex_stable_version_mismatch","observed_cli_version":context.cli_version}
        marker=context.code_home/".astra-arena-owned.json"
        try:owner=json.loads(marker.read_text(encoding="utf-8"))
        except (OSError,json.JSONDecodeError):return {"status":"blocked","reason":"isolated_home_ownership_marker_missing"}
        if (owner.get("campaign_id")!="ARENA-01" or owner.get("purpose")!="disposable Arena CLI environment"
                or owner.get("run_id")!=context.code_home.name or context.code_home.parent.name!="homes"):
            return {"status":"blocked","reason":"isolated_home_ownership_marker_invalid"}
        return self.install_into_isolated_home(context.cli_path,context.candidate_root,context.code_home,runner_owned_home=True)

    def cleanup(self, context: AdapterContext) -> dict:
        result=self.rollback_environment(context,cli=context.cli_path,runner_owned_home=context.runner_owned_home)
        result["artifacts_preserved"]=True
        return result

    @staticmethod
    def find_installed_cache(code_home: Path) -> Path | None:
        cache=code_home/"plugins"/"cache"
        if not cache.is_dir(): return None
        matches=[]
        for manifest in cache.rglob("plugin.json"):
            try:
                data=json.loads(manifest.read_text(encoding="utf-8"))
            except (OSError,json.JSONDecodeError):
                continue
            if data.get("name")=="astra-lean" and data.get("version")==ALPHA_VERSION:
                installed=manifest.parent
                # Cache identity is part of qualification. A matching version
                # under another marketplace is a different source.
                if len(installed.parents)>1 and installed.parents[1].name==STAGING_MARKETPLACE_ID:
                    matches.append(installed)
        return matches[0] if len(matches)==1 else None

    def compare_source_cache(self, candidate_root: Path, code_home: Path) -> dict:
        source=candidate_root/"plugins"/"astra-lean"
        installed=self.find_installed_cache(code_home)
        if installed is None:
            return {"source_cache_match":False,"reason":"isolated_alpha_cache_not_found_or_ambiguous"}
        try:
            source_hashes,_=_plugin_tree_hashes(source)
            cache_hashes,ignored_runtime_files=_plugin_tree_hashes(installed)
        except (OSError,bc.GuardError) as exc:
            return {"source_cache_match":False,"reason":type(exc).__name__}
        match=source_hashes==cache_hashes
        try: cache_manifest=json.loads((installed/"plugin.json").read_text(encoding="utf-8"))
        except (OSError,json.JSONDecodeError): cache_manifest={}
        marketplace_id=installed.parents[1].name
        plugin_id=(f"{cache_manifest.get('name')}@{marketplace_id}"
                   if cache_manifest.get("name") and marketplace_id else None)
        return {"source_cache_match":match,"plugin_id":plugin_id,"version":cache_manifest.get("version"),
            "source_sha256":bc.sha256_bytes(json.dumps(source_hashes,sort_keys=True).encode()),
            "cache_sha256":bc.sha256_bytes(json.dumps(cache_hashes,sort_keys=True).encode()),
            "ignored_runtime_bytecode_files":ignored_runtime_files,
            "reason":"matched" if match else "distributed_file_inventory_or_digest_mismatch"}

    def install_into_isolated_home(self, cli: Path, candidate_root: Path, code_home: Path,
                                   *, runner_owned_home: bool, command_runner=subprocess.run) -> dict:
        if not runner_owned_home:
            raise AdapterError("plugin installation requires an explicitly runner-owned isolated CODEX_HOME")
        code_home=code_home.resolve()
        try:ownership=json.loads((code_home/".astra-arena-owned.json").read_text(encoding="utf-8"))
        except (OSError,json.JSONDecodeError) as exc:raise AdapterError("runner-owned CODEX_HOME marker is required") from exc
        if (ownership.get("campaign_id")!="ARENA-01" or ownership.get("purpose")!="disposable Arena CLI environment"
                or ownership.get("run_id")!=code_home.name or code_home.parent.name!="homes"):
            raise AdapterError("CODEX_HOME ownership marker mismatch")
        code_home.mkdir(parents=True,exist_ok=True)
        # Keep the release immutable: make a per-home marketplace snapshot and
        # set its declared name to the production marketplace ID. This permits
        # a realistic source-precedence check without touching active metadata.
        source_root=code_home/"arena-sources"/"astra-lean-0.9.0-alpha.1"
        if source_root.exists():
            raise AdapterError("isolated source already exists; preserve it and use a fresh CODEX_HOME")
        import shutil
        shutil.copytree(candidate_root.resolve(),source_root,ignore=shutil.ignore_patterns("__pycache__","*.pyc"))
        marketplace=source_root/".agents"/"plugins"/"marketplace.json"
        data=json.loads(marketplace.read_text(encoding="utf-8"));data["name"]=STAGING_MARKETPLACE_ID
        marketplace.write_text(json.dumps(data,indent=2)+"\n",encoding="utf-8")
        env=os.environ.copy();env["CODEX_HOME"]=str(code_home)
        commands=[[str(cli),"plugin","marketplace","add",str(source_root)],
                  [str(cli),"plugin","add",STAGING_PLUGIN_ID]]
        outputs=[]
        for command in commands:
            result=command_runner(command,cwd=str(source_root),env=env,capture_output=True,text=True,check=False,timeout=60)
            outputs.append({"command":command[1:4],"exit_code":result.returncode})
            if result.returncode:
                raise AdapterError("isolated plugin installation failed; preserve its artifacts for inspection")
        listed=command_runner([str(cli),"plugin","list","--json"],cwd=str(source_root),env=env,
            capture_output=True,text=True,check=False,timeout=60)
        if listed.returncode:
            raise AdapterError("isolated plugin inventory failed; preserve its artifacts for inspection")
        try:inventory=json.loads(listed.stdout or "{}")
        except json.JSONDecodeError as exc:raise AdapterError("isolated plugin inventory was not valid JSON") from exc
        installed=[row for row in inventory.get("installed",[]) if row.get("pluginId")==STAGING_PLUGIN_ID]
        if len(installed)!=1 or installed[0].get("version")!=ALPHA_VERSION or installed[0].get("enabled") is not True:
            raise AdapterError("isolated plugin id, version or enabled state did not match the staged Alpha")
        source_path=Path(installed[0].get("source",{}).get("path","" )).resolve()
        if source_path!= (source_root/"plugins"/"astra-lean").resolve():
            raise AdapterError("Codex resolved the plugin from an unexpected source; preserve artifacts")
        cache=self.find_installed_cache(code_home)
        if cache is None or _plugin_tree_hashes(cache)[0]!=_plugin_tree_hashes(source_path)[0]:
            raise AdapterError("installed source/cache inventory mismatch; preserve artifacts")
        return {"installed":True,"plugin_id":STAGING_PLUGIN_ID,"version":ALPHA_VERSION,
                "code_home":str(code_home),"commands":outputs,"auth_touched":False,
                "source_cache_match":True,"source_root":str(source_path)}

    def rollback_environment(self, context: AdapterContext, *, cli: Path | None = None,
                             runner_owned_home: bool = False, command_runner=subprocess.run) -> dict:
        if not runner_owned_home:
            return {"status":"blocked","reason":"refusing to alter a CODEX_HOME not owned by this runner"}
        if cli is None or context.code_home is None:
            raise AdapterError("rollback requires CLI and isolated CODEX_HOME")
        try:ownership=json.loads((context.code_home/".astra-arena-owned.json").read_text(encoding="utf-8"))
        except (OSError,json.JSONDecodeError):return {"status":"blocked","reason":"isolated_home_ownership_marker_missing"}
        if (ownership.get("campaign_id")!="ARENA-01" or ownership.get("purpose")!="disposable Arena CLI environment"
                or ownership.get("run_id")!=context.code_home.name or context.code_home.parent.name!="homes"):
            return {"status":"blocked","reason":"isolated_home_ownership_marker_invalid"}
        env=os.environ.copy();env["CODEX_HOME"]=str(context.code_home)
        outcomes=[]
        for args in (["plugin","remove",STAGING_PLUGIN_ID],["plugin","marketplace","remove",STAGING_MARKETPLACE_ID]):
            result=command_runner([str(cli),*args],cwd=str(context.code_home/"arena-sources"/"astra-lean-0.9.0-alpha.1"),env=env,
                                  capture_output=True,text=True,check=False,timeout=60)
            outcomes.append({"operation":args[:2],"exit_code":result.returncode})
            if result.returncode:
                return {"status":"incomplete","commands":outcomes,"auth_preserved":True}
        return {"status":"complete","commands":outcomes,"auth_preserved":True}


class AdapterRegistry:
    def __init__(self,operational: list[WorkloadAdapter],participant_catalog=None):
        self._adapters={adapter.adapter_id:adapter for adapter in operational}
        if len(self._adapters)!=len(operational): raise ValueError("duplicate adapter id")
        self.participant_catalog=list(participant_catalog or PARTICIPANT_CATALOG)
        self.operational_ids=tuple(self._adapters)
        self.unavailable_ids=tuple(row["id"] for row in self.participant_catalog if row["id"] not in self._adapters)

    def get(self,adapter_id:str)->WorkloadAdapter:
        try:return self._adapters[adapter_id]
        except KeyError:raise AdapterError(f"adapter unavailable: {adapter_id}") from None
