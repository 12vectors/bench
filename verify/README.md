# verify/ — bench's own checks, as programs bench can run

Bench asks projects to supply the programs that check their work (see
"Verification: bench runs the check" in `AGENTS.md`). These are bench's.
Three entrypoints, each an ordinary executable that runs against **the
checkout it is pointed at** and leaves a record of what it ran:

| Entrypoint | What it runs | Needs |
| --- | --- | --- |
| `verify/backend` | `python3 -m unittest discover -s tests -t . -v` — the whole suite, as CI runs it, timed per test and fixture (see "Where the backend suite's time goes"); **any skipped test is a setup error** | `node` on PATH and markdown-it-py, or their tests skip and the check refuses |
| `verify/docs` | `site/build.py --out <artifacts>/site`, then requires a written file for every route in `site/pages.json` | markdown-it-py (`site/requirements.txt`) |
| `verify/preflight` | `docs`: the docs interpreter imports markdown-it; `backend`: `node --version` runs on the check's PATH, `lsof` is on it, markdown-it imports, and the MCP gateway runtime built in the candidate imports `mcp`; `browser`: a Chromium starts with its sandbox. A profile's required `prepare` step | as the check it prepares |
| `verify/browser` | the board UI in a sandboxed Chromium against a real disposable bench backend: stages and cards drawn, layout at 1440/1280/1024 px, the six views, keyboard reach and focus ring on the ⚕ Configuration check, its dialog inside the viewport at 1440×900, 1280×800, 1024×768 and 640×400, accessible names; the Configuration check (task 79) from the header and from Settings → Diagnostics — one specific result and one scope sentence, successful and untested rows folded apart and never read as passed, purposes switched with focus kept, paths one per left-aligned row with a working Copy, partial / unsupported / blocked / stale / not-completed / execution-failed states, controlled execution changing the scope sentence, no narrow columns or overflow at 390 px and at 200 % zoom; the card's launch check — Implementation, Review and the review card's default purpose, branch, PR target, harness and model from the resolvers, a stacked card showing its own branches at 1440, 390 and 200 %, a blocked launch with its fix and no button, and a sheet opened before the policy changed refused by the launch's own preflight with nothing started; and the Settings view — every section at 1440/1024/640×400/390 px, the empty, refused and configured states read from the backend's own resolution, the draft→validate→preview→apply round trip, Check configuration reporting `ran == ['inspect']`, and accessible names in all eight sections; Settings → Agents — the compact harness/model rows and their inheritance, a per-purpose override applied and read back from the backend, a prompt rendered, diffed, saved, reset and recoverable, a broken template refused with nothing written, a stale draft refused as a conflict, and keyboard reach at 1440 and 390 px; filed reports read as Markdown — a review round in both themes beside a rebuilt "before" at the same viewport, prose/code typefaces and contrast measured, hostile HTML and links inert, nothing posted or fetched off the board, wide code and tables scrolling in place at 390 px and real 200% zoom, the reading place kept across a live update; the setup guide's application preview — a disposable web app with a disposable fixture configured with an acknowledged call-out, prepared and started by armed clicks, its ready URL serving the fixture, shown stale after a later commit in the card's worktree, its log free of the secret it was given, Check readiness and Stop fired from the keyboard with no process of its group left behind, both themes and 390 px; one delivery status per card (task 99) — the card face, the Overview, the detail head and the merge dialog reading the backend's word and primary action for the #94 fixtures F1/F3/F7/F9/F13/F16/F18/F23/F30, the status before its action and the action full width at 390 px, Enter arming without firing and Escape returning focus, no alarm for a check that lies ahead on an in-progress card, nothing written by reading, and folds, scroll and a focused action kept across a live update; relevance reviews in Reviews (task 84) — a card-79-shaped card opened from Activity's link onto its exact review beside a PR-review empty state, in both themes beside a rebuilt "before", a comment saved against the review and kept across a reload, a draft and its focus kept while a new review arrives live, Update card from this review failing on the stub, retried, proposing a diff and applied with nothing else launched, then discarded, keyboard order and 390 px; the page's own writes (task 112) on loopback, through an isolated loopback proxy whose origin is the backend's one `BOARD_ALLOWED_ORIGINS` entry, and refused with nothing changed through one whose origin is not; reference files (task 113) — an HTML and an SVG file under `reference/` whose scripts would read `/api/state`, first proved to run in a same-origin frame against a recording sink, then opened at their `/files/` URLs where each still renders and the sink hears nothing, and Settings → Installation's "Who calls this board" panel in report mode; the Orchestrator (task 145) — every section read with no run, check, worktree or ledger entry made, an agreement drafted, previewed and applied through the page with a delegated ungated merge said to be unverified, a Bench pause reaching the phase scope and a phase pause not reaching the Bench scope, a refused phase adoption said in words, an answer refused on a stale basis by the server, not offered where the page may not answer, then recorded on the card and in the resolved history, a manual takeover and reclaim, one named run cancelled after a confirmation stating its effects, recovery exhaustion and an unknown outcome shown and settled, the board strip and a card's Overview reaching the exact section and card, untrusted text inert and a token masked, typed text and open folds kept across a repaint, both themes at 1440 and 390 px; screenshots required | a Chromium that can start its sandbox |

The plain command still works and still needs nothing:
`python3 -m unittest discover -s tests`. `verify/backend` wraps it; it
does not replace it. The two differ on purpose about skips: the plain
command prints `OK (skipped=N)` and exits 0, while `verify/backend`
exits 2 naming every skip reason (kept in the log and in
`tests.skipReasons`). Every skip in this suite is a missing dependency
or platform tool (`node not available`, `markdown-it-py is not
installed`, `lsof`, `no gateway runtime`), so a skip is coverage that
did not run.

**Correction to earlier evidence.** An installed-runner run under a
service PATH without node reported `1996 tests ran: OK (skipped=121)`
and was recorded as `passed`. That was **not** full-suite evidence: 121
tests never ran. It now reads `setup-error` (and, with the
`backend-deps` preparation, `prepare-failed`). The full local run with
the interactive `python3` (1999 tests, no skips) remains valid; the
service environment is not yet ready for full verification.

## Focused runs: a fast loop, never the whole (task 162)

`verify/backend --select tests.test_x[.Case[.test_y]]` and
`verify/browser --case case_x[.Case[.test_y]]` (each repeatable, at most
32) run only what they name. With neither flag both entrypoints behave
exactly as above.

- **Exactly the declaration.** A backend selection is resolved in the
  candidate before anything runs (`selection.log`), every name must
  resolve to at least one test, and what ran must equal what resolved. A
  browser selection filters the cases `--cases` discovered; it is not a
  second runner. A path, glob or pattern, a repeated or nested name, a
  module that does not exist, a test that does not load and a selection
  of zero tests are each a setup error before anything runs. Skips are
  still refused, and a focused browser run still requires its declared
  screenshots (only the full run must also record a measurement).
- **Honest coverage.** The record carries `coverage` — `kind` (`full` or
  `focused`), `selection`, `discovered`, `ran` and, for the browser,
  `available` — beside the candidate's revision and source digest, the
  logs and the artifacts. The verdict line reads `PASSED (FOCUSED — not a
  whole-suite result)`, and the summary line carries `"coverage"`.
- **Never a full pass inside bench.** Offer a selection as a *scope* of
  the full check (`"scopes": {"contracts": ["--select", "tests.test_gitrepo"]}`),
  never as its own name or inside `run`. A scope's arguments are the
  evidence's coverage and identity, so a focused pass is not reused for a
  full request, does not meet a merge rule that requires the bare name or
  a declared equivalent of it, reads `stale / scope-changed` when its
  selection is edited, and does not combine with an older full pass at
  another commit (`tests/test_focused_verification.py` holds each).
- **Nothing is inferred.** No selection is derived from changed files.

**Browser cases use the shared transport API.** Before a browser starts,
every selected case module is read for browser use outside what the local
CDP browser and the remote Playwright adapter both provide (`goto`,
`wait`, `click`, `press`, `release`, `hover`, `reveal`, `eval`,
`viewport`, `zoom`, `key`, `screenshot`, `ax_nodes`, and `origin`,
`console`, `csp`). A case calling `call` (raw CDP) or `request` (the
adapter's wire op) is a setup error naming the file and line; at run time
cases are handed only that API, so a call hidden from the source check is
refused the same way. Of the state, only `origin` may be assigned (a case
pointing the page at a proxy or a second backend); every other assignment
is the harness's and is refused.

`verify/examples/focused-checks/` holds the walk-through (early
architecture checks, a changed browser case over `PW_WS`, the fast loop
then the final full run), an **inactive** policy example adding scopes to
`bench-backend` and `bench-browser` with no gates block, and optional
agent guidance. Nothing there changes a live grant, gate or prompt.

## Which checkout is tested

`--root`, else `BENCH_VERIFY_ROOT`, else the **working directory** — never
the directory the script was installed in, and never the application's
main checkout. When bench runs one of these as a named check it sets the
working directory to the check's execution root (the card's `worktree`,
or the `review` checkout pinned at a pull request's head), so the program
that runs is the one committed in that checkout and it tests that
checkout. The record says which of the three chose the root and whether
the runner lives inside it.

Layouts: in a bench **source** checkout (and in a card's worktree of one,
which is what an operator/candidate setup works in) everything here
applies. A **vendored** install (`.task-manager/` inside a host project)
does not ship `verify/` or `tests/` — the release manifest lists neither —
so there is nothing to run there; pointed at one anyway, the runner
records that the root has no revision of its own rather than borrowing
the host's. A copy outside git (a release artifact) is likewise run with
`revision: null` and a digest of its files.

## Outcomes

| Exit | Outcome | Means |
| --- | --- | --- |
| 0 | `passed` | the checks ran and every one held |
| 1 | `failed` | a check ran and said no: a test failed, the build refused, a measurement was out of bounds |
| 2 | `setup-error` | nothing trustworthy ran: not a bench checkout, a dependency missing, **zero tests discovered**, **a test module that could not be imported**, **any test skipped**, a browser that would not start (including no sandbox), **a required artifact absent or not written by this run**, **the candidate changed during the run**, a timeout |

A setup error is never a pass and never a skip. A browser case that
skips is counted as a setup error, and so is a transport error (an
adapter timeout, say) inside a case or one of its `subTest`s — named by
the sub-test — while an assertion there is a named failure. In `verify/backend` an error *inside*
a test (an exception the product raised) is still `failed`; only a module
unittest could not import is `setup-error`, because none of its tests ran.

**Bench's own runner does not see that distinction.** Installed
`verify.request` records any non-zero check exit as `failed`, so exit 2
from a check reads `failed` in bench's evidence (the check's own record
and log say `setup-error`). What bench *can* record as something other
than a test failure is a required preparation step that did not complete
— `prepare-failed`, check never run. That is why the examples declare
`verify/preflight` as each check's required `prepare`: a missing docs
dependency or a browser that cannot start its sandbox is caught there and
recorded in the right word. Setup errors the preflight cannot foresee
(an unimportable test module, a disposable backend that will not start,
source drift, a page that crashes mid-run) still read `failed` in bench's
evidence — **unless the check declares the verifier report contract**.

**With `"report": "v1"` on the check (task 164)** bench hands the
entrypoint `$BENCH_VERIFY_REPORT`, and `benchverify.Run` writes the
report there: exit 0 `passed`, 1 `failed`, 2 `setup-failed`, a cancelled
run `incomplete`, with one finding per browser case that did not pass.
Bench then records a setup error as `prepare-failed` (`verifier-setup`)
and an assertion as `failed`; a timeout, cancellation or launch error
stays bench's own reading. Adding `"report": "v1"` to a registered check
is the operator's decision in the policy document — nothing here changes
a live policy — and it changes the check's identity, so its earlier
passes read `check-changed` once.

`verify/preflight browser --probe` goes further than "a Chromium starts":
it starts a disposable backend, loads the board and switches a view by a
click and back, recording `connection`, `navigation` and `interaction`
separately with the logs and a screenshot. It is a health probe, never
feature coverage (`featureCoverage: false`), and never proof that a full
run will be stable.

A timeout kills the child's whole process group (each child is started
in a session of its own), so a forked backend or browser does not outlive
the check; leftovers in the group are killed when the child exits, too.

## The record

`result.json`, plus the full log(s), in a directory **made fresh for this
run**: `--artifacts D` (or `BENCH_VERIFY_ARTIFACTS`) names the parent and
each run creates `D/<check>-<UTC time>-<random>/` beneath it, so nothing a
previous run left in `D` can be read as this run's output. Without it,
**under bench's runner** (`BENCH_VERIFY` names the evidence) the parent is
`$HOME/bench-verification-artifacts/<evidence id>/`: bench removes the
check's `TMPDIR` as soon as the check ends, and the per-root `HOME` it
gives is the one directory it keeps. The work directory (scratch) stays
under `TMPDIR` and goes with it. The record says which applied
(`artifacts.kept`: `explicit`, `bench-home` or `work-directory`). Outside
bench, and with no `--artifacts`, it is `artifacts/` inside a fresh work
directory under `--scratch`, `BENCH_VERIFY_SCRATCH`, or `TMPDIR`. Those
kept directories are not pruned by anything here. The path is printed as the last line
(`record: <path>`). Artifacts or scratch inside the candidate are refused.
If no artifacts directory can be made at all, the record goes to stderr
and **nothing is written to the working directory**. Nothing is written
to a fixed system path. Browser screenshots and the metrics file must
also be non-empty and modified since the run started; their sizes and
SHA-256 are recorded.

The candidate's identity is read twice, before and after the product ran
(`candidate.after`). A different source digest afterwards turns the run
into `setup-error`: the result is not about the revision the record
names. Generated output goes outside the candidate by default, so a
clean run does not read as drift. The record holds: the candidate root and how it was chosen,
its git revision, whether it was dirty and a digest of every uncommitted
change; the runner's own path, argv, cwd and interpreter; the exact child
argv, cwd and exit status; the names (never the values) of the stripped
environment variables and the directed ones; and every artifact path.
The last lines of stdout repeat the outcome and identity, so bench's own
evidence log carries them even if the work directory is removed.

## Where the backend suite's time goes (task 163)

`verify/backend` runs its discovery under `verify/unittesttiming.py` by
default. That is unittest's own `main`, `TextTestRunner` and output with a
stopwatch added — the verbose lines, the `Ran N tests` line, the
`OK`/`FAILED (…)` summary, skips and the exit status are unittest's, which
`tests/test_unittest_timing.py` holds against the plain command. Nothing
about an outcome is decided by the collector. It writes `timings.json`
into the artifacts directory (`artifacts.timings`) and the record carries a
summary under `timing`. A focused run (`--select`) is the plain command and
is not timed; its record's `timing` says so.

| reading | what it covers |
| --- | --- |
| a test | `startTest` → `stopTest`: `setUp`, the method, `tearDown`, `addCleanup` callbacks |
| a class fixture | `setUpClass`, `tearDownClass` and class cleanups, timed around unittest's suite hooks |
| a module fixture | `setUpModule`, `tearDownModule` (a module's teardown is not also counted in the next module's setup) |
| `discovery` | importing every test module, before the first test |
| `run`, `elapsed` | the whole run; `elapsed` = discovery + run |
| `unattributed` | `run` less every test and fixture: unittest's own bookkeeping and printing |

All are wall-clock `perf_counter` seconds in the test process. Each file
names the interpreter, platform, CPU count and argv it was taken under; the
record beside it names the candidate revision and source digest, so a
timing is always about a revision and a runtime. **Overhead is measured,
not assumed**: `overhead.perTestSeconds` is the collector's own per-test
work timed over 2000 repetitions in the same process (0.8µs per test in
the task 163 baseline, against a mean test of about 330ms),
and writing the file happens after the run's clock stops. If a future
Python lacks the private suite hooks, `fixtureTiming` reads `unavailable`
and fixture time shows up as unattributed rather than being guessed.
`verify/backend --no-timing` runs the plain command and writes no file.

    verify/timing-report <timings.json | result.json>        # rank one run
    verify/timing-report --baseline A… --candidate B…        # compare sets

Ranking lists the slowest modules, classes (tests + their class
fixtures), fixtures and single tests. Comparing gives each side's mean,
range and standard deviation of `elapsed`, and the classes that moved
most; it **refuses** (exit 2) when the runs did not execute the same set
of test ids or any run was not a full pass, because a faster run of fewer
or failing tests is not an improvement. Measured numbers and hypotheses
are kept apart in `develop/perf/163-backend-timing.md`, which records the
baseline, the changes made and the comparison.

**Dead time and sharding (task 178).** The verifier's environment used to
set `PYTHONDONTWRITEBYTECODE=1`, so every Python process a test started
compiled `manager/core` again; a run-owned `PYTHONPYCACHEPREFIX` removes
that (measured: `import board` 0.45s cold, 0.12s cached). The suite has no
remaining wait on a timeout it does not assert on (a clean-shell ranking
of all 4909 tests, kept in `develop/perf/178-backend-dead-time.md`).
Parallel shards are **not shipped**: the multi-minute stalls in bench's
runs were not reproduced by the directed environment or by a controlled
CPU load, so whether they are contention is unresolved, and sharding
would add load to a host whose stalls may be load. That document says what
would have to be measured before it is reconsidered. The runner stays
serial.

## Continuous integration (task 180)

`.github/workflows/tests.yml` runs two legs on every pull request and
every push to `main`. They are deliberately different, and neither is a
substitute for the other or for bench's own checks.

| leg | Python | what runs | what it proves |
| --- | --- | --- | --- |
| `tests (3.11)` | oldest supported | `python3 -m unittest discover -s tests -v`, nothing installed | the suite imports and passes with the standard library alone. Skips are allowed and read as OK, so it is **not** full coverage |
| `tests (3.13)` | newest supported | node 22, `site/requirements.txt` and the MCP gateway runtime (`board.py --mcp-install`) prepared, then `verify/preflight backend`, then `verify/backend --require-timing`, then `verify/ci-summary` | the whole suite ran at this commit (on a pull request, the PR's head commit) with nothing skipped, and how long it took on a clean machine |

The strict leg is held to the same contract as `bench-backend`: zero
tests discovered, a module that will not import, any skipped test or a
missing prerequisite is a setup error (exit 2), never a pass. Two things
are added for CI:

- `verify/backend --require-timing` makes the timing file part of the
  pass. It must have been written by this run, be readable, and name
  exactly as many distinct test ids as unittest says ran; otherwise the
  run is a setup error. Every timed run (required or not) records
  `testSet`: the count and a sha256 of the sorted test ids, so two runs
  can be shown to have covered the same tests.
- `verify/ci-summary <base>` reads the one record under the directory
  given to `--artifacts` and checks it against what the job expected:
  the revision is the candidate commit (`$CANDIDATE_SHA`, below) and the
  checkout clean, the suite's own
  interpreter (the timing file's runtime) is the matrix Python, the
  outcome `passed`, coverage `full`, no skips, timing collected and the
  test set counting what ran. It exits 0, 1 (the suite failed) or 2 (no
  record, two records, mismatched provenance, or anything less than a
  complete pass), and on every path appends a markdown summary to the
  job's step summary. `--write-context` adds `ci-context.json` holding an
  allowlist of the run's own identifiers (the candidate commit, a pull
  request's head and base commits, GitHub's own `GITHUB_SHA`, the ref,
  run id and attempt, workflow, job, runner image) and no other variable.

**Which commit a run is about.** On a pull request, GitHub's default
checkout and `$GITHUB_SHA` are a merge commit it makes for the run
(`refs/pull/<n>/merge`), which nothing else names. So the workflow sets
`CANDIDATE_SHA` to the PR's head commit (the pushed commit on a push),
checks that commit out, expects it in the record and names the artifact
after it. A PR artifact is therefore about the same commit as the card,
Bench's evidence and a dev-box run. The cost is that CI does not test the
PR merged into its base. `ci-context.json` keeps the head and base
commits and GitHub's merge commit side by side, so the artifact also says
which base the head was proposed against at the time.

**What is kept.** The attestation and the upload run with `if: always()`,
so a failing or skipping run keeps its outputs too. A hung suite is
stopped by `verify/backend --timeout 3600` (60 minutes), inside the job's
90-minute limit, so it ends as a setup error with its record and log
written and kept. A run the runner kills itself (the job limit reached
during preparation, a cancelled workflow, a lost runner) writes no
`result.json`, and `ci-summary` says so rather than reading anything
else as its record. Everything
under `$RUNNER_TEMP/bench-ci/` is uploaded as
`bench-backend-strict-py<version>-<candidate sha>-<run id>-<attempt>`, kept 30 days:
the preflight record, the backend's `result.json`, `unittest.log` and
`timings.json`, and `ci-context.json`. Each run writes into a fresh
directory on a fresh runner, and `ci-summary` refuses a base holding more
than one record, so no earlier run's output can be read as this one's.
The checkout is made with `persist-credentials: false`, the job's token
is read-only, the suite's environment is built by `benchverify.child_env`
(credential-shaped names removed, listed by name only), and nothing
under `secrets.` is referenced.

**Run the same thing locally.** The commands are the workflow's, with a
directory of your own outside the checkout:

    python3 manager/core/board.py --mcp-install
    python3 verify/preflight backend --artifacts /tmp/ci-like/preflight
    python3 verify/backend --require-timing --artifacts /tmp/ci-like/backend
    python3 verify/ci-summary /tmp/ci-like/backend \
        --expect-revision "$(git rev-parse HEAD)" --expect-python 3.13

Use a fresh `/tmp/ci-like/backend` per run: `ci-summary` reads exactly
one record.

**Comparing CI with the dev box.** Download the artifact and rank or
compare it with `verify/timing-report`, which refuses a comparison of
runs that executed different test ids or did not fully pass. A CI time
and a dev-box time are measurements of **different machines** — CPU
count, disk, interpreter build and whatever else was running all differ,
and the dev box usually shares its CPUs with agents and other checks. A
difference between them is not a speedup and not a controlled
comparison: compare CI runs with CI runs, and dev-box runs with dev-box
runs, at the same `testSet` digest. What CI gives is a quiet-machine
reference point, useful for telling contention on the dev box from time
the tests themselves take.

**What CI does not cover.** No browser (`verify/browser`), no docs build
(`verify/docs`), no focused scopes, and no gate: a green CI run is
external CI on the board, never a Bench check, and it satisfies no merge
rule. The bench checks stay the acceptance path.

## Waiting, executing and what else was running (task 179)

A slow or failed run on a shared machine is easy to blame on load and
hard to show. Two pieces keep the readings apart; neither changes how a
check runs, what it records as its verdict, or whether a pass is reused.

**`verify/contention-report`** reads a board's evidence directory and
prints, per run, four intervals that answer different questions:

| column | from | means |
| --- | --- | --- |
| `before` | request → first process (preparation, else the check) | making the checkout plus waiting for a slot |
| `slot` | the record's `queued` | the part of that spent behind `BOARD_VERIFY_PARALLEL`. Kept by the runner only over a second, so blank is *unknown*, never zero |
| `prep` | the preparation steps' durations | dependency and fixture time |
| `exec` | first process start → end | preparation plus the check process |

and `overlap`, the seconds its execution window intersected another
run's, with which checks. Overlap is computed from the records alone, so
records written long before this report take part. Scoped runs and a
diagnosis's runs are left out unless `--include-scoped` is given. The
closing comparison takes each check's full runs that reached a verdict
(passed, failed, preparation failed), splits them into *quiet* and
*overlapped*, and gives each side's count, median and range; with fewer
than three runs on a side it says the sample is too small to read, and a
ratio it does print is labelled an association, not a cause.

    python3 verify/contention-report <board>/manager/local/state/evidence
    python3 verify/contention-report <dir> --check bench-browser --json

**The load sidecar** (`manager/core/checkload.py`) adds what the records
cannot: while a board runs verifications, a beat every 5 seconds reads the
runner's registry of runs in flight and keeps, per verification,
`state/evidence/load/<evidence id>.json` — the phase it was in (`waiting`,
`preparing`, `running`), how many other checks were in each phase, the
slot limit, how many agent runs the board tracked, and the host's load
average, CPU count and available memory, as a first, last and end
reading plus the mean and maximum 1-minute load; and up to 16 other checks
seen beside it, each with the seconds observed together and executing
together (more are counted). An interval between two readings is
credited to the phases read at its start, so *executing together* is a
lower bound, short by at most one interval per phase change, never an
over-count. The report prints those beside the run. Sidecars are not
pruned: like the evidence records beside them, they accumulate, one small
file per verification, and may be deleted by hand at no cost to any
verdict.

What it does not claim, said plainly: readings are within one interval of
the real start and end, a check shorter than an interval may not be seen,
and a sidecar without an `end` (`complete: false`) is a run whose ending
the board did not observe (a restart). A record with no sidecar was
written before task 179, or was never observed: it reads as *not
observed*, never as quiet. The sidecar holds numbers, evidence ids and
check names only — no command, argument, path or environment value.

**Outside the identity, by construction.** No file in
`resultidentity.RUNNER_FILES` imports `checkload`, so adding it moved no
runner revision: every recorded pass keeps answering for its check, and
nothing reads `runner-changed` because of it. The sidecar is not evidence
(`evidence.all_evidence()` does not list it) and no gate, reuse decision
or freshness reading opens it. `tests/test_checkload.py` holds all of
this. What the measurements recommend, and what is pending an operator's
decision, is in `develop/perf/179-verification-contention.md`.

## What the child is given — and what that is not

Inherited `BOARD_*`, `AGENT_*`, `BENCH_*`, `GIT_*`, `GH_*`, `GITHUB_*`,
`PLAYWRIGHT_*`, `PYTHONPATH`-family, credential-shaped names and
`CHROME_DEVEL_SANDBOX` are removed. `HOME`, XDG, `TMPDIR`, the pip and
npm caches and Python's bytecode cache (`PYTHONPYCACHEPREFIX`) point into
the run's work directory, so no `__pycache__` is written into the checkout
and a child Python compiles each module once per run rather than once per
process (task 178); git reads a config
written there (`bench-verify` identity, `main` as the default branch).
The browser backend is a copy of the candidate's `manager/core` serving
its own throwaway application and work-state repositories on a loopback
port, with a `gh` stub that refuses.

That **directs** where a well-behaved suite writes. It is **not an OS
sandbox**: a test with a path can still read or write anything this user
can, and the network is whatever the machine has.

## The browser sandbox is never turned off

No `--no-sandbox`, no environment override, no fallback. A host that
cannot give Chromium its sandbox (for example Ubuntu with
`kernel.apparmor_restrict_unprivileged_userns=1` and no setuid
`chrome-sandbox` helper) gets `setup-error` with Chromium's own message.
The remedy is a host that provides a sandbox — an administrator's
decision, not this script's. Browsers are found, never installed:
`BENCH_VERIFY_BROWSER`, else `chromium`/`google-chrome`/… on `PATH`, else
Playwright's download cache (`PLAYWRIGHT_BROWSERS_PATH` or
`~/.cache/ms-playwright`).

## Preparing dependencies

- backend: `node` and `lsof` on the PATH bench runs checks with,
  markdown-it-py for the interpreter (`--python`), and the MCP gateway
  runtime, built in the candidate by `python3 manager/core/board.py
  --mcp-install` (the hash-pinned lock, from PyPI, into the gitignored
  `manager/local/state/mcp/runtime/`, so the checkout stays clean). The
  gateway tests find it there: `verify/backend` removes
  `BENCH_MCP_TEST_PYTHON` from the suite's environment. `verify/preflight
  backend` checks all four (`--tool` names other programs instead of
  `lsof`, `--mcp-runtime` another runtime); the examples declare it as
  `backend-deps`.
- docs: a virtualenv you own, outside the checkout (a venv inside it would
  make the checkout dirty, and dirty evidence satisfies no gate):

      python3 -m venv <dir> && <dir>/bin/pip install -r site/requirements.txt
      python3 verify/docs --python <dir>/bin/python

  Without it the docs check is `setup-error`, naming this remedy.
- browser: an existing Chromium, as above.

`verify/preflight docs|backend|browser` checks exactly those things and
nothing else — the interpreter imports `markdown_it`; a Chromium is found
and really starts, with its sandbox, on `about:blank` — exiting 0 or 2.
It installs nothing. It exists to be a profile's required `prepare` step.

Under bench the installed runner points `HOME` into a directory it made
for the verification, so Playwright's cache under your real `~` is **not**
found there and the preflight reports "no Chromium found". Set
`BENCH_VERIFY_BROWSER` in the board's environment (bench passes it
through to the check) or put a Chromium on the board's `PATH`.

## A browser in a container: `PW_WS`

Where the host cannot sandbox Chromium, it runs in the official
Playwright image instead — `mcr.microsoft.com/playwright:v1.62.0-noble`,
as `pwuser`, under Playwright's seccomp profile, behind `npx
playwright@1.62.0 run-server --unsafe` published on `127.0.0.1` only —
and `PW_WS=ws://127.0.0.1:<port>/` tells `verify/browser` and
`verify/preflight browser` to use it. **Without `PW_WS` nothing changes**:
the local CDP path above runs exactly as before (`browser.mode` reads
`local-cdp`; with it, `remote-playwright`).

- **The endpoint is validated, then passed as an argument.** `ws://`, a
  loopback host (`127.0.0.1`, `localhost`, `::1`), an explicit port, no
  credentials, query or fragment — anything else is `setup-error` before
  a connection is made, because the server behind it runs `--unsafe`.
  `PW_WS` itself is stripped from every child's environment; only the
  adapter receives it, on its command line.
- **Playwright protocol, not raw CDP.** Python's Playwright does not send
  launch options through `connect()` the way `@playwright/test` does, so
  the client is `verify/playwright/adapter.cjs` on `playwright-core`
  pinned exactly (`package.json` + `package-lock.json`, `1.62.0`). It
  connects with the same `x-playwright-launch-options` header
  `@playwright/test` uses for `connectOptions` + `launchOptions` —
  `{"chromiumSandbox": true}` — and `exposeNetwork: '<loopback>'`, so the
  browser reaches the disposable backend on this machine's loopback
  through the adapter and nothing else. A client version other than the
  pin is refused. The accessibility tree is read through a CDP session
  Playwright tunnels over that same connection.
- **What the client cannot see.** A run-server started without `--unsafe`
  silently drops `chromiumSandbox: true` and adds `--no-sandbox`. Nothing
  on this side can observe that, so the record says `requested`, not
  `enforced`: prove the sandbox while a page is open by checking each
  renderer's user namespace differs from the container's.
- **Installing the client** (no browser is downloaded; playwright-core
  ships none): `PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm ci --ignore-scripts`
  in `verify/playwright` (its `node_modules/` is gitignored, so the
  checkout stays clean), or into a directory of your own made from the
  same two files, named by `BENCH_VERIFY_PLAYWRIGHT_MODULES`. `node` must
  be on the PATH the check runs with.

The cases, their assertions and the required artifacts are the same on
both paths.

## Registering them with bench — inactive examples

`verify/examples/` holds two profile documents in the installed schema
(`manager/core/profiles.example.json`). Neither is active anywhere until a
person installs it; nor is a third, `focused-checks/profiles.focused.example.json`,
described under "Focused runs" above. Beside them, `verify/examples/report-contract/` is a
worked example of the verifier report contract (task 135): a small
report emitter around a disposable, Cicero-shaped wrapper that keeps its
own safety checks. It is a project's example, not one of bench's checks,
and its README is the how-to.

- `profiles.registration.json` — declares three named checks,
  `bench-backend`, `bench-docs` and `bench-browser`, each at execution
  root **`source`** (a detached checkout bench makes of the card's branch
  tip), and offers **the same three names to `work`, `act-pr` and
  `review`**. One name per check is what lets a review's run and a work
  run produce evidence the same gate requirement reads. Each check names a
  required `prepare` step (`backend-deps`, `docs-deps`, `browser-start`,
  all `verify/preflight`). `review` alone is also offered
  `bench-backend-proposed` and `bench-docs-proposed` at root `review`
  (the checkout pinned at the PR head): optional, and named differently so
  no gate requiring `bench-backend` can be met by them. **No `gates` block: registering a check
  makes nothing mandatory**, and every gate reads `ungated`. It keeps the
  legacy `python3 -m unittest` grant for `work` and `act-pr` as a named
  command grant, because a document replaces the legacy resolution for the
  intents it configures.
- `profiles.gates-optional.json` — the same, plus a `gates` block: the
  backend suite for `member`; backend and docs plus `review: "bench"` for
  `integration` and `acceptance`; overrides off. `bench` means a Bench
  review verdict of APPROVE bound to the exact head. **It does not
  establish that the reviewer is independent of the author**; bench
  enforces no reviewer identity separation under `bench`. The browser
  check is not required, so a host without a browser sandbox does not
  refuse every merge.

`source` rather than `worktree` or `review`, and the limit that comes
with it: a `source` checkout is clean by construction and bound to a
commit, so its evidence is what a gate reads — but it checks out the
card's branch **as this application checkout has it**. For a review whose
pull request head is ahead of the local branch (someone else pushed),
the evidence names the older local commit and a gate comparing it to the
head it is about to merge reads `other-commit`, not a pass. **No
same-head assurance is claimed for a review's `source` run.** A `review`
root runs at the pinned PR head instead, but is a different check name in
this schema (one root per name), so the `-proposed` variants are evidence
about the proposed head for the reviewer, not gate evidence. Commit, then
ask: `source` sees only what is committed. Activate no gate until these
checks have actually run, with their dependencies, in the operator's own
environment.

Since task 131 each run of a `source` check gets a checkout of its own
(`state/verify/src-run/`), so `bench-backend`, `bench-docs` and
`bench-browser` may run at once on one card and commit without one
removing another's source. A runner from before task 131 shared one
checkout per card and commit, and on such an operator these three must
still be asked for one at a time. What stays shared — the cache home,
ports and services the scripts use, `review` and `worktree` roots — is
listed in AGENTS.md, "One source checkout per run".

## Browser: what has and has not run

**Local path (Chromium over CDP on the host): never run positively.**
Chromium cannot start its sandbox on this host, and the check refuses
rather than disabling it. That blocker stands for the local path.

**Remote path (`PW_WS`), historical red: 4 of 5 at `4b1d3fb`.** Run
against the official 1.62.0 image under the rules above, with renderer
user namespaces seen differing from the container's while a page was
open. The board, layout, views and accessibility cases held. The
readiness case failed on a measurement of the product: the readiness
dialog extended outside the 800 px viewport (`y=145, height=10385`) — a
defect in the board's own CSS. That record is kept as it was: it is the
evidence the assertion catches the defect, and the run that produced it
kept its screenshot list and hashes and the backend log in its artifacts
(the `readiness-open` screenshot is taken before the measurement is
asserted).

**Remote path, since the fix: 5 of 5 on an uncommitted working tree.**
With the board's CSS change and the extended readiness case still
uncommitted, the same remote path ran all five cases and every one held.
The readiness case now measures the dialog at four viewport sizes —
1440×900, 1280×800, 1024×768 and 640×400. The last is a **CSS viewport
approximation** of 1280×800 at 200% zoom (the same CSS pixels), **not**
actual browser zoom: no zoom level was set, and device-pixel-ratio and
zoom-specific rendering were not exercised.

Those runs were against a dirty working tree, so their records carry a
digest of uncommitted changes rather than a commit a gate could bind to;
they show the fix holds, and they are **not acceptance evidence**. That
is a clean run of the committed change, which has not happened yet and
is not claimed here. **No gate requires the browser check**, and nothing
here activates one or stands for an audit of it.

Separately, a
small independent smoke (outside this directory) ran Playwright's Firefox
with its default sandbox settings against the candidate's disposable
backend, and checked that the five fixture cards render, the 1440 px
layout does not overflow, and the Phases view switches. It is **not** the
Chromium suite, not Settings evidence, not broad layout or accessibility
coverage, and not an approval. Firefox showed seccomp filters but shared
user/pid/net namespaces, so **no strong OS isolation is claimed**.
`verify/browser` has no Firefox driver.

## Deterministic browser cases: clicks, settling, a board of one's own (task 176)

Three harness behaviours make a browser result about the product rather
than about timing. Each is held by a deterministic fixture that fails
without it: `tests/test_verify_click.py` (the click guard, under Node),
`tests/node/requests_and_rendering.test.mjs` (the page's hold and settled
signal), and `verify/browser_cases/case_harness.py` and
`case_keyed_cards.py` (both in a real browser, on whichever transport
runs).

- **The click is guarded.** `click()` finds its point in one round trip
  and dispatches trusted mouse input in another, and a repaint can land
  in between. The hit-test now also arms a capture guard on the window
  for the press that follows. A press on the target — or on what the
  selector names by then — passes untouched, and whatever the page does
  between that press and the release is the page's: a click the page
  loses there (it replaced the control on pointerdown, say) is a product
  defect, recorded as `lost-click` and never aimed again. A press that
  lands on anything else is a harness targeting defect: the guard
  swallows every event of that gesture before any page handler sees it,
  so nothing else is activated, and the click is aimed again from a fresh
  hit-test — at most `CLICK_AIMS` (3) times, each miss named
  (`target-moved`). `press()`/`release()`, which cases use to race a
  repaint against a click on purpose, are never guarded. The input is
  still real, trusted pointer input on both transports; nothing is
  replaced by a DOM `click()`.
- **`settled()` instead of fixed sleeps.** The page exposes
  `whenSettled`/`pageSettled` on its console seam: no board reading in
  flight or queued, no paint scheduled. `PageOps.settled(timeout)` waits
  on that and then on the window's size and every scroll position being
  still across two frames; when it runs out it raises naming what was
  still going. The mobile board and orchestrator cases use it (or a named
  condition) where they used to sleep 0.4–2.5 s. Condition polls that
  remain (`time.sleep` inside a loop over a condition) are polls, not
  waits.
- **A benchmark holds the board's readings.** `holdReadings(why)` on the
  console seam: while held, an ask for the board (a stream frame, the 30 s
  safety net, the window's focus) is noted and answered at once, and a
  reading already out is set aside when it lands; the stream stays
  connected and every other frame is handled as ever.
  `releaseReadings()` reads the board once if anything was asked. Only
  `case_keyed_cards.py` holds, for the tests that paint synthetic boards,
  and it releases in a `finally` and proves the live board is back (no
  hold left, no synthetic card in the state or the page). No product code
  holds and no other case runs held. The benchmark's numbers are still
  observations, not a gate; its functional assertions (every card drawn,
  kept and moved) stay in the normal run.

**The harness trail.** Each of these leaves a note — a click aimed again,
a lost click, a wait whose condition never came true, a page that did not
settle — and a case that fails or errors has its notes printed under its
traceback in `cases.log`, kept on its outcome (`harness`) and named in the
v1 report's finding. Nothing is retried because a case failed: a re-aim
happens only for a press the guard proved missed and swallowed.

**What is not claimed.** The historic sign-off and keyed-cards failures
were diagnosed from code and stack traces, not replayed: the fixtures
above reproduce each *mechanism* deterministically, which is not proof
that it caused every historic failure. The `Cannot set properties of
undefined` frame needs a live board whose first column is empty; that
detail was not reproduced. The work-base toggle failure (`d8eac78fe63b`)
was not examined. Contention between concurrent browser and backend runs
is still unmeasured.

## Activating, and rolling back

Only after this directory has been reviewed and landed on the branch the
checks will run from, and after each check has been seen passing (and
failing) on the machine that will run it:

1. Record the current state exactly: whether `manager/local/profiles.json`
   exists (and copy it aside if so), and the current `BOARD_AGENT_PROFILES`
   and `BOARD_AGENT_COMMANDS` lines in `manager/local/.env`.
2. Copy the chosen example to `manager/local/profiles.json` (or point
   `BOARD_AGENT_PROFILES` at it), adjusting the `run` of both `bench-docs`
   and `docs-deps` if the docs check needs `--python <venv>/bin/python`.
3. `python3 manager/core/board.py --doctor` — every intent must resolve
   with no blocker, and the gate block with no refusal.
4. Restart the board.

Rollback is the exact reverse: restore the saved `profiles.json` (or
delete it if there was none), restore the two `.env` lines byte for byte,
re-run `--doctor`, restart. Runs already in flight keep the manifest they
launched with either way.

## The Settings page

It exists now (card 74), and its cases are **permanent members of the
product suites** rather than a runner of their own:

- `tests/test_settings_sources.py` — the reading, across five fixtures
  (default/legacy, partial, full, invalid, unsupported), asserted as
  equalities against `profiles.resolve`, `gatepolicy.gate_policy_public`
  and `profiles.document_checks` rather than against literals. Two cases
  record what `subprocess.run`/`Popen` launch during a page read and
  during Check configuration, and allow nothing but `git` and `gh`.
- `tests/test_settings_editing.py` — draft, validate, preview, apply;
  conflict, write failure, unknown-key preservation, reference removal,
  a locked setting, and a frozen manifest left untouched by a later save.
- `tests/test_settings_security.py` — a real board on a loopback port,
  refusing a forged write four ways; shell-shaped check declarations;
  secret masking; and that an apply moves no card, cuts no branch and
  makes no commit in either repository.
- `tests/test_settings_ui.py` — the view's source invariants, plus five
  that stand behind the browser case (it compiles, it measures 390 px and
  the zoomed viewport, it visits every section, no two screenshots share
  a path).
- `verify/browser_cases/case_settings.py` — the measurable half, in a
  browser, against the disposable backend's real state.

`verify/future/settings-acceptance.md` is the reference those were
written from; it records which of its cases landed where, and which did
not.

Card 76 extended the same suites rather than adding a runner. In
`case_settings.py`, `InContextEditing` covers editing a check in Checks
(apply, then read back after a reload), a refused edit drawn in the editor
and discarded with the revision unchanged, and a merge rule previewed at
390px, closed with focus returned, announced as an unsaved draft
elsewhere and discarded. In `case_board.py`, `CardFace` covers one ID and no
routine status or face chips on the fixture cards (one of which has a
long title that repeats its own number), the ⋯ tools by keyboard with
focus returned, the detail view carrying every tool, and no overflow at
390px or the 200%-zoom CSS viewport. `tests/test_card_face.py` holds the
card's source-level invariants. **None of these browser cases has been
run yet**, for the reasons below. Phase-branch cards, failed or stale
evidence and invalid settings in the browser need fixtures this backend
does not make yet. They are covered at source level and by the backend
suites, not in a browser.

Card 80 restyled Settings (sidebar, panels, button registers) and
extended the same file again rather than adding a runner. Sections are
chosen through `go_section`, which opens the narrow **Section: …** button
first below 760px, as a person would, and the layout case measures the
way to the sections instead of a sidebar that is folded away there.
`SurfaceThemesAndHitAreas` takes the Overview, Checks and Diagnostics
reference views in both themes at 1440×900 and 390×780, plus a contextual
editor in both themes. It measures text contrast through a canvas, so
`color-mix()` values read as the pixels they paint, and requires 4.5:1.
It checks that the current section is marked by `aria-current`, weight
and bar, and that a repaint keeps focus in the sidebar. It checks that
the Sections button opens and closes with focus returned, that every
visible control is at least 44×44 px at 390 px in every section, and that
no `--s-*` token reaches another view. The 640×400 viewport is still a
CSS-viewport approximation of 200% zoom, not actual browser zoom.

**The Settings browser case has not been run on this host.** The local
CDP path cannot start Chromium's sandbox here (below), and the remote
`PW_WS` path needs a container and a `node` client this environment did
not make available to the run that wrote these cases. It is **blocked**,
not passing: no screenshot, no metric and no accessibility tree from it
exists yet.

## Comparing gate readings: `verify/gate-compare`

Not a check — a read-only comparison, for the moment before a candidate
resolver is promoted onto a board that already has cards and evidence
(design #94 §15.2). Run it with `python3 verify/gate-compare`:

```bash
python3 verify/gate-compare snapshot --tool <install> --work <work root> \
    --app <application> [--worktrees <dir>] --out <empty dir>
python3 verify/gate-compare run --snapshot <dir> \
    --before-core <install>/manager/core --out <report dir>
```

- `snapshot` only reads the live roots: `git clone` of the application
  (every branch, no remote kept), the cards and reference documents, the
  policy document, and the evidence, gate, review, plan and completion
  records. It never copies `.env` (settings that shape a check — a
  default time limit — are carried as values; roots, ports, remotes and
  anything credential-shaped are not), preview secrets, any log, or the
  HMAC key that binds declared environment values unless
  `--include-env-key` is given. The worktrees evidence names are rebuilt
  as worktrees of the copy with the live files laid over them.
- `run` evaluates every card with the `--before-core` resolver and the
  candidate (`--after-core`, this checkout's by default), each on its own
  private copy, with GitHub unreachable and nothing to push to. The
  snapshot is hashed before and after each read and must not move (exit
  3 if it did). The environment *names* a check was given are part of its
  result identity and are a fact about the operator's board process, so
  the reader reproduces the names on the newest evidence record; values
  of undeclared variables are not bound and are not reproduced.
- The report (`report.json`, `report.md`) explains every changed reading.
  A reading that became less restrictive must be one the design names —
  E1 (an unrelated policy change is now provenance), E4 (an older
  commit's outcome is now history) or E7 (an equivalence bench proved) —
  or it is **unaccounted** and the program exits 1. Stricter readings are
  reported, not refused.
- `--expect runner-changed` (on `run` and `compare`) names a transition
  whose whole effect is known: every changed requirement must read
  `stale / runner-changed`, and any other change — a relaxation, a
  requirement appearing or going, any other stale reason — is
  **unexpected** and the program exits 1.

### The runner-identity transition (task 121)

The runner dimension of every result identity is a digest over the
files in `resultidentity.RUNNER_FILES` (before task 121 it was the hash
of `verify.py` alone). Promoting the core that changed that definition
changes the value **once**: every recorded pass then reads `stale /
runner-changed`, legacy records included, and each required check on an
open card needs one fresh run. Nothing reruns by itself and no record is
rewritten — the old evidence stays readable, visibly stale, and **Run
required checks** (or `bench-verify` from a run) is the recovery. A
rollback to the previous core costs the same invalidation again, in the
other direction: passes recorded under the new runner read
`runner-changed` to the old one.

Before promoting, preview it on a copy of the board:

```bash
python3 verify/gate-compare snapshot --tool <install> --work <work root> \
    --app <application> --out <empty dir>
python3 verify/gate-compare run --snapshot <dir> \
    --before-core <install>/manager/core --expect runner-changed \
    --out <report dir>
```

Exit 0 means every changed reading is the runner transition and nothing
else; the report lists the cards that will need a fresh run. Prefer a
quiet review column, and promote with no agent running.

Its regression tests (`tests/test_gate_compare.py`) run on fixture boards
only. A comparison over an operator's real inventory is a separate act by
whoever holds that data; a fixture run says nothing about that board.

## The page's script policy (card 124)

`verify/browser_cases/case_script_policy.py` is the browser half of the
module conversion and the Content Security Policy. It tours every view,
Settings section and the card detail and requires zero uncaught errors
and zero CSP violations; reads the live document (one module script, no
inline script, no handler attribute); injects an inline script and
requires that it does not run and is reported; drives the `stale-page`
refusal and the reload banner; and takes matched-view screenshots of the
board, phases, sessions, focus and card detail at 1280x800 and 390x844 in
both themes from the pre-change build (the launch base, run as a second
board over the same application, work state and machine-local state) and
the candidate, failing when more than 0.5% of a view's pixels differ.
The Playwright adapter reports CSP violations apart from uncaught errors
(`Browser.csp`); the local-Chromium path collects them from the `Log`
domain and, like the rest of that path, has not run on this host.

## Requests, announcements and the connection chip (card 125)

`verify/browser_cases/case_requests.py` is the browser half of WP16's
request and accessibility work; the policies themselves are driven as real
modules under Node (`tests/node/requests_and_rendering.test.mjs`). In the
running page it requires that thirty state reads asked at once are never
more than one request out at a time and at most two in total; that a
state read the test refuses keeps the last board drawn, puts *board not
read* on the connection chip and announces the failure in the alert
region, and that the next good read clears it; that the connection chip
is a keyboard stop with a visible focus ring whose Enter opens Sessions;
and that an error is announced in the persistent alert region, which a
redraw does not remove.

## Not covered here

These checks do not cover live lifecycle behaviour (real agents, PRs,
merges), GitHub, or any real network service, and a pass here means these
programs passed, not that bench is free of defects.
