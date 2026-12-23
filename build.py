#!/usr/bin/env python3
"""Build the GitHub profile README and its SVG cards.

    python3 build.py            # uses $GITHUB_TOKEN, or `gh auth token`
    python3 build.py --offline  # reuse data/github.json, no network

Inputs:  profile.json (what you write) + live GitHub data (what you did).
Portrait: swift tools/avatar_tones.swift <photo> data/avatar.json  (macOS, once per new photo)
Outputs: README.md, assets/*-dark.svg, assets/*-light.svg, data/github.json.
Standard library only, so the GitHub Action needs no installs.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import os
import subprocess
import sys
import urllib.request
from collections import Counter
from pathlib import Path
from xml.sax.saxutils import escape

import minesweeper

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "assets"
DATA = ROOT / "data"

SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"
MONO = "ui-monospace,SFMono-Regular,'SF Mono',Menlo,Consolas,monospace"

# Halftone print look: one ink blue and paper white.
# Dark mode = white dots on blue paper; light mode = blue dots on white paper.
INK = "#3034b8"
THEMES = {
    "dark": {
        "bg": INK, "panel": "#3b3fc6", "border": "#6064d8", "dot": "#ffffff",
        "text": "#ffffff", "muted": "#d0d1f5", "accent": "#ffffff",
        "cells": ["#3f43c9", "#7477dc", "#a3a5ea", "#d0d1f5", "#ffffff"],
    },
    "light": {
        "bg": "#ffffff", "panel": "#f4f4fd", "border": "#c9cbf2", "dot": INK,
        "text": "#16185e", "muted": "#4a4d9c", "accent": INK,
        "cells": ["#eceDfb", "#b9bbef", "#8588e0", "#5a5ecd", INK],
    },
}
LANG_OPACITY = [1, .78, .6, .45, .33, .24, .16]
W = 1000  # card width; GitHub scales it to the column

# ── GitHub data ──────────────────────────────────────────────

QUERY = """
query($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
    repositories(first: 100, ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC) {
      nodes { ...R }
    }
    repositoriesContributedTo(first: 100, includeUserRepositories: false,
      contributionTypes: [COMMIT, PULL_REQUEST, REPOSITORY]) {
      nodes { ...R }
    }
  }
}
fragment R on Repository {
  nameWithOwner stargazerCount isPrivate
  languages(first: 12, orderBy: {field: SIZE, direction: DESC}) {
    edges { size node { name color } }
  }
}
"""

REPO_QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) { ...R }
}
fragment R on Repository {
  nameWithOwner stargazerCount isPrivate
  languages(first: 12, orderBy: {field: SIZE, direction: DESC}) {
    edges { size node { name color } }
  }
}
"""


def token() -> str:
    t = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if t:
        return t
    try:
        return subprocess.check_output(["gh", "auth", "token"], text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        sys.exit("No token: set GITHUB_TOKEN or sign in with `gh auth login`.")


def graphql(query: str, variables: dict, tok: str) -> dict:
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": variables}).encode(),
        headers={"Authorization": f"bearer {tok}", "User-Agent": "profile-readme-build"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        body = json.load(r)
    if body.get("errors"):
        sys.exit(f"GitHub API error: {body['errors']}")
    return body["data"]


def fetch(profile: dict) -> dict:
    tok = token()
    user = graphql(QUERY, {"login": profile["login"]}, tok)["user"]
    repos = {r["nameWithOwner"]: r for r in user["repositories"]["nodes"]}
    repos.update({r["nameWithOwner"]: r for r in user["repositoriesContributedTo"]["nodes"]})
    for full in profile.get("extra_repos", []):
        if full not in repos:
            owner, name = full.split("/")
            r = graphql(REPO_QUERY, {"owner": owner, "name": name}, tok)["repository"]
            if r:
                repos[full] = r
    profile_repo = f"{profile['login']}/{profile['login']}"  # this README's own repo
    repos = {k: v for k, v in repos.items() if not v["isPrivate"] and k != profile_repo}
    cal = user["contributionsCollection"]["contributionCalendar"]
    days = [d for w in cal["weeks"] for d in w["contributionDays"]]
    return {
        "fetched": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d"),
        "contributions": cal["totalContributions"],
        "days": days,
        "repos": repos,
    }


def metrics(gh: dict, profile: dict) -> dict:
    counts = [d["contributionCount"] for d in gh["days"]]
    longest = run = 0
    for c in counts:
        run = run + 1 if c else 0
        longest = max(longest, run)
    excluded = set(profile.get("exclude_languages", []))
    size, color = Counter(), {}
    for r in gh["repos"].values():
        for e in r["languages"]["edges"]:
            n = e["node"]["name"]
            if n in excluded:
                continue
            size[n] += e["size"]
            color[n] = e["node"]["color"]
    total = sum(size.values()) or 1
    langs = [(n, s / total, color.get(n)) for n, s in size.most_common(7)]
    return {
        "contributions": gh["contributions"],
        "active_days": sum(1 for c in counts if c),
        "longest_streak": longest,
        "repos_total": len(gh["repos"]),
        "stars": sum(r["stargazerCount"] for r in gh["repos"].values()),
        "langs": langs,
    }


# ── SVG helpers ──────────────────────────────────────────────

def fill(s: str, m: dict) -> str:
    return s.format(**{k: v for k, v in m.items() if not isinstance(v, list)})


def halftone(w: int, h: int, t: dict, density, step: float = 12, opacity: float = 1,
             color: str | None = None, clip: str = "ht",
             wave: tuple | None = None, wave_axis: str = "x") -> str:
    """Dots on a 45-degree lattice, like a print screen.

    density(u, v) -> 0..1, with u, v in 0..1 across the card. Bigger value, bigger dot.

    wave = (start, spread, bands[, x_from]): dots pop in as a wave from left to right,
    in `bands` vertical strips between x_from and the right edge, starting at
    `start` s and taking `spread` s. wave_axis="y" runs it top to bottom instead,
    across the rows that have dots (x_from is then ignored).
    """
    bands = wave[2] if wave else 1
    x_from = wave[3] if wave and len(wave) > 3 else 0
    dots = []
    row, y = 0, 0.0
    while y <= h + step:
        x = (step / 2) * (row % 2)
        while x <= w + step:
            r = max(0.0, min(1.0, density(x / w, y / h))) * step * 0.62
            if r >= 0.6:
                dots.append((x, y, r))
            x += step
        y += step / 2
        row += 1
    # a top-to-bottom wave spans only the rows that actually have dots
    y_lo = min((d[1] for d in dots), default=0)
    y_hi = max((d[1] for d in dots), default=h)
    out: list[list[str]] = [[] for _ in range(bands)]
    for x, y, r in dots:
        if wave_axis == "y":
            pos = (y - y_lo) / ((y_hi - y_lo) or 1)
        else:
            pos = (x - x_from) / (w - x_from)
        out[min(bands - 1, max(0, int(pos * bands)))].append(
            f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{r:.1f}"/>')
    if wave:
        start, spread = wave[0], wave[1]
        inner = "".join(f'<g {anim("p", start + spread * i / bands)}>{"".join(c)}</g>'
                        for i, c in enumerate(out) if c)
    else:
        inner = "".join(out[0])
    return (f'<clipPath id="{clip}"><rect x="1" y="1" width="{w-2}" height="{h-2}" rx="13"/></clipPath>'
            f'<g clip-path="url(#{clip})" fill="{color or t["dot"]}" opacity="{opacity}">{inner}</g>')


def smooth(a: float, b: float, x: float) -> float:
    x = max(0.0, min(1.0, (x - a) / (b - a)))
    return x * x * (3 - 2 * x)


def corner(u: float, v: float) -> float:
    """Faint dots fading in from the bottom-right corner, kept away from the text."""
    d = ((1 - u) ** 2 + (1 - v) ** 2) ** 0.5
    return 0.9 * (1 - smooth(0.0, 0.38, d))


# Animations, plain CSS so they play inside GitHub's <img> tags.
# Text (class a) drops in once, row by row from the top, then stays still so it
# is easy to read.
# Graphics (class p: halftone dots and calendar squares; class g: language bar
# sections and the accent bars on the signal, numbers and work cards, which grow
# downward)
# loop every LOOP seconds: build in, hold, fade out, short pause, repeat.
# Per-element delays only shift the phase, so the stagger and the dot wave play
# in and out every cycle. Everything is fully visible if animation is
# unsupported, and nothing moves for people who ask their OS for reduced motion.
LOOP = 6  # seconds per cycle for the looping graphics


def _loop_keyframes(name: str, hidden: str, shown: str, ease_in: str) -> str:
    # 0-12%: build in, 12-82%: hold, 82-92%: fade out, 92-100%: stay hidden
    return (f"@keyframes {name}{{0%{{{hidden};animation-timing-function:{ease_in}}}"
            f"12%,82%{{{shown};animation-timing-function:cubic-bezier(.5,0,.75,0)}}"
            f"92%,100%{{{hidden}}}}}")


ANIM_CSS = (
    "<style>"
    "@keyframes rise{from{opacity:0;transform:translateY(-10px)}to{opacity:1;transform:none}}"
    + _loop_keyframes("pop", "transform:scale(0)", "transform:scale(1)", "cubic-bezier(.3,1.5,.5,1)")
    + _loop_keyframes("grow", "transform:scaleY(0)", "transform:scaleY(1)", "cubic-bezier(.6,0,.2,1)")
    + _loop_keyframes("drop", "opacity:0;transform:translateY(-10px)", "opacity:1;transform:none",
                      "cubic-bezier(.2,.7,.2,1)")
    + ".a{animation:rise .8s cubic-bezier(.2,.7,.2,1) both;animation-delay:var(--d,0s)}"
    # class l: decorative lettering (the header's name rows) drops in on the loop
    + f".l{{animation:drop {LOOP}s infinite both;animation-delay:var(--d,0s)}}"
    ".p>*{transform-box:fill-box;transform-origin:center;"
    f"animation:pop {LOOP}s infinite both;animation-delay:var(--d,0s)}}"
    ".g{transform-box:fill-box;transform-origin:center top;"
    f"animation:grow {LOOP}s infinite both;animation-delay:var(--d,0s)}}"
    "@media (prefers-reduced-motion:reduce){*{animation:none!important}}"
    "</style>"
)


def anim(cls: str, delay: float) -> str:
    """Attributes that animate an element or group: cls is a, l, p or g (see ANIM_CSS)."""
    return f'class="{cls}" style="--d:{delay:.2f}s"'


def svg(w: int, h: int, t: dict, body: str, title: str, dots: str = "") -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}" role="img" aria-label="{escape(title)}">'
        f"<title>{escape(title)}</title>{ANIM_CSS}"
        f'<rect x="0.5" y="0.5" width="{w-1}" height="{h-1}" rx="14" fill="{t["bg"]}"/>'
        f'{dots}<rect x="0.5" y="0.5" width="{w-1}" height="{h-1}" rx="14" fill="none" '
        f'stroke="{t["border"]}"/>{body}</svg>\n'
    )


def text(x, y, s, size, color, weight=400, font=SANS, anchor="start", extra=""):
    return (
        f'<text x="{x}" y="{y}" font-family="{font}" font-size="{size}" '
        f'font-weight="{weight}" fill="{color}" text-anchor="{anchor}" {extra}>'
        f"{escape(str(s))}</text>"
    )


def kicker(x, y, s, t):
    return text(x, y, s.upper(), 12, t["muted"], 600, MONO, extra='letter-spacing="1.5"')


# ── Cards ────────────────────────────────────────────────────

# Halftone portrait: data/avatar.json holds a tone grid made by tools/avatar_tones.swift.
# Crop of the source photo (left, top, right, bottom as fractions) and contrast curve.
PORTRAIT_CROP = (0.0, 0.1, 1.0, 0.98)
PORTRAIT_W = 340  # width of the portrait strip on the right of the header


def load_portrait(crop=PORTRAIT_CROP):
    f = DATA / "avatar.json"
    if not f.exists():
        return None
    d = json.loads(f.read_text())
    n, tones = d["size"], d["tones"]

    def ink(u: float, v: float) -> float:
        """Ink 0..1 at (u, v) in 0..1 across the cropped photo, bilinear."""
        l, tp, r, bt = crop
        x = (l + u * (r - l)) * (n - 1)
        y = (tp + v * (bt - tp)) * (n - 1)
        x = max(0.0, min(n - 1.0, x))  # stay inside the photo whatever the crop
        y = max(0.0, min(n - 1.0, y))
        x0, y0 = int(x), int(y)
        x1, y1 = min(x0 + 1, n - 1), min(y0 + 1, n - 1)
        fx, fy = x - x0, y - y0
        top = tones[y0 * n + x0] * (1 - fx) + tones[y0 * n + x1] * fx
        bot = tones[y1 * n + x0] * (1 - fx) + tones[y1 * n + x1] * fx
        tone = top * (1 - fy) + bot * fy
        return max(0.0, min(1.0, (tone - 0.03) / 0.85)) ** 1.1

    return ink


PORTRAIT = load_portrait()

# Square crop for the profile picture itself (GitHub shows it as a circle).
AVATAR_CROP = (0.13, 0.06, 0.87, 0.80)


def avatar_svg(size: int = 1000, step: float = 13) -> str | None:
    """Square halftone profile picture: blue ink on white, like the header in light mode."""
    ink = load_portrait(AVATAR_CROP)
    if ink is None:
        return None
    t = {"dot": INK}
    out, row, y = [], 0, 0.0
    while y <= size + step:
        x = (step / 2) * (row % 2)
        while x <= size + step:
            r = ink(min(1, x / size), min(1, y / size)) * step * 0.62
            if r >= 0.6:
                out.append(f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{r:.1f}"/>')
            x += step
        y += step / 2
        row += 1
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
            f'viewBox="0 0 {size} {size}"><rect width="{size}" height="{size}" fill="#ffffff"/>'
            f'<g fill="{t["dot"]}">{"".join(out)}</g></svg>\n')



# ── Header portrait panel ────────────────────────────────────
# The photo as it is (no halftone), cut out by tools/portrait_cutout.swift into
# data/portrait.jpg + data/portrait-mask.png. Layers, back to front: the first
# name in outlined letters, the photo, then sparkles. Animation follows the same
# order: name rows drop in, the photo drops in (once), then the sparkles pop in.
# The name rows are decoration, not reading text, so they loop like the sparkles.
PANEL_W = 360                       # width of the white panel on the right of the header
PHOTO = DATA / "portrait.jpg"
PHOTO_MASK = DATA / "portrait-mask.png"
# Sparkles in the source photo's square crop (1600 px side): x, y, radius, white?
SPARKLES = [(280, 340, 170, False), (430, 555, 70, False), (1110, 1205, 62, True), (1320, 1440, 175, True)]


def star(cx: float, cy: float, r: float, k: float = 0.2) -> str:
    """Four-point sparkle with concave sides."""
    q = k * r
    return (f"M{cx:.1f} {cy - r:.1f} Q{cx + q:.1f} {cy - q:.1f} {cx + r:.1f} {cy:.1f} "
            f"Q{cx + q:.1f} {cy + q:.1f} {cx:.1f} {cy + r:.1f} Q{cx - q:.1f} {cy + q:.1f} {cx - r:.1f} {cy:.1f} "
            f"Q{cx - q:.1f} {cy - q:.1f} {cx:.1f} {cy - r:.1f}Z")


def portrait_panel(p: dict, h: int) -> str:
    x0 = W - PANEL_W
    first = p["name"].split()[0].upper()
    size = PANEL_W / (len(first) * 0.6)          # monospace: letters fill the panel width
    out = (f'<clipPath id="panel"><rect x="1" y="1" width="{W - 2}" height="{h - 2}" rx="13"/></clipPath>'
           f'<g clip-path="url(#panel)"><rect x="{x0}" y="0" width="{PANEL_W}" height="{h}" fill="#ffffff"/>')
    # 1. name rows, outlined, top to bottom
    row_h = size * 0.78
    for i in range(int(h / row_h) + 2):
        y = row_h * (i + 1) - size * 0.08
        out += (f'<g {anim("l", 0.1 + 0.15 * i)}><text x="{x0 + PANEL_W / 2:.1f}" y="{y:.1f}" '
                f'text-anchor="middle" font-family="{MONO}" font-size="{size:.1f}" font-weight="800" '
                f'fill="none" stroke="{INK}" stroke-width="2.5" textLength="{PANEL_W - 6}" '
                f'lengthAdjust="spacingAndGlyphs">{escape(first)}</text></g>')
    # 2. the photo, fitted to the panel height and centred
    ph = h
    px, py, f = x0 + (PANEL_W - ph) / 2, 0, ph / 1600
    jpg = base64.b64encode(PHOTO.read_bytes()).decode()
    msk = base64.b64encode(PHOTO_MASK.read_bytes()).decode()
    holes = "".join(f'<path d="{star(px + sx * f, py + sy * f, sr * f * 1.08)}" fill="{INK}"/>'
                    for sx, sy, sr, white in SPARKLES if white)  # under the photo: fills where the old sparkles were cut out
    out += (f'<mask id="pm" maskUnits="userSpaceOnUse" x="{px}" y="{py}" width="{ph}" height="{ph}">'
            f'<image href="data:image/png;base64,{msk}" x="{px}" y="{py}" width="{ph}" height="{ph}"/></mask>'
            f'<g {anim("a", 0.8)}>{holes}'
            f'<image href="data:image/jpeg;base64,{jpg}" x="{px}" y="{py}" width="{ph}" height="{ph}" mask="url(#pm)"/></g>')
    # 3. sparkles, popping in one after another, then twinkling on the loop
    for i, (sx, sy, sr, white) in enumerate(SPARKLES):
        fill, stroke = ("#ffffff", f' stroke="{INK}" stroke-width="2"') if white else (INK, "")
        out += (f'<g {anim("p", 1.4 + 0.15 * i)}><path d="{star(px + sx * f, py + sy * f, sr * f)}" '
                f'fill="{fill}"{stroke}/></g>')
    out += f'<line x1="{x0}" y1="0" x2="{x0}" y2="{h}" stroke="{INK}" stroke-width="3"/></g>'
    return out


def card_header(p, m, t):
    h, dy = 300, 25
    b = f'<g {anim("a", 0.05)}>' + kicker(40, 52 + dy, f"Recruiter brief · @{p['login']} · {p['location']}", t) + "</g>"
    b += f'<g {anim("a", 0.15)}>' + text(40, 112 + dy, p["name"], 52, t["text"], 700, extra='letter-spacing="-1"') + "</g>"
    b += f'<g {anim("a", 0.3)}>' + text(40, 148 + dy, p["role"], 22, t["accent"], 600) + "</g>"
    b += f'<g {anim("a", 0.45)}>' + text(40, 182 + dy, p["tagline"], 18, t["muted"]) + "</g>"
    b += f'<g {anim("a", 0.6)}>'
    pill = f"{p['status']}"
    pw = int(len(pill) * 7.4) + 44
    b += f'<rect x="40" y="{200 + dy}" width="{pw}" height="30" rx="15" fill="{t["panel"]}" stroke="{t["border"]}"/>'
    b += (
        f'<circle cx="58" cy="{215 + dy}" r="5" fill="{t["accent"]}">'
        '<animate attributeName="opacity" values="1;.25;1" dur="2.4s" repeatCount="indefinite"/></circle>'
    )
    b += text(72, 220 + dy, pill, 13, t["text"], 500) + "</g>"

    if PHOTO.exists() and PHOTO_MASK.exists():  # the photo itself, with name and sparkles
        return svg(W, h, t, b, f"{p['name']}, {p['role']}", portrait_panel(p, h))

    if PORTRAIT is None:  # no avatar data: plain halftone gradient
        def density(u, v):
            bulge = 0.18 * (1 - ((u - 0.95) ** 2 + (v - 0.45) ** 2) ** 0.5)
            return smooth(0.63, 1.02, u + bulge)
        return svg(W, h, t, b, f"{p['name']}, {p['role']}", halftone(W, h, t, density, step=11))

    x0 = W - PORTRAIT_W
    dark = t["bg"] == INK

    def density(u, v):
        x = u * W
        if x < x0:
            return 0.0
        fade = smooth(0, 110, x - x0)  # dissolve into the card on the left edge
        ink = PORTRAIT((x - x0) / PORTRAIT_W, v)
        # Light mode prints blue ink on white. Dark mode prints white "paper" on the
        # blue card, so the photo still reads as blue ink on white.
        return (1 - ink) * fade if dark else ink * fade

    dots = halftone(W, h, t, density, step=6, wave=(0.1, 1.1, 24, x0), wave_axis="y")
    return svg(W, h, t, b, f"{p['name']}, {p['role']}", dots)


def card_signal(p, m, t):
    h, n = 150, len(p["signal"])
    col = (W - 80 - (n - 1) * 16) / n
    b = ""
    for i, s in enumerate(p["signal"]):
        x = 40 + i * (col + 16)
        # the three boxes, then each line of text across all boxes, top to bottom
        b += f'<g {anim("a", 0.05)}>'
        b += f'<rect x="{x}" y="24" width="{col}" height="102" rx="10" fill="{t["panel"]}" stroke="{t["border"]}"/>'
        # accent bar loops top to bottom, like the work cards' bars; it stays inside
        # the box's group so it moves with the box while that drops in
        b += f'<rect {anim("g", 0.1 + 0.12 * i)} x="{x}" y="24" width="4" height="102" rx="2" fill="{t["accent"]}"/></g>'
        b += f'<g {anim("a", 0.2)}>' + kicker(x + 22, 54, s["label"], t) + "</g>"
        val = fill(s["value"], m)
        size = min(19, int((col - 40) / (len(val) * 0.56)))  # shrink long values to fit
        b += f'<g {anim("a", 0.35)}>' + text(x + 22, 84, val, size, t["text"], 700) + "</g>"
        b += f'<g {anim("a", 0.5)}>' + text(x + 22, 108, fill(s["sub"], m), 13, t["muted"]) + "</g>"
    return svg(W, h, t, b, "What teams can evaluate quickly", halftone(W, h, t, corner, opacity=0.22, wave=(0.6, 0.6, 8), wave_axis="y"))


def card_numbers(p, m, t):
    h, n = 128, len(p["numbers"])
    col = (W - 80) / n
    b = ""
    for i, s in enumerate(p["numbers"]):
        cx = 40 + col * i + col / 2
        b += f'<g {anim("a", 0.1)}>' + text(cx, 70, fill(s["value"], m), 40, t["text"], 700, anchor="middle") + "</g>"
        b += f'<g {anim("a", 0.3)}>' + text(cx, 98, s["label"], 13, t["muted"], anchor="middle") + "</g>"
        # an accent bar beside each number loops top to bottom, like the signal and
        # work cards; the numbers themselves only drop in once
        # same x as the signal boxes' bars above, so the two rows of bars line up
        bx = 40 + i * ((W - 80 - (n - 1) * 16) / n + 16)
        b += (f'<rect {anim("g", 0.1 + 0.12 * i)} x="{bx:.0f}" y="34" width="4" height="64" rx="2" '
              f'fill="{t["accent"]}"/>')
    return svg(W, h, t, b, "Proof at a glance", halftone(W, h, t, corner, opacity=0.22, wave=(0.6, 0.6, 8), wave_axis="y"))


def card_languages(p, m, t):
    langs = m["langs"]
    rows = (len(langs) + 2) // 3
    h = 112 + rows * 30
    b = f'<g {anim("a", 0.05)}>' + kicker(40, 46, "Languages across every public repo I've shipped to", t) + "</g>"
    x, bw = 40, W - 80
    b += f'<clipPath id="c"><rect x="40" y="62" width="{bw}" height="12" rx="6"/></clipPath><g clip-path="url(#c)">'
    for i, (name, share, color) in enumerate(langs):
        w = share * bw if i < len(langs) - 1 else 40 + bw - x
        # each section drops in after the one to its left
        b += (f'<rect {anim("g", 0.15 + 0.12 * i)} x="{x:.1f}" y="62" width="{w:.1f}" height="12" '
              f'fill="{t["dot"]}" opacity="{LANG_OPACITY[i]}"/>')
        x += w
    b += "</g>"
    for i, (name, share, color) in enumerate(langs):
        cx, cy = 40 + (i % 3) * 310, 110 + (i // 3) * 30
        b += f'<g {anim("a", 0.5 + 0.15 * (i // 3))}>'  # one legend row at a time
        # the dot pops in and out on the loop (row by row, top to bottom); the
        # name and percentage beside it only drop in once
        b += (f'<g {anim("p", 0.5 + 0.15 * (i // 3))}><circle cx="{cx + 6}" cy="{cy - 5}" r="6" '
              f'fill="{t["dot"]}" opacity="{LANG_OPACITY[i]}"/></g>')
        b += text(cx + 22, cy, name, 15, t["text"], 600)
        b += text(cx + 150, cy, f"{share * 100:.1f}%", 14, t["muted"], font=MONO) + "</g>"
    return svg(W, h, t, b, "Technical toolkit", halftone(W, h, t, corner, opacity=0.22, wave=(0.6, 0.6, 8), wave_axis="y"))


def card_activity(p, m, t):
    days = m["_days"]
    first = dt.date.fromisoformat(days[0]["date"])
    lead = (first.weekday() + 1) % 7  # GitHub weeks start on Sunday
    top = max((d["contributionCount"] for d in days), default=1) or 1
    cell, gap, x0, y0 = 14, 3, 52, 70
    b = f'<g {anim("a", 0.05)}>' + kicker(40, 44, "Consistency · last 12 months", t)
    b += text(W - 40, 44,
              f"{m['contributions']} contributions · {m['active_days']} active days · "
              f"longest streak {m['longest_streak']}d", 13, t["muted"], font=MONO, anchor="end") + "</g>"
    last_month = None
    rows: dict[int, list[str]] = {}  # weekday -> squares, so the wave runs top to bottom
    for i, d in enumerate(days):
        k = i + lead
        wk, wd = divmod(k, 7)
        c = d["contributionCount"]
        lvl = 0 if not c else min(4, 1 + int(3 * c / top + 0.5))
        x, y = x0 + wk * (cell + gap), y0 + wd * (cell + gap)
        rows.setdefault(wd, []).append(
            f'<rect x="{x}" y="{y}" width="{cell}" height="{cell}" rx="3" fill="{t["cells"][lvl]}">'
            f"<title>{d['date']}: {c}</title></rect>")
        date = dt.date.fromisoformat(d["date"])
        if wd == 0 and date.month != last_month and date.day <= 7:
            # month labels are text, so they drop in once (with the top row of squares)
            b += f'<g {anim("a", 0.1)}>' + text(x, y0 - 10, date.strftime("%b"), 11, t["muted"], font=MONO) + "</g>"
            last_month = date.month
    for wd, cells in sorted(rows.items()):
        b += f'<g {anim("p", 0.1 + wd * 0.16)}>{"".join(cells)}</g>'
    for wd, lab in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        # text, so it drops in once, at the same moment as its row of squares
        b += (f'<g {anim("a", 0.1 + wd * 0.16)}>'
              + text(x0 - 10, y0 + wd * (cell + gap) + 11, lab, 11, t["muted"], font=MONO, anchor="end") + "</g>")
    h = y0 + 7 * (cell + gap) + 24
    return svg(W, h, t, b, "Contribution calendar", halftone(W, h, t, corner, opacity=0.22, wave=(0.6, 0.6, 8), wave_axis="y"))


# ── Selected work cards ──────────────────────────────────────
# Drawn as images (not an HTML table) so they can animate like the other cards.
CW = 490  # card width; two cards sit side by side in the README


def wrap(s: str, width: float, char_w: float) -> list[str]:
    """Greedy word wrap using an average character width estimate."""
    lines, cur = [], ""
    for word in s.split():
        trial = f"{cur} {word}".strip()
        if len(trial) * char_w <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    return lines + ([cur] if cur else [])


def slug(name: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in name.lower()).strip("-").replace("--", "-")


def work_layout(w: dict) -> dict:
    inner = CW - 56
    return {
        "kind": wrap(w["kind"].upper(), inner, 11 * 0.6 + 1.2),
        "what": wrap(w["what"], inner, 14.5 * 0.53),
        "mine": wrap("My part: " + w["mine"], inner, 14.5 * 0.53),
        "stack": wrap(w["stack"], inner, 12 * 0.6),
    }


def work_height(w: dict) -> int:
    L = work_layout(w)
    return int(40 + 16 * (len(L["kind"]) - 1) + 38 + 21 * len(L["what"]) + 12
               + 21 * len(L["mine"]) + 14 + 18 * len(L["stack"]) + 18)


def card_work(w: dict, t: dict, h: int, offset: float = 0.0) -> str:
    """One project card. Lines drop in from the top; offset delays the whole card."""
    L = work_layout(w)
    x, d = 28, offset + 0.05
    # accent bar down the left edge: draws itself top to bottom on the loop, so a
    # card is always in motion when someone scrolls to it, while its text stays still
    b = (f'<rect {anim("g", offset + 0.1)} x="14" y="24" width="4" height="{h - 48}" rx="2" '
         f'fill="{t["accent"]}"/>')
    y = 40

    def line(y, s, size, color, weight=400, font=SANS, extra=""):
        nonlocal d
        out = f'<g {anim("a", d)}>' + text(x, y, s, size, color, weight, font, extra=extra) + "</g>"
        d += 0.07
        return out

    for i, k in enumerate(L["kind"]):
        b += line(y + 16 * i, k, 11, t["muted"], 600, MONO, 'letter-spacing="1.2"')
    y += 16 * (len(L["kind"]) - 1) + 34
    title = w["name"] + ("  ↗" if w.get("repo") else "")
    b += line(y, title, 22, t["text"], 700, extra='letter-spacing="-0.3"')
    y += 4
    for s in L["what"]:
        y += 21
        b += line(y, s, 14.5, t["text"])
    y += 12
    for i, s in enumerate(L["mine"]):
        y += 21
        if i == 0:  # bold accent label at the start of the first line
            rest = s[len("My part:"):]
            out = (f'<g {anim("a", d)}><text x="{x}" y="{y}" font-family="{SANS}" font-size="14.5" '
                   f'fill="{t["muted"]}"><tspan font-weight="700" fill="{t["accent"]}">My part:</tspan>'
                   f"{escape(rest)}</text></g>")
            d += 0.07
            b += out
        else:
            b += line(y, s, 14.5, t["muted"])
    y += 14
    for s in L["stack"]:
        y += 18
        b += line(y, s, 12, t["accent"], 600, MONO)
    dots = halftone(CW, h, t, corner, opacity=0.22, wave=(offset + 0.6, 0.6, 8), wave_axis="y")
    alt = f"{w['name']}, {w['kind']}"
    return svg(CW, h, t, b, alt, dots)


# Section headings, drawn as images so they can drop in like the card text.
# Colours and size match GitHub's own h3 so they read as normal headings.
HEADINGS = ["What teams can evaluate quickly", "Selected work", "Technical toolkit",
            "Consistency", "Beyond code", "Let's talk", "Minesweeper"]
HEADING_INK = {"light": "#1f2328", "dark": "#f0f6fc"}


HEADING_PX = 20  # GitHub's h3 size; the image is drawn at its real size, not stretched


def heading_width(label: str) -> int:
    return int(len(label) * HEADING_PX * 0.6) + 8  # generous estimate of semibold text width


def heading_svg(label: str, theme: str) -> str:
    w, h = heading_width(label), 30
    body = f'<g {anim("a", 0.05)}>' + text(1, 22, label, HEADING_PX, HEADING_INK[theme], 600) + "</g>"
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
            f'role="img" aria-label="{escape(label)}"><title>{escape(label)}</title>{ANIM_CSS}{body}</svg>\n')


def heading(label: str) -> str:
    """A real <h3> (for screen readers and the page outline) holding the image at its
    natural size, so the text matches GitHub's heading size at any page width."""
    name = f"h-{slug(label)}"
    return (f'<h3><picture><source media="(prefers-color-scheme: dark)" srcset="./assets/{name}-dark.svg">'
            f'<img alt="{escape(label)}" src="./assets/{name}-light.svg" width="{heading_width(label)}" '
            f'height="30"></picture></h3>')


def footer_svg(fetched: str, t: dict) -> str:
    """The footer line as an image, so it can drop in like the rest of the text.
    No card background: it should look like plain small text under the README."""
    h = 44
    line = f"Cards are drawn by build.py from live GitHub data, refreshed daily. Last refresh: {fetched}."
    body = f'<g {anim("a", 0.1)}>' + text(2, 26, line, 13, t["muted"], font=SANS) + "</g>"
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{h}" viewBox="0 0 {W} {h}" '
            f'role="img" aria-label="{escape(line)}"><title>{escape(line)}</title>{ANIM_CSS}{body}</svg>\n')


CARDS = {
    "header": card_header, "signal": card_signal, "numbers": card_numbers,
    "languages": card_languages, "activity": card_activity,
}


# ── README ───────────────────────────────────────────────────

def picture(name: str, alt: str) -> str:
    return (
        "<picture>\n"
        f'  <source media="(prefers-color-scheme: dark)" srcset="./assets/{name}-dark.svg">\n'
        f'  <img alt="{escape(alt)}" src="./assets/{name}-light.svg" width="100%">\n'
        "</picture>"
    )


def work_picture(w: dict) -> str:
    name = f"work-{slug(w['name'])}"
    alt = escape(f"{w['name']} ({w['kind']}): {w['what']} My part: {w['mine']} Stack: {w['stack']}")
    pic = (f'<picture><source media="(prefers-color-scheme: dark)" srcset="./assets/{name}-dark.svg">'
           f'<img alt="{alt}" src="./assets/{name}-light.svg" width="49%"></picture>')
    return f'<a href="https://github.com/{w["repo"]}">{pic}</a>' if w.get("repo") else pic


def readme(p: dict, m: dict, fetched: str) -> str:
    links = " · ".join(f'<a href="{u}">{escape(k)}</a>' for k, u in p["links"].items())
    rows = []
    for i in range(0, len(p["work"]), 2):
        rows.append("<p>\n" + "\n".join(work_picture(w) for w in p["work"][i:i + 2]) + "\n</p>")
    demos = " · ".join(f'<a href="{w["demo"]}">{escape(w["name"])} live demo ↗</a>'
                       for w in p["work"] if w.get("demo"))
    beyond = "\n".join(f"- {b}" for b in p["beyond_code"])
    badge = p.get("visitor_badge")
    badge_html = (
        f'\n\n<p align="center"><a href="{badge["href"]}">'
        f'<img alt="{escape(badge["alt"])}" src="{badge["image"]}"></a></p>'
        if badge else ""
    )
    return f"""<!-- Generated by build.py from profile.json. Edit those, not this file. -->

{picture("header", f"{p['name']}, {p['role']}")}

<p align="center">{links}</p>{badge_html}

{heading('What teams can evaluate quickly')}

{picture("signal", "Role fit, proof and momentum")}

{picture("numbers", "Proof at a glance")}

{heading('Selected work')}

{chr(10).join(rows)}

<sub>Cards with ↗ open the repository.{" " + demos if demos else ""}</sub>

{heading('Technical toolkit')}

{picture("languages", "Language breakdown")}

{heading('Consistency')}

{picture("activity", "Contribution calendar")}

{heading('Beyond code')}

{beyond}

{heading("Let's talk")}

{escape(p["cta"])}

<p>{links}</p>

{minesweeper.section().replace("### Minesweeper", heading("Minesweeper"), 1)}
<a href="./build.py">{picture("footer", f"Cards are drawn by build.py from live GitHub data, refreshed daily. Last refresh: {fetched}.")}</a>
"""


def main() -> None:
    profile = json.loads((ROOT / "profile.json").read_text())
    DATA.mkdir(exist_ok=True)
    cache = DATA / "github.json"
    if "--offline" in sys.argv:
        gh = json.loads(cache.read_text())
    else:
        gh = fetch(profile)
        cache.write_text(json.dumps(gh, indent=1, sort_keys=True) + "\n")
    m = metrics(gh, profile)
    m["_days"] = gh["days"]
    ASSETS.mkdir(exist_ok=True)
    for name, fn in CARDS.items():
        for theme, t in THEMES.items():
            (ASSETS / f"{name}-{theme}.svg").write_text(fn(profile, m, t))
    for old in ASSETS.glob("work-*.svg"):
        old.unlink()  # drop cards for projects removed from profile.json
    work = profile["work"]
    for i in range(0, len(work), 2):
        pair = work[i:i + 2]
        h = max(work_height(w) for w in pair)
        for j, w in enumerate(pair):
            for theme, t in THEMES.items():
                (ASSETS / f"work-{slug(w['name'])}-{theme}.svg").write_text(card_work(w, t, h, 0.12 * j))
    for theme, t in THEMES.items():
        (ASSETS / f"footer-{theme}.svg").write_text(footer_svg(gh["fetched"], t))
        for label in HEADINGS:
            (ASSETS / f"h-{slug(label)}-{theme}.svg").write_text(heading_svg(label, theme))
    (ROOT / "README.md").write_text(readme(profile, m, gh["fetched"]))
    av = avatar_svg()
    if av:
        (ASSETS / "avatar.svg").write_text(av)
    print(f"Built README.md + {len(CARDS) * 2} cards · {m['contributions']} contributions, "
          f"{m['repos_total']} repos, top languages: {', '.join(n for n, *_ in m['langs'][:4])}")


if __name__ == "__main__":
    main()
