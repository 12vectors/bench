"""Reaching one upstream MCP service, with the credential only the gateway
holds.

A session is opened for the request that needs it and closed after: no
state passes between runs, or between calls of one run. That costs an
`initialize` per call, which is the price of isolation until per-run
session pooling lands.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from mcp import types
from mcp.client.client import Client
from mcp.client.sse import sse_client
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


def _transport(svc: dict, headers: dict, auth=None):
    if svc.get("transport") == "sse":
        return sse_client(svc["url"], headers=headers, auth=auth)
    return streamable_http_client(
        svc["url"], http_client=create_mcp_http_client(headers=headers, auth=auth))


@asynccontextmanager
async def session(name: str, svc: dict, store, auth=None):
    """An open client for one service. `auth` is an httpx Auth (the OAuth
    provider) when the service signs in that way; static credentials come
    from the store as headers."""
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
