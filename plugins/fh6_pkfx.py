"""PopcornFX-effecten van FH6 (.pkfx in media/PopcornFX.zip) lezen en getallen erin aanpassen.

Niet versleuteld: gewone zip (deflate) met gebakken PopcornFX-bestanden (binair, versie 2.19-achtig). Uitgezocht
op 13-12-2026 aan de hand van car_backfire, car_exhaust_fire, car_sparks, surface_smoke en een lege stub:

    0x00 u32 magic 0xCA000B11      0x04 versie (02 13 03 01)     0x08 u32 build (21110)
    0x0C u32 aantal objecten        0x10 u32 aantal klassen       0x14 u32 offset van de stringtabel
    0x18 8 nulbytes                 0x20 per klasse (u32 aantal objecten, u32 id)
    daarna de objecten (0x20, u32 klasse, velden; geneste objecten met een u32-lengte ervoor)
    stringtabel: u32 aantal, per string een lengte (1 byte; >= 0x80: ((b & 0x7f) << 8) | volgende byte) + tekst.
    Eerst de klassenamen (CParticleEffect, ...), dan namen/paden (PG_BackFireIntensity, Library/.../x.dds, ...).

De velden zelf zijn niet gedocumenteerd. Wat wel betrouwbaar te vinden is: de gecompileerde effectprogramma's
(CLayerCompileCache...) bewaren elk getal als 4 of 8 gelijke floats na elkaar (SIMD-'lanes'). Dat zijn de waarden
die de game echt gebruikt: grootte, levensduur, aantal, snelheid, kleurcomponenten. ModLab zoekt die reeksen,
toont ze per programmablok en past een reeks in zijn geheel aan (alle lanes, zelfde lengte, verder niets).
Een kleurvariant van hetzelfde effect in de game (smoke_flare_midnight/_trailblazer) verschilt precies zo:
alleen floats, zelfde lengte.

Welke reeks wat betekent, staat nergens: dat is uitproberen. Effecten met gecompileerde shaders (regen) en
GPU-effecten kunnen getallen ook nog op een andere plek hebben.
"""
from __future__ import annotations

import math
import struct
from collections import Counter

MAGIC = 0xCA000B11
HEAD = struct.Struct("<IIIIII8s")
MAX_SIZE = 16 * 1024 * 1024
MIN_LANES = 4
BLOCK_GAP = 64   # reeksen die minder dan zoveel bytes uit elkaar liggen, horen bij hetzelfde programmablok
TEX_EXT = (".dds", ".tif", ".tiff", ".png", ".tga", ".jpg")


class PkfxError(ValueError):
    pass


def header(raw: bytes):
    if len(raw) < 0x20:
        raise PkfxError("te kort voor een .pkfx")
    if len(raw) > MAX_SIZE:
        raise PkfxError("te groot")
    magic, ver, build, nobj, ncls, stroff, _ = HEAD.unpack_from(raw, 0)
    if magic != MAGIC:
        raise PkfxError("geen gebakken PopcornFX-bestand (magic klopt niet)")
    if not 0x20 + 8 * ncls <= stroff <= len(raw) - 4 or ncls > 4096:
        raise PkfxError("stringtabel ligt buiten het bestand")
    classes = [struct.unpack_from("<II", raw, 0x20 + 8 * i) for i in range(ncls)]
    if sum(c for c, _ in classes) != nobj:
        raise PkfxError("aantal objecten klopt niet met de klassentabel")
    return {"version": ".".join(str(b) for b in struct.pack("<I", ver)), "build": build, "objects": nobj,
            "classes": ncls, "strings_at": stroff, "class_counts": [c for c, _ in classes]}


def strings(raw: bytes, h=None):
    h = h or header(raw)
    p = h["strings_at"]
    (n,) = struct.unpack_from("<I", raw, p)
    p += 4
    out = []
    for _ in range(min(n, 100000)):
        if p >= len(raw):
            break
        ln = raw[p]
        p += 1
        if ln & 0x80:
            ln = ((ln & 0x7F) << 8) | raw[p]
            p += 1
        out.append(raw[p:p + ln].decode("utf-8", "replace"))
        p += ln
    return out


def describe(raw: bytes):
    h = header(raw)
    s = strings(raw, h)
    names = s[:h["classes"]]
    rest = s[h["classes"]:]
    h["class_names"] = names
    h["counts"] = dict(zip(names, h["class_counts"]))
    h["textures"] = sorted({x for x in rest if x.lower().endswith(TEX_EXT)})
    h["materials"] = sorted({x for x in rest if x.lower().endswith(".pkma")})
    h["attributes"] = sorted({x[4:] for x in rest if x.startswith("__a_")})   # wat de game aan het effect doorgeeft
    h["fields"] = sorted({x for x in rest if x in ("SpawnCount", "LifeSpan", "Flux", "FirstSpawnDelay", "Size",
                                                     "Velocity", "Radius", "Rate", "Color", "Diffuse.Color")})
    h["layers"] = h["counts"].get("CLayerCompileCache", 0)
    return h


def _ok(v):
    return math.isfinite(v) and 1e-6 < abs(v) < 1e7


def runs(raw: bytes, start=0x20, end=None):
    """Alle reeksen van >= 4 gelijke 4-byte-waarden die een redelijke float zijn: [(offset, lanes, waarde)].
    Zoekt op elke byte-positie (de floats in .pkfx zijn niet op 4 bytes uitgelijnd)."""
    end = len(raw) if end is None else end
    out = []
    i = start
    while i + 16 <= end:
        w = raw[i:i + 4]
        if raw[i + 4:i + 8] == w and raw[i + 8:i + 12] == w and raw[i + 12:i + 16] == w:
            k = 4
            while i + 4 * (k + 1) <= end and raw[i + 4 * k:i + 4 * k + 4] == w:
                k += 1
            (v,) = struct.unpack("<f", w)
            if w not in (b"\0\0\0\0", b"\xff\xff\xff\xff") and _ok(v):
                out.append((i, k, v))
            i += 4 * k
        else:
            i += 1
    return out


def constants(raw: bytes):
    """Reeksen gegroepeerd in programmablokken: [{'block', 'off', 'lanes', 'value', 'id'}]. id = 'off:lanes'."""
    h = header(raw)
    rs = runs(raw, 0x20 + 8 * h["classes"], h["strings_at"])
    out, block, last = [], 0, None
    for off, k, v in rs:
        if last is not None and off - last > BLOCK_GAP:
            block += 1
        out.append({"id": f"{off}:{k}", "off": off, "lanes": k, "value": float(f"{v:.7g}"), "block": block + 1})
        last = off + 4 * k
    return out


def summary(raw: bytes):
    d = describe(raw)
    cs = constants(raw)
    d["constants"] = cs
    d["blocks"] = max((c["block"] for c in cs), default=0)
    d["common"] = Counter(c["value"] for c in cs).most_common(8)
    return d


def patch(raw: bytes, edits) -> bytes:
    """edits = [{'id': 'off:lanes', 'from': oude waarde, 'value': nieuwe waarde}]. Controleert dat op die plek
    nog precies die reeks staat en schrijft de nieuwe waarde in elke lane. Lengte blijft gelijk."""
    h = header(raw)
    out = bytearray(raw)
    lo, hi = 0x20 + 8 * h["classes"], h["strings_at"]
    seen = set()
    for e in edits:
        try:
            off, k = (int(x) for x in str(e["id"]).split(":"))
            new = float(e["value"])
        except (KeyError, TypeError, ValueError):
            raise PkfxError(f"ongeldige wijziging: {e!r}")
        if off in seen:
            raise PkfxError(f"reeks {off} staat twee keer in de lijst")
        seen.add(off)
        if not (MIN_LANES <= k <= 64) or off < lo or off + 4 * k > hi:
            raise PkfxError(f"reeks {off} ligt buiten de effectdata")
        if not math.isfinite(new) or abs(new) > 1e7:
            raise PkfxError(f"waarde {new} is niet bruikbaar")
        w = raw[off:off + 4]
        if any(raw[off + 4 * j:off + 4 * j + 4] != w for j in range(k)):
            raise PkfxError(f"op {off} staat geen reeks van {k} gelijke waarden (ander bestand?)")
        (cur,) = struct.unpack("<f", w)
        if "from" in e and e["from"] is not None and not math.isclose(cur, float(e["from"]), rel_tol=1e-5, abs_tol=1e-7):
            raise PkfxError(f"op {off} staat {cur:.6g} en niet {e['from']} (ander bestand?)")
        nb = struct.pack("<f", new)
        for j in range(k):
            out[off + 4 * j:off + 4 * j + 4] = nb
    res = bytes(out)
    header(res)
    return res
