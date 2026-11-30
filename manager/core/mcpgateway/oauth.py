"""OAuth 2.1 for upstream MCP services: discover, sign in, keep signed in.

    discover   probe a URL: does it answer without a credential, want an
               API key, or point at an authorization server (RFC 9728
               protected-resource metadata → RFC 8414 / OIDC metadata)?
               Nothing is stored.
    begin      start the authorization-code flow with PKCE through the
               SDK's OAuthClientProvider: dynamic client registration (or
               a client-ID metadata document, or a client the operator
               pre-registered), then an authorization URL for a person to
               open. The redirect goes to the board's own origin
               (/settings/mcp/callback), whose page posts the code back.
    complete   hand the code to the waiting flow; the SDK exchanges it and
               the tokens land in the token store — never anywhere else.
    renew      a beat that refreshes every token before it expires (80 % of
               its lifetime, or 5 minutes before, whichever comes first),
               with backoff. A refresh that fails leaves the service
               "sign-in needed", said on the board.

Agent calls use a provider that can never start an interactive flow: a
service whose tokens cannot be refreshed answers `sign-in-needed` rather
than leaving a run waiting for a person.
"""

from __future__ import annotations

import contextlib
import json
import secrets
import time
from urllib.parse import parse_qs, urlparse

import anyio
import httpx2
from starlette.responses import JSONResponse
from starlette.routing import Route

from mcp.client.auth import OAuthClientProvider
from mcp.client.auth import utils as authutils
from mcp.shared.auth import (AuthorizationCodeResult, OAuthClientInformationFull,
                             OAuthClientMetadata, OAuthMetadata, OAuthToken,
                             ProtectedResourceMetadata)

import upstream
from gwstate import NAME_RE

CALLBACK_PATH = "/settings/mcp/callback"
SIGN_IN_WAIT = 600          # seconds a person has to finish signing in
RENEW_EVERY = 60            # seconds between renewal passes
RENEW_FRACTION = 0.8
RENEW_MARGIN = 300


class Storage:
    """The SDK's TokenStorage, over bench's token store. Adds when tokens
    were obtained, so expiry survives a gateway restart."""

    def __init__(self, gateway, name: str):
        self.gateway, self.name = gateway, name

    def _held(self) -> dict:
        store = self.gateway.store
        if store is None:
            raise upstream.SignInNeeded(f"{self.name}: {self.gateway.store_problem}")
        return store.get(self.name) or {}

    def _put(self, held: dict) -> None:
        self.gateway.store.set(self.name, held)

    async def get_tokens(self):
        found = self._held().get("tokens")
        return OAuthToken(**found) if found else None

    async def set_tokens(self, tokens: OAuthToken) -> None:
        held = self._held()
        held["tokens"] = tokens.model_dump(mode="json", exclude_none=True)
        held["obtainedAt"] = time.time()
        held.pop("refreshError", None)
        self._put(held)

    async def get_client_info(self):
        found = self._held().get("client")
        return OAuthClientInformationFull(**found) if found else None

    async def set_client_info(self, info: OAuthClientInformationFull) -> None:
        held = self._held()
        held["client"] = info.model_dump(mode="json", exclude_none=True)
        self._put(held)


def _metadata(svc: dict, redirect: str) -> OAuthClientMetadata:
    scopes = (svc.get("auth") or {}).get("scopes") or []
    return OAuthClientMetadata(
        client_name="bench MCP gateway", redirect_uris=[redirect],
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"], token_endpoint_auth_method="none",
        scope=" ".join(scopes) or None)


def _valid_redirect(value: str) -> bool:
    try:
        parsed = urlparse(value)
    except ValueError:
        return False
    return (parsed.scheme in ("http", "https") and bool(parsed.netloc)
            and parsed.path == CALLBACK_PATH and not parsed.query
            and "@" not in parsed.netloc)


class FreshProvider(OAuthClientProvider):
    """The SDK's provider loads the stored tokens once and keeps them. A
    pooled session lives across the gateway's own renewals, so before each
    request this one reloads from the store when the store holds another
    access token than the one in hand — a renewal reaches open sessions,
    and a refresh token the renewal rotated is never used stale."""

    async def _auth_flow(self, request):
        held = await self.context.storage.get_tokens()
        mine = self.context.current_tokens
        if held is not None and (mine is None or held.access_token != mine.access_token):
            self._initialized = False
        flow = super()._auth_flow(request)
        try:
            outgoing = await flow.__anext__()
            while True:
                incoming = yield outgoing
                outgoing = await flow.asend(incoming)
        except StopAsyncIteration:
            return


class OAuth:
    def __init__(self, gateway, public_base: str = ""):
        self.gateway = gateway
        self.public_base = public_base.rstrip("/")
        self.pending: dict[str, dict] = {}
        self.flows: dict[str, dict] = {}       # service -> latest flow outcome
        self._tg = None

    # ── providers ────────────────────────────────────────────────────
    def provider(self, name: str, svc: dict) -> OAuthClientProvider:
        """For agent calls and tool listings: refreshes, never prompts."""
        async def no_redirect(_url):
            raise upstream.SignInNeeded(f"{name}: sign-in needed")

        async def no_callback():
            raise upstream.SignInNeeded(f"{name}: sign-in needed")

        held = (self.gateway.store.get(name) if self.gateway.store else None) or {}
        redirect = (held.get("client") or {}).get("redirect_uris", [None])[0] \
            or f"{self.public_base or 'http://127.0.0.1'}{CALLBACK_PATH}"
        return FreshProvider(svc["url"], _metadata(svc, redirect),
                             Storage(self.gateway, name), no_redirect, no_callback)

    # ── discovery ────────────────────────────────────────────────────
    async def discover(self, url: str) -> dict:
        probe = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                 "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                            "clientInfo": {"name": "bench-discover", "version": "1"}}}
        async with httpx2.AsyncClient(timeout=15, follow_redirects=False) as http:
            try:
                answer = await http.post(url, json=probe, headers={
                    "Accept": "application/json, text/event-stream"})
            except httpx2.HTTPError as exc:
                return {"ok": False, "code": "unreachable",
                        "why": f"{type(exc).__name__}: {exc}"}
            if answer.status_code < 400:
                return {"ok": True, "auth": "none",
                        "why": "the service answered without a credential"}
            if answer.status_code not in (401, 403):
                return {"ok": False, "code": "unexpected-status",
                        "why": f"the service answered HTTP {answer.status_code}"}
            resource_url = authutils.extract_resource_metadata_from_www_auth(answer)
            scope = authutils.extract_scope_from_www_auth(answer)
            prm = None
            for candidate in authutils.build_protected_resource_metadata_discovery_urls(
                    resource_url, url):
                got = await http.get(candidate)
                if got.status_code == 200:
                    with contextlib.suppress(ValueError):
                        prm = ProtectedResourceMetadata.model_validate_json(got.content)
                        break
            if prm is None or not prm.authorization_servers:
                return {"ok": True, "auth": "header",
                        "why": "the service wants a credential and publishes no "
                               "OAuth metadata: it most likely takes an API key"}
            server = str(prm.authorization_servers[0])
            meta = None
            for candidate in authutils.build_oauth_authorization_server_metadata_discovery_urls(
                    server, url):
                got = await http.get(candidate)
                if got.status_code == 200:
                    with contextlib.suppress(ValueError):
                        meta = OAuthMetadata.model_validate_json(got.content)
                        break
            if meta is None:
                return {"ok": False, "code": "no-authorization-server-metadata",
                        "why": f"{server} publishes no authorization-server metadata"}
            if meta.registration_endpoint:
                registration = "dynamic"
            elif meta.client_id_metadata_document_supported:
                registration = "metadata-document"
            else:
                registration = "pre-registered"
            scopes = (scope.split() if scope else None) or prm.scopes_supported \
                or meta.scopes_supported or []
            return {"ok": True, "auth": "oauth", "issuer": str(meta.issuer),
                    "authorizationServer": server, "resource": str(prm.resource),
                    "scopes": list(scopes)[:32], "registration": registration,
                    "tokenEndpoint": str(meta.token_endpoint),
                    "pkce": "S256" in (meta.code_challenge_methods_supported or ["S256"]),
                    "why": f"this service uses OAuth 2.1 via {meta.issuer}"}

    # ── interactive sign-in ─────────────────────────────────────────
    async def begin(self, name: str, svc: dict, redirect: str,
                    client: dict | None = None) -> dict:
        if self._tg is None:
            return {"ok": False, "code": "not-ready", "why": "the gateway is starting"}
        store = self.gateway.store
        if store is None:
            return {"ok": False, "code": "store-unavailable",
                    "why": self.gateway.store_problem}
        held = store.get(name) or {}
        old = held.get("client") or {}
        if client:                      # a client the operator pre-registered
            held["client"] = {"client_id": client["clientId"],
                              "redirect_uris": [redirect],
                              **({"client_secret": client["clientSecret"],
                                  "token_endpoint_auth_method": "client_secret_post"}
                                 if client.get("clientSecret") else
                                 {"token_endpoint_auth_method": "none"})}
        elif old.get("redirect_uris") != [redirect]:
            held.pop("client", None)    # registered for another redirect
        held.pop("tokens", None)
        store.set(name, held)

        ready, box = anyio.Event(), {}
        done = anyio.Event()

        async def on_redirect(url: str) -> None:
            state = (parse_qs(urlparse(url).query).get("state") or [""])[0]
            box.update(url=url, state=state)
            self.pending[state] = {"service": name, "code": None, "iss": None,
                                   "event": anyio.Event(), "started": time.time()}
            ready.set()

        async def on_callback() -> AuthorizationCodeResult:
            entry = self.pending[box["state"]]
            with anyio.fail_after(SIGN_IN_WAIT):
                await entry["event"].wait()
            return AuthorizationCodeResult(code=entry["code"], state=box["state"],
                                           iss=entry.get("iss"))

        provider = OAuthClientProvider(svc["url"], _metadata(svc, redirect),
                                       Storage(self.gateway, name), on_redirect, on_callback)

        async def flow():
            outcome = {"service": name, "at": time.time()}
            try:
                async with upstream.session(name, svc, store, auth=provider) as c:
                    await upstream.list_all_tools(c)
                outcome.update(ok=True)
            except BaseException as exc:  # noqa: BLE001 — every ending is said
                outcome.update(ok=False, why=upstream.describe(exc))
                if isinstance(exc, anyio.get_cancelled_exc_class()):
                    raise
            finally:
                outcome["at"] = time.time()          # when it ended
                self.flows[name] = outcome
                self.pending.pop(box.get("state", ""), None)
                done.set()
                ready.set()

        self._tg.start_soon(flow)
        with anyio.move_on_after(30):
            await ready.wait()
        if "url" not in box:
            outcome = self.flows.get(name) or {}
            if outcome.get("ok"):
                return {"ok": True, "signedIn": True}
            return {"ok": False, "code": "sign-in-failed",
                    "why": outcome.get("why", "the authorization flow did not start")}
        return {"ok": True, "authorizationUrl": box["url"], "state": box["state"]}

    async def complete(self, state: str, code: str, iss: str | None) -> dict:
        entry = self.pending.get(state)
        if entry is None:
            return {"ok": False, "code": "unknown-state",
                    "why": "no sign-in is waiting for this answer — it finished, "
                           "expired or was never started here"}
        name = entry["service"]
        entry.update(code=code, iss=iss)
        entry["event"].set()
        for _ in range(300):            # up to 30 s for the exchange
            outcome = self.flows.get(name)
            if outcome and outcome["at"] >= entry["started"]:
                if outcome.get("ok"):
                    return {"ok": True, "service": name}
                return {"ok": False, "code": "exchange-failed", "service": name,
                        "why": outcome.get("why")}
            await anyio.sleep(0.1)
        return {"ok": False, "code": "pending", "service": name,
                "why": "the token exchange is still running"}

    # ── renewal ─────────────────────────────────────────────────────
    def status(self, name: str) -> dict:
        held = (self.gateway.store.get(name) if self.gateway.store else None) or {}
        tokens = held.get("tokens") or {}
        expires_in = tokens.get("expires_in")
        expires = (held.get("obtainedAt", 0) + expires_in) if expires_in else None
        signed_in = bool(tokens.get("access_token")) and not held.get("refreshError") \
            and (expires is None or expires > time.time())
        return {"signedIn": signed_in, "expiresAt": expires,
                "canRenew": bool(tokens.get("refresh_token")),
                "lastRefresh": held.get("lastRefresh"),
                "refreshError": held.get("refreshError"),
                "pending": any(p["service"] == name for p in self.pending.values()),
                "lastFlow": self.flows.get(name)}

    def due(self, held: dict, now: float) -> bool:
        tokens = held.get("tokens") or {}
        if not tokens.get("refresh_token") or not tokens.get("expires_in"):
            return False
        if held.get("refreshError") and now < held.get("retryAt", 0):
            return False
        lifetime = float(tokens["expires_in"])
        obtained = float(held.get("obtainedAt", 0))
        at = obtained + min(lifetime * RENEW_FRACTION, max(lifetime - RENEW_MARGIN, 0))
        return now >= at

    async def renew(self, name: str, svc: dict) -> bool:
        store = self.gateway.store
        held = store.get(name) or {}
        tokens, client = held.get("tokens") or {}, held.get("client") or {}
        endpoint = (svc.get("auth") or {}).get("tokenEndpoint")
        if not endpoint or not client.get("client_id"):
            return False
        form = {"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                "client_id": client["client_id"]}
        resource = (svc.get("auth") or {}).get("resource")
        if resource:
            form["resource"] = resource
        if client.get("client_secret"):
            form["client_secret"] = client["client_secret"]
        try:
            async with httpx2.AsyncClient(timeout=20) as http:
                answer = await http.post(endpoint, data=form)
            if answer.status_code != 200:
                raise RuntimeError(f"HTTP {answer.status_code}: {answer.text[:200]}")
            fresh = OAuthToken.model_validate_json(answer.content)
        except Exception as exc:  # noqa: BLE001
            failures = int(held.get("failures", 0)) + 1
            held.update(refreshError=f"{type(exc).__name__}: {exc}"[:300],
                        failures=failures,
                        retryAt=time.time() + min(60 * 2 ** failures, 3600)
                        + secrets.randbelow(30))
            store.set(name, held)
            return False
        if not fresh.refresh_token:     # a server may keep the old one valid
            fresh.refresh_token = tokens.get("refresh_token")
        held["tokens"] = fresh.model_dump(mode="json", exclude_none=True)
        held.update(obtainedAt=time.time(), lastRefresh=time.time())
        for key in ("refreshError", "failures", "retryAt"):
            held.pop(key, None)
        store.set(name, held)
        return True

    async def renew_pass(self) -> None:
        store = self.gateway.store
        if store is None:
            return
        now = time.time()
        for name, svc in self.gateway.state.services().items():
            if (svc.get("auth") or {}).get("kind") != "oauth":
                continue
            held = store.get(name) or {}
            if self.due(held, now):
                await self.renew(name, svc)

    @contextlib.asynccontextmanager
    async def running(self):
        async with anyio.create_task_group() as tg:
            self._tg = tg

            async def beat():
                while True:
                    with contextlib.suppress(Exception):
                        await self.renew_pass()
                    await anyio.sleep(RENEW_EVERY)

            tg.start_soon(beat)
            try:
                yield
            finally:
                self._tg = None
                tg.cancel_scope.cancel()

    # ── control routes ──────────────────────────────────────────────
    def routes(self, admin):
        async def read(request):
            try:
                body = json.loads(await request.body() or b"{}")
            except ValueError:
                body = None
            return body if isinstance(body, dict) else None

        async def discover(request):
            body = await read(request)
            url = str((body or {}).get("url", ""))
            parsed = urlparse(url)
            if parsed.scheme not in ("https", "http") or "@" in parsed.netloc \
                    or not parsed.netloc:
                return JSONResponse({"ok": False, "code": "bad-url",
                                     "why": "a service URL is http(s), with no "
                                            "credentials in it"}, status_code=400)
            return JSONResponse(await self.discover(url))

        async def begin(request):
            body = await read(request) or {}
            name = str(body.get("service", ""))
            svc = self.gateway.state.services().get(name) if NAME_RE.match(name) else None
            if svc is None:
                return JSONResponse({"ok": False, "code": "unknown-service"}, status_code=404)
            redirect = str(body.get("redirectUri", ""))
            if not _valid_redirect(redirect):
                return JSONResponse({"ok": False, "code": "bad-redirect",
                                     "why": f"the redirect must end {CALLBACK_PATH}"},
                                    status_code=400)
            client = body.get("client")
            if client is not None and not (isinstance(client, dict)
                                           and isinstance(client.get("clientId"), str)):
                return JSONResponse({"ok": False, "code": "bad-client"}, status_code=400)
            return JSONResponse(await self.begin(name, svc, redirect, client))

        async def complete(request):
            body = await read(request) or {}
            state, code = str(body.get("state", "")), str(body.get("code", ""))
            if not state or not code or len(code) > 4096:
                return JSONResponse({"ok": False, "code": "bad-request"}, status_code=400)
            iss = body.get("iss") if isinstance(body.get("iss"), str) else None
            return JSONResponse(await self.complete(state, code, iss))

        async def forget(request):
            body = await read(request) or {}
            name = str(body.get("service", ""))
            if not NAME_RE.match(name) or self.gateway.store is None:
                return JSONResponse({"ok": False}, status_code=400)
            self.gateway.store.delete(name)
            self.flows.pop(name, None)
            return JSONResponse({"ok": True})

        async def renew_now(request):
            body = await read(request) or {}
            name = str(body.get("service", ""))
            svc = self.gateway.state.services().get(name)
            if svc is None or self.gateway.store is None:
                return JSONResponse({"ok": False}, status_code=404)
            return JSONResponse({"ok": await self.renew(name, svc),
                                 **self.status(name)})

        return [Route("/control/discover", admin(discover), methods=["POST"]),
                Route("/control/oauth/begin", admin(begin), methods=["POST"]),
                Route("/control/oauth/complete", admin(complete), methods=["POST"]),
                Route("/control/oauth/forget", admin(forget), methods=["POST"]),
                Route("/control/oauth/renew", admin(renew_now), methods=["POST"])]


def attach(gateway, public_base: str = "") -> OAuth:
    gateway.oauth = OAuth(gateway, public_base)
    return gateway.oauth
