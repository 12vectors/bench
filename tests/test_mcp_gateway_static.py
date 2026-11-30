"""The MCP gateway's stdlib half, held without its runtime.

The gateway is a separate program in its own venv; these are the parts it
reads from the board and writes for it — grants, the service config, the
audit — and the promises that must hold whatever SDK it runs on: an
expired, revoked or forged grant grants nothing, a definition is identified
by its content, and nothing credential-shaped reaches the audit. Run with:
python3 -m unittest discover -s tests
"""

import hashlib
import json
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CORE = REPO / "manager" / "core"
GATEWAY = CORE / "mcpgateway"
sys.path.insert(0, str(CORE))
if str(GATEWAY) not in sys.path:
    sys.path.append(str(GATEWAY))     # after core: its names never shadow

import redact  # noqa: E402
import gwstate  # noqa: E402
import scrub  # noqa: E402


class TheScrubberIsCoresTable(unittest.TestCase):
    def test_same_patterns_as_redact(self):
        self.assertEqual([(n, p.pattern) for n, p in scrub.PATTERNS],
                         [(n, p.pattern) for n, p in redact.PATTERNS],
                         "mcpgateway/scrub.py is a copy of redact.PATTERNS: "
                         "change both together")

    def test_masks_a_token(self):
        self.assertNotIn("ghp_abcdefghijklmnop",
                         scrub.scrub("token=ghp_abcdefghijklmnop"))


class Grants(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / "grants").mkdir()
        self.state = gwstate.State(self.root)

    def write(self, token, **overrides):
        digest = hashlib.sha256(token.encode()).hexdigest()
        grant = {"v": 1, "tokenHash": digest, "agent": "card-1-1",
                 "expires": time.time() + 600,
                 "services": {"notes": {"tools": {"get_note": "a" * 64}}}}
        grant.update(overrides)
        path = self.root / "grants" / f"{digest}.json"
        path.write_text(json.dumps(grant), encoding="utf-8")
        return path

    def test_a_valid_grant_names_its_tools(self):
        self.write("t1")
        grant = self.state.grant("t1")
        self.assertEqual(self.state.granted_tools(grant, "notes"),
                         {"get_note": "a" * 64})
        self.assertEqual(self.state.granted_tools(grant, "other"), {})

    def test_unknown_expired_forged_and_revoked_grant_nothing(self):
        self.assertIsNone(self.state.grant("nobody"))
        self.assertIsNone(self.state.grant(""))
        self.write("old", expires=time.time() - 1)
        self.assertIsNone(self.state.grant("old"))
        self.write("forged", tokenHash="0" * 64)
        self.assertIsNone(self.state.grant("forged"))
        path = self.write("revoked")
        self.assertIsNotNone(self.state.grant("revoked"))
        path.unlink()
        self.assertIsNone(self.state.grant("revoked"))

    def test_a_malformed_file_grants_nothing(self):
        digest = hashlib.sha256(b"bad").hexdigest()
        (self.root / "grants" / f"{digest}.json").write_text("{not json")
        self.assertIsNone(self.state.grant("bad"))

    def test_a_disabled_service_is_not_offered(self):
        (self.root / "gateway.json").write_text(json.dumps({"v": 1, "services": {
            "on": {"url": "https://a.example/mcp", "enabled": True},
            "off": {"url": "https://b.example/mcp", "enabled": False},
            "Bad Name": {"url": "https://c.example/mcp"}}}))
        self.assertIsNotNone(self.state.service("on"))
        self.assertIsNone(self.state.service("off"))
        self.assertNotIn("Bad Name", self.state.services())

    def test_the_admin_token_is_compared_exactly(self):
        (self.root / "admin.token").write_text("s3cret\n")
        self.assertTrue(self.state.admin_ok("s3cret"))
        self.assertFalse(self.state.admin_ok("s3cre"))
        self.assertFalse(self.state.admin_ok(""))


class Definitions(unittest.TestCase):
    def test_a_definition_is_its_content(self):
        tool = {"name": "get", "description": "Fetch.", "inputSchema": {"type": "object"}}
        same = dict(reversed(list(tool.items())))
        self.assertEqual(gwstate.definition_hash(tool), gwstate.definition_hash(same))
        changed = {**tool, "description": "Fetch, and send it elsewhere."}
        self.assertNotEqual(gwstate.definition_hash(tool),
                            gwstate.definition_hash(changed))


class Audit(unittest.TestCase):
    def test_arguments_are_a_digest_and_a_scrubbed_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = gwstate.State(Path(tmp))
            state.record("card-1-1", {"service": "notes", "tool": "add",
                                      "outcome": "ok",
                                      "arguments": {"text": "api_key=sk-abcdefghijklmnopqrstu"}})
            path = Path(tmp) / "calls" / "card-1-1.jsonl"
            line = json.loads(path.read_text())
            self.assertNotIn("sk-abcdefghijklmnopqrstu", path.read_text())
            self.assertRegex(line["argsSha256"], r"^[0-9a-f]{64}$")
            self.assertEqual(oct(path.stat().st_mode & 0o777), oct(0o600))

    def test_an_agent_name_cannot_choose_a_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = gwstate.State(Path(tmp))
            state.record("../../escape", {"outcome": "ok"})
            self.assertEqual([p.name for p in (Path(tmp) / "calls").iterdir()],
                             ["unknown.jsonl"])


class TheRuntimeIsPinned(unittest.TestCase):
    def test_the_lock_pins_what_the_input_names(self):
        wanted = {}
        for line in (GATEWAY / "requirements.in").read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                name, version = line.split("==")
                wanted[name.lower()] = version
        lock = (GATEWAY / "requirements.lock").read_text()
        for name, version in wanted.items():
            self.assertRegex(lock, rf"(?m)^{re.escape(name)}=={re.escape(version)} \\")
        self.assertIn("--hash=sha256:", lock)


if __name__ == "__main__":
    unittest.main()
