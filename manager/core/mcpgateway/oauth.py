"""OAuth 2.1 for upstream MCP services: discover, sign in, keep signed in.

    discover   probe a URL: does it answer without a credential, want an
               API key, or point at an authorization server (RFC 9728
               protected-resource metadata → RFC 8414 / OIDC metadata)?
               Nothing is stored.
    begin      start the authorization-code flow with PKCE through the
               SDK's OAuthClientProvider: dynamic client registration, or a
               client the operator registered at the provider in advance
               (its id, its secret from the token store, and how the token
               endpoint authenticates it: none, client_secret_post or
               client_secret_basic). Then an authorization URL for a person
               to open. The redirect goes to the board
               (/settings/mcp/callback), whose page posts the code back.
               The tokens already held are kept until the new ones arrive:
               a sign-in that is declined or abandoned changes nothing.
    complete   hand the code (or the provider's error) to the waiting flow;
               the SDK exchanges it and the tokens land in the token store —
               never anywhere else.
    renew      a beat that refreshes every token before it expires (80 % of
               its lifetime, or 5 minutes before, whichever comes first),
               with backoff; and once, on demand, when an upstream rejects a
               token (`refresh_on_reject`). A refresh the server refuses
               (invalid_grant) needs a person to sign in again; one that
               fails for any other reason is retried, and the service stays
               signed in while its token is within its lifetime.

Not supported, and said so: private_key_jwt client authentication, and
client-ID metadata documents (a loopback board cannot publish one).

Agent calls use a provider that can never start an interactive flow: a
service whose tokens cannot be refreshed answers `sign-in-needed` rather
than leaving a run waiting for a person.
"""

from __future__ import annotations

import base64
import contextlib
import contextvars
import json
import secrets
import time
from urllib.parse import parse_qs, quote, urlparse

import anyio
import httpx2
from starlette.responses import JSONResponse
from starlette.routing import Route

from mcp.client.auth import OAuthClientProvider
from mcp.client.auth import oauth2 as _oauth2
from mcp.client.auth import utils as authutils
from mcp.shared.auth import (AuthorizationCodeResult, OAuthClientInformationFull,
                             OAuthClientMetadata, OAuthMetadata, OAuthToken,
                             ProtectedResourceMetadata)

import upstream
from gwstate import NAME_RE
from scrub import scrub

CALLBACK_PATH = "/settings/mcp/callback"
SIGN_IN_WAIT = 600          # seconds a person has to finish signing in
RENEW_EVERY = 60            # seconds between renewal passes
RENEW_FRACTION = 0.8
RENEW_MARGIN = 300


class Storage:
    """The SDK's TokenStorage, over bench's token store. Adds when tokens
    were obtained, so expiry survives a gateway restart.

    `staged` (an interactive sign-in): the tokens held are not offered to
    the flow, and a client it registers is kept in hand — both land in the
    store together, only when new tokens arrive. A sign-in that fails,
    is declined or is abandoned leaves the store as it was.
    `client` is a client the operator registered in advance, offered to
    the flow in place of any stored one.
    `readonly_client` (agent calls): the flow can never register a client
    of its own — an agent's request must not replace the operator's."""

    def __init__(self, gateway, name: str, *, staged: bool = False,
                 client: dict | None = None, readonly_client: bool = False):
        self.gateway, self.name = gateway, name
        self.staged = staged
        self.pending_client = client
        self.readonly_client = readonly_client

    def _held(self) -> dict:
        store = self.gateway.store
        if store is None:
            raise upstream.SignInNeeded(f"{self.name}: {self.gateway.store_problem}")
        return store.get(self.name) or {}

    def _put(self, held: dict) -> None:
        self.gateway.store.set(self.name, held)

    async def get_tokens(self):
        if self.staged:
            return None
        found = self._held().get("tokens")
        return OAuthToken(**found) if found else None

    async def set_tokens(self, tokens: OAuthToken) -> None:
        held = self._held()
        held["tokens"] = tokens.model_dump(mode="json", exclude_none=True)
        held["obtainedAt"] = time.time()
        for key in ("refreshError", "refreshFatal", "failures", "retryAt", "rejected"):
            held.pop(key, None)
        if self.staged and self.pending_client is not None:
            held["client"] = self.pending_client
        if held.get("needsScope") and _covers(tokens.scope, held["needsScope"]):
            held.pop("needsScope")       # the new grant covers what a call asked for
        self._put(held)

    def note_answer(self, response) -> None:
        """What an upstream said about the token, kept for the status and
        the next sign-in (agent calls only)."""
        if response.status_code == 401:
            reason = "rejected"
        elif response.status_code == 403 and authutils.extract_field_from_www_auth(
                response, "error") == "insufficient_scope":
            reason = "insufficient_scope"
        else:
            return
        store = self.gateway.store
        if store is None:
            return
        held = store.get(self.name) or {}
        held["rejected"] = {"at": time.time(), "reason": reason}
        if reason == "insufficient_scope":
            wanted = authutils.extract_scope_from_www_auth(response)
            if wanted:
                held["needsScope"] = _union(held.get("needsScope"), wanted)
        store.set(self.name, held)

    async def get_client_info(self):
        found = self.pending_client if self.staged else self._held().get("client")
        return OAuthClientInformationFull(**found) if found else None

    async def set_client_info(self, info: OAuthClientInformationFull) -> None:
        if self.readonly_client:
            raise upstream.SignInNeeded(f"{self.name}: sign-in needed")
        found = info.model_dump(mode="json", exclude_none=True)
        if self.staged:
            self.pending_client = found
            return
        held = self._held()
        held["client"] = found
        self._put(held)


def _words(scope) -> list[str]:
    return [w for w in str(scope or "").split() if w]


def _union(*scopes) -> str | None:
    out: list[str] = []
    for scope in scopes:
        for word in _words(scope):
            if word not in out:
                out.append(word)
    return " ".join(out) or None


def _covers(granted, wanted) -> bool:
    return set(_words(wanted)) <= set(_words(granted))


AUTH_METHODS = ("none", "client_secret_post", "client_secret_basic")


def token_auth(client: dict, form: dict, secret: str = "") -> tuple[dict, dict]:
    """A token request's client authentication, the way the client was
    registered (RFC 6749 §2.3.1): HTTP Basic, the form body, or none."""
    method = client.get("token_endpoint_auth_method") or "none"
    # the operator's stored secret wins: it is the one they last entered
    secret = secret or client.get("client_secret") or ""
    form = {**form, "client_id": client["client_id"]}
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    if method == "client_secret_basic" and secret:
        pair = f"{quote(client['client_id'], safe='')}:{quote(secret, safe='')}"
        headers["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
    elif method == "client_secret_post" and secret:
        form["client_secret"] = secret
    return form, headers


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
    """For agent calls. The SDK's provider loads the stored tokens once and
    keeps them. A pooled session lives across the gateway's own renewals,
    so before each request this one reloads from the store when the store
    holds another access token than the one in hand — a renewal reaches
    open sessions, and a refresh token the renewal rotated is never used
    stale.

    It also notes what the upstream said about the token: a 401 on the
    request itself (the token was rejected — the gateway refreshes once and
    retries, `OAuth.refresh_on_reject`), and a 403 `insufficient_scope`
    (the scope a call needs, which the next sign-in asks for). Neither is
    acted on here: this provider can never start an interactive flow."""

    async def _auth_flow(self, request):
        held = await self.context.storage.get_tokens()
        mine = self.context.current_tokens
        if held is not None and (mine is None or held.access_token != mine.access_token):
            self._initialized = False
        self._current_url = request.url
        flow = super()._auth_flow(request)
        try:
            outgoing = await flow.__anext__()
            while True:
                if self._registers(outgoing):
                    # an agent's request never registers a client: that is a
                    # person's sign-in. Refused before anything is sent.
                    await flow.aclose()
                    raise upstream.SignInNeeded(
                        f"{self.context.storage.name}: sign-in needed")
                incoming = yield outgoing
                if outgoing is request or outgoing.url == request.url:
                    self.context.storage.note_answer(incoming)
                outgoing = await flow.asend(incoming)
        except StopAsyncIteration:
            return

    def _registers(self, outgoing) -> bool:
        if outgoing.method != "POST" or outgoing.url == self._current_url:
            return False
        meta = self.context.oauth_metadata
        endpoint = str(meta.registration_endpoint) if meta and meta.registration_endpoint else None
        return (endpoint is not None and str(outgoing.url) == endpoint) \
            or outgoing.url.path.rstrip("/").endswith("/register")


# The scope an interactive sign-in asks for. The SDK chooses it (the
# WWW-Authenticate scope, else everything the service advertises) before it
# registers a client and builds the authorization URL; bench lets the
# operator name the scopes instead, and adds any scope a call was refused
# for. The SDK reads its chooser from its own module, so it is wrapped there
# once, and consults this only inside a sign-in this gateway started.
_FORCED: contextvars.ContextVar = contextvars.ContextVar("bench_scope", default=None)
_sdk_scopes = _oauth2.get_client_metadata_scopes


def _chosen_scopes(*args, **kwargs):
    chosen = _sdk_scopes(*args, **kwargs)
    forced = _FORCED.get()
    if forced is None:
        return chosen
    base, needs = forced
    return _union(base or chosen, needs)


_oauth2.get_client_metadata_scopes = _chosen_scopes


class OAuth:
    def __init__(self, gateway, public_base: str = ""):
        self.gateway = gateway
        self.public_base = public_base.rstrip("/")
        self.pending: dict[str, dict] = {}
        self.flows: dict[str, dict] = {}       # service -> latest flow outcome
        self._tg = None
        self._renewing: dict[str, anyio.Lock] = {}

    # ── providers ────────────────────────────────────────────────────
    def provider(self, name: str, svc: dict) -> OAuthClientProvider:
        """For agent calls and tool listings: never prompts, never
        registers a client. A token that is refused is said as sign-in
        needed (or the scope a call needs); the gateway refreshes once and
        retries before saying so to a run."""
        store = self.gateway.store

        async def no_redirect(_url):
            held = (store.get(name) if store else None) or {}
            if held.get("needsScope"):
                raise upstream.SignInNeeded(
                    f"{name}: a call needs the scope {held['needsScope']} — sign in again")
            raise upstream.SignInNeeded(f"{name}: sign-in needed")

        async def no_callback():
            raise upstream.SignInNeeded(f"{name}: sign-in needed")

        held = (store.get(name) if store else None) or {}
        if not held.get("client") or not (held.get("tokens") or {}).get("access_token"):
            # never signed in (or signed out): nothing to present, and the
            # SDK would otherwise register a client on a run's behalf
            raise upstream.SignInNeeded(f"{name}: sign-in needed")
        redirect = (held.get("client") or {}).get("redirect_uris", [None])[0] \
            or f"{self.public_base or 'http://127.0.0.1'}{CALLBACK_PATH}"
        return FreshProvider(svc["url"], _metadata(svc, redirect),
                             Storage(self.gateway, name, readonly_client=True),
                             no_redirect, no_callback)

    # ── discovery ────────────────────────────────────────────────────
    async def _metadata_at(self, http, candidates, model):
        for candidate in candidates:
            try:
                got = await http.get(candidate)
            except httpx2.HTTPError:
                continue
            if got.status_code == 200:
                with contextlib.suppress(ValueError):
                    return model.model_validate_json(got.content)
        return None

    async def discover(self, url: str) -> dict:
        """What a URL wants. Redirects are followed (at most 3, never from
        https to http) and the final URL reported; a server that refuses a
        POST is asked as a legacy SSE endpoint; a server with no
        protected-resource metadata is asked for the 2025-03-26 spec's
        authorization-server metadata at its own origin. Discovery is a
        proposal: the operator can change every answer."""
        probe = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                 "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                            "clientInfo": {"name": "bench-discover", "version": "1"}}}
        out: dict = {"transport": "http"}
        async with httpx2.AsyncClient(timeout=15, follow_redirects=True,
                                      max_redirects=3) as http:
            try:
                answer = await http.post(url, json=probe, headers={
                    "Accept": "application/json, text/event-stream"})
                if answer.status_code == 405:
                    # a legacy SSE endpoint takes a GET that streams
                    async with http.stream("GET", url, headers={
                            "Accept": "text/event-stream"}) as streamed:
                        if streamed.status_code < 400 and "text/event-stream" in \
                                streamed.headers.get("content-type", ""):
                            out["transport"] = "sse"
                        answer = streamed
            except httpx2.TooManyRedirects:
                return {"ok": False, "code": "redirects",
                        "why": "the service redirected more than 3 times"}
            except httpx2.HTTPError as exc:
                return {"ok": False, "code": "unreachable",
                        "why": f"{type(exc).__name__}: {exc}"}
            final = str(answer.url)
            if urlparse(url).scheme == "https" and urlparse(final).scheme != "https":
                return {"ok": False, "code": "redirect-downgrade",
                        "why": f"the service redirected from https to {final}"}
            if final != url:
                out["url"] = final
                url = final
            if answer.status_code < 400:
                return {**out, "ok": True, "auth": "none",
                        "why": "the service answered without a credential: no "
                               "authentication is needed to connect (some tools may "
                               "still ask for one — choose it below if so)"}
            if answer.status_code not in (401, 403):
                return {**out, "ok": True, "auth": "unknown",
                        "why": f"the service answered HTTP {answer.status_code}, not "
                               f"the way an MCP service usually does — choose its "
                               f"transport and authentication yourself"}
            resource_url = authutils.extract_resource_metadata_from_www_auth(answer)
            challenged = authutils.extract_scope_from_www_auth(answer)
            prm = await self._metadata_at(
                http, authutils.build_protected_resource_metadata_discovery_urls(
                    resource_url, url), ProtectedResourceMetadata)
            server = str(prm.authorization_servers[0]) \
                if prm and prm.authorization_servers else None
            meta = await self._metadata_at(
                http, authutils.build_oauth_authorization_server_metadata_discovery_urls(
                    server, url), OAuthMetadata)
            if meta is None:
                if server:
                    return {**out, "ok": True, "auth": "unknown",
                            "code": "no-authorization-server-metadata",
                            "why": f"{server} publishes no authorization-server "
                                   f"metadata — choose the authentication yourself"}
                return {**out, "ok": True, "auth": "header",
                        "why": "the service wants a credential and publishes no OAuth "
                               "metadata: it most likely takes an API key (choose OAuth "
                               "below if you know it signs in)"}
            if meta.registration_endpoint:
                registration = "dynamic"
            else:
                registration = "pre-registered"
            scopes = _words(challenged) or list(prm.scopes_supported or []) if prm \
                else _words(challenged)
            methods = list(meta.token_endpoint_auth_methods_supported or [])
            return {**out, "ok": True, "auth": "oauth", "issuer": str(meta.issuer),
                    "authorizationServer": server or str(meta.issuer),
                    "resource": str(prm.resource) if prm else None,
                    "legacy": prm is None,
                    "scopes": scopes[:32],
                    "scopesSupported": list(meta.scopes_supported or [])[:64],
                    "registration": registration,
                    "metadataDocument": bool(meta.client_id_metadata_document_supported),
                    "authMethods": [m for m in methods if m in AUTH_METHODS] or None,
                    "tokenEndpoint": str(meta.token_endpoint),
                    "pkce": "S256" in (meta.code_challenge_methods_supported or ["S256"]),
                    "why": f"this service uses OAuth 2.1 via {meta.issuer}"}

    # ── interactive sign-in ─────────────────────────────────────────
    def _client_for(self, name: str, svc: dict, redirect: str) -> tuple[dict | None, str | None]:
        """The client a sign-in uses: the operator's pre-registered one
        (from the registry, its secret from the store), or None for the
        SDK to register — and why it cannot, if it cannot."""
        auth = svc.get("auth") or {}
        if auth.get("registration") != "pre-registered":
            held = self.gateway.store.get(name) or {}
            old = held.get("client") or {}
            wanted = _union(" ".join(auth.get("scopes") or []) or None, held.get("needsScope"))
            # a dynamically registered client is reused only for the same
            # redirect, and only when it was registered for the scopes asked
            # for now; otherwise the flow registers a new one
            reuse = old.get("redirect_uris") == [redirect] and \
                (not old.get("scope") or _covers(old["scope"], wanted))
            return (old if reuse else None), None
        client_id = str(auth.get("clientId") or "")
        method = str(auth.get("clientAuth") or "none")
        if not client_id:
            return None, "this service needs a client registered at the provider: enter its client id"
        if method not in AUTH_METHODS:
            return None, f"the token endpoint method {method} is not supported"
        secret = (self.gateway.store.get(name) or {}).get("clientSecret")
        if method != "none" and not secret:
            return None, "the client secret is not stored: enter it and save"
        client = {"client_id": client_id, "redirect_uris": [redirect],
                  "token_endpoint_auth_method": method,
                  "grant_types": ["authorization_code", "refresh_token"],
                  "response_types": ["code"]}
        if method != "none":
            client["client_secret"] = secret
        return client, None

    async def begin(self, name: str, svc: dict, redirect: str) -> dict:
        if self._tg is None:
            return {"ok": False, "code": "not-ready", "why": "the gateway is starting"}
        store = self.gateway.store
        if store is None:
            return {"ok": False, "code": "store-unavailable",
                    "why": self.gateway.store_problem}
        client, problem = self._client_for(name, svc, redirect)
        if problem:
            return {"ok": False, "code": "client-needed", "why": problem}
        # a sign-in already waiting for this service is superseded
        for state, entry in list(self.pending.items()):
            if entry["service"] == name:
                entry["error"] = "superseded by a newer sign-in"
                entry["event"].set()
        held = store.get(name) or {}

        ready, box = anyio.Event(), {}
        done = anyio.Event()

        async def on_redirect(url: str) -> None:
            state = (parse_qs(urlparse(url).query).get("state") or [""])[0]
            box.update(url=url, state=state)
            self.pending[state] = {"service": name, "code": None, "iss": None,
                                   "error": None, "event": anyio.Event(),
                                   "started": time.time()}
            ready.set()

        async def on_callback() -> AuthorizationCodeResult:
            entry = self.pending[box["state"]]
            with anyio.fail_after(SIGN_IN_WAIT):
                await entry["event"].wait()
            if entry.get("error"):
                raise upstream.SignInNeeded(f"{name}: the sign-in was not completed "
                                            f"({entry['error']})")
            return AuthorizationCodeResult(code=entry["code"], state=box["state"],
                                           iss=entry.get("iss"))

        named = " ".join((svc.get("auth") or {}).get("scopes") or []) or None
        storage = Storage(self.gateway, name, staged=True, client=client)
        provider = OAuthClientProvider(svc["url"], _metadata(svc, redirect), storage,
                                       on_redirect, on_callback)

        async def flow():
            outcome = {"service": name, "at": time.time()}
            _FORCED.set((named, held.get("needsScope")))
            try:
                async with upstream.session(name, svc, store, auth=provider) as c:
                    await upstream.list_all_tools(c)
                outcome.update(ok=True)
            except BaseException as exc:  # noqa: BLE001 — every ending is said
                outcome.update(ok=False, why=scrub(upstream.describe(exc)))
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
        return {"ok": True, "authorizationUrl": box["url"], "state": box["state"],
                "redirectUri": redirect}

    async def complete(self, state: str, code: str, iss: str | None,
                       error: str | None = None) -> dict:
        entry = self.pending.get(state)
        if entry is None:
            return {"ok": False, "code": "unknown-state",
                    "why": "no sign-in is waiting for this answer — it finished, "
                           "expired or was never started here"}
        name = entry["service"]
        if error:
            # the provider's answer (access_denied, …): the waiting flow
            # ends now, and the tokens held before stay as they were
            entry["error"] = error
            entry["event"].set()
            return {"ok": False, "code": "declined", "service": name,
                    "why": f"the provider answered {error}; nothing changed"}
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
        """Signed in means a token the service has not refused, within its
        lifetime when it has one. A renewal that keeps failing is said
        (`renewing`), and is not yet a reason to stop using a token that is
        still valid."""
        held = (self.gateway.store.get(name) if self.gateway.store else None) or {}
        tokens = held.get("tokens") or {}
        expires_in = tokens.get("expires_in")
        obtained = float(held.get("obtainedAt", 0))
        expires = (obtained + float(expires_in)) if expires_in else None
        rejected = held.get("rejected") or {}
        refused = bool(rejected) and float(rejected.get("at", 0)) >= obtained
        signed_in = bool(tokens.get("access_token")) and not held.get("refreshFatal") \
            and not refused and (expires is None or expires > time.time())
        return {"signedIn": signed_in, "expiresAt": expires,
                "expiryKnown": expires is not None,
                "canRenew": bool(tokens.get("refresh_token")),
                "lastRefresh": held.get("lastRefresh"),
                "refreshError": scrub(held["refreshError"]) if held.get("refreshError") else None,
                "renewing": bool(held.get("refreshError")) and not held.get("refreshFatal"),
                "rejected": rejected.get("reason") if refused else None,
                "needsScope": held.get("needsScope"),
                "client": {"registration": (self.gateway.state.services().get(name, {})
                                            .get("auth") or {}).get("registration"),
                           "redirectUri": ((held.get("client") or {})
                                           .get("redirect_uris") or [None])[0]},
                "pending": any(p["service"] == name for p in self.pending.values()),
                "lastFlow": self.flows.get(name)}

    def due(self, held: dict, now: float) -> bool:
        tokens = held.get("tokens") or {}
        if not tokens.get("refresh_token") or not tokens.get("expires_in"):
            return False       # no lifetime: renewed when a call is refused
        if held.get("refreshFatal"):
            return False
        if held.get("refreshError") and now < held.get("retryAt", 0):
            return False
        lifetime = float(tokens["expires_in"])
        obtained = float(held.get("obtainedAt", 0))
        at = obtained + min(lifetime * RENEW_FRACTION, max(lifetime - RENEW_MARGIN, 0))
        return now >= at

    def _token_endpoint(self, svc: dict) -> str | None:
        auth = svc.get("auth") or {}
        if auth.get("tokenEndpoint"):
            return auth["tokenEndpoint"]
        issuer = auth.get("issuer") or svc.get("url")
        if not issuer:
            return None
        parsed = urlparse(issuer)
        return f"{parsed.scheme}://{parsed.netloc}/token"     # the legacy default

    async def renew(self, name: str, svc: dict) -> bool:
        lock = self._renewing.setdefault(name, anyio.Lock())
        async with lock:
            return await self._renew(name, svc)

    async def _renew(self, name: str, svc: dict) -> bool:
        store = self.gateway.store
        held = store.get(name) or {}
        tokens, client = held.get("tokens") or {}, held.get("client") or {}
        endpoint = self._token_endpoint(svc)
        if not endpoint or not client.get("client_id") or not tokens.get("refresh_token"):
            return False
        form = {"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"]}
        resource = (svc.get("auth") or {}).get("resource")
        if resource:
            form["resource"] = resource
        form, headers = token_auth(client, form, held.get("clientSecret") or "")
        fatal = False
        try:
            async with httpx2.AsyncClient(timeout=20) as http:
                answer = await http.post(endpoint, data=form, headers=headers)
            if answer.status_code != 200:
                code = ""
                with contextlib.suppress(ValueError, AttributeError):
                    code = str(answer.json().get("error", ""))
                # the server refused this grant: only a person's sign-in helps
                fatal = code in ("invalid_grant", "invalid_client", "unauthorized_client")
                raise RuntimeError(f"HTTP {answer.status_code}"
                                   + (f" {code}" if code else ""))
            fresh = OAuthToken.model_validate_json(answer.content)
        except Exception as exc:  # noqa: BLE001
            failures = int(held.get("failures", 0)) + 1
            held.update(refreshError=scrub(f"{type(exc).__name__}: {exc}")[:300],
                        failures=failures,
                        retryAt=time.time() + min(60 * 2 ** failures, 3600)
                        + secrets.randbelow(30))
            if fatal:
                held["refreshFatal"] = True
            store.set(name, held)
            return False
        # a server that does not rotate keeps the refresh token, and one that
        # names no scope keeps the scope it granted (RFC 6749 §6)
        if not fresh.refresh_token:
            fresh.refresh_token = tokens.get("refresh_token")
        if fresh.scope is None and tokens.get("scope"):
            fresh.scope = tokens["scope"]
        held["tokens"] = fresh.model_dump(mode="json", exclude_none=True)
        held.update(obtainedAt=time.time(), lastRefresh=time.time())
        for key in ("refreshError", "refreshFatal", "failures", "retryAt", "rejected"):
            held.pop(key, None)
        store.set(name, held)
        return True

    async def refresh_on_reject(self, name: str, svc: dict) -> bool:
        """A call or a listing was refused for its token: refresh once, now,
        if the token was refused (not a scope it lacks) and can be renewed.
        True when the caller may try once more on a fresh session."""
        store = self.gateway.store
        if store is None or (svc.get("auth") or {}).get("kind") != "oauth":
            return False
        held = store.get(name) or {}
        if (held.get("rejected") or {}).get("reason") != "rejected":
            return False
        if held.get("refreshFatal") or not (held.get("tokens") or {}).get("refresh_token"):
            return False
        return await self.renew(name, svc)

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
            return JSONResponse(await self.begin(name, svc, redirect))

        async def complete(request):
            body = await read(request) or {}
            state, code = str(body.get("state", "")), str(body.get("code", ""))
            error = str(body.get("error", ""))[:200] or None
            if not state or len(code) > 4096 or (not code and not error):
                return JSONResponse({"ok": False, "code": "bad-request"}, status_code=400)
            iss = body.get("iss") if isinstance(body.get("iss"), str) else None
            return JSONResponse(await self.complete(state, code, iss, error))

        async def forget(request):
            body = await read(request) or {}
            name = str(body.get("service", ""))
            if not NAME_RE.match(name) or self.gateway.store is None:
                return JSONResponse({"ok": False}, status_code=400)
            # sign-out drops what signing in produced; a secret the operator
            # entered (a pre-registered client's, an API key) stays until the
            # service is removed
            held = self.gateway.store.get(name) or {}
            kept = {k: held[k] for k in ("clientSecret", "apiKey", "env") if k in held}
            if kept:
                self.gateway.store.set(name, kept)
            else:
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
