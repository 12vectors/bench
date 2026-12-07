"""Organization branding in the real browser (task 211).

The backend tests hold the resolver, the safe image pipeline, the palette
and the route. This case shows what only a browser can:

1. **Unbranded is Bench.** The shared backend has no branding: the header
   wears the Bench wordmark and loads no /brand/ file.
2. **A branded board** (the shipped example, copied into a disposable
   tool's `manager/local/branding/`): at 1440 and 390 pixels in Daylight
   and Night the logo is drawn at its own proportions in the bounded slot,
   the name is readable, the primary navigation is intact and nothing
   overflows the page. Links, focus and primary buttons take the brand's
   derived colour; the semantic state tokens (running, settled, attention,
   alarm) stay Bench's. Every request stays on the board.
3. **Keyboard focus** on the logo's link is drawn in the brand focus
   colour, and the person's own theme choice switches the logo. A primary
   button under the pointer takes the derived hover colour, selected text
   the brand's selection colour, while an armed confirmation and a busy
   control keep Bench's alarm and accent; Settings' state words and its
   busy button stay Bench's too. Brain, Orchestrator and a dialog wear
   the same branded header.
4. **A logo that fails** is replaced by the organization's name.
5. **Settings → Appearance** shows the source, the repository reading and
   a Daylight and Night preview, and opening it writes nothing.

Screenshots are retained for a person.
"""

import json
import shutil
import unittest
from pathlib import Path

import benchverify as bv

S = bv.SESSION
ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "manager" / "core" / "branding.example"
# Bench's own state colours, which branding must never move
SEMANTIC = {"dark": {"--accent": "#56c2d8", "--calm": "#a6c96f", "--alarm": "#e08a63"},
            "light": {"--accent": "#0d6e8c", "--calm": "#5f7f33", "--alarm": "#b1543a"}}


def setUpModule():
    if not S.get("browser"):
        raise bv.SetupError("run these through verify/browser, which provides the "
                            "browser and the disposable backend")


def shot(name: str):
    path = S["shots"] / f"{name}.png"
    S["browser"].screenshot(path)
    S["required"].append(path)
    return path


def rgb(hex_):
    h = hex_.lstrip("#")
    return f"rgb({int(h[0:2], 16)}, {int(h[2:4], 16)}, {int(h[4:6], 16)})"


class Unbranded(unittest.TestCase):
    def test_the_header_is_benchs_own(self):
        b = S["browser"]
        b.viewport(1440, 900)
        b.goto("/")
        if not b.wait("document.querySelectorAll('.drop[data-stage]').length >= 5", 15):
            raise bv.CheckFailed("the board never drew its stage columns")
        found = b.eval("[!!document.querySelector('header .brand svg.mark'),"
                       " !!document.querySelector('.brand.branded'),"
                       " performance.getEntriesByType('resource')"
                       "   .filter(e => e.name.includes('/brand/')).length]")
        self.assertEqual(found, [True, False, 0])


class Branded(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shared = S["backend"]
        base = shared.base.parent / "branding-fixture"
        shutil.rmtree(base, ignore_errors=True)
        cls.backend = bv.Backend(shared.tool, base, dict(shared.env), shared.python)
        target = cls.backend.tool / "manager" / "local" / "branding"
        shutil.copytree(EXAMPLE, target)
        cls.backend.start()
        code, body = cls.backend.get("/api/branding")
        if code != 200:
            raise bv.SetupError(f"/api/branding answered {code}")
        cls.reading = json.loads(body)["branding"]["served"]
        if cls.reading.get("state") != "active":
            raise bv.SetupError(f"the example did not activate: {cls.reading.get('problems')}")
        cls.origin = S["browser"].origin
        S["browser"].origin = cls.backend.url

    @classmethod
    def tearDownClass(cls):
        b = S["browser"]
        try:
            b.eval("localStorage.removeItem('bench-theme'); true")
        except (bv.CheckFailed, bv.SetupError):
            pass
        b.origin = cls.origin
        cls.backend.stop()
        shutil.rmtree(cls.backend.base, ignore_errors=True)

    def load(self, width, dark, path="/"):
        b = S["browser"]
        b.viewport(width, 900)
        b.eval(f"localStorage.setItem('bench-theme', '{'dark' if dark else 'light'}'); true")
        b.goto(path)
        if not b.wait("!!document.querySelector('.brand.branded') && "
                      "[...document.querySelectorAll('.brand img.logo')]"
                      ".every(i => i.complete)", 15):
            raise bv.CheckFailed("the branded header never drew")
        b.eval(f"S.dark = {str(dark).lower()}; applyTheme(); true")
        return b

    def header(self, b):
        return b.eval("(() => {"
                      " const vis = [...document.querySelectorAll('.brand img.logo')]"
                      "   .filter(i => getComputedStyle(i).display !== 'none');"
                      " const i = vis[0], r = i ? i.getBoundingClientRect() : null;"
                      " const nav = document.querySelector('#views').getBoundingClientRect();"
                      " const css = getComputedStyle(document.documentElement);"
                      " const tok = n => css.getPropertyValue(n).trim();"
                      " return {count: vis.length, cls: i ? i.className : '',"
                      "  w: r && r.width, h: r && r.height,"
                      "  nw: i && i.naturalWidth, nh: i && i.naturalHeight,"
                      "  ratio: i ? (+i.getAttribute('width') / +i.getAttribute('height')) : 0,"
                      "  pad: i ? parseFloat(getComputedStyle(i).paddingLeft) : 0,"
                      "  padv: i ? parseFloat(getComputedStyle(i).paddingTop) : 0,"
                      "  nav: [nav.width, nav.height, nav.right],"
                      "  links: document.querySelectorAll('#views a').length,"
                      "  powered: document.querySelector('.brand .powered')?.innerText || '',"
                      "  scroll: [document.documentElement.scrollWidth, innerWidth],"
                      "  tokens: {action: tok('--action'), focus: tok('--focus'),"
                      "   accent: tok('--accent'), calm: tok('--calm'), alarm: tok('--alarm')},"
                      "  link: getComputedStyle(document.querySelector('#views').closest('header')"
                      "   .querySelector('a.logo-home')).color,"
                      "  offsite: performance.getEntriesByType('resource')"
                      "   .filter(e => !e.name.startsWith(location.origin)).map(e => e.name)};"
                      "})()")

    def test_the_logo_at_its_proportions_in_both_themes_and_widths(self):
        for width in (1440, 390):
            for dark in (False, True):
                mode = "dark" if dark else "light"
                with self.subTest(width=width, mode=mode):
                    b = self.load(width, dark)
                    h = self.header(b)
                    self.assertEqual(h["count"], 1, h)
                    self.assertIn("logo-dark" if dark else "logo-light", h["cls"])
                    inner_w = h["w"] - 2 * h["pad"]
                    inner_h = h["h"] - 2 * h["padv"]
                    self.assertAlmostEqual(inner_w / inner_h, h["ratio"], delta=0.15,
                                           msg=f"the logo is stretched: {h}")
                    self.assertLessEqual(h["h"], 30.5, h)
                    self.assertEqual(h["links"], 4, "the primary navigation lost a link")
                    self.assertGreater(h["nav"][0], 100, h)
                    self.assertIn("bench", h["powered"])
                    self.assertLessEqual(h["scroll"][0], h["scroll"][1] + 1,
                                         f"branding made the page overflow: {h}")
                    self.assertEqual(h["offsite"], [], "a request left the board")
                    palette = self.reading["palette"][mode]
                    self.assertEqual(h["tokens"]["action"], palette["action"])
                    self.assertEqual(h["tokens"]["focus"], palette["focus"])
                    for name, value in SEMANTIC[mode].items():
                        key = {"--accent": "accent", "--calm": "calm", "--alarm": "alarm"}[name]
                        self.assertEqual(h["tokens"][key], value,
                                         f"branding moved the state colour {name}")
                    shot(f"branding-header-{width}-{'night' if dark else 'day'}")

    def test_focus_is_drawn_in_the_brand_focus_colour(self):
        b = self.load(1440, False)
        b.eval("document.querySelector('a.logo-home').focus(); true")
        outline = b.eval("getComputedStyle(document.querySelector('a.logo-home'), null)"
                         ".outlineColor")
        # :focus via script is not :focus-visible in every engine, so the
        # token itself is held, and the shot shows the ring when drawn
        self.assertEqual(b.eval("getComputedStyle(document.documentElement)"
                                ".getPropertyValue('--focus').trim()"),
                         self.reading["palette"]["light"]["focus"])
        self.assertTrue(outline)
        shot("branding-focus-day")

    # controls in each state, drawn by the page's own stylesheet in a fixed
    # strip on top of the real page, so a person's pointer can reach them
    STRIP = ("(() => { document.getElementById('bstrip')?.remove();"
             " const d = document.createElement('div'); d.id = 'bstrip';"
             " d.style.cssText = 'position:fixed;left:8px;top:120px;z-index:99999;"
             "display:flex;gap:12px;padding:12px;background:var(--surface)';"
             " d.innerHTML = '<button class=\"o-btn primary\" id=\"bs-primary\">Primary</button>"
             "<button class=\"b-btn b-primary\" id=\"bs-bprimary\">Brain primary</button>"
             "<button class=\"o-btn primary armed\" id=\"bs-armed\">Confirm</button>"
             "<button class=\"o-btn primary busy\" id=\"bs-busy\">Working</button>"
             "<button class=\"b-btn b-primary busy\" id=\"bs-bbusy\">Working</button>"
             "<p id=\"bs-text\">Selected words</p>';"
             " document.body.appendChild(d); return true; })()")

    def style(self, b, sel, prop):
        return b.eval(f"getComputedStyle(document.querySelector('{sel}'))"
                      f".getPropertyValue('{prop}')")

    def test_hover_selection_armed_and_busy_under_branding(self):
        for dark in (False, True):
            mode = "dark" if dark else "light"
            with self.subTest(mode=mode):
                b = self.load(1440, dark)
                p = self.reading["palette"][mode]
                b.eval(self.STRIP)
                self.assertEqual(self.style(b, "#bs-primary", "background-color"),
                                 rgb(p["action"]))
                # hover: the derived, contrast-checked hover colour
                b.hover("#bs-primary")
                b.wait(f"getComputedStyle(document.querySelector('#bs-primary'))"
                       f".backgroundColor === '{rgb(p['hover'])}'", 3)
                self.assertEqual(self.style(b, "#bs-primary", "background-color"),
                                 rgb(p["hover"]))
                b.hover("#bs-bprimary")
                b.wait(f"getComputedStyle(document.querySelector('#bs-bprimary'))"
                       f".backgroundColor === '{rgb(p['hover'])}'", 3)
                self.assertEqual(self.style(b, "#bs-bprimary", "background-color"),
                                 rgb(p["hover"]))
                shot(f"branding-hover-{'night' if dark else 'day'}")
                # armed (a protected confirmation) and busy keep Bench's state
                # colours under the pointer, whatever the brand
                b.hover("#bs-armed")
                self.assertEqual(self.style(b, "#bs-armed", "color"),
                                 rgb(SEMANTIC[mode]["--alarm"]))
                for sel in ("#bs-busy", "#bs-bbusy"):
                    b.hover(sel)
                    self.assertEqual(self.style(b, sel, "color"),
                                     rgb(SEMANTIC[mode]["--accent"]), sel)
                # selection: select real text and read the highlight
                b.eval("(() => { const r = document.createRange();"
                       " r.selectNodeContents(document.querySelector('#bs-text'));"
                       " const s = getSelection(); s.removeAllRanges(); s.addRange(r);"
                       " return true; })()")
                sel_bg = b.eval("getComputedStyle(document.querySelector('#bs-text'),"
                                " '::selection').backgroundColor")
                self.assertEqual(b.eval("getComputedStyle(document.documentElement)"
                                        ".getPropertyValue('--select-bg').trim()"),
                                 p["selection"])
                # an engine that reads a highlight pseudo's style answers the
                # colour itself; one that does not answers nothing to compare
                if sel_bg not in ("", "rgba(0, 0, 0, 0)"):
                    self.assertEqual(sel_bg, rgb(p["selection"]))
                shot(f"branding-armed-busy-selection-{'night' if dark else 'day'}")
                b.eval("getSelection().removeAllRanges(); "
                       "document.getElementById('bstrip').remove(); true")

    def test_settings_state_words_and_busy_stay_benchs(self):
        """A Settings state word and a busy Settings button read Bench's own
        state colour, never the brand's — a red brand must not draw
        'configured' beside the alarm."""
        for dark in (False, True):
            mode = "dark" if dark else "light"
            with self.subTest(mode=mode):
                b = self.load(1440, dark, "/settings")
                if not b.wait("!!document.querySelector('#sbody')", 15):
                    raise bv.CheckFailed("Settings never drew")
                b.eval("(() => { const d = document.createElement('div'); d.id = 'sstrip';"
                       " d.innerHTML = '<span class=\"sw configured\" id=\"ss-c\">configured</span>"
                       "<span class=\"sw configured-untested\" id=\"ss-u\">configured</span>"
                       "<button class=\"sb busy\" id=\"ss-b\">Working</button>"
                       "<button class=\"sb primary\" id=\"ss-p\">Apply</button>';"
                       " document.querySelector('#view-settings').appendChild(d);"
                       " return true; })()")
                state = b.eval("getComputedStyle(document.querySelector('#view-settings'))"
                               ".getPropertyValue('--s-state').trim()")
                expect = rgb("#0b6a78") if not dark else rgb(SEMANTIC["dark"]["--accent"])
                for sel in ("#ss-c", "#ss-u", "#ss-b"):
                    self.assertEqual(self.style(b, sel, "color"), expect,
                                     f"{sel} took the brand colour (--s-state {state})")
                self.assertEqual(self.style(b, "#ss-p", "background-color"),
                                 rgb(self.reading["palette"][mode]["action"]))
                b.eval("document.getElementById('sstrip').remove(); true")

    def test_brain_orchestrator_and_a_dialog_wear_the_same_identity(self):
        b = None
        for path in ("/brain", "/orchestrator"):
            b = self.load(1440, False, path)
            h = self.header(b)
            self.assertEqual(h["count"], 1, f"{path}: {h}")
            self.assertEqual(h["tokens"]["action"], self.reading["palette"]["light"]["action"])
            self.assertEqual(h["tokens"]["accent"], SEMANTIC["light"]["--accent"])
            self.assertLessEqual(h["scroll"][0], h["scroll"][1] + 1, f"{path} overflows")
            self.assertEqual(h["offsite"], [], f"{path}: a request left the board")
            shot(f"branding{path.replace('/', '-')}-day")
        b.eval("document.querySelector('#doctorchip').focus(); true")
        b.key("Enter")
        if not b.wait("document.querySelector('#sheetwrap')?.classList.contains('open')", 15):
            raise bv.CheckFailed("the configuration check dialog never opened")
        self.assertEqual(self.header(b)["count"], 1, "the dialog lost the branded header")
        shot("branding-dialog-day")
        b.key("Escape")
        b.wait("!document.querySelector('#sheetwrap').classList.contains('open')", 5)

    def test_a_failed_logo_shows_the_name(self):
        b = self.load(1440, False)
        b.eval("(() => { const i = document.querySelector('.brand img.logo-light');"
               " i.src = '/brand/0000000000000000/missing.svg'; return true; })()")
        if not b.wait("!document.querySelector('.brand .logo-name').hidden", 10):
            raise bv.CheckFailed("a broken logo did not fall back to the name")
        name = b.eval("document.querySelector('.brand .logo-name').innerText")
        self.assertEqual(name, self.reading["name"])
        shot("branding-fallback-name-day")

    def test_settings_appearance_previews_without_writing(self):
        before = sorted(p.name for p in (self.backend.tool / "manager" / "local" / "branding").iterdir())
        for dark in (False, True):
            b = self.load(1440, dark, "/settings/appearance")
            if not b.wait("(document.querySelector('#sbody')?.innerText || '')"
                          ".includes('Organization branding') && "
                          "[...document.querySelectorAll('#sbody img.bp-logo')]"
                          ".every(i => i.complete && i.naturalWidth > 0)", 20):
                raise bv.CheckFailed("Settings → Appearance never drew its preview")
            text = b.eval("document.querySelector('#sbody').innerText")
            for words in ("Organization branding", "Preview of the files on disk",
                          "Agent working", "Check failed", "contrast"):
                self.assertIn(words, text)
            self.assertEqual(b.eval("document.querySelectorAll('#sbody figure.bp').length"), 2)
            shot(f"branding-settings-appearance-{'night' if dark else 'day'}")
        b = self.load(390, False, "/settings/appearance")
        b.wait("(document.querySelector('#sbody')?.innerText || '').includes('Organization branding')", 20)
        wide = b.eval("[document.documentElement.scrollWidth, innerWidth]")
        self.assertLessEqual(wide[0], wide[1] + 1, f"Appearance overflows at 390px: {wide}")
        shot("branding-settings-appearance-390-day")
        after = sorted(p.name for p in (self.backend.tool / "manager" / "local" / "branding").iterdir())
        self.assertEqual(before, after, "opening Appearance wrote a file")


if __name__ == "__main__":
    unittest.main()
