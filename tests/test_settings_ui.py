"""The Settings view itself (task 74).

board.html is a single file with inline JS and no frontend test runner, so
these are source-level invariants — the ones that, if broken, would put
the page back where this card found it: a settings page that answers from
somewhere other than the backend, or one that renders "nothing configured"
in the colour of a pass.

Four are load-bearing:

- **One resolver.** Every section is drawn from `/api/settings`. Nothing
  in the page compiles a grant, reads a `.env`, decides an outcome or
  parses a policy document.
- **The word carries the meaning.** Every state is drawn as a word from
  the server's own vocabulary, with its definition on the title. Colour
  never stands alone.
- **Four steps, and only the last writes.** Validate, preview and apply
  are three requests; apply is armed and stays unavailable until a
  validation of the current draft came back clean.
- **Reading is reading.** Opening the view, and Check configuration, are
  GETs. The three executing stages are armed actions that go through the
  board's existing `/api/doctor/run`; the fourth has no control at all.

The measurable half — layout at 390px, focus, the accessibility tree —
is in `verify/browser_cases/case_settings.py`, which runs a real browser
against a real backend.

    python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path
from tests import pagesource

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "manager" / "core"))

import profiles  # noqa: E402
import settings  # noqa: E402


def without_comments(text: str) -> str:
    """The source with its block comments removed.

    Naming an authority in a comment — "`gatepolicy.gate_policy()` for what
    a merge must have" — is documentation, and the thing being forbidden
    is *calling* it. Line comments are left alone: `//` is also what a URL
    has in it."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


class Source(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = pagesource.page()
        cls.code = without_comments(cls.html)

    def body(self, name: str) -> str:
        start = self.html.index(f"function {name}(")
        return self.html[start:self.html.index("\n}\n", start)]

    def css(self) -> str:
        # the stylesheet's own banner, indented as rules are: the script
        # carries a banner of the same name at column 0, and since task
        # 123 the stylesheet (web/board.css) follows the script in the page
        start = self.html.index("\n  /* ── settings ──")
        return self.html[start:self.html.index("/* ── phases: a swimlane each ── */",
                                               start)]

    def declarations(self) -> list[str]:
        """Every CSS declaration in the settings block, so a failure names
        the one line at fault rather than printing the whole stylesheet."""
        return [d.strip() for rule in re.findall(r"\{([^}]*)\}", self.css())
                for d in rule.split(";") if d.strip()]


class ReachableThroughNormalNavigation(Source):
    def test_the_header_switcher_carries_settings(self):
        # a link to its address since task 134
        self.assertIn('<a href="/settings" data-view="settings">Settings</a>',
                      self.html)
        self.assertIn('<div class="view" id="view-settings">', self.html)

    def test_the_tab_title_names_the_view(self):
        self.assertRegex(self.html, r"settings: 'settings'")

    def test_the_view_is_rendered_by_the_same_dispatch_as_every_other(self):
        body = self.body("render")
        self.assertIn("S.view === 'settings'", body)
        self.assertIn("renderSettings()", body)

    def test_every_section_is_reachable_from_the_nav(self):
        body = self.body("renderSettingsNow")
        self.assertIn("of SETTINGS_SECTIONS", body)
        self.assertIn("data-ssection", body)
        for key in ("overview", "verification", "acceptance", "agents", "access",
                    "diagnostics", "installation", "policy"):
            self.assertIn(f"'{key}'", self.html, key)

    def test_the_switcher_says_when_the_policy_refuses_something(self):
        body = self.body("renderSettingsTab")
        self.assertIn("S.state?.settings", body)
        self.assertIn("vhalt", body)
        # and a board that configured nothing reads as it always did
        self.assertIn("How this board is configured", body)

    def test_a_dirty_draft_holds_the_stream_repaint(self):
        """render() runs on every SSE frame. Repainting the editor from
        under a half-typed field would lose the edit."""
        self.assertIn("function settingsEditing()", self.html)
        self.assertIn("if (!settingsEditing()) renderSettings();", self.html)

    def test_a_focused_field_holds_the_stream_repaint_too(self):
        """The JSON field reaches the draft only on "use this JSON", so a
        clean draft with a person typing in it is still an edit in
        progress: the repaint waits rather than taking focus from it."""
        body = self.body("settingsEditing")
        self.assertIn("document.activeElement", body)
        self.assertIn("INPUT|TEXTAREA|SELECT", body)
        self.assertIn("$('#sbody').contains(el)", body)

    def test_an_opened_fold_survives_a_repaint_of_its_section(self):
        """Card 76 put the explanations in folds. A repaint rebuilds them
        closed, so the open ones are read before and reopened after — for
        the same section only, so a new section starts closed."""
        body = self.body("renderSettingsNow")
        keep = body.index("openSettingsFolds(body)")
        paint = body.index("body.innerHTML = notice + (unknown")
        reopen = body.index("if (keepOpen.has(settingsFoldKey(d))) d.open = true")
        self.assertLess(keep, paint)
        self.assertLess(paint, reopen)
        self.assertIn("body.dataset.ssection === section", body)
        # a fold is known by its id, else by its summary's words
        key = self.body("settingsFoldKey")
        self.assertIn("d.id ||", key)
        self.assertIn(":scope > summary", key)


class OneResolver(Source):
    def test_the_page_reads_the_servers_whole_settings_payload(self):
        self.assertIn("fetch('/api/settings')", self.html)
        self.assertIn("S.settings = { at: Date.now(), page: data.settings }",
                      self.html)

    def test_the_page_never_parses_a_policy_document_of_its_own(self):
        """The one thing a second parser would do. Grants, roots, readable
        statuses, gate decisions and settings provenance all arrive
        resolved."""
        for forbidden in ("MODE_PREFIXES", "split_commands", "DENY_CAPABILITY",
                          "agent_commands", "gate_policy", "document_checks",
                          "document_steps", "capability_table"):
            self.assertNotIn(forbidden, self.code,
                             f"the page resolves {forbidden} itself")

    def test_the_page_never_reads_an_env_file(self):
        for forbidden in ("local/.env'", '.env"', "env_file_values"):
            self.assertNotIn(forbidden, self.code,
                             "the page reads a settings file itself")

    def test_the_sections_are_drawn_from_the_served_fields(self):
        for name, fields in (
                ("settingsOverview", ["o.rows", "page.recommendations"]),
                ("settingsVerification", ["v.checks", "v.prepare", "v.roots"]),
                ("settingsAcceptance", ["a.policy.scopes", "a.reviewModes"]),
                ("settingsAccess", ["a.intents", "a.capabilities", "a.frozen"]),
                ("settingsDiagnostics", ["d.coverage", "d.modes"]),
                ("settingsInstallation", ["i.roots", "page.settings"])):
            body = self.body(name)
            for field in fields:
                self.assertIn(field, body, f"{name} does not draw {field}")

    def test_the_editor_sends_the_whole_document_and_the_revision(self):
        self.assertIn("{ document: S.draft.document }", self.html)
        self.assertIn("revision: S.draft.revision", self.html)

    def test_the_draft_is_the_servers_document_including_unknown_keys(self):
        self.assertIn("JSON.parse(JSON.stringify(d.document))",
                      self.body("ensureDraft"))
        body = self.body("settingsPolicy")
        self.assertIn("ensureDraft(page)", body)
        self.assertIn("d.unknownKeys", body)
        self.assertIn("preserved exactly", body)

    def test_every_editor_rides_the_one_draft_and_the_one_step_bar(self):
        """Card 76: a check is edited in Checks and a merge rule in Merge
        rules, and both are the advanced editor's draft and its four steps
        — not a second mechanism that could validate or write differently."""
        for name in ("settingsPolicy", "checkEditor", "gateEditor",
                     "overridesEditor"):
            self.assertIn("draftBar(page, ", self.body(name), name)
        for name in ("settingsVerification", "settingsAcceptance"):
            self.assertIn("ensureDraft(page)", self.body(name), name)
        self.assertEqual(1, self.html.count('id="s-steps"'),
                         "one step bar, drawn by draftBar")
        # the draft survives navigating away, and says so wherever you are
        self.assertIn("Unsaved draft.", self.body("renderSettingsNow"))
        self.assertIn("draftBarShown(section)", self.body("renderSettingsNow"))

    def test_a_contextual_editor_shows_every_error_somewhere(self):
        """Errors about the item being edited are drawn at its fields; the
        bar draws every other one, so none is hidden off-screen."""
        bar = self.body("draftBar")
        self.assertIn("errs.filter(e => !here(e))", bar)
        self.assertIn("errorLines(draftErrors(mine))", self.body("checkEditor"))
        self.assertIn("errorLines(draftErrors(mine))", self.body("gateEditor"))

    def test_a_scoped_requirement_is_never_flattened(self):
        body = self.body("writeField")
        self.assertIn("list.filter(c => nameOf(c) !== parts[3])", body)
        self.assertNotIn("gate.checks = [...set]", body)

    def test_a_successful_apply_reads_the_document_back(self):
        body = self.body("settingsApply")
        self.assertRegex(body, r"S\.draft = null;\s*S\.sedit = null;\s*"
                               r"await fetchSettings\(true\)")


class TheWordCarriesTheMeaning(Source):
    def test_every_state_is_drawn_as_a_word_with_its_definition(self):
        body = self.body("stateWord")
        self.assertIn("esc(word)", body)
        self.assertIn('title="${esc(why)}"', body)

    def test_the_vocabulary_is_the_servers(self):
        """A word the server does not define would be a ninth state the
        page invented."""
        # two server vocabularies: Settings' eight, and the setup guide's
        # eight (task 88) — each defined, with its meaning, on the server
        import setupguide
        words = set(re.findall(r"\.sw\.([a-z-]+)[{,]", self.html))
        self.assertTrue(words, "no state words are styled at all")
        self.assertEqual(set(), words - set(settings.STATES)
                         - set(setupguide.STATUSES),
                         "the page styles a state the server does not name")

    def test_ungated_is_never_drawn_as_a_pass(self):
        body = self.body("settingsAcceptance")
        self.assertIn("ungatedIsNotAPass", body)
        # card 80: an ungated scope is a consequential absence, so its badge
        # wears amber with the word — never --calm, never the colour of a pass
        self.assertRegex(body, r"entry\.gated \? 'ok' : 'warn'")

    def test_a_registered_check_says_it_is_not_required(self):
        """Card 76 words it `Optional`, with the definition on the chip's
        title — and a required one says which rule requires it."""
        body = self.body("checkBlock")
        self.assertIn("checkBlock(page, c,", self.body("settingsVerification"))
        self.assertIn("Optional</span>", body)
        self.assertIn('title="No merge needs this check."', body)
        self.assertIn("Required: ", body)
        # #92 §3, retained by #94: no state word on a registered row — a
        # badge in a state slot reads as a result to clear. A refusal is
        # the one state still drawn, because it is a problem to fix.
        self.assertIn("c.state === 'invalid' ? stateWord(c.state, page.states) : ''", body)
        self.assertNotIn("stateWord(c.state, page.states) +", body)

    def test_the_overview_names_no_requirement_as_no_requirement(self):
        """No gate is not a passed gate: the overview says so in words, and
        a check nobody requires is Optional rather than anything green."""
        body = self.body("settingsOverview")
        self.assertIn("'No merge requirements'", body)
        self.assertIn("'Not inspected'", body)
        self.assertIn("'Unavailable'", body)
        self.assertIn("'Optional'", body)
        self.assertIn("'Invalid'", body)
        # every row has a named route to its details or its editor
        self.assertIn("act: 'Edit checks'", body)
        self.assertIn("act: 'Edit merge rules'", body)
        self.assertIn("act: 'Check configuration'", body)

    def test_an_unsupported_capability_is_not_a_pretend_switch(self):
        body = self.body("settingsAccess")
        self.assertIn("a.adapter.unsupported", body)
        self.assertIn("refused rather than reported", body)
        self.assertNotIn('type="checkbox"', body,
                         "the access section offers a control for something "
                         "it only reports")

    def test_the_page_never_calls_a_prefix_rule_a_sandbox(self):
        shown = self.html.lower()
        for claim in ("sandboxed", "sandbox:", "confined to",
                      "cannot read anything else"):
            self.assertNotIn(claim, shown,
                             f"the page claims {claim!r}, which no shipped "
                             f"adapter delivers")

    def test_a_runs_frozen_policy_is_drawn_as_frozen(self):
        body = self.body("settingsAccess")
        self.assertIn("frozen, not current", body)
        self.assertIn("this run keeps what it rode", self.html)

    def test_intended_writes_and_os_isolation_are_two_rows(self):
        """The headline must not read as a boundary that a folded-away
        caveat then retracts."""
        body = self.body("settingsAccess")
        self.assertIn("intended writes:", body)
        self.assertIn("OS isolation:", body)
        self.assertIn("none enforced", body)
        self.assertIn("found.isolation", body)


class FourStepsAndOnlyTheLastWrites(Source):
    def test_validate_and_preview_are_their_own_requests(self):
        self.assertIn("/api/settings/${step}", self.html)
        body = self.body("settingsPost")
        self.assertIn("nothing was written", body)

    def test_apply_is_armed_and_goes_through_its_own_route(self):
        self.assertIn("fetch('/api/settings/apply'", self.html)
        body = self.body("wirePolicyEditor")
        self.assertIn("wireAction(apply", body)
        self.assertRegex(body, r"confirm: 'write it\?'")

    def test_apply_is_unavailable_until_a_validation_came_back_clean(self):
        body = self.body("draftBar")
        self.assertRegex(body, r"id=\"s-apply\"[\s\S]{0,180}disabled")
        self.assertIn("Apply stays unavailable until a validation", body)

    def test_an_edit_puts_apply_back_behind_a_fresh_validation(self):
        body = self.body("writeField")
        self.assertIn("S.draft.checked = null", body)
        self.assertIn("S.draft.preview = null", body)

    def test_discard_writes_nothing_and_re_reads(self):
        body = self.body("wirePolicyEditor")
        self.assertRegex(body, r"#s-discard[\s\S]{0,260}S\.draft = null")
        self.assertIn("draft discarded — nothing was written", body)

    def test_the_policy_requests_carry_the_header_the_server_insists_on(self):
        self.assertIn("'X-Bench-Settings': '1'", self.html)
        self.assertIn("SETTINGS_HEADERS", self.body("settingsPost"))
        self.assertIn("SETTINGS_HEADERS", self.body("settingsApply"))

    def test_a_conflict_re_reads_rather_than_retrying(self):
        body = self.body("settingsApply")
        self.assertIn("data.conflict", body)
        self.assertIn("S.draft = null; fetchSettings(true)", body)

    def test_the_preview_draws_the_consequences_the_server_computed(self):
        body = self.body("draftConsequences")
        for field in ("draft.preview.changes", "draft.preview.evidence",
                      "draft.preview.pending", "draft.preview.sideEffects"):
            self.assertIn(field, body, field)


class ReadingIsReading(Source):
    def test_check_configuration_is_a_get_of_the_doctors_own_report(self):
        body = self.body("inspectConfiguration")
        self.assertIn("fetch('/api/doctor')", body)
        self.assertNotIn("method: 'POST'", body)

    def test_the_action_is_named_check_configuration(self):
        """The card's own decision, which supersedes the mockup's label."""
        self.assertIn("Check configuration", self.html)
        self.assertNotIn("Inspect readiness", self.html)

    def test_the_executing_stages_are_armed_and_name_their_side_effects(self):
        body = self.body("settingsDiagnostics")
        self.assertIn("mode.sideEffects", body)
        self.assertIn("data-sdoctor", body)
        wired = self.body("wireDiagnostics")
        self.assertIn("wireAction(btn", wired)
        self.assertRegex(wired, r"confirm: 'run it\?'")

    def test_the_run_goes_through_the_boards_existing_route(self):
        body = self.body("settingsDoctorRun")
        self.assertIn("fetch('/api/doctor/run'", body)
        self.assertIn("modes: [mode]", body)

    def test_a_stage_with_no_supported_control_is_not_a_fake_button(self):
        body = self.body("settingsDiagnostics")
        self.assertIn("no control here", body)
        self.assertIn("not offered here", body)
        self.assertIn("path.available", body)

    def test_the_coverage_table_says_what_was_not_asked(self):
        body = self.body("settingsDiagnostics")
        self.assertIn("not asked", body)
        self.assertIn("row.doesNotProve", body)
        self.assertIn("unknownIsNotPassed", body)


class NoContentsAndNoSecrets(Source):
    def test_the_settings_surface_never_fetches_a_files_contents(self):
        for name in ("settingsVerification", "settingsAccess",
                     "settingsPolicy", "settingsInstallation"):
            self.assertNotIn("/files/", self.body(name),
                             f"{name} fetches a file's contents")

    def test_the_page_says_secrets_are_not_managed_here(self):
        self.assertIn("page.editing.secrets", self.body("settingsPolicy"))

    def test_a_redacted_value_says_so_in_words(self):
        body = self.body("settingsInstallation")
        self.assertIn("(redacted)", body)
        self.assertIn("s.locked", body)


class LayoutIsOneColumn(Source):
    def test_the_view_scrolls_itself_and_keeps_the_place(self):
        self.assertIn("#view-settings{flex-direction:column;overflow-y:auto}",
                      self.html)
        self.assertIn("markScroll('v:settings'", self.html)
        self.assertIn("restoreScroll('v:settings'", self.html)

    def test_nothing_in_the_section_body_is_fixed_width(self):
        """390px and 200% zoom are the two sizes this has to survive, and a
        fixed width or a nowrap row is what breaks them."""
        decls = self.declarations()
        self.assertIn("max-width:980px", decls)
        fixed = [d for d in decls
                 if re.fullmatch(r"(min-)?width:\d+(\.\d+)?(px|em|rem|ch)", d)
                 and d not in ("width:6px", "height:6px")]
        self.assertEqual([], fixed,
                         f"a fixed width in the settings block: {fixed}")
        self.assertIn("flex-wrap:wrap", decls)
        # the one nowrap is the state word, which is three syllables
        self.assertEqual(1, decls.count("white-space:nowrap"),
                         f"nowrap rows: "
                         f"{[d for d in decls if 'nowrap' in d]}")

    def test_long_values_wrap_rather_than_widen_the_page(self):
        decls = self.declarations()
        self.assertIn("overflow-wrap:anywhere", decls)
        self.assertIn("min-width:0", decls)

    def test_every_control_carries_an_accessible_name(self):
        """Measured properly in the browser case; here, that no control in
        these renderers was written without one."""
        for name in ("renderSettingsNow", "settingsOverview", "settingsPolicy",
                     "settingsDiagnostics", "field", "select", "checkbox",
                     "sline", "draftBar", "checkEditor", "gateEditor",
                     "overridesEditor", "reviewSelect", "settingsVerification",
                     "checkBlock", "settingsAccess", "settingsAcceptance"):
            body = self.body(name)
            buttons = len(re.findall(r"<(?:button|select|input|textarea)\b",
                                     body))
            labelled = len(re.findall(r"aria-label=", body))
            labels = len(re.findall(r"<label\b", body))
            self.assertGreaterEqual(labelled + labels, buttons,
                                    f"{name} draws a control with no name")


class ASurfaceOfItsOwn(Source):
    """Card 80: a sidebar of sections, white panels on a pale ground, three
    button registers and badges that are not actions — scoped to Settings,
    so no other view is redesigned by accident."""

    SETTINGS_RENDERERS = ("renderSettingsNow", "sline", "spanel", "settingsOverview",
                          "checkBlock", "settingsVerification", "settingsAcceptance",
                          "settingsCi", "settingsAccess", "settingsDiagnostics",
                          "settingsInstallation", "draftBar", "checkEditor",
                          "gateEditor", "overridesEditor", "settingsPolicy")

    def test_the_sections_sit_in_a_sidebar_with_the_current_one_marked(self):
        self.assertIn('<aside class="s-side" id="sside">', self.html)
        self.assertIn('<nav class="s-nav" id="snav" aria-label="settings sections">',
                      self.html)
        body = self.body("renderSettingsNow")
        # told to assistive technology as well as drawn: aria-current="page"
        # (and a section an address named that is not one marks none, task 134)
        self.assertIn("aria-current=\"${key === section && !unknown ? 'page' : 'false'}\"", body)
        self.assertIn('.s-nav a[aria-current="page"]', self.css())
        # grouped, every group named for a screen reader
        self.assertIn('role="group" aria-labelledby="snavg-${n}"', body)

    def test_a_long_tasks_root_wraps_rather_than_widening_the_page(self):
        """The header path is one token with no spaces; at 390px a long one
        made the document 492px wide and pushed Settings off-screen."""
        self.assertIn(".brand{min-width:0}", self.html)
        self.assertIn(".brand .path{min-width:0;overflow-wrap:anywhere}", self.html)

    def test_every_section_has_a_title_and_a_sentence(self):
        sections = re.search(r"const SETTINGS_SECTIONS = \[(.*?)\n\];",
                             self.html, re.S).group(1)
        rows = re.findall(r"\['(\w+)', '([^']+)', '(\w+)',\s*'([^']+)'\]", sections)
        self.assertEqual(["overview", "setup", "verification", "acceptance",
                          "agents", "access", "diagnostics", "installation",
                          "appearance", "policy"],
                         [r[0] for r in rows])
        self.assertIn("<h1 id=\"s-title\" tabindex=\"-1\">${esc(title)}</h1>",
                      self.body("renderSettingsNow"))

    def test_narrow_screens_get_a_named_sections_button_not_a_squeezed_column(self):
        self.assertIn('id="snavtoggle" aria-expanded="false"', self.html)
        self.assertIn('aria-controls="snav"', self.html)
        css = self.css()
        narrow = css[css.index("@media (max-width:760px)"):]
        self.assertIn(".s-shell{grid-template-columns:minmax(0,1fr)}", narrow)
        self.assertIn(".s-nav.open{display:flex}", narrow)
        # usable hit areas on a phone: buttons, folds and checkboxes
        for rule in ("#view-settings .sb{min-height:44px;min-inline-size:44px}",
                     "#view-settings .fold summary{min-height:44px}",
                     ".s-edit .cb{min-height:44px}"):
            self.assertIn(rule, narrow)
        body = self.body("renderSettingsNow")
        self.assertIn("toggle.setAttribute('aria-expanded'", body)
        self.assertIn("S.settingsNavOpen = false", body)

    def test_the_tokens_are_scoped_so_other_views_are_not_redesigned(self):
        """Every rule in the settings block that reaches a shared component
        is prefixed with #view-settings, and no rule there restyles the
        document, the header or a card."""
        css = re.sub(r"/\*.*?\*/", "", self.css(), flags=re.S)
        selectors = [s.strip() for block in re.findall(r"([^{}]+)\{", css)
                     for s in block.split(",") if s.strip()
                     and not s.strip().startswith("@media")]
        for s in selectors:
            for shared in (".panel", ".fold", ".sb", "summary"):
                if re.search(re.escape(shared) + r"\b", s):
                    self.assertIn("#view-settings", s, f"unscoped: {s}")
            self.assertFalse(re.match(r"(body|html|header|\.card|\.view\b|main)", s),
                             f"the settings block restyles {s}")
            if s.startswith(":root"):
                self.assertIn("#view-settings", s, f"a global token change: {s}")
        # the light theme is the reference look; the dark one stays coherent
        self.assertIn(':root[data-theme="light"] #view-settings{', css)
        self.assertIn("--s-panel:#ffffff", css)

    def test_actions_have_three_registers_and_badges_are_not_actions(self):
        for name in self.SETTINGS_RENDERERS:
            self.assertNotIn("chip2", self.body(name),
                             f"{name} still draws a chip-sized control")
        self.assertIn('class="sb primary"', self.body("settingsVerification"))
        self.assertIn('class="sb primary" data-sinspect', self.body("settingsDiagnostics"))
        self.assertIn('class="sb link" data-ssection', self.body("sline"))
        # Apply is primary only once it may be pressed
        self.assertIn("class=\"sb ${ok ? 'primary' : ''}\" id=\"s-apply\"",
                      self.body("draftBar"))
        css = self.css()
        self.assertIn("#view-settings .sb.link{", css)
        self.assertIn("text-decoration:underline", css)
        # a badge has no hover, and amber says its meaning with a glyph too
        self.assertNotIn(".sbadge:hover", css)
        self.assertIn('.sbadge.warn::before{content:"!"', css)

    def test_consequential_absence_is_amber_and_neutral_absence_is_not(self):
        body = self.body("settingsOverview")
        self.assertIn("['warn', 'No merge requirements']", body)
        self.assertIn("['dim', 'Not inspected']", body)
        self.assertIn("['dim', 'Optional']", body)
        self.assertIn("['bad', 'Invalid']", body)

    def test_checks_show_configuration_then_the_full_command(self):
        body = self.body("checkBlock")
        for fact in ("'Runs in'", "'Preparation'", "'Time limit'",
                     "'May be asked for by'"):
            self.assertIn(fact, body)
        self.assertIn("c.help", body)
        # the command stays readable in the disclosure's own line
        self.assertIn("<summary>Command <code>${esc(c.run)}</code></summary>", body)
        verification = self.body("settingsVerification")
        self.assertIn("spanel('Preparation steps'", verification)
        self.assertIn("These are your checks, not their results. Nothing to do here.",
                      verification)
        # what to do with one: usually nothing; results are per card; a
        # pass is reused while nothing it depends on changed (#92 §4, #94 §13)
        fold = verification[verification.index("sref('What to do with a registered check'"):]
        for line in ("Nothing, by default.", "Results are per card.",
                     "A pass is reused, not repeated.", "Run required checks",
                     "Why a merge may still wait."):
            self.assertIn(line, fold)

    def test_diagnostics_separates_inspection_from_execution(self):
        body = self.body("settingsDiagnostics")
        first = body.index("spanel('Check configuration'")
        second = body.index("spanel('Execution diagnostics'")
        third = body.index("spanel('Run from a terminal'")
        self.assertLess(first, second)
        self.assertLess(second, third)
        # the stage with no control is still only instructions
        self.assertIn("!isInspect(r) && !offered(r)", body)
        self.assertIn("path.available && row.mode !== 'inspect'", body)

    def test_a_repaint_gives_focus_back_to_the_control_that_had_it(self):
        wrapper = self.body("renderSettings")
        self.assertLess(wrapper.index("settingsFocusKey()"),
                        wrapper.index("renderSettingsNow()"))
        self.assertIn("again.focus({ preventScroll: true })", wrapper)
        key = self.body("settingsFocusKey")
        self.assertIn("CSS.escape(el.id)", key)
        self.assertIn("'ssection', 'sedit'", key)


class TheBrowserCaseIsWellFormed(unittest.TestCase):
    """The measurable half lives in a real browser, and this is the half of
    *that* a stdlib suite can check: the file compiles, it declares the
    sizes the card names, and no two screenshots share a path — a second
    shot to the same name overwrites the first one's evidence."""

    CASE = REPO / "verify" / "browser_cases" / "case_settings.py"

    def test_the_case_compiles(self):
        compile(self.CASE.read_text(encoding="utf-8"), str(self.CASE), "exec")

    def test_it_measures_the_narrow_layout_and_the_zoomed_viewport(self):
        src = self.CASE.read_text(encoding="utf-8")
        widths = eval(re.search(r"WIDTHS = (\[.*?\])", src, re.S).group(1))
        self.assertIn((390, 780), widths, "390px is not measured")
        self.assertIn((640, 400), widths,
                      "the 200% zoom CSS viewport is not measured")
        self.assertIn("bv.layout_problems", src)
        self.assertIn("horizontal overflow", src)

    def test_every_section_is_visited(self):
        src = self.CASE.read_text(encoding="utf-8")
        sections = eval(re.search(r"SECTIONS = (\[.*?\])", src, re.S).group(1))
        self.assertEqual(["overview", "setup", "verification", "acceptance",
                          "agents", "access", "diagnostics", "installation",
                          "appearance", "policy"],
                         sections)

    def test_no_two_screenshots_share_a_path(self):
        from collections import Counter
        src = self.CASE.read_text(encoding="utf-8")
        widths = eval(re.search(r"WIDTHS = (\[.*?\])", src, re.S).group(1))
        names = []
        for name in re.findall(r'shot\(f?"([^"]+)"\)', src):
            if "{w}x{h}" in name and "sections" in name:
                names += [name.replace("{w}x{h}", f"{w}x{h}")
                          for w, h in widths]
            elif "{w}x{h}" in name:
                names += [name.replace("{w}x{h}", f"{w}x{h}")
                          for w, h in [(1440, 900), (390, 780)]]
            else:
                names.append(name)
        self.assertGreater(len(names), 10)
        self.assertEqual([], [n for n, c in Counter(names).items() if c > 1])

    def test_it_reads_real_backend_state_rather_than_page_strings(self):
        """The card's own requirement: the configured state is read back
        from the backend after an apply, not from the draft the page still
        holds."""
        src = self.CASE.read_text(encoding="utf-8")
        # the apply is confirmed by what the *backend* then resolves, not
        # by the draft the page still holds
        self.assertIn(".policy.kind === 'file'", src)
        self.assertIn("S.draft === null", src)
        self.assertIn("S.doctor.report.ran", src)
        self.assertIn("S.settings.page.history", src)


class TheIntentsAndScopesComeFromTheServer(Source):
    def test_the_editor_offers_exactly_the_launch_intents_bench_has(self):
        body = self.body("settingsPolicy")
        for intent in profiles.INTENTS:
            self.assertIn(f"'{intent}'", body, intent)

    def test_the_gate_scopes_are_read_from_the_payload(self):
        body = self.body("settingsPolicy")
        self.assertIn("Object.keys(page.acceptance.scopes)", body)

    def test_a_review_mode_the_board_cannot_enforce_is_offered_disabled(self):
        body = self.body("reviewSelect")
        self.assertIn("m.available ? '' : ' disabled'", body)
        self.assertIn("not available on this board", body)


if __name__ == "__main__":
    unittest.main()
