"""The MCP gateway: one MCP endpoint per service for agents, a control API
for the board.

    /r/<service>/mcp     agents. Bearer <per-run token> → the run's grant →
                         only the granted tools whose definitions are the
                         ones the operator approved. Everything else is
                         absent from tools/list and refused on call.
    /control/...         the board, with the admin token. Health, status,
                         a service's live tools, its stored credential.

A terminating proxy, not a relay: the agent's session ends here and the
gateway opens its own upstream, so no upstream credential, URL or session
ever reaches a run. Server-to-agent requests (sampling, elicitation,
roots) are never forwarded — the upstream client registers no callback for
them, so the SDK answers them with an error.
"""

from __future__ import annotations

import contextlib
import contextvars
import re
import time

import anyio
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from mcp import types
from mcp.server.lowlevel import Server
from mcp.shared.exceptions import MCPError
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

import upstream
from gwstate import NAME_RE, State, definition_hash
from pool import Pool, fingerprint
from scrub import scrub
from store import StoreUnavailable, open_store

VERSION = "1"
LISTING_TTL = 30.0       # seconds a call may be checked against the last listing
_SERVICE: contextvars.ContextVar[str] = contextvars.ContextVar("service")
_GRANT: contextvars.ContextVar[dict] = contextvars.ContextVar("grant")


class Gateway:
    def __init__(self, root, *, port: int, store_kind: str = "keyring",
                 passphrase: str = "", call_timeout: float = 120.0,
                 max_result: int = 1024 * 1024, idle: float = 300.0):
        self.state = State(root)
        self.port = port
        self.call_timeout = call_timeout
        self.max_result = max_result
        self.store_kind = store_kind
        self.store = None
        self.store_problem = None
        self.oauth = None            # set by oauth.attach (phase 4)
        # per service: approved tools whose live definition differs from
        # the approved one ("changed") or that the service no longer lists
        # ("missing"), as last observed; and the last upstream outcome
        self.drift: dict[str, dict[str, tuple[str, str]]] = {}
        self.health: dict[str, dict] = {}
        # one upstream session per (run, service), closed when the run's
        # grant goes, when idle, or when the service's configuration changes
        self.pool = Pool(self._open, idle=idle, per_run=8, live=self.state.grant_live,
                         current=self._fingerprints)
        # the last listing per (run, service): a call checks the tool's
        # definition against it rather than listing the service again before
        # every call. An agent's own listing is always made live.
        self.listings: dict[tuple, tuple[float, list]] = {}
        self.open_store(passphrase)

    def open_store(self, passphrase: str = "") -> None:
        try:
            self.store = open_store(self.state.root, self.store_kind, passphrase)
            self.store_problem = None
        except StoreUnavailable as exc:
            self.store, self.store_problem = None, str(exc)

    def _auth_for(self, name: str, svc: dict):
        if (svc.get("auth") or {}).get("kind") == "oauth" and self.oauth is not None:
            return self.oauth.provider(name, svc)
        return None

    def _open(self, name: str, svc: dict):
        return upstream.session(name, svc, self.store, self._auth_for(name, svc),
                                workdir=self.state.root / "stdio")

    async def refresh_on_reject(self, name: str, svc: dict) -> bool:
        if self.oauth is None:
            return False
        return await self.oauth.refresh_on_reject(name, svc)

    def _fingerprints(self) -> dict:
        return {n: fingerprint(s) for n, s in self.state.services().items()
                if s.get("enabled", True)}

    @contextlib.asynccontextmanager
    async def upstream(self, name: str, svc: dict):
        """A one-shot session, for the board's own requests (listing a
        service's tools for review): no run, so nothing to pool."""
        try:
            async with self._open(name, svc) as client:
                yield client
        except Exception as exc:
            self.note_error(name, exc)
            raise
        else:
            self.note_ok(name)

    def note_ok(self, name: str) -> None:
        held = self.health.setdefault(name, {})
        held["lastOk"] = round(time.time(), 3)
        held.pop("lastError", None)

    def note_error(self, name: str, exc: BaseException) -> None:
        held = self.health.setdefault(name, {})
        held["lastError"] = {"at": round(time.time(), 3),
                             "detail": scrub(upstream.describe(exc))[:300],
                             "code": "sign-in-needed" if upstream.sign_in_needed(exc)
                             else "unreachable"}

    def observe(self, name: str, svc: dict, tools) -> None:
        """Compare a live tool list with the definitions the operator
        approved, and remember which approved tools have drifted."""
        approved = svc.get("approved") if isinstance(svc.get("approved"), dict) else {}
        live = {t.name: definition_hash(upstream.tool_dict(t)) for t in tools}
        found = {}
        for tool, sha in approved.items():
            if tool not in live:
                found[tool] = ("missing", sha)
            elif live[tool] != sha:
                found[tool] = ("changed", sha)
        self.drift[name] = found

    # ── the agent-facing MCP server ─────────────────────────────────
    async def on_list_tools(self, ctx, params) -> types.ListToolsResult:
        name, grant = _SERVICE.get(), _GRANT.get()
        allowed = self.state.granted_tools(grant, name)
        svc = self.state.service(name)
        if not allowed or svc is None:
            return types.ListToolsResult(tools=[])
        try:
            tools = await self._listed(grant, name, svc)
        except Exception as exc:  # noqa: BLE001 — said to the run, not hidden
            # a listing that cannot be made is an error the run reads, with
            # what a person must do (sign in again, a scope it needs) —
            # never an empty list that reads as "this service has no tools"
            self.state.record(grant.get("agent", ""), {
                "service": name, "tool": "", "outcome": "refused",
                "code": "sign-in-needed" if upstream.sign_in_needed(exc) else "upstream-error",
                "detail": scrub(upstream.describe(exc))})
            raise MCPError(code=-32001, message=scrub(upstream.describe(exc))) from None
        out = []
        for tool in tools:
            approved = allowed.get(tool.name)
            if approved is None:
                continue
            if definition_hash(upstream.tool_dict(tool)) != approved:
                self.state.record(grant.get("agent", ""), {
                    "service": name, "tool": tool.name, "outcome": "withheld",
                    "code": "tool-changed",
                    "detail": "the definition differs from the one approved"})
                continue
            out.append(tool)
        return types.ListToolsResult(tools=out)

    async def _listed(self, grant: dict, name: str, svc: dict):
        """The service's tools, through the run's pooled session. A session
        that had served before and fails is closed and the listing tried once
        more on a fresh one — listing changes nothing upstream."""
        run = str(grant.get("tokenHash", ""))
        refreshed = False
        for attempt in (0, 1, 2):
            reused = False
            try:
                async with self.pool.lease(run, name, svc) as (client, reused):
                    tools = await upstream.list_all_tools(client)
            except Exception as exc:
                self.pool.broken(run, name, svc)
                # a token the service refused is refreshed once, then the
                # listing is tried again on a fresh session
                if not refreshed and upstream.sign_in_needed(exc) and \
                        await self.refresh_on_reject(name, svc):
                    refreshed = True
                    continue
                if attempt >= 1 or not reused:
                    self.note_error(name, exc)
                    raise
                continue
            self.note_ok(name)
            self.observe(name, svc, tools)
            self.listings[(run, name, fingerprint(svc))] = (time.monotonic(), tools)
            if len(self.listings) > 256:
                for key in sorted(self.listings, key=lambda k: self.listings[k][0])[:64]:
                    self.listings.pop(key, None)
            return tools
        raise RuntimeError("unreachable")   # pragma: no cover

    async def _listed_for_call(self, grant: dict, name: str, svc: dict):
        """The listing a call is checked against: the run's last one when it
        is under LISTING_TTL seconds old, else a fresh one."""
        run = str(grant.get("tokenHash", ""))
        held = self.listings.get((run, name, fingerprint(svc)))
        if held and time.monotonic() - held[0] < LISTING_TTL:
            return held[1]
        return await self._listed(grant, name, svc)

    def _refuse(self, grant, name, tool, code, why, arguments=None):
        self.state.record(grant.get("agent", ""), {
            "service": name, "tool": tool, "outcome": "refused", "code": code,
            "detail": why, "arguments": arguments})
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=f"refused ({code}): {why}")],
            is_error=True)

    async def on_call_tool(self, ctx, params) -> types.CallToolResult:
        name, grant = _SERVICE.get(), _GRANT.get()
        tool, arguments = params.name, params.arguments or {}
        approved = self.state.granted_tools(grant, name).get(tool)
        if approved is None:
            return self._refuse(grant, name, tool, "not-granted",
                                f"{tool} is not granted to this run", arguments)
        svc = self.state.service(name)
        if svc is None:
            return self._refuse(grant, name, tool, "service-disabled",
                                f"{name} is not enabled on this board", arguments)
        started = time.monotonic()
        run = str(grant.get("tokenHash", ""))
        try:
            # the definition is checked on every call, through the same
            # session the call then rides; only the listing may be retried —
            # a call that failed is never sent twice
            listed = await self._listed_for_call(grant, name, svc)
            found = {t.name: t for t in listed}.get(tool)
            if found is None or definition_hash(upstream.tool_dict(found)) != approved:
                # a recent listing may be behind the service: ask once more
                # before refusing
                listed = await self._listed(grant, name, svc)
                found = {t.name: t for t in listed}.get(tool)
            if found is None or definition_hash(upstream.tool_dict(found)) != approved:
                return self._refuse(grant, name, tool, "tool-changed",
                                    "the tool's definition changed since it was "
                                    "approved; an operator must review it",
                                    arguments)
            for attempt in (0, 1):
                try:
                    async with self.pool.lease(run, name, svc) as (client, _reused):
                        with anyio.fail_after(self.call_timeout):
                            result = await client.call_tool(tool, arguments)
                    break
                except TimeoutError:
                    self.pool.broken(run, name, svc)
                    raise
                except Exception as exc:
                    self.pool.broken(run, name, svc)
                    # a call the service refused for its token did not run
                    # (401): after one refresh it is sent once more; any
                    # other failure is never sent twice
                    if not attempt and upstream.sign_in_needed(exc) and \
                            await self.refresh_on_reject(name, svc):
                        continue
                    self.note_error(name, exc)
                    raise
        except TimeoutError:
            return self._refuse(grant, name, tool, "timeout",
                                f"no answer within {self.call_timeout:.0f}s", arguments)
        except Exception as exc:  # noqa: BLE001 — the upstream's failure, said
            code = "sign-in-needed" if upstream.sign_in_needed(exc) else "upstream-error"
            return self._refuse(grant, name, tool, code, upstream.describe(exc), arguments)
        size = len(result.model_dump_json())
        truncated = size > self.max_result
        if truncated:
            result = self._truncated(result, size)
        self.state.record(grant.get("agent", ""), {
            "service": name, "tool": tool,
            "outcome": "truncated" if truncated else "error" if result.is_error else "ok",
            "ms": int((time.monotonic() - started) * 1000), "bytes": size,
            "arguments": arguments})
        return result

    def _truncated(self, result, size: int):
        """A result over the limit, cut rather than refused: its text up to
        the limit and a line saying so. Anything but text is left out, said
        in the same line; structured content is dropped."""
        text, left_out = [], 0
        for part in result.content:
            if getattr(part, "type", "") == "text":
                text.append(part.text)
            else:
                left_out += 1
        body = "\n".join(text).encode("utf-8")[: max(self.max_result - 512, 0)]
        note = (f"\n[bench's MCP gateway cut this result: {size} bytes, more than the "
                f"{self.max_result}-byte limit"
                + (f"; {left_out} non-text part(s) left out" if left_out else "") + "]")
        structured = getattr(result, "structured_content", None) is not None
        if structured:
            # a tool with an output schema must answer with structured
            # content, which cannot be cut and still mean anything: the run
            # is told the result was too large, as an error it can read
            note += "; its structured result is too large to pass on"
        return types.CallToolResult(
            content=[types.TextContent(type="text",
                                       text=body.decode("utf-8", errors="ignore") + note)],
            is_error=bool(result.is_error or structured))

    # ── HTTP ─────────────────────────────────────────────────────────
    def _host_ok(self, scope) -> bool:
        host = dict(scope.get("headers") or []).get(b"host", b"").decode("latin-1")
        return host in (f"127.0.0.1:{self.port}", f"localhost:{self.port}")

    def app(self) -> Starlette:
        server = Server("bench-mcp-gateway", version=VERSION,
                        on_list_tools=self.on_list_tools,
                        on_call_tool=self.on_call_tool)
        manager = StreamableHTTPSessionManager(server, stateless=True,
                                               json_response=True)

        async def agents(scope, receive, send):
            if scope["type"] != "http":
                return
            if not self._host_ok(scope):
                await JSONResponse({"error": "host"}, status_code=421)(scope, receive, send)
                return
            # /r/<service>/mcp[/]
            parts = [p for p in scope.get("path", "").split("/") if p]
            if parts and parts[0] == "r":       # Mount keeps its own prefix
                parts = parts[1:]
            if len(parts) < 2 or parts[1] != "mcp" or not NAME_RE.match(parts[0]):
                await JSONResponse({"error": "not found"}, status_code=404)(scope, receive, send)
                return
            auth = dict(scope.get("headers") or []).get(b"authorization", b"").decode("latin-1")
            token = auth[7:] if auth.lower().startswith("bearer ") else ""
            grant = self.state.grant(token)
            if grant is None:
                await JSONResponse({"error": "unauthorized"}, status_code=401,
                                   headers={"WWW-Authenticate": "Bearer"})(scope, receive, send)
                return
            if parts[0] not in (grant.get("services") or {}):
                await JSONResponse({"error": "forbidden"}, status_code=403)(scope, receive, send)
                return
            _SERVICE.set(parts[0])
            _GRANT.set(grant)
            await manager.handle_request(scope, receive, send)

        def admin(handler):
            async def guarded(request: Request):
                if not self._host_ok(request.scope):
                    return JSONResponse({"error": "host"}, status_code=421)
                presented = request.headers.get("authorization", "")
                if not self.state.admin_ok(presented[7:] if presented.startswith("Bearer ") else ""):
                    return JSONResponse({"error": "unauthorized"}, status_code=401)
                return await handler(request)
            return guarded

        async def health(request):
            return JSONResponse({"ok": True, "version": VERSION,
                                 "store": self.store_status()})

        async def status(request):
            return JSONResponse({"version": VERSION, "store": self.store_status(),
                                 "sessions": self.pool.status(),
                                 "services": {n: self.service_status(n, s)
                                              for n, s in self.state.services().items()}})

        async def tools(request):
            name = request.path_params["service"]
            svc = self.state.services().get(name)
            if svc is None:
                return JSONResponse({"error": f"no service '{name}'"}, status_code=404)
            try:
                async with self.upstream(name, svc) as client:
                    found = await upstream.list_all_tools(client)
                    instructions = getattr(client, "instructions", None)
                self.observe(name, svc, found)
            except Exception as exc:  # noqa: BLE001
                if upstream.sign_in_needed(exc):
                    return JSONResponse({"error": upstream.describe(exc),
                                         "code": "sign-in-needed"}, status_code=409)
                return JSONResponse({"error": upstream.describe(exc),
                                     "code": "unreachable"}, status_code=502)
            return JSONResponse({"service": name, "instructions": instructions,
                                 "tools": [{**upstream.tool_dict(t),
                                            "sha256": definition_hash(upstream.tool_dict(t))}
                                           for t in found]})

        async def secret(request):
            name = request.path_params["service"]
            if not NAME_RE.match(name):
                return JSONResponse({"error": "bad name"}, status_code=400)
            if self.store is None:
                return JSONResponse({"error": self.store_problem,
                                     "code": "store-unavailable"}, status_code=409)
            if request.method == "DELETE":
                self.store.delete(name)
                return JSONResponse({"ok": True})
            body = await request.json()
            if not isinstance(body, dict):
                return JSONResponse({"error": "a JSON object is required"}, status_code=400)
            held = self.store.get(name) or {}
            if "env" in body:
                # a stdio service's secrets, by variable name; an empty value
                # removes one
                env = body.get("env")
                if not isinstance(env, dict) or len(env) > 32 or not all(
                        re.match(r"^[A-Z_][A-Z0-9_]{0,63}$", str(k)) and isinstance(v, str)
                        and len(v) <= 8192 for k, v in env.items()):
                    return JSONResponse({"error": "env is {NAME: value}"}, status_code=400)
                stored = dict(held.get("env") or {})
                for k, v in env.items():
                    if v.strip():
                        stored[k] = v.strip()
                    else:
                        stored.pop(k, None)
                held["env"] = stored
                self.store.set(name, held)
                return JSONResponse({"ok": True, "stored": sorted(stored)})
            if "clientSecret" in body:
                # a client registered at the provider in advance: its secret
                # (the id and method are in the registry, which holds no secret)
                value = body.get("clientSecret")
                if not isinstance(value, str) or len(value) > 8192:
                    return JSONResponse({"error": "clientSecret is a string"}, status_code=400)
                if value.strip():
                    held["clientSecret"] = value.strip()
                else:
                    held.pop("clientSecret", None)
                self.store.set(name, held)
                return JSONResponse({"ok": True})
            key = body.get("apiKey")
            if not isinstance(key, str) or not key.strip() or len(key) > 8192:
                return JSONResponse({"error": "apiKey is required"}, status_code=400)
            held["apiKey"] = key.strip()
            self.store.set(name, held)
            return JSONResponse({"ok": True})

        async def unlock(request):
            body = await request.json()
            self.open_store(str((body or {}).get("passphrase", "")))
            return JSONResponse({"store": self.store_status()},
                                status_code=200 if self.store else 409)

        routes = [
            Route("/control/health", admin(health)),
            Route("/control/status", admin(status)),
            Route("/control/tools/{service}", admin(tools)),
            Route("/control/secret/{service}", admin(secret), methods=["POST", "DELETE"]),
            Route("/control/unlock", admin(unlock), methods=["POST"]),
            Mount("/r", app=agents),
        ]
        if self.oauth is not None:
            routes[0:0] = self.oauth.routes(admin)

        @contextlib.asynccontextmanager
        async def lifespan(_app):
            async with manager.run(), self.pool.running():
                if self.oauth is not None:
                    async with self.oauth.running():
                        yield
                else:
                    yield

        return Starlette(routes=routes, lifespan=lifespan)

    def store_status(self) -> dict:
        return {"kind": getattr(self.store, "kind", None),
                "note": getattr(self.store, "note", ""),
                "problem": self.store_problem}

    def service_status(self, name: str, svc: dict) -> dict:
        auth = (svc.get("auth") or {}).get("kind", "none")
        out = {"enabled": bool(svc.get("enabled", True)), "auth": auth}
        if auth == "header":
            out["credential"] = bool(self.store and (self.store.get(name) or {}).get("apiKey"))
        if svc.get("transport") == "stdio":
            held = ((self.store.get(name) or {}).get("env") or {}) if self.store else {}
            out["secrets"] = {k: bool(held.get(k)) for k, v in (svc.get("env") or {}).items()
                              if isinstance(v, dict)}
        if auth == "oauth" and self.oauth is not None:
            out.update(self.oauth.status(name))
            out["clientSecret"] = bool(self.store and
                                       (self.store.get(name) or {}).get("clientSecret"))
        # drift as last observed, kept only for tools still approved (an
        # operator's re-approval clears it at the next reload of the config)
        approved = svc.get("approved") if isinstance(svc.get("approved"), dict) else {}
        drift = {t: why for t, (why, sha) in (self.drift.get(name) or {}).items()
                 if approved.get(t) == sha}
        if drift:
            out["drift"] = dict(sorted(drift.items()))
        out.update(self.health.get(name) or {})
        return out
