"""Vinyl-planner: zet een afbeelding om in een lijst eenvoudige vormen (gedraaide ellipsen en rechthoeken), zoals
geometrize/primitive doen. Alles offline: er wordt niets in de game gezet. De uitvoer is een voorbeeld (SVG), een
geometrize-achtige JSON en een stappenlijst (CSV) om in de vinyl-editor na te bouwen of in een eigen tool te gebruiken.

Werkwijze per vorm: N willekeurige kandidaten, de beste daarvan verbeteren met kleine mutaties (hill climbing).
Per kandidaat wordt de beste kleur berekend (gemiddelde onder de vorm, met de gekozen dekking) en de winst in
kwadratische fout op de werkafbeelding. Seed is vast, dus dezelfde invoer geeft dezelfde uitkomst.
"""
from __future__ import annotations

import json
import math

import numpy as np

ELLIPSE, RECT = "ellipse", "rect"
# geometrize ShapeTypes
GEO_TYPE = {"rect_bg": 0, RECT: 1, ELLIPSE: 4}


def load_image(path, max_side):
    """-> (doel HxWx3 float32 0..255, (origineel w, h)). Transparantie wordt op wit gezet."""
    from PIL import Image
    img = Image.open(path)
    img.load()
    ow, oh = img.size
    if img.mode != "RGBA":
        img = img.convert("RGBA")
    base = Image.new("RGBA", img.size, (255, 255, 255, 255))
    base.alpha_composite(img)
    s = max_side / max(ow, oh)
    w, h = max(8, round(ow * s)), max(8, round(oh * s))
    small = base.convert("RGB").resize((w, h), Image.LANCZOS)
    return np.asarray(small, dtype=np.float32), (ow, oh)


def shape_mask(shape, w, h):
    """-> (y0, x0, bool-masker) binnen de bounding box van de vorm, of None als hij buiten beeld valt."""
    kind, cx, cy, rx, ry, ang = shape
    c, s = math.cos(ang), math.sin(ang)
    if kind == ELLIPSE:
        ex = math.sqrt((rx * c) ** 2 + (ry * s) ** 2)
        ey = math.sqrt((rx * s) ** 2 + (ry * c) ** 2)
    else:
        ex = abs(rx * c) + abs(ry * s)
        ey = abs(rx * s) + abs(ry * c)
    x0, x1 = max(0, int(cx - ex)), min(w, int(cx + ex) + 1)
    y0, y1 = max(0, int(cy - ey)), min(h, int(cy + ey) + 1)
    if x1 <= x0 or y1 <= y0:
        return None
    ys, xs = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    dx, dy = xs + 0.5 - cx, ys + 0.5 - cy
    u = dx * c + dy * s
    v = -dx * s + dy * c
    if kind == ELLIPSE:
        m = (u / rx) ** 2 + (v / ry) ** 2 <= 1.0
    else:
        m = (np.abs(u) <= rx) & (np.abs(v) <= ry)
    if not m.any():
        return None
    return y0, x0, m


class Planner:
    def __init__(self, target, kinds=(ELLIPSE, RECT), alpha=1.0, seed=1, candidates=80, mutations=60):
        self.t = target
        self.h, self.w = target.shape[:2]
        self.kinds = list(kinds)
        self.alpha = float(alpha)
        self.rng = np.random.default_rng(seed)
        self.candidates, self.mutations = candidates, mutations
        self.bg = target.reshape(-1, 3).mean(0)
        self.cur = np.empty_like(target)
        self.cur[:] = self.bg
        self.shapes = []

    def error(self):
        return float(np.sqrt(((self.cur - self.t) ** 2).mean()) / 255.0)

    def _random(self):
        r = self.rng
        k = self.kinds[r.integers(len(self.kinds))]
        big = max(self.w, self.h)
        return (k, float(r.uniform(0, self.w)), float(r.uniform(0, self.h)),
                float(r.uniform(1, big / 4)), float(r.uniform(1, big / 4)), float(r.uniform(0, math.pi)))

    def _mutate(self, s):
        r = self.rng
        k, cx, cy, rx, ry, ang = s
        i = r.integers(4)
        big = max(self.w, self.h)
        if i == 0:
            cx = float(np.clip(cx + r.normal(0, self.w / 16), 0, self.w))
            cy = float(np.clip(cy + r.normal(0, self.h / 16), 0, self.h))
        elif i == 1:
            rx = float(np.clip(rx + r.normal(0, big / 20), 0.7, big))
        elif i == 2:
            ry = float(np.clip(ry + r.normal(0, big / 20), 0.7, big))
        else:
            ang = float((ang + r.normal(0, 0.4)) % math.pi)
        return (k, cx, cy, rx, ry, ang)

    def _score(self, s):
        mk = shape_mask(s, self.w, self.h)
        if mk is None:
            return -1.0, None, None
        y0, x0, m = mk
        hh, ww = m.shape
        tgt = self.t[y0:y0 + hh, x0:x0 + ww][m]
        cur = self.cur[y0:y0 + hh, x0:x0 + ww][m]
        a = self.alpha
        col = np.clip((tgt - (1 - a) * cur).mean(0) / a, 0, 255)
        new = cur * (1 - a) + col * a
        gain = float(((cur - tgt) ** 2).sum() - ((new - tgt) ** 2).sum())
        return gain, col, mk

    def step(self):
        best, bs = -1.0, None
        for _ in range(self.candidates):
            s = self._random()
            g = self._score(s)[0]
            if g > best:
                best, bs = g, s
        if bs is None:
            return False
        for _ in range(self.mutations):
            s = self._mutate(bs)
            g = self._score(s)[0]
            if g > best:
                best, bs = g, s
        gain, col, mk = self._score(bs)
        if gain <= 0 or mk is None:
            return False
        y0, x0, m = mk
        hh, ww = m.shape
        reg = self.cur[y0:y0 + hh, x0:x0 + ww]
        reg[m] = reg[m] * (1 - self.alpha) + col * self.alpha
        self.shapes.append({"shape": bs, "color": [int(round(c)) for c in col], "gain": gain})
        return True

    def run(self, n, progress=None):
        for i in range(n):
            if not self.step():
                break
            if progress and (i % 5 == 4 or i == n - 1):
                progress(i + 1, self.error())
        return self.shapes


def _hex(c):
    return "#%02x%02x%02x" % tuple(int(x) for x in c[:3])


def export(planner, orig_size, alpha):
    """-> dict met svg, geometrize-json en stappen (lijst van dicts), coördinaten in pixels van het origineel."""
    ow, oh = orig_size
    sx, sy = ow / planner.w, oh / planner.h
    a255 = int(round(alpha * 255))
    bg = [int(round(x)) for x in planner.bg]
    geo = [{"type": 0, "data": [0, 0, ow, oh], "color": bg + [255], "score": 0}]
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {ow} {oh}">',
           f'<rect width="{ow}" height="{oh}" fill="{_hex(bg)}"/>']
    steps = [{"nr": 0, "vorm": "vierkant (achtergrond)", "x_pct": 50.0, "y_pct": 50.0, "breedte_pct": 100.0,
              "hoogte_pct": 100.0, "rotatie_graden": 0.0, "kleur": _hex(bg), "dekking_pct": 100}]
    op = f' fill-opacity="{alpha:.3f}"' if alpha < 1 else ""
    for i, e in enumerate(planner.shapes, 1):
        k, cx, cy, rx, ry, ang = e["shape"]
        X, Y = cx * sx, cy * sy
        RX, RY = rx * sx, ry * sy
        deg = math.degrees(ang)
        col = e["color"]
        if k == ELLIPSE:
            geo.append({"type": GEO_TYPE[ELLIPSE], "data": [round(X, 2), round(Y, 2), round(RX, 2), round(RY, 2),
                                                            round(deg, 2)], "color": col + [a255], "score": e["gain"]})
            svg.append(f'<ellipse cx="{X:.2f}" cy="{Y:.2f}" rx="{RX:.2f}" ry="{RY:.2f}" '
                       f'transform="rotate({deg:.2f} {X:.2f} {Y:.2f})" fill="{_hex(col)}"{op}/>')
        else:
            geo.append({"type": GEO_TYPE[RECT], "data": [round(X - RX, 2), round(Y - RY, 2), round(X + RX, 2),
                                                         round(Y + RY, 2), round(deg, 2)],
                        "color": col + [a255], "score": e["gain"]})
            svg.append(f'<rect x="{X - RX:.2f}" y="{Y - RY:.2f}" width="{2 * RX:.2f}" height="{2 * RY:.2f}" '
                       f'transform="rotate({deg:.2f} {X:.2f} {Y:.2f})" fill="{_hex(col)}"{op}/>')
        steps.append({"nr": i, "vorm": "cirkel (A_02), uitgerekt" if k == ELLIPSE else "vierkant (A_01), uitgerekt",
                      "x_pct": round(100 * X / ow, 2), "y_pct": round(100 * Y / oh, 2),
                      "breedte_pct": round(200 * RX / ow, 2), "hoogte_pct": round(200 * RY / oh, 2),
                      "rotatie_graden": round(deg, 1), "kleur": _hex(col), "dekking_pct": round(alpha * 100)})
    svg.append("</svg>")
    return {"svg": "\n".join(svg), "geometrize": {"shapes": geo}, "steps": steps}


COLS = ["nr", "vorm", "x_pct", "y_pct", "breedte_pct", "hoogte_pct", "rotatie_graden", "kleur", "dekking_pct"]
EN = {"nr": "no", "vorm": "shape", "breedte_pct": "width_pct", "hoogte_pct": "height_pct",
      "rotatie_graden": "rotation_deg", "kleur": "colour", "dekking_pct": "opacity_pct",
      "vierkant (achtergrond)": "square (background)", "cirkel (A_02), uitgerekt": "circle (A_02), stretched",
      "vierkant (A_01), uitgerekt": "square (A_01), stretched"}


def csv_to_english(text):
    """Nederlandse stappenlijst (; en decimale komma) -> Engelse kolomnamen/vormen, komma als scheiding, punt als decimaal."""
    out = []
    for i, line in enumerate(text.splitlines()):
        cells = line.split(";")
        if i == 0:
            cells = [EN.get(c, c) for c in cells]
        else:
            cells = [EN.get(c, c) if j == 1 else c.replace(",", ".") for j, c in enumerate(cells)]
        out.append(",".join(f'"{c}"' if "," in c else c for c in cells))
    return "\r\n".join(out) + "\r\n"


def steps_csv(steps):
    cols = COLS
    lines = [";".join(cols)]
    for s in steps:
        lines.append(";".join(str(s[c]).replace(".", ",") if isinstance(s[c], float) else str(s[c]) for c in cols))
    return "\r\n".join(lines) + "\r\n"


def to_json(obj):
    return json.dumps(obj, indent=1)
