# Bench

A live kanban for coding-agent work: task files in stage directories are
the only source of truth; a stdlib-only board narrates everything that
happens to them — agents working in git worktrees, PRs opening on review,
CI and Copilot state on the cards, drives of the app from a task's own
branch, and an archive that is never a delete. Work that is a run of
related cards rather than one is a **phase**: a card that lists its
cards, an integration branch of its own, and members branched from it,
run one at a time and merged back on green — ending in a single PR into
`main` for a human. Turn on team mode
(`BOARD_SYNC=1`) and the truth is `origin/main`: moves commit and push
themselves, every board pulls on a beat, and the person who claimed a
card first keeps it.

Nothing merges on an agent's word. Your team provides the checks; bench
runs them against the exact commit, records the result, and each card
says in one word what is happening, the one thing to do next, and which
merge requirements are met — counting only what you made required. The
usual setup is one required check and one review; anything more is a
deliberate choice of distinct assurance ("From evidence to merge" in the
docs).

When clicking every step yourself gets old, hand it to an
**orchestrator**. You stay the product owner: you move a card into To
Do, answer the questions it raises on the card, and set the limits and
merge rules. It acts as the project manager for the cards *you* moved —
launching the agents, asking bench for the checks, getting a review from
a different model, sending failures back for repair, and merging only
where and how you allowed. It is off until you apply an operating
agreement, it never takes a card someone else moved, and everything it
does is written on the card ("Delegate work to an orchestrator" in the
docs). Its limits are a few global numbers — say eight implementation
runs at once for the whole board, and at most two for any one phase —
shared first come, first served: a phase uses a slot only while a run
of its own holds one, so an idle or finished phase never keeps
standalone work waiting ("Shared capacity, first come first served").

Talking to an agent happens beside the work, not on a separate form.
**Ask orchestrator** (on the Board's bar, the Orchestrator, or a card's
Overview) and the Brain's **New entry** and **Ask Brain Agent** open one
right-hand conversation panel, already about the board, phase, card or
entry you asked from — its **About** chip says which, and **Change** picks
another without losing this one. The page stays in view, the conversation
keeps its target and your unsent text while you move around, and a
reload gives it back. Opening, reading and closing it launch nothing;
only an explicit, armed Ask, Generate or Continue does ("The shared agent
conversation" in `AGENTS.md`). The same panel holds a card's refinement
(comment, then Update card with agent, then Apply or Discard), a Brain
seed or evaluation draft's progress beside the workspace its review and
Apply stay in, and any implementation, repair or review run opened to
inspect — what it reported, what bench observed, its report and exact
records — without a composer, because a coding run takes no follow-up
("Every agent purpose, and what it supports").

A Brain Agent update is reviewed at the passages it changes: before
**Apply** the panel shows the proposal against the exact revision it was
drafted from — each changed section, every addition and removal — and
after it **View changes** opens the entry on its first changed passage,
marked in words and outline rather than colour alone, with **Previous**
and **Next change** and the write's saved, committed and shared states
said apart. If someone edits the entry afterwards, the page says so and
shows the historical diff rather than highlighting text the agent did
not write ("Reviewing and navigating exact Brain changes" in
`AGENTS.md`).

Select a passage in a Brain entry and **Comment** on it, or **Ask agent**
about it — or use **Choose a passage…** with the keyboard or on a phone.
A comment is an attributed thread kept with the entry in the work state
(`brain/comments/`), and posting one starts nothing. Ask agent starts one
Brain Agent update request about that exact passage; its proposal is
reviewed and applied as above, and the thread reads resolved only when
the applied edit changed its passage. A passage the entry no longer holds
in one recognisable place reads outdated or detached and is re-anchored
by a person, never moved by guesswork ("Comments on selected text" in
`AGENTS.md`).

Closing the panel does not lose what an agent does next. The header's
**Activity** control, on every view, counts unread agent results and
questions and opens a list of them — runs, Orchestrator answers, Brain
drafts, card refinements and owner questions, each with its state in
words (a proposal is never *applied*, a run a restart cut short reads
*interrupted*) — and **Open** takes you to the exact conversation,
proposal or run. Unread survives navigation, reload and restart; nothing
is marked read by looking. Browser notifications are off until you turn
them on with a click ("Agent activity and the inbox" in `AGENTS.md`).

Agents can be given **MCP services** — a code host, an issue tracker, a
docs server — under bench's rules rather than your own CLI's: Settings →
MCP services discovers how a service signs in (OAuth with automatic
registration or a client you registered at the provider, an API key, or
a program on this machine), keeps every credential in a gateway on
loopback that the agent never sees past, and gives each role only the
tools you approved — read-only roles only tools you marked Reads. Every
call is recorded, a changed tool definition is withheld until reviewed,
and a card can require a service (`- tool, required: mcp github/get_issue`)
so its work does not start without it. Nothing is given until you add,
review and enable a service, and a headless run never inherits your own
MCP servers ("MCP services: registry, gateway and the prompt manifest" in
`AGENTS.md`).

**Docs: [bench.12vectors.com](https://bench.12vectors.com)** — guides,
concepts, and a settings reference, every page of it generated from this
repository's own markdown, so what the docs say and what bench does
cannot drift apart.

![The bench board: cards in backlog, to-do, in-progress, review and done, three agents working, each card showing the branch it is on and the command its agent is running.](https://raw.githubusercontent.com/12vectors/bench/main/site/static/board.png)

*bench's own board, running on this repository. Three agents at work,
each on its own branch — and every one of them stops at review.*

## Install into a repo

```bash
mkdir .task-manager && curl -L \
  https://github.com/12vectors/bench/releases/latest/download/bench.tar.gz \
  | tar -xz -C .task-manager
./.task-manager/start.sh        # wires the project (idempotent) and serves
```

No token, no clone: releases are curated artifacts that never contained
bench's own cards or settings, so the board starts empty by construction.
They carry no work state at all: `start.sh` runs `install.py`, which
creates `tasks/` (five stages and `archive/`), `plans/` and `reference/`
inside `.task-manager/` and seeds `tasks/task-template.md` from the
tool-owned `manager/core/seed/`. That template is yours from then on.

The first run asks the two questions it cannot answer for you — solo or
team, and which agent adapter — and writes `manager/local/.env` from the
documented example, so every other setting is discoverable in your own
copy. What runs your tests is read off the project rather than asked
(`package.json` → `npm test`, and so on); nothing recognisable leaves
`BOARD_AGENT_COMMANDS` empty, and that is the key to set before an agent
can run them. Bare Enter takes the default
throughout; with no terminal (CI, a script) it asks nothing and
`install.py --setup` asks later.

Commit `.task-manager/` into the host repo — core is vendored on purpose,
so clones work offline and updates show up in the host's own diffs.

The workflow brief ships as `.task-manager/AGENTS.md` — the cross-vendor
name coding agents read natively — with `CLAUDE.md` beside it as a one-line
compatibility pointer. Both live inside `.task-manager/`, so a host repo's
own root `AGENTS.md` is never touched.

Your project's own notes go in `manager/local/AGENTS.md` (with
`CLAUDE.md` as its pointer). Nothing ships there: `install.py` copies a
neutral starter from `manager/core/seed/local/` for each of the two that
is missing, and never touches one that exists. The starter names no test
framework. Your definition of done is your project's to write, in your
application's `AGENTS.md` or in this file.

**From a source checkout instead of a release.** Clone, then install:

```bash
git clone --depth 1 https://github.com/12vectors/bench.git .task-manager
rm -rf .task-manager/.git        # vendored: the host repo tracks it
./.task-manager/start.sh
```

A clone carries nothing in `manager/local/` but the empty placeholders,
so it follows the same rules as a release. Do not copy a checkout
recursively over an existing install: update with `update.sh`, or with
git as "Working on bench itself" describes.

## Install outside the repo

Bench does not have to live in the repository it manages. Name an
application and a work state of its own and nothing of bench — not the
tool, not a task file, not one bookkeeping commit — ever appears in that
application's history. Four locations, each named separately:

```text
workspace/                       # a grouping directory, not a repo
├── app/        BOARD_APP_ROOT   # the application + its own origin
├── bench/                       # this install: tool and configuration
├── work/       BOARD_WORK_ROOT  # tasks/, plans/, reference/ — its own repo
└── worktrees/  BOARD_WORKTREES  # the application's task branches
```

```bash
mkdir -p /ws/bench && curl -L \
  https://github.com/12vectors/bench/releases/latest/download/bench.tar.gz \
  | tar -xz -C /ws/bench
python3 /ws/bench/install.py --app /ws/app --work /ws/work
/ws/bench/start.sh
```

`--app` and `--work` must be absolute: bench resolves nothing against a
working directory it cannot see. The install writes both into
`manager/local/.env`, builds the work state's skeleton — at the work
root only, so `/ws/bench` is left with no `tasks/`, `plans/` or
`reference/` that could pass for a second board — and wires the
agent adapter — and refuses the whole layout, with the reason, rather
than falling back to a repository nobody named. `--worktrees` moves the
task branches' checkouts; `--app-hooks` additionally writes the
application's *local* settings file, and refuses if git tracks it.
`--dry-run` reports and writes nothing. Later runs need no flags: the
layout is read back from `manager/local/.env`, and nothing that exists
is overwritten. A work root that already holds a board keeps it, your
edited task template included; an older install's untouched skeleton
beside the tool is tidied away, and anything there that is not untouched
is kept and named rather than moved or deleted. Changing the work root
later initializes the new one and leaves the old one exactly as it was.

Two git identities, and they never cross. Branches, worktrees, pushes and
code PRs are the application's; creating, moving and archiving a ticket
is the work state's. The tickets are local-only until you `git init`
their root, versioned by the board once `BOARD_COMMIT_MOVES` is on, and
shared with `BOARD_SYNC` through the work state's own
`BOARD_STATE_GIT_REMOTE` and `BOARD_STATE_BASE`. A card moving columns
cannot commit on the application's base, a code PR cannot target the
work-state remote, and merging into the application's base is still your
click. Runtime state — agent logs, session timelines, the generated
hooks, the recorded execution plans and their machine-local paths —
stays with the tool and is committed nowhere.

The whole of it is the "Running outside the application" section of
[AGENTS.md](AGENTS.md), which is where these docs cut their two pages on
it from: **External workspaces** — the four roots, the two git
identities, how far the tickets are versioned, where a card's branch is
planned, and what a layout that does not hold together is refused with —
and **Operating an external install**, for hook wiring without a tracked
file, what the record says about where things are, start/stop/update, and
running a candidate bench from a stable operator install.

## Set up with your coding agent

`bootstrap.py` is the guided way into the external layout above, written
to be run by a person or handed to their coding agent. It looks first,
shows you every change it would make, and makes them only when you say
so — then it gives you the board's address and stops. It is not a second
installer: the installing is `install.py`, which it runs for you with
the flags above.

### The bounded instructions

Paste this into your coding agent, with the two paths filled in. It is
bounded on purpose: the agent reads, asks and previews on its own, and
every change waits for you.

```text
Set up Bench for my project with Bench's bootstrap.py. The application
is /ws/app and Bench is unpacked at /ws/bench. Stop at every decision
that is mine.

1. Run: python3 /ws/bench/bootstrap.py inspect --app /ws/app
   It writes nothing and runs nothing from the project. Summarise what
   it found, including anything it says it refused.
2. Run plan with the same --app. For each choice it lists under
   "Still to choose", ask me — do not choose for me.
3. Run plan again with my answers and show me every operation it
   previews, exactly as printed.
4. Only after I approve, run the same command with apply instead of
   plan, and with --yes added.
5. Never add --create-remote, --add-remote, --push or --sync unless I
   asked for that one by name. Never ask me for a token or a password:
   if a provider needs signing in, tell me to run its login myself, in
   my own terminal.
6. Report the board URL, the handoff file path and the "Left for the
   guide" items it printed, then stop. Do not start the board unless I
   ask.
```

### The commands, and what each one does

```bash
mkdir -p /ws/bench && curl -L \
  https://github.com/12vectors/bench/releases/latest/download/bench.tar.gz \
  | tar -xz -C /ws/bench
python3 /ws/bench/bootstrap.py inspect --app /ws/app
python3 /ws/bench/bootstrap.py plan --app /ws/app --work-repo new --agent claude --behaviour solo
python3 /ws/bench/bootstrap.py apply --app /ws/app --work-repo new --agent claude --behaviour solo --yes
/ws/bench/start.sh
```

- **`inspect`** reads and reports: the application's real root (the top
  of the git checkout you named), its branch, remotes and uncommitted
  paths; any bench already installed there or beside it; whether the
  work root is a repository of its own; which of `git`, `gh` and the
  agent CLIs are on your PATH; and what the project *declares* —
  instructions, CI workflows, `package.json` scripts, `Makefile`
  targets. It writes nothing. It runs no project script, and it asks git
  with the repository's filesystem monitor and hooks turned off, so not
  even the repository's own configuration runs. A script called `test`
  is reported as declared — never as safe, and never as approved.
- **`plan`** resolves your choices, refuses a layout that does not hold
  together, and previews every filesystem, git, settings and network
  operation `apply` would make. It writes nothing either.
- **`apply`** makes exactly those operations, in order, once approved
  with `--yes` (or by answering on a terminal). Without a terminal and
  without `--yes` it asks nothing, prints the preview and exits 2.
  `--start` starts the board when it is done; otherwise it never does.

Every subcommand takes `--json`, which prints the handoff document
below instead of prose, and `--help`, which lists the options. There
are no others.

### The choices it asks for, and nothing else

| Choice | Option | Asked when |
| --- | --- | --- |
| the application | `--app PATH` | always — an absolute path to its git checkout |
| the tickets' repository | `--work-repo new`, `existing` or `none` | the work root is not already a repository. `new` runs `git init` there with your consent; `none` keeps a plain folder |
| the agent | `--agent claude` (or another installed adapter) | more than one adapter is installed and none is set |
| solo or team | `--behaviour solo` or `team` | nothing is set yet. Team makes moves claim the card and commit themselves |

The rest have defaults and are only ever your explicit choice: the work
root (`--work`, default `work` beside this install) and the worktrees
(`--worktrees`, default `worktrees` beside it); `--access remote`, which
prints how to reach the board through an SSH tunnel and does not change
where it listens; `--create-remote OWNER/NAME`, which creates a
**private** GitHub repository for the tickets through `gh`;
`--add-remote URL`; `--push`, the first push of the tickets; and
`--sync`, which shares the board through that remote (`BOARD_SYNC`).
Each is a separate decision, and none of them touches the application.
`--mode vendored` keeps the older layout — bench inside the
application's own `.task-manager/` — for an install unpacked there.

### What it will not do

- Move, edit, commit or push anything in the application. The
  application is never pushed or merged by setup.
- Reinitialize a repository, or add or replace a remote on one that has
  one. An existing work repository is used exactly as it is, and an
  existing board in it keeps its cards and its template.
- Accept a URL carrying a credential, ask for a token, or print one: a
  provider's sign-in (`gh auth login`, your agent CLI's own login) runs
  in your terminal, outside bench.
- Create a public repository, start a network listener, or bind the
  board anywhere but `127.0.0.1`.
- Choose which commands an agent may run. A fresh board starts with
  `BOARD_AGENT_COMMANDS` empty and says so on the board.
- Call a model. Seeing that the agent CLI is on PATH is all `inspect`
  does; `board.py --doctor --real-agent --approve-real-agent` is the
  separate, explicit check that spends tokens.

It refuses — writing nothing — an application that is not a git
repository, two roles that are the same directory or nest inside one
another, a work root inside a repository it does not own, a bench that
sits inside the application in the external mode, and an install
already set up for a different application.

### When something is missing or goes wrong

A missing optional capability is a line under **Left for the guide**,
not a failure: no `gh`, no agent CLI, no remote, a remote GitHub refused
to create, a first push that did not land. The local board works in
every one of those cases. A required step that fails — the install
itself — stops the run with exit 1 and its output. A run that is
interrupted, or fails part way, is resumed by running the same command
again: every step looks at what is already there first, so nothing is
done twice and nothing is undone.

Exit status: `0` done, `1` refused or a required step failed, `2` a
choice or the approval is missing, `130` interrupted.

### The handoff, and where to go next

Every run ends with a handoff — printed, and with `apply` also written
to `manager/local/state/bootstrap/handoff.json`, which is machine-local
and never committed. It is versioned (`"kind": "bench-bootstrap-handoff"`,
`"v": 1`) and holds the roles, your choices, each operation's outcome,
the items left for the guide, and the board's real address
(`http://127.0.0.1:26071/` unless `BOARD_PORT` says otherwise). No
credential, token or environment value is ever in it.

Then start the board with `start.sh` and open that address. The **⚕
configuration** chip in its header is where setup continues: what is
configured, what is not, and what to do next, with **Settings** holding
the rest — the commands agents may run, the checks your team provides,
and the merge rules.

For an existing project, **Settings → Setup guide** (and an empty
**Brain**) also offer **Seed Brain**: it shows the application and work
repositories bench resolved, lets you choose which of their files a
project handbook may be drafted from, and inspects exactly those —
sizes, hashes and gaps, nothing run and nothing written. From that
inspection, **Generate draft** — after a preview of the harness, model,
exact reads, budget and what stays uncertain — asks the Brain Agent for a
private draft of each handbook section, every claim citing the approved
sources and anything they do not cover said as a gap. The draft stays on
your board until you **Review sections** — each one's before and after,
citations and evidence strength, and the handbook's — edit and choose
what to publish, and **Apply** it: one all-or-none batch of Brain entries
and handbook links, committed and synced like any board edit, with
saved, committed and shared said apart. See "Seeding the Brain:
inspecting approved sources", "Generating a private seed draft" and
"Reviewing and applying a seed draft" in `AGENTS.md`.

Once the handbook links Current entries, every run bench launches is
given them automatically — pinned read-only, best effort, as guidance
rather than a gate: an empty or broken handbook never stops a launch,
and the launch check (⚿) and Focus say what a run was given. See "The
project handbook, supplied to every run" in `AGENTS.md`.

As work lands, **Evaluate classifications** on the Brain asks the Brain
Agent whether entries you select are still classified right. After a
preview of the model, the sources and their revisions, it proposes a
classification per entry with the evidence it read: an implemented
investigation becomes Historical only with evidence in the code (a card
in Done is a reason to look again, not proof), and its Current
explanation is linked or said to be pending. You correct and choose, and
**Apply** writes only those classifications, as one batch; an entry with
a manual override is never changed by it. See "Evaluating
classifications with evidence" in `AGENTS.md`.

The same evaluation keeps the explanation current rather than adding a
page per card: beside an implemented investigation's Historical, it may
propose one section for the **existing** explanation — each claim marked
implemented (cited in the code), agreed, unresolved or not known, what
the evidence does not support listed, and deployment never claimed. The
review shows the section before and after; you can edit it. A section a
person wrote is replaced only if you choose to, and a change to a
working agreement only with your stated authorization; neither ever
writes **Policy:**. Both halves land in one batch, and when you leave one
out the other says it is pending. See "Maintaining the existing
explanation from evidence" in `AGENTS.md`.

To keep that up without asking each time, **Automatic classification**
on the Brain re-evaluates an entry when a card it cites changes. It is
off until you turn it on, and it has two separate authorities: *evaluate*
queues bounded, read-only evaluations whose proposals wait for your
review, and *apply* (granted separately) applies only the proposals bench
selects by default, saying so in each entry's history — and a third,
*explanation updates*, lets it apply a factual update of a section bench
maintains along with its classification. Code that changed
outside a card is shown as changed, never as fresh, until you press
**Refresh sources**; a daily launch budget, bounded retries and one
evaluation at a time keep it from calling the model on unchanged inputs.
See "Reconciling classifications from work events" in `AGENTS.md`.

**Maintenance health**, below it, reads the whole Brain at once: which
explanations the work has affected (a card, code outside any card, a
moved binding), which Historical entries have no Current explanation,
which supersession or related links are broken, which outcomes are still
open, what the handbook does not cover — and, as plainly, what it did not
inspect. Entries written before reconciliation was turned on read *never
reconciled*, so an unassessed Brain never reads as complete; there is no
"healthy". **Repair** queues exactly the affected entries its preview
names, on the authority and budget it shows, through the same queue;
reading launches nothing, and a Repair's click creates no page and
widens no source. See "Maintenance health: whole-Brain reconciliation"
in `AGENTS.md`.

## Update

```bash
./.task-manager/update.sh              # latest release
BENCH_REF=v2 ./.task-manager/update.sh # an exact release tag
```

The artifact is stamped with the repo it was built from, so updating
needs no configuration; `BENCH_SOURCE=<owner/repo>` in
`manager/local/.env` overrides the stamp. Updates replace
`manager/core/` and the top-level scripts wholesale and touch nothing
else — tasks, plans, reference, your task template, and everything under
`manager/local/` (your driver, commands, prompt overrides, settings,
state, and your `AGENTS.md`, `CLAUDE.md` and `checks`) survive every
update byte for byte, wherever the work root is. Only the tool-owned
seed in `manager/core/seed/` changes. Then
`python3 .task-manager/install.py` and restart the board.
If the source repo has no published release yet, `update.sh` says so and
changes nothing.

## Working on bench itself

```bash
git clone git@github.com:12vectors/bench.git && cd bench && ./start.sh
```

A clone carries bench's own cards — that is dev mode, not an install.
(Installing from a clone anyway works: `install.py` clears the shipped
cards on its first boot in a host repo.) It carries no `manager/local/`
content: bench's own definition of done and Focus checks live in
`develop/operator-local/`, which no install reads. `develop/README.md`
says how to give an operator that develops bench that policy, and how to
update a clone made before the split with `protect-local.py`, which keeps
your own local notes through the pull. In the clone
the task template lives at `manager/core/seed/task-template.md`, the seed
every install copies from. Releases are
built by `./release.sh` from the manifest at
`manager/core/release-manifest`: tag = `v<VERSION>`, one stable asset
name (`bench.tar.gz`), contents at the tarball root — the two things the
install one-liner above depends on.

Bench's own checks live in `verify/` (see `verify/README.md`):
`verify/backend` runs the whole suite and refuses a skip, `verify/docs`
builds this site, and `verify/browser` drives the board in a sandboxed
Chromium. `python3 verify/gate-compare` reads an existing board's gates
with two resolvers — the installed one and a candidate — on private
copies, and explains every reading that would change before you promote
anything; it writes nothing it reads from.

## The three-layer law

Core knows about tasks, worktrees, PRs and events. It knows nothing about
any particular app (drivers do: `manager/local/driver/start`), agent
vendor (adapters do: `manager/core/adapters/`), or project
(`manager/local/` does).

The consequence is what makes an update safe: `update.sh` replaces
`manager/core/` wholesale, and everything a project taught bench about
itself lives outside it. Full docs in [AGENTS.md](AGENTS.md) — the file
the docs site is cut from, and the one an agent working in your repo
reads; the adapter contract in
[manager/core/adapters/README.md](manager/core/adapters/README.md).

## License

[MIT](LICENSE).
