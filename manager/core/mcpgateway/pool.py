"""Upstream sessions held per run.

A run's calls to one service reuse one upstream session instead of opening
a fresh one (an `initialize`, and for stdio a whole process) per call. The
session belongs to that run alone — keyed by the run's grant, the service
and the service's configuration — so no state passes between runs.

Each session lives in a task of its own, which enters the client and waits
to be told to close, so the client's cancel scopes are entered and left in
one task; requests use the client from their own tasks. A session closes:

- after `idle` seconds with no use,
- when the run's grant is gone or expired (the run ended, or was revoked),
- when the service's configuration changes,
- when the gateway stops,
- when it breaks — the next use opens a fresh one.

Bounds: `per_run` sessions per run and `total` in all. Past them the
oldest idle session is closed; with none idle, the request is served by a
one-shot session that is not kept.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import time

import anyio


def fingerprint(svc: dict) -> str:
    """What a session was opened against. A change to any of it is a new
    session; the approved tool hashes and the enabled flag are not part of
    how a session reaches the service, so they are left out."""
    shape = {k: svc.get(k) for k in ("url", "transport", "auth", "command", "env", "args")}
    return hashlib.sha256(json.dumps(shape, sort_keys=True, default=str)
                          .encode()).hexdigest()[:16]


class _Entry:
    def __init__(self, key: tuple, run: str):
        self.key = key
        self.run = run
        self.client = None
        self.error: BaseException | None = None
        self.ready = anyio.Event()
        self.close = anyio.Event()
        self.done = anyio.Event()
        self.busy = 0
        self.last = time.monotonic()
        self.opened = time.time()
        self.uses = 0


class Pool:
    def __init__(self, opener, *, idle: float = 300.0, per_run: int = 4,
                 total: int = 64, live=None, current=None):
        """`opener(name, svc)` is an async context manager yielding a client;
        `live(run)` says whether a run's grant still stands; `current()`
        maps each enabled service to its present fingerprint."""
        self.opener = opener
        self.idle = idle
        self.per_run = per_run
        self.total = total
        self.live = live or (lambda _run: True)
        self.current = current
        self.entries: dict[tuple, _Entry] = {}
        self.tg = None
        self.opened = 0          # sessions opened, for tests and status

    # ── lifecycle ────────────────────────────────────────────────────
    @contextlib.asynccontextmanager
    async def running(self, beat: float = 15.0):
        async with anyio.create_task_group() as tg:
            self.tg = tg
            tg.start_soon(self._beat, beat)
            try:
                yield self
            finally:
                for entry in list(self.entries.values()):
                    entry.close.set()
                self.tg = None
                tg.cancel_scope.cancel()

    async def _beat(self, every: float) -> None:
        while True:
            await anyio.sleep(every)
            self.sweep(self.current() if self.current else None)

    def sweep(self, current: dict | None = None) -> int:
        """Close what should no longer be open. `current` maps a service to
        its present fingerprint (the gateway's config, read now)."""
        closed = 0
        now = time.monotonic()
        for entry in list(self.entries.values()):
            _run, name, fp = entry.key
            stale = current is not None and current.get(name) != fp
            idle = entry.busy == 0 and now - entry.last > self.idle
            if stale or idle or not self.live(entry.run):
                closed += self._drop(entry)
        return closed

    def _drop(self, entry: _Entry) -> int:
        if self.entries.get(entry.key) is entry:
            del self.entries[entry.key]
        if not entry.close.is_set():
            entry.close.set()
            return 1
        return 0

    def drop_run(self, run: str) -> int:
        return sum(self._drop(e) for e in list(self.entries.values()) if e.run == run)

    # ── use ──────────────────────────────────────────────────────────
    async def _own(self, entry: _Entry, name: str, svc: dict) -> None:
        try:
            async with self.opener(name, svc) as client:
                entry.client = client
                self.opened += 1
                entry.ready.set()
                await entry.close.wait()
        except BaseException as exc:  # noqa: BLE001 — told to whoever waits
            entry.error = exc
            if isinstance(exc, anyio.get_cancelled_exc_class()):
                raise
        finally:
            entry.client = None
            entry.ready.set()
            entry.done.set()
            if self.entries.get(entry.key) is entry:
                del self.entries[entry.key]

    def _room(self, run: str) -> bool:
        mine = [e for e in self.entries.values() if e.run == run]
        for crowd, cap in ((mine, self.per_run), (list(self.entries.values()), self.total)):
            if len(crowd) < cap:
                continue
            idle = sorted((e for e in crowd if e.busy == 0), key=lambda e: e.last)
            if not idle:
                return False
            self._drop(idle[0])
        return True

    @contextlib.asynccontextmanager
    async def lease(self, run: str, name: str, svc: dict):
        """A client for one run's use of one service: its pooled session,
        opened if it has none. Yields (client, reused)."""
        # what should be closed is closed before anything is reused: the
        # beat does this too, and a request should never ride a session
        # whose run was revoked, or that sat idle past its time
        self.sweep(self.current() if self.current else None)
        key = (run, name, fingerprint(svc))
        entry = self.entries.get(key)
        if entry is not None and (entry.close.is_set() or entry.error is not None):
            self._drop(entry)
            entry = None
        if entry is None:
            if self.tg is None or not run or not self._room(run):
                async with self.opener(name, svc) as client:   # one-shot, not kept
                    yield client, False
                return
            entry = _Entry(key, run)
            self.entries[key] = entry
            self.tg.start_soon(self._own, entry, name, svc)
            reused = False
        else:
            reused = entry.uses > 0
        entry.busy += 1
        try:
            await entry.ready.wait()
            if entry.error is not None or entry.client is None:
                raise entry.error or RuntimeError(f"{name}: the session closed")
            entry.uses += 1
            yield entry.client, reused
        finally:
            entry.busy -= 1
            entry.last = time.monotonic()

    def broken(self, run: str, name: str, svc: dict) -> None:
        """The session failed under a request: close it, so the next use
        opens a fresh one."""
        entry = self.entries.get((run, name, fingerprint(svc)))
        if entry is not None:
            self._drop(entry)

    def status(self) -> dict:
        return {"open": len(self.entries), "opened": self.opened,
                "idle": self.idle, "perRun": self.per_run, "total": self.total}
