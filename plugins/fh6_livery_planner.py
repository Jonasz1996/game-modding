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
    for e in planner.shapes:
        k, cx, cy, rx, ry, ang = e["shape"]
        X, Y = cx * sx, cy * sy
        RX, RY = rx * sx, ry * sy
        deg = math.degrees(ang)
        col = e["color"]
        if k == ELLIPSE:
            data = [round(X, 2), round(Y, 2), round(RX, 2), round(RY, 2), round(deg, 2)]
        else:
            data = [round(X - RX, 2), round(Y - RY, 2), round(X + RX, 2), round(Y + RY, 2), round(deg, 2)]
        geo.append({"type": GEO_TYPE[k], "data": data, "color": col + [a255], "score": e["gain"]})
    g = {"shapes": geo}
    return {"svg": geo_svg(g, ow, oh), "geometrize": g, "steps": geo_steps(g, ow, oh)}


def _shape_box(sh):
    """-> (soort, cx, cy, rx, ry, graden) uit een geometrize-vorm."""
    d = sh["data"]
    if sh["type"] == GEO_TYPE[ELLIPSE]:
        return ELLIPSE, d[0], d[1], d[2], d[3], d[4]
    if sh["type"] == GEO_TYPE[RECT]:
        return RECT, (d[0] + d[2]) / 2, (d[1] + d[3]) / 2, abs(d[2] - d[0]) / 2, abs(d[3] - d[1]) / 2, d[4]
    return "bg", d[2] / 2, d[3] / 2, d[2] / 2, d[3] / 2, 0.0


def geo_mirror(geo, w):
    """Spiegel horizontaal (voor de andere kant van de auto): x -> w - x, rotatie -> -rotatie."""
    out = []
    for sh in geo["shapes"]:
        d = list(sh["data"])
        if sh["type"] == GEO_TYPE[ELLIPSE]:
            d = [round(w - d[0], 2), d[1], d[2], d[3], round((-d[4]) % 180, 2)]
        elif sh["type"] == GEO_TYPE[RECT]:
            d = [round(w - d[2], 2), d[1], round(w - d[0], 2), d[3], round((-d[4]) % 180, 2)]
        out.append({**sh, "data": d})
    return {"shapes": out}


def geo_svg(geo, w, h, upto=None):
    """SVG van de vormen; upto = alleen stap 0..upto (checklistmodus)."""
    shapes = geo["shapes"] if upto is None else geo["shapes"][: max(0, int(upto)) + 1]
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}">']
    for sh in shapes:
        k, X, Y, RX, RY, deg = _shape_box(sh)
        col = sh["color"]
        a = (col[3] if len(col) > 3 else 255) / 255
        op = f' fill-opacity="{a:.3f}"' if a < 1 else ""
        if k == "bg":
            out.append(f'<rect width="{w}" height="{h}" fill="{_hex(col)}"/>')
        elif k == ELLIPSE:
            out.append(f'<ellipse cx="{X:.2f}" cy="{Y:.2f}" rx="{RX:.2f}" ry="{RY:.2f}" '
                       f'transform="rotate({deg:.2f} {X:.2f} {Y:.2f})" fill="{_hex(col)}"{op}/>')
        else:
            out.append(f'<rect x="{X - RX:.2f}" y="{Y - RY:.2f}" width="{2 * RX:.2f}" height="{2 * RY:.2f}" '
                       f'transform="rotate({deg:.2f} {X:.2f} {Y:.2f})" fill="{_hex(col)}"{op}/>')
    out.append("</svg>")
    return "\n".join(out)


def geo_steps(geo, w, h):
    steps = []
    for i, sh in enumerate(geo["shapes"]):
        k, X, Y, RX, RY, deg = _shape_box(sh)
        col = sh["color"]
        a = col[3] if len(col) > 3 else 255
        vorm = {"bg": "vierkant (achtergrond)", ELLIPSE: "cirkel (A_02), uitgerekt",
                RECT: "vierkant (A_01), uitgerekt"}[k]
        steps.append({"nr": i, "vorm": vorm, "x_pct": round(100 * X / w, 2), "y_pct": round(100 * Y / h, 2),
                      "breedte_pct": round(200 * RX / w, 2), "hoogte_pct": round(200 * RY / h, 2),
                      "rotatie_graden": round(float(deg), 1), "kleur": _hex(col), "dekking_pct": round(a / 2.55)})
    return steps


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
