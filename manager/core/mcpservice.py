"""The board's side of the MCP gateway: its runtime, its process, and the
grants each run is given.

    runtime   the gateway's own venv (state/mcp/runtime/), built only by an
              explicit install from the hash-pinned lock in
              core/mcpgateway/requirements.lock. Bench core never imports
              anything from it. A runtime built from another lock is out of
              date and is not started.
    daemon    one gateway process on loopback (BOARD_MCP_PORT, 26072), its
              own process group, an owner token in its environment. Started
              while an enabled service exists and the runtime is current;
              re-adopted after a board restart only when /proc proves it is
              bench's own; never signalled otherwise. It outlives a board
              restart on purpose: running agents keep their access.
    grants    per run: the services and tools the run's role may use, a
              fresh token, and a file the gateway reads. Issued at launch,
              revoked when the board sees the run end, expired after
              BOARD_MCP_GRANT_HOURS whatever happens, and swept when the run
              they were issued for is no longer running.

What a run is granted is decided here once, recorded in its manifest
(`found["mcp"]`), and rendered by its adapter from `AGENT_MCP`. The token
travels as `BENCH_MCP_TOKEN` and nowhere else: not in a manifest, a prompt,
a log or the page.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import config
import doctor
import mcppolicy
import records
import state

OWNER_ENV = "BENCH_MCP_OWNER"
PORT = int(config.setting("BOARD_MCP_PORT", "26072") or 26072)
GRANT_HOURS = float(config.setting("BOARD_MCP_GRANT_HOURS", "12") or 12)
TOKEN_STORE = config.setting("BOARD_MCP_TOKEN_STORE", "keyring").strip() or "keyring"
CALL_TIMEOUT = config.setting("BOARD_MCP_CALL_TIMEOUT", "120").strip() or "120"
IDLE = config.setting("BOARD_MCP_IDLE", "300").strip() or "300"
REDIRECT_BASE = config.setting("BOARD_MCP_REDIRECT_BASE", "").strip()
CALLBACK_PATH = "/settings/mcp/callback"
STATUS_TTL = 10.0
_LOCK = threading.RLock()
_STATUS: dict = {"at": 0.0, "value": None}
_BACKOFF: dict = {"next": 0.0, "failures": 0}


def root() -> Path:
    return config.STATE / "mcp"


def gateway_dir() -> Path:
    return config.CORE / "mcpgateway"


def runtime_dir() -> Path:
    return root() / "runtime"


def runtime_python() -> Path:
    return runtime_dir() / "bin" / "python"


# ── the runtime ──────────────────────────────────────────────────────
def lock_hash() -> str:
    try:
        return hashlib.sha256((gateway_dir() / "requirements.lock").read_bytes()).hexdigest()
    except OSError:
        return ""


def runtime_status() -> dict:
    """Installed, current, or neither — and why."""
    python = runtime_python()
    if not python.is_file():
        return {"state": "not-installed", "why": "the gateway runtime is not "
                "installed — Install gateway runtime in Settings → MCP services"}
    try:
        stamp = (runtime_dir() / ".bench-lock").read_text().strip()
    except OSError:
        stamp = ""
    if stamp != lock_hash():
        return {"state": "out-of-date", "why": "the gateway runtime was built from "
                "another lock — reinstall it"}
    return {"state": "current", "why": ""}


def install() -> dict:
    """Build the runtime from the pinned lock. Downloads from PyPI. Only a
    person's click (or `board.py --mcp-install`) calls this."""
    lock = gateway_dir() / "requirements.lock"
    target = runtime_dir()
    staging = target.with_name("runtime.new")
    shutil.rmtree(staging, ignore_errors=True)
    uv = shutil.which("uv")
    try:
        if uv:
            steps = [[uv, "venv", "-q", "--python", "python3", str(staging)],
                     [uv, "pip", "install", "-q", "--require-hashes", "--python",
                      str(staging / "bin" / "python"), "-r", str(lock)]]
        else:
            steps = [["python3", "-m", "venv", str(staging)],
                     [str(staging / "bin" / "python"), "-m", "pip", "install", "-q",
                      "--require-hashes", "-r", str(lock)]]
        for argv in steps:
            done = subprocess.run(argv, capture_output=True, text=True, timeout=900)
            if done.returncode != 0:
                shutil.rmtree(staging, ignore_errors=True)
                return {"ok": False, "why": (done.stderr or done.stdout)[-1500:]}
    except (OSError, subprocess.TimeoutExpired) as exc:
        shutil.rmtree(staging, ignore_errors=True)
        return {"ok": False, "why": str(exc)}
    (staging / ".bench-lock").write_text(lock_hash() + "\n")
    stop()
    shutil.rmtree(target, ignore_errors=True)
    staging.rename(target)
    return {"ok": True, "how": "uv" if uv else "pip", **runtime_status()}


# ── the daemon ───────────────────────────────────────────────────────
def admin_token() -> str:
    path = root() / "admin.token"
    try:
        return path.read_text().strip()
    except OSError:
        pass
    root().mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, token.encode())
    finally:
        os.close(fd)
    return token


def _daemon() -> dict:
    try:
        return json.loads((root() / "daemon.json").read_text())
    except (OSError, ValueError):
        return {}


def _owned(record: dict) -> bool:
    pid, owner = record.get("pid"), record.get("owner")
    if not pid or not owner:
        return False
    try:
        raw = Path(f"/proc/{int(pid)}/environ").read_bytes()
    except (OSError, ValueError):
        return False
    return f"{OWNER_ENV}={owner}".encode() in raw.split(b"\0")


def control(method: str, path: str, body: dict | None = None,
            timeout: float = 30.0) -> tuple[int, dict]:
    """One call to the gateway's control API. (0, {...}) when it does not
    answer at all."""
    port = _daemon().get("port") or PORT
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/control/{path}", data=data, method=method,
        headers={"Authorization": f"Bearer {admin_token()}",
                 "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            return answer.status, json.loads(answer.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read() or b"{}")
        except ValueError:
            return exc.code, {}
    except (OSError, ValueError) as exc:
        return 0, {"error": f"the gateway did not answer: {exc}"}


def health() -> dict | None:
    code, found = control("GET", "health", timeout=3)
    return found if code == 200 else None


def write_config() -> None:
    """The gateway's view of the registry: how to reach each service."""
    target = root() / "gateway.json"
    body = json.dumps(mcppolicy.gateway_config(), indent=1, sort_keys=True) + "\n"
    try:
        if target.read_text() == body:
            return
    except OSError:
        pass
    records.write_text(target, body, durable=True)
    _STATUS["at"] = 0.0


def _port_free(port: int) -> bool:
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def _persist_port(port: int) -> None:
    """Write BOARD_MCP_PORT into manager/local/.env — every other line kept
    as it is — so the next start, and `stop.sh`, find the gateway where it
    now listens. Start.sh does the same for the board's own port."""
    path = config.LOCAL / ".env"
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raw = ""
    lines, written = raw.splitlines(keepends=True), False
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped.startswith("#") and stripped.partition("=")[0].strip() == "BOARD_MCP_PORT":
            lines[index] = f"BOARD_MCP_PORT={port}\n"
            written = True
    if not written:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        lines.append(f"\n# the MCP gateway's port: {PORT} was taken by something else\n"
                     f"BOARD_MCP_PORT={port}\n")
    records.write_text(path, "".join(lines))


def _choose_port() -> tuple[int | None, str | None]:
    """BOARD_MCP_PORT, or — when something that is not this board's
    gateway holds it — the next free port, persisted. Never a port another
    process is listening on."""
    global PORT
    if _port_free(PORT):
        return PORT, None
    for candidate in range(PORT + 1, PORT + 50):
        if _port_free(candidate):
            old = PORT
            _persist_port(candidate)
            PORT = candidate
            return candidate, (f"port {old} is held by another program; the MCP gateway "
                               f"now uses {candidate} (written to manager/local/.env)")
    return None, f"no free port near {PORT} for the MCP gateway"


def start() -> dict:
    with _LOCK:
        if runtime_status()["state"] != "current":
            return {"ok": False, **runtime_status()}
        record = _daemon()
        if _owned(record) and health() is not None:
            return {"ok": True, "adopted": True, "port": record["port"]}
        if _owned(record):
            # bench's own gateway, alive and not answering: it serves no run,
            # and leaving it would hop the new one to another port and orphan
            # this one — it is stopped first (only ever bench's own)
            stop()
        port, moved = _choose_port()
        if port is None:
            return {"ok": False, "why": moved}
        if moved:
            state.record_board_event({"kind": "other", "actor": "board",
                                      "summary": f"MCP gateway: {moved}"})
        write_config()
        admin_token()
        owner = secrets.token_hex(8)
        env = {k: v for k, v in config.child_env().items()
               if not k.startswith(("AGENT_", "BOARD_RUN", "BOARD_PROGRESS"))}
        env[OWNER_ENV] = owner
        log = (root() / "gateway.log").open("ab")
        try:
            proc = subprocess.Popen(
                [str(runtime_python()), "-I", str(gateway_dir() / "gateway.py"),
                 "--state", str(root()), "--port", str(port),
                 "--store", TOKEN_STORE, "--call-timeout", CALL_TIMEOUT,
                 "--idle", IDLE],
                stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                env=env, start_new_session=True)
        finally:
            log.close()
        records.write_text(root() / "daemon.json", json.dumps(
            {"pid": proc.pid, "port": port, "owner": owner, "started": time.time()}))
        for _ in range(100):
            if health() is not None:
                _BACKOFF.update(next=0.0, failures=0)
                return {"ok": True, "port": port, **({"moved": moved} if moved else {})}
            if proc.poll() is not None:
                break
            time.sleep(0.1)
        _BACKOFF["failures"] += 1
        _BACKOFF["next"] = time.time() + min(10 * 2 ** _BACKOFF["failures"], 600)
        return {"ok": False, "why": "the gateway did not start — read "
                                    "manager/local/state/mcp/gateway.log"}


def ensure() -> dict:
    """The gateway running, for a person's action that needs it now (a
    discovery, a sign-in): started if the runtime is current and it is
    not answering. Never installs anything."""
    runtime = runtime_status()
    if runtime["state"] != "current":
        return {"ok": False, **runtime}
    if health() is not None:
        return {"ok": True}
    _BACKOFF["next"] = 0.0
    return start()


def stop() -> bool:
    """Stop the gateway only when it is provably bench's own."""
    record = _daemon()
    if not _owned(record):
        return False
    try:
        os.killpg(int(record["pid"]), signal.SIGTERM)
    except OSError:
        return False
    for _ in range(50):
        if not _owned(record):
            break
        time.sleep(0.1)
    else:
        try:
            os.killpg(int(record["pid"]), signal.SIGKILL)
        except OSError:
            pass
    _STATUS["at"] = 0.0
    return True


def _read_status() -> dict:
    code, found = control("GET", "status", timeout=3)
    value = {"running": code == 200, "store": found.get("store") if code == 200 else None,
             "services": found.get("services", {}) if code == 200 else {},
             "runtime": runtime_status(), "port": _daemon().get("port") or PORT,
             "tokenStore": TOKEN_STORE}
    _STATUS.update(at=time.time(), value=value)
    return value


_REFRESHING = threading.Lock()


def _refresh_in_background() -> None:
    if not _REFRESHING.acquire(blocking=False):
        return                     # one refresh at a time

    def run():
        try:
            _read_status()
        finally:
            _REFRESHING.release()
    threading.Thread(target=run, name="mcp-status", daemon=True).start()


def status(force: bool = False) -> dict:
    """The gateway's own reading, cached for a few seconds: daemon,
    store, and each service's sign-in state. A reading past its time is
    answered as it was while a fresh one is asked for in the background,
    so a board read never waits on the gateway; `force` waits."""
    value = _STATUS["value"]
    if force or value is None:
        with _LOCK:
            if not force and _STATUS["value"] is not None:
                return _STATUS["value"]
            return _read_status()
    if time.time() - _STATUS["at"] >= STATUS_TTL:
        _refresh_in_background()
    return value


# ── where a sign-in returns ──────────────────────────────────────────
def redirect_base() -> tuple[str, str | None]:
    """The origin an OAuth sign-in redirects back to, and why a configured
    one was not taken. Never the address a page happened to be opened at:
    a redirect URI is registered with a provider, so it must not move.

    Unset: the board on loopback (`http://127.0.0.1:<port>`, RFC 8252),
    so the sign-in is finished in a browser on this machine. Set: one
    origin — https, or http on loopback — that is also an allowed browser
    origin (BOARD_ALLOWED_ORIGINS), since its callback page posts back."""
    default = f"http://127.0.0.1:{state.serve_port}"
    raw = REDIRECT_BASE.rstrip("/")
    if not raw:
        return default, None
    try:
        parsed = urllib.parse.urlsplit(raw)
        port = parsed.port
    except ValueError:
        return default, f"BOARD_MCP_REDIRECT_BASE {raw!r} is not an origin"
    host = (parsed.hostname or "").lower()
    scheme = (parsed.scheme or "").lower()
    if parsed.path or parsed.query or parsed.fragment or parsed.username or not host:
        return default, f"BOARD_MCP_REDIRECT_BASE {raw!r} is scheme://host[:port] and nothing else"
    loopback = host in ("127.0.0.1", "localhost", "::1")
    if scheme != "https" and not (scheme == "http" and loopback):
        return default, (f"BOARD_MCP_REDIRECT_BASE {raw!r}: a sign-in returns over https, "
                         f"or plain http on loopback only")
    if not loopback and (scheme, host, port or 443) not in config.ALLOWED_ORIGINS:
        return default, (f"BOARD_MCP_REDIRECT_BASE {raw!r} is not in BOARD_ALLOWED_ORIGINS, "
                         f"so its callback page could not post the answer back")
    return raw, None


def redirect_uri() -> str:
    return redirect_base()[0] + CALLBACK_PATH


# ── the Configuration check's rows ───────────────────────────────────
def _daemon_alive() -> bool:
    record = _daemon()
    return bool(record.get("pid")) and _alive(record["pid"]) and _owned(record)


def doctor_findings() -> list[dict]:
    """What the Configuration check says about MCP services. Static: the
    registry, the runtime stamp, the daemon record and the gateway's last
    cached reading — no probe is started, no gateway is asked, nothing is
    written. A board with no service says so in one row."""
    f = doctor.finding
    registry = mcppolicy.read()
    services = registry["doc"].get("services") or []
    enabled = [s for s in services if s.get("enabled")]
    rows = []
    if registry["problems"]:
        rows.append(f("inspect", "mcp:registry", "failed",
                      "whether the MCP service registry reads as valid",
                      "; ".join(p.get("why", str(p)) if isinstance(p, dict) else str(p)
                                for p in registry["problems"][:5]),
                      remedy="Fix manager/local/mcp.json, or edit the services "
                             "again in Settings → MCP services."))
    elif not services:
        rows.append(f("inspect", "mcp:registry", "skipped",
                      "which MCP services agents may be given",
                      "none — no run is given an MCP service, and none of the "
                      "operator's own reaches a run either"))
        return rows
    else:
        rows.append(f("inspect", "mcp:registry", "passed",
                      "which MCP services agents may be given",
                      f"{len(services)} registered, {len(enabled)} enabled"))
    rt = runtime_status()
    rows.append(f("inspect", "mcp:runtime",
                  "passed" if rt["state"] == "current" else
                  ("deferred" if enabled else "skipped"),
                  "whether the gateway's runtime is installed from the current lock",
                  rt.get("why") or "installed from the current requirements.lock",
                  remedy=None if rt["state"] == "current" else
                  "Install gateway runtime in Settings → MCP services, or "
                  "board.py --mcp-install. It downloads pinned packages from PyPI."))
    cached = _STATUS.get("value") or {}
    alive = _daemon_alive()
    rows.append(f("inspect", "mcp:gateway",
                  "passed" if alive else ("failed" if enabled and rt["state"] == "current"
                                          else "skipped"),
                  "whether the MCP gateway is running",
                  (f"running on 127.0.0.1:{_daemon().get('port') or PORT}" if alive else
                   "not running" + ("" if enabled else " — no service is enabled")),
                  remedy=None if alive or not enabled else
                  "The board starts it on its next beat once the runtime is "
                  "installed; its log is manager/local/state/mcp/gateway.log."))
    store = cached.get("store") or {}
    if alive and store:
        rows.append(f("inspect", "mcp:token-store",
                      "failed" if store.get("problem") else "passed",
                      "where the gateway keeps service credentials",
                      store.get("problem") or store.get("note") or store.get("kind") or "",
                      remedy="Start a keystore, or set BOARD_MCP_TOKEN_STORE="
                             "encrypted-file and unlock it in Settings → MCP services."
                      if store.get("problem") else None))
    seen = cached.get("services") or {}
    for svc in enabled:
        name = svc["name"]
        st = seen.get(name)
        auth = (svc.get("auth") or {}).get("kind", "none")
        if st is None:
            rows.append(f("inspect", f"mcp:service:{name}", "skipped",
                          f"whether {name} can be handed to a run now",
                          "the gateway has not been read since the board started"))
            continue
        why = usable(name, auth, {"running": alive, "services": seen},
                     mcppolicy.secrets_of(svc))
        drift = sorted((st.get("drift") or {}).keys())
        if drift:
            why = (why + "; " if why else "") + \
                f"tools changed upstream and are withheld: {', '.join(drift)}"
        rows.append(f("inspect", f"mcp:service:{name}", "failed" if why else "passed",
                      f"whether {name} can be handed to a run now",
                      why or f"usable · {auth} · "
                             f"{len(svc.get('tools') or {})} approved tools",
                      remedy="Sign in, store its key, or review its changed tools "
                             "in Settings → MCP services." if why else None))
    return rows


# ── per-run grants ───────────────────────────────────────────────────
def _adapter_mcp(harness: str) -> dict:
    """What the harness declares about MCP: whether it can be handed gateway
    services at all, and how it spells a tool's name."""
    adapter = config.adapter_dir(harness)
    try:
        data = json.loads((adapter / "capabilities.json").read_text()) if adapter else {}
    except (OSError, ValueError):
        data = {}
    block = data.get("mcp") if isinstance(data.get("mcp"), dict) else {}
    fmt = block.get("toolName") if isinstance(block.get("toolName"), str) else ""
    caps = data.get("capabilities") or {}
    able = caps.get("mcp-gateway") == "enforced" and "{server}" in fmt and "{tool}" in fmt
    # a harness that cannot be held to bench's MCP configuration would hand
    # the run the operator's own servers beside bench's: it is given none
    isolated = caps.get("mcp-isolation") == "enforced"
    why = None
    if not able:
        why = f"the {harness} harness cannot be handed MCP services"
    elif not isolated:
        why = (f"the {harness} harness cannot be isolated from your own MCP servers, "
               f"so it is given none of bench's")
    return {"able": able and isolated, "toolName": fmt, "why": why}


def usable(name: str, auth: str, gateway: dict, secrets=()) -> str | None:
    """Why a visible service cannot be handed to a run now, or None."""
    if not gateway.get("running"):
        return "the MCP gateway is not running"
    found = (gateway.get("services") or {}).get(name) or {}
    if auth == "oauth" and found.get("needsScope"):
        return f"a call needs the scope {found['needsScope']}: sign in again"
    if auth == "oauth" and not found.get("signedIn"):
        return "sign-in needed"
    error = found.get("lastError") or {}
    if error.get("code") == "sign-in-needed" and \
            float(error.get("at") or 0) > float(found.get("lastOk") or 0):
        return "the service refused the gateway's credential: sign in again"
    if auth == "header" and not found.get("credential"):
        return "no API key is stored"
    stored = found.get("secrets") or {}
    missing = [n for n in secrets if not stored.get(n)]
    if missing:
        return f"secrets not stored: {', '.join(missing)}"
    return None


def plan(intent: str, harness: str) -> dict:
    """What a run of this intent on this harness would be granted, and
    what is left out and why. Visibility is not a requirement: a service
    that cannot be used now is left out with a note, never a refusal."""
    visible = mcppolicy.visible(intent)
    adapter = _adapter_mcp(harness)
    out = {"services": [], "omitted": [], "withheld": {}, "toolName": adapter["toolName"],
           "role": mcppolicy.role_of(intent), "harness": harness}
    if not visible:
        return out
    if not adapter["able"]:
        out["omitted"] = [{"name": s["name"], "why": adapter["why"]} for s in visible]
        out["harnessWhy"] = adapter["why"]     # configuration, not this moment
        return out
    gateway = status()
    for svc in visible:
        why = usable(svc["name"], svc["auth"], gateway, svc.get("secrets") or ())
        if why:
            out["omitted"].append({"name": svc["name"], "why": why})
            continue
        # tools whose definition the gateway saw change are withheld from
        # every run until reviewed: a grant does not name them
        drift = ((gateway.get("services") or {}).get(svc["name"]) or {}).get("drift") or {}
        if drift:
            out["withheld"][svc["name"]] = {t: f"its definition {why} since it was approved"
                                            if why == "changed" else
                                            "the service no longer offers it"
                                            for t, why in drift.items()}
            svc = {**svc, "tools": [t for t in svc["tools"] if t["name"] not in drift]}
            if not svc["tools"]:
                out["omitted"].append({"name": svc["name"],
                                       "why": "its tools changed and are withheld "
                                              "until reviewed in Settings"})
                continue
        out["services"].append(svc)
    return out


def attach(found: dict, intent: str) -> dict:
    """Freeze the MCP grant into a launch's manifest."""
    harness = ((found.get("selection") or {}).get("harness") or {}).get("name") or ""
    found["mcp"] = plan(intent, harness)
    found["mcp"]["block"] = hashlib.sha256(
        prompt_block(found).encode()).hexdigest()[:16]
    return found


def prompt_block(found: dict | None) -> str:
    grant = (found or {}).get("mcp") or {}
    return mcppolicy.prompt_block(grant.get("services"), grant.get("toolName") or "")


def with_context(context: str, found: dict | None) -> str:
    """For a prompt whose template has no `{mcp}` (refinement, reasoning,
    a Brain draft): the same common block, after the run's context."""
    block = prompt_block(found)
    if not block:
        return context
    return f"{context}\n\n{block}" if context else block


def calls(agent_id: str, limit: int = 200) -> list[dict]:
    """One run's MCP calls as the gateway recorded them, newest last:
    scrubbed and bounded at the source, read here as they are."""
    if not re.match(r"^[A-Za-z0-9._-]{1,128}$", agent_id or ""):
        return []
    try:
        lines = (root() / "calls" / f"{agent_id}.jsonl").read_text(
            encoding="utf-8").splitlines()[-limit:]
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            out.append(item)
    return out


def _runs_dir() -> Path:
    return root() / "runs"


def issue(agent_id: str, found: dict | None, pid: int | None = None) -> dict:
    """The environment a launch adds: AGENT_MCP for the adapter, and the
    run's own token. Empty when nothing is granted — the adapter is then
    given exactly the environment it always was."""
    grant = (found or {}).get("mcp") or {}
    services = grant.get("services") or []
    if not services:
        return {}
    token = secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode()).hexdigest()
    port = _daemon().get("port") or PORT
    expires = time.time() + GRANT_HOURS * 3600
    record = {"v": 1, "tokenHash": digest, "agent": agent_id,
              "intent": (found or {}).get("intent"), "role": grant.get("role"),
              "issued": time.time(), "expires": expires,
              "services": {s["name"]: {"tools": {t["name"]: t["sha256"] for t in s["tools"]}}
                           for s in services}}
    with _LOCK:
        records.write_text(root() / "grants" / f"{digest}.json",
                           json.dumps(record), durable=True)
        records.write_text(_runs_dir() / f"{agent_id}.json", json.dumps(
            {"tokenHash": digest, "expires": expires, "pid": pid}))
    adapter = {"v": 1, "services": [
        {"name": s["name"], "url": f"http://127.0.0.1:{port}/r/{s['name']}/mcp",
         "tools": [t["name"] for t in s["tools"]]} for s in services]}
    return {"AGENT_MCP": json.dumps(adapter), "BENCH_MCP_TOKEN": token}


def note_pid(agent_id: str, pid: int) -> None:
    path = _runs_dir() / f"{agent_id}.json"
    try:
        record = json.loads(path.read_text())
    except (OSError, ValueError):
        return
    record["pid"] = pid
    records.write_text(path, json.dumps(record))


def revoke(agent_id: str) -> bool:
    """The run has ended: its token stops working at once."""
    with _LOCK:
        path = _runs_dir() / f"{agent_id}.json"
        try:
            record = json.loads(path.read_text())
        except (OSError, ValueError):
            return False
        digest = str(record.get("tokenHash", ""))
        if len(digest) == 64:
            (root() / "grants" / f"{digest}.json").unlink(missing_ok=True)
        path.unlink(missing_ok=True)
        return True


def _alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, TypeError, ValueError):
        return False


def sweep() -> int:
    """Revoke grants whose run is over: expired, or a process that is gone
    and not one this board is still tracking as running."""
    revoked = 0
    with state.LOCK:
        running = {aid for aid, rec in state.AGENTS.items()
                   if rec.get("status") == "running"}
    try:
        found = list(_runs_dir().glob("*.json"))
    except OSError:
        return 0
    for path in found:
        agent_id = path.stem
        try:
            record = json.loads(path.read_text())
        except (OSError, ValueError):
            record = {}
        expired = float(record.get("expires") or 0) < time.time()
        gone = agent_id not in running and record.get("pid") and not _alive(record["pid"])
        if expired or gone:
            revoked += bool(revoke(agent_id))
    for orphan in (root() / "grants").glob("*.json") if (root() / "grants").is_dir() else ():
        try:
            if float(json.loads(orphan.read_text()).get("expires") or 0) < time.time():
                orphan.unlink(missing_ok=True)
        except (OSError, ValueError):
            orphan.unlink(missing_ok=True)
    return revoked


def wanted() -> bool:
    return any(s.get("enabled") for s in mcppolicy.services())


def beat() -> None:
    """One supervision pass: config, process, grants. Never raises."""
    try:
        if not wanted() and not _daemon():
            return
        write_config()
        if wanted() and runtime_status()["state"] == "current" \
                and time.time() >= _BACKOFF["next"] and health() is None:
            start()
        sweep()
    except Exception:  # noqa: BLE001 — a beat must not take the board down
        pass


def loop(interval: float = 15.0) -> None:
    while True:
        beat()
        time.sleep(interval)
