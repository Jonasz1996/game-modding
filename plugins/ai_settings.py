"""AI-hulp voor FH6 Game-instellingen: probleem in gewone taal -> welke instelling van X naar Y, met uitleg.

Werkwijze (het model schrijft nooit zelf in een bestand):
  1. select(): kies uit de index van alle leesbare instellingsbestanden de instellingen die bij de beschrijving
     passen (woorden NL/EN + synoniemen, uitleg uit fh6_settings_info). Zo krijgt het model een korte lijst
     'kandidaten' met een ref (S1, S2, ...), de huidige waarde(n), het bereik en de uitleg.
  2. build_prompt()/advise(): het model kiest uit die lijst en geeft per wijziging een nieuwe waarde of een factor,
     met uitleg in het Nederlands en het Engels.
  3. normalize(): alleen bestaande refs, juiste soort waarde (aan/uit, geheel getal, getal), binnen het bereik,
     hoogstens MAX_CHANGES. Wat niet klopt, valt weg met een waarschuwing.
Daarna toont fh6_settings het voorbeeld (diff); pas na bevestiging wordt het toegepast, met back-up.
"""
from __future__ import annotations

import json
import re

MAX_CANDIDATES = 28
MAX_FILES = 6
MAX_CHANGES = 6

# Nederlandse (en Engelse) woorden -> Engelse zoekwoorden zoals ze in de instellingsnamen en uitleg staan
SYN = {
    "regen": ["rain", "wet", "drop"], "regent": ["rain", "wet", "drop"], "regenen": ["rain"],
    "nat": ["wet", "rain", "water"], "natte": ["wet", "rain", "water"], "druppels": ["drop", "rain", "lens"],
    "druppel": ["drop", "rain", "lens"], "ruit": ["windshield", "windscreen", "interior", "cockpit"],
    "ruiten": ["windshield", "windscreen", "interior", "cockpit"], "voorruit": ["windshield", "windscreen"],
    "glas": ["windshield", "windscreen", "glass"], "cockpit": ["interior", "cockpit", "driver", "windshield"],
    "binnen": ["interior", "cockpit"], "buiten": ["exterior"], "lens": ["lens", "drop"], "scherm": ["lens", "screen"],
    "mist": ["fog"], "nevel": ["fog"], "wazig": ["blur", "sharp", "depth", "fog"], "onscherp": ["sharp", "blur"],
    "scherp": ["sharp"], "scherper": ["sharp"], "korrel": ["grain"], "korrelig": ["grain", "noise"],
    "ruis": ["grain", "noise"], "donker": ["dark", "exposure", "brightness", "vignette"],
    "donkere": ["dark", "exposure", "vignette"], "licht": ["light", "bright", "exposure"],
    "lichter": ["bright", "exposure"], "fel": ["bloom", "bright", "glow", "exposure"],
    "verblind": ["bloom", "exposure", "glow", "flare"], "gloed": ["bloom", "glow"], "zon": ["sun", "lightrays", "flare"],
    "zonnestralen": ["lightrays"], "stralen": ["lightrays"], "flare": ["flare"], "flares": ["flare"],
    "kleur": ["colour", "color", "saturation", "desat"], "kleuren": ["colour", "saturation", "desat"],
    "flets": ["desat", "saturation", "contrast"], "grijs": ["desat", "saturation"], "contrast": ["contrast"],
    "schaduw": ["shadow"], "schaduwen": ["shadow"], "spiegel": ["mirror"], "spiegels": ["mirror"],
    "reflectie": ["reflection", "cubemap"], "reflecties": ["reflection", "cubemap"], "glans": ["gloss"],
    "wegen": ["road", "wet", "gloss"], "weg": ["road"], "plassen": ["puddle"], "plas": ["puddle"],
    "sneeuw": ["snow"], "wind": ["wind"], "bomen": ["tree", "wind"], "boom": ["tree"], "gras": ["grass"],
    "nacht": ["night"], "koplamp": ["headlight", "light"], "koplampen": ["headlight", "light"],
    "spatten": ["splash", "spray"], "opspatten": ["splash", "spray"], "rook": ["particle", "smoke"],
    "stof": ["dust", "particle"], "vuil": ["dirt", "clean", "dust"], "schoon": ["clean"],
    "bewegingsonscherpte": ["blur", "motion"], "blur": ["blur", "motion"], "vegen": ["blur", "streak"],
    "zicht": ["fog", "distance", "lod"], "ver": ["distance", "lod"], "afstand": ["distance", "lod"],
    "pop": ["lod", "distance"], "ploppen": ["lod", "distance"], "detail": ["detail", "lod", "quality"],
    "hapert": ["quality", "performance"], "stottert": ["quality", "performance"], "traag": ["quality", "performance"],
    "fps": ["framerate", "quality"], "zwaar": ["quality"], "vastloopt": ["quality"], "warm": ["colour", "temperature"],
    "kijkhoek": ["fov"], "fov": ["fov"], "camera": ["fov", "camera"], "storm": ["storm", "rain", "weather"],
    "weer": ["weather", "preset", "transition"], "onweer": ["storm", "lightning"], "bliksem": ["lightning"],
    "wolken": ["cloud"], "lucht": ["sky", "cloud"], "water": ["water"], "zee": ["water", "ocean"],
    "hoeken": ["vignette"], "randen": ["chromatic", "vignette"], "vervorming": ["distortion"],
    "tunnel": ["exposure", "tonemap"], "wennen": ["tonemap", "exposure"], "pompen": ["exposure", "tonemap"],
    "bestuurder": ["driver"], "publiek": ["crowd"], "auto": ["car"], "autos": ["car"], "lak": ["paint", "gloss"],
    "schade": ["damage"], "remsporen": ["skid"], "sporen": ["skid", "track"],
    "rain": ["rain", "wet"], "wet": ["wet", "rain"], "windshield": ["windshield", "windscreen"],
    "windscreen": ["windshield", "windscreen"], "fog": ["fog"], "glare": ["bloom", "flare", "exposure"],
}
STOP = {"de", "het", "een", "en", "als", "is", "zijn", "mijn", "te", "veel", "te", "van", "in", "op", "bij", "het",
        "dat", "die", "er", "ik", "je", "wil", "niet", "wel", "nog", "maar", "met", "voor", "naar", "ook", "dan",
        "wat", "hoe", "the", "a", "an", "my", "is", "are", "too", "much", "when", "it", "i", "of", "to", "and", "in",
        "on", "with", "very", "way", "zo", "heel", "erg", "beetje", "iets", "minder", "meer", "less", "more"}


def words(text):
    return [w for w in re.findall(r"[a-zà-ÿ0-9]+", (text or "").lower()) if w not in STOP]


def terms(problem):
    """Zoekwoorden (Engelse stammen en de woorden zelf) met gewicht."""
    out = {}
    for w in words(problem):
        if w in SYN:
            for i, t in enumerate(SYN[w]):
                out[t] = max(out.get(t, 0), 3 if i == 0 else 2)
        if len(w) >= 4:
            out[w] = max(out.get(w, 0), 2)
    return out


def camel(name):
    return [w.lower() for w in re.findall(r"[A-Z]+(?=[A-Z][a-z]|\d|\b)|[A-Z]?[a-z]+|[A-Z]+|\d+", name or "") if w]


def score(entry, tw):
    """entry = {name, nl, en, help_nl, help_en, rel, file_nl, file_en}. Hoger = beter passend."""
    name_words = camel(entry["name"].replace(".", " ").replace("_", " "))
    name_text = " ".join(name_words) + " " + entry["name"].lower()
    help_text = " ".join(str(entry.get(k) or "") for k in ("nl", "en", "help_nl", "help_en")).lower()
    file_text = (entry.get("rel", "") + " " + str(entry.get("file_nl") or "") + " " + str(entry.get("file_en") or "")).lower()
    s = 0.0
    for t, w in tw.items():
        if t in name_text:
            s += 3 * w
        elif re.search(r"\b" + re.escape(t), help_text):
            s += 1.5 * w
        elif t in file_text:
            s += 0.5 * w
    if s and entry.get("known"):
        s += 1
    return s


def select(problem, index, describe, file_info, limit=MAX_CANDIDATES, max_files=MAX_FILES):
    """index = [{id, rel, fields: [{name, attr, ...}]}]. Kies (bestand, naam)-groepen met de hoogste score.
    -> [{fid, rel, name, score, info}] (hoogstens max_files bestanden)."""
    tw = terms(problem)
    if not tw:
        return []
    found = []
    for f in index:
        fi = file_info(f["rel"]) if f["id"] != "userconfig" else {"nl": "grafisch menu", "en": "graphics menu"}
        seen = set()
        for x in f["fields"]:
            n = x["name"]
            if n.lower() in seen:
                continue
            seen.add(n.lower())
            info = describe(f, x)
            e = {"name": n, "nl": info.get("nl"), "en": info.get("en"), "help_nl": info.get("help_nl"),
                 "help_en": info.get("help_en"), "known": info.get("known"), "rel": f["rel"],
                 "file_nl": fi.get("nl"), "file_en": fi.get("en")}
            s = score(e, tw)
            if s > 0:
                found.append({"fid": f["id"], "rel": f["rel"], "name": n, "score": s})
    found.sort(key=lambda c: (-c["score"], c["rel"], c["name"]))
    cutoff = found[0]["score"] * 0.25 if found else 0  # losse toevalstreffers (bv. één woord in de uitleg) weglaten
    files, out = [], []
    for c in found:
        if c["score"] < cutoff:
            break
        if c["fid"] not in files:
            if len(files) >= max_files:
                continue
            files.append(c["fid"])
        out.append(c)
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------------------------------------------- prompt
DEFAULT_INSTRUCTION = (
    "You help a player tune the game files of Forza Horizon 6 (PC). You get a problem in plain language "
    "(usually Dutch) and a short list of candidate settings found in the game files, each with a ref, the file, "
    "the current value(s), the allowed range and what it does. Pick the FEW settings that solve the problem. "
    "Change only what the problem is about; keep everything else. Prefer small, safe steps.")

RULES = (
    "Rules: use only refs from the list. For on/off settings give true or false. For numbers stay within min..max "
    "when given. When a setting has several current values (count > 1), prefer \"scale\" (a factor, e.g. 0.5 = half) "
    "so the differences between times of day or weather types stay; otherwise give \"to\". 'Te veel / te nat / te "
    "fel' means LOWER the amount or switch the effect off, never raise it. Explain each change in one short, simple "
    "sentence for a gamer, in Dutch (why_nl) and English (why_en): what you will see differently. At most "
    f"{MAX_CHANGES} changes. If nothing in the list fits, return no changes and say so in note_nl/note_en.")

FORMAT = (
    "Answer ONLY with JSON: {\"summary_nl\": \"1-2 sentences\", \"summary_en\": \"1-2 sentences\", "
    "\"changes\": [{\"ref\": \"S3\", \"to\": value} or {\"ref\": \"S3\", \"scale\": 0.5}, plus \"why_nl\" and "
    "\"why_en\" in each change], \"note_nl\": \"optional\", \"note_en\": \"optional\"}")


def candidate_json(cands):
    out = []
    for c in cands:
        d = {"ref": c["ref"], "file": c["rel"], "setting": c["name"], "what": c.get("en") or c["name"]}
        if c.get("help_en"):
            d["about"] = c["help_en"]
        d["type"] = c["kind"]
        vals = c["values"]
        d["current"] = vals[0] if len(vals) == 1 else vals[:6]
        if c["count"] > 1:
            d["count"] = c["count"]
        if c.get("min") is not None:
            d["min"], d["max"] = c["min"], c["max"]
        if c.get("choices"):
            d["choices"] = c["choices"]
        out.append(d)
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


def build_prompt(problem, cands, instruction=""):
    system = (instruction or DEFAULT_INSTRUCTION) + "\n\n" + RULES + "\n\n" + FORMAT
    user = f"Problem: {problem.strip()}\n\nCandidate settings:\n{candidate_json(cands)}"
    return system, user


# ---------------------------------------------------------------------------------------------------- controle
TRUE = {"true", "1", "aan", "on", "yes", "ja"}
FALSE = {"false", "0", "uit", "off", "no", "nee"}


def _txt(v, n=400):
    return " ".join(str(v or "").split())[:n]


def normalize(raw, cands):
    """Modelantwoord -> {summary_nl, summary_en, note_nl, note_en, changes: [{ref, mode, value, why_nl, why_en}],
    warnings}. Alleen geldige wijzigingen blijven over."""
    by_ref = {c["ref"].lower(): c for c in cands}
    warn, out, used = [], [], set()
    if not isinstance(raw, dict):
        raise ValueError("het model gaf geen geldig antwoord")
    for ch in raw.get("changes") or []:
        if not isinstance(ch, dict):
            continue
        ref = str(ch.get("ref") or "").strip().lower()
        c = by_ref.get(ref)
        if not c:
            warn.append(f"onbekende instelling '{ch.get('ref')}' overgeslagen")
            continue
        if ref in used:
            continue
        kind = c["kind"]
        mode, value = ("scale", ch.get("scale")) if ch.get("scale") is not None and ch.get("to") is None else \
            ("to", ch.get("to"))
        if kind == "bool":
            s = str(value).strip().lower()
            if mode != "to" or s not in TRUE | FALSE:
                warn.append(f"{c['name']}: verwacht aan of uit, kreeg '{value}'")
                continue
            value = s in TRUE
        elif kind in ("int", "float"):
            try:
                value = float(str(value).replace(",", "."))
            except (TypeError, ValueError):
                warn.append(f"{c['name']}: geen getal ('{value}')")
                continue
            if mode == "scale":
                if not 0 <= value <= 10:
                    warn.append(f"{c['name']}: factor {value} buiten 0..10")
                    continue
            else:
                lo, hi = c.get("min"), c.get("max")
                if lo is not None and value < lo:
                    warn.append(f"{c['name']}: {value} onder het minimum {lo}, begrensd")
                    value = lo
                if hi is not None and value > hi:
                    warn.append(f"{c['name']}: {value} boven het maximum {hi}, begrensd")
                    value = hi
                if c.get("choices") and str(int(value)) not in c["choices"]:
                    warn.append(f"{c['name']}: {value} is geen keuze uit het menu")
                    continue
                if kind == "int":
                    value = int(round(value))
        else:
            warn.append(f"{c['name']}: tekstwaarden past de AI niet aan")
            continue
        used.add(ref)
        out.append({"ref": c["ref"], "mode": mode, "value": value, "why_nl": _txt(ch.get("why_nl")),
                    "why_en": _txt(ch.get("why_en"))})
        if len(out) >= MAX_CHANGES:
            break
    return {"summary_nl": _txt(raw.get("summary_nl"), 600), "summary_en": _txt(raw.get("summary_en"), 600),
            "note_nl": _txt(raw.get("note_nl"), 600), "note_en": _txt(raw.get("note_en"), 600),
            "changes": out, "warnings": warn}


def advise(llm, problem, cands, instruction=""):
    """llm(system, user) -> tekst. Geeft het genormaliseerde advies terug."""
    from plugins.ai_core import extract_json
    if not cands:
        return {"summary_nl": "", "summary_en": "", "changes": [], "warnings": [],
                "note_nl": "Geen instellingen gevonden die bij deze beschrijving passen.",
                "note_en": "No settings found that match this description."}
    system, user = build_prompt(problem, cands, instruction)
    return normalize(extract_json(llm(system, user)), cands)
