"""Credential scrubbing for the gateway's audit and logs.

The gateway is a separate program and imports no core module, so this is
a copy of core's `redact.PATTERNS`. tests/test_mcp_gateway_static.py holds
the two tables equal: change one and that test names the other.
"""

from __future__ import annotations

import re

MARKER = "«redacted»"

PATTERNS: tuple[tuple[str, re.Pattern], ...] = (
    # A PEM private key's armour line.
    ("private-key",
     re.compile(r"(?P<secret>-----BEGIN [A-Z ]*PRIVATE KEY-----)")),
    # GitHub fine-grained token. The bare prefix counts: it was refused as
    # a model value on its own, so it is masked on its own.
    ("github-pat",
     re.compile(r"(?i)(?P<secret>github_pat_[A-Za-z0-9_]*)")),
    # GitHub classic tokens: personal, OAuth, user-to-server, server, refresh.
    ("github-token",
     re.compile(r"(?i)(?P<secret>gh[pousr]_[A-Za-z0-9]{10,})")),
    ("gitlab-token",
     re.compile(r"(?P<secret>glpat-[A-Za-z0-9_-]{16,})")),
    # OpenAI / Anthropic style secret keys.
    ("sk-key",
     re.compile(r"(?P<secret>sk-[A-Za-z0-9_-]{16,})")),
    # Slack tokens; the bare prefix counts, as for github-pat.
    ("slack-token",
     re.compile(r"(?P<secret>xox[abprs]-[A-Za-z0-9-]*)")),
    ("aws-access-key",
     re.compile(r"(?P<secret>AKIA[0-9A-Z]{12,})")),
    # A JSON Web Token, or its first segment and dot alone.
    ("jwt",
     re.compile(r"(?P<secret>eyJ[A-Za-z0-9_-]{10,}\."
                r"(?:[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})?)")),
    # User information in an http(s) URL is where a token rides
    # (https://<token>@github.com/…). The scheme, the `@` and the host stay.
    ("url-userinfo",
     re.compile(r"(?i)\bhttps?://(?P<secret>[^/@\s]+)(?=@)")),
    # An Authorization header's credential; `Bearer ` stays.
    ("bearer",
     re.compile(r"(?i)bearer\s+(?P<secret>[A-Za-z0-9._~+/=-]{8,})")),
    # `password=…`, `api_key: …`, `GH_TOKEN=…`: the name and the separator
    # stay, the value goes.
    ("key-value",
     re.compile(r"(?i)[a-z_]*(?:secret|password|passwd|token|api[_-]?key|"
                r"credential)[a-z_]*\s*[=:]\s*(?P<secret>\S{6,})")),
)


def scrub(text) -> str:
    out = str(text or "")
    def mask(match: re.Match) -> str:
        whole, base = match.group(0), match.start(0)
        start, end = match.start("secret") - base, match.end("secret") - base
        return whole[:start] + MARKER + whole[end:]
    for _name, pattern in PATTERNS:
        out = pattern.sub(mask, out)
    return out
