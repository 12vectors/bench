"""A headless run reaches only the MCP servers bench hands it.

Without `--strict-mcp-config` the Claude CLI loads every MCP server the
operator configured for themselves — and so a review, a refinement or a
Brain draft would inherit tools and credentials nobody granted it. Every
intent is launched strict, with a config that names nothing until the MCP
gateway grants a run something. opencode cannot be held to that yet, and
says so rather than claiming it. Run with:
python3 -m unittest discover -s tests
"""

import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CORE = REPO / "manager" / "core"
CLAUDE = CORE / "adapters" / "claude"
OPENCODE = CORE / "adapters" / "opencode"
sys.path.insert(0, str(CORE))

import profiles  # noqa: E402

STRICT = ["--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}']


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hook_settings = _load("hook_settings_mcp", CLAUDE / "hook_settings.py")


def _executable(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


class ClaudeLaunchesStrict(unittest.TestCase):
    def _argv(self, mode: str, **extra) -> list[str]:
        return self._run(mode, **extra)[1]

    def _run(self, mode: str, **extra):
        with tempfile.TemporaryDirectory() as tmp:
            capture = Path(tmp) / "argv.json"
            stub = _executable(Path(tmp) / "claude", (
                "#!/usr/bin/env python3\nimport json, sys\n"
                f"open({str(capture)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"))
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith("AGENT_")}
            env.update({"BOARD_CLAUDE_BIN": str(stub), "AGENT_MODE": mode,
                        "AGENT_PROMPT": "p", "AGENT_COMMANDS": "", **extra})
            done = subprocess.run(["bash", str(CLAUDE / "run")], env=env,
                                  capture_output=True, text=True, timeout=60)
            if done.returncode != 0:
                return done, None
            return done, json.loads(capture.read_text(encoding="utf-8"))

    def test_every_intent_is_strict_and_names_no_server(self):
        for mode in hook_settings.INTENTS:
            with self.subTest(mode=mode):
                argv = self._argv(mode)
                at = argv.index("--strict-mcp-config")
                self.assertEqual(argv[at:at + 3], STRICT)
                config = json.loads(argv[argv.index("--mcp-config") + 1])
                self.assertEqual(config, {"mcpServers": {}})
                # never swallowed by --disallowedTools, which takes the rest
                if "--disallowedTools" in argv:
                    self.assertLess(at, argv.index("--disallowedTools"))

    def test_describe_reports_what_run_passes(self):
        for mode in hook_settings.INTENTS:
            with self.subTest(mode=mode):
                env = {k: v for k, v in os.environ.items()
                       if not k.startswith("AGENT_")}
                env.update({"AGENT_MODE": mode, "AGENT_PROMPT": "p"})
                done = subprocess.run(["python3", "describe.py"], cwd=CLAUDE,
                                      env=env, capture_output=True, text=True,
                                      timeout=60)
                self.assertEqual(done.returncode, 0, done.stderr)
                described = json.loads(done.stdout)
                self.assertEqual(described["mcp"],
                                 {"strict": True, "servers": [], "rules": []})
                self.assertEqual(described["argv"], self._argv(mode))

    def test_the_flags_are_spelled_once(self):
        self.assertEqual(hook_settings.mcp_flags(), STRICT)
        done = subprocess.run(["python3", "hook_settings.py", "--mcp-flags"],
                              cwd=CLAUDE, capture_output=True, text=True,
                              timeout=60)
        self.assertEqual(done.stdout.splitlines(), STRICT)


GRANT = {"v": 1, "services": [
    {"name": "notes", "url": "http://127.0.0.1:26072/r/notes/mcp",
     "tools": ["get_note", "search"]}]}


class ClaudeRendersAGrant(ClaudeLaunchesStrict):
    def test_the_granted_gateway_endpoint_and_nothing_else(self):
        for mode in ("work", "review", "brain"):
            with self.subTest(mode=mode):
                done, argv = self._run(mode, AGENT_MCP=json.dumps(GRANT),
                                       BENCH_MCP_TOKEN="secret-run-token")
                self.assertIsNotNone(argv, done.stderr)
                self.assertIn("--strict-mcp-config", argv)
                config = json.loads(argv[argv.index("--mcp-config") + 1])
                self.assertEqual(config, {"mcpServers": {"notes": {
                    "type": "http", "url": "http://127.0.0.1:26072/r/notes/mcp",
                    "headers": {"Authorization": "Bearer ${BENCH_MCP_TOKEN}"}}}})
                # the token is referenced, never written into the argv
                self.assertNotIn("secret-run-token", json.dumps(argv))
                allow = json.loads(argv[argv.index("--settings") + 1])[
                    "permissions"]["allow"]
                self.assertIn("mcp__notes__get_note", allow)
                self.assertIn("mcp__notes__search", allow)

    def test_a_grant_that_is_not_bench_gateway_refuses_the_launch(self):
        for bad in ("https://mcp.example.com/mcp",
                    "http://127.0.0.1:26072/r/other/mcp",
                    "http://localhost:26072/r/notes/mcp"):
            with self.subTest(url=bad):
                grant = {"v": 1, "services": [{"name": "notes", "url": bad,
                                               "tools": ["get_note"]}]}
                done, argv = self._run("work", AGENT_MCP=json.dumps(grant))
                self.assertIsNone(argv)
                self.assertEqual(done.returncode, 65)
                self.assertIn("gateway", done.stderr)

    def test_describe_reports_the_grant(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("AGENT_")}
        env.update({"AGENT_MODE": "work", "AGENT_PROMPT": "p",
                    "AGENT_MCP": json.dumps(GRANT)})
        done = subprocess.run(["python3", "describe.py"], cwd=CLAUDE, env=env,
                              capture_output=True, text=True, timeout=60)
        described = json.loads(done.stdout)
        self.assertEqual(described["mcp"]["servers"], ["notes"])
        self.assertEqual(described["mcp"]["rules"],
                         ["mcp__notes__get_note", "mcp__notes__search"])
        self.assertEqual(described["argv"], self._argv("work", AGENT_MCP=json.dumps(GRANT)))


class OpencodeRendersAGrant(unittest.TestCase):
    def _config(self, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith("AGENT_")}
        env.update(extra)
        return subprocess.run(["python3", "permission_config.py", "work"],
                              cwd=OPENCODE, env=env, capture_output=True,
                              text=True, timeout=60)

    def test_the_grant_becomes_remote_servers_in_the_run_config(self):
        done = self._config(AGENT_MCP=json.dumps(GRANT), BENCH_MCP_TOKEN="tok")
        self.assertEqual(done.returncode, 0, done.stderr)
        config = json.loads(done.stdout)
        self.assertEqual(config["mcp"], {"notes": {
            "type": "remote", "url": "http://127.0.0.1:26072/r/notes/mcp",
            "enabled": True, "headers": {"Authorization": "Bearer tok"}}})

    def test_no_grant_no_mcp_key(self):
        self.assertNotIn("mcp", json.loads(self._config().stdout))

    def test_a_foreign_endpoint_refuses(self):
        grant = {"v": 1, "services": [{"name": "notes", "tools": ["x"],
                                       "url": "https://elsewhere.example/mcp"}]}
        done = self._config(AGENT_MCP=json.dumps(grant))
        self.assertEqual(done.returncode, 65)

    def test_describe_never_prints_the_token(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("AGENT_")}
        env.update({"AGENT_MODE": "work", "AGENT_MCP": json.dumps(GRANT),
                    "BENCH_MCP_TOKEN": "tok-secret"})
        done = subprocess.run(["python3", "describe.py"], cwd=OPENCODE, env=env,
                              capture_output=True, text=True, timeout=60)
        self.assertNotIn("tok-secret", done.stdout)
        self.assertEqual(json.loads(done.stdout)["mcp"],
                         {"strict": False, "servers": ["notes"]})


class IsolationIsDeclaredHonestly(unittest.TestCase):
    def _table(self, adapter: str) -> dict:
        data = json.loads((CORE / "adapters" / adapter / "capabilities.json")
                          .read_text(encoding="utf-8"))
        return data

    def test_claude_declares_it_enforced(self):
        self.assertEqual(self._table("claude")["capabilities"]["mcp-isolation"],
                         "enforced")

    def test_opencode_does_not_claim_it(self):
        data = self._table("opencode")
        self.assertNotIn("mcp-isolation", data["capabilities"])
        self.assertIn("mcp-isolation", data["unsupported"])

    def test_the_words_are_in_bench_vocabulary(self):
        self.assertIn("mcp-isolation", profiles.ADAPTER_CAPABILITIES)
        self.assertIn("mcp-gateway", profiles.ADAPTER_CAPABILITIES)

    def test_both_harnesses_declare_how_a_tool_is_named(self):
        for adapter, fmt in (("claude", "mcp__{server}__{tool}"),
                             ("opencode", "{server}_{tool}")):
            data = self._table(adapter)
            self.assertEqual(data["capabilities"]["mcp-gateway"], "enforced")
            self.assertEqual(data["mcp"]["toolName"], fmt)


if __name__ == "__main__":
    unittest.main()
