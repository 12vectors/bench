"""Settings → MCP services, through the real page and a real gateway.

A disposable backend of this case's own, with the MCP gateway's runtime
(the one `board.py --mcp-install` built, linked in; the case is skipped
without it), an in-memory token store and two fixture services: an OAuth
2.1 service with its own authorization server, and a stdio program. The
case drives the page's own controls:

- **+ Add a service at a URL**: discover, save, sign in (the sign-in page's
  redirect followed back to the board's own callback), its tools listed,
  approved, roles chosen, saved and enabled — armed, then fired;
- **+ Add a program (stdio)**: the program, its environment and a secret,
  refused until it is acknowledged to run on this machine, then saved and
  its tools listed by starting it once;
- **drift**: the service changes a tool upstream; listing its tools marks
  the row *Tools changed* with **Review tools**;
- **the launch check**: a card's ⚿ names the services a launch would get;
- **narrow and both themes**: nothing overflows at 390px; screenshots.
"""

import json
import os
import shutil
import socket
import subprocess
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import benchverify as bv

S = bv.SESSION
REPO = Path(__file__).resolve().parents[2]
SERVERS = REPO / "tests" / "fixtures" / "mcp" / "servers.py"
CARD = "03-measure-the-board-layout.md"
DIALOG = "#sheetwrap [role=dialog]"


def setUpModule():
    if not S.get("browser"):
        raise bv.SetupError("run these through verify/browser, which provides the "
                            "browser and the disposable backend")


def runtime() -> Path | None:
    found = os.environ.get("BENCH_MCP_TEST_PYTHON")
    python = Path(found) if found else REPO / "manager" / "local" / "state" / "mcp" / \
        "runtime" / "bin" / "python"
    return python if python.is_file() else None


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def shot(name: str):
    path = S["shots"] / f"{name}.png"
    S["browser"].screenshot(path)
    S["required"].append(path)
    return path


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Mcp(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        python = runtime()
        if python is None:
            raise unittest.SkipTest("no MCP gateway runtime here (board.py --mcp-install, "
                                    "or BENCH_MCP_TEST_PYTHON)")
        cls.python = python
        shared = S["backend"]
        base = shared.base.parent / "mcp-services-fixture"
        shutil.rmtree(base, ignore_errors=True)
        env = dict(shared.env)
        env.update({"BOARD_MCP_PORT": str(free_port()),
                    "BENCH_MCP_STORE": "memory-for-tests"})
        cls.backend = bv.Backend(shared.tool, base, env, shared.python)
        # the runtime this checkout built, linked in (the lock is the same)
        state = cls.backend.tool / "manager" / "local" / "state" / "mcp"
        state.mkdir(parents=True)
        (state / "runtime").symlink_to(python.parent.parent)
        cls.svc_port = free_port()
        cls.svc_log = open(base / "service.log", "wb")
        cls.svc = subprocess.Popen([str(python), "-I", str(SERVERS), "oauth",
                                    str(cls.svc_port)], stdout=subprocess.DEVNULL,
                                   stderr=cls.svc_log)
        deadline = time.time() + 20
        while time.time() < deadline:
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", cls.svc_port)) == 0:
                    break
            time.sleep(0.1)
        cls.backend.start()
        cls.origin = S["browser"].origin

    @classmethod
    def tearDownClass(cls):
        b = S["browser"]
        try:
            b.eval("localStorage.removeItem('bench-theme')")
        except (bv.CheckFailed, bv.SetupError):
            pass
        b.origin = cls.origin
        try:
            cls.backend.stop()
        finally:
            # the gateway outlives a board on purpose; this one is ours
            state = cls.backend.tool / "manager" / "local" / "state" / "mcp"
            try:
                pid = json.loads((state / "daemon.json").read_text()).get("pid")
                if pid:
                    os.kill(int(pid), 15)
            except (OSError, ValueError):
                pass
            cls.svc.terminate()
            cls.svc_log.close()
            shutil.rmtree(cls.backend.base, ignore_errors=True)

    # ── helpers ──

    def page(self, width=1280, height=900, dark=True):
        b = S["browser"]
        b.origin = self.backend.url
        b.viewport(width, height)
        b.goto("/settings/mcp")
        if not b.wait("!!document.querySelector('[data-mcpact=\"add\"]')", 20):
            raise bv.CheckFailed("Settings → MCP services never drew: " + self.text(b)[:800])
        b.eval(f"S.dark = {str(dark).lower()}; applyTheme(); true")
        return b

    def text(self, b, sel="#sbody"):
        return b.eval(f"document.querySelector({json.dumps(sel)})?.innerText || ''")

    def wait_text(self, b, words, sel="#sbody", timeout=30):
        cond = " && ".join(f"(document.querySelector({json.dumps(sel)})?.innerText || '')"
                           f".includes({json.dumps(w)})" for w in words)
        if not b.wait(cond, timeout):
            raise bv.CheckFailed(f"never showed {words}: {self.text(b, sel)[:1500]}")

    def type(self, b, sel, value):
        if not b.eval(f"(() => {{ const f = document.querySelector({json.dumps(sel)});"
                      f" if (!f) return false; f.focus(); f.value = {json.dumps(value)};"
                      " f.dispatchEvent(new Event('input', {bubbles: true})); return true; })()"):
            raise bv.CheckFailed(f"no field {sel}: {self.text(b)[:800]}")

    def approve_tools_and_roles(self, b, name, roles=("coding", "reviewer"), reads=()):
        detail = f'[data-mcpdetail="{name}"]'
        if not b.wait(f"document.querySelectorAll('{detail} [data-mcptool]').length > 0", 30):
            raise bv.CheckFailed(f"{name}'s tools were never listed: " + self.text(b)[:1200])
        b.eval(f"document.querySelectorAll('{detail} [data-mcptool]:not(:disabled)')"
               ".forEach(x => { x.checked = true; x.dispatchEvent(new Event('change', {bubbles: true})); }); true")
        for tool in reads:      # the operator's decision that a tool only reads
            b.eval(f"(() => {{ const s = document.querySelector('{detail} [data-mcpeffect=\"{tool}\"]');"
                   " s.value = 'read'; s.dispatchEvent(new Event('change', {bubbles: true})); })()")
        for role in roles:
            b.eval(f"(() => {{ const x = document.querySelector('{detail} [data-mcprole=\"{role}\"]');"
                   " x.checked = true; x.dispatchEvent(new Event('change', {bubbles: true})); })()")
        sel = f'{detail} [data-mcpact="save"]'
        b.click(sel)
        if not b.wait(f"(document.querySelector('{sel}')?.innerText || '').includes('Confirm')", 5):
            raise bv.CheckFailed("Save did not arm")
        b.click(sel)
        if not b.wait("!document.querySelector('[data-mcpact=\"save\"].armed')", 15):
            raise bv.CheckFailed("Save did not fire")

    def open_and_list(self, b, name, again=False):
        detail = f'[data-mcpdetail="{name}"]'
        if not b.wait(f"!!document.querySelector('{detail}')", 5):
            b.click(f'[data-mcpact="open"][data-mcpname="{name}"]')
            if not b.wait(f"!!document.querySelector('{detail}')", 10):
                raise bv.CheckFailed(f"{name} did not open: " + self.text(b)[:800])
        if again or not b.wait(f"document.querySelectorAll('{detail} [data-mcptool]').length > 0", 10):
            b.click(f'{detail} [data-mcpact="inspect"]')

    def enable(self, b, name):
        sel = f'[data-mcpact="enable"][data-mcpname="{name}"]'
        b.click(sel)
        if not b.wait(f"(document.querySelector('{sel}')?.innerText || '').includes('Confirm')", 5):
            raise bv.CheckFailed("Enable did not arm")
        b.click(sel)
        if not b.wait(f"document.querySelector('{sel}')?.getAttribute('aria-checked') === 'true'", 20):
            raise bv.CheckFailed(f"{name} was not enabled: " + self.text(b)[:800])

    def registry(self) -> dict:
        code, body = self.backend.get("/api/mcp")
        self.assertEqual(code, 200)
        return {s["name"]: s for s in json.loads(body)["mcp"]["services"]}

    def no_overflow(self, b, where):
        wide = b.eval("[document.documentElement.scrollWidth, innerWidth]")
        self.assertLessEqual(wide[0], wide[1] + 1, f"{where}: the page overflows {wide}")

    # ── the journey ──

    def test_1_a_service_at_a_url_is_discovered_signed_in_scoped_and_enabled(self):
        b = self.page()
        self.wait_text(b, ["Gateway runtime", "Installed and current"])
        b.click('[data-mcpact="add"]')
        self.type(b, "#mcp-add-name", "notes")
        self.type(b, "#mcp-add-url", f"http://127.0.0.1:{self.svc_port}/mcp")
        b.click('[data-mcpact="discover"]')
        self.wait_text(b, ["OAuth 2.1", "Automatic (dynamic client registration)", "Scopes to ask for"])
        shot("mcp-add-discovered-night")
        # every answer discovery gave can be changed: choosing a client
        # registered in advance asks for its id, method and secret, and shows
        # the redirect URI to register at the provider
        b.eval("(() => { const s = document.querySelector('#mcp-add-registration');"
               " s.value = 'pre-registered'; s.dispatchEvent(new Event('change', {bubbles: true})); })()")
        self.wait_text(b, ["Client id", "Client secret", "Redirect URI", "/settings/mcp/callback"])
        shot("mcp-add-pre-registered-night")
        b.eval("(() => { const s = document.querySelector('#mcp-add-registration');"
               " s.value = 'dynamic'; s.dispatchEvent(new Event('change', {bubbles: true})); })()")
        if not b.wait("!document.querySelector('#mcp-add-client-id')", 5):
            raise bv.CheckFailed("going back to automatic registration kept the client fields")
        # the sign-in tab is opened on the click; a browser that blocks it
        # gets a link to the sign-in page instead, which the case follows
        # as a person would, back to the board
        b.eval("window.open = () => null; true")
        b.click('[data-mcpact="add-save"]')
        link = "Array.from(document.querySelectorAll('a')).find(a => a.innerText.includes('Open the sign-in page'))"
        if not b.wait(f"!!{link}", 30):
            raise bv.CheckFailed("a blocked sign-in tab left no link: " + self.text(b)[:800])
        url = b.eval(f"{link}.href")
        opener = urllib.request.build_opener(_NoRedirect)
        try:
            opener.open(url, timeout=20)
            raise bv.CheckFailed("the authorization server did not redirect")
        except urllib.error.HTTPError as exc:
            location = exc.headers["Location"]
        parsed = urllib.parse.urlparse(location)
        self.assertEqual(parsed.path, "/settings/mcp/callback")
        b.goto(f"{parsed.path}?{parsed.query}")
        self.wait_text(b, ["OAuth — signed in"])
        # the board opens the service and lists its tools after sign-in
        self.open_and_list(b, "notes")
        # a new tool starts as Writes: the service's claim that it only
        # reads is shown, not trusted
        detail = '[data-mcpdetail="notes"]'
        if not b.wait(f"document.querySelectorAll('{detail} [data-mcptool]').length > 0", 30):
            raise bv.CheckFailed("the tools were never listed: " + self.text(b)[:1200])
        self.assertEqual(b.eval(f"document.querySelector('{detail} [data-mcpeffect=\"get_note\"]').value"),
                         "write")
        self.wait_text(b, ["The service says it only reads"])
        self.approve_tools_and_roles(b, "notes", reads=("get_note",))
        self.enable(b, "notes")
        svc = self.registry()["notes"]
        self.assertTrue(svc["enabled"])
        self.assertEqual(sorted(svc["roles"]), ["coding", "reviewer"])
        self.assertEqual(sorted(svc["tools"]), ["add_note", "get_note"])
        self.assertNotIn("access_token", json.dumps(self.registry()),
                         "no credential reaches the registry or the page")
        shot("mcp-service-enabled-night")

    def test_2_a_program_is_added_only_once_acknowledged(self):
        b = self.page(dark=False)
        b.click('[data-mcpact="add"]')
        b.click('[data-mcpkind="stdio"]')
        if not b.wait("!!document.querySelector('#mcp-add-command')", 5):
            raise bv.CheckFailed("choosing a program drew no command field")
        self.type(b, "#mcp-add-name", "local-notes")
        self.type(b, "#mcp-add-command", f"{self.python}\n-I\n{SERVERS}\nstdio")
        self.type(b, "#mcp-add-env", "LOG_LEVEL=info")
        self.type(b, "#mcp-add-secrets", "NOTES_TOKEN=s3cret-fixture")
        b.click('[data-mcpact="add-stdio"]')
        time.sleep(0.5)
        self.assertNotIn("local-notes", self.registry(),
                         "nothing is saved until it is acknowledged to run here")
        b.click("#mcp-add-ack")
        shot("mcp-add-stdio-daylight")
        b.click('[data-mcpact="add-stdio"]')
        self.approve_tools_and_roles(b, "local-notes", roles=("coding",),
                                     reads=("get_note", "env_keys", "pid"))
        svc = self.registry()["local-notes"]
        self.assertEqual(svc["transport"], "stdio")
        self.assertEqual(svc["env"], {"LOG_LEVEL": "info", "NOTES_TOKEN": {"secret": True}})
        self.assertNotIn("s3cret-fixture", json.dumps(self.registry()))
        self.wait_text(b, ["Program — secrets stored"])

    def test_3_a_tool_changed_upstream_is_flagged_for_review(self):
        b = self.page()
        urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:{self.svc_port}/flip", data=b"", method="POST"), timeout=10)
        self.open_and_list(b, "notes", again=True)
        self.wait_text(b, ["Changed since approved"])
        self.wait_text(b, ["Tools changed"])
        self.assertTrue(b.eval("!!document.querySelector('[data-mcpact=\"review\"][data-mcpname=\"notes\"]')"))
        shot("mcp-tools-changed-night")

    def test_4_the_launch_check_names_the_services(self):
        b = S["browser"]
        b.origin = self.backend.url
        b.viewport(1280, 900)
        b.goto("/board")
        sel = f'#board article.card[data-file="{CARD}"]'
        if not b.wait(f"!!document.querySelector('{sel}')", 15):
            raise bv.CheckFailed(f"{CARD} is not on the board")
        chip = f"{sel} .cardtools.open [data-profile]"
        for _ in range(4):
            if not b.eval(f"!!document.querySelector('{sel} .cardtools.open')"):
                b.click(f"{sel} [data-more]")
            if b.wait(f"!!document.querySelector('{chip}')", 3):
                break
        b.click(chip)
        if not b.wait(f"!!document.querySelector('{DIALOG} .mcpctx')", 30):
            raise bv.CheckFailed("the launch check names no MCP services: "
                                 + self.text(b, DIALOG)[:1200])
        b.eval(f"document.querySelector('{DIALOG} .mcpctx').scrollIntoView({{block: 'center'}}); true")
        row = self.text(b, f"{DIALOG} .mcpctx")
        self.assertIn("MCP services", row)
        self.assertIn("Coding agent", row)
        shot("mcp-launch-check-night")

    def test_6_a_declined_sign_in_changes_nothing(self):
        b = self.page()
        b.goto("/settings/mcp/callback?error=access_denied&state=nobody-waits")
        self.wait_text(b, ["Sign-in was not completed", "Nothing changed"])
        self.wait_text(b, ["OAuth — signed in"])   # notes is still signed in
        self.assertNotIn("error=", b.eval("location.href"), "no answer stays in the address")

    def test_7_a_card_can_require_a_service(self):
        # a card's Inputs say whether the run that would start is granted
        # the MCP tool it needs — read from the plan a launch freezes
        name = "41-read-the-notes.md"
        (self.backend.work / "tasks" / "to-do" / name).write_text(
            "# 41 — Read the notes\n\n**Status:** To Do\n**Priority:** Medium\n\n"
            "Answer from the notes.\n\n## Inputs and required tools\n\n"
            "- tool, required: mcp notes/add_note — the notes to answer from\n")
        b = S["browser"]
        b.origin = self.backend.url
        b.viewport(1280, 900)
        b.goto("/cards/41?tab=inputs")
        self.wait_text(b, ["mcp notes/add_note", "Available", "mcp__notes__add_note"], sel="body")
        shot("mcp-card-requirement-available-night")
        code, _ = self.backend.post("/api/mcp/enable", {
            "name": "notes", "enabled": False,
            "expected": json.loads(self.backend.get("/api/mcp")[1])["mcp"]["revision"]},
            headers={"X-Bench-Settings": "1"})
        self.assertEqual(code, 200)
        b.goto("/cards/41?tab=inputs")
        self.wait_text(b, ["Blocked", "the MCP service notes is disabled", "enable it"], sel="body")
        shot("mcp-card-requirement-blocked-night")
        self.backend.post("/api/mcp/enable", {
            "name": "notes", "enabled": True,
            "expected": json.loads(self.backend.get("/api/mcp")[1])["mcp"]["revision"]},
            headers={"X-Bench-Settings": "1"})

    def test_5_narrow_in_both_themes(self):
        for dark in (True, False):
            b = self.page(390, 844, dark=dark)
            self.wait_text(b, ["notes"])
            self.no_overflow(b, f"MCP services at 390px ({'night' if dark else 'daylight'})")
            shot(f"mcp-services-390-{'night' if dark else 'daylight'}")
