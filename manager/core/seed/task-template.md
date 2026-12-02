<!--
Copy this file into backlog/ as NN-short-kebab-title.md — numbers are
allocated in creation order and stay with the task for life. The board never
lists this template (it only reads the stage directories). The **PR:** line
is added by the board itself when the task reaches review/ with a branch.

Anything below marked *optional* is deletable, and deleting beats leaving
it hollow — an empty boilerplate section reads as thinking that never
happened. Board process (review, PR, CI, merge) and the project-wide
definition of done stay off the card: the board does the former
mechanically and the repo AGENTS.md owns the latter.

This copy is yours: it lives in tasks/ under the work root, which updates
never touch. The installer seeds it from manager/core/seed/ only when it is
missing, so local edits are yours to keep and improvements to the seed
reach only a board that has no template yet.
-->

# NN — Imperative title: what changes when this is done

**Status:** Backlog
**Priority:** Medium — one clause on why it sits at this level
**Type:** Feature
**Depends on:** 03, 05 — task numbers or external preconditions that must
land first, for whoever sequences the board; delete when nothing blocks this
**Base branch:** task/56-some-prerequisite — the application branch this
card's work starts from, when it is not the board's default. Validated
before anything is created: a branch that cannot be reached refuses the
launch rather than falling back. Delete unless this card really is stacked
on another branch, and delete it on a phase member, which inherits its
phase's branch instead
**PR base:** task/56-some-prerequisite — the branch this card's PR targets.
It defaults to **Base branch**, so delete this line unless the two differ

One paragraph for someone — human or agent — who has the codebase but not
the conversation: what this task changes, and why it is worth doing.

## Context

What exists today and why it falls short. Point at real places rather than
describing from memory: packages and modules (`packages/domain/...`), prior
tasks (`../done/...`), plan files (`../../plans/...`) and reference
documents (`../../reference/...`) — a link outlives a summary.

**Affected areas:** the modules or layers this touches, one line in the
repo AGENTS.md's module-map vocabulary — telling reviewers where to look
and agents where to stop. Optional: delete when the title already says it.

## What to build

The work itself, concrete enough to start on. Name the layers things belong
in — the repo AGENTS.md's dependency rules decide where code goes, not
convenience.

- First piece
- Second piece

**Out of scope** — the adjacent changes this task deliberately does not
make. This is what bounds the work agent's brief; scope creep is the
classic headless failure. Optional, but cheap insurance on any task with
tempting neighbours — delete rather than leave empty.

- Not this, even though it is nearby

## Inputs and required tools

What the work needs to read and to use, one line each. Bench checks every
line before implementation starts, gives the run the inputs it can use and
refuses to start while anything required is unusable. A link in the text
above that is not listed here is proposed for this list, and counts as
required until someone classifies it. Write `- None.` when the card needs
nothing beyond the code.

- input, required: ../../reference/some-spec.md — what the run needs it for
- input, optional: ../../reference/screenshot.png — useful, not essential
- input, non-input: https://example.com/background — context for people only
- tool, required: check unit — or `command <prefix>`, `image-reading`,
  `pdf-reading`, `capability <word>`, `mcp <service>[/<tool>]`

## Acceptance

Observable outcomes, not implementation steps — review agents judge the
diff against exactly this list. The repo's definition of done (the
project's configured checks pass, new behaviour covered) applies on top;
don't restate it. Given/When/Then phrasing is welcome where it sharpens a criterion, and
edge cases belong here too — boundaries, empty inputs, failure paths.

- [ ] Something a reviewer can check without reading the diff
- [ ] Given <a state>, when <the action>, then <the observable result>
- [ ] Edge case: the boundary that would embarrass this feature if missed

## Open questions

Decisions only the task's author can settle. This section is load-bearing:
an agent told to start work while anything real sits here will refuse with
`NOT READY` and send the card back — that is the point. Empty it (or delete
it) when the task is ready to action.

- None.

## Notes

Freeform: research findings, links, decisions taken along the way. The
board's relevance checks and PR reviews append their reports below this
line as the task moves.

**Risks** — known hazards and blockers: what could sink the approach, what
the change might break, what must hold for it to work. For the author
weighing the task and the reviewer double-checking it. Optional: delete
when there is nothing real to name.

- None worth naming yet.
