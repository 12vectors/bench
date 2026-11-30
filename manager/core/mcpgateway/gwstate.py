"""The gateway's view of the files the board writes, and the audit it keeps.

Standard library only, so it can be read and tested without the gateway's
runtime. Authority lives on disk and nowhere else:

    <state>/gateway.json        the services the board enabled, and how to
                                reach each one. No secrets: credentials are
                                in the token store (store.py)
    <state>/grants/<hash>.json  one per run, named by sha256(token). The
                                board writes it before the run starts and
                                deletes it when the run ends; a run whose
                                file is gone has no access, whatever it holds
    <state>/calls/<agent>.jsonl one line per call: what was asked, what
                                became of it — scrubbed and bounded
    <state>/admin.token         the board's credential for /control (0600)

Every reading checks the file's mtime, so an edit the board makes is in
force on the next request, and a revoked grant is refused at once.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import threading
import time
from pathlib import Path

from scrub import scrub

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
TOOL_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
PREVIEW = 300            # characters of a call's arguments the audit keeps


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def definition_hash(tool: dict) -> str:
    """The identity of one tool's definition — what an operator approved.
    A description, schema or annotation that changes is a different tool,
    and is withheld until approved again."""
    canon = {k: tool.get(k) for k in ("name", "description", "inputSchema",
                                       "annotations")}
    raw = json.dumps(canon, sort_keys=True, separators=(",", ":"),
                     ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class _Cached:
    """A JSON file re-read only when its mtime or size changes."""

    def __init__(self, path: Path):
        self.path = path
        self._key = None
        self._value = None
        self._lock = threading.Lock()

    def read(self):
        try:
            st = self.path.stat()
        except OSError:
            return None
        key = (st.st_mtime_ns, st.st_size)
        with self._lock:
            if key != self._key:
                try:
                    self._value = json.loads(self.path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    self._value = None
                self._key = key
            return self._value


class State:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.grants_dir = self.root / "grants"
        self.calls_dir = self.root / "calls"
        self._config = _Cached(self.root / "gateway.json")
        self._grants: dict[str, _Cached] = {}
        self._audit_lock = threading.Lock()

    # ── the board's configuration ────────────────────────────────────
    def services(self) -> dict:
        doc = self._config.read()
        if not isinstance(doc, dict) or doc.get("v") != 1:
            return {}
        found = doc.get("services")
        if not isinstance(found, dict):
            return {}
        return {name: svc for name, svc in found.items()
                if NAME_RE.match(str(name)) and isinstance(svc, dict)}

    def service(self, name: str) -> dict | None:
        svc = self.services().get(name)
        if not svc or not svc.get("enabled", True):
            return None
        return svc

    # ── per-run grants ───────────────────────────────────────────────
    def grant(self, token: str) -> dict | None:
        """The grant a bearer token proves, or None. Fails closed: an
        unreadable, malformed, expired or mismatched file grants nothing."""
        if not token or len(token) > 512:
            return None
        return self.grant_by_hash(token_hash(token))

    def grant_by_hash(self, digest: str) -> dict | None:
        """The grant filed under one token hash, by the same rules."""
        if not re.match(r"^[0-9a-f]{64}$", digest or ""):
            return None
        cached = self._grants.get(digest)
        if cached is None:
            cached = self._grants[digest] = _Cached(self.grants_dir / f"{digest}.json")
        found = cached.read()
        if not isinstance(found, dict) or found.get("v") != 1:
            return None
        if not hmac.compare_digest(str(found.get("tokenHash", "")), digest):
            return None
        expires = found.get("expires")
        if isinstance(expires, (int, float)) and expires < time.time():
            return None
        if not isinstance(found.get("services"), dict):
            return None
        return found

    def grant_live(self, digest: str) -> bool:
        """Whether the run behind a token hash still holds its grant: the
        board revoked nothing and it has not expired. A pooled session is
        closed the moment this turns false."""
        if self.grant_by_hash(digest) is not None:
            return True
        self._grants.pop(digest, None)
        return False

    @staticmethod
    def granted_tools(grant: dict, service: str) -> dict[str, str]:
        """{tool: approved definition sha256} the grant gives for a service."""
        svc = (grant.get("services") or {}).get(service)
        tools = (svc or {}).get("tools") if isinstance(svc, dict) else None
        if not isinstance(tools, dict):
            return {}
        return {t: str(h) for t, h in tools.items()
                if TOOL_RE.match(str(t)) and isinstance(h, str)}

    # ── the control API's credential ─────────────────────────────────
    def admin_ok(self, presented: str) -> bool:
        try:
            expected = (self.root / "admin.token").read_text(encoding="utf-8").strip()
        except OSError:
            return False
        return bool(expected) and hmac.compare_digest(presented or "", expected)

    # ── audit ────────────────────────────────────────────────────────
    def record(self, agent: str, entry: dict) -> None:
        """One line per call, never the credential and never a raw value:
        the arguments are kept as a digest and a scrubbed, clipped preview."""
        agent = agent if NAME_RE.match(agent or "") or re.match(
            r"^[A-Za-z0-9._-]{1,128}$", agent or "") else "unknown"
        args = entry.pop("arguments", None)
        if args is not None:
            raw = json.dumps(args, sort_keys=True, default=str, ensure_ascii=False)
            entry["argsSha256"] = hashlib.sha256(raw.encode("utf-8")).hexdigest()
            entry["argsPreview"] = scrub(raw[:PREVIEW])
        if "detail" in entry:
            entry["detail"] = scrub(str(entry["detail"])[:PREVIEW])
        line = json.dumps({"at": round(time.time(), 3), **entry},
                          ensure_ascii=False, sort_keys=True)
        with self._audit_lock:
            self.calls_dir.mkdir(parents=True, exist_ok=True)
            path = self.calls_dir / f"{agent}.jsonl"
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(fd, (line + "\n").encode("utf-8"))
            finally:
                os.close(fd)
