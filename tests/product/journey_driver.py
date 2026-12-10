#!/usr/bin/env python3
"""One step of an orchestration journey, in a fresh process.

    python3 journey_driver.py <core> <step-json>

The harness (`tests/product/journey.py`) runs every step through this
file in a process of its own, with the layout's environment, so the
copied core resolves its roots exactly as an installed board would — and
so every step is also a restart: nothing a previous step held in memory
(the agent registry, reasoning jobs, the execution lock) survives into
the next one. Durable records are all that carry over, which is what the
scheduler's reconciliation claims to need.

A step prints one JSON line on stdout, its result, and nothing else.
Nothing here is a board: no HTTP server runs, no beat ticks. A pass is
`scheduler.run_pass()` called once, and a step waits for every thread it
started (agent reapers, check batches) before it reports.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

CORE = Path(sys.argv[1]).resolve()
STEP = json.loads(sys.argv[2])
sys.path.insert(0, str(CORE))

import agreements  # noqa: E402
import changes  # noqa: E402
import config  # noqa: E402
import coordinate  # noqa: E402
import decisions  # noqa: E402
import execowner  # noqa: E402
import gates  # noqa: E402
import movements  # noqa: E402
import operations  # noqa: E402
import orchestrator  # noqa: E402
import phasescope  # noqa: E402
import reasoning  # noqa: E402
import recovery  # noqa: E402
import scheduler  # noqa: E402
import state  # noqa: E402
import sync  # noqa: E402
import taskfiles  # noqa: E402

# as board.py does at startup: with BOARD_SYNC on, every commit the board
# makes publishes itself (a no-op with it off)
sync.install()

# a step must not wait for ever on a thread a bug left running
SETTLE_SECONDS = 120


def settle() -> None:
    """Wait for every thread this step started: reapers, check batches,
    PR openings. A step that returns while one is still running would
    report a world that is about to change."""
    deadline = time.time() + SETTLE_SECONDS
    while time.time() < deadline:
        others = [t for t in threading.enumerate()
                  if t is not threading.main_thread() and t.is_alive()]
        if not others:
            return
        time.sleep(0.05)
    raise SystemExit("journey step: a thread never finished: "
                     + ", ".join(t.name for t in threading.enumerate()))


def stages() -> dict:
    found = {}
    for stage in taskfiles.collect()["stages"]:
        for task in stage["tasks"]:
            found[task["file"]] = stage["slug"]
    return found


def card(filename: str) -> dict:
    stage = taskfiles.find_stage_of(filename)
    task = taskfiles.read_task(config.TASKS / stage / filename, stage)
    return {"stage": stage, "pr": task.get("pr"), "body": task["body"]}


def open_prs() -> list[str]:
    """What the board's own watcher does as the actor when a card it moved
    enters review: open its PR. No beat runs here, so the step does it."""
    opened = []
    for name, stage in stages().items():
        if stage != "review":
            continue
        task = taskfiles.read_task(config.TASKS / stage / name, stage)
        if task.get("pr") or task.get("isPhase"):
            continue
        branch = f"task/{name[:-3]}"
        if config.git_run(config.REPO, "rev-parse", "--verify", "--quiet",
                          branch).returncode != 0:
            continue
        opened.append(changes.open_pr_now(name))
    return opened


CRASHED = 70


def crash(where: str | None) -> None:
    """Kill this process at one of the windows a real board can die in:

    - `launch-before`: after the launch's intent is durable, before the
      launch path is entered;
    - `launch-after`: after the launch path returned a running run, before
      its receipt is written (the run's own process lives on, orphaned,
      and nobody reaps it);
    - `merge-after`: after the merge and its publication, before the
      merge's receipt is written.
    """
    if where is None:
        return
    import agents
    import completion
    if where == "launch-before":
        agents.start_agent = lambda *a, **k: os._exit(CRASHED)
    elif where == "launch-after":
        real = agents.start_agent

        def after(*args, **kwargs):
            real(*args, **kwargs)
            os._exit(CRASHED)
        agents.start_agent = after
    elif where == "pr-created":
        # task 212: the host created a phase's PR and the process died
        # before the card's PR line or the attempt's receipt was written
        import githost
        real_open = githost.open_change

        def created(head, *args, **kwargs):
            result = real_open(head, *args, **kwargs)
            if head.startswith("phase/"):
                os._exit(CRASHED)
            return result
        githost.open_change = created
    elif where == "merge-after":
        real_merge = completion.complete_task

        def merged(*args, **kwargs):
            real_merge(*args, **kwargs)
            os._exit(CRASHED)
        completion.complete_task = merged
    else:
        raise SystemExit(f"journey step: no crash window {where!r}")


RACE_SECONDS = 60
RACE: dict = {}


def race(spec: dict | None) -> None:
    """Force one interleaving a live board can hit by timing alone (task
    155): the run launched on `hold` finishes — its reaper files the
    report and moves the card into review/ — exactly while `during` is
    being launched, between `taskfiles.collect()` listing the in-progress
    directory and reading `hold`'s card from it.

    `at` says which read: `authorize`, the first one inside the
    scheduler's `execute` for `during` (the authorization before its
    intent), or `launch`, the first one inside `agents.start_agent` for
    it (the launch's own preflight). The reaper is held until then; the
    read waits for it to finish. Both waits are bounded, and what
    happened is recorded in `RACE` for the step's result — a barrier that
    timed out says so, and is never read as the product's own failure.
    The held reaper is always let go when `during`'s launch ends, so the
    step's `settle()` sees every thread finish."""
    if not spec:
        return
    import agents
    hold, during, at = spec["hold"], spec["during"], spec["at"]
    if at not in ("authorize", "launch"):
        raise SystemExit(f"journey step: no race point {at!r}")
    go, done = threading.Event(), threading.Event()
    RACE.update(hold=hold, during=during, at=at, released=False,
                reaped=False, timeout=None, cardThere=None, reaperError=None)
    # `authorize`: anywhere in the scheduler's execute of `during`, whose
    # first board reading is the authorization before its intent
    inside = {"authorize": False, "launch": False}
    real_reap, real_read = agents._reap_agent, taskfiles.read_task
    real_execute, real_start = scheduler.execute, agents.start_agent

    def reap(agent_id, proc, log_file):
        if (state.AGENTS.get(agent_id) or {}).get("task") != hold:
            return real_reap(agent_id, proc, log_file)
        if not go.wait(RACE_SECONDS):
            RACE["timeout"] = "the held reaper was never released"
        try:
            real_reap(agent_id, proc, log_file)
            RACE["reaped"] = True
        except BaseException as exc:  # noqa: BLE001 — recorded, then re-raised
            RACE["reaperError"] = type(exc).__name__
            raise
        finally:
            done.set()

    def read_task(path, slug, *args, **kwargs):
        if (inside[at] and not RACE["released"] and slug == "in-progress"
                and Path(path).name == hold):
            RACE["released"] = True
            go.set()
            if not done.wait(RACE_SECONDS):
                RACE["timeout"] = "the released reaper never finished"
            RACE["cardThere"] = Path(path).is_file()
        return real_read(path, slug, *args, **kwargs)

    def execute(task, item, board=None, start=None):
        mine = task["file"] == during
        inside["authorize"] = inside["authorize"] or mine
        try:
            return real_execute(task, item, board, start)
        finally:
            if mine:
                inside["authorize"] = False
                go.set()

    def start_agent(filename, *args, **kwargs):
        mine = filename == during
        inside["launch"] = inside["launch"] or mine
        try:
            return real_start(filename, *args, **kwargs)
        finally:
            if mine:
                inside["launch"] = False

    agents._reap_agent = reap
    taskfiles.read_task = read_task
    scheduler.execute = execute
    agents.start_agent = start_agent


JAM: dict = {}
JAM_SECONDS = 30


def jam(spec: dict | None) -> None:
    """Make one board commit fail the way a concurrent git makes it fail
    (task 155): the work-state index is held — `index.lock` exists, as
    git itself creates it — for the whole of the commit of `file`'s move
    into `to`, and let go when that commit returns. Nothing is timed to
    make it happen — the only waits are bounded ones for a lock another
    git already holds, or for a colliding commit's events, each recorded
    as a timeout if it runs out: the commit meets a held index on every attempt, so it
    fails exactly as the observed one did, and the card has moved on disk
    with the move unrecorded. What happened is in `JAM`.

    No wait of the fixture's is ever made inside `taskfiles.COMMIT_LOCK`
    while the other side still needs that lock to get where it is going:
    a colliding commit waits for the jammed commit to arrive before it
    enters the real commit, so whichever of the two threads gets here
    first, the board's other commits in between still go through."""
    if not spec:
        return
    target, stage = spec["file"], spec["to"]
    collide = spec.get("collide") or {}
    JAM.update(file=target, to=stage, jammed=False, committed=None, lockHeld=None,
               timeout=None, commits=[])
    if collide:
        JAM.update(collide=collide, collided=None)
    placed, collided, staged = threading.Event(), threading.Event(), threading.Event()
    armed = threading.Event()     # the jammed commit has arrived (`staged` only)
    real_commit = taskfiles.commit_paths
    real_git = taskfiles._git
    stager: dict = {}

    def _git(*args, **kwargs):
        # `collide.staged`: the colliding commit's `git add` succeeds, and
        # only then is the index held — so its commit fails with the
        # card's paths already staged, as the 06:58 full-suite run's did
        done = real_git(*args, **kwargs)
        if (stager.get("thread") is threading.current_thread()
                and args[:1] == ("add",) and done.returncode == 0
                and not staged.is_set()):
            JAM["stagedBeforeJam"] = True
            staged.set()
            if not placed.wait(RACE_SECONDS):
                JAM["timeout"] = "the jam was never placed after the staged add"
        return done

    if collide.get("staged"):
        JAM.update(stagedBeforeJam=False, armed=False)
        taskfiles._git = _git

    def real(filename, message, spec_, failure):
        # every board commit while the jam is installed, and its outcome:
        # the evidence of which commits met the held index
        ok = real_commit(filename, message, spec_, failure)
        JAM["commits"].append({"file": filename, "message": message.splitlines()[0],
                               "committed": ok,
                               "thread": threading.current_thread().name})
        return ok

    def commit_paths(filename, message, spec_, failure):
        if (collide and filename == collide["file"]
                and collide.get("message", "") in message
                and JAM.get("collided") is None
                and threading.current_thread() is not threading.main_thread()):
            # `collide`: the next commit another thread makes of this card
            # meets the held index — as the observed report commit did
            # (task 155). It waits for the jam to be in place, boundedly,
            # and the jam waits for it to end before its own commit runs.
            JAM["collideArrived"] = True
            if collide.get("staged"):
                # Its add must stage before the jam, and the jam is placed
                # inside the jammed commit — so it waits for that commit to
                # arrive, here, *outside* `taskfiles.COMMIT_LOCK`: the
                # board's other commits on the way there (a member's
                # orchestration records) need that lock, and an add that
                # waited for the jam while holding it held them back until
                # its own timeout — the Python 3.11 CI failure of the
                # staged-add journey (task 155, tests/test_jam_fixture.py).
                if not armed.wait(RACE_SECONDS):
                    JAM["timeout"] = "the jammed commit never arrived for the staged add"
                stager["thread"] = threading.current_thread()
            elif not placed.wait(RACE_SECONDS):
                JAM["timeout"] = "the jam was never placed for the colliding commit"
            try:
                JAM["collided"] = real(filename, message, spec_, failure)
                return JAM["collided"]
            finally:
                collided.set()
        if filename != target or f"→ {stage} " not in message or JAM["jammed"]:
            return real(filename, message, spec_, failure)
        if collide.get("staged"):
            JAM["armed"] = True
            armed.set()
        if collide.get("staged") and not staged.wait(RACE_SECONDS):
            JAM["timeout"] = "the colliding commit never staged"
            return real(filename, message, spec_, failure)
        root = config.state_repo()
        found = config.git_run(root, "rev-parse", "--git-path", "index.lock")
        lock = Path(found.stdout.strip())
        if not lock.is_absolute():
            lock = root / lock
        # exclusive, as git itself creates it — never into a lock another
        # git holds, whose rename would take the jam away mid-commit. A
        # git already holding it is waited out, boundedly, and counted; a
        # jam that could not be taken says so and is never a reproduction.
        deadline = time.monotonic() + JAM_SECONDS
        JAM["contended"] = 0
        while True:
            try:
                os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                break
            except FileExistsError:
                JAM["contended"] += 1
                if time.monotonic() > deadline:
                    JAM["timeout"] = "the work-state index was never free to jam"
                    return real(filename, message, spec_, failure)
                time.sleep(0.01)
        JAM["jammed"] = True
        try:
            if collide:
                placed.set()
                if not collided.wait(RACE_SECONDS):
                    JAM["timeout"] = "the colliding commit never ended"
            JAM["committed"] = real(filename, message, spec_, failure)
        finally:
            JAM["lockHeld"] = lock.is_file()
            if JAM["lockHeld"]:
                lock.unlink()
        return JAM["committed"]

    taskfiles.commit_paths = commit_paths


PUBLICATION: dict = {}


def hold_publication(spec: dict | None):
    """Delay the board's own publication past a phase's first PR attempt
    (task 212) — the ordering a live board hits by timing alone: the
    phase card's move into review/ commits, the commit hook's push runs
    on a thread of its own, and the phase's PR is asked for before that
    push lands, so the PR guard reads the application base one board
    commit ahead of its remote and refuses.

    At `file`'s move into `review`, publication is first drained (every
    earlier board commit pushed, so nothing older is held), then every
    push asked for afterwards waits — on its own thread, before
    `sync.push_now` takes sync's lock, and outside every commit and
    state lock — until that card's first PR attempt has returned. Then
    the held pushes run as they would have:

    - `at: "publish"` starts the drain and the hold as the phase
      scope's publish step begins for `file`, instead of at its move;
    - `enabled: False` is the control: drained, never held;
    - `drop: True` models a push that failed (origin unreachable): the
      pushes asked for from the move until the pass ends return
      `offline` without pushing, so nothing is published by them and
      nothing claims it was; the next pass's pushes run as usual;
    - `stray: True` commits a person's own (non-`board:`) work on the
      application base right after the drain and never pushes it: a
      genuinely unpublished base, which sync refuses to publish and the
      PR guard refuses to open over.

    Every wait is bounded and recorded as a timeout if it runs out; the
    hold is always let go when the pass ends (`release_publication`), so
    the step's `settle()` sees every thread finish. What happened is in
    `PUBLICATION`."""
    if not spec:
        return
    target = spec["file"]
    enabled, drop = spec.get("enabled", True), bool(spec.get("drop"))
    stray = bool(spec.get("stray"))
    go = threading.Event()
    go.set()
    PUBLICATION.update(file=target, enabled=enabled, drop=drop, held=False,
                       released=False, attempted=False, failure=None,
                       drained=None, moved=False, pushes=[], timeout=None)
    PUBLICATION["_go"] = go
    real_move, real_push, real_pr = taskfiles.move_task, sync.push_now, changes.maybe_open_pr
    real_publish = phasescope.publish

    def push_now():
        # a dropped push stays dropped for the rest of the pass: the
        # network that failed it does not come back mid-step
        held = PUBLICATION["held"] and (drop or not PUBLICATION["released"])
        if held and drop:
            PUBLICATION["pushes"].append({"outcome": "offline", "dropped": True})
            return "offline"
        if held and not go.wait(RACE_SECONDS):
            PUBLICATION["timeout"] = "a held push was never released"
        outcome = real_push()
        PUBLICATION["pushes"].append({"outcome": outcome, "held": held})
        return outcome

    def move_task(filename, from_stage, to_stage, *args, **kwargs):
        if filename == target and to_stage == "review" and not PUBLICATION["moved"]:
            # no commit, sync or state lock is held here: drain what is
            # already waiting, so only this move's publication is delayed
            PUBLICATION["drained"] = real_push()
            PUBLICATION["moved"] = True
            if stray:
                # a person's own commit on the application base, never
                # pushed: an unpublished base no board may publish
                config.git_run(config.REPO, "commit", "-q", "--allow-empty",
                               "-m", "work in progress, not yet pushed")
                PUBLICATION["stray"] = config.git_run(
                    config.REPO, "rev-parse", config.APP_BASE).stdout.strip()
            if enabled:
                go.clear()
                PUBLICATION["held"] = True
        return real_move(filename, from_stage, to_stage, *args, **kwargs)

    def publish(phase):
        # `at: "publish"`: the hold starts as the phase scope's publish
        # step begins, not at the move into review/ — so every board
        # commit the step itself makes before it asks (its own records on
        # the card) is unpublished when the guard reads the base
        if phase["file"] == target and not PUBLICATION["moved"]:
            PUBLICATION["drained"] = real_push()
            PUBLICATION["moved"] = True
            if enabled:
                go.clear()
                PUBLICATION["held"] = True
        return real_publish(phase)

    def maybe_open_pr(filename):
        try:
            return real_pr(filename)
        finally:
            if filename == target and PUBLICATION["moved"] and not PUBLICATION["attempted"]:
                PUBLICATION["attempted"] = True
                PUBLICATION["failure"] = changes.open_failure(filename)
                release_publication()

    sync.push_now = push_now
    changes.maybe_open_pr = maybe_open_pr
    if spec.get("at") == "publish":
        phasescope.publish = publish
    else:
        taskfiles.move_task = move_task


def publication() -> dict:
    """What the hold recorded, and how far the application base is ahead
    of its remote-tracking branch now — the reading the PR guard makes."""
    out = {k: v for k, v in PUBLICATION.items() if not k.startswith("_")}
    remote = changes.remote()
    ahead = config.git_run(config.REPO, "rev-list", "--count",
                           f"{remote}/{config.APP_BASE}..{config.APP_BASE}")
    count = ahead.stdout.strip()
    out["baseAhead"] = int(count) if ahead.returncode == 0 and count.isdigit() else None
    return out


def release_publication() -> None:
    go = PUBLICATION.get("_go")
    if go is not None and not go.is_set():
        PUBLICATION["released"] = True
        go.set()


def put_in_force(doc: dict) -> dict:
    current, _ = agreements.draft_document()
    agreements.save_draft(doc, agreements.revision(current))
    return agreements.apply(agreements.effective()["revision"],
                            agreements.revision(doc), actor="ada")


def agreement(spec: dict) -> dict:
    doc = agreements.new_draft()
    doc["bench"]["enabled"] = spec.get("enabled", True)
    words = spec.get("authority", list(agreements.AUTHORITIES))
    doc["bench"]["authority"] = {w: w in words for w in agreements.AUTHORITIES}
    for key in ("capacity", "ceilings"):
        if key in spec:
            doc["bench"].setdefault(key, {}).update(spec[key])
    if "phases" in spec:
        doc["phases"] = spec["phases"]
    return doc


def public_ops() -> list[dict]:
    keep = ("key", "action", "file", "status", "scope", "code", "attempt",
            "agent", "head", "outcome")
    # the reason too, bounded, so a journey that fails on an operation's
    # outcome can say why the operation ended as it did (task 155)
    return [{k: o.get(k) for k in keep if k in o}
            | ({"reason": str(o["reason"])[:300]} if o.get("reason") else {})
            for o in operations.all_ops()]


def calls() -> list[dict]:
    path = Path(STEP["calls"])
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def run() -> dict:
    kind = STEP["step"]
    if kind in ("read", "adopt", "resolve"):
        # a designated installation's board process holds its own lock, as
        # a pass takes it; taking it changes no record and ends with the step
        owner = execowner.reading()
        if owner["role"] == "designated-here" and not owner["lockHeld"]:
            execowner.acquire_lock()
    if kind == "describe":
        return {"repo": str(config.REPO), "work": str(config.work_root()),
                "tasks": str(config.TASKS), "external": config.EXTERNAL,
                "shares": config.app_shares_state_repository(),
                "identity": movements.identity()}
    if kind == "enable":
        applied = put_in_force(agreement(STEP.get("agreement", {})))
        if STEP.get("designate", True):
            execowner.designate(execowner.designation_revision(
                execowner.read_designation()[0]), actor="ada")
        return {"revision": applied["revision"], "owner": execowner.reading()["role"]}
    if kind == "scope":
        current = agreements.effective()["revision"]
        return agreements.set_scope(STEP["scope"], STEP["action"], current,
                                    card=STEP.get("card"), actor="ada")
    if kind == "move":
        taskfiles.move_task(STEP["file"], STEP["from"], STEP["to"],
                            actor=STEP.get("actor", "you"))
        return {"stage": taskfiles.find_stage_of(STEP["file"])}
    if kind == "pass":
        crash(STEP.get("crash"))
        race(STEP.get("race"))
        jam(STEP.get("jam"))
        if "backoff" in STEP:
            # the one clock a journey shortens: a retry's backoff (60s and
            # doubling on a board). Whether a retry waits is still decided
            # by the scheduler; only how long is the test's.
            scheduler.BACKOFF_SECONDS = recovery.BACKOFF_SECONDS = STEP["backoff"]
        hold_publication(STEP.get("hold_publication"))
        try:
            result = scheduler.run_pass()
        finally:
            release_publication()
        settle()
        if STEP.get("observe", True):
            # a live board's next beat sees the endings of the runs it
            # launched while it still holds them; this process is about to
            # exit, so it looks now (observing launches nothing)
            scheduler.observe()
            coordinate.observe()
        opened = open_prs() if STEP.get("open_prs", True) else []
        settle()
        return {"pass": result, "opened": opened, "stages": stages(),
                "ops": public_ops(), **({"race": dict(RACE)} if RACE else {}),
                **({"jam": dict(JAM)} if JAM else {}),
                **({"publication": publication()} if PUBLICATION else {})}
    if kind == "beat":
        # one tick of a live board's sync beat (`sync.beat`, every
        # BOARD_SYNC_INTERVAL): fetch, integrate, publish what is the
        # board's own — the owner of a publication a failed push left
        # behind. "off" where the board does not sync
        return {"sync": sync.pull_now(), "publication": publication()}
    if kind == "reason":
        found = reasoning.request(STEP["file"], STEP["need"], via=STEP.get("via", "orchestrator"))
        settle()
        job = reasoning.JOBS.get(found["job"]["id"]) or found["job"]
        return {"duplicate": found["duplicate"], "job": reasoning.public(job)}
    if kind == "answer":
        stage = taskfiles.find_stage_of(STEP["file"])
        reading = decisions.for_card(STEP["file"], stage)
        # the open question, or — to replay an answer — the first one
        question = next((q for q in reading["questions"] if q["state"] == "open"),
                        reading["questions"][0])
        text = (config.TASKS / stage / STEP["file"]).read_text(encoding="utf-8")
        brief = taskfiles.brief_sha(taskfiles.card_parts(text)["brief"])
        return decisions.answer(STEP["file"], stage, question=question["id"],
                                basis=STEP.get("basis", question["basis"]),
                                brief_sha=STEP.get("brief", brief),
                                actor_seen=STEP.get("actor_seen", "ada"),
                                choice=STEP.get("choice", 0),
                                request=STEP.get("request", "journey-answer"))
    if kind == "read":
        found = {"stages": stages(), "ops": public_ops(), "calls": calls(),
                 "eligibility": {}, "decisions": {}, "delivery": {}}
        tasks = [t for s in taskfiles.collect()["stages"] for t in s["tasks"]]
        for task in tasks:
            name = task["file"]
            found["eligibility"][name] = movements.eligibility(task, tasks)["code"]
            reading = decisions.for_card(name, found["stages"][name])
            found["decisions"][name] = {
                "questions": [{"text": q["text"], "state": q["state"]}
                              for q in reading["questions"]],
                "responses": len(reading["responses"]),
                "actions": [a.get("action") for a in reading.get("actions", [])]}
        for item in coordinate.plan()["items"]:
            found["delivery"][item["card"]] = {k: item.get(k) for k in
                                               ("state", "code", "head", "reason",
                                                "authority", "checks", "review",
                                                "label")}
        found["schedule"] = [{k: i.get(k) for k in ("card", "state", "code")}
                             for i in scheduler.plan()["items"]]
        found["phases"] = phasescope.projection()
        found["breaker"] = recovery.breaker()["open"]
        found["incidents"] = [recovery.public(i) for i in recovery.all_incidents()]
        found["reading"] = {"state": orchestrator.reading().get("state"),
                            "role": execowner.reading()["role"]}
        return found
    if kind == "card":
        return card(STEP["file"])
    if kind == "evidence":
        # bench's own records, each with the commit it is bound to — the
        # thing a review reads, rather than any run's account of itself
        import evidence
        checks = [{"check": r.get("check"), "outcome": r.get("outcome"),
                   "commit": (r.get("source") or {}).get("commit"),
                   "requester": (r.get("requester") or {}).get("intent")}
                  for r in evidence.for_task(STEP["file"])]
        verdicts = [{"verdict": v.get("verdict"), "head": v.get("head"),
                     "agent": v.get("agent")} for v in gates.verdicts_for(STEP["file"])]
        return {"checks": checks, "verdicts": verdicts}
    if kind == "resolve":
        return scheduler.resolve(STEP["key"], STEP["decision"], actor="ada")
    if kind == "reset-breaker":
        return recovery.breaker_reset(actor="ada")
    if kind == "handover":
        return orchestrator.handover(execowner.designation_revision(
            execowner.read_designation()[0]), actor="ada")
    if kind == "gate":
        scope = gates.scope_for(taskfiles.read_task(
            config.TASKS / "review" / STEP["file"], "review"))
        return {"decision": gates.evaluate(STEP["file"], scope)["decision"]}
    raise SystemExit(f"journey step: unknown step {kind!r}")


REFUSALS = (decisions.Refused, execowner.Refused, agreements.Refused,
             phasescope.Refused, ValueError, LookupError)


if __name__ == "__main__":
    try:
        out = run()
    except REFUSALS as exc:
        # a refusal is an answer, reported as one: the step changed nothing
        # the code it names did not say it changed
        out = {"refused": True, "kind": type(exc).__name__,
               "code": getattr(exc, "code", None), "message": str(exc)[:400]}
    settle()
    # an unended run in a process about to exit is a run nobody will reap
    assert not any(r.get("status") == "running" for r in state.AGENTS.values())
    print(json.dumps(out, default=str))
