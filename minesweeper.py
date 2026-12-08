#!/usr/bin/env python3
"""Minesweeper for the profile README, played through GitHub issues.

Each hidden square in the README links to the Minesweeper issue form with the
title "minesweeper|C4"; the form asks whether to open the square or place/remove
a flag. The minesweeper workflow runs

    python minesweeper.py move            # reads ISSUE_TITLE, ISSUE_BODY, PLAYER

which applies the move to data/minesweeper.json and writes the reply for the
issue to data/minesweeper-reply.md. build.py then redraws the README.

    python minesweeper.py tiles           # (re)draw the tile images in assets/ms
    python minesweeper.py new             # start a fresh game by hand

Standard library only.
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import sys
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "data" / "minesweeper.json"
REPLY = ROOT / "data" / "minesweeper-reply.md"
TILES = ROOT / "assets" / "ms"

REPO = "jazjimenez/jazjimenez"
ROWS, COLS, MINES = 9, 9, 10
COL_NAMES = "ABCDEFGHI"
TILE = 32  # px

INK = "#3034b8"
PAPER = "#f4f4fd"
EDGE = "#c9cbf2"

# Title format, checked strictly: issue titles are untrusted input.
# "minesweeper|C4" comes from the issue form; "minesweeper|reveal|C4" and
# "minesweeper|flag|C4" are also accepted for people typing titles by hand.
MOVE_RE = re.compile(r"^minesweeper\|(?:(reveal|flag)\|)?([A-I])([1-9])$")
NEW_RE = re.compile(r"^minesweeper\|new$")
FLAG_CHOICE = "Place or remove a flag"  # option text in .github/ISSUE_TEMPLATE/minesweeper.yml


# ── State ────────────────────────────────────────────────────

def new_state(games: dict | None = None) -> dict:
    return {
        "rows": ROWS, "cols": COLS, "mines": MINES,
        "mine_cells": [],          # placed on the first move, so it is always safe
        "revealed": [],
        "flags": [],
        "status": "playing",       # playing | won | lost
        "boom": None,
        "moves": 0,
        "players": [],
        "log": [],                 # newest first: {"player", "move", "result"}
        "games": games or {"won": 0, "lost": 0},
    }


def load() -> dict:
    if STATE.exists():
        s = json.loads(STATE.read_text())
        s.setdefault("flags", [])  # games saved before flags existed
        return s
    return new_state()


def save(s: dict) -> None:
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(s, indent=1, sort_keys=True) + "\n")


def neighbours(r: int, c: int):
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            if (dr or dc) and 0 <= r + dr < ROWS and 0 <= c + dc < COLS:
                yield r + dr, c + dc


def count(s: dict, r: int, c: int) -> int:
    mines = {tuple(m) for m in s["mine_cells"]}
    return sum((n in mines) for n in neighbours(r, c))


def place_mines(s: dict, r: int, c: int) -> None:
    safe = {(r, c), *neighbours(r, c)}
    cells = [(i, j) for i in range(ROWS) for j in range(COLS) if (i, j) not in safe]
    s["mine_cells"] = [list(x) for x in random.SystemRandom().sample(cells, MINES)]


def name(r: int, c: int) -> str:
    return f"{COL_NAMES[c]}{r + 1}"


def reveal(s: dict, r: int, c: int, player: str) -> str:
    """Apply a reveal. Returns a short result for the issue reply."""
    if s["status"] != "playing":
        return "over"
    if [r, c] in s["revealed"]:
        return "already"
    if [r, c] in s["flags"]:
        return "flagged"
    if not s["mine_cells"]:
        place_mines(s, r, c)
    mines = {tuple(m) for m in s["mine_cells"]}
    s["moves"] += 1
    if player not in s["players"]:
        s["players"].append(player)

    if (r, c) in mines:
        s["status"], s["boom"] = "lost", [r, c]
        s["games"]["lost"] += 1
        result = "hit a mine"
    else:
        # flood-fill open area
        opened, stack = set(map(tuple, s["revealed"])), [(r, c)]
        while stack:
            cell = stack.pop()
            if cell in opened:
                continue
            opened.add(cell)
            if count(s, *cell) == 0:
                flags = {tuple(f) for f in s["flags"]}
                stack.extend(n for n in neighbours(*cell)
                             if n not in opened and n not in mines and n not in flags)
        new = len(opened) - len(s["revealed"])
        s["revealed"] = sorted(list(x) for x in opened)
        if len(opened) == ROWS * COLS - MINES:
            s["status"] = "won"
            s["games"]["won"] += 1
            result = "cleared the board"
        else:
            n = count(s, r, c)
            result = f"opened {new} square{'s' * (new != 1)}" if new > 1 else (
                f"{n} mine{'s' * (n != 1)} nearby")
    s["log"] = ([{"player": player, "move": name(r, c), "result": result}] + s["log"])[:5]
    return result


def toggle_flag(s: dict, r: int, c: int, player: str) -> str:
    if s["status"] != "playing":
        return "over"
    if [r, c] in s["revealed"]:
        return "already"
    s["moves"] += 1
    if player not in s["players"]:
        s["players"].append(player)
    if [r, c] in s["flags"]:
        s["flags"].remove([r, c])
        result = "removed a flag"
    else:
        s["flags"].append([r, c])
        s["flags"].sort()
        result = "placed a flag"
    s["log"] = ([{"player": player, "move": name(r, c), "result": result}] + s["log"])[:5]
    return result


# ── Tiles ────────────────────────────────────────────────────

# Tiles animate like the rest of the profile (same CSS as build.py): halftone
# dots, mines and flags loop every 6 s; numbers are text, so they drop in once.
# Every square of a kind would share one file and so one timing, so each tile
# is drawn once per board row ("hidden-r3.svg") with that row's delay, which
# makes the board animate as a wave from the top row down.
ROW_DELAY = 0.12  # seconds between board rows


def _svg(body: str) -> str:
    from build import ANIM_CSS  # imported here: build.py imports this module
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{TILE}" height="{TILE}" '
            f'viewBox="0 0 {TILE} {TILE}">{ANIM_CSS}{body}</svg>\n')


def _anim(cls: str, delay: float) -> str:
    return f'class="{cls}" style="--d:{delay:.2f}s"'


def _dots(color: str, opacity: float, d: float, step: float = 5) -> str:
    """Small halftone screen, denser toward the bottom-right, for hidden squares.
    Each row of dots pops a moment after the one above, continuing the board's wave."""
    rows, row, y = [], 0, 2.0
    while y < TILE - 1:
        x, line = 2 + (step / 2) * (row % 2), []
        while x < TILE - 1:
            r = 0.35 + 1.1 * (x + y) / (2 * TILE)
            line.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.2f}"/>')
            x += step
        rows.append(f'<g {_anim("p", d + ROW_DELAY * y / TILE)}>{"".join(line)}</g>')
        y += step / 2
        row += 1
    return f'<g fill="{color}" opacity="{opacity}">{"".join(rows)}</g>'


def _burst(color: str, d: float) -> str:
    """A mine: a halftone dot burst that pops in and out."""
    out, c = [], TILE / 2
    for ring, (rad, size, n) in enumerate([(0, 4.2, 1), (5.5, 1.9, 8), (9.5, 1.2, 12)]):
        for i in range(n):
            a = 2 * math.pi * i / n + ring * 0.2
            out.append(f'<circle cx="{c + rad * math.cos(a):.1f}" cy="{c + rad * math.sin(a):.1f}" r="{size}"/>')
    return f'<g fill="{color}"><g {_anim("p", d)}>{"".join(out)}</g></g>'


def _flag(color: str, d: float | None = None) -> str:
    """A pennant on a pole; with a delay, the pennant drops down the pole on the loop."""
    pennant = '<path d="M13.2 7.5 L24 12 L13.2 16.5 Z"/>'
    if d is not None:
        pennant = f'<path {_anim("g", d)} d="M13.2 7.5 L24 12 L13.2 16.5 Z"/>'
    return (f'<g fill="{color}"><rect x="11" y="7" width="2.2" height="17" rx="1"/>{pennant}'
            f'<rect x="8" y="23" width="9" height="2.4" rx="1.2"/></g>')


def tile(kind: str, row: int) -> str:
    """Image path for a tile in a given board row."""
    return f"./assets/ms/{kind}-r{row}.svg"


def draw_tiles() -> None:
    TILES.mkdir(parents=True, exist_ok=True)
    for old in TILES.glob("*.svg"):
        old.unlink()
    box = f'<rect x="1" y="1" width="{TILE - 2}" height="{TILE - 2}" rx="5"'
    paper = f'{box} fill="{PAPER}" stroke="{EDGE}"/>'
    for row in range(ROWS):
        d = 0.1 + ROW_DELAY * row
        tiles = {
            "hidden": f'{box} fill="{INK}"/>' + _dots("#ffffff", 0.35, d),
            "open": paper,
            "mine": paper + _burst(INK, d),
            "boom": f'{box} fill="{INK}"/>' + _burst("#ffffff", d),
            "flag": f'{box} fill="{INK}"/>' + _dots("#ffffff", 0.18, d) + _flag("#ffffff", d),
            "wrongflag": (paper + _flag(INK)
                          + f'<path d="M8 8 L24 24 M24 8 L8 24" stroke="{INK}" stroke-width="2.2" '
                            f'stroke-linecap="round" opacity=".85"/>'),
        }
        for n in range(1, 9):
            tiles[str(n)] = (paper + f'<g {_anim("a", d)}>'
                             f'<text x="16" y="22" text-anchor="middle" font-family="ui-monospace,SFMono-Regular,'
                             f'Menlo,Consolas,monospace" font-size="17" font-weight="700" fill="{INK}" '
                             f'opacity="{0.55 + 0.06 * n:.2f}">{n}</text></g>')
        for k, body in tiles.items():
            (TILES / f"{k}-r{row}.svg").write_text(_svg(body))


# ── README section ───────────────────────────────────────────

def issue_url(title: str) -> str:
    """Link to the Minesweeper issue form with the title filled in."""
    return f"https://github.com/{REPO}/issues/new?template=minesweeper.yml&title={quote(title, safe='')}"


def section() -> str:
    s = load()
    revealed = {tuple(x) for x in s["revealed"]}
    mines = {tuple(m) for m in s["mine_cells"]}
    flags = {tuple(f) for f in s["flags"]}
    over = s["status"] != "playing"
    rows = []
    for r in range(ROWS):
        cells = []
        for c in range(COLS):
            if (r, c) in revealed:
                n = count(s, r, c)
                cells.append(f'<img src="{tile(n if n else "open", r)}" width="{TILE}" alt="{name(r, c)} open, {n}">')
            elif over:
                if (r, c) in mines:
                    # a win shows every mine as flagged; a loss shows the mines,
                    # keeping the ones players had correctly flagged
                    kind = ("boom" if s["boom"] == [r, c] else
                            "flag" if s["status"] == "won" or (r, c) in flags else "mine")
                elif (r, c) in flags:
                    kind = "wrongflag"
                else:
                    kind = "hidden"
                cells.append(f'<img src="{tile(kind, r)}" width="{TILE}" alt="{name(r, c)} {kind}">')
            else:
                kind, label = (("flag", f"{name(r, c)} flagged") if (r, c) in flags
                               else ("hidden", f"Play {name(r, c)}"))
                cells.append(f'<a href="{issue_url(f"minesweeper|{name(r, c)}")}">'
                             f'<img src="{tile(kind, r)}" width="{TILE}" alt="{label}"></a>')
        rows.append("".join(cells))
    board = "<br>\n".join(rows)

    if s["status"] == "playing":
        nf = len(s["flags"])
        status = (f"{MINES} mines hidden · {nf} flag{'s' * (nf != 1)} placed · "
                  f"{s['moves']} move{'s' * (s['moves'] != 1)} so far · "
                  f"{len(s['players'])} player{'s' * (len(s['players']) != 1)}")
        how = ("Click a blue square, choose <b>Open</b> or <b>Flag</b>, and press <b>Create</b>. "
               "A bot plays your move and updates this board in about a minute. "
               "Click a flagged square to remove its flag.")
    else:
        verdict = "Board cleared! 🎉" if s["status"] == "won" else "Boom. Someone hit a mine."
        status = f"{verdict} {s['moves']} moves by {len(s['players'])} player{'s' * (len(s['players']) != 1)}."
        new_body = quote("Just press **Create**. A bot starts a fresh board on the profile in about a minute.", safe="")
        new_url = f"https://github.com/{REPO}/issues/new?title={quote('minesweeper|new', safe='')}&body={new_body}"
        how = f'<a href="{new_url}"><b>Start a new game →</b></a>'

    log = ""
    if s["log"]:
        items = "".join(f'<tr><td><a href="https://github.com/{e["player"]}">{e["player"]}</a></td>'
                        f'<td><code>{e["move"]}</code></td><td>{e["result"]}</td></tr>' for e in s["log"])
        log = f"\n\n<details><summary>Last moves</summary>\n\n<table>{items}</table>\n\n</details>"
    record = f"Games cleared: {s['games']['won']} · lost: {s['games']['lost']}"

    return (f"### Minesweeper\n\n<p align=\"center\">{how}</p>\n\n"
            f"<p align=\"center\">\n{board}\n</p>\n\n"
            f"<p align=\"center\"><sub>{status}<br>{record}</sub></p>{log}\n")


# ── Moves from issues ────────────────────────────────────────

def move_from_env() -> int:
    title = os.environ.get("ISSUE_TITLE", "").strip()
    body_lines = {line.strip() for line in os.environ.get("ISSUE_BODY", "").splitlines()}
    player = os.environ.get("PLAYER", "")
    if not re.fullmatch(r"[A-Za-z0-9-]{1,39}", player):
        player = "someone"
    profile = f"https://github.com/{REPO.split('/')[0]}"
    s = load()

    if NEW_RE.match(title):
        if s["status"] == "playing":
            reply = f"A game is still in progress, so I kept it going. [Back to the board]({profile})"
        else:
            save(new_state(s["games"]))
            reply = f"New game started. Good luck! [Open the board]({profile})"
        REPLY.write_text(reply + "\n")
        return 0

    m = MOVE_RE.match(title)
    if not m:
        REPLY.write_text("I couldn't read that move. Use the squares on the profile to play.\n")
        return 0
    c, r = COL_NAMES.index(m.group(2)), int(m.group(3)) - 1
    wants_flag = m.group(1) == "flag" or (m.group(1) is None and FLAG_CHOICE in body_lines)
    result = (toggle_flag if wants_flag else reveal)(s, r, c, player)
    save(s)
    cell = name(r, c)
    reply = {
        "flagged": f"{cell} has a flag on it, so I left it closed. To open it, remove the flag first "
                   f"(choose **{FLAG_CHOICE}**). [Back to the board]({profile})",
        "placed a flag": f"🚩 Flag placed on {cell}. [Back to the board]({profile})",
        "removed a flag": f"Flag removed from {cell}. [Back to the board]({profile})",
        "over": f"This game is already over. [Start a new one]({profile}) from the profile.",
        "already": f"{cell} is already open. [Pick another square]({profile}).",
        "hit a mine": f"💥 {cell} was a mine. Game over! [Start a new game]({profile}).",
        "cleared the board": f"🎉 You opened {cell} and cleared the board! [See it]({profile}).",
    }.get(result, f"You opened {cell}: {result}. [Back to the board]({profile})")
    REPLY.write_text(reply + "\n")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "move":
        sys.exit(move_from_env())
    elif cmd == "tiles":
        draw_tiles()
    elif cmd == "new":
        save(new_state(load()["games"]))
    else:
        sys.exit(__doc__)
