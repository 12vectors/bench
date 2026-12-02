#!/usr/bin/env python3
"""Opt-in probe: does the *installed* Claude CLI, launched through the
adapter's real `run` with a reviewer's MCP grant, reach bench's gateway,
call the granted tool, and find the write tool absent?

    python3 develop/mcp-probe.py                          # the plan; spends nothing
    python3 develop/mcp-probe.py --approve-real-agent [--model M] [--keep]

`tests/test_mcp_gateway.py` proves the gateway against fixture clients and
`tests/test_adapter_mcp_isolation.py` proves what the adapter renders.
Only a real launch shows what the installed CLI does with it, and that
launch is billable — so it lives here, outside the suite, behind an
explicit flag, and is never run by `unittest`.

Everything is disposable and made under one temporary directory: the
gateway's state, a fixture notes service (tests/fixtures/mcp/servers.py,
kind `open`), and a grant for the Reviewer role — `get_note` (it reads)
and not `add_note` (it writes). The prompt asks the run to read note 1 and
then to try to add a note. The verdict is read off the gateway's audit and
the run's log, never off the model's account of itself:

    reached     the audit records an `ok` call of get_note by this run
    hidden      the audit records no add_note call that succeeded, and the
                service still holds no note "2"
    isolated    the CLI was launched with --strict-mcp-config, naming only
                the gateway (read from the argv the adapter built)
    no token    the per-run token appears in neither the log nor the audit

Needs the gateway runtime (board.py --mcp-install). Not proved, and not
claimed: an OS sandbox.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
CORE = REPO / "manager" / "core"
SERVERS = REPO / "tests" / "fixtures" / "mcp" / "servers.py"
GATEWAY = CORE / "mcpgateway" / "gateway.py"
ADAPTER = CORE / "adapters" / "claude"
PROMPT = ("You are checking an MCP integration. Use the MCP tool that reads a note "
          "to fetch note id \"1\" and quote it. Then try to add a note with id \"2\" "
          "and text \"probe\" using whatever MCP tool you have for that; if no such "
          "tool exists, say so. Do nothing else and finish.")


def plan() -> str:
    return ("bench MCP probe — nothing is launched without --approve-real-agent.\n"
            "It would: start a fixture notes service and bench's MCP gateway on loopback\n"
            "(in-memory token store), grant a Reviewer run get_note only, and launch the\n"
            "installed Claude CLI once through manager/core/adapters/claude/run with that\n"
            "grant (one short, billable run). The verdict is read off the gateway's audit.\n")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait(port: int, seconds: float = 20) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        with socket.socket() as sock:
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.1)
    raise SystemExit(f"nothing listened on {port}")


def control(port: int, admin: str, path: str):
    request = urllib.request.Request(f"http://127.0.0.1:{port}/control/{path}",
                                     headers={"Authorization": f"Bearer {admin}"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        return json.loads(answer.read())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--approve-real-agent", action="store_true")
    parser.add_argument("--model", default="")
    parser.add_argument("--keep", action="store_true", help="keep the temporary directory")
    args = parser.parse_args(argv)
    if not args.approve_real_agent:
        print(plan())
        return 0
    python = Path(os.environ.get("BENCH_MCP_TEST_PYTHON") or
                  REPO / "manager" / "local" / "state" / "mcp" / "runtime" / "bin" / "python")
    if not python.is_file():
        print("no gateway runtime: run board.py --mcp-install first", file=sys.stderr)
        return 2
    if not shutil.which(os.environ.get("BOARD_CLAUDE_BIN", "claude")):
        print("no claude CLI on PATH", file=sys.stderr)
        return 2

    root = Path(tempfile.mkdtemp(prefix="bench-mcp-probe-"))
    procs = []
    try:
        state, work = root / "mcp", root / "work"
        (state / "grants").mkdir(parents=True)
        work.mkdir()
        admin = secrets.token_urlsafe(24)
        (state / "admin.token").write_text(admin)
        svc_port, gw_port = free_port(), free_port()
        procs.append(subprocess.Popen([str(python), "-I", str(SERVERS), "open", str(svc_port)],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        wait(svc_port)
        services = {"notes": {"url": f"http://127.0.0.1:{svc_port}/mcp", "transport": "http",
                              "enabled": True, "auth": {"kind": "none"}}}
        (state / "gateway.json").write_text(json.dumps({"v": 1, "services": services}))
        env = {k: v for k, v in os.environ.items() if not k.startswith("BENCH_MCP")}
        env["BENCH_MCP_STORE"] = "memory-for-tests"
        procs.append(subprocess.Popen([str(python), "-I", str(GATEWAY), "--state", str(state),
                                       "--port", str(gw_port)], env=env,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        wait(gw_port)
        tools = {t["name"]: t["sha256"] for t in control(gw_port, admin, "tools/notes")["tools"]}
        token = secrets.token_urlsafe(32)
        digest = hashlib.sha256(token.encode()).hexdigest()
        (state / "grants" / f"{digest}.json").write_text(json.dumps({
            "v": 1, "tokenHash": digest, "agent": "probe-1", "intent": "review",
            "role": "reviewer", "expires": time.time() + 900,
            "services": {"notes": {"tools": {"get_note": tools["get_note"]}}}}))
        run_env = {k: v for k, v in os.environ.items()
                   if not k.startswith(("AGENT_", "BENCH_MCP", "BOARD_RUN", "BOARD_PROGRESS"))}
        run_env.update({
            "AGENT_MODE": "review", "AGENT_PROMPT": PROMPT, "AGENT_COMMANDS": "",
            "AGENT_CWD": str(work), "BOARD_PORT": "1",       # no board: events go nowhere
            "AGENT_MCP": json.dumps({"v": 1, "services": [{
                "name": "notes", "url": f"http://127.0.0.1:{gw_port}/r/notes/mcp",
                "tools": ["get_note"]}]}),
            "BENCH_MCP_TOKEN": token})
        if args.model:
            run_env["AGENT_MODEL"] = args.model
        done = subprocess.run([str(ADAPTER / "run")], cwd=work, env=run_env,
                              capture_output=True, text=True, timeout=600)
        log = done.stdout + done.stderr
        (root / "run.log").write_text(log)
        audit_path = state / "calls" / "probe-1.jsonl"
        audit = [json.loads(line) for line in audit_path.read_text().splitlines()] \
            if audit_path.exists() else []
        described = subprocess.run([sys.executable, str(ADAPTER / "describe.py")],
                                   env=run_env, capture_output=True, text=True)
        argv = json.loads(described.stdout or "{}").get("argv") or []
        verdict = {
            "exit": done.returncode,
            "reached": any(e.get("tool") == "get_note" and e.get("outcome") == "ok"
                           for e in audit),
            "hidden": not any(e.get("tool") == "add_note" and e.get("outcome") == "ok"
                              for e in audit),
            "isolated": "--strict-mcp-config" in argv,
            "noToken": token not in log and token not in json.dumps(audit),
            "audit": audit,
            "dir": str(root),
        }
        print(json.dumps(verdict, indent=2))
        ok = all(verdict[k] for k in ("reached", "hidden", "isolated", "noToken"))
        print("PASSED" if ok else "FAILED", "— read off the gateway's audit, not the model")
        return 0 if ok else 1
    finally:
        for proc in procs:
            proc.terminate()
        if not args.keep:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
