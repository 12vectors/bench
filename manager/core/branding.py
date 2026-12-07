"""Organization branding: a logo and one colour, owned by the installation.

A team may replace the header's Bench wordmark with its own logo and
adopt one primary colour for interaction (links, primary buttons, focus,
selection), and nothing else (task 211). Layout, typography, radii,
density, navigation and every *semantic* colour — an agent running
(`--accent`), settled (`--calm`), attention, alarm, idle — stay Bench's,
so a brand colour can never hide a blocker or a permission warning.

Where it lives. A small declarative manifest and its image files in one
directory, `manager/local/branding/` by default: project-owned, beside the
driver, the prompts and the commands, never replaced by an update and
never shipped by a release. `BOARD_BRANDING_DIR` in `manager/local/.env`
points elsewhere — a checkout of a separate configuration repository, for
an external installation whose tool directory is not a repository of the
team's own — and is the one machine-local pointer; the files it names are
the single authoritative theme. A relative value is read against the
tool's root.

    manager/local/branding/
    ├── branding.json        the manifest (version 1, below)
    ├── logo-light.svg       the logo drawn on light surfaces
    └── logo-dark.svg        optional: the logo drawn on dark surfaces

    {"v": 1, "name": "Example Co", "color": "#2f5d9e",
     "logo": {"light": "logo-light.svg", "dark": "logo-dark.svg",
              "label": "Example Co"}}

No manifest means Bench's own identity, exactly as before. `"enabled":
false` turns a manifest off without deleting it. Keys starting with `_`
are comments and are ignored; any other unknown key is refused.

What is checked, and how it fails. Every problem is named, and a problem
never stops the board: a manifest that does not parse, or a colour that
is not `#rrggbb`, falls back to Bench's identity whole; a logo that is
missing, too large, the wrong shape, reached through a link, outside the
directory or unsafe is dropped and the display name is drawn as text in
its place. Images are PNG, WebP or JPEG (checked by their bytes, with
their dimensions read from the header), or SVG in a strict subset —
shapes, paths, gradients, title — re-serialised by this module from the
parsed tree, so what is served is never the author's markup: no script,
style, `<image>`, `<use>`, `<text>`, `<foreignObject>`, event attribute,
`href`, external `url()` or DOCTYPE survives, because each is refused.
Logos are only ever drawn with `<img>`, which runs nothing, and served
with a sandboxing policy of their own.

The palette. The primary colour is used as given where it clears WCAG AA
(4.5:1 for text against every surface it is drawn on, 3:1 for focus) and
is otherwise darkened (Daylight) or lightened (Night) step by step until
it does; the reading says which, by how much, and why. Each mode's
on-brand ink, hover, focus, selection and the Settings primary are
derived from that one colour. An optional `"surfaces": "tinted"` mixes 5%
of it into the header's ground, kept only while every header text still
clears its contrast.

When it takes effect. Like the page's own assets (`assets.py`), the
branding a board serves is the snapshot it took at start: content-
addressed under `/brand/<revision>/…`, immutable, so a page never mixes
two revisions. Changing the files on disk is shown as a pending change
(`differs`) until the board restarts. The preview of what is on disk now
is served under its own revision, which the page asks for explicitly.

Reading is free: resolving, previewing and the git reading write nothing,
fetch nothing and launch nothing. Ownership is read with local git only —
which repository holds the directory, and whether its files are
committed, modified, untracked or ignored — and nothing here commits,
pushes or initializes a repository.

Stdlib only. Imports `config`, and `gitproc` for its hardened git reads.

    python3 manager/core/branding.py                 # check the branding in force
    python3 manager/core/branding.py --dir PATH      # check a directory
    python3 manager/core/branding.py --json          # the whole reading
"""

from __future__ import annotations

import colorsys
import hashlib
import json
import os
import re
import stat
import struct
import sys
import threading
import xml.etree.ElementTree as ET
from html import escape
from pathlib import Path, PurePosixPath

import config
import gitproc

VERSION = 1
MANIFEST = "branding.json"
MAX_MANIFEST = 16 * 1024
MAX_RASTER = 256 * 1024
MAX_SVG = 96 * 1024
MAX_SVG_ELEMENTS = 2000
MAX_SVG_DEPTH = 24
MIN_SIDE, MAX_WIDTH, MAX_HEIGHT = 16, 4096, 2048
# a header logo is a wordmark or a mark: wider than 1:2, narrower than 12:1
MIN_RATIO, MAX_RATIO = 0.5, 12.0
MAX_NAME = 60

TEXT_AA, UI_AA = 4.5, 3.0

# The ground each mode draws an interactive colour on: the board's
# surfaces (board.css) and the Settings view's own (its panels and page).
SURFACES = {
    "dark": {"canvas": "#112329", "bg": "#0c1a20", "surface": "#162c33",
             "raised": "#1e373f", "sunken": "#0a161b"},
    "light": {"canvas": "#eaf3f4", "bg": "#dde9ec", "surface": "#ffffff",
              "sunken": "#e2edef", "settings": "#edf2f5"},
}
# the ink a header carries, held to its contrast if the header is tinted
HEADER_INK = {"dark": {"text": ("#e9f3f3", TEXT_AA), "muted": ("#95afb4", TEXT_AA)},
              "light": {"text": ("#12323b", TEXT_AA), "muted": ("#4d6e77", TEXT_AA)}}
INKS = {"dark": ("#0a161b", "#ffffff"), "light": ("#ffffff", "#0a161b")}
# the semantic colours a brand must not be mistaken for (board.css)
SEMANTIC = {"dark": {"running": "#56c2d8", "settled": "#a6c96f",
                     "attention": "#e5b866", "alarm": "#e08a63"},
            "light": {"running": "#0d6e8c", "settled": "#5f7f33",
                      "attention": "#82510a", "alarm": "#b1543a"}}
# Bench's own interaction colours, what an unbranded board draws
DEFAULT_ACTION = {"dark": "#56c2d8", "light": "#0d6e8c"}

_HEX = re.compile(r"#[0-9a-fA-F]{6}\Z")
_FILE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,79}\Z")
_REV = re.compile(r"[0-9a-f]{16}\Z")
IMAGE_TYPES = {"png": "image/png", "webp": "image/webp",
               "jpeg": "image/jpeg", "svg": "image/svg+xml"}
SUFFIXES = {".png": "png", ".webp": "webp", ".jpg": "jpeg", ".jpeg": "jpeg",
            ".svg": "svg"}
# served with every logo: an SVG opened on its own runs nothing and
# loads nothing, and no type is ever sniffed
ASSET_POLICY = "default-src 'none'; style-src 'unsafe-inline'; sandbox"

DEFAULT_LABEL = "Default Bench identity"


class Problem(Exception):
    """One reason a file is not usable branding."""


# ── where it lives ──────────────────────────────────────────────────────


def directory() -> Path:
    """The branding directory this board reads: `BOARD_BRANDING_DIR`, a
    relative value read against the tool's root, else
    `manager/local/branding/`."""
    raw = (config.setting("BOARD_BRANDING_DIR", "") or "").strip()
    if not raw:
        return config.LOCAL / "branding"
    path = Path(os.path.expanduser(raw))
    return path if path.is_absolute() else config.TM_ROOT / path


def source() -> str:
    raw = (config.setting("BOARD_BRANDING_DIR", "") or "").strip()
    return "BOARD_BRANDING_DIR" if raw else "default"


# ── colour ──────────────────────────────────────────────────────────────


def rgb(hex_: str) -> tuple[float, float, float]:
    h = hex_.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def to_hex(c) -> str:
    return "#" + "".join(f"{max(0, min(255, round(v * 255))):02x}" for v in c)


def luminance(hex_: str) -> float:
    def lin(v):
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(v) for v in rgb(hex_))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return round((hi + 0.05) / (lo + 0.05), 2)


def mix(a: str, b: str, t: float) -> str:
    """`a` moved `t` of the way to `b`."""
    ca, cb = rgb(a), rgb(b)
    return to_hex(tuple(x + (y - x) * t for x, y in zip(ca, cb)))


def _hue_distance(a: str, b: str) -> float:
    ha = colorsys.rgb_to_hls(*rgb(a))
    hb = colorsys.rgb_to_hls(*rgb(b))
    d = abs(ha[0] - hb[0])
    return min(d, 1 - d) * 360


def _worst(color: str, grounds) -> float:
    return min(contrast(color, g) for g in grounds)


def derive(primary: str, mode: str) -> dict:
    """One mode's interaction palette from the primary colour: the action
    colour (the primary, moved towards black in Daylight or white at Night
    until text in it clears 4.5:1 on every ground and an ink on it clears
    4.5:1), its ink, hover, focus, selection and the Settings tokens —
    each with the contrast it was checked at."""
    grounds = list(SURFACES[mode].values())
    toward = "#000000" if mode == "light" else "#ffffff"
    action, steps = primary.lower(), 0

    def ink_for(color):
        options = INKS[mode]
        return max(options, key=lambda ink: contrast(ink, color))

    while steps < 40 and (_worst(action, grounds) < TEXT_AA
                          or contrast(ink_for(action), action) < TEXT_AA):
        steps += 1
        action = mix(primary.lower(), toward, steps * 0.025)
    ink = ink_for(action)
    hover = mix(action, toward, 0.14)
    adjusted = action != primary.lower()
    checks = [
        {"pair": "action text on every surface", "ratio": _worst(action, grounds),
         "needs": TEXT_AA},
        {"pair": "ink on a primary button", "ratio": contrast(ink, action),
         "needs": TEXT_AA},
        {"pair": "ink on a hovered primary button", "ratio": contrast(ink, hover),
         "needs": TEXT_AA},
        {"pair": "focus ring on every surface", "ratio": _worst(action, grounds),
         "needs": UI_AA},
        {"pair": "selected text", "ratio": contrast(ink, action), "needs": TEXT_AA},
    ]
    for c in checks:
        c["ok"] = c["ratio"] >= c["needs"]
    near = sorted(name for name, sem in SEMANTIC[mode].items()
                  if _hue_distance(action, sem) < 14
                  and abs(luminance(action) - luminance(sem)) < 0.08)
    current = (mix(action, "#ffffff", 0.86) if mode == "light" else None)
    return {
        "mode": mode, "primary": primary.lower(), "action": action,
        "adjusted": adjusted,
        "adjustment": (f"{primary.lower()} → {action}: moved "
                       f"{steps * 2.5:g}% towards "
                       f"{'black' if mode == 'light' else 'white'} so text and "
                       f"buttons in it clear WCAG AA" if adjusted else ""),
        "onAction": ink, "hover": hover, "focus": action,
        "selection": action, "selectionInk": ink, "current": current,
        "checks": checks, "ok": all(c["ok"] for c in checks),
        "nearSemantic": near,
    }


def tint(primary: str, mode: str) -> dict:
    """The header ground with 5% of the primary in it, and whether every
    header text still clears its contrast on it."""
    ground = mix(SURFACES[mode]["canvas"], primary.lower(), 0.05)
    checks = [{"pair": f"header {name} on the tinted header",
               "ratio": contrast(ink, ground), "needs": need,
               "ok": contrast(ink, ground) >= need}
              for name, (ink, need) in HEADER_INK[mode].items()]
    return {"canvas": ground, "checks": checks,
            "ok": all(c["ok"] for c in checks)}


# ── images ──────────────────────────────────────────────────────────────


def _png(data: bytes) -> tuple[int, int]:
    if len(data) < 24 or data[12:16] != b"IHDR":
        raise Problem("is not a readable PNG (no image header)")
    return struct.unpack(">II", data[16:24])


def _jpeg(data: bytes) -> tuple[int, int]:
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            raise Problem("is not a readable JPEG (a marker is missing)")
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        size = struct.unpack(">H", data[i + 2:i + 4])[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return w, h
        i += 2 + size
    raise Problem("is not a readable JPEG (no frame header)")


def _webp(data: bytes) -> tuple[int, int]:
    kind = data[12:16]
    if kind == b"VP8X" and len(data) >= 30:
        w = int.from_bytes(data[24:27], "little") + 1
        h = int.from_bytes(data[27:30], "little") + 1
        return w, h
    if kind == b"VP8 " and len(data) >= 30:
        w, h = struct.unpack("<HH", data[26:30])
        return w & 0x3FFF, h & 0x3FFF
    if kind == b"VP8L" and len(data) >= 25:
        b = data[21:25]
        w = 1 + (((b[1] & 0x3F) << 8) | b[0])
        h = 1 + (((b[3] & 0x0F) << 10) | (b[2] << 2) | ((b[1] & 0xC0) >> 6))
        return w, h
    raise Problem("is not a readable WebP (no image header)")


def sniff(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


SVG_NS = "http://www.w3.org/2000/svg"
SVG_ELEMENTS = {"svg", "g", "path", "rect", "circle", "ellipse", "line",
                "polyline", "polygon", "title", "desc", "defs",
                "linearGradient", "radialGradient", "stop"}
SVG_ATTRIBUTES = {
    "viewBox", "width", "height", "preserveAspectRatio", "version", "id",
    "d", "x", "y", "rx", "ry", "cx", "cy", "r", "x1", "y1", "x2", "y2",
    "points", "transform", "fill", "stroke", "stroke-width",
    "stroke-linecap", "stroke-linejoin", "stroke-miterlimit",
    "stroke-dasharray", "fill-rule", "clip-rule", "opacity",
    "fill-opacity", "stroke-opacity", "offset", "stop-color",
    "stop-opacity", "gradientUnits", "gradientTransform", "fx", "fy",
    "spreadMethod",
}
_SAFE_VALUE = re.compile(r"[A-Za-z0-9#.,\-+ %()\n\r\t]*\Z")
_LOCAL_URL = re.compile(r"url\(#[A-Za-z][A-Za-z0-9_-]*\)\Z")
_SVG_DIM = re.compile(r"\s*([0-9]*\.?[0-9]+)\s*(px)?\s*\Z")


def _svg_value(name: str, value: str) -> str:
    if "url(" in value:
        if not _LOCAL_URL.match(value.strip()):
            raise Problem(f"has {name}={value[:40]!r}: only url(#id) "
                          f"references inside the file are allowed")
        return value.strip()
    if not _SAFE_VALUE.match(value):
        raise Problem(f"has a {name} value with characters a shape "
                      f"attribute never needs ({value[:40]!r})")
    return value


def sanitize_svg(data: bytes) -> tuple[bytes, tuple[float, float]]:
    """The SVG re-serialised from its parsed tree, and its width and
    height. Raises Problem for anything outside the subset: the bytes
    served are this module's, never the author's markup."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise Problem("is not UTF-8 text") from None
    lowered = text.lower()
    for word, why in (("<!doctype", "a DOCTYPE"), ("<!entity", "an entity"),
                      ("<?xml-stylesheet", "a stylesheet instruction"),
                      ("<![cdata[", "a CDATA section")):
        if word in lowered:
            raise Problem(f"declares {why}, which a logo never needs")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise Problem(f"does not parse as XML ({exc})") from None
    count = [0]

    def local(tag: str) -> str:
        if not isinstance(tag, str):
            raise Problem("holds a processing instruction")
        if tag.startswith("{"):
            ns, _, name = tag[1:].partition("}")
            if ns != SVG_NS:
                raise Problem(f"has an element in another namespace ({ns})")
            return name
        return tag

    def render(el, depth: int) -> str:
        count[0] += 1
        if count[0] > MAX_SVG_ELEMENTS or depth > MAX_SVG_DEPTH:
            raise Problem(f"has more than {MAX_SVG_ELEMENTS} elements or "
                          f"nests deeper than {MAX_SVG_DEPTH}")
        name = local(el.tag)
        if name not in SVG_ELEMENTS:
            raise Problem(f"has a <{name}> element; a logo is drawn with "
                          f"shapes and paths only (outline any lettering)")
        attrs = []
        for key, value in sorted(el.attrib.items()):
            if key.startswith("{") or key not in SVG_ATTRIBUTES:
                raise Problem(f"has a {key!r} attribute on <{name}>, which "
                              f"is not in the allowed subset")
            attrs.append(f' {key}="{escape(_svg_value(key, value), quote=True)}"')
        inner = ""
        if name in ("title", "desc"):
            if len(el):
                raise Problem(f"<{name}> may hold text only")
            inner = escape((el.text or "").strip()[:200], quote=False)
        else:
            if (el.text or "").strip():
                raise Problem(f"<{name}> holds text; outline any lettering")
            inner = "".join(render(child, depth + 1) for child in el)
            for child in el:
                if (child.tail or "").strip():
                    raise Problem("holds text between elements")
        if name == "svg":
            attrs.insert(0, f' xmlns="{SVG_NS}"')
        return f"<{name}{''.join(attrs)}>{inner}</{name}>"

    if local(root.tag) != "svg":
        raise Problem("is not an <svg> document")
    body = render(root, 0)
    size = None
    box = (root.get("viewBox") or "").replace(",", " ").split()
    if len(box) == 4:
        try:
            size = (float(box[2]), float(box[3]))
        except ValueError:
            size = None
    if size is None:
        w, h = _SVG_DIM.match(root.get("width") or ""), _SVG_DIM.match(root.get("height") or "")
        if w and h:
            size = (float(w.group(1)), float(h.group(1)))
    if not size or size[0] <= 0 or size[1] <= 0:
        raise Problem("names no size: give it a viewBox (or a numeric "
                      "width and height) so its proportions are known")
    return body.encode("utf-8"), size


def read_image(base: Path, name) -> dict:
    """One logo file, checked: its served bytes, type and dimensions.
    Raises Problem naming the first reason it is not usable."""
    if not isinstance(name, str) or not _FILE.match(name):
        raise Problem(f"{name!r} is not a plain file name in the branding "
                      f"directory (no '/', '..', leading '.' or spaces)")
    suffix = PurePosixPath(name).suffix.lower()
    kind = SUFFIXES.get(suffix)
    if kind is None:
        raise Problem(f"{name} is not one of {', '.join(sorted(SUFFIXES))}")
    path = base / name
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        raise Problem(f"{name} is missing") from None
    except OSError as exc:
        raise Problem(f"{name} cannot be read: {exc.strerror}") from None
    if stat.S_ISLNK(info.st_mode):
        raise Problem(f"{name} is a link; branding files are regular files "
                      f"inside the branding directory")
    if not stat.S_ISREG(info.st_mode):
        raise Problem(f"{name} is not a regular file")
    cap = MAX_SVG if kind == "svg" else MAX_RASTER
    if info.st_size > cap:
        raise Problem(f"{name} is {info.st_size} bytes, over the {cap // 1024} "
                      f"KiB limit for {kind.upper()} logos")
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as handle:
            data = handle.read(cap + 1)
    except OSError as exc:
        raise Problem(f"{name} cannot be read: {exc.strerror}") from None
    if len(data) > cap:
        raise Problem(f"{name} grew past the {cap // 1024} KiB limit")
    if kind == "svg":
        try:
            body, (width, height) = sanitize_svg(data)
        except Problem as exc:
            raise Problem(f"{name} {exc}") from None
    else:
        found = sniff(data)
        if found != kind:
            raise Problem(f"{name}'s bytes are {found.upper() if found else 'not an image'}, "
                          f"not the {kind.upper()} its name says")
        try:
            width, height = {"png": _png, "jpeg": _jpeg, "webp": _webp}[kind](data)
        except (Problem, struct.error) as exc:
            raise Problem(f"{name} {exc}") from None
        body = data
        if not (MIN_SIDE <= width <= MAX_WIDTH and MIN_SIDE <= height <= MAX_HEIGHT):
            raise Problem(f"{name} is {width}×{height} pixels; a logo is "
                          f"{MIN_SIDE}–{MAX_WIDTH} wide and {MIN_SIDE}–"
                          f"{MAX_HEIGHT} high")
    ratio = width / height
    if not MIN_RATIO <= ratio <= MAX_RATIO:
        raise Problem(f"{name} is {ratio:.2f}:1; a header logo is between "
                      f"{MIN_RATIO}:1 and {MAX_RATIO:g}:1 wide")
    ext = "jpg" if kind == "jpeg" else kind
    return {"file": name, "kind": kind, "type": IMAGE_TYPES[kind],
            "width": round(width, 2), "height": round(height, 2),
            "ratio": round(ratio, 3), "bytes": len(body),
            "sanitized": kind == "svg", "body": body, "ext": ext,
            "sha256": hashlib.sha256(body).hexdigest()}


# ── the manifest ────────────────────────────────────────────────────────

_KEYS = {"v", "enabled", "name", "color", "logo", "surfaces"}
_LOGO_KEYS = {"light", "dark", "label"}


def _text(value, what: str, problems: list) -> str | None:
    if value is None:
        return None
    if (not isinstance(value, str) or not value.strip()
            or len(value) > MAX_NAME
            or any(ord(c) < 32 or c in "<>‪‫‬‭‮⁦⁧⁨⁩" for c in value)):
        problems.append(f"{what} is not a line of text of at most {MAX_NAME} "
                        f"characters without control characters or < >")
        return None
    return value.strip()


def resolve(base: Path | None = None) -> dict:
    """The branding in `base` (the configured directory by default), read
    and checked now. Never raises: every problem is named, and anything
    unusable falls back to Bench's identity. Writes nothing."""
    base = Path(base) if base is not None else directory()
    reading = {"v": VERSION, "dir": str(base), "source": source(),
               "manifest": MANIFEST, "state": "default", "active": False,
               "problems": [], "notes": [], "name": None, "label": None,
               "color": None, "surfaces": "neutral", "logo": {},
               "palette": None, "tint": None, "revision": None}
    problems = reading["problems"]
    try:
        info = os.lstat(base)
    except FileNotFoundError:
        reading["notes"].append(f"no branding directory at {base}: Bench's "
                                f"own identity is shown")
        return reading
    except OSError as exc:
        problems.append(f"the branding directory cannot be read: {exc.strerror}")
        reading["state"] = "invalid"
        return reading
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        problems.append(f"{base} is not a directory (a link is not followed)")
        reading["state"] = "invalid"
        return reading
    try:
        inside_state = base.resolve().is_relative_to(config.STATE.resolve())
    except OSError:
        inside_state = False
    if inside_state:
        problems.append("the branding directory is inside manager/local/state/, "
                        "which is runtime data and never versioned; move it "
                        "to manager/local/branding/")
        reading["state"] = "invalid"
        return reading
    path = base / MANIFEST
    try:
        minfo = os.lstat(path)
    except FileNotFoundError:
        reading["notes"].append(f"no {MANIFEST} in {base}: Bench's own "
                                f"identity is shown")
        return reading
    except OSError as exc:
        problems.append(f"{MANIFEST} cannot be read: {exc.strerror}")
        reading["state"] = "invalid"
        return reading
    if stat.S_ISLNK(minfo.st_mode) or not stat.S_ISREG(minfo.st_mode):
        problems.append(f"{MANIFEST} is not a regular file (a link is not followed)")
        reading["state"] = "invalid"
        return reading
    if minfo.st_size > MAX_MANIFEST:
        problems.append(f"{MANIFEST} is over {MAX_MANIFEST // 1024} KiB")
        reading["state"] = "invalid"
        return reading
    try:
        raw = path.read_bytes()
        doc = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        problems.append(f"{MANIFEST} does not parse as JSON: {exc}")
        reading["state"] = "invalid"
        return reading
    if not isinstance(doc, dict) or doc.get("v") != VERSION:
        problems.append(f"{MANIFEST} is not a version-{VERSION} branding "
                        f"manifest (it needs \"v\": {VERSION})")
        reading["state"] = "invalid"
        return reading
    unknown = sorted(k for k in doc if k not in _KEYS and not str(k).startswith("_"))
    if unknown:
        problems.append(f"{MANIFEST} has keys this version does not read: "
                        f"{', '.join(unknown)} (comments start with '_')")
    enabled = doc.get("enabled", True)
    if not isinstance(enabled, bool):
        problems.append("\"enabled\" is true or false")
        enabled = True
    if not enabled:
        reading["state"] = "disabled"
        reading["notes"].append(f"{MANIFEST} says \"enabled\": false — Bench's "
                                f"own identity is shown")
        return reading
    name = _text(doc.get("name"), "\"name\"", problems)
    if name is None and "name" not in doc:
        problems.append("\"name\" is required: the organization's display name")
    color = doc.get("color")
    if not isinstance(color, str) or not _HEX.match(color):
        problems.append("\"color\" is required, written #rrggbb (six hex digits)")
        color = None
    surfaces = doc.get("surfaces", "neutral")
    if surfaces not in ("neutral", "tinted"):
        problems.append("\"surfaces\" is \"neutral\" or \"tinted\"")
        surfaces = "neutral"
    logo = doc.get("logo")
    label = None
    files = {}
    if logo is not None:
        if not isinstance(logo, dict):
            problems.append("\"logo\" is an object: light, dark, label")
            logo = {}
        bad = sorted(k for k in logo if k not in _LOGO_KEYS and not str(k).startswith("_"))
        if bad:
            problems.append(f"\"logo\" has keys this version does not read: {', '.join(bad)}")
        label = _text(logo.get("label"), "\"logo.label\"", problems)
        if "light" not in logo:
            problems.append("\"logo.light\" is required when a logo is given")
        for mode in ("light", "dark"):
            if mode in logo:
                try:
                    files[mode] = read_image(base, logo[mode])
                except Problem as exc:
                    problems.append(f"logo.{mode}: {exc} — the display name "
                                    f"is drawn instead")
    if name is None or color is None:
        reading["state"] = "invalid"
        problems.append("so Bench's own identity is shown until this is fixed")
        return reading
    reading.update(name=name, label=label or name, color=color.lower(),
                   surfaces=surfaces, active=True,
                   state="partial" if problems else "active")
    reading["palette"] = {m: derive(color, m) for m in ("light", "dark")}
    for m in ("light", "dark"):
        p = reading["palette"][m]
        if p["adjusted"]:
            reading["notes"].append(f"{'Daylight' if m == 'light' else 'Night'}: "
                                    f"{p['adjustment']}")
        if p["nearSemantic"]:
            reading["notes"].append(
                f"{'Daylight' if m == 'light' else 'Night'}: the brand colour "
                f"is close to Bench's {', '.join(p['nearSemantic'])} colour; "
                f"status stays labelled in words, but consider another shade")
    if surfaces == "tinted":
        reading["tint"] = {m: tint(color, m) for m in ("light", "dark")}
        for m, t in reading["tint"].items():
            if not t["ok"]:
                reading["notes"].append(f"{m}: the tinted header would lower "
                                        f"text contrast, so it stays neutral")
    if "light" not in files and logo:
        files.pop("dark", None)
    reading["logo"] = {m: {k: v for k, v in f.items() if k != "body"}
                       for m, f in files.items()}
    reading["darkFallback"] = ("dark" not in files and "light" in files)
    if reading["darkFallback"]:
        reading["notes"].append("no dark logo: at Night the light logo is drawn "
                                "on a light plate so it stays readable")
    reading["revision"] = _revision(reading)
    reading["_bodies"] = {m: f["body"] for m, f in files.items()}
    return reading


def _revision(reading: dict) -> str:
    parts = {"name": reading["name"], "label": reading["label"],
             "color": reading["color"], "surfaces": reading["surfaces"],
             "logo": {m: f["sha256"] for m, f in reading["logo"].items()}}
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:16]


# ── what is served ──────────────────────────────────────────────────────


def stylesheet(reading: dict) -> bytes:
    """The interaction tokens for an active branding, as CSS built from
    validated hex colours only: nothing an author wrote reaches it."""
    if not reading.get("active"):
        return b""
    out = ["/* generated by branding.py from branding.json: interaction "
           "tokens only; semantic state colours stay Bench's */"]
    for mode, sel in (("dark", ":root"), ("light", ':root[data-theme="light"]')):
        p = reading["palette"][mode]
        tokens = {"--action": p["action"], "--action-hover": p["hover"],
                  "--on-action": p["onAction"], "--focus": p["focus"],
                  "--select-bg": p["selection"], "--select-ink": p["selectionInk"],
                  "--brand": reading["color"]}
        t = (reading.get("tint") or {}).get(mode)
        if t and t["ok"]:
            tokens["--brand-canvas"] = t["canvas"]
        out.append(sel + "{" + ";".join(f"{k}:{v}" for k, v in tokens.items()) + "}")
        # --s-state (a Settings state word, a busy button) is not here: it
        # stays Bench's whatever the brand colour.
        settings = {"--s-primary": p["action"], "--s-on-primary": p["onAction"],
                    "--s-primary-hover": p["hover"],
                    "--s-current": (p["current"] or
                                    f"color-mix(in oklab, {p['action']} 16%, transparent)")}
        out.append(f"{sel} #view-settings" + "{" +
                   ";".join(f"{k}:{v}" for k, v in settings.items()) + "}")
    return ("\n".join(out) + "\n").encode("ascii")


def files(reading: dict) -> dict:
    """What `/brand/<revision>/` serves for a reading: name → (bytes, type)."""
    if not reading.get("active"):
        return {}
    out = {"brand.css": (stylesheet(reading), "text/css; charset=utf-8")}
    for mode, body in (reading.get("_bodies") or {}).items():
        meta = reading["logo"][mode]
        out[f"logo-{mode}.{meta['ext']}"] = (body, meta["type"])
    return out


def logo_url(reading: dict, mode: str) -> str | None:
    meta = (reading.get("logo") or {}).get(mode)
    if not meta or not reading.get("revision"):
        return None
    return f"/brand/{reading['revision']}/logo-{mode}.{meta['ext']}"


_LOCK = threading.Lock()
_BOOTED: dict | None = None
_PREVIEW: dict | None = None


def boot() -> dict:
    """Take the branding this board serves until it stops. Never raises:
    a problem is a reading, and the page shows Bench's identity for it."""
    global _BOOTED
    try:
        reading = resolve()
    except Exception as exc:  # a branding fault must never stop a board
        reading = {"v": VERSION, "dir": str(directory()), "source": source(),
                   "state": "invalid", "active": False, "logo": {},
                   "problems": [f"the branding could not be read: {exc}"],
                   "notes": [], "revision": None}
    with _LOCK:
        _BOOTED = reading
    return reading


def served() -> dict:
    """The booted reading, booting on first use (a test, a probe)."""
    with _LOCK:
        reading = _BOOTED
    return reading if reading is not None else boot()


def lookup(revision: str, name: str):
    """(bytes, type) of one file of the served revision, or of the disk
    reading a preview asked for, else None. Content-addressed: a revision
    names one set of bytes, so nothing served under it can be mixed."""
    global _PREVIEW
    if not _REV.match(revision or "") or not isinstance(name, str):
        return None
    reading = served()
    if reading.get("revision") != revision:
        with _LOCK:
            preview = _PREVIEW
        if not preview or preview.get("revision") != revision:
            preview = resolve()
            with _LOCK:
                _PREVIEW = preview
        reading = preview if preview.get("revision") == revision else None
    if reading is None:
        return None
    return files(reading).get(name)


# ── the page ────────────────────────────────────────────────────────────

START, END = b"<!--brand:start-->", b"<!--brand:end-->"
CSS_SLOT = b"<!--brand:css-->"


def header_html(reading: dict) -> str:
    """The header's brand slot for an active branding: the logo as `<img>`
    (never inline markup), one per mode, the display name as text — shown
    when there is no logo, or by the page when an image fails — and a
    small Powered by Bench."""
    name, label = escape(reading["name"]), escape(reading["label"])
    parts = []
    light, dark = logo_url(reading, "light"), logo_url(reading, "dark")
    if light:
        size = reading["logo"]["light"]
        plated = " plated" if not dark else ""
        parts.append(f'<img class="logo logo-light{plated}" src="{light}" '
                     f'alt="{label}" width="{size["width"]:g}" '
                     f'height="{size["height"]:g}" decoding="async">')
    if dark:
        size = reading["logo"]["dark"]
        parts.append(f'<img class="logo logo-dark" src="{dark}" alt="{label}" '
                     f'width="{size["width"]:g}" height="{size["height"]:g}" '
                     f'decoding="async">')
    parts.append(f'<span class="logo-name"{" hidden" if light else ""}>{name}</span>')
    return (f'<div class="brand branded" data-brand="{reading["revision"]}">'
            f'<a class="logo-home" href="/board" aria-label="{label} — board">'
            + "".join(parts) + "</a>"
            '<span class="powered" title="This board runs on Bench">'
            'on <b>bench</b></span>'
            '<span class="path" id="root"></span></div>')


def render_page(html: bytes) -> bytes:
    """board.html with the served branding in its header slot and its
    stylesheet linked, or unchanged — Bench's own identity — when there
    is none. Only the marked slot is replaced."""
    reading = served()
    if not reading.get("active") or START not in html or END not in html:
        return html
    head, _, rest = html.partition(START)
    _, _, tail = rest.partition(END)
    slot = header_html(reading).encode("utf-8")
    link = (f'<link rel="stylesheet" href="/brand/{reading["revision"]}/brand.css">'
            .encode("ascii"))
    return (head + START + slot + END + tail).replace(CSS_SLOT, link)


# ── who owns it ─────────────────────────────────────────────────────────


def _git(cwd: Path, *args: str) -> str | None:
    try:
        done = gitproc.git_run(cwd, *args, timeout=10)
    except (OSError, ValueError, Exception):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def ownership(base: Path | None = None) -> dict:
    """Which git repository holds the branding directory, and what git
    says about its files: committed, modified, untracked, ignored — read
    with local git only. Commits, pushes and initializes nothing."""
    base = Path(base) if base is not None else directory()
    out = {"repository": None, "relative": None, "branch": None,
           "head": None, "remotes": [], "state": "not-in-repository",
           "files": [], "role": None, "warnings": []}
    probe = base if base.is_dir() else base.parent
    top = _git(probe, "rev-parse", "--show-toplevel") if probe.is_dir() else None
    if not top:
        out["warnings"].append(
            "the branding directory is in no git repository, so it is not "
            "versioned or shared: keep it in the repository that owns this "
            "installation's configuration (see the branding guide)")
        return out
    top_path = Path(top)
    out["repository"] = str(top_path)
    try:
        rel = base.resolve().relative_to(top_path.resolve()).as_posix()
    except (OSError, ValueError):
        rel = str(base)
    out["relative"] = rel
    out["branch"] = _git(top_path, "symbolic-ref", "--short", "-q", "HEAD")
    out["head"] = _git(top_path, "rev-parse", "--short", "HEAD")
    remotes = _git(top_path, "remote")
    out["remotes"] = remotes.split() if remotes else []
    status = _git(top_path, "status", "--porcelain=v1", "--ignored",
                  "--untracked-files=all", "--", rel) if base.exists() else ""
    tracked = _git(top_path, "ls-files", "--", rel) if base.exists() else ""
    states = []
    for line in (status or "").splitlines():
        code, path = line[:2], line[3:]
        word = ("untracked" if code == "??" else "ignored" if code == "!!"
                else "modified")
        states.append({"path": path, "state": word})
    seen = {s["path"] for s in states}
    for path in (tracked or "").splitlines():
        if path not in seen:
            states.append({"path": path, "state": "committed"})
    out["files"] = sorted(states, key=lambda s: s["path"])
    words = {s["state"] for s in states}
    out["state"] = ("absent" if not states else
                    "ignored" if words == {"ignored"} else
                    "untracked" if words <= {"untracked", "ignored"} else
                    "modified" if words & {"modified", "untracked"} else
                    "committed")
    if "ignored" in words:
        out["warnings"].append("git ignores some branding files, so a clone "
                               "would not have them")
    # which of the board's roots the repository is
    try:
        resolved = top_path.resolve()
        tool = config.TM_ROOT.resolve()
        work = config.work_root().resolve()
        app = config.REPO.resolve()
    except (OSError, AttributeError):
        resolved = tool = work = app = None
    if resolved is not None:
        if base.resolve().is_relative_to(work) and work != tool:
            out["role"] = "work state"
            out["warnings"].append(
                "the branding directory is inside the work state (the task "
                "repository); keep it with the installation's configuration")
        elif resolved == app and tool == resolved:
            out["role"] = "installation (self-hosted: the tool's own checkout)"
            out["warnings"].append(
                "a self-hosted checkout is shared with bench's own source; if "
                "it is bench's upstream clone, keep a team theme in a "
                "configuration repository of your own (BOARD_BRANDING_DIR)")
        elif resolved == app and tool.is_relative_to(app):
            out["role"] = "installation (vendored in the application)"
        elif tool.is_relative_to(resolved):
            out["role"] = "installation"
        elif resolved == app:
            out["role"] = "application"
            out["warnings"].append(
                "the branding directory is inside the managed application's "
                "checkout; keep it with the installation's configuration")
        else:
            out["role"] = "configuration repository"
    return out


def public(*, git: bool = True) -> dict:
    """What Settings → Appearance reads: the branding being served, the
    branding on disk now (a preview), whether they differ — a pending
    change waiting for a restart — and who owns the files."""
    def clean(r):
        return {k: v for k, v in r.items() if not k.startswith("_")}
    global _PREVIEW
    live = served()
    disk = resolve()
    if disk.get("active"):
        with _LOCK:
            _PREVIEW = disk
    page = {"served": clean(live), "disk": clean(disk),
            "differs": (live.get("revision") != disk.get("revision")
                        or live.get("state") != disk.get("state")),
            "dir": str(directory()), "source": source(),
            "setting": "BOARD_BRANDING_DIR",
            "defaults": {"action": DEFAULT_ACTION},
            "limits": {"rasterKiB": MAX_RASTER // 1024, "svgKiB": MAX_SVG // 1024,
                       "maxWidth": MAX_WIDTH, "maxHeight": MAX_HEIGHT,
                       "minSide": MIN_SIDE, "ratio": [MIN_RATIO, MAX_RATIO],
                       "formats": sorted(SUFFIXES)},
            "activation": ("The board serves the branding it read when it "
                           "started. After changing the files, restart the "
                           "board (stop.sh, then start.sh) and reload the page."),
            "urls": {m: logo_url(disk, m) for m in ("light", "dark")}}
    if git:
        page["ownership"] = ownership()
    return page


# ── the command line ────────────────────────────────────────────────────


def _report(reading: dict, own: dict | None) -> str:
    lines = [f"branding directory  {reading['dir']} ({reading['source']})"]
    lines.append(f"state               {reading['state']}")
    if reading.get("active"):
        lines.append(f"name                {reading['name']}")
        lines.append(f"colour              {reading['color']}  surfaces "
                     f"{reading['surfaces']}")
        for mode in ("light", "dark"):
            p = reading["palette"][mode]
            lines.append(f"  {mode:5}  action {p['action']}  ink {p['onAction']}"
                         f"  hover {p['hover']}  "
                         + ", ".join(f"{c['pair']} {c['ratio']}:1"
                                     f"{'' if c['ok'] else ' FAILS'}"
                                     for c in p["checks"][:2]))
        for mode, f in reading["logo"].items():
            lines.append(f"logo {mode:5}          {f['file']} — {f['kind']}, "
                         f"{f['width']:g}×{f['height']:g}, {f['bytes']} bytes"
                         f"{', re-serialised' if f['sanitized'] else ''}")
        lines.append(f"revision            {reading['revision']}")
    for note in reading.get("notes", []):
        lines.append(f"note: {note}")
    for problem in reading.get("problems", []):
        lines.append(f"problem: {problem}")
    if own is not None:
        lines.append(f"repository          {own['repository'] or 'none'}"
                     + (f" ({own['role']})" if own.get("role") else ""))
        lines.append(f"git                 {own['state']}")
        for f in own["files"]:
            lines.append(f"  {f['state']:10} {f['path']}")
        for warning in own["warnings"]:
            lines.append(f"warning: {warning}")
    lines.append("This command reads only: it writes, commits and restarts "
                 "nothing. Restart the board to serve a change.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    base, as_json = None, False
    while argv:
        arg = argv.pop(0)
        if arg == "--dir" and argv:
            base = Path(argv.pop(0)).expanduser().resolve()
        elif arg == "--json":
            as_json = True
        else:
            print("usage: branding.py [--dir PATH] [--json]", file=sys.stderr)
            return 2
    reading = resolve(base)
    own = ownership(base)
    if as_json:
        print(json.dumps({"reading": {k: v for k, v in reading.items()
                                      if not k.startswith("_")},
                          "ownership": own}, indent=1))
    else:
        print(_report(reading, own))
    return 1 if reading["state"] in ("invalid", "partial") else 0


if __name__ == "__main__":
    sys.exit(main())
