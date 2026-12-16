"""FH6 Kaart: de wereldkaart een andere look geven en het spelersicoon op de minimap vervangen door een auto.

Wat er in de game staat (gecontroleerd op FH6, 13-12-2026):
  media/UI/Textures/Data_Bound/Map_Brio_{Spring,Summer,Autumn,Winter}.zip
      de kaart per seizoen als quadtree: 85 tegels 'L-rij-kolom.swatchbin' (L = 0..3, 1+4+16+64 tegels), elk
      1024x1024 BC1 zonder mips. Level 3 samen = 8192x8192. Gewone zip (deflate), niet versleuteld.
      De kaart zelf is al een satellietachtige weergave van het fictieve FH6-Japan (Brio): kust, steden en wegen
      kloppen niet met het echte Japan, dus een echte satellietfoto past er niet 1-op-1 op.
  media/UI/Textures/Data_Bound/Horizon_Map.zip -> icons/MapIcons/MiniMapVehicleSheet.swatchbin
      512x640 BC7, 4x5 vakken van 128 px met de iconen op de minimap; vak 0 (linksboven) is de ring met de
      richtingspunt (spelersicoon). Eén icoon voor alle auto's (niet per auto).
  media/UI/Textures/Data_Bound/HUD.zip -> Chevron.swatchbin (28x16 BC7, de HUD-pijl)

Klaarzetten gaat via FH6 Textures (C.textures_stage). Installeren:
  - kaart (standaard, sinds 13-12-2026 23:46): als volledige zip. Losse tegels in
    mediapc/UI/Textures/Data_Bound/Map_Brio_<seizoen>/ gaven in de game een zwarte kaart met alleen de straten
    (de tegels zelf waren byte voor byte in orde). Nu: een kopie van de originele Map_Brio_<seizoen>.zip met
    dezelfde 85 namen en volgorde, alleen de tegels vervangen, als mediapc/UI/Textures/Data_Bound/Map_Brio_<seizoen>.zip
    met een regel in zipmanifest.user.xml (vers gelezen, alleen toevoegen; zoals de werkende audiomods en
    community-RST-zips in mediapc). Eventuele losse tegels van een eerdere installatie worden weggehaald.
    mode="loose" = de oude manier (losse bestanden).
  - spelersicoon: los bestand via FH6 Textures (C.textures_install).
media/ blijft onaangeroerd, altijd eerst een back-up, geweigerd als de game draait.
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

from plugins import fh6_gamefiles as G
from plugins import fh6_textures_format as T

ID = "fh6_map"
NAME = "FH6 Kaart"
OPS = []

SEASONS = ("Spring", "Summer", "Autumn", "Winter")
MAP_DIR = "media/UI/Textures/Data_Bound"
LEVELS = 4                      # 0..3
TILE = 1024
FULL = TILE * 2 ** (LEVELS - 1)  # 8192
SHEET_SRC = "media/UI/Textures/Data_Bound/Horizon_Map.zip"
SHEET_MEMBER = "icons/MapIcons/MiniMapVehicleSheet.swatchbin"
CELL = 128
CHEVRON_SRC = "media/UI/Textures/Data_Bound/HUD.zip"
CHEVRON_MEMBER = "Chevron.swatchbin"
LIB_RE = re.compile(r"[0-9a-f]{16}")
MANIFEST = "zipmanifest.user.xml"
ZIP_PRIORITY = 80


def zip_target(src):
    """media/UI/.../Map_Brio_Summer.zip -> mediapc/UI/.../Map_Brio_Summer.zip"""
    return "mediapc/" + src[len("media/"):]


def build_zip(orig: bytes, repl: dict) -> bytes:
    """Kopie van de originele zip: zelfde namen, volgorde en methode; leden uit repl ({naam: bytes}) vervangen.
    Elk lid in repl moet in het origineel bestaan (anders zou de game een onbekende tegel krijgen)."""
    import zipfile
    zin = zipfile.ZipFile(io.BytesIO(orig))
    names = [i.filename for i in zin.infolist()]
    extra = set(repl) - set(names)
    if extra:
        raise HTTPException(400, f"niet in de originele zip: {', '.join(sorted(extra)[:5])}")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zout:
        for i in zin.infolist():
            data = repl[i.filename] if i.filename in repl else zin.read(i)
            zi = zipfile.ZipInfo(i.filename, date_time=i.date_time)
            zi.compress_type = i.compress_type if i.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) \
                else zipfile.ZIP_DEFLATED
            zi.external_attr = i.external_attr
            zout.writestr(zi, data)
    return buf.getvalue()


def manifest_entry(zip_bytes: bytes, rel: str, priority=ZIP_PRIORITY):
    """(pad, regel) voor zipmanifest.user.xml, zelfde vorm als vendor/fh6synth/zipmanifest.entry."""
    import struct
    e = zip_bytes.rfind(b"PK\x05\x06")
    if e < 0:
        raise HTTPException(500, "geen geldige zip gebouwd")
    n, size, off = struct.unpack_from("<HII", zip_bytes, e + 10)
    p = ("game:\\" + rel.replace("/", "\\")).lower()
    return p, (f'  <Zip version="1" path="{p}" priority="{priority}" dirstart="{off}" '
               f'dirsize="{size + 22}" direntries="{n}" />')


def manifest_add(raw: bytes, entries):
    """Alleen toevoegen of de eigen regel bijwerken; andere regels blijven letterlijk staan. BOM blijft.
    -> (nieuwe bytes, toegevoegd, bijgewerkt)"""
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(nl)
    added = changed = 0
    for path, line in entries:
        idx = next((k for k, l in enumerate(lines) if f'path="{path}"' in l), None)
        if idx is not None:
            if lines[idx].strip() != line.strip():
                lines[idx] = line
                changed += 1
            continue
        end = next((k for k in range(len(lines) - 1, -1, -1) if "</ZipFiles>" in lines[k]), None)
        if end is None:
            raise HTTPException(502, f"{MANIFEST}: </ZipFiles> niet gevonden, niet aangepast")
        lines.insert(end, line)
        added += 1
    new = nl.join(lines).encode("utf-8")
    return (b"\xef\xbb\xbf" + new if bom else new), added, changed


def manifest_paths(raw: bytes, wanted):
    """Paden (zoals ze letterlijk in het manifest staan) van de regels waarvan het pad in `wanted` (kleine letters) zit."""
    out = []
    for line in raw.decode("utf-8-sig", "replace").splitlines():
        m = re.search(r'path="([^"]+)"', line)
        if m and m.group(1).lower() in wanted and m.group(1) not in out:
            out.append(m.group(1))
    return out


def manifest_drop(raw: bytes, paths):
    """Alleen de eigen regels (deze paden) weghalen."""
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    nl = "\r\n" if "\r\n" in text else "\n"
    keep = [l for l in text.split(nl) if not any(f'path="{p}"' in l for p in paths)]
    new = nl.join(keep).encode("utf-8")
    return b"\xef\xbb\xbf" + new if bom else new

# 'satelliet': minder verzadigd en iets meer contrast, zoals echte (Sentinel-2/Landsat) true-colour beelden;
# 'origineel' laat de kleuren zoals ze zijn (handig met een eigen referentiebeeld)
PRESETS = {
    "satelliet": {"saturation": 0.78, "contrast": 1.10, "brightness": 0.97, "warmth": 6, "sharpen": 0.6},
    "zomer-helder": {"saturation": 1.15, "contrast": 1.05, "brightness": 1.03, "warmth": 0, "sharpen": 0.4},
    "nacht": {"saturation": 0.35, "contrast": 1.15, "brightness": 0.55, "warmth": -18, "sharpen": 0.0},
    "origineel": {"saturation": 1.0, "contrast": 1.0, "brightness": 1.0, "warmth": 0, "sharpen": 0.0},
}


def tiles():
    """Alle tegelnamen in quadtree-volgorde: (level, rij, kolom, 'L-r-k.swatchbin')."""
    for lv in range(LEVELS):
        n = 2 ** lv
        for r in range(n):
            for c in range(n):
                yield lv, r, c, f"{lv}-{r}-{c}.swatchbin"


def season_src(season):
    if season not in SEASONS:
        raise HTTPException(400, "seizoen: " + ", ".join(SEASONS))
    return f"{MAP_DIR}/Map_Brio_{season}.zip"


def clamp(v, lo, hi, default):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return default
    return default if math.isnan(v) else max(lo, min(hi, v))


def style_opts(body):
    """Stijl uit het verzoek: preset + losse schuiven (overschrijven de preset) + optioneel referentiebeeld."""
    body = body or {}
    name = str(body.get("preset") or "satelliet")
    if name not in PRESETS:
        raise HTTPException(400, "preset: " + ", ".join(PRESETS))
    o = dict(PRESETS[name])
    for k, lo, hi in (("saturation", 0, 2), ("contrast", 0.5, 2), ("brightness", 0.3, 1.7), ("warmth", -40, 40),
                      ("sharpen", 0, 2)):
        if body.get(k) is not None:
            o[k] = clamp(body.get(k), lo, hi, o[k])
    o["preset"] = name
    o["ref"] = str(body.get("ref") or "") or None
    o["ref_strength"] = clamp(body.get("ref_strength", 0.6), 0, 1, 0.6)
    return o


def match_lut(src_img, ref_img):
    """Per kanaal een opzoektabel (256 waarden) die de kleurverdeling van src naar die van ref brengt."""
    import numpy as np
    s = np.asarray(src_img.convert("RGB")).reshape(-1, 3)
    r = np.asarray(ref_img.convert("RGB")).reshape(-1, 3)
    lut = np.zeros((3, 256), np.float32)
    for ch in range(3):
        sc = np.cumsum(np.bincount(s[:, ch], minlength=256)).astype(np.float64)
        rc = np.cumsum(np.bincount(r[:, ch], minlength=256)).astype(np.float64)
        sc /= sc[-1]
        rc /= rc[-1]
        lut[ch] = np.interp(sc, rc, np.arange(256))
    return lut


def apply_style(img, o, lut=None):
    """Zelfde bewerking op elke tegel (geen eigen histogram per tegel: dan zouden de tegels niet meer aansluiten)."""
    import numpy as np
    from PIL import Image, ImageEnhance, ImageFilter
    a = img.getchannel("A") if img.mode == "RGBA" else None
    rgb = img.convert("RGB")
    if lut is not None and o.get("ref_strength", 0) > 0:
        x = np.asarray(rgb).astype(np.float32)
        m = np.stack([lut[ch][x[..., ch].astype(np.uint8)] for ch in range(3)], -1)
        x = x + (m - x) * o["ref_strength"]
        rgb = Image.fromarray(x.clip(0, 255).astype(np.uint8), "RGB")
    if o["saturation"] != 1:
        rgb = ImageEnhance.Color(rgb).enhance(o["saturation"])
    if o["contrast"] != 1:
        rgb = ImageEnhance.Contrast(rgb).enhance(o["contrast"])
    if o["brightness"] != 1:
        rgb = ImageEnhance.Brightness(rgb).enhance(o["brightness"])
    if o["warmth"]:
        x = np.asarray(rgb).astype(np.float32)
        w = o["warmth"]
        x[..., 0] += w * 0.6
        x[..., 2] -= w * 0.6
        rgb = Image.fromarray(x.clip(0, 255).astype(np.uint8), "RGB")
    if o["sharpen"] > 0:
        rgb = rgb.filter(ImageFilter.UnsharpMask(radius=1.4, percent=int(80 * o["sharpen"]), threshold=2))
    out = rgb.convert("RGBA")
    if a is not None:
        out.putalpha(a)
    return out


def cut_tiles(big):
    """Eén groot kaartbeeld (vierkant) -> {tegelnaam: 1024x1024-beeld} voor alle 85 tegels."""
    from PIL import Image
    if big.width != big.height:
        raise HTTPException(400, f"kaartbeeld moet vierkant zijn (nu {big.width}x{big.height})")
    big = big.convert("RGBA")
    if big.width != FULL:
        big = big.resize((FULL, FULL), Image.LANCZOS)
    out = {}
    for lv, r, c, name in tiles():
        n = 2 ** lv
        s = FULL // n
        out[name] = big.crop((c * s, r * s, (c + 1) * s, (r + 1) * s)).resize((TILE, TILE), Image.LANCZOS)
    return out


def demo_car(color=(220, 40, 40), size=CELL):
    """Eenvoudig bovenaanzicht van een auto (neus naar boven), als voorbeeld zonder eigen afbeelding."""
    from PIL import Image, ImageDraw
    s = 4
    W = H = size * s
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx = W // 2
    bw, bh = int(W * 0.40), int(H * 0.80)
    top, left = (H - bh) // 2, cx - bw // 2
    d.rounded_rectangle((left - 3 * s, top - 3 * s, left + bw + 3 * s, top + bh + 3 * s), radius=bw // 3, fill=(0, 0, 0, 200))
    for wy in (top + bh * 0.16, top + bh * 0.72):           # wielen
        for wx in (left - bw * 0.10, left + bw * 0.86):
            d.rounded_rectangle((wx, wy, wx + bw * 0.24, wy + bh * 0.16), radius=3 * s, fill=(25, 25, 25, 255))
    d.rounded_rectangle((left, top, left + bw, top + bh), radius=bw // 3, fill=color + (255,))
    d.rounded_rectangle((left + bw * 0.14, top + bh * 0.24, left + bw * 0.86, top + bh * 0.42), radius=4 * s,
                        fill=(30, 40, 55, 255))                                       # voorruit
    d.rounded_rectangle((left + bw * 0.16, top + bh * 0.70, left + bw * 0.84, top + bh * 0.82), radius=4 * s,
                        fill=(30, 40, 55, 255))                                       # achterruit
    for lx in (left + bw * 0.10, left + bw * 0.70):                                   # koplampen
        d.ellipse((lx, top + bh * 0.02, lx + bw * 0.20, top + bh * 0.08), fill=(255, 245, 200, 255))
    return img.resize((size, size), Image.LANCZOS)


def key_background(img, tol=40):
    """Kleur linksboven (en alles wat erop lijkt en aan de rand vastzit) transparant maken."""
    import numpy as np
    from PIL import Image
    a = np.asarray(img.convert("RGBA")).copy()
    bg = a[0, 0, :3].astype(int)
    close = (np.abs(a[..., :3].astype(int) - bg).sum(-1) < tol)
    seen = np.zeros(close.shape, bool)
    h, w = close.shape
    stack = [(y, x) for y in (0, h - 1) for x in range(w)] + [(y, x) for y in range(h) for x in (0, w - 1)]
    while stack:
        y, x = stack.pop()
        if 0 <= y < h and 0 <= x < w and close[y, x] and not seen[y, x]:
            seen[y, x] = True
            stack += [(y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)]
    a[seen, 3] = 0
    return Image.fromarray(a, "RGBA")


def fit_icon(img, size, scale=0.9, rotate=0):
    """Auto-afbeelding in een vierkant vak: bijsnijden op het zichtbare deel, draaien, passend schalen, centreren."""
    from PIL import Image
    img = img.convert("RGBA")
    if rotate:
        img = img.rotate(-float(rotate), expand=True, resample=Image.BICUBIC)
    box = img.getchannel("A").getbbox()
    if not box:
        raise HTTPException(400, "de afbeelding is helemaal transparant")
    img = img.crop(box)
    side = max(1, int(size * scale))
    f = side / max(img.size)
    img = img.resize((max(1, round(img.width * f)), max(1, round(img.height * f))), Image.LANCZOS)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.alpha_composite(img, ((size - img.width) // 2, (size - img.height) // 2))
    return out


def register(app, C):
    root = C.DATA / "map"
    work = C.UPLOAD / "map"
    for d in (root, work):
        d.mkdir(parents=True, exist_ok=True)
    state_file = root / "state.json"
    job = {"running": False}
    job_lock = threading.Lock()

    def fs():
        if not getattr(C, "game_fs", None):
            raise HTTPException(503, "game-bron niet beschikbaar (FH6 Audio-plugin niet geladen)")
        return C.game_fs()

    def tex(name):
        fn = getattr(C, "textures_" + name, None)
        if not fn:
            raise HTTPException(503, "FH6 Textures-plugin niet geladen")
        return fn

    def load_state():
        try:
            return json.loads(state_file.read_text())
        except (OSError, ValueError):
            return {}

    def save_state(s):
        tmp = state_file.with_suffix(".part")
        tmp.write_text(json.dumps(s, indent=1))
        tmp.replace(state_file)

    def decode(src, member):
        raw = tex("read")(src, member)
        t = T.parse(raw)
        return T.decode(raw, t), t

    def png_response(img, mx=None):
        return Response(T.png(img, mx), media_type="image/png", headers={"Cache-Control": "no-store"})

    def ref_image(ref):
        """Referentiebeeld: een id uit de Logo's-bibliotheek (Branding) of een upload-pad in ModLab."""
        from PIL import Image
        if not ref:
            return None
        if LIB_RE.fullmatch(ref):
            p = C.DATA / "branding" / "library" / f"{ref}.png"
        else:
            try:
                p = C.safe_path(ref)
            except Exception:
                raise HTTPException(400, "referentiebeeld niet gevonden")
        try:
            img = Image.open(p)
            img.load()
        except Exception as e:
            raise HTTPException(400, f"referentiebeeld niet te openen: {type(e).__name__}")
        img = img.convert("RGB")
        img.thumbnail((1024, 1024))
        return img

    def lut_for(season, o):
        ref = ref_image(o.get("ref"))
        if ref is None:
            return None
        whole, _ = decode(season_src(season), "0-0-0.swatchbin")
        return match_lut(whole, ref)

    def write_png(img, name):
        p = work / f"{uuid.uuid4().hex[:12]}_{name}.png"
        img.save(p, "PNG")
        return p

    # ------------------------------------------------------------------ info en voorbeeld
    @app.get("/api/map/info")
    def info():
        f = fs()
        seasons = []
        for s in SEASONS:
            src = season_src(s)
            real = f.find(src)
            seasons.append({"season": s, "src": src, "found": bool(real), "size": f.size(real) if real else 0})
        inst = tex("installed")()
        mine = {src: len(files) for src, files in inst.items()
                if src in {x["src"] for x in seasons} | {SHEET_SRC, CHEVRON_SRC}}
        meta_of = tex("staged_meta")
        zips_ = load_state().get("zips", {})
        # restanten = wat de game kan laden zonder dat ModLab het bijhoudt: losse tegels (of een lege tegelmap),
        # een kaart-zip die nergens geregistreerd staat, of een manifestregel zonder zip
        tzips = C.textures_installed_zips() if getattr(C, "textures_installed_zips", None) else {}
        try:
            lf, ld, lp = leftovers(f, [x["season"] for x in seasons])
            left = set()
            for s in SEASONS:
                src = season_src(s)
                has_zip = any(x["season"] == s and x["kind"] == "zip" for x in lf)
                line = any(f"map_brio_{s.lower()}.zip" in p.lower() for p in lp)
                if any(x["season"] == s and x["kind"] == "loose" for x in lf) and not inst.get(src):
                    left.add(s)
                if any(d.lower().endswith(f"map_brio_{s.lower()}") for d in ld) and not inst.get(src):
                    left.add(s)
                if has_zip and src not in zips_ and src not in tzips:
                    left.add(s)
                if line and not has_zip:
                    left.add(s)
            left = sorted(left)
        except Exception:
            left = []
        parts = {
            "map": {"staged": [x["season"] for x in seasons if meta_of(x["src"])],
                    "installed": [x["season"] for x in seasons
                                  if inst.get(x["src"]) or x["src"] in zips_ or x["src"] in tzips],
                    "installed_as": {x["season"]: (("test-" + zips_[x["src"]]["test"]) if zips_.get(x["src"], {}).get("test")
                                                     else "zip" if (x["src"] in zips_ or x["src"] in tzips) else "loose")
                                     for x in seasons if inst.get(x["src"]) or x["src"] in zips_ or x["src"] in tzips},
                    # kaartbestanden in mediapc (of manifestregels), ook als ModLab ze niet bijhoudt
                    "leftovers": left},
            "marker": {"staged": SHEET_MEMBER in meta_of(SHEET_SRC),
                       "installed": SHEET_MEMBER in inst.get(SHEET_SRC, {})},
        }
        return {"parts": parts, "seasons": seasons, "tiles": sum(1 for _ in tiles()), "tile_size": TILE, "full_size": FULL,
                "levels": LEVELS, "presets": PRESETS, "sheet": {"src": SHEET_SRC, "member": SHEET_MEMBER, "cell": CELL},
                "chevron": {"src": CHEVRON_SRC, "member": CHEVRON_MEMBER}, "installed": mine,
                "state": load_state(), "game_running": G.game_running(f), "job": dict(job)}

    @app.get("/api/map/tile.png")
    def tile_png(season: str = "Summer", tile: str = "0-0-0", max: int = 1024, style: str = ""):
        if not re.fullmatch(r"[0-3]-[0-7]-[0-7]", tile):
            raise HTTPException(400, "tegel: L-rij-kolom, bv. 0-0-0")
        img, _ = decode(season_src(season), f"{tile}.swatchbin")
        if style:
            try:
                o = style_opts(json.loads(style))
            except ValueError:
                raise HTTPException(400, "stijl is geen geldige JSON")
            img = apply_style(img, o, lut_for(season, o))
        return png_response(img, min(int(max or 1024), 1024))

    @app.get("/api/map/sheet.png")
    def sheet_png(staged: bool = False, max: int = 512):
        if staged:
            p = work / "sheet_staged.png"
            if not p.is_file():
                raise HTTPException(404, "nog geen nieuw icoon klaargezet")
            from PIL import Image
            return png_response(Image.open(p).convert("RGBA"), max)
        img, _ = decode(SHEET_SRC, SHEET_MEMBER)
        return png_response(img, max)

    # ------------------------------------------------------------------ kaart klaarzetten (achtergrondtaak)
    def run_map_job(seasons, o, big_path):
        try:
            big = None
            if big_path:
                from PIL import Image
                Image.MAX_IMAGE_PIXELS = FULL * FULL * 2
                big = Image.open(big_path)
                big.load()
                cut = cut_tiles(big)
            names = [n for *_, n in tiles()]
            job.update(total=len(names) * len(seasons), done=0)
            for s in seasons:
                src = season_src(s)
                lut = None if big else lut_for(s, o)
                for name in names:
                    if big is not None:
                        img = apply_style(cut[name], o) if o["preset"] != "origineel" else cut[name]
                    else:
                        img, _ = decode(src, name)
                        img = apply_style(img, o, lut)
                    p = write_png(img, name[:-len(".swatchbin")])
                    try:
                        tex("stage")(src, name, "upload", 1, False, upload=str(p))
                    finally:
                        p.unlink(missing_ok=True)
                    job["done"] += 1
                    job["current"] = f"{s} {name}"
            st = load_state()
            st["map"] = {"seasons": seasons, "style": {k: v for k, v in o.items()}, "own_image": bool(big_path),
                         "staged": time.time()}
            save_state(st)
            job.update(state="klaar", finished=time.time())
        except HTTPException as e:
            job.update(state="fout", error=str(e.detail))
        except Exception as e:
            job.update(state="fout", error=f"{type(e).__name__}: {e}")
        finally:
            job["running"] = False

    @app.post("/api/map/stage")
    def stage_map(body: dict):
        """Zet de kaarttegels van de gekozen seizoenen klaar met een stijl (of uit één eigen kaartbeeld).
        Er wordt nog niets naar de game geschreven."""
        seasons = body.get("seasons") or ["Summer"]
        seasons = [season_src(s) and s for s in seasons]
        o = style_opts(body)
        big_path = None
        if body.get("image"):
            try:
                big_path = C.safe_path(str(body["image"]))
            except Exception:
                raise HTTPException(400, "kaartbeeld niet gevonden")
        with job_lock:
            if job.get("running"):
                raise HTTPException(409, "er loopt al een kaarttaak")
            job.clear()
            job.update(running=True, state="bezig", started=time.time(), seasons=seasons, total=0, done=0)
        threading.Thread(target=run_map_job, args=(seasons, o, big_path), daemon=True).start()
        return {"started": True, "seasons": seasons, "tiles": sum(1 for _ in tiles()) * len(seasons)}

    @app.get("/api/map/job")
    def job_status():
        return dict(job)

    # ------------------------------------------------------------------ spelersicoon
    @app.post("/api/map/marker/stage")
    def stage_marker(body: dict):
        """Vervangt vak `cell` (standaard 0, het spelersicoon) van MiniMapVehicleSheet door een auto van bovenaf.
        Bron: upload (pad), lib (id uit de Logo's-bibliotheek) of demo (getekende auto in `color`)."""
        from PIL import Image
        cell = int(clamp(body.get("cell", 0), 0, 19, 0))
        scale = clamp(body.get("scale", 0.9), 0.3, 1.0, 0.9)
        rotate = clamp(body.get("rotate", 0), -180, 180, 0)
        if body.get("lib"):
            if not LIB_RE.fullmatch(str(body["lib"])):
                raise HTTPException(400, "ongeldige afbeelding")
            car = Image.open(C.DATA / "branding" / "library" / f"{body['lib']}.png")
        elif body.get("upload"):
            try:
                car = Image.open(C.safe_path(str(body["upload"])))
            except Exception as e:
                raise HTTPException(400, f"afbeelding niet te openen: {type(e).__name__}")
        else:
            c = str(body.get("color") or "#dc2828").lstrip("#")
            if not re.fullmatch(r"[0-9a-fA-F]{6}", c):
                raise HTTPException(400, "kleur: #rrggbb")
            car = demo_car(tuple(int(c[i:i + 2], 16) for i in (0, 2, 4)))
        car.load()
        car = car.convert("RGBA")
        if body.get("key_bg"):
            car = key_background(car)
        icon = fit_icon(car, CELL, scale, rotate)
        sheet, t = decode(SHEET_SRC, SHEET_MEMBER)
        cols = t["width"] // CELL
        x, y = (cell % cols) * CELL, (cell // cols) * CELL
        sheet = sheet.convert("RGBA")
        sheet.paste((0, 0, 0, 0), (x, y, x + CELL, y + CELL))
        sheet.alpha_composite(icon, (x, y))
        sheet.save(work / "sheet_staged.png", "PNG")
        p = write_png(sheet, "sheet")
        try:
            meta = tex("stage")(SHEET_SRC, SHEET_MEMBER, "upload", 1, False, upload=str(p))
        finally:
            p.unlink(missing_ok=True)
        st = load_state()
        st["marker"] = {"cell": cell, "scale": scale, "rotate": rotate, "source": "lib" if body.get("lib") else
                        "upload" if body.get("upload") else "demo", "staged": time.time()}
        save_state(st)
        return {"staged": SHEET_MEMBER, "cell": cell, **meta}

    # ------------------------------------------------------------------ installeren / terugzetten
    def srcs_for(what, seasons):
        if what == "map":
            return [season_src(s) for s in (seasons or SEASONS)]
        if what == "marker":
            return [SHEET_SRC]
        raise HTTPException(400, "wat: map of marker")

    def staged_tiles(src):
        """{tegelnaam: bytes} van de klaargezette tegels van één seizoen (FH6 Textures-map op de server)."""
        key = src[len("media/"):-len(".zip")]
        d = C.DATA / "textures" / "staged" / key
        out = {}
        for m in sorted(tex("staged_meta")(src)):
            p = d / m
            if p.is_file():
                out[m] = p.read_bytes()
        return out

    def original_zip(f, src):
        """Originele zip: de kopie op de server (eerste installatie), anders uit media/ (en dan meteen bewaren)."""
        for b in reversed(load_state().get("orig_backups", [])):
            p = root / "originals" / b["id"] / src
            if src in b.get("srcs", []) and p.is_file():
                return p.read_bytes()
        real = f.find(src)
        if not real:
            raise HTTPException(404, f"{src} niet gevonden in de game-map")
        data = f.read_bytes(real)
        if len(data) != f.size(real):
            raise HTTPException(502, f"{src} onvolledig gelezen")
        stamp = time.strftime("%Y%m%d_%H%M%S")
        dst = root / "originals" / stamp / src
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        st = load_state()
        st["orig_backup_srcs"] = sorted(set(st.get("orig_backup_srcs", [])) | {src})
        st.setdefault("orig_backups", []).append({"id": stamp, "srcs": [src], "when": time.time()})
        save_state(st)
        return data

    def write_file(f, rel, data):
        with G.open_write(f, rel) as out:
            out.write(data)
        if f.size(rel) != len(data):
            raise HTTPException(502, f"controle mislukt: {rel} heeft na het schrijven een andere grootte")

    def reencoded_tiles(orig: bytes):
        """Test 'opnieuw gecodeerd': elke tegel uit de originele zip gedecodeerd en ongewijzigd opnieuw gecodeerd,
        precies zoals 'Klaarzetten' dat doet, maar zonder stijl."""
        import zipfile
        out = {}
        with zipfile.ZipFile(io.BytesIO(orig)) as z:
            for name in z.namelist():
                if not name.lower().endswith(".swatchbin"):
                    continue
                d = z.read(name)
                try:
                    info = T.parse(d)
                    if info.get("editable"):
                        out[name] = T.rebuild(d, T.decode(d, info), info)
                except Exception:
                    continue
        return out

    def install_zip(srcs, dry, test=None):
        """Kaart als volledige zip in mediapc + regel in zipmanifest.user.xml (zie de uitleg bovenaan).
        test: None = klaargezette tegels; 'original' = originele tegels byte voor byte (test van zip + manifest +
        loader); 'reencode' = originele tegels opnieuw gecodeerd zonder stijl (test van de texture-encoder)."""
        if test not in (None, "original", "reencode"):
            raise HTTPException(400, "test moet 'original' of 'reencode' zijn")
        f = fs()
        inst = tex("installed")()
        plan = []
        for src in srcs:
            tiles_ = staged_tiles(src) if not test else {"test": True}
            if not tiles_:
                continue
            tgt = zip_target(src)
            real = f.find(src)
            plan.append({"src": src, "target": tgt, "tiles": len(tiles_), "exists": bool(f.find(tgt)),
                         "loose": len(inst.get(src, {})), "size": f.size(real) if real else 0})
        if not plan:
            raise HTTPException(400, "nog niets klaargezet: eerst 'Klaarzetten'")
        mreal = f.find(MANIFEST)
        running = G.game_running(f)
        out = {"what": "map", "mode": "zip", "dry_run": dry, "files": plan, "manifest": MANIFEST if mreal else None,
               "game_running": running,
               "note": "kaart als volledige zip + regel in zipmanifest.user.xml; losse tegels worden weggehaald",
               "results": [{"files": plan + ([{"target": MANIFEST, "size": 0}] if mreal else []),
                            "game_running": running}]}
        if dry:
            return out
        if not mreal:
            raise HTTPException(404, f"{MANIFEST} niet gevonden in de game-map: zonder die regel laadt de game de zip niet")
        G.refuse_if_running(f)
        if not getattr(C, "backup_to_game", None):
            raise HTTPException(503, "Back-up alles is niet geladen: ModLab installeert niets zonder back-up")
        rels = [p["target"] for p in plan] + [MANIFEST]
        for p in plan:
            rels += [x["target"] for x in inst.get(p["src"], {}).values()]
        bid = C.backup_to_game(rels, f"kaart als zip ({len(plan)} seizoen(en))")["id"]
        built, ents = [], []
        for p in plan:
            orig = original_zip(f, p["src"])
            repl = {} if test == "original" else reencoded_tiles(orig) if test == "reencode" else staged_tiles(p["src"])
            if test:
                p["tiles"] = len(repl)
            data = build_zip(orig, repl)
            ents.append(manifest_entry(data, p["target"]))
            built.append((p, data))
        raw = f.read_bytes(mreal)       # vers gelezen, vlak voor het schrijven
        (root / f"zipmanifest_{bid}.xml").write_bytes(raw)
        new, added, changed = manifest_add(raw, ents)
        st = load_state()
        zst = st.setdefault("zips", {})
        for (p, data), (path, _) in zip(built, ents):
            write_file(f, p["target"], data)
            zst[p["src"]] = {"target": p["target"], "manifest_path": path, "size": len(data), "backup": bid,
                             "installed": time.time(), **({"test": test} if test else {})}
            save_state(st)
        if added or changed:
            write_file(f, mreal, new)
        loose = []
        for p in plan:   # losse tegels van de oude manier weghalen (zitten in de back-up)
            if inst.get(p["src"]):
                loose.append(tex("uninstall")({"src": p["src"], "dry_run": False}))
        n_loose = sum(len(r.get("files", [])) for r in loose)
        # losse tegels die ModLab niet (meer) bijhield: die laadt de game vóór de zip (= zwarte kaart)
        extra = clean_leftovers(f, [s for s in SEASONS if season_src(s) in {p["src"] for p in plan}], loose_only=True)
        log = [f"back-up (game-pc): {bid}"] + [f"geschreven: {p['target']} ({len(d) / 1e6:.1f} MB, {p['tiles']} tegels)"
                                                for p, d in built]
        if test:
            log.append({"original": "TEST 1: originele tegels ongewijzigd. Start de game en kijk naar de kaart.",
                        "reencode": "TEST 2: originele tegels opnieuw gecodeerd, zonder stijl. Start de game en kijk "
                                    "naar de kaart."}[test])
        log.append(f"{MANIFEST}: {added} regel(s) toegevoegd, {changed} bijgewerkt")
        if n_loose:
            log.append(f"{n_loose} losse tegel(s) van de vorige installatie weggehaald")
        log += extra
        return {**out, "backup": bid, "backups": [bid], "manifest_added": added, "manifest_changed": changed,
                "loose_removed": n_loose, "results": [{"files": out["results"][0]["files"], "log": log}]}

    def uninstall_zip(srcs, dry):
        f = fs()
        st = load_state()
        zst = st.get("zips", {})
        todo = [(s, zst[s]) for s in srcs if s in zst]
        files = [{"src": s, "target": z["target"], "action": "remove", "size": z.get("size", 0)} for s, z in todo]
        out = {"what": "map", "mode": "zip", "dry_run": dry, "files": files, "game_running": G.game_running(f)}
        if dry or not todo:
            return out
        G.refuse_if_running(f)
        mreal = f.find(MANIFEST)
        bid = C.backup_to_game([z["target"] for _, z in todo] + ([MANIFEST] if mreal else []), "kaart-zip verwijderd")["id"]
        if mreal:
            raw = f.read_bytes(mreal)
            new = manifest_drop(raw, [z["manifest_path"] for _, z in todo])
            if new != raw:
                write_file(f, mreal, new)
        for s, z in todo:
            if f.find(z["target"]):
                f.remove(z["target"])
            zst.pop(s, None)
        save_state(st)
        return {**out, "backup": bid, "log": [f"back-up (game-pc): {bid}"] + [f"verwijderd: {z['target']}" for _, z in todo]
                + [f"{MANIFEST}: eigen regel(s) weggehaald"]}

    # ------------------------------------------------------------------ restanten (los van wat ModLab bijhoudt)
    # Na 'Uit' bleef de kaart in de game zwart (15-12-2026): 'Uit' haalde alleen weg wat in de eigen state stond.
    # Losse tegels van eerdere pogingen (of een lege Map_Brio_<seizoen>-map), een kaart-zip die via FH6 Textures
    # gezet was en manifestregels die naar een verdwenen zip wijzen bleven staan, en die laadt de game nog.
    # Daarom kijkt 'Uit' nu ook rechtstreeks in mediapc en haalt alles van de kaart weg (met back-up).
    def leftovers(f, seasons):
        """-> (bestanden, lege mappen, manifest-paden) van de kaart in mediapc voor deze seizoenen."""
        files, dirs = [], []
        for s in seasons:
            tgt = zip_target(season_src(s))
            z = f.find(tgt)
            if z:
                files.append({"target": z, "kind": "zip", "season": s, "size": f.size(z) or 0, "action": "remove"})
            d = f.find(tgt[:-len(".zip")])
            if d:
                try:
                    found = G.walk(f, d)
                except Exception:
                    found = None              # geen map (of onleesbaar): dan als los bestand behandelen
                if found is None:
                    files.append({"target": d, "kind": "loose", "season": s, "size": f.size(d) or 0, "action": "remove"})
                else:
                    files += [{"target": r, "kind": "loose", "season": s, "size": n, "action": "remove"} for r, n in found]
                    dirs.append(d)
        paths = []
        m = f.find(MANIFEST)
        if m:
            wanted = {("game:\\" + zip_target(season_src(s)).replace("/", "\\")).lower() for s in seasons}
            paths = manifest_paths(f.read_bytes(m), wanted)
        return files, dirs, paths

    def remove_empty_dirs(f, rel):
        """Lege mappen onder rel (en rel zelf) weghalen, diepste eerst; mappen met inhoud blijven staan."""
        real = f.find(rel)
        if not real:
            return 0
        n = 0
        for e in f.listdir(real):
            if e.is_dir:
                n += remove_empty_dirs(f, f"{real}/{e.name}")
        if f.listdir(real):
            return n
        if G.is_smb(f):
            f._smb().rmdir(f._unc(real), **f._kw())
        else:
            f._p(real).rmdir()
        return n + 1

    def clean_leftovers(f, seasons, keep=(), loose_only=False):
        """Alles van de kaart uit mediapc halen (behalve `keep`: zips die net als origineel van iemand anders zijn
        teruggezet). loose_only: alleen losse tegels en tegelmappen (bij installeren als zip). Met back-up.
        -> log-regels (leeg als er niets was)."""
        keep = {k.lower() for k in keep}
        files, dirs, paths = leftovers(f, seasons)
        if loose_only:
            files, paths = [x for x in files if x["kind"] == "loose"], []
        files = [x for x in files if x["target"].lower() not in keep]
        kept = {("game:\\" + k.replace("/", "\\")).lower() for k in keep}
        paths = [p for p in paths if p.lower() not in kept]
        if not (files or dirs or paths):
            return []
        G.refuse_if_running(f)
        if not getattr(C, "backup_to_game", None):
            raise HTTPException(503, "Back-up alles is niet geladen: ModLab verwijdert niets zonder back-up")
        mreal = f.find(MANIFEST)
        rels = [x["target"] for x in files] + ([MANIFEST] if (mreal and paths) else [])
        log = []
        if rels:
            bid = C.backup_to_game(rels, f"kaart opgeruimd ({len(files)} bestand(en) in mediapc)")["id"]
            log.append(f"back-up (game-pc): {bid}")
        if paths and mreal:
            raw = f.read_bytes(mreal)
            new = manifest_drop(raw, paths)
            if new != raw:
                write_file(f, mreal, new)
            log.append(f"{MANIFEST}: {len(paths)} kaartregel(s) weggehaald")
        for x in files:
            f.remove(x["target"])
        nz = sum(1 for x in files if x["kind"] == "zip")
        if nz:
            log.append(f"{nz} kaart-zip(s) uit mediapc weggehaald")
        if len(files) - nz:
            log.append(f"{len(files) - nz} losse tegel(s) weggehaald die ModLab niet (meer) bijhield")
        nd = sum(remove_empty_dirs(f, d) for d in dirs)
        if nd:
            log.append(f"{nd} lege kaartmap(pen) weggehaald")
        if loose_only:
            return log
        st = load_state()
        for s in seasons:
            st.get("zips", {}).pop(season_src(s), None)
        save_state(st)
        forget = getattr(C, "textures_forget", None)
        if forget:
            for s in seasons:
                forget(season_src(s))
        return log

    @app.post("/api/map/install")
    def install(body: dict):
        """dry_run (standaard): plan. Kaart: als volledige zip (mode 'zip', standaard) of losse tegels ('loose').
        Spelersicoon: los bestand via FH6 Textures. Altijd met back-up."""
        what = str(body.get("what") or "map")
        dry = bool(body.get("dry_run", True))
        if what == "map" and str(body.get("mode") or "zip") == "zip":
            return install_zip(srcs_for(what, body.get("seasons")), dry, body.get("test") or None)
        meta_of = tex("staged_meta")
        srcs = [s for s in srcs_for(what, body.get("seasons")) if meta_of(s)]
        if not srcs:
            raise HTTPException(400, "nog niets klaargezet: eerst 'Klaarzetten'")
        paths = [SHEET_MEMBER] if what == "marker" else None
        orig_backup = None
        if not dry:
            f = fs()
            G.refuse_if_running(f)
            st = load_state()
            done = set(st.get("orig_backup_srcs", []))
            todo = [s for s in srcs if s not in done]
            if todo:
                # media/ wordt nooit aangepast, maar Jonas wil de originele kaart apart bewaard: kopie op de server
                # (de back-up op de game-pc neemt alleen mediapc-bestanden)
                orig_backup = time.strftime("%Y%m%d_%H%M%S")
                for src in todo:
                    real = f.find(src)
                    if not real:
                        raise HTTPException(404, f"{src} niet gevonden in de game-map")
                    dst = root / "originals" / orig_backup / src
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    data = f.read_bytes(real)
                    if len(data) != f.size(real):
                        raise HTTPException(502, f"back-up van {src} onvolledig")
                    dst.write_bytes(data)
                st["orig_backup_srcs"] = sorted(done | set(todo))
                st.setdefault("orig_backups", []).append({"id": orig_backup, "srcs": todo, "when": time.time()})
                save_state(st)
        out = []
        for s in srcs:
            r = tex("install")({"src": s, "dry_run": dry, **({"paths": paths} if paths else {})})
            out.append(r)
        return {"what": what, "dry_run": dry, "results": out, "files": sum(len(r.get("files", [])) for r in out),
                "bytes": sum(r.get("bytes", 0) for r in out), "game_running": out[0].get("game_running"),
                "backups": [r.get("backup") for r in out if r.get("backup")], "orig_backup": orig_backup}

    @app.post("/api/map/uninstall")
    def uninstall(body: dict):
        what = str(body.get("what") or "map")
        dry = bool(body.get("dry_run", True))
        all_srcs = srcs_for(what, body.get("seasons"))
        zip_res = uninstall_zip(all_srcs, dry) if what == "map" else None
        inst = tex("installed")()
        # een kaart-zip die via de FH6 Textures-pagina gezet is, staat niet in installed() maar in installed_zips()
        tzips = C.textures_installed_zips() if (what == "map" and getattr(C, "textures_installed_zips", None)) else {}
        srcs = [s for s in all_srcs if inst.get(s) or s in tzips]
        if what == "marker":
            srcs = [s for s in srcs if SHEET_MEMBER in inst.get(s, {})]
        out = [tex("uninstall")({"src": s, "dry_run": dry, **({"paths": [SHEET_MEMBER]} if what == "marker" else {})})
               for s in srcs]
        if zip_res and zip_res["files"]:
            out = [zip_res] + out
        if what == "map":
            f = fs()
            seasons = [s for s in SEASONS if season_src(s) in all_srcs]
            if dry:
                # restanten die hierboven nog niet in het plan staan, zodat de bevestiging ze ook toont
                files, dirs, paths = leftovers(f, seasons)
                seen = {x.get("target", "").lower() for r in out for x in r.get("files", [])}
                extra = [x for x in files if x["target"].lower() not in seen]
                extra += [{"target": d + "/", "kind": "dir", "size": 0, "action": "remove"} for d in dirs
                          if not any(x["target"].lower().startswith(d.lower() + "/") for x in files)]
                if paths and not any(x["kind"] == "zip" for x in files):
                    extra.append({"target": f"{MANIFEST} ({len(paths)} kaartregel(s) zonder zip)", "kind": "manifest",
                                  "size": 0, "action": "edit"})
                if extra:
                    out.append({"files": extra, "leftovers": True})
            else:
                keep = [x["target"] for r in out for x in r.get("files", []) if x.get("action") == "restore"]
                log = clean_leftovers(f, seasons, keep)
                if log:
                    out.append({"files": [], "log": log, "leftovers": True})
        return {"what": what, "dry_run": dry, "results": out, "zip": zip_res,
                "game_running": (zip_res or {}).get("game_running")}

    C.map_tiles = tiles
