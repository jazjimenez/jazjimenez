#!/usr/bin/env python3
"""Minesweeper for the profile README, played through GitHub issues.

Each hidden square in the README links to a new issue titled
"minesweeper|reveal|C4". The minesweeper workflow runs

    python minesweeper.py move            # reads ISSUE_TITLE and PLAYER from the env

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
MOVE_RE = re.compile(r"^minesweeper\|(reveal)\|([A-I])([1-9])$")
NEW_RE = re.compile(r"^minesweeper\|new$")


# ── State ────────────────────────────────────────────────────

def new_state(games: dict | None = None) -> dict:
    return {
        "rows": ROWS, "cols": COLS, "mines": MINES,
        "mine_cells": [],          # placed on the first move, so it is always safe
        "revealed": [],
        "status": "playing",       # playing | won | lost
        "boom": None,
        "moves": 0,
        "players": [],
        "log": [],                 # newest first: {"player", "move", "result"}
        "games": games or {"won": 0, "lost": 0},
    }


def load() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text())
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
                stack.extend(n for n in neighbours(*cell) if n not in opened and n not in mines)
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


# ── Tiles ────────────────────────────────────────────────────

def _svg(body: str) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{TILE}" height="{TILE}" '
            f'viewBox="0 0 {TILE} {TILE}">{body}</svg>\n')


def _dots(color: str, opacity: float, step: float = 5) -> str:
    """Small halftone screen, denser toward the bottom-right, for hidden squares."""
    out, row, y = [], 0, 2.0
    while y < TILE - 1:
        x = 2 + (step / 2) * (row % 2)
        while x < TILE - 1:
            k = (x + y) / (2 * TILE)
            r = 0.35 + 1.1 * k
            out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.2f}"/>')
            x += step
        y += step / 2
        row += 1
    return f'<g fill="{color}" opacity="{opacity}">{"".join(out)}</g>'


def _burst(color: str) -> str:
    """A mine: a halftone dot burst."""
    out, c = [], TILE / 2
    for ring, (rad, size, n) in enumerate([(0, 4.2, 1), (5.5, 1.9, 8), (9.5, 1.2, 12)]):
        for i in range(n):
            a = 2 * math.pi * i / n + ring * 0.2
            out.append(f'<circle cx="{c + rad * math.cos(a):.1f}" cy="{c + rad * math.sin(a):.1f}" r="{size}"/>')
    return f'<g fill="{color}">{"".join(out)}</g>'


def draw_tiles() -> None:
    TILES.mkdir(parents=True, exist_ok=True)
    box = f'<rect x="1" y="1" width="{TILE - 2}" height="{TILE - 2}" rx="5"'
    tiles = {
        "hidden": f'{box} fill="{INK}"/>' + _dots("#ffffff", 0.35),
        "open": f'{box} fill="{PAPER}" stroke="{EDGE}"/>',
        "mine": f'{box} fill="{PAPER}" stroke="{EDGE}"/>' + _burst(INK),
        "boom": f'{box} fill="{INK}"/>' + _burst("#ffffff"),
    }
    for n in range(1, 9):
        tiles[str(n)] = (f'{box} fill="{PAPER}" stroke="{EDGE}"/>'
                         f'<text x="16" y="22" text-anchor="middle" font-family="ui-monospace,SFMono-Regular,'
                         f'Menlo,Consolas,monospace" font-size="17" font-weight="700" fill="{INK}" '
                         f'opacity="{0.55 + 0.06 * n:.2f}">{n}</text>')
    for k, body in tiles.items():
        (TILES / f"{k}.svg").write_text(_svg(body))


# ── README section ───────────────────────────────────────────

def issue_url(title: str) -> str:
    body = ("Just press **Create** (or **Submit new issue**) without changing anything. "
            "A bot plays your move and updates the board on the profile in about a minute.")
    return f"https://github.com/{REPO}/issues/new?title={quote(title, safe='')}&body={quote(body, safe='')}"


def section() -> str:
    s = load()
    revealed = {tuple(x) for x in s["revealed"]}
    mines = {tuple(m) for m in s["mine_cells"]}
    over = s["status"] != "playing"
    rows = []
    for r in range(ROWS):
        cells = []
        for c in range(COLS):
            if (r, c) in revealed:
                n = count(s, r, c)
                cells.append(f'<img src="./assets/ms/{n if n else "open"}.svg" width="{TILE}" alt="{name(r, c)} open, {n}">')
            elif over and (r, c) in mines:
                kind = "boom" if s["boom"] == [r, c] else "mine"
                cells.append(f'<img src="./assets/ms/{kind}.svg" width="{TILE}" alt="{name(r, c)} mine">')
            elif over:
                cells.append(f'<img src="./assets/ms/hidden.svg" width="{TILE}" alt="{name(r, c)} hidden">')
            else:
                cells.append(f'<a href="{issue_url(f"minesweeper|reveal|{name(r, c)}")}">'
                             f'<img src="./assets/ms/hidden.svg" width="{TILE}" alt="Open {name(r, c)}"></a>')
        rows.append("".join(cells))
    board = "<br>\n".join(rows)

    if s["status"] == "playing":
        status = (f"{MINES} mines hidden · {s['moves']} move{'s' * (s['moves'] != 1)} so far · "
                  f"{len(s['players'])} player{'s' * (len(s['players']) != 1)}")
        how = ("Click any blue square to open it. Each click opens a GitHub issue: press <b>Create</b> "
               "and a bot plays your move and updates this board in about a minute.")
    else:
        verdict = "Board cleared! 🎉" if s["status"] == "won" else "Boom. Someone hit a mine."
        status = f"{verdict} {s['moves']} moves by {len(s['players'])} player{'s' * (len(s['players']) != 1)}."
        how = f'<a href="{issue_url("minesweeper|new")}"><b>Start a new game →</b></a>'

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
    result = reveal(s, r, c, player)
    save(s)
    cell = name(r, c)
    reply = {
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
