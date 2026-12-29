#!/usr/bin/env python3
"""Draws the site's seal (ADR 0023): 나무로인, the site's name and 인 ("seal"),
cut as paper from a red field and carved by hand, once, from a fixed seed.
Writes it three ways, each committed:

    services/app/src/seal-drawing.ts   the drawing seal.tsx renders, colored
                                       by the tokens through seal.css
    services/app/src/favicon.svg       the favicon, in the tokens' colors,
                                       the night's under prefers-color-scheme
    services/app/public/favicon.ico    the same at 16, 32 and 48 px, in the
                                       light colors, for clients that ask for
                                       /favicon.ico without a link

    python3 tools/seal/draw.py

Run again only to redraw the seal, or after the seal's tokens change in
tokens.css, which the favicons copy; then review what it wrote. CI doesn't
run it. Standard library only: it rasterizes the favicon.ico's images itself.

Every random draw is made in the order the drawing was first made, so the
same seed always gives the same seal.
"""

from __future__ import annotations

import math
import random
import re
import struct
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "services" / "app"
TOKENS = APP / "src" / "styles" / "tokens.css"
DRAWING_TS = APP / "src" / "seal-drawing.ts"
FAVICON_SVG = APP / "src" / "favicon.svg"
FAVICON_ICO = APP / "public" / "favicon.ico"

SEED = 77

# --- The letters --------------------------------------------------------------
# The seal is drawn 100 x 100. Each syllable has a cell of its own, 나무 over
# 로인, and is drawn in 40 x 40 glyph units, scaled to fill its cell.
W = 6.0                 # stroke width, in glyph units
CELL, GAP = 36.0, 3.0   # a cell's size and the gap between cells, in seal units
X0 = 12.5               # the first cell's corner
ORIGINS = {"na": (X0, X0), "mu": (X0 + CELL + GAP, X0),
           "ro": (X0, X0 + CELL + GAP), "in": (X0 + CELL + GAP, X0 + CELL + GAP)}
SCALE = CELL / 40       # glyph units to seal units

# Each letter's strokes, as centerlines in its cell. Each segment becomes a
# bar with square ends, half the stroke width past each end.
GLYPHS = {
    "na": [[(3, 3), (3, 37), (22, 37)],                              # ㄴ
           [(31, 3), (31, 37)], [(31, 19.5), (37, 19.5)]],           # ㅏ
    "mu": [[(3, 3), (37, 3), (37, 15), (3, 15), (3, 3)],             # ㅁ
           [(3, 24), (37, 24)], [(20, 24), (20, 37)]],               # ㅜ
    "ro": [[(3, 3), (37, 3), (37, 12), (3, 12), (3, 21), (37, 21)],  # ㄹ
           [(20, 30), (20, 37)], [(3, 37), (37, 37)]],               # ㅗ
    "in": [[(31, 3), (31, 26)],                                      # ㅣ
           [(3, 30), (3, 37), (37, 37)]],                            # ㄴ
}
# ㅇ, a ring: its center and the radius of its centerline, in glyph units.
CIRCLES = {"in": (11.5, 12.0, 8.5)}

# --- The carving --------------------------------------------------------------
# How far each edge wanders from its line, in seal units.
LETTERS = 0.2    # every stroke's edges and the ㅇ's
CHIP = 0.9       # the deepest nick in a stroke's corner
BORDER = 0.22    # the border ring's outer edge; its inner edge 0.9 times this
EDGE = 0.32      # the field's outer edge
BREAKS = 3       # breaks in the border
BITES = 9        # small bites out of stroke edges
SPECKS = 16      # flecks of paper in the red

# --- The encoding -------------------------------------------------------------
GRID = 10        # seal units to the 1000-unit grid the path data is on
TOLERANCE = 1.0  # points within this many grid units of a straight line are dropped


def seal_point(name: str, x: float, y: float) -> tuple[float, float]:
    """A point in a letter's cell, in glyph units, in seal units."""
    return (ORIGINS[name][0] + x * SCALE, ORIGINS[name][1] + y * SCALE)


class Noise:
    """Smooth noise along an edge: random knots every `step` units, eased
    between with a cosine, plus a little grain at every point."""

    def __init__(self, rng: random.Random, amp: float, step: float):
        self.rng, self.amp, self.step, self.knots = rng, amp, step, {}

    def knot(self, j: int) -> float:
        # A number is drawn at every lookup and kept only the first time, as
        # the seal was first drawn: drawing only for new knots would change
        # every later draw, so the seal.
        drawn = self.rng.uniform(-1, 1)
        return self.knots.setdefault(j, drawn)

    def __call__(self, t: float) -> float:
        i = math.floor(t / self.step)
        f = t / self.step - i
        w = (1 - math.cos(f * math.pi)) / 2
        return (self.knot(i) * (1 - w) + self.knot(i + 1) * w) * self.amp + self.rng.uniform(-0.05, 0.05)


Polygon = list[tuple[float, float]]


def rough(rng: random.Random, pts: Polygon, amp: float, step: float = 5.0, chip: float = 0.0,
          seg: float = 1.2) -> Polygon:
    """A closed polygon carved by hand: each edge split into points `seg`
    apart, each pushed along the edge's normal by the noise; with `chip`,
    some corners nicked inward by up to that much."""
    noise, out, t, n = Noise(rng, amp, step), [], 0.0, len(pts)
    area = sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))
    sign = 1 if area > 0 else -1
    for i in range(n):
        (x0, y0), (x1, y1) = pts[i], pts[(i + 1) % n]
        dx, dy = x1 - x0, y1 - y0
        length = math.hypot(dx, dy)
        if not length:
            continue
        nx, ny = sign * dy / length, -sign * dx / length
        steps = max(1, int(length / seg))
        for k in range(steps):
            f = k / steps
            d = noise(t + f * length)
            px, py = x0 + dx * f + nx * d, y0 + dy * f + ny * d
            if k == 0 and chip and rng.random() < 0.35:
                c = rng.uniform(0.1, chip)
                px, py = px - nx * c, py - ny * c
            out.append((px, py))
        t += length
    return out


def rounded_rect(x0: float, y0: float, x1: float, y1: float, r: float, per_arc: int) -> Polygon:
    pts = []
    for cx, cy, a0 in ((x1 - r, y0 + r, -90), (x1 - r, y1 - r, 0), (x0 + r, y1 - r, 90), (x0 + r, y0 + r, 180)):
        for k in range(per_arc + 1):
            a = math.radians(a0 + 90 * k / per_arc)
            pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def circle(cx: float, cy: float, r: float, n: int = 48) -> Polygon:
    return [(cx + r * math.cos(2 * math.pi * k / n), cy + r * math.sin(2 * math.pi * k / n)) for k in range(n)]


class Carving:
    """The seal in seal units, in paint order: the red field; the cuts, the
    strokes (filled nonzero) and the rings (the ㅇ and the border, filled
    even-odd), and the specks of paper, all in the paper's color; then the
    notches, red again: the border's breaks and the bites out of strokes."""

    def __init__(self, field: list[Polygon], cuts: list[Polygon], rings: list[Polygon],
                 specks: list[tuple[float, float, float]], notches: list[Polygon]):
        self.field, self.cuts, self.rings, self.specks, self.notches = field, cuts, rings, specks, notches


def carve(seed: int = SEED) -> Carving:
    rng = random.Random(seed)
    # The strokes: each line a little wider or narrower than the others, and
    # a little off its place; each bar's edges rough, its corners nicked.
    cuts = []
    for name, lines in GLYPHS.items():
        for line in lines:
            w = W * rng.uniform(0.93, 1.07)
            sx, sy = rng.uniform(-0.25, 0.25), rng.uniform(-0.25, 0.25)
            h = w / 2
            for (ax, ay), (bx, by) in zip(line, line[1:]):
                xa, xb = sorted((ax, bx))
                ya, yb = sorted((ay, by))
                box = [seal_point(name, x + sx, y + sy) for x, y in
                       ((xa - h, ya - h), (xb + h, ya - h), (xb + h, yb + h), (xa - h, yb + h))]
                cuts.append(rough(rng, box, LETTERS, chip=CHIP))
    # ㅇ: a ring, its inner edge wound the other way.
    rings = []
    for name, (cx, cy, r) in CIRCLES.items():
        w = W * rng.uniform(0.95, 1.05)
        outer = [seal_point(name, x, y) for x, y in circle(cx, cy, r + w / 2)]
        inner = [seal_point(name, x, y) for x, y in circle(cx, cy, r - w / 2)][::-1]
        rings.append(rough(rng, outer, LETTERS, seg=1.0))
        rings.append(rough(rng, inner, LETTERS, seg=1.0))
    # The border ring, from 6 to 9.6 in from each edge.
    rings.append(rough(rng, rounded_rect(6.0, 6.0, 94.0, 94.0, 3.5, 6), BORDER, step=6.0))
    rings.append(rough(rng, rounded_rect(9.6, 9.6, 90.4, 90.4, 1.8, 6)[::-1], BORDER * 0.9, step=6.0))
    # The red field, its edge the roughest.
    field = [rough(rng, rounded_rect(1.0, 1.0, 99.0, 99.0, 5.0, 8), EDGE, step=7.0, seg=1.5)]

    notches = []
    # Breaks in the border: on three of its four sides, a short block across
    # the ring, with a margin either side.
    for side in rng.sample("tblr", BREAKS):
        p, half = rng.uniform(22, 78), rng.uniform(0.4, 0.9)
        a, b = 5.4, 10.2
        if side in "br":
            a, b = 100 - b, 100 - a
        box = ([(p - half, a), (p + half, a), (p + half, b), (p - half, b)] if side in "tb"
               else [(a, p - half), (b, p - half), (b, p + half), (a, p + half)])
        notches.append(rough(rng, box, 0.25, step=1.5, seg=0.6))
    # Bites: a small round notch on one edge of a stroke, somewhere along a
    # line of any letter.
    for _ in range(BITES):
        name = rng.choice(list(GLYPHS))
        line = rng.choice(GLYPHS[name])
        i = rng.randrange(len(line) - 1)
        (ax, ay), (bx, by) = line[i], line[i + 1]
        t = rng.random()
        px, py = seal_point(name, ax + (bx - ax) * t, ay + (by - ay) * t)
        off = (W * SCALE / 2) * rng.choice((-1, 1))
        px, py = (px + off, py) if ax == bx else (px, py + off)
        r = rng.uniform(0.35, 0.75)
        notches.append(rough(rng, circle(px, py, r, 7), 0.12, step=0.8, seg=0.5))
    # Specks of paper anywhere in the red, or on the cuts, where they don't show.
    specks = [(rng.uniform(3, 97), rng.uniform(3, 97), rng.uniform(0.18, 0.5)) for _ in range(SPECKS)]
    return Carving(field, cuts, rings, specks, notches)


# --- On the grid --------------------------------------------------------------
GridPolygon = list[tuple[int, int]]


def rdp(pts: GridPolygon, tol: float) -> GridPolygon:
    """Ramer-Douglas-Peucker: the points of an open line that stand more than
    `tol` off the line through their neighbors, and its ends."""
    if len(pts) < 3:
        return pts
    (ax, ay), (bx, by) = pts[0], pts[-1]
    length = math.hypot(bx - ax, by - ay)

    def dist(p: tuple[int, int]) -> float:
        if length:
            return abs((bx - ax) * (ay - p[1]) - (ax - p[0]) * (by - ay)) / length
        return math.hypot(p[0] - ax, p[1] - ay)

    i, dmax = max(((i, dist(p)) for i, p in enumerate(pts[1:-1], 1)), key=lambda t: t[1])
    if dmax <= tol:
        return [pts[0], pts[-1]]
    return rdp(pts[:i + 1], tol)[:-1] + rdp(pts[i:], tol)


def simplify(poly: GridPolygon, tol: float) -> GridPolygon:
    """A closed polygon simplified: split at the point farthest from its
    first, so each half has fixed ends, and each half simplified."""
    n = len(poly)
    j = max(range(n), key=lambda k: (poly[k][0] - poly[0][0]) ** 2 + (poly[k][1] - poly[0][1]) ** 2)
    a = rdp(poly[:j + 1], tol)
    b = rdp(poly[j:] + [poly[0]], tol)
    return a[:-1] + b[:-1]


def on_grid(poly: Polygon, tol: float = TOLERANCE) -> GridPolygon:
    """A polygon in whole grid units, with repeated points and those near a
    straight line dropped."""
    pts = [(round(x * GRID), round(y * GRID)) for x, y in poly]
    pts = [p for k, p in enumerate(pts) if k == 0 or p != pts[k - 1]]
    return simplify(pts, tol) if len(pts) > 4 else pts


def path_data(polys: list[GridPolygon]) -> str:
    """SVG path data for closed polygons: relative moves, h and v where one
    delta is 0, and no space before a minus sign."""
    out, cx, cy = [], 0, 0
    for pts in polys:
        x0, y0 = pts[0]
        s = f"m{x0 - cx} {y0 - cy}".replace(" -", "-")
        px, py = x0, y0
        for x, y in pts[1:]:
            dx, dy = x - px, y - py
            if dy == 0:
                s += f"h{dx}"
            elif dx == 0:
                s += f"v{dy}"
            else:
                s += f"l{dx} {dy}".replace(" -", "-")
            px, py = x, y
        out.append(s + "z")
        cx, cy = x0, y0  # after z, the current point is the subpath's start
    return "".join(out)


class Drawing:
    """The carving on the 1000-unit grid: each layer's polygons in whole
    units, its path data, and the specks as whole-unit circles."""

    def __init__(self, carving: Carving):
        self.field = [on_grid(p) for p in carving.field]
        self.cuts = [on_grid(p) for p in carving.cuts]
        self.rings = [on_grid(p) for p in carving.rings]
        self.notches = [on_grid(p) for p in carving.notches]
        self.specks = [(round(x * GRID), round(y * GRID), round(r * GRID)) for x, y, r in carving.specks]
        self.d = {name: path_data(getattr(self, name)) for name in ("field", "cuts", "rings", "notches")}


# --- The tokens' colors -------------------------------------------------------

def seal_colors(css: str) -> dict[str, dict[str, str]]:
    """--color-seal and --color-on-seal from tokens.css: the light values,
    in :root, and the night's, under prefers-color-scheme: dark."""
    light, sep, dark = css.partition("@media (prefers-color-scheme: dark)")
    if not sep:
        raise SystemExit(f"{TOKENS}: no prefers-color-scheme: dark block")
    colors = {}
    for scheme, part in (("light", light), ("dark", dark)):
        colors[scheme] = {}
        for token in ("seal", "on-seal"):
            found = re.findall(rf"--color-{token}:\s*(#[0-9a-f]{{6}})\s*;", part)
            if len(found) != 1:
                raise SystemExit(f"{TOKENS}: --color-{token} isn't one #rrggbb value in the {scheme} tokens")
            colors[scheme][token] = found[0]
    return colors


# --- The files ----------------------------------------------------------------
HEADER = """\
// Generated by tools/seal/draw.py: don't edit. To redraw the seal, run
// python3 tools/seal/draw.py and review what it writes (tools/seal/README.md).
"""


def drawing_ts(dr: Drawing) -> str:
    specks = ", ".join(f"[{x}, {y}, {r}]" for x, y, r in dr.specks)
    return (HEADER + """\
//
// The site's seal, 나무로인 cut from a red field (ADR 0023), for seal.tsx:
// path data on a 1000-unit grid, in paint order. The field is red; the cuts
// (the strokes, nonzero), the rings (the ㅇ and the border, even-odd) and
// the specks (circles: x, y, radius) are paper; the notches are red again:
// the border's breaks and the bites out of strokes.
"""
            f'export const FIELD = "{dr.d["field"]}";\n'
            f'export const CUTS = "{dr.d["cuts"]}";\n'
            f'export const RINGS = "{dr.d["rings"]}";\n'
            f"export const SPECKS: readonly (readonly [number, number, number])[] = [{specks}];\n"
            f'export const NOTCHES = "{dr.d["notches"]}";\n')


def favicon_svg(dr: Drawing, colors: dict[str, dict[str, str]]) -> str:
    """The drawing with the light tokens' colors as attributes, and the
    night's in a style rule, which outranks them. Opened as a page under
    the site's CSP, the rule is refused and the light colors still show."""
    light, dark = colors["light"], colors["dark"]
    specks = "".join(f'<circle cx="{x}" cy="{y}" r="{r}"/>' for x, y, r in dr.specks)
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 1000">'
            f'<style>@media (prefers-color-scheme:dark){{.field{{fill:{dark["seal"]}}}.cut{{fill:{dark["on-seal"]}}}}}</style>'
            f'<path class="field" fill="{light["seal"]}" d="{dr.d["field"]}"/>'
            f'<g class="cut" fill="{light["on-seal"]}"><path d="{dr.d["cuts"]}"/>'
            f'<path fill-rule="evenodd" d="{dr.d["rings"]}"/>{specks}</g>'
            f'<path class="field" fill="{light["seal"]}" d="{dr.d["notches"]}"/></svg>\n')


# --- favicon.ico --------------------------------------------------------------
SUPERSAMPLE = 16  # samples per pixel along each axis
ICO_SIZES = (16, 32, 48)

Span = tuple[float, float]


def spans(polys: list[GridPolygon], y: float, evenodd: bool) -> list[Span]:
    """Where the line at height y is inside the shape, as x intervals, by the
    nonzero rule or the even-odd one."""
    crossings = []
    for poly in polys:
        n = len(poly)
        for i in range(n):
            (x0, y0), (x1, y1) = poly[i], poly[(i + 1) % n]
            if (y0 <= y < y1) or (y1 <= y < y0):
                crossings.append((x0 + (y - y0) * (x1 - x0) / (y1 - y0), 1 if y1 > y0 else -1))
    crossings.sort()
    out, winding, start = [], 0, 0.0
    for x, direction in crossings:
        was = winding % 2 if evenodd else winding
        winding += direction
        now = winding % 2 if evenodd else winding
        if now and not was:
            start = x
        elif was and not now:
            out.append((start, x))
    return out


def circle_spans(specks: list[tuple[int, int, int]], y: float) -> list[Span]:
    out = []
    for cx, cy, r in specks:
        if abs(y - cy) < r:
            half = math.sqrt(r * r - (y - cy) ** 2)
            out.append((cx - half, cx + half))
    return out


def rasterize(dr: Drawing, size: int, field: tuple[int, int, int], cut: tuple[int, int, int]) -> list[bytes]:
    """The drawing at size x size pixels, as RGBA rows: each pixel the mean of
    SUPERSAMPLE x SUPERSAMPLE samples, each sample the color of the topmost
    layer over it, the field's corners transparent."""
    n = size * SUPERSAMPLE      # samples along each axis
    unit = 1000 / n             # grid units per sample
    red, paper = 1, 2
    counts = [[[0, 0] for _ in range(size)] for _ in range(size)]
    layers = ((red, dr.field, False), (paper, dr.cuts, False), (paper, dr.rings, True))
    for j in range(n):
        y = (j + 0.5) * unit
        row = [0] * n
        painted = [(c, spans(polys, y, evenodd)) for c, polys, evenodd in layers]
        painted.append((paper, circle_spans(dr.specks, y)))
        painted.append((red, spans(dr.notches, y, False)))
        for color, intervals in painted:
            for x0, x1 in intervals:
                # the samples whose centers lie in [x0, x1)
                a = max(0, math.ceil(x0 / unit - 0.5))
                b = min(n, math.ceil(x1 / unit - 0.5))
                if b > a:
                    row[a:b] = [color] * (b - a)
        line = counts[j // SUPERSAMPLE]
        for px in range(size):
            samples = row[px * SUPERSAMPLE:(px + 1) * SUPERSAMPLE]
            line[px][0] += samples.count(red)
            line[px][1] += samples.count(paper)
    total = SUPERSAMPLE * SUPERSAMPLE
    rows = []
    for line in counts:
        out = bytearray()
        for r_count, p_count in line:
            covered = r_count + p_count
            if not covered:
                out += b"\0\0\0\0"
                continue
            out += bytes(round((r_count * f + p_count * c) / covered) for f, c in zip(field, cut))
            out.append(round(255 * covered / total))
        rows.append(bytes(out))
    return rows


def png(rows: list[bytes]) -> bytes:
    """An RGBA PNG, 8 bits a channel, no filter."""
    height, width = len(rows), len(rows[0]) // 4

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    raw = b"".join(b"\0" + row for row in rows)
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


def ico(images: list[tuple[int, bytes]]) -> bytes:
    """An ICO holding PNG images: its header, a directory entry per image,
    then the images."""
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = len(header) + 16 * len(images)
    entries, data = b"", b""
    for size, image in images:
        entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(image), offset + len(data))
        data += image
    return header + entries + data


def rgb(hex_color: str) -> tuple[int, int, int]:
    return (int(hex_color[1:3], 16), int(hex_color[3:5], 16), int(hex_color[5:7], 16))


def main() -> None:
    colors = seal_colors(TOKENS.read_text(encoding="utf-8"))
    dr = Drawing(carve(SEED))
    light = colors["light"]
    images = [(s, png(rasterize(dr, s, rgb(light["seal"]), rgb(light["on-seal"])))) for s in ICO_SIZES]
    FAVICON_ICO.parent.mkdir(parents=True, exist_ok=True)
    for path, body in ((DRAWING_TS, drawing_ts(dr).encode()), (FAVICON_SVG, favicon_svg(dr, colors).encode()),
                       (FAVICON_ICO, ico(images))):
        path.write_bytes(body)
        print(f"{path.relative_to(ROOT)}: {len(body)} bytes", file=sys.stderr)


if __name__ == "__main__":
    main()
