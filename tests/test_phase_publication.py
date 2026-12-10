"""A phase's PR, refused while its base was unpublished (task 212).

The journeys (`tests.test_orchestration_journey`, `deliver_with_publication`
and the publication failure windows) drive the whole ordering in every
layout. This holds the two decisions beneath them in isolation:

- `changes.published_since_refusal` answers True only for the PR guard's
  base-ahead refusal, and only once the base reads published, from local
  refs — a base still ahead, any other refusal, or none, answer False;
- `phasescope.publish` writes nothing on the card before it asks (its
  records there are board commits that would put the base ahead again),
  does not ask again while the base reads as it did at a refusal, and
  makes at most `PUBLISH_ATTEMPTS` attempts — refused or abandoned by a
  crash — for one tip of the phase branch, however often its own
  records move the base.

    python3 -m unittest tests.test_phase_publication -v
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "manager" / "core"))

import changes  # noqa: E402
import config  # noqa: E402
import operations  # noqa: E402
import orchestrator  # noqa: E402
import phases  # noqa: E402
import phasescope  # noqa: E402

PHASE = "20-ship-the-export.md"
ALLOWED = {"allowed": True, "scope": "phase:20", "code": None, "reason": "",
           "provenance": []}


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


class PublishedSinceRefusal(unittest.TestCase):
    """Real git: an application with a bare remote; the recorded refusal
    under a temporary state directory."""

    def setUp(self):
        tmp = Path(tempfile.mkdtemp(prefix="bench-212-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.origin = tmp / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)],
                       check=True)
        self.app = tmp / "app"
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.app)], check=True)
        for key, value in (("user.name", "ada"), ("user.email", "ada@example.com")):
            git(self.app, "config", key, value)
        git(self.app, "commit", "-q", "--allow-empty", "-m", "root")
        git(self.app, "remote", "add", "origin", str(self.origin))
        git(self.app, "push", "-q", "-u", "origin", "main")
        for patcher in (mock.patch.object(config, "REPO", self.app),
                        mock.patch.object(config, "STATE", tmp / "state"),
                        mock.patch.object(config, "GATES_DIR", tmp / "state" / "gates"),
                        mock.patch.object(config, "APP_BASE", "main"),
                        mock.patch.object(changes, "remote", lambda: "origin")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def refuse(self, error: ValueError) -> None:
        changes._remember_open_failure(PHASE, str(error), getattr(error, "code", None))

    def test_the_base_ahead_refusal_clears_once_the_base_is_published(self):
        git(self.app, "commit", "-q", "--allow-empty", "-m", "board: 20 → review")
        self.refuse(changes.BaseAhead("won't open a PR: main is 1 commits ahead"))
        self.assertEqual(changes.open_failure(PHASE)["code"], "base-ahead")
        self.assertEqual(changes.base_ahead(), 1)
        self.assertFalse(changes.published_since_refusal(PHASE),
                         "still ahead: never asked again")
        git(self.app, "push", "-q", "origin", "main")
        self.assertEqual(changes.base_ahead(), 0)
        self.assertTrue(changes.published_since_refusal(PHASE))

    def test_any_other_refusal_or_none_is_not_asked_again(self):
        self.assertFalse(changes.published_since_refusal(PHASE), "no refusal")
        self.refuse(ValueError("push failed for phase/20-ship-the-export"))
        self.assertIsNone(changes.open_failure(PHASE)["code"])
        self.assertFalse(changes.published_since_refusal(PHASE),
                         "only the base-ahead refusal is the board's own to clear")

    def test_a_record_from_before_the_code_reads_as_no_code(self):
        # a refusal recorded by a board before task 212 carries no code
        changes._remember_open_failure(PHASE, "main is 1 commits ahead of origin")
        self.assertIsNone(changes.open_failure(PHASE)["code"])
        self.assertFalse(changes.published_since_refusal(PHASE))


class PublishIsBounded(unittest.TestCase):
    """`phasescope.publish` with the git and host halves stood in: what it
    asks, how often, and what its receipts say."""

    def setUp(self):
        tmp = Path(tempfile.mkdtemp(prefix="bench-212-ops-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.tips = {"phase/20-ship-the-export": "a" * 40, "main": "b" * 40}
        self.has_pr = False
        self.asked = []
        self.events = []
        for patcher in (
                mock.patch.object(config, "STATE", tmp / "state"),
                mock.patch.object(changes, "published_since_refusal", lambda f: True),
                mock.patch.object(changes, "open_failure", lambda f: {
                    "detail": "PR creation failed", "code": None}),
                mock.patch.object(changes, "maybe_open_pr", self.ask),
                mock.patch.object(orchestrator, "authorize", lambda action, f: ALLOWED),
                mock.patch.object(phases, "branch_tip", lambda b: self.tips.get(b, "")),
                mock.patch.object(phasescope, "_has_pr", lambda f: self.has_pr),
                mock.patch.object(changes, "opening", lambda f: False),
                mock.patch.object(phasescope, "_note", self.note)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def ask(self, filename: str) -> bool:
        self.asked.append(filename)
        self.events.append("ask")
        return True

    def note(self, op, phase, outcome, summary) -> None:
        # a record on the card is a board commit: where the cards share
        # the application's main, it moves the base
        self.events.append(f"note:{phase}")
        self.tips["main"] = f"{len(self.events):x}".ljust(40, "e")

    def phase(self) -> dict:
        return {"file": PHASE, "number": "20", "stage": "review"}

    def test_nothing_is_written_on_the_card_before_the_attempt(self):
        phasescope.publish(self.phase())
        self.assertEqual(self.events, ["ask", "note:intent", "note:receipt"],
                         "the guard reads a base this step has not moved")
        [op] = operations.for_card(PHASE, "publish")
        self.assertEqual(op["status"], "refused")
        self.assertEqual(op["basis"], "a" * 20, "keyed on the phase tip only")

    def test_a_refusal_is_not_asked_again_on_an_unchanged_base(self):
        with mock.patch.object(phasescope, "_note", lambda *a, **k: None):
            self.assertEqual(phasescope.publish(self.phase())["outcome"], "refused")
            for _ in range(3):
                self.assertIsNone(phasescope.publish(self.phase()))
        self.assertEqual(self.asked, [PHASE], "one attempt for one reading")

    def test_its_own_records_moving_the_base_do_not_reset_the_bound(self):
        # every attempt's records move main (self.note); the bound holds
        for _ in range(10):
            phasescope.publish(self.phase())
        self.assertEqual(len(self.asked), phasescope.PUBLISH_ATTEMPTS)
        self.tips["phase/20-ship-the-export"] = "d" * 40   # new phase work
        self.assertEqual(phasescope.publish(self.phase())["outcome"], "refused")
        self.assertEqual(len(self.asked), phasescope.PUBLISH_ATTEMPTS + 1)

    def test_an_opening_in_flight_asks_nothing_and_records_no_refusal(self):
        with mock.patch.object(changes, "opening", lambda f: True):
            self.assertIsNone(phasescope.publish(self.phase()))
        self.assertEqual(operations.for_card(PHASE, "publish"), [])
        with mock.patch.object(changes, "maybe_open_pr", lambda f: False):
            self.assertIsNone(phasescope.publish(self.phase()))
        [op] = operations.for_card(PHASE, "publish")
        self.assertEqual((op["status"], op["code"]), ("abandoned", "in-flight"))
        self.assertEqual(self.events, [], "nothing said on the card")

    def test_an_opened_pr_is_never_asked_for_again(self):
        self.has_pr = True
        self.assertEqual(phasescope.publish(self.phase())["outcome"], "opened")
        self.assertIsNone(phasescope.publish({**self.phase(), "pr": "https://x/1"}))
        self.assertEqual(len(self.asked), 1)

    def test_a_crash_is_reconciled_and_asked_again_boundedly(self):
        for n in range(phasescope.PUBLISH_ATTEMPTS):
            # the process dies inside the attempt: an intent, no receipt
            with mock.patch.object(changes, "maybe_open_pr",
                                   side_effect=SystemExit("crashed")):
                with self.assertRaises(SystemExit):
                    phasescope.publish(self.phase())
            changed = phasescope.reconcile()
            self.assertEqual([o["status"] for o in changed], ["abandoned"], n)
        self.assertIsNone(phasescope.publish(self.phase()),
                          "no more than PUBLISH_ATTEMPTS for one reading")
        self.assertEqual(len(operations.for_card(PHASE, "publish")),
                         phasescope.PUBLISH_ATTEMPTS)

    def test_a_crash_after_the_pr_line_is_reconciled_as_opened(self):
        with mock.patch.object(changes, "maybe_open_pr",
                               side_effect=SystemExit("crashed")):
            with self.assertRaises(SystemExit):
                phasescope.publish(self.phase())
        self.has_pr = True
        [done] = phasescope.reconcile()
        self.assertEqual((done["status"], done.get("outcome")), ("ended", "opened"))

    def test_an_unauthorized_scope_asks_nothing(self):
        with mock.patch.object(orchestrator, "authorize", lambda a, f: {
                "allowed": False, "code": "scope-paused", "reason": "paused"}):
            found = phasescope.publish(self.phase())
        self.assertEqual(found["outcome"], "not-authorized")
        self.assertEqual(self.asked, [])
        self.assertEqual(operations.for_card(PHASE, "publish"), [])


if __name__ == "__main__":
    unittest.main()
