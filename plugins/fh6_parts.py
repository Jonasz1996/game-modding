"""FH6 Onderdelen & tuning: velgen omwisselen, onderdelen per auto bekijken en een tune-calculator.

1. Velgen-wisselaar (schrijft, experimenteel). De velgen staan in media/Cars/_library/scene/wheels/<MERK_Model>.zip,
   met per zip één model (<naam>_wheelLF.modelbin) en een AO-texture. Het model verwijst alleen naar gedeelde
   _library-materialen, niet naar zijn eigen naam. Een velg "omwisselen" = een kopie van de bron-velg met de bestanden
   hernoemd naar de doel-velg, in mediapc/Cars/_library/scene/wheels/<doel>.zip, plus een regel in
   zipmanifest.user.xml (de ZipLoader laadt alleen zips die daarin staan). In de game kies je dan de doel-velg en
   zie je het model van de bron-velg. Puur uiterlijk: prijs, gewicht en PI blijven die van de doel-velg.
   Back-up op de game-pc (Back-up alles) of de server; weigert als forzahorizon6.exe draait. Niet in-game getest.

2. Onderdelen per auto (alleen lezen): Manifest.xml in media/Cars/<auto>.zip is gewone XML met per onderdeel een
   UpgradeablePart (PartEnum + PartId) en de modellen die erbij horen. Welke upgrades bestaan, hun prijs, gewicht
   en PI staan in de versleutelde gamedb: die lezen we niet.

3. Tune-calculator (raakt geen game-bestand): startwaarden voor het tuningmenu uit gewicht, gewichtsverdeling,
   aandrijving, doel (circuit, straat, drift, rally, offroad, drag) en de schuifbereiken die de game per auto toont.
   Zelfde veldnamen als het tuning-blad (fh6_tuning), zodat de waarden daar als basis kunnen dienen.
   Heuristiek in de lijn van gangbare Forza-calculators: bedoeld als startpunt, daarna bijstellen met telemetrie.

Niets in de save, niets in het geheugen, niets online.
"""
from __future__ import annotations

import io
import json
import re
import sys
import threading
import time
import zipfile
import xml.etree.ElementTree as ET

from fastapi import HTTPException
from fastapi.responses import Response

from plugins import fh6_gamefiles as G

ID = "fh6_parts"
NAME = "FH6 Onderdelen & tuning"
OPS = []

WHEELS = "media/Cars/_library/scene/wheels"
WHEELS_PC = "mediapc/Cars/_library/scene/wheels"
CARS = "media/Cars"
MANIFEST = "zipmanifest.user.xml"
NAME_RE = re.compile(r"[A-Za-z0-9_]{1,60}")


# ===================================================================================== 1. velgen (pure functies)
def wheel_brand(name):
    return name.split("_", 1)[0].upper() if "_" in name else ""


def build_wheel_swap(src_zip: bytes, src: str, dst: str) -> bytes:
    """Zip van velg `src` -> zip voor velg `dst`: zelfde inhoud, bestandsnamen met src vervangen door dst."""
    if not (NAME_RE.fullmatch(src) and NAME_RE.fullmatch(dst)):
        raise ValueError("ongeldige velgnaam")
    if src.lower() == dst.lower():
        raise ValueError("bron en doel zijn dezelfde velg")
    try:
        zi = zipfile.ZipFile(io.BytesIO(src_zip))
    except zipfile.BadZipFile:
        raise ValueError(f"{src}.zip is geen geldige zip")
    pat = re.compile(re.escape(src), re.I)
    buf = io.BytesIO()
    models = 0
    with zi, zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zo:
        for i in zi.infolist():
            if i.is_dir():
                continue
            n = pat.sub(dst, i.filename)
            if n.lower().endswith(".modelbin"):
                models += 1
            zo.writestr(n, zi.read(i), compress_type=zipfile.ZIP_DEFLATED)
    if not models:
        raise ValueError(f"{src}.zip bevat geen model (.modelbin)")
    return buf.getvalue()


def zip_entry_line(zip_bytes: bytes, rel_game_path: str, priority=80):
    """Regel voor zipmanifest.user.xml (zelfde opbouw als vendor/fh6synth/zipmanifest.entry)."""
    import struct
    e = zip_bytes.rfind(b"PK\x05\x06")
    if e < 0:
        raise ValueError("geen zip")
    n, size, off = struct.unpack_from("<HII", zip_bytes, e + 10)
    p = ("game:\\" + rel_game_path.replace("/", "\\")).lower()
    return p, (f'  <Zip version="1" path="{p}" priority="{priority}" dirstart="{off}" '
               f'dirsize="{size + 22}" direntries="{n}" />')


def swap_package(data: bytes, src: str, dst: str) -> bytes:
    """Downloadpakket voor handmatig plaatsen: mediapc-pad + manifest-regel + uitleg (NL/EN)."""
    rel = f"{WHEELS_PC}/{dst}.zip"
    _, line = zip_entry_line(data, rel)
    readme = (
        f"FH6 velg omwisselen / wheel swap: {dst} -> {src}\n\n"
        "NL\n"
        "1. Sluit de game. Maak een back-up van zipmanifest.user.xml in de game-map.\n"
        f"2. Kopieer {rel} naar dezelfde plek in de game-map.\n"
        "3. Zet de regel uit zipmanifest-regel.txt in zipmanifest.user.xml, vlak voor </ZipFiles>.\n"
        f"4. Kies in de game de velg {dst}: je ziet het model van {src}.\n"
        "Terugzetten: verwijder de zip en de regel.\n\n"
        "EN\n"
        "1. Close the game. Back up zipmanifest.user.xml in the game folder.\n"
        f"2. Copy {rel} to the same place in the game folder.\n"
        "3. Put the line from zipmanifest-regel.txt in zipmanifest.user.xml, just before </ZipFiles>.\n"
        f"4. In the game pick the wheel {dst}: you will see the model of {src}.\n"
        "Undo: remove the zip and the line.\n")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(rel, data)
        z.writestr("zipmanifest-regel.txt", line.strip() + "\n")
        z.writestr("LEESMIJ.txt", readme)
    return buf.getvalue()


# ===================================================================================== 2. onderdelen (pure functies)
PART_LABELS = {
    "FrontBumper": ("Voorbumper", "Front bumper"), "RearBumper": ("Achterbumper", "Rear bumper"),
    "RearWing": ("Achterspoiler", "Rear wing"), "SideSkirts": ("Sideskirts", "Side skirts"),
    "Hood": ("Motorkap", "Hood"), "WheelStyle": ("Velgen", "Wheels"), "Brakes": ("Remmen", "Brakes"),
    "ChassisStiffness": ("Rolkooi / chassis", "Roll cage / chassis"), "CarBody": ("Carrosserie", "Car body"),
    "BodyKit": ("Bodykit", "Body kit"), "Roof": ("Dak", "Roof"), "FrontFenders": ("Voorspatborden", "Front fenders"),
    "RearFenders": ("Achterspatborden", "Rear fenders"), "Exhaust": ("Uitlaat", "Exhaust"),
}


def parse_car_manifest(text: str):
    """Manifest.xml van een car-zip -> {'parts': [{enum, id, label_nl, label_en, models}], 'fixed': n}."""
    try:
        root = ET.fromstring(text.strip().lstrip("﻿"))
    except ET.ParseError as e:
        raise ValueError(f"Manifest.xml is geen geldige XML: {e}")
    parts, fixed = [], 0
    for el in root:
        if el.tag == "NonUpgradeablePart":
            fixed += 1
            continue
        if el.tag != "UpgradeablePart":
            continue
        enum = el.get("PartEnum", "?")
        models = []
        for m in el.iter("Model"):
            p = (m.get("path") or "").replace("\\", "/").rsplit("/", 1)[-1]
            if p and "__slod" not in p.lower() and p not in models:
                models.append(p)
        nl, en = PART_LABELS.get(enum, (enum, enum))
        parts.append({"enum": enum, "id": el.get("PartId", ""), "label_nl": nl, "label_en": en, "models": models})
    groups = {}
    for p in parts:
        g = groups.setdefault(p["enum"], {"enum": p["enum"], "label_nl": p["label_nl"], "label_en": p["label_en"],
                                          "variants": []})
        g["variants"].append({"id": p["id"], "models": p["models"]})
    return {"groups": list(groups.values()), "parts": len(parts), "fixed": fixed}


# ===================================================================================== 3. tune-calculator
PURPOSES = {
    # veer, ARB, demping (fractie van het bereik per as), rijhoogte (fractie), aero (voor, achter)
    "race":    {"spring": 1.00, "arb": 1.00, "damp": 1.00, "ride": 0.10, "aero": (0.60, 0.75)},
    "road":    {"spring": 0.85, "arb": 0.90, "damp": 0.90, "ride": 0.25, "aero": (0.35, 0.50)},
    "street":  {"spring": 0.70, "arb": 0.75, "damp": 0.80, "ride": 0.35, "aero": (0.20, 0.30)},
    "drift":   {"spring": 0.80, "arb": 0.80, "damp": 0.85, "ride": 0.20, "aero": (0.00, 0.20)},
    "rally":   {"spring": 0.50, "arb": 0.60, "damp": 0.65, "ride": 0.60, "aero": (0.30, 0.40)},
    "offroad": {"spring": 0.35, "arb": 0.45, "damp": 0.50, "ride": 1.00, "aero": (0.20, 0.30)},
    "drag":    {"spring": 0.40, "arb": 0.40, "damp": 0.60, "ride": 0.50, "aero": (0.00, 0.00)},
}
PURPOSE_LABELS = {"race": ("Circuit", "Circuit/track"), "road": ("Wegrace", "Road racing"),
                  "street": ("Straat", "Street"), "drift": ("Drift", "Drift"), "rally": ("Rally (gravel)", "Rally (gravel)"),
                  "offroad": ("Offroad / cross country", "Off-road / cross country"), "drag": ("Drag", "Drag")}
# key, label NL, label EN, eenheid, min, max, stap (zelfde sleutels als fh6_tuning.FIELDS)
FIELDS = [
    ("tire_f", "Bandenspanning voor", "Tire pressure front", "psi", 15, 55, 0.5),
    ("tire_r", "Bandenspanning achter", "Tire pressure rear", "psi", 15, 55, 0.5),
    ("camber_f", "Camber voor", "Camber front", "°", -5, 5, 0.1),
    ("camber_r", "Camber achter", "Camber rear", "°", -5, 5, 0.1),
    ("toe_f", "Toe voor", "Toe front", "°", -5, 5, 0.1),
    ("toe_r", "Toe achter", "Toe rear", "°", -5, 5, 0.1),
    ("caster", "Caster", "Caster", "°", 1, 7, 0.1),
    ("arb_f", "ARB voor", "ARB front", "", 1, 65, 0.1),
    ("arb_r", "ARB achter", "ARB rear", "", 1, 65, 0.1),
    ("spring_f", "Veer voor", "Spring front", "", 0, 10000, 0.1),
    ("spring_r", "Veer achter", "Spring rear", "", 0, 10000, 0.1),
    ("ride_f", "Rijhoogte voor", "Ride height front", "", 0, 50, 0.1),
    ("ride_r", "Rijhoogte achter", "Ride height rear", "", 0, 50, 0.1),
    ("rebound_f", "Rebound voor", "Rebound front", "", 1, 20, 0.1),
    ("rebound_r", "Rebound achter", "Rebound rear", "", 1, 20, 0.1),
    ("bump_f", "Bump voor", "Bump front", "", 1, 20, 0.1),
    ("bump_r", "Bump achter", "Bump rear", "", 1, 20, 0.1),
    ("aero_f", "Downforce voor", "Downforce front", "", 0, 1000, 1),
    ("aero_r", "Downforce achter", "Downforce rear", "", 0, 1000, 1),
    ("brake_bal", "Remverdeling (voor)", "Brake balance (front)", "%", 0, 100, 1),
    ("brake_press", "Remdruk", "Brake pressure", "%", 50, 200, 1),
    ("diff_acc_f", "Voor-diff acceleratie", "Front diff accel", "%", 0, 100, 1),
    ("diff_dec_f", "Voor-diff deceleratie", "Front diff decel", "%", 0, 100, 1),
    ("diff_acc_r", "Achter-diff acceleratie", "Rear diff accel", "%", 0, 100, 1),
    ("diff_dec_r", "Achter-diff deceleratie", "Rear diff decel", "%", 0, 100, 1),
    ("center", "Koppelverdeling (achter)", "Center balance (rear)", "%", 0, 100, 1),
]
FIELD = {f[0]: f for f in FIELDS}
# diff: (acc, dec) per doel en as
DIFF = {
    "FWD": {"race": (25, 5), "road": (20, 5), "street": (15, 5), "drift": (40, 10), "rally": (20, 5),
            "offroad": (25, 5), "drag": (60, 0)},
    "RWD": {"race": (55, 20), "road": (45, 15), "street": (35, 10), "drift": (100, 40), "rally": (40, 10),
            "offroad": (45, 10), "drag": (100, 0)},
    "AWD_F": {"race": (20, 5), "road": (15, 5), "street": (15, 0), "drift": (30, 0), "rally": (35, 5),
              "offroad": (40, 5), "drag": (50, 0)},
    "AWD_R": {"race": (60, 20), "road": (50, 15), "street": (45, 10), "drift": (100, 30), "rally": (55, 10),
              "offroad": (55, 10), "drag": (80, 0)},
}
CENTER = {"race": 65, "road": 65, "street": 60, "drift": 80, "rally": 60, "offroad": 55, "drag": 55}


def _num(v, default=None):
    try:
        x = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return default
    return x if x == x and abs(x) < 1e7 else default


def _range(inp, key):
    lo, hi = _num(inp.get(f"{key}_min")), _num(inp.get(f"{key}_max"))
    if lo is None or hi is None or hi <= lo:
        return None
    return lo, hi


def _round(key, v):
    f = FIELD[key]
    step = f[6]
    v = max(f[4], min(f[5], v))
    v = round(round(v / step) * step, 2)
    return int(v) if step >= 1 else v


def calc_tune(inp: dict) -> dict:
    """Invoer -> {'values': {veld: waarde}, 'pct': {veld: % van het bereik}, 'notes': [{nl,en}], 'input': ...}.

    Verplicht: weight_kg, front_pct, drivetrain (FWD/RWD/AWD), purpose. Optioneel: power_kw, abs (bool),
    schuifbereiken uit de game: spring_f_min/max, spring_r_min/max, ride_f_min/max, ride_r_min/max,
    aero_f_min/max, aero_r_min/max. Zonder bereik geeft de calculator voor dat veld een % van de schuif."""
    w = _num(inp.get("weight_kg"))
    fp = _num(inp.get("front_pct"))
    dt = str(inp.get("drivetrain", "")).upper()
    pur = str(inp.get("purpose", "road")).lower()
    if w is None or not 300 <= w <= 6000:
        raise ValueError("gewicht moet tussen 300 en 6000 kg liggen")
    if fp is None or not 20 <= fp <= 80:
        raise ValueError("gewichtsverdeling voor moet tussen 20 en 80% liggen")
    if dt not in ("FWD", "RWD", "AWD"):
        raise ValueError("aandrijving moet FWD, RWD of AWD zijn")
    if pur not in PURPOSES:
        raise ValueError("onbekend doel: " + pur)
    P = PURPOSES[pur]
    f, r = fp / 100, 1 - fp / 100
    kw = _num(inp.get("power_kw"))
    has_abs = bool(inp.get("abs", True))
    vals, pct, notes = {}, {}, []

    def note(nl, en):
        notes.append({"nl": nl, "en": en})

    def put(key, v):
        vals[key] = _round(key, v)

    def slider(key, frac, fallback_lo, fallback_hi):
        """frac = fractie van het schuifbereik; met bereik uit de game -> waarde, anders alleen %."""
        frac = max(0.0, min(1.0, frac))
        pct[key] = round(frac * 100)
        rg = _range(inp, key)
        if rg:
            vals[key] = round(rg[0] + (rg[1] - rg[0]) * frac, 1 if rg[1] - rg[0] < 100 else 0)
        elif fallback_lo is not None:
            put(key, fallback_lo + (fallback_hi - fallback_lo) * frac)

    # ---- banden: basis 28.5 psi (warm ~32-33), zwaardere as iets hoger
    if pur == "drift":
        tf, tr = 30.0, 34.0
    elif pur == "drag":
        tf, tr = 50.0, 17.0
        note("Drag: lage achterbanddruk voor grip bij de start, hoge voordruk voor minder rolweerstand.",
             "Drag: low rear pressure for launch grip, high front pressure for less rolling resistance.")
    elif pur in ("rally", "offroad"):
        tf = tr = 24.0 if pur == "offroad" else 26.0
    else:
        base = 28.5 + max(-1.0, min(1.5, (w - 1400) / 400 * 0.5))
        tf, tr = base + (f - 0.5) * 4, base + (r - 0.5) * 4
    put("tire_f", tf)
    put("tire_r", tr)

    # ---- veren: fractie van het bereik = aandeel van het gewicht op die as x doel
    sf, sr = f * P["spring"], r * P["spring"]
    if pur == "drag":
        sf, sr = 0.45, 0.20
    slider("spring_f", sf, None, None)
    slider("spring_r", sr, None, None)
    if "spring_f" not in vals:
        note("Vul de veer-schuif (min en max) uit de game in voor echte veerwaarden; nu staat er een % van de schuif.",
             "Enter the spring slider (min and max) from the game for real spring values; for now you get a % of the slider.")

    # ---- ARB 1-65
    af, ar = f * P["arb"], r * P["arb"]
    if dt == "FWD":
        af, ar = af - 0.05, ar + 0.10
    elif dt == "RWD":
        af, ar = af + 0.03, ar - 0.05
    if pur == "drift":
        af, ar = 0.75, 0.35
    put("arb_f", 1 + 64 * max(0.0, min(1.0, af)))
    put("arb_r", 1 + 64 * max(0.0, min(1.0, ar)))

    # ---- demping 1-20: rebound volgt het gewicht op de as, bump = 60% van rebound
    for ax, share in (("f", f), ("r", r)):
        reb = 1 + 19 * min(1.0, (0.35 + share) * P["damp"] * 0.95)
        put(f"rebound_{ax}", reb)
        put(f"bump_{ax}", max(1.0, reb * 0.6))
    if pur == "drag":
        put("rebound_r", 4.0)
        put("bump_r", 3.0)

    # ---- rijhoogte (fractie van het bereik)
    rf = rr = P["ride"]
    if pur == "drag":
        rf, rr = 0.7, 0.3
    slider("ride_f", rf, None, None)
    slider("ride_r", min(1.0, rr + (0.05 if pur in ("race", "road") else 0)), None, None)

    # ---- uitlijning
    cam = {"race": (-1.5, -1.0), "road": (-1.2, -0.8), "street": (-1.0, -0.6), "drift": (-4.0, -0.8),
           "rally": (-0.8, -0.5), "offroad": (-0.5, -0.3), "drag": (0.0, 0.0)}[pur]
    cf = cam[0] - (0.2 if fp > 55 and pur not in ("drift", "drag") else 0)
    put("camber_f", cf)
    put("camber_r", cam[1])
    tof, tor = 0.0, 0.0
    if pur == "drift":
        tof, tor = 0.5, -0.2
    elif dt == "FWD" and pur in ("race", "road", "street"):
        tor = 0.1
    put("toe_f", tof)
    put("toe_r", tor)
    put("caster", {"drift": 7.0, "rally": 5.0, "offroad": 4.5, "drag": 5.0}.get(pur, 5.5))
    note("Toe: in Forza is positief = toe-out, negatief = toe-in.", "Toe: in Forza positive = toe-out, negative = toe-in.")

    # ---- aero (alleen met aero-onderdelen)
    if inp.get("aero", True):
        a_f, a_r = P["aero"]
        if kw and w and kw / w > 0.35 and pur in ("race", "road"):
            a_f, a_r = a_f + 0.1, a_r + 0.1
            note("Veel vermogen per kg: iets meer downforce voor stabiliteit.", "High power-to-weight: a bit more downforce for stability.")
        slider("aero_f", a_f, None, None)
        slider("aero_r", a_r, None, None)

    # ---- remmen
    bal = 50 + (fp - 50) * 0.5 + (2 if dt == "FWD" else 0)
    if pur == "drift":
        bal = 45
    put("brake_bal", bal)
    put("brake_press", {"drift": 80, "rally": 90, "offroad": 90}.get(pur, 100 if has_abs else 90))
    if not has_abs:
        note("Zonder ABS: remdruk lager (90%) tegen blokkeren.", "Without ABS: lower brake pressure (90%) against lock-ups.")

    # ---- differentieel
    if dt == "FWD":
        a, d = DIFF["FWD"][pur]
        put("diff_acc_f", a)
        put("diff_dec_f", d)
    elif dt == "RWD":
        a, d = DIFF["RWD"][pur]
        put("diff_acc_r", a)
        put("diff_dec_r", d)
    else:
        a, d = DIFF["AWD_F"][pur]
        put("diff_acc_f", a)
        put("diff_dec_f", d)
        a, d = DIFF["AWD_R"][pur]
        put("diff_acc_r", a)
        put("diff_dec_r", d)
        put("center", CENTER[pur])
    if kw and w and kw / w > 0.3 and dt != "FWD" and pur not in ("drift", "drag"):
        k = "diff_acc_r"
        vals[k] = _round(k, vals[k] - 10)
        note("Veel vermogen: achter-diff acceleratie 10% lager tegen wielspin.", "Lots of power: rear diff accel 10% lower against wheelspin.")

    note("Overbrenging: laat de eindoverbrenging eerst staan; met telemetrie zie je of je te vroeg of te laat in de begrenzer zit.",
         "Gearing: leave the final drive for now; telemetry shows whether you hit the limiter too early or too late.")
    note("Dit zijn startwaarden. Rijd een paar ronden en gebruik het tuning-blad (telemetrie) om bij te stellen.",
         "These are starting values. Drive a few laps and use the tuning sheet (telemetry) to refine.")
    return {"values": vals, "pct": pct, "notes": notes,
            "input": {"weight_kg": w, "front_pct": fp, "drivetrain": dt, "purpose": pur, "power_kw": kw, "abs": has_abs}}


def tune_rows(res):
    """Resultaat -> tabelregels (voor UI/CSV): key, nl, en, eenheid, waarde, % van de schuif."""
    rows = []
    for key, nl, en, unit, *_ in FIELDS:
        if key in res["values"] or key in res["pct"]:
            rows.append({"key": key, "nl": nl, "en": en, "unit": unit, "value": res["values"].get(key),
                         "pct": res["pct"].get(key)})
    return rows


# ===================================================================================== endpoints
def register(app, C):
    root = C.DATA / "parts"
    mbak_dir = root / "manifest-backups"
    mbak_dir.mkdir(parents=True, exist_ok=True)
    state_file = root / "swaps.json"
    lock = threading.Lock()
    cache = {}

    def fs():
        if not getattr(C, "game_fs", None):
            raise HTTPException(503, "game-bron niet beschikbaar (FH6 Audio-plugin niet geladen)")
        return C.game_fs()

    def load_state():
        try:
            return json.loads(state_file.read_text())
        except (OSError, ValueError):
            return {}

    def save_state(s):
        state_file.write_text(json.dumps(s, indent=1))

    def check_name(n):
        if not NAME_RE.fullmatch(n or ""):
            raise HTTPException(400, "ongeldige naam")
        return n

    # ---------------------------------------------------------------- velgen
    def wheel_list(f):
        d = f.find(WHEELS)
        if not d:
            raise HTTPException(404, f"{WHEELS} niet gevonden in de game-map")
        key = ("wheels", f.desc)
        with lock:
            if key in cache and time.time() - cache[key][0] < 300:
                return cache[key][1]
        out = [{"name": e.name[:-4], "brand": wheel_brand(e.name[:-4]), "size": e.size}
               for e in f.listdir(d) if not e.is_dir and e.name.lower().endswith(".zip") and NAME_RE.fullmatch(e.name[:-4])]
        with lock:
            cache[key] = (time.time(), out)
        return out

    def real_wheel(f, name):
        real = f.find(f"{WHEELS}/{check_name(name)}.zip")
        if not real:
            raise HTTPException(404, f"velg {name} niet gevonden")
        return real

    def manifest_tool():
        tool = str(C.TOOL)
        if tool not in sys.path:
            sys.path.insert(0, tool)
        import zipmanifest
        return zipmanifest

    def save_manifest_copy(f, real, label):
        stamp = time.strftime("%Y%m%d_%H%M%S")
        d = mbak_dir / stamp
        n = 1
        while d.exists():
            n += 1
            d = mbak_dir / f"{stamp}_{n}"
        d.mkdir(parents=True)
        (d / MANIFEST).write_bytes(f.read_bytes(real))
        (d / "info.json").write_text(json.dumps({"label": label, "source": f.desc, "created": time.time()}))
        return d.name

    def backup_targets(f, rels, label):
        """Back-up op de game-pc als 'Back-up alles' geladen is; anders op de server."""
        if getattr(C, "backup_to_game", None):
            return C.backup_to_game(rels, label)["id"], "game-pc"
        stamp = time.strftime("%Y%m%d_%H%M%S")
        d = root / "backups" / stamp
        n = 1
        while d.exists():
            n += 1
            d = root / "backups" / f"{stamp}_{n}"
        d.mkdir(parents=True)
        for r in rels:
            real = f.find(r)
            if real:
                (d / real.replace("/", "__")).write_bytes(f.read_bytes(real))
        return d.name, "server"

    def pc_path(name):
        return f"{WHEELS_PC}/{name}.zip"

    def manifest_key(name):
        return ("game:\\" + pc_path(name).replace("/", "\\")).lower()

    @app.get("/api/parts/wheels")
    def wheels():
        f = fs()
        lst = wheel_list(f)
        st = load_state()
        brands = {}
        for w in lst:
            brands[w["brand"]] = brands.get(w["brand"], 0) + 1
        return {"wheels": lst, "brands": sorted(brands.items()), "swaps": st, "source": f.desc}

    def build(f, target, source):
        data = f.read_bytes(real_wheel(f, source))
        real_wheel(f, target)
        try:
            return build_wheel_swap(data, source, target)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/parts/wheels/package")
    def wheel_package(target: str, source: str):
        """Downloadpakket om de omwisseling zelf te plaatsen (schrijft niets in de game)."""
        f = fs()
        data = build(f, target, source)
        return Response(swap_package(data, source, target), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="velg_{target}_als_{source}.zip"'})

    @app.post("/api/parts/wheels/swap")
    def wheel_swap(body: dict):
        """Velg `target` krijgt het model van `source`. dry_run (standaard true) toont alleen het plan."""
        f = fs()
        target, source = check_name(body.get("target")), check_name(body.get("source"))
        data = build(f, target, source)
        rel = pc_path(target)
        exists = f.find(rel)
        dest = exists or rel
        mreal = f.find(MANIFEST)
        path, line = zip_entry_line(data, rel)
        plan = {"target": target, "source": source, "file": dest, "exists": bool(exists), "size": len(data),
                "manifest": mreal or None, "manifest_line": line.strip(), "game_running": G.game_running(f),
                "source_desc": f.desc}
        if not mreal:
            plan["warning"] = (f"{MANIFEST} niet gevonden in de game-map: de zip wordt dan waarschijnlijk niet geladen "
                               "(de ZipLoader leest alleen zips die daarin staan)")
        if body.get("dry_run", True):
            return {"dry_run": True, **plan}
        G.refuse_if_running(f)
        log = []
        label = f"onderdelen: velg {target} -> {source}"
        bid, where = backup_targets(f, [rel], label)
        log.append(f"back-up ({where}): {bid}")
        if mreal:
            log.append(f"kopie van {MANIFEST} op de server: {save_manifest_copy(f, mreal, label)}")
        try:
            with G.open_write(f, dest) as out:
                out.write(data)
            if f.size(dest) != len(data):
                raise HTTPException(502, f"controle mislukt: {dest} heeft na het schrijven een andere grootte")
            log.append(f"geschreven: {dest} ({len(data) / 1e6:.2f} MB)")
            if mreal:
                zm = manifest_tool()
                new, added, changed = zm.apply_bytes(f.read_bytes(mreal), [(path, line)])
                with G.open_write(f, mreal) as out:
                    out.write(new)
                log.append(f"{MANIFEST}: " + ("regel toegevoegd" if added else "regel bijgewerkt" if changed else "al correct"))
        except HTTPException as e:
            raise HTTPException(e.status_code, f"{e.detail} (terugzetten: back-up {bid})")
        except Exception as e:
            raise HTTPException(502, f"schrijven mislukt: {type(e).__name__}: {e} (terugzetten: back-up {bid})")
        st = load_state()
        st[target] = {"source": source, "at": time.time(), "backup": bid}
        save_state(st)
        if getattr(C, "owncopy_register", None):
            C.owncopy_register("wheel", [target], f"velgen-wisselaar: ziet eruit als {source}", source=source)
        return {"dry_run": False, **plan, "backup": bid, "where": where, "log": log}

    @app.post("/api/parts/wheels/unswap")
    def wheel_unswap(body: dict):
        """Haal de omgewisselde velg uit mediapc (met back-up) en de regel uit zipmanifest.user.xml."""
        f = fs()
        target = check_name(body.get("target"))
        real = f.find(pc_path(target))
        mreal = f.find(MANIFEST)
        key = manifest_key(target)
        in_manifest = bool(mreal) and key.encode() in f.read_bytes(mreal).lower()
        plan = {"target": target, "file": real, "manifest": mreal, "in_manifest": in_manifest,
                "game_running": G.game_running(f)}
        if body.get("dry_run", True):
            return {"dry_run": True, **plan}
        st = load_state()
        if not real and not in_manifest:
            st.pop(target, None)
            save_state(st)
            return {"dry_run": False, **plan, "log": [f"niets te doen: velg {target} is niet omgewisseld"]}
        G.refuse_if_running(f)
        log = []
        if real:
            bid, where = backup_targets(f, [real], f"onderdelen: velg {target} teruggezet")
            log.append(f"back-up ({where}): {bid}")
            f.remove(real)
            log.append(f"verwijderd: {real}")
        if in_manifest:
            log.append(f"kopie van {MANIFEST} op de server: {save_manifest_copy(f, mreal, 'onderdelen: velg terugzetten')}")
            raw = f.read_bytes(mreal)
            bom = raw.startswith(b"\xef\xbb\xbf")
            txt = manifest_tool().remove(raw.decode("utf-8-sig"), [key]).encode("utf-8")
            with G.open_write(f, mreal) as out:
                out.write((b"\xef\xbb\xbf" if bom else b"") + txt)
            log.append(f"{MANIFEST}: regel verwijderd")
        st.pop(target, None)
        save_state(st)
        return {"dry_run": False, **plan, "log": log}

    # ---------------------------------------------------------------- V3: Mijn eigen kopieën (soort wheel)
    def oc_list():
        return [{"id": t, "name": f"{t} \u2192 {v.get('source')}", "names": [t], "files": [pc_path(t)],
                 "when": v.get("at"), "actions": ["revert"],
                 "origin": f"velgen-wisselaar: ziet eruit als {v.get('source')}"} for t, v in sorted(load_state().items())]

    def oc_revert(target, dry_run=True, **_):
        r = wheel_unswap({"target": target, "dry_run": dry_run})
        return {"files": [r["file"]] if r.get("file") else [], "game_running": r.get("game_running"),
                "log": r.get("log", [])}

    if getattr(C, "owncopy_handler", None):
        C.owncopy_handler("wheel", list=oc_list, revert=oc_revert)

    # ---------------------------------------------------------------- onderdelen per auto
    @app.get("/api/parts/cars")
    def cars():
        f = fs()
        d = f.find(CARS)
        if not d:
            raise HTTPException(404, f"{CARS} niet gevonden in de game-map")
        key = ("cars", f.desc)
        with lock:
            if key in cache and time.time() - cache[key][0] < 300:
                return cache[key][1]
        out = {"cars": [e.name[:-4] for e in f.listdir(d)
                        if not e.is_dir and e.name.lower().endswith(".zip") and NAME_RE.fullmatch(e.name[:-4])]}
        with lock:
            cache[key] = (time.time(), out)
        return out

    @app.get("/api/parts/car/{name}")
    def car_parts(name: str):
        f = fs()
        real = f.find(f"{CARS}/{check_name(name)}.zip")
        if not real:
            raise HTTPException(404, f"auto {name} niet gevonden")
        key = ("car", f.desc, real, f.size(real))
        with lock:
            if key in cache:
                return cache[key]
        try:
            with f.open(real) as fh:
                try:
                    z = zipfile.ZipFile(fh)
                except (zipfile.BadZipFile, OSError, AttributeError, io.UnsupportedOperation):
                    z = zipfile.ZipFile(io.BytesIO(f.read_bytes(real)))
                with z:
                    mn = next((n for n in z.namelist() if n.lower() == "manifest.xml"), None)
                    if not mn:
                        raise HTTPException(404, f"{name}.zip heeft geen Manifest.xml")
                    text = z.read(mn).decode("utf-8", "replace")
        except zipfile.BadZipFile:
            raise HTTPException(422, f"{name}.zip is geen geldige zip")
        try:
            res = {"car": name, **parse_car_manifest(text)}
        except ValueError as e:
            raise HTTPException(422, str(e))
        with lock:
            cache[key] = res
        return res

    # ---------------------------------------------------------------- tune-calculator
    @app.get("/api/parts/tune/meta")
    def tune_meta():
        return {"purposes": [{"key": k, "nl": v[0], "en": v[1]} for k, v in PURPOSE_LABELS.items()],
                "fields": [{"key": f[0], "nl": f[1], "en": f[2], "unit": f[3]} for f in FIELDS]}

    @app.post("/api/parts/tune/calc")
    def tune_calc(body: dict):
        try:
            res = calc_tune(body or {})
        except ValueError as e:
            raise HTTPException(400, str(e))
        return {**res, "rows": tune_rows(res)}
