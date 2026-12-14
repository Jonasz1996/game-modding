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
                  hoog bereik aanvullen). 1.16: YouTube-opnames gaan eerst door dezelfde model-/tuningcontrole als bij
                  zoeken (ander model of getuned valt af; variant/aftermarket alleen als niets anders overblijft).
                  Met research=true ("Opnieuw zoeken + herbouwen") wordt er wel opnieuw gezocht. Beide maken een nieuwe
                  versie onder de bewaarde build, met de wens van de oorspronkelijke audiomod, en installeren niets.
Installeren doet de gebruiker zelf in FH6 Audio → Installeren (met back-up, game dicht).

Ronde 9 (13 auto's gebouwd en in-game beluisterd):
  - motortype-check (1.1): uitvoeringen van dezelfde modellijn (Skyline GT-R tegen GT-T/RB25, WRX STI tegen WRX,
    Mustang GT tegen EcoBoost/Dark Horse/GT350 ...) en motorcodes (RB26 tegen RB25, 2JZ-GTE tegen 2JZ-GE) in de titel
    zwaar afgestraft; de AI zegt per video of het dezelfde motor is. Wat toch gebruikt wordt, staat als waarschuwing
    in het resultaat en de samenvatting.
  - aftermarket (1.2): bij een gewone of 'origineel'-wens is een aftermarket-uitlaat (Akrapovic, race exhaust ...)
    alleen het laatste redmiddel (ook bij cold start en het aanvullen) en wordt altijd vermeld; bij 'rauw/luid' mag het.
  - hoog bereik (1.3/1.12C): vergelijkt de bruikbare cycli (niet het rpm-einde van het knipsel) met MaxRPM van de
    game-bank van de auto (of de begrenzer volgens de AI) en toont "Acc tot X van Y rpm".
  - dec_fill (1.12D): dekt gas los te weinig toerental, dan zoekt ModLab "<auto> downshift" / "lift off overrun".
  - cold start (1.5): eerst het stuk direct na de startpiek; idle_rpm = toerental waarop de game de idle afspeelt.
  - race (1.10/1.16): 'auto' = Race krijgt het eigen geluid als daar het originele (versleutelde) gamegeluid of
    dezelfde bank als Stock zit; een eigen Race-bank (BMW_M3_21R_Eng) of een racebank in mediapc (RST) blijft, per
    kanaal (uitlaat, motor, inlaat). 'yes' vervangt ook die. Het resultaat toont welke upgrades het eigen geluid hebben.
  - noise_cut (1.14): ruis per toerentalbereik (banden van een achtste octaaf, gelijkenis met de buurcyclus zoals de
    build meet); een ruisige rand van een Acc/Dec-stuk (Hellcat-onboard boven ~4900 rpm) gaat eruit, het hoge bereik
    vult daarna aan. Idle: kandidaten en loops zonder spraak eerst; idle-rpm op de halve schaal (488 Pista: 488 in
    plaats van 976) wordt rechtgezet met MinRPM van de game-bank of het stationaire bereik van het motortype. Gas los
    met minder dan DEC_MIN_CYCLES bruikbare cycli zoekt zelf extra (ook "<auto> revving").
"""
from __future__ import annotations

import asyncio
import json
import re
import threading
import time
import uuid

from fastapi import HTTPException, Request

from plugins import fh6_owncopy as OC

ID = "fh6_autoaudio"
NAME = "Automatische audiomod"
OPS = []

MAX_VIDEOS = 3
AI_BUSY_WAIT = 90        # s wachten als de GPU van de AI-server bezet is (model van een andere dienst), eerste keer
AI_BUSY_WAIT_AGAIN = 15  # daarna per AI-stap
MIN_DUR, MAX_DUR = 60, 15 * 60      # langer: de opnamescore heeft dan te veel RAM nodig (een server met 4 GB)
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
HIGH_MARGIN = 200       # ronde 9: haalt Acc het doel (MaxRPM/begrenzer) tot op zoveel rpm, dan niet aanvullen
DEC_GAP = 400           # een Dec-aanvulstuk reikt minstens zoveel rpm verder (boven of onder) dan wat Dec al dekt
DEC_HIGH_MARGIN = 1000  # Dec moet tot zo dicht bij het doel reiken ...
DEC_MIN_SPAN = 2000     # ... en minstens zoveel rpm dekken, anders aanvullen
DEC_MAX = 2
IDLE_GAIN = 4.0
# Ronde 9 (1.14): ruis en spraak per toerentalbereik (Hellcat: onboard boven ~5000 rpm ruisig, spraak in de idle)
NOISE_TRIM_RPM = 300    # ruisige rand van een Acc/Dec-stuk wegknippen als die minstens zoveel rpm beslaat
IDLE_TALK_MAX = 0.2     # idle-stuk/-loop met meer spraak (aandeel vensters) alleen als er niets stillers is
DEC_MIN_CYCLES = 60     # gas los moet samen minstens zoveel bruikbare cycli hebben, anders zelf aanvullen
IDLE_RANGE = {"petrol": (500, 1300), "diesel": (450, 1000), "highrev": (700, 1800)}  # zoals rpmtrack.ENGINE_TYPES
FX_SLOTS = ("Turbo", "SuperCSC", "SuperDSC", "TurboBOV", "Backfire")   # 1.11: getoond met een link naar Geluid per auto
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
# ronde 9 (1.2): als woorden (met grenzen), zodat 'ipe' niet in 'pipe' zit en 'corsa' (Opel) niet meetelt
AFTERMARKET_RE = re.compile(
    r"\b(?:taitec|akrapovi[cč]|armytrix|fi[\s-]?exhaust|capristo|milltek|remus|tomei|hks|apexi|a'pexi|fujitsubo|"
    r"invidia|borla|magnaflow|cat[\s-]?back|muffler[\s-]?delete|downpipes?|resonator[\s-]?delete|ipe|innotech|"
    r"eisenmann|supersprint|race[\s-]?exhaust|racing[\s-]?exhaust|straight[\s-]?pipe[sd]?|x[\s-]?pipe|h[\s-]?pipe|"
    r"titanium[\s-]?exhaust|custom[\s-]?exhaust|aftermarket|kline|novitec|larini|quicksilver[\s-]?exhaust|"
    r"tubi[\s-]?style|scorpion[\s-]?exhaust|gintani|awe[\s-]?(?:tuning|exhaust)|corsa[\s-]?(?:exhaust|performance)|"
    r"flowmaster|kooks|long[\s-]?tubes?|headers|cammed|decat|de[\s-]?cat|catless|valved[\s-]?exhaust|"
    r"ryft|frequency[\s-]?intelligent|soul[\s-]?performance|maxton|hamann|mansory)\b")
RAW_WISH = ("aftermarket", "getuned", "tuned", "straight", "race exhaust", "akrapovi", "sportuitlaat")
EXHAUST_BAD = ("straight pipe", "straightpipe", "decat")   # BAD_WORDS die alleen over de uitlaat gaan


def aftermarket_hits(title):
    """Aftermarket-uitlaatwoorden in een titel ('Huracan Akrapovic' -> ['akrapovic'])."""
    return list(dict.fromkeys(m.group(0).lower() for m in AFTERMARKET_RE.finditer((title or "").lower())))


def stock_wanted(wish):
    """Ronde 9 (1.2): origineel klinken is de standaard; alleen een wens als 'rauw', 'luid', 'spektakel' of
    'aftermarket' laat een aftermarket-uitlaat gewoon meedoen."""
    w = (wish or "").lower()
    return not (wants_spectacle(w) or any(x in w for x in RAW_WISH))


# Ronde 9 (1.1): uitvoeringen van dezelfde modellijn. Per familie (regex op de autonaam): (uitvoering, regex op een
# titel, motor). Een titel die alleen een ANDERE uitvoering noemt, is waarschijnlijk een andere auto: zwaar afgestraft
# als de motor verschilt (R34 GT-T met RB25 bij een GT-R), licht als alleen de uitlaat/afstelling verschilt
# (Huracán Performante bij een gewone Huracán). '~' = optionele spatie of streepje. Derde veld: standaard-uitvoering
# als de autonaam er geen noemt (alleen waar dat eenduidig is).
TRIM_FAMILIES = [
    (r"\bskyline\b|\bbc?nr3[234]\b|\b[eh]r3[234]\b", [
        ("GT-R", r"\bgt~r(?![a-z])|\bbc?nr3[234]\b|\brb26|\bv~spec\b|\bm~spec\b|\bn[uü]r\b", "RB26"),
        ("GT-T/GTS", r"\bgt~t(?![a-z])|\bgts(?:~t|~4|~25t?)?(?![a-z])|\b25~?gt\b|\brb2[05]|\b[eh]r3[234]\b|\becr33\b", "RB25"),
    ], None),
    (r"\bimpreza\b|\bwrx\b|\bsti\b", [
        ("WRX STI", r"\bsti\b|\bej257\b|\bej207\b|\bspec~c\b|\b22b\b", "EJ257"),
        ("WRX", r"\bwrx\b(?!~sti)|\bfa2[04]", "FA20"),
        ("Impreza", r"\b2\.[05]i\b|\bimpreza~(?:rs|sport|premium)\b", "FB"),
    ], None),
    (r"\bmustang\b", [
        ("GT", r"\bgt\b(?!~(?:350|500)\b)|\bcoyote\b|\b5\.0\b|\bbullitt\b|\bmach~1\b|\bcalifornia~special\b", "Coyote"),
        ("Dark Horse", r"\bdark~horse\b", "Coyote DH"),
        ("EcoBoost", r"\becoboost\b|\b2\.3l?\b", "EcoBoost"),
        ("V6", r"\bv6\b|\b3\.[78]l?\b", "V6"),
        ("GT350", r"\bgt~350|\bvoodoo\b", "Voodoo"),
        ("GT500", r"\bgt~500|\bpredator\b", "Predator"),
        ("Boss 302", r"\bboss~302\b", "Road Runner"),
        ("Mach-E", r"\bmach~e\b", "EV"),
    ], None),
    (r"\b911\b|\b99[12]\b|\b99[67]\b|\bcarrera\b(?!~gt\b)", [
        ("Turbo", r"\bturbo~s\b|\b(?:911|99[1-7](?:\.2)?)~turbo\b", "Turbo"),
        ("GT3", r"\bgt3(?:~?rs|~touring)?\b", "GT3"),
        ("GT2", r"\bgt2(?:~?rs)?\b", "GT2"),
        ("Carrera", r"\bcarrera(?!~gt\b)(?:~[24]?s|~4|~gts|~t)?\b|\btarga\b|\b911~(?:s|4s|gts|t)\b", "Carrera"),
    ], None),
    (r"\bcorvette\b|\bstingray\b|\bz06\b|\bzr~?1\b", [
        ("Stingray", r"\bstingray\b|\blt[12]\b|\bz51\b|\bgrand~sport\b", "LT"),
        ("Z06", r"\bz06\b|\blt[46]\b|\bls7\b", "Z06"),
        ("ZR1", r"\bzr~?1\b|\blt5\b|\bls9\b", "ZR1"),
        ("E-Ray", r"\be~ray\b", "LT hybride"),
    ], None),
    (r"\bhurac[aá]n\b", [
        ("Huracán", r"\blp~?6[14]0(?:~?[24])?\b|\blp~?580(?:~?2)?\b|\bevo\b|\bhurac[aá]n~(?:coupe|spyder)\b", "V10"),
        ("Performante", r"\bperformante\b", "V10"),
        ("STO", r"\bsto\b", "V10"),
        ("Tecnica", r"\btecnica\b", "V10"),
        ("Sterrato", r"\bsterrato\b", "V10"),
    ], "Huracán"),
    (r"\br8\b", [
        ("V10", r"\bv10\b|\b5\.2\b|\bplus\b|\bperformance\b", "V10"),
        ("V8", r"\bv8\b|\b4\.2\b", "V8"),
        ("e-tron", r"\be~tron\b", "EV"),
    ], None),
    (r"\bvantage\b", [
        ("V8", r"\bv8\b|\b4\.[037]\b|\bamg\b", "V8"),
        ("V12", r"\bv12\b|\b5\.9\b|\b6\.0\b|\b5\.2\b", "V12"),
    ], "V8"),
    (r"\bmclaren\b", [
        ("600LT", r"\b600~?lt\b", "M838TE"), ("570S/GT", r"\b570~?(?:s|gt)\b|\b540~?c\b", "M838TE"),
        ("620R", r"\b620~?r\b", "M838TE"), ("720S", r"\b720~?s\b", "M840T"), ("750S", r"\b750~?s\b", "M840T"),
        ("765LT", r"\b765~?lt\b", "M840T"), ("Senna", r"\bsenna\b", "M840TR"), ("Elva", r"\belva\b", "M840T"),
        ("650S", r"\b650~?s\b", "M838T"), ("675LT", r"\b675~?lt\b", "M838T"), ("12C", r"\b(?:mp4~?)?12~?c\b", "M838T"),
        ("P1", r"\bp1\b", "M838TQ"), ("Artura", r"\bartura\b", "M630"), ("F1", r"\bmclaren~f1\b|\bf1~lm\b", "S70"),
        ("Speedtail", r"\bspeedtail\b", "M840T"), ("GT", r"\bmclaren~gt\b", "M840TE"),
    ], None),
    (r"\bchallenger\b|\bcharger\b", [
        ("Hellcat", r"\bhellcat\b|\bredeye\b|\bdemon\b|\bjailbreak\b|\b6\.2\b|\bsupercharged\b", "6.2 SC"),
        ("Scat Pack/392", r"\bscat~pack\b|\b392\b|\b6\.4\b|\bsrt~?8\b|\bshaker\b", "6.4"),
        ("R/T", r"\br/t\b|\b5\.7\b", "5.7"),
        ("V6", r"\bsxt\b|\bv6\b|\b3\.6\b|\bpentastar\b", "V6"),
    ], None),
    (r"\bsupra\b", [
        ("RZ (2JZ-GTE)", r"\b2jz~gte\b|\btwin~turbo\b|\brz\b|\bgte\b", "2JZ-GTE"),
        ("SZ (2JZ-GE)", r"\b2jz~ge\b|\bsz(?:~r)?\b|\bnon~turbo\b|\bnaturally~aspirated\b", "2JZ-GE"),
    ], None),
    (r"\bm3\b|\b3~series\b|\b3er\b", [
        ("M3", r"\bm3\b|\bs5[0458]\b|\bs65\b|\bs14\b", "M"),
        ("3 Series", r"\b(?:m?3[1-4]\d[id]|33[05]i|330e)\b|\bb5[78]\b|\bb4[68]\b|\bn5[245]\b|\bn20\b", "B"),
    ], None),
    (r"\bm4\b|\b4~series\b", [
        ("M4", r"\bm4\b|\bs5[58]\b", "M"),
        ("4 Series", r"\b(?:m?4[2-4]0[id]|435i)\b|\bb5[78]\b|\bb4[68]\b", "B"),
    ], None),
    (r"\bm5\b|\b5~series\b", [
        ("M5", r"\bm5\b|\bs6[238]\b|\bs85\b|\bs38\b", "M"),
        ("5 Series", r"\b(?:m?5[2-5]0[id]|535i|550i)\b", "B"),
    ], None),
    (r"\bc~?63\b|\bc~?43\b|\bc~?class\b", [
        ("C63", r"\bc~?63s?\b|\bm177\b|\bm156\b|\bblack~series\b", "V8"),
        ("C43/C450", r"\bc~?4[35]0?\b", "V6"),
        ("C200/C300", r"\bc~?(?:180|200|220|250|300)d?\b", "I4"),
    ], None),
    (r"\bamg~gt\b", [
        ("AMG GT (V8)", r"\bamg~gt(?:~[rsc]|~black~series|~pro)?\b(?!~(?:43|53|63)\b)|\bm178\b", "M178"),
        ("AMG GT 43/53", r"\bgt~?(?:43|53)\b", "I6"),
        ("AMG GT 63", r"\bgt~?63s?\b", "M177"),
    ], None),
    (r"\bgolf\b", [
        ("Golf R", r"\bgolf~r\b(?!~?(?:32|line))", "EA888"),
        ("R32", r"\br32\b|\bvr6\b", "VR6"),
        ("GTI", r"\bgti\b|\bclubsport\b|\btcr\b", "GTI"),
        ("GTD/TDI", r"\bgtd\b|\btdi\b", "TDI"),
    ], None),
    (r"\bcivic\b", [
        ("Type R", r"\btype~r\b|\bfk[28]\b|\bfl5\b|\bek9\b|\bep3\b|\bfn2\b|\bk20c1\b", "Type R"),
        ("Si", r"\bsi\b|\bk20c2\b", "Si"),
    ], None),
    (r"\bfocus\b", [
        ("RS", r"\bfocus~rs\b|\brs\b", "RS"),
        ("ST", r"\bfocus~st\b|\bst\b", "ST"),
    ], None),
    (r"\b458\b", [("458 Italia/Spider", r"\bitalia\b|\b458~spider\b", "F136"), ("458 Speciale", r"\bspeciale\b", "F136")],
     "458 Italia/Spider"),
    (r"\b488\b", [("488 GTB/Spider", r"\bgtb\b|\b488~spider\b", "F154"), ("488 Pista", r"\bpista\b", "F154")],
     "488 GTB/Spider"),
    (r"\b812\b", [("812 Superfast/GTS", r"\bsuperfast\b|\b812~gts\b", "F140"),
                   ("812 Competizione", r"\bcompetizione\b", "F140")], "812 Superfast/GTS"),
] + [(rf"\baudi\b.*\br?s~?{n}\b|\br?s~?{n}\b.*\baudi\b", [
        (f"RS{n}", rf"\brs~?{n}\b", f"RS{n}"), (f"S{n}", rf"\bs~?{n}\b", f"S{n}")], None) for n in range(3, 9)]


def _trx(p):
    return re.compile(p.replace("~", r"[\s-]?"))


TRIMS = [(_trx(f), [(n, _trx(r), m) for n, r, m in mem], d) for f, mem, d in TRIM_FAMILIES]
# motorcodes van dezelfde reeks: andere code in de titel (en de eigen niet) = andere motor (RB25 bij RB26)
ENGINE_CODES = [
    ("RB", re.compile(r"\brb~?(2[056])(?:dett|det|de|e)?\b".replace("~", r"[\s-]?")), lambda m: m.group(1)),
    ("JZ", re.compile(r"\b([12])jz[\s-]?(gte|ge)\b"), lambda m: m.group(1) + m.group(2)),
    ("SR", re.compile(r"\bsr(20|18)(det|de|ve)?\b"), lambda m: m.group(1) + (m.group(2) or "")),
    ("VQ", re.compile(r"\bvq(3[57])(vhr|hr|de)?\b"), lambda m: m.group(1)),
    ("GM-LT", re.compile(r"\blt([1-6])\b"), lambda m: m.group(1)),
    ("GM-LS", re.compile(r"\bls([1-79]|a|x)\b"), lambda m: m.group(1)),
    ("BMW", re.compile(r"\b([sbn])(5[0-8]|6[2358]|8[5]|14|4[68]|20|26)\b"), lambda m: m.group(1) + m.group(2)),
    ("MB", re.compile(r"\bm(1[5-9]\d|2[0-9]\d)\b"), lambda m: m.group(1)),
    ("Honda-K", re.compile(r"\bk(20|24)(a|c|z)?\d?\b"), lambda m: m.group(1)),
    ("4G6", re.compile(r"\b4g(63|64)t?\b"), lambda m: m.group(1)),
]


def _norm(t):
    return re.sub(r"\s+", " ", re.sub(r"[‐–—_]", "-", str(t or "").lower()))


def version_en(s):
    return (s or "").replace(" i.p.v. ", " instead of ").replace(
        "andere motor of uitvoering volgens de AI", "another engine or version according to the AI")


def engine_codes(text):
    """Motorcodes in een tekst: {(reeks, sleutel): zoals geschreven}, bv. {('RB', '26'): 'RB26DETT'}."""
    t = _norm(text)
    out = {}
    for fam, rx, key in ENGINE_CODES:
        for m in rx.finditer(t):
            out.setdefault((fam, key(m)), m.group(0).upper())
    return out


def trim_context(name, model="", wish="", engine=""):
    """Welke uitvoering de auto is: familie + uitvoering uit (eerst) de wens, dan het AI-model, dan de autonaam; plus
    de motorcodes. None als niets bekend is (dan geen controle)."""
    fam = None
    whole = _norm(" ".join([name or "", model or ""]))
    for frx, members, default in TRIMS:
        if frx.search(whole):
            fam = (members, default)
            break
    target = None
    if fam:
        members, default = fam
        for src in (wish, model, name):
            hit = [m for m in members if m[1].search(_norm(src))]
            if hit:
                target = hit[0]
                break
        if target is None and default:
            target = next((m for m in members if m[0] == default), None)
    codes = engine_codes(" ".join([engine or "", wish or "", model or "", name or ""]))
    if not target and not codes:
        return None
    return {"members": fam[0] if fam and target else [], "target": target, "codes": codes,
            "label": (target[0] if target else "") + (" · " if target and codes else "")
            + " ".join(sorted(set(codes.values())))}


def trim_conflict(title, ctx):
    """(straf, uitleg) voor een titel die een andere uitvoering of motor noemt dan de auto. (0, None) als het klopt
    of de titel er niets over zegt."""
    if not ctx:
        return 0.0, None
    t = _norm(title)
    tgt = ctx.get("target")
    if tgt:
        named = [m for m in ctx["members"] if m[1].search(t)]
        if named and not any(m[0] == tgt[0] for m in named):
            other = named[0]
            heavy = other[2] != tgt[2]
            return (6.0 if heavy else 2.5), f"{other[0]} i.p.v. {tgt[0]}"
    mine = ctx.get("codes") or {}
    if mine:
        tc = engine_codes(t)
        fams = {f for f, _ in mine}
        clash = sorted(c for c in tc if c[0] in fams and c not in mine)
        if clash and not (set(tc) & set(mine)):
            want = [v for k, v in sorted(mine.items()) if k[0] == clash[0][0]]
            return 6.0, f"{tc[clash[0]]} i.p.v. {'/'.join(want)}"
    return 0.0, None


# ---------------------------------------------------------------------------------------------------------------------
# Ronde 9 (1.13): modelcheck. Alleen het merk controleren was te weinig: voor de F40 kwamen opnames van een Testarossa
# en bij het aanvullen een getunede F40 (927 pk) en een 488 Pista. Per titel nu een oordeel:
#   'ok'           juiste modellijn (en generatie, uitvoering), niet getuned
#   'aftermarket'  juiste auto met een aftermarket-uitlaat terwijl origineel gewenst is (1.2)
#   'variant'      andere generatie/uitvoering/verwant model, of mogelijk getuned: alleen als fallback, met melding
#   'weg'          ander model of getuned: nooit gebruiken (Acc, Dec, cold start, aanvullingen)
TUNED_RE = re.compile((
    r"\b(?:tuned|tuning|getuned|chip~?tun(?:ed|ing)|remap(?:ped)?|ecu~tuned?|stage~?[1-4]\+?|turbo~kit|big~turbo|"
    r"single~turbo|turbo~upgrade|upgraded~turbos?|hybrid~turbos?|swap(?:ped)?|built~(?:motor|engine)|"
    r"forged~(?:internals|engine)|stroker|itbs?|individual~throttle~bodies|e85|flex~fuel|anti~?lag|2~?step|two~step|"
    r"nitrous|procharg(?:ed|er)|supercharger~kit|cammed|modified|modded)\b").replace("~", r"[\s-]?"))
HP_RE = re.compile(r"\b(\d{3,4})[\s-]?(hp|whp|bhp|ps|pk|cv|kw)\b")
TUNED_WISH = ("tuned", "getuned", "tuning", "stage")
PREFIX_WORDS = {"amg", "srt", "gr", "trd", "nismo", "jcw", "svt", "new", "the"}
GENERIC_WORDS = {"gt", "gts", "gtr", "gti", "gte", "gtb", "gt2", "gt3", "gt4", "rs", "type", "one", "sport", "sports",
                 "coupe", "spider", "spyder", "roadster", "cabrio", "cabriolet", "convertible", "sedan", "wagon",
                 "touring", "turbo", "racing", "race", "special", "edition", "series", "classic", "super", "grand",
                 "le", "de", "la", "el", "v6", "v8", "v10", "v12", "hybrid", "competition", "performance", "limited",
                 "street", "track", "pro", "plus"}
# Modellijnen met generaties: (sleutel, merken, regex op autonaam/model, eigen naam in een titel, andere namen voor
# dezelfde lijn, verwante modellen (= variant), generaties (naam, regex in een titel, bouwjaar van/tot, motor)).
# Een andere generatie in de titel = variant: zwaar als de motor verschilt (Supra A90/B58 bij een A80/2JZ).
LINES = [
    ("skyline", ("nissan",), r"\bskyline\b", r"\bskyline\b",
     r"\b(?:bc?n|[eh]c?)?r3[234]\b|\bhakosuka\b|\bkenmeri\b|\bgt~r\b|\brb2[056]", (), [
         ("C10 Hakosuka", r"\bhakosuka\b|\bkpgc10\b", 1968, 1972, "S20"),
         ("C110 Kenmeri", r"\bkenmeri\b|\bkpgc110\b", 1972, 1977, "S20"),
         ("R32", r"\b(?:bc?n|[eh]c?)?r32\b", 1989, 1994, "RB"),
         ("R33", r"\b(?:bc?n|[eh]c?)?r33\b", 1993, 1998, "RB"),
         ("R34", r"\b(?:bc?n|[eh]c?)?r34\b", 1998, 2002, "RB"),
         ("R35", r"\br35\b|\bvr38", 2007, 2030, "VR38")]),
    ("gtr", ("nissan",), r"\bgt~?r\b", r"\bgt~?r\b", r"\br35\b|\bvr38", (("Skyline", r"\bskyline\b"),), [
        ("R35", r"\br35\b|\bvr38", 2007, 2030, "VR38"),
        ("R32-R34", r"\b(?:bc?n|[eh]c?)?r3[234]\b|\brb26", 1989, 2002, "RB26")]),
    ("supra", ("toyota",), r"\bsupra\b", r"\bsupra\b", r"\ba[789]0\b|\bjza80\b|\b2jz", (), [
        ("A70 (MK3)", r"\bm?a70\b|\bmk~?(?:3|iii)\b|\b7m~?gte?\b", 1986, 1992, "7M"),
        ("A80 (MK4)", r"\ba80\b|\bjza80\b|\bmk~?(?:4|iv)\b|\b2jz", 1993, 2002, "2JZ"),
        ("A90 (MK5)", r"\ba9[01]\b|\bmk~?(?:5|v)\b|\bgr~?supra\b|\bb58\b", 2019, 2030, "B58")]),
    ("911", ("porsche",), r"\b911\b|\b99[1-7]\b|\b930\b|\b964\b|\bcarrera\b(?!~gt\b)", r"\b911\b",
     r"\b(?:930|964|993|996|997|991|992)(?:\.[12])?\b|\bcarrera\b(?!~gt\b)", (), [
         ("930", r"\b930\b", 1975, 1989, "luchtgekoeld"), ("964", r"\b964\b", 1989, 1994, "luchtgekoeld"),
         ("993", r"\b993\b", 1994, 1998, "luchtgekoeld"), ("996", r"\b996(?:\.[12])?\b", 1998, 2005, "M96"),
         ("997", r"\b997(?:\.[12])?\b", 2004, 2012, "M96"), ("991", r"\b991(?:\.[12])?\b", 2011, 2019, "9A"),
         ("992", r"\b992(?:\.[12])?\b", 2019, 2030, "9A")]),
    ("corvette", ("chevrolet",), r"\bcorvette\b|\bstingray\b|\bz06\b|\bzr~?1\b", r"\bcorvette\b",
     r"\bvette\b|\bstingray\b|\bz06\b|\bzr~?1\b|\bc[1-8]\b|\bgrand~sport\b", (), [
         ("C1", r"\bc1\b", 1953, 1962, "C1-C3"), ("C2", r"\bc2\b", 1963, 1967, "C1-C3"), ("C3", r"\bc3\b", 1968, 1982, "C1-C3"),
         ("C4", r"\bc4\b", 1984, 1996, "C4"), ("C5", r"\bc5\b|\bls[16]\b", 1997, 2004, "LS"),
         ("C6", r"\bc6\b|\bls[237]\b", 2005, 2013, "LS"), ("C7", r"\bc7\b|\blt[14]\b", 2014, 2019, "LT"),
         ("C8", r"\bc8\b|\blt[26]\b", 2020, 2030, "LT")]),
    ("m3", ("bmw",), r"\bm3\b", r"\bm3\b", r"(?!)", (("M4", r"\bm4\b"),), [
        ("E30", r"\be30\b|\bs14\b", 1986, 1991, "S14"), ("E36", r"\be36\b|\bs5[02]\b", 1992, 1999, "S50"),
        ("E46", r"\be46\b|\bs54\b", 2000, 2006, "S54"), ("E9x", r"\be9[023]\b|\bs65\b", 2007, 2013, "S65"),
        ("F80", r"\bf80\b|\bs55\b", 2014, 2018, "S55"), ("G80", r"\bg8[01]\b|\bs58\b", 2021, 2030, "S58")]),
    ("m4", ("bmw",), r"\bm4\b", r"\bm4\b", r"(?!)", (("M3", r"\bm3\b"),), [
        ("F82", r"\bf8[23]\b|\bs55\b", 2014, 2020, "S55"), ("G82", r"\bg8[23]\b|\bs58\b", 2021, 2030, "S58")]),
    ("m5", ("bmw",), r"\bm5\b", r"\bm5\b", r"(?!)", (), [
        ("E28", r"\be28\b", 1985, 1988, "S38"), ("E34", r"\be34\b|\bs38\b", 1988, 1995, "S38"),
        ("E39", r"\be39\b|\bs62\b", 1998, 2003, "S62"), ("E60", r"\be6[01]\b|\bs85\b", 2005, 2010, "S85"),
        ("F10", r"\bf10\b", 2011, 2016, "S63"), ("F90", r"\bf90\b", 2017, 2024, "S63"),
        ("G90", r"\bg9[09]\b|\bs68\b", 2024, 2030, "S68")]),
    ("mustang", ("ford",), r"\bmustang\b", r"\bmustang\b", r"\bs[56]50\b|\bs197\b|\bfox~?body\b|\bsn95\b", (), [
        ("Fox body", r"\bfox~?body\b", 1979, 1993, "5.0 OHV"), ("SN95", r"\bsn95\b|\bnew~edge\b", 1994, 2004, "4.6"),
        ("S197", r"\bs197\b", 2005, 2014, "S197"), ("S550", r"\bs550\b", 2015, 2023, "Coyote"),
        ("S650", r"\bs650\b", 2024, 2030, "Coyote")]),
    ("civic", ("honda",), r"\bcivic\b", r"\bcivic\b", r"\bek9\b|\bep3\b|\bfd2\b|\bfn2\b|\bfk[28]\b|\bfl5\b", (), [
        ("EK9", r"\bek9\b", 1997, 2000, "B16"), ("EP3", r"\bep3\b", 2001, 2005, "K20A"),
        ("FD2", r"\bfd2\b", 2007, 2010, "K20A"), ("FN2", r"\bfn2\b", 2007, 2011, "K20A"),
        ("FK2", r"\bfk2\b", 2015, 2017, "K20C1"), ("FK8", r"\bfk8\b", 2017, 2021, "K20C1"),
        ("FL5", r"\bfl5\b", 2022, 2030, "K20C1")]),
    ("golf", ("volkswagen",), r"\bgolf\b", r"\bgolf\b", r"(?!)", (), [
        ("Mk1", r"\bmk~?(?:1|i)\b", 1974, 1983, "EA827"), ("Mk2", r"\bmk~?(?:2|ii)\b", 1984, 1991, "EA827"),
        ("Mk3", r"\bmk~?(?:3|iii)\b", 1992, 1997, "Mk3"), ("Mk4", r"\bmk~?(?:4|iv)\b", 1998, 2004, "Mk4"),
        ("Mk5", r"\bmk~?(?:5|v)\b", 2004, 2008, "Mk5"), ("Mk6", r"\bmk~?(?:6|vi)\b", 2009, 2012, "EA888"),
        ("Mk7", r"\bmk~?(?:7|vii)(?:\.5)?\b", 2013, 2019, "EA888"), ("Mk8", r"\bmk~?(?:8|viii)(?:\.5)?\b", 2020, 2030, "EA888")]),
    ("impreza", ("subaru",), r"\bimpreza\b|\bwrx\b|\bsti\b", r"\bimpreza\b|\bwrx\b|\bsti\b", r"\bgc8\b|\b22b\b", (), [
        ("GC8", r"\bgc8\b|\b22b\b|\bgf8\b", 1992, 2000, "EJ20"),
        ("GD", r"\bgd[ab]\b|\b(?:blob|bug|hawk)~?eye\b", 2001, 2007, "EJ25"),
        ("GR/GV", r"\bgr[bf]\b|\bgv[bf]\b", 2008, 2014, "EJ25"), ("VA", r"\bva\b", 2015, 2021, "EJ25"),
        ("VB", r"\bvb\b|\bfa24\b", 2022, 2030, "FA24")]),
    ("rx7", ("mazda",), r"\brx~?7\b", r"\brx~?7\b", r"\bf[cd]3s\b", (), [
        ("SA/FB", r"\bsa22c?\b|\bfb\b", 1978, 1985, "12A"), ("FC", r"\bfc(?:3s)?\b", 1985, 1992, "13B"),
        ("FD", r"\bfd(?:3s)?\b", 1992, 2002, "13B")]),
    ("nsx", ("honda", "acura"), r"\bnsx\b", r"\bnsx\b", r"(?!)", (), [
        ("NA1/NA2", r"\bna[12]\b|\bnsx~?r\b|\bnsx~type~[rs]\b", 1990, 2005, "C30"),
        ("NC1", r"\bnc1\b|\bhybrid\b", 2016, 2022, "hybride V6")]),
    ("lancer", ("mitsubishi",), r"\blancer\b|\bevo(?:lution)?\b", r"\blancer\b|\bevo(?:lution)?\b", r"(?!)", (), [
        ("Evo I-III", r"\bevo(?:lution)?~(?:i{1,3}|[123])\b", 1992, 1995, "4G63"),
        ("Evo IV-IX", r"\bevo(?:lution)?~(?:iv|vi{0,3}|ix|[4-9])\b|\btommi~makinen\b", 1996, 2007, "4G63"),
        ("Evo X", r"\bevo(?:lution)?~(?:x|10)\b|\b4b11", 2007, 2016, "4B11")]),
    ("challenger", ("dodge",), r"\bchallenger\b", r"\bchallenger\b", r"\bhellcat\b|\bredeye\b|\bdemon\b|\bscat~pack\b",
     (("Charger", r"\bcharger\b"), ("Durango", r"\bdurango\b"), ("Trackhawk", r"\btrackhawk\b")), []),
    ("charger", ("dodge",), r"\bcharger\b", r"\bcharger\b", r"\bhellcat\b|\bredeye\b|\bscat~pack\b",
     (("Challenger", r"\bchallenger\b"), ("Durango", r"\bdurango\b"), ("Trackhawk", r"\btrackhawk\b")), []),
    ("86", ("toyota", "subaru", "scion"), r"\b(?:gt|gr)?~?86\b|\bbrz\b|\bfr~?s\b", r"\b(?:gt|gr)?~?86\b|\bbrz\b|\bfr~?s\b",
     r"(?!)", (), [
         ("ZN6/ZC6", r"\bzn6\b|\bzc6\b|\bgt~?86\b|\bfa20\b", 2012, 2020, "FA20"),
         ("ZN8/ZD8", r"\bzn8\b|\bzd8\b|\bgr~?86\b|\bfa24\b", 2021, 2030, "FA24")]),
]
LINES_RX = [(k, mk, _trx(n), _trx(o), _trx(a), [(lab, _trx(r)) for lab, r in rel],
             [(g, _trx(r), y0, y1, m) for g, r, y0, y1, m in gens]) for k, mk, n, o, a, rel, gens in LINES]


def _fold(t):
    """Kleine letters zonder accenten (Huracán = Huracan), streepjes gelijkgetrokken."""
    import unicodedata
    t = unicodedata.normalize("NFKD", str(t or ""))
    return _norm("".join(c for c in t if not unicodedata.combining(c)))


def _toks(t):
    return re.findall(r"[a-z0-9]+", _fold(t))


def _grams(t):
    """Woorden en aaneengeschreven paren/drietallen ('NSX-R' -> 'nsxr', 'GT R' -> 'gtr')."""
    w = _toks(t)
    return {"".join(w[i:i + n]) for n in (1, 2, 3) for i in range(len(w) - n + 1)}


def generic_line(make_words, text):
    """Modellijn zonder tabel: het eerste modelwoord na merk en jaartal ('Ferrari F40 1987' -> 'f40'). Te algemeen
    ('Ford GT', 'AMG ONE') -> samen met merk of voorvoegsel ('fordgt', 'amgone')."""
    mk = [x for w in make_words for x in _toks(w)]
    toks = [x for x in _toks(text) if x not in mk and not re.fullmatch(r"(?:19|20)\d\d", x)]
    pre = ""
    while toks and toks[0] in PREFIX_WORDS:
        pre = toks.pop(0)
    if not toks:
        return pre or None
    w = toks[0]
    if w in GENERIC_WORDS or (len(w) <= 2 and not re.search(r"\d", w)):
        lead = pre or ("".join(_toks(make_words[0])) if make_words else "")
        return lead + w
    return w


def line_label(key, text):
    """'fordgt' -> 'Ford GT', 'f40' -> 'F40': de sleutel zoals hij in de autonaam staat."""
    words = re.findall(r"[A-Za-z0-9]+", text)
    for n in (1, 2, 3):
        for i in range(len(words) - n + 1):
            if "".join(words[i:i + n]).lower() == key:
                return " ".join(words[i:i + n])
    return key.upper()


def car_context(make_words, name, model="", wish="", engine="", year=None, stock_hp=None, trim=None):
    """Alles wat de modelcheck van de auto moet weten: modellijn(en), generatie, uitvoering (trim_context), pk."""
    mk = [x for w in make_words for x in _toks(w)]
    lines, gens_car = [], set()
    srcs = [s for s in (wish, model, name) if s]
    for k, makes, nrx, orx, arx, rel, gens in LINES_RX:
        whole = _fold(" ".join(srcs))
        if not nrx.search(whole) or (makes and not any(m in mk for m in makes)):
            continue
        lines.append({"key": k, "label": k.upper() if len(k) <= 3 or re.search(r"\d", k) else k.capitalize(),
                      "own": orx, "alias": arx, "rel": rel, "gens": gens})
        for src in srcs:
            hit = [g for g in gens if g[1].search(_fold(src))]
            if hit:
                gens_car = {g[0] for g in hit}
                break
        if not gens_car and year:
            by_year = [g for g in gens if g[2] <= year <= g[3]]
            if by_year and (len(by_year) == 1 or len({g[4] for g in by_year}) == 1):
                gens_car = {g[0] for g in by_year}
        break
    if not lines:
        keys = {generic_line(make_words, s) for s in (name, model) if s} - {None}
        wkeys = {generic_line(make_words, " ".join(wish_terms(wish)))} - {None} if wish_terms(wish) else set()
        lines = [{"key": k, "label": line_label(k, " ".join(srcs + make_words)), "generic": True}
                 for k in sorted(keys | wkeys)]
    return {"make": mk, "lines": lines, "gens": gens_car, "year": year, "stock_hp": stock_hp,
            "tuned_ok": any(x in (wish or "").lower() for x in TUNED_WISH),
            "trim": trim if trim is not None else trim_context(name, model, wish, engine)}


def hp_values(t):
    return [float(m.group(1)) * (1.36 if m.group(2) == "kw" else 1.0) for m in HP_RE.finditer(_fold(t))]


def title_check(title, ctx, stock=True):
    """1.13: (oordeel, reden NL, reden EN, straf) voor een titel. Oordelen: zie hierboven."""
    if not ctx:
        return "ok", None, None, 0.0
    t = _fold(title)
    grams = _grams(title)
    # modellijn
    line_ok, rel_hit, gen_line = False, None, None
    for ln in ctx["lines"]:
        if ln.get("generic"):
            if ln["key"] in grams:
                line_ok = True
                break
            continue
        if ln["own"].search(t):
            line_ok, gen_line = True, ln
            break
        rel_hit = next((lab for lab, rx in ln["rel"] if rx.search(t)), None)
        if rel_hit:
            gen_line = ln
            break
        if ln["alias"].search(t) or any(g[1].search(t) for g in ln["gens"]):
            line_ok, gen_line = True, ln
            break
    if ctx["lines"] and not line_ok and not rel_hit:
        want = "/".join(ln["label"] for ln in ctx["lines"])
        return ("weg", f"ander model (geen {want} in de titel)", f"another model (no {want} in the title)", 10.0)
    # getuned
    if not ctx.get("tuned_ok"):
        m = TUNED_RE.search(t)
        if m:
            return "weg", f"getuned ({m.group(0)})", f"tuned ({m.group(0)})", 10.0
        hps = [v for v in hp_values(title)]
        sh = ctx.get("stock_hp")
        if hps and sh and max(hps) > sh * 1.15 + 25:
            return ("weg", f"getuned ({round(max(hps))} pk, fabriek ~{round(sh)} pk)",
                    f"tuned ({round(max(hps))} hp, stock ~{round(sh)} hp)", 10.0)
    out = []   # (straf, nl, en)
    if rel_hit:
        out.append((3.0, f"verwant model ({rel_hit})", f"related model ({rel_hit})"))
    p, why = trim_conflict(title, ctx.get("trim"))
    if why:
        out.append((p, why, version_en(why)))
    if gen_line and ctx.get("gens"):
        named = [g for g in gen_line["gens"] if g[1].search(t)]
        if named and not any(g[0] in ctx["gens"] for g in named):
            mine = [g for g in gen_line["gens"] if g[0] in ctx["gens"]]
            heavy = not any(g[4] == m[4] for g in named for m in mine)
            lab = f"{named[0][0]} i.p.v. {'/'.join(sorted(ctx['gens']))}"
            out.append((6.0 if heavy else 3.0, lab, lab.replace(" i.p.v. ", " instead of ")))
    if not ctx.get("tuned_ok"):
        hps = hp_values(title)
        if hps and not ctx.get("stock_hp") and not re.search(r"\b(?:stock|standaard|serie|original|factory)\b", t):
            out.append((4.0, f"mogelijk getuned ({round(max(hps))} pk in de titel)",
                        f"possibly tuned ({round(max(hps))} hp in the title)"))
    if out:
        return ("variant", "; ".join(o[1] for o in out), "; ".join(o[2] for o in out), sum(o[0] for o in out))
    am = aftermarket_hits(t)
    if am and stock:
        return "aftermarket", f"aftermarket-uitlaat ({', '.join(am)})", f"aftermarket exhaust ({', '.join(am)})", 6.0
    return "ok", None, None, 0.0


def saved_check(r, ctx, stock=True):
    """1.16: title_check voor een bewaarde ruwe opname ("Herbouwen met huidige versie"). Alleen YouTube-opnames: die
    zijn met zoektermen gevonden en kunnen een ander model of een getunede auto zijn. Eigen bestanden, Freesound en
    knipsels heeft de gebruiker zelf gekozen; hun naam zegt meestal niets over het model."""
    kind = str(r.get("kind") or "").lower()
    url = str(r.get("url") or "")
    if kind != "youtube" and "youtu" not in url:
        return "ok", None, None, 0.0
    return title_check(str(r.get("title") or r.get("label") or ""), ctx, stock)


def classify(r, chk):
    """Oordeel van title_check in een zoekresultaat zetten (check, penalty, version/reject in NL en EN)."""
    verdict, nl, en, pen = chk
    r.update(check=verdict, penalty=pen)
    for k in ("version", "version_en", "reject", "reject_en"):
        r.pop(k, None)
    if verdict == "variant":
        r.update(version=nl, version_en=en)
    elif verdict == "weg":
        r.update(reject=nl, reject_en=en)
    return r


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


def split_caps(word):
    """'AMGGTR' -> 'AMG GTR', 'AMGGT' -> 'AMG GT': aan elkaar geschreven bekende hoofdletterwoorden uit een autocode
    splitsen (anders haalt simplify_name het hele woord weg). Onbekende codes (RZHE) blijven zoals ze zijn."""
    known = (KEEP_CAPS | MAKE_CAPS) - {"Z", "M"}
    if not re.fullmatch(r"[A-Z]{4,12}", word) or word in known:
        return word
    best = {0: []}
    for i in range(len(word)):
        if i not in best:
            continue
        for k in range(2, 7):
            piece = word[i:i + k]
            if len(piece) == k and piece in known and (i + k not in best or len(best[i + k]) > len(best[i]) + 1):
                best[i + k] = best[i] + [piece]
    return " ".join(best[len(word)]) if len(word) in best else word


def car_name(code, makes):
    parts = str(code).split("_")
    make = makes.get(parts[0].upper(), parts[0])
    # 'SkylineGTR' -> 'Skyline GTR', 'SRTHellcat' -> 'SRT Hellcat' (ronde 9: uitvoering herkennen), 'LP6104' -> 'LP 6104'
    model = " ".join(re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|(?<=[A-Za-z])(?=\d{3,})", " ", p)
                     for p in parts[1:-1] or parts[1:])
    model = " ".join(split_caps(w) for w in model.split())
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
    if why.get("other_model"):
        nl.append(f"{why['other_model']} van een ander model")
        en.append(f"{why['other_model']} of another model")
    if why.get("tuned"):
        nl.append(f"{why['tuned']} getuned")
        en.append(f"{why['tuned']} tuned")
    if why.get("variant"):
        nl.append(f"{why['variant']} variant(en), aftermarket of mogelijk getuned met een te zwakke titel")
        en.append(f"{why['variant']} variant(s), aftermarket or possibly tuned with too weak a title")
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


def title_score(r, make_words, wish="", year=None, trim=None, stock=None, ctx=None):
    """Trefwoordregels voor een zoekresultaat (0..10). Hoger = beter bruikbaar als motoropname van een stockauto.
    trim: trim_context() van de auto (ronde 9: andere uitvoering/motor zwaar afgestraft). stock: origineel gewenst
    (standaard volgens de wens): een aftermarket-uitlaat kost dan 6 punten, bij 'rauw/luid' niets.
    ctx: car_context() (1.13): dan telt de straf van title_check (ander model/getuned -10, variant, aftermarket)."""
    t = f" {(r.get('title') or '').lower()} "
    ch = (r.get("channel") or "").lower()
    s = 5.0
    if make_words and not any(w in t for w in make_words):
        s -= 4
    stock = stock_wanted(wish) if stock is None else stock
    s += 0.6 * sum(w in t for w in GOOD_WORDS)
    # bij 'rauw/luid' is een andere uitlaat geen bezwaar (1.2): die woorden dan niet als slecht tellen
    s -= 2.0 * sum(w in t for w in BAD_WORDS if stock or w not in EXHAUST_BAD)
    if ctx is not None:
        s -= title_check(t, ctx, stock)[3]   # 1.13: ander model, getuned, variant, aftermarket
    else:
        if aftermarket_hits(t) and stock:
            s -= 6.0                     # aftermarket-uitlaat = niet origineel: alleen als laatste redmiddel
        s -= trim_conflict(t, trim)[0]   # R34 GT-T bij een GT-R, WRX bij een STI, RB25 bij RB26 ...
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


def usable_span(c):
    """(laag, hoog) toerental dat de BRUIKBARE cycli van een knipsel dekken (ronde 9, 1.12C: de Hellcat-trek liep tot
    6627 rpm, de bruikbare granules maar tot 5902). Zonder die info: het bereik van de curve."""
    u = c.get("usable_info") or {}
    ends = sorted(float(v) for v in (c.get("rpm_start"), c.get("rpm_end")) if v)
    lo = u.get("lo") or (ends[0] if ends else None)
    hi = u.get("hi") or (ends[-1] if ends else None)
    return (float(lo) if lo else None), (float(hi) if hi else None)


def fill_gain(top, target):
    """Hoeveel hoger een aanvulstuk minstens moet reiken: HIGH_GAP zonder doel; met een doel (MaxRPM/begrenzer) de
    helft van wat ontbreekt, tussen 150 en HIGH_GAP rpm (Hellcat: 5902 van ~6200 -> 150)."""
    if not target:
        return HIGH_GAP
    return max(150.0, min(float(HIGH_GAP), (float(target) - float(top)) * 0.5))


def high_fill_pick(cands, top, n=HIGH_MAX, target=None):
    """Aanvulstukken voor het hoge toerengebied: lange trekken (>= HIGH_MIN_SPAN rpm) waarvan de bruikbare cycli
    hoger reiken dan wat Acc nu dekt (zie fill_gain), met genoeg bruikbare cycli. Hoogste eerst."""
    need = float(top) + fill_gain(top, target)
    ok = [c for c in cands if c.get("rpm_start") and c.get("rpm_end") and (c.get("usable") or 0) >= MIN_USABLE
          and (usable_span(c)[1] or 0) >= need and abs(c["rpm_end"] - c["rpm_start"]) >= HIGH_MIN_SPAN]
    out = []
    for c in sorted(ok, key=lambda c: (-round(usable_span(c)[1], -2), -(c.get("usable") or 0))):
        if not any(overlaps(c, o) for o in out):
            out.append(c)
        if len(out) >= n:
            break
    return out


def dec_cover(cs):
    """(laag, hoog) toerental dat de bruikbare cycli van alle Dec-stukken samen dekken."""
    spans = [usable_span(c) for c in cs]
    los = [s[0] for s in spans if s[0]]
    his = [s[1] for s in spans if s[1]]
    return (min(los) if los else None), (max(his) if his else None)


def dec_cycles(cs):
    return sum(int(c.get("usable") or 0) for c in cs)


def dec_needs_fill(cs, target):
    """Ronde 9 (1.12D): gas los dekt te weinig (Hellcat: 4215 -> 3075 rpm, 32 cycli)? Te laag (hoogste bruikbare cyclus
    meer dan DEC_HIGH_MARGIN onder het doel), te smal (minder dan DEC_MIN_SPAN rpm) of (1.14) te weinig bruikbare
    cycli samen (minder dan DEC_MIN_CYCLES)."""
    lo, hi = dec_cover(cs)
    if not lo or not hi:
        return True
    return ((hi - lo) < DEC_MIN_SPAN or bool(target and hi < float(target) - DEC_HIGH_MARGIN)
            or dec_cycles(cs) < DEC_MIN_CYCLES)


def dec_fill_pick(cands, have, n=DEC_MAX):
    """Dec-aanvulstukken: genoeg bruikbare cycli en minstens DEC_GAP rpm verder dan wat Dec al dekt (boven of onder);
    het stuk dat het meeste bereik toevoegt eerst. Ronde 9 (1.14): zolang gas los samen minder dan DEC_MIN_CYCLES
    bruikbare cycli heeft, telt ook een stuk dat alleen cycli toevoegt (meeste cycli eerst)."""
    lo, hi = dec_cover(have)
    out, cur, cyc = [], [lo, hi], dec_cycles(have)
    for _ in range(n):
        best = None
        for c in cands:
            if (c.get("usable") or 0) < MIN_USABLE or any(overlaps(c, o) for o in have + out):
                continue
            clo, chi = usable_span(c)
            if not clo or not chi:
                continue
            add = max(0.0, chi - (cur[1] or 0)) + max(0.0, (cur[0] or chi) - clo)
            wider = cur[1] is None or chi >= cur[1] + DEC_GAP or clo <= (cur[0] or 0) - DEC_GAP
            if not (wider or cyc < DEC_MIN_CYCLES):
                continue
            key = (1 if wider else 0, add if wider else float(c.get("usable") or 0))
            if best is None or key > best[0]:
                best = (key, c, clo, chi)
        if not best:
            break
        out.append(best[1])
        cyc += int(best[1].get("usable") or 0)
        cur = [min(v for v in (cur[0], best[2]) if v), max(v for v in (cur[1], best[3]) if v)]
    return out


def overlaps(a, b):
    return a["path"] == b["path"] and a["start"] < b["end"] and b["start"] < a["end"]


def yt_id(url):
    """YouTube-id uit een url (youtu.be/<id>, watch?v=<id>, shorts/<id>, embed/<id>) of een gedownload bestand
    (uploads/yt<id>.wav, ruwe opname 1_yt<id>.wav), anders None."""
    m = re.search(r"(?:youtu\.be/|[?&]v=|/shorts/|/embed/|yt)([A-Za-z0-9_-]{11})(?:\.wav$|(?![A-Za-z0-9_-]))", str(url or ""))
    return m.group(1) if m else None


def noise_trim_plan(a, min_rpm=NOISE_TRIM_RPM):
    """Ronde 9 (1.14): moet een Acc/Dec-stuk korter? a = antwoord van analyze-region met 'noise' (ruis per band van
    een achtste octaaf; alleen een ruisige bovenkant telt). Geeft het schone bereik [lo, hi] als de ruisige
    bovenkant minstens min_rpm beslaat (Hellcat: onboard tot 6627 rpm, boven ~4900 ruisig -> [.., 4900]), anders
    None."""
    nz = a.get("noise") or {}
    clean, bands = nz.get("clean"), nz.get("bands") or []
    if not clean or not nz.get("cut") or not bands:
        return None
    if bands[-1]["hi"] - clean[1] >= min_rpm:
        return [int(clean[0]), int(clean[1])]
    return None


def clean_window(guide, keep, tol=0.02):
    """(t0, t1) in s vanaf het begin van een knipsel waar het toerental (curve) binnen het schone bereik blijft: het
    langste aaneengesloten stuk. Werkt voor optrekken (stijgend) en gas los (dalend). None als er niets is."""
    t = [float(v) for v in (guide or {}).get("t") or []]
    r = [float(v) for v in (guide or {}).get("r") or []]
    if len(t) < 2 or len(t) != len(r):
        return None
    ok = [keep[0] * (1 - tol) <= v <= keep[1] * (1 + tol) for v in r]
    best, i = None, 0
    while i < len(ok):
        if not ok[i]:
            i += 1
            continue
        k = i
        while k + 1 < len(ok) and ok[k + 1]:
            k += 1
        if best is None or t[k] - t[i] > best[1] - best[0]:
            best = (float(t[i]), float(t[k]))
        i = k + 1
    return best


def quiet_first(cands, limit=IDLE_TALK_MAX):
    """Idle-kandidaten met weinig spraak eerst (volgorde behouden), de rest daarna van stil naar spraakrijk (1.14)."""
    quiet = [c for c in cands if (c.get("talk") or 0) <= limit]
    rest = sorted((c for c in cands if (c.get("talk") or 0) > limit), key=lambda c: c.get("talk") or 0)
    return quiet + rest


def idle_octave_fix(rpm, bank_min=None, engine="petrol"):
    """Ronde 9 (1.14): een stationair op de halve schaal (octaaffout van de curve: 488 Pista gemeten 488 rpm, echt
    976) herkennen. Met MinRPM van de game-bank (= stationair): onder 0,7 x die waarde en x2 komt er dicht bij
    (0,75-1,6 x) -> x2. Zonder bank: onder het stationaire bereik van het motortype en x2 valt erbinnen -> x2,
    behalve als de bank het lage toerental bevestigt. Een te hoog stationair is meestal een koud stationair (dat
    wordt al 850 rpm). Geeft (rpm, factor)."""
    if not rpm:
        return rpm, 1
    rpm = float(rpm)
    lo, hi = IDLE_RANGE.get(engine, IDLE_RANGE["petrol"])
    bm = float(bank_min) if bank_min and 300 <= float(bank_min) <= 2500 else None
    if bm and rpm < 0.7 * bm and 0.75 * bm <= 2 * rpm <= 1.6 * bm:
        return round(2 * rpm), 2
    if rpm < lo and lo <= 2 * rpm <= hi and not (bm and rpm >= 0.85 * bm):
        return round(2 * rpm), 2
    return round(rpm), 1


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
    """Cold start eerst als die bruikbaar is (score >= 30, bijna geen spraak), anders het beste gewone stationair
    zonder spraak, anders het stilste. Ronde 9 (1.14): strengere spraakdrempel (IDLE_TALK_MAX, was 0,6 en alleen
    bij cold start)."""
    for c in cands:
        if c.get("cold") and (c.get("score") or 0) >= 30 and (c.get("talk") or 0) <= IDLE_TALK_MAX:
            return c, "cold start (regels)"
    normal = [c for c in cands if not c.get("cold")]
    if normal:
        quiet = [c for c in normal if (c.get("talk") or 0) <= IDLE_TALK_MAX]
        if quiet:
            return quiet[0], "beste stationair (regels)"
        return min(normal, key=lambda c: c.get("talk") or 0), "stilste stationair (regels; overal spraak)"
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
            "na/turbo/biturbo/supercharged/electric, \"redline_rpm\": stock rev limiter in rpm (number, null if "
            "unsure), \"hp\": stock power in hp (number, null if unsure), \"queries\": [3 YouTube search strings "
            "for a STOCK car: make, model, engine, and words like exhaust, acceleration, onboard, cold start], "
            "\"avoid\": [words that mark "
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


def ai_rank(ask, model, results, wish, engine="", trim=""):
    """AI-oordeel per video: {id: (score 0-10, waarom, zelfde motor, zelfde model, getuned)}; True/False/None."""
    sys_ = ("You judge YouTube videos as source material for a STOCK engine sound mod of the given car. Answer ONLY "
            "with JSON: {\"ranked\": [{\"id\": video id, \"score\": 0-10, \"same_model\": true/false/null, "
            "\"same_engine\": true/false/null, \"tuned\": true/false/null, \"why\": "
            "short}]}. High: the right car, stock or near-stock exhaust, clear engine sound, acceleration/onboard/"
            "revving/cold start, little talking or music. Low: other car, heavily tuned (big hp numbers, straight pipe, "
            "swaps), aftermarket exhausts (Akrapovic, race exhaust, ...) unless the wish asks for raw/loud, games, "
            "compilations, music. same_engine: false when the title shows another version or engine of the same model "
            "line (e.g. Skyline GT-T/RB25 for a GT-R/RB26, WRX for a WRX STI, Mustang EcoBoost/GT350 for a Mustang GT), "
            "true when it is clearly the same, null when the title does not say. same_model: false when the video is "
            "about another model or generation (e.g. a Testarossa or 488 Pista for an F40, a GR Supra A90 for a "
            "Supra A80). tuned: true when the engine is modified (big hp numbers above stock, turbo kit, swap, "
            "stage 2 ...).")
    lst = [{"id": r["id"], "title": r.get("title"), "channel": r.get("channel"), "minutes": round((r.get("dur") or 0) / 60, 1)}
           for r in results[:15]]
    j = llm_json(ask, sys_, json.dumps({"car": model, "engine": engine or None, "version": trim or None, "wish": wish,
                                        "videos": lst}, ensure_ascii=False))
    out = {}
    for x in (j or {}).get("ranked") or []:
        if isinstance(x, dict) and x.get("id"):
            try:
                b = [x.get(k) if isinstance(x.get(k), bool) else None for k in ("same_engine", "same_model", "tuned")]
                out[str(x["id"])] = (max(0.0, min(10.0, float(x.get("score")))), str(x.get("why") or "")[:160], *b)
            except (TypeError, ValueError):
                pass
    return out


def ai_summary(ask, facts):
    sys_ = ("Write a short summary of an automatically built engine sound mod for the user. Answer ONLY with JSON: "
            "{\"nl\": 2-4 Dutch sentences, \"en\": the same in English}. Mention the recording used, what is good and "
            "the weak point (rpm range or loops corrected), and that installing is one click in FH6 Audio → Install. "
            "Use ONLY the facts given: no horsepower, exhaust brands, history, sound character or numbers that are "
            "not in the facts. When unsure, leave it out. If 'warnings' are given, mention them.")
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
          + (f"Gas los aangevuld met {len(df['added'])} stuk(ken). " if (df := f.get("dec_fill") or {}).get("added") else "")
          + ("Ruisige stukken weggelaten: " + "; ".join(f"{n['role']} '{(n.get('title') or '')[:50]}' alleen "
                                                       f"{n['kept'][0]}-{n['kept'][1]} rpm" for n in nc) + ". "
             if (nc := f.get("noise_cut") or []) else "")
          + (rng.get("nl", "") + " " if (rng := f.get("range") or {}) else "")
          + (lv.get("nl", "") + " " if (lv := f.get("levels") or {}) else "")
          + "Installeren: FH6 Audio → Installeren (met back-up, game dicht).")
    en = (f"Built for {f['car']} from '{f['acc_title']}'. "
          + (f"Acc: {acc['n']}/{acc['of']} granules usable ({acc['lo']}-{acc['hi']} rpm). " if acc else "")
          + (f"Dec: {dec['n']}/{dec['of']} ({dec['lo']}-{dec['hi']} rpm). " if dec else "")
          + (f"High range filled with {len(hf['added'])} long pull(s) (was up to {hf['top_before']} rpm). "
             if hf.get("added") else "")
          + (f"Lift-off filled with {len(df['added'])} piece(s). " if df.get("added") else "")
          + ("Noisy parts left out: " + "; ".join(f"{n['role']} '{(n.get('title') or '')[:50]}' only "
                                                  f"{n['kept'][0]}-{n['kept'][1]} rpm" for n in nc) + ". " if nc else "")
          + (rng.get("en", "") + " " if rng else "")
          + (lv.get("en", "") + " " if lv else "")
          + "Install: FH6 Audio → Install (with backup, game closed).")
    return with_warnings({"nl": nl, "en": en}, f.get("warnings"))


CH_SHORT_NL = {"Exhaust": "uitlaat", "Engine": "motor", "Intake": "inlaat"}


def race_levels(banks, parts, mode="auto", code=""):
    """Ronde 9 (1.10) + 1.16: op welke upgrades het eigen geluid komt, per kanaal (uitlaat, motor, inlaat).
    Stock/Street/Sport altijd; Race bij 'yes' (uitdrukkelijk: vervangt ook een eigen Race-bank), of bij 'auto' als het
    kanaal op Race dezelfde bank als Stock of alleen het originele (versleutelde) gamegeluid heeft. Een eigen
    Race-bank (eigen kopie zoals BMW_M3_21R_Eng, een RST-pack of een andere leesbare bank in mediapc) blijft bij 'auto'
    staan, per kanaal: vroeger besliste alleen de uitlaat voor alle kanalen. Geeft (levels, info); info["by_channel"]
    gaat als levels_by_channel mee naar de build."""
    def in_mpc(n):
        return any(p.get("name") == n and "mediapc" in (p.get("zip") or {}) for p in parts)
    chans = ("Exhaust", "Engine", "Intake")
    # de autolijst kent alle kanalen; een leeg Race-veld = geen Race-level om te vervangen
    current = {ch: {lv: banks.get(f"{ch}_{lv}") or "" for lv in ("Stock", "Street", "Sport", "Race")} for ch in chans}
    new = {ch: (f"{code}_{OC.SFX[ch]}" if code else "") for ch in chans}
    if mode == "no":
        by_ch, kept = {ch: list(LEVELS) for ch in chans}, []
    else:
        by_ch, kept = OC.race_keep(code, current, new, list(LEVELS) + ["Race"], mode == "yes", in_mpc)
    inc_any = any("Race" in v for v in by_ch.values())
    levels = list(LEVELS) + (["Race"] if inc_any else [])
    race = banks.get("Exhaust_Race") or ""
    readable = in_mpc(race) if race else False
    exh_inc = "Race" in (by_ch.get("Exhaust") or [])
    info = {"built": levels, "race": race or None, "race_kept": bool(kept) or (bool(race) and not exh_inc),
            "race_readable": readable, "by_channel": by_ch, "kept": kept, "explicit": mode == "yes"}
    if exh_inc:
        info["nl"] = "Eigen geluid op alle uitlaten: Stock, Street, Sport en Race."
        info["en"] = "Own sound on every exhaust: Stock, Street, Sport and Race."
    elif race:
        own = OC.is_own_name(code, race) if code else False
        why_nl = ("eigen Race-bank" if own else "racebank in mediapc, bv. RST") if mode == "auto" and (own or readable) \
            else "zo gekozen"
        why_en = ("own Race bank" if own else "race bank in mediapc, e.g. RST") if mode == "auto" and (own or readable) \
            else "as chosen"
        info["nl"] = (f"Eigen geluid op de Stock-, Street- en Sport-uitlaat; de Race-uitlaat houdt {race} ({why_nl}). "
                      "Kies in de game geen Race-uitlaat om je mod te horen.")
        info["en"] = (f"Own sound on the Stock, Street and Sport exhaust; the Race exhaust keeps {race} ({why_en}). "
                      "Do not pick the Race exhaust in the game to hear your mod.")
    else:
        info["nl"] = "Eigen geluid op de Stock-, Street- en Sport-uitlaat."
        info["en"] = "Own sound on the Stock, Street and Sport exhaust."
    others = [k for k in kept if k["channel"] != "Exhaust"]
    if others:   # 1.16: bv. de eigen Race-motor (Engine) van de M3 blijft staan, ook als de uitlaat Race krijgt
        info["nl"] += " " + "; ".join(f"Race van de {CH_SHORT_NL[k['channel']]} houdt {k['bank']} (eigen Race-bank)"
                                      for k in others) + "."
        en = "; ".join(f"the {OC.CH_EN[k['channel']]} keeps {k['bank']} on Race (own Race bank)" for k in others)
        info["en"] += " " + en[0].upper() + en[1:] + "."
    return levels, info


def with_warnings(summary, warnings):
    """Ronde 9: waarschuwingen (andere uitvoering, aftermarket-uitlaat) altijd in de samenvatting, ook als de AI
    die schreef."""
    out = dict(summary)
    for w in warnings or []:
        for k in ("nl", "en"):
            if w.get(k) and w[k] not in out.get(k, ""):
                out[k] = (out.get(k, "") + (" Let op: " if k == "nl" else " Note: ") + w[k]).strip()
    return out


def range_note(acc_hi, target, src):
    """'Acc tot 5860 van ~6500 rpm (MaxRPM game-bank)' (ronde 9, 1.3)."""
    if not acc_hi:
        return None
    if not target:
        return {"nl": f"Acc tot {round(acc_hi)} rpm (doeltoerental onbekend).",
                "en": f"Acc up to {round(acc_hi)} rpm (target rpm unknown).", "acc_hi": round(acc_hi), "target": None}
    src_nl = {"bank": "MaxRPM van de game-bank", "ai": "begrenzer volgens de AI"}.get(src, src or "")
    src_en = {"bank": "MaxRPM of the game bank", "ai": "rev limiter according to the AI"}.get(src, src or "")
    short = target - acc_hi > HIGH_MARGIN
    return {"nl": f"Acc tot {round(acc_hi)} van ~{round(target)} rpm ({src_nl})"
                  + ("; daarboven maakt de build de loops uit het hoogste stuk (hoger afgespeeld)." if short else "."),
            "en": f"Acc up to {round(acc_hi)} of ~{round(target)} rpm ({src_en})"
                  + ("; above that the build makes the loops from the highest piece (played higher)." if short else "."),
            "acc_hi": round(acc_hi), "target": round(target), "src": src, "short": bool(short)}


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

    def first_wish(build_id):
        """1.16: de wens ('rauw', 'origineel' ...) van de automatische audiomod die deze build (of de eerste build van
        de reeks) maakte, zodat herbouwen en opnieuw zoeken dezelfde zoekregels gebruiken. Leeg als onbekend."""
        ids = {build_id}
        try:
            rb = json.loads((C.JOBS / build_id / "cfg" / "config.json").read_text()).get("rebuilt_from") or {}
            ids |= {str(rb.get(k)) for k in ("root", "job") if rb.get(k)}
        except (OSError, ValueError, AttributeError):
            pass
        for f in sorted(root.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:400]:
            try:
                d = json.loads(f.read_text())
            except (OSError, ValueError):
                continue
            if d.get("build_job") in ids and str(d.get("wish") or "").strip():
                return str(d["wish"])[:200]
        return ""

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

        def warn(nl, en):
            """Ronde 9: iets wat de gebruiker moet weten voor hij installeert (resultaat + samenvatting)."""
            w = {"nl": nl, "en": en}
            if w not in j["warnings"]:
                j["warnings"].append(w)
                step(j["step"] or "auto", "let op: " + nl, "note: " + en)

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
                        "cyl": cyl, "banks": banks, "queries": queries,
                        # 1.11: huidige turbo-/blow-off-/knalprofielen (kiezen kan bij Geluid per auto)
                        "fx": {k: v for k, v in {**(car.get("props") or {}), **(car.get("profiles") or {})}.items()
                               if k in FX_SLOTS and v}}
            sname = model if aic.get("model") else simplify_name(name)   # zoeknaam zonder trimcode (RZHE e.d.)
            engine_type = "diesel" if str(car.get("fuel") or "").upper().startswith("D") else "petrol"
            # ronde 9: welke uitvoering/motor (1.1), origineel of rauw (1.2), doeltoerental (1.3)
            trim = trim_context(name, model if aic.get("model") else "", j["wish"], j["car"]["engine"])
            stock = stock_wanted(j["wish"])
            j["car"].update(version=(trim or {}).get("label") or None, stock=stock)
            target, target_src = None, None
            try:
                er = fn("/api/cars/{code}/engine-rpm", "GET")(code)
                if 2500 <= float(er.get("max") or 0) <= 16000:
                    target, target_src = float(er["max"]), "bank"
                    j["car"]["bank_rpm"] = [er.get("min"), er.get("max")]
            except HTTPException:
                pass
            try:
                red = float(aic.get("redline_rpm") or 0)
            except (TypeError, ValueError):
                red = 0.0
            if 2500 <= red <= 12000:
                j["car"]["redline_ai"] = round(red)
                if not target or red < target - 500:   # generieke bank tot 8000, echte begrenzer 6200: die telt
                    target, target_src = red, "ai"
            j["car"]["target_rpm"], j["car"]["target_src"] = (round(target) if target else None), target_src
            # 1.13: modellijn, generatie en fabrieksvermogen (eigen invoer/startlijst bij Opname zoeken, anders de AI)
            stock_hp = None
            try:
                stock_hp = float(fn("/api/recsearch/recommended", "GET")(vehicle=code).get("hp") or 0) or None
            except Exception:   # Opname zoeken niet geladen of niets bekend: geen probleem
                stock_hp = None
            if not stock_hp:
                try:
                    stock_hp = float(aic.get("hp") or 0) or None
                except (TypeError, ValueError):
                    stock_hp = None
            if stock_hp and not 40 <= stock_hp <= 2500:
                stock_hp = None
            ctx = car_context(mw, name, model if aic.get("model") else "", j["wish"], j["car"]["engine"], year,
                              stock_hp, trim)
            j["car"].update(lines=[ln["label"] for ln in ctx["lines"]], gen=sorted(ctx["gens"]) or None,
                            stock_hp=round(stock_hp) if stock_hp else None)
            step("auto", f"{model} · {cyl} cilinders"
                 + (f" · model {'/'.join(j['car']['lines'])}" if j["car"]["lines"] else "")
                 + (f" · generatie {'/'.join(j['car']['gen'])}" if j["car"]["gen"] else "")
                 + (f" · uitvoering {trim['label']}" if trim else "")
                 + (f" · doel {round(target)} rpm" if target else "") + " · zoekt: " + " | ".join(queries),
                 f"{model} · {cyl} cylinders"
                 + (f" · model {'/'.join(j['car']['lines'])}" if j["car"]["lines"] else "")
                 + (f" · generation {'/'.join(j['car']['gen'])}" if j["car"]["gen"] else "")
                 + (f" · version {trim['label']}" if trim else "")
                 + (f" · target {round(target)} rpm" if target else "") + " · searching: " + " | ".join(queries),
                 done=True)

            yt = fn("/api/youtube/search", "GET")
            fetch, score = fn("/api/youtube/fetch"), fn("/api/recsearch/score")
            verdicts = {}   # titel -> oordeel uit het zoeken (met het AI-oordeel erbij) voor de meldingen bij de knipsels
            if j.get("from_build") and not j.get("research"):
                # "Herbouwen met huidige versie": de bewaarde ruwe opnames, geen nieuwe zoekopdracht. 1.16: met dezelfde
                # model- en tuningcontrole als bij zoeken: een ander model of getuned (750 pk) valt af, een variant of
                # aftermarket-uitlaat (GT-T, decat) alleen als er niets anders is, met melding
                scores, spare, rejected = [], [], []
                for r in j["from_raw"]:
                    if r.get("query") == "cold start" and j["opts"]["cold_start"]:
                        continue   # de cold start wordt hieronder opnieuw gezocht en gekozen
                    title_ = str(r.get("title") or r.get("label") or "")
                    chk = saved_check(r, ctx, stock)
                    if chk[0] != "ok":
                        rejected.append({"title": title_[:90], "check": chk[0], "reason": chk[1], "reason_en": chk[2],
                                         "query": r.get("query")})
                        if chk[0] == "weg":
                            step("ophalen", f"bewaarde opname afgekeurd ({chk[1]}): {title_[:60]}",
                                 f"saved recording rejected ({chk[2]}): {title_[:60]}")
                            continue
                    verdicts[title_] = (chk[0], chk[1] if chk[0] == "variant" else None,
                                        chk[2] if chk[0] == "variant" else None)
                    step("ophalen", f"bewaarde opname: {title_[:60]}", f"saved recording: {title_[:60]}")
                    try:
                        res = score({"path": r["path"], "cyl": cyl, "engine": engine_type})
                    except HTTPException as e:
                        step("ophalen", f"overgeslagen: {e.detail}", f"skipped: {e.detail}")
                        continue
                    (scores if chk[0] == "ok" else spare).append(
                        {"path": r["path"], "res": res, "title": title_, "total": 10 if chk[0] == "ok" else 2.9,
                         "url": r.get("url"), "channel": r.get("channel"), "check": chk[0], "penalty": chk[3]})
                if not scores and spare:   # zoals bij zoeken: alleen als laatste redmiddel, één opname
                    spare.sort(key=lambda e: (0 if e["check"] == "variant" and e["penalty"] <= 3 else
                                              1 if e["check"] == "aftermarket" else 2))
                    scores = spare[:1]
                    for x in rejected:
                        if x["title"] == scores[0]["title"][:90]:
                            x["used"] = True
                elif spare:
                    step("ophalen", f"{len(spare)} bewaarde opname(s) alleen als reserve (variant/aftermarket): niet gebruikt",
                         f"{len(spare)} saved recording(s) only as a fallback (variant/aftermarket): not used")
                if rejected:
                    j["saved_rejected"] = rejected
                    weg = [x for x in rejected if x["check"] == "weg"]
                    if weg:
                        warn(f"{len(weg)} bewaarde opname(s) afgekeurd door de model-/tuningcontrole: "
                             + "; ".join(f"'{x['title'][:50]}' ({x['reason']})" for x in weg[:4])
                             + ". Kies 'Opnieuw zoeken + herbouwen' voor nieuwe opnames.",
                             f"{len(weg)} saved recording(s) rejected by the model/tuning check: "
                             + "; ".join(f"'{x['title'][:50]}' ({x['reason_en']})" for x in weg[:4])
                             + ". Choose 'Search again + rebuild' for new recordings.")
                if not scores and rejected:
                    raise NoVideos(f"build {j['from_build']}: geen bruikbare bewaarde opnames (alle afgekeurd door de "
                                   "model-/tuningcontrole): kies 'Opnieuw zoeken + herbouwen'",
                                   f"build {j['from_build']}: no usable saved recordings (all rejected by the model/tuning "
                                   "check): choose 'Search again + rebuild'")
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
                if not any(title_score(r, mw, j["wish"], year, trim, stock, ctx) >= 3 for r in results):
                    fb = fallback_queries(make, name, model)
                    step("zoeken", "niets bruikbaars gevonden, eenvoudiger zoeken: " + " | ".join(fb),
                         "nothing usable found, simpler search: " + " | ".join(fb))
                    search(fb)
                    j["car"]["queries"] = queries + [q for q in fb if q.lower() in tried]
                if not results:
                    raise no_videos_error(why)
                for r in results:
                    r["rule"] = title_score(r, mw, j["wish"], year, trim, stock, ctx)
                    r["base"] = title_score(r, mw, j["wish"], year, None, False)   # zonder model-/uitlaatstraf
                    r["aftermarket"] = aftermarket_hits(r.get("title"))
                    classify(r, title_check(r.get("title"), ctx, stock))
                why["other_model"] = sum(1 for r in results if (r.get("reject") or "").startswith("ander model"))
                why["tuned"] = sum(1 for r in results if (r.get("reject") or "").startswith("getuned"))
                results.sort(key=lambda r: -r["rule"])
                ranked = try_ai("titels", ai_rank, model, results[:15], j["wish"], j["car"]["engine"],
                                (trim or {}).get("label") or "") or {}
                for r in results:
                    a = ranked.get(r["id"])
                    r["ai"], r["why"], same, same_model, tuned_ai = (tuple(a) + (None,) * 5)[:5] if a else (None, "", None, None, None)
                    r["total"] = r["rule"] if r["ai"] is None else 0.4 * r["rule"] + 0.6 * r["ai"]
                    r["total_base"] = r["base"] if r["ai"] is None else 0.4 * r["base"] + 0.6 * r["ai"]
                    if tuned_ai is True and not ctx["tuned_ok"] and r["check"] != "weg":   # 1.13
                        classify(r, ("weg", "getuned volgens de AI", "tuned according to the AI", 10.0))
                    elif r["check"] != "weg" and (same_model is False or same is False):   # 1.1 / 1.13
                        nl_ = "ander model volgens de AI" if same_model is False else "andere motor of uitvoering volgens de AI"
                        en_ = "another model according to the AI" if same_model is False else \
                            "another engine or version according to the AI"
                        classify(r, ("variant", "; ".join(x for x in (r.get("version"), nl_) if x),
                                     "; ".join(x for x in (r.get("version_en"), en_) if x), 6.0))
                    if r["check"] != "ok":
                        r["total"] = min(r["total"], 2.9 if r["check"] != "weg" else 0.0)
                results.sort(key=lambda r: -r["total"])
                verdicts.update({r.get("title") or "": (r["check"], r.get("version"), r.get("version_en")) for r in results})
                pick = [r for r in results if r["check"] == "ok" and r["total"] >= 3][:j["max_videos"]]
                if not pick:
                    # 1.2/1.13: alleen als fallback, met melding: eerst een lichte variant (zelfde motor), dan de juiste
                    # auto met aftermarket-uitlaat, dan een zware variant; nooit een ander model of getuned
                    def fb_rank(r):
                        if r["check"] == "variant":
                            return 0 if r["penalty"] <= 3 else 2
                        return 1 if r["check"] == "aftermarket" else 3
                    fb = sorted([r for r in results if r["check"] != "weg" and (r["check"] == "ok" or r["total_base"] >= 3)],
                                key=lambda r: (fb_rank(r), -r["total_base"]))
                    pick = fb[:1]
                if not pick:
                    why["variant"] = sum(1 for r in results if r["check"] in ("variant", "aftermarket"))
                    raise no_videos_error(why)
                j["videos"] = [{k: r.get(k) for k in ("id", "title", "channel", "dur", "rule", "ai", "why", "total",
                                                      "aftermarket", "check", "version", "version_en", "reject",
                                                      "reject_en")}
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

            def analyse(c, trim=True):
                a = region({"path": c["path"], "start": c["start"], "end": c["end"], "cyl": cyl, "engine": engine_type})
                out = {**c, "rpm_start": a["rpm_start"], "rpm_end": a["rpm_end"], "guide": a.get("guide"),
                       "usable": (a.get("usable") or {}).get("n") or 0, "usable_info": a.get("usable"),
                       "noise": a.get("noise")}
                # 1.14: ruisige rand (wind boven ~5000 rpm in een onboard-video) uit het stuk laten; het hoge
                # bereik vult daarna vanzelf aan (bruikbare cycli reiken dan minder hoog)
                keep = noise_trim_plan(a) if trim and j["opts"].get("noise_cut", True) else None
                w = clean_window(a.get("guide"), keep) if keep else None
                if w and w[1] - w[0] >= 1.0:
                    try:
                        b2 = analyse({**c, "start": round(c["start"] + w[0], 3), "end": round(c["start"] + w[1], 3)},
                                     trim=False)
                    except HTTPException:
                        b2 = None
                    if b2 and b2["usable"] >= min(MIN_USABLE, out["usable"]):
                        nz = a["noise"]
                        b2["trimmed"] = {"kept": keep, "cut": nz.get("cut"), "ref_db": nz.get("ref_db"),
                                         "worst_db": min(b_["snr_db"] for b_ in nz["bands"] if b_["noisy"]),
                                         "was": [round(out["rpm_start"]), round(out["rpm_end"])]}
                        return b2
                return out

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
            fetched = {}   # aanvulvideo's (pad -> score + titel), gedeeld tussen hoog bereik en gas los

            def fill_cands(qs, role, what_nl, what_en, accept):
                """Extra opnames voor een rol (hoog bereik: Acc, gas los: Dec): per zoekopdracht de 2 beste titels
                ophalen, scoren en hun beste stukken van die rol analyseren; stopt zodra accept(kandidaten) iets geeft.
                Aftermarket telt bij 'origineel' niet mee (titelscore), een andere uitvoering ook niet (1.1/1.2)."""
                out = []
                known = {s_["path"] for s_ in scores}
                # al opgehaalde video's (hoofdvideo's, eerdere aanvullingen) niet opnieuw ophalen: die zitten al in de
                # kandidaten (gas los begint met de stukken uit alle opgehaalde video's)
                known_ids = {i for p_, u_ in [(s_["path"], s_.get("url")) for s_ in scores]
                             + [(p_, f_.get("url")) for p_, f_ in fetched.items()] for i in (yt_id(u_), yt_id(p_)) if i}
                for q in qs:
                    try:
                        res = [r for r in (yt(q=q, n=8).get("results") or [])
                               if not r.get("dur") or MIN_DUR <= r["dur"] <= MAX_DUR]
                    except HTTPException as e:
                        step("knippen", f"{what_nl} zoeken mislukt: {e.detail}", f"{what_en} search failed: {e.detail}")
                        continue
                    for r in res:
                        r["rule"] = title_score(r, mw, j["wish"], year, trim, stock, ctx)
                        r["check"] = title_check(r.get("title"), ctx, stock)[0]
                    skipped = [r for r in res if r["check"] != "ok"]
                    if skipped:   # 1.13: ander model, getuned, variant of aftermarket: nooit als aanvulling
                        step("knippen", f"{what_nl}: {len(skipped)} video('s) overgeslagen (ander model, getuned of "
                                        "variant)", f"{what_en}: {len(skipped)} video(s) skipped (another model, tuned "
                                                    "or variant)")
                    for r in [r for r in sorted(res, key=lambda r: -r["rule"]) if r["rule"] >= 3 and r["check"] == "ok"
                              and r.get("id") not in known_ids][:2]:
                        try:
                            got = fetch({"id": r["id"]})
                            if got["path"] in known:
                                continue
                            sc_ = fetched[got["path"]]["res"] if got["path"] in fetched else \
                                score({"path": got["path"], "cyl": cyl, "engine": engine_type})
                        except HTTPException:
                            continue
                        known.add(got["path"])
                        fetched[got["path"]] = {"res": sc_, "title": got.get("title") or r.get("title"), "rule": r["rule"],
                                                "url": got.get("url"), "channel": got.get("channel"), "query": q}
                        out += fill_from(got["path"], role)
                    if accept(out):
                        break
                return out

            def fill_from(path, role):
                f_ = fetched[path]
                outc = []
                for c in pick_segments([{"path": path, "res": f_["res"], "title": f_["title"], "total": f_["rule"]}],
                                       cyl)[role][:3]:
                    try:
                        outc.append({**analyse(c), "url": f_["url"], "channel": f_["channel"], "query": f_["query"]})
                    except HTTPException:
                        continue
                return outc

            def keep_raw(cs, query):
                for c in cs:
                    if c.get("url") and not any(x["path"] == c["path"] for x in j.get("fill_raw") or []):
                        j.setdefault("fill_raw", []).append({"path": c["path"], "title": c.get("title"),
                                                            "url": c.get("url"), "channel": c.get("channel"),
                                                            "query": query})

            acc_all = [chosen["Acc"]["main"]] + chosen["Acc"]["extra"]
            top = max(usable_span(c)[1] or 0 for c in acc_all)   # bruikbare cycli, niet het rpm-einde (1.12C)
            of_nl = f" van ~{round(target)}" if target else ""
            if j["opts"]["high_fill"] and target and top >= target - HIGH_MARGIN:
                j["high_fill"] = {"top_before": round(top), "added": [], "target": round(target), "not_needed": True}
                step("knippen", f"hoog bereik: Acc tot {round(top)}{of_nl} rpm, aanvullen niet nodig",
                     f"high range: Acc up to {round(top)}{of_nl.replace(' van', ' of')} rpm, no fill needed")
            elif j["opts"]["high_fill"]:
                hi_cands = fill_cands([f"{sname} dyno pull", f"{sname} autobahn"], "Acc", "hoog bereik", "high range",
                                      lambda cs: high_fill_pick(cs, top, target=target))
                fill = high_fill_pick(hi_cands, top, target=target)
                chosen["Acc"]["extra"] += fill
                j["high_fill"] = {"top_before": round(top), "target": round(target) if target else None, "added": [
                    {"title": c.get("title"), "rpm": [round(c["rpm_start"]), round(c["rpm_end"])], "usable": c["usable"],
                     "usable_hi": round(usable_span(c)[1]), "url": c.get("url")} for c in fill]}
                keep_raw(fill, "hoog bereik")
                up_to = max([round(usable_span(c)[1]) for c in fill] or [round(top)])
                step("knippen", (f"hoog bereik: Acc tot {round(top)}{of_nl} rpm, aangevuld met {len(fill)} lange "
                                 f"trek(ken) tot {up_to} rpm") if fill
                     else f"hoog bereik: Acc tot {round(top)}{of_nl} rpm, geen betere lange trek gevonden",
                     (f"high range: Acc up to {round(top)}{of_nl.replace(' van', ' of')} rpm, filled with {len(fill)} "
                      f"long pull(s) up to {up_to} rpm") if fill
                     else f"high range: Acc up to {round(top)}{of_nl.replace(' van', ' of')} rpm, no better long pull found")
            if j["opts"]["spectacle"] and len(chosen["Dec"]["extra"]) >= 1:
                pool = [chosen["Dec"]["main"]] + [e for e in chosen["Dec"]["extra"] if (e.get("usable") or 0) >= MIN_USABLE]
                pk = try_ai("gas los", ai_pick, "dec", model, pool) if len(pool) > 1 else None
                if pk and pk[0]:
                    new_main = pool[pk[0]]
                    chosen["Dec"]["extra"] = [chosen["Dec"]["main"]] + [e for e in chosen["Dec"]["extra"] if e is not new_main]
                    chosen["Dec"]["main"] = new_main
                if pk:
                    j["choices"]["Dec"] = pk[1]

            # gas los aanvullen (1.12D): dekt Dec te weinig toerental, dan "downshift" / "lift off overrun" erbij
            dec_all = [chosen["Dec"]["main"]] + chosen["Dec"]["extra"]
            d_lo, d_hi = dec_cover(dec_all)
            goal = target or top
            if j["opts"]["dec_fill"] and not dec_needs_fill(dec_all, goal):
                j["dec_fill"] = {"range_before": [round(d_lo), round(d_hi)], "added": [], "not_needed": True}
            elif j["opts"]["dec_fill"]:
                pool = [c for p_ in list(fetched) for c in fill_from(p_, "Dec")]   # al opgehaalde aanvulvideo's eerst

                def dec_ok(cs):   # 1.14: zoeken tot gas los genoeg dekt en genoeg cycli heeft (of de termen op zijn)
                    return not dec_needs_fill(dec_all + dec_fill_pick(cs, dec_all), goal)
                if not dec_ok(pool):
                    pool += fill_cands([f"{sname} downshift", f"{sname} lift off overrun", f"{sname} revving"], "Dec",
                                       "gas los", "lift-off", lambda cs: dec_ok(pool + cs))
                dfill = dec_fill_pick(pool, dec_all)
                chosen["Dec"]["extra"] += dfill
                keep_raw(dfill, "gas los aanvullen")
                n_lo, n_hi = dec_cover(dec_all + dfill)
                j["dec_fill"] = {"range_before": [round(d_lo or 0), round(d_hi or 0)],
                                 "range_after": [round(n_lo or 0), round(n_hi or 0)], "added": [
                                     {"title": c.get("title"), "rpm": [round(usable_span(c)[0]), round(usable_span(c)[1])],
                                      "usable": c["usable"], "url": c.get("url")} for c in dfill]}
                n_cyc = dec_cycles(dec_all + dfill)
                j["dec_fill"]["cycles"] = [dec_cycles(dec_all), n_cyc]
                if n_cyc < DEC_MIN_CYCLES:
                    warn(f"gas los heeft maar {n_cyc} bruikbare cycli (minstens {DEC_MIN_CYCLES} gewenst), ook na extra "
                         "zoeken: klinkt mogelijk dun of herhalend",
                         f"lift-off only has {n_cyc} usable cycles (at least {DEC_MIN_CYCLES} wanted), even after an "
                         "extra search: may sound thin or repetitive")
                step("knippen", (f"gas los: {round(d_hi or 0)}→{round(d_lo or 0)} rpm, aangevuld met {len(dfill)} stuk(ken): "
                                 f"nu {round(n_hi or 0)}→{round(n_lo or 0)} rpm") if dfill
                     else f"gas los: {round(d_hi or 0)}→{round(d_lo or 0)} rpm, geen beter stuk gevonden",
                     (f"lift-off: {round(d_hi or 0)}→{round(d_lo or 0)} rpm, filled with {len(dfill)} piece(s): "
                      f"now {round(n_hi or 0)}→{round(n_lo or 0)} rpm") if dfill
                     else f"lift-off: {round(d_hi or 0)}→{round(d_lo or 0)} rpm, no better piece found")

            # cold start: aparte zoekopdracht, het hoge koude stationair als idle
            idle_cands = list(cands["Idle"][:4])
            first_try = []   # 1.5: eerst het stuk direct na de startpiek van elke cold start-video
            if j["opts"]["cold_start"]:
                cold = []
                cq = f"{sname} cold start"
                try:
                    res = [r for r in (yt(q=cq, n=10).get("results") or []) if is_cold_title(r.get("title"))
                           and (not r.get("dur") or COLD_MIN_DUR <= r["dur"] <= MAX_DUR)]
                except HTTPException as e:
                    res = []
                    step("knippen", f"cold start zoeken mislukt: {e.detail}", f"cold start search failed: {e.detail}")
                for r in res:   # bij 'origineel' vallen aftermarket-uitlaten (race exhaust ...) hier af (1.2), net als
                    # een ander model, een getunede motor of een variant (1.13)
                    r["rule"] = title_score({**r, "dur": None}, mw, j["wish"], year, trim, stock, ctx)
                res = [r for r in sorted(res, key=lambda r: -r["rule"])
                       if r["rule"] >= 4 and title_check(r.get("title"), ctx, stock)[0] == "ok"]
                for r in res[:2]:
                    try:
                        got = fetch({"id": r["id"]})
                        sc_ = score({"path": got["path"], "cyl": cyl, "engine": engine_type})
                    except HTTPException:
                        continue
                    title_ = got.get("title") or r.get("title")
                    first_try.append({"path": got["path"], "start": 0.0, "end": None, "title": title_, "cold": True,
                                      "after_start": True})
                    cold += pick_segments([{"path": got["path"], "res": sc_, "title": title_,
                                            "total": r["rule"], "cold": True}], cyl)["Idle"][:3]
                    j["cold_videos"].append({"title": title_, "channel": got.get("channel"), "url": got.get("url")})
                    if cold:
                        break
                step("knippen", f"cold start: {len(cold)} stuk(ken) uit '{cq}'", f"cold start: {len(cold)} piece(s) from '{cq}'")
                idle_cands = cold + idle_cands
            idle = None
            best_loop = fn("/api/audio/best-idle-loop")
            idle_cands = quiet_first(idle_cands)   # 1.14: stukken zonder spraak eerst, ook in de lijst voor de AI
            pk = try_ai("idle", ai_pick, "idle", model, idle_cands[:6]) if len(idle_cands) > 1 else None
            first, why = (idle_cands[pk[0]], "AI: " + pk[1]) if pk else rule_pick_idle(idle_cands)
            order = first_try + ([first] if first else []) + [c for c in idle_cands if c is not first]
            order = order[:4 + len(first_try)]
            bank_min = (j["car"].get("bank_rpm") or [None])[0]
            got_idle, talky = None, None
            for c in order:
                try:
                    body_ = {"path": c["path"], "start": c["start"], "end": c["end"], "cyl": cyl, "engine": engine_type}
                    if c.get("after_start"):
                        body_["after_start"] = True
                    b = best_loop(body_)
                except HTTPException:
                    continue
                # 1.14: een loop met spraak (Hellcat: stemmen in de idle) alleen als er niets stillers komt
                if float(b.get("talk") or 0) > IDLE_TALK_MAX:
                    if talky is None or float(b.get("talk") or 0) < float(talky[1].get("talk") or 0):
                        talky = (c, b)
                    continue
                got_idle = (c, b)
                break
            if got_idle is None and talky is not None:
                got_idle = talky
            if got_idle:
                c, b = got_idle
                measured = int(b.get("rpm_median") or c.get("rpm") or 850)
                # 1.14: octaaffout (488 Pista: 488 gemeten, echt 976) rechtzetten vóór de koud/warm-regel
                rpm, fac = idle_octave_fix(measured, bank_min, engine_type)
                rpm = int(rpm)
                talk_ = round(float(b.get("talk") or 0), 2)
                idle = {"path": c["path"], "start": b["start"], "end": b["end"], "measured_rpm": measured,
                        "rpm": j["opts"]["idle_rpm"] or (COLD_IDLE_RPM if rpm > COLD_HIGH else rpm),
                        "title": c.get("title"), "cold": bool(c.get("cold")),
                        "after_start": bool(c.get("after_start") and b.get("after_start")), "talk": talk_,
                        "octave_fix": ({"measured": measured, "rpm": rpm, "factor": fac, "bank_min": bank_min}
                                       if fac != 1 else None)}
                j["choices"]["Idle"] = ("stuk direct na de startpiek (koude start)" if c.get("after_start")
                                        else why if c is first else "volgende kandidaat (beste loop mislukte of had spraak)")
                if fac != 1:
                    bm_ = f" (game-bank: {round(float(bank_min))})" if bank_min else ""
                    warn(f"idle-toerental gemeten {measured} rpm: halve schaal (octaaffout), gecorrigeerd naar {rpm} rpm{bm_}",
                         f"idle RPM measured {measured}: half scale (octave error), corrected to {rpm} RPM"
                         + (f" (game bank: {round(float(bank_min))})" if bank_min else ""))
                if talk_ > IDLE_TALK_MAX:
                    warn(f"idle: ook de stilste loop heeft spraak ({round(talk_ * 100)} % van de vensters): kies in stap 04 "
                         "zelf een stuk zonder stemmen of een andere idle-video",
                         f"idle: even the quietest loop has speech ({round(talk_ * 100)} % of the windows): pick a part "
                         "without voices in step 04 or another idle video")
            # 1.14: welke stukken korter zijn gemaakt (ruisige rand weg) en welke nog ruisig zijn
            j["noise_cut"] = []
            for role in ("Acc", "Dec"):
                for c in [chosen[role]["main"]] + chosen[role]["extra"]:
                    tr, nz = c.get("trimmed"), c.get("noise") or {}
                    if tr:
                        j["noise_cut"].append({"role": role, "title": c.get("title"), "kept": tr["kept"], "cut": tr["cut"],
                                               "worst_db": tr["worst_db"], "ref_db": tr["ref_db"], "was": tr["was"]})
                    elif nz.get("cut"):
                        rng = ", ".join(f"{a_}-{b_}" for a_, b_ in nz["cut"])
                        warn(f"{role} '{(c.get('title') or '')[:60]}' is ruisig bij {rng} rpm (niet weggelaten): "
                             "luister of dat stoort",
                             f"{role} '{(c.get('title') or '')[:60]}' is noisy at {rng} rpm (not left out): "
                             "listen whether it bothers you")
            if j["noise_cut"]:
                step("knippen", "ruis: " + " · ".join(f"{n_['role']} '{(n_['title'] or '')[:40]}' alleen "
                                                     f"{n_['kept'][0]}-{n_['kept'][1]} rpm" for n_ in j["noise_cut"]),
                     "noise: " + " · ".join(f"{n_['role']} '{(n_['title'] or '')[:40]}' only "
                                            f"{n_['kept'][0]}-{n_['kept'][1]} rpm" for n_ in j["noise_cut"]))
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
                                     "measured_rpm": idle["measured_rpm"], "cold": idle["cold"], "gain": j["opts"]["idle_gain"],
                                     "after_start": idle.get("after_start"), "talk": idle.get("talk"),
                                     "octave_fix": idle.get("octave_fix")}
            # ronde 9: wat gebruikt wordt met een aftermarket-uitlaat of van een variant (andere uitvoering, generatie,
            # verwant model, mogelijk getuned), altijd melden (1.1/1.2/1.13)
            used = {}
            for role in ("Acc", "Dec"):
                for c in [chosen[role]["main"]] + chosen[role]["extra"]:
                    used.setdefault(c.get("title") or "", []).append(role)
            if idle:
                used.setdefault(idle.get("title") or "", []).append("Idle")
            for title_, roles_ in used.items():
                roles_ = sorted(set(roles_), key=["Acc", "Dec", "Idle"].index)
                am = aftermarket_hits(title_)
                if am:
                    warn(f"aftermarket-uitlaat ({', '.join(am)}) in '{title_[:70]}', gebruikt voor {'/'.join(roles_)}: "
                         + ("klinkt luider en ruwer dan origineel; er was geen bruikbare stock-opname" if stock
                            else "zoals gevraagd (rauw/luid)"),
                         f"aftermarket exhaust ({', '.join(am)}) in '{title_[:70]}', used for {'/'.join(roles_)}: "
                         + ("sounds louder and rougher than stock; no usable stock recording was found" if stock
                            else "as asked (raw/loud)"))
                chk = verdicts.get(title_) or title_check(title_, ctx, stock)
                if chk[0] == "variant":
                    warn(f"'{title_[:70]}' ({'/'.join(roles_)}) is een variant: {chk[1]}; er was niets beters, "
                         "controleer het geluid voor je installeert",
                         f"'{title_[:70]}' ({'/'.join(roles_)}) is a variant: {chk[2]}; nothing better was found, "
                         "check the sound before installing")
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
                            "title": f_["title"], "channel": f_.get("channel"), "query": f_.get("query") or "hoog bereik"})
            if idle and idle.get("cold"):
                raw.append({"path": idle["path"], "label": (idle["title"] or "")[:60], "kind": "youtube",
                            "title": idle["title"], "query": "cold start"})
            levels, j["levels"] = race_levels(banks, car.get("parts") or [], j["opts"]["race"], code)
            body = {"name": code, "part": "Exh", "vehicle": code, "cyl": cyl, "peak_db": -3, "ingame": True,
                    "reference_id": ref_id, "levels": levels, "sources": sources, "own_copy": True,
                    # 1.16: per kanaal; een eigen Race-bank alleen vervangen bij race 'yes' (uitdrukkelijk gekozen)
                    "levels_by_channel": j["levels"]["by_channel"], "replace_own_race": j["opts"]["race"] == "yes",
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
            if j.get("from_build"):   # Bewaarde mods: als nieuwe versie onder de oorspronkelijke build
                body["rebuilt_from"] = {"job": j["from_build"], "how": "research" if j.get("research") else "autoaudio",
                                        "autoaudio": j["id"]}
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
            # 1.3: hoe hoog de bruikbare Acc-granules reiken t.o.v. MaxRPM van de game-bank / de begrenzer
            j["range"] = range_note((acc or {}).get("hi") or top, target, target_src)
            step("controle", ("proefrun ok, niets geschreven" + (f" · Acc {acc['n']}/{acc['of']} granules" if acc else "")
                              + (" · " + j["range"]["nl"] if j["range"] else "")),
                 ("dry run ok, nothing written" + (f" · Acc {acc['n']}/{acc['of']} granules" if acc else "")
                  + (" · " + j["range"]["en"] if j["range"] else "")), done=True)

            # 8. uitleg -----------------------------------------------------
            facts = {"car": model, "acc_title": j["cuts"]["Acc"]["title"], "dec_title": j["cuts"]["Dec"]["title"],
                     "idle_title": (j["cuts"].get("Idle") or {}).get("title"), "cuts": j["cuts"],
                     "granules": pl["granules"], "loops_corrected": pl["odd"], "base": j["base"],
                     "choices": j["choices"], "options": j["opts"], "ai_clean": j.get("cleaned"),
                     "high_fill": j.get("high_fill"), "dec_fill": j.get("dec_fill"), "from_build": j.get("from_build"),
                     "noise_cut": j.get("noise_cut"), "range": j.get("range"), "levels": j.get("levels"),
                     "warnings": j["warnings"]}
            j["summary"] = with_warnings(try_ai("uitleg", ai_summary, facts) or template_summary(facts), j["warnings"])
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
        # 1.16: "Opnieuw zoeken + herbouwen": nieuwe zoekopdracht (met de model- en tuningcontrole van nu) voor de auto
        # van een bewaarde build; het resultaat wordt een nieuwe versie onder die build
        research = bool(body.get("research")) and bool(fb)
        if fb:
            if not re.fullmatch(r"[0-9a-f]{12}", fb):
                raise HTTPException(400, "ongeldige build-id")
            d = C.JOBS / fb
            try:
                cfgj = json.loads((d / "cfg" / "config.json").read_text())
                idx = [] if research else json.loads((d / "raw" / "index.json").read_text())
            except (OSError, ValueError):
                raise HTTPException(404, f"build {fb}: niet gevonden" if research else
                                    f"build {fb}: geen bewaarde ruwe opnames (alleen builds met ruwe opnames)")
            if not research:
                from_raw = [{**{k: e.get(k) for k in ("label", "title", "url", "channel", "query", "kind")},
                             "path": str(d / "raw" / e["file"])} for e in idx if (d / "raw" / str(e.get("file"))).is_file()]
                if not from_raw:
                    raise HTTPException(404, f"build {fb}: geen bewaarde ruwe opnames")
            car_xml = (cfgj.get("car") or {}).get("engine_xml") or ""
            code = code or str(cfgj.get("vehicle") or re.sub(r"-Engine\.xml$", "", car_xml, flags=re.I) or "").strip()
            if not str(body.get("wish") or "").strip():   # wens van de oorspronkelijke automatische audiomod
                body = {**body, "wish": first_wish(fb)}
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
        try:   # 1.5: toerental waarop de game de idle afspeelt; leeg/0 = automatisch (koud stationair -> 850)
            irpm = int(float(body.get("idle_rpm") or 0))
        except (TypeError, ValueError):
            raise HTTPException(400, "ongeldig idle-toerental")
        if irpm and not 500 <= irpm <= 2000:
            raise HTTPException(400, "idle-toerental moet tussen 500 en 2000 rpm liggen (of leeg voor automatisch)")
        race = body.get("race", "auto")
        race = {True: "yes", False: "no"}.get(race, race) if isinstance(race, bool) else str(race or "auto")
        if race not in ("auto", "yes", "no"):
            raise HTTPException(400, "race moet auto, yes of no zijn")
        opts = {"cold_start": bool(body.get("cold_start", True)), "idle_gain": ig,
                "dec_boost": bool(body.get("dec_boost", True)),
                "spectacle": bool(body["spectacle"]) if body.get("spectacle") is not None else wants_spectacle(wish),
                "ai_clean": bool(body.get("ai_clean", True)), "high_fill": bool(body.get("high_fill", True)),
                "dec_fill": bool(body.get("dec_fill", True)), "idle_rpm": irpm or None, "race": race,
                "noise_cut": bool(body.get("noise_cut", True))}
        with lock:
            if any(x.get("state") == "running" for x in jobs.values()):
                raise HTTPException(409, "er loopt al een automatische audiomod")
            jid = uuid.uuid4().hex[:12]
            j = {"id": jid, "code": code, "wish": str(body.get("wish") or "")[:200], "state": "running",
                 "use_ai": bool(body.get("use_ai", True)),
                 "max_videos": max(1, min(int(body.get("max_videos") or MAX_VIDEOS), 5)),
                 "opts": opts, "choices": {}, "cold_videos": [], "from_build": fb or None, "from_raw": from_raw,
                 "research": research,
                 "created": time.time(), "step": None, "done_steps": [], "log": [], "ai_used": [], "steps": STEPS,
                 "warnings": []}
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
            out.append({**{k: d.get(k) for k in ("id", "code", "state", "step", "created", "finished", "build_job", "error",
                                                 "error_en", "from_build")}, "warn": len(d.get("warnings") or [])})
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
