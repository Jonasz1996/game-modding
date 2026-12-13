"""Plugin: FH6 HUD- en knop-iconen.

Twee dingen:
  1. Knop-iconen: de Xbox-knoppen in de game (A/B/X/Y, LB/RB, LT/RT, View/Menu, ...) vervangen door
     PlayStation-stijl iconen (kruis, rondje, vierkant, driehoek, L1/R1, L2/R2, Options, Create). ModLab tekent de
     iconen zelf (eenvoudige geometrische vormen, geen kopie van bestaande artwork) op de originele grootte en plek.
  2. HUD en tellers: kleur, verzadiging, helderheid en dekking van HUD-texturen (snelheidsmeter, toerenteller,
     minimap, ...) aanpassen, bv. een rode of blauwe teller of een minder felle HUD.

Waar: UI-texturen in media/UI/Textures/**/*.zip (Anthem.zip, Data_Bound/*, HiRes/...), platte swatchbin. Welke
texturen knoppen of HUD zijn, herkent ModLab aan pad en naam (de indeling is niet gedocumenteerd); in de lijst kan
Jonas per texture zelf kiezen welk icoon erop komt. Klaarzetten en installeren lopen via FH6 Textures/Logo's
(zelfde back-up, HiRes-versie mee, bewaard origineel, eigen kopie in mediapc, 'Mijn eigen kopieën' soort texture).
"""
from __future__ import annotations

import io
import json
import math
import re
import threading
import time
import uuid

from fastapi import HTTPException
from fastapi.responses import Response

from plugins import fh6_textures_format as T
from plugins.fh6_livery_format import BundleError

ID = "fh6_hud"
NAME = "FH6 HUD- en knop-iconen"
OPS = []

BUTTON_RX = re.compile(r"button|btn|gamepad|controller|xbox|prompt|glyph|input_?icon|pad_?icon|dpad|d_pad|bumper|"
                       r"trigger|thumbstick|face_?button|xb1|xbo|_xb_|xinput", re.I)
HUD_RX = re.compile(r"(^|/)hud/|speedo|tacho|rev_?counter|rpm|gauge|meter|needle|dial|gear_?ind|minimap|compass|"
                    r"boost|nitro|odometer|speed", re.I)
SKIP_RX = re.compile(r"radiologo|radio_logo|/radio", re.I)

GLYPHS = ["cross", "circle", "square", "triangle", "L1", "R1", "L2", "R2", "L3", "R3", "options", "create",
          "touchpad", "up", "down", "left", "right"]
TOKEN_GLYPH = {
    "a": "cross", "b": "circle", "x": "square", "y": "triangle",
    "lb": "L1", "rb": "R1", "lt": "L2", "rt": "R2", "ls": "L3", "rs": "R3", "l3": "L3", "r3": "R3",
    "leftbumper": "L1", "rightbumper": "R1", "lefttrigger": "L2", "righttrigger": "R2",
    "leftstick": "L3", "rightstick": "R3", "leftthumb": "L3", "rightthumb": "R3",
    "view": "create", "back": "create", "select": "create", "share": "create",
    "menu": "options", "start": "options", "pause": "options",
    "up": "up", "down": "down", "left": "left", "right": "right",
    "dpadup": "up", "dpaddown": "down", "dpadleft": "left", "dpadright": "right",
}
PAIRS = {("left", "bumper"): "L1", ("right", "bumper"): "R1", ("left", "trigger"): "L2", ("right", "trigger"): "R2",
         ("left", "stick"): "L3", ("right", "stick"): "R3", ("left", "thumb"): "L3", ("right", "thumb"): "R3",
         ("dpad", "up"): "up", ("dpad", "down"): "down", ("dpad", "left"): "left", ("dpad", "right"): "right"}
# PlayStation-achtige symboolkleuren
SYMBOL_COLOURS = {"cross": "#7aa7ff", "circle": "#ff5b6e", "square": "#ff8fd5", "triangle": "#33d3a6"}
STYLES = ("colour", "white", "symbol")

TINT_PRESETS = [
    {"id": "red", "nl": "Rode tellers", "en": "Red gauges", "tint": "#ff2a2a", "amount": 0.75, "hue": 0, "sat": 1.1,
     "bright": 1.0, "opacity": 1.0},
    {"id": "blue", "nl": "Blauwe tellers", "en": "Blue gauges", "tint": "#2a8cff", "amount": 0.75, "hue": 0, "sat": 1.1,
     "bright": 1.0, "opacity": 1.0},
    {"id": "green", "nl": "Groene tellers", "en": "Green gauges", "tint": "#35e07a", "amount": 0.7, "hue": 0, "sat": 1.0,
     "bright": 1.0, "opacity": 1.0},
    {"id": "gold", "nl": "Goud", "en": "Gold", "tint": "#ffc23a", "amount": 0.7, "hue": 0, "sat": 1.0,
     "bright": 1.0, "opacity": 1.0},
    {"id": "calm", "nl": "Minder fel", "en": "Less bright", "tint": "#ffffff", "amount": 0.0, "hue": 0, "sat": 0.7,
     "bright": 0.7, "opacity": 0.8},
    {"id": "mono", "nl": "Grijstinten", "en": "Greyscale", "tint": "#ffffff", "amount": 0.0, "hue": 0, "sat": 0.0,
     "bright": 1.0, "opacity": 1.0},
]


def tokens(member):
    stem = member.rsplit("/", 1)[-1]
    stem = re.sub(r"\.swatchbin$", "", stem, flags=re.I)
    stem = re.sub(r"([a-z])([A-Z])", r"\1_\2", stem)        # LeftBumper -> Left_Bumper
    return [t for t in re.split(r"[/_\-. ]+", stem.lower()) if t]


def guess_glyph(member):
    tk = tokens(member)
    for a, b in zip(tk, tk[1:]):
        if (a, b) in PAIRS:
            return PAIRS[(a, b)]
    joined = "".join(tk)
    for k in ("dpadup", "dpaddown", "dpadleft", "dpadright", "leftbumper", "rightbumper", "lefttrigger",
              "righttrigger", "leftstick", "rightstick", "leftthumb", "rightthumb"):
        if k in joined:
            return TOKEN_GLYPH[k]
    for t in reversed(tk):
        if t in TOKEN_GLYPH and t not in ("left", "right", "up", "down"):
            return TOKEN_GLYPH[t]
    for t in reversed(tk):
        if t in ("up", "down", "left", "right"):
            return t
    return None


def classify(member):
    if SKIP_RX.search(member):
        return None
    if BUTTON_RX.search(member):
        return "button"
    if HUD_RX.search(member):
        return "hud"
    return None


def hex_rgb(h, default=(255, 255, 255)):
    h = str(h or "").strip().lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", h):
        return default
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _font(px):
    from PIL import ImageFont
    try:
        return ImageFont.truetype("DejaVuSans-Bold.ttf", px)
    except OSError:
        return ImageFont.load_default(size=px)


def render_glyph(glyph, w, h, style="colour", ref=None):
    """Teken een PlayStation-stijl icoon op w x h (RGBA). ref = origineel: het icoon komt op dezelfde plek
    (alfa-kader van het origineel), zodat marges en uitlijning gelijk blijven."""
    from PIL import Image, ImageDraw
    if glyph not in GLYPHS:
        raise HTTPException(400, f"onbekend icoon: {glyph}")
    if style not in STYLES:
        raise HTTPException(400, "stijl: colour, white of symbol")
    box = (0, 0, w, h)
    if ref is not None:
        bb = ref.getchannel("A").point(lambda a: 255 if a > 24 else 0).getbbox()
        if bb and (bb[2] - bb[0]) * (bb[3] - bb[1]) > 0.05 * w * h:
            box = bb
    S = 4
    bw, bh = (box[2] - box[0]) * S, (box[3] - box[1]) * S
    side = min(bw, bh)
    layer = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    cx, cy = bw / 2, bh / 2
    r = side / 2 * 0.96
    white = (245, 245, 245, 255)
    sym = hex_rgb(SYMBOL_COLOURS.get(glyph)) + (255,) if style == "colour" and glyph in SYMBOL_COLOURS else white
    if style != "symbol":
        if glyph in ("L1", "R1", "L2", "R2") and bw > bh * 1.15:
            d.rounded_rectangle((cx - bw / 2 * 0.96, cy - r, cx + bw / 2 * 0.96, cy + r), radius=r * 0.6,
                                fill=(24, 24, 28, 235), outline=(200, 200, 205, 255), width=max(2, int(side * 0.05)))
        else:
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(24, 24, 28, 235), outline=(200, 200, 205, 255),
                      width=max(2, int(side * 0.05)))
        r *= 0.58
    else:
        r *= 0.85
    lw = max(2, int(side * (0.085 if style != "symbol" else 0.11)))
    if glyph == "cross":
        k = r * 0.78
        d.line((cx - k, cy - k, cx + k, cy + k), fill=sym, width=lw)
        d.line((cx - k, cy + k, cx + k, cy - k), fill=sym, width=lw)
    elif glyph == "circle":
        k = r * 0.8
        d.ellipse((cx - k, cy - k, cx + k, cy + k), outline=sym, width=lw)
    elif glyph == "square":
        k = r * 0.7
        d.rectangle((cx - k, cy - k, cx + k, cy + k), outline=sym, width=lw)
    elif glyph == "triangle":
        k = r * 0.9
        pts = [(cx + k * math.cos(math.radians(a)), cy + k * 0.08 + k * math.sin(math.radians(a))) for a in (-90, 30, 150)]
        d.line(pts + [pts[0], pts[1]], fill=sym, width=lw, joint="curve")
    elif glyph in ("up", "down", "left", "right"):
        k = r * 0.85
        ang = {"up": -90, "right": 0, "down": 90, "left": 180}[glyph]
        pts = [(cx + k * math.cos(math.radians(ang + a)) * (1 if a == 0 else 0.8),
                cy + k * math.sin(math.radians(ang + a)) * (1 if a == 0 else 0.8)) for a in (0, 140, 220)]
        d.polygon(pts, fill=sym)
    elif glyph == "options":
        k = r * 0.75
        for i in (-1, 0, 1):
            y = cy + i * k * 0.55
            d.line((cx - k, y, cx + k, y), fill=sym, width=max(2, lw * 2 // 3))
    elif glyph == "create":
        k = r * 0.7
        d.rounded_rectangle((cx - k * 0.55, cy - k, cx + k * 0.55, cy + k), radius=k * 0.25, outline=sym,
                            width=max(2, lw * 2 // 3))
        for i in (-1, 0, 1):
            d.line((cx + i * k * 0.25, cy - k * 1.35, cx + i * k * 0.25, cy - k * 1.1), fill=sym, width=max(2, lw // 2))
    elif glyph == "touchpad":
        k = r * 0.9
        d.rounded_rectangle((cx - k, cy - k * 0.6, cx + k, cy + k * 0.6), radius=k * 0.2, outline=sym, width=max(2, lw * 2 // 3))
    else:   # L1/R1/L2/R2/L3/R3: tekst
        font = _font(max(8, int(r * 1.15)))
        tb = d.textbbox((0, 0), glyph, font=font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        if tw > bw * 0.86:
            font = _font(max(8, int(r * 1.15 * bw * 0.86 / tw)))
            tb = d.textbbox((0, 0), glyph, font=font)
            tw, th = tb[2] - tb[0], tb[3] - tb[1]
        d.text((cx - tw / 2 - tb[0], cy - th / 2 - tb[1]), glyph, font=font, fill=sym)
    small = layer.resize((box[2] - box[0], box[3] - box[1]), Image.LANCZOS)
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.paste(small, box[:2])
    return out


def apply_tint(img, hue=0.0, sat=1.0, bright=1.0, opacity=1.0, tint="#ffffff", amount=0.0):
    """Kleur van een HUD-texture aanpassen; alfa blijft (maal dekking)."""
    import numpy as np
    from PIL import Image
    for name, v, lo, hi in (("hue", hue, -180, 180), ("sat", sat, 0, 3), ("bright", bright, 0, 3),
                            ("opacity", opacity, 0, 1), ("amount", amount, 0, 1)):
        if not lo <= float(v) <= hi:
            raise HTTPException(400, f"{name} buiten bereik ({lo}..{hi})")
    a = img.getchannel("A")
    rgb = img.convert("RGB")
    if float(hue) or float(sat) != 1.0:
        hsv = np.array(rgb.convert("HSV")).astype(np.float32)
        hsv[..., 0] = (hsv[..., 0] + float(hue) / 360 * 255) % 256
        hsv[..., 1] = np.clip(hsv[..., 1] * float(sat), 0, 255)
        rgb = Image.fromarray(hsv.astype(np.uint8), "HSV").convert("RGB")
    arr = np.array(rgb).astype(np.float32)
    if float(amount) > 0:
        lum = (arr @ np.array([0.299, 0.587, 0.114], dtype=np.float32))[..., None] / 255
        target = lum * np.array(hex_rgb(tint), dtype=np.float32)[None, None, :]
        arr = arr + (target - arr) * float(amount)
    arr = np.clip(arr * float(bright), 0, 255)
    out = Image.fromarray(arr.astype(np.uint8), "RGB").convert("RGBA")
    out.putalpha(a.point(lambda v: int(round(v * float(opacity)))))
    return out


def register(app, C):
    root = C.DATA / "hud"
    root.mkdir(parents=True, exist_ok=True)
    tmp_dir = C.UPLOAD / "hud-render"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    scan_file = root / "scan.json"
    lock = threading.Lock()

    def need(name):
        fn = getattr(C, name, None)
        if not fn:
            raise HTTPException(503, "FH6 Textures / Logo's-plugin niet geladen")
        return fn

    def load(p, default):
        try:
            return json.loads(p.read_text())
        except (OSError, ValueError):
            return default

    def save(p, data):
        t = p.with_suffix(".part")
        t.write_text(json.dumps(data, indent=1))
        t.replace(p)

    @app.get("/api/hud/scan")
    def scan(fresh: bool = False):
        """Inhoudsopgave van alle UI-zips (geen texturen lezen) en herkennen wat knop- en HUD-texturen zijn.
        Bewaard per zip+grootte, dus alleen de eerste keer (of met fresh) gaat dit langs de game-pc."""
        zips = need("branding_zips")(fresh)
        cache = {} if fresh else load(scan_file, {})
        buttons, hud, errors, skipped, changed = [], [], [], [], False
        for z in zips:
            k = f"{z['src']}|{z['size']}"
            if k not in cache:
                try:
                    names = need("textures_names")(z["src"])
                    cache[k] = [n for n, _s in names if classify(n)]
                except HTTPException as e:
                    if "versleuteld" not in str(e.detail):
                        errors.append({"src": z["src"], "error": e.detail})
                        continue
                    cache[k] = None          # versleuteld: onthouden, niet elke keer opnieuw proberen
                changed = True
            if cache[k] is None:
                skipped.append(z["src"])
                continue
            for m in cache[k]:
                kind = classify(m)
                item = {"src": z["src"], "path": m, "name": m.rsplit("/", 1)[-1][:-10], "zip": z["name"],
                        "hires": bool(z.get("hires"))}
                if kind == "button":
                    buttons.append({**item, "glyph": guess_glyph(m)})
                elif kind == "hud":
                    hud.append(item)
        if changed:
            save(scan_file, {k: v for k, v in cache.items() if any(k == f"{z['src']}|{z['size']}" for z in zips)})
        inst = need("textures_installed")()
        meta_cache = {}

        def state(x):
            if x["src"] not in meta_cache:
                meta_cache[x["src"]] = need("textures_staged_meta")(x["src"])
            x["staged"] = x["path"] in meta_cache[x["src"]]
            x["installed"] = x["path"] in inst.get(x["src"], {})
            return x
        return {"buttons": [state(x) for x in buttons], "hud": [state(x) for x in hud], "errors": errors,
                "encrypted": skipped, "zips": len(zips), "glyphs": GLYPHS, "styles": list(STYLES), "tint_presets": TINT_PRESETS}

    def original(src, member):
        raw = need("textures_read")(src, member)
        try:
            t = T.parse(raw)
        except BundleError as e:
            raise HTTPException(422, f"{member}: {e}")
        if not t["editable"]:
            raise HTTPException(422, f"{member}: " + T.REASONS.get(t["reason"], (t["reason"],))[0])
        return raw, t

    def stage_image(src, member, img):
        p = tmp_dir / f"{uuid.uuid4().hex[:12]}.png"
        img.save(p, "PNG")
        try:
            return need("textures_stage")(src, member, "upload", 1, False, str(p))
        finally:
            p.unlink(missing_ok=True)

    def each_pair(items, fn):
        done, failed = [], []
        for it in items:
            src, member = str(it.get("src") or ""), str(it.get("path") or "")
            try:
                for s in need("branding_targets_for")(src, member, True):
                    try:
                        raw, t = original(s, member)
                    except HTTPException as e:
                        if s != src and e.status_code == 404:
                            continue
                        raise
                    img = fn(it, raw, t)
                    info = stage_image(s, member, img)
                    done.append({"src": s, "path": member, "width": info["width"], "height": info["height"]})
            except HTTPException as e:
                failed.append({"src": src, "path": member, "error": e.detail})
        return {"staged": done, "failed": failed}

    def check_items(body, need_glyph=False):
        items = body.get("items") or []
        if not isinstance(items, list) or not items:
            raise HTTPException(400, "kies minstens één texture")
        if len(items) > 400:
            raise HTTPException(400, "te veel texturen in één keer (max 400)")
        for it in items:
            if need_glyph and it.get("glyph") not in GLYPHS:
                raise HTTPException(400, f"{it.get('path')}: kies een icoon")
        return items

    @app.get("/api/hud/glyph.png")
    def glyph_png(glyph: str, style: str = "colour", w: int = 128, h: int = 128):
        if not (8 <= w <= 1024 and 8 <= h <= 1024):
            raise HTTPException(400, "grootte buiten bereik")
        return Response(T.png(render_glyph(glyph, w, h, style)), media_type="image/png",
                        headers={"Cache-Control": "max-age=3600"})

    @app.get("/api/hud/button.png")
    def button_png(src: str, path: str, glyph: str, style: str = "colour", max: int = 256):
        raw, t = original(src, path)
        img = render_glyph(glyph, t["width"], t["height"], style, T.decode(raw, t))
        return Response(T.png(img, min(int(max or 256), 1024)), media_type="image/png",
                        headers={"Cache-Control": "no-store"})

    @app.get("/api/hud/tint.png")
    def tint_png(src: str, path: str, hue: float = 0, sat: float = 1, bright: float = 1, opacity: float = 1,
                 tint: str = "#ffffff", amount: float = 0, max: int = 256):
        raw, t = original(src, path)
        img = apply_tint(T.decode(raw, t), hue, sat, bright, opacity, tint, amount)
        return Response(T.png(img, min(int(max or 256), 1024)), media_type="image/png",
                        headers={"Cache-Control": "no-store"})

    @app.post("/api/hud/buttons/stage")
    def buttons_stage(body: dict):
        """{items: [{src, path, glyph}], style} -> iconen tekenen op de originele grootte en klaarzetten (ook HiRes)."""
        items = check_items(body, need_glyph=True)
        style = str(body.get("style") or "colour")
        if style not in STYLES:
            raise HTTPException(400, "stijl: colour, white of symbol")
        res = each_pair(items, lambda it, raw, t: render_glyph(it["glyph"], t["width"], t["height"], style,
                                                                  T.decode(raw, t)))
        with lock:
            m = load(root / "applied.json", {})
            for x in res["staged"]:
                m[f"{x['src']}|{x['path']}"] = {"what": "button", "style": style, "when": time.time(),
                                                 "glyph": next((i["glyph"] for i in items if i["path"] == x["path"]), None)}
            save(root / "applied.json", m)
        return res

    @app.post("/api/hud/tint/stage")
    def tint_stage(body: dict):
        """{items: [{src, path}], hue, sat, bright, opacity, tint, amount} -> aangepaste kleur klaarzetten."""
        items = check_items(body)
        opts = {k: body.get(k, d) for k, d in (("hue", 0), ("sat", 1), ("bright", 1), ("opacity", 1),
                                               ("tint", "#ffffff"), ("amount", 0))}
        try:
            for k in ("hue", "sat", "bright", "opacity", "amount"):
                opts[k] = float(opts[k])
        except (TypeError, ValueError):
            raise HTTPException(400, "ongeldige waarde")
        from PIL import Image
        apply_tint(Image.new("RGBA", (1, 1)), **opts)   # bereik controleren vóór het lezen van de game
        res = each_pair(items, lambda it, raw, t: apply_tint(T.decode(raw, t), **opts))
        with lock:
            m = load(root / "applied.json", {})
            for x in res["staged"]:
                m[f"{x['src']}|{x['path']}"] = {"what": "tint", **opts, "when": time.time()}
            save(root / "applied.json", m)
        return res

    def by_src(items):
        out = {}
        for it in items:
            out.setdefault(str(it.get("src") or ""), []).append(str(it.get("path") or ""))
        return out

    @app.post("/api/hud/install")
    def install(body: dict):
        """{items: [{src, path}], dry_run} -> klaargezette texturen in de game (per zip, HiRes mee)."""
        items = check_items(body)
        dry = body.get("dry_run", True)
        res = [need("branding_texture_install")({"src": s, "paths": p, "dry_run": dry}) for s, p in by_src(items).items()]
        return {"dry_run": dry, "results": res}

    @app.post("/api/hud/uninstall")
    def uninstall(body: dict):
        items = check_items(body)
        dry = body.get("dry_run", True)
        res = [need("branding_texture_uninstall")({"src": s, "paths": p, "dry_run": dry}) for s, p in by_src(items).items()]
        if not dry:
            with lock:
                m = load(root / "applied.json", {})
                for it in items:
                    m.pop(f"{it.get('src')}|{it.get('path')}", None)
                save(root / "applied.json", m)
        return {"dry_run": dry, "results": res}

    @app.post("/api/hud/unstage")
    def unstage(body: dict):
        items = check_items(body)
        for it in items:
            for s in need("branding_targets_for")(str(it.get("src") or ""), None, True):
                if need("textures_staged_meta")(s).get(it.get("path")):
                    need("textures_unstage")({"src": s, "path": it.get("path")})
        return {"unstaged": len(items)}
