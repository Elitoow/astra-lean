from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

LAB=Path(__file__).resolve().parents[2]
DIST=LAB.parent.parent/"dist"/"Astra-Lean-v0.9.0-alpha.1-clean"

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

class AlphaDistributionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix="astra-alpha-package-")
        self.root=Path(self.temp.name);self.package=self.root/"package"
        shutil.copytree(DIST,self.package)
    def tearDown(self):self.temp.cleanup()

    def test_all_84_payload_files_match_manifest_and_one_manifest_is_bookkeeping(self):
        manifest=json.loads((self.package/"P097-CANDIDATE-MANIFEST.json").read_text(encoding="utf-8"))
        expected={row["path"]:row["sha256"] for row in manifest["files"]}
        actual={p.relative_to(self.package).as_posix():sha(p) for p in self.package.rglob("*") if p.is_file() and p.name!="P097-CANDIDATE-MANIFEST.json"}
        self.assertEqual(manifest["file_count"],84);self.assertEqual(len(actual),84);self.assertEqual(actual,expected)
        self.assertEqual(manifest["version"],"0.9.0-alpha.1")

    def test_clean_install_duplicate_refusal_uninstall_and_previous_version_rollback(self):
        install=self.package/"install.py";home=self.root/"home"
        old=home/".agents"/"skills"/"astra-lean";old.mkdir(parents=True);(old/"prior-version.txt").write_text("0.8.0",encoding="utf-8")
        backup=self.root/"rollback-v080";shutil.copytree(old,backup)
        shutil.rmtree(old)
        cmd=[sys.executable,str(install),"install","--root",str(home)]
        first=subprocess.run(cmd,capture_output=True,text=True,check=False);self.assertEqual(first.returncode,0,first.stderr)
        marker=json.loads((old/".astra-lean-install.json").read_text(encoding="utf-8"))
        self.assertEqual(marker["version"],"0.9.0-alpha.1")
        duplicate=subprocess.run(cmd,capture_output=True,text=True,check=False);self.assertEqual(duplicate.returncode,2)
        removed=subprocess.run([sys.executable,str(install),"uninstall","--root",str(home)],capture_output=True,text=True,check=False)
        self.assertEqual(removed.returncode,0,removed.stderr);self.assertFalse(old.exists())
        shutil.copytree(backup,old);self.assertEqual((old/"prior-version.txt").read_text(encoding="utf-8"),"0.8.0")

    def test_bypass_and_selective_preprocessing_prompt_routes(self):
        sys.path.insert(0,str(LAB));from controller import benchmark_controller as bc
        prompt="Diagnose the synthetic service failure and propose a verified fix.\n"
        self.assertEqual(bc.route_prompt(prompt,"Bypass"),prompt)
        selective=bc.route_prompt(prompt,"Selective-compact")
        self.assertIn("$astra-lean",selective);self.assertIn(bc.COMPACT_DIRECTIVE,selective);self.assertIn(prompt,selective)
        log=self.root/"fixture.log";log.write_text("start\nerror: sample failure\nrecovered after retry\n",encoding="utf-8")
        result=subprocess.run([sys.executable,str(self.package/"plugins/astra-lean/skills/astra-lean/scripts/log_preview.py"),str(log),"--compact"],capture_output=True,text=True,check=False)
        self.assertEqual(result.returncode,0,result.stderr);self.assertIn("sample failure",result.stdout);self.assertIn("recovered",result.stdout)

    def test_python_core_fallback_does_not_need_optional_node_or_dotnet(self):
        env=os.environ.copy();env["PATH"]=str(Path(sys.executable).parent);env["PYTHONDONTWRITEBYTECODE"]="1"
        focus=self.package/"plugins/astra-lean/skills/astra-lean/scripts/focus.py"
        result=subprocess.run([sys.executable,str(focus),"--help"],capture_output=True,text=True,env=env,check=False)
        self.assertEqual(result.returncode,0,result.stderr);self.assertIn("usage:",result.stdout.lower())

    def test_studio_mcp_initializes_and_lists_tools_resources_without_model_turn(self):
        server=self.package/"plugins/astra-lean/studio/mcp_server.py"
        env=os.environ.copy();env["ASTRA_LEAN_HOME"]=str(self.root/"local-state");env["PYTHONDONTWRITEBYTECODE"]="1"
        proc=subprocess.Popen([sys.executable,str(server)],cwd=server.parent,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            def request(i,method,params=None):
                proc.stdin.write(json.dumps({"jsonrpc":"2.0","id":i,"method":method,"params":params or {}})+"\n");proc.stdin.flush()
                return json.loads(proc.stdout.readline())
            initialized=request(1,"initialize",{"protocolVersion":"2025-11-25"})["result"]
            tools=request(2,"tools/list")["result"]["tools"]
            resources=request(3,"resources/list")["result"]["resources"]
            self.assertEqual(initialized["serverInfo"]["version"],"0.9.0-alpha.1")
            self.assertTrue({"astra_studio","astra_band","astra_current","astra_efficiency"}.issubset({x["name"] for x in tools}))
            self.assertTrue(any(x["uri"]=="ui://astra-lean/band-v070.html" for x in resources))
            self.assertEqual(request(4,"tools/call",{"name":"astra_band","arguments":{}})["result"]["structuredContent"]["data"]["mode"],"balanced")
        finally:
            proc.terminate();proc.wait(timeout=5)
            for stream in (proc.stdin,proc.stdout,proc.stderr):
                if stream:stream.close()

    def test_studio_band_benchmark_and_leaderboard_start_on_loopback(self):
        server=self.package/"plugins/astra-lean/studio/server.py"
        proc=subprocess.Popen([sys.executable,str(server),"--no-browser"],cwd=server.parent,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        try:
            line=proc.stdout.readline().strip();self.assertIn("http://127.0.0.1:",line)
            base=line.split(": ",1)[1]
            for route,needle in (("","Astra Lean"),("band","Band"),("benchmark","Benchmark"),("arena-leaderboard","ARENA")):
                with urlopen(base+route,timeout=5) as response:
                    body=response.read().decode("utf-8");self.assertEqual(response.status,200);self.assertIn(needle,body)
            with urlopen(base+"profile",timeout=5) as response:self.assertEqual(response.status,200)
            request=Request(base+"shutdown",data=b"{}",headers={"Content-Type":"application/json"},method="POST")
            with urlopen(request,timeout=5):pass
        finally:
            if proc.poll() is None:proc.terminate()
            proc.wait(timeout=5)
            if proc.stdout:proc.stdout.close()
            if proc.stderr:proc.stderr.close()

if __name__=="__main__":unittest.main()
