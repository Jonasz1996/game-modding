"""Automatische audiomod: van autocode tot klaargezette build + proefrun, zonder iets in de game te schrijven.

Stappen (achtergrondtaak, voortgang via /api/autoaudio/jobs/{id}):
  1. auto     — autogegevens uit de game-index; de lokale AI (optioneel) maakt er de echte auto/motor en
                zoekopdrachten van (bv. TOY_SupraRZHE_98 -> "Toyota Supra MK4 RZ 2JZ-GTE"). Zonder AI: regels.
  2. zoeken   — YouTube; video's van 1-15 min; AI (optioneel) beoordeelt de titels (stock/getuned/onboard/muziek),
                anders trefwoordregels. Max. 3 video's verder.
  3. ophalen  — downloaden + opnamescore (bestaande RPM-analyse) per video.
  4. knippen  — beste Idle/Acc/Dec over alle video's; Acc/Dec alleen als genoeg cycli bruikbaar zijn (anders het
                volgende alternatief), extra Acc/Dec-stukken als bronmateriaal, idle via 'beste loop'.
  5. basis    — niet-versleutelde mediapc-bank van de auto als referentie (Exh), Eng/Int uit de game (XML).
  6. bouwen   — 'Bouw naar eigen kopie' (Exh+Eng+Int, Stock/Street/Sport), zelfde endpoint als de UI.
  7. controle — buildlog: bruikbare granules; proefrun van de installatie (dry_run, schrijft niets).
  8. uitleg   — korte NL/EN-samenvatting (AI of sjabloon).
Opties (zoals vanavond met de hand bij de Supra en de Porsche):
  - cold_start  — extra zoekopdracht "<auto> cold start"; het hoge koude stationair wordt de idle (AI kiest het beste
                  stuk als die bereikbaar is, anders regels). Hoog koud stationair krijgt COLD_IDLE_RPM, zodat de game
                  het op de oorspronkelijke toonhoogte afspeelt.
  - idle_gain   — idle-versterking (standaard x4 = +6 dB t.o.v. x2).
  - dec_boost   — Dec (gas los) +6 dB; spectacle — plofjes/crackles bij gas los op de uitlaat (standaard aan bij
                  een wens als "rauw"/"spektakel"); AI kiest dan het Dec-stuk met het meeste karakter.
  - ai_clean    — bestaande AI-bewerking van ModLab (/api/ai/audio/clean: stemmen en ruis eruit via de AI-worker)
                  op alle knipsels vóór het bouwen; niet bereikbaar -> zonder bewerking verder.
  - high_fill   — haalt het hoogste Acc-stuk het hoge toerengebied niet, dan zoekt ModLab "<auto> dyno pull" en
                  "<auto> autobahn" en voegt lange trekken (hoge versnelling, trage toerentalstijging) toe als extra
                  Acc-stukken: dichtere, schonere granules tot aan de begrenzer (les van de Mustang GT '24).
  - from_build  — "Herbouwen met huidige versie": geen nieuwe zoekopdracht; de ruwe opnames die bij een bewaarde
                  build horen gaan opnieuw door de pijplijn van nu (knippen, cold start, dec, plofjes, AI-bewerking,
                  hoog bereik aanvullen). Maakt een nieuwe build en installeert niets.
Installeren doet de gebruiker zelf in FH6 Audio → Installeren (met back-up, game dicht).
"""
from __future__ import annotations

import asyncio
import json
import re
import threading
import time
import uuid

from fastapi import HTTPException, Request

ID = "fh6_autoaudio"
NAME = "Automatische audiomod"
OPS = []

MAX_VIDEOS = 3
AI_BUSY_WAIT = 90        # s wachten als de GPU van de AI-box bezet is (model van een andere dienst), eerste keer
AI_BUSY_WAIT_AGAIN = 15  # daarna per AI-stap
MIN_DUR, MAX_DUR = 60, 15 * 60      # langer: de opnamescore heeft dan te veel RAM nodig (CT 130 heeft 4 GB)
MIN_USABLE = 8          # minimaal aantal bruikbare cycli voor een Acc/Dec-stuk
MAX_EXTRA = 3
LEVELS = ["Stock", "Street", "Sport"]
COLD_MIN_DUR = 8        # cold start-video's zijn vaak kort
COLD_HIGH = 1100        # idle boven dit toerental = hoog koud stationair
COLD_IDLE_RPM = 850     # ... dat als stationair van ~850 rpm wordt ingesteld (oorspronkelijke toonhoogte in de game)
DEC_BOOST_DB = 6.0
HIGH_GAP = 400          # een aanvulstuk eindigt minstens zoveel rpm hoger dan het hoogste Acc-stuk
HIGH_MIN_SPAN = 2000    # ... en is een lange trek (rpm-bereik)
HIGH_MAX = 2            # maximaal zoveel aanvulstukken
IDLE_GAIN = 4.0
SPECTACLE_WORDS = ("rauw", "raw", "spektakel", "spectacle", "knetter", "plof", "pops", "crackle", "luid", "loud",
                   "agressief", "aggressive")
STEPS = ["auto", "zoeken", "ophalen", "knippen", "basis", "bouwen", "controle", "uitleg"]
STEP_EN = {"auto": "car", "zoeken": "search", "ophalen": "fetch + score", "knippen": "cut", "basis": "base bank",
           "bouwen": "build", "controle": "check", "uitleg": "summary"}
GOOD_WORDS = ("stock", "acceleration", "exhaust", "sound", "onboard", "pov", "cold start", "revving", "rev",
              "launch", "drive", "autobahn", "idle", "start up", "startup", "review", "test")
BAD_WORDS = ("straight pipe", "straightpipe", "decat", "tuned", "stage 2", "stage 3", "1000hp", "1000 hp", "hp ",
             "big turbo", "single turbo", "swap", "compilation", "top 10", "vs ", " vs", "music", "song",
             "remix", "asmr", "forza", "gran turismo", "assetto", "game", "gta", "rc ", "toy ", "lego", "crash",
             "drift", "drag race", "dyno", "anti lag", "antilag", "flames", "backfire compilation", "stroker", "itb",
             "turbo kit", "built engine", "race car", "racecar", "time attack")
AFTERMARKET = ("taitec", "akrapovic", "armytrix", "fi exhaust", "capristo", "milltek", "remus", "tomei", "hks",
               "apexi", "fujitsubo", "invidia", "borla", "magnaflow", "cat-back", "catback", "cat back", "muffler delete",
               "downpipe", "resonator delete", "valvetronic", "ipe ", "innotech", "eisenmann", "supersprint")
WISH_EN = {"origineel": "stock", "standaard": "stock", "rauw": "raw", "luid": "loud", "stil": "quiet",
           "knetters": "pops crackles", "ploffen": "pops", "uitlaat": "exhaust", "stationair": "idle"}
MAKE_ALIAS = {"honda": ["acura"], "acura": ["honda"], "nissan": ["datsun", "infiniti"], "datsun": ["nissan"],
              "mazda": ["eunos"], "toyota": ["lexus"], "volkswagen": ["vw"], "mercedes": ["amg", "benz"],
              "chevrolet": ["chevy"]}
PREF_CHANNELS = ("autotopnl", "automann-tv", "speedhaus", "supercar fails", "car sound", "carsound")
CYL_RE = re.compile(r"_(?:[A-Z]*?)(I|V|F|W|H|R)(\d{1,2})(?=[A-Z_])")


def cyl_from(*names):
    for n in names:
        m = CYL_RE.search("_" + str(n or "") + "_")
        if m:
            c = int(m.group(2))
            if 1 <= c <= 16:
                return c
    return None


def car_name(code, makes):
    parts = str(code).split("_")
    make = makes.get(parts[0].upper(), parts[0])
    model = " ".join(re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Za-z])(?=\d{3,})", " ", p) for p in parts[1:-1] or parts[1:])
    year = parts[-1] if len(parts) > 2 and re.fullmatch(r"\d{2}", parts[-1]) else ""
    yr = ("20" if year and int(year) < 50 else "19") + year if year else ""
    return make, " ".join(x for x in (make, model, yr) if x)


def wish_en(wish):
    """Nederlandse wensen naar zoekwoorden ('origineel' -> 'stock'); onbekende woorden vallen weg."""
    out = []
    for w in re.findall(r"[a-zà-ÿ]+", (wish or "").lower()):
        if w in WISH_EN and WISH_EN[w] not in out:
            out.append(WISH_EN[w])
    return " ".join(out)


# Hoofdletterwoorden die YouTube-titels wel gebruiken; andere (RZHE, SRZ, ...) zijn meestal interne trim-/chassiscodes.
KEEP_CAPS = {"GT", "GTR", "GTS", "GTI", "GTO", "GTV", "RS", "RSR", "SS", "SL", "SLS", "SLR", "AMG", "NSX", "STI", "WRX",
             "SRT", "SVR", "SVJ", "TT", "TTS", "TTRS", "GTA", "LP", "SV", "CSL", "CS", "MX", "RX", "RZ", "XJ", "XK",
             "DB", "SF", "SLC", "GLE", "SUV", "TRD", "NISMO", "JCW", "TYPE", "ST", "POV", "LFA", "GTE", "JDM", "AWD", "RWD", "RS3", "RS4", "RS6", "Z", "M"}
WISH_STOP = {"met", "de", "het", "een", "en", "van", "voor", "zonder", "graag", "geluid", "motor", "auto", "versie",
             "of", "die", "dat", "is", "als", "wil", "ik", "niet", "geen", "op", "in", "the", "with", "and", "sound",
             "engine", "car", "please", "a", "an", "of", "for", "no"}


MAKE_CAPS = {"BMW", "MINI", "AMC", "KTM", "RUF", "TVR", "GMC", "VW", "DS", "MG", "BAC", "AC", "SSC", "HSV", "FPV",
             "JDM", "VUHL", "MCLAREN", "RAM", "GMA", "ATS", "RJ"}


def simplify_name(name, keep=()):
    """'Toyota Supra RZHE 1998' -> 'Toyota Supra 1998': trimcodes van de game (alleen hoofdletters, geen cijfers,
    niet in KEEP_CAPS) eruit, want YouTube-titels gebruiken ze niet. Het eerste woord (merk) blijft altijd."""
    keep = {k.upper() for k in keep}
    ws = name.split()
    words = ws[:1] + [w for w in ws[1:] if not (re.fullmatch(r"[A-Z]{3,6}", w) and w not in KEEP_CAPS
                                                  and w not in MAKE_CAPS and w not in keep)]
    return " ".join(words) or name


def wish_terms(wish):
    """Namen/codes uit een vrije wens ('Supra MK4 (A80) met 2JZ-GTE' -> ['Supra', 'MK4', 'A80', '2JZ-GTE']):
    woorden met een hoofdletter of cijfer, zonder Nederlandse vulwoorden. Gewone Nederlandse woorden gaan via wish_en."""
    out = []
    for w in re.findall(r"[A-Za-z0-9][A-Za-z0-9-]*", wish or ""):
        if w.lower() in WISH_STOP or w.lower() in WISH_EN or len(w) < 2:
            continue
        if (re.search(r"\d", w) or w[0].isupper()) and w not in out:
            out.append(w)
    return out[:6]


def rule_queries(make, name, wish=""):
    base = re.sub(r"\b(19|20)\d\d\b", "", simplify_name(name)).strip()
    year = (re.search(r"\b(19|20)\d\d\b", name) or [""])[0]
    w = wish_en(wish)
    q = [f"{base} {year} stock exhaust sound acceleration".replace("  ", " "),
         f"{base} cold start revving", f"{base} onboard POV"]
    if w and w != "stock":
        q.insert(1, f"{base} {w} exhaust"[:100])
    ids = [t for t in wish_terms(wish) if t.lower() not in base.lower()]
    if ids:  # de wens noemt generatie/motor: die zoekopdracht eerst
        q.insert(0, f"{make} {' '.join(t for t in wish_terms(wish) if t.lower() not in make.lower())} exhaust sound"[:100])
    return q[:4] if ids else q[:3]


def fallback_queries(make, name, model=""):
    """Als niets bruikbaars gevonden is: steeds eenvoudiger zoeken."""
    base = re.sub(r"\b(19|20)\d\d\b", "", simplify_name(name)).strip()
    year = (re.search(r"\b(19|20)\d\d\b", name) or [""])[0]
    words = base.split()
    out = []
    if model and model.lower() != name.lower():
        out.append(f"{model} exhaust sound")
    out += [f"{base} {year} exhaust sound".replace("  ", " "), f"{base} sound"]
    if len(words) > 2:
        out.append(f"{' '.join(words[:2])} {year} sound".replace("  ", " "))
    return list(dict.fromkeys(q.strip() for q in out))


class NoVideos(HTTPException):
    """404 met een Engelse tekst erbij (detail_en), zodat de UI beide talen kan tonen."""

    def __init__(self, nl, en):
        super().__init__(404, nl)
        self.detail_en = en


def no_videos_error(why):
    """Webcheck 3: zeg welke zoektermen geprobeerd zijn en waarom de resultaten afgekeurd werden."""
    qs = " | ".join(f"'{q}'" for q in why["queries"]) or "-"
    nl = [f"{why['hits']} resultaten"]
    en = [f"{why['hits']} results"]
    if why["short"]:
        nl.append(f"{why['short']} korter dan {MIN_DUR // 60} min")
        en.append(f"{why['short']} shorter than {MIN_DUR // 60} min")
    if why["long"]:
        nl.append(f"{why['long']} langer dan {MAX_DUR // 60} min")
        en.append(f"{why['long']} longer than {MAX_DUR // 60} min")
    if why["failed"]:
        nl.append(f"{len(why['failed'])} zoekopdracht(en) mislukt ({'; '.join(why['failed'])[:200]})")
        en.append(f"{len(why['failed'])} search(es) failed ({'; '.join(why['failed'])[:200]})")
    return NoVideos(
        f"geen bruikbare video's gevonden. Gezocht op {qs} (ook eenvoudiger zoektermen): " + ", ".join(nl)
        + f". Alleen video's van {MIN_DUR // 60}-{MAX_DUR // 60} min tellen mee. Geef bij 'wens' de gangbare naam "
        "(bv. 'Supra MK4 A80 2JZ-GTE').",
        f"no usable videos found. Searched for {qs} (simpler search terms too): " + ", ".join(en)
        + f". Only videos of {MIN_DUR // 60}-{MAX_DUR // 60} min count. Give the common name as 'wish' "
        "(e.g. 'Supra MK4 A80 2JZ-GTE').")


def title_score(r, make_words, wish="", year=None):
    """Trefwoordregels voor een zoekresultaat (0..10). Hoger = beter bruikbaar als motoropname van een stockauto."""
    t = f" {(r.get('title') or '').lower()} "
    ch = (r.get("channel") or "").lower()
    s = 5.0
    if make_words and not any(w in t for w in make_words):
        s -= 4
    s += 0.6 * sum(w in t for w in GOOD_WORDS)
    s -= 2.0 * sum(w in t for w in BAD_WORDS)
    s -= 2.5 * sum(w in t for w in AFTERMARKET)          # aftermarket-uitlaat = niet origineel
    if year:
        ys = [int(y) for y in re.findall(r"\b((?:19|20)\d\d)\b", t)]
        if ys:
            s += 1.0 if any(abs(y - year) <= 3 for y in ys) else (-3.0 if all(abs(y - year) > 6 for y in ys) else 0)
        if year < 2010 and re.search(r"\b(new|nieuwe?|20(1[5-9]|2\d)|hybrid)\b", t):
            s -= 2.0                 # nieuwe generatie van een oude naam (bv. NSX 2016 i.p.v. 1992)
    if re.search(r"\b\d{3,4}\s?(hp|ps|pk|bhp)\b", t) and "stock" not in t:
        s -= 2.5                     # "1239HP" = zwaar getuned
    if any(c in ch for c in PREF_CHANNELS):
        s += 1.5
    d = r.get("dur") or 0
    if d and (d < MIN_DUR or d > MAX_DUR):
        s -= 10
    w = wish_en(wish)
    if w and any(x in t for x in w.split()):
        s += 0.5
    ids = [x.lower() for x in wish_terms(wish)]
    if ids:  # generatie/motor uit de wens in de titel (MK4, A80, 2JZ)
        s += min(2.0, 1.0 * sum(x in t for x in ids))
    return max(0.0, min(10.0, s))


def pick_segments(scores, cyl):
    """Uit de opnamescores per rol de kandidaten (beste eerst) over alle opnames heen.
    scores: [{"path", "res"}]. Geeft {role: [ {path, start, end, rpm_start, rpm_end, score, usable}... ]}."""
    out = {"Acc": [], "Dec": [], "Idle": []}
    for sc in scores:
        roles = (sc.get("res") or {}).get("roles") or {}
        w = 0.5 + float(sc.get("total") if sc.get("total") is not None else 10) / 20   # titeloordeel weegt mee
        for role in ("Acc", "Dec", "Idle"):
            r = roles.get(role)
            if not r:
                continue
            for k, cand in enumerate([r] + list(r.get("alts") or [])):
                if cand.get("start") is None or cand.get("end") is None:
                    continue
                out[role].append({"path": sc["path"], "start": float(cand["start"]), "end": float(cand["end"]),
                                  "rpm_start": cand.get("rpm_start"), "rpm_end": cand.get("rpm_end"),
                                  "rpm": cand.get("rpm"), "score": w * float(cand.get("score") or 0),
                                  "usable": (cand.get("usable") or {}).get("n"), "alt": k, "title": sc.get("title"),
                                  "talk": cand.get("talk"), "spread": cand.get("spread"), "cold": bool(sc.get("cold"))})
        low = roles.get("AccLow")
        if low and low.get("start") is not None:
            out.setdefault("AccLow", []).append({"path": sc["path"], "start": float(low["start"]),
                                                 "end": float(low["end"]), "score": w * float(low.get("score") or 0),
                                                 "rpm_start": low.get("rpm_start"), "rpm_end": low.get("rpm_end")})
    for role in out:
        out[role].sort(key=lambda c: -c["score"])
    return out


def high_fill_pick(cands, top, n=HIGH_MAX):
    """Aanvulstukken voor het hoge toerengebied: lange trekken (>= HIGH_MIN_SPAN rpm) die minstens HIGH_GAP rpm
    hoger eindigen dan het hoogste Acc-stuk tot nu toe, met genoeg bruikbare cycli. Hoogste eerst."""
    ok = [c for c in cands if c.get("rpm_start") and c.get("rpm_end") and (c.get("usable") or 0) >= MIN_USABLE
          and c["rpm_end"] >= top + HIGH_GAP and c["rpm_end"] - c["rpm_start"] >= HIGH_MIN_SPAN]
    out = []
    for c in sorted(ok, key=lambda c: (-round(c["rpm_end"], -2), -(c.get("usable") or 0))):
        if not any(overlaps(c, o) for o in out):
            out.append(c)
        if len(out) >= n:
            break
    return out


def overlaps(a, b):
    return a["path"] == b["path"] and a["start"] < b["end"] and b["start"] < a["end"]


def parse_build_log(log):
    """'[Exh Acc] 94/273 granules bruikbaar, bereik 1717-6167 rpm' -> {"Exh Acc": {...}} + afwijkende loops."""
    out = {}
    for m in re.finditer(r"\[(\w+) (Acc|Dec)\] (\d+)/(\d+) granules bruikbaar, bereik (\d+)-(\d+) rpm", log or ""):
        out[f"{m.group(1)} {m.group(2)}"] = {"n": int(m.group(3)), "of": int(m.group(4)),
                                             "lo": int(m.group(5)), "hi": int(m.group(6))}
    odd = re.findall(r"\[(\w+)\] ! (\d+) loop\(s\) nog afwijkend", log or "")
    return {"granules": out, "odd": {p: int(n) for p, n in odd}}


def wants_spectacle(wish):
    w = (wish or "").lower()
    return any(x in w for x in SPECTACLE_WORDS)


def is_cold_title(t):
    t = (t or "").lower()
    return any(x in t for x in ("cold start", "cold-start", "coldstart", "koude start", "kaltstart", "start up", "startup"))


def rule_pick_idle(cands):
    """Cold start eerst als die bruikbaar is (score >= 30, weinig praten), anders het beste gewone stationair."""
    for c in cands:
        if c.get("cold") and (c.get("score") or 0) >= 30 and (c.get("talk") or 0) < 0.6:
            return c, "cold start (regels)"
    normal = [c for c in cands if not c.get("cold")]
    if normal:
        return normal[0], "beste stationair (regels)"
    return (cands[0], "enige kandidaat") if cands else (None, "")


def ai_pick(ask, kind, car, cands):
    """AI kiest uit kandidaten met meetwaarden. kind 'idle': koud stationair met karakter, weinig praten;
    kind 'dec': gas los met het meeste karakter (plofjes, crackles) maar genoeg bruikbare cycli."""
    goal = ("the best IDLE loop; prefer a cold start (high, rough cold idle with character), little talking (talk "
            "near 0), steady rpm (spread small)" if kind == "idle" else
            "the best DECELERATION (lift-off) piece: most character (overrun pops and crackles), wide rpm range "
            "and enough usable cycles")
    sys_ = ("You choose one recording segment for a car engine sound mod. Answer ONLY with JSON: {\"index\": number "
            "from the list, \"why\": one short sentence}. Goal: " + goal + ".")
    lst = [{"index": i, **{k: c.get(k) for k in ("title", "score", "rpm", "rpm_start", "rpm_end", "usable", "talk",
                                                  "spread", "cold") if c.get(k) is not None}} for i, c in enumerate(cands)]
    j = llm_json(ask, sys_, json.dumps({"car": car, "candidates": lst}, ensure_ascii=False)[:6000])
    i = int((j or {}).get("index"))
    if not 0 <= i < len(cands):
        raise ValueError("index buiten de lijst")
    return i, str(j.get("why") or "")[:160]


def llm_json(ask, system, user):
    from plugins.ai_core import extract_json
    return extract_json(ask(system, user))


def ai_car(ask, info, wish):
    sys_ = ("You identify real cars behind Forza Horizon 6 car codes for finding engine sound recordings. "
            "Answer ONLY with JSON: {\"model\": real make + model + generation/trim, \"engine\": engine code and "
            "type (e.g. '2JZ-GTE inline-6 twin-turbo'), \"cylinders\": number, \"aspiration\": one of "
            "na/turbo/biturbo/supercharged/electric, \"queries\": [3 YouTube search strings for a STOCK car: make, "
            "model, engine, and words like exhaust, acceleration, onboard, cold start], \"avoid\": [words that mark "
            "tuned or wrong videos]}. The bank names and burble/backfire presets hint at layout and origin; "
            "a bank name like I6TC = inline-6 turbo, V8NM = V8 naturally aspirated, RST = recorded sound. "
            "name_from_code often contains an internal game trim/chassis code (e.g. RZHE, SRZ) that YouTube titles "
            "never use: leave such codes OUT of the queries and use the name people search for, with generation and "
            "engine (e.g. TOY_SupraRZHE_98 -> 'Toyota Supra MK4 A80 2JZ-GTE'). Keep each query short (3-7 words). "
            "If a wish is given, it names the wanted version: follow it.")
    user = json.dumps({"code": info["code"], "name_from_code": info["name"], "year": info.get("year"),
                       "banks": info.get("banks"), "props": info.get("props"), "wish": wish}, ensure_ascii=False)
    j = llm_json(ask, sys_, user)
    if not isinstance(j, dict):
        raise ValueError("geen JSON-object")
    return j


def ai_rank(ask, model, results, wish):
    sys_ = ("You judge YouTube videos as source material for a STOCK engine sound mod of the given car. Answer ONLY "
            "with JSON: {\"ranked\": [{\"id\": video id, \"score\": 0-10, \"why\": short}]}. High: the right car, "
            "stock or near-stock exhaust, clear engine sound, acceleration/onboard/revving/cold start, little talking "
            "or music. Low: other car, heavily tuned (big hp numbers, straight pipe, swaps), games, compilations, "
            "music.")
    lst = [{"id": r["id"], "title": r.get("title"), "channel": r.get("channel"), "minutes": round((r.get("dur") or 0) / 60, 1)}
           for r in results[:15]]
    j = llm_json(ask, sys_, json.dumps({"car": model, "wish": wish, "videos": lst}, ensure_ascii=False))
    out = {}
    for x in (j or {}).get("ranked") or []:
        if isinstance(x, dict) and x.get("id"):
            try:
                out[str(x["id"])] = (max(0.0, min(10.0, float(x.get("score")))), str(x.get("why") or "")[:160])
            except (TypeError, ValueError):
                pass
    return out


def ai_summary(ask, facts):
    sys_ = ("Write a short summary of an automatically built engine sound mod for the user. Answer ONLY with JSON: "
            "{\"nl\": 2-4 Dutch sentences, \"en\": the same in English}. Mention the recording used, what is good and "
            "the weak point (rpm range or loops corrected), and that installing is one click in FH6 Audio → Install. "
            "Use ONLY the facts given: no horsepower, exhaust brands, history, sound character or numbers that are "
            "not in the facts. When unsure, leave it out.")
    raw = json.dumps(facts, ensure_ascii=False)
    j = llm_json(ask, sys_, raw[:6000])
    if not isinstance(j, dict) or not j.get("nl"):
        raise ValueError("geen samenvatting")
    out = {"nl": str(j["nl"])[:900], "en": str(j.get("en") or "")[:900]}
    bad = invented_numbers(out["nl"] + " " + out["en"], raw)
    if bad:
        raise ValueError("samenvatting noemde getallen die niet in de gegevens staan (" + ", ".join(bad[:3]) + ")")
    return out


def invented_numbers(text, facts_raw):
    """Getallen (2+ cijfers) in de AI-tekst die nergens in de gegevens staan = verzonnen."""
    known = set(re.findall(r"\d+", facts_raw))
    for f in re.findall(r"\d+(?:\.\d+)?", facts_raw):  # ook afgeronde waarden (12.4 -> 12)
        try:
            known.add(str(round(float(f))))
        except ValueError:
            pass
    return [n for n in dict.fromkeys(re.findall(r"\d{2,}", text.replace(".", "").replace(",", ""))) if n not in known]


def template_summary(f):
    g = f.get("granules") or {}
    acc, dec = g.get("Exh Acc"), g.get("Exh Dec")
    nl = (f"Gebouwd voor {f['car']} uit '{f['acc_title']}'. "
          + (f"Acc: {acc['n']}/{acc['of']} granules bruikbaar ({acc['lo']}-{acc['hi']} rpm). " if acc else "")
          + (f"Dec: {dec['n']}/{dec['of']} ({dec['lo']}-{dec['hi']} rpm). " if dec else "")
          + (f"Hoog bereik aangevuld met {len(hf['added'])} lange trek(ken) (eerst tot {hf['top_before']} rpm). "
             if (hf := f.get("high_fill") or {}).get("added") else "")
          + "Installeren: FH6 Audio → Installeren (met back-up, game dicht).")
    en = (f"Built for {f['car']} from '{f['acc_title']}'. "
          + (f"Acc: {acc['n']}/{acc['of']} granules usable ({acc['lo']}-{acc['hi']} rpm). " if acc else "")
          + (f"Dec: {dec['n']}/{dec['of']} ({dec['lo']}-{dec['hi']} rpm). " if dec else "")
          + (f"High range filled with {len(hf['added'])} long pull(s) (was up to {hf['top_before']} rpm). "
             if hf.get("added") else "")
          + "Install: FH6 Audio → Install (with backup, game closed).")
    return {"nl": nl, "en": en}


class Stop(Exception):
    pass


def register(app, C):
    root = C.DATA / "autoaudio"
    root.mkdir(parents=True, exist_ok=True)
    jobs = {}
    lock = threading.Lock()
    state = {"loop": None}

    def fn(path, method="POST"):
        for r in app.routes:
            if getattr(r, "path", None) == path and method in getattr(r, "methods", ()):
                return r.endpoint
        raise HTTPException(503, f"{path} niet beschikbaar")

    def run_async(coro):
        loop = state["loop"]
        if loop is None or loop.is_closed() or not loop.is_running():
            return asyncio.run(coro)
        return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=900)

    def save(j):
        (root / f"{j['id']}.json").write_text(json.dumps(j, indent=1, ensure_ascii=False))

    def load_job(jid):
        if jid in jobs:
            return jobs[jid]
        if not re.fullmatch(r"[0-9a-f]{12}", jid or ""):
            raise HTTPException(400, "ongeldig id")
        f = root / f"{jid}.json"
        if not f.is_file():
            raise HTTPException(404, "taak niet gevonden")
        return json.loads(f.read_text())

    def ask_fn():
        hook = getattr(C, "ai", None)
        a = getattr(hook, "ask", None) if hook else None
        if not a:
            return None
        import inspect
        try:
            has_wait = "wait_s" in inspect.signature(a).parameters
        except (TypeError, ValueError):
            has_wait = False

        def call(s, u, wait_s=None):
            if has_wait:
                return a("audio", s, u, wait_s=AI_BUSY_WAIT if wait_s is None else wait_s)
            return a("audio", s, u)
        return call

    def run(j):
        def step(name, msg_nl, msg_en=None, done=False):
            if j.get("cancel"):
                raise Stop()
            j["step"] = name
            j["log"].append({"t": time.time(), "step": name, "nl": msg_nl, "en": msg_en or msg_nl})
            if done:
                j["done_steps"].append(name)
            save(j)

        def try_ai(what, f, *a):
            if not j["use_ai"]:
                return None
            ask0 = ask_fn()
            if not ask0:
                return None
            # eerste keer bezet: tot AI_BUSY_WAIT s wachten; daarna kort, zodat de taak niet minutenlang blijft hangen
            wait = AI_BUSY_WAIT_AGAIN if j.get("ai_busy") else AI_BUSY_WAIT

            def ask(s, u):
                return ask0(s, u, wait_s=wait)
            try:
                r = f(ask, *a)
                j["ai_used"].append(what)
                return r
            except Exception as e:
                d = str(getattr(e, "detail", None) or str(e))
                if d.startswith("AI bezet"):
                    b = j.setdefault("ai_busy", {"steps": [], "reason": ""})
                    b["steps"].append(what)
                    b["reason"] = d[:200]
                    step(j["step"], f"AI ({what}) was bezet, regels gebruikt: {d[:160]}",
                         f"AI ({what}) was busy, rules used: {d[:160]}")
                    return None
                step(j["step"], f"AI ({what}) niet gebruikt: {d[:160]}; regels gebruikt",
                     f"AI ({what}) not used: {d[:160]}; rules used")
                return None

        def clean_files(files):
            """Bestaande AI-bewerking (stemmen/ruis eruit) op alle knipsels; mislukt -> originele knipsels."""
            paths = sorted(set(files.values()))
            step("knippen", f"AI-bewerking: {len(paths)} knipsels (stemmen en ruis eruit)",
                 f"AI cleaning: {len(paths)} cuts (voices and noise removed)")
            try:
                d = fn("/api/ai/audio/clean")({"paths": paths, "wait": True})
                mp = d.get("map") if d.get("done") else None
                if not mp:
                    if not d.get("ok") or not (d.get("job") or {}).get("id"):
                        raise HTTPException(503, d.get("msg_nl") or "AI niet bereikbaar")
                    qid, t0 = d["job"]["id"], time.time()
                    getq = fn("/api/ai/queue/{jid}", "GET")
                    while True:
                        if j.get("cancel"):
                            raise Stop()
                        q = getq(qid)
                        if q.get("status") == "done":
                            mp = (q.get("result") or {}).get("map")
                            break
                        if q.get("status") in ("failed", "cancelled", "interrupted"):
                            raise HTTPException(500, str(q.get("error") or q.get("status")))
                        if time.time() - t0 > 900:
                            raise HTTPException(504, "AI-bewerking duurt langer dan 15 min")
                        time.sleep(3)
                if not mp:
                    raise HTTPException(500, "AI-bewerking gaf geen resultaat")
            except HTTPException as e:
                step("knippen", f"AI-bewerking niet gebruikt: {str(e.detail)[:160]}; originele knipsels",
                     f"AI cleaning not used: {str(e.detail)[:160]}; original cuts")
                return files
            j["ai_used"].append("opschonen")
            j["cleaned"] = {"voice": d.get("voice"), "denoise": d.get("denoise"), "files": len(paths)}
            return {k: mp.get(v, v) for k, v in files.items()}

        try:
            from plugins.fh6_cars import MAKES
            code = j["code"]
            # 1. auto -------------------------------------------------------
            step("auto", f"auto {code} opzoeken", f"looking up car {code}")
            car = fn("/api/cars/{code}", "GET")(code)
            make, name = car_name(code, MAKES)
            ym = re.search(r"\b((?:19|20)\d\d)\b", name)
            year = int(ym.group(1)) if ym else None
            banks = {k: car.get(k) for k in car if re.fullmatch(r"(Engine|Exhaust|Intake)_(Stock|Street|Sport|Race)", k)}
            cyl = cyl_from(*banks.values()) or car.get("cyl")
            info = {"code": code, "name": name, "banks": banks, "props": car.get("props")}
            aic = try_ai("auto", ai_car, info, j["wish"]) or {}
            model = str(aic.get("model") or name)[:80]
            mw = [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9-]+", make)] or [make.lower()]
            mw += [a for w in list(mw) for a in MAKE_ALIAS.get(w, [])]
            queries = [simplify_name(q.strip(), mw) for q in (aic.get("queries") or [])
                       if isinstance(q, str) and any(w in q.lower() for w in mw)][:3]
            if queries and wish_terms(j["wish"]):  # wens telt ook mee als de AI zoekopdrachten gaf
                rq = rule_queries(make, name, j["wish"])[0]
                if rq.lower() not in (q.lower() for q in queries):
                    queries = [rq] + queries[:3]
            if not queries:
                queries = rule_queries(make, name, j["wish"])
            try:
                ai_cyl = int(aic.get("cylinders") or 0)
            except (TypeError, ValueError):
                ai_cyl = 0
            if not cyl and 1 <= ai_cyl <= 16:
                cyl = ai_cyl
            cyl = cyl or 8
            j["car"] = {"code": code, "name": name, "model": model, "engine": str(aic.get("engine") or "")[:80],
                        "cyl": cyl, "banks": banks, "queries": queries}
            sname = model if aic.get("model") else simplify_name(name)   # zoeknaam zonder trimcode (RZHE e.d.)
            engine_type = "diesel" if str(car.get("fuel") or "").upper().startswith("D") else "petrol"
            step("auto", f"{model} · {cyl} cilinders · zoekt: " + " | ".join(queries),
                 f"{model} · {cyl} cylinders · searching: " + " | ".join(queries), done=True)

            yt = fn("/api/youtube/search", "GET")
            fetch, score = fn("/api/youtube/fetch"), fn("/api/recsearch/score")
            if j.get("from_build"):
                # "Herbouwen met huidige versie": de bewaarde ruwe opnames, geen nieuwe zoekopdracht
                scores = []
                for r in j["from_raw"]:
                    if r.get("query") == "cold start" and j["opts"]["cold_start"]:
                        continue   # de cold start wordt hieronder opnieuw gezocht en gekozen
                    step("ophalen", f"bewaarde opname: {(r.get('title') or r.get('label') or '')[:60]}",
                         f"saved recording: {(r.get('title') or r.get('label') or '')[:60]}")
                    try:
                        res = score({"path": r["path"], "cyl": cyl, "engine": engine_type})
                    except HTTPException as e:
                        step("ophalen", f"overgeslagen: {e.detail}", f"skipped: {e.detail}")
                        continue
                    scores.append({"path": r["path"], "res": res, "title": r.get("title") or r.get("label"),
                                   "total": 10, "url": r.get("url"), "channel": r.get("channel")})
                if not scores:
                    raise HTTPException(422, f"build {j['from_build']}: geen bruikbare bewaarde opnames")
                j["videos"] = [{"title": s_["title"], "channel": s_["channel"]} for s_ in scores]
                j["scores"] = [{"title": s_["title"], "url": s_["url"], "summary": s_["res"].get("summary")}
                               for s_ in scores]
                step("zoeken", f"geen zoekopdracht: {len(scores)} bewaarde opname(s) van build {j['from_build']}",
                     f"no search: {len(scores)} saved recording(s) of build {j['from_build']}", done=True)
                step("ophalen", f"{len(scores)} opname(s) gescoord", f"{len(scores)} recording(s) scored", done=True)
            else:
                # 2. zoeken -----------------------------------------------------
                seen, results, tried = set(), [], set()
                why = {"hits": 0, "short": 0, "long": 0, "failed": [], "queries": []}   # webcheck 3: afkeurredenen

                def search(qs):
                    for q in qs:
                        if q.lower() in tried:
                            continue
                        tried.add(q.lower())
                        why["queries"].append(q)
                        try:
                            res = yt(q=q, n=10).get("results") or []
                        except HTTPException as e:
                            why["failed"].append(f"{q}: {e.detail}")
                            step("zoeken", f"zoeken '{q}' mislukt: {e.detail}", f"search '{q}' failed: {e.detail}")
                            continue
                        for r in res:
                            if r["id"] in seen:
                                continue
                            seen.add(r["id"])
                            why["hits"] += 1
                            if r.get("dur") and r["dur"] < MIN_DUR:
                                why["short"] += 1
                            elif r.get("dur") and r["dur"] > MAX_DUR:
                                why["long"] += 1
                            else:
                                results.append(r)

                search(queries)
                if not any(title_score(r, mw, j["wish"], year) >= 3 for r in results):
                    fb = fallback_queries(make, name, model)
                    step("zoeken", "niets bruikbaars gevonden, eenvoudiger zoeken: " + " | ".join(fb),
                         "nothing usable found, simpler search: " + " | ".join(fb))
                    search(fb)
                    j["car"]["queries"] = queries + [q for q in fb if q.lower() in tried]
                if not results:
                    raise no_videos_error(why)
                for r in results:
                    r["rule"] = title_score(r, mw, j["wish"], year)
                results.sort(key=lambda r: -r["rule"])
                ranked = try_ai("titels", ai_rank, model, results[:15], j["wish"]) or {}
                for r in results:
                    a = ranked.get(r["id"])
                    r["ai"], r["why"] = (a if a else (None, ""))
                    r["total"] = r["rule"] if r["ai"] is None else 0.4 * r["rule"] + 0.6 * r["ai"]
                results.sort(key=lambda r: -r["total"])
                pick = [r for r in results if r["total"] >= 3][:j["max_videos"]] or results[:1]
                j["videos"] = [{k: r.get(k) for k in ("id", "title", "channel", "dur", "rule", "ai", "why", "total")}
                               for r in results[:10]]
                step("zoeken", f"{len(results)} video's, gekozen: " + " | ".join((r.get('title') or '')[:50] for r in pick),
                     f"{len(results)} videos, picked: " + " | ".join((r.get('title') or '')[:50] for r in pick), done=True)


                # 3. ophalen + score -------------------------------------------
                scores = []
                for r in pick:
                    step("ophalen", f"downloaden: {(r.get('title') or '')[:60]}", f"downloading: {(r.get('title') or '')[:60]}")
                    try:
                        got = fetch({"id": r["id"]})
                        res = score({"path": got["path"], "cyl": cyl, "engine": engine_type})
                    except HTTPException as e:
                        step("ophalen", f"overgeslagen: {e.detail}", f"skipped: {e.detail}")
                        continue
                    scores.append({"path": got["path"], "res": res, "title": got.get("title") or r.get("title"), "total": r["total"],
                                   "url": got.get("url"), "channel": got.get("channel")})
                    step("ophalen", f"score {res.get('summary')}", f"score {res.get('summary')}")
                if not scores:
                    raise HTTPException(502, "geen enkele video kon worden opgehaald en gescoord")
                j["scores"] = [{"title": s["title"], "url": s["url"], "summary": s["res"].get("summary")} for s in scores]
                step("ophalen", f"{len(scores)} opname(s) gescoord", f"{len(scores)} recording(s) scored", done=True)

            # 4. knippen ----------------------------------------------------
            region = fn("/api/audio/analyze-region")
            cands = pick_segments(scores, cyl)

            def analyse(c):
                a = region({"path": c["path"], "start": c["start"], "end": c["end"], "cyl": cyl, "engine": engine_type})
                return {**c, "rpm_start": a["rpm_start"], "rpm_end": a["rpm_end"], "guide": a.get("guide"),
                        "usable": (a.get("usable") or {}).get("n") or 0, "usable_info": a.get("usable")}

            chosen = {}
            for role in ("Acc", "Dec"):
                main, extras = None, []
                for c in cands[role]:
                    try:
                        a = analyse(c)
                    except HTTPException:
                        continue
                    if main is None:
                        if a["usable"] >= MIN_USABLE and a["rpm_start"] and a["rpm_end"]:
                            main = a
                    elif len(extras) < MAX_EXTRA and a["usable"] >= 4 and not overlaps(a, main) \
                            and not any(overlaps(a, e) for e in extras):
                        extras.append(a)
                    if main and len(extras) >= MAX_EXTRA:
                        break
                if not main:
                    raise HTTPException(422, f"geen bruikbaar {role}-stuk gevonden (minder dan {MIN_USABLE} bruikbare cycli)")
                if role == "Acc":
                    for c in cands.get("AccLow") or []:
                        if not overlaps(c, main) and not any(overlaps(c, e) for e in extras):
                            try:
                                a = analyse(c)
                            except HTTPException:
                                continue
                            if a["usable"] >= 4:
                                extras.insert(0, a)
                            break
                chosen[role] = {"main": main, "extra": extras[:MAX_EXTRA]}   # rustige optrekker (AccLow) eerst
            if j["opts"]["high_fill"]:
                acc_all = [chosen["Acc"]["main"]] + chosen["Acc"]["extra"]
                top = max(float(c["rpm_end"] or 0) for c in acc_all)
                hi_cands = []
                for hq in (f"{sname} dyno pull", f"{sname} autobahn"):
                    try:
                        res = [r for r in (yt(q=hq, n=8).get("results") or [])
                               if not r.get("dur") or MIN_DUR <= r["dur"] <= MAX_DUR]
                    except HTTPException as e:
                        step("knippen", f"hoog bereik zoeken mislukt: {e.detail}", f"high range search failed: {e.detail}")
                        continue
                    for r in res:
                        r["rule"] = title_score(r, mw, j["wish"], year)
                    known = {s_["path"] for s_ in scores}
                    for r in [r for r in sorted(res, key=lambda r: -r["rule"]) if r["rule"] >= 3][:2]:
                        try:
                            got = fetch({"id": r["id"]})
                            if got["path"] in known:
                                continue
                            sc_ = score({"path": got["path"], "cyl": cyl, "engine": engine_type})
                        except HTTPException:
                            continue
                        known.add(got["path"])
                        for c in pick_segments([{"path": got["path"], "res": sc_, "title": got.get("title") or r.get("title"),
                                                 "total": r["rule"]}], cyl)["Acc"][:3]:
                            try:
                                hi_cands.append({**analyse(c), "url": got.get("url"), "channel": got.get("channel")})
                            except HTTPException:
                                continue
                    if high_fill_pick(hi_cands, top):
                        break
                fill = high_fill_pick(hi_cands, top)
                chosen["Acc"]["extra"] += fill
                j["high_fill"] = {"top_before": round(top), "added": [
                    {"title": c.get("title"), "rpm": [round(c["rpm_start"]), round(c["rpm_end"])], "usable": c["usable"],
                     "url": c.get("url")} for c in fill]}
                for c in fill:
                    if c.get("url"):
                        j.setdefault("fill_raw", []).append({"path": c["path"], "title": c.get("title"), "url": c.get("url"),
                                                            "channel": c.get("channel")})
                step("knippen", (f"hoog bereik: Acc tot {round(top)} rpm, aangevuld met {len(fill)} lange trek(ken) tot "
                                 f"{max([round(c['rpm_end']) for c in fill] or [round(top)])} rpm") if fill
                     else f"hoog bereik: Acc tot {round(top)} rpm, geen betere lange trek gevonden",
                     (f"high range: Acc up to {round(top)} rpm, filled with {len(fill)} long pull(s) up to "
                      f"{max([round(c['rpm_end']) for c in fill] or [round(top)])} rpm") if fill
                     else f"high range: Acc up to {round(top)} rpm, no better long pull found")
            if j["opts"]["spectacle"] and len(chosen["Dec"]["extra"]) >= 1:
                pool = [chosen["Dec"]["main"]] + [e for e in chosen["Dec"]["extra"] if (e.get("usable") or 0) >= MIN_USABLE]
                pk = try_ai("gas los", ai_pick, "dec", model, pool) if len(pool) > 1 else None
                if pk and pk[0]:
                    new_main = pool[pk[0]]
                    chosen["Dec"]["extra"] = [chosen["Dec"]["main"]] + [e for e in chosen["Dec"]["extra"] if e is not new_main]
                    chosen["Dec"]["main"] = new_main
                if pk:
                    j["choices"]["Dec"] = pk[1]

            # cold start: aparte zoekopdracht, het hoge koude stationair als idle
            idle_cands = list(cands["Idle"][:4])
            if j["opts"]["cold_start"]:
                cold = []
                cq = f"{sname} cold start"
                try:
                    res = [r for r in (yt(q=cq, n=10).get("results") or []) if is_cold_title(r.get("title"))
                           and (not r.get("dur") or COLD_MIN_DUR <= r["dur"] <= MAX_DUR)]
                except HTTPException as e:
                    res = []
                    step("knippen", f"cold start zoeken mislukt: {e.detail}", f"cold start search failed: {e.detail}")
                for r in res:
                    r["rule"] = title_score({**r, "dur": None}, mw, j["wish"], year)
                res = [r for r in sorted(res, key=lambda r: -r["rule"]) if r["rule"] >= 4]
                for r in res[:2]:
                    try:
                        got = fetch({"id": r["id"]})
                        sc_ = score({"path": got["path"], "cyl": cyl, "engine": engine_type})
                    except HTTPException:
                        continue
                    cold += pick_segments([{"path": got["path"], "res": sc_, "title": got.get("title") or r.get("title"),
                                            "total": r["rule"], "cold": True}], cyl)["Idle"][:3]
                    j["cold_videos"].append({"title": got.get("title") or r.get("title"), "channel": got.get("channel"),
                                             "url": got.get("url")})
                    if cold:
                        break
                step("knippen", f"cold start: {len(cold)} stuk(ken) uit '{cq}'", f"cold start: {len(cold)} piece(s) from '{cq}'")
                idle_cands = cold + idle_cands
            idle = None
            best_loop = fn("/api/audio/best-idle-loop")
            pk = try_ai("idle", ai_pick, "idle", model, idle_cands[:6]) if len(idle_cands) > 1 else None
            first, why = (idle_cands[pk[0]], "AI: " + pk[1]) if pk else rule_pick_idle(idle_cands)
            order = ([first] if first else []) + [c for c in idle_cands if c is not first]
            for c in order[:4]:
                try:
                    b = best_loop({"path": c["path"], "start": c["start"], "end": c["end"], "cyl": cyl, "engine": engine_type})
                    rpm = int(b.get("rpm_median") or c.get("rpm") or 850)
                    idle = {"path": c["path"], "start": b["start"], "end": b["end"], "measured_rpm": rpm,
                            "rpm": COLD_IDLE_RPM if rpm > COLD_HIGH else rpm, "title": c.get("title"),
                            "cold": bool(c.get("cold"))}
                    j["choices"]["Idle"] = why if c is first else "volgende kandidaat (beste loop mislukte)"
                    break
                except HTTPException:
                    continue
            split = fn("/api/audio/split")
            by_src = {}
            for role in ("Acc", "Dec"):
                for k, c in enumerate([chosen[role]["main"]] + chosen[role]["extra"]):
                    by_src.setdefault(c["path"], []).append((role, k, c))
            if idle:
                by_src.setdefault(idle["path"], []).append(("Idle", 0, idle))
            files = {}
            for src, segs in by_src.items():
                body = {"source": src, "segments": [{"name": f"{r}{'X' + str(k) if k else ''}", "start": c["start"],
                                                     "end": c["end"]} for r, k, c in segs]}
                res = split(body)
                for r, k, c in segs:
                    files[(r, k)] = res[f"{r}{'X' + str(k) if k else ''}"]["path"]

            if j["opts"]["ai_clean"] and j["use_ai"]:
                files = clean_files(files)

            def src(role):
                m = chosen[role]["main"]
                return {"path": files[(role, 0)], "rpm_start": round(m["rpm_start"]), "rpm_end": round(m["rpm_end"]),
                        "num_loops": 16, "guide": m.get("guide"),
                        "extra": [{"path": files[(role, k + 1)], "rpm_start": round(e["rpm_start"]),
                                   "rpm_end": round(e["rpm_end"]), "guide": e.get("guide")}
                                  for k, e in enumerate(chosen[role]["extra"])]}
            sources = {"Acc": src("Acc"), "Dec": src("Dec")}
            if idle:
                sources["Idle"] = {"path": files[("Idle", 0)], "rpm": idle["rpm"], "cycles": 32,
                                   "gain": j["opts"]["idle_gain"]}
            j["cuts"] = {r: {"title": chosen[r]["main"].get("title"), "start": chosen[r]["main"]["start"],
                             "end": chosen[r]["main"]["end"], "rpm": [round(chosen[r]["main"]["rpm_start"]),
                                                                       round(chosen[r]["main"]["rpm_end"])],
                             "usable": chosen[r]["main"]["usable"], "extra": len(chosen[r]["extra"])}
                         for r in ("Acc", "Dec")}
            if idle:
                j["cuts"]["Idle"] = {"title": idle["title"], "start": idle["start"], "end": idle["end"], "rpm": idle["rpm"],
                                     "measured_rpm": idle["measured_rpm"], "cold": idle["cold"], "gain": j["opts"]["idle_gain"]}
            step("knippen", "Acc {a[rpm][0]}→{a[rpm][1]} rpm ({a[usable]} cycli) · Dec {d[rpm][0]}→{d[rpm][1]} ({d[usable]})"
                 .format(a=j["cuts"]["Acc"], d=j["cuts"]["Dec"]) + (f" · Idle {idle['rpm']} rpm" if idle else " · geen idle"),
                 "Acc {a[rpm][0]}→{a[rpm][1]} rpm ({a[usable]} cycles) · Dec {d[rpm][0]}→{d[rpm][1]} ({d[usable]})"
                 .format(a=j["cuts"]["Acc"], d=j["cuts"]["Dec"]) + (f" · Idle {idle['rpm']} rpm" if idle else " · no idle"),
                 done=True)

            # 5. basis ------------------------------------------------------
            imp = fn("/api/workbench/import-car")
            parts = car.get("parts") or []
            exh = [p for p in parts if "Exhaust" in (p.get("channels") or [])]
            pref = sorted(exh, key=lambda p: (0 if "mediapc" in (p.get("zip") or {}) else 1,
                                              0 if "Stock" in (p.get("levels") or []) else 1))
            ref_name = pref[0]["name"] if pref else banks.get("Exhaust_Stock")
            ref_tree = "mediapc" if pref and "mediapc" in (pref[0].get("zip") or {}) else None
            got = run_async(imp({"code": code, "engine": ref_name, "tree": ref_tree}))
            ref_id = got["bank"]["id"]
            j["base"] = {"Exh": ref_name, "xml_only": got.get("xml_only"), "note": got.get("note")}
            for ch, part in (("Engine", "Eng"), ("Intake", "Int")):
                bn = banks.get(f"{ch}_Stock")
                if bn:
                    try:
                        g2 = run_async(imp({"code": code, "engine": bn}))
                        j["base"][part] = bn + (" (alleen XML)" if g2.get("xml_only") else "")
                    except HTTPException as e:
                        j["base"][part] = f"{bn}: {e.detail}"
            # import-car overschrijft de auto-assets met de laatst geïmporteerde: Exh-basis opnieuw als laatste
            got = run_async(imp({"code": code, "engine": ref_name, "tree": ref_tree}))
            ref_id = got["bank"]["id"]
            step("basis", f"referentie {ref_name}" + (" (met samples)" if not got.get("xml_only") else " (alleen XML)"),
                 f"reference {ref_name}" + (" (with samples)" if not got.get("xml_only") else " (XML only)"), done=True)

            # 6. bouwen -----------------------------------------------------
            raw = [{"path": s["path"], "label": (s["title"] or "")[:60], "kind": "youtube", "url": s["url"],
                    "title": s["title"], "channel": s["channel"], "query": queries[0]} for s in scores]
            for f_ in j.get("fill_raw") or []:
                raw.append({"path": f_["path"], "label": (f_["title"] or "")[:60], "kind": "youtube", "url": f_["url"],
                            "title": f_["title"], "channel": f_.get("channel"), "query": "hoog bereik"})
            if idle and idle.get("cold"):
                raw.append({"path": idle["path"], "label": (idle["title"] or "")[:60], "kind": "youtube",
                            "title": idle["title"], "query": "cold start"})
            body = {"name": code, "part": "Exh", "vehicle": code, "cyl": cyl, "peak_db": -3, "ingame": True,
                    "reference_id": ref_id, "levels": LEVELS, "sources": sources, "own_copy": True,
                    "parts": [{"part": "Eng", "sources": json.loads(json.dumps(sources))},
                              {"part": "Int", "sources": json.loads(json.dumps(sources))}],
                    "raw": raw}
            if j["opts"]["dec_boost"]:   # bestaand 'Dec luider' per bron (zoals stap 04), op alle onderdelen
                for s_ in [body["sources"]] + [p_["sources"] for p_ in body["parts"]]:
                    s_["Dec"]["gain_db"] = DEC_BOOST_DB
            if j["opts"]["spectacle"]:
                body["spectacle"] = "dec"
            if j.get("cleaned"):
                body["ai_clean"] = j["cleaned"]
            b = run_async(fn("/api/workbench/build")(body))
            bid = b.get("id") or b.get("job_id")
            j["build_job"] = bid
            step("bouwen", f"build {bid} gestart", f"build {bid} started")
            getjob = fn("/api/jobs/{jid}", "GET")
            t0 = time.time()
            while True:
                if j.get("cancel"):
                    raise Stop()
                row = getjob(bid)
                if row.get("status") not in ("running", "queued", "pending"):
                    break
                if time.time() - t0 > 1800:
                    raise HTTPException(504, "build duurt langer dan 30 min")
                time.sleep(5)
            if row.get("status") != "done":
                raise HTTPException(500, f"build {bid} eindigde met status {row.get('status')}")
            step("bouwen", f"build {bid} klaar", f"build {bid} done", done=True)

            # 7. controle ---------------------------------------------------
            pl = parse_build_log(row.get("log") or "")
            j["quality"] = pl
            dry = fn("/api/game/install")({"job_id": bid, "dry_run": True})
            j["install_plan"] = {k: dry.get(k) for k in ("files", "effect", "manifest_note", "source")
                                 if k in dry} or {"raw": str(dry)[:1500]}
            acc = pl["granules"].get("Exh Acc")
            step("controle", ("proefrun ok, niets geschreven" + (f" · Acc {acc['n']}/{acc['of']} granules" if acc else "")),
                 ("dry run ok, nothing written" + (f" · Acc {acc['n']}/{acc['of']} granules" if acc else "")), done=True)

            # 8. uitleg -----------------------------------------------------
            facts = {"car": model, "acc_title": j["cuts"]["Acc"]["title"], "dec_title": j["cuts"]["Dec"]["title"],
                     "idle_title": (j["cuts"].get("Idle") or {}).get("title"), "cuts": j["cuts"],
                     "granules": pl["granules"], "loops_corrected": pl["odd"], "base": j["base"],
                     "choices": j["choices"], "options": j["opts"], "ai_clean": j.get("cleaned"),
                     "high_fill": j.get("high_fill"), "from_build": j.get("from_build")}
            j["summary"] = try_ai("uitleg", ai_summary, facts) or template_summary(facts)
            step("uitleg", "klaar: installeren kan in FH6 Audio → Installeren", "done: install in FH6 Audio → Install",
                 done=True)
            j["state"] = "done"
        except Stop:
            j["state"] = "cancelled"
        except HTTPException as e:
            j["state"], j["error"] = "error", str(e.detail)
            if getattr(e, "detail_en", None):
                j["error_en"] = e.detail_en
        except Exception as e:
            j["state"], j["error"] = "error", f"{type(e).__name__}: {str(e)[:300]}"
        j["finished"] = time.time()
        save(j)

    @app.post("/api/autoaudio/start")
    async def start(body: dict, request: Request):
        state["loop"] = asyncio.get_running_loop()
        code = str(body.get("code") or "").strip()
        fb, from_raw = str(body.get("from_build") or "").strip(), None
        if fb:
            if not re.fullmatch(r"[0-9a-f]{12}", fb):
                raise HTTPException(400, "ongeldige build-id")
            d = C.JOBS / fb
            try:
                cfgj = json.loads((d / "cfg" / "config.json").read_text())
                idx = json.loads((d / "raw" / "index.json").read_text())
            except (OSError, ValueError):
                raise HTTPException(404, f"build {fb}: geen bewaarde ruwe opnames (alleen builds met ruwe opnames)")
            from_raw = [{**{k: e.get(k) for k in ("label", "title", "url", "channel", "query", "kind")},
                         "path": str(d / "raw" / e["file"])} for e in idx if (d / "raw" / str(e.get("file"))).is_file()]
            if not from_raw:
                raise HTTPException(404, f"build {fb}: geen bewaarde ruwe opnames")
            car_xml = (cfgj.get("car") or {}).get("engine_xml") or ""
            code = code or str(cfgj.get("vehicle") or re.sub(r"-Engine\.xml$", "", car_xml, flags=re.I) or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9]+_[A-Za-z0-9_]+", code):
            raise HTTPException(400, "kies een auto (autocode)")
        await asyncio.to_thread(fn("/api/cars/{code}", "GET"), code)   # 404 als de auto niet bestaat
        wish = str(body.get("wish") or "")
        try:
            ig = float(body.get("idle_gain") or IDLE_GAIN)
        except (TypeError, ValueError):
            raise HTTPException(400, "ongeldige idle-versterking")
        if not 0.25 <= ig <= 8:
            raise HTTPException(400, "idle-versterking moet tussen 0,25 en 8 liggen")
        opts = {"cold_start": bool(body.get("cold_start", True)), "idle_gain": ig,
                "dec_boost": bool(body.get("dec_boost", True)),
                "spectacle": bool(body["spectacle"]) if body.get("spectacle") is not None else wants_spectacle(wish),
                "ai_clean": bool(body.get("ai_clean", True)), "high_fill": bool(body.get("high_fill", True))}
        with lock:
            if any(x.get("state") == "running" for x in jobs.values()):
                raise HTTPException(409, "er loopt al een automatische audiomod")
            jid = uuid.uuid4().hex[:12]
            j = {"id": jid, "code": code, "wish": str(body.get("wish") or "")[:200], "state": "running",
                 "use_ai": bool(body.get("use_ai", True)),
                 "max_videos": max(1, min(int(body.get("max_videos") or MAX_VIDEOS), 5)),
                 "opts": opts, "choices": {}, "cold_videos": [], "from_build": fb or None, "from_raw": from_raw,
                 "created": time.time(), "step": None, "done_steps": [], "log": [], "ai_used": [], "steps": STEPS}
            jobs[jid] = j
        save(j)
        threading.Thread(target=run, args=(j,), daemon=True).start()
        return {"id": jid}

    @app.get("/api/autoaudio/jobs")
    def listing():
        out = []
        for f in sorted(root.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:20]:
            try:
                d = json.loads(f.read_text())
            except (OSError, ValueError):
                continue
            d = jobs.get(d["id"], d)
            out.append({k: d.get(k) for k in ("id", "code", "state", "step", "created", "finished", "build_job", "error",
                                              "error_en", "from_build")})
        return out

    @app.get("/api/autoaudio/jobs/{jid}")
    def get(jid: str):
        return {**load_job(jid), "step_en": STEP_EN}

    @app.post("/api/autoaudio/jobs/{jid}/cancel")
    def cancel(jid: str):
        j = load_job(jid)
        if j.get("state") != "running":
            raise HTTPException(400, "taak loopt niet")
        j["cancel"] = True
        return {"ok": True}
