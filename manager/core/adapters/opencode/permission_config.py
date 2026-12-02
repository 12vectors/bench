#!/usr/bin/env python3
"""Print the opencode config JSON for one headless launch: the permission
rules for the launch's intent, plus the model when the board configured one.

Usage: permission_config.py [work|act-pr|review]

Same three stances as every adapter (the contract is in
core/adapters/README.md), rendered in opencode's native rule language:
glob patterns over the whole command line, last match wins, so "*" deny
comes first and the specific allows override it. Headless runs have no
human at a prompt — "ask" would hang — so every rule is allow or deny,
and never a blanket allow: the worktree is isolated, the shell is not.

  work    "edit": "allow" + git bookkeeping (add/commit/status/diff) and
          the project's test/check commands. No push.
  act-pr  the work stance + `git push` + reading the PR's reviews and
          line comments through gh + `git fetch`/`git merge` so a
          conflicted PR can be resolved by merging main into the
          branch. The branch is public, so resolution is additive
          only: rebase and the force-push spellings get explicit deny
          rules, placed last so they win over the `git push *` allow.
  review  "edit": "deny" + reading the PR it judges + posting the
          verdict with gh pr review/comment. Everything else denied.
  refine  "edit": "deny" and bash {"*": "deny"} with no allow at all —
          a card refinement reads and proposes a brief on stdout, and
          bench validates and writes it. A profile's grants are not
          rendered for it either.

The project's test/check commands arrive in AGENT_COMMANDS as comma-
separated neutral command prefixes (set BOARD_AGENT_COMMANDS in
local/.env); here each becomes "<prefix>" and "<prefix> *" allow rules.

AGENT_MODEL, when set, becomes the config's top-level "model" key —
opencode's "provider/model-id" form (opencode.ai/docs/config), passed
through untranslated. Absent = no key, opencode's own resolution applies.

AGENT_PROFILE, when the board sets it, is the resolved execution profile
for this launch (core/profiles.py). It is read as a **narrowing** of the
stance above and never a widening: its named grants are the same project
prefixes resolved by name, and its `deny` words become deny rules placed
last, where last-match-wins makes them beat every allow. Absent, every
rule here is byte for byte what it was before profiles existed.
"""
import json
import re
import os
import sys

# Universal git prefixes per intent; the hosting provider's verbs follow
# them, then the project's commands.
GIT_PREFIXES = {
    "work": ["git add", "git commit", "git status", "git diff"],
    "act-pr": ["git add", "git commit", "git status", "git diff",
               "git fetch", "git merge", "git push"],
    "review": ["git status", "git diff", "git log", "git show"],
    "refine": [],
}
# The hosting provider's verbs arrive in AGENT_HOST (task 116) as neutral
# prefixes — `{"provider", "allow": [...], "publish": [...]}` — and are
# rendered here in opencode's glob syntax. A board too old to send it gets
# GitHub's, which is what this adapter always carried; a value that does
# not parse grants no host verb (a narrowing) and still denies GitHub's
# publication verbs where `publish` is denied.
DEFAULT_HOST_ALLOW = {
    "work": [],
    "act-pr": ["gh pr view", "gh pr diff", "gh api"],
    "review": ["gh pr view", "gh pr diff", "gh pr review", "gh pr comment"],
    "refine": [],
}
DEFAULT_HOST_PUBLISH = ["gh pr create", "gh pr merge", "gh pr close",
                        "gh release", "gh api --method POST", "gh api -X POST"]
# What an older reader of this module saw: git, then GitHub's verbs.
MODE_PREFIXES = {mode: GIT_PREFIXES[mode] + DEFAULT_HOST_ALLOW[mode]
                 for mode in GIT_PREFIXES}


def host_verbs(mode: str, raw: str | None = None) -> dict:
    """AGENT_HOST for this launch, as `{allow, publish}` prefix lists."""
    raw = os.environ.get("AGENT_HOST") if raw is None else raw
    if raw is None:
        return {"allow": list(DEFAULT_HOST_ALLOW.get(mode, [])),
                "publish": list(DEFAULT_HOST_PUBLISH)}
    try:
        found = json.loads(raw)
    except (TypeError, ValueError):
        found = None
    if not isinstance(found, dict):
        return {"allow": [], "publish": list(DEFAULT_HOST_PUBLISH)}
    def prefixes(key):
        return [str(p).strip() for p in found.get(key) or []
                if isinstance(p, str) and str(p).strip()]
    return {"allow": prefixes("allow"), "publish": prefixes("publish")}


def publish_pattern(prefix: str) -> str:
    """A neutral publication prefix as an opencode deny glob. Globs run
    over the whole command line, so an option is matched wherever it sits:
    `gh api --method POST` → `gh api * --method POST*`; a plain verb gains
    a trailing `*` (`gh pr create` → `gh pr create*`)."""
    words = prefix.split()
    for index, word in enumerate(words):
        if word.startswith("-") and index > 0:
            return f"{' '.join(words[:index])} * {' '.join(words[index:])}*"
    return f"{prefix}*"
# The intents with no edit permission, and the one with no shell at all.
READ_ONLY_MODES = {"review", "refine"}
NO_SHELL_MODES = {"refine"}
INTENTS = ("work", "act-pr", "review", "refine")
# History must never rewrite under a public PR: deny the force and rebase
# spellings even though nothing allows them — "git push *" would otherwise
# cover them. Globs run over the whole command line, so the flag is caught
# wherever it sits.
MODE_DENY_PATTERNS = {
    "act-pr": ["git rebase", "git rebase *",
               "git push --force*", "git push * --force*",
               "git push -f", "git push -f *", "git push * -f *"],
}
# Which intents run the project's own test/check commands.
MODES_WITH_PROJECT_COMMANDS = {"work", "act-pr"}

# A denied capability, in the profile's vocabulary, as the glob patterns
# that would exercise it. Narrowing only, and placed last so last-match-
# wins puts them over every allow above.
DENY_CAPABILITY_PATTERNS = {
    "commit": ["git commit", "git commit *"],
    "push": ["git push", "git push *"],
    "force-push": ["git push --force*", "git push * --force*", "git push -f",
                   "git push -f *", "git push * -f *"],
    "rebase": ["git rebase", "git rebase *"],
    # the hosting provider's publication verbs (AGENT_HOST's `publish`),
    # through `publish_pattern`
    "publish": [],
    "reshape-lifecycle": ["git worktree*", "git reset*", "git checkout*",
                          "git switch*", "git branch*", "git update-ref*",
                          "git remote*"],
    # "edit" is the "edit" permission key, not a bash pattern; "shell" is
    # the whole bash map denied, which `bash_rules` does for the modes in
    # NO_SHELL_MODES (core refuses it as a profile word anywhere else).
    "edit": [],
    "shell": [],
}


def split_commands(raw: str) -> list[str]:
    """AGENT_COMMANDS: comma-separated neutral command prefixes."""
    return [p.strip() for p in (raw or "").split(",") if p.strip()]


def load_profile(raw: str | None) -> dict | None:
    """AGENT_PROFILE: the resolved execution profile for this launch, or
    None. Unparseable is None too — a malformed value must not read as an
    empty deny list, and core refuses the launch before it writes one."""
    if not (raw or "").strip():
        return None
    try:
        found = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return found if isinstance(found, dict) else None


def profile_prefixes(profile: dict | None) -> list[str]:
    """The named command grants, as the prefixes a rule is made of."""
    if not profile:
        return []
    out = []
    for grant in profile.get("commands") or []:
        if isinstance(grant, dict) and str(grant.get("prefix") or "").strip():
            out.append(str(grant["prefix"]).strip())
    return out


PROGRESS_MODES = {"work", "act-pr", "review"}


def bash_rules(mode: str, commands: list[str],
               profile: dict | None = None, progress: str | None = None) -> dict:
    """Deny everything, then allow each prefix exactly and any longer
    command starting with it. Insertion order is the rule order.

    With a profile, its named grants replace the AGENT_COMMANDS list and
    its denied capabilities are appended after the mode's own — so the
    narrowing always wins. Without one the dict is exactly what it was
    before profiles existed.

    A profile's grants are rendered for every intent, `review` included,
    while AGENT_COMMANDS stays restricted to the two that always had it.
    That is what lets a read-only run be granted bench's own shim and ask
    for a named check without gaining a commit or a push rule anywhere in
    this document.

    A mode with no shell gets the deny and nothing after it — no grant,
    from the mode or a profile, is rendered at all.
    """
    if mode in NO_SHELL_MODES:
        return {"*": "deny"}
    prefixes = list(GIT_PREFIXES.get(mode, []))
    if mode in GIT_PREFIXES:
        prefixes += [p for p in host_verbs(mode)["allow"] if p not in prefixes]
    if profile:
        prefixes += [c for c in profile_prefixes(profile) if c not in prefixes]
    elif mode in MODES_WITH_PROJECT_COMMANDS:
        prefixes += [c for c in commands if c not in prefixes]
    rules = {"*": "deny"}
    for prefix in prefixes:
        rules[prefix] = "allow"
        rules[f"{prefix} *"] = "allow"
    # The progress channel, when the board handed this launch one: that one
    # executable by absolute path. Absent otherwise, byte for byte.
    shim = (progress or "").strip()
    if mode in PROGRESS_MODES and shim.startswith("/"):
        rules[shim] = "allow"
        rules[f"{shim} *"] = "allow"
    denies = list(MODE_DENY_PATTERNS.get(mode, []))
    for word in (profile or {}).get("deny") or []:
        named = DENY_CAPABILITY_PATTERNS.get(str(word), [])
        if word == "publish":
            named = [publish_pattern(p) for p in host_verbs(mode)["publish"]]
        for pattern in named:
            if pattern not in denies:
                denies.append(pattern)
    for pattern in denies:
        rules[pattern] = "deny"  # last, so it wins over the allows
    return rules


MCP_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
MCP_TOOL = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
MCP_URL = re.compile(r"^http://127\.0\.0\.1:(\d{1,5})/r/([a-z0-9][a-z0-9_-]{0,47})/mcp$")
MCP_EXIT = 65


class McpRefused(ValueError):
    """AGENT_MCP names something bench's gateway would never hand out."""


def mcp_grant(raw: str | None) -> list[dict]:
    """The services bench's MCP gateway granted this run (AGENT_MCP), each
    checked: a loopback gateway endpoint for that very service and tool
    names that are names. Anything else refuses the launch."""
    if not raw:
        return []
    try:
        found = json.loads(raw)
    except ValueError as exc:
        raise McpRefused("AGENT_MCP does not parse") from exc
    if not isinstance(found, dict) or found.get("v") != 1 \
            or not isinstance(found.get("services"), list):
        raise McpRefused("AGENT_MCP is not a version 1 grant")
    services = []
    for svc in found["services"]:
        name = svc.get("name") if isinstance(svc, dict) else None
        if not isinstance(name, str) or not MCP_NAME.match(name):
            raise McpRefused(f"MCP service name {name!r} cannot be granted")
        match = MCP_URL.match(str(svc.get("url", "")))
        if not match or match.group(2) != name:
            raise McpRefused(f"MCP service {name}: only bench's loopback "
                             "gateway endpoint for that service may be granted")
        tools = svc.get("tools")
        if not isinstance(tools, list) or not tools or not all(
                isinstance(t, str) and MCP_TOOL.match(t) for t in tools):
            raise McpRefused(f"MCP service {name}: its tools are not names")
        services.append({"name": name, "url": svc["url"], "tools": list(tools)})
    return services


def mcp_servers(grant: list[dict], token: str) -> dict:
    """opencode's `mcp` block: one remote server per granted gateway
    endpoint. The config file is the run's own (mktemp, 0600, removed when
    the run ends), so the token is written there and nowhere else."""
    return {s["name"]: {"type": "remote", "url": s["url"], "enabled": True,
                        "headers": {"Authorization": f"Bearer {token}"}}
            for s in grant}


def build_config(mode: str, commands: list[str], model: str = "",
                 profile: dict | None = None, progress: str | None = None,
                 mcp: list[dict] | None = None, token: str = "") -> dict:
    config = {
        "$schema": "https://opencode.ai/config.json",
        "permission": {
            "edit": "deny" if (mode in READ_ONLY_MODES or "edit" in
                               ((profile or {}).get("deny") or []))
                    else "allow",
            "bash": bash_rules(mode, commands, profile, progress),
        },
    }
    if model:
        config["model"] = model
    if mcp:
        config["mcp"] = mcp_servers(mcp, token)
    return config


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "work"
    commands = split_commands(os.environ.get("AGENT_COMMANDS", ""))
    model = os.environ.get("AGENT_MODEL", "").strip()
    try:
        grant = mcp_grant(os.environ.get("AGENT_MCP"))
    except McpRefused as exc:
        print(f"opencode adapter: refusing the launch — {exc}", file=sys.stderr)
        sys.exit(MCP_EXIT)
    print(json.dumps(build_config(
        mode, commands, model, load_profile(os.environ.get("AGENT_PROFILE")),
        os.environ.get("AGENT_PROGRESS"), grant,
        os.environ.get("BENCH_MCP_TOKEN", ""))))
