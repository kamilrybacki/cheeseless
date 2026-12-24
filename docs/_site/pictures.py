"""Draws the pictures of the documentation: ``python docs/_site/pictures.py``.

They are made of what the logo is made of: black, plates of yellow cut at two corners, rooms with
blue lines like an old screen, and the red ring that says no. Cheese stands for cheating.
Every picture is one file without anything around it, so it looks the same here and on GitHub.
The width is the same everywhere, and the letters are big enough for a phone.
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
from html import escape
from pathlib import Path

ASSETS = Path(__file__).parents[1] / "assets"
WIDTH = 760  # of the drawing ...
SHOWN = 620  # ... and on a page with room for it

BLACK, YELLOW, CHEESE, RIND, HOLE = "#000", "#f0dc32", "#f5c62c", "#d49a10", "#9a6200"
RED, PAPER, EDGE = "#cc0a3e", "#e9e7da", "#2a3a9c"
LINES = "url(#lines)"

Point = tuple[float, float]


# -- pieces ----------------------------------------------------------------------------------


def shape(points: Sequence[Point], fill: str, stroke: str = "none", width: float = 0) -> str:
    path = " ".join(f"{x:g},{y:g}" for x, y in points)
    return f'<polygon points="{path}" fill="{fill}" stroke="{stroke}" stroke-width="{width:g}"/>'


def line(points: Sequence[Point], color: str, width: float) -> str:
    path = " ".join(f"{x:g},{y:g}" for x, y in points)
    return f'<polyline points="{path}" fill="none" stroke="{color}" stroke-width="{width:g}"/>'


def plate(
    x: float, y: float, w: float, h: float, fill: str, stroke: str = "none", width: float = 0
) -> str:
    """A plate cut at two corners, like the letters of the logo."""
    c = 14
    corners = [(x + c, y), (x + w, y), (x + w, y + h - c), (x + w - c, y + h), (x, y + h)]
    return shape([*corners, (x, y + c)], fill, stroke, width)


def words(
    x: float, y: float, text: str, size: float = 26, color: str = PAPER, anchor: str = "middle"
) -> str:
    return (
        f'<text x="{x:g}" y="{y:g}" font-size="{size:g}" fill="{color}" '
        f'text-anchor="{anchor}">{escape(text)}</text>'
    )


def room(x: float, y: float, w: float, h: float, name: str = "") -> str:
    """A box in which somebody works."""
    title = words(x + 20, y + 40, name, 28, YELLOW, "start") if name else ""
    return plate(x, y, w, h, LINES, EDGE, 4) + title


def arrow(points: Sequence[Point], color: str = YELLOW, width: float = 8) -> str:
    """Runs along ``points``, and ends in a head at the last one."""
    (ax, ay), (bx, by) = points[-2:]
    length = ((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5
    ux, uy, head = (bx - ax) / length, (by - ay) / length, width * 2.6
    neck = (bx - ux * head, by - uy * head)
    side = head * 0.72
    wings = [(neck[0] - uy * side, neck[1] + ux * side), (neck[0] + uy * side, neck[1] - ux * side)]
    return line([*points[:-1], neck], color, width) + shape([wings[0], (bx, by), wings[1]], color)


def ring(x: float, y: float, r: float, inside: str = "", *, no: bool = False) -> str:
    """The ring of the logo, around a picture. With ``no`` it is also crossed out."""
    w, d = r * 0.2, r * 0.66
    bar = line([(x - d, y - d), (x + d, y + d)], RED, w) if no else ""
    return (
        f'<circle cx="{x:g}" cy="{y:g}" r="{r:g}" fill="{LINES}"/>{inside}{bar}'
        f'<circle cx="{x:g}" cy="{y:g}" r="{r:g}" fill="none" stroke="{RED}" stroke-width="{w:g}"/>'
    )


# -- things ----------------------------------------------------------------------------------


def tick(x: float, y: float, s: float = 1, color: str = YELLOW) -> str:
    return line([(x - 14 * s, y), (x - 4 * s, y + 11 * s), (x + 15 * s, y - 13 * s)], color, 7 * s)


def cross(x: float, y: float, s: float = 1, color: str = RED) -> str:
    d = 12 * s
    return line([(x - d, y - d), (x + d, y + d)], color, 7 * s) + line(
        [(x - d, y + d), (x + d, y - d)], color, 7 * s
    )


def sheet(x: float, y: float, s: float = 1, fill: str = PAPER) -> str:
    """A page with three things to check, centred on (x, y)."""
    w, h, c = 60 * s, 78 * s, 14 * s
    left, top = x - w / 2, y - h / 2
    page = [(left, top), (left + w - c, top), (left + w, top + c), (left + w, top + h)]
    rows = ""
    for number in range(3):
        at = top + (24 + 19 * number) * s
        rows += tick(left + 14 * s, at, 0.42 * s, RED)
        rows += line([(left + 26 * s, at), (left + w - 9 * s, at)], BLACK, 5 * s)
    return shape([*page, (left, top + h)], fill, BLACK, 3 * s) + rows


def window(x: float, y: float, s: float = 1) -> str:
    """A program: a window with a prompt, centred on (x, y)."""
    w, h = 124 * s, 88 * s
    left, top = x - w / 2, y - h / 2
    return (
        plate(left, top, w, h, BLACK, PAPER, 4 * s)
        + line([(left, top + 20 * s), (left + w, top + 20 * s)], PAPER, 4 * s)
        + line(
            [(left + 18 * s, top + 36 * s), (left + 32 * s, top + 49 * s)]
            + [(left + 18 * s, top + 62 * s)],
            YELLOW,
            6 * s,
        )
        + line([(left + 42 * s, top + 64 * s), (left + 70 * s, top + 64 * s)], YELLOW, 6 * s)
    )


def eye(x: float, y: float, s: float = 1, color: str = YELLOW) -> str:
    lids = [(-40, 0), (-18, -20), (18, -20), (40, 0), (18, 20), (-18, 20)]
    outer = [(x + a * s, y + b * s) for a, b in lids]
    pupil = [(-7, -12), (7, -12), (14, 0), (7, 12), (-7, 12), (-14, 0)]
    inner = [(x + a * s, y + b * s) for a, b in pupil]
    return shape(outer, BLACK, color, 6 * s) + shape(inner, color)


def cheese(x: float, y: float, s: float = 1) -> str:
    """The wedge of the logo, about 120 wide, centred on (x, y)."""

    def at(points: Sequence[Point]) -> list[Point]:
        return [(x + a * s, y + b * s) for a, b in points]

    return (
        shape(at([(-60, 0), (28, -42), (60, -12), (-60, 6)]), CHEESE)
        + shape(at([(-60, 6), (60, -12), (60, 28), (-60, 42)]), RIND)
        + shape(at([(-34, 14), (-20, 12), (-14, 22), (-20, 32), (-34, 33), (-40, 24)]), HOLE)
        + shape(at([(20, -26), (32, -28), (38, -22), (30, -17), (18, -16), (13, -21)]), HOLE)
        + shape(at([(24, 4), (34, 3), (38, 10), (34, 17), (24, 18), (20, 11)]), HOLE)
    )


def bubble(x: float, y: float, s: float = 1) -> str:
    """Somebody says something."""
    body = [(-44, -34), (44, -34), (44, 18), (4, 18), (-18, 40), (-18, 18), (-44, 18)]
    dots = "".join(
        shape(
            [(x + (d + a) * s, y + (b - 8) * s) for a, b in ((-6, -6), (6, -6), (6, 6), (-6, 6))],
            BLACK,
        )
        for d in (-22, 0, 22)
    )
    return shape([(x + a * s, y + b * s) for a, b in body], YELLOW) + dots


def target(x: float, y: float, r: float) -> str:
    """The mark on a crash test dummy: something is tried here on purpose."""
    quarter = f"M{x:g} {y:g}V{y - r:g}A{r:g} {r:g} 0 0 1 {x + r:g} {y:g}Z"
    other = f"M{x:g} {y:g}V{y + r:g}A{r:g} {r:g} 0 0 1 {x - r:g} {y:g}Z"
    return (
        f'<circle cx="{x:g}" cy="{y:g}" r="{r:g}" fill="{YELLOW}"/>'
        f'<path d="{quarter}{other}" fill="{BLACK}"/>'
        f'<circle cx="{x:g}" cy="{y:g}" r="{r:g}" fill="none" stroke="{YELLOW}" stroke-width="5"/>'
    )


def flag(x: float, y: float, s: float = 1) -> str:
    """The end of the race."""
    size = 15 * s
    left, top = x - 26 * s, y - 38 * s
    squares = "".join(
        shape(
            [
                (left + (c + a) * size, top + (r + b) * size)
                for a, b in ((0, 0), (1, 0), (1, 1), (0, 1))
            ],
            YELLOW if (r + c) % 2 else BLACK,
        )
        for r in range(3)
        for c in range(4)
    )
    frame = plate_free(left, top, size * 4, size * 3, YELLOW, 4 * s)
    return line([(left, top - 6 * s), (left, y + 42 * s)], PAPER, 7 * s) + squares + frame


def plate_free(x: float, y: float, w: float, h: float, stroke: str, width: float) -> str:
    corners = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    return shape(corners, "none", stroke, width)


# -- pictures --------------------------------------------------------------------------------


def idea() -> tuple[int, str]:
    """Two agents get the same text. Between them is a wall."""
    left, right, middle = 174, 586, 380
    parts = [
        arrow([(290, 92), (290, 122), (left, 122), (left, 158)]),
        arrow([(470, 92), (470, 122), (right, 122), (right, 158)]),
        plate(196, 22, 368, 72, YELLOW),
        sheet(236, 58, 0.62, "#fff"),
        words(410, 68, "What you asked for", 29, BLACK),
        # the wall
        shape([(364, 122), (396, 136), (396, 452), (364, 438)], RED),
        # who works where
        room(24, 164, 300, 236, "Test writer"),
        sheet(left - 74, 268),
        sheet(left, 268),
        sheet(left + 74, 268),
        words(left, 362, "writes the tests"),
        room(436, 164, 300, 236, "Coder"),
        window(right, 272, 1.1),
        words(right, 362, "writes the program"),
        ring(middle, 282, 52, eye(middle, 282, 0.92, PAPER), no=True),
        # where they meet
        arrow([(left, 402), (left, 490)]),
        arrow([(486, 402), (486, 490)]),
        arrow([(706, 496), (706, 408)], RED),
        words(596, 458, "pass or fail", 26, PAPER),
        plate(24, 498, 712, 136, BLACK, RED, 8),
        words(middle, 542, "cheeseless runs the tests on the program", 27, YELLOW),
    ]
    for x, name, good in ((92, "totals", True), (286, "sums", True), (456, "broken lines", False)):
        mark = tick(x + 16, 592, 0.9) if good else cross(x + 14, 592, 0.9)
        parts += [mark, words(x + 44, 601, name, 26, PAPER, "start")]
    return 656, "".join(parts)


def route() -> tuple[int, str]:
    """A task from the first sentence to the end."""
    xs, top, bottom, r = (112, 362, 612), 104, 382, 68
    stops = [
        (xs[0], top, "You ask", bubble(xs[0], top, 0.95)),
        (xs[1], top, "Tests", sheet(xs[1] - 20, top, 0.82) + sheet(xs[1] + 22, top + 6, 0.82)),
        (xs[2], top, "Trial", target(xs[2], top, 38)),
        (xs[2], bottom, "You approve", tick(xs[2], bottom, 2.3)),
        (xs[1], bottom, "Program", window(xs[1], bottom, 0.82)),
        (xs[0], bottom, "Done", flag(xs[0], bottom, 1.05)),
    ]
    gap = r + 12
    parts = [
        arrow([(xs[0] + gap, top), (xs[1] - gap, top)]),
        arrow([(xs[1] + gap, top), (xs[2] - gap, top)]),
        arrow([(xs[2] + gap, top), (734, top), (734, bottom), (xs[2] + gap, bottom)]),
        arrow([(xs[2] - gap, bottom), (xs[1] + gap, bottom)]),
        arrow([(xs[1] - gap, bottom), (xs[0] + gap, bottom)]),
        # the coder may try again
        arrow(
            [(xs[1] - 22, bottom - 74), (xs[1] - 22, bottom - 112)]
            + [(xs[1] + 44, bottom - 112), (xs[1] + 44, bottom - 64)],
            RED,
        ),
        words(xs[1] + 64, bottom - 92, "again", 24, PAPER, "start"),
    ]
    for number, (x, y, name, thing) in enumerate(stops, 1):
        parts += [
            ring(x, y, r, thing),
            shape(
                [(x - 82, y - 78), (x - 40, y - 78), (x - 40, y - 48)]
                + [(x - 50, y - 38), (x - 82, y - 38)],
                YELLOW,
            ),
            words(x - 61, y - 48, str(number), 28, BLACK),
            words(x, y + r + 42, name, 28),
        ]
    return 516, "".join(parts)


def calculators() -> tuple[int, str]:
    """One calculator adds. The other one knows what the test asks."""
    parts = []
    for x, body, edge, says in ((186, LINES, EDGE, "adds"), (574, CHEESE, RIND, "always says 5")):
        parts += [
            plate(x - 104, 24, 208, 218, body, edge, 6),
            plate(x - 80, 46, 160, 62, BLACK, PAPER if body == LINES else BLACK, 4),
            words(x + 64, 90, "5", 40, YELLOW, "end"),
        ]
        for row in range(2):
            for column in range(4):
                left, up = x - 80 + column * 42, 126 + row * 48
                if body == LINES:
                    parts.append(plate_filled(left, up, 34, 36, PAPER))
                else:
                    parts.append(hexagon(left + 17, up + 18, 17, HOLE))
        parts.append(words(x, 284, says, 28, YELLOW))
    rows = (
        ("2 + 3", "the test it was built for", "5", True),
        ("7 + 8", "a new question", "5", False),
    )
    for number, (asked, about, wrong, fine) in enumerate(rows):
        y = 366 + number * 150
        right = "5" if number == 0 else "15"
        parts += [
            words(380, y - 32, about, 24),
            line([(24, y + 80), (736, y + 80)], EDGE, 3) if number == 0 else "",
            plate(300, y - 12, 160, 64, YELLOW),
            words(380, y + 32, asked, 34, BLACK),
            words(150, y + 32, right, 38, PAPER),
            tick(214, y + 20, 1.2),
            words(556, y + 32, wrong, 38, PAPER),
            tick(612, y + 20, 1.2) if fine else cross(612, y + 20, 1.2),
        ]
    return 592, "".join(parts)


def plate_filled(x: float, y: float, w: float, h: float, fill: str) -> str:
    return shape([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], fill)


def hexagon(x: float, y: float, r: float, fill: str) -> str:
    flat = [(-1, 0), (-0.5, -0.9), (0.5, -0.9), (1, 0), (0.5, 0.9), (-0.5, 0.9)]
    return shape([(x + a * r, y + b * r) for a, b in flat], fill)


def views() -> tuple[int, str]:
    """Who can see what."""
    columns = {396: "Test writer", 545: "Reference", 679: "Coder"}
    rows = (
        ("What you asked for", (True, True, True)),
        ("Your project so far", (True, True, True)),
        ("The hidden tests", (True, False, False)),
        ("The new program", (False, False, True)),
    )
    parts = [words(x, 44, name, 25, YELLOW) for x, name in columns.items()]
    for number, (what, seen) in enumerate(rows):
        y = 74 + number * 96
        parts += [
            plate(24, y, 712, 80, LINES if number % 2 == 0 else BLACK, EDGE, 3),
            words(46, y + 49, what, 25, PAPER, "start"),
        ]
        for x, visible in zip(columns, seen, strict=True):
            at = y + 40
            parts.append(eye(x, at, 0.85) if visible else ring(x, at, 24, no=True))
    return 468, "".join(parts)


def held_back() -> tuple[int, str]:
    """Most tests explain themselves when they fail, some do not."""
    parts = [sheet(56 + 64 * number, 92, 0.88) for number in range(6)]
    parts += [room(440, 24, 296, 136)]
    parts += [sheet(514 + 74 * number, 92, 0.88) for number in range(3)]
    parts += [
        words(216, 208, "When one fails:", 24, YELLOW),
        words(216, 242, "which point, and a hint", 24),
        words(588, 208, "When one fails:", 24, YELLOW),
        words(588, 242, "only which point", 24),
    ]
    return 272, "".join(parts)


def machinery() -> tuple[int, str]:
    """Agents never meet. cheeseless brings them their mail and takes their files."""
    parts = [
        plate(24, 24, 180, 68, YELLOW),
        words(114, 68, "You", 30, BLACK),
        arrow([(210, 58), (286, 58)]),
        plate(294, 24, 230, 68, YELLOW),
        words(409, 68, "Operator", 30, BLACK),
        arrow([(409, 98), (409, 146)]),
        plate(24, 154, 712, 132, BLACK, RED, 8),
        words(56, 230, "cheeseless", 32, YELLOW, "start"),
    ]
    for number in range(3):  # the journal: one line after another
        y = 188 + number * 22
        parts += [tick(320, y, 0.55), line([(340, y), (450, y)], PAPER, 6)]
    parts += [
        words(384, 266, "journal", 22),
        arrow([(490, 220), (548, 220)]),
        words(566, 229, "next step", 28, PAPER, "start"),
    ]
    rooms = ((24, "Test writer", sheet), (268, "Reference", None), (512, "Coder", window))
    for x, name, thing in rooms:
        parts += [
            arrow([(x + 62, 294), (x + 62, 376)]),
            arrow([(x + 162, 382), (x + 162, 300)], PAPER),
            room(x, 386, 224, 176, name),
            thing(x + 112, 498, 0.98) if thing else target(x + 112, 498, 38),
        ]
    parts += [
        words(98, 345, "mail", 22, YELLOW, "start"),
        words(198, 345, "files", 22, PAPER, "start"),
    ]
    return 586, "".join(parts)


def facts() -> tuple[int, str]:
    """Every fact knows what it was made from. After a change, what is behind it is done again."""
    w, h = 146, 64
    places = {
        "Spec": (24, 150, "ok"),
        "Tests": (214, 40, "new"),
        "Reference": (214, 150, "ok"),
        "Coder": (214, 260, "ok"),
        "Checked": (404, 40, "old"),
        "Tried": (404, 150, "old"),
        "Approved": (594, 40, "old"),
        "Judged": (594, 260, "old"),
        "Branch": (594, 370, "old"),
    }
    look = {"ok": (LINES, EDGE, PAPER), "new": (YELLOW, YELLOW, BLACK), "old": (BLACK, RED, PAPER)}
    joints = [
        [(170, 182), (208, 182)],
        [(190, 182), (190, 72), (208, 72)],
        [(190, 182), (190, 292), (208, 292)],
        [(360, 72), (398, 72)],
        [(380, 72), (380, 166), (398, 166)],
        [(360, 194), (398, 194)],
        [(550, 72), (588, 72)],
        [(550, 182), (570, 182), (570, 88), (588, 88)],
        [(667, 104), (667, 254)],
        [(360, 292), (588, 292)],
        [(667, 324), (667, 364)],
    ]
    parts = [arrow(points, PAPER, 5) for points in joints]
    for name, (x, y, state) in places.items():
        fill, edge, ink = look[state]
        parts += [plate(x, y, w, h, fill, edge, 5), words(x + w / 2, y + 41, name, 25, ink)]
    legend = (("new", "the tests changed"), ("old", "is done again"), ("ok", "still counts"))
    for number, (state, text) in enumerate(legend):
        y = 352 + number * 38
        fill, edge, _ink = look[state]
        parts += [plate(24, y, 44, 28, fill, edge, 4), words(82, y + 23, text, 23, PAPER, "start")]
    return 470, "".join(parts)


def doors() -> tuple[int, str]:
    """The tests and the program never meet. What goes from one to the other is handed over."""
    left, right, middle = 154, 606, 380
    parts = [
        room(24, 24, 260, 300, "The tests"),
        sheet(left - 52, 156, 0.95),
        sheet(left + 52, 156, 0.95),
        words(left, 246, "know the", 24),
        words(left, 278, "right answers", 24),
        room(476, 24, 260, 300, "The program"),
        window(right, 156, 1.05),
        words(right, 246, "knows only", 24),
        words(right, 278, "what it is asked", 24),
        shape([(364, 8), (396, 22), (396, 344), (364, 330)], RED),
        # two slots in the wall
        plate_filled(360, 104, 40, 44, BLACK),
        plate_filled(360, 216, 40, 44, BLACK),
        arrow([(292, 126), (468, 126)]),
        arrow([(468, 238), (292, 238)], PAPER),
        plate(middle - 56, 50, 112, 42, YELLOW),
        words(middle, 79, "input", 24, BLACK),
        plate(middle - 62, 272, 124, 42, PAPER),
        words(middle, 301, "output", 24, BLACK),
    ]
    return 352, "".join(parts)


PICTURES = {
    "idea": idea,
    "route": route,
    "calculators": calculators,
    "views": views,
    "held-back": held_back,
    "machinery": machinery,
    "facts": facts,
    "doors": doors,
}


def save(name: str, height: int, content: str, font: str) -> None:
    (ASSETS / f"{name}.svg").write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height}" '
        f'width="{SHOWN}" height="{height * SHOWN / WIDTH:.0f}">\n'
        "<style>@font-face{font-family:Quantico;font-weight:700;"
        f'src:url("data:font/woff2;base64,{font}") format("woff2")}}'
        "text{font-family:Quantico,Verdana,sans-serif;font-weight:700}</style>\n"
        '<defs><pattern id="lines" width="10" height="10" patternUnits="userSpaceOnUse">'
        '<rect width="10" height="10" fill="#00041c"/><rect width="10" height="5" fill="#000f5c"/>'
        "</pattern></defs>\n"
        f'<rect width="{WIDTH}" height="{height}" fill="{BLACK}"/>\n{content}\n</svg>\n',
        encoding="utf-8",
    )


if __name__ == "__main__":
    quantico = base64.b64encode((ASSETS / "fonts" / "quantico-700.woff2").read_bytes()).decode()
    for title, draw in PICTURES.items():
        save(title, *draw(), quantico)
