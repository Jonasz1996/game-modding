"""Kant-en-klare sets (presets) voor FH6 Game-instellingen.

Een preset is een lijst regels. Elke regel zoekt een instelling op naam (zoals fh6_settings_info.setting_name die
geeft: 'bloom.bloomScale', 'RainEmissionScale_InteriorDay', of een menu-optie als 'MotionBlurAmount'), eventueel
beperkt tot bestanden waarvan het pad een stuk tekst bevat ('file'), en zegt wat er met de waarde gebeurt:

  set      vaste waarde (true/false, getal)
  mul      vermenigvuldigen (bv. 0.8 = 20 % minder); geldt voor elke plek waar de instelling staat
  atmost   hoogstens deze waarde (verlaagt alleen)
  atleast  minstens deze waarde (verhoogt alleen)

Wat in een bestand niet bestaat, wordt overgeslagen en in het voorbeeld als 'niet gevonden' getoond: de mods en
bestanden verschillen per installatie. De waarden zijn bewuste schattingen (niet door de ontwikkelaar
gedocumenteerd); daarom eerst het voorbeeld, altijd een back-up, en bestanden uit media/ worden een eigen kopie in
mediapc/.
"""
from __future__ import annotations

import re

from plugins import fh6_settings_info as I

OPS = ("set", "mul", "atmost", "atleast")


def R(name, op, value, file=""):
    return {"name": name, "op": op, "value": value, "file": file}


UC = "UserConfigSelections"

PRESETS = [
    {"id": "realistisch", "nl": "Realistisch", "en": "Realistic", "icon": "🌿",
     "about_nl": "Zoals je het met je eigen ogen ziet: geen camera-effecten (korrel, gekleurde randen, lensvervorming, "
                 "druppels op het scherm), een rustigere gloed en zonnestralen, korte motion blur en minder donkere "
                 "hoeken.",
     "about_en": "As your own eyes see it: no camera effects (grain, colour fringes, lens distortion, drops on the "
                 "screen), calmer glow and sun rays, short motion blur and less dark corners.",
     "rules": [R("MotionBlurAmount", "set", 1, UC),
               R("Enabled", "set", False, "FilmGrain"),
               R("ChromaticAberrationEnabled", "set", False), R("LensDistortionEnabled", "set", False),
               R("StreaksEnabled", "set", False),
               R("DisplayWaterOnLens", "set", False),
               R("bloom.bloomScale", "mul", 0.85), R("lightrays.intensity", "mul", 0.85),
               R("vignette.vignettePower", "mul", 1.25)]},
    {"id": "spektakel", "nl": "Spektakel", "en": "Spectacle", "icon": "🎆",
     "about_nl": "Alles groter: meer gloed en zonnestralen, iets meer contrast en kleur, lens flares en lichtstrepen, "
                 "lange motion blur, meer regen en opspattend water, glanzendere natte wegen en meer rook en stof.",
     "about_en": "Everything bigger: more glow and sun rays, a bit more contrast and colour, lens flares and light "
                 "streaks, long motion blur, more rain and spray, glossier wet roads and more smoke and dust.",
     "rules": [R("MotionBlurAmount", "set", 2, UC),
               R("bloom.bloomScale", "mul", 1.3), R("lightrays.intensity", "mul", 1.4),
               R("lightrays.lengthScale", "mul", 1.2), R("contrast.value", "mul", 1.08),
               R("desat.desaturateAmount", "mul", 1.08), R("vignette.vignettePower", "mul", 0.85),
               R("FlaresEnabled", "set", True), R("StreaksEnabled", "set", True),
               R("DisplayWaterOnLens", "set", True), R("DisableWaterOnLensEffects", "set", False),
               R("RainEmissionScale_ExteriorDay", "mul", 1.3), R("RainEmissionScale_ExteriorNight", "mul", 1.3),
               R("WaterSplashEmissionScale_ExteriorDay", "mul", 1.4),
               R("SimpleWetifyPBR_GlossScale", "mul", 1.25),
               R("ParticleRateScale", "mul", 1.25)]},
    {"id": "helder", "nl": "Helder zicht", "en": "Clear view", "icon": "🏁",
     "about_nl": "Voor racen: zo weinig mogelijk dat het zicht stoort. Geen motion blur, korrel, scherptediepte of "
                 "lenseffecten, geen druppels op het scherm of de voorruit, minder regen in de cockpit, minder mist "
                 "en zachtere zonnestralen.",
     "about_en": "For racing: as little as possible in the way of your view. No motion blur, grain, depth of field "
                 "or lens effects, no drops on the screen or windshield, less rain in the cockpit, less fog and "
                 "softer sun rays.",
     "rules": [R("MotionBlurAmount", "set", 0, UC),
               R("Enabled", "set", False, "FilmGrain"), R("Enabled", "set", False, "DepthOfField"),
               R("ChromaticAberrationEnabled", "set", False), R("LensDistortionEnabled", "set", False),
               R("DisplayWaterOnLens", "set", False), R("DisableWaterOnLensEffects", "set", True),
               R("DisableWindshieldRain", "set", True),
               R("RainEmissionScale_InteriorDay", "mul", 0.5), R("RainEmissionScale_InteriorNight", "mul", 0.5),
               R("GlobalFogAlphaScale", "mul", 0.7), R("vignette.vignettePower", "mul", 1.5),
               R("lightrays.intensity", "mul", 0.7)]},
    {"id": "filmisch", "nl": "Filmisch", "en": "Cinematic", "icon": "🎬",
     "about_nl": "Als een film: lichte filmkorrel, scherptediepte, lange motion blur, lichtstrepen en lensvervorming, "
                 "iets meer gloed, iets donkerdere hoeken en een tikje minder kleur.",
     "about_en": "Like a film: light film grain, depth of field, long motion blur, light streaks and lens "
                 "distortion, a bit more glow, slightly darker corners and a touch less colour.",
     "rules": [R("MotionBlurAmount", "set", 2, UC),
               R("Enabled", "set", True, "FilmGrain"), R("Strength", "atleast", 0.12, "FilmGrain"),
               R("Enabled", "set", True, "DepthOfField"),
               R("StreaksEnabled", "set", True), R("LensDistortionEnabled", "set", True),
               R("bloom.bloomScale", "mul", 1.15), R("vignette.vignettePower", "mul", 0.75),
               R("desat.desaturateAmount", "mul", 0.95)]},
    {"id": "lichter", "nl": "Lichter voor de pc", "en": "Lighter on the PC", "icon": "🧊",
     "about_nl": "Verlaagt alleen de zwaarste menu-opties tot hoogstens 'Hoog' en zet ray tracing uit; verhoogt "
                 "nooit iets. Handig als de game hapert of de game-pc vastloopt op maximale instellingen.",
     "about_en": "Only lowers the heaviest menu options to at most 'High' and turns ray tracing off; never raises "
                 "anything. Useful when the game stutters or the game PC locks up on maximum settings.",
     "rules": [R("RTReflectionQuality", "atmost", 0, UC), R("RTGIQuality", "atmost", 0, UC),
               R("VolumetricFogQuality", "atmost", 2, UC), R("SSGIQuality", "atmost", 3, UC),
               R("ShadowQuality", "atmost", 2, UC), R("ReflectionQuality", "atmost", 2, UC),
               R("DeformableSnowQuality", "atmost", 2, UC), R("ParticlesSettings", "atmost", 2, UC),
               R("GeometryQuality", "atmost", 2, UC), R("CarLOD", "atmost", 2, UC)]},
]


def by_id(pid, extra=()):
    for p in list(PRESETS) + list(extra or ()):
        if p["id"] == pid:
            return p
    return None


def check_rules(rules):
    """Controleer een (eigen) preset. Geeft de opgeschoonde lijst terug of gooit ValueError."""
    out = []
    if not isinstance(rules, list) or not rules or len(rules) > 80:
        raise ValueError("een preset heeft 1 tot 80 regels")
    for r in rules:
        if not isinstance(r, dict):
            raise ValueError("ongeldige regel")
        name, op, file = str(r.get("name") or ""), str(r.get("op") or "set"), str(r.get("file") or "")
        if not re.fullmatch(r"[A-Za-z_][\w.]{0,80}", name) or op not in OPS or not re.fullmatch(r"[\w ./-]{0,120}", file):
            raise ValueError(f"ongeldige regel: {name} {op}")
        v = r.get("value")
        if isinstance(v, bool):
            pass
        elif isinstance(v, (int, float)):
            v = float(v) if isinstance(v, float) else int(v)
        elif isinstance(v, str) and re.fullmatch(r"[\w .+-]{1,40}", v):
            pass
        else:
            raise ValueError(f"ongeldige waarde voor {name}")
        if op != "set" and (isinstance(v, bool) or not isinstance(v, (int, float))):
            raise ValueError(f"{op} vraagt een getal ({name})")
        out.append({"name": name, "op": op, "value": v, "file": file})
    return out


# ---------------------------------------------------------------------------------------------------- toepassen
def field_name(field):
    """Naam waaronder een regel een veld vindt (menu-opties: hun id, de rest zoals setting_name)."""
    p = field["path"]
    if len(p) >= 2 and p[-2] == "selections" and p[-1].startswith("option[") and field["attr"] == "value":
        return p[-1][len("option["):-1]
    return I.setting_name(field)


def _decimals(s):
    s = s.strip()
    return len(s.split(".")[1]) if "." in s and "e" not in s.lower() else 0


def fmt_number(x, like):
    """Getal in dezelfde stijl als de oude waarde (geheel blijft geheel, decimalen minstens zoals het origineel)."""
    if re.fullmatch(r"[+-]?\d+", like.strip()):
        return str(int(round(x)))
    d = max(_decimals(like), 2)
    s = f"{x:.{d}f}"
    if "." in s and _decimals(like) < d:  # overbodige nullen weg, maar niet onder het aantal van het origineel
        keep = max(_decimals(like), 1)
        head, tail = s.split(".")
        tail = tail.rstrip("0")
        s = f"{head}.{tail.ljust(keep, '0')}"
    return s


def new_value(field, rule, info=None):
    """Nieuwe waarde (tekst) voor dit veld volgens de regel, of None als er niets verandert / het niet past."""
    old, kind, op, v = field["value"], field["kind"], rule["op"], rule["value"]
    if kind == "bool":
        if op != "set":
            return None
        want = v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "aan", "on", "yes")
        new = "true" if want else "false"
        new = new.capitalize() if old.strip()[:1].isupper() else new
        return None if new.lower() == old.strip().lower() else new
    if kind not in ("int", "float"):
        if op == "set" and not isinstance(v, (int, float, bool)) and str(v) != old:
            return str(v)
        return None
    try:
        cur = float(old)
    except ValueError:
        return None
    if isinstance(v, bool):
        val = 1.0 if v else 0.0
    else:
        try:
            val = float(v)
        except (TypeError, ValueError):
            return None
    if op == "set":
        x = val
    elif op == "mul":
        x = cur * val
    elif op == "atmost":
        x = min(cur, val)
    else:
        x = max(cur, val)
    info = info or {}
    lo, hi = info.get("min"), info.get("max")
    if op == "mul":  # niet buiten het bekende bereik schuiven (tenzij de oude waarde er al buiten lag)
        if hi is not None and x > hi >= cur:
            x = hi
        if lo is not None and x < lo <= cur:
            x = lo
    new = fmt_number(x, old)
    try:
        if float(new) == cur:
            return None
    except ValueError:
        return None
    return new


def file_matches(rule, rel):
    f = rule.get("file") or ""
    return not f or f.lower() in rel.lower()


def apply_rules(rules, rel, fields, describe=None):
    """Regels op de velden van één bestand. -> (edits {key: nieuw}, rows [..], hits {regelindex: aantal})."""
    describe = describe or (lambda f: I.describe(rel, f))
    edits, rows, hits = {}, [], {}
    names = {}
    for f in fields:
        names.setdefault(field_name(f).lower(), []).append(f)
    for i, r in enumerate(rules):
        if not file_matches(r, rel):
            continue
        for f in names.get(r["name"].lower(), []):
            if f["key"] in edits:
                continue
            info = describe(f)
            hits[i] = hits.get(i, 0) + 1
            nv = new_value(f, r, info)
            if nv is None:
                continue
            edits[f["key"]] = nv
            rows.append({"key": f["key"], "rule": i, "name": r["name"], "attr": f["attr"],
                         "path": " › ".join(f["path"]), "old": f["value"], "new": nv,
                         "nl": info.get("nl") or r["name"], "en": info.get("en") or r["name"]})
    return edits, rows, hits
