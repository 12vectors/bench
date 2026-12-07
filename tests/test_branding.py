"""Organization branding (task 211): a logo and one colour, owned by the
installation's own repository.

Held here: the manifest and its refusals; the safe image pipeline (raster
sniffing and dimensions, the strict SVG subset re-serialised, traversal,
links, sizes and proportions); the derived palette and its contrast checks
in both modes, kept apart from the semantic state colours; the page's
brand slot and the content-addressed `/brand/` route on a live board,
including that a change on disk is shown as pending and never mixed into
the page until a restart; the local git reading of who owns the files;
and the journeys a team takes — clone and pull reproduce the same theme,
an update keeps it, vendored and external layouts each resolve their own
directory.

    python3 -m unittest tests.test_branding -v
"""

from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
import zlib
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
CORE = REPO / "manager" / "core"
sys.path.insert(0, str(CORE))

import branding  # noqa: E402
import config  # noqa: E402

from tests import pagesource  # noqa: E402
from tests.test_settings_security import Board  # noqa: E402

EXAMPLE = CORE / "branding.example"

LOGO = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 30">'
        '<title>Acme</title><rect x="0" y="0" width="30" height="30" '
        'rx="6" fill="#123456"/><path d="M40 5H110V25H40Z" fill="#222"/></svg>')


def png(width: int, height: int) -> bytes:
    """A real, minimal PNG of the given size."""
    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))
    raw = b"".join(b"\x00" + b"\x00\x00\x00" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def git(cwd, *args):
    done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True,
                          text=True)
    if done.returncode:
        raise AssertionError(f"git {args}: {done.stderr}")
    return done.stdout.strip()


def commit(repo, message="commit"):
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@example.com", "-c", "user.name=tester",
        "commit", "-q", "-m", message)


class Dir(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bench-branding-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.dir = self.tmp / "branding"
        self.dir.mkdir()

    def write(self, doc, **files):
        (self.dir / "branding.json").write_text(
            doc if isinstance(doc, str) else json.dumps(doc), encoding="utf-8")
        for name, body in files.items():
            name = name.replace("_", "-").replace("-svg", ".svg").replace("-png", ".png")
            (self.dir / name).write_bytes(body if isinstance(body, bytes)
                                          else body.encode("utf-8"))

    def doc(self, **over):
        doc = {"v": 1, "name": "Acme", "color": "#2f5d9e",
               "logo": {"light": "logo.svg"}}
        doc.update(over)
        return doc

    def resolve(self):
        return branding.resolve(self.dir)


class TheManifest(Dir):
    def test_no_directory_or_manifest_is_bench_itself(self):
        self.assertEqual(branding.resolve(self.tmp / "none")["state"], "default")
        reading = self.resolve()
        self.assertEqual(reading["state"], "default")
        self.assertFalse(reading["active"])
        self.assertEqual(reading["problems"], [])

    def test_a_valid_manifest_is_active(self):
        self.write(self.doc(), **{"logo_svg": LOGO})
        reading = self.resolve()
        self.assertEqual(reading["state"], "active", reading["problems"])
        self.assertEqual(reading["name"], "Acme")
        self.assertEqual(reading["label"], "Acme")
        self.assertRegex(reading["revision"], r"^[0-9a-f]{16}$")
        self.assertEqual(reading["logo"]["light"]["ratio"], 4.0)
        self.assertTrue(reading["darkFallback"])

    def test_disabled_turns_it_off_without_deleting(self):
        self.write(self.doc(enabled=False), **{"logo_svg": LOGO})
        reading = self.resolve()
        self.assertEqual(reading["state"], "disabled")
        self.assertFalse(reading["active"])

    def test_broken_json_falls_back_whole(self):
        self.write("{not json")
        reading = self.resolve()
        self.assertEqual(reading["state"], "invalid")
        self.assertFalse(reading["active"])
        self.assertIn("does not parse", reading["problems"][0])

    def test_a_colour_must_be_six_hex_digits(self):
        for colour in ("blue", "#abc", "#12345g", 12, "#2f5d9e; x"):
            self.write(self.doc(color=colour), **{"logo_svg": LOGO})
            reading = self.resolve()
            self.assertFalse(reading["active"], colour)
            self.assertTrue(any("#rrggbb" in p for p in reading["problems"]))

    def test_another_version_is_refused(self):
        self.write(self.doc(v=2))
        self.assertEqual(self.resolve()["state"], "invalid")

    def test_unknown_keys_are_named_comments_are_not(self):
        self.write(self.doc(_note="fine", css="a{}"), **{"logo_svg": LOGO})
        reading = self.resolve()
        self.assertEqual(reading["state"], "partial")
        self.assertTrue(any("css" in p for p in reading["problems"]))
        self.assertFalse(any("_note" in p for p in reading["problems"]))

    def test_a_name_cannot_carry_markup_or_controls(self):
        for name in ("<b>x</b>", "a‮b", "", "x" * 61):
            self.write(self.doc(name=name), **{"logo_svg": LOGO})
            self.assertFalse(self.resolve()["active"], name)

    def test_a_manifest_that_is_a_link_is_not_followed(self):
        target = self.tmp / "elsewhere.json"
        target.write_text(json.dumps(self.doc()))
        os.symlink(target, self.dir / "branding.json")
        self.assertEqual(self.resolve()["state"], "invalid")

    def test_the_shipped_example_is_valid(self):
        reading = branding.resolve(EXAMPLE)
        self.assertEqual(reading["state"], "active", reading["problems"])
        self.assertEqual(sorted(reading["logo"]), ["dark", "light"])


class TheImages(Dir):
    def logo_problem(self, body, name="logo.svg"):
        (self.dir / name).write_bytes(body if isinstance(body, bytes)
                                      else body.encode("utf-8"))
        with self.assertRaises(branding.Problem) as caught:
            branding.read_image(self.dir, name)
        return str(caught.exception)

    def test_svg_is_reserialised_from_the_parsed_tree(self):
        (self.dir / "logo.svg").write_text(
            LOGO.replace("<title>", "<!-- c --><title>"), encoding="utf-8")
        image = branding.read_image(self.dir, "logo.svg")
        self.assertTrue(image["sanitized"])
        self.assertNotIn(b"<!--", image["body"])
        self.assertTrue(image["body"].startswith(b'<svg xmlns="http://www.w3.org/2000/svg"'))

    def test_active_or_external_svg_is_refused(self):
        cases = {
            "script": LOGO.replace("</svg>", "<script>alert(1)</script></svg>"),
            "handler": LOGO.replace("<rect ", '<rect onload="x()" '),
            "style attr": LOGO.replace("<rect ", '<rect style="fill:red" '),
            "style el": LOGO.replace("</svg>", "<style>*{}</style></svg>"),
            "href": LOGO.replace("<rect ", '<rect href="https://e.com" '),
            "xlink": LOGO.replace('<svg ', '<svg xmlns:xlink="http://www.w3.org/1999/xlink" ')
                         .replace("<rect ", '<rect xlink:href="#a" '),
            "image": LOGO.replace("</svg>", '<image width="1" height="1"/></svg>'),
            "use": LOGO.replace("</svg>", '<use/></svg>'),
            "text": LOGO.replace("</svg>", "<text>Acme</text></svg>"),
            "foreign": LOGO.replace("</svg>", "<foreignObject/></svg>"),
            "external url": LOGO.replace('fill="#123456"', 'fill="url(https://e.com/x)"'),
            "doctype": '<!DOCTYPE svg [<!ENTITY x "y">]>' + LOGO,
            "not svg": "<html/>",
            "no size": LOGO.replace(' viewBox="0 0 120 30"', ""),
        }
        for why, body in cases.items():
            with self.subTest(why):
                self.logo_problem(body)

    def test_a_local_gradient_reference_is_allowed(self):
        body = LOGO.replace("<title>Acme</title>",
                            '<defs><linearGradient id="g"><stop offset="0" '
                            'stop-color="#fff"/></linearGradient></defs>'
                            ).replace('fill="#123456"', 'fill="url(#g)"')
        (self.dir / "logo.svg").write_text(body)
        self.assertIn(b"url(#g)", branding.read_image(self.dir, "logo.svg")["body"])

    def test_raster_is_checked_by_its_bytes(self):
        (self.dir / "logo.png").write_bytes(png(160, 40))
        image = branding.read_image(self.dir, "logo.png")
        self.assertEqual((image["width"], image["height"]), (160, 40))
        self.assertIn("not the PNG", self.logo_problem(b"GIF89a" + b"\0" * 40, "x.png"))

    def test_sizes_and_proportions_are_bounded(self):
        self.assertIn("pixels", self.logo_problem(png(8, 8), "s.png"))
        self.assertIn("wide", self.logo_problem(png(1300, 40), "w.png"))
        self.assertIn("KiB", self.logo_problem(b"\x89PNG\r\n\x1a\n" + b"0" * (300 * 1024), "b.png"))

    def test_names_cannot_leave_the_directory(self):
        outside = self.tmp / "evil.svg"
        outside.write_text(LOGO)
        for name in ("../evil.svg", "/etc/passwd", ".hidden.svg", "a/b.svg",
                     "logo.gif", "logo"):
            with self.subTest(name), self.assertRaises(branding.Problem):
                branding.read_image(self.dir, name)
        os.symlink(outside, self.dir / "link.svg")
        with self.assertRaises(branding.Problem) as caught:
            branding.read_image(self.dir, "link.svg")
        self.assertIn("link", str(caught.exception))

    def test_a_broken_logo_keeps_the_name_and_colour(self):
        self.write(self.doc(logo={"light": "missing.svg", "label": "Acme home"}))
        reading = self.resolve()
        self.assertTrue(reading["active"])
        self.assertEqual(reading["state"], "partial")
        self.assertEqual(reading["logo"], {})
        self.assertTrue(any("missing" in p for p in reading["problems"]))
        branding_html = branding.header_html(reading)
        self.assertIn('<span class="logo-name">Acme</span>', branding_html)
        self.assertNotIn("<img", branding_html)


class ThePalette(unittest.TestCase):
    COLOURS = ("#2f5d9e", "#ffd400", "#ffffff", "#000000", "#1b2a4a",
               "#e4002b", "#00a651", "#7f7f7f", "#56c2d8")

    def test_every_colour_meets_aa_in_both_modes(self):
        for colour in self.COLOURS:
            for mode in ("light", "dark"):
                with self.subTest(colour=colour, mode=mode):
                    p = branding.derive(colour, mode)
                    self.assertTrue(p["ok"], p["checks"])
                    for ground in branding.SURFACES[mode].values():
                        self.assertGreaterEqual(branding.contrast(p["action"], ground), 4.5)
                    self.assertGreaterEqual(branding.contrast(p["onAction"], p["action"]), 4.5)
                    self.assertGreaterEqual(branding.contrast(p["onAction"], p["hover"]), 4.5)

    def test_an_adjustment_is_said_not_hidden(self):
        p = branding.derive("#ffd400", "light")
        self.assertTrue(p["adjusted"])
        self.assertIn("#ffd400", p["adjustment"])
        self.assertNotEqual(p["action"], "#ffd400")
        unchanged = branding.derive("#1b2a4a", "light")
        self.assertFalse(unchanged["adjusted"])

    def test_a_colour_near_a_state_colour_is_noted(self):
        self.assertIn("alarm", branding.derive("#e08a63", "dark")["nearSemantic"])

    def test_the_stylesheet_touches_interaction_tokens_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(EXAMPLE, Path(tmp) / "b")
            reading = branding.resolve(Path(tmp) / "b")
        css = branding.stylesheet(reading).decode()
        for token in ("--action:", "--on-action:", "--focus:", "--select-bg:",
                      "--s-primary:"):
            self.assertIn(token, css)
        for semantic in ("--accent:", "--calm:", "--alarm:", "--idle:",
                         "--attention:", "--text:", "--sans", "--radius",
                         "--s-state:"):
            self.assertNotIn(semantic, css)

    def test_state_words_and_busy_never_ride_a_brand_token(self):
        """A brand colour must not draw a state: Settings' state words and
        every busy control read Bench's own tokens, never the interaction
        tokens branding replaces."""
        sheet = (CORE / "web" / "board.css").read_text()
        brand = ("--action", "--s-primary", "--focus", "--select-", "--brand")
        checked = 0
        for chunk in sheet.split("}"):
            if "{" not in chunk:
                continue
            selector, body = chunk.rsplit("{", 1)
            sel = " ".join(selector.split())
            if not (".sw." in sel or ".busy" in sel):
                continue
            checked += 1
            for token in brand:
                self.assertNotIn(f"var({token}", body, f"{sel} uses {token}")
        self.assertGreater(checked, 5)
        css = branding.stylesheet(self.example_reading()).decode()
        self.assertIn("--s-primary-hover:", css)

    def example_reading(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(EXAMPLE, Path(tmp) / "b")
            return branding.resolve(Path(tmp) / "b")

    def test_primary_hover_uses_the_derived_hover(self):
        sheet = (CORE / "web" / "board.css").read_text()
        self.assertIn(".o-btn.primary:hover{background:var(--action-hover)", sheet)
        self.assertIn(".b-btn.b-primary:hover{background:var(--action-hover)", sheet)
        self.assertIn("#view-settings .sb.primary:hover{background:var(--s-primary-hover)", sheet)

    def test_tint_is_dropped_when_it_would_lower_contrast(self):
        for mode in ("light", "dark"):
            t = branding.tint("#2f5d9e", mode)
            self.assertTrue(t["ok"])
            self.assertNotEqual(t["canvas"], branding.SURFACES[mode]["canvas"])


class ThePage(Dir):
    def booted(self, reading):
        patcher = mock.patch.object(branding, "_BOOTED", reading)
        patcher.start()
        self.addCleanup(patcher.stop)

    def html(self):
        return pagesource.shell().encode("utf-8")

    def test_unbranded_page_is_bench_itself(self):
        self.booted(self.resolve())
        out = branding.render_page(self.html())
        self.assertIn(b'<svg class="mark"', out)
        self.assertNotIn(b'href="/brand/', out)
        self.assertNotIn(b'src="/brand/', out)
        self.assertEqual(out, self.html(), "an unbranded page is the shell, byte for byte")

    def test_branded_page_replaces_only_the_slot(self):
        self.write(self.doc(name="A & B"), **{"logo_svg": LOGO})
        reading = self.resolve()
        self.booted(reading)
        out = branding.render_page(self.html()).decode()
        rev = reading["revision"]
        self.assertIn(f'href="/brand/{rev}/brand.css"', out)
        self.assertIn(f'src="/brand/{rev}/logo-light.svg"', out)
        self.assertNotIn('<svg class="mark"', out)
        self.assertNotIn("<rect", out.split("<header>")[1].split("</header>")[0],
                         "logo markup must never be inlined into the page")
        self.assertIn("A &amp; B", out)
        self.assertIn('id="root"', out)
        self.assertIn("bench</b>", out)
        self.assertIn('id="views"', out)

    def test_lookup_serves_only_named_revisions(self):
        self.write(self.doc(), **{"logo_svg": LOGO})
        reading = self.resolve()
        self.booted(reading)
        rev = reading["revision"]
        body, kind = branding.lookup(rev, "brand.css")
        self.assertEqual(kind, "text/css; charset=utf-8")
        self.assertEqual(branding.lookup(rev, "logo-light.svg")[1], "image/svg+xml")
        self.assertIsNone(branding.lookup(rev, "../branding.json"))
        self.assertIsNone(branding.lookup("0" * 16, "brand.css"))
        self.assertIsNone(branding.lookup("nothex", "brand.css"))


class Ownership(Dir):
    def test_outside_a_repository_is_said(self):
        own = branding.ownership(self.dir)
        self.assertEqual(own["state"], "not-in-repository")
        self.assertTrue(own["warnings"])

    def test_committed_modified_untracked(self):
        git(self.tmp, "init", "-q", "-b", "main")
        self.write(self.doc(), **{"logo_svg": LOGO})
        self.assertEqual(branding.ownership(self.dir)["state"], "untracked")
        commit(self.tmp)
        own = branding.ownership(self.dir)
        self.assertEqual(own["state"], "committed")
        self.assertEqual(own["relative"], "branding")
        self.assertEqual(own["branch"], "main")
        (self.dir / "logo.svg").write_text(LOGO.replace("#222", "#333"))
        self.assertEqual(branding.ownership(self.dir)["state"], "modified")

    def test_reading_writes_nothing(self):
        git(self.tmp, "init", "-q", "-b", "main")
        self.write(self.doc(), **{"logo_svg": LOGO})
        commit(self.tmp)
        before = git(self.tmp, "status", "--porcelain")
        head = git(self.tmp, "rev-parse", "HEAD")
        branding.resolve(self.dir)
        branding.ownership(self.dir)
        self.assertEqual(git(self.tmp, "status", "--porcelain"), before)
        self.assertEqual(git(self.tmp, "rev-parse", "HEAD"), head)


class Journeys(unittest.TestCase):
    """Clone, pull and update reproduce one theme, in each layout."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bench-branding-journey-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def theme(self, where: Path):
        where.mkdir(parents=True, exist_ok=True)
        for f in EXAMPLE.iterdir():
            shutil.copy(f, where / f.name)

    def test_vendored_install_clone_reproduces_the_theme(self):
        app = self.tmp / "app"
        app.mkdir()
        git(app, "init", "-q", "-b", "main")
        branding_dir = app / ".task-manager" / "manager" / "local" / "branding"
        self.theme(branding_dir)
        commit(app, "branding")
        first = branding.resolve(branding_dir)
        clone = self.tmp / "clone"
        subprocess.run(["git", "clone", "-q", str(app), str(clone)], check=True)
        second = branding.resolve(clone / ".task-manager" / "manager" / "local" / "branding")
        self.assertEqual(first["revision"], second["revision"])
        self.assertEqual(first["state"], "active")
        own = branding.ownership(clone / ".task-manager" / "manager" / "local" / "branding")
        self.assertEqual(own["state"], "committed")
        # a later change, committed and pulled, is the new single theme
        doc = json.loads((branding_dir / "branding.json").read_text())
        doc["color"] = "#7a1f5c"
        (branding_dir / "branding.json").write_text(json.dumps(doc))
        commit(app, "recolour")
        git(clone, "pull", "-q")
        third = branding.resolve(clone / ".task-manager" / "manager" / "local" / "branding")
        self.assertEqual(third["color"], "#7a1f5c")
        self.assertNotEqual(third["revision"], first["revision"])

    def test_external_install_reads_a_configuration_checkout(self):
        config_repo = self.tmp / "bench-config"
        config_repo.mkdir()
        git(config_repo, "init", "-q", "-b", "main")
        self.theme(config_repo / "branding")
        commit(config_repo, "branding")
        with mock.patch.dict(config._ENV, {"BOARD_BRANDING_DIR": str(config_repo / "branding")}):
            self.assertEqual(branding.directory(), config_repo / "branding")
            self.assertEqual(branding.source(), "BOARD_BRANDING_DIR")
            reading = branding.resolve()
            own = branding.ownership()
        self.assertEqual(reading["state"], "active")
        self.assertEqual(own["state"], "committed")
        self.assertEqual(Path(own["repository"]).resolve(), config_repo.resolve())
        # a relative value is read against the tool's root
        with mock.patch.dict(config._ENV, {"BOARD_BRANDING_DIR": "conf/branding"}):
            self.assertEqual(branding.directory(), config.TM_ROOT / "conf" / "branding")

    def test_default_is_the_project_owned_local_directory(self):
        with mock.patch.dict(config._ENV, {"BOARD_BRANDING_DIR": ""}):
            self.assertEqual(branding.directory(), config.LOCAL / "branding")

    def test_an_update_never_ships_or_replaces_local_branding(self):
        entries = [line.split(None, 1) for line in
                   (CORE / "release-manifest").read_text().splitlines()
                   if line and not line.startswith("#")]
        for kind, path in entries:
            self.assertFalse(path.startswith("manager/local/branding"), path)
            if path.startswith("manager/local"):
                self.assertEqual(kind, "keep", path)
        self.assertIn(["tree", "manager/core"], entries)
        update = (REPO / "update.sh").read_text()
        self.assertNotIn("manager/local/branding", update)

    def test_self_hosted_install_clone_reproduces_the_theme(self):
        # the tool directory is the top of its own repository
        tool = self.tmp / "bench"
        tool.mkdir()
        git(tool, "init", "-q", "-b", "main")
        branding_dir = tool / "manager" / "local" / "branding"
        self.theme(branding_dir)
        commit(tool, "branding")
        clone = self.tmp / "clone"
        subprocess.run(["git", "clone", "-q", str(tool), str(clone)], check=True)
        cloned = clone / "manager" / "local" / "branding"
        self.assertEqual(branding.resolve(branding_dir)["revision"],
                         branding.resolve(cloned)["revision"])
        with mock.patch.object(config, "TM_ROOT", clone), \
                mock.patch.object(config, "REPO", clone), \
                mock.patch.object(config, "work_root", lambda: clone):
            own = branding.ownership(cloned)
        self.assertEqual(own["state"], "committed")
        self.assertIn("self-hosted", own["role"])
        self.assertTrue(any("BOARD_BRANDING_DIR" in w for w in own["warnings"]))

    def test_vendored_role_is_named(self):
        app = self.tmp / "app"
        tool = app / ".task-manager"
        branding_dir = tool / "manager" / "local" / "branding"
        app.mkdir()
        git(app, "init", "-q", "-b", "main")
        self.theme(branding_dir)
        commit(app, "branding")
        with mock.patch.object(config, "TM_ROOT", tool), \
                mock.patch.object(config, "REPO", app), \
                mock.patch.object(config, "work_root", lambda: tool):
            own = branding.ownership(branding_dir)
        self.assertEqual(own["role"], "installation (vendored in the application)")

    def test_reinstall_and_core_replacement_keep_the_theme(self):
        """install.py run twice over a themed vendored install, then the
        update's step — manager/core replaced wholesale — leave the theme's
        bytes and its revision exactly as they were."""
        from tests import test_install_first_boot as host_kit
        tm = host_kit.make_host(self.tmp)
        branding_dir = tm / "manager" / "local" / "branding"
        self.theme(branding_dir)
        before = {f.name: f.read_bytes() for f in branding_dir.iterdir()}
        revision = branding.resolve(branding_dir)["revision"]
        for _ in range(2):
            run = host_kit.run_install(tm)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        shutil.rmtree(tm / "manager" / "core")
        shutil.copytree(CORE, tm / "manager" / "core",
                        ignore=shutil.ignore_patterns("__pycache__"))
        after = {f.name: f.read_bytes() for f in branding_dir.iterdir()}
        self.assertEqual(before, after)
        self.assertEqual(branding.resolve(branding_dir)["revision"], revision)

    def test_state_directory_is_refused(self):
        with mock.patch.object(config, "STATE", self.tmp / "state"):
            where = self.tmp / "state" / "branding"
            self.theme(where)
            self.assertEqual(branding.resolve(where)["state"], "invalid")


def fetch(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


class LiveBoard(unittest.TestCase):
    def test_an_unbranded_board_serves_bench_itself(self):
        board = Board(self)
        status, _, page = fetch(board.url + "/board")
        self.assertEqual(status, 200)
        self.assertIn(b'<svg class="mark"', page)
        self.assertNotIn(b'href="/brand/', page)
        status, data = board.get("/api/branding")
        self.assertEqual(status, 200)
        self.assertEqual(data["branding"]["served"]["state"], "default")
        self.assertFalse(data["branding"]["differs"])

    def test_a_branded_board_and_a_pending_change(self):
        def prepare(b):
            target = b.tool / "manager" / "local" / "branding"
            shutil.copytree(EXAMPLE, target)
        board = Board(self, prepare=prepare)
        status, _, page = fetch(board.url + "/board")
        self.assertEqual(status, 200)
        _, data = board.get("/api/branding")
        served = data["branding"]["served"]
        rev = served["revision"]
        self.assertEqual(served["state"], "active")
        self.assertIn(f"/brand/{rev}/brand.css".encode(), page)
        self.assertIn(b'class="logo logo-dark"', page)
        status, headers, css = fetch(f"{board.url}/brand/{rev}/brand.css")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertIn("immutable", headers.get("Cache-Control", ""))
        self.assertIn(b"--action:", css)
        status, headers, logo = fetch(f"{board.url}/brand/{rev}/logo-light.svg")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "image/svg+xml")
        self.assertIn("sandbox", headers.get("Content-Security-Policy", ""))
        self.assertNotIn(b"<!--", logo)
        self.assertEqual(fetch(f"{board.url}/brand/{rev}/branding.json")[0], 404)
        # Settings reads the same reading
        _, page_data = board.get("/api/settings")
        self.assertEqual(page_data["settings"]["appearance"]["served"]["revision"], rev)
        # change the files on disk: pending, never mixed into the page
        manifest = board.tool / "manager" / "local" / "branding" / "branding.json"
        doc = json.loads(manifest.read_text())
        doc["color"] = "#7a1f5c"
        manifest.write_text(json.dumps(doc))
        _, data = board.get("/api/branding")
        self.assertTrue(data["branding"]["differs"])
        self.assertEqual(data["branding"]["served"]["revision"], rev)
        new = data["branding"]["disk"]["revision"]
        self.assertNotEqual(new, rev)
        _, _, page = fetch(board.url + "/board")
        self.assertIn(f"/brand/{rev}/brand.css".encode(), page)
        self.assertNotIn(new.encode(), page)
        # the preview revision is servable on its own, by name
        status, _, preview = fetch(f"{board.url}/brand/{new}/brand.css")
        self.assertEqual(status, 200)
        self.assertNotEqual(preview, css)
        status, _, old = fetch(f"{board.url}/brand/{rev}/brand.css")
        self.assertEqual((status, old), (200, css))

    def test_a_broken_branding_never_stops_the_board(self):
        def prepare(b):
            target = b.tool / "manager" / "local" / "branding"
            target.mkdir(parents=True)
            (target / "branding.json").write_text("{broken")
        board = Board(self, prepare=prepare)
        status, _, page = fetch(board.url + "/board")
        self.assertEqual(status, 200)
        self.assertIn(b'<svg class="mark"', page)
        _, data = board.get("/api/branding")
        self.assertEqual(data["branding"]["served"]["state"], "invalid")
        self.assertTrue(data["branding"]["served"]["problems"])


if __name__ == "__main__":
    unittest.main()
