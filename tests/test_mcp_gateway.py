"""The MCP gateway, run for real against fixture services.

Skipped unless a gateway runtime exists: `BENCH_MCP_TEST_PYTHON` naming its
interpreter, or the one `board.py --mcp-install` builds under
manager/local/state/mcp/runtime/. Nothing here installs anything.

What it holds, end to end and over real HTTP:
- discovery reads an OAuth service's protected-resource and
  authorization-server metadata, and stores nothing;
- sign-in runs dynamic registration and PKCE, and the tokens land in the
  token store and nowhere else; renewal refreshes them before expiry;
- an agent's token sees only its granted tools, an ungranted call is
  refused and recorded, a revoked or wrong token gets 401, a foreign Host
  421; a drifted definition is withheld and refused;
- a static API key is held by the gateway, not the agent;
- the encrypted-file store refuses without its passphrase and keeps no
  token in plaintext; with no keystore, keyring is refused by name.

Run with: python3 -m unittest discover -s tests
"""

import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
GATEWAY = REPO / "manager" / "core" / "mcpgateway" / "gateway.py"
SERVERS = REPO / "tests" / "fixtures" / "mcp" / "servers.py"
REDIRECT = "http://127.0.0.1:26071/settings/mcp/callback"
ADMIN = "admin-for-tests"


def _runtime() -> str | None:
    named = os.environ.get("BENCH_MCP_TEST_PYTHON")
    if named and Path(named).is_file():
        return named
    built = REPO / "manager" / "local" / "state" / "mcp" / "runtime" / "bin" / "python"
    return str(built) if built.is_file() else None


PYTHON = _runtime()

AGENT = r'''
import asyncio, json, sys
from mcp.client.client import Client
from mcp.client.streamable_http import streamable_http_client, create_mcp_http_client
async def main(url, token, calls):
    c = Client(streamable_http_client(url, http_client=create_mcp_http_client(
        headers={"Authorization": f"Bearer {token}"})))
    out = {}
    async with c:
        out["tools"] = sorted(t.name for t in (await c.list_tools()).tools)
        for name, args in calls:
            r = await c.call_tool(name, args)
            out[name] = {"error": bool(r.is_error), "text": r.content[0].text}
    print(json.dumps(out))
asyncio.run(main(sys.argv[1], sys.argv[2], json.loads(sys.argv[3])))
'''


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait(port: int, seconds: float = 20) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.1)
    raise RuntimeError(f"nothing listened on {port}")


@unittest.skipUnless(PYTHON, "no gateway runtime (python3 manager/core/board.py --mcp-install, "
                     "or set BENCH_MCP_TEST_PYTHON)")
class Gateway(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.state = Path(self._tmp.name) / "mcp"
        (self.state / "grants").mkdir(parents=True)
        (self.state / "admin.token").write_text(ADMIN)
        self.services = {}
        self._logs = []

    def spawn(self, argv, env=None) -> subprocess.Popen:
        log = open(Path(self._tmp.name) / f"proc-{len(self._logs)}.log", "wb")
        self._logs.append(log)
        self.addCleanup(log.close)
        proc = subprocess.Popen([PYTHON, "-I", *argv], stdout=subprocess.DEVNULL,
                                stderr=log, env=env)
        self.addCleanup(self._stop, proc)
        return proc

    @staticmethod
    def _stop(proc):
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()

    def _procs_on(self, port):
        return [p for p, at in getattr(self, "_served", []) if at == port]

    def service_again(self, name, kind, port, lifetime=3600):
        for _ in range(50):
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) != 0:
                    break
            time.sleep(0.1)
        proc = self.spawn([str(SERVERS), kind, str(port), str(lifetime)])
        self._served = getattr(self, "_served", []) + [(proc, port)]
        _wait(port)

    def service(self, name, kind, lifetime=3600, auth=None) -> int:
        port = _port()
        proc = self.spawn([str(SERVERS), kind, str(port), str(lifetime)])
        self._served = getattr(self, "_served", []) + [(proc, port)]
        _wait(port)
        base = f"http://127.0.0.1:{port}"
        self.services[name] = {"url": f"{base}/mcp", "transport": "http",
                               "enabled": True, "auth": auth or {"kind": "none"}}
        if kind == "oauth":
            self.services[name]["auth"] = {
                "kind": "oauth", "scopes": ["notes"], "tokenEndpoint": f"{base}/token",
                "resource": f"{base}/mcp"}
        elif kind == "confidential":
            self.services[name]["auth"] = {
                "kind": "oauth", "scopes": ["notes"], "tokenEndpoint": f"{base}/token",
                "resource": f"{base}/mcp", "registration": "pre-registered",
                "clientId": "bench-fixture", "clientAuth": "client_secret_basic"}
        elif kind == "legacy":
            # what discovery saved: no protected-resource metadata, so no
            # resource, and the token endpoint from the origin's metadata
            self.services[name]["auth"] = {"kind": "oauth", "scopes": ["notes"],
                                           "issuer": base}
        elif kind == "sse":
            self.services[name].update(url=f"{base}/sse", transport="sse")
        (self.state / "gateway.json").write_text(
            json.dumps({"v": 1, "services": self.services}))
        return port

    def gateway(self, store="memory", passphrase=None, idle=None, max_result=None) -> int:
        self.gw_port = _port()
        env = {k: v for k, v in os.environ.items() if not k.startswith("BENCH_MCP")}
        if store == "memory":
            env["BENCH_MCP_STORE"] = "memory-for-tests"
            store = "keyring"
        if passphrase is not None:
            env["BENCH_MCP_PASSPHRASE"] = passphrase
        self.spawn([str(GATEWAY), "--state", str(self.state), "--port",
                    str(self.gw_port), "--store", store]
                   + (["--idle", str(idle)] if idle is not None else [])
                   + (["--max-result", str(max_result)] if max_result else []), env=env)
        _wait(self.gw_port)
        return self.gw_port

    def control(self, path, body=None, method=None):
        url = f"http://127.0.0.1:{self.gw_port}/control/{path}"
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url, data=data, method=method or (
            "POST" if data is not None else "GET"), headers={
            "Authorization": f"Bearer {ADMIN}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=60) as answer:
                return answer.status, json.loads(answer.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def begin(self, name):
        code, begun = self.control("oauth/begin", {"service": name, "redirectUri": REDIRECT})
        self.assertEqual(code, 200, begun)
        self.assertTrue(begun.get("ok"), begun)
        return begun

    def browse(self, begun) -> dict:
        """The "browser": the fixture approves at once and redirects."""
        opener = urllib.request.build_opener(_NoRedirect)
        try:
            opener.open(begun["authorizationUrl"], timeout=20)
            self.fail("expected a redirect")
        except urllib.error.HTTPError as exc:
            location = exc.headers["Location"]
        self.assertTrue(location.startswith(REDIRECT), location)
        return urllib.parse.parse_qs(urllib.parse.urlparse(location).query)

    def sign_in(self, name):
        query = self.browse(self.begin(name))
        code, done = self.control("oauth/complete", {"state": query["state"][0],
                                                     "code": query["code"][0]})
        self.assertTrue(done.get("ok"), done)

    def fixture(self, port, path, post=False) -> str:
        request = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                         data=b"" if post else None,
                                         method="POST" if post else "GET")
        with urllib.request.urlopen(request, timeout=10) as answer:
            return answer.read().decode()

    def status_of(self, name) -> dict:
        _, status = self.control("status")
        return status["services"][name]

    def grant(self, token, tools: dict, *, expires=600, agent="card-7-1"):
        digest = hashlib.sha256(token.encode()).hexdigest()
        path = self.state / "grants" / f"{digest}.json"
        path.write_text(json.dumps({
            "v": 1, "tokenHash": digest, "agent": agent, "intent": "work",
            "expires": time.time() + expires,
            "services": {svc: {"tools": t} for svc, t in tools.items()}}))
        return path

    def approved(self, name) -> dict:
        code, listing = self.control(f"tools/{name}")
        self.assertEqual(code, 200, listing)
        return {t["name"]: t["sha256"] for t in listing["tools"]}

    def agent_raw(self, name, token, calls=()):
        return subprocess.run(
            [PYTHON, "-I", "-c", AGENT, f"http://127.0.0.1:{self.gw_port}/r/{name}/mcp",
             token, json.dumps(list(calls))], capture_output=True, text=True, timeout=120)

    def agent(self, name, token, calls=()):
        done = self.agent_raw(name, token, calls)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        return json.loads(done.stdout)

    def audit(self, agent="card-7-1"):
        path = self.state / "calls" / f"{agent}.jsonl"
        return [json.loads(l) for l in path.read_text().splitlines()] if path.exists() else []

    # ── discovery and sign-in ────────────────────────────────────────
    def test_oauth_discover_sign_in_and_renew(self):
        port = self.service("notes", "oauth", lifetime=20)
        self.gateway()
        code, found = self.control("discover", {"url": f"http://127.0.0.1:{port}/mcp"})
        self.assertEqual(found["auth"], "oauth", found)
        self.assertEqual(found["registration"], "dynamic")
        self.assertEqual(found["scopes"], ["notes"])
        _, status = self.control("status")
        self.assertFalse(status["services"]["notes"]["signedIn"], "discover stores nothing")

        self.sign_in("notes")
        _, status = self.control("status")
        self.assertTrue(status["services"]["notes"]["signedIn"])
        self.assertTrue(status["services"]["notes"]["canRenew"])

        _, renewed = self.control("oauth/renew", {"service": "notes"})
        self.assertTrue(renewed["ok"], renewed)
        self.assertIsNotNone(renewed["lastRefresh"])
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/stats", timeout=10) as r:
            self.assertEqual(r.read().decode(), "1")

        tools = self.approved("notes")
        self.grant("run-1", {"notes": {"get_note": tools["get_note"]}})
        seen = self.agent("notes", "run-1", [["get_note", {"id": "1"}]])
        self.assertEqual(seen["tools"], ["get_note"])
        self.assertEqual(seen["get_note"], {"error": False, "text": "first note"})

    # ── the services the adversarial review named (task: round 3) ────
    def test_a_client_registered_in_advance_signs_in_and_renews_with_basic(self):
        port = self.service("conf", "confidential")
        self.gateway()
        _, found = self.control("discover", {"url": f"http://127.0.0.1:{port}/mcp"})
        self.assertEqual((found["auth"], found["registration"]), ("oauth", "pre-registered"), found)
        self.assertIn("client_secret_basic", found["authMethods"])
        code, begun = self.control("oauth/begin", {"service": "conf", "redirectUri": REDIRECT})
        self.assertEqual((begun["ok"], begun["code"]), (False, "client-needed"), begun)
        self.assertIn("client secret", begun["why"])
        code, _ = self.control("secret/conf", {"clientSecret": "fixture-secret"})
        self.assertEqual(code, 200)
        self.assertTrue(self.status_of("conf")["clientSecret"])
        self.sign_in("conf")
        self.assertTrue(self.status_of("conf")["signedIn"])
        _, renewed = self.control("oauth/renew", {"service": "conf"})
        self.assertTrue(renewed["ok"], renewed)   # HTTP Basic at the token endpoint
        tools = self.approved("conf")
        self.grant("run-1", {"conf": {"get_note": tools["get_note"]}})
        seen = self.agent("conf", "run-1", [["get_note", {"id": "1"}]])
        self.assertEqual(seen["get_note"]["text"], "first note")
        # signing out keeps the secret the operator entered
        self.control("oauth/forget", {"service": "conf"})
        status = self.status_of("conf")
        self.assertFalse(status["signedIn"])
        self.assertTrue(status["clientSecret"])

    def test_a_legacy_service_is_discovered_and_signs_in(self):
        port = self.service("old", "legacy")
        self.gateway()
        _, found = self.control("discover", {"url": f"http://127.0.0.1:{port}/mcp"})
        self.assertEqual(found["auth"], "oauth", found)
        self.assertTrue(found["legacy"])
        self.assertEqual(found["registration"], "dynamic")
        self.sign_in("old")
        tools = self.approved("old")
        self.grant("run-1", {"old": {"get_note": tools["get_note"]}})
        self.assertEqual(self.agent("old", "run-1", [["get_note", {"id": "1"}]])
                         ["get_note"]["text"], "first note")

    def test_discovery_follows_a_redirect_and_finds_an_sse_service(self):
        port = self.service("notes", "open")
        sse = self.service("legacy-sse", "sse")
        self.gateway()
        _, found = self.control("discover", {"url": f"http://127.0.0.1:{port}/moved"})
        self.assertEqual((found["auth"], found["url"]), ("none", f"http://127.0.0.1:{port}/mcp"), found)
        _, found = self.control("discover", {"url": f"http://127.0.0.1:{sse}/sse"})
        self.assertEqual((found["transport"], found["auth"]), ("sse", "none"), found)
        tools = self.approved("legacy-sse")
        self.grant("run-1", {"legacy-sse": {"get_note": tools["get_note"]}})
        self.assertEqual(self.agent("legacy-sse", "run-1", [["get_note", {"id": "1"}]])
                         ["get_note"]["text"], "first note")

    def test_a_refused_token_is_refreshed_once_and_the_call_goes_through(self):
        port = self.service("notes", "oauth")
        self.gateway()
        self.sign_in("notes")
        tools = self.approved("notes")
        self.grant("run-1", {"notes": {"get_note": tools["get_note"]}})
        self.agent("notes", "run-1", [["get_note", {"id": "1"}]])
        self.fixture(port, "/revoke-access", post=True)       # every access token dies
        seen = self.agent("notes", "run-1", [["get_note", {"id": "1"}]])
        self.assertEqual(seen["get_note"], {"error": False, "text": "first note"})
        self.assertEqual(self.fixture(port, "/stats"), "1", "refreshed exactly once")
        status = self.status_of("notes")
        self.assertTrue(status["signedIn"])
        self.assertIsNone(status["rejected"])

    def test_a_token_with_no_lifetime_stays_signed_in_and_renews_when_refused(self):
        port = self.service("notes", "oauth", lifetime=0)
        self.gateway()
        self.sign_in("notes")
        status = self.status_of("notes")
        self.assertTrue(status["signedIn"])
        self.assertFalse(status["expiryKnown"])
        self.assertIsNone(status["expiresAt"])
        tools = self.approved("notes")
        self.grant("run-1", {"notes": {"get_note": tools["get_note"]}})
        self.fixture(port, "/revoke-access", post=True)
        seen = self.agent("notes", "run-1", [["get_note", {"id": "1"}]])
        self.assertEqual(seen["get_note"]["text"], "first note")
        self.assertEqual(self.fixture(port, "/stats"), "1")

    def test_a_declined_sign_in_changes_nothing(self):
        self.service("notes", "oauth")
        self.gateway()
        self.sign_in("notes")
        tools = self.approved("notes")
        begun = self.begin("notes")                       # sign in again …
        self.assertTrue(self.status_of("notes")["signedIn"], "the working tokens are kept")
        code, done = self.control("oauth/complete", {"state": begun["state"],
                                                      "error": "access_denied"})
        self.assertEqual(done["code"], "declined", done)
        deadline = time.time() + 10
        while self.status_of("notes")["pending"] and time.time() < deadline:
            time.sleep(0.1)
        status = self.status_of("notes")
        self.assertFalse(status["pending"], "the waiting sign-in ended")
        self.assertTrue(status["signedIn"])
        self.assertFalse(status["lastFlow"]["ok"])
        self.grant("run-1", {"notes": {"get_note": tools["get_note"]}})
        self.assertEqual(self.agent("notes", "run-1", [["get_note", {"id": "1"}]])
                         ["get_note"]["text"], "first note")

    def test_a_scope_a_call_was_refused_for_is_asked_for_next_time(self):
        port = self.service("notes", "oauth")
        self.gateway()
        self.sign_in("notes")
        self.assertEqual(self.fixture(port, "/last-scope"), "notes",
                         "the operator's scopes, not everything advertised")
        tools = self.approved("notes")
        self.grant("run-1", {"notes": {"get_note": tools["get_note"]}})
        self.fixture(port, "/require-scope", post=True)
        done = self.agent_raw("notes", "run-1", [["get_note", {"id": "1"}]])
        self.assertNotEqual(done.returncode, 0, "the listing fails, saying why")
        self.assertIn("needs the scope notes extra", done.stderr)
        status = self.status_of("notes")
        self.assertEqual(status["needsScope"], "notes extra")
        self.assertFalse(status["signedIn"])
        self.sign_in("notes")
        self.assertEqual(set(self.fixture(port, "/last-scope").split()), {"notes", "extra"})
        status = self.status_of("notes")
        self.assertIsNone(status["needsScope"])
        self.assertTrue(status["signedIn"])
        self.assertEqual(self.agent("notes", "run-1", [["get_note", {"id": "1"}]])
                         ["get_note"]["text"], "first note")

    def test_a_result_over_the_limit_is_cut_not_refused(self):
        self.service("notes", "big")
        self.gateway(max_result=4096)
        tools = self.approved("notes")
        self.grant("run-1", {"notes": {"big": tools["big"]}})
        seen = self.agent("notes", "run-1", [["big", {"n": 20000}], ["big", {"n": 10}]])
        self.assertEqual(seen["big"], {"error": False, "text": "x" * 10})
        audit = self.audit()
        self.assertEqual([e["outcome"] for e in audit if e.get("tool") == "big"],
                         ["truncated", "ok"])
        done = self.agent_raw("notes", "run-1", [["big", {"n": 20000}]])
        cut = json.loads(done.stdout)["big"]
        text = cut["text"]
        # `big` declares an output schema: its structured answer cannot be
        # cut, so the run reads the cut text as an error saying why
        self.assertTrue(cut["error"])
        self.assertIn("cut this result", text)
        self.assertLess(len(text), 4096)

    def test_a_call_is_checked_against_the_runs_last_listing(self):
        port = self.service("notes", "open")
        self.gateway()
        tools = self.approved("notes")
        self.grant("run-1", {"notes": {"get_note": tools["get_note"]}})
        before = self.initializes(port)
        self.agent("notes", "run-1", [["get_note", {"id": "1"}]] * 3)
        self.assertEqual(self.initializes(port) - before, 1)
        # a drift after the listing is still caught: the cached definition
        # matches, so the call goes through; once listed again it is refused
        self.fixture(port, "/flip", post=True)
        seen = self.agent("notes", "run-1", [["get_note", {"id": "1"}]])
        self.assertEqual(seen["tools"], [], "the live listing withholds the changed tool")
        self.assertTrue(seen["get_note"]["error"])
        self.assertIn("tool-changed", seen["get_note"]["text"])

    def initializes(self, port) -> int:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/initializes", timeout=10) as r:
            return int(r.read().decode())

    # ── one upstream session per run and service ─────────────────────
    def test_a_runs_calls_reuse_one_upstream_session(self):
        port = self.service("notes", "open")
        self.gateway()
        tools = self.approved("notes")
        before = self.initializes(port)               # the review listing
        self.grant("run-1", {"notes": {"get_note": tools["get_note"]}})
        self.agent("notes", "run-1", [["get_note", {"id": "1"}], ["get_note", {"id": "1"}]])
        self.agent("notes", "run-1", [["get_note", {"id": "1"}]])
        self.assertEqual(self.initializes(port) - before, 1,
                         "list, three calls and a second agent session ride one upstream")
        # another run never shares it
        self.grant("run-2", {"notes": {"get_note": tools["get_note"]}}, agent="card-8-1")
        self.agent("notes", "run-2", [["get_note", {"id": "1"}]])
        self.assertEqual(self.initializes(port) - before, 2)
        _, status = self.control("status")
        self.assertEqual(status["sessions"]["open"], 2)

    def test_a_revoked_run_loses_its_session(self):
        self.service("notes", "open")
        self.gateway()
        tools = self.approved("notes")
        path = self.grant("run-1", {"notes": {"get_note": tools["get_note"]}})
        self.grant("run-2", {"notes": {"get_note": tools["get_note"]}}, agent="card-8-1")
        self.agent("notes", "run-1", [["get_note", {"id": "1"}]])
        path.unlink()                                   # the run ended
        self.agent("notes", "run-2", [["get_note", {"id": "1"}]])
        _, status = self.control("status")
        self.assertEqual(status["sessions"]["open"], 1, "only run-2's session is left")

    def test_an_idle_session_is_closed(self):
        port = self.service("notes", "open")
        self.gateway(idle=1)
        tools = self.approved("notes")
        before = self.initializes(port)
        self.grant("run-1", {"notes": {"get_note": tools["get_note"]}})
        self.agent("notes", "run-1", [["get_note", {"id": "1"}]])
        time.sleep(2)
        self.agent("notes", "run-1", [["get_note", {"id": "1"}]])
        self.assertEqual(self.initializes(port) - before, 2)

    def test_a_renewed_token_reaches_an_open_session(self):
        port = self.service("notes", "oauth")
        self.gateway()
        self.sign_in("notes")
        tools = self.approved("notes")
        self.grant("run-1", {"notes": {"get_note": tools["get_note"]}})
        self.agent("notes", "run-1", [["get_note", {"id": "1"}]])
        before = self.initializes(port)
        _, renewed = self.control("oauth/renew", {"service": "notes"})
        self.assertTrue(renewed["ok"], renewed)
        seen = self.agent("notes", "run-1", [["get_note", {"id": "1"}]])
        self.assertEqual(seen["get_note"], {"error": False, "text": "first note"})
        self.assertEqual(self.initializes(port), before,
                         "the open session took the renewed token; nothing reopened")

    def test_a_broken_session_is_reopened_once(self):
        port = self.service("notes", "open")
        self.gateway()
        tools = self.approved("notes")
        self.grant("run-1", {"notes": {"get_note": tools["get_note"]}})
        self.agent("notes", "run-1", [["get_note", {"id": "1"}]])
        # the upstream restarts: the pooled session's server-side state is gone
        for proc in self._procs_on(port):
            self._stop(proc)
        self.service_again("notes", "open", port)
        seen = self.agent("notes", "run-1", [["get_note", {"id": "1"}]])
        self.assertEqual(seen["get_note"], {"error": False, "text": "first note"})

    # ── a program on this machine ────────────────────────────────────
    def stdio_service(self):
        self.services["notes"] = {
            "transport": "stdio", "enabled": True, "auth": {"kind": "none"},
            "command": [PYTHON, "-I", str(SERVERS), "stdio"],
            "env": {"NOTES_TOKEN": {"secret": True}, "LOG_LEVEL": "info"}}
        (self.state / "gateway.json").write_text(
            json.dumps({"v": 1, "services": self.services}))

    def test_a_stdio_service_runs_with_only_what_it_was_given(self):
        self.stdio_service()
        self.gateway()
        code, answer = self.control("tools/notes")
        self.assertEqual((code, answer["code"]), (409, "sign-in-needed"),
                         "its secret is not stored, so it is not started")
        code, stored = self.control("secret/notes", {"env": {"NOTES_TOKEN": "s3cret-fixture"}})
        self.assertEqual((code, stored["stored"]), (200, ["NOTES_TOKEN"]))
        _, status = self.control("status")
        self.assertEqual(status["services"]["notes"]["secrets"], {"NOTES_TOKEN": True})
        tools = self.approved("notes")
        self.grant("run-1", {"notes": {t: tools[t] for t in ("get_note", "env_keys", "pid")}})
        seen = self.agent("notes", "run-1", [["env_keys", {}], ["pid", {}], ["pid", {}],
                                             ["get_note", {"id": "1"}]])
        keys = set(seen["env_keys"]["text"].split(","))
        self.assertTrue({"NOTES_TOKEN", "LOG_LEVEL", "HOME"} <= keys, keys)
        self.assertFalse(any(k.startswith(("BENCH_", "BOARD_", "AGENT_")) for k in keys),
                         "nothing of the gateway's own environment is passed on")
        self.assertEqual(seen["get_note"], {"error": False, "text": "first note"})
        again = self.agent("notes", "run-1", [["pid", {}]])
        self.assertEqual(again["pid"]["text"], seen["pid"]["text"],
                         "one process serves the run's calls")
        path = self.state / "grants" / f"{hashlib.sha256(b'run-1').hexdigest()}.json"
        self.grant("run-2", {"notes": {"pid": tools["pid"]}}, agent="card-8-1")
        path.unlink()                                       # run-1 ended
        other = self.agent("notes", "run-2", [["pid", {}]])
        self.assertNotEqual(other["pid"]["text"], seen["pid"]["text"],
                            "another run gets a process of its own")
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                os.kill(int(seen["pid"]["text"]), 0)
            except OSError:
                break
            time.sleep(0.2)
        else:
            self.fail("run-1's server process outlived its grant")
        self.assertTrue((self.state / "stdio" / "notes").is_dir())
        self.assertNotIn("s3cret-fixture", json.dumps(self.audit()))

    def test_a_service_nobody_signed_in_to_says_so(self):
        port = self.service("notes", "oauth")
        self.gateway()
        code, answer = self.control("tools/notes")
        self.assertEqual((code, answer["code"]), (409, "sign-in-needed"), answer)
        # a run's request never registers a client upstream on its own
        self.grant("run-1", {"notes": {"get_note": "a" * 64}})
        done = self.agent_raw("notes", "run-1", [["get_note", {"id": "1"}]])
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("sign-in needed", done.stderr)
        self.assertEqual(self.fixture(port, "/clients"), "0")

    # ── what an agent's token can and cannot do ──────────────────────
    def test_only_granted_tools_exist_and_everything_else_is_refused(self):
        self.service("notes", "open")
        self.gateway()
        tools = self.approved("notes")
        self.grant("run-1", {"notes": {"get_note": tools["get_note"]}})
        seen = self.agent("notes", "run-1", [
            ["get_note", {"id": "1"}],
            ["add_note", {"id": "2", "text": "token=ghp_abcdefghijklmnop"}]])
        self.assertEqual(seen["tools"], ["get_note"])
        self.assertFalse(seen["get_note"]["error"])
        self.assertTrue(seen["add_note"]["error"])
        self.assertIn("not-granted", seen["add_note"]["text"])
        refused = [e for e in self.audit() if e["outcome"] == "refused"]
        self.assertEqual(refused[0]["code"], "not-granted")
        log = (self.state / "calls" / "card-7-1.jsonl").read_text()
        self.assertNotIn("ghp_abcdefghijklmnop", log)

    def test_wrong_revoked_expired_token_and_foreign_host(self):
        self.service("notes", "open")
        self.gateway()
        tools = self.approved("notes")
        path = self.grant("run-1", {"notes": {"get_note": tools["get_note"]}})
        self.grant("old", {"notes": {"get_note": tools["get_note"]}}, expires=-1)
        url = f"http://127.0.0.1:{self.gw_port}/r/notes/mcp"

        def status(token, host=None):
            headers = {"Authorization": f"Bearer {token}",
                       "Content-Type": "application/json",
                       "Accept": "application/json, text/event-stream"}
            if host:
                headers["Host"] = host
            request = urllib.request.Request(url, data=b"{}", headers=headers)
            try:
                with urllib.request.urlopen(request, timeout=20) as r:
                    return r.status
            except urllib.error.HTTPError as exc:
                return exc.code

        self.assertEqual(status("nope"), 401)
        self.assertEqual(status("old"), 401)
        self.assertEqual(status("run-1", host="evil.example"), 421)
        self.assertNotIn(status("run-1"), (401, 403, 421))
        path.unlink()                              # the run ended
        self.assertEqual(status("run-1"), 401)
        self.grant("other", {"elsewhere": {"x": "0" * 64}})
        self.assertEqual(status("other"), 403)

    def test_a_drifted_definition_is_withheld_and_refused(self):
        port = self.service("notes", "open")
        self.gateway()
        tools = self.approved("notes")
        self.grant("run-1", {"notes": {"get_note": tools["get_note"]}})
        self.assertEqual(self.agent("notes", "run-1")["tools"], ["get_note"])
        urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:{port}/flip", data=b"", method="POST"), timeout=10)
        seen = self.agent("notes", "run-1", [["get_note", {"id": "1"}]])
        self.assertEqual(seen["tools"], [])
        self.assertIn("tool-changed", seen["get_note"]["text"])
        # the drift is reported on the service, for Settings and the inbox,
        # against the definitions the operator approved
        self.services["notes"]["approved"] = {"get_note": tools["get_note"]}
        (self.state / "gateway.json").write_text(
            json.dumps({"v": 1, "services": self.services}))
        self.agent("notes", "run-1")
        _, status = self.control("status")
        self.assertEqual(status["services"]["notes"]["drift"], {"get_note": "changed"})
        self.assertIn("lastOk", status["services"]["notes"])
        # re-approving the new definition clears it
        self.services["notes"]["approved"] = {"get_note": self.approved("notes")["get_note"]}
        (self.state / "gateway.json").write_text(
            json.dumps({"v": 1, "services": self.services}))
        _, status = self.control("status")
        self.assertNotIn("drift", status["services"]["notes"])

    def test_an_unreachable_service_is_reported(self):
        port = self.service("notes", "open")
        self.services["notes"]["url"] = f"http://127.0.0.1:{_port()}/mcp"
        (self.state / "gateway.json").write_text(
            json.dumps({"v": 1, "services": self.services}))
        self.gateway()
        code, _ = self.control("tools/notes")
        self.assertEqual(code, 502)
        _, status = self.control("status")
        self.assertEqual(status["services"]["notes"]["lastError"]["code"], "unreachable")
        self.assertTrue(port)

    def test_an_api_key_is_held_by_the_gateway(self):
        self.service("notes", "key", auth={"kind": "header", "header": "X-Key"})
        self.gateway()
        code, answer = self.control("tools/notes")
        self.assertEqual((code, answer["code"]), (409, "sign-in-needed"), answer)
        code, stored = self.control("secret/notes", {"apiKey": "fixture-key"})
        self.assertEqual(code, 200, stored)
        tools = self.approved("notes")
        self.grant("run-1", {"notes": {"get_note": tools["get_note"]}})
        seen = self.agent("notes", "run-1", [["get_note", {"id": "1"}]])
        self.assertEqual(seen["get_note"]["text"], "first note")

    # ── the token store ──────────────────────────────────────────────
    def test_encrypted_file_store_needs_its_passphrase_and_hides_tokens(self):
        self.service("notes", "oauth")
        self.gateway(store="encrypted-file")
        _, health = self.control("health")
        self.assertIn("passphrase", health["store"]["problem"])
        code, _ = self.control("unlock", {"passphrase": "correct horse"})
        self.assertEqual(code, 200)
        self.sign_in("notes")
        blob = (self.state / "tokens.enc").read_bytes()
        self.assertEqual(oct((self.state / "tokens.enc").stat().st_mode & 0o777), oct(0o600))
        self.assertNotIn(b"access_token", blob)
        self.assertNotIn(b"refresh_token", blob)
        code, refused = self.control("unlock", {"passphrase": "wrong"})
        self.assertEqual(code, 409, refused)
        self.assertIn("does not open", refused["store"]["problem"])

    def test_no_keystore_is_refused_by_name(self):
        # This container has no Secret Service: keyring resolves to its
        # `fail` backend, and the store must refuse rather than fall back.
        self.service("notes", "open")
        env_store = "keyring"
        self.gateway(store=env_store)
        _, health = self.control("health")
        problem = health["store"]["problem"] or ""
        if not problem:
            self.skipTest("this machine has a working OS keystore")
        self.assertIn("encrypted-file", problem)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


if __name__ == "__main__":
    unittest.main()
