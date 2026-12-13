"""Lucht & tijd: TimeOfDay_Brio.ppr aanpassen vanuit een 'recept' (pure functies, geen I/O).

TimeOfDay_Brio.ppr (media/TimeOfDay/) is een binaire parameterlijst (plugins/fh6_ppr.py, niet versleuteld) met
±2350 blokken voor lucht, mist, zon/maan en wolken over de dag (o.a. types Sky, Fog, SkyPreset). De meeste waarden
zijn curves over de tijd van de dag of kleurcurves.

Een recept bestaat uit regels: {type, block, field, op, value, hours}
  type/block/field  patroon (fnmatch, hoofdletterongevoelig) op bloktype, bloknaam en veldnaam; '*' = alles
  op                mul (× value), add (+ value), set (= value), tint (× [r, g, b] op kleuren)
  hours             optioneel [van, tot] in uren (mag over middernacht: [20, 5.5]): alleen curve-sleutels in dat
                    venster. De x-as van een curve is 0..1 (dag) of 0..24 (uren); anders wordt het venster
                    overgeslagen en geteld als 'overgeslagen'.
De schuifjes (mist, lucht, zon, nacht, gouden uur, ...) zijn vaste regels op veldnamen. Welke velden ze in het echte
bestand raken, staat in het voorbeeld (aantal per schuif): 0 = de naam komt in dit bestand niet voor.
Alle waarden in de presets zijn eigen keuzes van ModLab.
"""
from __future__ import annotations

import copy
import fnmatch
import math

from plugins.fh6_ppr import Ppr, PprError, decode_value, encode_value

MAX_RULES = 60
OPS = ("mul", "add", "set", "tint")

# Schuifjes: (sleutel, regels). Elke regel krijgt 'op' en 'value' uit de schuif (factor, 1 = niets).
# Patronen op veldnamen; ze zijn bewust ruim (lucht- en mistvelden heten in FH6 bv. 'SkyIntensity', 'Fog.Density').
SLIDERS = {
    "fog": {"nl": "Mist", "en": "Fog", "min": 0.0, "max": 3.0,
            "help_nl": "× dichtheid van de mist en nevel (0 = geen mist, 1 = zoals het is)",
            "help_en": "× density of fog and haze (0 = no fog, 1 = as is)",
            "fields": ["*fog*density*", "*fogdensity*", "*fog*amount*", "*haze*density*", "*hazedensity*",
                       "*heightfog*density*", "*fog*thickness*"]},
    "sky": {"nl": "Helderheid lucht", "en": "Sky brightness", "min": 0.2, "max": 3.0,
            "help_nl": "× hoe fel de lucht zelf is (overdag én 's nachts)",
            "help_en": "× how bright the sky itself is (day and night)",
            "fields": ["*skyintensity*", "*sky*intensity*", "*skybrightness*", "*sky*brightness*"]},
    "sun": {"nl": "Zon", "en": "Sun", "min": 0.2, "max": 3.0,
            "help_nl": "× sterkte van het zonlicht", "help_en": "× strength of the sunlight",
            "fields": ["*sun*intensity*", "*sunintensity*", "*sun*brightness*", "*sunlight*intensity*",
                       "*directional*intensity*"]},
    "ambient": {"nl": "Omgevingslicht", "en": "Ambient light", "min": 0.2, "max": 3.0,
                "help_nl": "× indirect licht (schaduwen lichter of donkerder)",
                "help_en": "× indirect light (shadows lighter or darker)",
                "fields": ["*ambient*intensity*", "*ambientintensity*", "*ambient*scale*", "*skylight*intensity*"]},
    "night": {"nl": "Nachtlicht", "en": "Night light", "min": 0.05, "max": 2.0, "hours": [20.5, 5.0],
              "help_nl": "× licht van lucht, maan en omgeving tussen 20:30 en 05:00 (lager = donkerdere nachten)",
              "help_en": "× light from sky, moon and ambient between 20:30 and 05:00 (lower = darker nights)",
              "fields": ["*skyintensity*", "*sky*intensity*", "*ambient*intensity*", "*ambientintensity*",
                         "*moon*intensity*", "*moonlight*intensity*", "*skylight*intensity*"]},
    "clouds": {"nl": "Wolken", "en": "Clouds", "min": 0.0, "max": 2.5,
               "help_nl": "× bedekking/dichtheid van de wolken", "help_en": "× coverage/density of the clouds",
               "fields": ["*cloud*coverage*", "*cloudcoverage*", "*cloud*density*", "*clouddensity*",
                          "*cloud*opacity*"]},
    "stars": {"nl": "Sterren", "en": "Stars", "min": 0.0, "max": 4.0,
              "help_nl": "× hoe fel de sterren zijn", "help_en": "× how bright the stars are",
              "fields": ["*star*intensity*", "*starintensity*", "*stars*brightness*", "*starbrightness*"]},
}
# Gouden uur: warmere zonkleur rond zonsopgang en -ondergang (tint op kleurvelden van de zon)
GOLDEN_FIELDS = ["*sun*color*", "*suncolor*", "*sun*colour*", "*sunlight*color*", "*directional*color*"]
GOLDEN_HOURS = [(5.0, 8.5), (16.5, 20.0)]
GOLDEN_TINT = (1.10, 0.97, 0.80)

PRESETS = ["original", "clear", "dark_nights", "golden", "moody", "photo"]


def default_config():
    return {"preset": "original", "sliders": {k: 1.0 for k in SLIDERS}, "golden": 0.0, "rules": []}


def preset(name):
    c = default_config()
    c["preset"] = name
    s = c["sliders"]
    if name == "original":
        return c
    if name == "clear":            # minder mist, heldere lucht
        s.update(fog=0.35, clouds=0.8, sky=1.05)
    elif name == "dark_nights":    # echte donkere nachten met meer sterren
        s.update(night=0.3, stars=1.8)
    elif name == "golden":         # warm gouden uur, iets meer zon
        s.update(sun=1.1)
        c["golden"] = 1.0
    elif name == "moody":          # meer mist en wolken, minder zon
        s.update(fog=1.8, clouds=1.4, sun=0.8, ambient=0.85)
    elif name == "photo":          # fotomodus: helder, warm, donkere nachten
        s.update(fog=0.6, night=0.5, stars=1.5, sun=1.05)
        c["golden"] = 0.7
    else:
        raise BuildError(f"onbekende preset: {name}")
    return c


class BuildError(ValueError):
    pass


def _num(v, lo, hi, name):
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise BuildError(f"{name}: geen getal")
    if not math.isfinite(x) or not lo <= x <= hi:
        raise BuildError(f"{name}: moet tussen {lo} en {hi} liggen")
    return x


def _pat(v, name):
    s = str(v if v is not None else "*").strip() or "*"
    if len(s) > 120:
        raise BuildError(f"{name}: patroon te lang")
    return s


def validate(cfg):
    if not isinstance(cfg, dict):
        raise BuildError("recept ontbreekt")
    out = default_config()
    out["preset"] = str(cfg.get("preset") or "custom")[:20]
    for k, sd in SLIDERS.items():
        out["sliders"][k] = _num((cfg.get("sliders") or {}).get(k, 1.0), sd["min"], sd["max"], sd["nl"])
    out["golden"] = _num(cfg.get("golden", 0.0), 0.0, 2.0, "gouden uur")
    rules = cfg.get("rules") or []
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise BuildError(f"maximaal {MAX_RULES} eigen regels")
    for i, r in enumerate(rules):
        if not isinstance(r, dict):
            raise BuildError(f"regel {i + 1}: ongeldig")
        op = r.get("op")
        if op not in OPS:
            raise BuildError(f"regel {i + 1}: bewerking moet een van {', '.join(OPS)} zijn")
        if op == "tint":
            v = r.get("value")
            if not isinstance(v, (list, tuple)) or len(v) != 3:
                raise BuildError(f"regel {i + 1}: tint vraagt drie getallen (r, g, b)")
            value = [_num(x, 0.0, 4.0, f"regel {i + 1}") for x in v]
        elif op == "mul":
            value = _num(r.get("value"), 0.0, 10.0, f"regel {i + 1}")
        else:
            value = _num(r.get("value"), -1e6, 1e6, f"regel {i + 1}")
        rr = {"type": _pat(r.get("type"), "type"), "block": _pat(r.get("block"), "blok"),
              "field": _pat(r.get("field"), "veld"), "op": op, "value": value}
        if rr["field"] == "*" and rr["block"] == "*" and rr["type"] == "*" and op != "tint":
            raise BuildError(f"regel {i + 1}: kies minstens een veld-, blok- of typepatroon")
        if r.get("hours"):
            h = r["hours"]
            if not isinstance(h, (list, tuple)) or len(h) != 2:
                raise BuildError(f"regel {i + 1}: uren = [van, tot]")
            rr["hours"] = [_num(h[0], 0, 24, "uren"), _num(h[1], 0, 24, "uren")]
        out["rules"].append(rr)
    return out


def slider_rules(cfg):
    """Schuifjes en gouden uur -> gewone regels (met 'group' voor de telling in het voorbeeld)."""
    rules = []
    for k, f in cfg["sliders"].items():
        if abs(f - 1.0) < 1e-9:
            continue
        sd = SLIDERS[k]
        for pat in sd["fields"]:
            r = {"type": "*", "block": "*", "field": pat, "op": "mul", "value": f, "group": k}
            if sd.get("hours"):
                r["hours"] = list(sd["hours"])
            rules.append(r)
    g = cfg.get("golden", 0.0)
    if g > 0:
        tint = [1 + (c - 1) * g for c in GOLDEN_TINT]
        for pat in GOLDEN_FIELDS:
            for h in GOLDEN_HOURS:
                rules.append({"type": "*", "block": "*", "field": pat, "op": "tint", "value": tint, "hours": list(h),
                              "group": "golden"})
    for i, r in enumerate(cfg.get("rules") or []):
        rules.append({**r, "group": f"rule{i + 1}"})
    return rules


def _match(pat, s):
    return fnmatch.fnmatchcase(s.lower(), pat.lower())


def _in_hours(h, win):
    a, b = win
    return a <= h <= b if a <= b else (h >= a or h <= b)


def _hour_scale(ch):
    xs = [k[0] for c in ch for k in c["keys"]]
    if not xs:
        return None
    mx = max(xs)
    if min(xs) < -1e-6:
        return None
    if mx <= 1.0001:
        return 24.0
    if mx <= 24.01:
        return 1.0
    return None


def _apply_num(v, op, val):
    if op == "mul":
        return v * val
    if op == "add":
        return v + val
    if op == "set":
        return val
    return v


def apply_rule(kind, value, rule):
    """-> (nieuwe waarde, aantal aangepaste waarden, overgeslagen?)"""
    op, val, win = rule["op"], rule["value"], rule.get("hours")
    if kind in (0, 3):
        return value, 0, False
    if kind in (1, 2):
        if op == "tint" or win:
            return value, 0, bool(win)
        new = _apply_num(value, op, val)
        return (int(round(new)) if kind == 1 else new), 1, False
    if kind == 4:
        if op == "tint" or win:
            return value, 0, bool(win)
        return [_apply_num(x, op, val) for x in value], 1, False
    if kind == 7:
        if win:
            return value, 0, True
        if op == "tint":
            return [value[0] * val[0], value[1] * val[1], value[2] * val[2], value[3]], 1, False
        if op == "set":
            return value, 0, False
        return [_apply_num(x, op, val) for x in value[:3]] + [value[3]], 1, False
    if kind in (5, 6):
        ch = copy.deepcopy(value)
        scale = _hour_scale(ch) if win else None
        if win and scale is None:
            return value, 0, True
        n = 0
        for c in ch:
            for k in c["keys"]:
                if win and not _in_hours(k[0] * scale, win):
                    continue
                if kind == 6:
                    if op == "tint":
                        k[1], k[2], k[3] = k[1] * val[0], k[2] * val[1], k[3] * val[2]
                    elif op in ("mul", "add"):
                        k[1], k[2], k[3] = (_apply_num(k[1], op, val), _apply_num(k[2], op, val),
                                            _apply_num(k[3], op, val))
                    else:
                        continue
                else:
                    if op == "tint":
                        continue
                    old = k[1]
                    k[1] = _apply_num(old, op, val)
                    if c["cubic"] and op == "mul":
                        k[3] *= val
                        k[5] *= val
                n += 1
        return ch, n, False
    return value, 0, False


def build(basis: bytes, cfg) -> tuple[bytes, dict]:
    """-> (nieuwe bytes, telling {groep: {'fields': n, 'values': n, 'skipped': n}})"""
    doc = Ppr.parse(basis)
    rules = slider_rules(cfg)
    count = {}
    if not rules:
        return basis, count
    for blk in doc.blocks:
        bt, bn = doc.s(blk.type), doc.s(blk.name)
        for f in blk.fields:
            fname = doc.s(f.name)
            done = set()   # een veld dat op meer patronen van dezelfde schuif past, maar één keer aanpassen
            for r in rules:
                if not (_match(r["field"], fname) and _match(r["block"], bn) and _match(r["type"], bt)):
                    continue
                once = (r["group"], tuple(r.get("hours") or ()))
                if once in done:
                    continue
                done.add(once)
                c = count.setdefault(r["group"], {"fields": 0, "values": 0, "skipped": 0})
                try:
                    v = decode_value(doc, f)
                except PprError:
                    c["skipped"] += 1
                    continue
                new, n, skipped = apply_rule(f.kind, v, r)
                if skipped:
                    c["skipped"] += 1
                if n:
                    f.raw = encode_value(doc, f.kind, new)
                    c["fields"] += 1
                    c["values"] += n
    out = doc.dump()
    return out, count


def catalog(data: bytes, limit=4000):
    """Overzicht voor de geavanceerde editor: [{type, blocks, fields: [{name, kind, n}]}]."""
    doc = Ppr.parse(data)
    types = {}
    for blk in doc.blocks:
        t = types.setdefault(doc.s(blk.type), {"type": doc.s(blk.type), "blocks": 0, "names": [], "fields": {}})
        t["blocks"] += 1
        if len(t["names"]) < 30:
            t["names"].append(doc.s(blk.name))
        for f in blk.fields:
            e = t["fields"].setdefault(doc.s(f.name), {"name": doc.s(f.name), "kind": f.kind, "n": 0})
            e["n"] += 1
    out = []
    total = 0
    for t in sorted(types.values(), key=lambda x: -x["blocks"]):
        fl = sorted(t["fields"].values(), key=lambda x: x["name"].lower())
        total += len(fl)
        out.append({**t, "fields": fl[:400]})
        if total > limit:
            break
    return {"blocks": len(doc.blocks), "strings": len(doc.strings), "types": out}


KIND_NL = {0: "aan/uit", 1: "geheel getal", 2: "getal", 3: "tekst", 4: "2 getallen", 5: "curve", 6: "kleurcurve",
           7: "kleur"}


def field_values(data: bytes, field_pat: str, type_pat="*", block_pat="*", limit=40):
    """Huidige waarden van velden die op het patroon passen (voor de geavanceerde editor)."""
    doc = Ppr.parse(data)
    out = []
    for blk in doc.blocks:
        bt, bn = doc.s(blk.type), doc.s(blk.name)
        if not (_match(type_pat, bt) and _match(block_pat, bn)):
            continue
        for f in blk.fields:
            if _match(field_pat, doc.s(f.name)):
                try:
                    v = decode_value(doc, f)
                except PprError:
                    continue
                out.append({"type": bt, "block": bn, "field": doc.s(f.name), "kind": f.kind, "value": v})
                if len(out) >= limit:
                    return out
    return out
