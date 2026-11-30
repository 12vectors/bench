"""Reaching one upstream MCP service, with the credential only the gateway
holds: over Streamable HTTP, legacy SSE, or as a program it starts (stdio).

`session` opens one client. For a run, the gateway keeps it open in its
pool (pool.py) — one per run and service, never shared between runs; the
board's own listings use it one-shot.
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import types
from mcp.client.client import Client
from mcp.client.sse import sse_client
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from store import StoreUnavailable

try:                                   # 3.11+; the runtime may be 3.10, where
    BaseExceptionGroup                 # anyio ships the backport
except NameError:                      # pragma: no cover — version-dependent
    from exceptiongroup import BaseExceptionGroup  # noqa: A004


class SignInNeeded(RuntimeError):
    """The service needs a credential the store does not hold."""


def _headers(name: str, svc: dict, store) -> dict[str, str]:
    auth = svc.get("auth") or {}
    kind = auth.get("kind", "none")
    if kind == "none":
        return {}
    if store is None:
        raise SignInNeeded(f"{name}: no token store is open")
    held = store.get(name) or {}
    if kind == "header":
        secret = held.get("apiKey")
        if not secret:
            raise SignInNeeded(f"{name}: no API key is stored")
        prefix = auth.get("prefix", "")
        return {auth.get("header", "Authorization"):
                f"{prefix} {secret}".strip()}
    if kind == "oauth":
        token = (held.get("tokens") or {}).get("access_token")
        if not token:
            raise SignInNeeded(f"{name}: sign-in needed")
        return {"Authorization": f"Bearer {token}"}
    raise SignInNeeded(f"{name}: unknown auth kind '{kind}'")


def stdio_environment(name: str, svc: dict, store, home) -> dict[str, str]:
    """The environment a stdio service runs in: a minimal base, its own
    literals, and the secrets it names from the token store. Nothing of
    the gateway's own environment is passed on beyond what the SDK's
    default inherits (PATH, a terminal and user name) — never the store's
    passphrase, the board's settings or a run's token."""
    env = {"HOME": str(home), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
    wanted = svc.get("env") if isinstance(svc.get("env"), dict) else {}
    held = (store.get(name) or {}) if store is not None else {}
    secrets = held.get("env") if isinstance(held.get("env"), dict) else {}
    for key, value in wanted.items():
        if isinstance(value, dict):
            if not secrets.get(key):
                raise SignInNeeded(f"{name}: the secret {key} is not stored")
            env[key] = str(secrets[key])
        else:
            env[key] = str(value)
    return env


def _stdio(name: str, svc: dict, store, workdir):
    command = svc.get("command") or []
    if not command:
        raise RuntimeError(f"{name}: no command")
    home = Path(workdir) / name
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    if store is None and any(isinstance(v, dict) for v in (svc.get("env") or {}).values()):
        raise SignInNeeded(f"{name}: no token store is open")
    params = StdioServerParameters(command=command[0], args=list(command[1:]),
                                   env=stdio_environment(name, svc, store, home),
                                   cwd=str(home))
    return params, home


def _transport(svc: dict, headers: dict, auth=None):
    if svc.get("transport") == "sse":
        return sse_client(svc["url"], headers=headers, auth=auth)
    return streamable_http_client(
        svc["url"], http_client=create_mcp_http_client(headers=headers, auth=auth))


@asynccontextmanager
async def session(name: str, svc: dict, store, auth=None, workdir=None):
    """An open client for one service. `auth` is an httpx Auth (the OAuth
    provider) when the service signs in that way; static credentials come
    from the store as headers. A stdio service is started as a process of
    its own in `workdir/<name>`, its stderr appended to `<name>.log` there,
    and stopped when the session closes."""
    if svc.get("transport") == "stdio":
        try:
            params, home = _stdio(name, svc, store, workdir or ".")
        except StoreUnavailable as exc:
            raise SignInNeeded(f"{name}: {exc}") from exc
        fd = os.open(home.parent / f"{name}.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8", errors="replace") as errlog:
            async with Client(stdio_client(params, errlog=errlog)) as client:
                yield client
        return
    try:
        headers = {} if auth is not None else _headers(name, svc, store)
    except StoreUnavailable as exc:
        raise SignInNeeded(f"{name}: {exc}") from exc
    async with Client(_transport(svc, headers, auth)) as client:
        yield client


def describe(exc: BaseException) -> str:
    """The failure a person can act on: the first leaf of an exception
    group (anyio wraps every task failure in one), named and bounded."""
    seen = 0
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions and seen < 10:
        exc, seen = exc.exceptions[0], seen + 1
    if isinstance(exc, SignInNeeded):
        return str(exc)[:400]
    return f"{type(exc).__name__}: {exc}"[:400]


def sign_in_needed(exc: BaseException) -> bool:
    seen = 0
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions and seen < 10:
        exc, seen = exc.exceptions[0], seen + 1
    return isinstance(exc, SignInNeeded)


def tool_dict(tool: types.Tool) -> dict:
    return tool.model_dump(by_alias=True, mode="json", exclude_none=True)


async def list_all_tools(client) -> list[types.Tool]:
    tools, cursor = [], None
    for _ in range(50):                     # bounded pagination
        page = await (client.list_tools(cursor=cursor) if cursor
                      else client.list_tools())
        tools.extend(page.tools)
        cursor = page.next_cursor
        if not cursor:
            break
    return tools
