"""FH6 Lichten, deel 2: lichtkleur per auto (pure functies, geen I/O).

Elke auto-zip in media/Cars/<AUTO>.zip (gewone Deflate, niet versleuteld) heeft in de root:
  LightPresets.bin        'LDFB' v3: per lichtbron-preset parameters {u8 id, u8 len, bytes}: kleur, intensiteit,
                          bereik, bundel, glow. Preset-id = zlib.crc32(presetnaam in kleine letters).
                          Formaat: ForzaTechStudio (MIT, github.com/D3FEKT/ForzaTechStudio), aangevuld met eigen
                          metingen (blokken opgevuld tot 4 bytes, v3, extra id's 0x49 = kleur).
  LightPresets.bin_debug  'LDIB': o.a. chunk 'NAME' met de presetnamen (Halogen_Headlight, Red_Halogen, ...).
  Lights.bin              0xDEADBEEF v1: welke lamp (modelbin, positie) welke preset gebruikt.
In de modelbins van de lampen (PrimaryLights/..., SecondaryLights/...) staat bovendien de gloed van het lampglas als
materiaalparameter EmissiveColor_TintColorParam (crc32 0x1D6AA640, RGBA) met Emissive_Intensity_floatVal.

ModLab past alleen bestaande waarden aan (zelfde lengte), voegt niets toe en ontsleutelt niets.
"""
from __future__ import annotations

import io
import struct
import zlib
import zipfile

LDFB = b"LDFB"
LDIB = b"LDIB"
# parameter-id's
P_ENABLED, P_TYPE, P_COLOUR, P_RANGE, P_INTENSITY = 0x00, 0x01, 0x02, 0x03, 0x04
P_TEXTURE, P_GLOW_ON, P_GLOW_BRIGHT, P_GLOW_COLOUR = 0x0B, 0x0C, 0x10, 0x11
COLOUR_IDS = (0x02, 0x11, 0x1D, 0x28, 0x31, 0x49)   # lichtkleur, glow, glow/flare/streak-tint, extra kleur
PARAM_NAMES = {0x00: "LightEnabled", 0x01: "Light.Type", 0x02: "Light.Colour", 0x03: "Light.Range",
               0x04: "Light.Intensity", 0x05: "Light.PenumbraAngle", 0x06: "Light.ConeAngle",
               0x0B: "Light.ProjectedTexture", 0x0C: "GlowEnabled", 0x0D: "Glow.Size", 0x10: "Glow.Brightness",
               0x11: "Glow.Colour", 0x1D: "Glow.Glow.Colour", 0x28: "Glow.Flare.Colour", 0x31: "Glow.Streak.Colour",
               0x48: "Kleurtemperatuur (K)", 0x49: "Kleur (extra)"}
# modelbin-materiaalparameters (crc32 van de naam uit *.shaderbin.xml)
CRC_EMISSIVE_TINT = 0x1D6AA640       # EmissiveColor_TintColorParam
CRC_EMISSIVE_INTENSITY = 0xE76C20ED  # Emissive_Intensity_floatVal
CRC_EMISSIVE_TRIGGER = 0x10B89985    # Emissive_TriggerCarLightParam
CRC_HEADLIGHT_COLOR = 0x796E7357     # Headlight_Color_t10_radiosityColorParam
CRC_TAILLIGHT_COLOR = 0x45E04234     # Taillight_Color_t10_radiosityColorParam
CRC_BRAKELIGHT_COLOR = 0xE813864F    # Brakelight_Color_t10_radiosityColorParam
TYPE_COLOR, TYPE_FLOAT, TYPE_CARLIGHT = 0x01, 0x02, 0x04

# Snelkeuzes voor de koplampkleur (lineaire RGB 0..1; eigen keuzes van ModLab, 'halogen' = waarde uit de game)
HEAD_COLOURS = {
    "halogen": {"rgb": (1.0, 0.7, 0.4), "nl": "Halogeen (warm, origineel bij veel auto's)", "en": "Halogen (warm, original on many cars)"},
    "xenon": {"rgb": (0.85, 0.92, 1.0), "nl": "Xenon (koel wit)", "en": "Xenon (cool white)"},
    "led": {"rgb": (1.0, 0.98, 0.95), "nl": "LED (neutraal wit)", "en": "LED (neutral white)"},
    "blue": {"rgb": (0.6, 0.75, 1.0), "nl": "Blauwig (tuning-look)", "en": "Bluish (tuner look)"},
    "yellow": {"rgb": (1.0, 0.8, 0.15), "nl": "Geel (retro / Frans)", "en": "Yellow (retro / French)"},
}


class LightError(ValueError):
    pass


def crc(name: str) -> int:
    return zlib.crc32(name.lower().encode("ascii")) & 0xFFFFFFFF


# ---------------------------------------------------------------------------------------------------- LightPresets.bin
def parse_presets(data: bytes):
    if len(data) < 16 or data[:4] != LDFB:
        raise LightError("LightPresets.bin: geen LDFB-bestand")
    size, version, count = struct.unpack_from("<III", data, 4)
    if count > 4096:
        raise LightError("LightPresets.bin: onwaarschijnlijk aantal presets")
    pos = 16
    ids = []
    if version >= 2:
        ids = list(struct.unpack_from(f"<{count}I", data, pos))
        pos += 4 * count
    presets = []
    for i in range(count):
        start = pos
        psize, pcount = struct.unpack_from("<II", data, pos)
        if psize < 8 or start + psize > len(data):
            raise LightError(f"LightPresets.bin: preset {i} heeft een ongeldige grootte")
        q = pos + 8
        params = []
        for _ in range(pcount):
            pid, ln = data[q], data[q + 1]
            params.append([pid, bytes(data[q + 2:q + 2 + ln])])
            q += 2 + ln
        if q > start + psize:
            raise LightError(f"LightPresets.bin: preset {i} loopt over zijn blok heen")
        presets.append({"id": ids[i] if ids else i, "params": params, "pad": bytes(data[q:start + psize])})
        pos = start + psize
    return {"version": version, "size": size, "presets": presets, "tail": bytes(data[pos:])}


def dump_presets(doc) -> bytes:
    out = bytearray(LDFB + b"\0" * 12)
    struct.pack_into("<II", out, 8, doc["version"], len(doc["presets"]))
    if doc["version"] >= 2:
        out += struct.pack(f"<{len(doc['presets'])}I", *[p["id"] for p in doc["presets"]])
    for p in doc["presets"]:
        body = bytearray()
        for pid, val in p["params"]:
            body += bytes([pid, len(val)]) + val
        blk = 8 + len(body)
        pad = (-blk) % 4
        padb = p.get("pad", b"")
        padb = padb if len(padb) == pad else b"\0" * pad
        out += struct.pack("<II", blk + pad, len(p["params"])) + body + padb
    out += doc.get("tail", b"")
    struct.pack_into("<I", out, 4, len(out))
    return bytes(out)


def param(p, pid):
    return next((v for i, v in p["params"] if i == pid), None)


def set_param(p, pid, val: bytes):
    for x in p["params"]:
        if x[0] == pid and len(x[1]) == len(val):
            x[1] = val
            return True
    return False


def vec3(b):
    return list(struct.unpack("<3f", b)) if b and len(b) == 12 else None


def f32(b):
    return struct.unpack("<f", b)[0] if b and len(b) == 4 else None


def debug_names(data: bytes):
    """Alle presetnamen uit LightPresets.bin_debug (chunk NAME), of [] als het formaat niet klopt."""
    if not data or data[:4] != LDIB:
        return []
    i = data.find(b"NAME", 0x10C)
    if i < 0 or i + 12 > len(data):
        return []
    _size, count = struct.unpack_from("<II", data, i + 4)
    if count > 4096:
        return []
    base = i + 12 + 4 * count
    offs = struct.unpack_from(f"<{count}I", data, i + 12)
    out = []
    for o in offs:
        s = base + o
        e = data.find(b"\0", s)
        if s >= len(data) or e < 0:
            break
        out.append(data[s:e].decode("ascii", "replace"))
    return out


# ---------------------------------------------------------------------------------------------------- Lights.bin
def parse_lights(data: bytes):
    """[(preset_id, trigger, rol, modelpad)]; [] als het formaat onbekend is."""
    try:
        if struct.unpack_from("<I", data, 0)[0] != 0xDEADBEEF:
            return []
        version, nmodels = struct.unpack_from("<II", data, 4)
        pos, models = 12, []
        for _ in range(nmodels):
            ln = struct.unpack_from("<I", data, pos)[0]
            models.append(data[pos + 4:pos + 4 + ln].decode("ascii", "replace"))
            pos += 4 + ln + 2
        n = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        out = []
        for _ in range(n):
            pid, trig, role, mi = struct.unpack_from("<IHHI", data, pos)
            out.append((pid, trig, role, models[mi] if mi < len(models) else ""))
            pos += 76
        return out
    except (struct.error, IndexError):
        return []


# ---------------------------------------------------------------------------------------------------- overzicht
OTHER_WORDS = ("reverse", "amber", "yellow", "plate", "marker", "interior", "illuminate", "idt", "indicator", "fog",
               "blue", "green", "orange")
REAR_WORDS = ("red", "tail", "brake")
FRONT_WORDS = ("headlight", "halogen", "xenon", "led", "hid", "projection")


def classify(name: str, models):
    """front / rear / other voor een preset. Eerst op naam: achteruitrijlicht, amber/geel, kenteken, interieur en
    mist zijn 'other' (die krijgen nooit de koplamp- of achterlichtkleur), rood/achter/rem is 'rear'. Daarna de
    lampen die hem gebruiken: alleen op een koplamp = 'front'. Witte gloed op een achterlicht (vaak achteruit) blijft
    'other'."""
    low = name.lower()
    m = " ".join(models).lower()
    if any(w in low for w in OTHER_WORDS):
        return "other"
    if any(w in low for w in REAR_WORDS):
        return "rear"
    if "taillight" in m and "headlight" not in m:
        return "other"
    if any(w in low for w in FRONT_WORDS) or "headlight" in m:
        return "front"
    return "other"


def overview(zip_bytes: bytes):
    """Lees de lichtbestanden van een auto-zip: presets met naam, soort en hoofdwaarden + emissie in de modelbins."""
    try:
        z = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile:
        raise LightError("geen geldige zip")
    names = {i.filename.lower(): i for i in z.infolist()}
    if "lightpresets.bin" not in names:
        raise LightError("deze auto-zip heeft geen LightPresets.bin")
    for i in z.infolist():
        if i.compress_type not in (0, 8) or i.flag_bits & 1:
            raise LightError("deze zip is versleuteld of gebruikt een onbekende compressie: ModLab ontsleutelt niets")
    doc = parse_presets(z.read(names["lightpresets.bin"]))
    dbg = debug_names(z.read(names["lightpresets.bin_debug"])) if "lightpresets.bin_debug" in names else []
    byid = {crc(n): n for n in dbg}
    lights = parse_lights(z.read(names["lights.bin"])) if "lights.bin" in names else []
    used = {}
    for pid, trig, role, model in lights:
        used.setdefault(pid, []).append(model)
    out = []
    for p in doc["presets"]:
        nm = byid.get(p["id"], f"preset_{p['id']:08x}")
        models = sorted(set(used.get(p["id"], [])))
        out.append({"id": f"{p['id']:08x}", "name": nm, "kind": classify(nm, models), "lamps": models,
                    "colour": vec3(param(p, P_COLOUR)), "glow_colour": vec3(param(p, P_GLOW_COLOUR)),
                    "intensity": f32(param(p, P_INTENSITY)), "range": f32(param(p, P_RANGE)),
                    "glow": f32(param(p, P_GLOW_BRIGHT)),
                    "enabled": (param(p, P_ENABLED) or b"\x01")[:1] != b"\0" if param(p, P_ENABLED) else None,
                    "kelvin": f32(param(p, 0x48)), "params": len(p["params"])})
    em = []
    for i in z.infolist():
        low = i.filename.lower().replace("\\", "/")
        if low.endswith(".modelbin") and ("primarylights/" in low or "secondarylights/" in low):
            recs = emissive_records(z.read(i))
            if recs:
                em.append({"file": i.filename, "front": "primarylights/" in low,
                           "records": [{"what": r["what"], "value": r["value"]} for r in recs]})
    return {"version": doc["version"], "presets": out, "emissive": em}


# ---------------------------------------------------------------------------------------------------- modelbin-emissie
RECORD_LEN = {0x00: 16, 0x01: 16, 0x02: 4, 0x03: 4, 0x04: 4}
WATCH = {CRC_EMISSIVE_TINT: "tint", CRC_EMISSIVE_INTENSITY: "intensity", CRC_EMISSIVE_TRIGGER: "trigger",
         CRC_HEADLIGHT_COLOR: "headlight_color", CRC_TAILLIGHT_COLOR: "taillight_color",
         CRC_BRAKELIGHT_COLOR: "brakelight_color"}


def emissive_records(data: bytes):
    """Zoek materiaalparameter-records (03 04 <crc32 naam> 01 <crc32 kort> <type> <guid 16> <waarde>)."""
    out = []
    for c, what in WATCH.items():
        pat = b"\x03\x04" + struct.pack("<I", c)
        i = data.find(pat)
        while i >= 0:
            if i + 28 <= len(data) and data[i + 6] == 1:
                t = data[i + 11]
                ln = RECORD_LEN.get(t)
                if ln and i + 28 + ln <= len(data):
                    raw = data[i + 28:i + 28 + ln]
                    if t in (0x00, 0x01):
                        val = [round(x, 4) for x in struct.unpack("<4f", raw)]
                    elif t == 0x02:
                        val = round(struct.unpack("<f", raw)[0], 4)
                    else:
                        val = struct.unpack("<I", raw)[0]
                    out.append({"what": what, "type": t, "offset": i + 28, "value": val})
            i = data.find(pat, i + 1)
    out.sort(key=lambda r: r["offset"])
    return out


def patch_emissive(data: bytes, colour=None, intensity_scale=None, only_lit=True) -> tuple[bytes, int]:
    """Kleur (RGB, alpha blijft) en/of intensiteit van de gloed in een lamp-modelbin aanpassen. only_lit: zwarte
    tinten (lampdelen die niet gloeien) blijven zwart. Geeft (nieuwe bytes, aantal aangepaste records)."""
    b = bytearray(data)
    n = 0
    for r in emissive_records(data):
        o = r["offset"]
        if colour is not None and r["what"] in ("tint", "headlight_color") and r["type"] == TYPE_COLOR:
            cur = struct.unpack_from("<4f", b, o)
            if only_lit and max(cur[:3]) <= 1e-6:
                continue
            struct.pack_into("<4f", b, o, colour[0], colour[1], colour[2], cur[3])
            n += 1
        elif intensity_scale is not None and r["what"] == "intensity" and r["type"] == TYPE_FLOAT:
            cur = struct.unpack_from("<f", b, o)[0]
            struct.pack_into("<f", b, o, cur * intensity_scale)
            n += 1
    return bytes(b), n


# ---------------------------------------------------------------------------------------------------- recept
def validate(cfg):
    if not isinstance(cfg, dict):
        raise LightError("recept ontbreekt")
    out = {"front_colour": None, "front_intensity": 1.0, "front_glass": True,
           "rear_colour": None, "rear_intensity": 1.0, "rear_glass": False, "presets": {}}

    def col(v, name):
        if v in (None, "", "original"):
            return None
        if isinstance(v, str):
            if v in HEAD_COLOURS:
                return list(HEAD_COLOURS[v]["rgb"])
            s = v.lstrip("#")
            if len(s) == 6:
                try:
                    return [round(int(s[i:i + 2], 16) / 255, 4) for i in (0, 2, 4)]
                except ValueError:
                    pass
            raise LightError(f"{name}: onbekende kleur {v!r}")
        if isinstance(v, (list, tuple)) and len(v) == 3:
            try:
                rgb = [float(x) for x in v]
            except (TypeError, ValueError):
                raise LightError(f"{name}: kleur moet 3 getallen zijn")
            if all(0 <= x <= 1 for x in rgb):
                return [round(x, 4) for x in rgb]
        raise LightError(f"{name}: kleur moet een naam, #rrggbb of 3 getallen 0..1 zijn")

    def num(v, lo, hi, name):
        try:
            f = float(v)
        except (TypeError, ValueError):
            raise LightError(f"{name}: geen getal")
        if f != f or not lo <= f <= hi:
            raise LightError(f"{name}: moet tussen {lo} en {hi} liggen")
        return round(f, 4)

    out["front_colour"] = col(cfg.get("front_colour"), "koplampkleur")
    out["rear_colour"] = col(cfg.get("rear_colour"), "achterlichtkleur")
    out["front_intensity"] = num(cfg.get("front_intensity", 1.0), 0.1, 10, "koplamp-sterkte")
    out["rear_intensity"] = num(cfg.get("rear_intensity", 1.0), 0.1, 10, "achterlicht-sterkte")
    out["front_glass"] = bool(cfg.get("front_glass", True))
    out["rear_glass"] = bool(cfg.get("rear_glass", False))
    pr = cfg.get("presets") or {}
    if not isinstance(pr, dict) or len(pr) > 200:
        raise LightError("presets moet een object zijn")
    for k, v in pr.items():
        if not isinstance(v, dict):
            raise LightError(f"preset {k}: moet een object zijn")
        e = {}
        if v.get("colour") not in (None, ""):
            e["colour"] = col(v["colour"], f"preset {k}")
        if v.get("intensity") not in (None, ""):
            e["intensity"] = num(v["intensity"], 0.1, 10, f"preset {k} sterkte")
        if e:
            out["presets"][str(k).lower()[:8]] = e
    return out


def is_noop(cfg):
    return (cfg["front_colour"] is None and cfg["rear_colour"] is None and cfg["front_intensity"] == 1.0
            and cfg["rear_intensity"] == 1.0 and not cfg["presets"])


def apply_presets(data: bytes, names_by_id, lights, cfg):
    """Pas LightPresets.bin aan volgens het recept. Geeft (bytes, log)."""
    doc = parse_presets(data)
    used = {}
    for pid, _t, _r, model in lights:
        used.setdefault(pid, []).append(model)
    log = []
    for p in doc["presets"]:
        nm = names_by_id.get(p["id"], f"preset_{p['id']:08x}")
        kind = classify(nm, used.get(p["id"], []))
        own = cfg["presets"].get(f"{p['id']:08x}", {})
        colour = own.get("colour") or (cfg["front_colour"] if kind == "front" else
                                       cfg["rear_colour"] if kind == "rear" else None)
        scale = own.get("intensity") or (cfg["front_intensity"] if kind == "front" else
                                         cfg["rear_intensity"] if kind == "rear" else 1.0)
        changed = []
        if colour is not None:
            v = struct.pack("<3f", *colour)
            k = sum(set_param(p, pid, v) for pid in COLOUR_IDS)
            if k:
                changed.append(f"kleur ({k}×)")
        if scale != 1.0:
            for pid in (P_INTENSITY, P_GLOW_BRIGHT):
                cur = f32(param(p, pid))
                if cur is not None:
                    set_param(p, pid, struct.pack("<f", cur * scale))
                    changed.append(f"{PARAM_NAMES[pid]} ×{scale:g}")
        if changed:
            log.append({"nl": f"{nm}: " + ", ".join(changed), "en": f"{nm}: " + ", ".join(changed)
                        .replace("kleur", "colour")})
    return dump_presets(doc), log


def rebuild_car_zip(zip_bytes: bytes, cfg) -> tuple[bytes, list]:
    """Nieuwe auto-zip met aangepaste LightPresets.bin (en optioneel de gloed in de lamp-modelbins).
    Alle andere entries blijven byte-gelijk (inhoud); volgorde en namen blijven gelijk."""
    cfg = validate(cfg)
    src = zipfile.ZipFile(io.BytesIO(zip_bytes))
    names = {i.filename.lower(): i for i in src.infolist()}
    for i in src.infolist():
        if i.compress_type not in (0, 8) or i.flag_bits & 1:
            raise LightError("deze zip is versleuteld of gebruikt een onbekende compressie: ModLab ontsleutelt niets")
    if "lightpresets.bin" not in names:
        raise LightError("deze auto-zip heeft geen LightPresets.bin")
    dbg = debug_names(src.read(names["lightpresets.bin_debug"])) if "lightpresets.bin_debug" in names else []
    lights = parse_lights(src.read(names["lights.bin"])) if "lights.bin" in names else []
    new_presets, log = apply_presets(src.read(names["lightpresets.bin"]), {crc(n): n for n in dbg}, lights, cfg)
    repl = {names["lightpresets.bin"].filename: new_presets}
    for i in src.infolist():
        low = i.filename.lower().replace("\\", "/")
        if not low.endswith(".modelbin"):
            continue
        front = "primarylights/" in low
        rear = "secondarylights/" in low
        if front and cfg["front_glass"] and (cfg["front_colour"] or cfg["front_intensity"] != 1.0):
            data, n = patch_emissive(src.read(i), cfg["front_colour"],
                                     cfg["front_intensity"] if cfg["front_intensity"] != 1.0 else None)
        elif rear and cfg["rear_glass"] and (cfg["rear_colour"] or cfg["rear_intensity"] != 1.0):
            data, n = patch_emissive(src.read(i), cfg["rear_colour"],
                                     cfg["rear_intensity"] if cfg["rear_intensity"] != 1.0 else None)
        else:
            continue
        if n:
            repl[i.filename] = data
            log.append({"nl": f"{i.filename}: gloed lampglas ({n} waarden)", "en": f"{i.filename}: lamp glass glow ({n} values)"})
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as dst:
        for i in src.infolist():
            data = repl.get(i.filename)
            if data is None:
                data = src.read(i)
            zi = zipfile.ZipInfo(i.filename, date_time=i.date_time)
            zi.compress_type = i.compress_type
            zi.external_attr = i.external_attr
            dst.writestr(zi, data, compress_type=i.compress_type, compresslevel=6 if i.compress_type == 8 else None)
    return out.getvalue(), log
