"""FH6 Opname zoeken (testronde 4, deel 2): sneller een bruikbare ruwe opname voor Acc, Dec en Idle vinden.

1. Aanbevolen voor deze auto: video's die al gebruikt of beoordeeld zijn (startlijst fh6_recsearch_known.json,
   alleen metadata) plus de ruwe opnames van eerdere builds voor dezelfde auto, en voorkeurskanalen per rol
   (instelbaar, bewaard in data/audio-workbench/recsearch.json).
2. Zoektermen per rol met het model van de auto; standaard met 'stock' erachter (knop 'ook aftermarket').
3. Voor-score zonder download op titel, kanaal en duur, met badges (onboard, geen muziek?, veel praten?,
   aftermarket-uitlaat, Doppler bij fly-by's).
4. Score na download per rol (Acc / Dec / Idle, 0-100) uit dezelfde RPM-curve als stap 04 en de audio zelf:
   RPM-schaal zeker, bereik en duur van de sweep, bruikbare cycli (zelfde granule-tabel als de build), stabiel
   stationair (>= 5 s, < 3 % spreiding), clipping, praten / geen motor, helling (dB/oct) t.o.v. RST. Per rol
   ook het beste stuk als regio-voorstel.
5. Rustig optrekken (testronde 5, R5-9): volgas-opnames van turbomotoren zijn vaak pas vanaf ~3700 rpm bruikbaar.
   Een zoekknop voor rustige optrekkers en trekken in een hoge versnelling (voor-score op 'low rpm', 'POV drive',
   'in-gear' ...), en na download de score 'Acc laag': hoeveel van 1000-3500 rpm een stuk met bruikbare cycli dekt.
   Zo'n stuk gaat in de build mee als extra Acc-stuk naast het volgas-stuk (extra_sweeps verlengen het bereik).
6. Testronde 6: modelnaam en fabriekswaarde (pk) per auto (R6-1, bewaard in recsearch.json; standaard uit de
   startlijst, anders afgeleid uit de autocode: de game-database is versleuteld en wordt niet gelezen) en tuning in
   de voor-score (R6-2): stage 1-3, remap, E85, downpipe/decat, merken als Armytrix/Akrapovic/Capristo (ook als
   kanaalnaam) en een vermogen boven de fabriekswaarde kosten punten.
7. R6-3: score na download als achtergrondtaak met voortgang (POST /api/recsearch/score met async, daarna
   GET /api/recsearch/score/status). Bij opnames vanaf 90 s eerst een snelle score op een curve met een kwart van
   de meetpunten en zonder verfijningsronde (~1/5 van de rekentijd), daarna de volledige score."""
from __future__ import annotations

import json
import math
import re
import secrets
import threading
import time
import wave
from contextlib import closing
from pathlib import Path

import numpy as np
from fastapi import HTTPException

ID = "fh6_recsearch"
NAME = "FH6 Opname zoeken"
OPS = []

SR = 48000
ROLES = ("Acc", "Dec", "Idle")
KNOWN_FILE = Path(__file__).resolve().parent / "fh6_recsearch_known.json"

DEFAULT_PREFS = {"channels": {"Acc": ["AutoTopNL", "Automann-TV"], "Idle": ["Automann-TV", "Speedhaus"],
                              "Dec": ["Automann-TV", "Speedhaus"]}}

# R5-9: rustig optrekken. Volgas-opnames van turbomotoren zijn vaak pas vanaf ~3700 rpm bruikbaar (launch, turbo die
# laat vol bijdraait); een rustige optrekker of een trek in een hoge versnelling vult het lage stuk aan.
LOW_BAND = (1000.0, 3500.0)
QUICK_MIN_S = 90.0  # R6-3: opnames vanaf zoveel seconden krijgen eerst een snelle score (kortere: de curve is snel genoeg)

# zoektermen per rol; {model} = merk + model van de auto. 'doppler': fly-by's verschuiven de toonhoogte.
# 'focus': 'low' = rustig optrekken (eigen voor-score), 'also' = extra zoekopdrachten die mee zoeken (resultaten samen),
# 'turbo' = uitgelicht bij turbomotoren.
TERMS = {
    "Acc": [{"q": "{model} acceleration onboard"}, {"q": "{model} 100-200"}, {"q": "{model} 0-300 race start"},
            {"q": "{model} autobahn"},
            {"q": "{model} low rpm acceleration", "also": ["{model} POV drive"], "focus": "low", "turbo": True,
             "label": "rustig optrekken 1000–3500 rpm", "label_en": "gentle pull 1000–3500 rpm",
             "hint": "Volgas-opnames van turbomotoren zijn vaak pas vanaf ~3700 rpm bruikbaar. Een rustige optrekker of "
                     "een trek in een hoge versnelling vult 1000–3500 rpm aan (in de build als extra Acc-stuk). "
                     "Zoekt ook '{model} POV drive'.",
             "hint_en": "Full-throttle recordings of turbo engines are often only usable from ~3700 rpm. A gentle pull or "
                        "a pull in a high gear fills in 1000–3500 rpm (used in the build as an extra Acc piece). "
                        "Also searches '{model} POV drive'."}],
    "Idle": [{"q": "{model} cold start sound"}, {"q": "{model} pure sound idle"}],
    "Dec": [{"q": "{model} revs"}, {"q": "{model} downshift sound"}, {"q": "{model} fly by", "doppler": True}],
}

MAKES = {
    "AUD": "Audi", "BMW": "BMW", "MER": "Mercedes", "POR": "Porsche", "VOL": "Volkswagen", "VW": "Volkswagen",
    "FOR": "Ford", "CHE": "Chevrolet", "CHV": "Chevrolet", "DOD": "Dodge", "LAM": "Lamborghini",
    "FER": "Ferrari", "MCL": "McLaren", "NIS": "Nissan", "TOY": "Toyota", "HON": "Honda", "SUB": "Subaru",
    "MAZ": "Mazda", "MIT": "Mitsubishi", "ACU": "Acura", "LEX": "Lexus", "JAG": "Jaguar", "ALF": "Alfa Romeo",
    "ASM": "Aston Martin", "AST": "Aston Martin", "BEN": "Bentley", "BUG": "Bugatti", "KOE": "Koenigsegg",
    "LOT": "Lotus", "MAS": "Maserati", "PAG": "Pagani", "REN": "Renault", "PEU": "Peugeot", "VAU": "Vauxhall",
    "OPE": "Opel", "HYU": "Hyundai", "KIA": "Kia", "VOLVO": "Volvo", "SAA": "Saab", "ABA": "Abarth",
    "MIN": "Mini", "RAM": "Ram", "JEE": "Jeep", "TES": "Tesla", "CAD": "Cadillac", "BUI": "Buick",
    "PON": "Pontiac", "PLY": "Plymouth", "SHE": "Shelby", "HEN": "Hennessey", "RUF": "RUF", "NOB": "Noble",
}


def _rx(words):
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(words) + r")(?![a-z0-9])", re.I)


ROLE_RX = {
    "Acc": _rx([r"accelerat\w*", r"on-?board", r"pov", r"in-?car", r"0-\d{2,3}", r"\d{2,3}-\d{3}", r"launch",
                r"launch control", r"race start", r"autobahn", r"top ?speed", r"full throttle", r"flat out", r"pulls?"]),
    "Idle": _rx([r"cold ?start", r"start-?up", r"idle", r"idling", r"pure sound", r"sound ?check", r"engine start"]),
    "Dec": _rx([r"revs?", r"revving", r"rev ?limiter", r"downshifts?", r"engine braking", r"decel\w*", r"overrun",
                r"pure sound", r"sound ?check", r"fly-? ?bys?", r"drive-? ?bys?", r"pass-? ?bys?"]),
}
SOUND_RX = _rx([r"sound", r"exhaust", r"engine", r"loud", r"brutal"])
ONBOARD_RX = _rx([r"on-?board", r"pov", r"in-?car", r"cockpit", r"driver'?s view"])
NOMUSIC_RX = _rx([r"pure sound", r"pure engine sound", r"no music", r"sound only", r"raw sound", r"just sound", r"asmr"])
MUSIC_RX = _rx([r"music", r"edit", r"remix", r"phonk", r"song", r"montage", r"cinematic", r"soundtrack", r"lo-?fi"])
TALK_RX = _rx([r"review", r"test ?drive", r"first drive", r"explained", r"interview", r"podcast", r"buying guide",
               r"ownership", r"should you buy", r"worth it", r"problems", r"reliability", r"walk ?around", r"vlog",
               r"reacts?", r"reaction"])
NEG_RX = _rx([r"vs\.?", r"versus", r"compilation", r"top \d+", r"best of", r"crash\w*", r"fails?"])
GAME_RX = _rx([r"forza", r"assetto", r"gran turismo", r"gt7", r"beamng", r"gta", r"need for speed", r"nfs",
               r"simulator", r"sim racing", r"gameplay", r"ps5", r"xbox", r"rc car", r"lego", r"diecast", r"hot wheels"])
DYNO_RX = _rx([r"dyno", r"rollenbank", r"prüfstand"])
DOPPLER_RX = _rx([r"fly-? ?bys?", r"drive-? ?bys?", r"pass-? ?bys?", r"passing"])
# rustig optrekken (R5-9): laag toerental, deellast, rit of trek in een hoge versnelling; HIGH_RX = vooral hoog toerental
LOW_RX = _rx([r"low ?(?:rpm|revs?)", r"lugging", r"gentle\w*", r"light throttle", r"part(?:ial)? throttle", r"half throttle",
              r"cruis\w*", r"city (?:drive|driving)", r"around town", r"in town", r"daily (?:drive|driving|driver)",
              r"normal driving", r"comfort mode", r"pov (?:drive|driving)", r"in-?gear", r"elasticity", r"[4-8]th gear",
              r"stadtfahrt", r"niedrige drehzahl", r"untertourig", r"elastizit[aä]t", r"durchzug", r"rustig\w*",
              r"lage toeren"])
HIGH_RX = _rx([r"launch(?: control)?", r"race start", r"0-[23]\d{2}", r"[12]00-[23]\d{2}", r"top ?speed", r"v-?max",
               r"drag(?: race)?", r"burnouts?", r"rev ?limiter", r"redline", r"flat out"])
# niet-standaard uitlaat (titelwoorden); 'valvetronic' staat er bewust niet in: zo heet ook BMW's eigen klepsturing
AFTERMARKET_WORDS = [r"fi exhaust", r"fi", r"frequency intelligent", r"akrapovi[cč]", r"de-?cat(?:ted)?", r"cat ?delete",
                     r"catless", r"straight ?pipe[sd]?", r"down ?pipes?", r"custom", r"armytrix", r"ipe", r"innotech",
                     r"capristo", r"milltek", r"remus", r"eisenmann", r"novitec", r"tubi", r"supersprint", r"larini",
                     r"k-?line", r"inconel", r"titanium exhaust", r"race exhaust", r"muffler delete", r"resonator delete",
                     r"x-?pipe", r"headers", r"long ?tubes?", r"borla", r"magnaflow", r"flowmaster", r"invidia", r"hks",
                     r"tomei", r"greddy", r"apexi", r"mbrp", r"gintani", r"hamann", r"mansory", r"brabus", r"renntech",
                     r"weistec", r"pops? (?:and|&|n) bangs?", r"burble tune", r"valvetronic designs",
                     r"fabspeed", r"soul performance", r"ryft", r"kreissieg", r"quicksilver", r"meisterschaft"]
AFTERMARKET_RX = _rx(AFTERMARKET_WORDS)
# merken van uitlaat-/tuningbedrijven: ook als kanaalnaam (eigen kanaal van Armytrix, Akrapovic, Capristo ...)
AFTERMARKET_BRANDS = [r"fi ?exhaust", r"frequency intelligent", r"akrapovi[cč]", r"armytrix", r"ipe(?: ?exhaust)?",
                      r"innotech", r"capristo", r"milltek", r"remus", r"eisenmann", r"novitec", r"tubi ?style",
                      r"supersprint", r"larini", r"k-?line", r"borla", r"magnaflow", r"flowmaster", r"invidia", r"hks",
                      r"tomei", r"greddy", r"apexi", r"mbrp", r"gintani", r"hamann", r"mansory", r"brabus", r"renntech",
                      r"weistec", r"fabspeed", r"soul performance", r"ryft", r"kreissieg", r"quicksilver",
                      r"meisterschaft", r"valvetronic designs"]
BRAND_RX = _rx(AFTERMARKET_BRANDS)
# R6-2: tuning van de motor (los van de uitlaat): klinkt anders dan de auto in de game
TUNE_WORDS = [r"stage ?[1-3]\+?", r"stage (?:one|two|three)", r"ecu ?(?:tuned?|tuning|remap|flash(?:ed)?|upgrade)",
              r"remap(?:ped)?", r"chip ?tun(?:ing|ed)", r"tuned", r"tuning", r"e85", r"ethanol", r"flex ?fuel",
              r"(?:hybrid|upgraded|bigger|big|pure) turbos?", r"turbo upgrade", r"jb4", r"bm3", r"bootmod3", r"mhd",
              r"piggyback", r"cobb", r"unitronic", r"eventuri", r"performance software", r"tuning ?box",
              r"leistungssteigerung", r"softwareoptimierung", r"getuned", r"chiptuning"]
TUNE_RX = _rx(TUNE_WORDS)
# vermogen in de titel: 983 HP, 700+ hp, 1.000 PS, 375 kW; whp = aan de wielen (ongeveer 15 % minder dan aan de krukas)
HP_RX = re.compile(r"(?<![\d.,])(\d{1,2}[.,]\d{3}|\d{3,4})\s*\+?\s*(bhp|whp|hp|ps|pk|cv|ch|kw)(?![a-z])", re.I)
HP_UNIT = {"hp": 1.0, "bhp": 1.0, "whp": 1 / 0.85, "ps": 0.98632, "pk": 0.98632, "cv": 0.98632, "ch": 0.98632,
           "kw": 1.34102}
HP_TOL = 1.10  # tot 10 % boven de fabriekswaarde telt nog als standaard (PS/hp, afronding, latere modeljaren)
# R6-4: wat een build per onderdeel en rol kreeg (buildlog van fh6synth/ingame): bruikbare cycli en hun bereik
LOG_USE = re.compile(r"\[(\w+) (Acc|Dec)\] (\d+)/(\d+) granules bruikbaar, bereik (\d+)-(\d+) rpm")
YT_ID = re.compile(r"(?:[?&]v=|youtu\.be/|shorts/|embed/|live/)([\w-]{11})(?![\w-])")


# ---------------------------------------------------------------- helpers (ook voor de tests)
def norm_channel(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def model_from_code(code):
    """Zoeknaam uit een autocode: BMW_M3_21 -> 'BMW M3 2021', FER_458Speciale_14 -> 'Ferrari 458 Speciale 2014'.
    Onbekend merk: de code met spaties. De gebruiker kan het model altijd zelf aanpassen."""
    code = str(code or "").strip()
    if not code:
        return ""
    toks = [t for t in re.split(r"[_\s]+", code) if t]
    make = MAKES.get(toks[0].upper()) if toks else None
    rest = toks[1:] if make else toks
    out = []
    for i, t in enumerate(rest):
        if i == len(rest) - 1 and re.fullmatch(r"\d{2}", t) and len(rest) > 1:
            y = int(t)
            out.append(str(2000 + y if y <= 40 else 1900 + y))
            continue
        # 458Speciale -> 458 Speciale, C63AMGCoupe -> C63 AMG Coupe, GT3RS -> GT3 RS
        out.append(re.sub(r"(?<=\d)(?=[A-Z][a-z])|(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|(?<=\d)(?=[A-Z]{2})", " ", t))
    return " ".join(([make] if make else []) + out).strip()


def load_known():
    try:
        return json.loads(KNOWN_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"cars": [], "videos": []}


def car_match(pattern, code):
    try:
        return bool(pattern) and bool(re.search(pattern, str(code or ""), re.I))
    except re.error:
        return False


def known_for(known, vehicle):
    """(auto-info, video's) uit de startlijst voor deze autocode."""
    car = next((c for c in known.get("cars") or [] if car_match(c.get("match"), vehicle)), None)
    vids = [v for v in known.get("videos") or [] if car_match(v.get("car"), vehicle)]
    return car, vids


def yt_id(url):
    m = YT_ID.search(str(url or ""))
    return m.group(1) if m else None


def _words(s):
    return re.findall(r"[a-z0-9]+", str(s or "").lower())


def model_fraction(title, model):
    """Welk deel van de modelwoorden (zonder jaartal, >= 2 tekens) in de titel staat; None zonder model."""
    toks = [t for t in _words(model) if len(t) >= 2 and not re.fullmatch(r"(19|20)\d{2}", t)]
    if not toks:
        return None
    words = set(_words(title))
    compact = "".join(_words(title))
    hit = sum(1 for t in toks if t in words or (len(t) >= 3 and t in compact))
    return hit / len(toks)


def badge(key, nl, en, kind="info"):
    return {"key": key, "text": nl, "text_en": en, "kind": kind}


def title_hp(title):
    """Hoogste vermogen in de titel, omgerekend naar pk aan de krukas (hp); None als er geen staat."""
    best = None
    for m in HP_RX.finditer(str(title or "")):
        v = float(re.sub(r"[.,]", "", m.group(1))) * HP_UNIT[m.group(2).lower()]
        best = v if best is None else max(best, v)
    return round(best) if best else None


def over_factory(title, factory_hp):
    """R6-2: vermogen in de titel duidelijk boven de fabriekswaarde (> 10 %): getuned. Geeft dat vermogen of None."""
    try:
        f = float(factory_hp or 0)
    except (TypeError, ValueError):
        return None
    v = title_hp(title)
    return v if (f > 0 and v and v > f * HP_TOL) else None


def clean_hp(v):
    """Fabriekswaarde in pk (hp) uit invoer; None als leeg of onzin."""
    if v in (None, ""):
        return None
    try:
        f = float(str(v).replace(",", "."))
    except ValueError:
        raise ValueError("fabriekswaarde moet een getal (pk) zijn")
    if not 30 <= f <= 2500:
        raise ValueError("fabriekswaarde moet tussen 30 en 2500 pk liggen")
    return int(round(f))


def _known_low(entry):
    """Bekend Acc-stuk uit de startlijst dat laag bruikbaar is (telt mee bij 'rustig optrekken'): usable_rpm als dat
    er staat (bv. launch control: stuk begint op 1045 rpm, bruikbaar pas vanaf 3700), anders begin/eind van het stuk."""
    e = entry or {}
    rng = e.get("usable_rpm") or [e.get("rpm_start"), e.get("rpm_end")]
    try:
        return bool(rng[0] and rng[1]) and min(float(rng[0]), float(rng[1])) <= 2.0 * LOW_BAND[0]
    except (TypeError, ValueError, IndexError):
        return False


def prescore(item, role="", model="", prefs=None, known_ids=None, aftermarket_ok=False, focus="", factory_hp=None):
    """Voor-score (0-100) van een zoekresultaat zonder te downloaden, per rol, op titel, kanaal en duur.
    item = {id, title, channel, dur}. role = rol van de zoekterm ('' = beste rol). known_ids = {video-id: entry}
    uit de startlijst. focus 'low' = rustig optrekken (R5-9): voor Acc tellen woorden als 'low rpm', 'POV drive' en
    'in-gear' in plaats van launch/top speed, en een rit van 6-15 min is geen nadeel. factory_hp = fabriekswaarde in
    pk: een hoger vermogen in de titel telt als tuning (R6-2). Geeft {score, roles, badges, why}."""
    prefs = prefs or DEFAULT_PREFS
    title = str(item.get("title") or "")
    chan = norm_channel(item.get("channel"))
    dur = item.get("dur")
    low = focus == "low"
    base, pen, why, badges = 0.0, 0.0, [], []

    def add(v, nl, en):
        nonlocal base
        base += v
        why.append([f"{v:+.0f} {nl}", f"{v:+.0f} {en}"])

    def penalty(v, nl, en):
        """Niet-standaard (aftermarket, tuning): pas na de grens van 100 afgetrokken, zodat zo'n video altijd zoveel
        lager staat dan dezelfde video van een standaardauto (een titel vol pluspunten zit anders al op 100)."""
        nonlocal pen
        pen += v
        why.append([f"{v:+.0f} {nl}", f"{v:+.0f} {en}"])

    if isinstance(dur, (int, float)) and dur > 0:
        if dur > 1800:
            add(-40, "langer dan 30 min (wordt niet gedownload)", "longer than 30 min (will not be downloaded)")
            badges.append(badge("long", "te lang", "too long", "warn"))
        elif dur < 20:
            add(-20, "korter dan 20 s", "shorter than 20 s")
        elif dur < 60:
            add(-5, "korter dan 1 min", "shorter than 1 min")
        elif dur <= 360:
            add(15, "1-6 min", "1-6 min")
        elif dur <= 900:
            if low:
                add(10, "6-15 min (rit: meer kans op rustig optrekken)", "6-15 min (drive: more chance of gentle pulls)")
            else:
                add(5, "6-15 min", "6-15 min")
        else:
            add(-10, "langer dan 15 min (veel om door te zoeken)", "longer than 15 min (a lot to search through)")
    if SOUND_RX.search(title):
        add(5, "geluid/uitlaat in de titel", "sound/exhaust in the title")
    if ONBOARD_RX.search(title):
        badges.append(badge("onboard", "onboard", "onboard", "ok"))
    if NOMUSIC_RX.search(title):
        badges.append(badge("nomusic", "geen muziek?", "no music?", "ok"))
        add(5, "puur geluid", "pure sound")
    if MUSIC_RX.search(title):
        badges.append(badge("music", "muziek?", "music?", "warn"))
        add(-25, "muziek/edit in de titel", "music/edit in the title")
    if TALK_RX.search(title):
        badges.append(badge("talk", "veel praten?", "a lot of talking?", "warn"))
        add(-20, "review/praten in de titel", "review/talking in the title")
    if NEG_RX.search(title):
        add(-25, "vergelijking/compilatie", "comparison/compilation")
    if GAME_RX.search(title):
        badges.append(badge("game", "game/speelgoed?", "game/toy?", "warn"))
        add(-60, "game of speelgoed (geen echte motor)", "game or toy (not a real engine)")
    if DYNO_RX.search(title):
        badges.append(badge("dyno", "rollenbank", "dyno", "warn"))
        add(-10, "rollenbank (ventilatoren, hal)", "dyno (fans, hall)")
    kn = (known_ids or {}).get(item.get("id"))
    brand_ch = bool(BRAND_RX.search(str(item.get("channel") or "")))
    after = bool(AFTERMARKET_RX.search(title)) or bool(kn and kn.get("aftermarket")) or brand_ch
    if after:
        badges.append(badge("aftermarket", "⚠ aftermarket uitlaat", "⚠ aftermarket exhaust", "warn"))
        if not aftermarket_ok:
            if brand_ch and not AFTERMARKET_RX.search(title):
                penalty(-30, "kanaal van een uitlaat-/tuningmerk", "channel of an exhaust/tuning brand")
            else:
                penalty(-30, "geen standaarduitlaat", "not the stock exhaust")
    # R6-2: tuning (stage 1-3, remap, E85 ...) of een vermogen boven de fabriekswaarde: klinkt niet als de auto in de game
    hp_over = over_factory(title, factory_hp)
    if hp_over or TUNE_RX.search(title) or (kn and kn.get("tuned")):
        badges.append(badge("tuned", "⚠ getuned?", "⚠ tuned?", "warn"))
        if not aftermarket_ok:
            if hp_over:
                penalty(-20, f"{hp_over} pk in de titel, fabriek {int(float(factory_hp))} pk: getuned",
                        f"{hp_over} hp in the title, factory {int(float(factory_hp))} hp: tuned")
            else:
                penalty(-20, "tuning in de titel (stage, remap, E85 ...)", "tuning in the title (stage, remap, E85 ...)")
    if DOPPLER_RX.search(title):
        badges.append(badge("doppler", "Doppler (fly-by)", "Doppler (fly-by)", "warn"))
    frac = model_fraction(title, model)
    if frac is not None:
        if frac == 0:
            add(-15, "model niet in de titel", "model not in the title")
            badges.append(badge("model", "ander model?", "different model?", "warn"))
        else:
            add(round(15 * frac), "model in de titel", "model in the title")
            if frac < 0.5:
                badges.append(badge("model", "ander model?", "different model?", "warn"))
    low_hit, high_hit = bool(LOW_RX.search(title)), bool(HIGH_RX.search(title))
    if low:
        if low_hit:
            badges.append(badge("low", "laag toerental", "low rpm", "ok"))
            why.append(["+20 laag toerental/rit in de titel (Acc)", "+20 low rpm/drive in the title (Acc)"])
        elif ROLE_RX["Acc"].search(title):
            why.append(["+5 optrekken in de titel (Acc)", "+5 acceleration in the title (Acc)"])
        if high_hit:
            why.append(["-10 vooral volgas/hoog toerental (Acc)", "-10 mostly full throttle/high rpm (Acc)"])
            if not low_hit:
                badges.append(badge("high", "vooral hoog toerental?", "mostly high rpm?", "warn"))
    roles = {}
    chans = {r: {norm_channel(c) for c in (prefs.get("channels") or {}).get(r) or []} for r in ROLES}
    for r in ROLES:
        v = base
        if low and r == "Acc":
            # rustig optrekken: launch, 0-300 en top speed zitten vooral hoog in het toerental
            v += 20 if low_hit else (5 if ROLE_RX["Acc"].search(title) else 0)
            if high_hit:
                v -= 10
        elif ROLE_RX[r].search(title):
            v += 20
        if r == "Dec" and DOPPLER_RX.search(title):
            v -= 10  # Doppler: toonhoogte klopt niet, wel bruikbaar als er niets beters is
        if chan and chan in chans[r]:
            v += 15
        if kn:
            kr = (kn.get("roles") or {}).get(r) or {}
            vd = kr.get("verdict")
            if low and r == "Acc" and vd != "onbruikbaar" and not _known_low(kr):
                vd = None  # een goed volgas-stuk dat pas hoog begint helpt niet voor het lage stuk
            v += {"goed": 30, "gebruikt": 15, "kandidaat": 10, "matig": 5, "onbruikbaar": -40}.get(vd, 0)
        roles[r] = int(max(0, min(100, round(40 + v)) + pen))
    if chan and any(chan in chans[r] for r in ROLES):
        badges.append(badge("channel", "voorkeurskanaal", "preferred channel", "ok"))
    if kn:
        badges.append(badge("known", "eerder beoordeeld", "rated before", "ok"))
    score = roles[role] if role in roles else max(roles.values())
    out = {"id": item.get("id"), "score": score, "roles": roles, "badges": badges, "why": why}
    if low:
        out["focus"] = "low"
    return out


# ---------------------------------------------------------------- score na download
def talk_windows(x, ct=None, cr=None, win_s=2.0, hop_s=1.0):
    """Spraakachtige stukken (praten, ook over een draaiende motor): het niveau van de 300-3400 Hz-band schommelt
    met het ritme van lettergrepen (3-8 Hz). Het niveau wordt eerst onder 12 Hz gefilterd (de ontstekingspulsen
    zelf tellen dan niet mee) en de cyclusfrequentie van de motor (rpm/120, rpm/60 en veelvouden, uit de curve
    ct/cr) valt buiten de vergelijking: een ongelijk lopende motor schommelt ook op dat ritme.
    x: audio 48 kHz (elke schaal). Geeft (t0, talk, loud, steady) per venster van win_s s: talk = spraakachtig,
    loud = hoorbaar (niet de stille rest), steady = toerental binnen 15 % (bij gas geven geldt de maat niet)."""
    from scipy.signal import butter, resample_poly, sosfiltfilt
    try:  # ronde 9 (1.9): herbemonsteren en filteren in stukken, zelfde waarden met veel minder geheugen
        from rpmtrack import _resample_blocks as resample, _sosfiltfilt_blocks as filtfilt
    except ImportError:  # oudere fh6synth (MODLAB_TOOL)
        def resample(v, up, down):
            return resample_poly(v, up, down)

        def filtfilt(sos, v, inplace=False):
            return sosfiltfilt(sos, v)
    empty = (np.zeros(0), np.zeros(0, bool), np.zeros(0, bool), np.zeros(0, bool))
    y = resample(np.asarray(x, dtype=np.float32), 1, 6)  # 48 -> 8 kHz (float32: geen kopie van 48 kHz in float64)
    if len(y) < 8000 * (win_s + 0.5):
        return empty
    b = filtfilt(butter(4, [300, 3400], "band", fs=8000, output="sos"), y)
    del y
    b *= b  # eigen array: in place kwadrateren (zelfde waarden als b * b)
    env = filtfilt(butter(4, 12, "low", fs=8000, output="sos"), b, inplace=True)[::80].copy()  # 100 waarden/s
    del b
    e = 10 * np.log10(np.maximum(env, 1e-12))
    ref = float(np.percentile(e, 95))
    ef = np.maximum(e, ref - 35.0)  # stiltes tussen woorden niet laten overheersen
    fr = 100.0
    n, h = int(win_s * fr), int(hop_s * fr)
    if len(ef) < n:
        return empty
    win = np.hanning(n)
    mf = np.fft.rfftfreq(n, 1.0 / fr)
    k = np.arange(n)
    ct = np.asarray(ct, float) if ct is not None else None
    cr = np.asarray(cr, float) if cr is not None else None
    t0, talk, loud, steady = [], [], [], []
    for i in range(0, len(ef) - n + 1, h):
        a = i / fr
        keep = np.ones(len(mf), bool)
        st = True
        if ct is not None and len(ct):
            m = (ct >= a) & (ct < a + win_s)
            if m.sum() >= 3:
                rr = cr[m]
                p10, p90 = np.percentile(rr, [10, 90])
                st = p90 <= 1.15 * max(p10, 1.0)
                rpm = float(np.median(rr))
                for f0 in (rpm / 120.0, rpm / 60.0):
                    for j in (1, 2, 3):
                        keep &= np.abs(mf - j * f0) > 1.25
        sel = (mf >= 3.0) & (mf <= 8.0) & keep
        tot = (mf >= 0.5) & (mf <= 20.0) & keep
        seg = ef[i:i + n]
        seg = seg - np.polyval(np.polyfit(k, seg, 1), k)
        S = np.abs(np.fft.rfft(seg * win)) ** 2
        num = float(S[sel].sum()) if sel.any() else 0.0
        ratio = num / (float(S[tot].sum()) + 1e-12)
        # diepte (dB, p10-p90 bij een normale verdeling) van alleen het 3-8 Hz-deel (Parseval, Hann-venster)
        depth = 2.56 * math.sqrt(2.0 * num / (n * n * 0.375))
        t0.append(a)
        talk.append(ratio >= 0.35 and depth >= 0.4)
        loud.append(float(np.median(e[i:i + n])) >= ref - 30.0)
        steady.append(bool(st))
    return np.asarray(t0), np.asarray(talk, bool), np.asarray(loud, bool), np.asarray(steady, bool)


def share_in(tw, a, b, win_s=2.0, steady_only=False):
    """Aandeel spraakachtige vensters (van de hoorbare) dat het stuk a..b overlapt."""
    t0, talk, loud, steady = tw
    if not len(t0):
        return 0.0
    m = (t0 < b) & (t0 + win_s > a) & loud
    if steady_only:
        m &= steady
    return float(talk[m].mean()) if m.any() else 0.0


def clip_pct(x, peak):
    """Zelfde maat als rpmtrack.audio_quality: >= 4 samples op rij binnen 2 % van de piek van de hele opname."""
    if not len(x) or peak <= 0:
        return 0.0
    near = np.abs(x) >= 0.98 * peak
    d = np.diff(np.concatenate([[0], near.astype(np.int8), [0]]))
    runs = np.nonzero(d == -1)[0] - np.nonzero(d == 1)[0]
    return round(100.0 * float(runs[runs >= 4].sum()) / len(x), 3)


def grade(s):
    return "goed" if s >= 70 else ("matig" if s >= 45 else "zwak")


def _pen(clip, talk, other, why):
    p = 1.0
    if clip >= 1.0:
        p *= 0.6
        why.append([f"clipt ({clip:g} %)", f"clipping ({clip:g} %)"])
    elif clip >= 0.1:
        p *= 0.85
        why.append([f"clipt licht ({clip:g} %)", f"slight clipping ({clip:g} %)"])
    if talk >= 0.3:
        p *= 1.0 - 0.5 * min(1.0, talk)
        why.append([f"praten/muziek? ({round(100 * talk)} %)", f"talking/music? ({round(100 * talk)} %)"])
    if other >= 0.3:
        p *= 1.0 - 0.4 * min(1.0, other)
        why.append([f"motor vaak niet herkend ({round(100 * other)} %)", f"engine often not recognised ({round(100 * other)} %)"])
    return p


def _tilt_pen(tilt, rng, why):
    if tilt is None or not rng:
        return 1.0
    lo, hi = rng
    d = max(lo - tilt, tilt - hi, 0.0)
    if d <= 0:
        return 1.0
    why.append([f"helling {tilt:g} dB/oct (RST {lo:g}..{hi:g})", f"slope {tilt:g} dB/oct (RST {lo:g}..{hi:g})"])
    return 1.0 - 0.06 * d if d <= 2.5 else max(0.6, 0.85 - 0.05 * (d - 2.5))


def sweep_score(kind, dur, span_oct, usable, sure, clip=0.0, talk=0.0, other=0.0, tilt=None, tilt_rng=None):
    """Acc/Dec: bereik (bruikbare cycli, anders de curve), duur, aandeel en aantal bruikbare cycli, schaal zeker."""
    why = []
    u_lo, u_hi = (usable or {}).get("lo"), (usable or {}).get("hi")
    if u_lo and u_hi and u_hi > u_lo:
        span_u = math.log2(u_hi / u_lo)
    else:
        span_u = 0.5 * span_oct
    tgt_span = 1.2 if kind == "Acc" else 1.0
    tgt_dur = 2.5 if kind == "Acc" else 2.0
    cov = min(1.0, span_u / tgt_span)
    durf = min(1.0, dur / tgt_dur)
    n, of = (usable or {}).get("n"), (usable or {}).get("of")
    if of:
        frac, nf = n / of, min(1.0, n / 80.0)
    else:
        frac, nf = 0.5, 0.5
    s = 100.0 * max(cov, 0.01) ** 0.3 * max(durf, 0.01) ** 0.25 * max(frac, 0.01) ** 0.3 * max(nf, 0.01) ** 0.3
    if cov < 0.6:
        why.append([f"klein bereik ({span_u:.1f} oct)", f"small range ({span_u:.1f} oct)"])
    if durf < 0.6:
        why.append([f"kort ({dur:.1f} s)", f"short ({dur:.1f} s)"])
    if of and frac < 0.5:
        why.append([f"maar {n} van {of} cycli bruikbaar", f"only {n} of {of} cycles usable"])
    if not sure:
        s *= 0.6
        why.append(["RPM-schaal onzeker", "RPM scale uncertain"])
    s *= _pen(clip, talk, other, why) * _tilt_pen(tilt, tilt_rng, why)
    return int(round(max(0.0, min(100.0, s)))), why


def idle_score(dur, spread, conf, sure, clip=0.0, talk=0.0, other=0.0, tilt=None, tilt_rng=None):
    """Idle: >= 5 s stabiel (spreiding p10-p90 < 3 %), herkenning zeker."""
    why = []
    durf = min(1.0, dur / 5.0) ** 0.5
    if spread is None:
        sf = 0.6
    elif spread <= 0.03:
        sf = 1.0
    elif spread <= 0.08:
        sf = 1.0 - 0.5 * (spread - 0.03) / 0.05
    else:
        sf = 0.3
    s = 100.0 * durf * sf * (0.6 + 0.4 * min(1.0, max(0.0, conf or 0.0)))
    if dur < 5:
        why.append([f"maar {dur:.1f} s stabiel (nodig 5 s)", f"only {dur:.1f} s stable (needs 5 s)"])
    if spread is not None and spread > 0.03:
        why.append([f"toerental schommelt {round(100 * spread)} %", f"RPM varies {round(100 * spread)} %"])
    if not sure:
        s *= 0.85
        why.append(["RPM-schaal onzeker", "RPM scale uncertain"])
    s *= _pen(clip, talk, other, why) * _tilt_pen(tilt, tilt_rng, why)
    return int(round(max(0.0, min(100.0, s)))), why


def band_cover(rpms, band=LOW_BAND, step_oct=1.0 / 12):
    """Deel van het toerentalband dat bruikbare cycli heeft, in stappen van een halve toon (~6 %: zoveel mag er
    tussen twee cycli zitten om de sweep nog te verlengen, zie ingame.extend_range), en het aantal cycli erin."""
    lo, hi = float(band[0]), float(band[1])
    r = np.asarray(rpms if rpms is not None else [], float)
    r = r[(r >= lo) & (r <= hi)]
    if not len(r):
        return 0.0, 0
    nb = max(1, int(math.ceil(math.log2(hi / lo) / step_oct - 1e-9)))
    idx = np.minimum(nb - 1, (np.log2(r / lo) / step_oct).astype(int))
    return float(len(np.unique(idx))) / nb, int(len(r))


def low_score(cover, n_band, sure, clip=0.0, other=0.0, frac=None, band=LOW_BAND, estimate=False):
    """'Acc laag' (R5-9): hoe goed een stuk het lage toerentalband (standaard 1000-3500 rpm) met bruikbare cycli dekt.
    Bedoeld als extra Acc-stuk naast een volgas-stuk dat pas hoger bruikbaar is. estimate = alleen uit de curve
    (geen cycli geteld)."""
    b0, b1 = round(band[0]), round(band[1])
    if n_band <= 0 or cover <= 0:
        return 0, [[f"geen bruikbare cycli tussen {b0} en {b1} rpm", f"no usable cycles between {b0} and {b1} rpm"]]
    why = []
    nf = min(1.0, n_band / 60.0)
    s = 100.0 * cover ** 0.6 * nf ** 0.3
    if frac is not None:
        s *= max(frac, 0.05) ** 0.2
    if cover < 0.6:
        why.append([f"dekt {round(100 * cover)} % van {b0}-{b1} rpm", f"covers {round(100 * cover)} % of {b0}-{b1} rpm"])
    if nf < 0.5:
        why.append([f"maar {n_band} bruikbare cycli in dat bereik", f"only {n_band} usable cycles in that range"])
    if estimate:
        s *= 0.7
        why.append(["geschat uit de curve (cycli niet geteld)", "estimated from the curve (cycles not counted)"])
    if not sure:
        s *= 0.6
        why.append(["RPM-schaal onzeker", "RPM scale uncertain"])
    s *= _pen(clip, 0.0, other, why)
    return int(round(max(0.0, min(100.0, s)))), why


def band_overlap(r0, r1, band=LOW_BAND):
    """Overlap (octaven) van het bereik r0..r1 met het band."""
    try:
        a, b = sorted((float(r0), float(r1)))
    except (TypeError, ValueError):
        return 0.0
    lo, hi = max(a, band[0]), min(b, band[1])
    return math.log2(hi / lo) if lo > 0 and hi > lo else 0.0


def best_idle_window(t, r, a, b, length=5.0):
    """Stabielste stuk van `length` s binnen a..b (kleinste p10-p90-spreiding); korter stuk = het hele stuk."""
    t, r = np.asarray(t, float), np.asarray(r, float)
    m = (t >= a) & (t <= b)
    if m.sum() < 5:
        return a, b, None
    if b - a <= length + 0.05:
        lo, hi = np.percentile(r[m], [10, 90])
        return a, b, float((hi - lo) / max(float(np.median(r[m])), 1.0))
    best = None
    s = a
    while s + length <= b + 1e-6:
        mm = (t >= s) & (t <= s + length)
        if mm.sum() >= 5:
            lo, hi = np.percentile(r[mm], [10, 90])
            sp = float((hi - lo) / max(float(np.median(r[mm])), 1.0))
            if best is None or sp < best[2] - 1e-9:
                best = (s, s + length, sp)
        s += 0.25
    return best or (a, b, None)


def wav_duration(path):
    """Duur van een WAV uit de kop (zonder de audio te laden); None als het geen (leesbare) WAV is."""
    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except (OSError, EOFError, wave.Error):
        return None


def score_recording(x, c, cyl, engine="petrol", rpm_max=0, rt=None, ingame=None, rc=None, max_cands=3, low_cands=4):
    """Score per rol voor één opname. x = audio 48 kHz mono, schaal -1..1; c = curve van fh6_audio.get_curve
    (curve2: met conf, level_db, regions). Acc/Dec: de beste van de eerste max_cands kandidaten (acc_all/dec_all),
    Idle: het stabielste stuk van 5 s binnen het herkende stationair. AccLow (R5-9): het Acc-stuk dat LOW_BAND
    (1000-3500 rpm) het best dekt, uit dezelfde kandidaten plus de low_cands stukken die dat band het meest overlappen.
    Geeft {roles: {Acc/Dec/Idle/AccLow: {score, grade, start, end, ..., why}}, summary, shares, sure, low_band}."""
    x = np.asarray(x, dtype=np.float32)
    dur_total = len(x) / SR
    sure = c.get("octave_confidence") in ("zeker", "handmatig", "idle")
    ct = np.asarray(c["times"], float)
    cr = np.asarray(c["rpms"], float)
    conf = np.asarray(c["conf"], float) if c.get("conf") is not None else None
    lvl = np.asarray(c["level_db"], float) if c.get("level_db") is not None else None
    aud = None
    if lvl is not None and len(lvl) == len(ct) and len(lvl):
        aud = lvl >= float(np.percentile(lvl, 95)) - 25.0
    peak = float(max(np.max(x), -np.min(x))) if len(x) else 0.0  # 1.9: zonder kopie van |x|
    tw = talk_windows(x, ct, cr)
    rng = ((getattr(ingame, "PROFILE", None) or {}).get("Exh") or {}).get("tilt_range") or {}

    def other_in(a, b):
        """Hoorbaar, maar de motor wordt niet herkend (zekerheid < 0,3): praten, muziek, wind, publiek."""
        if conf is None:
            return 0.0
        m = (ct >= a) & (ct <= b)
        if aud is not None:
            m &= aud
        return float(np.mean(np.nan_to_num(conf[m]) < 0.3)) if m.sum() >= 5 else 0.0

    def tilt_of(xs):
        if rc is None or len(xs) < SR // 4:
            return None
        try:
            return rc.spec_feats(np.asarray(xs, dtype=float)).get("tilt_db_oct")
        except Exception:
            return None

    def piece(reg):
        """Een Acc/Dec-stuk meten: bruikbare cycli (zelfde knip- en granule-tabel als de build), clipping, storing."""
        a, b = float(reg["start"]), float(reg["end"])
        r0, r1 = reg.get("rpm_start"), reg.get("rpm_end")
        xs = x[int(a * SR):int(b * SR)]
        if len(xs) < SR * 0.3 or not r0 or not r1:
            return None
        usable, rpm_use = None, None
        if rt is not None and ingame is not None:
            try:
                x16 = xs.astype(np.float64) * 32768.0
                gm = (ct >= a - 0.2) & (ct <= b + 0.2)
                offs, _sc, _inf = rt.segment_auto(x16, int(cyl), r0, r1, engine, rpm_max or None,
                                                  guide=(ct[gm] - a, cr[gm]), compare=False)
                tb = ingame.granule_table([(x16 - float(np.mean(x16)), offs)])
                use = np.asarray(tb["use"], bool)
                n, tot = int(use.sum()), int(len(use))
                lo = hi = None
                if n >= 4:
                    lo, hi = ingame.usable_range(tb)
                usable = {"n": n, "of": tot, "lo": round(lo) if lo else None, "hi": round(hi) if hi else None}
                rpm_use = np.asarray(tb["rpm_s"], float)[use]
            except Exception:
                usable = rpm_use = None
        return {"a": a, "b": b, "r0": r0, "r1": r1, "xs": xs, "usable": usable, "rpm_use": rpm_use,
                "clip": clip_pct(xs, peak), "other": other_in(a, b)}

    regs = c.get("regions") or {}
    out = {}
    low_pool = []
    for kind, lst in (("Acc", regs.get("acc_all") or ([regs["acc"]] if regs.get("acc") else [])),
                      ("Dec", regs.get("dec_all") or ([regs["dec"]] if regs.get("dec") else []))):
        cands, seen = [], {}
        for i, reg in enumerate(lst[:max_cands]):
            p = seen[i] = piece(reg)
            if p is None:
                continue
            a, b, r0, r1 = p["a"], p["b"], p["r0"], p["r1"]
            tilt = tilt_of(p["xs"])
            span = abs(math.log2(max(r1, 1) / max(r0, 1)))
            # praten telt hier niet: binnen een sweep verandert het toerental, daar geldt de ritme-maat niet
            # (storing zie je wel aan het aandeel bruikbare cycli en aan 'motor niet herkend')
            s, why = sweep_score(kind, b - a, span, p["usable"], sure, p["clip"], 0.0, p["other"], tilt, rng.get(kind))
            cands.append({"score": s, "grade": grade(s), "start": round(a, 2), "end": round(b, 2), "rpm_start": r0,
                          "rpm_end": r1, "usable": p["usable"], "clip_pct": p["clip"], "other": round(p["other"], 2),
                          "tilt": tilt, "why": why})
        cands.sort(key=lambda d: -d["score"])
        out[kind] = {**cands[0], "alts": cands[1:]} if cands else {
            "score": 0, "grade": "zwak", "why": [[f"geen {kind}-stuk herkend", f"no {kind} part recognised"]], "alts": []}
        if kind == "Acc":
            # R5-9: ook de stukken die het lage band het meest overlappen (rustige optrekkers staan vaak niet bovenaan)
            extra = sorted((i for i in range(len(lst)) if i not in seen
                            and band_overlap(lst[i].get("rpm_start"), lst[i].get("rpm_end")) > 0),
                           key=lambda i: (-band_overlap(lst[i].get("rpm_start"), lst[i].get("rpm_end")),
                                          -(float(lst[i]["end"]) - float(lst[i]["start"]))))[:low_cands]
            for i in extra:
                seen[i] = piece(lst[i])
            low_pool = [p for p in seen.values() if p is not None]
    # Acc laag (R5-9): het stuk dat 1000-3500 rpm het best met bruikbare cycli dekt
    lows = []
    for p in low_pool:
        u, est = p["usable"], p["rpm_use"] is None
        if est:  # geen cycli geteld: de curve zelf als schatting
            m = (ct >= p["a"]) & (ct <= p["b"])
            rpms = cr[m]
        else:
            rpms = p["rpm_use"]
        cover, n_band = band_cover(rpms)
        frac = (u["n"] / u["of"]) if u and u.get("of") else None
        s, why = low_score(cover, n_band, sure, p["clip"], p["other"], frac, estimate=est)
        lows.append({"score": s, "grade": grade(s), "start": round(p["a"], 2), "end": round(p["b"], 2),
                     "rpm_start": p["r0"], "rpm_end": p["r1"], "usable": u, "cover": round(cover, 2), "n_band": n_band,
                     "clip_pct": p["clip"], "other": round(p["other"], 2), "why": why})
    lows.sort(key=lambda d: (-d["score"], -d["cover"]))
    acc0 = out.get("Acc") or {}
    if lows and lows[0]["score"] > 0:
        out["AccLow"] = {**lows[0], "band": list(LOW_BAND), "alts": [d for d in lows[1:3] if d["score"] > 0],
                         "same_as_acc": lows[0]["start"] == acc0.get("start") and lows[0]["end"] == acc0.get("end")}
    else:
        out["AccLow"] = {"score": 0, "grade": "zwak", "band": list(LOW_BAND), "alts": [], "same_as_acc": False,
                         "why": low_score(0, 0, sure)[1]}
    idle = regs.get("idle")
    if idle:
        # kandidaten: het stabielste stuk binnen het herkende stationair, plus andere vlakke stukken van 5 s rond
        # hetzelfde toerental (bv. na het praten of na het terugvallen van een koude start)
        ref = float(idle.get("rpm") or np.median(cr))
        wins = [best_idle_window(ct, cr, float(idle["start"]), float(idle["end"]))]
        flat = []
        s0 = 0.0
        while s0 + 5.0 <= dur_total + 1e-6:
            m = (ct >= s0) & (ct <= s0 + 5.0)
            if m.sum() >= 20:
                rr = cr[m]
                med = float(np.median(rr))
                if abs(math.log(max(med, 1.0) / ref)) <= math.log(1.25) and (aud is None or aud[m].mean() >= 0.8):
                    p10, p90 = np.percentile(rr, [10, 90])
                    sp = float((p90 - p10) / med)
                    if sp <= 0.08:
                        flat.append((sp, s0))
            s0 += 0.5
        for sp, s0 in sorted(flat):
            if len(wins) >= 5:
                break
            if all(s0 + 5.0 <= w[0] or s0 >= w[1] for w in wins):
                wins.append((s0, s0 + 5.0, sp))
        cands = []
        for a, b, sp in wins:
            m = (ct >= a) & (ct <= b)
            cf = float(np.mean(np.nan_to_num(conf[m]))) if conf is not None and m.any() else float(idle.get("conf") or 0.5)
            rpm = round(float(np.median(cr[m]))) if m.any() else idle.get("rpm")
            xs = x[int(a * SR):int(b * SR)]
            clip = clip_pct(xs, peak)
            talk = share_in(tw, a, b)
            oth = other_in(a, b)
            tilt = tilt_of(xs)
            s, why = idle_score(b - a, sp, cf, sure, clip, talk, oth, tilt, rng.get("Idle"))
            cands.append({"score": s, "grade": grade(s), "start": round(a, 2), "end": round(b, 2), "rpm": rpm,
                          "spread": round(sp, 3) if sp is not None else None, "conf": round(cf, 2), "clip_pct": clip,
                          "talk": round(talk, 2), "other": round(oth, 2), "tilt": tilt, "why": why})
        cands.sort(key=lambda d: -d["score"])
        out["Idle"] = {**cands[0], "alts": cands[1:3], "region_full": {"start": idle["start"], "end": idle["end"]}}
    else:
        out["Idle"] = {"score": 0, "grade": "zwak", "why": [["geen stationair stuk", "no idle part"]], "alts": []}
    return {"roles": out, "sure": sure, "octave_confidence": c.get("octave_confidence"),
            "summary": " · ".join(f"{k} {out[k]['score']}" for k in ROLES),
            "shares": {"talk": round(share_in(tw, 0.0, dur_total, steady_only=True), 2),
                       "other": round(other_in(0.0, dur_total), 2)},
            "dur": round(dur_total, 2), "low_band": list(LOW_BAND)}


# ---------------------------------------------------------------- register
def register(app, C):
    from plugins import fh6_audio as A
    core, _an, _ms, carindex = A._import_tool(C)[:4]
    import ingame
    import refcompare as rc
    import rpmtrack as rt
    resolve_asp = getattr(carindex, "resolve_aspiration", None) or (lambda c: c.get("aspiration") or "")

    PREFS = C.DATA / "audio-workbench" / "recsearch.json"
    CARS_IDX = C.DATA / "cars" / "index.json"   # autolijst van FH6 Audio ('Scan autolijst')
    lock = threading.Lock()
    scores = {}  # curve-sleutel -> resultaat (laatste paar)
    cars = {"mtime": None, "by_code": {}}

    def engine_info(vehicle):
        """Motor van de auto uit de autolijst (aanzuiging, indeling, brandstof); None zonder lijst. Aanzuiging zoals
        carindex.resolve_aspiration: zegt de auto-xml turbo/compressor, dan beslist de bank van de auto welke (R8-1);
        'xml' = wat de auto-xml zelf zei als dat anders is."""
        code = str(vehicle or "").strip().lower()
        if not code:
            return None
        try:
            mt = CARS_IDX.stat().st_mtime
            if cars["mtime"] != mt:
                d = json.loads(CARS_IDX.read_text())
                cars.update(mtime=mt, by_code={str(c.get("code") or "").lower(): c for c in d.get("cars") or []
                                               if isinstance(c, dict)})
        except (OSError, ValueError, AttributeError):
            return None
        c = cars["by_code"].get(code)
        if not c:
            return None
        asp = str(resolve_asp(c) or "")
        xml = str(c.get("xml_aspiration", c.get("aspiration")) or "")
        return {"aspiration": asp, "layout": str(c.get("layout") or ""), "fuel": str(c.get("fuel") or ""),
                "turbo": asp in ("turbo", "biturbo"), "xml": xml if xml != asp else ""}

    def load_pm1(path):
        """Audio als float32 -1..1 op 48 kHz: een PCM16-WAV (zoals de YouTube-downloads) direct, de rest via
        fh6synth (ffmpeg). Half zo groot als de float64 van core.load_audio: video's mogen tot 30 min duren."""
        try:
            x, sr = A.read_pcm16(path)
            if sr == SR:
                return x
        except Exception:
            pass
        return (core.load_audio(path) / 32768.0).astype(np.float32)

    def read_prefs_file():
        try:
            p = json.loads(PREFS.read_text())
        except (OSError, ValueError):
            p = {}
        return p if isinstance(p, dict) else {}

    def write_prefs_file(p):
        PREFS.parent.mkdir(parents=True, exist_ok=True)
        tmp = PREFS.with_suffix(".tmp")
        tmp.write_text(json.dumps(p, ensure_ascii=False, indent=1))
        tmp.replace(PREFS)

    def car_prefs(vehicle):
        """R6-1: eigen modelnaam en fabriekswaarde (pk) voor deze auto, bewaard per autocode."""
        code = str(vehicle or "").strip().lower()
        c = ((read_prefs_file().get("cars") or {}).get(code) or {}) if code else {}
        return c if isinstance(c, dict) else {}

    def car_defaults(vehicle):
        """Standaardnaam en -vermogen zonder eigen invoer: startlijst, anders afgeleid uit de autocode."""
        car = known_for(load_known(), vehicle)[0] or {}
        if car.get("model"):
            model, src = car["model"], "startlijst"
        else:
            model, src = model_from_code(vehicle), ("autocode" if vehicle else "")
        return {"model": model, "model_src": src, "hp": car.get("hp"), "hp_src": "startlijst" if car.get("hp") else ""}

    def car_names(vehicle):
        d = car_defaults(vehicle)
        own = car_prefs(vehicle)
        out = {"model": d["model"], "model_src": d["model_src"], "model_default": d["model"],
               "hp": d["hp"], "hp_src": d["hp_src"], "hp_default": d["hp"]}
        if own.get("model"):
            out.update(model=own["model"], model_src="eigen")
        if own.get("hp"):
            out.update(hp=own["hp"], hp_src="eigen")
        return out

    def get_prefs():
        p = read_prefs_file()
        ch = {r: list(DEFAULT_PREFS["channels"][r]) for r in ROLES}
        for r in ROLES:
            v = (p.get("channels") or {}).get(r)
            if isinstance(v, list):
                ch[r] = [str(x).strip()[:60] for x in v if str(x).strip()][:12]
        return {"channels": ch}

    @app.get("/api/recsearch/config")
    def rs_config():
        return {"terms": TERMS, "prefs": get_prefs(), "roles": list(ROLES), "low_band": list(LOW_BAND)}

    @app.post("/api/recsearch/prefs")
    def rs_prefs(body: dict):
        ch = body.get("channels")
        if not isinstance(ch, dict):
            raise HTTPException(400, "channels ontbreekt")
        clean = {}
        for r in ROLES:
            v = ch.get(r, [])
            if isinstance(v, str):
                v = v.split(",")
            if not isinstance(v, list):
                raise HTTPException(400, f"kanalen voor {r} moeten een lijst zijn")
            clean[r] = [str(x).strip()[:60] for x in v if str(x).strip()][:12]
        with lock:
            p = read_prefs_file()
            p["channels"] = clean
            write_prefs_file(p)
        return get_prefs()

    @app.post("/api/recsearch/car")
    def rs_car(body: dict):
        """R6-1: modelnaam (voor de zoektermen) en fabriekswaarde in pk (voor de voor-score) per auto bewaren.
        Leeg = terug naar de standaard (startlijst of autocode)."""
        code = str(body.get("vehicle") or "").strip()
        if not code or not re.fullmatch(r"[A-Za-z0-9_.-]{2,80}", code):
            raise HTTPException(400, "kies eerst een auto (autocode ontbreekt)")
        model = re.sub(r"\s+", " ", str(body.get("model") or "")).strip()[:80]
        try:
            hp = clean_hp(body.get("hp"))
        except ValueError as e:
            raise HTTPException(400, str(e))
        d = car_defaults(code)
        ent = {}
        if model and model != d["model"]:
            ent["model"] = model
        if hp and hp != d["hp"]:
            ent["hp"] = hp
        with lock:
            p = read_prefs_file()
            cars_p = p.get("cars") if isinstance(p.get("cars"), dict) else {}
            if ent:
                cars_p[code.lower()] = ent
            else:
                cars_p.pop(code.lower(), None)
            p["cars"] = cars_p
            write_prefs_file(p)
        return {"vehicle": code, **car_names(code)}

    def build_info(d, cfg):
        """R6-4: per 'onderdeel rol' (bv. 'Exh Acc') wat de build kreeg: bruikbare cycli en bereik uit het buildlog,
        het opgegeven toerental uit de config. Ook voor oude builds (zonder geknipte stukken in raw/index.json)."""
        out = {}
        try:
            log = (d / "log.txt").read_text(errors="replace")
        except OSError:
            log = ""
        for m in LOG_USE.finditer(log):
            out.setdefault(f"{m.group(1)} {m.group(2)}", {}).update(
                usable=[int(m.group(3)), int(m.group(4))], usable_rpm=[int(m.group(5)), int(m.group(6))])
        for part, ch in (cfg.get("channels") or {}).items():
            for role in ROLES:
                c = (ch or {}).get(role) if isinstance(ch, dict) else None
                if not isinstance(c, dict):
                    continue
                e = out.setdefault(f"{part} {role}", {})
                try:
                    if role == "Idle" and c.get("rpm"):
                        e.setdefault("rpm", int(float(c["rpm"])))
                    elif role != "Idle" and c.get("rpm_start") and c.get("rpm_end"):
                        e.setdefault("rpm_start", int(float(c["rpm_start"])))
                        e.setdefault("rpm_end", int(float(c["rpm_end"])))
                except (TypeError, ValueError):
                    pass
        return out

    def used_parts(e, binfo):
        """Per rol van deze ruwe opname ('Exh Acc', 'Exh AccLow' ...) het stuk: tijd en toerental zoals geknipt
        (nieuwe builds) aangevuld met wat de build kreeg (bruikbare cycli, bereik)."""
        regs = {str(g.get("role")): g for g in e.get("regions") or [] if isinstance(g, dict)}
        parts = {}
        for rr in e.get("roles") or []:
            rr = str(rr)
            info = {k: v for k, v in (regs.get(rr) or {}).items() if k != "role" and v is not None}
            if not rr.endswith("AccLow"):  # het buildlog en de config gaan over het gewone Acc-stuk
                for k, v in (binfo.get(rr) or {}).items():
                    info.setdefault(k, v)
            parts[rr] = info
        return parts

    def used_for(vehicle):
        """Ruwe opnames uit eerdere builds voor deze auto (raw/index.json van audio_workbench-jobs)."""
        v = str(vehicle or "").strip().lower()
        if not v:
            return []
        try:
            with closing(C.db()) as db:
                rows = [dict(r) for r in db.execute(
                    "SELECT id, argv, created FROM jobs WHERE plugin='audio_workbench' AND "
                    "op IN ('workbench-build','workbench-clone') AND status='done' ORDER BY created DESC LIMIT 200")]
        except Exception:
            return []
        out, seen = [], set()
        for r in rows:
            d = C.JOBS / r["id"]
            try:
                cfg = json.loads((d / "cfg" / "config.json").read_text())
            except (OSError, ValueError):
                continue
            car = ((cfg.get("car") or {}).get("engine_xml") or "")
            veh = cfg.get("vehicle") or re.sub(r"-Engine\.xml$", "", car, flags=re.I)
            if str(veh or "").strip().lower() != v:
                continue
            try:
                name = json.loads(r["argv"])[0]
            except (ValueError, IndexError, TypeError):
                name = r["id"]
            try:
                items = json.loads((d / "raw" / "index.json").read_text())
            except (OSError, ValueError):
                continue
            binfo = build_info(d, cfg)
            for e in items:
                key = yt_id(e.get("url")) or e.get("url") or e.get("title") or e.get("label")
                if not key or (key, r["id"]) in seen:
                    continue
                seen.add((key, r["id"]))
                out.append({"id": yt_id(e.get("url")), "url": e.get("url"), "title": e.get("title") or e.get("label"),
                            "channel": e.get("channel"), "kind": e.get("kind"), "roles": e.get("roles") or [],
                            "parts": used_parts(e, binfo), "build": r["id"], "build_name": name, "created": r["created"]})
        return out

    @app.get("/api/recsearch/recommended")
    def rs_recommended(vehicle: str = ""):
        known = load_known()
        car, vids = known_for(known, vehicle)
        names = car_names(vehicle)
        used = used_for(vehicle)
        by_id = {v["id"]: v for v in vids}
        known_ids = set(by_id)
        for u in used:  # eerder gebruikt maar niet in de startlijst: erbij als 'gebruikt' (nieuwste build eerst)
            if not u["id"]:
                continue
            if u["id"] not in by_id:
                by_id[u["id"]] = {"id": u["id"], "title": u["title"], "channel": u["channel"], "dur": None,
                                  "roles": {}, "from_build": True}
            v = by_id[u["id"]]
            if u["id"] in known_ids and v.get("title_known") is False and u.get("title"):
                # R8-1: startlijst zonder echte titel (alleen 'Model (kanaal)'): die uit de build
                v = by_id[u["id"]] = {**v, "title": u["title"], "title_known": True,
                                      "channel": v.get("channel") or u.get("channel")}
            roles = v["roles"]
            for rr in u["roles"]:
                part, _, role = str(rr or "").rpartition(" ")
                info = (u.get("parts") or {}).get(rr) or {}
                if u["id"] in known_ids:
                    # R6-4: startlijst-video zonder stuk voor deze rol: tijd/toerental uit de build aanvullen
                    kr = roles.get(role)
                    if isinstance(kr, dict) and kr.get("start") is None and info.get("start") is not None:
                        for k, val in info.items():
                            kr.setdefault(k, val)
                    elif kr is None and role in ROLES:  # R8-1: rol die de startlijst niet noemt maar een build wel gebruikte
                        roles[role] = {"verdict": "gebruikt", **info, "part": part, "build": u["build"]}
                    continue
                if role in ROLES:
                    cur = roles.get(role)
                    # per rol de nieuwste build; een gewoon stuk gaat voor een extra stuk, Exh voor Eng/Int
                    if cur is None or cur.get("low") or (part == "Exh" and cur.get("part") != "Exh" and cur.get("build") == u["build"]):
                        roles[role] = {"verdict": "gebruikt", **info, "part": part, "build": u["build"]}
                elif role == "AccLow" and "Acc" not in roles:  # extra Acc-stuk voor het lage toerental (R5-9)
                    roles["Acc"] = {"verdict": "gebruikt", **info, "part": part, "build": u["build"], "low": True,
                                    "note": "als extra stuk voor laag toerental", "note_en": "as an extra piece for low rpm"}
        for v in by_id.values():
            for x in (v.get("roles") or {}).values():
                if isinstance(x, dict):
                    for k in ("part", "build", "low"):
                        x.pop(k, None)
        for v in by_id.values():
            v["used_in"] = sorted({u["build_name"] for u in used if u["id"] == v["id"]})
        order = {"goed": 0, "gebruikt": 1, "kandidaat": 2, "matig": 3, "onbruikbaar": 4}

        def rank(v):
            vs = [order.get((x or {}).get("verdict"), 5) for x in (v.get("roles") or {}).values()]
            return (min(vs) if vs else 5, bool(v.get("aftermarket")))
        return {"vehicle": vehicle, **names, "car": car, "videos": sorted(by_id.values(), key=rank),
                "used": used, "prefs": get_prefs(), "engine": engine_info(vehicle)}

    @app.post("/api/recsearch/prescore")
    def rs_prescore(body: dict):
        res = body.get("results")
        if not isinstance(res, list):
            raise HTTPException(400, "results ontbreekt")
        role = body.get("role") if body.get("role") in ROLES else ""
        known = load_known()
        kid = {v["id"]: v for v in known.get("videos") or []}
        prefs = get_prefs()
        focus = "low" if body.get("focus") == "low" else ""
        try:  # fabriekswaarde: meegegeven, anders die van de auto (eigen invoer of startlijst)
            hp = clean_hp(body.get("hp")) if body.get("hp") not in (None, "") else car_names(body.get("vehicle"))["hp"]
        except ValueError:
            hp = None
        out = [prescore(r, role, str(body.get("model") or ""), prefs, kid, bool(body.get("aftermarket")), focus, hp)
               for r in res[:50] if isinstance(r, dict)]
        return {"role": role, "focus": focus, "hp": hp, "results": out}

    def score_args(body):
        """Invoer van /score controleren; geeft de instellingen plus de cache-sleutel."""
        path = C.safe_path(body.get("path", ""))
        cyl = int(body.get("cyl") or 8)
        engine = body.get("engine") or "petrol"
        method = body.get("method") or "new"
        if engine not in rt.ENGINE_TYPES:
            raise ValueError("motortype moet petrol, diesel of highrev zijn")
        if not 1 <= cyl <= 16:
            raise ValueError("cilinders moet tussen 1 en 16 liggen")
        if method not in ("new", "blip"):
            raise ValueError("de score werkt alleen met de nieuwe herkenning")
        rpm_max = A.rpm_max_arg(body.get("rpm_max"))
        octave = body.get("octave") or "auto"
        idle_hint = A.idle_hint_arg(body.get("idle_hint"))
        st = Path(path).stat()
        key = (path, st.st_mtime_ns, st.st_size, cyl, engine, rpm_max, str(octave), idle_hint, method)
        return {"path": path, "cyl": cyl, "engine": engine, "method": method, "rpm_max": rpm_max, "octave": octave,
                "idle_hint": idle_hint}, key

    def remember(key, res):
        with lock:
            if len(scores) >= 12:
                scores.pop(next(iter(scores)))
            scores[key] = res

    def quick_curve(a, progress):
        """Snelle curve (R6-3). Ronde 9 (1.9): eerst het 16 kHz-signaal maken en de audio loslaten tijdens de rondes
        (de score leest ze daarna opnieuw in); zelfde uitkomst als curve_new(x, quick=True)."""
        x = load_pm1(a["path"])
        args = (a["cyl"], a["engine"], a["rpm_max"], a["octave"], a["method"], a["idle_hint"])
        if not (A._accepts(rt.curve2, "y16") and hasattr(rt, "_prep16_raw")):  # oudere fh6synth (MODLAB_TOOL)
            return A.curve_new(rt, x, *args, quick=True, progress=progress)
        y = rt._prep16_raw(x)
        del x
        return A.curve_new(rt, None, *args, quick=True, progress=progress, y16=rt._prep16_norm(y))

    def full_score(a):
        c = A.get_curve(core, rt, a["path"], a["cyl"], a["engine"], a["rpm_max"], a["octave"], a["method"], a["idle_hint"])
        x = load_pm1(a["path"])
        return {**score_recording(x, c, a["cyl"], a["engine"], a["rpm_max"], rt, ingame, rc), "method": a["method"]}

    # R6-3: score als achtergrondtaak. Stappen met hun deel van de voortgangsbalk; 'curve' leest de voortgang van
    # de toerentalcurve live (die kan ook door stap 04 op de achtergrond berekend worden: dan wacht de taak erop).
    SPANS_QUICK = {"load": (0, 1), "quick": (1, 18), "quick_score": (18, 20), "curve": (20, 97), "score": (97, 100)}
    SPANS_FULL = {"load": (0, 1), "curve": (1, 96), "score": (96, 100)}
    jobs = {}  # taak-id -> staat
    jobs_by_key = {}

    def job_status(j):
        stage = j["stage"]
        if j["state"] != "running":
            pct = 100.0 if j["state"] == "done" else j.get("pct", 0.0)
        else:
            lo, hi = j["spans"].get(stage, (0, 0))
            f = j.get("sub", 0.0)
            if stage == "curve":
                cs = A.curve_state(j["curve_key"]) if j.get("curve_key") else None
                f = (cs["pct"] / 100.0) if cs else 0.0
            pct = max(j.get("pct", 0.0), round(lo + (hi - lo) * min(1.0, max(0.0, f)), 1))  # nooit terug
        j["pct"] = pct
        cs = A.curve_state(j["curve_key"]) if j.get("curve_key") else None
        out = {"job": j["id"], "state": j["state"], "stage": stage, "pct": pct, "quick_pass": j["spans"] is SPANS_QUICK,
               "curve_pct": cs["pct"] if cs else None, "elapsed": round(time.time() - j["t0"], 1),
               # R8-2: wacht op geheugen (een andere analyse loopt): snelle ronde of de volledige curve
               "waiting": bool(j.get("waiting")) or (stage == "curve" and bool(cs) and cs.get("state") == "queued")}
        if j.get("quick") is not None:
            out["quick"] = j["quick"]
        if j.get("result") is not None:
            out["result"] = j["result"]
        if j.get("error"):
            out["error"] = j["error"]
        return out

    def run_job(j, a, key):
        ticket = j.pop("ticket", None)  # plaats in de geheugenrij: altijd vrijgeven, anders wacht de rest voor altijd
        try:
            j["curve_key"] = A.curve_key(a["path"], a["cyl"], a["engine"], a["rpm_max"], a["octave"], a["method"],
                                         a["idle_hint"])
            if ticket is not None:  # snelle ronde, binnen het geheugenbudget (R8-2; plaats in de rij al bij de start)
                j["stage"] = "quick"
                try:
                    got = False
                    while not got:  # wachten; is de volledige curve intussen klaar, dan heeft de snelle ronde geen zin
                        got = A.GATE.acquire(ticket, timeout=0.5)
                        j["waiting"] = not got
                        if not got and (A.curve_state(j["curve_key"]) or {}).get("state") == "done":
                            break
                    j["waiting"] = False
                    if got:
                        cq = quick_curve(a, lambda f: j.__setitem__("sub", f))
                        j["stage"], j["sub"] = "quick_score", 0.0
                        x = load_pm1(a["path"])
                        j["quick"] = {**score_recording(x, cq, a["cyl"], a["engine"], a["rpm_max"], rt, ingame, rc),
                                      "method": a["method"], "quick": True}
                        del x, cq
                except Exception as e:  # de snelle ronde is een extraatje: de volledige score gaat gewoon door
                    j["quick_error"] = f"{type(e).__name__}: {e}"
                finally:
                    A.GATE.release(ticket)
                    ticket = None
            j["stage"] = "curve"
            c = A.get_curve(core, rt, a["path"], a["cyl"], a["engine"], a["rpm_max"], a["octave"], a["method"],
                            a["idle_hint"])
            j["stage"] = "score"
            x = load_pm1(a["path"])
            res = {**score_recording(x, c, a["cyl"], a["engine"], a["rpm_max"], rt, ingame, rc), "method": a["method"]}
            del x
            remember(key, res)
            j["result"], j["stage"], j["state"] = res, "done", "done"
        except Exception as e:
            j["error"], j["state"] = f"{type(e).__name__}: {e}", "error"
        finally:
            if ticket is not None:
                A.GATE.release(ticket)
            j["t1"] = time.time()

    def start_job(a, key):
        with lock:
            jid = jobs_by_key.get(key)
            j = jobs.get(jid) if jid else None
            if j and j["state"] in ("running", "done"):
                return j
            done = scores.get(key)
            # oude taken opruimen: alleen afgeronde, de nieuwste 16 blijven
            for old_id in [i for i, o in jobs.items() if o["state"] != "running"][:-15]:
                if jobs_by_key.get(jobs[old_id]["key"]) == old_id:
                    jobs_by_key.pop(jobs[old_id]["key"], None)
                jobs.pop(old_id, None)
            j = {"id": secrets.token_hex(6), "key": key, "state": "running", "stage": "load", "pct": 0.0,
                 "t0": time.time(), "spans": SPANS_FULL}
            jobs[j["id"]] = j
            jobs_by_key[key] = j["id"]
        if done is not None:
            j.update(result=done, stage="done", state="done", t1=time.time())
            return j
        dur = wav_duration(a["path"])
        cs = A.curve_state(A.curve_key(a["path"], a["cyl"], a["engine"], a["rpm_max"], a["octave"], a["method"],
                                       a["idle_hint"]))
        if (dur is None or dur >= QUICK_MIN_S) and not (cs and cs["state"] == "done"):  # (module-constante)
            j["spans"] = SPANS_QUICK
            # meteen in de geheugenrij (vóór de curve die de pagina daarna vraagt): eerst de snelle score
            j["ticket"] = A.GATE.enqueue(A.analysis_mb(a["path"], quick=True))
        threading.Thread(target=run_job, args=(j, a, key), daemon=True, name="recsearch-score").start()
        return j

    @app.post("/api/recsearch/score")
    def rs_score(body: dict):
        try:
            a, key = score_args(body)
            if body.get("async"):
                return job_status(start_job(a, key))
            if key in scores:
                return scores[key]
            res = full_score(a)
            remember(key, res)
            return res
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(400, f"score mislukt ({type(e).__name__}): {e}")

    @app.get("/api/recsearch/score/status")
    def rs_score_status(job: str = ""):
        j = jobs.get(str(job))
        if not j:
            raise HTTPException(404, "score-taak niet gevonden (server herstart?): bereken de score opnieuw")
        return job_status(j)
